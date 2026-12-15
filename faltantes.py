"""Búsquedas del chatbot que no encontraron ningún producto.

Guarda solo la frase normalizada (sin tildes, sin correos ni teléfonos) y cuántas veces se repitió: no hay datos personales.
Sirve para decidir qué sinónimos agregar y qué productos conviene comprar. Se borra sola (ver privacidad.py, 180 días).
"""
import re
import unicodedata

import base
from base import lectura, transaccion

_RE_CORREO = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_RE_NUMERO = re.compile(r"\+?\d[\d\s().-]{6,}\d")


def normalizar(texto: str) -> str:
    """Frase lista para agrupar: minúsculas, sin tildes ni signos, sin correos ni números largos. Vacía si no sirve."""
    t = _RE_CORREO.sub(" ", str(texto or ""))
    t = _RE_NUMERO.sub(" ", t)
    t = "".join(ch for ch in unicodedata.normalize("NFKD", t.lower()) if not unicodedata.combining(ch))
    t = " ".join(re.sub(r"[^a-z0-9ñ ]+", " ", t).split())
    return t[:80] if len(t) >= 3 else ""


def anotar(empresa_id: int, texto: str) -> bool:
    """Suma una búsqueda sin resultado. Nunca lanza error: no debe afectar la respuesta al cliente."""
    frase = normalizar(texto)
    if not frase:
        return False
    try:
        ahora = base.ahora_iso()
        with transaccion() as c:
            n = c.execute("UPDATE busquedas_sin_resultado SET veces=veces+1, ultima=? WHERE empresa_id=? AND frase=?",
                          (ahora, empresa_id, frase)).rowcount
            if not n:
                c.execute("INSERT INTO busquedas_sin_resultado (empresa_id, frase, veces, primera, ultima) VALUES (?,?,1,?,?)",
                          (empresa_id, frase, ahora, ahora))
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[faltantes] no se pudo anotar: {type(e).__name__}")
        return False


def ranking(empresa_id: int, limite: int = 30) -> dict:
    with lectura() as c:
        filas = c.execute("SELECT frase, veces, primera, ultima FROM busquedas_sin_resultado WHERE empresa_id=? "
                          "ORDER BY veces DESC, ultima DESC LIMIT ?", (empresa_id, max(1, min(int(limite), 100)))).fetchall()
        total = c.execute("SELECT COALESCE(SUM(veces),0) FROM busquedas_sin_resultado WHERE empresa_id=?", (empresa_id,)).fetchone()[0]
    return {"total": int(total), "items": [{"frase": f["frase"], "veces": f["veces"], "primera": f["primera"], "ultima": f["ultima"]} for f in filas]}


def descartar(empresa_id: int, frase: str) -> int:
    """Quita una frase del ranking (por ejemplo, cuando ya se agregó el producto o el sinónimo)."""
    with transaccion() as c:
        return c.execute("DELETE FROM busquedas_sin_resultado WHERE empresa_id=? AND frase=?", (empresa_id, normalizar(frase))).rowcount or 0
