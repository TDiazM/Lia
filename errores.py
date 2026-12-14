"""Registro de errores inesperados del sistema, con aviso por correo, SIN datos personales ni claves.

Qué se guarda de cada error (tabla `errores_log`):
  - el tipo de error (por ejemplo «KeyError»), la ruta de la página SIN datos (`/api/panel/ventas/{n}`, sin ?consulta ni cuerpo),
    el método, el lugar del código donde ocurrió (archivo:línea y función) y la hora.
Qué NO se guarda jamás: el mensaje del error (puede traer nombres, correos o números), el cuerpo ni los encabezados de la petición,
cookies, claves, la dirección IP, el usuario ni los valores de las variables.

Aviso por correo: si `LIA_ALERTA_CORREO` tiene una o más direcciones (separadas por coma) y el correo de salida está configurado,
se envía un resumen cuando aparece un error nuevo; el mismo error no se vuelve a avisar en una hora, y nunca más de 10 correos por hora.
El administrador general ve la lista en Canales y servicios → «Errores del sistema». Se conservan 30 días.
"""
import hashlib
import os
import re
import threading
import time
import traceback

import base
import db

RETENCION_DIAS = 30
MAX_CORREOS_HORA = 10
ESPERA_MISMO_ERROR = 3600
_avisos = []                 # instantes de los últimos correos enviados
_vistos = {}                 # huella -> instante del último aviso
_lock = threading.Lock()
SINCRONO = False             # las pruebas lo activan para no depender de hilos

_RE_NUMEROS = re.compile(r"/\d+")
_RE_TOKEN = re.compile(r"/[0-9A-Za-z_-]{16,}")


def ruta_segura(ruta: str) -> str:
    """Quita la consulta y reemplaza números e identificadores largos: no queda nada de la persona."""
    ruta = str(ruta or "").split("?", 1)[0][:120]
    return _RE_TOKEN.sub("/{id}", _RE_NUMEROS.sub("/{n}", ruta))


def _lugar(exc: BaseException):
    """Último punto del código propio donde ocurrió el error: (archivo:línea, función). Sin valores de variables."""
    marcos = traceback.extract_tb(exc.__traceback__) if exc.__traceback__ else []
    propios = [m for m in marcos if os.path.dirname(os.path.abspath(m.filename)).startswith(base.BASE_DIR)] or marcos
    if not propios:
        return "desconocido", ""
    m = propios[-1]
    return f"{os.path.basename(m.filename)}:{m.lineno}", m.name


def _huella(tipo: str, lugar: str, ruta: str) -> str:
    return hashlib.sha256(f"{tipo}|{lugar}|{ruta}".encode()).hexdigest()[:16]


def iniciar():
    """Crea la tabla si no existe (también la crea la migración; esto cubre bases ya migradas)."""
    with base.transaccion() as c:
        c.execute("CREATE TABLE IF NOT EXISTS errores_log (id INTEGER PRIMARY KEY AUTOINCREMENT, huella TEXT NOT NULL, tipo TEXT NOT NULL, "
                  "ruta TEXT NOT NULL DEFAULT '', metodo TEXT NOT NULL DEFAULT '', lugar TEXT NOT NULL DEFAULT '', funcion TEXT NOT NULL DEFAULT '', creado TEXT NOT NULL)")


def registrar(exc: BaseException, ruta: str = "", metodo: str = "") -> dict:
    """Guarda el error (sin datos personales) y, si corresponde, avisa por correo. Nunca lanza errores."""
    try:
        tipo = type(exc).__name__[:80]
        lugar, funcion = _lugar(exc)
        ruta = ruta_segura(ruta)
        huella = _huella(tipo, lugar, ruta)
        registro = {"huella": huella, "tipo": tipo, "ruta": ruta, "metodo": str(metodo or "")[:10], "lugar": lugar, "funcion": funcion[:80], "creado": base.ahora_iso()}
        print(f"[error] {tipo} en {lugar} ({funcion}) ruta={ruta or '-'}")          # a los registros del servicio, igualmente sin datos
        try:
            with base.transaccion() as c:
                c.execute("INSERT INTO errores_log (huella, tipo, ruta, metodo, lugar, funcion, creado) VALUES (?,?,?,?,?,?,?)",
                          (huella, tipo, registro["ruta"], registro["metodo"], lugar, registro["funcion"], registro["creado"]))
                c.execute("DELETE FROM errores_log WHERE creado < ?", ((base.ahora() - __import__("datetime").timedelta(days=RETENCION_DIAS)).isoformat(timespec="seconds"),))
        except Exception as e:  # noqa: BLE001 - si la base falla, queda al menos la línea del registro del servicio
            print(f"[error] no se pudo guardar: {type(e).__name__}")
        _avisar(registro)
        return registro
    except Exception as e:  # noqa: BLE001
        print(f"[error] fallo al registrar: {type(e).__name__}")
        return {}


def destinos() -> list:
    return [d.strip() for d in os.environ.get("LIA_ALERTA_CORREO", "").split(",") if re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]{2,}", d.strip())]


def _avisar(r: dict):
    para = destinos()
    if not para:
        return
    import plataforma
    if not plataforma.correo_configurado():
        return
    ahora = time.time()
    with _lock:
        _avisos[:] = [t for t in _avisos if ahora - t < 3600]
        if len(_avisos) >= MAX_CORREOS_HORA or ahora - _vistos.get(r["huella"], 0) < ESPERA_MISMO_ERROR:
            return
        _avisos.append(ahora)
        _vistos[r["huella"]] = ahora
        if len(_vistos) > 500:
            _vistos.clear()
    veces = contar(r["huella"], 3600)
    texto = (f"Lia registró un error inesperado.\n\nTipo: {r['tipo']}\nDónde: {r['lugar']} ({r['funcion']})\nPágina: {r['metodo']} {r['ruta'] or '-'}\n"
             f"Hora: {r['creado']}\nVeces en la última hora: {veces}\n\n"
             "Este aviso no incluye datos de clientes ni claves. Detalle en el panel: Canales y servicios → Errores del sistema.\n"
             "Si el servicio no responde: sudo systemctl status lia   y   sudo journalctl -u lia -n 50")
    def enviar():
        try:
            plataforma.enviar_correo(para, f"[Lia] Error: {r['tipo']} en {r['lugar']}", texto)
        except Exception as e:  # noqa: BLE001
            print(f"[error] aviso no enviado: {type(e).__name__}")
    if SINCRONO:
        enviar()
    else:
        threading.Thread(target=enviar, daemon=True).start()


def contar(huella: str, segundos: int) -> int:
    desde = (base.ahora() - __import__("datetime").timedelta(seconds=segundos)).isoformat(timespec="seconds")
    with base.lectura() as c:
        return c.execute("SELECT COUNT(*) FROM errores_log WHERE huella=? AND creado >= ?", (huella, desde)).fetchone()[0]


def resumen(dias: int = 7, limite: int = 50) -> dict:
    """Errores agrupados por tipo y lugar, del más frecuente al menos, más el total del período."""
    dias = max(1, min(int(dias), RETENCION_DIAS))
    desde = (base.ahora() - __import__("datetime").timedelta(days=dias)).isoformat(timespec="seconds")
    with base.lectura() as c:
        filas = c.execute(
            "SELECT huella, tipo, ruta, metodo, lugar, funcion, COUNT(*) veces, MAX(creado) ultima, MIN(creado) primera FROM errores_log "
            "WHERE creado >= ? GROUP BY huella, tipo, ruta, metodo, lugar, funcion ORDER BY veces DESC, ultima DESC LIMIT ?", (desde, max(1, min(int(limite), 200)))).fetchall()
        total = c.execute("SELECT COUNT(*) FROM errores_log WHERE creado >= ?", (desde,)).fetchone()[0]
    return {"dias": dias, "total": total, "items": [dict(f) for f in filas],
            "alerta_configurada": bool(destinos())}
