"""
Asistente interno: un chat dentro del panel ERP, solo para trabajadores con sesión iniciada.

Qué hace
  - Consulta: stock y precio de un producto, resumen del día, alertas, más vendidos y estado de la caja.
  - Ayuda: explica cómo hacer las tareas del sistema, paso a paso.
  - Acciones: ajustar stock, registrar una entrada, vender, abrir y cerrar la caja.
    Antes de cambiar algo siempre muestra un resumen y espera la confirmación del trabajador.

Seguridad (la misma que el resto del panel)
  - Cada respuesta se limita a lo que el rol del trabajador ya puede ver o hacer en el ERP: sin el permiso, no hay dato ni acción.
  - Solo ve y modifica datos de su propia empresa.
  - Las acciones se ejecutan con las mismas funciones del ERP (stock, ventas, caja), así que dejan movimientos y auditoría a nombre del trabajador.
  - Una acción pendiente es de una sola persona, vence a los 5 minutos y se vuelve a revisar el permiso al confirmarla.
  - No usa servicios externos ni inteligencia artificial de terceros: reconoce frases en español con reglas simples.
"""
import difflib
import re
import secrets
import threading
import time

import base
import erp
from base import ErrorNegocio, plegar

VIGENCIA_SEG = 300
MAX_PENDIENTES = 500
_PENDIENTES = {}                 # token -> {uid, emp, accion, datos, vence}
_LOCK = threading.Lock()

_PALABRAS_VACIAS = set(
    "cuanto cuantos cuanta cuantas queda quedan stock precio precios cuesta cuestan vale valen hay tienes tenemos tiene de del la el los las "
    "un una unos unas unidad unidades que cual cuales es son me dices dime dame muestrame muestra busca buscar producto productos por favor "
    "en bodega inventario disponible disponibles ver quiero necesito saber si y o a para con lo al se tengo puedes puedo podria podrias agregar agrega sumar ingresar ajustar abrir cerrar vender vende "
    "hacer registrar mostrar mostrarme gustaria".split())

_VOCABULARIO = sorted(set("""
    caja abrir abre abrimos cerrar cierra ajusta ajustar agrega agregar suma sumar ingresa ingresar vende vender vendi venta ventas stock precio
    agotado agotados agotada resumen vendidos vendido alertas alerta como donde ayuda reporte reportes exportar excel compra compras proveedor
    inventario producto productos trabajador trabajadores usuario usuarios cuanto queda quedan contrasena hola buenas descargar imprimir
    efectivo debito credito transferencia unidades unidad""".split()))


def _corregir(t: str) -> str:
    """Corrige faltas de ortografía de las palabras del sistema («cajaa», «abrri»…). Los nombres de productos no se tocan."""
    salida = []
    for w in t.split():
        if len(w) >= 4 and w.isalpha() and w not in _VOCABULARIO:
            cerca = difflib.get_close_matches(w, _VOCABULARIO, n=1, cutoff=0.84)
            if cerca:
                w = cerca[0]
        salida.append(w)
    return " ".join(salida)


_SALUDOS = {"hola", "buenas", "buenos dias", "buenas tardes", "buenas noches", "hey", "ayuda", "ayudame", "que puedes hacer", "que haces", "menu", "opciones"}

_AYUDA = [
    (("excel de caja", "pdf de caja", "csv de caja", "exportar caja", "descargar caja", "cierre de caja en", "caja en excel", "caja en pdf", "caja en csv"), "caja.ver",
     "Para bajar una caja: en «Caja», en la lista de cierres anteriores, cada cierre tiene botones para descargarlo en Excel, CSV o PDF. Solo se puede descargar una caja ya cerrada."),
    (("reporte", "reportes", "exportar", "excel", "pdf", "csv", "informe", "descargar"), "reportes.ver",
     "Para un reporte: «Reportes», elige las fechas y toca «Generar reporte». Cada tabla se puede bajar en Excel, CSV o PDF. "
     "En «Inventario» y «Ventas» también hay botones para exportar la lista. Los indicadores se comparan con el período anterior de la misma duración."),
    (("vender", "venta", "boleta", "cobrar", "registrar una venta"), "ventas.crear",
     "Para registrar una venta: entra a «Ventas» → «Nueva venta», busca el producto y toca «Agregar» (o presiona Enter). "
     "Elige el método de pago y toca «Confirmar venta». La caja tiene que estar abierta. Al terminar puedes imprimir el comprobante."),
    (("anular venta", "anular una venta", "devolucion", "devolver", "me equivoque en una venta"), "ventas.anular",
     "Para anular una venta: «Ventas» → abre la venta con «Ver» → «Anular venta» e indica el motivo. El stock de los productos vuelve al inventario."),
    (("compra", "proveedor", "comprar mercaderia", "llego mercaderia", "recibir mercaderia"), "compras.gestionar",
     "Para registrar una compra a un proveedor: «Compras» → «+ Nueva compra», elige el proveedor, agrega los productos con cantidad y costo, y toca «Registrar compra». "
     "El stock sube solo. Si el proveedor no existe, créalo antes con «+ Nuevo proveedor»."),
    (("ajustar", "ajuste", "contar", "conteo", "stock real", "corregir stock"), "inventario.ajustar",
     "Para corregir el stock: «Inventario», busca el producto y usa «Ajuste» con la cantidad real que contaste. Pide un motivo y queda registrado quién lo hizo. "
     "También puedes escribirme, por ejemplo: «ajusta el stock de cera premium a 15»."),
    (("entrada", "ingresar stock", "sumar stock", "agregar stock"), "inventario.mover",
     "Para sumar unidades al inventario: «Inventario» → «Entrada» en el producto. Si viene de un proveedor, mejor usa «Compras», que además deja el costo. "
     "También puedes escribirme: «agrega 5 de shampoo neutro»."),
    (("abrir caja", "cerrar caja", "caja", "arqueo", "cierre"), "caja.operar",
     "Caja: en «Caja» usa «Abrir caja» con el dinero inicial al comenzar el día. Al terminar, cuenta el efectivo y toca «Cerrar caja» con el monto real; el sistema muestra si sobra o falta. "
     "También puedes escribirme: «abre la caja con 20000»."),
    (("producto nuevo", "crear producto", "nuevo producto", "agregar producto", "editar producto", "catalogo"), "catalogo.editar",
     "Para crear un producto: «Catálogo» → «+ Nuevo producto». Completa nombre, precio y, si quieres que el chatbot recomiende por auto, la «Compatibilidad vehicular». "
     "Para cambiar uno existente usa «Editar»."),
    (("trabajador", "trabajadores", "usuario", "usuarios", "empleado", "vendedor nuevo", "dar acceso", "crear cuenta"), "usuarios.gestionar",
     "Para agregar a un trabajador: «Usuarios» → «+ Nuevo usuario». Elige su rol (vendedor, atención…) y el sistema le crea una contraseña temporal que cambia al entrar. "
     "Solo lo puede hacer quien administra la empresa."),
    (("contrasena", "clave", "password", "cambiar mi clave"), None,
     "Para cambiar tu contraseña: toca tu nombre arriba a la derecha y elige «Cambiar contraseña»."),
]


_SECCION_DE = {   # permiso -> (sección del panel, texto del botón) para llevar al trabajador directo a donde se hace la tarea
    "ventas.crear": ("ventas", "Abrir Ventas"), "ventas.anular": ("ventas", "Abrir Ventas"), "compras.gestionar": ("compras", "Abrir Compras"),
    "inventario.ajustar": ("inventario", "Abrir Inventario"), "inventario.mover": ("inventario", "Abrir Inventario"),
    "caja.operar": ("caja", "Abrir Caja"), "caja.ver": ("caja", "Abrir Caja"), "reportes.ver": ("reportes", "Abrir Reportes"),
    "catalogo.editar": ("catalogo", "Abrir Catálogo"), "usuarios.gestionar": ("usuarios", "Abrir Usuarios"),
}

# ---------------------------------------------------------------- utilidades
def _pesos(n) -> str:
    return erp._pesos(int(n or 0))


def _tiene(c, permiso: str) -> bool:
    return permiso in c.perms


def _sin_permiso(accion: str) -> dict:
    return _r(f"Tu usuario no tiene permiso para {accion}. Si lo necesitas, pídeselo a quien administra tu empresa.")


def _r(texto: str, **extra) -> dict:
    d = {"respuesta": texto, "tarjetas": [], "opciones": [], "confirmar": None, "sugerencias": []}
    d.update(extra)
    return d


def _monto(texto: str):
    m = re.search(r"\$?\s*(\d[\d\.,]*)", texto or "")
    if not m:
        return None
    limpio = re.sub(r"[^\d]", "", m.group(1))
    return int(limpio) if limpio else None


def _sugerencias(c) -> list:
    s = []
    if _tiene(c, "inventario.ver"):
        s += ["¿Qué productos están agotados?"]
    if _tiene(c, "ventas.ver"):
        s += ["Resumen de hoy", "Más vendidos"]
    if _tiene(c, "caja.ver"):
        s += ["¿Cómo está la caja?"]
    s += ["¿Qué puedes hacer?"]
    return s[:5]


def _guardar(c, accion: str, datos: dict) -> str:
    token = secrets.token_urlsafe(12)
    ahora = time.time()
    with _LOCK:
        for k in [k for k, v in _PENDIENTES.items() if v["vence"] < ahora]:
            del _PENDIENTES[k]
        if len(_PENDIENTES) >= MAX_PENDIENTES:
            del _PENDIENTES[min(_PENDIENTES, key=lambda k: _PENDIENTES[k]["vence"])]
        for k in [k for k, v in _PENDIENTES.items() if v["uid"] == c.u["id"]]:     # una sola acción pendiente por persona
            del _PENDIENTES[k]
        _PENDIENTES[token] = {"uid": c.u["id"], "emp": c.emp, "accion": accion, "datos": datos, "vence": ahora + VIGENCIA_SEG}
    return token


def _pedir_confirmacion(c, accion: str, datos: dict, resumen: str) -> dict:
    token = _guardar(c, accion, datos)
    return _r(resumen, confirmar={"token": token, "resumen": resumen})


# ---------------------------------------------------------------- productos
def _buscar(c, texto: str) -> list:
    t = (texto or "").strip()
    m = re.fullmatch(r"#(\d+)", t)
    if m:
        try:
            p = erp.obtener_producto(c.emp, int(m.group(1)))
        except ErrorNegocio:
            return []
        return [p] if p.get("estado") == "activo" else []
    return erp.buscar_para_venta(c.emp, t, limite=8)


def _elegir(c, texto: str, mensaje_plegado: str, span: tuple, accion_txt: str):
    """Devuelve (producto, None) si hay uno solo, o (None, respuesta) con las opciones o el error."""
    texto = (texto or "").strip(" .,:;?!«»\"'")
    if not texto:
        return None, _r(f"¿De qué producto? Escríbelo así: «{accion_txt}».")
    encontrados = _buscar(c, texto)
    if not encontrados:
        return None, _r(f"No encontré ningún producto que coincida con «{texto}». Prueba con otra palabra, por ejemplo la marca o el tipo.")
    exactos = [p for p in encontrados if plegar(p["nombre"]) == plegar(texto)]
    if len(exactos) == 1:
        return exactos[0], None
    if len(encontrados) == 1:
        return encontrados[0], None
    opciones = []
    for p in encontrados[:6]:
        nuevo = mensaje_plegado[:span[0]] + f"#{p['id']}" + mensaje_plegado[span[1]:]
        opciones.append({"texto": f"{p['nombre']} — {_pesos(p['precio'])}", "mensaje": nuevo, "etiqueta": p["nombre"]})
    cuantos = f"{len(encontrados)} productos" if len(encontrados) < 8 else "varios productos"
    return None, _r(f"Encontré {cuantos} con ese nombre. ¿Cuál de estos?", opciones=opciones)


def _stock_txt(p) -> str:
    if not p.get("stock_inicializado"):
        return "stock sin inicializar"
    n = p["stock"]
    if n == 0:
        return "agotado"
    return f"{n} unidad(es)" + (" (stock bajo)" if p.get("estado_stock") == "bajo" else "")


def _tarjeta(c, p) -> dict:
    det = [_pesos(p["precio"])]
    if _tiene(c, "inventario.ver"):
        det.append(_stock_txt(p))
        if p.get("ubicacion"):
            det.append("ubicación " + p["ubicacion"])
    return {"nombre": p["nombre"], "detalle": " · ".join(det)}


def _coincide(p, palabras) -> bool:
    """Evita respuestas sin sentido: cada palabra buscada debe empezar alguna palabra del nombre, la marca, la categoría o el código."""
    propias = re.findall(r"[a-z0-9]+", plegar(" ".join(str(p.get(k) or "") for k in ("nombre", "marca", "categoria", "codigo"))))
    return all(any(x.startswith(w) for x in propias) for w in palabras)


def _consulta_producto(c, texto: str):
    if not (_tiene(c, "catalogo.ver") or _tiene(c, "inventario.ver")):
        return _sin_permiso("consultar productos")
    palabras = [w for w in re.findall(r"[a-z0-9#]+", texto) if w not in _PALABRAS_VACIAS]
    if not palabras:
        return None
    encontrados = _buscar(c, " ".join(palabras))
    if not texto.startswith("#"):
        encontrados = [p for p in encontrados if _coincide(p, palabras)]
    if not encontrados:
        return None
    if len(encontrados) == 1:
        p = encontrados[0]
        return _r(f"{p['nombre']}: {_pesos(p['precio'])}" + (f", {_stock_txt(p)}." if _tiene(c, "inventario.ver") else "."), tarjetas=[_tarjeta(c, p)])
    return _r(f"Encontré {len(encontrados)} productos:", tarjetas=[_tarjeta(c, p) for p in encontrados[:8]])


# ---------------------------------------------------------------- consultas del negocio
def _resumen(c):
    if not _tiene(c, "ventas.ver"):
        return _sin_permiso("ver las ventas")
    hoy = base.hoy()
    r = erp.listar_ventas(c.emp, {"desde": hoy, "hasta": hoy, "estado": "completada", "por_pagina": 200})
    total = sum(v["total"] for v in r["items"])
    partes = [f"Hoy llevas {r['total']} venta(s) por {_pesos(total)}."]
    if r["total"] > 200:
        partes[0] = f"Hoy llevas {r['total']} ventas (el monto cubre las últimas 200)."
    if _tiene(c, "caja.ver"):
        partes.append("La caja está " + ("abierta." if erp.caja_actual(c.emp)["abierta"] else "cerrada."))
    if _tiene(c, "inventario.ver"):
        a = erp.alertas_stock(c.emp)
        if a["agotados"] or a["bajos"]:
            partes.append(f"Alertas de stock: {len(a['agotados'])} agotado(s) y {len(a['bajos'])} con stock bajo.")
        else:
            partes.append("No hay alertas de stock.")
    return _r(" ".join(partes))


def _alertas(c):
    if not _tiene(c, "inventario.ver"):
        return _sin_permiso("ver el inventario")
    a = erp.alertas_stock(c.emp)
    if not (a["agotados"] or a["bajos"]):
        return _r("Todo en orden: no hay productos agotados ni con stock bajo.")
    tarjetas = [{"nombre": p["nombre"], "detalle": "agotado"} for p in a["agotados"][:8]]
    tarjetas += [{"nombre": p["nombre"], "detalle": f"quedan {p['stock']} (mínimo {p['stock_minimo']})"} for p in a["bajos"][:8]]
    extra = f" Hay {a['sin_inicializar']} producto(s) con el stock sin inicializar." if a["sin_inicializar"] else ""
    return _r(f"{len(a['agotados'])} agotado(s) y {len(a['bajos'])} con stock bajo.{extra}", tarjetas=tarjetas)


def _mas_vendidos(c):
    if not _tiene(c, "ventas.ver"):
        return _sin_permiso("ver las ventas")
    import reportes
    from datetime import timedelta
    hoy = base.hoy()
    desde = (base.ahora().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=6)).strftime("%Y-%m-%d")
    rep = reportes.generar([c.emp], {"desde": desde, "hasta": hoy, "granularidad": "dia"}, {"ventas"})
    top = (rep.get("ventas") or {}).get("mas_vendidos") or []
    if not top:
        return _r("En los últimos 7 días no hay ventas registradas.")
    tarjetas = [{"nombre": t.get("nombre") or "—", "detalle": f"{t.get('unidades', 0)} unidad(es)"} for t in top[:5]]
    return _r("Los más vendidos de los últimos 7 días:", tarjetas=tarjetas)


def _caja(c):
    if not _tiene(c, "caja.ver"):
        return _sin_permiso("ver la caja")
    x = erp.caja_actual(c.emp)
    if not x["abierta"]:
        return _r("La caja está cerrada." + (" Puedes decirme «abre la caja con 20000»." if _tiene(c, "caja.operar") else ""))
    caja, tot = x["caja"], x["totales"]
    esperado = tot.get("saldo_esperado")
    txt = f"La caja está abierta desde {str(caja['apertura'])[11:16]}, la abrió {caja['abierta_por']} con {_pesos(caja['monto_inicial'])}."
    if esperado is not None:
        txt += f" Efectivo esperado en caja: {_pesos(esperado)}."
    return _r(txt)


def _ayuda(c, texto: str):
    for claves, permiso, respuesta in _AYUDA:
        if any(k in texto for k in claves):
            if permiso is not None and not _tiene(c, permiso):
                return _r(respuesta + "\n(Ojo: tu usuario hoy no tiene permiso para hacerlo; si lo necesitas, pídeselo a quien administra tu empresa.)")
            sec = _SECCION_DE.get(permiso)
            return _r(respuesta, ir={"seccion": sec[0], "etiqueta": sec[1]} if sec else None)
    return None


def _menu(c) -> list:
    """Las opciones de inicio: lo que más se usa, solo lo que el rol puede hacer."""
    m = []
    if _tiene(c, "ventas.ver"):
        m.append("Resumen de hoy")
    if _tiene(c, "catalogo.ver") or _tiene(c, "inventario.ver"):
        m.append("Consultar un producto")
    if _tiene(c, "ventas.crear"):
        m.append("Registrar una venta")
    if _tiene(c, "inventario.mover") or _tiene(c, "inventario.ajustar"):
        m.append("Sumar o ajustar stock")
    if _tiene(c, "inventario.ver"):
        m.append("Qué está agotado")
    if _tiene(c, "caja.ver"):
        m.append("Cómo está la caja")
    if _tiene(c, "ventas.ver"):
        m.append("Más vendidos")
    m.append("Ayuda: cómo hacer algo")
    return m


def _presentacion(c):
    nombre = str(c.u.get("nombre") or "").strip().split(" ")[0]
    saludo = f"¡Hola, {nombre}!" if nombre else "¡Hola!"
    return _r(f"{saludo} Soy tu asistente. ¿Qué quieres hacer hoy? Elige una opción o escríbeme lo que necesitas.", sugerencias=_menu(c))


def _guia(c, t: str):
    """Respuestas a las opciones del inicio que necesitan más datos: explican qué escribir."""
    if t == "consultar un producto":
        if not (_tiene(c, "catalogo.ver") or _tiene(c, "inventario.ver")):
            return _sin_permiso("consultar productos")
        return _r("Dime el nombre del producto y te cuento su precio y stock. Por ejemplo: «cera premium» o «¿cuánto queda de shampoo?».")
    if t == "registrar una venta":
        if not _tiene(c, "ventas.crear"):
            return _sin_permiso("registrar ventas")
        return _r("Dime qué vendes y cuántas unidades. Por ejemplo: «vende 2 microfibra en efectivo». Te muestro el resumen y la registro cuando confirmes. "
                  "Para varias cosas a la vez, usa «Ventas» → «Nueva venta». Recuerda que la caja tiene que estar abierta.")
    if t == "sumar o ajustar stock":
        if not (_tiene(c, "inventario.mover") or _tiene(c, "inventario.ajustar")):
            return _sin_permiso("modificar el stock")
        return _r("Para sumar unidades escribe, por ejemplo: «agrega 5 de shampoo neutro». Para dejar el stock en la cantidad real que contaste: «ajusta el stock de cera premium a 15». "
                  "Antes de cambiar algo te pido confirmación.")
    if t.startswith("ayuda: como hacer algo"):
        return _r("¿Sobre qué necesitas ayuda? Elige un tema o escríbeme tu duda.",
                  sugerencias=["¿Cómo registro una compra?", "¿Cómo anulo una venta?", "¿Cómo cierro la caja?", "¿Cómo exporto un reporte?", "¿Cómo agrego un trabajador?"])
    return None


# ---------------------------------------------------------------- acciones (siempre con confirmación)
def _a_ajuste(c, m, t):
    if not _tiene(c, "inventario.ajustar"):
        return _sin_permiso("ajustar el stock")
    p, resp = _elegir(c, m.group("prod"), t, m.span("prod"), "ajusta el stock de cera premium a 15")
    if resp:
        return resp
    nuevo = int(m.group("n"))
    actual = _stock_txt(p) if p["stock_inicializado"] else "sin inicializar"
    resumen = f"Voy a ajustar el stock de «{p['nombre']}»: de {actual} a {nuevo} unidad(es). Motivo: ajuste pedido en el asistente. ¿Confirmas?"
    return _pedir_confirmacion(c, "ajuste", {"pid": p["id"], "nombre": p["nombre"], "stock": nuevo}, resumen)


def _a_entrada(c, m, t):
    if not _tiene(c, "inventario.mover"):
        return _sin_permiso("registrar entradas de stock")
    p, resp = _elegir(c, m.group("prod"), t, m.span("prod"), "agrega 5 de shampoo neutro")
    if resp:
        return resp
    n = int(m.group("n"))
    resumen = f"Voy a sumar {n} unidad(es) a «{p['nombre']}»" + (f" (hoy: {_stock_txt(p)})" if p["stock_inicializado"] else "") + ". ¿Confirmas?"
    return _pedir_confirmacion(c, "entrada", {"pid": p["id"], "nombre": p["nombre"], "cantidad": n}, resumen)


def _a_venta(c, m, t):
    if not _tiene(c, "ventas.crear"):
        return _sin_permiso("registrar ventas")
    p, resp = _elegir(c, m.group("prod"), t, m.span("prod"), "vende 2 microfibra en efectivo")
    if resp:
        return resp
    n = int(m.group("n"))
    pago = m.group("pago") or "efectivo"
    if not p["stock_inicializado"]:
        return _r(f"El stock de «{p['nombre']}» aún no está inicializado: primero registra una entrada o un ajuste.")
    if p["stock"] < n:
        return _r(f"No alcanza: de «{p['nombre']}» quedan {p['stock']} y quieres vender {n}.")
    total = p["precio"] * n
    resumen = f"Voy a registrar una venta: {n} × «{p['nombre']}» a {_pesos(p['precio'])} = {_pesos(total)}, pago en {pago}. ¿Confirmas?"
    return _pedir_confirmacion(c, "venta", {"pid": p["id"], "nombre": p["nombre"], "cantidad": n, "pago": pago}, resumen)


def _a_abrir_caja(c, t):
    if not _tiene(c, "caja.operar"):
        return _sin_permiso("abrir la caja")
    if erp.caja_actual(c.emp)["abierta"]:
        return _r("La caja ya está abierta.")
    resto = t.split("caja", 1)[1] if "caja" in t else ""
    monto = _monto(resto)
    if monto is None:
        return _r("¿Con cuánto dinero abres la caja? Escríbelo así: «abre la caja con 20000».")
    return _pedir_confirmacion(c, "abrir_caja", {"monto": monto}, f"Voy a abrir la caja con {_pesos(monto)}. ¿Confirmas?")


def _a_cerrar_caja(c, t):
    if not _tiene(c, "caja.operar"):
        return _sin_permiso("cerrar la caja")
    x = erp.caja_actual(c.emp)
    if not x["abierta"]:
        return _r("La caja ya está cerrada.")
    resto = t.split("caja", 1)[1] if "caja" in t else ""
    monto = _monto(resto)
    if monto is None:
        return _r("Cuenta el efectivo y dime el monto real: «cierra la caja con 85000».")
    return _pedir_confirmacion(c, "cerrar_caja", {"monto": monto}, f"Voy a cerrar la caja con un efectivo contado de {_pesos(monto)}. ¿Confirmas?")


_RE_AJUSTE = re.compile(r"\b(?:ajusta|ajustar|fija|fijar|deja|dejar|cambia|cambiar|pon|poner)\b(?:\s+el)?(?:\s+stock)?(?:\s+de(?:l)?)?\s+(?P<prod>.+?)\s+(?:a|en)\s+(?P<n>\d+)\s*(?:unidades?)?\s*$")
_RE_ENTRADA = re.compile(r"\b(?:agrega|agregar|suma|sumar|ingresa|ingresar|anade|anadir|llegaron|llego|recibi|recibimos)\b\s+(?P<n>\d+)\s+(?:unidades?\s+)?(?:de\s+)?(?P<prod>.+?)\s*$")
_RE_VENTA = re.compile(r"\b(?:vende|vender|vendi|vendimos|venta\s+de|registra\s+(?:una\s+)?venta\s+de)\b\s+(?P<n>\d+)\s+(?:unidades?\s+)?(?:de\s+)?(?P<prod>.+?)(?:\s+(?:en|con|por)\s+(?P<pago>efectivo|debito|credito|transferencia))?\s*$")


# ---------------------------------------------------------------- entrada principal
def responder(c, mensaje: str) -> dict:
    """Responde a un mensaje del trabajador. `c` es el contexto del panel (usuario, empresa y permisos)."""
    original = str(mensaje or "").strip()
    if not original:
        return _r("Escribe tu consulta, por ejemplo: «¿cuánto queda de cera?».", sugerencias=_sugerencias(c))
    if len(original) > 300:
        return _r("El mensaje es muy largo. Escríbelo más corto, por favor.")
    t = _corregir(re.sub(r"\s+", " ", plegar(original)).strip(" ¿?¡!."))

    if t in _SALUDOS or t.startswith(("hola", "buenas", "buenos")) and len(t.split()) <= 3:
        return _presentacion(c)

    g = _guia(c, t)
    if g:
        return g
    if re.search(r"\b(?:gracias|muchas gracias|vale|listo|perfecto|genial|ok|okey|chao|adios|hasta luego)\b", t) and len(t.split()) <= 4:
        return _r("¡De nada! Aquí estoy para lo que necesites.", sugerencias=_menu(c)[:4])
    if re.search(r"\b(?:no puedes|no sabes|por que no|no lo haces|no pudiste|no funciona)\b", t) and len(t.split()) <= 6:
        return _r("Hay cosas que prefiero no hacer por ti, como crear usuarios, anular ventas o cambiar contraseñas: se hacen en su pantalla del panel y yo te explico los pasos. "
                  "Lo que sí hago desde aquí: consultar, ajustar stock, sumar unidades, vender y abrir o cerrar la caja, siempre con tu confirmación.", sugerencias=_menu(c))
    if re.search(r"\b(?:generar|genera|hacer|haz|sacar|saca|crear|dame|quiero|necesito)\b.*\b(?:reporte|informe)\b", t) and _tiene(c, "reportes.ver"):
        return _r("Los reportes completos (con fechas, gráficos y descargas) se generan en la pantalla «Reportes». Desde aquí te puedo adelantar lo básico:",
                  ir={"seccion": "reportes", "etiqueta": "Abrir Reportes"}, sugerencias=[x for x in ("Resumen de hoy", "Más vendidos", "Qué está agotado") if x in _menu(c)])

    # Acciones
    if re.search(r"\babr(?:e|ir|o)\b.*\bcaja\b", t):
        return _a_abrir_caja(c, t)
    if re.search(r"\bcierr(?:a|ar|o)\b.*\bcaja\b", t):
        return _a_cerrar_caja(c, t)
    for patron, fn in ((_RE_VENTA, _a_venta), (_RE_AJUSTE, _a_ajuste), (_RE_ENTRADA, _a_entrada)):
        m = patron.search(t)
        if m:
            return fn(c, m, t)

    if re.search(r"\bcomo (?:esta|va|anda|quedo)\b.*\bcaja\b|\bcaja\b.*\b(?:abierta|cerrada)\b|\bestado de (?:la )?caja\b", t):
        return _caja(c)

    # Ayuda de uso («cómo…», «quiero…», exportar, trabajadores…)
    if re.search(r"\b(?:como|donde|que hago|ayuda|pasos|quiero|necesito|puedo|puedes|podria|se puede|me ayudas)\b|\b(?:excel|pdf|csv|exportar|descargar|trabajador(?:es)?|usuarios?)\b", t):
        r = _ayuda(c, t)
        if r:
            return r

    # Consultas del negocio
    if re.search(r"\bmas vendid|\btop\b|\bvendemos mas\b", t):
        return _mas_vendidos(c)
    if re.search(r"\bagotad|\bstock bajo\b|\bpoco stock\b|\balertas?\b|\bque falta\b|\bfaltan\b|\bpor reponer\b", t):
        return _alertas(c)
    if re.search(r"\bresumen\b|\bcomo vamos\b|\bcomo va\b|\bventas? de hoy\b|\bcuanto (?:vendimos|vendi|llevamos)\b|\bvendido hoy\b", t):
        return _resumen(c)
    if re.search(r"\bcaja\b", t) and len(t.split()) <= 4 and not re.search(r"\bcomo\b", t):
        return _caja(c)

    r = _consulta_producto(c, t)
    if r:
        return r
    r = _ayuda(c, t)
    if r:
        return r
    return _r("No entendí bien. Puedo consultar un producto («¿cuánto queda de cera?»), darte el resumen del día, explicarte cómo hacer algo en el sistema o hacer un ajuste, una entrada o una venta con tu confirmación.",
              sugerencias=_sugerencias(c))


def confirmar(c, token: str, aceptar: bool) -> dict:
    """Ejecuta (o descarta) la acción pendiente. Solo la puede confirmar quien la pidió, dentro de su vigencia."""
    with _LOCK:
        p = _PENDIENTES.pop(str(token or ""), None)
    if p is None or p["vence"] < time.time() or p["uid"] != c.u["id"] or p["emp"] != c.emp:
        return _r("Esa acción ya venció o no existe. Vuelve a pedírmela si todavía la necesitas.")
    if not aceptar:
        return _r("Listo, no hice ningún cambio.")
    d, a = p["datos"], p["accion"]
    try:
        if a == "ajuste":
            if not _tiene(c, "inventario.ajustar"):
                return _sin_permiso("ajustar el stock")
            r = erp.ajustar_stock(c.emp, c.u, d["pid"], d["stock"], "Ajuste pedido desde el asistente interno", c.ip)
            return _r(f"Hecho: «{d['nombre']}» ahora tiene {r['stock']} unidad(es).")
        if a == "entrada":
            if not _tiene(c, "inventario.mover"):
                return _sin_permiso("registrar entradas de stock")
            r = erp.registrar_entrada(c.emp, c.u, d["pid"], d["cantidad"], "Entrada pedida desde el asistente interno", c.ip)
            return _r(f"Hecho: sumé {d['cantidad']} a «{d['nombre']}». Ahora hay {r['stock']} unidad(es).")
        if a == "venta":
            if not _tiene(c, "ventas.crear"):
                return _sin_permiso("registrar ventas")
            v = erp.crear_venta(c.emp, c.u, {"metodo_pago": d["pago"], "items": [{"producto_id": d["pid"], "cantidad": d["cantidad"]}]}, c.perms, c.ip)
            return _r(f"Venta N° {v.get('numero', '')} registrada por {_pesos(v.get('total', 0))}. Descontó {d['cantidad']} de «{d['nombre']}» del stock.")
        if a == "abrir_caja":
            if not _tiene(c, "caja.operar"):
                return _sin_permiso("abrir la caja")
            erp.abrir_caja(c.emp, c.u, d["monto"], "Abierta desde el asistente interno", c.ip)
            return _r(f"Caja abierta con {_pesos(d['monto'])}.")
        if a == "cerrar_caja":
            if not _tiene(c, "caja.operar"):
                return _sin_permiso("cerrar la caja")
            erp.cerrar_caja(c.emp, c.u, d["monto"], "Cerrada desde el asistente interno", c.ip)
            return _r(f"Caja cerrada con {_pesos(d['monto'])} contados. Puedes ver la diferencia en «Caja».")
    except ErrorNegocio as e:
        return _r("No pude hacerlo: " + e.mensaje)
    return _r("No reconocí esa acción.")
