"""
Tienda en línea: catálogo público con filtros, carrito y pedidos del cliente (retiro en tienda).

Cómo funciona
  - El catálogo sale del mismo inventario del ERP (solo productos activos), con el precio y la disponibilidad al día.
    Al público solo se le muestran datos de venta: nunca costos, ubicación en bodega ni stock mínimo.
  - «Lanzar pedido» registra una VENTA en el ERP (canal «Tienda web») y descuenta el stock al instante.
    Se paga al retirar en la tienda, por eso el método de pago queda como «otro» y no altera el efectivo esperado de la caja.
    Si el cliente no retira, el equipo anula la venta desde «Ventas» y las unidades vuelven al inventario.
  - Cada empresa solo recibe pedidos si está activa y tiene el módulo ERP o de ventas.

Protecciones (es una ruta pública, sin sesión)
  - Límite de pedidos por dirección IP (lo aplica la ruta), máximo de líneas y de unidades por pedido, validación de contacto.
  - Los precios y el stock se leen del servidor: el navegador solo envía qué producto y cuántas unidades.
"""
import os
import re

import base
import erp
import notificaciones
from base import ErrorNegocio, ahora_iso, auditar, entero, lectura, plegar, transaccion, una_linea
from erp import _like

POR_PAGINA_MAX = 48
MAX_LINEAS = 30
MAX_UNIDADES_LINEA = 20
MAX_UNIDADES_PEDIDO = 60
VENDEDOR_TIENDA = "Tienda web"
ORDENES = {
    "nombre": "nombre COLLATE NOCASE ASC",
    "precio_asc": "precio ASC, nombre COLLATE NOCASE ASC",
    "precio_desc": "precio DESC, nombre COLLATE NOCASE ASC",
}
POCAS_UNIDADES = 5

# Fotos de productos: img/productos/<nombre-del-producto>.(png|jpg|jpeg|webp)
# El nombre del archivo es el nombre del producto en minúsculas, sin tildes y con guiones,
# p. ej. «Chemical Guys Mr. Pink» -> chemical-guys-mr-pink.png. Se publican en /img/productos/.
IMG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "img", "productos")
_EXT_IMG = (".png", ".jpg", ".jpeg", ".webp")
_fotos = {"mtime": None, "mapa": {}}


def nombre_foto(nombre) -> str:
    return re.sub(r"[^a-z0-9]+", "-", plegar(nombre)).strip("-")


def _foto(nombre):
    """URL pública de la foto del producto, o None. La lista de archivos se relee solo si la carpeta cambió."""
    try:
        mtime = os.stat(IMG_DIR).st_mtime
    except OSError:
        return None
    if _fotos["mtime"] != mtime:
        _fotos["mapa"] = {os.path.splitext(a)[0].lower(): a for a in os.listdir(IMG_DIR) if a.lower().endswith(_EXT_IMG)}
        _fotos["mtime"] = mtime
    archivo = _fotos["mapa"].get(nombre_foto(nombre))
    return "/img/productos/" + archivo if archivo else None


# Tipo de producto para el filtro de la tienda cuando no tiene categoría asignada: se deduce del nombre.
# Gana la primera regla que coincide, así que el orden importa.
TIPOS = [(t, re.compile(r)) for t, r in (
    ("Aromatizantes", r"ambientador|aromatizante|aroma|fragancia|odorizante|perfume|re-? ?fresh|scent|olor"),
    ("Kits y sets", r"\bkit\b|\bpack\b|combo|\bset\b"),
    ("Pads y discos", r"\bpads?\b|\bdisco?\b|\bdisc\b|boina|backing|finishing \d|cutting \d|polishing \d"),
    ("Máquinas y equipos", r"pulidora|lijadora|aspiradora|hidrolavadora|maquina pulidora|cargador|compresor|sopladora|lampara|linterna|foco de|medidor|voltimetro"),
    ("Accesorios para el auto", r"cubre|funda|tapa ?ruedas?|tapa de rueda|juego de tapa|barra porta|pulpo|correa|elastico|moldura|tira decor|terminal|soporte|espejo|piso|cable|antena|plumilla|coupling|acople"),
    ("Microfibras y toallas", r"microfibra|\bpano\b|toalla|towel|cloth|gamuza|chamois|workhorse|wolly mammoth"),
    ("Cepillos y aplicadores", r"cepillo|escova|brocha|brush|guante|mitt|aplicador|applicator|esponja|balde|bucket|pulverizador|sprayer|atomizador|gatillo|trigger \+|bottle|botella|pistola|dosificador|swabs|tool|organizador|banqueta|dirt trap|cinta|masking"),
    ("Pulido y descontaminación", r"pulidor|pulir|pulido|polish|compound|compuesto|\bcut\b|cutmax|cutting|finish\b|barra descontamin|descontamin|clay|decon|iron|scratch|v-?cut|sand"),
    ("Vidrios", r"vidrio|vidro|parabrisas|glass|anti ?fog|antiempan|cristal|vision clara"),
    ("Llantas, neumáticos y motor", r"llanta|neumatico|rueda|wheel|tire|pneu|motor\b|engine|undercarriage|mudder|gomas"),
    ("Interior y plásticos", r"interior|tapiz|tapice|estofado|cuero|leather|plast|alfombra|carpet|textil|tablero|apc|multiuso|multi|all purpose|trim|innerclean|silicona"),
    ("Ceras y protectores", r"cera|\bwax\b|sellador|sealant|seal\b|ceramic|coating|sio2|grafeno|protect|detailer|shine|gloss|dressing|renovador|restaur|hydro"),
    ("Shampoos y lavado", r"shampoo|lavado|\bwash\b|\blava|snow|foam|espuma|jabon|limpiador|limpia|cleaner|clean|degreaser|desengras|desincrust|removedor|remover"),
)]


def tipo_de(nombre, categoria="") -> str:
    """La categoría del producto; si no tiene, el tipo deducido de su nombre («Otros» si ninguna regla coincide)."""
    if (categoria or "").strip():
        return categoria.strip()
    n = plegar(nombre)
    return next((t for t, r in TIPOS if r.search(n)), "Otros")


def _tipos_activos(c, empresa_id: int) -> list:
    """[(id, tipo)] de los productos activos."""
    filas = c.execute("SELECT id, nombre, categoria FROM erp_productos WHERE empresa_id=? AND estado='activo'", (empresa_id,)).fetchall()
    return [(x["id"], tipo_de(x["nombre"], x["categoria"])) for x in filas]


def _publico(f) -> dict:
    stock = f["stock"] if f["stock_inicializado"] else 0
    disponible = bool(f["stock_inicializado"]) and stock > 0
    if not disponible:
        texto = "Agotado"
    elif stock <= POCAS_UNIDADES:
        texto = f"Quedan {stock}"
    else:
        texto = "Disponible"
    return {"id": f["id"], "nombre": f["nombre"], "precio": f["precio"], "categoria": tipo_de(f["nombre"], f["categoria"]), "marca": f["marca"],
            "disponible": disponible, "estado_texto": texto, "max": min(stock, MAX_UNIDADES_LINEA) if disponible else 0,
            "imagen": _foto(f["nombre"])}


def filtros(empresa_id: int) -> dict:
    """Categorías, marcas (con cuántos productos tiene cada una) y rango de precios, para armar los filtros."""
    with lectura() as c:
        cats = {}
        for _, t in _tipos_activos(c, empresa_id):
            cats[t] = cats.get(t, 0) + 1
        marcas = c.execute("SELECT marca n, COUNT(*) k FROM erp_productos WHERE empresa_id=? AND estado='activo' AND marca<>'' GROUP BY marca ORDER BY marca COLLATE NOCASE", (empresa_id,)).fetchall()
        rango = c.execute("SELECT MIN(precio) a, MAX(precio) b, COUNT(*) n FROM erp_productos WHERE empresa_id=? AND estado='activo'", (empresa_id,)).fetchone()
    orden = sorted(cats.items(), key=lambda x: (x[0] == "Otros", -x[1], x[0]))      # «Otros» siempre al final
    return {"categorias": [{"nombre": n, "cantidad": k} for n, k in orden], "marcas": [{"nombre": x["n"], "cantidad": x["k"]} for x in marcas],
            "precio_min": rango["a"] or 0, "precio_max": rango["b"] or 0, "total": rango["n"] or 0}


def productos(empresa_id: int, f: dict) -> dict:
    donde, params = ["empresa_id = ?", "estado = 'activo'"], [empresa_id]
    for token in re.findall(r"\w+", plegar(str(f.get("q") or "")[:100]))[:6]:
        donde.append("busqueda LIKE ? ESCAPE '\\'")
        params.append(_like(token))
    elegidas = {plegar(x.strip()) for x in str(f.get("categoria") or "")[:1000].split("|") if x.strip()}     # varias: «A|B»
    if elegidas:
        with lectura() as c:
            ids = [i for i, t in _tipos_activos(c, empresa_id) if plegar(t) in elegidas]
        donde.append("id IN (" + ",".join("?" * len(ids)) + ")" if ids else "1 = 0")
        params += ids
    marca = str(f.get("marca") or "").strip()[:80]
    if marca:
        donde.append("marca = ? COLLATE NOCASE")
        params.append(marca)
    if str(f.get("precio_min") or "").strip():
        donde.append("precio >= ?")
        params.append(entero(f["precio_min"], "Precio mínimo", 0, erp.PRECIO_MAX))
    if str(f.get("precio_max") or "").strip():
        donde.append("precio <= ?")
        params.append(entero(f["precio_max"], "Precio máximo", 0, erp.PRECIO_MAX))
    if str(f.get("disponibles") or "").lower() in ("1", "true", "si", "sí"):
        donde.append("stock_inicializado = 1 AND stock > 0")
    pagina = max(1, entero(f.get("pagina") or 1, "Página", 1, 100000))
    por = entero(f.get("por_pagina") or 24, "Tamaño de página", 1, POR_PAGINA_MAX)
    orden = ORDENES.get(str(f.get("orden") or "nombre"), ORDENES["nombre"])
    sql = " WHERE " + " AND ".join(donde)
    with lectura() as c:
        total = c.execute("SELECT COUNT(*) FROM erp_productos" + sql, params).fetchone()[0]
        filas = c.execute("SELECT id, nombre, precio, categoria, marca, stock, stock_inicializado FROM erp_productos" + sql +
                          f" ORDER BY {orden} LIMIT ? OFFSET ?", params + [por, (pagina - 1) * por]).fetchall()
    return {"total": total, "pagina": pagina, "por_pagina": por, "items": [_publico(x) for x in filas]}


def por_ids(empresa_id: int, ids) -> dict:
    """Datos públicos al día (precio, disponibilidad, máximo) de varios productos activos: {id: producto}."""
    ids = [i for i in dict.fromkeys(ids) if isinstance(i, int)][:MAX_LINEAS * 2]
    if not ids:
        return {}
    with lectura() as c:
        filas = c.execute("SELECT id, nombre, precio, categoria, marca, stock, stock_inicializado FROM erp_productos WHERE empresa_id = ? AND estado = 'activo' AND id IN (" +
                          ",".join("?" * len(ids)) + ")", [empresa_id] + ids).fetchall()
    return {f["id"]: _publico(f) for f in filas}


def _contacto(valor) -> str:
    v = una_linea(valor, "Contacto", 80, obligatorio=True)
    if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}", v):
        return v
    digitos = re.sub(r"\D", "", v)
    if re.fullmatch(r"[\d\s+().\-]+", v) and 8 <= len(digitos) <= 15:
        return v
    raise ErrorNegocio("Contacto: escribe un teléfono (mínimo 8 dígitos) o un correo válido.")


def _avisar(funcion, empresa_id: int, venta_id: int):
    """Los avisos al cliente nunca deben romper una compra ni un cambio de estado."""
    try:
        funcion(empresa_id, venta_id)
    except Exception as e:  # noqa: BLE001
        print(f"[tienda] no se pudo avisar al cliente: {type(e).__name__}")


def _contactos(datos: dict) -> tuple:
    """(correo, celular, texto de contacto). Acepta los campos nuevos «correo» y «telefono» y el antiguo «contacto» (uno solo: correo o teléfono)."""
    correo = una_linea(datos.get("correo"), "Correo", 120)
    telefono = una_linea(datos.get("telefono"), "Celular", 30)
    antiguo = una_linea(datos.get("contacto"), "Contacto", 80)
    if antiguo:
        if "@" in antiguo:
            correo = correo or antiguo
        else:
            telefono = telefono or antiguo
    if correo and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}", correo):
        raise ErrorNegocio("Correo: escribe un correo válido (por ejemplo, nombre@correo.cl).")
    if telefono:
        digitos = re.sub(r"\D", "", telefono)
        if not re.fullmatch(r"[\d\s+().\-]+", telefono) or not 8 <= len(digitos) <= 15:
            raise ErrorNegocio("Celular: escribe al menos 8 dígitos (por ejemplo, +56 9 1234 5678).")
    if not correo and not telefono:
        raise ErrorNegocio("Escribe un correo o un celular para avisarte de tu pedido.")
    return correo, telefono, " · ".join(x for x in (telefono, correo) if x)


def crear_pedido(empresa_id: int, datos: dict, ip: str = "") -> dict:
    """Registra el pedido del cliente como una venta de la «Tienda web». Los precios y el stock los decide el servidor."""
    nombre = una_linea(datos.get("nombre"), "Nombre", 60, obligatorio=True)
    if len(nombre) < 2:
        raise ErrorNegocio("Nombre: escribe tu nombre.")
    correo, telefono, contacto = _contactos(datos)
    token = notificaciones.token_nuevo()                       # código de retiro que ve el cliente (no el número interno de venta)
    crudos = datos.get("items")
    if not isinstance(crudos, list) or not crudos:
        raise ErrorNegocio("Tu carrito está vacío.")
    if len(crudos) > MAX_LINEAS:
        raise ErrorNegocio(f"Un pedido admite como máximo {MAX_LINEAS} productos distintos.")
    pedido = {}
    for it in crudos:
        if not isinstance(it, dict):
            raise ErrorNegocio("Carrito no válido.")
        pid = entero(it.get("id"), "Producto", 1, 10 ** 12)
        pedido[pid] = pedido.get(pid, 0) + entero(it.get("cantidad"), "Cantidad", 1, MAX_UNIDADES_LINEA)
    if any(n > MAX_UNIDADES_LINEA for n in pedido.values()) or sum(pedido.values()) > MAX_UNIDADES_PEDIDO:
        raise ErrorNegocio(f"Por la tienda en línea puedes pedir hasta {MAX_UNIDADES_LINEA} unidades de un producto y {MAX_UNIDADES_PEDIDO} en total. Para más, habla con el equipo.")
    cliente = una_linea(f"{nombre} · {contacto}", "Cliente", 100)
    usuario = {"id": None, "usuario": VENDEDOR_TIENDA, "rol": "tienda", "empresa_id": empresa_id}
    v = erp.crear_venta(empresa_id, usuario, {"metodo_pago": "otro", "cliente": cliente,
                                              "items": [{"producto_id": pid, "cantidad": n} for pid, n in pedido.items()]}, set(), ip, exigir_caja=False)
    with transaccion() as c:
        c.execute("INSERT INTO tienda_pedidos (venta_id, empresa_id, nombre, contacto, correo, telefono, codigo, estado, actualizado) VALUES (?,?,?,?,?,?,?,?,?)",
                  (v["id"], empresa_id, nombre, contacto, correo, telefono, token, "por_preparar", ahora_iso()))
        if datos.get("acepta_privacidad") is True:
            import privacidad
            privacidad.marcar_consentimiento(c, "tienda_pedidos", "venta_id", v["id"])
    _avisar(notificaciones.pedido_creado, empresa_id, v["id"])
    return {"ok": True, "numero": v["numero"], "codigo": notificaciones.codigo_visible(token), "total": v["total"], "cliente": nombre, "contacto": contacto,
            "correo_aviso": notificaciones.enmascarar(correo) if correo and notificaciones.correo_configurado() else "",
            "items": [{"nombre": i["nombre"], "cantidad": i["cantidad"], "precio": i["precio_unitario"], "subtotal": i["subtotal"]} for i in v["items"]],
            "mensaje": "Pedido registrado. Retíralo en la tienda con tu código de retiro (o diciendo tu nombre); el pago se realiza al retirar."}


# ================================================================ gestión de los pedidos (panel de gestión)
ESTADOS = {"por_preparar": "Por preparar", "listo": "Listo para retirar", "retirado": "Retirado", "anulado": "Anulado"}
_ESTADO_SQL = "CASE WHEN v.estado = 'anulada' THEN 'anulado' ELSE COALESCE(t.estado, 'por_preparar') END"
_DE_LA_TIENDA = "v.empresa_id = ? AND v.vendedor = ? AND v.vendedor_id IS NULL"


def _contacto_de(fila) -> tuple:
    if fila["t_nombre"]:
        return fila["t_nombre"], fila["t_contacto"]
    nombre, _, contacto = (fila["cliente"] or "").partition(" · ")      # pedidos anteriores al registro de estados
    return nombre, contacto


def listar_pedidos(empresa_id: int, f: dict) -> dict:
    """Pedidos de la tienda en línea. Por defecto solo los que siguen abiertos (por preparar y listos para retirar)."""
    donde, params = [_DE_LA_TIENDA], [empresa_id, VENDEDOR_TIENDA]
    estado = str(f.get("estado") or "activos").strip()
    if estado == "activos":
        donde.append(f"{_ESTADO_SQL} IN ('por_preparar','listo')")
    elif estado in ESTADOS:
        donde.append(f"{_ESTADO_SQL} = ?")
        params.append(estado)
    elif estado != "todos":
        raise ErrorNegocio("Estado no válido.")
    q = str(f.get("q") or "").strip()[:60]
    if q:
        qr = None if q.lstrip("#").isdigit() else notificaciones.leer_qr(q)       # lo que lee un lector de QR: «PITS-123-ab12cd34»
        if q.lstrip("#").isdigit():
            donde.append("v.numero = ?")
            params.append(int(q.lstrip("#")))
        elif qr:
            if qr[0] is not None:
                donde.append("v.numero = ?")
                params.append(qr[0])
            if qr[1]:
                donde.append("t.codigo = ?")
                params.append(qr[1])
        else:
            donde.append("(LOWER(COALESCE(t.nombre, v.cliente)) LIKE ? ESCAPE '\\' OR LOWER(COALESCE(t.contacto, '')) LIKE ? ESCAPE '\\')")
            params += [_like(q.lower())] * 2
    pagina = max(1, entero(f.get("pagina") or 1, "Página", 1, 100000))
    por = entero(f.get("por_pagina") or 25, "Tamaño de página", 1, 100)
    sql = " FROM erp_ventas v LEFT JOIN tienda_pedidos t ON t.venta_id = v.id WHERE " + " AND ".join(donde)
    with lectura() as c:
        total = c.execute("SELECT COUNT(*)" + sql, params).fetchone()[0]
        filas = c.execute(f"SELECT v.id, v.numero, v.cliente, v.total, v.creada, v.motivo_anulacion, {_ESTADO_SQL} estado, t.nombre t_nombre, t.contacto t_contacto, t.actualizado" +
                          sql + " ORDER BY v.id DESC LIMIT ? OFFSET ?", params + [por, (pagina - 1) * por]).fetchall()
        ids = [x["id"] for x in filas]
        items = {}
        if ids:
            for it in c.execute("SELECT venta_id, nombre, cantidad, precio_unitario FROM erp_venta_items WHERE venta_id IN (" + ",".join("?" * len(ids)) + ") ORDER BY id", ids).fetchall():
                items.setdefault(it["venta_id"], []).append({"nombre": it["nombre"], "cantidad": it["cantidad"], "precio": it["precio_unitario"]})
    salida = []
    for x in filas:
        nombre, contacto = _contacto_de(x)
        salida.append({"id": x["id"], "numero": x["numero"], "nombre": nombre, "contacto": contacto, "total": x["total"], "creada": x["creada"],
                       "estado": x["estado"], "estado_texto": ESTADOS[x["estado"]], "motivo_anulacion": x["motivo_anulacion"], "items": items.get(x["id"], [])})
    return {"total": total, "pagina": pagina, "por_pagina": por, "items": salida}


def resumen_pedidos(empresa_id: int) -> dict:
    """Cuántos pedidos de la tienda esperan al equipo: sirve para el aviso del Inicio, la insignia del menú y el asistente interno."""
    with lectura() as c:
        filas = c.execute(f"SELECT {_ESTADO_SQL} e, COUNT(*) n FROM erp_ventas v LEFT JOIN tienda_pedidos t ON t.venta_id = v.id WHERE {_DE_LA_TIENDA} GROUP BY e",
                          (empresa_id, VENDEDOR_TIENDA)).fetchall()
    por = {x["e"]: x["n"] for x in filas}
    return {"por_preparar": por.get("por_preparar", 0), "listos": por.get("listo", 0), "retirados": por.get("retirado", 0), "anulados": por.get("anulado", 0)}


def cambiar_estado(empresa_id: int, usuario: dict, venta_id: int, estado: str, ip: str = "") -> dict:
    """Mueve un pedido entre «por preparar», «listo para retirar» y «retirado». Para cancelarlo se usa anular_pedido."""
    if estado not in ("por_preparar", "listo", "retirado"):
        raise ErrorNegocio("Estado no válido.")
    with transaccion() as c:
        v = c.execute(f"SELECT v.id, v.numero, v.estado venta, COALESCE(t.estado, 'por_preparar') actual FROM erp_ventas v LEFT JOIN tienda_pedidos t ON t.venta_id = v.id "
                      f"WHERE v.id = ? AND {_DE_LA_TIENDA}", (venta_id, empresa_id, VENDEDOR_TIENDA)).fetchone()
        if v is None:
            raise ErrorNegocio("Pedido no encontrado.", 404)
        if v["venta"] == "anulada":
            raise ErrorNegocio("Ese pedido está anulado.", 409)
        if v["actual"] == "retirado" and estado != "retirado":
            raise ErrorNegocio("Ese pedido ya fue retirado.", 409)
        cambio = v["actual"] != estado
        if cambio:
            c.execute("INSERT INTO tienda_pedidos (venta_id, empresa_id, estado, actualizado) VALUES (?,?,?,?) "
                      "ON CONFLICT (venta_id) DO UPDATE SET estado = excluded.estado, actualizado = excluded.actualizado", (venta_id, empresa_id, estado, ahora_iso()))
            auditar(c, empresa_id, usuario, "pedido_web.estado", "venta", venta_id, {"numero": v["numero"], "de": v["actual"], "a": estado}, ip)
    if cambio and estado == "listo":
        _avisar(notificaciones.pedido_listo, empresa_id, venta_id)
    return {"ok": True, "id": venta_id, "numero": v["numero"], "estado": estado, "estado_texto": ESTADOS[estado]}


def anular_pedido(empresa_id: int, usuario: dict, venta_id: int, motivo: str, ip: str = "") -> dict:
    """Cancela el pedido: anula la venta y las unidades vuelven al inventario."""
    with lectura() as c:
        v = c.execute(f"SELECT COALESCE(t.estado, 'por_preparar') actual FROM erp_ventas v LEFT JOIN tienda_pedidos t ON t.venta_id = v.id WHERE v.id = ? AND {_DE_LA_TIENDA}",
                      (venta_id, empresa_id, VENDEDOR_TIENDA)).fetchone()
    if v is None:
        raise ErrorNegocio("Pedido no encontrado.", 404)
    if v["actual"] == "retirado":
        raise ErrorNegocio("Ese pedido ya fue retirado. Si el cliente lo devuelve, anula la venta desde «Ventas».", 409)
    erp.anular_venta(empresa_id, usuario, venta_id, motivo, ip)
    _avisar(notificaciones.pedido_anulado, empresa_id, venta_id)
    return {"ok": True, "id": venta_id, "estado": "anulado", "estado_texto": ESTADOS["anulado"]}
