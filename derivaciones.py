"""
Derivación de conversaciones a personal humano.

El chatbot (web) y el tótem crean una "solicitud" cuando:
  - el usuario pide hablar con una persona,
  - no se encuentra un producto,
  - la consulta requiere atención especializada,
  - el asistente no tiene información suficiente.

Importante: crear la solicitud solo la REGISTRA. El sistema no sabe si hay alguien disponible, así que el
chatbot nunca promete que alguien atenderá de inmediato.

Estados: pendiente -> en_atencion -> contactada -> cerrada (se puede pasar de uno a otro y reabrir).
Cada cambio queda en derivacion_hist y en la auditoría.
"""
import json
import re
from datetime import datetime, timedelta

import base
import permisos
from base import ErrorNegocio, ahora_iso, auditar, entero, fila_a_dict, filas_a_dicts, lectura, transaccion

ESTADOS = ("pendiente", "en_atencion", "contactada", "cerrada")
ETIQUETA_ESTADO = {"pendiente": "Pendiente", "en_atencion": "En atención", "contactada": "Contactada", "cerrada": "Cerrada"}
CANALES = ("web", "totem")
MOTIVOS = {
    "usuario_solicita_persona": "El usuario pidió hablar con una persona",
    "producto_no_encontrado": "No se encontró el producto buscado",
    "envio_cotizacion": "Pidió que le envíen la cotización",
    "consulta_fuera_de_tema": "Consulta fuera del catálogo (clima, fecha, otros temas)",
    "consulta_especializada": "Consulta que requiere atención especializada",
    "sin_informacion": "El asistente no tiene información suficiente",
    "otro": "Otro motivo",
}
_RE_CORREO = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]{2,}$")
_RE_TELEFONO = re.compile(r"^\+?[\d\s\-()]{6,25}$")


# Funciones que se ejecutan cuando se crea una solicitud NUEVA (las registra atencion.py: avisos por correo).
al_crear = []
# Funciones que se ejecutan cuando una solicitud queda asignada a un trabajador: (empresa_id, did, trabajador, avisar_por_correo).
al_asignar = []


def _contacto(contacto) -> dict:
    contacto = contacto if isinstance(contacto, dict) else {}
    nombre = base.una_linea(contacto.get("nombre"), "Nombre", 100)
    telefono = base.una_linea(contacto.get("telefono"), "Teléfono", 30)
    correo = base.una_linea(contacto.get("correo"), "Correo", 150)
    if telefono and not _RE_TELEFONO.match(telefono):
        raise ErrorNegocio("Teléfono: ingresa un número válido.")
    if correo and not _RE_CORREO.match(correo):
        raise ErrorNegocio("El correo no es válido.")
    return {"nombre": nombre, "telefono": telefono, "correo": correo}


def _avisar_asignacion(empresa_id: int, did: int, destino: dict, avisar: bool):
    for f in al_asignar:
        try:
            f(empresa_id, did, destino, avisar)
        except Exception as e:  # noqa: BLE001
            print(f"[derivaciones] aviso de asignación falló: {type(e).__name__}")


def asegurar_conversacion(c, empresa_id: int, canal: str, sesion: str) -> int:
    """Busca (o crea vacía) la conversación del canal y sesión, para poder mostrar su historial en la solicitud."""
    clave = sesion if empresa_id == 1 else f"e{empresa_id}:{sesion}"
    fila = c.execute("SELECT id FROM conversaciones WHERE canal=? AND sesion=?", (canal, clave)).fetchone()
    if fila:
        return fila["id"]
    ahora = ahora_iso()
    return c.execute("INSERT INTO conversaciones (canal, sesion, creada, actualizada, empresa_id) VALUES (?,?,?,?,?)",
                     (canal, clave, ahora, ahora, empresa_id)).lastrowid


def crear(empresa_id: int, canal: str, sesion: str, motivo: str, detalle: str = "", contacto=None, contexto=None, ip: str = "") -> dict:
    """Registra una solicitud. Si esa misma sesión ya tiene una abierta, la devuelve en vez de duplicarla."""
    if canal not in CANALES:
        raise ErrorNegocio("Canal no válido.")
    if not re.fullmatch(r"[\w-]{1,64}", sesion or ""):
        raise ErrorNegocio("Sesión no válida.")
    motivo = motivo if motivo in MOTIVOS else "otro"
    detalle = base.una_linea(detalle, "Detalle", 500)
    datos = _contacto(contacto)
    contexto = [str(x)[:200] for x in (contexto or [])][:20] if isinstance(contexto, list) else []
    with transaccion() as c:
        emp = c.execute("SELECT activa FROM empresas WHERE id=?", (empresa_id,)).fetchone()
        if not emp or not emp["activa"]:
            raise ErrorNegocio("Empresa no disponible.", 404)
        existente = c.execute(
            "SELECT id FROM derivaciones WHERE empresa_id=? AND canal=? AND sesion=? AND estado IN ('pendiente','en_atencion') "
            "AND creada >= ? ORDER BY id DESC LIMIT 1",
            (empresa_id, canal, sesion, (base.ahora() - timedelta(hours=24)).isoformat(timespec="seconds")),
        ).fetchone()
        if existente:
            d = _detalle_basico(c, existente["id"])
            if any(datos.values()):          # el usuario agregó datos de contacto después: se completan
                c.execute("UPDATE derivaciones SET contacto_nombre=COALESCE(NULLIF(?,''),contacto_nombre), contacto_telefono=COALESCE(NULLIF(?,''),contacto_telefono), "
                          "contacto_correo=COALESCE(NULLIF(?,''),contacto_correo), actualizada=? WHERE id=?",
                          (datos["nombre"], datos["telefono"], datos["correo"], ahora_iso(), existente["id"]))
                d = _detalle_basico(c, existente["id"])
            d["ya_existia"] = True
            return d
        conv_id = asegurar_conversacion(c, empresa_id, canal, sesion)
        if canal == "totem" and not c.execute("SELECT 1 FROM mensajes WHERE conversacion_id=?", (conv_id,)).fetchone():
            ahora = ahora_iso()
            c.executemany("INSERT INTO mensajes (conversacion_id, rol, texto, creado) VALUES (?,?,?,?)", [
                (conv_id, "cliente", detalle or "Solicito hablar con una persona (tótem).", ahora),
                (conv_id, "bot", "Solicitud registrada y derivada al personal. Queda pendiente de revisión.", ahora)])
        ahora = ahora_iso()
        did = c.execute(
            "INSERT INTO derivaciones (empresa_id, canal, sesion, conversacion_id, motivo, detalle, contacto_nombre, contacto_telefono, contacto_correo, "
            "estado, contexto_json, creada, actualizada) VALUES (?,?,?,?,?,?,?,?,?,'pendiente',?,?,?)",
            (empresa_id, canal, sesion, conv_id, motivo, detalle, datos["nombre"], datos["telefono"], datos["correo"],
             json.dumps(contexto, ensure_ascii=False), ahora, ahora),
        ).lastrowid
        c.execute("INSERT INTO derivacion_hist (derivacion_id, estado, usuario, nota, creado) VALUES (?,?,?,?,?)",
                  (did, "pendiente", "sistema", "Solicitud creada", ahora))
        auditar(c, empresa_id, None, "derivacion.crear", "derivacion", did, {"canal": canal, "motivo": motivo}, ip)
        nueva = _detalle_basico(c, did)
    for aviso in al_crear:
        try:
            aviso(nueva)
        except Exception as e:  # noqa: BLE001 - un fallo en los avisos nunca impide guardar la solicitud
            print(f"[derivaciones] aviso falló: {type(e).__name__}")
    return nueva


def _detalle_basico(c, did: int) -> dict:
    d = fila_a_dict(c.execute("SELECT * FROM derivaciones WHERE id=?", (did,)).fetchone())
    d["estado_etiqueta"] = ETIQUETA_ESTADO[d["estado"]]
    d["motivo_etiqueta"] = MOTIVOS.get(d["motivo"], d["motivo"])
    d["contexto"] = base.lista_json(d.pop("contexto_json", "[]"))
    return d


def listar(empresa_id: int, filtros: dict) -> dict:
    donde, params = ["d.empresa_id = ?"], [empresa_id]
    estado = str(filtros.get("estado") or "").strip()
    if estado == "abiertas":
        donde.append("d.estado IN ('pendiente','en_atencion')")
    elif estado:
        if estado not in ESTADOS:
            raise ErrorNegocio("Estado no válido.")
        donde.append("d.estado = ?")
        params.append(estado)
    canal = str(filtros.get("canal") or "").strip()
    if canal:
        if canal not in CANALES:
            raise ErrorNegocio("Canal no válido.")
        donde.append("d.canal = ?")
        params.append(canal)
    asignado = str(filtros.get("asignado_id") or "").strip()
    if asignado == "ninguno":
        donde.append("d.asignado_id IS NULL")
    elif asignado:
        donde.append("d.asignado_id = ?")
        params.append(entero(asignado, "Trabajador", 1, 10 ** 12))
    desde, hasta = base.rango_fechas(filtros.get("desde"), filtros.get("hasta"))
    if desde:
        donde.append("substr(d.creada,1,10) >= ?")
        params.append(desde)
    if hasta:
        donde.append("substr(d.creada,1,10) <= ?")
        params.append(hasta)
    pagina = max(1, entero(filtros.get("pagina") or 1, "Página", 1, 100000))
    por = entero(filtros.get("por_pagina") or 30, "Tamaño de página", 1, 200)
    sql = " WHERE " + " AND ".join(donde)
    with lectura() as c:
        total = c.execute("SELECT COUNT(*) FROM derivaciones d" + sql, params).fetchone()[0]
        filas = c.execute("SELECT d.* FROM derivaciones d" + sql + " ORDER BY d.id DESC LIMIT ? OFFSET ?", params + [por, (pagina - 1) * por]).fetchall()
    items = []
    for f in filas:
        d = fila_a_dict(f)
        d.pop("contexto_json", None)
        d["estado_etiqueta"] = ETIQUETA_ESTADO[d["estado"]]
        d["motivo_etiqueta"] = MOTIVOS.get(d["motivo"], d["motivo"])
        items.append(d)
    return {"total": total, "pagina": pagina, "por_pagina": por, "items": items}


def detalle(empresa_id: int, did: int) -> dict:
    with lectura() as c:
        fila = c.execute("SELECT id FROM derivaciones WHERE id=? AND empresa_id=?", (did, empresa_id)).fetchone()
        if not fila:
            raise ErrorNegocio("Solicitud no encontrada.", 404)
        d = _detalle_basico(c, did)
        d["historial_conversacion"] = []
        if d["conversacion_id"]:
            d["historial_conversacion"] = filas_a_dicts(c.execute(
                "SELECT rol, texto, creado FROM mensajes WHERE conversacion_id=? ORDER BY id", (d["conversacion_id"],)).fetchall())
        d["historial_estados"] = filas_a_dicts(c.execute(
            "SELECT estado, usuario, nota, creado FROM derivacion_hist WHERE derivacion_id=? ORDER BY id", (did,)).fetchall())
        return d


def cambiar_estado(empresa_id: int, usuario: dict, did: int, estado: str, nota: str = "", ip: str = "") -> dict:
    if estado not in ESTADOS:
        raise ErrorNegocio("Estado no válido.")
    nota = base.una_linea(nota, "Nota", 300)
    with transaccion() as c:
        d = c.execute("SELECT * FROM derivaciones WHERE id=? AND empresa_id=?", (did, empresa_id)).fetchone()
        if not d:
            raise ErrorNegocio("Solicitud no encontrada.", 404)
        if d["estado"] == estado:
            raise ErrorNegocio(f"La solicitud ya está «{ETIQUETA_ESTADO[estado]}».", 409)
        ahora = ahora_iso()
        asignado_id, asignado_nombre = d["asignado_id"], d["asignado_nombre"]
        if asignado_id is None and estado in ("en_atencion", "contactada"):      # quien la atiende queda como responsable
            asignado_id, asignado_nombre = usuario.get("id"), usuario.get("usuario", "")
        c.execute("UPDATE derivaciones SET estado=?, asignado_id=?, asignado_nombre=?, actualizada=?, cerrada_en=? WHERE id=?",
                  (estado, asignado_id, asignado_nombre, ahora, ahora if estado == "cerrada" else None, did))
        c.execute("INSERT INTO derivacion_hist (derivacion_id, estado, usuario_id, usuario, nota, creado) VALUES (?,?,?,?,?,?)",
                  (did, estado, usuario.get("id"), usuario.get("usuario", ""), nota, ahora))
        auditar(c, empresa_id, usuario, "derivacion.estado", "derivacion", did, {"antes": d["estado"], "despues": estado, "nota": nota}, ip)
    if d["asignado_id"] is None and asignado_id is not None and estado == "en_atencion":
        _avisar_asignacion(empresa_id, did, {"id": asignado_id, "usuario": asignado_nombre}, False)
    return detalle(empresa_id, did)


def asignables(empresa_id: int) -> list:
    """Trabajadores activos de la empresa que pueden atender solicitudes."""
    with lectura() as c:
        mods = [r[0] for r in c.execute("SELECT modulo FROM empresa_modulos WHERE empresa_id=? AND activo=1", (empresa_id,))]
        filas = c.execute("SELECT id, usuario, nombre, rol, permisos_extra, permisos_quitar FROM usuarios WHERE empresa_id=? AND activo=1 ORDER BY usuario",
                          (empresa_id,)).fetchall()
    salida = []
    for f in filas:
        u = {"rol": f["rol"], "permisos_extra": base.lista_json(f["permisos_extra"]), "permisos_quitar": base.lista_json(f["permisos_quitar"])}
        if "derivaciones.gestionar" in permisos.efectivos(u, mods):
            salida.append({"id": f["id"], "usuario": f["usuario"], "nombre": f["nombre"], "rol": f["rol"]})
    return salida


def asignar(empresa_id: int, usuario: dict, did: int, trabajador_id, nota: str = "", ip: str = "") -> dict:
    """Asigna la solicitud a un trabajador (o la deja sin asignar si trabajador_id es None)."""
    destino = None
    if trabajador_id not in (None, "", 0):
        tid = entero(trabajador_id, "Trabajador", 1, 10 ** 12)
        destino = next((t for t in asignables(empresa_id) if t["id"] == tid), None)
        if destino is None:
            raise ErrorNegocio("Ese usuario no puede atender solicitudes en esta empresa.")
    nota = base.una_linea(nota, "Nota", 300)
    with transaccion() as c:
        d = c.execute("SELECT * FROM derivaciones WHERE id=? AND empresa_id=?", (did, empresa_id)).fetchone()
        if not d:
            raise ErrorNegocio("Solicitud no encontrada.", 404)
        ahora = ahora_iso()
        nuevo_estado = "en_atencion" if (destino and d["estado"] == "pendiente") else d["estado"]
        c.execute("UPDATE derivaciones SET asignado_id=?, asignado_nombre=?, estado=?, actualizada=? WHERE id=?",
                  (destino["id"] if destino else None, destino["usuario"] if destino else "", nuevo_estado, ahora, did))
        c.execute("INSERT INTO derivacion_hist (derivacion_id, estado, usuario_id, usuario, nota, creado) VALUES (?,?,?,?,?,?)",
                  (did, nuevo_estado, usuario.get("id"), usuario.get("usuario", ""),
                   (f"Asignada a {destino['usuario']}" if destino else "Asignación quitada") + (f". {nota}" if nota else ""), ahora))
        auditar(c, empresa_id, usuario, "derivacion.asignar", "derivacion", did, {"a": destino["usuario"] if destino else None}, ip)
    if destino and destino["id"] != d["asignado_id"]:
        _avisar_asignacion(empresa_id, did, destino, destino["id"] != usuario.get("id"))
    return detalle(empresa_id, did)


def estadisticas(empresa_id: int, desde: str = None, hasta: str = None, detallado: bool = False) -> dict:
    desde, hasta = base.rango_fechas(desde, hasta)
    donde, params = ["d.empresa_id = ?"], [empresa_id]
    if desde:
        donde.append("substr(d.creada,1,10) >= ?")
        params.append(desde)
    if hasta:
        donde.append("substr(d.creada,1,10) <= ?")
        params.append(hasta)
    sql = " WHERE " + " AND ".join(donde)
    with lectura() as c:
        def agrupar(col):
            return {r[0]: r[1] for r in c.execute(f"SELECT {col}, COUNT(*) FROM derivaciones d{sql} GROUP BY {col}", params)}
        por_estado, por_canal, por_motivo = agrupar("d.estado"), agrupar("d.canal"), agrupar("d.motivo")
        por_trabajador = {r[0] or "Sin asignar": r[1] for r in c.execute(f"SELECT NULLIF(d.asignado_nombre,''), COUNT(*) FROM derivaciones d{sql} GROUP BY 1", params)}
        # tiempo hasta la primera atención: primer cambio de estado distinto de 'pendiente'
        filas = c.execute(
            "SELECT d.creada, MIN(h.creado) primera FROM derivaciones d JOIN derivacion_hist h ON h.derivacion_id = d.id AND h.estado != 'pendiente'"
            + sql + " GROUP BY d.id", params).fetchall()
        por_dia = {r[0]: r[1] for r in c.execute(f"SELECT substr(d.creada,1,10), COUNT(*) FROM derivaciones d{sql} GROUP BY 1", params)}
    minutos = []
    for f in filas:
        try:
            minutos.append((datetime.fromisoformat(f["primera"]) - datetime.fromisoformat(f["creada"])).total_seconds() / 60)
        except ValueError:
            pass
    total = sum(por_estado.values())
    extra = {}
    if detallado:       # solo para los administradores de la plataforma
        extra = _desglose(empresa_id, sql, params)
    return {
        **extra,
        "total": total,
        "por_estado": [{"estado": e, "etiqueta": ETIQUETA_ESTADO[e], "cantidad": por_estado.get(e, 0)} for e in ESTADOS],
        "por_canal": [{"canal": k, "cantidad": v} for k, v in sorted(por_canal.items())],
        "por_motivo": [{"motivo": k, "etiqueta": MOTIVOS.get(k, k), "cantidad": v} for k, v in sorted(por_motivo.items(), key=lambda x: -x[1])],
        "por_trabajador": [{"trabajador": k, "cantidad": v} for k, v in sorted(por_trabajador.items(), key=lambda x: -x[1])],
        "pendientes": por_estado.get("pendiente", 0),
        "abiertas": por_estado.get("pendiente", 0) + por_estado.get("en_atencion", 0),
        "cerradas": por_estado.get("cerrada", 0),
        "minutos_primera_atencion": round(sum(minutos) / len(minutos), 1) if minutos else None,
        "por_dia": por_dia,
    }


def _desglose(empresa_id: int, sql: str, params: list) -> dict:
    """Por trabajador asignado y por canal: cuántas solicitudes hay en cada estado y cuáles son (números de atención)."""
    trab, canal = {}, {}
    with lectura() as c:
        filas = c.execute(f"SELECT d.id, d.estado, d.canal, COALESCE(NULLIF(d.asignado_nombre,''), 'Sin asignar') trabajador, d.asignado_id FROM derivaciones d{sql} ORDER BY d.id DESC", params).fetchall()
    for f in filas:
        t = trab.setdefault(f["trabajador"], {"trabajador": f["trabajador"], "asignado_id": f["asignado_id"], "total": 0, **{e: 0 for e in ESTADOS}, "solicitudes": []})
        t["total"] += 1
        t[f["estado"]] += 1
        if len(t["solicitudes"]) < 40:
            t["solicitudes"].append({"id": f["id"], "estado": f["estado"], "etiqueta": ETIQUETA_ESTADO[f["estado"]]})
        k = canal.setdefault(f["canal"], {"canal": f["canal"], "total": 0, **{e: 0 for e in ESTADOS}})
        k["total"] += 1
        k[f["estado"]] += 1
    return {"asignacion": sorted(trab.values(), key=lambda t: -t["total"]), "por_canal_estado": sorted(canal.values(), key=lambda k: -k["total"])}
