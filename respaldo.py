"""
Copia de seguridad de la base de datos, para hacerla ANTES de actualizar el sistema.

Uso:   python respaldo.py
  - SQLite: copia consistente de data/plataforma.db a respaldos/plataforma_AAAA-MM-DD_HHMMSS.db
  - PostgreSQL (si existe DATABASE_URL): pg_dump a respaldos/lia_AAAA-MM-DD_HHMMSS.sql (requiere pg_dump instalado)
La contraseña de la base nunca se muestra ni se guarda en el respaldo.
"""
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime

AQUI = os.path.dirname(os.path.abspath(__file__))
DESTINO = os.path.join(AQUI, "respaldos")


def _sello() -> str:
    return datetime.now().strftime("%Y-%m-%d_%H%M%S")


def respaldar_sqlite(origen: str = None, destino_dir: str = DESTINO) -> str:
    origen = origen or os.path.join(AQUI, "data", "plataforma.db")
    if not os.path.exists(origen):
        raise FileNotFoundError(f"No existe {origen}")
    os.makedirs(destino_dir, exist_ok=True)
    destino = os.path.join(destino_dir, f"plataforma_{_sello()}.db")
    src = sqlite3.connect(origen)
    dst = sqlite3.connect(destino)
    try:
        src.backup(dst)             # copia consistente aunque el sistema esté en uso
    finally:
        dst.close()
        src.close()
    return destino


def respaldar_postgres(url: str, destino_dir: str = DESTINO) -> str:
    if not shutil.which("pg_dump"):
        raise RuntimeError("pg_dump no está instalado en este equipo.")
    os.makedirs(destino_dir, exist_ok=True)
    destino = os.path.join(destino_dir, f"lia_{_sello()}.sql")
    with open(destino, "wb") as f:
        r = subprocess.run(["pg_dump", "--no-owner", url], stdout=f, stderr=subprocess.PIPE)
    if r.returncode != 0:
        os.remove(destino)
        raise RuntimeError("pg_dump falló: " + r.stderr.decode("utf-8", "replace")[:300].replace(url, "***"))
    return destino


if __name__ == "__main__":
    url = os.environ.get("DATABASE_URL", "").strip()
    try:
        ruta = respaldar_postgres(url) if url else respaldar_sqlite()
    except Exception as e:  # noqa: BLE001
        print("No se pudo respaldar:", e)
        sys.exit(1)
    print("Respaldo creado:", ruta)
