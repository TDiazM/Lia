"""
Copia los datos de la base anterior (data/plataforma.db) a PostgreSQL, sin perder nada.

Uso (una sola vez, con el sistema detenido):
    export DATABASE_URL=postgresql://lia:CLAVE@localhost:5432/lia
    python migrar_a_postgres.py                      # copia data/plataforma.db
    python migrar_a_postgres.py ruta/otra.db         # copia otro archivo
    python migrar_a_postgres.py --reemplazar         # si PostgreSQL ya tenía datos, los reemplaza

Qué hace: crea las tablas en PostgreSQL, copia cada tabla (usuarios con sus contraseñas, empresas, catálogo, ventas,
caja, conversaciones, auditoría...), ajusta los contadores para que los números siguientes continúen donde quedaron
y al final compara cantidad de registros tabla por tabla. El archivo original NO se modifica ni se borra.
"""
import os
import sqlite3
import sys

import base
import db
import plataforma


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    reemplazar = "--reemplazar" in sys.argv
    origen_ruta = args[0] if args else os.path.join(base.BASE_DIR, "data", "plataforma.db")
    if not db.es_postgres():
        sys.exit("Falta DATABASE_URL (por ejemplo postgresql://lia:CLAVE@localhost:5432/lia).")
    if not os.path.exists(origen_ruta):
        sys.exit(f"No existe {origen_ruta}.")

    base.PITS_DB_PATH = os.path.join(base.BASE_DIR, "data", "no_existe.db")   # el catálogo viene del origen, no se vuelve a importar
    plataforma.iniciar()                                                       # crea las tablas vacías en PostgreSQL

    src = sqlite3.connect(f"file:{origen_ruta}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    tablas = [r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]

    # orden: primero las tablas de las que dependen otras
    deps = {t: {r[2] for r in src.execute(f'PRAGMA foreign_key_list("{t}")')} - {t} for t in tablas}
    orden, pendientes = [], dict(deps)
    while pendientes:
        listas = [t for t, d in pendientes.items() if not (d & set(pendientes))]
        if not listas:
            listas = list(pendientes)
        for t in sorted(listas):
            orden.append(t)
            pendientes.pop(t)
    orden = [t for t in orden if t != "schema_version"]
    for primero in ("usuarios", "empresas"):         # las empresas se copian antes que los usuarios que dependen de ellas
        if primero in orden:
            orden.remove(primero)
            orden.insert(0, primero)

    dst = db.conectar(base.DB_PATH)
    try:
        en_destino = {t: dst.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in orden if db.existe_tabla(dst, t)}
        # empresa inicial y módulos que crea el arranque: se reemplazan por los reales
        hay_datos = any(n for t, n in en_destino.items() if t not in ("empresas", "empresa_modulos", "usuarios"))
        if hay_datos and not reemplazar:
            sys.exit("PostgreSQL ya tiene datos. Si quieres reemplazarlos por los del archivo, agrega --reemplazar.")
        dst.execute("TRUNCATE " + ", ".join(f'"{t}"' for t in orden if t in en_destino) + " RESTART IDENTITY CASCADE")

        for t in orden:
            if t not in en_destino:
                print(f"  (se omite {t}: no existe en PostgreSQL)")
                continue
            cols_dst = db.columnas_de(dst, t)
            cols = [c for c in (r[1] for r in src.execute(f'PRAGMA table_info("{t}")')) if c in cols_dst]
            filas = src.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in cols)} FROM "{t}"').fetchall()
            sql = f'INSERT INTO "{t}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) VALUES ({", ".join("?" for _ in cols)})'
            for f in filas:
                dst.execute(sql, tuple(bytes(v) if isinstance(v, memoryview) else v for v in f))
            print(f"  {t}: {len(filas)} registros")

        # los contadores continúan desde el último número usado
        for t in orden:
            if t not in en_destino:
                continue
            pk = dst._clave_primaria(t)
            seq = dst.execute("SELECT pg_get_serial_sequence(?, ?)", (t, pk)).fetchone()[0] if pk else None
            if seq:
                ultimo = dst.execute(f'SELECT COALESCE(MAX("{pk}"), 0) FROM "{t}"').fetchone()[0]
                if t == "pedidos":
                    ultimo = max(ultimo, plataforma.NUMERO_PEDIDO_INICIAL - 1)
                if ultimo > 0:
                    dst.execute("SELECT setval(?, ?, true)", (seq, ultimo))
        dst.commit()

        # verificación: misma cantidad de registros en cada tabla
        problemas = []
        for t in orden:
            if t in en_destino:
                a = src.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                b = dst.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                if a != b:
                    problemas.append(f"{t}: origen {a}, PostgreSQL {b}")
        if problemas:
            sys.exit("Las cantidades no coinciden:\n  " + "\n  ".join(problemas))
        print("Listo: todos los datos están en PostgreSQL y las cantidades coinciden.")
    except BaseException:
        dst.rollback()
        raise
    finally:
        dst.close()
        src.close()


if __name__ == "__main__":
    main()
