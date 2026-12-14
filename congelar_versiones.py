"""Congela las versiones EXACTAS instaladas, pero solo si las pruebas pasan con ellas.

Uso (con el entorno virtual activado):   python congelar_versiones.py
  1. Corre todas las pruebas.
  2. Si pasan, escribe requirements.lock con la versión exacta de cada paquete de requirements.txt y de sus dependencias.
  3. Si fallan, no escribe nada.
Instalar después con:  pip install -r requirements.lock
"""
import re
import subprocess
import sys
from importlib import metadata

DIR = __import__("os").path.dirname(__import__("os").path.abspath(__file__))


def _nombre(linea: str):
    m = re.match(r"\s*([A-Za-z0-9_.\-]+)", linea)
    return m.group(1) if m and not linea.lstrip().startswith("#") else None


def _normal(n: str) -> str:
    return re.sub(r"[-_.]+", "-", n).lower()


def _dependencias(nombre: str, vistos: set):
    n = _normal(nombre)
    if n in vistos:
        return
    try:
        dist = metadata.distribution(nombre)
    except metadata.PackageNotFoundError:
        return
    vistos.add(n)
    for req in dist.requires or []:
        if "extra ==" in req:
            continue
        dep = _nombre(req.split(";")[0])
        if dep:
            _dependencias(dep, vistos)


def main() -> int:
    print("Corriendo las pruebas con las versiones instaladas…")
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"], cwd=DIR)
    if r.returncode != 0:
        print("\nLas pruebas fallaron: NO se escribió requirements.lock.")
        return 1
    vistos = set()
    with open(f"{DIR}/requirements.txt", encoding="utf-8") as f:
        for linea in f:
            n = _nombre(linea)
            if n:
                _dependencias(n, vistos)
    lineas = []
    for n in sorted(vistos):
        try:
            lineas.append(f"{metadata.distribution(n).metadata['Name']}=={metadata.version(n)}")
        except metadata.PackageNotFoundError:
            print(f"Aviso: {n} no está instalado; no se incluye.")
    with open(f"{DIR}/requirements.lock", "w", encoding="utf-8") as f:
        f.write("# Generado por congelar_versiones.py: estas versiones exactas pasaron todas las pruebas.\n")
        f.write(f"# Python {sys.version.split()[0]}\n" + "\n".join(lineas) + "\n")
    print(f"\nrequirements.lock escrito con {len(lineas)} paquetes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
