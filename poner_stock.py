"""
Deja todos los productos de una empresa con la misma cantidad de unidades (por defecto 10 unidades, empresa 1).
Cada cambio queda en el historial de movimientos como un «ajuste», con el motivo y el responsable; no se borra nada.

Uso (desde esta carpeta, con el entorno de la aplicación):
    python poner_stock.py              # empresa 1, 10 unidades (pide confirmación)
    python poner_stock.py 10 1         # cantidad y número de empresa
"""
import sys

import base
import db
import erp
import migraciones


def poner_stock_general(empresa_id: int, cantidad: int, motivo: str = None) -> dict:
    usuario = {"id": None, "usuario": "sistema", "rol": "admin", "empresa_id": empresa_id}
    motivo = motivo or f"Ajuste general: inventario en {cantidad} unidades"
    with base.lectura() as c:
        ids = [f["id"] for f in c.execute("SELECT id FROM erp_productos WHERE empresa_id=? ORDER BY id", (empresa_id,)).fetchall()]
    cambiados = iguales = 0
    for pid in ids:
        try:
            erp.ajustar_stock(empresa_id, usuario, pid, cantidad, motivo)
            cambiados += 1
        except base.ErrorNegocio as e:
            if "no hay nada que ajustar" in str(e):
                iguales += 1
            else:
                raise
    return {"productos": len(ids), "ajustados": cambiados, "ya_estaban": iguales}


def main(argv):
    try:
        cantidad = int(argv[1]) if len(argv) > 1 else 10
        empresa = int(argv[2]) if len(argv) > 2 else 1
    except ValueError:
        print(__doc__)
        return 2
    if cantidad < 0:
        print("La cantidad no puede ser negativa.")
        return 2
    migraciones.migrar()
    with base.lectura() as c:
        n = c.execute("SELECT COUNT(*) FROM erp_productos WHERE empresa_id=?", (empresa,)).fetchone()[0]
    print(f"Se dejarán {n} producto(s) de la empresa {empresa} con {cantidad} unidades cada uno.")
    if input("Escribe SI para continuar: ").strip().upper() != "SI":
        print("No se hizo ningún cambio.")
        return 1
    r = poner_stock_general(empresa, cantidad)
    print(f"Listo: {r['ajustados']} producto(s) ajustados, {r['ya_estaban']} ya tenían {cantidad}. Todo quedó en el historial de movimientos.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
