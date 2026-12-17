"""Avisos al cliente de la tienda web: correo de confirmación con código QR y recordatorio por SMS.

Qué hace
  1. Al lanzar el pedido: correo con el detalle y un código QR para retirarlo (si el cliente dejó correo).
  2. Cuando el equipo marca el pedido «listo para retirar»: SMS (si dejó celular) y correo (si dejó correo).
  3. Si pasan N días sin retirarlo: un único recordatorio por SMS (o por correo si no dejó celular).
  4. Si el pedido se cancela: correo avisándolo.
Todo se envía en segundo plano: un aviso que falla NUNCA afecta la compra ni el trabajo del equipo.

Qué necesita (todo opcional; sin esto simplemente no se envía y queda anotado en el registro)
  Correo: PITS_SMTP_USER y PITS_SMTP_PASS (las mismas que ya usa el resto del sistema).
  SMS:    LIA_SMS_SID, LIA_SMS_TOKEN y LIA_SMS_DESDE (cuenta de Twilio: SID, token y número o remitente).
          Las claves se guardan solo en /etc/lia.env; nunca en el código ni en la base de datos.
Privacidad: se avisa solo a quien aceptó el aviso al comprar; el registro de envíos guarda el destino enmascarado
(ej. j***@gmail.com, +56 9 **** 1234) y se borra junto con los pedidos.
"""
import base64
import html
import io
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta

import base
import plataforma
from base import ErrorNegocio, ahora_iso, lectura, transaccion

DIAS_RECORDATORIO_DEFECTO = 2
RE_CORREO = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}")
_hilo = {"activo": False}


# ---------------------------------------------------------------- configuración
def sms_configurado() -> bool:
    return all(os.environ.get(k, "").strip() for k in ("LIA_SMS_SID", "LIA_SMS_TOKEN", "LIA_SMS_DESDE"))


def correo_configurado() -> bool:
    return plataforma.correo_configurado()


def _config(empresa_id: int) -> dict:
    import empresas
    cfg = empresas.obtener_config(empresa_id)
    return {"activo": cfg.get("tienda_avisos_activo", True) is not False,
            "dias": int(cfg.get("tienda_recordatorio_dias", DIAS_RECORDATORIO_DEFECTO)),
            "retiro": str(cfg.get("tienda_retiro_info") or "")}


# ---------------------------------------------------------------- datos de contacto
def normalizar_telefono(valor) -> str:
    """Celular en formato internacional (+569XXXXXXXX). Devuelve '' si no sirve para SMS (por ejemplo, un fijo o un número corto)."""
    v = str(valor or "").strip()
    if not v:
        return ""
    digitos = re.sub(r"\D", "", v)
    if v.startswith("+"):
        return "+" + digitos if 8 <= len(digitos) <= 15 else ""
    if digitos.startswith("56") and len(digitos) == 11:
        return "+" + digitos
    if len(digitos) == 9 and digitos.startswith("9"):
        return "+56" + digitos
    if len(digitos) == 8:                      # «1234 5678» sin el 9 inicial: se asume celular chileno
        return "+569" + digitos
    return ""


def enmascarar(destino: str) -> str:
    d = str(destino or "")
    if "@" in d:
        usuario, _, dominio = d.partition("@")
        return (usuario[:1] + "***@" + dominio)[:80]
    digitos = re.sub(r"\D", "", d)
    return ("+" + digitos[:2] + " " + digitos[2:3] + " **** " + digitos[-4:])[:40] if len(digitos) >= 8 else "***"


# ---------------------------------------------------------------- código QR (sin librerías nuevas: usa reportlab y Pillow, que ya se instalan)
def texto_qr(codigo_empresa: str, numero: int, token: str) -> str:
    return f"{str(codigo_empresa).upper()}-{int(numero)}-{token}"


def generar_qr_png(texto: str, modulo: int = 8, borde: int = 4) -> bytes:
    from PIL import Image, ImageDraw
    from reportlab.graphics.barcode import qrencoder
    q = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    q.addData(str(texto))
    q.make()
    n = q.getModuleCount()
    lado = (n + 2 * borde) * modulo
    img = Image.new("RGB", (lado, lado), "white")
    pincel = ImageDraw.Draw(img)
    for f in range(n):
        for c in range(n):
            if q.isDark(f, c):
                x, y = (c + borde) * modulo, (f + borde) * modulo
                pincel.rectangle([x, y, x + modulo - 1, y + modulo - 1], fill="black")
    salida = io.BytesIO()
    img.save(salida, "PNG")
    return salida.getvalue()


def token_nuevo() -> str:
    """Código de retiro de 8 caracteres (0-9 y a-f). Siempre lleva al menos una letra para no confundirse con un número de pedido."""
    while True:
        t = secrets.token_hex(4)
        if not t.isdigit():
            return t


def codigo_visible(token: str) -> str:
    """Lo que ve el cliente: el código en mayúsculas (B332B837). El número interno del pedido no se muestra."""
    return str(token or "").upper()


def leer_qr(texto: str):
    """Descompone lo que lee un lector de QR («PITS-123-ab12cd34») o lo que dice el cliente («B332B837») en (número o None, código); None si no es un código de pedido."""
    t = str(texto or "")
    m = re.fullmatch(r"\s*[A-Za-z0-9_]{2,20}-(\d{1,9})(?:-([0-9a-f]{8}))?\s*", t, re.I)
    if m:
        return int(m.group(1)), (m.group(2) or "").lower()
    m = re.fullmatch(r"\s*([0-9a-f]{8})\s*", t, re.I)
    return (None, m.group(1).lower()) if m and not m.group(1).isdigit() else None


# ---------------------------------------------------------------- envío
def enviar_sms(telefono: str, texto: str) -> str:
    """SMS por Twilio con la librería estándar. Devuelve 'enviado', 'no_configurado', 'telefono_no_valido' o 'error: Tipo'. Nunca lanza errores."""
    if not sms_configurado():
        return "no_configurado"
    destino = normalizar_telefono(telefono)
    if not destino:
        return "telefono_no_valido"
    try:
        sid, token, desde = (os.environ[k].strip() for k in ("LIA_SMS_SID", "LIA_SMS_TOKEN", "LIA_SMS_DESDE"))
        url = f"https://api.twilio.com/2010-04-01/Accounts/{urllib.parse.quote(sid)}/Messages.json"
        cuerpo = urllib.parse.urlencode({"To": destino, "From": desde, "Body": texto}).encode()
        req = urllib.request.Request(url, data=cuerpo, method="POST")
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{sid}:{token}".encode()).decode())
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        with urllib.request.urlopen(req, timeout=15) as r:      # noqa: S310 - la URL es fija (api.twilio.com)
            return "enviado" if 200 <= r.status < 300 else f"error: HTTP{r.status}"
    except urllib.error.HTTPError as e:
        return f"error: HTTP{e.code}"
    except Exception as e:      # noqa: BLE001 - nunca se devuelve el texto del error: podría incluir datos sensibles
        return "error: " + type(e).__name__


def enviar_correo(destino: str, asunto: str, texto: str, html_cuerpo: str = "", imagenes=None) -> str:
    return plataforma.enviar_correo([destino], asunto, texto, html=html_cuerpo or None, imagenes=imagenes)


def _registrar(empresa_id: int, numero, canal: str, evento: str, destino: str, estado: str):
    try:
        with transaccion() as c:
            c.execute("INSERT INTO notificaciones_log (empresa_id, pedido_numero, canal, evento, destino, estado, creado) VALUES (?,?,?,?,?,?,?)",
                      (empresa_id, numero, canal, evento, enmascarar(destino), estado[:60], ahora_iso()))
    except Exception as e:      # noqa: BLE001
        print(f"[notificaciones] no se pudo anotar el envío: {type(e).__name__}")


# ---------------------------------------------------------------- datos del pedido
def _pedido(empresa_id: int, venta_id: int):
    with lectura() as c:
        f = c.execute("SELECT v.id, v.numero, v.total, t.nombre, t.correo, t.telefono, t.codigo, t.estado, t.avisado_listo_en, t.recordatorio_en, e.codigo emp_codigo, e.nombre emp_nombre "
                      "FROM erp_ventas v JOIN tienda_pedidos t ON t.venta_id = v.id JOIN empresas e ON e.id = v.empresa_id WHERE v.id = ? AND v.empresa_id = ?",
                      (venta_id, empresa_id)).fetchone()
        if f is None:
            return None
        p = dict(f)
        p["items"] = [dict(i) for i in c.execute("SELECT nombre, cantidad, precio_unitario, subtotal FROM erp_venta_items WHERE venta_id = ? ORDER BY id", (venta_id,)).fetchall()]
    return p


def _pesos(n) -> str:
    return "$" + f"{int(n or 0):,}".replace(",", ".")


def _ultimo_tramo(p: dict) -> str:
    return texto_qr(p["emp_codigo"], p["numero"], p["codigo"])


# ---------------------------------------------------------------- correos
def _html_correo(p: dict, titulo: str, intro: str, retiro: str, con_qr: bool) -> str:
    e = html.escape
    filas = "".join(f"<tr><td style='padding:4px 8px'>{e(i['nombre'])}</td><td style='padding:4px 8px;text-align:center'>{i['cantidad']}</td>"
                    f"<td style='padding:4px 8px;text-align:right'>{_pesos(i['subtotal'])}</td></tr>" for i in p["items"])
    qr = (f"<p style='text-align:center;margin:18px 0 4px'><img src='cid:qr' alt='Código QR de tu pedido' width='180' height='180' style='border:1px solid #ddd'></p>"
          f"<p style='text-align:center;margin:0;color:#555;font-size:13px'>Muestra este código en la tienda (o dinos tu nombre).<br>Código de retiro: <b style='font-family:monospace;font-size:16px'>{e(codigo_visible(p['codigo']))}</b></p>") if con_qr else ""
    info = f"<p style='color:#555;font-size:13px'>{e(retiro)}</p>" if retiro else ""
    return (f"<div style='font-family:Arial,Helvetica,sans-serif;max-width:520px;margin:auto;color:#222'>"
            f"<h2 style='color:#283627;margin-bottom:6px'>{e(titulo)}</h2><p>Hola {e(p['nombre'].split(' ')[0])}, {e(intro)}</p>"
            f"<table style='width:100%;border-collapse:collapse;border-top:1px solid #ddd;border-bottom:1px solid #ddd'>{filas}"
            f"<tr><td colspan='2' style='padding:6px 8px;text-align:right'><b>Total a pagar al retirar</b></td><td style='padding:6px 8px;text-align:right'><b>{_pesos(p['total'])}</b></td></tr></table>"
            f"{qr}{info}<p style='color:#888;font-size:12px;margin-top:22px'>Usamos tu correo solo para avisarte de este pedido. "
            f"Si quieres que borremos tus datos, responde este correo o escríbelo en el chat de nuestra página.</p>"
            f"<p style='color:#888;font-size:12px'>{e(p['emp_nombre'])}</p></div>")


def _texto_correo(p: dict, intro: str, retiro: str, con_qr: bool) -> str:
    lineas = [f"Hola {p['nombre'].split(' ')[0]}, {intro}", ""]
    lineas += [f"- {i['cantidad']} x {i['nombre']}: {_pesos(i['subtotal'])}" for i in p["items"]]
    lineas += [f"Total a pagar al retirar: {_pesos(p['total'])}"]
    if con_qr:
        lineas += ["", f"Código de retiro: {codigo_visible(p['codigo'])} (también puedes decir tu nombre en la tienda)"]
    if retiro:
        lineas += ["", retiro]
    lineas += ["", "Usamos tu correo solo para avisarte de este pedido. Si quieres que borremos tus datos, responde este correo."]
    return "\n".join(lineas)


def _correo_de_pedido(empresa_id: int, venta_id: int, evento: str):
    p = _pedido(empresa_id, venta_id)
    if p is None or not p["correo"]:
        return
    cfg = _config(empresa_id)
    textos = {
        "confirmacion": ("Recibimos tu pedido", "ya recibimos tu pedido. Te avisamos cuando esté listo para retirar.", True),
        "listo": ("Tu pedido está listo", "tu pedido ya está listo para retirar en la tienda.", True),
        "recordatorio": ("Recordatorio: tu pedido te espera", "tu pedido sigue esperándote en la tienda. Retíralo cuando puedas.", True),
        "anulado": ("Tu pedido fue cancelado", "tu pedido fue cancelado y no tiene ningún cobro. Si fue un error, escríbenos.", False),
    }
    titulo, intro, con_qr = textos[evento]
    asunto = f"{p['emp_nombre']}: {titulo}"
    imagenes = [("qr", generar_qr_png(_ultimo_tramo(p)))] if con_qr else None
    estado = enviar_correo(p["correo"], asunto, _texto_correo(p, intro, cfg["retiro"], con_qr),
                           _html_correo(p, titulo, intro, cfg["retiro"], con_qr), imagenes)
    _registrar(empresa_id, p["numero"], "correo", evento, p["correo"], estado)


def _sms_de_pedido(empresa_id: int, venta_id: int, evento: str):
    p = _pedido(empresa_id, venta_id)
    if p is None or not p["telefono"]:
        return False
    nombre = re.sub(r"[^\w .&-]", "", p["emp_nombre"])[:30]
    if evento == "listo":
        texto = f"{nombre}: tu pedido esta listo para retirar. Codigo de retiro: {codigo_visible(p['codigo'])}. Pago al retirar."
    else:
        texto = f"{nombre}: recordatorio, tu pedido te espera en la tienda. Codigo de retiro: {codigo_visible(p['codigo'])}. Pago al retirar."
    estado = enviar_sms(p["telefono"], texto)
    _registrar(empresa_id, p["numero"], "sms", evento, p["telefono"], estado)
    return estado == "enviado"


# ---------------------------------------------------------------- eventos (los llama tienda.py; siempre en segundo plano)
def _en_segundo_plano(funcion, *args):
    import atencion
    atencion.en_segundo_plano(funcion, *args)


def pedido_creado(empresa_id: int, venta_id: int):
    if _config(empresa_id)["activo"]:
        _en_segundo_plano(_correo_de_pedido, empresa_id, venta_id, "confirmacion")


def pedido_listo(empresa_id: int, venta_id: int):
    if _config(empresa_id)["activo"]:
        _en_segundo_plano(_aviso_listo, empresa_id, venta_id)


def _aviso_listo(empresa_id: int, venta_id: int):
    p = _pedido(empresa_id, venta_id)
    if p is None or p["avisado_listo_en"]:          # un pedido que vuelve a «listo» no genera un segundo aviso
        return
    _sms_de_pedido(empresa_id, venta_id, "listo")
    _correo_de_pedido(empresa_id, venta_id, "listo")
    with transaccion() as c:
        c.execute("UPDATE tienda_pedidos SET avisado_listo_en = ? WHERE venta_id = ?", (ahora_iso(), venta_id))


def pedido_anulado(empresa_id: int, venta_id: int):
    if _config(empresa_id)["activo"]:
        _en_segundo_plano(_correo_de_pedido, empresa_id, venta_id, "anulado")


def procesar_recordatorios() -> int:
    """Envía el recordatorio a los pedidos «listos» que llevan N días sin retirarse. Uno por pedido. Devuelve cuántos envió."""
    with lectura() as c:
        empresas_ids = [f[0] for f in c.execute("SELECT id FROM empresas WHERE activa = 1").fetchall()]
    enviados = 0
    for eid in empresas_ids:
        cfg = _config(eid)
        if not cfg["activo"] or cfg["dias"] <= 0:
            continue
        corte = (base.ahora() - timedelta(days=cfg["dias"])).strftime("%Y-%m-%dT%H:%M:%S")
        with lectura() as c:
            ids = [f[0] for f in c.execute("SELECT venta_id FROM tienda_pedidos WHERE empresa_id = ? AND estado = 'listo' AND recordatorio_en IS NULL "
                                           "AND COALESCE(avisado_listo_en, actualizado) < ? AND (telefono != '' OR correo != '') ORDER BY venta_id LIMIT 200", (eid, corte)).fetchall()]
        for vid in ids:
            with transaccion() as c:          # se marca primero: si algo falla, no se insiste en cada vuelta
                c.execute("UPDATE tienda_pedidos SET recordatorio_en = ? WHERE venta_id = ?", (ahora_iso(), vid))
            if not _sms_de_pedido(eid, vid, "recordatorio"):
                _correo_de_pedido(eid, vid, "recordatorio")        # sin celular o sin SMS configurado: llega por correo
            enviados += 1
    return enviados


def iniciar_recordatorios(intervalo_seg: int = 3600):
    """Revisa cada hora si hay pedidos para recordar. Un fallo no detiene el servicio."""
    if _hilo["activo"]:
        return
    _hilo["activo"] = True

    def bucle():
        time.sleep(60)
        while True:
            try:
                procesar_recordatorios()
            except Exception as e:      # noqa: BLE001
                print(f"[notificaciones] el recordatorio falló: {type(e).__name__}")
            time.sleep(intervalo_seg)
    threading.Thread(target=bucle, daemon=True, name="tienda-recordatorios").start()


# ---------------------------------------------------------------- panel
def resumen_panel(empresa_id: int) -> dict:
    cfg = _config(empresa_id)
    with lectura() as c:
        reg = [dict(f) for f in c.execute("SELECT pedido_numero, canal, evento, destino, estado, creado FROM notificaciones_log WHERE empresa_id = ? ORDER BY id DESC LIMIT 15", (empresa_id,)).fetchall()]
    return {"activo": cfg["activo"], "dias": cfg["dias"], "retiro": cfg["retiro"],
            "correo_listo": correo_configurado(), "sms_listo": sms_configurado(), "registro": reg}


def probar_correo(empresa_id: int, destino: str) -> dict:
    """Correo de prueba con un QR de ejemplo, para comprobar que el correo del servidor funciona."""
    destino = str(destino or "").strip()
    if not RE_CORREO.fullmatch(destino):
        raise ErrorNegocio("Tu usuario no tiene un correo válido guardado. Agrégalo en «Usuarios» para recibir la prueba.")
    if not correo_configurado():
        raise ErrorNegocio("El correo del servidor no está configurado (PITS_SMTP_USER y PITS_SMTP_PASS). Mira el README, sección «Avisos al cliente».")
    with lectura() as c:
        e = c.execute("SELECT codigo, nombre FROM empresas WHERE id = ?", (empresa_id,)).fetchone()
    p = {"numero": 0, "nombre": "Cliente de prueba", "total": 15990, "emp_codigo": e["codigo"], "emp_nombre": e["nombre"], "codigo": "0000abcd",
         "items": [{"nombre": "Producto de ejemplo", "cantidad": 1, "precio_unitario": 15990, "subtotal": 15990}]}
    cfg = _config(empresa_id)
    estado = enviar_correo(destino, f"{e['nombre']}: correo de prueba", _texto_correo(p, "esto es una prueba del aviso de pedidos.", cfg["retiro"], True),
                           _html_correo(p, "Correo de prueba", "esto es una prueba del aviso de pedidos.", cfg["retiro"], True), [("qr", generar_qr_png(_ultimo_tramo(p)))])
    _registrar(empresa_id, 0, "correo", "prueba", destino, estado)
    if estado != "enviado":
        raise ErrorNegocio("No se pudo enviar la prueba (" + estado.replace("error: ", "") + "). Revisa el usuario y la contraseña de aplicación del correo.")
    return {"ok": True, "destino": enmascarar(destino)}


def limpiar_registro(corte_iso: str) -> int:
    with transaccion() as c:
        return c.execute("DELETE FROM notificaciones_log WHERE creado < ?", (corte_iso,)).rowcount or 0
