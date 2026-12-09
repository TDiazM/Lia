import io
import unittest

from helpers import BaseTest  # noqa: F401

import base
import derivaciones
import empresas
import erp
import plataforma
import reportes
from base import ErrorNegocio

TODAS = {"ventas", "caja", "inventario", "chatbot", "derivaciones"}


class TestReportes(BaseTest):
    def setUp(self):
        super().setUp()
        self.dueno = self.usuario("dueno", "cliente")
        self.vende = self.usuario("vico", "vendedor")
        self.a = erp.crear_producto(1, self.dueno, {"codigo": "A", "nombre": "Shampoo", "precio": 10000, "stock": 100, "categoria": "Shampoo", "stock_minimo": 95})
        self.b = erp.crear_producto(1, self.dueno, {"codigo": "B", "nombre": "Cera", "precio": 20000, "stock": 100, "categoria": "Ceras"})
        self.c = erp.crear_producto(1, self.dueno, {"codigo": "C", "nombre": "Nunca vendido", "precio": 5000, "stock": 5, "categoria": "Ceras"})
        erp.abrir_caja(1, self.dueno, 10000)
        pv = {"ventas.crear", "ventas.descuento"}
        erp.crear_venta(1, self.vende, {"items": [{"producto_id": self.a["id"], "cantidad": 3}], "metodo_pago": "efectivo"}, pv)
        erp.crear_venta(1, self.dueno, {"items": [{"producto_id": self.a["id"], "cantidad": 2}, {"producto_id": self.b["id"], "cantidad": 1}], "metodo_pago": "debito"}, pv)
        v3 = erp.crear_venta(1, self.vende, {"items": [{"producto_id": self.b["id"], "cantidad": 4}], "metodo_pago": "transferencia"}, pv)
        erp.anular_venta(1, self.dueno, v3["id"], "Error de digitación")
        erp.movimiento_caja(1, self.dueno, "ingreso", 1000, "Cambio")
        erp.cerrar_caja(1, self.dueno, 10000 + 30000 + 1000)
        plataforma.registrar_intercambio("web", "w1", "hola", "hola")
        plataforma.registrar_intercambio("web", "w1", "cera", "opciones")
        plataforma.registrar_intercambio("totem", "t1", "ayuda", "ok")
        derivaciones.crear(1, "web", "w1", "usuario_solicita_persona")
        d = derivaciones.crear(1, "totem", "t1", "producto_no_encontrado")
        derivaciones.cambiar_estado(1, self.dueno, d["id"], "cerrada")

    def test_ventas(self):
        r = reportes.generar([1], {}, TODAS)["ventas"]
        self.assertEqual((r["resumen"]["ventas"], r["resumen"]["monto"], r["resumen"]["unidades"], r["resumen"]["anuladas"], r["resumen"]["monto_anulado"]),
                         (2, 30000 + 40000, 6, 1, 80000))
        self.assertEqual(r["resumen"]["ticket_promedio"], 35000)
        self.assertEqual(sum(f["monto"] for f in r["serie"]), 70000)
        self.assertEqual({f["metodo"]: f["monto"] for f in r["por_metodo"]}, {"efectivo": 30000, "debito": 40000})
        self.assertEqual(r["mas_vendidos"][0]["codigo"], "A")
        self.assertEqual(r["mas_vendidos"][0]["unidades"], 5)
        self.assertEqual(r["menos_vendidos"][0]["codigo"], "C")                  # incluye productos sin ventas
        self.assertEqual({f["vendedor"] for f in r["por_vendedor"]}, {"vico", "dueno"})

    def test_compara_con_el_periodo_anterior(self):
        from datetime import datetime, timedelta
        hoy = base.hoy()
        r = reportes.generar([1], {"desde": hoy, "hasta": hoy}, {"ventas"})["ventas"]["resumen"]
        ayer = (datetime.strptime(hoy, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        self.assertEqual((r["anterior"]["desde"], r["anterior"]["hasta"]), (ayer, ayer))
        self.assertEqual((r["anterior"]["ventas"], r["anterior"]["monto"]), (0, 0))
        # una venta de hoy pasa a ayer: ahora es el período anterior
        with base.transaccion() as c:
            c.execute("UPDATE erp_ventas SET creada = ? WHERE numero = 1 AND empresa_id = 1", (ayer + "T10:00:00",))
        r = reportes.generar([1], {"desde": hoy, "hasta": hoy}, {"ventas"})["ventas"]["resumen"]
        self.assertEqual((r["ventas"], r["monto"]), (1, 40000))
        self.assertEqual((r["anterior"]["ventas"], r["anterior"]["monto"], r["anterior"]["unidades"], r["anterior"]["ticket_promedio"]), (1, 30000, 3, 30000))
        # con un período de 7 días, el anterior son los 7 días previos
        r7 = reportes.generar([1], {"desde": (datetime.strptime(hoy, "%Y-%m-%d") - timedelta(days=6)).strftime("%Y-%m-%d"), "hasta": hoy}, {"ventas"})["ventas"]["resumen"]
        self.assertEqual(r7["anterior"]["ventas"], 0)
        self.assertEqual(r7["ventas"], 2)

    def test_filtros_de_ventas(self):
        g = lambda **k: reportes.generar([1], k, {"ventas"})["ventas"]            # noqa: E731
        self.assertEqual(g(metodo_pago="efectivo")["resumen"]["monto"], 30000)
        self.assertEqual(g(vendedor_id=self.vende["id"])["resumen"]["ventas"], 1)
        r = g(producto_id=self.b["id"])
        self.assertEqual((r["resumen"]["monto"], r["resumen"]["ventas"], r["resumen"]["unidades"]), (20000, 1, 1))   # la anulada no cuenta
        self.assertEqual(g(categoria="Shampoo")["resumen"]["unidades"], 5)
        self.assertEqual(g(desde="2000-01-01", hasta="2000-01-31")["resumen"]["ventas"], 0)
        self.assertEqual(g(granularidad="mes")["serie"][0]["periodo"], base.hoy()[:7])
        self.assertEqual(len(g(granularidad="semana")["serie"]), 1)
        for malo in ({"metodo_pago": "x"}, {"granularidad": "año"}, {"desde": "ayer"}, {"desde": "2026-12-01", "hasta": "2026-01-01"}, {"desde": "2020-01-01", "hasta": "2026-12-31"}):
            with self.assertRaises(ErrorNegocio):
                reportes.generar([1], malo, {"ventas"})

    def test_otras_secciones(self):
        r = reportes.generar([1], {}, TODAS)
        self.assertEqual(r["caja"]["totales"]["ingresos"], 1000)
        self.assertEqual(len(r["caja"]["cierres"]), 1)
        self.assertEqual(r["caja"]["cierres"][0]["diferencia"], 0)
        tipos = {f["tipo"]: f for f in r["inventario"]["por_tipo"]}
        self.assertEqual(tipos["venta"]["unidades"], 10)
        self.assertEqual([f["codigo"] for f in r["inventario"]["stock_bajo"]], ["A"])
        self.assertEqual((r["chatbot"]["consultas"], r["chatbot"]["conversaciones"]), (3, 2))
        self.assertEqual({f["canal"] for f in r["chatbot"]["por_canal"]}, {"web", "totem"})
        self.assertEqual((r["derivaciones"]["total"], r["derivaciones"]["pendientes"], r["derivaciones"]["cerradas"]), (2, 1, 1))
        self.assertEqual(reportes.generar([1], {"canal": "web"}, {"chatbot"})["chatbot"]["consultas"], 2)

    def test_solo_calcula_las_secciones_permitidas(self):
        r = reportes.generar([1], {}, {"derivaciones"})
        self.assertEqual(set(r) - {"periodo", "empresas", "moneda"}, {"derivaciones"})
        self.assertNotIn("ventas", reportes.generar([1], {}, set()))

    def test_no_mezcla_empresas(self):
        admin = self.usuario("root", "admin")
        e2 = empresas.crear(admin, {"codigo": "emp-dos", "nombre": "Dos", "modulos": ["erp"]})["empresa"]["id"]
        o = self.usuario("oti", "cliente", e2)
        p = erp.crear_producto(e2, o, {"codigo": "Z", "nombre": "Z", "precio": 1000, "stock": 9})
        erp.abrir_caja(e2, o, 0)
        erp.crear_venta(e2, o, {"items": [{"producto_id": p["id"], "cantidad": 2}], "metodo_pago": "efectivo"}, set())
        self.assertEqual(reportes.generar([e2], {}, {"ventas"})["ventas"]["resumen"]["monto"], 2000)
        self.assertEqual(reportes.generar([1], {}, {"ventas"})["ventas"]["resumen"]["monto"], 70000)
        self.assertEqual(reportes.generar([1, e2], {}, {"ventas"})["ventas"]["resumen"]["monto"], 72000)    # admin general: todas las empresas


class TestExportar(TestReportes):
    def test_tablas_y_formatos(self):
        t = reportes.tablas(reportes.generar([1], {}, TODAS))
        self.assertIn("productos_mas_vendidos", t)
        titulo, filas = t["productos_mas_vendidos"]
        for fmt in ("csv", "xlsx", "pdf"):
            datos, mime, nombre = reportes.exportar_tabla("mas_vendidos", titulo, filas, fmt)
            self.assertTrue(nombre.endswith("." + fmt) and len(datos) > 20, fmt)
        csv, _, _ = reportes.exportar_tabla("x", "t", filas, "csv")
        self.assertTrue(csv.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"C\xc3\xb3digo;Producto;Unidades", csv)
        xlsx, _, _ = reportes.exportar_tabla("x", "t", filas, "xlsx")
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(xlsx)).active
        self.assertEqual([c.value for c in ws[1]], ["Código", "Producto", "Unidades", "Monto (CLP)"])
        self.assertEqual(ws["C2"].value, 5)
        pdf, _, _ = reportes.exportar_tabla("x", "t", filas, "pdf")
        self.assertTrue(pdf.startswith(b"%PDF"))
        with self.assertRaises(ErrorNegocio):
            reportes.exportar_tabla("x", "t", filas, "docx")

    def test_csv_no_ejecuta_formulas(self):
        datos, _, _ = reportes.exportar_tabla("x", "t", [{"Producto": "=HYPERLINK(\"http://malo\")", "Cantidad": -5}], "csv")
        self.assertIn(b"'=HYPERLINK", datos)
        self.assertIn(b";-5", datos)                       # los números negativos no se alteran

    def test_inventario_completo(self):
        for fmt in ("csv", "xlsx", "pdf"):
            datos, _, _ = reportes.exportar_tabla("inventario", "Inventario", erp.filas_inventario(1), fmt)
            self.assertGreater(len(datos), 200)

    def test_reporte_de_cierre_de_caja(self):
        cid = erp.historial_cierres(1)[0]["id"]
        rep = erp.reporte_caja(1, cid)
        csv, _, nombre = reportes.exportar_caja(rep, "csv", "PITS DETAILING")
        texto = csv.decode("utf-8-sig")
        for esperado in ("Responsable de apertura;dueno", "Responsable de cierre;dueno", "Monto inicial (CLP);10000", "Total de ventas (CLP);70000",
                         "Total de ingresos (CLP);1000", "Total de egresos (CLP);0", "Saldo esperado en efectivo (CLP);41000", "Saldo real contado (CLP);41000",
                         "Diferencia de caja (CLP);0", "Detalle de movimientos"):
            self.assertIn(esperado, texto)
        self.assertTrue(nombre.startswith("cierre_caja_"))
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(reportes.exportar_caja(rep, "xlsx", "PITS")[0]))
        self.assertEqual(wb.sheetnames, ["Resumen", "Movimientos"])
        self.assertGreaterEqual(wb["Movimientos"].max_row, 6)
        self.assertTrue(reportes.exportar_caja(rep, "pdf", "PITS")[0].startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
