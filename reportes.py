"""
Reportes avanzados y exportación (CSV, Excel y PDF).

  generar(empresa_ids, filtros, secciones)  -> datos para las tablas y gráficos del panel
  tablas(reporte)                          -> las mismas cifras como tablas planas (para exportar)
  exportar_tabla(...) / exportar_caja(...) -> archivos descargables

Los montos están en pesos chilenos (CLP) y las fechas en hora de Chile.
'secciones' limita lo que se calcula según los permisos del usuario (ventas, caja, inventario, chatbot, derivaciones):
si el usuario no tiene permiso para una sección, esa sección ni siquiera se consulta.
"""
import csv
import io
from datetime import datetime, timedelta

import base
import db
import derivaciones
import erp
from base import ErrorNegocio, entero, fila_a_dict, filas_a_dicts, lectura

SECCIONES = ("ventas", "caja", "inventario", "chatbot", "derivaciones")
GRANULARIDADES = {"dia": "substr({c},1,10)", "semana": None, "mes": "substr({c},1,7)"}


def _clave_gran(gran: str, columna: str) -> str:
    """Expresión SQL que agrupa por día, semana o mes (la semana depende del motor de base de datos)."""
    if gran == "semana":
        return db.sql_semana(columna)
    return GRANULARIDADES[gran].format(c=columna)
COLUMNAS_CLP = ("$", "precio", "total", "monto", "valor", "saldo", "ingreso", "egreso", "diferencia", "subtotal", "descuento", "ticket")
MAX_FILAS_EXPORTAR = 20000


def _periodo(filtros: dict):
    """Período consultado. Sin fechas: últimos 30 días hasta hoy. Con solo «Hasta»: los 30 días que terminan ese día."""
    d, h = base.rango_fechas(filtros.get("desde"), filtros.get("hasta"))
    hasta = h or base.hoy()
    desde = d or (datetime.strptime(hasta, "%Y-%m-%d") - timedelta(days=29)).strftime("%Y-%m-%d")
    if (datetime.strptime(hasta, "%Y-%m-%d") - datetime.strptime(desde, "%Y-%m-%d")).days > 800:
        raise ErrorNegocio("El período no puede superar 800 días.")
    return desde, hasta


def _en(ids: list):
    return "(" + ",".join("?" * len(ids)) + ")", list(ids)


def generar(empresa_ids: list, filtros: dict, secciones, detallado: bool = False) -> dict:
    """Calcula los reportes. 'empresa_ids' es la lista de empresas a incluir (una, salvo el administrador general que puede ver todas)."""
    if not empresa_ids:
        raise ErrorNegocio("Selecciona una empresa.")
    desde, hasta = _periodo(filtros)
    gran = str(filtros.get("granularidad") or "dia")
    if gran not in GRANULARIDADES:
        raise ErrorNegocio("Agrupación no válida (día, semana o mes).")
    metodo = str(filtros.get("metodo_pago") or "").strip()
    if metodo and metodo not in erp.METODOS_PAGO:
        raise ErrorNegocio("Método de pago no válido.")
    producto_id = entero(filtros["producto_id"], "Producto", 1, 10 ** 12) if str(filtros.get("producto_id") or "").strip() else None
    vendedor_id = entero(filtros["vendedor_id"], "Vendedor", 1, 10 ** 12) if str(filtros.get("vendedor_id") or "").strip() else None
    categoria = str(filtros.get("categoria") or "").strip()[:80]
    canal = str(filtros.get("canal") or "").strip()
    if canal and canal not in derivaciones.CANALES:
        raise ErrorNegocio("Canal no válido.")
    ctx = {"ids": list(empresa_ids), "desde": desde, "hasta": hasta, "gran": gran, "metodo": metodo, "producto_id": producto_id,
           "vendedor_id": vendedor_id, "categoria": categoria, "canal": canal, "detallado": bool(detallado)}
    salida = {"periodo": {"desde": desde, "hasta": hasta, "granularidad": gran}, "empresas": list(empresa_ids), "moneda": "CLP"}
    with lectura() as c:
        for s in SECCIONES:
            if s in secciones:
                salida[s] = globals()["_" + s](c, ctx)
    return salida


# ---------------------------------------------------------------- ventas
def _ventas(c, x) -> dict:
    marcas, ids = _en(x["ids"])
    donde = [f"v.empresa_id IN {marcas}", "substr(v.creada,1,10) >= ?", "substr(v.creada,1,10) <= ?"]
    params = ids + [x["desde"], x["hasta"]]
    if x["metodo"]:
        donde.append("v.metodo_pago = ?")
        params.append(x["metodo"])
    if x["vendedor_id"]:
        donde.append("v.vendedor_id = ?")
        params.append(x["vendedor_id"])
    por_linea = bool(x["producto_id"] or x["categoria"])      # con filtro de producto o categoría se suman las líneas (montos brutos)
    join = " JOIN erp_venta_items i ON i.venta_id = v.id" if por_linea else ""
    if x["producto_id"]:
        donde.append("i.producto_id = ?")
        params.append(x["producto_id"])
    if x["categoria"]:
        donde.append("i.categoria = ? COLLATE NOCASE" if x["categoria"] != "__sin__" else "i.categoria = ''")
        if x["categoria"] != "__sin__":
            params.append(x["categoria"])
    monto = "SUM(i.subtotal)" if por_linea else "SUM(v.total)"
    base_sql = f"FROM erp_ventas v{join} WHERE " + " AND ".join(donde)
    comp = base_sql + " AND v.estado = 'completada'"

    clave = _clave_gran(x["gran"], "v.creada")
    serie = filas_a_dicts(c.execute(f"SELECT {clave} periodo, COUNT(DISTINCT v.id) ventas, COALESCE({monto},0) monto " + comp + " GROUP BY 1 ORDER BY 1", params))
    tot = c.execute(f"SELECT COUNT(DISTINCT v.id) n, COALESCE({monto},0) monto " + comp, params).fetchone()
    unid = c.execute("SELECT COALESCE(SUM(i.cantidad),0) FROM erp_ventas v JOIN erp_venta_items i ON i.venta_id = v.id WHERE " + " AND ".join(donde) +
                     " AND v.estado = 'completada'", params).fetchone()[0]
    anul = c.execute(f"SELECT COUNT(DISTINCT v.id) n, COALESCE({monto},0) monto " + base_sql + " AND v.estado = 'anulada'", params).fetchone()
    por_metodo = filas_a_dicts(c.execute(f"SELECT v.metodo_pago metodo, COUNT(DISTINCT v.id) ventas, COALESCE({monto},0) monto " + comp + " GROUP BY 1 ORDER BY 3 DESC", params))
    por_vendedor = filas_a_dicts(c.execute(f"SELECT v.vendedor vendedor, COUNT(DISTINCT v.id) ventas, COALESCE({monto},0) monto " + comp + " GROUP BY 1 ORDER BY 3 DESC", params))

    # productos más y menos vendidos (siempre a nivel de línea; respeta período, vendedor, método y categoría)
    d2 = [f"v.empresa_id IN {marcas}", "v.estado='completada'", "substr(v.creada,1,10) >= ?", "substr(v.creada,1,10) <= ?"]
    p2 = ids + [x["desde"], x["hasta"]]
    if x["metodo"]:
        d2.append("v.metodo_pago = ?")
        p2.append(x["metodo"])
    if x["vendedor_id"]:
        d2.append("v.vendedor_id = ?")
        p2.append(x["vendedor_id"])
    top = filas_a_dicts(c.execute(
        "SELECT i.producto_id, i.codigo, i.nombre, SUM(i.cantidad) unidades, SUM(i.subtotal) monto FROM erp_venta_items i JOIN erp_ventas v ON v.id=i.venta_id "
        "WHERE " + " AND ".join(d2) + (" AND i.categoria = ? COLLATE NOCASE" if x["categoria"] and x["categoria"] != "__sin__" else "") +
        " GROUP BY i.producto_id, i.codigo, i.nombre ORDER BY unidades DESC, monto DESC LIMIT 10", p2 + ([x["categoria"]] if x["categoria"] and x["categoria"] != "__sin__" else [])))
    cat_sql = " AND p.categoria = ? COLLATE NOCASE" if x["categoria"] and x["categoria"] != "__sin__" else (" AND p.categoria = ''" if x["categoria"] == "__sin__" else "")
    cat_par = [x["categoria"]] if x["categoria"] and x["categoria"] != "__sin__" else []
    menos = filas_a_dicts(c.execute(
        f"SELECT p.id producto_id, p.codigo, p.nombre, COALESCE(SUM(CASE WHEN {' AND '.join(d2)} THEN i.cantidad END),0) unidades, "
        f"COALESCE(SUM(CASE WHEN {' AND '.join(d2)} THEN i.subtotal END),0) monto "
        f"FROM erp_productos p LEFT JOIN erp_venta_items i ON i.producto_id = p.id LEFT JOIN erp_ventas v ON v.id = i.venta_id "
        f"WHERE p.empresa_id IN {marcas} AND p.estado='activo'{cat_sql} GROUP BY p.id ORDER BY unidades ASC, p.nombre COLLATE NOCASE LIMIT 10",
        p2 + p2 + ids + cat_par))
    n, m = tot["n"], tot["monto"]
    # comparación con el período inmediatamente anterior, del mismo largo y con los mismos filtros
    d0, h0 = datetime.strptime(x["desde"], "%Y-%m-%d"), datetime.strptime(x["hasta"], "%Y-%m-%d")
    dias = (h0 - d0).days + 1
    ant_h = d0 - timedelta(days=1)
    ant_d = ant_h - timedelta(days=dias - 1)
    p_ant = list(params)
    p_ant[len(ids)], p_ant[len(ids) + 1] = ant_d.strftime("%Y-%m-%d"), ant_h.strftime("%Y-%m-%d")
    tot_a = c.execute(f"SELECT COUNT(DISTINCT v.id) n, COALESCE({monto},0) monto " + comp, p_ant).fetchone()
    unid_a = c.execute("SELECT COALESCE(SUM(i.cantidad),0) FROM erp_ventas v JOIN erp_venta_items i ON i.venta_id = v.id WHERE " + " AND ".join(donde) +
                       " AND v.estado = 'completada'", p_ant).fetchone()[0]
    anterior = {"desde": ant_d.strftime("%Y-%m-%d"), "hasta": ant_h.strftime("%Y-%m-%d"), "ventas": tot_a["n"], "monto": tot_a["monto"],
                "ticket_promedio": (tot_a["monto"] // tot_a["n"]) if tot_a["n"] else 0, "unidades": unid_a}
    return {
        "resumen": {"ventas": n, "monto": m, "ticket_promedio": (m // n) if n else 0, "unidades": unid, "anuladas": anul["n"], "monto_anulado": anul["monto"],
                    "montos_brutos_por_linea": por_linea, "anterior": anterior},
        "serie": serie, "por_metodo": por_metodo, "por_vendedor": por_vendedor, "mas_vendidos": top, "menos_vendidos": menos,
    }


# ---------------------------------------------------------------- caja
def _caja(c, x) -> dict:
    marcas, ids = _en(x["ids"])
    clave = _clave_gran(x["gran"], "m.creado")
    params = ids + [x["desde"], x["hasta"]]
    cond = f"m.empresa_id IN {marcas} AND substr(m.creado,1,10) >= ? AND substr(m.creado,1,10) <= ?"
    serie = filas_a_dicts(c.execute(
        f"SELECT {clave} periodo, COALESCE(SUM(CASE WHEN m.tipo='ingreso' THEN m.monto END),0) ingresos, COALESCE(SUM(CASE WHEN m.tipo='egreso' THEN m.monto END),0) egresos, "
        f"COALESCE(SUM(CASE WHEN m.tipo='venta' THEN m.monto END),0) ventas, COALESCE(SUM(CASE WHEN m.tipo='anulacion' THEN m.monto END),0) anulaciones "
        f"FROM erp_caja_mov m WHERE {cond} GROUP BY 1 ORDER BY 1", params))
    tot = {k: sum(f[k] for f in serie) for k in ("ingresos", "egresos", "ventas", "anulaciones")}
    cierres = filas_a_dicts(c.execute(
        f"SELECT id, fecha, abierta_por, cerrada_por, apertura, cierre, monto_inicial, saldo_esperado, saldo_real, diferencia FROM erp_cajas "
        f"WHERE empresa_id IN {marcas} AND estado='cerrada' AND fecha >= ? AND fecha <= ? ORDER BY id DESC LIMIT 200", params))
    return {"serie": serie, "totales": {**tot, "ventas_netas": tot["ventas"] - tot["anulaciones"]}, "cierres": cierres}


# ---------------------------------------------------------------- inventario
def _inventario(c, x) -> dict:
    marcas, ids = _en(x["ids"])
    params = ids + [x["desde"], x["hasta"]]
    donde = f"m.empresa_id IN {marcas} AND substr(m.creado,1,10) >= ? AND substr(m.creado,1,10) <= ?"
    extra, p_extra = "", []
    if x["producto_id"]:
        extra += " AND m.producto_id = ?"
        p_extra.append(x["producto_id"])
    if x["categoria"] and x["categoria"] != "__sin__":
        extra += " AND p.categoria = ? COLLATE NOCASE"
        p_extra.append(x["categoria"])
    por_tipo = filas_a_dicts(c.execute(
        f"SELECT m.tipo, COUNT(*) movimientos, COALESCE(SUM(ABS(m.cantidad)),0) unidades FROM erp_movimientos m JOIN erp_productos p ON p.id=m.producto_id "
        f"WHERE {donde}{extra} GROUP BY m.tipo ORDER BY m.tipo", params + p_extra))
    clave = _clave_gran(x["gran"], "m.creado")
    serie = filas_a_dicts(c.execute(
        f"SELECT {clave} periodo, COUNT(*) movimientos FROM erp_movimientos m JOIN erp_productos p ON p.id=m.producto_id WHERE {donde}{extra} GROUP BY 1 ORDER BY 1",
        params + p_extra))
    bajo = filas_a_dicts(c.execute(
        f"SELECT p.codigo, p.nombre, p.ubicacion, p.stock, p.stock_minimo FROM erp_productos p WHERE p.empresa_id IN {marcas} AND p.estado='activo' AND p.stock_inicializado=1 "
        f"AND p.stock_minimo>0 AND p.stock<=p.stock_minimo ORDER BY p.stock, p.nombre COLLATE NOCASE LIMIT 50", ids))
    return {"por_tipo": por_tipo, "serie": serie, "stock_bajo": bajo}


# ---------------------------------------------------------------- chatbot
def _chatbot(c, x) -> dict:
    marcas, ids = _en(x["ids"])
    donde = f"cv.empresa_id IN {marcas} AND m.rol='cliente' AND substr(m.creado,1,10) >= ? AND substr(m.creado,1,10) <= ?"
    params = ids + [x["desde"], x["hasta"]]
    if x["canal"]:
        donde += " AND cv.canal = ?"
        params.append(x["canal"])
    clave = _clave_gran(x["gran"], "m.creado")
    serie = filas_a_dicts(c.execute(f"SELECT {clave} periodo, COUNT(*) consultas, COUNT(DISTINCT cv.id) conversaciones FROM mensajes m JOIN conversaciones cv ON cv.id=m.conversacion_id WHERE {donde} GROUP BY 1 ORDER BY 1", params))
    por_canal = filas_a_dicts(c.execute(f"SELECT cv.canal canal, COUNT(*) consultas, COUNT(DISTINCT cv.id) conversaciones FROM mensajes m JOIN conversaciones cv ON cv.id=m.conversacion_id WHERE {donde} GROUP BY 1 ORDER BY 2 DESC", params))
    r = {"consultas": sum(f["consultas"] for f in serie), "conversaciones": sum(f["conversaciones"] for f in por_canal), "serie": serie, "por_canal": por_canal}
    if x.get("detallado"):      # desglose extra solo para los administradores de la plataforma
        for f in por_canal:
            f["promedio_consultas_por_conversacion"] = round(f["consultas"] / f["conversaciones"], 1) if f["conversaciones"] else 0
        r["serie_canal"] = filas_a_dicts(c.execute(
            f"SELECT {clave} periodo, cv.canal canal, COUNT(*) consultas, COUNT(DISTINCT cv.id) conversaciones FROM mensajes m JOIN conversaciones cv ON cv.id=m.conversacion_id WHERE {donde} GROUP BY 1, 2 ORDER BY 1, 2", params))
    return r


# ---------------------------------------------------------------- derivaciones
def _derivaciones(c, x) -> dict:
    marcas, ids = _en(x["ids"])
    donde = f"d.empresa_id IN {marcas} AND substr(d.creada,1,10) >= ? AND substr(d.creada,1,10) <= ?"
    params = ids + [x["desde"], x["hasta"]]
    if x["canal"]:
        donde += " AND d.canal = ?"
        params.append(x["canal"])
    por_estado = {r[0]: r[1] for r in c.execute(f"SELECT d.estado, COUNT(*) FROM derivaciones d WHERE {donde} GROUP BY 1", params)}
    por_canal = filas_a_dicts(c.execute(f"SELECT d.canal canal, COUNT(*) solicitudes FROM derivaciones d WHERE {donde} GROUP BY 1 ORDER BY 2 DESC", params))
    clave = _clave_gran(x["gran"], "d.creada")
    serie = filas_a_dicts(c.execute(f"SELECT {clave} periodo, COUNT(*) solicitudes FROM derivaciones d WHERE {donde} GROUP BY 1 ORDER BY 1", params))
    r = {
        "total": sum(por_estado.values()), "pendientes": por_estado.get("pendiente", 0), "cerradas": por_estado.get("cerrada", 0),
        "por_estado": [{"estado": e, "etiqueta": derivaciones.ETIQUETA_ESTADO[e], "cantidad": por_estado.get(e, 0)} for e in derivaciones.ESTADOS],
        "por_canal": por_canal, "serie": serie,
    }
    if x.get("detallado"):
        r["por_canal_estado"] = _matriz(c, donde, params, "d.canal", "canal")
        r["por_trabajador_estado"] = _matriz(c, donde, params, "COALESCE(NULLIF(d.asignado_nombre,''), 'Sin asignar')", "trabajador")
    return r


def _matriz(c, donde, params, expresion, nombre) -> list:
    """Cantidad de solicitudes por (canal o trabajador) y estado."""
    filas = {}
    for k, estado, n in c.execute(f"SELECT {expresion}, d.estado, COUNT(*) FROM derivaciones d WHERE {donde} GROUP BY 1, 2", params):
        f = filas.setdefault(k, {nombre: k, "total": 0, **{e: 0 for e in derivaciones.ESTADOS}})
        f[estado] = n
        f["total"] += n
    return sorted(filas.values(), key=lambda f: -f["total"])


# ================================================================ tablas planas y exportación
def tablas(r: dict) -> dict:
    """Convierte el reporte en tablas {nombre: (título, filas)} para exportar."""
    t = {}
    v = r.get("ventas")
    if v:
        t["ventas_periodo"] = ("Ventas por período", [{"Período": f["periodo"], "Ventas": f["ventas"], "Monto (CLP)": f["monto"]} for f in v["serie"]])
        t["ventas_metodo_pago"] = ("Ventas por método de pago", [{"Método de pago": f["metodo"], "Ventas": f["ventas"], "Monto (CLP)": f["monto"]} for f in v["por_metodo"]])
        t["ventas_vendedor"] = ("Ventas por vendedor", [{"Vendedor": f["vendedor"], "Ventas": f["ventas"], "Monto (CLP)": f["monto"]} for f in v["por_vendedor"]])
        t["productos_mas_vendidos"] = ("Productos más vendidos", [{"Código": f["codigo"], "Producto": f["nombre"], "Unidades": f["unidades"], "Monto (CLP)": f["monto"]} for f in v["mas_vendidos"]])
        t["productos_menos_vendidos"] = ("Productos menos vendidos", [{"Código": f["codigo"], "Producto": f["nombre"], "Unidades": f["unidades"], "Monto (CLP)": f["monto"]} for f in v["menos_vendidos"]])
    ca = r.get("caja")
    if ca:
        t["caja_ingresos_egresos"] = ("Ingresos y egresos de caja", [{"Período": f["periodo"], "Ventas (CLP)": f["ventas"], "Anulaciones (CLP)": f["anulaciones"],
                                                                      "Ingresos (CLP)": f["ingresos"], "Egresos (CLP)": f["egresos"]} for f in ca["serie"]])
        t["caja_cierres"] = ("Historial de cierres de caja", [{"Fecha": f["fecha"], "Abrió": f["abierta_por"], "Cerró": f["cerrada_por"], "Monto inicial (CLP)": f["monto_inicial"],
                                                               "Saldo esperado (CLP)": f["saldo_esperado"], "Saldo real (CLP)": f["saldo_real"], "Diferencia (CLP)": f["diferencia"]} for f in ca["cierres"]])
    iv = r.get("inventario")
    if iv:
        t["inventario_movimientos"] = ("Movimientos de inventario por tipo", [{"Tipo": f["tipo"], "Movimientos": f["movimientos"], "Unidades": f["unidades"]} for f in iv["por_tipo"]])
        t["inventario_stock_bajo"] = ("Productos con stock bajo", [{"Código": f["codigo"], "Producto": f["nombre"], "Ubicación": f["ubicacion"], "Stock": f["stock"], "Stock mínimo": f["stock_minimo"]} for f in iv["stock_bajo"]])
    ch = r.get("chatbot")
    if ch:
        t["chatbot_consultas"] = ("Consultas al chatbot por período", [{"Período": f["periodo"], "Consultas": f["consultas"], "Conversaciones": f["conversaciones"]} for f in ch["serie"]])
        t["chatbot_canales"] = ("Consultas por canal", [{"Canal": f["canal"], "Consultas": f["consultas"], "Conversaciones": f["conversaciones"]} for f in ch["por_canal"]])
        if "serie_canal" in ch:
            t["chatbot_canal_periodo"] = ("Consultas y conversaciones por canal y período", [{"Período": f["periodo"], "Canal": f["canal"], "Consultas": f["consultas"], "Conversaciones": f["conversaciones"]} for f in ch["serie_canal"]])
    de = r.get("derivaciones")
    if de:
        t["derivaciones_estado"] = ("Solicitudes derivadas por estado", [{"Estado": f["etiqueta"], "Solicitudes": f["cantidad"]} for f in de["por_estado"]])
        t["derivaciones_canal"] = ("Solicitudes derivadas por canal", [{"Canal": f["canal"], "Solicitudes": f["solicitudes"]} for f in de["por_canal"]])
        if "por_trabajador_estado" in de:
            et = derivaciones.ETIQUETA_ESTADO
            t["derivaciones_trabajador"] = ("Solicitudes por trabajador asignado y estado", [{"Trabajador": f["trabajador"], "Total": f["total"], **{et[e]: f[e] for e in derivaciones.ESTADOS}} for f in de["por_trabajador_estado"]])
            t["derivaciones_canal_estado"] = ("Solicitudes por canal y estado", [{"Canal": f["canal"], "Total": f["total"], **{et[e]: f[e] for e in derivaciones.ESTADOS}} for f in de["por_canal_estado"]])
    return t


def _es_clp(columna: str) -> bool:
    c = columna.lower()
    return any(k in c for k in COLUMNAS_CLP)


def _clp(n) -> str:
    return ("-" if n < 0 else "") + "$" + f"{abs(int(n)):,}".replace(",", ".")


def _nombre_archivo(base_nombre: str, ext: str) -> str:
    return f"{base_nombre}_{base.ahora().strftime('%Y%m%d_%H%M')}.{ext}"


MIME = {"csv": "text/csv; charset=utf-8", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "pdf": "application/pdf"}


def exportar_tabla(nombre: str, titulo: str, filas: list, formato: str, subtitulo: str = ""):
    """Devuelve (bytes, tipo MIME, nombre de archivo)."""
    if formato not in MIME:
        raise ErrorNegocio("Formato no válido (csv, xlsx o pdf).")
    if len(filas) > MAX_FILAS_EXPORTAR:
        raise ErrorNegocio(f"Demasiadas filas para exportar ({len(filas)}). Filtra por fechas.")
    columnas = list(filas[0].keys()) if filas else []
    if formato == "csv":
        return _csv([columnas] + [[_celda_csv(f.get(k)) for k in columnas] for f in filas]), MIME["csv"], _nombre_archivo(nombre, "csv")
    if formato == "xlsx":
        return _xlsx([(titulo[:31], columnas, filas)]), MIME["xlsx"], _nombre_archivo(nombre, "xlsx")
    return _pdf(titulo, subtitulo, [(None, columnas, filas)]), MIME["pdf"], _nombre_archivo(nombre, "pdf")


def _celda_csv(v):
    # Evita que una celda de texto que empiece con = + - @ se ejecute como fórmula al abrir el CSV en Excel
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") and not v.lstrip("+-").replace(".", "", 1).isdigit():
        return "'" + v
    return "" if v is None else v


def _csv(filas) -> bytes:
    buf = io.StringIO()
    csv.writer(buf, delimiter=";", lineterminator="\r\n").writerows(filas)
    return ("﻿" + buf.getvalue()).encode("utf-8")      # BOM + ';' = se abre bien en Excel en español


def _xlsx(hojas) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    wb.remove(wb.active)
    for titulo, columnas, filas in hojas:
        ws = wb.create_sheet(title=(titulo or "Datos")[:31].replace("/", "-").replace("\\", "-").replace("?", "").replace("*", "").replace("[", "(").replace("]", ")").replace(":", "-"))
        ws.append(columnas)
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="3F533E")
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        for f in filas:
            ws.append([_celda_csv(f.get(k)) if isinstance(f.get(k), str) else f.get(k) for k in columnas])
        for i, k in enumerate(columnas, 1):
            letra = ws.cell(row=1, column=i).column_letter
            ancho = max([len(str(k))] + [len(str(f.get(k, ""))) for f in filas[:300]]) + 2
            ws.column_dimensions[letra].width = min(max(ancho, 10), 60)
            if _es_clp(k):
                for fila in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                    fila[0].number_format = '"$"#,##0'
        ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _pdf(titulo: str, subtitulo: str, bloques) -> bytes:
    """bloques: [(subtítulo o None, columnas, filas)]"""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=30, rightMargin=30, topMargin=30, bottomMargin=30, title=titulo)
    est = getSampleStyleSheet()
    celda = ParagraphStyle("c", parent=est["Normal"], fontSize=8, leading=10)
    cab = ParagraphStyle("h", parent=celda, textColor=colors.white, fontName="Helvetica-Bold")
    elementos = [Paragraph(f"<b>{escape(titulo)}</b>", ParagraphStyle("t", parent=est["Heading1"], fontSize=16, textColor=colors.HexColor("#283627")))]
    elementos.append(Paragraph(escape(subtitulo or f"Generado el {base.ahora().strftime('%d/%m/%Y %H:%M')} (hora de Chile) · Montos en CLP"), celda))
    elementos.append(Spacer(1, 10))
    for sub, columnas, filas in bloques:
        if sub:
            elementos += [Paragraph(f"<b>{escape(sub)}</b>", est["Heading3"]), Spacer(1, 4)]
        if not columnas:
            elementos.append(Paragraph("Sin datos para los filtros elegidos.", celda))
            continue
        datos = [[Paragraph(escape(str(k)), cab) for k in columnas]]
        for f in filas:
            fila = []
            for k in columnas:
                v = f.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and _es_clp(k):
                    v = _clp(v)
                fila.append(Paragraph(escape("" if v is None else str(v)), celda))
            datos.append(fila)
        t = Table(datos, repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#3F533E")), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CDE2C7")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#FAF7EE")])]))
        elementos += [t, Spacer(1, 12)]
    doc.build(elementos)
    return buf.getvalue()


def exportar_caja(rep: dict, formato: str, empresa_nombre: str = ""):
    """Informe de cierre de caja con todo lo pedido: fecha, responsable, horarios, montos, totales por método, saldos, diferencia y detalle."""
    if formato not in MIME:
        raise ErrorNegocio("Formato no válido (csv, xlsx o pdf).")
    ca, t = rep["caja"], rep["totales"]
    etiqueta_metodo = {"efectivo": "Efectivo", "debito": "Débito", "credito": "Crédito", "transferencia": "Transferencia", "otro": "Otro"}
    resumen = [
        ("Empresa", empresa_nombre), ("Fecha", ca["fecha"]), ("Estado", ca["estado"].capitalize()),
        ("Responsable de apertura", ca["abierta_por"]), ("Responsable de cierre", ca["cerrada_por"] or "—"),
        ("Hora de apertura", ca["apertura"].replace("T", " ")), ("Hora de cierre", (ca["cierre"] or "—").replace("T", " ")),
        ("Monto inicial (CLP)", ca["monto_inicial"]), ("Ventas brutas (CLP)", t["total_ventas"]), ("Anulaciones y devoluciones (CLP)", t["total_anulaciones"]),
        ("Total de ventas (CLP)", t["total_neto"]),
        ("Total de ingresos (CLP)", t["ingresos"]), ("Total de egresos (CLP)", t["egresos"]),
    ] + [(f"Ventas netas · {etiqueta_metodo[m]} (CLP)", v["neto"]) for m, v in t["por_metodo"].items()] + [
        ("Saldo esperado en efectivo (CLP)", ca["saldo_esperado"] if ca["saldo_esperado"] is not None else t["saldo_esperado"]),
        ("Saldo real contado (CLP)", ca["saldo_real"] if ca["saldo_real"] is not None else "—"),
        ("Diferencia de caja (CLP)", ca["diferencia"] if ca["diferencia"] is not None else "—"),
        ("Observación", ca.get("observacion") or ""),
    ]
    etq_tipo = {"venta": "Venta", "anulacion": "Anulación", "ingreso": "Ingreso", "egreso": "Egreso"}
    detalle = [{"Hora": m["creado"].replace("T", " "), "Tipo": etq_tipo[m["tipo"]], "Método de pago": etiqueta_metodo.get(m["metodo_pago"], m["metodo_pago"]),
                "Monto (CLP)": m["monto"] * (-1 if m["tipo"] in ("anulacion", "egreso") else 1), "Descripción": m["descripcion"], "Usuario": m["usuario"]}
               for m in rep["movimientos"]]
    cols = ["Hora", "Tipo", "Método de pago", "Monto (CLP)", "Descripción", "Usuario"]
    nombre = f"cierre_caja_{ca['fecha']}_n{ca['id']}"
    if formato == "csv":
        filas = [["Cierre de caja"]] + [[k, _celda_csv(v)] for k, v in resumen] + [[], ["Detalle de movimientos"], cols] + [[_celda_csv(f[k]) for k in cols] for f in detalle]
        return _csv(filas), MIME["csv"], nombre + ".csv"
    if formato == "xlsx":
        datos = _xlsx([("Resumen", ["Concepto", "Valor"], [{"Concepto": k, "Valor": v} for k, v in resumen]), ("Movimientos", cols, detalle)])
        return datos, MIME["xlsx"], nombre + ".xlsx"
    resumen_filas = [{"Concepto": k, "Valor": (_clp(v) if (isinstance(v, int) and "(CLP)" in k) else v)} for k, v in resumen]
    pdf = _pdf(f"Cierre de caja · {ca['fecha']}", f"{empresa_nombre} · Generado el {base.ahora().strftime('%d/%m/%Y %H:%M')} (hora de Chile)",
               [("Resumen", ["Concepto", "Valor"], resumen_filas), ("Detalle de movimientos", cols, detalle)])
    return pdf, MIME["pdf"], nombre + ".pdf"


def opciones(empresa_ids: list) -> dict:
    """Valores para los filtros del panel de reportes (categorías, vendedores, métodos de pago, canales)."""
    if not empresa_ids:
        return {}
    marcas, params = _en(empresa_ids)
    with lectura() as c:
        cats = [r[0] for r in c.execute(f"SELECT DISTINCT categoria FROM erp_productos WHERE empresa_id IN {marcas} AND categoria!='' ORDER BY categoria COLLATE NOCASE", params)]
        vend = filas_a_dicts(c.execute(f"SELECT id, COALESCE(NULLIF(nombre,''), usuario) AS nombre FROM usuarios WHERE empresa_id IN {marcas} ORDER BY nombre COLLATE NOCASE", params))
        emps = filas_a_dicts(c.execute(f"SELECT id, nombre FROM empresas WHERE id IN {marcas} ORDER BY nombre", params))
    return {"categorias": cats, "vendedores": vend, "empresas": emps, "metodos_pago": list(erp.METODOS_PAGO),
            "canales": list(derivaciones.CANALES), "granularidades": list(GRANULARIDADES)}
