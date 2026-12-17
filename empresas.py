"""
Clientes empresariales (empresas): alta, módulos, configuración, estadísticas de la plataforma y registro de actividad.

Quién puede qué:
  - Administrador general (rol admin): crea y edita empresas, activa/desactiva cuentas, asigna módulos, ve estadísticas y actividad de todas.
  - Administrador de empresa (rol cliente): solo puede ver y cambiar la configuración de SU empresa.
Una empresa desactivada no puede iniciar sesión ni usar el chatbot público; sus datos se conservan.
"""
import json
import re
import secrets

import auth
import base
import permisos
from base import ErrorNegocio, ahora_iso, auditar, entero, fila_a_dict, filas_a_dicts, lectura, transaccion
from migraciones import CONFIG_EMPRESA_POR_DEFECTO

_RE_CODIGO = re.compile(r"[a-z0-9][a-z0-9\-]{1,28}[a-z0-9]")
_RE_CORREO = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]{2,}$")
_RE_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def modulos_activos(c, empresa_id: int) -> list:
    return [r[0] for r in c.execute("SELECT modulo FROM empresa_modulos WHERE empresa_id=? AND activo=1 ORDER BY modulo", (empresa_id,))]


def obtener(empresa_id: int):
    """Datos básicos de la empresa (con sus módulos) o None si no existe."""
    with lectura() as c:
        f = c.execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone()
        if f is None:
            return None
        d = fila_a_dict(f)
        d["activa"] = bool(d["activa"])
        d["modulos"] = modulos_activos(c, empresa_id)
        d.pop("config_json", None)
        return d


def id_por_codigo(codigo: str):
    """Para los canales públicos (chatbot web, tótem): resuelve el código de la empresa. None si no existe o está desactivada."""
    with lectura() as c:
        f = c.execute("SELECT id FROM empresas WHERE codigo=? AND activa=1", (str(codigo or "").strip()[:30],)).fetchone()
    return f["id"] if f else None


def _validar_modulos(lista) -> list:
    if not isinstance(lista, list):
        raise ErrorNegocio("Módulos no válidos.")
    out = []
    for m in lista:
        if m not in permisos.MODULOS:
            raise ErrorNegocio(f"El módulo «{m}» no existe.")
        if m not in out:
            out.append(m)
    return out


def _poner_modulos(c, empresa_id: int, lista: list):
    ahora = ahora_iso()
    for m in permisos.MODULOS:
        c.execute("INSERT INTO empresa_modulos (empresa_id, modulo, activo, actualizado) VALUES (?,?,?,?) "
                  "ON CONFLICT(empresa_id, modulo) DO UPDATE SET activo=excluded.activo, actualizado=excluded.actualizado",
                  (empresa_id, m, 1 if m in lista else 0, ahora))


def _datos_empresa(datos: dict, parcial: bool = False) -> dict:
    v = {}
    if not parcial or "nombre" in datos:
        v["nombre"] = base.una_linea(datos.get("nombre"), "Nombre de la empresa", 100, obligatorio=True)
    if not parcial or "contacto_nombre" in datos:
        v["contacto_nombre"] = base.una_linea(datos.get("contacto_nombre"), "Nombre de contacto", 100)
    if not parcial or "contacto_correo" in datos:
        correo = base.una_linea(datos.get("contacto_correo"), "Correo de contacto", 150)
        if correo and not _RE_CORREO.match(correo):
            raise ErrorNegocio("El correo de contacto no es válido.")
        v["contacto_correo"] = correo
    if not parcial or "contacto_telefono" in datos:
        v["contacto_telefono"] = base.una_linea(datos.get("contacto_telefono"), "Teléfono de contacto", 30)
    if not parcial or "notas" in datos:
        v["notas"] = base.texto(datos.get("notas"), "Notas", 1000)
    return v


# ---------------------------------------------------------------- administración de clientes (solo admin general)
def listar() -> list:
    with lectura() as c:
        filas = c.execute(
            "SELECT e.*, "
            "(SELECT COUNT(*) FROM usuarios u WHERE u.empresa_id=e.id AND u.activo=1) usuarios, "
            "(SELECT COUNT(*) FROM erp_productos p WHERE p.empresa_id=e.id AND p.estado='activo') productos, "
            "(SELECT COUNT(*) FROM erp_ventas v WHERE v.empresa_id=e.id AND v.estado='completada') ventas, "
            "(SELECT COUNT(*) FROM derivaciones d WHERE d.empresa_id=e.id AND d.estado='pendiente') pendientes, "
            "(SELECT MAX(a.creado) FROM auditoria a WHERE a.empresa_id=e.id) ultima_actividad "
            "FROM empresas e ORDER BY e.id").fetchall()
        salida = []
        for f in filas:
            d = fila_a_dict(f)
            d["activa"] = bool(d["activa"])
            d.pop("config_json", None)
            d["modulos"] = modulos_activos(c, f["id"])
            salida.append(d)
    return salida


def crear(actor: dict, datos: dict, ip: str = "") -> dict:
    """Crea un cliente empresarial con sus módulos. Si se indica 'admin_usuario', crea también su administrador con una
    contraseña temporal (se muestra una sola vez y el usuario debe cambiarla al entrar)."""
    v = _datos_empresa(datos)
    codigo = base.una_linea(datos.get("codigo"), "Código", 30, obligatorio=True).lower()
    if not _RE_CODIGO.fullmatch(codigo):
        raise ErrorNegocio("Código: 3 a 30 caracteres, solo minúsculas, números y guiones (ej: mi-tienda).")
    modulos = _validar_modulos(datos.get("modulos") or [])
    admin_usuario = base.una_linea(datos.get("admin_usuario"), "Usuario administrador", 40)
    if admin_usuario:
        try:
            auth.validar_nombre_usuario(admin_usuario)
        except ValueError as e:
            raise ErrorNegocio(str(e))
    ahora = ahora_iso()
    clave = None
    with transaccion() as c:
        if c.execute("SELECT 1 FROM empresas WHERE codigo=?", (codigo,)).fetchone():
            raise ErrorNegocio("Ya existe una empresa con ese código.", 409)
        if admin_usuario and c.execute("SELECT 1 FROM usuarios WHERE usuario=?", (admin_usuario,)).fetchone():
            raise ErrorNegocio("Ese nombre de usuario ya existe.", 409)
        eid = c.execute(
            "INSERT INTO empresas (codigo, nombre, contacto_nombre, contacto_correo, contacto_telefono, notas, activa, config_json, creada, actualizada) "
            "VALUES (?,?,?,?,?,?,1,?,?,?)",
            (codigo, v["nombre"], v["contacto_nombre"], v["contacto_correo"], v["contacto_telefono"], v["notas"],
             json.dumps(CONFIG_EMPRESA_POR_DEFECTO, ensure_ascii=False), ahora, ahora)).lastrowid
        _poner_modulos(c, eid, modulos)
        if admin_usuario:
            clave = secrets.token_urlsafe(10)
            sal, h = auth.preparar_clave(clave)
            c.execute("INSERT INTO usuarios (usuario, rol, sal, clave_hash, activo, creado, empresa_id, nombre, debe_cambiar_clave) VALUES (?,?,?,?,1,?,?,?,1)",
                      (admin_usuario, "cliente", sal, h, ahora, eid, v["contacto_nombre"]))
        auditar(c, eid, actor, "empresa.crear", "empresa", eid, {"codigo": codigo, "nombre": v["nombre"], "modulos": modulos, "admin": admin_usuario or None}, ip)
    r = {"empresa": obtener(eid)}
    if clave:
        r["admin"] = {"usuario": admin_usuario, "clave_temporal": clave}
    return r


def editar(actor: dict, empresa_id: int, datos: dict, ip: str = "") -> dict:
    nuevo = _datos_empresa(datos, parcial=True)
    if not nuevo:
        raise ErrorNegocio("No hay cambios para guardar.")
    with transaccion() as c:
        if not c.execute("SELECT 1 FROM empresas WHERE id=?", (empresa_id,)).fetchone():
            raise ErrorNegocio("Empresa no encontrada.", 404)
        sets = ", ".join(f"{k}=?" for k in nuevo)
        c.execute(f"UPDATE empresas SET {sets}, actualizada=? WHERE id=?", [*nuevo.values(), ahora_iso(), empresa_id])
        auditar(c, empresa_id, actor, "empresa.editar", "empresa", empresa_id, nuevo, ip)
    return obtener(empresa_id)


def activar(actor: dict, empresa_id: int, activa: bool, ip: str = "") -> dict:
    with transaccion() as c:
        if not c.execute("SELECT 1 FROM empresas WHERE id=?", (empresa_id,)).fetchone():
            raise ErrorNegocio("Empresa no encontrada.", 404)
        c.execute("UPDATE empresas SET activa=?, actualizada=? WHERE id=?", (1 if activa else 0, ahora_iso(), empresa_id))
        if not activa:       # se cierran las sesiones abiertas de sus usuarios
            c.execute("DELETE FROM sesiones WHERE usuario_id IN (SELECT id FROM usuarios WHERE empresa_id=?)", (empresa_id,))
        auditar(c, empresa_id, actor, "empresa.activar" if activa else "empresa.desactivar", "empresa", empresa_id, None, ip)
    return obtener(empresa_id)


def fijar_modulos(actor: dict, empresa_id: int, modulos, ip: str = "") -> dict:
    lista = _validar_modulos(modulos)
    with transaccion() as c:
        if not c.execute("SELECT 1 FROM empresas WHERE id=?", (empresa_id,)).fetchone():
            raise ErrorNegocio("Empresa no encontrada.", 404)
        antes = modulos_activos(c, empresa_id)
        _poner_modulos(c, empresa_id, lista)
        auditar(c, empresa_id, actor, "empresa.modulos", "empresa", empresa_id, {"antes": antes, "despues": lista}, ip)
    return obtener(empresa_id)


# ---------------------------------------------------------------- configuración de cada empresa
def obtener_config(empresa_id: int) -> dict:
    with lectura() as c:
        f = c.execute("SELECT config_json FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if f is None:
        raise ErrorNegocio("Empresa no encontrada.", 404)
    cfg = dict(CONFIG_EMPRESA_POR_DEFECTO)
    try:
        cfg.update(json.loads(f["config_json"] or "{}"))
    except ValueError:
        pass
    return cfg


def guardar_config(actor: dict, empresa_id: int, datos: dict, ip: str = "") -> dict:
    cfg = obtener_config(empresa_id)
    cambios = {}
    if "ventas_requieren_caja" in datos:
        if not isinstance(datos["ventas_requieren_caja"], bool):
            raise ErrorNegocio("«Ventas requieren caja abierta» debe ser Sí o No.")
        cambios["ventas_requieren_caja"] = datos["ventas_requieren_caja"]
    if "descuento_max_pct" in datos:
        cambios["descuento_max_pct"] = entero(datos["descuento_max_pct"], "Descuento máximo (%)", 0, 100)
    if "asistente_nombre" in datos:
        cambios["asistente_nombre"] = base.una_linea(datos["asistente_nombre"], "Nombre del asistente", 40)
    if "asistente_bienvenida" in datos:
        cambios["asistente_bienvenida"] = base.una_linea(datos["asistente_bienvenida"], "Mensaje de bienvenida", 300)
    if "asistente_color" in datos:
        color = base.una_linea(datos["asistente_color"], "Color", 7)
        if color and not _RE_COLOR.match(color):
            raise ErrorNegocio("Color: usa el formato #RRGGBB (ej: #283627).")
        cambios["asistente_color"] = color
    if "respuestas_rapidas" in datos:
        crudo = datos["respuestas_rapidas"]
        if isinstance(crudo, str):
            crudo = crudo.splitlines()
        if not isinstance(crudo, list):
            raise ErrorNegocio("Las respuestas rápidas deben ser una lista de frases.")
        frases = [base.una_linea(x, "Respuesta rápida", 200) for x in crudo if isinstance(x, str) and x.strip()]
        if len(frases) > 12:
            raise ErrorNegocio("Puedes guardar hasta 12 respuestas rápidas.")
        cambios["respuestas_rapidas"] = frases
    if "horario_activo" in datos or "copia_cierre" in datos:
        for k in ("horario_activo", "copia_cierre"):
            if k in datos:
                if not isinstance(datos[k], bool):
                    raise ErrorNegocio("Los interruptores deben ser Sí o No.")
                cambios[k] = datos[k]
    if "horario_dias" in datos:
        dias_ = datos["horario_dias"]
        if not isinstance(dias_, list) or not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 6 for x in dias_):
            raise ErrorNegocio("Días de atención no válidos.")
        cambios["horario_dias"] = sorted(set(dias_))
    for k, nom in (("horario_desde", "Hora de inicio"), ("horario_hasta", "Hora de término")):
        if k in datos:
            h = base.una_linea(datos[k], nom, 5)
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", h):
                raise ErrorNegocio(f"{nom}: usa el formato HH:MM (ej: 09:00).")
            cambios[k] = h
    if cambios.get("horario_activo") or ("horario_desde" in cambios or "horario_hasta" in cambios):
        d_, h_ = cambios.get("horario_desde", cfg.get("horario_desde")), cambios.get("horario_hasta", cfg.get("horario_hasta"))
        if d_ >= h_:
            raise ErrorNegocio("La hora de término debe ser posterior a la de inicio.")
    if "tienda_avisos_activo" in datos:
        if not isinstance(datos["tienda_avisos_activo"], bool):
            raise ErrorNegocio("«Avisar a los clientes» debe ser Sí o No.")
        cambios["tienda_avisos_activo"] = datos["tienda_avisos_activo"]
    if "tienda_recordatorio_dias" in datos:
        cambios["tienda_recordatorio_dias"] = entero(datos["tienda_recordatorio_dias"], "Días para el recordatorio", 0, 30)
    if "tienda_retiro_info" in datos:
        cambios["tienda_retiro_info"] = base.una_linea(datos["tienda_retiro_info"], "Información de retiro", 200)
    if "privacidad_responsable" in datos:
        cambios["privacidad_responsable"] = base.una_linea(datos["privacidad_responsable"], "Responsable de los datos", 120)
    if "privacidad_correo" in datos:
        correo = base.una_linea(datos["privacidad_correo"], "Correo de privacidad", 150)
        if correo and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}", correo):
            raise ErrorNegocio("Correo de privacidad: escribe un correo válido.")
        cambios["privacidad_correo"] = correo
    if not cambios:
        raise ErrorNegocio("No hay cambios para guardar.")
    cfg.update(cambios)
    with transaccion() as c:
        c.execute("UPDATE empresas SET config_json=?, actualizada=? WHERE id=?", (json.dumps(cfg, ensure_ascii=False), ahora_iso(), empresa_id))
        auditar(c, empresa_id, actor, "empresa.config", "empresa", empresa_id, cambios, ip)
    return cfg


# ---------------------------------------------------------------- estadísticas y supervisión (admin general)
def estadisticas_plataforma() -> dict:
    """Cifras generales para el administrador de Lia: clientes, servicios contratados y cuentas. No incluye ventas, caja, inventario ni conversaciones."""
    with lectura() as c:
        def uno(sql, *a):
            return c.execute(sql, a).fetchone()[0]
        mods = {m: uno("SELECT COUNT(*) FROM empresa_modulos em JOIN empresas e ON e.id=em.empresa_id WHERE em.modulo=? AND em.activo=1 AND e.activa=1", m) for m in permisos.MODULOS}
        return {
            "empresas": {"total": uno("SELECT COUNT(*) FROM empresas"), "activas": uno("SELECT COUNT(*) FROM empresas WHERE activa=1")},
            "usuarios": {"total": uno("SELECT COUNT(*) FROM usuarios WHERE rol IN ('admin','cliente')"), "activos": uno("SELECT COUNT(*) FROM usuarios WHERE activo=1 AND rol IN ('admin','cliente')")},
            "modulos": [{"id": m, "nombre": permisos.MODULOS[m]["nombre"], "empresas": n} for m, n in mods.items()],
            "solicitudes_contacto": uno("SELECT COUNT(*) FROM solicitudes"),
        }


def supervision() -> list:
    """Clientes y servicios que tiene contratados cada uno. Nada de su operación interna."""
    with lectura() as c:
        return [{"id": e["id"], "codigo": e["codigo"], "nombre": e["nombre"], "activa": bool(e["activa"]), "modulos": modulos_activos(c, e["id"])}
                for e in c.execute("SELECT id, codigo, nombre, activa FROM empresas ORDER BY id").fetchall()]


def atencion_por_empresa(filtros: dict) -> dict:
    """Uso del servicio de atención por empresa, solo con cifras (canales, estados, asignación). Sin conversaciones, contactos ni ventas."""
    import derivaciones
    import reportes
    desde, hasta = reportes._periodo(filtros)          # valida las fechas; sin fechas = últimos 30 días (igual para chatbot y solicitudes)
    with lectura() as c:
        filas = c.execute("SELECT id, codigo, nombre, activa FROM empresas ORDER BY nombre").fetchall()
        lista = [(f, modulos_activos(c, f["id"])) for f in filas]
    salida = []
    for f, mods in lista:
        if not ({"erp", "chatbot", "flujo"} & set(mods)):
            continue
        rep = reportes.generar([f["id"]], {"desde": desde, "hasta": hasta}, ("chatbot",), detallado=True)["chatbot"]
        der = derivaciones.estadisticas(f["id"], desde, hasta, detallado=True)
        salida.append({
            "id": f["id"], "nombre": f["nombre"], "activa": bool(f["activa"]), "modulos": mods,
            "chatbot": {"consultas": rep["consultas"], "conversaciones": rep["conversaciones"], "por_canal": rep["por_canal"]},
            "derivaciones": {"total": der["total"], "pendientes": der["pendientes"], "por_canal_estado": der["por_canal_estado"], "asignacion": der["asignacion"]},
        })
    return {"periodo": {"desde": desde, "hasta": hasta}, "empresas": salida}


def actividad(filtros: dict, empresa_id=None, solo_plataforma: bool = False) -> dict:
    """Registro de actividad (auditoría). Si empresa_id viene fijado, solo muestra esa empresa."""
    donde, params = [], []
    if solo_plataforma:         # el administrador de Lia ve la gestión de clientes, no lo que hace cada empresa por dentro
        donde.append("(a.accion IN ('empresa.crear','empresa.editar','empresa.activar','empresa.modulos') OR a.usuario_id IN (SELECT id FROM usuarios WHERE rol='admin'))")
    if empresa_id is not None:
        donde.append("a.empresa_id = ?")
        params.append(empresa_id)
    elif str(filtros.get("empresa_id") or "").strip():
        donde.append("a.empresa_id = ?")
        params.append(entero(filtros["empresa_id"], "Empresa", 1, 10 ** 9))
    if str(filtros.get("usuario_id") or "").strip():
        donde.append("a.usuario_id = ?")
        params.append(entero(filtros["usuario_id"], "Usuario", 1, 10 ** 12))
    accion = str(filtros.get("accion") or "").strip()[:40]
    if accion:
        donde.append("a.accion LIKE ? ESCAPE '\\'")
        params.append(accion.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    desde, hasta = base.rango_fechas(filtros.get("desde"), filtros.get("hasta"))
    if desde:
        donde.append("substr(a.creado,1,10) >= ?")
        params.append(desde)
    if hasta:
        donde.append("substr(a.creado,1,10) <= ?")
        params.append(hasta)
    pagina = max(1, entero(filtros.get("pagina") or 1, "Página", 1, 100000))
    por = entero(filtros.get("por_pagina") or 50, "Tamaño de página", 1, 200)
    sql = (" WHERE " + " AND ".join(donde)) if donde else ""
    with lectura() as c:
        total = c.execute("SELECT COUNT(*) FROM auditoria a" + sql, params).fetchone()[0]
        filas = c.execute("SELECT a.*, e.nombre empresa FROM auditoria a LEFT JOIN empresas e ON e.id=a.empresa_id" + sql +
                          " ORDER BY a.id DESC LIMIT ? OFFSET ?", params + [por, (pagina - 1) * por]).fetchall()
    return {"total": total, "pagina": pagina, "por_pagina": por, "items": filas_a_dicts(filas)}
