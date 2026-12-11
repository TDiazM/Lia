"""
Deja todos los productos de una empresa listos para hacer pruebas: ubicación «Bodega 1» y stock mínimo 4
(así el sistema avisa cuando un producto baje a 4 unidades o menos). No toca el stock ni borra nada.
Cada cambio queda en la auditoría con el motivo.

Uso (desde esta carpeta, con el entorno de la aplicación):
    python preparar_pruebas.py                      # empresa 1, ubicación «Bodega 1», mínimo 4 (pide confirmación)
    python preparar_pruebas.py 1 "Bodega 1" 4       # empresa, ubicación y mínimo
"""
import sys

import base
import erp
import migraciones


def preparar(empresa_id: int, ubicacion: str = "Bodega 1", minimo: int = 4) -> dict:
    usuario = {"id": None, "usuario": "sistema", "rol": "admin", "empresa_id": empresa_id}
    with base.lectura() as c:
        ids = [f["id"] for f in c.execute("SELECT id FROM erp_productos WHERE empresa_id=? ORDER BY id", (empresa_id,)).fetchall()]
    for pid in ids:
        erp.editar_producto(empresa_id, usuario, pid, {"ubicacion": ubicacion, "stock_minimo": minimo})
    return {"productos": len(ids), "ubicacion": ubicacion, "minimo": minimo}


def main(argv):
    try:
        empresa = int(argv[1]) if len(argv) > 1 else 1
        ubicacion = argv[2] if len(argv) > 2 else "Bodega 1"
        minimo = int(argv[3]) if len(argv) > 3 else 4
    except ValueError:
        print(__doc__)
        return 2
    if minimo < 0:
        print("El mínimo no puede ser negativo.")
        return 2
    migraciones.migrar()
    with base.lectura() as c:
        n = c.execute("SELECT COUNT(*) FROM erp_productos WHERE empresa_id=?", (empresa,)).fetchone()[0]
    print(f"Se dejarán {n} producto(s) de la empresa {empresa} con ubicación «{ubicacion}» y stock mínimo {minimo}.")
    if input("Escribe SI para continuar: ").strip().upper() != "SI":
        print("No se hizo ningún cambio.")
        return 1
    r = preparar(empresa, ubicacion, minimo)
    print(f"Listo: {r['productos']} producto(s) con ubicación «{ubicacion}» y mínimo {minimo}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
