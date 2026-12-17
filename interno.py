"""
Asistente interno: un chat dentro del panel ERP, solo para trabajadores con sesión iniciada.

Qué hace
  - Consulta: stock y precio de un producto, resumen del día, alertas, más vendidos y estado de la caja.
  - Ayuda: explica cómo hacer las tareas del sistema, paso a paso.
  - Acciones: ajustar stock, sumar unidades, definir el stock mínimo, vender (varios productos a la vez), anular una venta, abrir y cerrar la caja.
    Antes de cambiar algo siempre muestra un resumen y espera la confirmación del trabajador.
  - Preguntas por fecha y por persona: «¿cuánto vendimos ayer?», «ventas de la semana», «¿quién vendió más este mes?».
  - Recuerda el último producto de la conversación («agrega 5» sin repetir el nombre) y anota lo que no entendió para poder mejorar.

Seguridad (la misma que el resto del panel)
  - Cada respuesta se limita a lo que el rol del trabajador ya puede ver o hacer en el ERP: sin el permiso, no hay dato ni acción.
  - Solo ve y modifica datos de su propia empresa.
  - Las acciones se ejecutan con las mismas funciones del ERP (stock, ventas, caja), así que dejan movimientos y auditoría a nombre del trabajador.
  - Una acción pendiente es de una sola persona, vence a los 5 minutos y se vuelve a revisar el permiso al confirmarla.
  - No usa servicios externos ni inteligencia artificial de terceros: reconoce frases en español con reglas simples.
"""
import difflib
import re
import secrets
import threading
import time
from datetime import datetime, timedelta

import base
import erp
import tienda
from base import ErrorNegocio, plegar, transaccion, lectura

VIGENCIA_SEG = 300
MAX_PENDIENTES = 500
_PENDIENTES = {}                 # token -> {uid, emp, accion, datos, vence}
_LOCK = threading.Lock()

_PALABRAS_VACIAS = set(
    "cuanto cuantos cuanta cuantas queda quedan stock precio precios cuesta cuestan vale valen hay tienes tenemos tiene de del la el los las "
    "un una unos unas unidad unidades que cual cuales es son me dices dime dame muestrame muestra busca buscar producto productos por favor "
    "en bodega inventario disponible disponibles ver quiero necesito saber si y o a para con lo al se tengo puedes puedo podria podrias agregar agrega sumar ingresar ajustar abrir cerrar vender vende "
    "hacer registrar mostrar mostrarme gustaria".split())

_VOCABULARIO = sorted(set("""
    caja abrir abre abrimos cerrar cierra ajusta ajustar agrega agregar suma sumar ingresa ingresar vende vender vendi venta ventas stock precio
    agotado agotados agotada resumen vendidos vendido alertas alerta como donde ayuda reporte reportes exportar excel compra compras proveedor
    inventario producto productos trabajador trabajadores usuario usuarios cuanto queda quedan contrasena hola buenas descargar imprimir
    efectivo debito credito transferencia unidades unidad ayer semana quien vendio vendieron minimo anula anular ultimos pasado pasada docena facturamos vendimos pedidos pedido tienda listo retirado entregado""".split()))


def _corregir(t: str) -> str:
    """Corrige faltas de ortografía de las palabras del sistema («cajaa», «abrri»…). Los nombres de productos no se tocan."""
    salida = []
    for w in t.split():
        if len(w) >= 4 and w.isalpha() and w not in _VOCABULARIO:
            cerca = difflib.get_close_matches(w, _VOCABULARIO, n=1, cutoff=0.84)
            if cerca:
                w = cerca[0]
        salida.append(w)
    return " ".join(salida)


_NUMEROS = {"dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "once": 11, "doce": 12,
            "quince": 15, "veinte": 20, "treinta": 30}
_ANTES_DE_UNO = {"vende", "vender", "agrega", "agregar", "suma", "sumar", "ingresa", "ingresar", "y", "mas", "recibi", "recibimos", "llego"}
_NO_ES_CANTIDAD = {"venta", "caja", "compra", "usuario", "trabajador", "producto", "cosa", "reporte", "vez"}


def _numeros(t: str) -> str:
    """«vende dos cera y una microfibra» → «vende 2 cera y 1 microfibra»; «una docena» → 12."""
    t = re.sub(r"\bmedia docena\b", "6", t)
    t = re.sub(r"\b(?:una |1 )?docena\b", "12", t)
    palabras = t.split()
    for i, w in enumerate(palabras):
        if w in _NUMEROS:
            palabras[i] = str(_NUMEROS[w])
        elif w in ("un", "uno", "una") and i > 0 and palabras[i - 1] in _ANTES_DE_UNO and (i + 1 >= len(palabras) or palabras[i + 1] not in _NO_ES_CANTIDAD):
            palabras[i] = "1"
    return " ".join(palabras)


_CONTEXTO = {}                   # uid -> último producto del que se habló (para «agrega 5» sin repetir el nombre)
_ESPERA = {}                     # uid -> monto que el asistente está esperando para abrir o cerrar la caja
_CATALOGO = {}                   # empresa -> (vence, palabras de los nombres) para corregir errores de tipeo en productos


def _recordar(c, p):
    with _LOCK:
        _CONTEXTO[c.u["id"]] = {"emp": c.emp, "pid": p["id"], "vence": time.time() + 600}
        if len(_CONTEXTO) > 2000:
            for k in [k for k, v in _CONTEXTO.items() if v["vence"] < time.time()]:
                del _CONTEXTO[k]


def _esperar_monto(c, accion: str):
    with _LOCK:
        _ESPERA[c.u["id"]] = {"emp": c.emp, "accion": accion, "vence": time.time() + 300}


def _monto_esperado(c):
    with _LOCK:
        x = _ESPERA.pop(c.u["id"], None)
    return x["accion"] if x and x["emp"] == c.emp and x["vence"] >= time.time() else None


def _ultimo(c):
    with _LOCK:
        x = _CONTEXTO.get(c.u["id"])
    if not x or x["emp"] != c.emp or x["vence"] < time.time():
        return None
    try:
        p = erp.obtener_producto(c.emp, x["pid"])
    except ErrorNegocio:
        return None
    return p if p.get("estado") == "activo" else None


def _palabras_catalogo(c) -> list:
    ahora = time.time()
    hit = _CATALOGO.get(c.emp)
    if hit and hit[0] > ahora:
        return hit[1]
    palabras = sorted({w for p in erp.catalogo_para_chatbot(c.emp) for w in re.findall(r"[a-z0-9]{4,}", p["nombre_n"])})
    _CATALOGO[c.emp] = (ahora + 120, palabras)
    return palabras


def _corregir_producto(c, texto: str) -> str:
    """«shmpoo» → «shampoo»: cambia cada palabra que no existe en el catálogo por la más parecida que sí."""
    vocab = _palabras_catalogo(c)
    salida = []
    for w in texto.split():
        if len(w) >= 4 and w.isalpha() and not any(v.startswith(w) for v in vocab):
            cerca = difflib.get_close_matches(w, vocab, n=1, cutoff=0.78)
            if cerca:
                w = cerca[0]
        salida.append(w)
    return " ".join(salida)


_SALUDOS = {"hola", "buenas", "buenos dias", "buenas tardes", "buenas noches", "hey", "ayuda", "ayudame", "menu", "opciones"}

_AYUDA = [
    (("excel de caja", "pdf de caja", "csv de caja", "exportar caja", "descargar caja", "cierre de caja en", "caja en excel", "caja en pdf", "caja en csv"), "caja.ver",
     "Para bajar un cierre de caja puedes pedírmelo aquí mismo: «exporta el cierre de caja en Excel», «cierre de ayer en PDF» o «cierre del 12/12 en CSV». "
     "También está en «Caja»: cada cierre anterior tiene botones para descargarlo en Excel, CSV o PDF."),
    (("reporte", "reportes", "exportar", "excel", "pdf", "csv", "informe", "descargar"), "reportes.ver",
     "Para un reporte: «Reportes», elige las fechas y toca «Generar reporte». Cada tabla se puede bajar en Excel, CSV o PDF. "
     "En «Inventario» y «Ventas» también hay botones para exportar la lista. Los indicadores se comparan con el período anterior de la misma duración."),
    (("vender", "venta", "boleta", "cobrar", "registrar una venta"), "ventas.crear",
     "Para registrar una venta: entra a «Ventas» → «Nueva venta», busca el producto y toca «Agregar» (o presiona Enter). "
     "Elige el método de pago y toca «Confirmar venta». La caja tiene que estar abierta. Al terminar puedes imprimir el comprobante."),
    (("anular venta", "anular una venta", "devolucion", "devolver", "me equivoque en una venta"), "ventas.anular",
     "Para anular una venta: «Ventas» → abre la venta con «Ver» → «Anular venta» e indica el motivo. El stock de los productos vuelve al inventario."),
    (("compra", "proveedor", "comprar mercaderia", "llego mercaderia", "recibir mercaderia"), "compras.gestionar",
     "Para registrar una compra a un proveedor: «Compras» → «+ Nueva compra», elige el proveedor, agrega los productos con cantidad y costo, y toca «Registrar compra». "
     "El stock sube solo. Si el proveedor no existe, créalo antes con «+ Nuevo proveedor»."),
    (("ajustar", "ajuste", "contar", "conteo", "stock real", "corregir stock", "corrijo el stock", "corregir el stock"), "inventario.ajustar",
     "Para corregir el stock: «Inventario», busca el producto y usa «Ajuste» con la cantidad real que contaste. Pide un motivo y queda registrado quién lo hizo. "
     "También puedes escribirme, por ejemplo: «ajusta el stock de cera premium a 15»."),
    (("entrada", "ingresar stock", "sumar stock", "agregar stock"), "inventario.mover",
     "Para sumar unidades al inventario: «Inventario» → «Entrada» en el producto. Si viene de un proveedor, mejor usa «Compras», que además deja el costo. "
     "También puedes escribirme: «agrega 5 de shampoo neutro»."),
    (("abrir caja", "cerrar caja", "caja", "arqueo", "cierre"), "caja.operar",
     "Caja: en «Caja» usa «Abrir caja» con el dinero inicial al comenzar el día. Al terminar, cuenta el efectivo y toca «Cerrar caja» con el monto real; el sistema muestra si sobra o falta. "
     "También puedes escribirme: «abre la caja con 20000»."),
    (("producto nuevo", "crear producto", "nuevo producto", "agregar producto", "editar producto", "catalogo"), "catalogo.editar",
     "Para crear un producto: «Catálogo» → «+ Nuevo producto». Completa nombre, precio y, si quieres que el chatbot recomiende por auto, la «Compatibilidad vehicular». "
     "Para cambiar uno existente usa «Editar»."),
    (("trabajador", "trabajadores", "usuario", "usuarios", "empleado", "vendedor nuevo", "dar acceso", "crear cuenta"), "usuarios.gestionar",
     "Para agregar a un trabajador: «Usuarios» → «+ Nuevo usuario». Elige su rol (vendedor, atención…) y el sistema le crea una contraseña temporal que cambia al entrar. "
     "Solo lo puede hacer quien administra la empresa."),
    (("contrasena", "clave", "password", "cambiar mi clave"), None,
     "Para cambiar tu contraseña: toca tu nombre arriba a la derecha y elige «Cambiar contraseña»."),
]


def _anotar_no_entendido(c, mensaje: str):
    """Guarda la frase que el asistente no entendió, para que el administrador vea qué le falta aprender. Nunca interrumpe la respuesta."""
    try:
        with transaccion() as cx:
            cx.execute("INSERT INTO asistente_no_entendido (empresa_id, usuario_id, usuario, mensaje, creado) VALUES (?,?,?,?,?)",
                       (c.emp, c.u.get("id"), str(c.u.get("usuario") or "")[:60], mensaje[:200], base.ahora_iso()))
    except Exception:
        pass


def no_entendidos(empresa_id: int, limite: int = 30) -> list:
    """Frases que el asistente interno no entendió, agrupadas y de la más repetida a la menos."""
    with lectura() as cx:
        filas = cx.execute("SELECT mensaje, creado FROM asistente_no_entendido WHERE empresa_id=? ORDER BY id DESC LIMIT 500", (empresa_id,)).fetchall()
    grupos = {}
    for f in filas:
        k = re.sub(r"\s+", " ", plegar(f["mensaje"])).strip(" ¿?¡!.")
        g = grupos.setdefault(k, {"frase": f["mensaje"], "veces": 0, "ultima": f["creado"]})
        g["veces"] += 1
    return sorted(grupos.values(), key=lambda g: (-g["veces"], g["ultima"]), reverse=False)[:limite]


_SECCION_DE = {   # permiso -> (sección del panel, texto del botón) para llevar al trabajador directo a donde se hace la tarea
    "ventas.crear": ("ventas", "Abrir Ventas"), "ventas.anular": ("ventas", "Abrir Ventas"), "compras.gestionar": ("compras", "Abrir Compras"),
    "inventario.ajustar": ("inventario", "Abrir Inventario"), "inventario.mover": ("inventario", "Abrir Inventario"),
    "caja.operar": ("caja", "Abrir Caja"), "caja.ver": ("caja", "Abrir Caja"), "reportes.ver": ("reportes", "Abrir Reportes"),
    "catalogo.editar": ("catalogo", "Abrir Catálogo"), "usuarios.gestionar": ("usuarios", "Abrir Usuarios"),
}

# ---------------------------------------------------------------- utilidades
def _pesos(n) -> str:
    return erp._pesos(int(n or 0))


def _tiene(c, permiso: str) -> bool:
    return permiso in c.perms


def _sin_permiso(accion: str) -> dict:
    return _r(f"Tu usuario no tiene permiso para {accion}. Si lo necesitas, pídeselo a quien administra tu empresa.")


def _r(texto: str, **extra) -> dict:
    d = {"respuesta": texto, "tarjetas": [], "opciones": [], "confirmar": None, "sugerencias": []}
    d.update(extra)
    return d


def _monto(texto: str):
    m = re.search(r"\$?\s*(\d[\d\.,]*)", texto or "")
    if not m:
        return None
    limpio = re.sub(r"[^\d]", "", m.group(1))
    return int(limpio) if limpio else None


def _sugerencias(c) -> list:
    s = []
    if _tiene(c, "inventario.ver"):
        s += ["¿Qué productos están agotados?"]
    if _tiene(c, "ventas.ver"):
        s += ["Resumen de hoy", "Más vendidos"]
    if _tiene(c, "caja.ver"):
        s += ["¿Cómo está la caja?"]
    s += ["¿Qué puedes hacer?"]
    return s[:5]


def _guardar(c, accion: str, datos: dict) -> str:
    token = secrets.token_urlsafe(12)
    ahora = time.time()
    with _LOCK:
        for k in [k for k, v in _PENDIENTES.items() if v["vence"] < ahora]:
            del _PENDIENTES[k]
        if len(_PENDIENTES) >= MAX_PENDIENTES:
            del _PENDIENTES[min(_PENDIENTES, key=lambda k: _PENDIENTES[k]["vence"])]
        for k in [k for k, v in _PENDIENTES.items() if v["uid"] == c.u["id"]]:     # una sola acción pendiente por persona
            del _PENDIENTES[k]
        _PENDIENTES[token] = {"uid": c.u["id"], "emp": c.emp, "accion": accion, "datos": datos, "vence": ahora + VIGENCIA_SEG}
    return token


def _pedir_confirmacion(c, accion: str, datos: dict, resumen: str) -> dict:
    token = _guardar(c, accion, datos)
    return _r(resumen, confirmar={"token": token, "resumen": resumen})


# ---------------------------------------------------------------- productos
def _buscar(c, texto: str) -> list:
    t = (texto or "").strip()
    m = re.fullmatch(r"#(\d+)", t)
    if m:
        try:
            p = erp.obtener_producto(c.emp, int(m.group(1)))
        except ErrorNegocio:
            return []
        return [p] if p.get("estado") == "activo" else []
    encontrados = erp.buscar_para_venta(c.emp, t, limite=8)
    if not encontrados and t:
        corregido = _corregir_producto(c, t)
        if corregido != t:
            encontrados = erp.buscar_para_venta(c.emp, corregido, limite=8)
    return encontrados


def _elegir(c, texto: str, mensaje_plegado: str, span: tuple, accion_txt: str):
    """Devuelve (producto, None) si hay uno solo, o (None, respuesta) con las opciones o el error."""
    texto = (texto or "").strip(" .,:;?!«»\"'")
    if not texto:
        return None, _r(f"¿De qué producto? Escríbelo así: «{accion_txt}».")
    encontrados = _buscar(c, texto)
    if not encontrados:
        return None, _r(f"No encontré ningún producto que coincida con «{texto}». Prueba con otra palabra, por ejemplo la marca o el tipo.")
    exactos = [p for p in encontrados if plegar(p["nombre"]) == plegar(texto)]
    if len(exactos) == 1:
        _recordar(c, exactos[0])
        return exactos[0], None
    if len(encontrados) == 1:
        _recordar(c, encontrados[0])
        return encontrados[0], None
    opciones = []
    for p in encontrados[:6]:
        nuevo = mensaje_plegado[:span[0]] + f"#{p['id']}" + mensaje_plegado[span[1]:]
        opciones.append({"texto": f"{p['nombre']} — {_pesos(p['precio'])}", "mensaje": nuevo, "etiqueta": p["nombre"]})
    cuantos = f"{len(encontrados)} productos" if len(encontrados) < 8 else "varios productos"
    return None, _r(f"Encontré {cuantos} con ese nombre. ¿Cuál de estos?", opciones=opciones)


def _stock_txt(p) -> str:
    if not p.get("stock_inicializado"):
        return "stock sin inicializar"
    n = p["stock"]
    if n == 0:
        return "agotado"
    return f"{n} unidad(es)" + (" (stock bajo)" if p.get("estado_stock") == "bajo" else "")


def _tarjeta(c, p) -> dict:
    det = [_pesos(p["precio"])]
    if _tiene(c, "inventario.ver"):
        det.append(_stock_txt(p))
        if p.get("ubicacion"):
            det.append("ubicación " + p["ubicacion"])
    acciones = []                                        # botones de la tarjeta: solo lo que el rol puede hacer
    if _tiene(c, "inventario.mover"):
        acciones.append({"tipo": "entrada", "etiqueta": "Sumar"})
    if _tiene(c, "inventario.ajustar"):
        acciones.append({"tipo": "ajuste", "etiqueta": "Ajustar"})
    if _tiene(c, "ventas.crear"):
        acciones.append({"tipo": "venta", "etiqueta": "Vender"})
    return {"id": p["id"], "nombre": p["nombre"], "detalle": " · ".join(det), "acciones": acciones}


def _coincide(p, palabras) -> bool:
    """Evita respuestas sin sentido: cada palabra buscada debe empezar alguna palabra del nombre, la marca, la categoría o el código."""
    propias = re.findall(r"[a-z0-9]+", plegar(" ".join(str(p.get(k) or "") for k in ("nombre", "marca", "categoria", "codigo"))))
    return all(any(x.startswith(w) for x in propias) for w in palabras)


def _consulta_producto(c, texto: str):
    if not (_tiene(c, "catalogo.ver") or _tiene(c, "inventario.ver")):
        return _sin_permiso("consultar productos")
    palabras = [w for w in re.findall(r"[a-z0-9#]+", texto) if w not in _PALABRAS_VACIAS]
    if not palabras:
        return None
    encontrados = _buscar(c, " ".join(palabras))
    if not texto.startswith("#"):
        corregidas = _corregir_producto(c, " ".join(palabras)).split()
        encontrados = [p for p in encontrados if _coincide(p, palabras) or _coincide(p, corregidas)]
    if not encontrados:
        return None
    if len(encontrados) == 1:
        p = encontrados[0]
        _recordar(c, p)
        return _r(f"{p['nombre']}: {_pesos(p['precio'])}" + (f", {_stock_txt(p)}." if _tiene(c, "inventario.ver") else "."), tarjetas=[_tarjeta(c, p)])
    return _r(f"Encontré {len(encontrados)} productos:", tarjetas=[_tarjeta(c, p) for p in encontrados[:8]])


# ---------------------------------------------------------------- consultas del negocio
def _resumen(c):
    if not _tiene(c, "ventas.ver"):
        return _sin_permiso("ver las ventas")
    hoy = base.hoy()
    r = erp.listar_ventas(c.emp, {"desde": hoy, "hasta": hoy, "estado": "completada", "por_pagina": 200})
    total = sum(v["total"] for v in r["items"])
    partes = [f"Hoy llevas {r['total']} venta(s) por {_pesos(total)}."]
    if r["total"] > 200:
        partes[0] = f"Hoy llevas {r['total']} ventas (el monto cubre las últimas 200)."
    if _tiene(c, "caja.ver"):
        partes.append("La caja está " + ("abierta." if erp.caja_actual(c.emp)["abierta"] else "cerrada."))
    if _tiene(c, "inventario.ver"):
        a = erp.alertas_stock(c.emp)
        if a["agotados"] or a["bajos"]:
            partes.append(f"Alertas de stock: {len(a['agotados'])} agotado(s) y {len(a['bajos'])} con stock bajo.")
        else:
            partes.append("No hay alertas de stock.")
    return _r(" ".join(partes))


def _periodo(t: str):
    """Reconoce «ayer», «esta semana», «el mes pasado», «últimos 15 días»… Devuelve (desde, hasta, título) o None."""
    hoy = base.ahora().replace(hour=0, minute=0, second=0, microsecond=0)
    f = lambda d: d.strftime("%Y-%m-%d")      # noqa: E731
    m = re.search(r"\bultimos?\s+(\d{1,3})\s+dias\b", t)
    if m:
        n = max(1, min(int(m.group(1)), 365))
        return f(hoy - timedelta(days=n - 1)), f(hoy), f"los últimos {n} días"
    if re.search(r"\banteayer\b", t):
        d = hoy - timedelta(days=2)
        return f(d), f(d), "anteayer"
    if re.search(r"\bayer\b", t):
        d = hoy - timedelta(days=1)
        return f(d), f(d), "ayer"
    if re.search(r"\bsemana pasada\b", t):
        lunes = hoy - timedelta(days=hoy.weekday() + 7)
        return f(lunes), f(lunes + timedelta(days=6)), "la semana pasada"
    if re.search(r"\bmes pasado\b", t):
        fin = hoy.replace(day=1) - timedelta(days=1)
        return f(fin.replace(day=1)), f(fin), "el mes pasado"
    if re.search(r"\best[ae] semana\b|\bsemana\b", t):
        return f(hoy - timedelta(days=hoy.weekday())), f(hoy), "esta semana"
    if re.search(r"\best[ae] mes\b|\bmes\b", t):
        return f(hoy.replace(day=1)), f(hoy), "este mes"
    if re.search(r"\bhoy\b", t):
        return f(hoy), f(hoy), "hoy"
    return None


def _var(actual, anterior) -> str:
    if not anterior:
        return ""
    pct = round((actual - anterior) * 100 / anterior)
    return f" ({'+' if pct > 0 else ''}{pct}% frente al período anterior)" if pct else " (igual que el período anterior)"


def _ventas_periodo(c, t: str, per):
    if not _tiene(c, "ventas.ver"):
        return _sin_permiso("ver las ventas")
    import reportes
    desde, hasta, titulo = per if per else _periodo("hoy")
    v = reportes.generar([c.emp], {"desde": desde, "hasta": hasta, "granularidad": "dia"}, {"ventas"}).get("ventas") or {}
    res = v.get("resumen") or {}
    vendedores = [x for x in (v.get("por_vendedor") or []) if x.get("vendedor")]
    if re.search(r"\bquien\b.*\bvend", t):
        if not vendedores:
            return _r(f"No hay ventas registradas {titulo}.")
        top = vendedores[0]
        resto = "; ".join(f"{x['vendedor']} {_pesos(x['monto'])}" for x in vendedores[1:4])
        return _r(f"{titulo.capitalize()} vendió más {top['vendedor']}: {top['ventas']} venta(s) por {_pesos(top['monto'])}." + (f" Le siguen: {resto}." if resto else ""))
    m = re.search(r"\bcuanto\s+(?:vendio|ha vendido|facturo)\s+(?!hoy\b|ayer\b|este\b|esta\b|la\b|el\b)([a-z0-9._-]+)", t)
    if m:
        nombre = m.group(1)
        x = next((x for x in vendedores if nombre in plegar(x["vendedor"])), None)
        if x is None:
            return _r(f"No encontré ventas de «{nombre}» {titulo}.")
        return _r(f"{x['vendedor']} vendió {titulo}: {x['ventas']} venta(s) por {_pesos(x['monto'])}.")
    if not res.get("ventas"):
        return _r(f"No hay ventas registradas {titulo}.")
    txt = f"{titulo.capitalize()}: {res['ventas']} venta(s) por {_pesos(res['monto'])}, {res.get('unidades', 0)} unidad(es), ticket promedio {_pesos(res.get('ticket_promedio', 0))}."
    ant = res.get("anterior")
    if ant and titulo not in ("hoy",):
        txt += _var(res["monto"], ant.get("monto"))
    return _r(txt, sugerencias=["Más vendidos"])


def _alertas(c):
    if not _tiene(c, "inventario.ver"):
        return _sin_permiso("ver el inventario")
    a = erp.alertas_stock(c.emp)
    if not (a["agotados"] or a["bajos"]):
        return _r("Todo en orden: no hay productos agotados ni con stock bajo.")
    tarjetas = [{"nombre": p["nombre"], "detalle": "agotado"} for p in a["agotados"][:8]]
    tarjetas += [{"nombre": p["nombre"], "detalle": f"quedan {p['stock']} (mínimo {p['stock_minimo']})"} for p in a["bajos"][:8]]
    extra = f" Hay {a['sin_inicializar']} producto(s) con el stock sin inicializar." if a["sin_inicializar"] else ""
    return _r(f"{len(a['agotados'])} agotado(s) y {len(a['bajos'])} con stock bajo.{extra}", tarjetas=tarjetas)


def _mas_vendidos(c, per=None):
    if not _tiene(c, "ventas.ver"):
        return _sin_permiso("ver las ventas")
    import reportes
    hoy = base.hoy()
    desde = (base.ahora().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=6)).strftime("%Y-%m-%d")
    titulo = "los últimos 7 días"
    if per:
        desde, hoy, titulo = per
    rep = reportes.generar([c.emp], {"desde": desde, "hasta": hoy, "granularidad": "dia"}, {"ventas"})
    top = (rep.get("ventas") or {}).get("mas_vendidos") or []
    if not top:
        return _r(f"En {titulo} no hay ventas registradas.")
    tarjetas = [{"nombre": t.get("nombre") or "—", "detalle": f"{t.get('unidades', 0)} unidad(es)"} for t in top[:5]]
    return _r(f"Los más vendidos de {titulo}:", tarjetas=tarjetas, sugerencias=["Menos vendidos"])


def _menos_vendidos(c, per=None):
    """Los productos que menos se venden en el período (incluye los que no se vendieron nada)."""
    if not _tiene(c, "ventas.ver"):
        return _sin_permiso("ver las ventas")
    import reportes
    hoy = base.hoy()
    desde = (base.ahora().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=6)).strftime("%Y-%m-%d")
    titulo = "los últimos 7 días"
    if per:
        desde, hoy, titulo = per
    rep = reportes.generar([c.emp], {"desde": desde, "hasta": hoy, "granularidad": "dia"}, {"ventas"})
    menos = (rep.get("ventas") or {}).get("menos_vendidos") or []
    if not menos:
        return _r("Todavía no hay productos en el catálogo para comparar.")
    tarjetas = [{"nombre": t.get("nombre") or "—",
                 "detalle": "sin ventas" if not t.get("unidades") else f"{t.get('unidades', 0)} unidad(es)"} for t in menos[:5]]
    return _r(f"Los que menos se vendieron en {titulo}:", tarjetas=tarjetas, sugerencias=["Más vendidos"])


def _caja(c):
    if not _tiene(c, "caja.ver"):
        return _sin_permiso("ver la caja")
    x = erp.caja_actual(c.emp)
    if not x["abierta"]:
        return _r("La caja está cerrada." + (" Puedes decirme «abre la caja con 20000»." if _tiene(c, "caja.operar") else ""))
    caja, tot = x["caja"], x["totales"]
    esperado = tot.get("saldo_esperado")
    txt = f"La caja está abierta desde {str(caja['apertura'])[11:16]}, la abrió {caja['abierta_por']} con {_pesos(caja['monto_inicial'])}."
    if esperado is not None:
        txt += f" Efectivo esperado en caja: {_pesos(esperado)}."
    return _r(txt)


def _ayuda(c, texto: str):
    for claves, permiso, respuesta in _AYUDA:
        if any(k in texto for k in claves):
            if permiso is not None and not _tiene(c, permiso):
                return _r("Tu usuario no tiene permiso para esa tarea. Si la necesitas, pídeselo a quien administra tu empresa.")
            sec = _SECCION_DE.get(permiso)
            return _r(respuesta, ir={"seccion": sec[0], "etiqueta": sec[1]} if sec else None)
    return None


def _pedidos_por_atender(c) -> int:
    try:
        return tienda.resumen_pedidos(c.emp)["por_preparar"] if _tiene(c, "pedidos.ver") else 0
    except Exception:
        return 0


def _menu(c) -> list:
    """Las opciones de inicio: lo que más se usa, solo lo que el rol puede hacer."""
    m = []
    if _tiene(c, "ventas.ver"):
        m.append("Resumen de hoy")
    if _tiene(c, "catalogo.ver") or _tiene(c, "inventario.ver"):
        m.append("Consultar un producto")
    if _tiene(c, "ventas.crear"):
        m.append("Registrar una venta")
    if _tiene(c, "inventario.mover") or _tiene(c, "inventario.ajustar"):
        m.append("Sumar o ajustar stock")
    if _tiene(c, "inventario.ver"):
        m.append("Qué está agotado")
    if _tiene(c, "caja.ver"):
        m.append("Cómo está la caja")
    # si hay pedidos web esperando, esa opción pasa al lugar de «Más vendidos» (el menú no crece)
    if _pedidos_por_atender(c):
        m.append("Pedidos de la tienda")
    elif _tiene(c, "ventas.ver"):
        m.append("Más vendidos")
    m.append("Ayuda: cómo hacer algo")
    return m


def _avisos(c) -> list:
    """Lo que conviene saber al empezar: caja cerrada, stock en problemas y solicitudes esperando. Cada aviso trae su botón."""
    a = []
    try:
        if _tiene(c, "caja.ver") and not erp.caja_actual(c.emp)["abierta"]:
            a.append({"texto": "La caja está cerrada.", "boton": {"etiqueta": "Abrir la caja", "mensaje": "abre la caja"} if _tiene(c, "caja.operar") else None})
        if _tiene(c, "inventario.ver"):
            x = erp.alertas_stock(c.emp)
            if x["agotados"] or x["bajos"]:
                a.append({"texto": f"{len(x['agotados'])} producto(s) agotado(s) y {len(x['bajos'])} con stock bajo.", "boton": {"etiqueta": "Ver cuáles", "mensaje": "qué está agotado"}})
        n = _pedidos_por_atender(c)
        if n:
            a.append({"texto": f"{n} pedido(s) de la tienda web por preparar.", "boton": {"etiqueta": "Ver pedidos", "mensaje": "pedidos de la tienda"}})
        if _tiene(c, "derivaciones.ver"):
            import derivaciones
            n = derivaciones.estadisticas(c.emp).get("pendientes", 0)
            if n:
                a.append({"texto": f"{n} solicitud(es) de clientes esperando respuesta.", "boton": {"etiqueta": "Ver solicitudes", "ir": {"seccion": "flujo"}}})
    except Exception:          # un aviso que falla nunca debe impedir que el chat abra
        return a
    return a


def _presentacion(c):
    nombre = str(c.u.get("nombre") or "").strip().split(" ")[0]
    saludo = f"¡Hola, {nombre}!" if nombre else "¡Hola!"
    avisos = _avisos(c)
    pregunta = "Esto es lo primero que veo hoy. ¿Qué quieres hacer?" if avisos else "¿Qué quieres hacer hoy?"
    return _r(f"{saludo} Soy tu asistente. {pregunta} Elige una opción o escríbeme lo que necesitas.", sugerencias=_menu(c), avisos=avisos)


def _guia(c, t: str):
    """Respuestas a las opciones del inicio que necesitan más datos: explican qué escribir."""
    if t == "consultar un producto":
        if not (_tiene(c, "catalogo.ver") or _tiene(c, "inventario.ver")):
            return _sin_permiso("consultar productos")
        return _r("Dime el nombre del producto y te cuento su precio y stock. Por ejemplo: «cera premium» o «¿cuánto queda de shampoo?».")
    if t == "registrar una venta":
        if not _tiene(c, "ventas.crear"):
            return _sin_permiso("registrar ventas")
        return _r("Dime qué vendes y cuántas unidades. Por ejemplo: «vende 2 microfibra en efectivo». Te muestro el resumen y la registro cuando confirmes. "
                  "Para varias cosas a la vez, usa «Ventas» → «Nueva venta». Recuerda que la caja tiene que estar abierta.")
    if t == "sumar o ajustar stock":
        if not (_tiene(c, "inventario.mover") or _tiene(c, "inventario.ajustar")):
            return _sin_permiso("modificar el stock")
        return _r("Para sumar unidades escribe, por ejemplo: «agrega 5 de shampoo neutro». Para dejar el stock en la cantidad real que contaste: «ajusta el stock de cera premium a 15». "
                  "Antes de cambiar algo te pido confirmación.")
    if t == "pedidos de la tienda":
        return _pedidos_web(c)
    if t.startswith("ayuda: como hacer algo"):
        temas = [("¿Cómo registro una venta?", "ventas.crear"), ("¿Cómo registro una compra?", "compras.gestionar"), ("¿Cómo anulo una venta?", "ventas.anular"),
                 ("¿Cómo cierro la caja?", "caja.operar"), ("¿Cómo corrijo el stock?", "inventario.ajustar"), ("¿Cómo exporto un reporte?", "reportes.ver"),
                 ("¿Cómo agrego un trabajador?", "usuarios.gestionar"), ("¿Cómo cambio mi contraseña?", None)]
        # solo los temas que el usuario puede hacer: un vendedor no ve «agregar un trabajador»
        return _r("¿Sobre qué necesitas ayuda? Elige un tema o escríbeme tu duda.", sugerencias=[t for t, perm in temas if perm is None or _tiene(c, perm)])
    return None


# ---------------------------------------------------------------- acciones (siempre con confirmación)
def _a_ajuste(c, m, t):
    if not _tiene(c, "inventario.ajustar"):
        return _sin_permiso("ajustar el stock")
    p, resp = _elegir(c, m.group("prod"), t, m.span("prod"), "ajusta el stock de cera premium a 15")
    if resp:
        return resp
    nuevo = int(m.group("n"))
    actual = _stock_txt(p) if p["stock_inicializado"] else "sin inicializar"
    resumen = f"Voy a ajustar el stock de «{p['nombre']}»: de {actual} a {nuevo} unidad(es). Motivo: ajuste pedido en el asistente. ¿Confirmas?"
    return _pedir_confirmacion(c, "ajuste", {"pid": p["id"], "nombre": p["nombre"], "stock": nuevo}, resumen)


def _a_entrada(c, m, t):
    if not _tiene(c, "inventario.mover"):
        return _sin_permiso("registrar entradas de stock")
    p, resp = _elegir(c, m.group("prod"), t, m.span("prod"), "agrega 5 de shampoo neutro")
    if resp:
        return resp
    n = int(m.group("n"))
    resumen = f"Voy a sumar {n} unidad(es) a «{p['nombre']}»" + (f" (hoy: {_stock_txt(p)})" if p["stock_inicializado"] else "") + ". ¿Confirmas?"
    return _pedir_confirmacion(c, "entrada", {"pid": p["id"], "nombre": p["nombre"], "cantidad": n}, resumen)


_PAGOS = ("efectivo", "debito", "credito", "transferencia")
_RE_ITEM = re.compile(r"(\d+)\s+(?:unidades?\s+)?(?:de\s+)?(.+?)(?=\s*(?:,|\by\b|\bmas\b|\+)\s*\d+\s|\s*$)")


def _a_venta(c, m, t):
    """Vende uno o varios productos: «vende 2 cera y 1 microfibra en efectivo»."""
    if not _tiene(c, "ventas.crear"):
        return _sin_permiso("registrar ventas")
    resto, base_pos = m.group("resto"), m.start("resto")
    pago = "efectivo"
    mp = re.search(r"\s+(?:en|con|por|pago)\s+(efectivo|debito|credito|transferencia)\s*$", resto)
    if mp:
        pago, resto = mp.group(1), resto[:mp.start()]
    items = [(int(i.group(1)), i.group(2), (base_pos + i.start(2), base_pos + i.end(2))) for i in _RE_ITEM.finditer(resto)]
    if not items:
        return _r("Dime cuántas unidades de qué producto. Por ejemplo: «vende 2 cera y 1 microfibra en efectivo».")
    if len(items) > 10:
        return _r("Son demasiados productos para el chat: usa «Ventas» → «Nueva venta».")
    lineas, total = [], 0
    for cant, texto, span in items:
        p, resp = _elegir(c, texto, t, span, "vende 2 microfibra en efectivo")
        if resp:
            return resp
        if not p["stock_inicializado"]:
            return _r(f"El stock de «{p['nombre']}» aún no está inicializado: primero registra una entrada o un ajuste.")
        pedido = cant + sum(x["cantidad"] for x in lineas if x["pid"] == p["id"])
        if p["stock"] < pedido:
            return _r(f"No alcanza: de «{p['nombre']}» quedan {p['stock']} y pides {pedido}.")
        lineas.append({"pid": p["id"], "nombre": p["nombre"], "cantidad": cant, "precio": p["precio"]})
        total += p["precio"] * cant
    detalle = "; ".join(f"{x['cantidad']} × «{x['nombre']}» ({_pesos(x['precio'])} c/u)" for x in lineas)
    resumen = f"Voy a registrar una venta: {detalle}. Total {_pesos(total)}, pago en {pago}. ¿Confirmas?"
    return _pedir_confirmacion(c, "venta", {"items": lineas, "pago": pago}, resumen)


def _a_seguimiento(c, t):
    """Frases cortas sobre el último producto: «agrega 5», «vende 2», «déjalo en 15»."""
    m = re.fullmatch(r"(?:agrega|agregar|suma|sumar|ingresa|ingresar)\s+(\d+)(?:\s+unidades?)?", t)
    kind = "entrada"
    if not m:
        m = re.fullmatch(r"(?:vende|vender)\s+(\d+)(?:\s+unidades?)?(?:\s+(?:en|con|por)\s+(efectivo|debito|credito|transferencia))?", t)
        kind = "venta"
    if not m:
        m = re.fullmatch(r"(?:ajusta(?:lo|la)?|deja(?:lo|la)|pon(?:lo|la)|dejar(?:lo|la)?)\s+(?:a|en)\s+(\d+)(?:\s+unidades?)?", t)
        kind = "ajuste"
    if not m:
        return None
    p = _ultimo(c)
    if p is None:
        return _r("¿De qué producto hablas? Dime el nombre, por ejemplo: «agrega 5 de shampoo neutro».")
    ref = f"#{p['id']}"
    if kind == "entrada":
        return _a_entrada(c, re.search(r"(?P<n>\d+)\s+(?P<prod>#\d+)", f"{m.group(1)} {ref}"), f"{m.group(1)} {ref}")
    if kind == "ajuste":
        return _a_ajuste(c, re.search(r"(?P<prod>#\d+)\s+a\s+(?P<n>\d+)", f"{ref} a {m.group(1)}"), f"{ref} a {m.group(1)}")
    texto = f"vende {m.group(1)} {ref}" + (f" en {m.group(2)}" if m.group(2) else "")
    return _a_venta(c, _RE_VENTA.search(texto), texto)


def _a_minimo(c, m, t):
    if not _tiene(c, "inventario.ajustar"):
        return _sin_permiso("cambiar el stock mínimo")
    p, resp = _elegir(c, m.group("prod"), t, m.span("prod"), "pon el minimo de cera premium en 5")
    if resp:
        return resp
    n = int(m.group("n"))
    return _pedir_confirmacion(c, "minimo", {"pid": p["id"], "nombre": p["nombre"], "minimo": n},
                               f"Voy a definir el stock mínimo de «{p['nombre']}» en {n} unidad(es) (hoy: {p.get('stock_minimo', 0)}). Avisaré cuando quede ese número o menos. ¿Confirmas?")


def _a_anular(c, m, t):
    if not _tiene(c, "ventas.anular"):
        return _sin_permiso("anular ventas")
    numero = int(m.group("num"))
    motivo = (m.group("motivo") or "").strip(" .")
    r = erp.listar_ventas(c.emp, {"numero": numero, "por_pagina": 1})["items"]
    if not r:
        return _r(f"No encontré la venta N° {numero}.")
    v = r[0]
    if v["estado"] == "anulada":
        return _r(f"La venta N° {numero} ya estaba anulada.")
    if len(motivo) < 5:
        return _r(f"¿Por qué anulas la venta N° {numero} ({_pesos(v['total'])})? Escríbelo así: «anula la venta {numero} por error de digitación».")
    resumen = (f"Voy a anular la venta N° {numero} por {_pesos(v['total'])} ({str(v['creada'])[:10]}, vendedor {v.get('vendedor') or '—'}). "
               f"Los productos vuelven al inventario. Motivo: {motivo}. ¿Confirmas?")
    return _pedir_confirmacion(c, "anular", {"vid": v["id"], "numero": numero, "motivo": motivo}, resumen)


def _pedidos_web(c):
    """Pedidos de la tienda en línea que siguen abiertos, con un botón para avanzar cada uno."""
    if not _tiene(c, "pedidos.ver"):
        return _sin_permiso("ver los pedidos")
    r = tienda.listar_pedidos(c.emp, {"estado": "activos", "por_pagina": 5})
    if not r["total"]:
        return _r("No hay pedidos de la tienda esperando. Cuando un cliente lance uno, te aviso aquí.", ir={"seccion": "pedidos", "etiqueta": "Abrir Pedidos"})
    puede = _tiene(c, "pedidos.gestionar")
    lineas, opciones = [], []
    for p in r["items"]:
        prods = ", ".join(f"{i['cantidad']}× {i['nombre']}" for i in p["items"][:3]) + ("…" if len(p["items"]) > 3 else "")
        lineas.append(f"• N° {p['numero']} · {p['nombre']} ({p['contacto']}) · {_pesos(p['total'])} · {p['estado_texto']}\n   {prods}")
        if puede:
            if p["estado"] == "por_preparar":
                opciones.append({"texto": f"N° {p['numero']} listo para retirar", "mensaje": f"marca listo el pedido {p['numero']}", "etiqueta": f"Marcar listo el pedido {p['numero']}"})
            else:
                opciones.append({"texto": f"N° {p['numero']} retirado", "mensaje": f"marca retirado el pedido {p['numero']}", "etiqueta": f"Marcar retirado el pedido {p['numero']}"})
    resto = f"\n(Hay {r['total'] - len(r['items'])} más en la pantalla Pedidos.)" if r["total"] > len(r["items"]) else ""
    return _r(f"Pedidos de la tienda por atender ({r['total']}):\n" + "\n".join(lineas) + resto, opciones=opciones, ir={"seccion": "pedidos", "etiqueta": "Abrir Pedidos"})


def _solicitudes(c, t: str = ""):
    """Solicitudes de clientes (chatbot, atención en vivo). Por defecto las abiertas; también por estado: cerradas, contactadas, en atención, todas."""
    if not _tiene(c, "derivaciones.ver"):
        return _sin_permiso("ver las solicitudes de clientes")
    import derivaciones
    estados = (("cerrad", "cerrada", "cerradas"), ("contactad", "contactada", "contactadas"),
               ("en atencion", "en_atencion", "en atención"))
    estado, nombre = "abiertas", "abiertas"
    if re.search(r"\b(?:todas|todos|historial|historico)\b", t):
        estado, nombre = "", "en total"
    else:
        for clave, est, etiqueta in estados:
            if clave in t:
                estado, nombre = est, etiqueta
                break
    r = derivaciones.listar(c.emp, {"estado": estado, "por_pagina": 5})
    ir = {"seccion": "seguimiento", "etiqueta": "Abrir Seguimiento de solicitudes"}
    if not r["total"]:
        if estado == "abiertas":
            return _r("No tienes solicitudes pendientes: todas las de tus clientes están atendidas.", ir=ir)
        return _r("No hay solicitudes " + ("registradas todavía." if not estado else nombre + "."), ir=ir)
    lineas = []
    for d in r["items"]:
        quien = d.get("contacto_nombre") or "Cliente sin nombre"
        medio = d.get("contacto_telefono") or d.get("contacto_correo") or "sin contacto"
        lineas.append(f"• N° {d['id']} · {quien} ({medio}) · {d['estado_etiqueta']}\n   {d['motivo_etiqueta']}")
    n_pend = sum(1 for d in r["items"] if d["estado"] == "pendiente")
    resto = f"\n(Hay {r['total'] - len(r['items'])} más en Seguimiento de solicitudes.)" if r["total"] > len(r["items"]) else ""
    if estado == "abiertas":
        cab = f"Tienes {r['total']} solicitud(es) abierta(s)" + (f", {n_pend} esperando respuesta" if n_pend else "") + ":"
    else:
        cab = f"Solicitudes {nombre}: {r['total']}" + (" (las 5 más recientes)" if r["total"] > 5 else "") + ":"
    return _r(cab + "\n" + "\n".join(lineas) + resto, ir=ir)


_FORMATOS_CAJA = (("xlsx", "Excel", r"\bexcel\b|\bxlsx\b|\bplanilla\b|\bhoja de calculo\b"), ("pdf", "PDF", r"\bpdf\b|\bimprimir\b|\bimprime\b"), ("csv", "CSV", r"\bcsv\b"))


def _fecha_en_texto(t: str):
    """«12/12», «12-12-2026» o «2026-12-12» → (desde, hasta, título) de ese día; None si no hay fecha."""
    hoy = base.ahora()
    con_anio = True
    m = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        a, mes, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.search(r"\b(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?\b", t)
        if not m:
            return None
        d, mes = int(m.group(1)), int(m.group(2))
        con_anio = bool(m.group(3))
        a = int(m.group(3)) if con_anio else hoy.year
        if a < 100:
            a += 2000
    try:
        dia = datetime(a, mes, d)
    except ValueError:
        return None
    if dia.date() > hoy.date():
        if con_anio:
            return None                              # una fecha futura con año explícito no existe en el historial
        try:
            dia = datetime(a - 1, mes, d)            # «12/12» dicho en enero: se entiende el del año pasado
        except ValueError:
            return None
    f = dia.strftime("%Y-%m-%d")
    return f, f, f"del {dia.strftime('%d/%m/%Y')}"


def _descargas_caja(caja_id: int, fecha: str, formatos) -> list:
    """Botones de descarga de un cierre; el panel los baja con la misma ruta que usa la pantalla «Caja»."""
    corto = f"{fecha[8:10]}/{fecha[5:7]}"
    return [{"etiqueta": f"{etq} · {corto}", "ruta": f"/caja/{int(caja_id)}/exportar", "params": {"formato": fm}} for fm, etq in formatos]


def _linea_cierre(d: dict) -> str:
    dif = d.get("diferencia")
    estado = "" if dif is None else (" · cuadra exacto" if dif == 0 else (f" · sobran {_pesos(dif)}" if dif > 0 else f" · faltan {_pesos(-dif)}"))
    f = str(d["fecha"])
    return f"• {f[8:10]}/{f[5:7]}/{f[:4]} · cerró {d.get('cerrada_por') or '—'} · ventas {_pesos(d.get('total_ventas'))}{estado}"


def _exportar_caja(c, t: str):
    """«Exporta el cierre de caja en Excel», «cierre de ayer en pdf»: entrega los botones de descarga del cierre pedido."""
    if not _tiene(c, "caja.ver"):
        return _sin_permiso("ver y exportar la caja")
    formatos = [(fm, etq) for fm, etq, rx in _FORMATOS_CAJA if re.search(rx, t)] or [(fm, etq) for fm, etq, _ in _FORMATOS_CAJA]
    per = _fecha_en_texto(t) or _periodo(t)
    filtros = {"limite": 5}
    if per:
        filtros.update(desde=per[0], hasta=per[1])
    try:
        cierres = erp.historial_cierres(c.emp, filtros if per else {"limite": 1})
    except ErrorNegocio as e:
        return _r(e.mensaje)
    abierta = erp.caja_actual(c.emp)
    if not cierres:
        if abierta["abierta"] and (not per or per[2] == "hoy"):
            cj = abierta["caja"]
            return _r("La caja de hoy todavía está abierta, así que aún no tiene cierre. Cuando la cierres te dejo los botones aquí mismo. "
                      "Mientras tanto puedes bajar el informe parcial (lo que lleva hasta ahora):",
                      descargas=_descargas_caja(cj["id"], str(cj["fecha"]), formatos), ir={"seccion": "caja", "etiqueta": "Abrir Caja"})
        donde = f" {per[2]}" if per else ""
        return _r(f"No encontré cierres de caja{donde}. Prueba con otra fecha, por ejemplo «cierre de caja de ayer en Excel» o «cierre del 12/12 en PDF».")
    desc = []
    for d in cierres:
        desc += _descargas_caja(d["id"], str(d["fecha"]), formatos)
    titulo = f"Cierre de caja {per[2]}" if per else "Último cierre de caja"
    cab = (titulo + ":") if len(cierres) == 1 else f"Cierres de caja {per[2] if per else ''} (los {len(cierres)} más recientes):".replace("  ", " ")
    pie = "\nHay una caja abierta ahora; cuando la cierres podrás bajar su cierre desde aquí." if abierta["abierta"] and not per else ""
    return _r(cab + "\n" + "\n".join(_linea_cierre(d) for d in cierres) + "\nElige el formato que necesitas:" + pie,
              descargas=desc, ir={"seccion": "caja", "etiqueta": "Abrir Caja"})


def _capacidades(c) -> dict:
    """Lista de lo que este usuario puede pedirle al asistente (solo lo que su rol permite)."""
    def si(*perm):
        return any(_tiene(c, p) for p in perm)
    bloques = []
    consultas = []
    if si("catalogo.ver", "inventario.ver"):
        consultas.append("precio y stock de un producto («¿cuánto queda de cera?»)")
    if si("inventario.ver"):
        consultas.append("qué está agotado o con stock bajo")
    if si("ventas.ver"):
        consultas.append("resumen del día, ventas por período, más y menos vendidos")
    if si("caja.ver"):
        consultas.append("estado de la caja")
    if si("pedidos.ver"):
        consultas.append("pedidos de la tienda web por atender")
    if si("derivaciones.ver"):
        consultas.append("solicitudes de clientes (pendientes, cerradas…)")
    if consultas:
        bloques.append("Consultar:\n" + "\n".join("• " + x for x in consultas))
    acciones = []
    if si("ventas.crear"):
        acciones.append("registrar una venta («vende 2 microfibra en efectivo»)")
    if si("ventas.anular"):
        acciones.append("anular una venta")
    if si("inventario.mover"):
        acciones.append("sumar stock («agrega 5 de shampoo»)")
    if si("inventario.ajustar"):
        acciones.append("ajustar stock o cambiar el stock mínimo")
    if si("pedidos.gestionar"):
        acciones.append("marcar pedidos web como listos o retirados")
    if si("caja.operar"):
        acciones.append("abrir y cerrar la caja")
    if acciones:
        bloques.append("Hacer (siempre con tu confirmación):\n" + "\n".join("• " + x for x in acciones))
    if si("caja.ver"):
        bloques.append("Exportar:\n• el cierre de caja en Excel, PDF o CSV («exporta el cierre de caja en Excel», «cierre de ayer en PDF»)")
    bloques.append("Ayudar: te explico cómo hacer cualquier tarea del sistema («¿cómo anulo una venta?») y te llevo a la pantalla correcta.")
    return _r("Esto es lo que puedo hacer por ti:\n\n" + "\n\n".join(bloques), sugerencias=_menu(c)[:6])


def _a_pedido_estado(c, num: int, estado: str):
    if not _tiene(c, "pedidos.gestionar"):
        return _sin_permiso("cambiar el estado de los pedidos")
    r = tienda.listar_pedidos(c.emp, {"estado": "todos", "q": f"#{num}", "por_pagina": 1})["items"]
    if not r:
        return _r(f"No encontré el pedido web N° {num}.")
    p = r[0]
    destino = "listo" if estado == "listo" else "retirado"
    if p["estado"] == destino:
        return _r(f"El pedido N° {num} ya estaba {tienda.ESTADOS[destino].lower()}.")
    if p["estado"] in ("retirado", "anulado"):
        return _r(f"El pedido N° {num} está {tienda.ESTADOS[p['estado']].lower()}, ya no se puede cambiar.")
    resumen = f"Voy a marcar el pedido N° {num} de {p['nombre']} ({_pesos(p['total'])}) como «{tienda.ESTADOS[destino]}». ¿Confirmas?"
    return _pedir_confirmacion(c, "pedido_estado", {"vid": p["id"], "numero": num, "estado": destino}, resumen)


def _a_abrir_caja(c, t, monto=None):
    if not _tiene(c, "caja.operar"):
        return _sin_permiso("abrir la caja")
    if erp.caja_actual(c.emp)["abierta"]:
        return _r("La caja ya está abierta.")
    if monto is None:
        resto = t.split("caja", 1)[1] if "caja" in t else ""
        monto = _monto(resto)
    if monto is None:
        if re.search(r"\botro\b", t):
            _esperar_monto(c, "abrir")
            return _r("Escribe el monto con el que abres la caja, por ejemplo: «15000».")
        return _r("¿Con cuánto dinero abres la caja?", opciones=[
            {"texto": "$0", "mensaje": "abre la caja con 0", "etiqueta": "Abrir la caja con $0"},
            {"texto": "$5.000", "mensaje": "abre la caja con 5000", "etiqueta": "Abrir la caja con $5.000"},
            {"texto": "$10.000", "mensaje": "abre la caja con 10000", "etiqueta": "Abrir la caja con $10.000"},
            {"texto": "$20.000", "mensaje": "abre la caja con 20000", "etiqueta": "Abrir la caja con $20.000"},
            {"texto": "Otro monto", "mensaje": "abre la caja con otro monto", "etiqueta": "Abrir la caja con otro monto"}])
    return _pedir_confirmacion(c, "abrir_caja", {"monto": monto}, f"Voy a abrir la caja con {_pesos(monto)}. ¿Confirmas?")


def _a_cerrar_caja(c, t, monto=None):
    if not _tiene(c, "caja.operar"):
        return _sin_permiso("cerrar la caja")
    x = erp.caja_actual(c.emp)
    if not x["abierta"]:
        return _r("La caja ya está cerrada.")
    if monto is None:
        resto = t.split("caja", 1)[1] if "caja" in t else ""
        monto = _monto(resto)
    if monto is None:
        if re.search(r"\botro\b", t):
            _esperar_monto(c, "cerrar")
            return _r("Cuenta el efectivo y escribe el monto real, por ejemplo: «85000».")
        esperado = x["totales"].get("saldo_esperado")
        ops = []
        if esperado is not None:
            ops.append({"texto": f"{_pesos(esperado)} (lo que debería haber)", "mensaje": f"cierra la caja con {int(esperado)}", "etiqueta": f"Cerrar la caja con {_pesos(esperado)}"})
        ops.append({"texto": "Otro monto", "mensaje": "cierra la caja con otro monto", "etiqueta": "Cerrar la caja con otro monto"})
        return _r("Cuenta el efectivo del cajón. ¿Con cuánto cierras la caja?", opciones=ops)
    return _pedir_confirmacion(c, "cerrar_caja", {"monto": monto}, f"Voy a cerrar la caja con un efectivo contado de {_pesos(monto)}. ¿Confirmas?")


_RE_AJUSTE = re.compile(r"\b(?:ajusta|ajustar|fija|fijar|deja|dejar|cambia|cambiar|pon|poner)\b(?:\s+el)?(?:\s+stock)?(?:\s+de(?:l)?)?\s+(?P<prod>.+?)\s+(?:a|en)\s+(?P<n>\d+)\s*(?:unidades?)?\s*$")
_RE_ENTRADA = re.compile(r"\b(?:agrega|agregar|suma|sumar|ingresa|ingresar|anade|anadir|llegaron|llego|recibi|recibimos)\b\s+(?P<n>\d+)\s+(?:unidades?\s+)?(?:de\s+)?(?P<prod>.+?)\s*$")
_RE_VENTA = re.compile(r"\b(?:vende|vender|vendi|vendimos|venta\s+de|registra\s+(?:una\s+)?venta\s+de)\b\s+(?P<resto>\d+\s.+)$")
_RE_MINIMO = re.compile(r"\b(?:pon|poner|define|definir|fija|fijar|cambia|cambiar|deja|dejar)\b(?:\s+el)?(?:\s+stock)?\s+minimo\s+(?:de(?:l)?\s+)?(?P<prod>.+?)\s+(?:a|en)\s+(?P<n>\d+)\s*(?:unidades?)?\s*$")
_RE_PEDIDO_ESTADO = re.compile(
    r"(?:\b(?:marca|marcar|deja|dejar|pasa|pasar|pon|poner)\s+(?:como\s+|en\s+)?(?P<e1>listo|retirado|entregado)\s+(?:el\s+)?pedido\s+(?:n\S{0,2}\s*|numero\s+|#)?(?P<n1>\d+)"
    r"|\bpedido\s+(?:n\S{0,2}\s*|numero\s+|#)?(?P<n2>\d+)\s+(?:(?:ya\s+)?(?:esta|fue|quedo)\s+)?(?:como\s+)?(?P<e2>listo|retirado|entregado))")
_RE_ANULAR = re.compile(r"\banul(?:a|ar|o)\b\s+(?:la\s+)?venta\s+(?:n\S{0,2}\s*|numero\s+|#)?(?P<num>\d+)(?:\s*(?:por|motivo|porque|:|-)\s*(?P<motivo>.+))?\s*$")


# ---------------------------------------------------------------- entrada principal
def responder(c, mensaje: str) -> dict:
    """Responde a un mensaje del trabajador. `c` es el contexto del panel (usuario, empresa y permisos)."""
    original = str(mensaje or "").strip()
    if not original:
        return _r("Escribe tu consulta, por ejemplo: «¿cuánto queda de cera?».", sugerencias=_sugerencias(c))
    if len(original) > 300:
        return _r("El mensaje es muy largo. Escríbelo más corto, por favor.")
    t = _numeros(_corregir(re.sub(r"\s+", " ", plegar(original)).strip(" ¿?¡!.")))

    if re.fullmatch(r"(?:que|qué)? ?(?:puedes|sabes|podes) hacer|que haces|que funciones tienes|funciones|tus funciones|cuales son tus funciones|que sabes|que sabes hacer|para que sirves", t):
        return _capacidades(c)
    if t in _SALUDOS or t.startswith(("hola", "buenas", "buenos")) and len(t.split()) <= 3:
        return _presentacion(c)

    g = _guia(c, t)
    if g:
        return g
    if re.fullmatch(r"\$?\s*\d[\d\.,]*", t):
        accion = _monto_esperado(c)
        if accion:
            monto = _monto(t)
            return _a_abrir_caja(c, t, monto) if accion == "abrir" else _a_cerrar_caja(c, t, monto)
    if re.search(r"\b(?:gracias|muchas gracias|vale|listo|perfecto|genial|ok|okey|chao|adios|hasta luego)\b", t) and len(t.split()) <= 4:
        return _r("¡De nada! Aquí estoy para lo que necesites.", sugerencias=_menu(c)[:4])
    if re.search(r"\b(?:no puedes|no sabes|por que no|no lo haces|no pudiste|no funciona)\b", t) and len(t.split()) <= 6:
        return _r("Hay cosas que prefiero no hacer por ti, como crear usuarios o cambiar contraseñas: se hacen en su pantalla del panel y yo te explico los pasos. "
                  "Lo que sí hago desde aquí: consultar, ajustar stock, sumar unidades, vender, anular ventas y abrir o cerrar la caja, siempre con tu confirmación.", sugerencias=_menu(c))
    if re.search(r"\b(?:generar|genera|hacer|haz|sacar|saca|crear|dame|quiero|necesito)\b.*\b(?:reporte|informe)\b", t) and _tiene(c, "reportes.ver"):
        return _r("Los reportes completos (con fechas, gráficos y descargas) se generan en la pantalla «Reportes». Desde aquí te puedo adelantar lo básico:",
                  ir={"seccion": "reportes", "etiqueta": "Abrir Reportes"}, sugerencias=[x for x in ("Resumen de hoy", "Más vendidos", "Qué está agotado") if x in _menu(c)])

    # Exportar el cierre de caja (antes que «cerrar la caja», porque comparten palabras)
    if re.search(r"\bcaja\b|\bcierres?\b", t) and re.search(r"\b(?:excel|xlsx|pdf|csv|planilla|exporta\w*|descarga\w*|baja\w*|bajar|imprim\w*|informe|reporte)\b", t) \
            and not re.search(r"\bcomo\b|\bdonde\b|\bque hago\b", t):
        return _exportar_caja(c, t)

    # Acciones
    pregunta_de_ayuda = bool(re.search(r"\b(?:como|donde|que hago|pasos)\b", t))      # «¿cómo cierro la caja?» se explica, no se ejecuta
    if not pregunta_de_ayuda and re.search(r"\b(?:abr(?:e|ir|o|imos)|apertura)\b.*\bcaja\b|\bcaja\b.*\b(?:abrir|abre|apertura)\b|^(?:abrir|abre|apertura)$", t):
        return _a_abrir_caja(c, t)
    if not pregunta_de_ayuda and re.search(r"\b(?:cierr(?:a|e|o)|cerrar|cerremos|cierre)\b.*\bcaja\b|\bcaja\b.*\b(?:cerrar|cierra|cierre)\b|^(?:cerrar|cierra|cierre|cerrar turno|cerrar el dia|cierre del dia)$", t):
        return _a_cerrar_caja(c, t)
    m = _RE_PEDIDO_ESTADO.search(t)
    if m:
        return _a_pedido_estado(c, int(m.group("n1") or m.group("n2")), m.group("e1") or m.group("e2"))
    m = _RE_ANULAR.search(t)
    if m:
        return _a_anular(c, m, t)
    m = _RE_MINIMO.search(t)
    if m:
        return _a_minimo(c, m, t)
    r = _a_seguimiento(c, t)
    if r:
        return r
    for patron, fn in ((_RE_VENTA, _a_venta), (_RE_AJUSTE, _a_ajuste), (_RE_ENTRADA, _a_entrada)):
        m = patron.search(t)
        if m:
            return fn(c, m, t)

    if re.search(r"\bcomo (?:esta|va|anda|quedo)\b.*\bcaja\b|\bcaja\b.*\b(?:abierta|cerrada)\b|\bestado de (?:la )?caja\b", t):
        return _caja(c)

    if re.search(r"\bpedidos?\b", t) and re.search(r"\b(?:web|tienda|pendientes?|nuevos?|por preparar|por atender|hay|llegaron|entraron|ver|mostrar|muestra)\b", t) and not re.search(r"\bcomo\b", t):
        return _pedidos_web(c)

    if re.search(r"\bsolicitud(?:es)?\b|\bconsultas? de (?:clientes?|usuarios?)\b|\bclientes? (?:esperando|esperan|pidieron|pidio)\b", t) and not re.search(r"\bcomo\b", t):
        return _solicitudes(c, t)

    # Gráficos y estadísticas: están en «Reportes» (aquí solo se adelanta lo básico)
    if re.search(r"\bgrafic\w*|\bestadistic\w*|\btendencias?\b|\bevolucion\b|\bdashboard\b|\bcurva de ventas\b|\bventas por (?:dia|mes|semana|vendedor|metodo)\b", t):
        if not _tiene(c, "reportes.ver"):
            return _r("Tu usuario no tiene permiso para ver los reportes. Si lo necesitas, pídeselo a quien administra tu empresa.")
        return _r("Los gráficos de ventas (por día, por método de pago y por vendedor) están en la pantalla «Reportes»: elige las fechas y toca «Generar reporte». "
                  "Desde aquí te puedo adelantar lo básico:",
                  ir={"seccion": "reportes", "etiqueta": "Abrir Reportes"}, sugerencias=[x for x in ("Resumen de hoy", "Más vendidos", "Menos vendidos") if x == "Menos vendidos" or x in _menu(c)])

    # Ayuda de uso («cómo…», «quiero…», exportar, trabajadores…)
    if re.search(r"\b(?:como|donde|que hago|ayuda|pasos|quiero|necesito|puedo|puedes|podria|se puede|me ayudas)\b|\b(?:excel|pdf|csv|exportar|descargar|trabajador(?:es)?|usuarios?)\b", t):
        r = _ayuda(c, t)
        if r:
            return r

    # Consultas del negocio
    per = _periodo(t)
    if re.search(r"\bmenos vendid|\bmenos ventas\b|\bpoco vendid|\bmenor(?:es)? ventas?\b|\bsin ventas?\b|\bno se (?:ha )?vend|\bnada vendid|\bse vend\w* menos\b|\bvendemos menos\b|\bbaja rotacion\b|\bmenos rotacion\b|\bmenos salida\b", t):
        return _menos_vendidos(c, per)
    if re.search(r"\bmas vendid|\btop\b|\bvendemos mas\b", t):
        return _mas_vendidos(c, per)
    if re.search(r"\bagotad|\bstock bajo\b|\bpoco stock\b|\balertas?\b|\bque falta\b|\bfaltan\b|\bpor reponer\b", t):
        return _alertas(c)
    if re.search(r"\bresumen\b|\bcomo vamos\b|\bcomo va\b|\bvendido hoy\b", t) and not re.search(r"\bcaja\b", t):
        return _resumen(c)
    if re.search(r"\bquien\b.*\bvend|\bcuanto\s+(?:vendio|ha vendido|facturo)\b", t) or (
            re.search(r"\bventas?\b|\bvendimos\b|\bvendi\b|\bfacturamos\b|\bcuanto (?:vendimos|vendi|llevamos)\b|\bingresos\b", t) and per):
        return _ventas_periodo(c, t, per)
    if re.search(r"\bcuanto (?:vendimos|vendi|llevamos)\b", t):
        return _ventas_periodo(c, t, _periodo("hoy"))
    if re.search(r"\bcaja\b", t) and len(t.split()) <= 4 and not re.search(r"\bcomo\b", t):
        return _caja(c)

    r = _consulta_producto(c, t)
    if r:
        return r
    r = _ayuda(c, t)
    if r:
        return r
    _anotar_no_entendido(c, original)
    return _r("No entendí bien. Puedo consultar un producto («¿cuánto queda de cera?»), darte el resumen del día, explicarte cómo hacer algo en el sistema o hacer un ajuste, una entrada o una venta con tu confirmación.",
              sugerencias=_sugerencias(c))


def confirmar(c, token: str, aceptar: bool) -> dict:
    """Ejecuta (o descarta) la acción pendiente. Solo la puede confirmar quien la pidió, dentro de su vigencia."""
    with _LOCK:
        p = _PENDIENTES.pop(str(token or ""), None)
    if p is None or p["vence"] < time.time() or p["uid"] != c.u["id"] or p["emp"] != c.emp:
        return _r("Esa acción ya venció o no existe. Vuelve a pedírmela si todavía la necesitas.")
    if not aceptar:
        return _r("Listo, no hice ningún cambio.")
    d, a = p["datos"], p["accion"]
    try:
        if a == "ajuste":
            if not _tiene(c, "inventario.ajustar"):
                return _sin_permiso("ajustar el stock")
            r = erp.ajustar_stock(c.emp, c.u, d["pid"], d["stock"], "Ajuste pedido desde el asistente interno", c.ip)
            return _r(f"Hecho: «{d['nombre']}» ahora tiene {r['stock']} unidad(es).")
        if a == "entrada":
            if not _tiene(c, "inventario.mover"):
                return _sin_permiso("registrar entradas de stock")
            r = erp.registrar_entrada(c.emp, c.u, d["pid"], d["cantidad"], "Entrada pedida desde el asistente interno", c.ip)
            return _r(f"Hecho: sumé {d['cantidad']} a «{d['nombre']}». Ahora hay {r['stock']} unidad(es).")
        if a == "venta":
            if not _tiene(c, "ventas.crear"):
                return _sin_permiso("registrar ventas")
            v = erp.crear_venta(c.emp, c.u, {"metodo_pago": d["pago"], "items": [{"producto_id": x["pid"], "cantidad": x["cantidad"]} for x in d["items"]]}, c.perms, c.ip)
            unidades = sum(x["cantidad"] for x in d["items"])
            return _r(f"Venta N° {v.get('numero', '')} registrada por {_pesos(v.get('total', 0))}. Descontó {unidades} unidad(es) del stock.")
        if a == "minimo":
            if not _tiene(c, "inventario.ajustar"):
                return _sin_permiso("cambiar el stock mínimo")
            erp.definir_stock_minimo(c.emp, c.u, d["pid"], d["minimo"], c.ip)
            return _r(f"Hecho: el stock mínimo de «{d['nombre']}» ahora es {d['minimo']}.")
        if a == "anular":
            if not _tiene(c, "ventas.anular"):
                return _sin_permiso("anular ventas")
            erp.anular_venta(c.emp, c.u, d["vid"], d["motivo"], c.ip)
            return _r(f"Hecho: la venta N° {d['numero']} quedó anulada y los productos volvieron al inventario.")
        if a == "pedido_estado":
            if not _tiene(c, "pedidos.gestionar"):
                return _sin_permiso("cambiar el estado de los pedidos")
            tienda.cambiar_estado(c.emp, c.u, d["vid"], d["estado"], c.ip)
            aviso = " Si el cliente dejó celular o correo, le avisamos automáticamente." if d["estado"] == "listo" else ""
            return _r(f"Hecho: el pedido N° {d['numero']} quedó «{tienda.ESTADOS[d['estado']]}»." + aviso)
        if a == "abrir_caja":
            if not _tiene(c, "caja.operar"):
                return _sin_permiso("abrir la caja")
            erp.abrir_caja(c.emp, c.u, d["monto"], "Abierta desde el asistente interno", c.ip)
            return _r(f"Caja abierta con {_pesos(d['monto'])}.")
        if a == "cerrar_caja":
            if not _tiene(c, "caja.operar"):
                return _sin_permiso("cerrar la caja")
            rep = erp.cerrar_caja(c.emp, c.u, d["monto"], "Cerrada desde el asistente interno", c.ip)
            cj = rep["caja"]
            dif = cj.get("diferencia") or 0
            estado = "El efectivo cuadra exacto." if dif == 0 else (f"Sobran {_pesos(dif)} respecto de lo esperado." if dif > 0 else f"Faltan {_pesos(-dif)} respecto de lo esperado.")
            if _tiene(c, "caja.ver"):
                return _r(f"Caja cerrada con {_pesos(d['monto'])} contados. {estado} Descarga el cierre del día:",
                          descargas=_descargas_caja(cj["id"], str(cj["fecha"]), [(fm, etq) for fm, etq, _ in _FORMATOS_CAJA]))
            return _r(f"Caja cerrada con {_pesos(d['monto'])} contados. {estado}")
    except ErrorNegocio as e:
        return _r("No pude hacerlo: " + e.mensaje)
    return _r("No reconocí esa acción.")
