"""
Sugiere una categoría para los productos que no tienen una (o que solo tienen la del archivo de importación).

Por defecto NO cambia nada: muestra cuántos productos quedarían en cada categoría y algunos ejemplos.
Para aplicar los cambios hay que pedirlo y confirmar. Las reglas son palabras del nombre (se pueden editar abajo).

Uso (desde esta carpeta, con el entorno de la aplicación):
    python sugerir_categorias.py               # solo muestra la propuesta (empresa 1)
    python sugerir_categorias.py 1 --aplicar   # empresa 1: guarda las categorías (pide confirmación y queda auditado)
    python sugerir_categorias.py 1 --todas     # también reconsidera productos que ya tienen una categoría propia
"""
import sys

import base
from base import plegar

# Categorías que se consideran «sin categoría» (vacía o la que dejó la importación)
SIN_CATEGORIA = {"", "products_export_1", "otros", "sin categoria"}

# (categoría, palabras que, si aparecen en el nombre, la eligen). Gana la primera regla que coincida.
REGLAS = [
    ("Seguridad y emergencia", ["botiquin", "triangulo", "cono", "gata", "camilla", "extintor", "correa", "ratchet", "roba corriente", "traba rueda", "elasticos", "mosqueton", "emergencia"]),
    ("Transporte y remolque", ["portaequipaje", "portaequipajes", "bola de enganche", "soporte de bola", "enganche", "pulpo", "barra portaequipaje", "portabicicleta"]),
    ("Fundas y cubiertas", ["cubre auto", "cubre suv", "cubre maletero", "cobertor", "cortina solar", "visor", "parasol"]),
    ("Pintura y retoque", ["retocador", "lapiz retocador", "pintura", "retoque"]),
    ("Baterías y electricidad", ["conector obd2", "obd2", "bateria", "cargador de bateria", "borne", "terminal", "fusible", "ampolleta", "led"]),
    ("Motor y lubricantes", ["aceite", "lubricante", "refrigerante", "anticongelante", "aditivo", "filtro", "desengrasante motor", "limpia motor", "limpiador de motor", "verniz de motor", "aerossol motor", "lub", "lubrificante", "radiador"]),
    ("Pulido y corrección", ["pulidor", "pulidora", "pulir", "pulido", "polimento", "compuesto", "abrasivo", "lija", "boina", "rayones", "corte", "z cut", "minux", "pasta de pulir", "voxer", "refino", "lustre", "cut", "cutmax", "finish", "finishing", "polish"]),
    ("Ceras y protección", ["cera", "sellador", "ceramico", "ceramica", "coating", "proteccion", "protector uv", "wax", "seal", "sealant", "glaze", "hidrofob"]),
    ("Vidrios y espejos", ["vidrio", "vidros", "limpiavidrios", "limpavidros", "cristal", "antiempanante", "repelente de agua", "glass", "parabrisas"]),
    ("Llantas y neumáticos", ["neumatico", "neumaticos", "llanta", "rin", "aro", "tapa rueda", "tapa ruedas", "pneu", "rodas", "tire", "wheel", "abrillantador de goma", "negro de neumaticos"]),
    ("Interior y tapiz", ["tapiz", "cuero", "couro", "interior", "volante", "moldura", "silicona", "plastic", "plast", "refresher", "trim", "asiento", "asientos", "cubre piso", "cubre asiento", "funda asiento", "cubre asientos", "alfombra", "ambientador", "aromatizante", "aroma", "olor", "plastico", "tablero", "salpicadero", "upholstery", "leather"]),
    ("Lavado y shampoo", ["shampoo", "champu", "lavado", "set lavado", "espuma", "snow foam", "jabon", "detergente", "limpiador", "limpia", "descontaminante", "vorreiniger", "multistar", "rust remover", "remover", "desengrasante", "waterless", "wash", "cleaner", "quita insectos", "removedor", "arcilla", "clay"]),
    ("Microfibras, paños y esponjas", ["microfibra", "pano", "paño", "toalla", "esponja", "guante", "aplicador", "mitt", "towel", "sponge", "pad"]),
    ("Herramientas y accesorios", ["cepillo", "embudo", "cinta", "gatillo", "botella", "balde", "manguera", "hidrolavadora", "pistola", "boquilla", "pulverizador", "atomizador", "spray bottle", "brocha", "kit", "porta", "soporte", "cobertor", "parasol", "organizador", "linterna", "inflador", "compresor", "aspiradora"]),
    ("Moto", ["moto", "motocicleta", "casco"]),
]


def _coincide(palabra: str, texto: str, tokens: list) -> bool:
    """Palabra completa (o con su plural/derivado si es larga). Así «moto» no coincide con «motor» ni «Motorlife»."""
    if " " in palabra:
        return (" " + palabra + " ") in texto
    return any(t == palabra or (len(palabra) >= 5 and t.startswith(palabra) and len(t) - len(palabra) <= 2) for t in tokens)


def sugerir(nombre: str) -> str:
    """Categoría propuesta para un nombre de producto, o '' si ninguna regla coincide."""
    n = plegar(nombre or "")
    tokens = [t for t in "".join(ch if ch.isalnum() else " " for ch in n).split() if t]
    texto = " " + " ".join(tokens) + " "
    for categoria, palabras in REGLAS:
        if any(_coincide(plegar(p).strip(), texto, tokens) for p in palabras):
            return categoria
    return ""


def propuesta(empresa_id: int, todas: bool = False) -> list:
    with base.lectura() as c:
        filas = c.execute("SELECT id, nombre, categoria FROM erp_productos WHERE empresa_id=? AND estado='activo' ORDER BY id", (empresa_id,)).fetchall()
    cambios = []
    for f in filas:
        actual = (f["categoria"] or "").strip()
        if not todas and plegar(actual) not in SIN_CATEGORIA:
            continue
        nueva = sugerir(f["nombre"])
        if nueva and nueva != actual:
            cambios.append({"id": f["id"], "nombre": f["nombre"], "antes": actual, "despues": nueva})
    return cambios


def aplicar(empresa_id: int, cambios: list) -> int:
    with base.transaccion() as c:
        for x in cambios:
            c.execute("UPDATE erp_productos SET categoria=?, actualizado=? WHERE id=? AND empresa_id=?", (x["despues"], base.ahora_iso(), x["id"], empresa_id))
        base.auditar(c, empresa_id, {"id": None, "usuario": "sistema"}, "catalogo.categorias_sugeridas", "producto", "", {"productos": len(cambios)}, "")
    return len(cambios)


def main(argv):
    args = [a for a in argv[1:] if not a.startswith("--")]
    try:
        empresa = int(args[0]) if args else 1
    except ValueError:
        print(__doc__)
        return 2
    import migraciones
    migraciones.migrar()
    cambios = propuesta(empresa, "--todas" in argv)
    with base.lectura() as c:
        total = c.execute("SELECT COUNT(*) FROM erp_productos WHERE empresa_id=? AND estado='activo'", (empresa,)).fetchone()[0]
    por = {}
    for x in cambios:
        por.setdefault(x["despues"], []).append(x)
    print(f"Empresa {empresa}: {total} producto(s) activos; {len(cambios)} recibirían una categoría nueva.")
    for cat, lista in sorted(por.items(), key=lambda kv: -len(kv[1])):
        print(f"\n  {cat}: {len(lista)}")
        for x in lista[:3]:
            print(f"     - {x['nombre']}")
    if not cambios:
        return 0
    if "--aplicar" not in argv:
        print("\nNo se cambió nada. Para guardar la propuesta: python sugerir_categorias.py %d --aplicar" % empresa)
        return 0
    if input("\nEscribe SI para guardar estas categorías: ").strip().upper() != "SI":
        print("No se hizo ningún cambio.")
        return 1
    print(f"Listo: {aplicar(empresa, cambios)} producto(s) actualizados.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
