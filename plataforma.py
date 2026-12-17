"""
Plataforma PITS: registro persistente (PostgreSQL) y API del panel de administración.

Guarda lo que antes se perdía: conversaciones y cotizaciones del chatbot web y los pedidos del tótem.
Usa su propia base, data/plataforma.db (se crea sola), separada del catálogo data/pits.db.

Este módulo NO cambia el comportamiento del chatbot ni del tótem: si algo falla al registrar,
el chat y los pedidos siguen funcionando (los registros se hacen con "intentar y seguir").

Rutas que registra (ver registrar_rutas):
  Públicas, solo para el tótem:           POST /api/pedidos (crea y devuelve una clave secreta) · POST /api/pedidos/consulta (solo SU pedido)
  Con sesión y permiso (rutas_panel.py):  GET /api/pedidos · POST /api/pedidos/{numero}/estado · POST /api/pedidos/reiniciar
  Públicas, formulario de la página:      POST /api/contacto
  Panel CLIENTE (rol cliente o admin):    /api/cliente/resumen | cotizaciones | pedidos | conversaciones
                                          | conversaciones/{id} | catalogo
  Panel ADMIN (solo rol admin):           /api/admin/resumen | solicitudes | canales
  Sesión (auth.py):                       /api/auth/login | logout | yo | cambiar-clave

Los paneles exigen iniciar sesión (usuario y contraseña, ver auth.py y crear_usuario.py).
"""
import hashlib
import hmac
import json
import secrets
import os
import re
import smtplib
import threading
import time
from email.message import EmailMessage
from contextlib import closing
from datetime import datetime, timedelta
from typing import List

import auth
import base
import db
import migraciones
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "plataforma.db")

NUMERO_PEDIDO_INICIAL = 104   # el primer pedido del tótem es el #104 (igual que en la demo)
MAX_ITEMS_PEDIDO = 50
ESTADOS_PEDIDO = ["Pedido recibido", "En preparación", "Listo para retirar", "Entregado"]


# ---------------------------------------------------------------- base de datos
def _ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _con():
    return db.conectar(DB_PATH, timeout=10)


def iniciar():
    """Crea las tablas si no existen (incluidas las de usuarios). Es seguro llamarla en cada arranque."""
    auth.iniciar()
    with closing(_con()) as con, con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversaciones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                canal TEXT NOT NULL,
                sesion TEXT NOT NULL,
                creada TEXT NOT NULL,
                actualizada TEXT NOT NULL,
                UNIQUE (canal, sesion)
            );
            CREATE TABLE IF NOT EXISTS mensajes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversacion_id INTEGER NOT NULL REFERENCES conversaciones(id),
                rol TEXT NOT NULL,
                texto TEXT NOT NULL,
                creado TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_mensajes_conv ON mensajes(conversacion_id);
            CREATE TABLE IF NOT EXISTS cotizaciones (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                canal TEXT NOT NULL,
                sesion TEXT NOT NULL,
                archivo TEXT,
                n_items INTEGER NOT NULL,
                total INTEGER NOT NULL,
                items_json TEXT NOT NULL,
                creada TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pedidos (
                numero INTEGER PRIMARY KEY AUTOINCREMENT,
                canal TEXT NOT NULL DEFAULT 'totem',
                items_json TEXT NOT NULL,
                total INTEGER NOT NULL,
                estado INTEGER NOT NULL DEFAULT 0,
                hist_json TEXT NOT NULL,
                creado TEXT NOT NULL,
                actualizado TEXT NOT NULL,
                archivado INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS solicitudes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT NOT NULL,
                empresa TEXT NOT NULL,
                correo TEXT NOT NULL,
                solucion TEXT NOT NULL,
                detalle TEXT NOT NULL,
                creada TEXT NOT NULL,
                correo_estado TEXT NOT NULL DEFAULT 'pendiente'
            );
            """
        )
        # El primer pedido será el #104: se fija el contador solo si aún no existe
        if db.es_postgres():
            if not con.execute("SELECT 1 FROM pedidos LIMIT 1").fetchone():
                con.execute("SELECT setval(pg_get_serial_sequence('pedidos','numero'), ?, true)", (NUMERO_PEDIDO_INICIAL - 1,))
        else:
            con.execute(
                "INSERT INTO sqlite_sequence(name, seq) "
                "SELECT 'pedidos', ? WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'pedidos')",
                (NUMERO_PEDIDO_INICIAL - 1,),
            )
    # Multi-cliente, catálogo/inventario/ventas/caja, derivaciones y auditoría (ver migraciones.py). No borra datos.
    migraciones.migrar()


# ---------------------------------------------------------------- registro desde los canales
def clave_sesion(empresa_id: int, sesion: str) -> str:
    """Las sesiones de cada empresa no se mezclan: la empresa 1 conserva el identificador de siempre."""
    return sesion if empresa_id == 1 else f"e{empresa_id}:{sesion}"


def registrar_intercambio(canal: str, sesion: str, texto_cliente: str, texto_bot: str, empresa_id: int = 1):
    """Guarda un mensaje del cliente y la respuesta del bot en su conversación."""
    ahora = _ahora()
    sesion = clave_sesion(empresa_id, sesion)
    with closing(_con()) as con, con:
        fila = con.execute("SELECT id FROM conversaciones WHERE canal = ? AND sesion = ?", (canal, sesion)).fetchone()
        if fila:
            conv_id = fila["id"]
            con.execute("UPDATE conversaciones SET actualizada = ? WHERE id = ?", (ahora, conv_id))
        else:
            conv_id = con.execute(
                "INSERT INTO conversaciones (canal, sesion, creada, actualizada, empresa_id) VALUES (?, ?, ?, ?, ?)",
                (canal, sesion, ahora, ahora, empresa_id),
            ).lastrowid
        con.executemany(
            "INSERT INTO mensajes (conversacion_id, rol, texto, creado) VALUES (?, ?, ?, ?)",
            [(conv_id, "cliente", texto_cliente, ahora), (conv_id, "bot", texto_bot, ahora)],
        )


def registrar_cotizacion(canal: str, sesion: str, archivo: str, carrito: list, empresa_id: int = 1) -> int:
    """Guarda una cotización generada (productos y total) para poder verla después. Devuelve su número."""
    items = [{"id": p.get("id"), "nombre": p.get("nombre"), "precio": int(p.get("precio", 0))} for p in carrito]
    total = sum(i["precio"] for i in items)
    with closing(_con()) as con, con:
        cur = con.execute(
            "INSERT INTO cotizaciones (canal, sesion, archivo, n_items, total, items_json, creada, empresa_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (canal, sesion, archivo, len(items), total, json.dumps(items, ensure_ascii=False), _ahora(), empresa_id),
        )
        return cur.lastrowid


def anotar_envio_cotizacion(cotizacion_id: int, correo: str, estado: str):
    """Deja anotado a qué correo se envió la cotización (lo escribió el propio cliente para recibirla) y cómo resultó."""
    with closing(_con()) as con, con:
        con.execute("UPDATE cotizaciones SET contacto_correo=?, correo_estado=? WHERE id=?", (correo[:150], estado[:60], cotizacion_id))


# ---------------------------------------------------------------- pedidos del tótem
class ItemPedido(BaseModel):
    id: str = Field(..., max_length=40)
    nombre: str = Field(..., max_length=120)
    precio: int = Field(..., ge=0, le=10_000_000)
    cant: int = Field(..., ge=1, le=99)


class PedidoEntrada(BaseModel):
    items: List[ItemPedido] = Field(..., min_length=1, max_length=MAX_ITEMS_PEDIDO)


# ---------------------------------------------------------------- formulario de contacto
SOLUCIONES = {"todas": "Las 3 soluciones (ecosistema completo)", "api": "Opción 1: API Webhook WhatsApp",
              "app": "Opción 2: Chatbot web incrustable", "totem": "Opción 3: Tótem de autoatención"}
_RE_CORREO = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]{2,}$")
_ENVIOS = {}            # ip -> instantes de los últimos envíos (límite simple contra abuso)
_ENVIOS_LOCK = threading.Lock()
MAX_ENVIOS = 5
VENTANA_SEG = 600


class ContactoEntrada(BaseModel):
    nombre: str = Field(..., min_length=1, max_length=100)
    empresa: str = Field(..., min_length=1, max_length=100)
    correo: str = Field(..., min_length=5, max_length=150)
    solucion: str = Field("todas", max_length=20)
    detalle: str = Field("", max_length=2000)
    sitio_web: str = Field("", max_length=200)   # campo trampa para robots: las personas lo dejan vacío
    acepta_privacidad: bool = False              # la persona vio el aviso de privacidad y aceptó que usemos sus datos


def _una_linea(txt: str, maximo: int) -> str:
    return re.sub(r"[\r\n\t\x00-\x1f]+", " ", str(txt)).strip()[:maximo]


def correo_configurado() -> bool:
    return bool(os.environ.get("PITS_SMTP_USER", "").strip() and os.environ.get("PITS_SMTP_PASS", "").strip())


def _enviar_correo(sol_id: int, d: dict):
    """Envía el aviso por SMTP y anota el resultado. Nunca lanza errores ni escribe la contraseña en ningún lado."""
    estado = "no_configurado"
    if correo_configurado():
        try:
            usuario = os.environ["PITS_SMTP_USER"].strip()
            clave = os.environ["PITS_SMTP_PASS"].replace(" ", "").strip()
            destino = os.environ.get("PITS_SMTP_TO", "").strip() or usuario
            host = os.environ.get("PITS_SMTP_HOST", "").strip() or "smtp.gmail.com"
            puerto = int(os.environ.get("PITS_SMTP_PORT", "").strip() or 587)
            msg = EmailMessage()
            msg["Subject"] = "Nueva solicitud de contacto - " + _una_linea(d["empresa"], 60)
            msg["From"] = usuario
            msg["To"] = destino
            msg["Reply-To"] = d["correo"]
            msg.set_content(
                "Nueva solicitud recibida desde la página (N° %d)\n\nNombre: %s\nEmpresa: %s\nCorreo: %s\nSolución de interés: %s\n\nDetalles:\n%s\n"
                % (sol_id, d["nombre"], d["empresa"], d["correo"], SOLUCIONES.get(d["solucion"], d["solucion"]), d["detalle"] or "(sin detalles)")
            )
            with smtplib.SMTP(host, puerto, timeout=20) as smtp:
                smtp.starttls()
                smtp.login(usuario, clave)
                smtp.send_message(msg)
            estado = "enviado"
        except Exception as e:          # no se guarda el texto del error completo: podría incluir datos sensibles
            estado = "error: " + type(e).__name__
    try:
        with closing(_con()) as con, con:
            con.execute("UPDATE solicitudes SET correo_estado=? WHERE id=?", (estado, sol_id))
    except Exception as e:
        print("[plataforma] no se pudo anotar el estado del correo:", type(e).__name__)


def enviar_correo(destinos, asunto: str, texto: str, adjuntos=None, html=None, imagenes=None) -> str:
    """Envía un correo de texto a una o varias personas por SMTP (mismas variables PITS_SMTP_*).
    `adjuntos`: lista opcional de (nombre_de_archivo, bytes) en PDF.
    `html`: versión con formato del mismo mensaje; `imagenes`: lista de (id, bytes_png) que el html usa como <img src="cid:id">.
    Devuelve 'enviado', 'no_configurado', 'sin_destino' o 'error: Tipo'. Nunca lanza errores ni expone la contraseña."""
    destinos = [d.strip() for d in (destinos or []) if d and d.strip()]
    if not destinos:
        return "sin_destino"
    if not correo_configurado():
        return "no_configurado"
    try:
        usuario = os.environ["PITS_SMTP_USER"].strip()
        clave = os.environ["PITS_SMTP_PASS"].replace(" ", "").strip()
        host = os.environ.get("PITS_SMTP_HOST", "").strip() or "smtp.gmail.com"
        puerto = int(os.environ.get("PITS_SMTP_PORT", "").strip() or 587)
        with smtplib.SMTP(host, puerto, timeout=20) as smtp:
            smtp.starttls()
            smtp.login(usuario, clave)
            for destino in destinos:            # un correo por persona: nadie ve las direcciones de los demás
                msg = EmailMessage()
                msg["Subject"] = _una_linea(asunto, 150)
                msg["From"] = usuario
                msg["To"] = destino
                msg.set_content(texto)
                if html:
                    msg.add_alternative(html, subtype="html")
                    for cid, datos in (imagenes or []):
                        msg.get_payload()[1].add_related(datos, maintype="image", subtype="png", cid=f"<{cid}>")
                for nombre, datos in (adjuntos or []):
                    msg.add_attachment(datos, maintype="application", subtype="pdf", filename=_una_linea(nombre, 80))
                smtp.send_message(msg)
        return "enviado"
    except Exception as e:      # noqa: BLE001
        return "error: " + type(e).__name__


def _permitir_envio(ip: str) -> bool:
    ahora = time.time()
    with _ENVIOS_LOCK:
        recientes = [t for t in _ENVIOS.get(ip, []) if ahora - t < VENTANA_SEG]
        if len(recientes) >= MAX_ENVIOS:
            _ENVIOS[ip] = recientes
            return False
        recientes.append(ahora)
        _ENVIOS[ip] = recientes
        if len(_ENVIOS) > 5000:
            _ENVIOS.clear()
        return True


def guardar_solicitud(data: ContactoEntrada) -> int:
    correo = _una_linea(data.correo, 150)
    if not _RE_CORREO.match(correo):
        raise HTTPException(status_code=422, detail="El correo no es válido")
    d = {"nombre": _una_linea(data.nombre, 100), "empresa": _una_linea(data.empresa, 100), "correo": correo,
         "solucion": data.solucion if data.solucion in SOLUCIONES else "todas", "detalle": data.detalle.replace("\x00", "").strip()}
    if not d["nombre"] or not d["empresa"]:
        raise HTTPException(status_code=422, detail="Faltan datos")
    with closing(_con()) as con, con:
        cur = con.execute(
            "INSERT INTO solicitudes(nombre,empresa,correo,solucion,detalle,creada,correo_estado) VALUES (?,?,?,?,?,?,?)",
            (d["nombre"], d["empresa"], d["correo"], d["solucion"], d["detalle"], _ahora(),
             "pendiente" if correo_configurado() else "no_configurado"),
        )
        sol_id = cur.lastrowid
    if getattr(data, "acepta_privacidad", False):
        import privacidad
        privacidad.consentir("solicitudes", "id", sol_id)
    if correo_configurado():
        threading.Thread(target=_enviar_correo, args=(sol_id, d), daemon=True).start()
    return sol_id


def listar_solicitudes(limite: int, interes: str = "") -> list:
    with closing(_con()) as con:
        if interes in SOLUCIONES:
            filas = con.execute("SELECT * FROM solicitudes WHERE solucion=? ORDER BY id DESC LIMIT ?", (interes, _limite(limite))).fetchall()
        else:
            filas = con.execute("SELECT * FROM solicitudes ORDER BY id DESC LIMIT ?", (_limite(limite),)).fetchall()
    return [{k: f[k] for k in f.keys()} for f in filas]


def limitar_http(clave: str, maximo: int, ventana: int = 60):
    """Límite de frecuencia que responde 429 (para las rutas públicas)."""
    try:
        base.limitar(clave, maximo, ventana)
    except base.ErrorNegocio as e:
        raise HTTPException(status_code=e.status, detail=e.mensaje)


MAX_PEDIDOS_TOTEM = 30        # por IP y ventana: un tótem de mesón atiende a muchos clientes desde la misma IP


class ConsultaPedidoEntrada(BaseModel):
    numero: int = Field(..., ge=1, le=10 ** 9)
    token: str = Field(..., min_length=10, max_length=80)


def _pedido_dict(fila) -> dict:
    """Mismo formato que usa el navegador (totem/store.js): id = número de pedido."""
    return {
        "id": fila["numero"],
        "numero": fila["numero"],
        "canal": fila["canal"],
        "items": json.loads(fila["items_json"]),
        "total": fila["total"],
        "estado": fila["estado"],
        "hist": json.loads(fila["hist_json"]),
        "creado": fila["creado"],
        "actualizado": fila["actualizado"],
        "archivado": bool(fila["archivado"]),
    }


def _hash_clave(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def validar_con_catalogo(items: list, empresa_id: int) -> list:
    """Si la empresa tiene catálogo real (productos del ERP), el pedido del tótem se rehace con los datos del servidor:
    el precio y el nombre salen de la base (nunca del navegador) y se exige que haya stock. No descuenta el stock: la venta
    se registra en caja cuando el cliente retira y paga. Sin catálogo real (demostración) el pedido pasa como llegó."""
    import tienda
    with base.lectura() as c:
        hay = c.execute("SELECT 1 FROM erp_productos WHERE empresa_id=? AND estado='activo' LIMIT 1", (empresa_id,)).fetchone()
    if not hay:
        return items
    cuenta = {}
    for it in items:
        if not str(it["id"]).isdigit():
            raise HTTPException(status_code=409, detail="Hay productos que ya no están en el catálogo. Actualiza la pantalla e inténtalo de nuevo.")
        cuenta[int(it["id"])] = cuenta.get(int(it["id"]), 0) + it["cant"]
    datos = tienda.por_ids(empresa_id, list(cuenta))
    salida = []
    for pid, cant in cuenta.items():
        d = datos.get(pid)
        if not d or not d["disponible"]:
            nombre = d["nombre"] if d else "Un producto"
            raise HTTPException(status_code=409, detail=f"«{nombre}» ya no está disponible.")
        if cant > d["max"]:
            raise HTTPException(status_code=409, detail=f"De «{d['nombre']}» solo quedan {d['max']} unidades.")
        salida.append({"id": str(pid), "nombre": d["nombre"], "precio": d["precio"], "cant": cant})
    return salida


def crear_pedido(data: PedidoEntrada, empresa_id: int = 1) -> dict:
    """Crea el pedido del tótem. Devuelve además `token`: clave secreta (128 bits) que solo conoce quien lo creó; en la base queda su hash."""
    ahora = _ahora()
    token = secrets.token_urlsafe(16)
    items = validar_con_catalogo([it.model_dump() for it in data.items], empresa_id)
    total = sum(i["precio"] * i["cant"] for i in items)   # el total siempre se recalcula en el servidor
    hist = [{"estado": 0, "ts": ahora}]
    with closing(_con()) as con, con:
        numero = con.execute(
            "INSERT INTO pedidos (canal, items_json, total, estado, hist_json, creado, actualizado, empresa_id, token_hash) VALUES ('totem', ?, ?, 0, ?, ?, ?, ?, ?)",
            (json.dumps(items, ensure_ascii=False), total, json.dumps(hist), ahora, ahora, empresa_id, _hash_clave(token)),
        ).lastrowid
        pedido = _pedido_dict(con.execute("SELECT * FROM pedidos WHERE numero = ?", (numero,)).fetchone())
    pedido["token"] = token
    return pedido


def consultar_pedido(numero: int, token: str) -> dict:
    """El tótem consulta SU pedido con número + clave. Clave incorrecta y pedido inexistente responden igual (404)."""
    token = str(token or "")
    with closing(_con()) as con:
        fila = con.execute("SELECT * FROM pedidos WHERE numero = ? AND canal = 'totem'", (numero,)).fetchone()
    esperado = (fila["token_hash"] if fila else "") or ""
    if not fila or not esperado or not hmac.compare_digest(esperado, _hash_clave(token)):
        raise HTTPException(status_code=404, detail="Pedido no encontrado")
    return _pedido_dict(fila)


def listar_pedidos_activos(limite: int = 50, empresa_id: int = 1) -> list:
    with closing(_con()) as con:
        filas = con.execute(
            "SELECT * FROM (SELECT * FROM pedidos WHERE archivado = 0 AND empresa_id = ? ORDER BY numero DESC LIMIT ?) AS recientes ORDER BY numero",
            (empresa_id, limite),
        ).fetchall()
    return [_pedido_dict(f) for f in filas]


def cambiar_estado_pedido(numero: int, estado: int, empresa_id: int = 1) -> dict:
    ahora = _ahora()
    with closing(_con()) as con, con:
        fila = con.execute("SELECT * FROM pedidos WHERE numero = ? AND empresa_id = ?", (numero, empresa_id)).fetchone()
        if not fila:
            raise HTTPException(status_code=404, detail="Pedido no encontrado")
        if fila["estado"] != estado:
            hist = json.loads(fila["hist_json"]) + [{"estado": estado, "ts": ahora}]
            con.execute(
                "UPDATE pedidos SET estado = ?, hist_json = ?, actualizado = ? WHERE numero = ?",
                (estado, json.dumps(hist), ahora, numero),
            )
        return _pedido_dict(con.execute("SELECT * FROM pedidos WHERE numero = ?", (numero,)).fetchone())


def archivar_pedidos(empresa_id: int = 1) -> int:
    """'Reiniciar demo': limpia el tablero de bodega SIN borrar los pedidos (siguen en la plataforma)."""
    with closing(_con()) as con, con:
        return con.execute("UPDATE pedidos SET archivado = 1 WHERE archivado = 0 AND empresa_id = ?", (empresa_id,)).rowcount


# ---------------------------------------------------------------- control de acceso del panel
# ---------------------------------------------------------------- consultas del panel
def preguntas_sin_respuesta(empresa_id: int, desde=None, hasta=None, limite: int = 30) -> dict:
    """Lo que los clientes preguntaron y el asistente no supo contestar (producto no encontrado o fuera de tema).
    Sirve para saber qué productos agregar al catálogo. Agrupa las preguntas repetidas."""
    import base
    import unicodedata
    d, h = base.rango_fechas(desde, hasta)
    donde, params = ["c.empresa_id = ?", "(m.texto LIKE 'No encontré productos%' OR m.texto LIKE 'Eso no lo tengo en mi información%')"], [empresa_id]
    if d:
        donde.append("substr(m.creado, 1, 10) >= ?"); params.append(d)
    if h:
        donde.append("substr(m.creado, 1, 10) <= ?"); params.append(h)
    with closing(_con()) as con:
        filas = con.execute(
            "SELECT q.texto AS pregunta, m.texto AS respuesta, m.creado AS creado, c.canal AS canal "
            "FROM mensajes m JOIN conversaciones c ON c.id = m.conversacion_id "
            "JOIN mensajes q ON q.conversacion_id = m.conversacion_id AND q.id = m.id - 1 AND q.rol = 'cliente' "
            "WHERE " + " AND ".join(donde) + " ORDER BY m.id DESC LIMIT 2000", params).fetchall()
    grupos = {}
    for f in filas:
        clave = "".join(ch for ch in unicodedata.normalize("NFKD", f["pregunta"].lower().strip()) if not unicodedata.combining(ch))
        g = grupos.setdefault(clave, {"pregunta": f["pregunta"].strip()[:200], "veces": 0, "ultima": f["creado"],
                                      "tipo": "fuera_de_tema" if f["respuesta"].startswith("Eso no lo tengo") else "producto_no_encontrado"})
        g["veces"] += 1
    items = sorted(grupos.values(), key=lambda g: (-g["veces"], g["ultima"]))[:_limite(limite, 100)]
    return {"total": len(filas), "distintas": len(grupos), "items": items}


def _limite(valor: int, maximo: int = 500) -> int:
    return max(1, min(int(valor), maximo))


def resumen(total_productos: int, empresa_id: int = 1) -> dict:
    hoy = datetime.now().strftime("%Y-%m-%d")
    dias = [(datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d") for n in range(6, -1, -1)]
    with closing(_con()) as con:
        def uno(sql, *args):
            return con.execute(sql, args).fetchone()[0]

        por_dia = {}
        for clave, sql in (
            ("conversaciones", "SELECT substr(creada,1,10) d, COUNT(*) c FROM conversaciones WHERE empresa_id=? GROUP BY d"),
            ("cotizaciones", "SELECT substr(creada,1,10) d, COUNT(*) c FROM cotizaciones WHERE empresa_id=? GROUP BY d"),
            ("pedidos", "SELECT substr(creado,1,10) d, COUNT(*) c FROM pedidos WHERE empresa_id=? GROUP BY d"),
        ):
            m = {f["d"]: f["c"] for f in con.execute(sql, (empresa_id,)).fetchall()}
            por_dia[clave] = [m.get(d, 0) for d in dias]
        estados = {f["estado"]: f["c"] for f in con.execute("SELECT estado, COUNT(*) c FROM pedidos WHERE archivado=0 AND empresa_id=? GROUP BY estado", (empresa_id,)).fetchall()}
        return {
            "productos_catalogo": total_productos,
            "conversaciones": {"total": uno("SELECT COUNT(*) FROM conversaciones WHERE empresa_id=?", empresa_id), "hoy": uno("SELECT COUNT(*) FROM conversaciones WHERE empresa_id=? AND substr(creada,1,10)=?", empresa_id, hoy)},
            "mensajes_cliente": uno("SELECT COUNT(*) FROM mensajes m JOIN conversaciones c ON c.id=m.conversacion_id WHERE c.empresa_id=? AND m.rol='cliente'", empresa_id),
            "cotizaciones": {
                "total": uno("SELECT COUNT(*) FROM cotizaciones WHERE empresa_id=?", empresa_id),
                "hoy": uno("SELECT COUNT(*) FROM cotizaciones WHERE empresa_id=? AND substr(creada,1,10)=?", empresa_id, hoy),
                "monto_total": uno("SELECT COALESCE(SUM(total),0) FROM cotizaciones WHERE empresa_id=?", empresa_id),
            },
            "pedidos": {
                "total": uno("SELECT COUNT(*) FROM pedidos WHERE empresa_id=?", empresa_id),
                "hoy": uno("SELECT COUNT(*) FROM pedidos WHERE empresa_id=? AND substr(creado,1,10)=?", empresa_id, hoy),
                "por_estado": [{"estado": ESTADOS_PEDIDO[i], "cantidad": estados.get(i, 0)} for i in range(4)],
            },
            "dias": dias,
            "por_dia": por_dia,
        }


def resumen_admin() -> dict:
    """Cifras para el panel del administrador: solicitudes del formulario de contacto."""
    hoy = datetime.now().strftime("%Y-%m-%d")
    dias = [(datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d") for n in range(6, -1, -1)]
    with closing(_con()) as con:
        por_interes = {f["solucion"]: f["c"] for f in con.execute("SELECT solucion, COUNT(*) c FROM solicitudes GROUP BY solucion").fetchall()}
        por_dia = {f["d"]: f["c"] for f in con.execute("SELECT substr(creada,1,10) d, COUNT(*) c FROM solicitudes GROUP BY d").fetchall()}
        total = con.execute("SELECT COUNT(*) FROM solicitudes").fetchone()[0]
        hoy_n = con.execute("SELECT COUNT(*) FROM solicitudes WHERE substr(creada,1,10)=?", (hoy,)).fetchone()[0]
        sin_correo = con.execute("SELECT COUNT(*) FROM solicitudes WHERE correo_estado NOT IN ('enviado')").fetchone()[0]
    return {
        "solicitudes": {"total": total, "hoy": hoy_n, "sin_aviso_por_correo": sin_correo},
        "por_interes": [{"id": k, "nombre": SOLUCIONES[k], "cantidad": por_interes.get(k, 0)} for k in SOLUCIONES],
        "dias": dias,
        "por_dia": [por_dia.get(d, 0) for d in dias],
    }


def pdf_disponible(archivo) -> bool:
    """El PDF se borra pasado el tiempo configurado (cotizacion_dias); la cotización en sí queda guardada."""
    return bool(archivo) and os.path.isfile(os.path.join(base.BASE_DIR, "cotizaciones", os.path.basename(str(archivo))))


def listar_cotizaciones(limite: int, empresa_id: int = 1) -> list:
    with closing(_con()) as con:
        filas = con.execute("SELECT * FROM cotizaciones WHERE empresa_id=? ORDER BY id DESC LIMIT ?", (empresa_id, _limite(limite))).fetchall()
    return [
        {"id": f["id"], "canal": f["canal"], "archivo": f["archivo"], "pdf_disponible": pdf_disponible(f["archivo"]), "n_items": f["n_items"], "total": f["total"],
         "items": json.loads(f["items_json"]), "creada": f["creada"], "correo_estado": f["correo_estado"],
         "seguimiento_estado": f["seguimiento_estado"]}
        for f in filas
    ]


def listar_pedidos_todos(limite: int, empresa_id: int = 1) -> list:
    with closing(_con()) as con:
        filas = con.execute("SELECT * FROM pedidos WHERE empresa_id=? ORDER BY numero DESC LIMIT ?", (empresa_id, _limite(limite))).fetchall()
    return [_pedido_dict(f) for f in filas]


def listar_conversaciones(limite: int, empresa_id: int = 1) -> list:
    with closing(_con()) as con:
        filas = con.execute(
            "SELECT c.*, (SELECT COUNT(*) FROM mensajes m WHERE m.conversacion_id = c.id) n_mensajes, "
            "(SELECT texto FROM mensajes m WHERE m.conversacion_id = c.id AND m.rol='cliente' ORDER BY m.id DESC LIMIT 1) ultimo "
            "FROM conversaciones c WHERE c.empresa_id = ? ORDER BY c.actualizada DESC, c.id DESC LIMIT ?",
            (empresa_id, _limite(limite)),
        ).fetchall()
    return [
        {"id": f["id"], "canal": f["canal"], "sesion": f["sesion"], "creada": f["creada"], "actualizada": f["actualizada"],
         "n_mensajes": f["n_mensajes"], "ultimo_mensaje": f["ultimo"]}
        for f in filas
    ]


def detalle_conversacion(conv_id: int, empresa_id: int = 1) -> dict:
    with closing(_con()) as con:
        c = con.execute("SELECT * FROM conversaciones WHERE id = ? AND empresa_id = ?", (conv_id, empresa_id)).fetchone()
        if not c:
            raise HTTPException(status_code=404, detail="Conversación no encontrada")
        ms = con.execute("SELECT rol, texto, creado FROM mensajes WHERE conversacion_id = ? ORDER BY id", (conv_id,)).fetchall()
    return {"id": c["id"], "canal": c["canal"], "sesion": c["sesion"], "creada": c["creada"], "actualizada": c["actualizada"],
            "mensajes": [{"rol": m["rol"], "texto": m["texto"], "creado": m["creado"]} for m in ms]}


def info_canales(config: dict, n_sinonimos: int) -> dict:
    with closing(_con()) as con:
        def fila(sql, *a):
            return con.execute(sql, a).fetchone()
        web = fila("SELECT COUNT(*) c, MAX(actualizada) u FROM conversaciones WHERE canal='web'")
        web_cot = fila("SELECT COUNT(*) c FROM cotizaciones WHERE canal='web'")["c"]
        totem = fila("SELECT COUNT(*) c, MAX(actualizado) u FROM pedidos")
    return {
        "canales": [
            {"id": "whatsapp", "nombre": "WhatsApp (API Webhook)", "estado": "en_desarrollo", "ruta": "/whatsapp",
             "detalle": "Aún no está implementado: la ruta /whatsapp solo muestra una página \"Próximamente\".",
             "metricas": []},
            {"id": "web", "nombre": "Chatbot web incrustable", "estado": "operativo", "ruta": "/chatbot",
             "detalle": "Responde en /api/chat y se incrusta con widget.js.",
             "metricas": [{"nombre": "Conversaciones", "valor": web["c"]}, {"nombre": "Cotizaciones", "valor": web_cot}],
             "ultima_actividad": web["u"]},
            {"id": "totem", "nombre": "Tótem de autoatención", "estado": "demo", "ruta": "/totem", "ruta_extra": "/bodega",
             "detalle": "Los pedidos se guardan en el servidor. Usa un catálogo de ejemplo (16 productos ficticios), no el catálogo real.",
             "metricas": [{"nombre": "Pedidos", "valor": totem["c"]}],
             "ultima_actividad": totem["u"]},
        ],
        "configuracion": {
            "nombre_empresa": config.get("nombre_empresa"),
            "moneda": config.get("moneda"),
            "origenes_permitidos": config.get("origenes_permitidos"),
            "grupos_de_sinonimos": n_sinonimos,
            "correo_de_avisos": "configurado" if correo_configurado() else "no configurado (las solicitudes solo se guardan)",
            "acceso_panel": "usuario y contraseña (roles: admin y cliente)",
        },
    }


# ---------------------------------------------------------------- registro de rutas en la app
def registrar_rutas(app, catalogo_fn, config: dict, n_sinonimos_fn):
    """Agrega las rutas de pedidos (tótem) y del panel. catalogo_fn() devuelve la lista del catálogo real."""

    # --- públicas: las usan el tótem y el panel de bodega
    @app.post("/api/contacto")
    def api_contacto(data: ContactoEntrada, request: Request):
        if data.sitio_web.strip():            # un robot rellenó el campo trampa: se responde "ok" sin guardar
            return {"ok": True}
        ip = request.client.host if request.client else "?"
        if not data.acepta_privacidad:
            raise HTTPException(status_code=422, detail="Para enviar el formulario debes aceptar el aviso de privacidad.")
        if not _permitir_envio(ip):
            raise HTTPException(status_code=429, detail="Demasiadas solicitudes. Inténtalo más tarde.")
        guardar_solicitud(data)
        return {"ok": True}

    @app.post("/api/pedidos")
    def api_crear_pedido(data: PedidoEntrada, request: Request):
        """El tótem crea pedidos sin sesión (con límite de frecuencia). Devuelve la clave secreta del pedido."""
        limitar_http("pedido:" + base.ip_cliente(request), MAX_PEDIDOS_TOTEM, VENTANA_SEG)
        import empresas
        emp = empresas.id_por_codigo(request.query_params.get("empresa", "pits"))
        if emp is None:
            raise HTTPException(status_code=404, detail="Empresa no encontrada.")
        return crear_pedido(data, emp)

    @app.post("/api/pedidos/consulta")
    def api_consultar_pedido(data: ConsultaPedidoEntrada, request: Request):
        """El tótem consulta solo SU pedido (número + clave). No hay forma de listar los demás."""
        limitar_http("consulta:" + base.ip_cliente(request), 240, 60)
        return consultar_pedido(data.numero, data.token)

    # (listar pedidos, cambiar su estado y reiniciar el tablero exigen sesión y permiso: están en rutas_panel.py)

    # --- sesión (inicio de sesión, cierre, quién soy, cambio de contraseña)
    auth.registrar_rutas(app)

    # --- panel del CLIENTE: el negocio que contrató la plataforma (también lo puede abrir el administrador)
    CLIENTE = ("cliente", "admin")

    def empresa_de(request, u) -> int:
        """Cada empresa ve solo sus datos. El administrador general NO ve la operación interna de las empresas (privacidad)."""
        if u["rol"] == "admin":
            raise HTTPException(status_code=403, detail="El administrador general no accede a los datos internos de las empresas.")
        return u.get("empresa_id") or 1

    @app.get("/api/cliente/resumen")
    def api_cliente_resumen(request: Request):
        emp = empresa_de(request, auth.exigir_rol(request, *CLIENTE))
        return resumen(len(catalogo_fn(emp)), emp)

    @app.get("/api/cliente/cotizaciones")
    def api_cliente_cotizaciones(request: Request, limite: int = 100):
        emp = empresa_de(request, auth.exigir_rol(request, *CLIENTE))
        return {"cotizaciones": listar_cotizaciones(limite, emp)}

    @app.get("/api/cliente/pedidos")
    def api_cliente_pedidos(request: Request, limite: int = 100):
        emp = empresa_de(request, auth.exigir_rol(request, *CLIENTE))
        return {"pedidos": listar_pedidos_todos(limite, emp)}

    @app.get("/api/cliente/conversaciones")
    def api_cliente_conversaciones(request: Request, limite: int = 100):
        emp = empresa_de(request, auth.exigir_rol(request, *CLIENTE))
        return {"conversaciones": listar_conversaciones(limite, emp)}

    @app.get("/api/cliente/conversaciones/{conv_id}")
    def api_cliente_conversacion(conv_id: int, request: Request):
        emp = empresa_de(request, auth.exigir_rol(request, *CLIENTE))
        return detalle_conversacion(conv_id, emp)

    @app.get("/api/cliente/catalogo")
    def api_cliente_catalogo(request: Request, q: str = "", limite: int = 50):
        emp = empresa_de(request, auth.exigir_rol(request, *CLIENTE))
        q = q.strip().lower()[:80]
        items = catalogo_fn(emp)
        if q:
            items = [p for p in items if q in p["nombre"].lower()]
        return {"total": len(items),
                "productos": [{"id": p["id"], "nombre": p["nombre"], "precio": p["precio"]} for p in items[:_limite(limite)]]}

    # --- panel del ADMINISTRADOR: quien ofrece el servicio
    @app.get("/api/admin/resumen")
    def api_admin_resumen(request: Request):
        auth.exigir_rol(request, "admin")
        return resumen_admin()

    @app.get("/api/admin/solicitudes")
    def api_admin_solicitudes(request: Request, interes: str = "", limite: int = 200):
        auth.exigir_rol(request, "admin")
        return {"solicitudes": listar_solicitudes(limite, interes)}

    @app.get("/api/admin/canales")
    def api_admin_canales(request: Request):
        auth.exigir_rol(request, "admin")
        return info_canales(config, n_sinonimos_fn())
