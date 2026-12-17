"""Privacidad y protección de datos personales (Ley 21.719 de Chile).

IMPORTANTE: los textos de este módulo son un BORRADOR técnico para que lo revise un abogado antes de publicarlo.
No constituyen asesoría legal.

Qué resuelve:
  1. Aviso de privacidad por empresa (`/privacidad?empresa=pits`) y frase corta para el chat.
  2. Consentimiento: cada solicitud, cotización, pedido o contacto guarda cuándo y con qué versión del aviso se aceptó.
  3. Conservación: plazos por tipo de dato y limpieza automática diaria (se anonimiza o se borra).
  4. Derechos de las personas (acceso, supresión): exportar o borrar todo lo que hay de un correo o teléfono, y «borrar mis datos» desde el chat.
Qué NO guarda: nada de lo que se anonimiza se puede recuperar (las ventas se conservan por razones contables, pero sin el nombre ni el contacto).
"""
import html
import json
import os
import re
import threading
import time
from datetime import timedelta

import base
from base import ErrorNegocio, auditar, lectura, transaccion

VERSION_AVISO = "2026-12-borrador-1"
ANONIMO = "(anonimizado)"

# Días que se conserva cada tipo de dato antes de anonimizarlo o borrarlo. Se pueden cambiar con variables de entorno
# (LIA_RET_<CLAVE>, por ejemplo LIA_RET_SOLICITUDES=90) o en config.json -> "retencion".
RETENCION_DEFECTO = {
    "conversaciones": (90, "Conversaciones del chatbot (texto de los mensajes)"),
    "solicitudes": (180, "Solicitudes de atención cerradas (nombre, teléfono, correo y chat con el equipo)"),
    "solicitudes_abiertas": (365, "Solicitudes que nunca se cerraron"),
    "cotizaciones": (90, "Correo de contacto de las cotizaciones"),
    "pedidos": (90, "Nombre y contacto de pedidos de la tienda ya retirados"),
    "formulario": (365, "Solicitudes del formulario de contacto de la página"),
    "no_entendido": (90, "Frases que el asistente interno no entendió"),
    "busquedas": (180, "Búsquedas sin resultado (no contienen datos personales)"),
}
MIN_DIAS, MAX_DIAS = 7, 3650


def dias(clave: str, config: dict = None) -> int:
    """Plazo vigente de `clave`: variable de entorno > config.json > valor por defecto, siempre entre 7 y 3650 días."""
    defecto = RETENCION_DEFECTO[clave][0]
    crudo = os.environ.get("LIA_RET_" + clave.upper())
    if crudo is None:
        crudo = ((config or _config()).get("retencion") or {}).get(clave)
    try:
        v = int(crudo)
    except (TypeError, ValueError):
        v = defecto
    return max(MIN_DIAS, min(MAX_DIAS, v))


def _config() -> dict:
    try:
        with open(os.path.join(base.BASE_DIR, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def plazos(config: dict = None) -> list:
    return [{"clave": k, "dias": dias(k, config), "descripcion": d} for k, (_, d) in RETENCION_DEFECTO.items()]


# ---------------------------------------------------------------- aviso de privacidad
def _empresa(empresa_id: int) -> dict:
    import empresas
    with lectura() as c:
        f = c.execute("SELECT id, codigo, nombre FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if not f:
        raise ErrorNegocio("Empresa no encontrada.", 404)
    cfg = empresas.obtener_config(empresa_id)
    return {"id": f["id"], "codigo": f["codigo"], "nombre": f["nombre"],
            "responsable": cfg.get("privacidad_responsable") or f["nombre"],
            "correo": cfg.get("privacidad_correo") or ""}


def aviso(empresa_id: int) -> dict:
    """Texto del aviso de privacidad de una empresa, en secciones. BORRADOR para revisión legal."""
    e = _empresa(empresa_id)
    p = {k: dias(k) for k in RETENCION_DEFECTO}
    contacto = e["correo"] or "el correo de contacto de la tienda"
    secciones = [
        {"titulo": "Quién es responsable de tus datos",
         "parrafos": [f"{e['responsable']} es responsable del tratamiento de los datos personales que entregas por este sitio, el chat, la tienda y el tótem. "
                      f"Para consultas sobre tus datos escribe a {contacto}."]},
        {"titulo": "Qué datos recogemos y para qué",
         "parrafos": ["Solo pedimos datos cuando son necesarios para lo que solicitas:",
                      "• Nombre, teléfono o correo: para que una persona del equipo te responda cuando pides hablar con alguien o dejas una consulta.",
                      "• Correo: para enviarte una cotización o hacerle seguimiento si lo pides.",
                      "• Nombre, correo y celular en un pedido de la tienda: para enviarte la confirmación con tu código QR y avisarte por SMS cuando esté listo para retirar.",
                      "• Lo que escribes en el chat (por ejemplo, los productos que buscas): para responderte y mejorar la atención.",
                      "No usamos tus datos para publicidad ni los vendemos."]},
        {"titulo": "Por qué podemos usarlos",
         "parrafos": ["Los usamos porque nos los entregas voluntariamente y aceptas este aviso al enviarlos. Puedes retirar tu consentimiento cuando quieras."]},
        {"titulo": "Cuánto tiempo los guardamos",
         "parrafos": [f"• Texto de las conversaciones del chatbot: {p['conversaciones']} días.",
                      f"• Solicitudes de atención (nombre, contacto y chat con el equipo): {p['solicitudes']} días después de cerrarse.",
                      f"• Correo de una cotización: {p['cotizaciones']} días.",
                      f"• Nombre y contacto de un pedido de la tienda: {p['pedidos']} días después de retirarlo.",
                      f"• Formulario de contacto de la página: {p['formulario']} días.",
                      "Pasado el plazo, los datos personales se borran o se anonimizan. Las ventas se conservan por razones contables, sin tu nombre ni tu contacto."]},
        {"titulo": "Con quién los compartimos",
         "parrafos": ["Solo con proveedores que hacen posible el servicio y bajo nuestras instrucciones: el servicio de alojamiento del sistema y, cuando corresponde, "
                      "el servicio de correo con el que te enviamos mensajes. No entregamos tus datos a otras empresas para sus propios fines."]},
        {"titulo": "Tus derechos",
         "parrafos": ["Puedes pedir en cualquier momento acceso a tus datos, que los corrijamos, que los eliminemos, que dejemos de usarlos o una copia en formato portable.",
                      "Desde el chat puedes escribir «borrar mis datos» y eliminamos lo que quedó asociado a esa conversación. "
                      f"Para el resto, escribe a {contacto} indicando el correo o teléfono que dejaste.",
                      "Si crees que no respetamos tus derechos, puedes reclamar ante la Agencia de Protección de Datos Personales."]},
        {"titulo": "Seguridad y cookies",
         "parrafos": ["Protegemos los datos con acceso por usuario y contraseña, separación entre empresas y registro de las acciones importantes. "
                      "Usamos el almacenamiento del navegador solo para recordar tu carrito y tu nombre en este dispositivo; no usamos cookies de publicidad."]},
        {"titulo": "Cambios",
         "parrafos": [f"Si cambiamos este aviso, publicaremos la nueva versión en esta página. Versión actual: {VERSION_AVISO}."]},
    ]
    return {"empresa": e["nombre"], "codigo": e["codigo"], "version": VERSION_AVISO, "borrador": True,
            "responsable": e["responsable"], "correo": e["correo"], "secciones": secciones}


def aviso_html(empresa_id: int) -> str:
    a = aviso(empresa_id)
    cuerpo = []
    for s in a["secciones"]:
        cuerpo.append(f"<h2>{html.escape(s['titulo'])}</h2>")
        lista = [x for x in s["parrafos"] if x.startswith("•")]
        for par in s["parrafos"]:
            if par.startswith("•"):
                continue
            cuerpo.append(f"<p>{html.escape(par)}</p>")
        if lista:
            cuerpo.append("<ul>" + "".join(f"<li>{html.escape(x.lstrip('• '))}</li>" for x in lista) + "</ul>")
    return ("<!doctype html><html lang='es'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>Aviso de privacidad · {html.escape(a['empresa'])}</title>"
            "<style>body{font-family:system-ui,sans-serif;max-width:760px;margin:0 auto;padding:24px;line-height:1.55;color:#1f2a1f;background:#faf7ef}"
            "h1{font-size:1.5rem}h2{font-size:1.1rem;margin-top:1.6rem}.borrador{background:#fff3cd;border:1px solid #e0c36a;padding:10px 14px;border-radius:10px;font-size:.9rem}"
            "small{color:#667}</style></head><body>"
            f"<h1>Aviso de privacidad · {html.escape(a['empresa'])}</h1>"
            "<p class='borrador'><b>Borrador.</b> Este texto debe ser revisado por un abogado antes de su publicación definitiva.</p>"
            + "".join(cuerpo) + f"<p><small>Versión {html.escape(a['version'])}</small></p></body></html>")


def consentir(tabla: str, columna_id: str, id_valor):
    """Anota el consentimiento en su propia transacción. Un fallo aquí nunca debe impedir guardar lo que pidió la persona."""
    try:
        with transaccion() as c:
            marcar_consentimiento(c, tabla, columna_id, id_valor)
    except Exception as e:  # noqa: BLE001
        print(f"[privacidad] no se pudo anotar el consentimiento: {type(e).__name__}")


def codigo_de(empresa_id: int) -> str:
    try:
        return _empresa(empresa_id)["codigo"]
    except Exception:  # noqa: BLE001
        return "pits"


_PIDE_DATOS = re.compile(r"nombre y un (?:tel[eé]fono|correo)|¿C[oó]mo te llamas|¿A qu[eé] correo|agregu[eé] tus datos|Gracias, \S+\. Avis[eé]|Guard[eé] ese correo|nombre y un correo")


def con_aviso(respuesta: str, empresa_id: int) -> str:
    """Si la respuesta del chat pide o confirma datos personales, le agrega la frase de privacidad (una sola vez)."""
    if respuesta and "/privacidad" not in respuesta and _PIDE_DATOS.search(respuesta):
        return respuesta.rstrip() + "\n" + frase_chat(codigo_de(empresa_id))
    return respuesta


def frase_chat(codigo: str = "pits") -> str:
    """Línea corta que acompaña a toda pregunta de datos personales dentro del chat (sin rutas ni enlaces que no se pueden tocar)."""
    return ("🔒 Usaremos tus datos solo para contactarte por esta consulta, y los borramos pasado un tiempo. "
            "Escribe «privacidad» para saber cómo los cuidamos o «borrar mis datos» para eliminarlos ahora.")


def respuesta_privacidad(empresa_id: int) -> str:
    """Lo que se contesta en el chat cuando alguien pregunta por sus datos: qué se guarda, por cuánto tiempo y cómo borrarlo."""
    d_chat, d_sol = dias("conversaciones"), dias("solicitudes")
    texto = ("🔒 Solo pedimos tus datos cuando hace falta, por ejemplo para que una persona del equipo te responda. "
             f"Las conversaciones se borran solas a los {d_chat} días y las solicitudes de contacto a los {d_sol} días. "
             "Si quieres que los eliminemos ahora, escribe «borrar mis datos».")
    base = os.environ.get("LIA_URL_PUBLICA", "").strip().rstrip("/")
    if base:
        texto += f" Aviso completo: {base}/privacidad?empresa={codigo_de(empresa_id)}"
    return texto


_RE_BORRAR = re.compile(r"\b(?:borr\w+|elimin\w+|suprim\w+|quit\w+)\b.{0,25}\b(?:mis datos|mi informacion|mi correo|mi telefono|mi contacto|mi nombre)\b|\bmis datos\b.{0,25}\b(?:borr\w+|elimin\w+)\b")
_RE_PRIVACIDAD = re.compile(r"\bprivacidad\b|\bdatos personales\b|\bproteccion de datos\b|\bque hacen con mis datos\b")


def pide_borrar_datos(texto_plegado: str) -> bool:
    return bool(_RE_BORRAR.search(texto_plegado))


def pide_privacidad(texto_plegado: str) -> bool:
    return bool(_RE_PRIVACIDAD.search(texto_plegado)) and not pide_borrar_datos(texto_plegado)


# ---------------------------------------------------------------- consentimiento
def marcar_consentimiento(c, tabla: str, columna_id: str, id_valor):
    """Anota cuándo se aceptó el aviso y con qué versión. Solo tablas conocidas."""
    if tabla not in ("derivaciones", "tienda_pedidos", "cotizaciones", "solicitudes"):
        raise ValueError(tabla)
    c.execute(f"UPDATE {tabla} SET consentimiento_en=?, aviso_version=? WHERE {columna_id}=?", (base.ahora_iso(), VERSION_AVISO, id_valor))


# ---------------------------------------------------------------- limpieza por plazos
def _corte(clave: str, config: dict = None) -> str:
    return (base.ahora() - timedelta(days=dias(clave, config))).isoformat(timespec="seconds")


def _ids(c, sql: str, params=()) -> list:
    return [f[0] for f in c.execute(sql, params).fetchall()]


def _en(ids: list) -> str:
    return "(" + ",".join(str(int(i)) for i in ids) + ")"


def purgar(config: dict = None) -> dict:
    """Anonimiza o borra los datos personales que superaron su plazo. Se puede ejecutar las veces que se quiera."""
    res = {}
    # 1) solicitudes de atención: se anonimiza el contacto y se borra el chat con el equipo
    with transaccion() as c:
        corte_c, corte_a = _corte("solicitudes", config), _corte("solicitudes_abiertas", config)
        ids = _ids(c, "SELECT id FROM derivaciones WHERE contacto_nombre != ? AND ((estado='cerrada' AND COALESCE(cerrada_en, actualizada) < ?) "
                      "OR (estado != 'cerrada' AND actualizada < ?))", (ANONIMO, corte_c, corte_a))
        if ids:
            lote = _en(ids)
            c.execute(f"DELETE FROM derivacion_chat WHERE derivacion_id IN {lote}")
            c.execute(f"UPDATE derivacion_hist SET nota='' WHERE derivacion_id IN {lote}")
            c.execute(f"UPDATE derivaciones SET contacto_nombre=?, contacto_telefono='', contacto_correo='', detalle='', contexto_json='[]', "
                      f"solucion='' WHERE id IN {lote}", (ANONIMO,))
        res["solicitudes"] = len(ids)
    # 2) conversaciones del chatbot: se borra el texto
    with transaccion() as c:
        ids = _ids(c, "SELECT id FROM conversaciones WHERE actualizada < ?", (_corte("conversaciones", config),))
        if ids:
            lote = _en(ids)
            c.execute(f"UPDATE derivaciones SET conversacion_id=NULL WHERE conversacion_id IN {lote}")
            c.execute(f"DELETE FROM mensajes WHERE conversacion_id IN {lote}")
            c.execute(f"DELETE FROM conversaciones WHERE id IN {lote}")
        res["conversaciones"] = len(ids)
    # 3) cotizaciones: se quita el correo
    with transaccion() as c:
        n = c.execute("UPDATE cotizaciones SET contacto_correo='' WHERE contacto_correo != '' AND creada < ?", (_corte("cotizaciones", config),)).rowcount
        res["cotizaciones"] = n or 0
    # 4) pedidos de la tienda: se anonimiza el cliente (la venta se conserva)
    with transaccion() as c:
        corte = _corte("pedidos", config)
        filas = c.execute("SELECT venta_id FROM tienda_pedidos WHERE nombre != ? AND estado IN ('retirado','anulado') AND actualizado < ?", (ANONIMO, corte)).fetchall()
        ids = [f[0] for f in filas]
        if ids:
            lote = _en(ids)
            c.execute(f"UPDATE tienda_pedidos SET nombre=?, contacto='', correo='', telefono='', codigo='' WHERE venta_id IN {lote}", (ANONIMO,))
            c.execute(f"UPDATE erp_ventas SET cliente=? WHERE id IN {lote}", ("Cliente web (anonimizado)",))
        res["pedidos"] = len(ids)
        c.execute("DELETE FROM notificaciones_log WHERE creado < ?", (corte,))          # registro de avisos al cliente: mismo plazo que los pedidos
    # 5) formulario de contacto de la página, frases no entendidas y búsquedas sin resultado
    with transaccion() as c:
        res["formulario"] = c.execute("DELETE FROM solicitudes WHERE creada < ?", (_corte("formulario", config),)).rowcount or 0
        res["no_entendido"] = c.execute("DELETE FROM asistente_no_entendido WHERE creado < ?", (_corte("no_entendido", config),)).rowcount or 0
        res["busquedas"] = c.execute("DELETE FROM busquedas_sin_resultado WHERE ultima < ?", (_corte("busquedas", config),)).rowcount or 0
        c.execute("INSERT INTO privacidad_log (ejecutada, resumen) VALUES (?,?)", (base.ahora_iso(), json.dumps(res)))
        c.execute("DELETE FROM privacidad_log WHERE id NOT IN (SELECT id FROM privacidad_log ORDER BY id DESC LIMIT 60)")
    return res


def ultimas_limpiezas(n: int = 5) -> list:
    with lectura() as c:
        filas = c.execute("SELECT ejecutada, resumen FROM privacidad_log ORDER BY id DESC LIMIT ?", (n,)).fetchall()
    return [{"ejecutada": f["ejecutada"], "resumen": json.loads(f["resumen"] or "{}")} for f in filas]


_hilo = {"activo": False}


def iniciar_limpieza_diaria(intervalo_seg: int = 6 * 3600):
    """Limpieza en segundo plano: al arrancar y luego cada 6 horas. Un fallo no detiene el servicio."""
    if _hilo["activo"]:
        return
    _hilo["activo"] = True

    def bucle():
        time.sleep(30)
        while True:
            try:
                purgar()
            except Exception as e:  # noqa: BLE001
                print(f"[privacidad] la limpieza falló: {type(e).__name__}")
            time.sleep(intervalo_seg)
    threading.Thread(target=bucle, daemon=True, name="privacidad-limpieza").start()


# ---------------------------------------------------------------- derechos de las personas
def _digitos(t: str) -> str:
    return re.sub(r"\D", "", t or "")


def _coincide_contacto(consulta: dict, correo: str, telefono: str) -> bool:
    if consulta.get("correo") and (correo or "").strip().lower() == consulta["correo"]:
        return True
    d = _digitos(consulta.get("telefono"))
    return bool(d) and len(d) >= 8 and _digitos(telefono).endswith(d[-8:])


def _consulta(valor: str) -> dict:
    v = (valor or "").strip()
    if "@" in v and re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}", v):
        return {"correo": v.lower(), "telefono": ""}
    if len(_digitos(v)) >= 8:
        return {"correo": "", "telefono": v}
    raise ErrorNegocio("Escribe el correo completo o el teléfono (mínimo 8 dígitos) de la persona.")


def _buscar(c, empresa_id: int, q: dict) -> dict:
    deriv = [f for f in c.execute("SELECT id, creada, estado, motivo, contacto_nombre, contacto_telefono, contacto_correo, detalle, consentimiento_en "
                                  "FROM derivaciones WHERE empresa_id=? AND contacto_nombre != ? ORDER BY id DESC LIMIT 5000", (empresa_id, ANONIMO)).fetchall()
             if _coincide_contacto(q, f["contacto_correo"], f["contacto_telefono"])]
    cots = [f for f in c.execute("SELECT id, creada, total, contacto_correo FROM cotizaciones WHERE empresa_id=? AND contacto_correo != '' ORDER BY id DESC LIMIT 5000",
                                 (empresa_id,)).fetchall() if _coincide_contacto(q, f["contacto_correo"], "")]
    peds = [f for f in c.execute("SELECT venta_id, actualizado, nombre, contacto, correo, telefono, estado FROM tienda_pedidos WHERE empresa_id=? AND nombre != ? ORDER BY venta_id DESC LIMIT 5000",
                                 (empresa_id, ANONIMO)).fetchall()
            if _coincide_contacto(q, f["correo"] or f["contacto"], f["telefono"] or f["contacto"])]
    return {"derivaciones": deriv, "cotizaciones": cots, "pedidos": peds}


def exportar(empresa_id: int, valor: str, actor: dict = None, ip: str = "") -> dict:
    """Todo lo que la empresa tiene de una persona (derecho de acceso). Queda anotado en la auditoría, sin el dato."""
    q = _consulta(valor)
    with transaccion() as c:
        r = _buscar(c, empresa_id, q)
        chat = {}
        for d in r["derivaciones"]:
            chat[d["id"]] = [{"autor": m["autor"], "texto": m["texto"], "fecha": m["creado"]} for m in
                             c.execute("SELECT autor, texto, creado FROM derivacion_chat WHERE derivacion_id=? ORDER BY id", (d["id"],)).fetchall()]
        auditar(c, empresa_id, actor, "privacidad.exportar", "persona", "", {"solicitudes": len(r["derivaciones"]), "cotizaciones": len(r["cotizaciones"]), "pedidos": len(r["pedidos"])}, ip)
    return {
        "consulta": "correo" if q["correo"] else "teléfono",
        "solicitudes": [{"id": d["id"], "fecha": d["creada"], "estado": d["estado"], "motivo": d["motivo"], "nombre": d["contacto_nombre"],
                         "telefono": d["contacto_telefono"], "correo": d["contacto_correo"], "detalle": d["detalle"],
                         "consentimiento": d["consentimiento_en"] or "", "conversacion_con_el_equipo": chat.get(d["id"], [])} for d in r["derivaciones"]],
        "cotizaciones": [{"id": x["id"], "fecha": x["creada"], "total": x["total"], "correo": x["contacto_correo"]} for x in r["cotizaciones"]],
        "pedidos": [{"numero": x["venta_id"], "fecha": x["actualizado"], "nombre": x["nombre"], "contacto": x["contacto"], "estado": x["estado"]} for x in r["pedidos"]],
    }


def borrar(empresa_id: int, valor: str, actor: dict = None, ip: str = "") -> dict:
    """Elimina los datos personales de una persona (derecho de supresión). No se puede deshacer."""
    q = _consulta(valor)
    with transaccion() as c:
        r = _buscar(c, empresa_id, q)
        for d in r["derivaciones"]:
            c.execute("DELETE FROM derivacion_chat WHERE derivacion_id=?", (d["id"],))
            c.execute("UPDATE derivacion_hist SET nota='' WHERE derivacion_id=?", (d["id"],))
            c.execute("UPDATE derivaciones SET contacto_nombre=?, contacto_telefono='', contacto_correo='', detalle='', contexto_json='[]', solucion='' WHERE id=?",
                      (ANONIMO, d["id"]))
        for x in r["cotizaciones"]:
            c.execute("UPDATE cotizaciones SET contacto_correo='' WHERE id=?", (x["id"],))
        for x in r["pedidos"]:
            c.execute("UPDATE tienda_pedidos SET nombre=?, contacto='', correo='', telefono='', codigo='' WHERE venta_id=?", (ANONIMO, x["venta_id"]))
            c.execute("UPDATE erp_ventas SET cliente=? WHERE id=?", ("Cliente web (anonimizado)", x["venta_id"]))
        res = {"solicitudes": len(r["derivaciones"]), "cotizaciones": len(r["cotizaciones"]), "pedidos": len(r["pedidos"])}
        auditar(c, empresa_id, actor, "privacidad.borrar", "persona", "", res, ip)
    return res


def borrar_de_sesion(empresa_id: int, sesion: str, canal: str = "web") -> int:
    """«Borrar mis datos» desde el chat: anonimiza lo que dejó esa conversación (solicitudes y cotizaciones de esa sesión)."""
    n = 0
    with transaccion() as c:
        for d in c.execute("SELECT id FROM derivaciones WHERE empresa_id=? AND canal=? AND sesion=? AND contacto_nombre != ?", (empresa_id, canal, sesion, ANONIMO)).fetchall():
            c.execute("DELETE FROM derivacion_chat WHERE derivacion_id=?", (d["id"],))
            c.execute("UPDATE derivacion_hist SET nota='' WHERE derivacion_id=?", (d["id"],))
            c.execute("UPDATE derivaciones SET contacto_nombre=?, contacto_telefono='', contacto_correo='', detalle='', contexto_json='[]', solucion='' WHERE id=?",
                      (ANONIMO, d["id"]))
            n += 1
        conv = [f[0] for f in c.execute("SELECT id FROM conversaciones WHERE sesion=? AND canal=? AND empresa_id=?", (sesion, canal, empresa_id)).fetchall()]
        for cid in conv:
            c.execute("UPDATE derivaciones SET conversacion_id=NULL WHERE conversacion_id=?", (cid,))
            c.execute("DELETE FROM mensajes WHERE conversacion_id=?", (cid,))
            c.execute("DELETE FROM conversaciones WHERE id=?", (cid,))
        n += len(conv)
        n += c.execute("UPDATE cotizaciones SET contacto_correo='' WHERE empresa_id=? AND sesion=? AND contacto_correo != ''", (empresa_id, sesion)).rowcount or 0
        auditar(c, empresa_id, None, "privacidad.borrar_sesion", "sesion", "", {"registros": n})
    return n


def resumen_panel(empresa_id: int) -> dict:
    e = _empresa(empresa_id)
    return {"aviso_url": f"/privacidad?empresa={e['codigo']}", "version": VERSION_AVISO, "borrador": True,
            "responsable": e["responsable"], "correo": e["correo"], "plazos": plazos(), "limpiezas": ultimas_limpiezas()}
