"""
Administración de usuarios desde el panel (reemplaza el uso de crear_usuario.py en la terminal, que sigue funcionando).

Reglas:
  - El administrador general (admin) puede administrar usuarios de cualquier empresa y crear otros administradores generales.
  - El administrador de una empresa (rol cliente) solo ve y administra usuarios de SU empresa y no puede crear administradores generales.
  - Nadie puede desactivarse a sí mismo; no se puede dejar la plataforma sin ningún administrador general activo.
  - Las contraseñas se guardan con scrypt + sal. Al crear un usuario o restablecer su clave se genera una contraseña temporal
    que se muestra UNA sola vez y el usuario debe cambiarla al entrar. Las sesiones abiertas se cierran.
"""
import json
import re
import secrets

import auth
import base
import permisos
from base import ErrorNegocio, ahora_iso, auditar, entero, filas_a_dicts, lectura, transaccion


# El administrador general solo gestiona administradores de Lia y la cuenta de administrador de cada empresa.
# Los trabajadores (vendedores, atención) los administra cada empresa: Lia no los ve.
ROLES_DEL_ADMIN = ("admin", "cliente")
_RE_CORREO = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]{2,}$")


def _correo(valor) -> str:
    """Correo opcional: vacío se acepta; si viene, debe ser válido (sirve para avisos de solicitudes de atención)."""
    v = base.una_linea(valor, "Correo", 150)
    if v and not _RE_CORREO.match(v):
        raise ErrorNegocio("El correo no es válido.")
    return v


def _es_admin(actor: dict) -> bool:
    return actor.get("rol") == "admin"


def _publico(f, empresas: dict = None) -> dict:
    return {
        "id": f["id"], "usuario": f["usuario"], "nombre": f["nombre"], "correo": (f["correo"] if "correo" in f.keys() else "") or "", "rol": f["rol"], "rol_etiqueta": permisos.ROLES.get(f["rol"], f["rol"]),
        "empresa_id": f["empresa_id"], "empresa": (empresas or {}).get(f["empresa_id"], ""), "activo": bool(f["activo"]),
        "creado": f["creado"], "ultimo_acceso": f["ultimo_acceso"], "debe_cambiar_clave": bool(f["debe_cambiar_clave"]),
        "permisos_extra": base.lista_json(f["permisos_extra"]), "permisos_quitar": base.lista_json(f["permisos_quitar"]),
    }


def meta(actor: dict) -> dict:
    """Roles que puede asignar quien consulta y el catálogo de permisos."""
    roles = list(ROLES_DEL_ADMIN) if _es_admin(actor) else list(permisos.ROLES_EMPRESA)
    with lectura() as c:
        empresas = filas_a_dicts(c.execute("SELECT id, nombre FROM empresas WHERE activa=1 ORDER BY nombre").fetchall()) if _es_admin(actor) else []
    return {
        "roles": [{"id": r, "etiqueta": permisos.ROLES[r], "permisos": sorted(permisos.ROL_PERMISOS[r] & set(permisos.PERMISOS))} for r in roles],
        "permisos": [{"id": k, "etiqueta": v} for k, v in permisos.PERMISOS.items()],
        "empresas": empresas,
    }


def _cargar(c, actor: dict, uid: int):
    f = c.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone()
    if f is None:
        raise ErrorNegocio("Usuario no encontrado.", 404)
    if _es_admin(actor) and f["rol"] not in ROLES_DEL_ADMIN:
        raise ErrorNegocio("Usuario no encontrado.", 404)
    if not _es_admin(actor) and (f["empresa_id"] != actor.get("empresa_id") or f["rol"] == "admin"):
        raise ErrorNegocio("Usuario no encontrado.", 404)       # no se revela que existe en otra empresa
    return f


def listar(actor: dict, empresa_id=None) -> list:
    with lectura() as c:
        empresas = {r["id"]: r["nombre"] for r in c.execute("SELECT id, nombre FROM empresas")}
        if _es_admin(actor):
            if empresa_id not in (None, ""):
                filas = c.execute("SELECT * FROM usuarios WHERE empresa_id=? AND rol IN ('admin','cliente') ORDER BY usuario", (entero(empresa_id, "Empresa", 1, 10 ** 9),)).fetchall()
            else:
                filas = c.execute("SELECT * FROM usuarios WHERE rol IN ('admin','cliente') ORDER BY rol!='admin', empresa_id, usuario").fetchall()
        else:
            filas = c.execute("SELECT * FROM usuarios WHERE empresa_id=? AND rol!='admin' ORDER BY usuario", (actor.get("empresa_id"),)).fetchall()
    return [_publico(f, empresas) for f in filas]


def _validar_rol_asignable(actor: dict, rol: str):
    if rol not in permisos.ROLES:
        raise ErrorNegocio("Rol no válido.")
    if _es_admin(actor) and rol not in ROLES_DEL_ADMIN:
        raise ErrorNegocio("Los trabajadores de cada empresa los administra la propia empresa desde su panel.", 403)
    if rol == "admin" and not _es_admin(actor):
        raise ErrorNegocio("No tienes permiso para crear administradores generales.", 403)


def _empresa_destino(c, actor: dict, rol: str, empresa_id):
    if rol == "admin":
        return None
    eid = empresa_id if _es_admin(actor) else actor.get("empresa_id")
    eid = entero(eid, "Empresa", 1, 10 ** 9)
    if not c.execute("SELECT 1 FROM empresas WHERE id=?", (eid,)).fetchone():
        raise ErrorNegocio("La empresa no existe.")
    return eid


def crear(actor: dict, datos: dict, ip: str = "") -> dict:
    rol = str(datos.get("rol") or "").strip()
    _validar_rol_asignable(actor, rol)
    try:
        usuario = auth.validar_nombre_usuario(datos.get("usuario"))
    except ValueError as e:
        raise ErrorNegocio(str(e))
    nombre = base.una_linea(datos.get("nombre"), "Nombre", 100)
    correo = _correo(datos.get("correo"))
    clave = secrets.token_urlsafe(10)
    sal, h = auth.preparar_clave(clave)
    with transaccion() as c:
        eid = _empresa_destino(c, actor, rol, datos.get("empresa_id"))
        if eid is not None:
            # ID de trabajador: el acceso queda como "<empresa>.<id>", así nunca choca con administradores de Lia ni con otras empresas.
            cod = c.execute("SELECT codigo FROM empresas WHERE id=?", (eid,)).fetchone()["codigo"]
            pref = cod + "."
            if not usuario.lower().startswith(pref.lower()):
                usuario = pref + usuario
            try:
                usuario = auth.validar_nombre_usuario(usuario)
            except ValueError as e:
                raise ErrorNegocio("El ID de trabajador es demasiado largo o tiene caracteres no válidos." if "largo" in str(e).lower() or "40" in str(e) else str(e))
        if c.execute("SELECT 1 FROM usuarios WHERE usuario=?", (usuario,)).fetchone():
            raise ErrorNegocio("Ese ID de trabajador ya existe en esta empresa.", 409)
        uid = c.execute(
            "INSERT INTO usuarios (usuario, rol, sal, clave_hash, activo, creado, empresa_id, nombre, correo, debe_cambiar_clave) VALUES (?,?,?,?,1,?,?,?,?,1)",
            (usuario, rol, sal, h, ahora_iso(), eid, nombre, correo)).lastrowid
        auditar(c, eid, actor, "usuario.crear", "usuario", uid, {"usuario": usuario, "rol": rol}, ip)
        fila = c.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone()
    return {"usuario": _publico(fila), "clave_temporal": clave}


def editar(actor: dict, uid: int, datos: dict, ip: str = "") -> dict:
    with transaccion() as c:
        f = _cargar(c, actor, uid)
        cambios = {}
        if "nombre" in datos:
            cambios["nombre"] = base.una_linea(datos["nombre"], "Nombre", 100)
        if "correo" in datos:
            cambios["correo"] = _correo(datos["correo"])
        if "rol" in datos and datos["rol"] != f["rol"]:
            _validar_rol_asignable(actor, datos["rol"])
            if f["id"] == actor.get("id"):
                raise ErrorNegocio("No puedes cambiar tu propio rol.", 403)
            if f["rol"] == "admin" and _admins_activos_otros(c, f["id"]) == 0:
                raise ErrorNegocio("Debe quedar al menos un administrador general activo.", 409)
            cambios["rol"] = datos["rol"]
            if datos["rol"] == "admin":
                cambios["empresa_id"] = None
            elif f["rol"] == "admin":
                cambios["empresa_id"] = _empresa_destino(c, actor, datos["rol"], datos.get("empresa_id"))
        elif "empresa_id" in datos and _es_admin(actor) and f["rol"] != "admin":
            cambios["empresa_id"] = _empresa_destino(c, actor, f["rol"], datos["empresa_id"])
        if not cambios:
            raise ErrorNegocio("No hay cambios para guardar.")
        sets = ", ".join(f"{k}=?" for k in cambios)
        c.execute(f"UPDATE usuarios SET {sets} WHERE id=?", [*cambios.values(), uid])
        if "rol" in cambios or "empresa_id" in cambios:
            c.execute("DELETE FROM sesiones WHERE usuario_id=?", (uid,))       # los permisos cambiaron: que vuelva a entrar
        auditar(c, f["empresa_id"], actor, "usuario.editar", "usuario", uid, cambios, ip)
        return _publico(c.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone())


def _admins_activos_otros(c, excepto_id: int) -> int:
    return c.execute("SELECT COUNT(*) FROM usuarios WHERE rol='admin' AND activo=1 AND id!=?", (excepto_id,)).fetchone()[0]


def activar(actor: dict, uid: int, activo: bool, ip: str = "") -> dict:
    with transaccion() as c:
        f = _cargar(c, actor, uid)
        if not activo:
            if f["id"] == actor.get("id"):
                raise ErrorNegocio("No puedes desactivar tu propio usuario.", 403)
            if f["rol"] == "admin" and _admins_activos_otros(c, f["id"]) == 0:
                raise ErrorNegocio("Debe quedar al menos un administrador general activo.", 409)
        c.execute("UPDATE usuarios SET activo=? WHERE id=?", (1 if activo else 0, uid))
        if not activo:
            c.execute("DELETE FROM sesiones WHERE usuario_id=?", (uid,))
        auditar(c, f["empresa_id"], actor, "usuario.activar" if activo else "usuario.desactivar", "usuario", uid, {"usuario": f["usuario"]}, ip)
        return _publico(c.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone())


def restablecer_clave(actor: dict, uid: int, ip: str = "") -> dict:
    """Genera una contraseña temporal nueva (se muestra una sola vez). El usuario deberá cambiarla al entrar."""
    clave = secrets.token_urlsafe(10)
    sal, h = auth.preparar_clave(clave)
    with transaccion() as c:
        f = _cargar(c, actor, uid)
        c.execute("UPDATE usuarios SET sal=?, clave_hash=?, debe_cambiar_clave=1 WHERE id=?", (sal, h, uid))
        c.execute("DELETE FROM sesiones WHERE usuario_id=?", (uid,))
        auditar(c, f["empresa_id"], actor, "usuario.restablecer_clave", "usuario", uid, {"usuario": f["usuario"]}, ip)
    return {"usuario": f["usuario"], "clave_temporal": clave}


def fijar_permisos(actor: dict, uid: int, extra, quitar, ip: str = "") -> dict:
    """Ajusta permisos individuales sobre los del rol: 'extra' los suma y 'quitar' los resta."""
    validos = permisos.permisos_validos()
    for nombre, lista in (("extra", extra), ("quitar", quitar)):
        if not isinstance(lista, list) or any(p not in validos for p in lista):
            raise ErrorNegocio(f"Permisos «{nombre}» no válidos.")
    extra, quitar = sorted(set(extra)), sorted(set(quitar) - set(extra))
    with transaccion() as c:
        f = _cargar(c, actor, uid)
        if f["rol"] == "admin":
            raise ErrorNegocio("Los permisos del administrador general no se pueden modificar.", 403)
        c.execute("UPDATE usuarios SET permisos_extra=?, permisos_quitar=? WHERE id=?", (json.dumps(extra), json.dumps(quitar), uid))
        c.execute("DELETE FROM sesiones WHERE usuario_id=?", (uid,))
        auditar(c, f["empresa_id"], actor, "usuario.permisos", "usuario", uid, {"extra": extra, "quitar": quitar}, ip)
        return _publico(c.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone())


def actividad_usuario(actor: dict, uid: int, limite=100) -> list:
    with lectura() as c:
        f = _cargar(c, actor, uid)
        filas = c.execute("SELECT accion, entidad, entidad_id, detalle, ip, creado FROM auditoria WHERE usuario_id=? ORDER BY id DESC LIMIT ?",
                          (f["id"], entero(limite, "Límite", 1, 500))).fetchall()
    return filas_a_dicts(filas)
