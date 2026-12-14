"""
Optimiza las imágenes del proyecto SIN tocar los originales.

Cómo funciona:
  - Busca imágenes (png, jpg, jpeg, webp) en una carpeta (por defecto: todo el proyecto, sin venv, .git, respaldos ni cotizaciones).
  - Por cada una crea una copia más liviana dentro de la carpeta  imagenes_optimizadas/  (misma estructura de carpetas).
  - El original queda exactamente igual. Si la copia no es más liviana, no se guarda.
  - Las imágenes muy grandes se reducen a un máximo de 1600 px de ancho/alto (ajustable).

Uso (con el entorno activado):
    python optimizar_imagenes.py                  # revisa todo el proyecto
    python optimizar_imagenes.py carpeta_x        # solo esa carpeta
    python optimizar_imagenes.py --max 1200       # lado máximo en píxeles
    python optimizar_imagenes.py --calidad 80     # calidad JPEG/WebP (1-95)
    python optimizar_imagenes.py --solo-ver       # muestra qué haría, sin crear nada

Usa Pillow, que ya viene instalado junto con reportlab (no agrega dependencias nuevas).
"""
import argparse
import os
import sys

EXTENSIONES = (".png", ".jpg", ".jpeg", ".webp")
SALIDA = "imagenes_optimizadas"
IGNORAR = {"venv", ".venv", ".git", "__pycache__", "respaldos", "cotizaciones", "logs", "data", SALIDA, "node_modules"}


def _importar_pillow():
    try:
        from PIL import Image
        return Image
    except ImportError:
        print("No está instalado Pillow (viene con reportlab). Ejecuta: pip install -r requirements.txt")
        sys.exit(1)


def buscar(carpeta):
    """Devuelve las rutas de imágenes bajo `carpeta`, ignorando carpetas que no corresponden."""
    for raiz, dirs, archivos in os.walk(carpeta):
        dirs[:] = [d for d in dirs if d not in IGNORAR]
        for a in sorted(archivos):
            if a.lower().endswith(EXTENSIONES):
                yield os.path.join(raiz, a)


def optimizar_archivo(origen, destino, maximo=1600, calidad=82, Image=None):
    """Crea la copia optimizada en `destino`. Devuelve (bytes_antes, bytes_despues) o None si no mejora."""
    Image = Image or _importar_pillow()
    antes = os.path.getsize(origen)
    ext = os.path.splitext(origen)[1].lower()
    with Image.open(origen) as im:
        im.load()
        if max(im.size) > maximo:
            im.thumbnail((maximo, maximo), Image.LANCZOS)
        os.makedirs(os.path.dirname(destino) or ".", exist_ok=True)
        tmp = destino + ".tmp"
        try:
            if ext == ".png":
                im.save(tmp, format="PNG", optimize=True)
            elif ext == ".webp":
                im.save(tmp, format="WEBP", quality=calidad, method=6)
            else:
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                im.save(tmp, format="JPEG", quality=calidad, optimize=True, progressive=True)
            despues = os.path.getsize(tmp)
            if despues >= antes:                       # no mejora: no se guarda nada
                os.remove(tmp)
                return None
            os.replace(tmp, destino)
            return antes, despues
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


def procesar(carpeta, maximo=1600, calidad=82, solo_ver=False, salida=None):
    """Optimiza todas las imágenes de `carpeta`. Devuelve un resumen."""
    Image = _importar_pillow()
    carpeta = os.path.abspath(carpeta)
    salida = os.path.abspath(salida or os.path.join(carpeta, SALIDA))
    res = {"revisadas": 0, "optimizadas": 0, "sin_mejora": 0, "ahorro_bytes": 0, "detalle": []}
    for ruta in buscar(carpeta):
        res["revisadas"] += 1
        destino = os.path.join(salida, os.path.relpath(ruta, carpeta))
        if solo_ver:
            res["detalle"].append((ruta, None))
            continue
        try:
            r = optimizar_archivo(ruta, destino, maximo, calidad, Image)
        except Exception as e:                         # archivo dañado u otro problema: se informa y se sigue
            res["detalle"].append((ruta, "error: " + type(e).__name__))
            continue
        if r is None:
            res["sin_mejora"] += 1
            res["detalle"].append((ruta, "sin mejora"))
        else:
            res["optimizadas"] += 1
            res["ahorro_bytes"] += r[0] - r[1]
            res["detalle"].append((ruta, r))
    return res


def main(argv=None):
    p = argparse.ArgumentParser(description="Crea copias optimizadas de las imágenes (no toca los originales).")
    p.add_argument("carpeta", nargs="?", default=os.path.dirname(os.path.abspath(__file__)))
    p.add_argument("--max", type=int, default=1600, help="lado máximo en píxeles (por defecto 1600)")
    p.add_argument("--calidad", type=int, default=82, help="calidad JPEG/WebP, 1-95 (por defecto 82)")
    p.add_argument("--solo-ver", action="store_true", help="solo lista las imágenes encontradas")
    a = p.parse_args(argv)
    if not os.path.isdir(a.carpeta):
        print("No existe la carpeta:", a.carpeta)
        return 1
    r = procesar(a.carpeta, a.max, max(1, min(95, a.calidad)), a.solo_ver)
    if r["revisadas"] == 0:
        print("No se encontraron imágenes para optimizar en", a.carpeta)
        return 0
    for ruta, d in r["detalle"]:
        if isinstance(d, tuple):
            print(f"  {os.path.relpath(ruta, a.carpeta)}: {d[0]//1024} KB -> {d[1]//1024} KB")
        elif d:
            print(f"  {os.path.relpath(ruta, a.carpeta)}: {d}")
        else:
            print(f"  {os.path.relpath(ruta, a.carpeta)}")
    print(f"Revisadas: {r['revisadas']} · optimizadas: {r['optimizadas']} · sin mejora: {r['sin_mejora']} · "
          f"ahorro: {r['ahorro_bytes']//1024} KB")
    if r["optimizadas"]:
        print(f"Las copias están en {SALIDA}/. Los originales no se modificaron.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
