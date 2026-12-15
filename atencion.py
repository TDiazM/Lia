"""
Atención en vivo: un trabajador atiende al cliente en el mismo chat del chatbot web.

Flujo:
  1. El cliente pide una persona (deja su nombre y, si quiere, teléfono o correo) -> se crea la solicitud (derivaciones.py).
  2. Se avisa por correo al administrador de la empresa, que asigna un trabajador (o un trabajador la toma).
  3. El trabajador asignado recibe un correo con los datos del cliente y un enlace directo (exige iniciar sesión).
  4. Si en 5 minutos nadie la asigna, se avisa a los trabajadores que pueden atender y UNO solo la toma.
  5. Mientras la atiende una persona, el bot no responde. El trabajador escribe desde el panel y el cliente lo ve en el chat.
  6. El trabajador anota la solución y cierra: el bot vuelve a responder.

Reglas de seguridad:
  - El cliente solo accede a los mensajes de SU sesión (identificador aleatorio de 128 bits generado en el navegador).
  - El trabajador solo ve solicitudes de su empresa y solo responde quien tiene asignada la solicitud.
  - Todo texto se guarda tal cual y se muestra como texto, nunca como HTML.
  - Los correos nunca impiden guardar la solicitud: si fallan, queda anotado en el historial.
"""
import os
import re
import threading
import time
from datetime import datetime, timedelta

import base
import derivaciones
from base import ErrorNegocio, ahora_iso, auditar, entero, fila_a_dict, filas_a_dicts, lectura, transaccion
import plataforma

ESCALAR_MIN = 5              # minutos sin asignar antes de avisar a los trabajadores
VENTANA_ESCALADA_MIN = 60    # no se avisan solicitudes más antiguas que esto (evita avisos masivos tras una actualización)
SIN_RESPUESTA_MIN = 5        # minutos sin respuesta humana antes de pedir teléfono o correo
MAX_TEXTO = 500
SINCRONO = False             # las pruebas lo activan: los correos se envían en el mismo hilo
# La conversación sigue abierta hasta que se cierra la solicitud: «Contactada» no corta el chat.
ESTADOS_CHAT = ("pendiente", "en_atencion", "contactada")
_SESION_VIVA = re.compile(r"^w[0-9a-f]{32}$")     # solo el widget web genera identificadores de este formato

_LIMITES = {}
_LIMITES_LOCK = threading.Lock()


# ---------------------------------------------------------------- utilidades
def limitar(clave: str, maximo: int, ventana: int = 60):
    """Límite simple de frecuencia: más de `maximo` peticiones en `ventana` segundos -> error 429."""
    ahora = time.time()
    with _LIMITES_LOCK:
        recientes = [t for t in _LIMITES.get(clave, []) if ahora - t < ventana]
        if len(recientes) >= maximo:
            _LIMITES[clave] = recientes
            raise ErrorNegocio("Demasiadas peticiones. Espera un momento.", 429)
        recientes.append(ahora)
        _LIMITES[clave] = recientes
        if len(_LIMITES) > 10000:
            for k in [k for k, v in _LIMITES.items() if not v or ahora - v[-1] > ventana]:
                _LIMITES.pop(k, None)


# ---------------------------------------------------------------- «escribiendo…» (se guarda en memoria: dura segundos)
_ESCRIBIENDO = {}
VENTANA_ESCRIBIENDO = 6          # segundos que se muestra «escribiendo…» después de la última tecla


def _marcar_escribiendo(did: int, quien: str):
    if len(_ESCRIBIENDO) > 2000:
        corte = time.time() - 60
        for k in [k for k, v in _ESCRIBIENDO.items() if v < corte]:
            _ESCRIBIENDO.pop(k, None)
    _ESCRIBIENDO[(did, quien)] = time.time()


def _escribe(did: int, quien: str) -> bool:
    return time.time() - _ESCRIBIENDO.get((did, quien), 0) < VENTANA_ESCRIBIENDO


# ---------------------------------------------------------------- horario de atención
_DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def en_horario(cfg: dict, momento=None) -> bool:
    """¿Ahora estamos dentro del horario de atención? Si el horario no está activado, siempre sí."""
    if not cfg.get("horario_activo"):
        return True
    m = momento or base.ahora()
    return m.weekday() in (cfg.get("horario_dias") or []) and (cfg.get("horario_desde") or "00:00") <= m.strftime("%H:%M") < (cfg.get("horario_hasta") or "23:59")


def texto_horario(cfg: dict) -> str:
    dias = sorted(cfg.get("horario_dias") or [])
    if not dias:
        return "sin días de atención"
    if dias == list(range(dias[0], dias[-1] + 1)) and len(dias) > 2:
        d = f"{_DIAS[dias[0]]} a {_DIAS[dias[-1]]}"
    else:
        d = ", ".join(_DIAS[i] for i in dias)
    return f"{d} de {cfg.get('horario_desde')} a {cfg.get('horario_hasta')}"


def aviso_fuera_horario(empresa_id: int) -> str:
    """Frase para el cliente cuando pide hablar con una persona fuera de horario. Vacía si estamos atendiendo."""
    import empresas
    try:
        cfg = empresas.obtener_config(empresa_id)
    except ErrorNegocio:
        return ""
    if en_horario(cfg):
        return ""
    return f"🕒 Ahora estamos fuera de horario (atendemos {texto_horario(cfg)}). Dejamos tu solicitud registrada y te responderemos el siguiente día de atención."


def es_sesion_viva(sesion: str) -> bool:
    return bool(_SESION_VIVA.match(sesion or ""))


def url_publica() -> str:
    return os.environ.get("LIA_URL_PUBLICA", "").strip().rstrip("/")


def enlace(did: int) -> str:
    u = url_publica()
    return f"{u}/panel#seguimiento/{did}" if u else ""


def _hace_minutos(iso: str, minutos: int) -> bool:
    try:
        return base.ahora() - datetime.fromisoformat(iso) >= timedelta(minutes=minutos)
    except (TypeError, ValueError):
        return False


def en_segundo_plano(funcion, *args):
    if SINCRONO:
        funcion(*args)
        return
    threading.Thread(target=_seguro, args=(funcion, args), daemon=True).start()


def _seguro(funcion, args):
    try:
        funcion(*args)
    except Exception as e:  # noqa: BLE001 - un aviso fallido nunca debe afectar al cliente
        print(f"[atencion] aviso falló: {type(e).__name__}")


def _nombre_visible(c, usuario_id, respaldo: str = "") -> str:
    f = c.execute("SELECT nombre, usuario FROM usuarios WHERE id=?", (usuario_id,)).fetchone() if usuario_id else None
    if f:
        return (f["nombre"] or "").strip() or f["usuario"]
    return respaldo


# ---------------------------------------------------------------- correos
_RESULTADO = {"enviado": "enviado", "no_configurado": "no enviado (el servidor no tiene correo configurado)",
              "sin_destino": "no enviado (nadie tiene correo cargado)"}


def _nota(did: int, nota: str):
    with transaccion() as c:
        f = c.execute("SELECT estado FROM derivaciones WHERE id=?", (did,)).fetchone()
        if f:
            c.execute("INSERT INTO derivacion_hist (derivacion_id, estado, usuario, nota, creado) VALUES (?,?,?,?,?)",
                      (did, f["estado"], "sistema", nota[:300], ahora_iso()))


def _enviar(did: int, destinos: list, asunto: str, texto: str, quien: str):
    resultado = plataforma.enviar_correo(destinos, asunto, texto)
    legible = _RESULTADO.get(resultado) or ("falló el envío (" + resultado.replace("error: ", "") + ")")
    try:
        _nota(did, f"Correo a {quien}: {legible}")
    except Exception as e:  # noqa: BLE001
        print(f"[atencion] no se pudo anotar el correo: {type(e).__name__}")
    return resultado


def _datos_cliente(d: dict) -> str:
    lineas = [f"Motivo: {d.get('motivo_etiqueta') or d.get('motivo')}"]
    if d.get("detalle"):
        lineas.append(f"Detalle: {d['detalle']}")
    lineas.append(f"Cliente: {d.get('contacto_nombre') or '(sin nombre)'}")
    lineas.append(f"Teléfono: {d.get('contacto_telefono') or '(no dejó)'}")
    lineas.append(f"Correo: {d.get('contacto_correo') or '(no dejó)'}")
    return "\n".join(lineas)


def _pie(did: int) -> str:
    e = enlace(did)
    return (f"\nAbre la solicitud aquí (te pedirá iniciar sesión):\n{e}\n" if e
            else f"\nEntra al panel de gestión, sección «Seguimiento de solicitudes», solicitud N° {did}.\n")


def _correos(empresa_id: int, solo_atencion: bool = False) -> list:
    """Correos de los usuarios activos de la empresa: administradores (rol cliente) o quienes pueden atender solicitudes."""
    with lectura() as c:
        filas = c.execute("SELECT id, rol, correo FROM usuarios WHERE empresa_id=? AND activo=1 AND correo!=''", (empresa_id,)).fetchall()
    if solo_atencion:
        ok = {t["id"] for t in derivaciones.asignables(empresa_id)}
        return [f["correo"] for f in filas if f["id"] in ok]
    return [f["correo"] for f in filas if f["rol"] == "cliente"]


def avisar_nueva(d: dict):
    """Solicitud nueva: correo al administrador de la empresa para que asigne un trabajador."""
    texto = (f"Hay una nueva solicitud de atención (N° {d['id']}) desde el chatbot.\n\n{_datos_cliente(d)}\n\n"
             "Asigna un trabajador para que la atienda (o espera a que alguien la tome)." + _pie(d["id"]))
    _enviar(d["id"], _correos(d["empresa_id"]), f"Nueva solicitud de atención N° {d['id']}", texto, "el administrador")


def _tras_crear(d: dict):
    en_segundo_plano(avisar_nueva, d)


derivaciones.al_crear.append(_tras_crear)


def _avisar_asignado(empresa_id: int, did: int, destino_id: int):
    d = derivaciones.detalle(empresa_id, did)
    with lectura() as c:
        f = c.execute("SELECT correo, nombre, usuario FROM usuarios WHERE id=? AND empresa_id=?", (destino_id, empresa_id)).fetchone()
    correo = f["correo"] if f else ""
    texto = (f"Te asignaron la solicitud de atención N° {did}.\n\n{_datos_cliente(d)}\n\n"
             "El cliente espera en el chat: responde desde el panel. Si dejó teléfono, puedes llamarlo como respaldo." + _pie(did))
    _enviar(did, [correo] if correo else [], f"Te asignaron la solicitud N° {did}", texto, f["nombre"] or f["usuario"] if f else "el trabajador")


def _tras_asignar(empresa_id: int, did: int, destino: dict, avisar: bool = True):
    """Mensaje 'Ahora te atiende …' en el chat del cliente y correo al trabajador asignado."""
    if not destino:
        return
    with transaccion() as c:
        d = c.execute("SELECT canal FROM derivaciones WHERE id=? AND empresa_id=?", (did, empresa_id)).fetchone()
        if d and d["canal"] == "web":
            nombre = _nombre_visible(c, destino["id"], destino.get("usuario", ""))
            c.execute("INSERT INTO derivacion_chat (derivacion_id, empresa_id, autor, nombre, texto, creado) VALUES (?,?,?,?,?,?)",
                      (did, empresa_id, "sistema", "", f"Ahora te atiende {nombre}.", ahora_iso()))
    if avisar:
        en_segundo_plano(_avisar_asignado, empresa_id, did, destino["id"])


derivaciones.al_asignar.append(_tras_asignar)


def _avisar_escalada(empresa_id: int, did: int):
    d = derivaciones.detalle(empresa_id, did)
    texto = (f"Nadie ha tomado todavía la solicitud de atención N° {did} (pasaron más de {ESCALAR_MIN} minutos).\n\n{_datos_cliente(d)}\n\n"
             "Si puedes atenderla, ábrela y pulsa «Tomar esta solicitud». Solo una persona puede quedar asignada: "
             "si otra la toma antes, verás un aviso." + _pie(did))
    _enviar(did, _correos(empresa_id, solo_atencion=True), f"Solicitud N° {did} sin atender", texto, "los trabajadores disponibles")


def revisar_escaladas() -> int:
    """Avisa de las solicitudes sin asignar tras ESCALAR_MIN minutos. Cada una se avisa UNA sola vez (marca atómica)."""
    ahora = base.ahora()
    limite = (ahora - timedelta(minutes=ESCALAR_MIN)).isoformat(timespec="seconds")
    piso = (ahora - timedelta(minutes=VENTANA_ESCALADA_MIN)).isoformat(timespec="seconds")
    with lectura() as c:
        filas = c.execute("SELECT id, empresa_id FROM derivaciones WHERE estado='pendiente' AND asignado_id IS NULL AND escalada_en IS NULL "
                          "AND creada <= ? AND creada >= ?", (limite, piso)).fetchall()
    n = 0
    for f in filas:
        with transaccion() as c:
            marcada = c.execute("UPDATE derivaciones SET escalada_en=? WHERE id=? AND escalada_en IS NULL AND estado='pendiente' AND asignado_id IS NULL",
                                (ahora_iso(), f["id"])).rowcount
        if marcada:
            n += 1
            en_segundo_plano(_avisar_escalada, f["empresa_id"], f["id"])
    return n


_vigilante = None


def iniciar_vigilante(intervalo: int = 30):
    """Hilo que cada `intervalo` segundos revisa las solicitudes sin asignar. Seguro con varios procesos (marca atómica)."""
    global _vigilante
    if _vigilante is not None and _vigilante.is_alive():
        return

    def bucle():
        while True:
            time.sleep(intervalo)
            try:
                revisar_escaladas()
            except Exception as e:  # noqa: BLE001
                print(f"[atencion] vigilante: {type(e).__name__}")
                try:
                    import errores
                    errores.registrar(e, "tarea:vigilante-atencion", "TAREA")
                except Exception:  # noqa: BLE001
                    pass

    _vigilante = threading.Thread(target=bucle, name="vigilante-atencion", daemon=True)
    _vigilante.start()


# ---------------------------------------------------------------- tomar una solicitud
def tomar(empresa_id: int, usuario: dict, did: int, ip: str = "") -> dict:
    """El trabajador toma una solicitud sin asignar. Solo uno puede quedar asignado (actualización condicional)."""
    uid = usuario.get("id")
    if not any(t["id"] == uid for t in derivaciones.asignables(empresa_id)):
        raise ErrorNegocio("Tu usuario no puede atender solicitudes en esta empresa.", 403)
    with transaccion() as c:
        d = c.execute("SELECT estado, asignado_id, asignado_nombre FROM derivaciones WHERE id=? AND empresa_id=?", (did, empresa_id)).fetchone()
        if not d:
            raise ErrorNegocio("Solicitud no encontrada.", 404)
        if d["estado"] == "cerrada":
            raise ErrorNegocio("Esta solicitud ya está cerrada.", 409)
        ahora = ahora_iso()
        tomada = c.execute("UPDATE derivaciones SET asignado_id=?, asignado_nombre=?, estado='en_atencion', actualizada=? "
                           "WHERE id=? AND empresa_id=? AND asignado_id IS NULL AND estado!='cerrada'",
                           (uid, usuario.get("usuario", ""), ahora, did, empresa_id)).rowcount
        if not tomada:
            quien = d["asignado_nombre"] or "otra persona"
            raise ErrorNegocio(f"{quien} ya tomó esta solicitud.", 409)
        c.execute("INSERT INTO derivacion_hist (derivacion_id, estado, usuario_id, usuario, nota, creado) VALUES (?,?,?,?,?,?)",
                  (did, "en_atencion", uid, usuario.get("usuario", ""), "Tomó la solicitud", ahora))
        auditar(c, empresa_id, usuario, "derivacion.tomar", "derivacion", did, {}, ip)
    _tras_asignar(empresa_id, did, {"id": uid, "usuario": usuario.get("usuario", "")}, avisar=False)
    return derivaciones.detalle(empresa_id, did)


# ---------------------------------------------------------------- chat: lado del cliente
def abierta(empresa_id: int, sesion: str):
    """Solicitud web abierta (pendiente o en atención) de esa sesión, o None."""
    with lectura() as c:
        f = c.execute("SELECT * FROM derivaciones WHERE empresa_id=? AND canal='web' AND sesion=? AND estado IN ('pendiente','en_atencion','contactada') "
                      "ORDER BY id DESC LIMIT 1", (empresa_id, sesion)).fetchone()
    return fila_a_dict(f)


def en_vivo(empresa_id: int, sesion: str):
    """La solicitud que atiende una persona ahora mismo (el bot no responde). Solo para sesiones del widget."""
    if not es_sesion_viva(sesion):
        return None
    d = abierta(empresa_id, sesion)
    return d if d and d["estado"] in ("en_atencion", "contactada") else None


def estado_publico(empresa_id: int, sesion: str) -> dict:
    """Lo único que el widget necesita saber: si hay solicitud abierta y quién atiende."""
    if not es_sesion_viva(sesion):
        return {"abierta": False, "estado": "", "atiende": ""}
    d = abierta(empresa_id, sesion)
    if not d:
        return {"abierta": False, "estado": "", "atiende": ""}
    atiende = ""
    if d["estado"] in ("en_atencion", "contactada"):
        with lectura() as c:
            atiende = _nombre_visible(c, d["asignado_id"], d["asignado_nombre"])
    return {"abierta": True, "estado": d["estado"], "atiende": atiende}


def pidio_contacto(empresa_id: int, sesion: str):
    """Solicitud abierta a la que ya se le pidió teléfono o correo y todavía no los tiene."""
    d = abierta(empresa_id, sesion) if es_sesion_viva(sesion) else None
    if d and d["contacto_pedido_en"] and not d["contacto_telefono"] and not d["contacto_correo"]:
        return d
    return None


def cliente_escribe(empresa_id: int, sesion: str, ip: str = "") -> dict:
    """El widget avisa que el cliente está escribiendo (para que el trabajador lo vea)."""
    if not es_sesion_viva(sesion):
        raise ErrorNegocio("Sesión no válida.", 404)
    limitar(f"typ:{ip}:{sesion}", 40)
    d = en_vivo(empresa_id, sesion)
    if d:
        _marcar_escribiendo(d["id"], "cliente")
    return {"ok": True}


def trabajador_escribe(empresa_id: int, usuario: dict, did: int) -> dict:
    limitar(f"typ:{usuario.get('id')}", 40)
    with lectura() as c:
        d = _propia(c, empresa_id, did)
    if d["estado"] in ESTADOS_CHAT and d["canal"] == "web" and d["asignado_id"] == usuario.get("id"):
        _marcar_escribiendo(did, "trabajador")
    return {"ok": True}


def mensaje_cliente(empresa_id: int, sesion: str, texto: str) -> int:
    """Guarda un mensaje del cliente en la solicitud abierta de su sesión."""
    texto = (texto or "").strip()[:MAX_TEXTO]
    if not texto:
        raise ErrorNegocio("Escribe un mensaje.")
    limitar("msg:" + sesion, 15)
    with transaccion() as c:
        d = c.execute("SELECT id, contacto_nombre FROM derivaciones WHERE empresa_id=? AND canal='web' AND sesion=? "
                      "AND estado IN ('pendiente','en_atencion','contactada') ORDER BY id DESC LIMIT 1", (empresa_id, sesion)).fetchone()
        if not d:
            raise ErrorNegocio("No hay una solicitud abierta.", 404)
        ahora = ahora_iso()
        mid = c.execute("INSERT INTO derivacion_chat (derivacion_id, empresa_id, autor, nombre, texto, creado) VALUES (?,?,?,?,?,?)",
                        (d["id"], empresa_id, "cliente", d["contacto_nombre"], texto, ahora)).lastrowid
        c.execute("UPDATE derivaciones SET actualizada=? WHERE id=?", (ahora, d["id"]))
        return mid


_TEXTO_PEDIR_CONTACTO = ("Todavía no hemos podido responderte. Si quieres, escribe aquí tu teléfono o correo y el equipo te contactará. "
                         "No puedo asegurar cuándo recibirás respuesta.")


def _sin_respuesta(c, d: dict) -> bool:
    """¿Hay que pedir teléfono o correo? Solo una vez, y solo si el cliente no dejó ninguno."""
    if d["contacto_pedido_en"] or d["contacto_telefono"] or d["contacto_correo"]:
        return False
    if d["estado"] == "pendiente":
        return _hace_minutos(d["creada"], SIN_RESPUESTA_MIN)
    ultimo = c.execute("SELECT MAX(creado) FROM derivacion_chat WHERE derivacion_id=? AND autor='cliente'", (d["id"],)).fetchone()[0]
    if not ultimo:
        return False
    respuesta = c.execute("SELECT MAX(creado) FROM derivacion_chat WHERE derivacion_id=? AND autor='trabajador'", (d["id"],)).fetchone()[0]
    if respuesta and respuesta >= ultimo:
        return False
    return _hace_minutos(ultimo, SIN_RESPUESTA_MIN)


def _pedir_contacto(did: int):
    with transaccion() as c:
        ya = c.execute("UPDATE derivaciones SET contacto_pedido_en=? WHERE id=? AND contacto_pedido_en IS NULL", (ahora_iso(), did)).rowcount
        if ya:
            d = c.execute("SELECT empresa_id FROM derivaciones WHERE id=?", (did,)).fetchone()
            c.execute("INSERT INTO derivacion_chat (derivacion_id, empresa_id, autor, nombre, texto, creado) VALUES (?,?,?,?,?,?)",
                      (did, d["empresa_id"], "sistema", "", _TEXTO_PEDIR_CONTACTO, ahora_iso()))


def mensajes_para_cliente(empresa_id: int, sesion: str, desde, ip: str = "") -> dict:
    """Mensajes nuevos de la persona que atiende, solo para la sesión que los pide (la sesión es el secreto)."""
    if not es_sesion_viva(sesion):
        raise ErrorNegocio("Sesión no válida.", 404)
    limitar(f"poll:{ip}:{sesion}", 40)
    desde = entero(desde or 0, "Desde", 0, 10 ** 12)
    limite_cierre = (base.ahora() - timedelta(minutes=10)).isoformat(timespec="seconds")
    with lectura() as c:
        d = c.execute("SELECT * FROM derivaciones WHERE empresa_id=? AND canal='web' AND sesion=? ORDER BY id DESC LIMIT 1", (empresa_id, sesion)).fetchone()
        if d is None or (d["estado"] == "cerrada" and (d["cerrada_en"] or "") < limite_cierre):
            return {"abierta": False, "estado": "", "atiende": "", "mensajes": [], "escribiendo": False}
        d = fila_a_dict(d)
        if d["estado"] in ESTADOS_CHAT and _sin_respuesta(c, d):
            pedir = True
        else:
            pedir = False
    if pedir:
        _pedir_contacto(d["id"])
    with lectura() as c:
        filas = c.execute("SELECT id, autor, nombre, texto, creado FROM derivacion_chat WHERE derivacion_id=? AND id>? AND autor IN ('trabajador','sistema') "
                          "ORDER BY id LIMIT 100", (d["id"], desde)).fetchall()
        atiende = _nombre_visible(c, d["asignado_id"], d["asignado_nombre"]) if d["estado"] in ("en_atencion", "contactada") else ""
    abierta_ = d["estado"] in ESTADOS_CHAT
    return {"abierta": abierta_, "estado": d["estado"], "atiende": atiende, "mensajes": filas_a_dicts(filas),
            "escribiendo": abierta_ and _escribe(d["id"], "trabajador")}


# ---------------------------------------------------------------- chat: lado del trabajador
def _propia(c, empresa_id: int, did: int):
    d = c.execute("SELECT * FROM derivaciones WHERE id=? AND empresa_id=?", (did, empresa_id)).fetchone()
    if not d:
        raise ErrorNegocio("Solicitud no encontrada.", 404)
    return d


def hilo(empresa_id: int, did: int, desde=0) -> dict:
    desde = entero(desde or 0, "Desde", 0, 10 ** 12)
    with lectura() as c:
        d = _propia(c, empresa_id, did)
        filas = c.execute("SELECT id, autor, nombre, texto, creado FROM derivacion_chat WHERE derivacion_id=? AND id>? ORDER BY id LIMIT 300", (did, desde)).fetchall()
    return {"estado": d["estado"], "canal": d["canal"], "asignado_id": d["asignado_id"], "asignado_nombre": d["asignado_nombre"],
            "mensajes": filas_a_dicts(filas), "cliente_escribe": d["estado"] in ESTADOS_CHAT and _escribe(did, "cliente")}


def _exigir_asignado(d, usuario: dict):
    if d["estado"] == "cerrada":
        raise ErrorNegocio("La solicitud ya está cerrada.", 409)
    if d["asignado_id"] != usuario.get("id"):
        raise ErrorNegocio("Solo quien tiene asignada la solicitud puede responder. Tómala o pide que te la asignen.", 403)


def responder(empresa_id: int, usuario: dict, did: int, texto: str, ip: str = "") -> dict:
    texto = (texto or "").strip()
    if not texto:
        raise ErrorNegocio("Escribe un mensaje.")
    if len(texto) > 1000:
        raise ErrorNegocio("El mensaje es demasiado largo (máximo 1000 caracteres).")
    limitar(f"resp:{usuario.get('id')}", 60)
    with transaccion() as c:
        d = _propia(c, empresa_id, did)
        if d["canal"] != "web":
            raise ErrorNegocio("Esta solicitud viene del tótem: no tiene chat en vivo.", 409)
        _exigir_asignado(d, usuario)
        nombre = _nombre_visible(c, usuario.get("id"), usuario.get("usuario", ""))
        ahora = ahora_iso()
        c.execute("INSERT INTO derivacion_chat (derivacion_id, empresa_id, autor, usuario_id, nombre, texto, creado) VALUES (?,?,?,?,?,?,?)",
                  (did, empresa_id, "trabajador", usuario.get("id"), nombre, texto, ahora))
        c.execute("UPDATE derivaciones SET actualizada=? WHERE id=?", (ahora, did))
    return hilo(empresa_id, did, 0)


def cerrar(empresa_id: int, usuario: dict, did: int, solucion: str, ip: str = "") -> dict:
    """El trabajador anota la solución y cierra la solicitud: el bot vuelve a responder en ese chat."""
    solucion = base.una_linea(solucion, "Solución", 500)
    if len(solucion) < 3:
        raise ErrorNegocio("Anota brevemente cómo se resolvió antes de cerrar.")
    with transaccion() as c:
        d = _propia(c, empresa_id, did)
        _exigir_asignado(d, usuario)
        ahora = ahora_iso()
        c.execute("UPDATE derivaciones SET estado='cerrada', solucion=?, actualizada=?, cerrada_en=? WHERE id=?", (solucion, ahora, ahora, did))
        c.execute("INSERT INTO derivacion_hist (derivacion_id, estado, usuario_id, usuario, nota, creado) VALUES (?,?,?,?,?,?)",
                  (did, "cerrada", usuario.get("id"), usuario.get("usuario", ""), "Solución: " + solucion, ahora))
        if d["canal"] == "web":
            c.execute("INSERT INTO derivacion_chat (derivacion_id, empresa_id, autor, nombre, texto, creado) VALUES (?,?,?,?,?,?)",
                      (did, empresa_id, "sistema", "", "La atención terminó. Si necesitas algo más, escribe aquí: el asistente vuelve a ayudarte.", ahora))
        auditar(c, empresa_id, usuario, "derivacion.cerrar", "derivacion", did, {"solucion": solucion}, ip)
    if d["canal"] == "web":
        en_segundo_plano(_copia_cierre, empresa_id, did)
    return derivaciones.detalle(empresa_id, did)


def _copia_cierre(empresa_id: int, did: int):
    """Al cerrar, envía al cliente (si dejó correo) una copia de la conversación. Se puede apagar en la configuración."""
    import empresas
    cfg = empresas.obtener_config(empresa_id)
    if not cfg.get("copia_cierre", True):
        return
    with lectura() as c:
        d = c.execute("SELECT contacto_correo, solucion FROM derivaciones WHERE id=? AND empresa_id=?", (did, empresa_id)).fetchone()
        emp = c.execute("SELECT nombre, codigo FROM empresas WHERE id=?", (empresa_id,)).fetchone()
        filas = c.execute("SELECT autor, nombre, texto, creado FROM derivacion_chat WHERE derivacion_id=? AND autor IN ('cliente','trabajador') ORDER BY id", (did,)).fetchall()
    correo = (d["contacto_correo"] or "").strip() if d else ""
    if not correo or not filas or "@" not in correo:
        return
    lineas = []
    for f in filas:
        quien = "Tú" if f["autor"] == "cliente" else (f["nombre"] or "Equipo")
        lineas.append(f"[{f['creado'][11:16]}] {quien}: {f['texto']}")
    u = url_publica()
    texto = (f"Hola,\n\nEsta es una copia de tu conversación con el equipo de {emp['nombre']}.\n\n" + "\n".join(lineas)
             + (f"\n\nSolución: {d['solucion']}" if d["solucion"] else "")
             + "\n\nRecibes este correo porque dejaste tu correo al pedir atención. No lo usaremos para otra cosa."
             + (f"\nAviso de privacidad: {u}/privacidad?empresa={emp['codigo']}" if u else "") + "\n")
    _enviar(did, [correo], f"Copia de tu conversación con {emp['nombre']}", texto, "el cliente (copia de la conversación)")


# ---------------------------------------------------------------- avisos, contexto del cliente, nombre y respuestas rápidas
def avisos(empresa_id: int, usuario_id) -> dict:
    """Qué necesita atención ahora: solicitudes nuevas sin tomar y clientes que respondieron y esperan al trabajador.
    Solo ids, estados y el nombre que el cliente dio; no incluye el texto de los mensajes."""
    with lectura() as c:
        filas = c.execute(
            "SELECT d.id, d.estado, d.canal, d.asignado_id, d.contacto_nombre, "
            "(SELECT x.autor FROM derivacion_chat x WHERE x.derivacion_id=d.id AND x.autor IN ('cliente','trabajador') ORDER BY x.id DESC LIMIT 1) AS ultimo_autor, "
            "(SELECT MAX(x.id) FROM derivacion_chat x WHERE x.derivacion_id=d.id AND x.autor='cliente') AS ultimo_cliente_id "
            "FROM derivaciones d WHERE d.empresa_id=? AND d.estado IN ('pendiente','en_atencion','contactada') ORDER BY d.id DESC LIMIT 100",
            (empresa_id,)).fetchall()
    items, nuevas, respuestas = [], 0, 0
    for f in filas:
        mia = usuario_id is not None and f["asignado_id"] == usuario_id
        if f["estado"] == "pendiente" and not f["asignado_id"]:
            items.append({"id": f["id"], "tipo": "nueva", "mia": False, "nombre": f["contacto_nombre"] or "", "ultimo": 0})
            nuevas += 1
        elif f["estado"] in ("en_atencion", "contactada") and f["ultimo_autor"] == "cliente":
            items.append({"id": f["id"], "tipo": "respuesta", "mia": mia, "nombre": f["contacto_nombre"] or "", "ultimo": f["ultimo_cliente_id"] or 0})
            if mia or not f["asignado_id"]:
                respuestas += 1
    return {"items": items, "nuevas": nuevas, "respuestas": respuestas, "para_mi": nuevas + respuestas}


def contexto_cliente(empresa_id: int, did: int) -> dict:
    """El carrito que el cliente tiene en este momento en el chat (solo productos y precios), para atenderlo sin cambiar de pantalla."""
    import plataforma
    import sesiones_chat
    with lectura() as c:
        d = _propia(c, empresa_id, did)
    vacio = {"carrito": [], "total": 0}
    if d["canal"] != "web" or not es_sesion_viva(d["sesion"] or ""):
        return vacio
    try:
        datos = sesiones_chat.cargar(plataforma.clave_sesion(empresa_id, d["sesion"]), sesiones_chat.vida_segundos())
    except Exception:  # noqa: BLE001 - el contexto es un apoyo: si falla, el chat sigue
        return vacio
    carrito = (datos or {}).get("carrito") or []
    lineas, total = {}, 0
    for p in carrito:
        try:
            clave = str(p.get("id", p.get("nombre")))
            precio = int(p.get("precio") or 0)
            l = lineas.setdefault(clave, {"nombre": str(p.get("nombre", ""))[:120], "precio": precio, "cantidad": 0})
            l["cantidad"] += 1
            total += precio
        except (AttributeError, TypeError, ValueError):
            continue
    return {"carrito": list(lineas.values())[:30], "total": total}


def corregir_nombre(empresa_id: int, usuario: dict, did: int, nombre, ip: str = "") -> dict:
    """El trabajador corrige el nombre del cliente (por ejemplo cuando el bot guardó una palabra que no era un nombre)."""
    nombre = base.una_linea(nombre, "Nombre", 100)
    if len(nombre) < 2:
        raise ErrorNegocio("Escribe el nombre del cliente.")
    with transaccion() as c:
        d = _propia(c, empresa_id, did)
        antes = d["contacto_nombre"] or ""
        c.execute("UPDATE derivaciones SET contacto_nombre=?, actualizada=? WHERE id=?", (nombre, ahora_iso(), did))
        auditar(c, empresa_id, usuario, "derivacion.nombre", "derivacion", did, {"antes": antes, "despues": nombre}, ip)
    return {"id": did, "contacto_nombre": nombre}


RESPUESTAS_RAPIDAS_BASE = (
    "Hola, ¿en qué te puedo ayudar?",
    "Un momento, reviso el stock y te cuento.",
    "¿Para qué vehículo o superficie lo necesitas?",
    "Te recomiendo ese producto. Si quieres, lo agrego a tu cotización.",
    "¿Me dejas tu teléfono o correo por si se corta el chat?",
    "Gracias por escribirnos. Si necesitas algo más, aquí estamos.",
)


def respuestas_rapidas(empresa_id: int) -> list:
    import empresas
    lista = empresas.obtener_config(empresa_id).get("respuestas_rapidas")
    if isinstance(lista, list) and any(isinstance(x, str) and x.strip() for x in lista):
        return [x for x in lista if isinstance(x, str) and x.strip()][:12]
    return list(RESPUESTAS_RAPIDAS_BASE)
