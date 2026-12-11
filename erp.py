"""
ERP: catálogo, inventario, ventas y caja de cada empresa.

Principios:
  - Una sola fuente de datos. El stock vive únicamente en erp_productos.stock y SOLO cambia a través de _mover(),
    que además deja el movimiento en erp_movimientos (historial). El catálogo y el inventario son dos vistas de la misma tabla.
  - Todo lo que modifica datos corre dentro de una transacción (base.transaccion): o se guarda todo o nada.
  - El precio y el stock se leen siempre de la base de datos; nunca se confía en lo que envía el navegador.
  - Cada consulta filtra por empresa_id: los datos de una empresa no se mezclan con los de otra.
  - Cada operación importante queda en la tabla auditoria.
"""
import json
import re

import base
import db
from base import ErrorNegocio, ahora_iso, auditar, entero, fila_a_dict, filas_a_dicts, hoy, lectura, plegar, texto, transaccion
from migraciones import CONFIG_EMPRESA_POR_DEFECTO

METODOS_PAGO = ("efectivo", "debito", "credito", "transferencia", "otro")
TIPOS_MOVIMIENTO = ("entrada", "salida", "ajuste", "venta", "anulacion")
STOCK_MAX = 1_000_000
PRECIO_MAX = 100_000_000


# ---------------------------------------------------------------- configuración de la empresa
def config_empresa(c, empresa_id: int) -> dict:
    fila = c.execute("SELECT config_json FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    cfg = dict(CONFIG_EMPRESA_POR_DEFECTO)
    if fila:
        try:
            cfg.update(json.loads(fila["config_json"] or "{}"))
        except ValueError:
            pass
    return cfg


def _like(valor: str) -> str:
    return "%" + valor.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _pagina(filtros: dict, por_defecto: int = 25, maximo: int = 200):
    pagina = max(1, entero(filtros.get("pagina") or 1, "Página", 1, 100000))
    por = entero(filtros.get("por_pagina") or por_defecto, "Tamaño de página", 1, maximo)
    return pagina, por


# ================================================================ CATÁLOGO
def estado_stock(p: dict) -> str:
    if not p["stock_inicializado"]:
        return "sin_inicializar"
    if p["stock"] <= 0:
        return "agotado"
    if p["stock_minimo"] > 0 and p["stock"] <= p["stock_minimo"]:
        return "bajo"
    return "disponible"


def _producto_dict(fila) -> dict:
    d = fila_a_dict(fila)
    d.pop("busqueda", None)
    d["stock_inicializado"] = bool(d["stock_inicializado"])
    d["estado_stock"] = estado_stock(d)
    return d


def _validar_producto(datos: dict, parcial: bool = False) -> dict:
    """Valida los datos del formulario del producto (se vuelve a validar aquí aunque el navegador ya lo haya hecho)."""
    v = {}
    if not parcial or "codigo" in datos:
        codigo = texto(datos.get("codigo"), "Código", 40, obligatorio=True)
        if not re.fullmatch(r"[\w\-./]+", codigo):
            raise ErrorNegocio("Código: usa letras, números, guion, punto o barra, sin espacios.")
        v["codigo"] = codigo
    if not parcial or "nombre" in datos:
        v["nombre"] = base.una_linea(datos.get("nombre"), "Nombre", 200, obligatorio=True)
    if not parcial or "precio" in datos:
        v["precio"] = entero(datos.get("precio", 0), "Precio de venta", 0, PRECIO_MAX)
    for campo, etiqueta, maximo in (("descripcion", "Descripción", 2000), ("categoria", "Categoría", 80), ("marca", "Marca", 80),
                                    ("compatibilidad", "Compatibilidad vehicular", 300), ("ubicacion", "Ubicación", 80)):
        if not parcial or campo in datos:
            v[campo] = base.una_linea(datos.get(campo), etiqueta, maximo) if campo != "descripcion" else texto(datos.get(campo), etiqueta, maximo)
    if not parcial or "stock_minimo" in datos:
        v["stock_minimo"] = entero(datos.get("stock_minimo") or 0, "Stock mínimo", 0, STOCK_MAX)
    return v


def _busqueda(p: dict) -> str:
    return plegar(" ".join(str(p.get(k, "")) for k in ("codigo", "nombre", "descripcion", "marca", "categoria", "compatibilidad")))


def _obtener(c, empresa_id: int, producto_id: int):
    fila = c.execute("SELECT * FROM erp_productos WHERE id=? AND empresa_id=?", (producto_id, empresa_id)).fetchone()
    if not fila:
        raise ErrorNegocio("Producto no encontrado.", 404)
    return fila


def listar_productos(empresa_id: int, filtros: dict) -> dict:
    """Búsqueda y filtros combinables: texto, categoría, marca, rango de precios, stock, ubicación, compatibilidad, estado."""
    donde, params = ["empresa_id = ?"], [empresa_id]
    q = str(filtros.get("q") or "")[:100]
    for token in re.findall(r"\w+", plegar(q))[:6]:
        donde.append("busqueda LIKE ? ESCAPE '\\'")
        params.append(_like(token))
    categoria = str(filtros.get("categoria") or "").strip()
    if categoria == "__sin__":
        donde.append("categoria = ''")
    elif categoria:
        donde.append("categoria = ? COLLATE NOCASE")
        params.append(categoria[:80])
    marca = str(filtros.get("marca") or "").strip()
    if marca:
        donde.append("marca = ? COLLATE NOCASE")
        params.append(marca[:80])
    for campo, columna in (("ubicacion", "ubicacion"), ("compatibilidad", "compatibilidad")):
        valor = str(filtros.get(campo) or "").strip()[:80]
        if valor:
            donde.append(f"{columna} LIKE ? ESCAPE '\\'")
            params.append(_like(valor))
    if str(filtros.get("precio_min") or "").strip():
        donde.append("precio >= ?")
        params.append(entero(filtros["precio_min"], "Precio mínimo", 0, PRECIO_MAX))
    if str(filtros.get("precio_max") or "").strip():
        donde.append("precio <= ?")
        params.append(entero(filtros["precio_max"], "Precio máximo", 0, PRECIO_MAX))
    stock = str(filtros.get("stock") or "").strip()
    if stock == "con":
        donde.append("stock_inicializado = 1 AND stock > 0")
    elif stock == "sin":
        donde.append("stock_inicializado = 1 AND stock = 0")
    elif stock == "bajo":
        donde.append("stock_inicializado = 1 AND stock > 0 AND stock_minimo > 0 AND stock <= stock_minimo")
    elif stock == "sin_inicializar":
        donde.append("stock_inicializado = 0")
    elif stock:
        raise ErrorNegocio("Filtro de stock no válido.")
    estado = str(filtros.get("estado") or "activo").strip()
    if estado in ("activo", "inactivo"):
        donde.append("estado = ?")
        params.append(estado)
    elif estado != "todos":
        raise ErrorNegocio("Filtro de estado no válido.")

    pagina, por = _pagina(filtros)
    sql_donde = " WHERE " + " AND ".join(donde)
    with lectura() as c:
        total = c.execute("SELECT COUNT(*) FROM erp_productos" + sql_donde, params).fetchone()[0]
        filas = c.execute(
            "SELECT * FROM erp_productos" + sql_donde + " ORDER BY nombre COLLATE NOCASE, id LIMIT ? OFFSET ?",
            params + [por, (pagina - 1) * por],
        ).fetchall()
    return {"total": total, "pagina": pagina, "por_pagina": por, "items": [_producto_dict(f) for f in filas]}


def opciones_filtros(empresa_id: int) -> dict:
    with lectura() as c:
        cats = [r[0] for r in c.execute("SELECT DISTINCT categoria FROM erp_productos WHERE empresa_id=? AND categoria!='' ORDER BY categoria COLLATE NOCASE", (empresa_id,))]
        marcas = [r[0] for r in c.execute("SELECT DISTINCT marca FROM erp_productos WHERE empresa_id=? AND marca!='' ORDER BY marca COLLATE NOCASE", (empresa_id,))]
        sin_cat = c.execute("SELECT COUNT(*) FROM erp_productos WHERE empresa_id=? AND categoria=''", (empresa_id,)).fetchone()[0]
    return {"categorias": cats, "marcas": marcas, "hay_sin_categoria": sin_cat > 0}


def obtener_producto(empresa_id: int, producto_id: int) -> dict:
    with lectura() as c:
        return _producto_dict(_obtener(c, empresa_id, producto_id))


def crear_producto(empresa_id: int, usuario: dict, datos: dict, ip: str = "") -> dict:
    v = _validar_producto(datos)
    stock_dado = datos.get("stock") not in (None, "")
    stock_inicial = entero(datos.get("stock"), "Stock inicial", 0, STOCK_MAX) if stock_dado else 0
    ahora = ahora_iso()
    with transaccion() as c:
        try:
            pid = c.execute(
                "INSERT INTO erp_productos (empresa_id, codigo, nombre, descripcion, categoria, marca, compatibilidad, precio, ubicacion, "
                "stock, stock_minimo, stock_inicializado, estado, busqueda, creado, actualizado) VALUES (?,?,?,?,?,?,?,?,?,0,?,?,'activo',?,?,?)",
                (empresa_id, v["codigo"], v["nombre"], v["descripcion"], v["categoria"], v["marca"], v["compatibilidad"], v["precio"],
                 v["ubicacion"], v["stock_minimo"], 1 if stock_dado else 0, _busqueda(v), ahora, ahora),
            ).lastrowid
        except db.errores.IntegrityError:
            raise ErrorNegocio(f"Ya existe un producto con el código {v['codigo']}.", 409)
        if stock_inicial > 0:
            _mover(c, empresa_id, usuario, pid, "entrada", stock_inicial, "Stock inicial", "")
        auditar(c, empresa_id, usuario, "producto.crear", "producto", pid, {"codigo": v["codigo"], "nombre": v["nombre"], "precio": v["precio"], "stock_inicial": stock_inicial}, ip)
        return _producto_dict(_obtener(c, empresa_id, pid))


def editar_producto(empresa_id: int, usuario: dict, producto_id: int, datos: dict, ip: str = "") -> dict:
    """Edita los datos del producto. El stock NO se edita aquí: se cambia con entradas, salidas o ajustes (queda registrado)."""
    nuevo = _validar_producto(datos, parcial=True)
    if not nuevo:
        raise ErrorNegocio("No hay cambios para guardar.")
    with transaccion() as c:
        actual = fila_a_dict(_obtener(c, empresa_id, producto_id))
        cambios = {k: {"antes": actual[k], "despues": v} for k, v in nuevo.items() if actual[k] != v}
        if not cambios:
            return _producto_dict(_obtener(c, empresa_id, producto_id))
        final = {**actual, **nuevo}
        sets = ", ".join(f"{k} = ?" for k in nuevo) + ", busqueda = ?, actualizado = ?"
        try:
            c.execute(f"UPDATE erp_productos SET {sets} WHERE id = ? AND empresa_id = ?",
                      [*nuevo.values(), _busqueda(final), ahora_iso(), producto_id, empresa_id])
        except db.errores.IntegrityError:
            raise ErrorNegocio(f"Ya existe un producto con el código {nuevo.get('codigo')}.", 409)
        auditar(c, empresa_id, usuario, "producto.editar", "producto", producto_id, cambios, ip)
        return _producto_dict(_obtener(c, empresa_id, producto_id))


def cambiar_estado_producto(empresa_id: int, usuario: dict, producto_id: int, activo: bool, ip: str = "") -> dict:
    """Desactivar no borra nada: el producto deja de aparecer para vender y en el chatbot, pero conserva su historial."""
    with transaccion() as c:
        _obtener(c, empresa_id, producto_id)
        c.execute("UPDATE erp_productos SET estado=?, actualizado=? WHERE id=? AND empresa_id=?",
                  ("activo" if activo else "inactivo", ahora_iso(), producto_id, empresa_id))
        auditar(c, empresa_id, usuario, "producto.activar" if activo else "producto.desactivar", "producto", producto_id, None, ip)
        return _producto_dict(_obtener(c, empresa_id, producto_id))


# ================================================================ INVENTARIO
def _mover(c, empresa_id: int, usuario, producto_id: int, tipo: str, delta: int, motivo: str, referencia: str = "") -> tuple:
    """ÚNICO punto donde cambia el stock. Debe llamarse dentro de una transacción. Devuelve (stock_antes, stock_despues)."""
    fila = c.execute("SELECT nombre, stock FROM erp_productos WHERE id=? AND empresa_id=?", (producto_id, empresa_id)).fetchone()
    if not fila:
        raise ErrorNegocio("Producto no encontrado.", 404)
    antes = fila["stock"]
    despues = antes + delta
    if despues < 0:
        raise ErrorNegocio(f"Stock insuficiente de «{fila['nombre']}»: hay {antes} y se intentó descontar {-delta}.", 409)
    if despues > STOCK_MAX:
        raise ErrorNegocio(f"El stock no puede superar {STOCK_MAX} unidades.")
    c.execute("UPDATE erp_productos SET stock=?, stock_inicializado=1, actualizado=? WHERE id=? AND empresa_id=?",
              (despues, ahora_iso(), producto_id, empresa_id))
    c.execute(
        "INSERT INTO erp_movimientos (empresa_id, producto_id, tipo, cantidad, stock_antes, stock_despues, motivo, referencia, usuario_id, usuario, creado) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (empresa_id, producto_id, tipo, delta, antes, despues, motivo, referencia,
         (usuario or {}).get("id"), (usuario or {}).get("usuario", "sistema"), ahora_iso()),
    )
    return antes, despues


def registrar_entrada(empresa_id: int, usuario: dict, producto_id: int, cantidad, motivo: str = "", ip: str = "") -> dict:
    n = entero(cantidad, "Cantidad", 1, STOCK_MAX)
    motivo = base.una_linea(motivo, "Motivo", 200) or "Entrada de mercadería"
    with transaccion() as c:
        antes, despues = _mover(c, empresa_id, usuario, producto_id, "entrada", n, motivo)
        auditar(c, empresa_id, usuario, "inventario.entrada", "producto", producto_id, {"cantidad": n, "antes": antes, "despues": despues, "motivo": motivo}, ip)
        return _producto_dict(_obtener(c, empresa_id, producto_id))


def registrar_salida(empresa_id: int, usuario: dict, producto_id: int, cantidad, motivo: str, ip: str = "") -> dict:
    n = entero(cantidad, "Cantidad", 1, STOCK_MAX)
    motivo = base.una_linea(motivo, "Motivo", 200, obligatorio=True)
    if len(motivo) < 3:
        raise ErrorNegocio("Motivo: indica por qué sale el producto (mínimo 3 caracteres).")
    with transaccion() as c:
        antes, despues = _mover(c, empresa_id, usuario, producto_id, "salida", -n, motivo)
        auditar(c, empresa_id, usuario, "inventario.salida", "producto", producto_id, {"cantidad": n, "antes": antes, "despues": despues, "motivo": motivo}, ip)
        return _producto_dict(_obtener(c, empresa_id, producto_id))


def ajustar_stock(empresa_id: int, usuario: dict, producto_id: int, stock_nuevo, motivo: str, ip: str = "") -> dict:
    """Ajuste manual: fija el stock real contado. Exige un motivo y deja el responsable registrado."""
    nuevo = entero(stock_nuevo, "Stock real", 0, STOCK_MAX)
    motivo = base.una_linea(motivo, "Motivo del ajuste", 200, obligatorio=True)
    if len(motivo) < 3:
        raise ErrorNegocio("Motivo del ajuste: mínimo 3 caracteres.")
    with transaccion() as c:
        fila = _obtener(c, empresa_id, producto_id)
        if fila["stock_inicializado"] and fila["stock"] == nuevo:
            raise ErrorNegocio(f"El stock ya es {nuevo}: no hay nada que ajustar.")
        antes, despues = _mover(c, empresa_id, usuario, producto_id, "ajuste", nuevo - fila["stock"], motivo)
        auditar(c, empresa_id, usuario, "inventario.ajuste", "producto", producto_id, {"antes": antes, "despues": despues, "motivo": motivo}, ip)
        return _producto_dict(_obtener(c, empresa_id, producto_id))


def definir_stock_minimo(empresa_id: int, usuario: dict, producto_id: int, minimo, ip: str = "") -> dict:
    n = entero(minimo, "Stock mínimo", 0, STOCK_MAX)
    with transaccion() as c:
        antes = _obtener(c, empresa_id, producto_id)["stock_minimo"]
        c.execute("UPDATE erp_productos SET stock_minimo=?, actualizado=? WHERE id=? AND empresa_id=?", (n, ahora_iso(), producto_id, empresa_id))
        auditar(c, empresa_id, usuario, "inventario.minimo", "producto", producto_id, {"antes": antes, "despues": n}, ip)
        return _producto_dict(_obtener(c, empresa_id, producto_id))


def listar_movimientos(empresa_id: int, filtros: dict) -> dict:
    donde, params = ["m.empresa_id = ?"], [empresa_id]
    if str(filtros.get("producto_id") or "").strip():
        donde.append("m.producto_id = ?")
        params.append(entero(filtros["producto_id"], "Producto", 1, 10 ** 12))
    tipo = str(filtros.get("tipo") or "").strip()
    if tipo:
        if tipo not in TIPOS_MOVIMIENTO:
            raise ErrorNegocio("Tipo de movimiento no válido.")
        donde.append("m.tipo = ?")
        params.append(tipo)
    desde, hasta = base.rango_fechas(filtros.get("desde"), filtros.get("hasta"))
    if desde:
        donde.append("substr(m.creado,1,10) >= ?")
        params.append(desde)
    if hasta:
        donde.append("substr(m.creado,1,10) <= ?")
        params.append(hasta)
    usuario = str(filtros.get("usuario") or "").strip()[:60]
    if usuario:
        donde.append("m.usuario LIKE ? ESCAPE '\\'")
        params.append(_like(usuario))
    pagina, por = _pagina(filtros, 50, 500)
    sql_donde = " WHERE " + " AND ".join(donde)
    with lectura() as c:
        total = c.execute("SELECT COUNT(*) FROM erp_movimientos m" + sql_donde, params).fetchone()[0]
        filas = c.execute(
            "SELECT m.*, p.codigo, p.nombre FROM erp_movimientos m JOIN erp_productos p ON p.id = m.producto_id" + sql_donde +
            " ORDER BY m.id DESC LIMIT ? OFFSET ?", params + [por, (pagina - 1) * por],
        ).fetchall()
    return {"total": total, "pagina": pagina, "por_pagina": por, "items": filas_a_dicts(filas)}


def alertas_stock(empresa_id: int) -> dict:
    with lectura() as c:
        def lista(cond):
            return filas_a_dicts(c.execute(
                "SELECT id, codigo, nombre, ubicacion, stock, stock_minimo FROM erp_productos WHERE empresa_id=? AND estado='activo' AND " + cond +
                " ORDER BY stock, nombre COLLATE NOCASE LIMIT 200", (empresa_id,)).fetchall())
        agotados = lista("stock_inicializado=1 AND stock=0")
        bajos = lista("stock_inicializado=1 AND stock>0 AND stock_minimo>0 AND stock<=stock_minimo")
        sin_ini = c.execute("SELECT COUNT(*) FROM erp_productos WHERE empresa_id=? AND estado='activo' AND stock_inicializado=0", (empresa_id,)).fetchone()[0]
    return {"agotados": agotados, "bajos": bajos, "sin_inicializar": sin_ini}


def resumen_inventario(empresa_id: int) -> dict:
    with lectura() as c:
        r = c.execute(
            "SELECT COUNT(*) total, "
            "SUM(CASE WHEN estado='activo' THEN 1 ELSE 0 END) activos, SUM(CASE WHEN estado='inactivo' THEN 1 ELSE 0 END) inactivos, "
            "SUM(CASE WHEN estado='activo' AND stock_inicializado=0 THEN 1 ELSE 0 END) sin_ini, "
            "SUM(CASE WHEN estado='activo' AND stock_inicializado=1 AND stock=0 THEN 1 ELSE 0 END) agotados, "
            "SUM(CASE WHEN estado='activo' AND stock_inicializado=1 AND stock>0 AND stock_minimo>0 AND stock<=stock_minimo THEN 1 ELSE 0 END) bajos, "
            "COALESCE(SUM(CASE WHEN estado='activo' AND stock_inicializado=1 THEN stock END),0) unidades, "
            "COALESCE(SUM(CASE WHEN estado='activo' AND stock_inicializado=1 THEN stock*precio END),0) valor "
            "FROM erp_productos WHERE empresa_id=?", (empresa_id,)).fetchone()
        movs_hoy = c.execute("SELECT COUNT(*) FROM erp_movimientos WHERE empresa_id=? AND substr(creado,1,10)=?", (empresa_id, hoy())).fetchone()[0]
    return {
        "productos_total": r["total"] or 0, "activos": r["activos"] or 0, "inactivos": r["inactivos"] or 0,
        "sin_inicializar": r["sin_ini"] or 0, "agotados": r["agotados"] or 0, "stock_bajo": r["bajos"] or 0,
        "unidades": r["unidades"], "valor_precio_venta": r["valor"], "movimientos_hoy": movs_hoy,
    }


def filas_inventario(empresa_id: int) -> list:
    """Filas para exportar el inventario completo (CSV, Excel o PDF)."""
    with lectura() as c:
        filas = c.execute("SELECT * FROM erp_productos WHERE empresa_id=? ORDER BY nombre COLLATE NOCASE", (empresa_id,)).fetchall()
    etiquetas = {"disponible": "Disponible", "bajo": "Stock bajo", "agotado": "Agotado", "sin_inicializar": "Sin inicializar"}
    salida = []
    for f in filas:
        p = _producto_dict(f)
        salida.append({
            "Código": p["codigo"], "Producto": p["nombre"], "Categoría": p["categoria"], "Marca": p["marca"], "Ubicación": p["ubicacion"],
            "Stock": p["stock"] if p["stock_inicializado"] else "", "Stock mínimo": p["stock_minimo"],
            "Estado del stock": etiquetas[p["estado_stock"]], "Precio de venta": p["precio"],
            "Valor del stock": p["stock"] * p["precio"] if p["stock_inicializado"] else "",
            "Estado del producto": "Activo" if p["estado"] == "activo" else "Inactivo",
        })
    return salida


# ---------------------------------------------------------------- catálogo para el chatbot
def version_catalogo(empresa_id: int) -> tuple:
    with lectura() as c:
        r = c.execute("SELECT COUNT(*), COALESCE(MAX(actualizado),''), COALESCE(SUM(id*precio),0), "
                      "COALESCE(SUM(id*(CASE WHEN stock_inicializado=1 THEN stock+1 ELSE 0 END)),0), "
                      "COALESCE(SUM(CASE WHEN estado='activo' THEN id ELSE 0 END),0), COALESCE(SUM(id*length(nombre||marca||descripcion||categoria)),0) "
                      "FROM erp_productos WHERE empresa_id=?", (empresa_id,)).fetchone()
    return tuple(r)


def catalogo_para_chatbot(empresa_id: int) -> list:
    """Productos activos con precio y stock al día. El chatbot los lee de aquí para no dar precios ni disponibilidad desactualizados."""
    with lectura() as c:
        filas = c.execute("SELECT id, nombre, precio, descripcion, categoria, marca, compatibilidad, stock, stock_inicializado, stock_minimo "
                          "FROM erp_productos WHERE empresa_id=? AND estado='activo'", (empresa_id,)).fetchall()
    return [
        {"id": f["id"], "nombre": f["nombre"], "precio": f["precio"],
         "categoria": f["categoria"], "marca": f["marca"],
         "nombre_n": plegar(f["nombre"] + " " + f["marca"]), "detalle_n": plegar(f["descripcion"] + " " + f["categoria"] + " " + (f["compatibilidad"] or "")),
         "stock": f["stock"] if f["stock_inicializado"] else None}
        for f in filas
    ]


# ================================================================ VENTAS
def buscar_para_venta(empresa_id: int, q: str, limite: int = 20) -> list:
    """Búsqueda rápida por nombre o código para el mostrador."""
    donde, params = ["empresa_id=?", "estado='activo'"], [empresa_id]
    for token in re.findall(r"\w+", plegar(str(q or "")[:100]))[:6]:
        donde.append("busqueda LIKE ? ESCAPE '\\'")
        params.append(_like(token))
    if len(donde) == 2:
        return []
    with lectura() as c:
        filas = c.execute("SELECT * FROM erp_productos WHERE " + " AND ".join(donde) + " ORDER BY nombre COLLATE NOCASE LIMIT ?", params + [limite]).fetchall()
    return [_producto_dict(f) for f in filas]


def _caja_abierta(c, empresa_id: int):
    return c.execute("SELECT * FROM erp_cajas WHERE empresa_id=? AND estado='abierta'", (empresa_id,)).fetchone()


def _pesos(n: int) -> str:
    return "$" + f"{n:,}".replace(",", ".")


def _descuento(subtotal: int, tipo, valor, cfg: dict, permisos) -> tuple:
    """Devuelve (monto_descuento, detalle). Solo con permiso y dentro del tope que define la empresa."""
    tipo = (str(tipo).strip() if tipo else "") or "ninguno"
    if tipo == "ninguno" or valor in (None, "", 0, "0"):
        return 0, ""
    if "ventas.descuento" not in permisos:
        raise ErrorNegocio("No tienes permiso para aplicar descuentos.", 403)
    tope = max(0, min(100, int(cfg.get("descuento_max_pct", 30))))
    if tipo == "porcentaje":
        pct = entero(valor, "Descuento (%)", 1, 100)
        if pct > tope:
            raise ErrorNegocio(f"El descuento máximo autorizado es {tope}%.")
        return (subtotal * pct + 50) // 100, f"{pct}%"
    if tipo == "monto":
        monto = entero(valor, "Descuento ($)", 1, PRECIO_MAX)
        if monto > subtotal:
            raise ErrorNegocio("El descuento no puede superar el subtotal.")
        if monto * 100 > subtotal * tope:
            raise ErrorNegocio(f"El descuento máximo autorizado es {tope}% del subtotal ({_pesos(subtotal * tope // 100)}).")
        return monto, _pesos(monto)
    raise ErrorNegocio("Tipo de descuento no válido.")


def crear_venta(empresa_id: int, usuario: dict, datos: dict, permisos, ip: str = "", exigir_caja: bool = True) -> dict:
    metodo = str(datos.get("metodo_pago") or "").strip()
    if metodo not in METODOS_PAGO:
        raise ErrorNegocio("Selecciona un método de pago válido.")
    cliente = base.una_linea(datos.get("cliente"), "Cliente", 100)
    crudos = datos.get("items")
    if not isinstance(crudos, list) or not crudos:
        raise ErrorNegocio("Agrega al menos un producto a la venta.")
    if len(crudos) > 100:
        raise ErrorNegocio("Una venta admite como máximo 100 líneas.")
    pedido = {}
    for it in crudos:
        if not isinstance(it, dict):
            raise ErrorNegocio("Líneas de venta no válidas.")
        pid = entero(it.get("producto_id"), "Producto", 1, 10 ** 12)
        pedido[pid] = pedido.get(pid, 0) + entero(it.get("cantidad"), "Cantidad", 1, 9999)

    with transaccion() as c:
        cfg = config_empresa(c, empresa_id)
        caja = _caja_abierta(c, empresa_id)
        if caja is None and exigir_caja and cfg.get("ventas_requieren_caja", True):
            raise ErrorNegocio("Abre la caja antes de registrar ventas.", 409)

        lineas, subtotal = [], 0
        for pid, cant in pedido.items():
            p = c.execute("SELECT * FROM erp_productos WHERE id=? AND empresa_id=?", (pid, empresa_id)).fetchone()
            if p is None:
                raise ErrorNegocio("Uno de los productos no existe.", 404)
            if p["estado"] != "activo":
                raise ErrorNegocio(f"«{p['nombre']}» está desactivado y no se puede vender.", 409)
            if not p["stock_inicializado"]:
                raise ErrorNegocio(f"El stock de «{p['nombre']}» aún no está inicializado: registra una entrada o un ajuste en Inventario.", 409)
            if p["stock"] < cant:
                raise ErrorNegocio(f"Stock insuficiente de «{p['nombre']}»: disponible {p['stock']}, pedido {cant}.", 409)
            sub = p["precio"] * cant
            subtotal += sub
            lineas.append((p, cant, sub))

        descuento, detalle_desc = _descuento(subtotal, datos.get("descuento_tipo"), datos.get("descuento_valor"), cfg, permisos)
        total = subtotal - descuento
        numero = c.execute("SELECT COALESCE(MAX(numero),0)+1 FROM erp_ventas WHERE empresa_id=?", (empresa_id,)).fetchone()[0]
        ahora = ahora_iso()
        vid = c.execute(
            "INSERT INTO erp_ventas (empresa_id, numero, caja_id, vendedor_id, vendedor, cliente, subtotal, descuento, descuento_detalle, total, metodo_pago, estado, creada) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,'completada',?)",
            (empresa_id, numero, caja["id"] if caja else None, usuario.get("id"), usuario.get("usuario", ""), cliente, subtotal, descuento, detalle_desc, total, metodo, ahora),
        ).lastrowid
        for p, cant, sub in lineas:
            c.execute(
                "INSERT INTO erp_venta_items (venta_id, producto_id, codigo, nombre, categoria, precio_unitario, cantidad, subtotal) VALUES (?,?,?,?,?,?,?,?)",
                (vid, p["id"], p["codigo"], p["nombre"], p["categoria"], p["precio"], cant, sub),
            )
            _mover(c, empresa_id, usuario, p["id"], "venta", -cant, f"Venta #{numero}", f"venta:{vid}")
        if caja is not None and total > 0:
            c.execute(
                "INSERT INTO erp_caja_mov (caja_id, empresa_id, tipo, metodo_pago, monto, descripcion, venta_id, usuario_id, usuario, creado) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (caja["id"], empresa_id, "venta", metodo, total, f"Venta #{numero}", vid, usuario.get("id"), usuario.get("usuario", ""), ahora),
            )
        auditar(c, empresa_id, usuario, "venta.crear", "venta", vid, {"numero": numero, "total": total, "descuento": descuento, "metodo": metodo, "lineas": len(lineas)}, ip)
        return _venta_detalle(c, empresa_id, vid)


def anular_venta(empresa_id: int, usuario: dict, venta_id: int, motivo: str, ip: str = "") -> dict:
    motivo = base.una_linea(motivo, "Motivo de la anulación", 300, obligatorio=True)
    if len(motivo) < 5:
        raise ErrorNegocio("Motivo de la anulación: explica el motivo (mínimo 5 caracteres).")
    with transaccion() as c:
        v = c.execute("SELECT * FROM erp_ventas WHERE id=? AND empresa_id=?", (venta_id, empresa_id)).fetchone()
        if v is None:
            raise ErrorNegocio("Venta no encontrada.", 404)
        if v["estado"] == "anulada":
            raise ErrorNegocio("Esa venta ya está anulada.", 409)
        destino_caja = None
        if v["caja_id"] is not None and v["total"] > 0:
            orig = c.execute("SELECT * FROM erp_cajas WHERE id=?", (v["caja_id"],)).fetchone()
            if orig["estado"] == "abierta":
                destino_caja = orig["id"]
            else:
                actual = _caja_abierta(c, empresa_id)
                if actual is None:
                    raise ErrorNegocio("La caja de esa venta ya fue cerrada. Abre una caja para registrar la devolución.", 409)
                destino_caja = actual["id"]
        ahora = ahora_iso()
        for it in c.execute("SELECT producto_id, cantidad FROM erp_venta_items WHERE venta_id=?", (venta_id,)).fetchall():
            _mover(c, empresa_id, usuario, it["producto_id"], "anulacion", it["cantidad"], f"Anulación venta #{v['numero']}: {motivo}", f"venta:{venta_id}")
        if destino_caja is not None:
            c.execute(
                "INSERT INTO erp_caja_mov (caja_id, empresa_id, tipo, metodo_pago, monto, descripcion, venta_id, usuario_id, usuario, creado) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (destino_caja, empresa_id, "anulacion", v["metodo_pago"], v["total"], f"Anulación venta #{v['numero']}", venta_id, usuario.get("id"), usuario.get("usuario", ""), ahora),
            )
        c.execute("UPDATE erp_ventas SET estado='anulada', motivo_anulacion=?, anulada_por=?, anulada_en=? WHERE id=?",
                  (motivo, usuario.get("usuario", ""), ahora, venta_id))
        auditar(c, empresa_id, usuario, "venta.anular", "venta", venta_id, {"numero": v["numero"], "total": v["total"], "motivo": motivo}, ip)
        return _venta_detalle(c, empresa_id, venta_id)


def _venta_detalle(c, empresa_id: int, venta_id: int) -> dict:
    v = c.execute("SELECT * FROM erp_ventas WHERE id=? AND empresa_id=?", (venta_id, empresa_id)).fetchone()
    if v is None:
        raise ErrorNegocio("Venta no encontrada.", 404)
    d = fila_a_dict(v)
    d["items"] = filas_a_dicts(c.execute("SELECT producto_id, codigo, nombre, categoria, precio_unitario, cantidad, subtotal FROM erp_venta_items WHERE venta_id=? ORDER BY id", (venta_id,)).fetchall())
    return d


def detalle_venta(empresa_id: int, venta_id: int) -> dict:
    with lectura() as c:
        return _venta_detalle(c, empresa_id, venta_id)


def listar_ventas(empresa_id: int, filtros: dict) -> dict:
    donde, params = ["v.empresa_id = ?"], [empresa_id]
    desde, hasta = base.rango_fechas(filtros.get("desde"), filtros.get("hasta"))
    if desde:
        donde.append("substr(v.creada,1,10) >= ?")
        params.append(desde)
    if hasta:
        donde.append("substr(v.creada,1,10) <= ?")
        params.append(hasta)
    if str(filtros.get("vendedor_id") or "").strip():
        donde.append("v.vendedor_id = ?")
        params.append(entero(filtros["vendedor_id"], "Vendedor", 1, 10 ** 12))
    metodo = str(filtros.get("metodo_pago") or "").strip()
    if metodo:
        if metodo not in METODOS_PAGO:
            raise ErrorNegocio("Método de pago no válido.")
        donde.append("v.metodo_pago = ?")
        params.append(metodo)
    estado = str(filtros.get("estado") or "").strip()
    if estado:
        if estado not in ("completada", "anulada"):
            raise ErrorNegocio("Estado no válido.")
        donde.append("v.estado = ?")
        params.append(estado)
    if str(filtros.get("numero") or "").strip():
        donde.append("v.numero = ?")
        params.append(entero(filtros["numero"], "N° de venta", 1, 10 ** 9))
    pagina, por = _pagina(filtros, 25, 200)
    sql_donde = " WHERE " + " AND ".join(donde)
    with lectura() as c:
        total = c.execute("SELECT COUNT(*) FROM erp_ventas v" + sql_donde, params).fetchone()[0]
        filas = c.execute(
            "SELECT v.*, (SELECT COALESCE(SUM(cantidad),0) FROM erp_venta_items i WHERE i.venta_id = v.id) unidades "
            "FROM erp_ventas v" + sql_donde + " ORDER BY v.id DESC LIMIT ? OFFSET ?", params + [por, (pagina - 1) * por]).fetchall()
    return {"total": total, "pagina": pagina, "por_pagina": por, "items": filas_a_dicts(filas)}


# ================================================================ CAJA
def _totales_caja(c, caja) -> dict:
    """Totales de una caja. Convención: el 'saldo esperado' es el EFECTIVO que debería haber en el cajón:
       monto inicial + ventas en efectivo - devoluciones en efectivo + ingresos - egresos.
       Débito, crédito y transferencia se informan por separado (no entran en el cajón)."""
    por_metodo = {m: {"ventas": 0, "anulaciones": 0, "n_ventas": 0} for m in METODOS_PAGO}
    ingresos = egresos = 0
    for r in c.execute("SELECT tipo, metodo_pago, SUM(monto) s, COUNT(*) n FROM erp_caja_mov WHERE caja_id=? GROUP BY tipo, metodo_pago", (caja["id"],)):
        if r["tipo"] == "venta":
            por_metodo[r["metodo_pago"]]["ventas"] += r["s"]
            por_metodo[r["metodo_pago"]]["n_ventas"] += r["n"]
        elif r["tipo"] == "anulacion":
            por_metodo[r["metodo_pago"]]["anulaciones"] += r["s"]
        elif r["tipo"] == "ingreso":
            ingresos += r["s"]
        else:
            egresos += r["s"]
    for m in por_metodo.values():
        m["neto"] = m["ventas"] - m["anulaciones"]
    efectivo = por_metodo["efectivo"]["neto"]
    return {
        "por_metodo": por_metodo,
        "total_ventas": sum(m["ventas"] for m in por_metodo.values()),
        "total_anulaciones": sum(m["anulaciones"] for m in por_metodo.values()),
        "total_neto": sum(m["neto"] for m in por_metodo.values()),
        "n_ventas": sum(m["n_ventas"] for m in por_metodo.values()),
        "ingresos": ingresos,
        "egresos": egresos,
        "saldo_esperado": caja["monto_inicial"] + efectivo + ingresos - egresos,
    }


def _movimientos_caja(c, caja_id: int) -> list:
    return filas_a_dicts(c.execute(
        "SELECT m.id, m.tipo, m.metodo_pago, m.monto, m.descripcion, m.venta_id, m.usuario, m.creado, v.numero venta_numero "
        "FROM erp_caja_mov m LEFT JOIN erp_ventas v ON v.id = m.venta_id WHERE m.caja_id=? ORDER BY m.id", (caja_id,)).fetchall())


def caja_actual(empresa_id: int) -> dict:
    with lectura() as c:
        caja = _caja_abierta(c, empresa_id)
        if caja is None:
            return {"abierta": False}
        return {"abierta": True, "caja": fila_a_dict(caja), "totales": _totales_caja(c, caja), "movimientos": _movimientos_caja(c, caja["id"])}


def abrir_caja(empresa_id: int, usuario: dict, monto_inicial, observacion: str = "", ip: str = "") -> dict:
    monto = entero(monto_inicial, "Monto inicial", 0, PRECIO_MAX)
    obs = base.una_linea(observacion, "Observación", 200)
    with transaccion() as c:
        if _caja_abierta(c, empresa_id) is not None:
            raise ErrorNegocio("Ya hay una caja abierta. Ciérrala antes de abrir otra.", 409)
        ahora = ahora_iso()
        cid = c.execute(
            "INSERT INTO erp_cajas (empresa_id, fecha, abierta_por_id, abierta_por, apertura, monto_inicial, estado, observacion) VALUES (?,?,?,?,?,?,'abierta',?)",
            (empresa_id, ahora[:10], usuario.get("id"), usuario.get("usuario", ""), ahora, monto, obs),
        ).lastrowid
        auditar(c, empresa_id, usuario, "caja.abrir", "caja", cid, {"monto_inicial": monto}, ip)
    return caja_actual(empresa_id)


def movimiento_caja(empresa_id: int, usuario: dict, tipo: str, monto, descripcion: str, ip: str = "") -> dict:
    if tipo not in ("ingreso", "egreso"):
        raise ErrorNegocio("Tipo de movimiento no válido.")
    m = entero(monto, "Monto", 1, PRECIO_MAX)
    desc = base.una_linea(descripcion, "Descripción", 200, obligatorio=True)
    if len(desc) < 3:
        raise ErrorNegocio("Descripción: mínimo 3 caracteres.")
    with transaccion() as c:
        caja = _caja_abierta(c, empresa_id)
        if caja is None:
            raise ErrorNegocio("No hay una caja abierta.", 409)
        if tipo == "egreso":
            esperado = _totales_caja(c, caja)["saldo_esperado"]
            if m > esperado:
                raise ErrorNegocio(f"El egreso ({_pesos(m)}) supera el efectivo esperado en caja ({_pesos(esperado)}).", 409)
        mid = c.execute(
            "INSERT INTO erp_caja_mov (caja_id, empresa_id, tipo, metodo_pago, monto, descripcion, usuario_id, usuario, creado) VALUES (?,?,?,'efectivo',?,?,?,?,?)",
            (caja["id"], empresa_id, tipo, m, desc, usuario.get("id"), usuario.get("usuario", ""), ahora_iso()),
        ).lastrowid
        auditar(c, empresa_id, usuario, f"caja.{tipo}", "caja", caja["id"], {"monto": m, "descripcion": desc, "movimiento": mid}, ip)
    return caja_actual(empresa_id)


def cerrar_caja(empresa_id: int, usuario: dict, saldo_real, observacion: str = "", ip: str = "") -> dict:
    real = entero(saldo_real, "Saldo real contado", 0, PRECIO_MAX)
    obs = base.una_linea(observacion, "Observación", 300)
    with transaccion() as c:
        caja = _caja_abierta(c, empresa_id)
        if caja is None:
            raise ErrorNegocio("No hay una caja abierta.", 409)
        esperado = _totales_caja(c, caja)["saldo_esperado"]
        diferencia = real - esperado
        if diferencia != 0 and len(obs) < 3:
            raise ErrorNegocio(f"Hay una diferencia de {_pesos(diferencia) if diferencia >= 0 else '-' + _pesos(-diferencia)} entre lo esperado y lo contado: escribe una observación para cerrar.")
        c.execute(
            "UPDATE erp_cajas SET estado='cerrada', cierre=?, cerrada_por_id=?, cerrada_por=?, saldo_esperado=?, saldo_real=?, diferencia=?, "
            "observacion = TRIM(observacion || CASE WHEN ? != '' THEN ' | ' || ? ELSE '' END) WHERE id=?",
            (ahora_iso(), usuario.get("id"), usuario.get("usuario", ""), esperado, real, diferencia, obs, obs, caja["id"]),
        )
        auditar(c, empresa_id, usuario, "caja.cerrar", "caja", caja["id"], {"esperado": esperado, "real": real, "diferencia": diferencia}, ip)
        cid = caja["id"]
    return reporte_caja(empresa_id, cid)


def reporte_caja(empresa_id: int, caja_id: int) -> dict:
    """Informe completo de una caja (abierta o cerrada) con todo lo que pide el cierre diario."""
    with lectura() as c:
        caja = c.execute("SELECT * FROM erp_cajas WHERE id=? AND empresa_id=?", (caja_id, empresa_id)).fetchone()
        if caja is None:
            raise ErrorNegocio("Caja no encontrada.", 404)
        t = _totales_caja(c, caja)
        d = fila_a_dict(caja)
        if caja["estado"] == "abierta":
            d["saldo_esperado"] = t["saldo_esperado"]
        return {"caja": d, "totales": t, "movimientos": _movimientos_caja(c, caja_id)}


def historial_cierres(empresa_id: int, filtros: dict = None) -> list:
    filtros = filtros or {}
    donde, params = ["empresa_id=?", "estado='cerrada'"], [empresa_id]
    desde, hasta = base.rango_fechas(filtros.get("desde"), filtros.get("hasta"))
    if desde:
        donde.append("fecha >= ?")
        params.append(desde)
    if hasta:
        donde.append("fecha <= ?")
        params.append(hasta)
    limite = entero(filtros.get("limite") or 60, "Límite", 1, 500)
    with lectura() as c:
        filas = c.execute("SELECT * FROM erp_cajas WHERE " + " AND ".join(donde) + " ORDER BY id DESC LIMIT ?", params + [limite]).fetchall()
        salida = []
        for f in filas:
            d = fila_a_dict(f)
            t = _totales_caja(c, f)
            d["total_ventas"] = t["total_neto"]
            d["n_ventas"] = t["n_ventas"]
            salida.append(d)
    return salida
