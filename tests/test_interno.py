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
        r = interno.responder(self.adm, "como bajo el excel de caja")
        self.assertIn("Excel", r["respuesta"])
        self.assertIn("cierre anterior", r["respuesta"])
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


class TestMejorasAsistente(BaseTest):
    def setUp(self):
        super().setUp()
        self.adm = ctx("cliente")
        self.u = self.adm.u
        self.cera = erp.crear_producto(1, self.u, {"codigo": "C1", "nombre": "Cera Premium", "precio": 12000, "stock": 10, "stock_minimo": 2})
        self.mic = erp.crear_producto(1, self.u, {"codigo": "M1", "nombre": "Microfibra 40x40", "precio": 3000, "stock": 20})
        self.sham = erp.crear_producto(1, self.u, {"codigo": "S1", "nombre": "Shampoo Neutro", "precio": 5990, "stock": 8})
        erp.abrir_caja(1, self.u, 10000)

    def ok(self, mensaje, ctx_=None):
        r = interno.responder(ctx_ or self.adm, mensaje)
        self.assertTrue(r["confirmar"], r["respuesta"])
        return interno.confirmar(ctx_ or self.adm, r["confirmar"]["token"], True)

    def test_venta_de_varios_productos_con_numeros_en_palabras(self):
        r = interno.responder(self.adm, "vende dos cera premium y una microfibra en debito")
        self.assertIn("2 × «Cera Premium»", r["respuesta"])
        self.assertIn("1 × «Microfibra 40x40»", r["respuesta"])
        self.assertIn("$27.000", r["respuesta"])
        ok = interno.confirmar(self.adm, r["confirmar"]["token"], True)
        self.assertIn("registrada", ok["respuesta"])
        self.assertEqual(erp.obtener_producto(1, self.cera["id"])["stock"], 8)
        self.assertEqual(erp.obtener_producto(1, self.mic["id"])["stock"], 19)

    def test_venta_con_un_producto_sin_stock_suficiente_no_pide_confirmar(self):
        r = interno.responder(self.adm, "vende 2 cera premium y 30 microfibra")
        self.assertIsNone(r["confirmar"])
        self.assertIn("No alcanza", r["respuesta"])

    def test_recuerda_el_ultimo_producto(self):
        interno.responder(self.adm, "cuanto queda de cera premium")
        self.ok("agrega 5")
        self.assertEqual(erp.obtener_producto(1, self.cera["id"])["stock"], 15)
        self.ok("dejalo en 12")
        self.assertEqual(erp.obtener_producto(1, self.cera["id"])["stock"], 12)
        self.ok("vende 2")
        self.assertEqual(erp.obtener_producto(1, self.cera["id"])["stock"], 10)

    def test_sin_contexto_pregunta_el_producto(self):
        r = interno.responder(ctx("cliente", uid=77), "agrega 5")
        self.assertIsNone(r["confirmar"])
        self.assertIn("¿De qué producto", r["respuesta"])

    def test_contexto_no_se_comparte_entre_personas(self):
        interno.responder(self.adm, "cuanto queda de cera premium")
        r = interno.responder(ctx("cliente", uid=88), "agrega 5")
        self.assertIsNone(r["confirmar"])

    def test_tarjetas_traen_solo_las_acciones_permitidas(self):
        r = interno.responder(self.adm, "precio de microfibra")
        self.assertEqual([a["tipo"] for a in r["tarjetas"][0]["acciones"]], ["entrada", "ajuste", "venta"])
        v = ctx("vendedor", 2)
        r = interno.responder(v, "precio de microfibra")
        self.assertEqual([a["tipo"] for a in r["tarjetas"][0]["acciones"]], ["venta"])
        self.assertEqual(r["tarjetas"][0]["id"], self.mic["id"])

    def test_error_de_tipeo_en_el_producto(self):
        r = interno.responder(self.adm, "cuanto queda de shmpoo neutro")
        self.assertEqual(r["tarjetas"][0]["nombre"], "Shampoo Neutro")

    def test_stock_minimo(self):
        ok = self.ok("pon el minimo de cera premium en 5")
        self.assertIn("5", ok["respuesta"])
        self.assertEqual(erp.obtener_producto(1, self.cera["id"])["stock_minimo"], 5)
        self.assertIn("no tiene permiso", interno.responder(ctx("vendedor", 2), "pon el minimo de cera premium en 9")["respuesta"])

    def test_anular_venta_pide_motivo_y_devuelve_stock(self):
        v = erp.crear_venta(1, self.u, {"metodo_pago": "efectivo", "items": [{"producto_id": self.cera["id"], "cantidad": 3}]}, self.adm.perms)
        self.assertIn("¿Por qué", interno.responder(self.adm, f"anula la venta {v['numero']}")["respuesta"])
        self.assertIn("No encontré", interno.responder(self.adm, "anula la venta 999 por error de caja")["respuesta"])
        ok = self.ok(f"anula la venta {v['numero']} por error de digitacion")
        self.assertIn("anulada", ok["respuesta"])
        self.assertEqual(erp.obtener_producto(1, self.cera["id"])["stock"], 10)
        self.assertIn("ya estaba anulada", interno.responder(self.adm, f"anula la venta {v['numero']} por error de digitacion")["respuesta"])
        self.assertIn("no tiene permiso", interno.responder(ctx("vendedor", 2), f"anula la venta {v['numero']} por error")["respuesta"])

    def test_ventas_por_fecha_y_por_persona(self):
        erp.crear_venta(1, self.u, {"metodo_pago": "efectivo", "items": [{"producto_id": self.cera["id"], "cantidad": 1}]}, self.adm.perms)
        for frase in ("cuanto vendimos hoy", "ventas de esta semana", "ventas de este mes", "ventas de los ultimos 15 dias"):
            self.assertIn("$12.000", interno.responder(self.adm, frase)["respuesta"], frase)
        self.assertIn("No hay ventas", interno.responder(self.adm, "cuanto vendimos ayer")["respuesta"])
        self.assertIn("No hay ventas", interno.responder(self.adm, "ventas del mes pasado")["respuesta"])
        q = interno.responder(self.adm, "quien vendio mas este mes")["respuesta"]
        self.assertIn(self.u["usuario"], q)
        self.assertIn("$12.000", interno.responder(self.adm, "cuanto vendio " + self.u["usuario"] + " hoy")["respuesta"])
        self.assertIn("no tiene permiso", interno.responder(ctx("atencion", 3), "cuanto vendimos ayer")["respuesta"])

    def test_mas_vendidos_por_periodo(self):
        erp.crear_venta(1, self.u, {"metodo_pago": "efectivo", "items": [{"producto_id": self.mic["id"], "cantidad": 4}]}, self.adm.perms)
        r = interno.responder(self.adm, "mas vendidos este mes")
        self.assertIn("este mes", r["respuesta"])
        self.assertEqual(r["tarjetas"][0]["nombre"], "Microfibra 40x40")

    def test_menos_vendidos_incluye_lo_que_no_se_vendio(self):
        erp.crear_venta(1, self.u, {"metodo_pago": "efectivo", "items": [{"producto_id": self.mic["id"], "cantidad": 4}]}, self.adm.perms)
        for frase in ("menos vendidos", "¿cuáles son los menos vendidos?", "productos que no se venden", "que se vende menos este mes", "productos sin ventas"):
            r = interno.responder(self.adm, frase)
            self.assertIn("menos se vendieron", r["respuesta"], frase)
        r = interno.responder(self.adm, "menos vendidos")
        nombres = [t["nombre"] for t in r["tarjetas"]]
        self.assertNotIn("Microfibra 40x40", nombres[:1])                 # el más vendido no va primero
        self.assertTrue(any(t["detalle"] == "sin ventas" for t in r["tarjetas"]))
        self.assertIn("Más vendidos", r["sugerencias"])
        self.assertIn("Menos vendidos", interno.responder(self.adm, "más vendidos")["sugerencias"])
        self.assertIn("no tiene permiso", interno.responder(ctx("atencion", 3), "menos vendidos")["respuesta"])

    def test_graficos_llevan_a_reportes_y_no_a_registrar_una_venta(self):
        for frase in ("graficos de venta", "gráficas de ventas", "estadísticas", "quiero ver la evolución de las ventas", "ventas por día"):
            r = interno.responder(self.adm, frase)
            self.assertIn("Reportes", r["respuesta"], frase)
            self.assertNotIn("Nueva venta", r["respuesta"], frase)
            self.assertEqual(r["ir"]["seccion"], "reportes", frase)
        self.assertIn("no tiene permiso", interno.responder(ctx("atencion", 3), "graficos de venta")["respuesta"])

    def test_avisos_al_abrir(self):
        erp.cerrar_caja(1, self.u, 10000)
        erp.ajustar_stock(1, self.u, self.sham["id"], 0, "prueba")
        h = interno.responder(self.adm, "hola")
        textos = " ".join(a["texto"] for a in h["avisos"])
        self.assertIn("caja está cerrada", textos)
        self.assertIn("agotado", textos)
        self.assertTrue(all(a["boton"] for a in h["avisos"]))
        # atención no ve avisos de caja ni de stock que no puede ver
        self.assertNotIn("caja", " ".join(a["texto"] for a in interno.responder(ctx("atencion", 3), "hola")["avisos"]))

    def test_anota_lo_que_no_entendio(self):
        interno.responder(self.adm, "quiero un cafe con leche")
        interno.responder(self.adm, "Quiero un cafe con leche")
        lista = interno.no_entendidos(1)
        self.assertEqual(lista[0]["veces"], 2)
        self.assertEqual(interno.no_entendidos(2), [])


class TestCajaConOpciones(BaseTest):
    def setUp(self):
        super().setUp()
        self.adm = ctx("cliente")

    def test_abrir_sin_monto_ofrece_montos_y_otro(self):
        r = interno.responder(self.adm, "abre la caja")
        self.assertEqual([o["texto"] for o in r["opciones"]], ["$0", "$5.000", "$10.000", "$20.000", "Otro monto"])
        self.assertIsNone(r["confirmar"])
        # cada opción lleva a la confirmación, y abrir con $0 es válido
        r0 = interno.responder(self.adm, r["opciones"][0]["mensaje"])
        self.assertIn("$0", r0["respuesta"])
        interno.confirmar(self.adm, r0["confirmar"]["token"], True)
        self.assertTrue(erp.caja_actual(1)["abierta"])
        self.assertEqual(erp.caja_actual(1)["caja"]["monto_inicial"], 0)

    def test_otro_monto_espera_un_numero_suelto(self):
        r = interno.responder(self.adm, "abre la caja con otro monto")
        self.assertIn("Escribe el monto", r["respuesta"])
        r2 = interno.responder(self.adm, "$15.000")
        self.assertIn("$15.000", r2["respuesta"])
        interno.confirmar(self.adm, r2["confirmar"]["token"], True)
        self.assertEqual(erp.caja_actual(1)["caja"]["monto_inicial"], 15000)

    def test_un_numero_suelto_sin_contexto_no_abre_nada(self):
        r = interno.responder(self.adm, "15000")
        self.assertIsNone(r["confirmar"])
        self.assertFalse(erp.caja_actual(1)["abierta"])

    def test_cerrar_ofrece_el_efectivo_esperado(self):
        erp.abrir_caja(1, self.adm.u, 20000)
        r = interno.responder(self.adm, "cierra la caja")
        self.assertIn("$20.000", r["opciones"][0]["texto"])
        r2 = interno.responder(self.adm, r["opciones"][0]["mensaje"])
        interno.confirmar(self.adm, r2["confirmar"]["token"], True)
        self.assertFalse(erp.caja_actual(1)["abierta"])

    def test_sin_permiso_no_ofrece_montos(self):
        a = ctx("atencion", 3)
        r = interno.responder(a, "abre la caja")
        self.assertFalse(r["opciones"])
        self.assertIn("no tiene permiso", r["respuesta"])


class TestFormasDeDecirCerrarYAbrir(BaseTest):
    def test_todas_las_formas_de_cerrar(self):
        adm = ctx("cliente")
        for frase in ("cerrar caja", "quiero cerrar la caja", "cierra la caja", "cierre de caja", "cerrar", "caja cerrar", "cerrar turno", "cerrrar caja"):
            erp.abrir_caja(1, adm.u, 5000)
            r = interno.responder(adm, frase)
            self.assertTrue(r["opciones"], frase)
            self.assertIn("cierras la caja", r["respuesta"], frase)
            erp.cerrar_caja(1, adm.u, 5000)

    def test_formas_de_abrir(self):
        adm = ctx("cliente")
        for frase in ("abrir caja", "abre la caja", "quiero abrir la caja", "abrir", "apertura de caja"):
            r = interno.responder(adm, frase)
            self.assertTrue(r["opciones"], frase)

    def test_cerrar_con_caja_cerrada_lo_dice(self):
        self.assertIn("ya está cerrada", interno.responder(ctx("cliente"), "cerrar caja")["respuesta"])

    def test_la_palabra_caja_sola_sigue_mostrando_el_estado(self):
        adm = ctx("cliente")
        self.assertIn("caja está cerrada", interno.responder(adm, "caja")["respuesta"])

    def test_preguntas_de_como_se_explican_no_se_ejecutan(self):
        adm = ctx("cliente")
        for frase in ("¿Cómo cierro la caja?", "como abro la caja", "donde cierro la caja"):
            r = interno.responder(adm, frase)
            self.assertFalse(r["opciones"], frase)
            self.assertFalse(r["confirmar"], frase)
            self.assertIn("Caja", r["respuesta"], frase)


class TestPedidosEnElAsistente(TestAsistenteInterno):
    def pedido(self, nombre="Ana Pérez", cant=1):
        import tienda
        return tienda.crear_pedido(1, {"nombre": nombre, "contacto": "ana@correo.cl", "items": [{"id": self.p3["id"], "cantidad": cant}]})

    def test_aviso_y_menu_cuando_hay_pedidos_web(self):
        self.assertFalse([a for a in interno.responder(self.adm, "hola")["avisos"] if "pedido" in a["texto"]])
        self.pedido()
        h = interno.responder(self.adm, "hola")
        self.assertTrue([a for a in h["avisos"] if "1 pedido(s) de la tienda web" in a["texto"]])
        self.assertIn("Pedidos de la tienda", h["sugerencias"])
        self.assertLessEqual(len(h["sugerencias"]), 8)
        for op in h["sugerencias"]:
            self.assertNotIn("No entendí", interno.responder(self.adm, op)["respuesta"], op)

    def test_lista_los_pedidos_con_botones_para_avanzarlos(self):
        n = self.pedido()["numero"]
        for frase in ("pedidos de la tienda", "pedidos web", "hay pedidos nuevos?", "ver pedidos pendientes"):
            r = interno.responder(self.adm, frase)
            self.assertIn("Ana Pérez", r["respuesta"], frase)
            self.assertEqual(r["opciones"][0]["mensaje"], f"marca listo el pedido {n}")

    def test_pregunta_por_solicitudes_pendientes(self):
        import derivaciones
        frases = ("tengo solicitudes pendientes?", "hay solicitudes", "solicitudes de clientes", "ver solicitudes")
        for f in frases:
            self.assertIn("No tienes solicitudes pendientes", interno.responder(self.adm, f)["respuesta"], f)
        derivaciones.crear(1, "web", "sesion-x", "usuario_solicita_persona", "", {"nombre": "Pedro", "telefono": "+56911112222"})
        for f in frases:
            r = interno.responder(self.adm, f)
            self.assertIn("Pedro", r["respuesta"], f)
            self.assertIn("1 solicitud", r["respuesta"], f)
            self.assertEqual(r["ir"]["seccion"], "seguimiento")
        self.assertNotIn("No entendí", interno.responder(self.adm, "tengo solicitudes pendientes?")["respuesta"])

    def test_solicitudes_por_estado(self):
        import derivaciones
        d = derivaciones.crear(1, "web", "sesion-y", "usuario_solicita_persona", "", {"nombre": "Luisa"})
        self.assertIn("Luisa", interno.responder(self.adm, "solicitudes pendientes")["respuesta"])
        self.assertIn("No hay solicitudes cerradas", interno.responder(self.adm, "solicitudes cerradas")["respuesta"])
        derivaciones.cambiar_estado(1, self.adm.u, d["id"], "cerrada", "listo")
        self.assertIn("No tienes solicitudes pendientes", interno.responder(self.adm, "solicitudes?")["respuesta"])
        r = interno.responder(self.adm, "solicitudes cerradas")
        self.assertIn("Luisa", r["respuesta"])
        self.assertIn("Cerrada", r["respuesta"])
        self.assertIn("Luisa", interno.responder(self.adm, "todas las solicitudes")["respuesta"])

    def test_solicitudes_sin_permiso(self):
        a = ctx("vendedor", 2)
        a.perms.discard("derivaciones.ver")
        self.assertIn("no tiene permiso", interno.responder(a, "tengo solicitudes pendientes?")["respuesta"])

    def test_marcar_listo_y_retirado_pide_confirmacion(self):
        import tienda
        n = self.pedido()["numero"]
        r = interno.responder(self.adm, f"marca listo el pedido {n}")
        self.assertTrue(r["confirmar"])
        self.assertEqual(tienda.resumen_pedidos(1)["por_preparar"], 1)                 # aún no cambia nada
        interno.confirmar(self.adm, r["confirmar"]["token"], True)
        self.assertEqual(tienda.resumen_pedidos(1)["listos"], 1)
        r = interno.responder(self.adm, f"el pedido {n} fue retirado")
        interno.confirmar(self.adm, r["confirmar"]["token"], True)
        self.assertEqual(tienda.resumen_pedidos(1)["retirados"], 1)
        self.assertIn("ya no se puede", interno.responder(self.adm, f"marca listo el pedido {n}")["respuesta"])

    def test_pedido_inexistente_y_sin_permiso(self):
        self.assertIn("No encontré", interno.responder(self.adm, "marca listo el pedido 999")["respuesta"])
        a = ctx("atencion", 3)
        a.perms -= {"pedidos.ver", "pedidos.gestionar"}
        self.assertIn("no tiene permiso", interno.responder(a, "pedidos de la tienda")["respuesta"])

    def test_atencion_ve_y_avanza_pedidos_sin_poder_vender(self):
        n = self.pedido()["numero"]
        a = ctx("atencion", 3)
        self.assertIn("Ana Pérez", interno.responder(a, "pedidos de la tienda")["respuesta"])
        self.assertTrue(interno.responder(a, f"marca listo el pedido {n}")["confirmar"])
        self.assertIn("no tiene permiso", interno.responder(a, "vende 1 cera")["respuesta"])


class TestAyudaSegunPermisos(TestAsistenteInterno):
    def temas(self, rol, uid):
        return interno.responder(ctx(rol, uid), "Ayuda: cómo hacer algo")["sugerencias"]

    def test_vendedor_no_ve_temas_de_administracion(self):
        t = self.temas("vendedor", 2)
        self.assertIn("¿Cómo registro una venta?", t)
        self.assertIn("¿Cómo cierro la caja?", t)
        for ajeno in ("¿Cómo agrego un trabajador?", "¿Cómo registro una compra?", "¿Cómo anulo una venta?", "¿Cómo exporto un reporte?"):
            self.assertNotIn(ajeno, t)

    def test_administrador_ve_todos_los_temas_y_atencion_pocos(self):
        self.assertIn("¿Cómo agrego un trabajador?", self.temas("cliente", 1))
        a = self.temas("atencion", 3)
        self.assertEqual(a, ["¿Cómo cambio mi contraseña?"])
        self.assertNotIn("No entendí", interno.responder(ctx("atencion", 3), "¿Cómo cambio mi contraseña?")["respuesta"])

    def test_cada_tema_ofrecido_se_responde_sin_pedir_permiso(self):
        for rol, uid in (("cliente", 1), ("vendedor", 2)):
            for tema in self.temas(rol, uid):
                r = interno.responder(ctx(rol, uid), tema)["respuesta"]
                self.assertNotIn("no tiene permiso", r, tema)
                self.assertNotIn("No entendí", r, tema)


class TestExportarCierreDeCajaDesdeElAsistente(TestAsistenteInterno):
    def cerrar_con_asistente(self, monto=10000):
        interno.confirmar(self.adm, interno.responder(self.adm, "abre la caja con 10000")["confirmar"]["token"], True)
        return interno.confirmar(self.adm, interno.responder(self.adm, f"cierra la caja con {monto}")["confirmar"]["token"], True)

    def test_al_cerrar_la_caja_ofrece_el_cierre_en_los_tres_formatos(self):
        r = self.cerrar_con_asistente()
        self.assertIn("Caja cerrada", r["respuesta"])
        self.assertIn("cuadra exacto", r["respuesta"])
        self.assertEqual([d["params"]["formato"] for d in r["descargas"]], ["xlsx", "pdf", "csv"])
        cid = erp.historial_cierres(1)[0]["id"]
        for d in r["descargas"]:
            self.assertEqual(d["ruta"], f"/caja/{cid}/exportar")

    def test_cierra_con_diferencia_y_lo_dice(self):
        r = self.cerrar_con_asistente(9000)
        self.assertIn("Faltan $1.000", r["respuesta"])

    def test_pide_el_cierre_en_cada_formato(self):
        self.cerrar_con_asistente()
        for frase, formato in (("exporta el cierre de caja en excel", "xlsx"), ("dame el cierre de caja en pdf", "pdf"),
                               ("descargar cierre de caja csv", "csv"), ("cierre de caja de hoy en pdf", "pdf")):
            r = interno.responder(self.adm, frase)
            self.assertEqual([d["params"]["formato"] for d in r["descargas"]], [formato], frase)
            self.assertIsNone(r["confirmar"], frase)                       # «cierre de caja» al exportar no cierra nada
        self.assertEqual(len(interno.responder(self.adm, "exportar cierre de caja")["descargas"]), 3)          # sin formato: los tres

    def test_los_archivos_de_los_botones_se_generan_de_verdad(self):
        import reportes
        r = self.cerrar_con_asistente()
        for d in r["descargas"]:
            cid = int(d["ruta"].split("/")[2])
            datos, mime, nombre = reportes.exportar_caja(erp.reporte_caja(1, cid), d["params"]["formato"], "Pits")
            self.assertTrue(datos)
            self.assertTrue(nombre.endswith(d["params"]["formato"]))

    def test_exportar_no_cierra_la_caja_abierta(self):
        interno.confirmar(self.adm, interno.responder(self.adm, "abre la caja con 5000")["confirmar"]["token"], True)
        r = interno.responder(self.adm, "exporta el cierre de caja en excel")
        self.assertIn("todavía está abierta", r["respuesta"])
        self.assertEqual(len(r["descargas"]), 1)
        self.assertTrue(erp.caja_actual(1)["abierta"])

    def test_sin_cierres_o_fecha_inexistente(self):
        self.assertIn("No encontré cierres", interno.responder(self.adm, "exporta el cierre de caja en excel")["respuesta"])
        self.cerrar_con_asistente()
        r = interno.responder(self.adm, "cierre de caja de ayer en pdf")
        self.assertIn("No encontré cierres", r["respuesta"])
        self.assertFalse(r.get("descargas"))
        self.assertIn("No encontré cierres", interno.responder(self.adm, "cierre de caja del 01/01/2020 en excel")["respuesta"])

    def test_pregunta_como_se_exporta_sigue_explicando(self):
        r = interno.responder(self.adm, "¿cómo exporto el cierre de caja en excel?")
        self.assertIn("pedírmelo", r["respuesta"])
        self.assertFalse(r.get("descargas"))

    def test_sin_permiso_de_caja_no_hay_descargas(self):
        a = ctx("atencion", 3)
        a.perms.discard("caja.ver")
        r = interno.responder(a, "exporta el cierre de caja en excel")
        self.assertIn("no tiene permiso", r["respuesta"])
        self.assertFalse(r.get("descargas"))

    def test_fechas_en_el_texto(self):
        self.assertEqual(interno._fecha_en_texto("cierre del 05/03/2024")[:2], ("2024-03-05", "2024-03-05"))
        self.assertEqual(interno._fecha_en_texto("cierre 2024-03-05")[0], "2024-03-05")
        self.assertIsNone(interno._fecha_en_texto("cierre de ayer"))
        self.assertIsNone(interno._fecha_en_texto("cierre del 31/02/2024"))
        self.assertIsNone(interno._fecha_en_texto("cierre del 01/01/2099"))


class TestListaDeFunciones(TestAsistenteInterno):
    def test_que_puedes_hacer_lista_las_funciones_segun_el_rol(self):
        for frase in ("¿Qué puedes hacer?", "que haces", "tus funciones", "para qué sirves"):
            r = interno.responder(self.adm, frase)
            self.assertIn("Esto es lo que puedo hacer", r["respuesta"], frase)
            self.assertIn("exporta el cierre de caja", r["respuesta"], frase)
            self.assertIn("registrar una venta", r["respuesta"], frase)
        a = interno.responder(ctx("atencion", 3), "qué puedes hacer")["respuesta"]
        self.assertNotIn("registrar una venta", a)
        self.assertNotIn("cierre de caja", a)
        self.assertIn("Ayudar", a)

    def test_cada_opcion_sugerida_tras_la_lista_se_entiende(self):
        for op in interno.responder(self.adm, "que puedes hacer")["sugerencias"]:
            self.assertNotIn("No entendí", interno.responder(self.adm, op)["respuesta"], op)
