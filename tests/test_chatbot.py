"""Pruebas del chatbot: catálogo/stock del ERP, derivación a una persona y aislamiento entre empresas."""
import unittest

from helpers import BaseTest

import derivaciones
import empresas
import erp

SES = "ws" + "z" * 24            # los identificadores de sesión tienen mínimo 24 caracteres


class TestChatbot(BaseTest):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        app.sesiones.clear()
        app._catalogo_erp.clear()
        self.u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        erp.crear_producto(1, self.u, {"codigo": "C1", "nombre": "Cera Premium", "precio": 12000, "stock": 10, "categoria": "Ceras"})
        erp.crear_producto(1, self.u, {"codigo": "C2", "nombre": "Cera Agotada", "precio": 8000, "stock": 0})
        erp.crear_producto(1, self.u, {"codigo": "C3", "nombre": "Cera Sin Inventario", "precio": 5000})

    def chat(self, texto, sesion="s1", emp=1):
        return self.app.procesar_mensaje(sesion, texto, emp)[0]

    def test_la_busqueda_deja_tarjetas_de_producto_y_sugerencias(self):
        self.chat("cera")
        ex = self.app.obtener_sesion("s1", 1).get("_tarjetas")
        self.assertTrue(ex and ex["productos"])
        p = ex["productos"][0]
        self.assertEqual(p["letra"], "a")
        self.assertIn("$", p["precio"])
        self.assertTrue(p["icono"])
        self.assertIn("microfibra", ex["sugerencias"])          # complemento definido en keywords.json

    def test_endpoint_devuelve_productos_y_no_arrastra_tarjetas(self):
        r = self.app.chat_web(self.app.ChatEntrada(mensaje="cera", session_id="ws1" + "x" * 24, empresa="pits"))
        self.assertTrue(r["productos"])
        r2 = self.app.chat_web(self.app.ChatEntrada(mensaje="carrito", session_id="ws1" + "x" * 24, empresa="pits"))
        self.assertEqual(r2["productos"], [])

    def test_busca_por_compatibilidad_vehicular(self):
        erp.crear_producto(1, self.u, {"codigo": "F1", "nombre": "Filtro de aceite", "precio": 7000, "stock": 4, "compatibilidad": "Toyota Hilux 2015"})
        self.assertIn("Filtro de aceite", self.chat("filtro para hilux"))

    def test_panel_lista_preguntas_sin_respuesta(self):
        import plataforma
        for sid in ("a1", "a2"):
            r = self.chat("pulidora orbital", sesion=sid)
            plataforma.registrar_intercambio("web", sid, "pulidora orbital", r, 1)
        r = self.chat("clima de mañana", sesion="a3")
        plataforma.registrar_intercambio("web", "a3", "clima de mañana", r, 1)
        plataforma.registrar_intercambio("web", "a4", "cera", self.chat("cera", sesion="a4"), 1)
        res = plataforma.preguntas_sin_respuesta(1)
        self.assertEqual(res["items"][0]["pregunta"], "pulidora orbital")
        self.assertEqual(res["items"][0]["veces"], 2)
        self.assertEqual({i["tipo"] for i in res["items"]}, {"producto_no_encontrado", "fuera_de_tema"})
        self.assertNotIn("cera", [i["pregunta"] for i in res["items"]])
        self.assertEqual(plataforma.preguntas_sin_respuesta(2)["items"], [])      # otra empresa no ve estas preguntas

    def test_corrige_errores_de_tipeo(self):
        r = self.chat("quiero sera premium")          # «sera» -> «cera»
        self.assertIn("Cera Premium", r)
        self.assertIn("Entendí", r)
        r2 = self.chat("cerra")
        self.assertIn("Cera Premium", r2)

    def test_no_corrige_lo_que_ya_existe_ni_inventa(self):
        r = self.chat("cera")
        self.assertNotIn("Entendí", r)
        r = self.chat("xqzwv")
        self.assertIn("No encontré", r)

    def test_usa_catalogo_del_erp_con_precio_y_stock_actual(self):
        r = self.chat("cera")
        self.assertIn("Cera Premium", r)
        self.assertIn("$12.000", r)
        self.assertIn("disponible", r)
        self.assertIn("sin stock", r)

    def test_no_inventa_stock_si_no_esta_inicializado(self):
        r = self.chat("cera sin inventario")
        self.assertIn("Cera Sin Inventario", r)
        linea = [l for l in r.splitlines() if "Sin Inventario" in l][0]
        self.assertNotIn("disponible", linea)
        self.assertNotIn("sin stock", linea)

    def test_cambio_de_precio_se_refleja_de_inmediato(self):
        self.chat("cera")
        pid = erp.listar_productos(1, {"q": "Premium"})["items"][0]["id"]
        erp.editar_producto(1, self.u, pid, {"precio": 15000})
        self.assertIn("$15.000", self.chat("cera premium", sesion="s2"))

    def test_venta_actualiza_disponibilidad_en_el_chat(self):
        pid = erp.listar_productos(1, {"q": "Premium"})["items"][0]["id"]
        erp.registrar_salida(1, self.u, pid, 10, "venta mostrador")
        self.assertIn("sin stock", [l for l in self.chat("cera premium").splitlines() if "Premium" in l][0])

    def test_producto_inactivo_no_aparece(self):
        pid = erp.listar_productos(1, {"q": "Premium"})["items"][0]["id"]
        erp.cambiar_estado_producto(1, self.u, pid, False)
        self.assertNotIn("Cera Premium", self.chat("cera"))

    def test_pedir_persona_crea_solicitud_sin_prometer_disponibilidad(self):
        r = self.chat("quiero hablar con una persona")
        self.assertIn("¿Cómo te llamas?", r)                       # primero pide el nombre
        self.assertEqual(derivaciones.listar(1, {})["items"], [])
        r = self.chat("Juan Perez")
        self.assertIn("pendiente de revisión", r)
        self.assertIn("No puedo asegurar cuándo", r)               # no promete atención inmediata
        lista = derivaciones.listar(1, {})["items"]
        self.assertEqual(len(lista), 1)
        self.assertEqual(lista[0]["canal"], "web")
        self.assertEqual(lista[0]["motivo"], "usuario_solicita_persona")
        self.assertEqual(lista[0]["estado"], "pendiente")
        self.assertEqual(lista[0]["contacto_nombre"], "Juan Perez")

    def test_el_nombre_es_obligatorio_y_se_puede_cancelar(self):
        self.chat("quiero hablar con una persona")
        self.assertIn("Necesito tu nombre", self.chat("12345"))
        self.assertEqual(derivaciones.listar(1, {})["items"], [])
        self.chat("quiero hablar con una persona", sesion="s2")
        self.assertIn("Está bien", self.chat("cancelar", sesion="s2"))
        self.assertEqual(derivaciones.listar(1, {})["items"], [])

    def test_repetir_el_pedido_no_se_toma_como_nombre(self):
        self.chat("necesito un asesor")
        self.assertIn("¿Cómo te llamas?", self.chat("hablar con un humano"))
        self.assertEqual(derivaciones.listar(1, {})["items"], [])

    def test_pedirlo_dos_veces_no_duplica(self):
        self.chat("necesito un asesor")
        self.chat("Ana")
        self.chat("hablar con un humano")
        self.assertEqual(len(derivaciones.listar(1, {})["items"]), 1)

    def test_contacto_se_agrega_a_la_solicitud(self):
        self.chat("quiero hablar con un ejecutivo")
        r = self.chat("Juan Perez juan@correo.cl +56 9 1234 5678")
        self.assertIn("Gracias, Juan", r)
        d = derivaciones.listar(1, {})["items"][0]
        self.assertEqual(d["contacto_correo"], "juan@correo.cl")
        self.assertEqual(d["contacto_nombre"], "Juan Perez")
        self.assertEqual(len(derivaciones.listar(1, {})["items"]), 1)

    def test_producto_no_encontrado_ofrece_y_deriva_solo_si_acepta(self):
        r = self.chat("zzzxyz")
        self.assertIn("¿Quieres que dejemos tu consulta", r)
        self.assertEqual(derivaciones.listar(1, {})["items"], [])
        self.chat("si")
        d = derivaciones.listar(1, {})["items"][0]
        self.assertEqual(d["motivo"], "producto_no_encontrado")
        self.assertIn("zzzxyz", d["detalle"])

    def test_rechazar_oferta_no_crea_solicitud(self):
        self.chat("zzzxyz")
        self.chat("no")
        self.assertEqual(derivaciones.listar(1, {})["items"], [])

    def test_busqueda_normal_no_dispara_derivacion(self):
        self.chat("cera")
        self.chat("1")
        self.assertEqual(derivaciones.listar(1, {})["items"], [])

    def test_historial_de_chat_queda_en_la_solicitud(self):
        import plataforma
        self.chat("cera")
        plataforma.registrar_intercambio("web", "s1", "cera", "respuesta", 1)
        self.chat("quiero hablar con una persona")
        self.chat("Ana")
        did = derivaciones.listar(1, {})["items"][0]["id"]
        det = derivaciones.detalle(1, did)
        self.assertTrue(len(det["historial_conversacion"]) >= 2)

    def test_empresas_no_comparten_catalogo_ni_solicitudes(self):
        admin = {"id": 99, "usuario": "root", "rol": "admin", "empresa_id": None}
        r = empresas.crear(admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp"]})
        eid = r["id"] if "id" in r else r["empresa"]["id"]
        erp.crear_producto(eid, self.u, {"codigo": "Z1", "nombre": "Llanta Especial", "precio": 50000, "stock": 3})
        self.assertIn("Llanta Especial", self.chat("llanta", emp=eid))
        self.assertNotIn("Llanta Especial", self.chat("llanta", emp=1, sesion="s9"))
        self.assertNotIn("Cera Premium", self.chat("cera", emp=eid, sesion="s8"))
        self.chat("quiero hablar con una persona", sesion="s7", emp=eid)
        self.chat("Ana", sesion="s7", emp=eid)
        self.assertEqual(len(derivaciones.listar(eid, {})["items"]), 1)
        self.assertEqual(len(derivaciones.listar(1, {})["items"]), 0)

    def test_carrito_y_cotizacion_siguen_funcionando(self):
        self.chat("cera premium")
        self.assertIn("Agregado", self.chat("1"))
        self.assertIn("Cotización generada", self.chat("cotizar"))

    def test_opciones_con_letras_y_seleccion_por_letra(self):
        r = self.chat("cera")
        self.assertIn("[a] ", r)
        self.assertNotIn("[1]", r)
        self.assertIn("Agregado", self.chat("a"))
        self.assertIn("Agregado", self.chat("la b"))
        self.assertIn("Total en carrito", self.chat("a y b"))

    def test_letra_fuera_de_la_lista(self):
        self.chat("cera premium")
        self.assertIn("No existe la opción E", self.chat("e"))

    def test_palabras_normales_no_se_toman_como_letras(self):
        self.chat("cera")
        self.assertNotIn("Agregado", self.chat("dead"))

    def test_pregunta_fuera_de_tema_ofrece_persona_y_la_registra(self):
        for pregunta in ("¿Qué clima hace hoy?", "qué día es mañana", "qué hora es"):
            r = self.chat(pregunta, sesion="ft_" + str(abs(hash(pregunta))))
            self.assertIn("una persona del equipo", r)
        self.chat("si", sesion="ft_" + str(abs(hash("qué hora es"))))
        items = derivaciones.listar(1, {})["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["motivo"], "consulta_fuera_de_tema")

    def test_fuera_de_tema_con_telefono_directo(self):
        self.chat("cómo estará el clima mañana", sesion="ft1")
        r = self.chat("Juan Pérez +56 9 1234 5678", sesion="ft1")
        self.assertIn("contacto", r)
        d = derivaciones.listar(1, {})["items"][0]
        self.assertEqual(d["contacto_telefono"], "+56 9 1234 5678")

    def test_pedir_envio_por_correo_no_busca_productos(self):
        for frase in ("puedes mandarla por correo?", "envíame la cotización por email", "mándamela por whatsapp",
                      "quiero la cotizacion por correo", "la quiero por correo", "al correo por favor"):
            r = self.chat(frase, sesion="env_" + str(abs(hash(frase))))
            self.assertIn("no puedo enviar la cotización", r)
            self.assertNotIn("Encontré estas opciones", r)
        self.chat("ana@correo.cl", sesion="env_" + str(abs(hash("puedes mandarla por correo?"))))
        d = derivaciones.listar(1, {})["items"][0]
        self.assertEqual(d["motivo"], "envio_cotizacion")

    def test_buscar_producto_con_palabra_pasar_no_se_confunde(self):
        self.assertIn("Cera Premium", self.chat("cera premium"))


if __name__ == "__main__":
    unittest.main()


class TestCarritoCompartido(TestChatbot):
    """El carrito del chat y el de la tienda en línea son el mismo: lo que se agrega en uno aparece en el otro."""

    def ids(self):
        return {p["nombre"]: p["id"] for p in erp.listar_productos(1, {})["items"]}

    def fijar(self, pid, n, ses=SES):
        return self.app.carrito_fijar(self.app.CarritoEntrada(session_id=ses, id=pid, cantidad=n))

    def test_lo_agregado_en_la_tienda_aparece_en_el_chat(self):
        pid = self.ids()["Cera Premium"]
        self.fijar(pid, 2)
        self.assertIn("Cera Premium", self.chat("carrito", SES))
        self.assertEqual(self.app.carrito_ver(SES, "pits")["unidades"], 2)

    def test_lo_agregado_en_el_chat_aparece_en_la_tienda(self):
        self.chat("cera premium", SES)
        self.chat("a", SES)
        c = self.app.carrito_ver(SES, "pits")
        self.assertEqual([(i["nombre"], i["cantidad"]) for i in c["items"]], [("Cera Premium", 1)])
        self.assertEqual(c["total"], 12000)

    def test_cambiar_cantidad_quitar_y_vaciar(self):
        pid = self.ids()["Cera Premium"]
        self.fijar(pid, 3)
        self.assertEqual(self.fijar(pid, 1)["unidades"], 1)
        self.assertEqual(self.fijar(pid, 0)["items"], [])
        self.fijar(pid, 2)
        self.assertEqual(self.app.carrito_vaciar(self.app.CarritoEntrada(session_id=SES))["items"], [])

    def test_rechaza_agotados_y_mas_que_el_stock(self):
        from fastapi import HTTPException
        ids = self.ids()
        with self.assertRaises(HTTPException) as e:
            self.fijar(ids["Cera Agotada"], 1)
        self.assertEqual(e.exception.status_code, 409)
        with self.assertRaises(HTTPException):
            self.fijar(ids["Cera Premium"], 11)          # hay 10
        with self.assertRaises(HTTPException) as e:
            self.fijar(999999, 1)
        self.assertEqual(e.exception.status_code, 404)

    def test_cada_sesion_tiene_su_carrito(self):
        pid = self.ids()["Cera Premium"]
        self.fijar(pid, 1, "ana" + "x" * 24)
        self.assertEqual(self.app.carrito_ver("beto" + "y" * 24, "pits")["items"], [])

    def test_cotizar_vacia_el_carrito_que_ve_la_tienda(self):
        self.fijar(self.ids()["Cera Premium"], 1)
        self.chat("cotizar", SES)
        self.assertEqual(self.app.carrito_ver(SES, "pits")["items"], [])

    def test_empresa_inexistente(self):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            self.app.carrito_ver(SES, "noexiste")


class TestPreguntasDeLaHora(TestChatbot):
    """«hora», «uqe hora» y similares no son productos: el chat debe decir que no es su tema, no mostrar productos al azar."""

    def test_hora_y_sus_errores_de_tipeo_no_buscan_productos(self):
        erp.crear_producto(1, self.u, {"codigo": "H1", "nombre": "Asiento Mecanico", "precio": 29990, "stock": 5})
        for q in ["hora", "uqe hora", "qué hora es", "que hora", "horario", "a qué hora abren", "qeu dia es"]:
            self.app.sesiones.clear()
            r = self.chat(q)
            self.assertIn("Eso no lo tengo", r, q)
            self.assertNotIn("Encontré estas opciones", r, q)

    def test_palabras_parecidas_siguen_buscando_productos(self):
        erp.crear_producto(1, self.u, {"codigo": "H2", "nombre": "Cera Ahora Brillo", "precio": 5000, "stock": 5})
        self.assertIn("Cera Ahora Brillo", self.chat("ahora brillo"))


class TestPalabrasSinSentido(TestChatbot):
    """Palabras corrientes («ahora», «ahoira») no deben traer productos solo porque aparecen en alguna descripción."""

    def test_palabra_corriente_o_con_error_no_trae_productos(self):
        erp.crear_producto(1, self.u, {"codigo": "D1", "nombre": "Shampoo Desincrustante", "precio": 44990, "stock": 5,
                                       "descripcion": "Úsalo ahora y notarás la diferencia"})
        for q in ["ahora", "ahoira", "ahorita", "hoy", "gracias", "buenos dias"]:
            self.app.sesiones.clear()
            self.assertNotIn("Encontré estas opciones", self.chat(q), q)

    def test_el_producto_se_sigue_encontrando_y_los_errores_de_producto_se_corrigen(self):
        erp.crear_producto(1, self.u, {"codigo": "D2", "nombre": "Shampoo Desincrustante", "precio": 44990, "stock": 5})
        self.assertIn("Shampoo Desincrustante", self.chat("shampoo ahora"))
        self.app.sesiones.clear()
        self.assertIn("Shampoo Desincrustante", self.chat("shanpoo"))
