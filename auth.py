"""
Inicio de sesión y roles de la plataforma.

Dos roles:
  admin    -> quien ofrece el servicio: ve /admin (solicitudes de contacto, canales, configuración).
              No ve la operación interna de las empresas (privacidad).
  cliente  -> el negocio que contrató la plataforma: ve /cliente (pedidos, cotizaciones, conversaciones, catálogo).

Seguridad:
  - Las contraseñas se guardan con scrypt + sal aleatoria (nunca en texto plano).
  - No existen usuarios ni contraseñas por defecto: se crean con `python crear_usuario.py`.
  - La sesión es una cookie HttpOnly + SameSite=Strict con un identificador aleatorio; en la base solo se guarda su hash.
  - Límite de intentos fallidos: 5 cada 10 minutos por usuario y 30 por IP.
  - Las peticiones POST de sesión rechazan orígenes de otros sitios.

Los usuarios y sesiones viven en data/plataforma.db (la misma base de la plataforma).
"""
import hashlib
import hmac
import os
import secrets
import threading
import time
from contextlib import closing
from datetime import datetime
from urllib.parse import urlparse

import db
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "plataforma.db")

ROLES = ("admin", "cliente", "vendedor", "atencion")
COOKIE = "lia_sesion"
DURACION_SESION = 12 * 3600       # segundos
CLAVE_MIN = 10
MAX_FALLOS = 5                    # por usuario
MAX_FALLOS_IP = 30                # por IP (más alto: detrás de un proxy muchos usuarios comparten IP)
VENTANA_FALLOS = 600              # segundos
_SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)

_fallos = {}                      # clave de límite -> instantes de intentos fallidos
_fallos_lock = threading.Lock()


# ---------------------------------------------------------------- base de datos
def _con():
    return db.conectar(DB_PATH, timeout=10)


_TABLAS_USUARIOS_PG = """
CREATE EXTENSION IF NOT EXISTS citext;
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario TEXT NOT NULL UNIQUE COLLATE NOCASE,
    rol TEXT NOT NULL CHECK (rol IN ('admin','cliente','vendedor','atencion')),
    sal BLOB NOT NULL,
    clave_hash BLOB NOT NULL,
    activo INTEGER NOT NULL DEFAULT 1,
    creado TEXT NOT NULL,
    empresa_id INTEGER,
    nombre TEXT NOT NULL DEFAULT '' COLLATE NOCASE,
    permisos_extra TEXT NOT NULL DEFAULT '[]',
    permisos_quitar TEXT NOT NULL DEFAULT '[]',
    debe_cambiar_clave INTEGER NOT NULL DEFAULT 0,
    ultimo_acceso TEXT
);
CREATE TABLE IF NOT EXISTS sesiones (
    id_hash TEXT PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    expira REAL NOT NULL
);
"""

_TABLAS_USUARIOS_SQLITE = """
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    usuario TEXT NOT NULL UNIQUE COLLATE NOCASE,
    rol TEXT NOT NULL CHECK (rol IN ('admin','cliente')),
    sal BLOB NOT NULL,
    clave_hash BLOB NOT NULL,
    activo INTEGER NOT NULL DEFAULT 1,
    creado TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sesiones (
    id_hash TEXT PRIMARY KEY,
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    expira REAL NOT NULL
);
"""


def iniciar():
    with closing(_con()) as con, con:
        con.executescript(_TABLAS_USUARIOS_PG if db.es_postgres() else _TABLAS_USUARIOS_SQLITE)


# ---------------------------------------------------------------- contraseñas
def _hash(clave: str, sal: bytes) -> bytes:
    return hashlib.scrypt(clave.encode("utf-8"), salt=sal, **_SCRYPT)


def _validar_nombre(usuario: str) -> str:
    u = (usuario or "").strip()
    if not (3 <= len(u) <= 40) or not all(c.isalnum() or c in "._-@" for c in u):
        raise ValueError("El usuario debe tener 3 a 40 caracteres: letras, números, punto, guion o @.")
    return u


def _validar_clave(clave: str):
    if len(clave or "") < CLAVE_MIN:
        raise ValueError("La contraseña debe tener al menos %d caracteres." % CLAVE_MIN)
    if len(clave) > 200:
        raise ValueError("La contraseña es demasiado larga.")


def crear_usuario(usuario: str, clave: str, rol: str, empresa_id=None, nombre: str = "", debe_cambiar_clave: bool = False) -> int:
    """Crea un usuario y devuelve su id. Lanza ValueError si los datos no sirven o el usuario ya existe.
    Los usuarios que no son admin pertenecen a una empresa (por defecto la 1, como en las instalaciones anteriores)."""
    if rol not in ROLES:
        raise ValueError("El rol no es válido.")
    usuario = _validar_nombre(usuario)
    _validar_clave(clave)
    if rol != "admin" and empresa_id is None:
        empresa_id = 1
    if rol == "admin":
        empresa_id = None
    sal = secrets.token_bytes(16)
    try:
        with closing(_con()) as con, con:
            cur = con.execute(
                "INSERT INTO usuarios(usuario, rol, sal, clave_hash, creado, empresa_id, nombre, debe_cambiar_clave) VALUES (?,?,?,?,?,?,?,?)",
                (usuario, rol, sal, _hash(clave, sal), datetime.now().isoformat(timespec="seconds"), empresa_id, (nombre or "").strip()[:100],
                 1 if debe_cambiar_clave else 0),
            )
            return cur.lastrowid
    except db.errores.IntegrityError:
        raise ValueError("Ese usuario ya existe.")


def preparar_clave(clave: str):
    """Valida una contraseña y devuelve (sal, hash) para guardarla. Las contraseñas nunca se guardan en texto plano."""
    _validar_clave(clave)
    sal = secrets.token_bytes(16)
    return sal, _hash(clave, sal)


def validar_nombre_usuario(usuario: str) -> str:
    return _validar_nombre(usuario)


def cambiar_clave_usuario(usuario: str, clave_nueva: str) -> bool:
    _validar_clave(clave_nueva)
    sal = secrets.token_bytes(16)
    with closing(_con()) as con, con:
        cur = con.execute("UPDATE usuarios SET sal=?, clave_hash=?, debe_cambiar_clave=0 WHERE usuario=?", (sal, _hash(clave_nueva, sal), usuario))
        if cur.rowcount:
            con.execute("DELETE FROM sesiones WHERE usuario_id=(SELECT id FROM usuarios WHERE usuario=?)", (usuario,))
        return bool(cur.rowcount)


def _verificar(usuario: str, clave: str):
    """Devuelve la fila del usuario si usuario y clave son correctos; si no, None. Tarda parecido en ambos casos."""
    with closing(_con()) as con:
        fila = con.execute(
            "SELECT u.* FROM usuarios u LEFT JOIN empresas e ON e.id=u.empresa_id "
            "WHERE u.usuario=? AND u.activo=1 AND (u.rol='admin' OR e.activa=1)", (usuario,)).fetchone()
    if fila is None:
        _hash(clave, b"\x00" * 16)          # trabajo equivalente: no revela si el usuario existe
        return None
    return fila if hmac.compare_digest(_hash(clave, fila["sal"]), fila["clave_hash"]) else None


# ---------------------------------------------------------------- límite de intentos
def _claves_limite(ip: str, usuario: str):
    return ("ip:" + ip, "u:" + (usuario or "").lower()[:60])


def _bloqueado(ip: str, usuario: str) -> bool:
    ahora = time.time()
    with _fallos_lock:
        for k in _claves_limite(ip, usuario):
            recientes = [t for t in _fallos.get(k, []) if ahora - t < VENTANA_FALLOS]
            _fallos[k] = recientes
            if len(recientes) >= (MAX_FALLOS_IP if k.startswith("ip:") else MAX_FALLOS):
                return True
    return False


def _registrar_fallo(ip: str, usuario: str):
    with _fallos_lock:
        for k in _claves_limite(ip, usuario):
            _fallos.setdefault(k, []).append(time.time())
        if len(_fallos) > 5000:
            _fallos.clear()


def _limpiar_fallos(ip: str, usuario: str):
    with _fallos_lock:
        for k in _claves_limite(ip, usuario):
            _fallos.pop(k, None)


# ---------------------------------------------------------------- sesiones
def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _abrir_sesion(usuario_id: int) -> str:
    token = secrets.token_urlsafe(32)
    with closing(_con()) as con, con:
        con.execute("DELETE FROM sesiones WHERE expira < ?", (time.time(),))
        con.execute("INSERT INTO sesiones(id_hash, usuario_id, expira) VALUES (?,?,?)",
                    (_hash_token(token), usuario_id, time.time() + DURACION_SESION))
    return token


def _cerrar_sesion(token: str):
    with closing(_con()) as con, con:
        con.execute("DELETE FROM sesiones WHERE id_hash=?", (_hash_token(token),))


def usuario_actual(request: Request):
    """Devuelve los datos de la sesión de la petición (id, usuario, rol, empresa, permisos extra/quitados), o None.
    Un usuario de una empresa desactivada no puede usar la plataforma."""
    token = request.cookies.get(COOKIE, "")
    if not token or len(token) > 200:
        return None
    with closing(_con()) as con:
        fila = con.execute(
            "SELECT u.id, u.usuario, u.rol, u.empresa_id, u.nombre, u.permisos_extra, u.permisos_quitar, u.debe_cambiar_clave, "
            "e.activa empresa_activa FROM sesiones s JOIN usuarios u ON u.id=s.usuario_id "
            "LEFT JOIN empresas e ON e.id=u.empresa_id "
            "WHERE s.id_hash=? AND s.expira>? AND u.activo=1",
            (_hash_token(token), time.time()),
        ).fetchone()
    if not fila:
        return None
    if fila["rol"] != "admin" and not fila["empresa_activa"]:
        return None
    return {
        "id": fila["id"], "usuario": fila["usuario"], "rol": fila["rol"], "empresa_id": fila["empresa_id"], "nombre": fila["nombre"],
        "permisos_extra": _lista(fila["permisos_extra"]), "permisos_quitar": _lista(fila["permisos_quitar"]),
        "debe_cambiar_clave": bool(fila["debe_cambiar_clave"]),
    }


def _lista(valor):
    import json
    try:
        r = json.loads(valor or "[]")
        return r if isinstance(r, list) else []
    except ValueError:
        return []


def exigir_rol(request: Request, *roles):
    """Para las rutas protegidas: 401 si no hay sesión, 403 si el rol no corresponde."""
    u = usuario_actual(request)
    if u is None:
        raise HTTPException(status_code=401, detail="Inicia sesión para continuar")
    if u["rol"] not in roles:
        raise HTTPException(status_code=403, detail="Tu usuario no tiene permiso para ver esto")
    return u


def _mismo_origen(request: Request):
    origen = request.headers.get("origin")
    if origen and urlparse(origen).netloc != request.headers.get("host", ""):
        raise HTTPException(status_code=403, detail="Origen no permitido")


def _es_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


# ---------------------------------------------------------------- rutas
class LoginEntrada(BaseModel):
    usuario: str = Field(..., min_length=1, max_length=60)
    clave: str = Field(..., min_length=1, max_length=200)


class CambioClaveEntrada(BaseModel):
    clave_actual: str = Field(..., min_length=1, max_length=200)
    clave_nueva: str = Field(..., min_length=1, max_length=200)


def registrar_rutas(app):
    @app.post("/api/auth/login")
    def api_login(data: LoginEntrada, request: Request):
        _mismo_origen(request)
        ip = request.client.host if request.client else "?"
        usuario = data.usuario.strip()
        if _bloqueado(ip, usuario):
            raise HTTPException(status_code=429, detail="Demasiados intentos. Espera unos minutos e inténtalo de nuevo.")
        fila = _verificar(usuario, data.clave)
        if fila is None:
            _registrar_fallo(ip, usuario)
            raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos")
        _limpiar_fallos(ip, usuario)
        token = _abrir_sesion(fila["id"])
        with closing(_con()) as con, con:
            con.execute("UPDATE usuarios SET ultimo_acceso=? WHERE id=?", (datetime.now().isoformat(timespec="seconds"), fila["id"]))
        resp = JSONResponse({"usuario": fila["usuario"], "rol": fila["rol"], "debe_cambiar_clave": bool(fila["debe_cambiar_clave"])})
        resp.set_cookie(COOKIE, token, max_age=DURACION_SESION, httponly=True, samesite="strict",
                        secure=_es_https(request), path="/")
        return resp

    @app.post("/api/auth/logout")
    def api_logout(request: Request):
        _mismo_origen(request)
        token = request.cookies.get(COOKIE, "")
        if token:
            _cerrar_sesion(token)
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(COOKIE, path="/")
        return resp

    @app.get("/api/auth/yo")
    def api_yo(request: Request):
        u = usuario_actual(request)
        if u is None:
            raise HTTPException(status_code=401, detail="Sin sesión")
        return {"usuario": u["usuario"], "nombre": u["nombre"], "rol": u["rol"], "debe_cambiar_clave": u["debe_cambiar_clave"]}

    @app.post("/api/auth/cambiar-clave")
    def api_cambiar_clave(data: CambioClaveEntrada, request: Request):
        _mismo_origen(request)
        u = usuario_actual(request)
        if u is None:
            raise HTTPException(status_code=401, detail="Inicia sesión para continuar")
        ip = request.client.host if request.client else "?"
        if _bloqueado(ip, u["usuario"]):
            raise HTTPException(status_code=429, detail="Demasiados intentos. Espera unos minutos.")
        if _verificar(u["usuario"], data.clave_actual) is None:
            _registrar_fallo(ip, u["usuario"])
            raise HTTPException(status_code=403, detail="La contraseña actual no es correcta")
        try:
            cambiar_clave_usuario(u["usuario"], data.clave_nueva)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
        # el cambio cierra todas las sesiones: se abre una nueva para quien lo hizo
        with closing(_con()) as con:
            fila = con.execute("SELECT id FROM usuarios WHERE usuario=?", (u["usuario"],)).fetchone()
        token = _abrir_sesion(fila["id"])
        resp = JSONResponse({"ok": True})
        resp.set_cookie(COOKIE, token, max_age=DURACION_SESION, httponly=True, samesite="strict",
                        secure=_es_https(request), path="/")
        return resp
