"""Sesiones del chat guardadas en la base de datos.

Antes vivían solo en la memoria del servidor: si el servicio se reiniciaba (una actualización, un corte), cada cliente
perdía su carrito y el hilo de la conversación. Ahora cada sesión se guarda en la tabla `sesiones_chat` y vence sola
(por defecto a las 2 horas sin actividad; se cambia con `sesion_chat_horas` en config.json o LIA_SESION_HORAS).

Qué se guarda: el carrito, las opciones mostradas, el historial corto y las banderas de la conversación
(esperando nombre, ofrecer una persona, etc.). Lo que empieza con «_» es temporal (las tarjetas de un solo mensaje) y no se guarda.
No guarda contraseñas ni datos de pago: solo lo que el cliente ya escribió en el chat, igual que antes pero con fecha de vencimiento.
"""
import json
import os
import threading
import time

import base

MAX_SESIONES = 5000          # tope de sesiones guardadas a la vez; al llegar al tope se eliminan las más antiguas
_LIMPIEZA_CADA = 60          # segundos entre limpiezas de sesiones vencidas
_ultima_limpieza = [0.0]
_lock = threading.Lock()


def horas_de_vida(config=None) -> float:
    """Cuánto dura una sesión sin actividad. LIA_SESION_HORAS manda sobre config.json; entre 5 minutos y 30 días."""
    crudo = os.environ.get("LIA_SESION_HORAS") or (config or {}).get("sesion_chat_horas") or 2
    try:
        h = float(crudo)
    except (TypeError, ValueError):
        h = 2.0
    return min(max(h, 5 / 60), 24 * 30)


def vida_segundos(config=None) -> float:
    return horas_de_vida(config) * 3600


def _limpias(datos: dict) -> dict:
    return {k: v for k, v in datos.items() if not str(k).startswith("_") and k != "visto"}


def cargar(clave: str, vida: float, ahora: float = None):
    """La sesión guardada, o None si no existe o ya venció."""
    ahora = ahora or time.time()
    with base.lectura() as c:
        fila = c.execute("SELECT datos, visto FROM sesiones_chat WHERE clave=?", (clave,)).fetchone()
    if not fila or ahora - fila[1] > vida:
        return None
    try:
        datos = json.loads(fila[0])
    except ValueError:
        return None
    if not isinstance(datos, dict):
        return None
    datos.setdefault("carrito", [])
    datos.setdefault("ultimas_opciones", {})
    # JSON convierte las llaves numéricas en texto: las opciones se numeran con enteros
    datos["ultimas_opciones"] = {(int(k) if str(k).isdigit() else k): v for k, v in datos["ultimas_opciones"].items()}
    datos["visto"] = fila[1]
    return datos


def guardar(clave: str, sesion: dict, ahora: float = None):
    ahora = ahora or time.time()
    texto = json.dumps(_limpias(sesion), ensure_ascii=False, default=str)
    with base.transaccion() as c:
        c.execute("INSERT INTO sesiones_chat (clave, datos, visto) VALUES (?,?,?) "
                  "ON CONFLICT (clave) DO UPDATE SET datos=excluded.datos, visto=excluded.visto", (clave, texto, ahora))
    sesion["visto"] = ahora
    sesion["_guardada"] = ahora


def limpiar(vida: float, ahora: float = None, forzar: bool = False):
    """Borra las sesiones vencidas y, si hay demasiadas, las más antiguas."""
    ahora = ahora or time.time()
    with _lock:
        if not forzar and ahora - _ultima_limpieza[0] < _LIMPIEZA_CADA:
            return
        _ultima_limpieza[0] = ahora
    with base.transaccion() as c:
        c.execute("DELETE FROM sesiones_chat WHERE visto < ?", (ahora - vida,))
        n = c.execute("SELECT COUNT(*) FROM sesiones_chat").fetchone()[0]
        if n > MAX_SESIONES:
            c.execute("DELETE FROM sesiones_chat WHERE clave IN "
                      "(SELECT clave FROM sesiones_chat ORDER BY visto ASC LIMIT ?)", (n - MAX_SESIONES,))


def borrar(clave: str):
    with base.transaccion() as c:
        c.execute("DELETE FROM sesiones_chat WHERE clave=?", (clave,))


def borrar_todas():
    with base.transaccion() as c:
        c.execute("DELETE FROM sesiones_chat")
    _ultima_limpieza[0] = 0.0
