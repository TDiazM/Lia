"""
Proveedores y compras de cada empresa.

Registrar una compra recibida suma el stock de los productos a través de erp._mover (el único punto donde cambia el stock),
así que el inventario, el catálogo y el chatbot quedan al día de inmediato. Anular una compra devuelve el stock.
Todo filtra por empresa_id y corre dentro de una transacción.
"""
import base
import erp
from base import ErrorNegocio, ahora_iso, auditar, entero, filas_a_dicts, lectura, transaccion


# ---------------------------------------------------------------- proveedores
def _datos_proveedor(datos: dict) -> dict:
    return {
        "nombre": base.una_linea(datos.get("nombre"), "Nombre", 120, obligatorio=True),
        "rut": base.una_linea(datos.get("rut"), "RUT", 20),
        "contacto": base.una_linea(datos.get("contacto"), "Persona de contacto", 100),
        "telefono": base.una_linea(datos.get("telefono"), "Teléfono", 40),
        "correo": base.una_linea(datos.get("correo"), "Correo", 120),
        "notas": base.una_linea(datos.get("notas"), "Notas", 300),
    }


def listar_proveedores(empresa_id: int, filtros: dict = None) -> list:
    filtros = filtros or {}
    donde, params = ["p.empresa_id = ?"], [empresa_id]
    if str(filtros.get("estado") or "activos") == "activos":
        donde.append("p.activo = 1")
    q = base.plegar(str(filtros.get("q") or "").strip())
    with lectura() as c:
        filas = c.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM erp_compras c WHERE c.proveedor_id = p.id AND c.estado = 'recibida') compras, "
            "(SELECT COALESCE(SUM(total),0) FROM erp_compras c WHERE c.proveedor_id = p.id AND c.estado = 'recibida') total_comprado "
            "FROM erp_proveedores p WHERE " + " AND ".join(donde) + " ORDER BY p.nombre", params).fetchall()
    res = filas_a_dicts(filas)
    if q:
        res = [p for p in res if q in base.plegar(f"{p['nombre']} {p['rut']} {p['contacto']}")]
    return res


def crear_proveedor(empresa_id: int, usuario: dict, datos: dict, ip: str = "") -> dict:
    d = _datos_proveedor(datos)
    with transaccion() as c:
        if c.execute("SELECT 1 FROM erp_proveedores WHERE empresa_id=? AND nombre=? COLLATE NOCASE", (empresa_id, d["nombre"])).fetchone():
            raise ErrorNegocio("Ya existe un proveedor con ese nombre.", 409)
        pid = c.execute(
            "INSERT INTO erp_proveedores (empresa_id, nombre, rut, contacto, telefono, correo, notas, activo, creado) VALUES (?,?,?,?,?,?,?,1,?)",
            (empresa_id, d["nombre"], d["rut"], d["contacto"], d["telefono"], d["correo"], d["notas"], ahora_iso())).lastrowid
        auditar(c, empresa_id, usuario, "proveedor.crear", "proveedor", pid, {"nombre": d["nombre"]}, ip)
        return filas_a_dicts([c.execute("SELECT * FROM erp_proveedores WHERE id=?", (pid,)).fetchone()])[0]


def editar_proveedor(empresa_id: int, usuario: dict, proveedor_id: int, datos: dict, ip: str = "") -> dict:
    d = _datos_proveedor(datos)
    with transaccion() as c:
        if not c.execute("SELECT 1 FROM erp_proveedores WHERE id=? AND empresa_id=?", (proveedor_id, empresa_id)).fetchone():
            raise ErrorNegocio("Proveedor no encontrado.", 404)
        if c.execute("SELECT 1 FROM erp_proveedores WHERE empresa_id=? AND nombre=? COLLATE NOCASE AND id<>?", (empresa_id, d["nombre"], proveedor_id)).fetchone():
            raise ErrorNegocio("Ya existe otro proveedor con ese nombre.", 409)
        c.execute("UPDATE erp_proveedores SET nombre=?, rut=?, contacto=?, telefono=?, correo=?, notas=? WHERE id=? AND empresa_id=?",
                  (d["nombre"], d["rut"], d["contacto"], d["telefono"], d["correo"], d["notas"], proveedor_id, empresa_id))
        auditar(c, empresa_id, usuario, "proveedor.editar", "proveedor", proveedor_id, {"nombre": d["nombre"]}, ip)
        return filas_a_dicts([c.execute("SELECT * FROM erp_proveedores WHERE id=?", (proveedor_id,)).fetchone()])[0]


def cambiar_estado_proveedor(empresa_id: int, usuario: dict, proveedor_id: int, activo: bool, ip: str = "") -> dict:
    """Un proveedor no se borra: se desactiva (así se conserva su historial de compras)."""
    with transaccion() as c:
        if not c.execute("SELECT 1 FROM erp_proveedores WHERE id=? AND empresa_id=?", (proveedor_id, empresa_id)).fetchone():
            raise ErrorNegocio("Proveedor no encontrado.", 404)
        c.execute("UPDATE erp_proveedores SET activo=? WHERE id=? AND empresa_id=?", (1 if activo else 0, proveedor_id, empresa_id))
        auditar(c, empresa_id, usuario, "proveedor.activar" if activo else "proveedor.desactivar", "proveedor", proveedor_id, None, ip)
        return filas_a_dicts([c.execute("SELECT * FROM erp_proveedores WHERE id=?", (proveedor_id,)).fetchone()])[0]


# ---------------------------------------------------------------- compras
def _compra_detalle(c, empresa_id: int, compra_id: int) -> dict:
    f = c.execute("SELECT c.*, p.nombre AS proveedor FROM erp_compras c JOIN erp_proveedores p ON p.id = c.proveedor_id "
                  "WHERE c.id=? AND c.empresa_id=?", (compra_id, empresa_id)).fetchone()
    if f is None:
        raise ErrorNegocio("Compra no encontrada.", 404)
    d = filas_a_dicts([f])[0]
    d["items"] = filas_a_dicts(c.execute("SELECT producto_id, codigo, nombre, cantidad, costo_unitario, subtotal FROM erp_compra_items "
                                         "WHERE compra_id=? ORDER BY id", (compra_id,)).fetchall())
    return d


def detalle_compra(empresa_id: int, compra_id: int) -> dict:
    with lectura() as c:
        return _compra_detalle(c, empresa_id, compra_id)


def crear_compra(empresa_id: int, usuario: dict, datos: dict, ip: str = "") -> dict:
    proveedor_id = entero(datos.get("proveedor_id"), "Proveedor", 1, 10 ** 12)
    documento = base.una_linea(datos.get("documento"), "N° de documento del proveedor", 40)
    observacion = base.una_linea(datos.get("observacion"), "Observación", 300)
    crudos = datos.get("items")
    if not isinstance(crudos, list) or not crudos:
        raise ErrorNegocio("Agrega al menos un producto a la compra.")
    if len(crudos) > 100:
        raise ErrorNegocio("Una compra admite como máximo 100 líneas.")
    lineas = {}
    for it in crudos:
        if not isinstance(it, dict):
            raise ErrorNegocio("Líneas de compra no válidas.")
        pid = entero(it.get("producto_id"), "Producto", 1, 10 ** 12)
        cant = entero(it.get("cantidad"), "Cantidad", 1, 100_000)
        costo = entero(it.get("costo_unitario", 0), "Costo unitario", 0, erp.PRECIO_MAX)
        previo = lineas.get(pid)
        lineas[pid] = (cant + (previo[0] if previo else 0), costo)
    with transaccion() as c:
        prov = c.execute("SELECT * FROM erp_proveedores WHERE id=? AND empresa_id=?", (proveedor_id, empresa_id)).fetchone()
        if prov is None:
            raise ErrorNegocio("Proveedor no encontrado.", 404)
        if not prov["activo"]:
            raise ErrorNegocio("Ese proveedor está desactivado.", 409)
        numero = c.execute("SELECT COALESCE(MAX(numero),0)+1 FROM erp_compras WHERE empresa_id=?", (empresa_id,)).fetchone()[0]
        total, filas = 0, []
        for pid, (cant, costo) in lineas.items():
            p = c.execute("SELECT * FROM erp_productos WHERE id=? AND empresa_id=?", (pid, empresa_id)).fetchone()
            if p is None:
                raise ErrorNegocio("Uno de los productos no existe.", 404)
            total += cant * costo
            filas.append((p, cant, costo))
        cid = c.execute(
            "INSERT INTO erp_compras (empresa_id, numero, proveedor_id, documento, total, estado, usuario, observacion, creada) VALUES (?,?,?,?,?,'recibida',?,?,?)",
            (empresa_id, numero, proveedor_id, documento, total, usuario.get("usuario", ""), observacion, ahora_iso())).lastrowid
        for p, cant, costo in filas:
            c.execute("INSERT INTO erp_compra_items (compra_id, producto_id, codigo, nombre, cantidad, costo_unitario, subtotal) VALUES (?,?,?,?,?,?,?)",
                      (cid, p["id"], p["codigo"], p["nombre"], cant, costo, cant * costo))
            erp._mover(c, empresa_id, usuario, p["id"], "entrada", cant, f"Compra #{numero} · {prov['nombre']}", f"compra:{cid}")
        auditar(c, empresa_id, usuario, "compra.crear", "compra", cid, {"numero": numero, "proveedor": prov["nombre"], "total": total, "lineas": len(filas)}, ip)
        return _compra_detalle(c, empresa_id, cid)


def anular_compra(empresa_id: int, usuario: dict, compra_id: int, motivo: str, ip: str = "") -> dict:
    motivo = base.una_linea(motivo, "Motivo de la anulación", 300, obligatorio=True)
    if len(motivo) < 5:
        raise ErrorNegocio("Motivo de la anulación: explica el motivo (mínimo 5 caracteres).")
    with transaccion() as c:
        f = c.execute("SELECT * FROM erp_compras WHERE id=? AND empresa_id=?", (compra_id, empresa_id)).fetchone()
        if f is None:
            raise ErrorNegocio("Compra no encontrada.", 404)
        if f["estado"] == "anulada":
            raise ErrorNegocio("Esa compra ya está anulada.", 409)
        for it in c.execute("SELECT producto_id, cantidad FROM erp_compra_items WHERE compra_id=?", (compra_id,)).fetchall():
            erp._mover(c, empresa_id, usuario, it["producto_id"], "anulacion", -it["cantidad"], f"Anulación compra #{f['numero']}: {motivo}", f"compra:{compra_id}")
        c.execute("UPDATE erp_compras SET estado='anulada', motivo_anulacion=?, anulada_por=?, anulada_en=? WHERE id=?",
                  (motivo, usuario.get("usuario", ""), ahora_iso(), compra_id))
        auditar(c, empresa_id, usuario, "compra.anular", "compra", compra_id, {"numero": f["numero"], "motivo": motivo}, ip)
        return _compra_detalle(c, empresa_id, compra_id)


def listar_compras(empresa_id: int, filtros: dict) -> dict:
    donde, params = ["c.empresa_id = ?"], [empresa_id]
    desde, hasta = base.rango_fechas(filtros.get("desde"), filtros.get("hasta"))
    if desde:
        donde.append("substr(c.creada,1,10) >= ?"); params.append(desde)
    if hasta:
        donde.append("substr(c.creada,1,10) <= ?"); params.append(hasta)
    if str(filtros.get("proveedor_id") or "").strip():
        donde.append("c.proveedor_id = ?"); params.append(entero(filtros["proveedor_id"], "Proveedor", 1, 10 ** 12))
    estado = str(filtros.get("estado") or "").strip()
    if estado:
        if estado not in ("recibida", "anulada"):
            raise ErrorNegocio("Estado no válido.")
        donde.append("c.estado = ?"); params.append(estado)
    pagina, por = erp._pagina(filtros, 25, 200)
    sql = " WHERE " + " AND ".join(donde)
    with lectura() as c:
        total = c.execute("SELECT COUNT(*) FROM erp_compras c" + sql, params).fetchone()[0]
        filas = c.execute(
            "SELECT c.*, p.nombre AS proveedor, (SELECT COALESCE(SUM(cantidad),0) FROM erp_compra_items i WHERE i.compra_id = c.id) unidades "
            "FROM erp_compras c JOIN erp_proveedores p ON p.id = c.proveedor_id" + sql + " ORDER BY c.id DESC LIMIT ? OFFSET ?",
            params + [por, (pagina - 1) * por]).fetchall()
    return {"total": total, "pagina": pagina, "por_pagina": por, "items": filas_a_dicts(filas)}
