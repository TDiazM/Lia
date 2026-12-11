"""Asistente interno: consultas, ayuda y acciones con confirmación, siempre limitadas por los permisos del trabajador."""
import unittest
from types import SimpleNamespace

from helpers import BaseTest

import erp
import interno
import permisos


def ctx(rol, uid=1, emp=1):
    return SimpleNamespace(u={"id": uid, "usuario": rol + str(uid), "rol": rol, "empresa_id": emp}, emp=emp, perms=set(permisos.ROL_PERMISOS[rol]), ip="")


class TestAsistenteInterno(BaseTest):
    def setUp(self):
        super().setUp()
        self.adm = ctx("cliente")
        self.p1 = erp.crear_producto(1, self.adm.u, {"codigo": "S1", "nombre": "Shampoo Neutro", "precio": 5990, "stock": 8, "stock_minimo": 3})
        self.p2 = erp.crear_producto(1, self.adm.u, {"codigo": "S2", "nombre": "Shampoo Desincrustante", "precio": 8990, "stock": 4})
        self.p3 = erp.crear_producto(1, self.adm.u, {"codigo": "C1", "nombre": "Cera Premium", "precio": 12000, "stock": 10})

    def test_consulta_stock_y_precio(self):
        r = interno.responder(self.adm, "¿Cuánto queda de cera premium?")
        self.assertIn("10 unidad", r["respuesta"])
        self.assertIn("$12.000", r["respuesta"])

    def test_consulta_ambigua_lista_productos(self):
        r = interno.responder(self.adm, "precio del shampoo")
        self.assertEqual(len(r["tarjetas"]), 2)

    def test_vendedor_no_ve_nada_sin_permiso_de_inventario(self):
        v = ctx("vendedor", 2)
        v.perms.discard("inventario.ver")
        v.perms.discard("catalogo.ver")
        self.assertIn("no tiene permiso", interno.responder(v, "cuanto queda de cera")["respuesta"])

    def test_atencion_no_ve_ventas_ni_puede_vender(self):
        a = ctx("atencion", 3)
        self.assertIn("no tiene permiso", interno.responder(a, "resumen de hoy")["respuesta"])
        self.assertIn("no tiene permiso", interno.responder(a, "vende 1 cera premium")["respuesta"])
        self.assertIn("no tiene permiso", interno.responder(a, "ajusta el stock de cera premium a 3")["respuesta"])

    def test_ajuste_pide_confirmacion_y_no_cambia_antes(self):
        r = interno.responder(self.adm, "ajusta el stock de cera premium a 15")
        self.assertTrue(r["confirmar"])
        self.assertEqual(erp.obtener_producto(1, self.p3["id"])["stock"], 10)
        ok = interno.confirmar(self.adm, r["confirmar"]["token"], True)
        self.assertIn("15", ok["respuesta"])
        self.assertEqual(erp.obtener_producto(1, self.p3["id"])["stock"], 15)
        movs = erp.listar_movimientos(1, {})["items"]
        self.assertTrue(any(m["tipo"] == "ajuste" and "asistente" in m["motivo"] for m in movs))

    def test_cancelar_no_cambia_nada(self):
        r = interno.responder(self.adm, "agrega 5 de cera premium")
        interno.confirmar(self.adm, r["confirmar"]["token"], False)
        self.assertEqual(erp.obtener_producto(1, self.p3["id"])["stock"], 10)

    def test_entrada_confirmada_suma(self):
        r = interno.responder(self.adm, "agrega 5 de cera premium")
        interno.confirmar(self.adm, r["confirmar"]["token"], True)
        self.assertEqual(erp.obtener_producto(1, self.p3["id"])["stock"], 15)

    def test_token_de_otra_persona_o_usado_dos_veces_no_sirve(self):
        r = interno.responder(self.adm, "agrega 5 de cera premium")
        otro = ctx("cliente", uid=9)
        self.assertIn("venció", interno.confirmar(otro, r["confirmar"]["token"], True)["respuesta"])
        self.assertEqual(erp.obtener_producto(1, self.p3["id"])["stock"], 10)
        r = interno.responder(self.adm, "agrega 5 de cera premium")
        interno.confirmar(self.adm, r["confirmar"]["token"], True)
        self.assertIn("venció", interno.confirmar(self.adm, r["confirmar"]["token"], True)["respuesta"])
        self.assertEqual(erp.obtener_producto(1, self.p3["id"])["stock"], 15)

    def test_producto_ambiguo_ofrece_opciones_y_se_resuelve(self):
        r = interno.responder(self.adm, "agrega 2 de shampoo")
        self.assertEqual(len(r["opciones"]), 2)
        r2 = interno.responder(self.adm, r["opciones"][0]["mensaje"])
        self.assertTrue(r2["confirmar"])

    def test_venta_exige_caja_abierta_y_descuenta(self):
        r = interno.responder(self.adm, "vende 2 cera premium en efectivo")
        self.assertIn("2 ×", r["respuesta"])
        sin_caja = interno.confirmar(self.adm, r["confirmar"]["token"], True)
        self.assertIn("caja", sin_caja["respuesta"].lower())
        self.assertEqual(erp.obtener_producto(1, self.p3["id"])["stock"], 10)
        a = interno.responder(self.adm, "abre la caja con 20000")
        interno.confirmar(self.adm, a["confirmar"]["token"], True)
        self.assertTrue(erp.caja_actual(1)["abierta"])
        r = interno.responder(self.adm, "vende 2 cera premium")
        ok = interno.confirmar(self.adm, r["confirmar"]["token"], True)
        self.assertIn("registrada", ok["respuesta"])
        self.assertEqual(erp.obtener_producto(1, self.p3["id"])["stock"], 8)
        self.assertIn("1 venta(s) por $24.000", interno.responder(self.adm, "resumen")["respuesta"])
        self.assertIn("$44.000", interno.responder(self.adm, "como esta la caja")["respuesta"])

    def test_venta_sin_stock_suficiente_no_pide_confirmar(self):
        r = interno.responder(self.adm, "vende 50 cera premium")
        self.assertIsNone(r["confirmar"])
        self.assertIn("No alcanza", r["respuesta"])

    def test_cerrar_caja_y_abrir_sin_monto(self):
        self.assertIn("Con cuánto", interno.responder(self.adm, "abre la caja")["respuesta"])
        interno.confirmar(self.adm, interno.responder(self.adm, "abre la caja con 10000")["confirmar"]["token"], True)
        interno.confirmar(self.adm, interno.responder(self.adm, "cierra la caja con 10000")["confirmar"]["token"], True)
        self.assertFalse(erp.caja_actual(1)["abierta"])

    def test_alertas_resumen_y_mas_vendidos(self):
        erp.ajustar_stock(1, self.adm.u, self.p2["id"], 0, "prueba")
        self.assertIn("agotado", interno.responder(self.adm, "¿qué está agotado?")["respuesta"])
        self.assertIn("venta", interno.responder(self.adm, "resumen de hoy")["respuesta"])
        self.assertTrue(interno.responder(self.adm, "más vendidos")["respuesta"])

    def test_ayuda_y_saludo(self):
        self.assertIn("Compras", interno.responder(self.adm, "¿cómo registro una compra?")["respuesta"])
        h = interno.responder(self.adm, "hola")
        self.assertIn("Soy tu asistente", h["respuesta"])
        self.assertIn("Resumen de hoy", h["sugerencias"])
        self.assertLessEqual(len(h["sugerencias"]), 8)
        # cada opción del inicio responde algo útil (nunca «No entendí»)
        for op in h["sugerencias"]:
            self.assertNotIn("No entendí", interno.responder(self.adm, op)["respuesta"], op)
        # el vendedor solo ve lo que puede hacer, y atención no recibe opciones de venta
        self.assertNotIn("Registrar una venta", interno.responder(ctx("atencion", 3), "hola")["sugerencias"])
        self.assertIn("Registrar una venta", interno.responder(ctx("vendedor", 2), "hola")["sugerencias"])
        self.assertIn("No entendí", interno.responder(self.adm, "xyzqw")["respuesta"])

    def test_aislamiento_por_empresa(self):
        otra = ctx("cliente", uid=5, emp=2)
        r = interno.responder(otra, "cuanto queda de cera premium")
        self.assertFalse(r["tarjetas"])
        r = interno.responder(otra, f"ajusta el stock de #{self.p3['id']} a 1")
        self.assertIsNone(r["confirmar"])


if __name__ == "__main__":
    unittest.main()


class TestComprensionDeMensajes(BaseTest):
    """Casos reales escritos por trabajadores: faltas de ortografía, frases sueltas y búsquedas sin sentido."""
    def setUp(self):
        super().setUp()
        self.adm = ctx("cliente")
        erp.crear_producto(1, self.adm.u, {"codigo": "S1", "nombre": "Shampoo Neutro", "precio": 5990, "stock": 8,
                                           "descripcion": "Ideal para clima frío y para agregar brillo"})

    def test_palabra_sin_relacion_no_lista_productos(self):
        r = interno.responder(self.adm, "clima")
        self.assertFalse(r["tarjetas"])
        self.assertIn("No entendí", r["respuesta"])

    def test_quiero_agregar_stock_explica_en_vez_de_listar(self):
        r = interno.responder(self.adm, "quiero agregar stock")
        self.assertFalse(r["tarjetas"])
        self.assertIn("Inventario", r["respuesta"])

    def test_agregar_trabajador_explica_usuarios(self):
        r = interno.responder(self.adm, "quiero agregar a un trabajador")
        self.assertIn("Nuevo usuario", r["respuesta"])
        v = ctx("vendedor", 2)
        self.assertIn("no tiene permiso", interno.responder(v, "quiero agregar a un trabajador")["respuesta"])

    def test_faltas_de_ortografia_en_acciones(self):
        for frase in ("abrir cajaa", "puedes abrir ccaja", "abrrir la caja"):
            self.assertIn("Con cuánto", interno.responder(self.adm, frase)["respuesta"], frase)
        r = interno.responder(self.adm, "agrga 3 de shampoo")
        self.assertTrue(r["confirmar"])

    def test_excel_de_caja_explica_la_descarga(self):
        r = interno.responder(self.adm, "excel de caja")
        self.assertIn("Excel", r["respuesta"])
        self.assertIn("cierres", r["respuesta"])
        self.assertIn("Reportes", interno.responder(self.adm, "como exporto en excel")["respuesta"])

    def test_producto_cuyo_nombre_contiene_caja_sigue_apareciendo(self):
        erp.crear_producto(1, self.adm.u, {"codigo": "K1", "nombre": "Caja Organizadora", "precio": 9990, "stock": 3})
        r = interno.responder(self.adm, "cuanto cuesta la caja organizadora")
        self.assertEqual(r["tarjetas"][0]["nombre"], "Caja Organizadora")
        self.assertIn("$9.990", r["respuesta"])


class TestConversacion(BaseTest):
    def setUp(self):
        super().setUp()
        self.adm = ctx("cliente")

    def test_reporte_lleva_a_la_pantalla_y_no_repite_la_misma_respuesta(self):
        a = interno.responder(self.adm, "reporte")
        b = interno.responder(self.adm, "generar reporte")
        self.assertEqual(a["ir"]["seccion"], "reportes")
        self.assertEqual(b["ir"]["seccion"], "reportes")
        self.assertNotEqual(a["respuesta"], b["respuesta"])

    def test_ayuda_no_ofrece_ir_sin_permiso(self):
        v = ctx("vendedor", 2)
        r = interno.responder(v, "como hago un reporte")
        self.assertIsNone(r.get("ir"))
        self.assertIn("no tiene permiso", r["respuesta"])

    def test_agradecimiento_y_reclamo_no_dan_no_entendi(self):
        self.assertNotIn("No entendí", interno.responder(self.adm, "gracias")["respuesta"])
        r = interno.responder(self.adm, "no puedes hacerlo")
        self.assertNotIn("No entendí", r["respuesta"])
        self.assertIn("Usuarios", interno.responder(self.adm, "aaagregame un usuario nuevo")["respuesta"])
