"""
Utilidades comunes de la plataforma multi-cliente: base de datos, hora de Chile, validaciones y auditoría.

Todos los módulos nuevos (erp, derivaciones, empresas, reportes) usan este archivo para no repetir código:
  - con() / transaccion(): conexión a la base de datos (db.py elige PostgreSQL o SQLite; la transacción ordena las escrituras concurrentes).
  - ahora_iso() / hoy(): hora de Chile (America/Santiago). Se guarda como texto ISO sin zona, igual que el resto de la plataforma.
  - ErrorNegocio: error con mensaje para el usuario y código HTTP; las rutas lo convierten en respuesta.
  - auditar(): registro de operaciones importantes (tabla auditoria).
"""
import json
import os
import re
import unicodedata
from contextlib import contextmanager
from datetime import datetime

import db

try:  # En Windows requiere el paquete "tzdata" (ya viene con pandas); si falta, se usa la hora del equipo.
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("America/Santiago")
except Exception:  # noqa: BLE001
    TZ = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "data", "plataforma.db")
PITS_DB_PATH = os.path.join(BASE_DIR, "data", "pits.db")


class ErrorNegocio(Exception):
    """Error esperado (dato inválido, regla de negocio, permiso). El mensaje se muestra al usuario."""

    def __init__(self, mensaje: str, status: int = 422):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.status = status


# ---------------------------------------------------------------- hora de Chile
def ahora() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None) if TZ else datetime.now()


def ahora_iso() -> str:
    return ahora().isoformat(timespec="seconds")


def hoy() -> str:
    return ahora().strftime("%Y-%m-%d")


# ---------------------------------------------------------------- base de datos
def con():
    return db.conectar(DB_PATH, timeout=10)


@contextmanager
def lectura():
    c = con()
    try:
        yield c
    finally:
        c.close()


@contextmanager
def transaccion():
    """Transacción de escritura: toma el turno de escritura antes de leer, así dos ventas
    simultáneas no pueden descontar el mismo stock. Si algo falla, no se guarda nada."""
    c = db.conectar(DB_PATH, timeout=10, isolation_level=None)
    try:
        db.iniciar_escritura(c)
        yield c
        db.terminar(c, True)
    except BaseException:
        try:
            db.terminar(c, False)
        except db.errores.Error:
            pass
        raise
    finally:
        c.close()


def fila_a_dict(fila) -> dict:
    return {k: fila[k] for k in fila.keys()} if fila is not None else None


def filas_a_dicts(filas) -> list:
    return [fila_a_dict(f) for f in filas]


# ---------------------------------------------------------------- texto
def plegar(texto) -> str:
    """Minúsculas y sin tildes: 'Neumáticos' coincide con 'neumaticos'."""
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


# ---------------------------------------------------------------- validaciones (se repiten en el servidor aunque el navegador ya valide)
def entero(valor, nombre: str, minimo: int = 0, maximo: int = 100_000_000) -> int:
    if isinstance(valor, bool) or valor is None:
        raise ErrorNegocio(f"{nombre}: ingresa un número entero.")
    if isinstance(valor, float):
        if valor != int(valor):
            raise ErrorNegocio(f"{nombre}: debe ser un número entero.")
        valor = int(valor)
    if isinstance(valor, str):
        v = valor.strip().replace(".", "")
        if not re.fullmatch(r"-?\d+", v):
            raise ErrorNegocio(f"{nombre}: ingresa un número entero.")
        valor = int(v)
    if not isinstance(valor, int):
        raise ErrorNegocio(f"{nombre}: ingresa un número entero.")
    if valor < minimo or valor > maximo:
        raise ErrorNegocio(f"{nombre}: debe estar entre {minimo} y {maximo}.")
    return valor


def texto(valor, nombre: str, maximo: int, obligatorio: bool = False, minimo: int = 0) -> str:
    t = "" if valor is None else str(valor)
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", t).strip()
    if obligatorio and not t:
        raise ErrorNegocio(f"{nombre}: es obligatorio.")
    if t and len(t) < minimo:
        raise ErrorNegocio(f"{nombre}: debe tener al menos {minimo} caracteres.")
    if len(t) > maximo:
        raise ErrorNegocio(f"{nombre}: máximo {maximo} caracteres.")
    return t


def una_linea(valor, nombre: str, maximo: int, obligatorio: bool = False) -> str:
    t = texto(re.sub(r"\s+", " ", str(valor or "")), nombre, maximo, obligatorio)
    return t


def fecha_iso(valor, nombre: str = "Fecha"):
    """Acepta AAAA-MM-DD o vacío (None)."""
    v = str(valor or "").strip()
    if not v:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise ErrorNegocio(f"{nombre}: usa el formato AAAA-MM-DD.")
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        raise ErrorNegocio(f"{nombre}: fecha no válida.")
    return v


def rango_fechas(desde, hasta):
    """Valida un par de fechas de consulta histórica (AAAA-MM-DD, vacío = sin límite).
    No se aceptan fechas posteriores a hoy (hora de Chile) ni un «Desde» posterior al «Hasta»."""
    d, h = fecha_iso(desde, "Desde"), fecha_iso(hasta, "Hasta")
    hoy_ = hoy()
    if d and d > hoy_:
        raise ErrorNegocio(f"«Desde»: no se pueden consultar fechas futuras (hoy es {hoy_[8:]}/{hoy_[5:7]}/{hoy_[:4]}).")
    if h and h > hoy_:
        raise ErrorNegocio(f"«Hasta»: no se pueden consultar fechas futuras (hoy es {hoy_[8:]}/{hoy_[5:7]}/{hoy_[:4]}).")
    if d and h and d > h:
        raise ErrorNegocio("La fecha «Desde» no puede ser posterior a «Hasta».")
    return d, h


def lista_json(valor) -> list:
    try:
        r = json.loads(valor or "[]")
        return r if isinstance(r, list) else []
    except (TypeError, ValueError):
        return []


# ---------------------------------------------------------------- auditoría
def auditar(c, empresa_id, usuario, accion: str, entidad: str = "", entidad_id=None, detalle=None, ip: str = ""):
    """Registra una operación importante. 'usuario' es el dict de la sesión (o None si la hizo el sistema)."""
    c.execute(
        "INSERT INTO auditoria (empresa_id, usuario_id, usuario, accion, entidad, entidad_id, detalle, ip, creado) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (
            empresa_id,
            (usuario or {}).get("id"),
            (usuario or {}).get("usuario", "sistema"),
            accion,
            entidad,
            None if entidad_id is None else str(entidad_id),
            json.dumps(detalle, ensure_ascii=False, default=str)[:4000] if detalle is not None else "",
            (ip or "")[:60],
            ahora_iso(),
        ),
    )
