"""Mejoras de la atención en vivo: nombres plausibles, avisos de respuesta, carrito junto al chat, corregir nombre y respuestas rápidas."""
import json

from helpers import BaseTest  # noqa: F401  (debe ir antes que fastapi)
from test_vivo import SID, SID2, VivoBase, rutas_token

import atencion
import derivaciones
import empresas
import erp
from base import ErrorNegocio


class TestNombrePlausible(VivoBase):
    def setUp(self):
        super().setUp()
        import app
        self.app = app

    def test_acepta_nombres_reales(self):
        for n in ("Pedro Soto", "María José", "Tomás", "Ana-María", "me llamo Juan Pérez", "O'Higgins"):
            self.assertIsNotNone(self.app._datos_para_persona(n), n)

    def test_rechaza_comandos_productos_y_preguntas(self):
        for n in ("carrito", "cotizar", "hola", "shampoo", "¿tienen cera?", "quiero cotizar", "12345", "ver carrito", "ayuda", "gracias"):
            self.assertIsNone(self.app._datos_para_persona(n), n)

    def test_el_bot_vuelve_a_preguntar_el_nombre_y_guarda_el_real(self):
        app = self.app
        app.sesiones.clear()
        chat = lambda t: app.chat_web(app.ChatEntrada(mensaje=t, session_id=SID, empresa="pits"))  # noqa: E731
        self.assertIn("¿Cómo te llamas?", chat("quiero hablar con una persona")["respuesta"])
        self.assertIn("Necesito tu nombre", chat("carrito")["respuesta"])         # antes «carrito» quedaba como nombre
        r = chat("Pedro Soto")
        self.assertIn("No puedo asegurar", r["respuesta"])
        self.assertEqual(derivaciones.listar(1, {})["items"][0]["contacto_nombre"], "Pedro Soto")


class TestAvisos(VivoBase):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        app.sesiones.clear()

    def test_nueva_sin_tomar_avisa_a_todos(self):
        self.nueva()
        a = atencion.avisos(1, self.ana["id"])
        self.assertEqual((a["nuevas"], a["respuestas"], a["para_mi"]), (1, 0, 1))
        self.assertEqual(a["items"][0]["tipo"], "nueva")

    def test_respuesta_del_cliente_avisa_solo_a_quien_atiende_y_se_apaga_al_responder(self):
        d = self.nueva()
        atencion.tomar(1, self.ana, d["id"])
        self.assertEqual(atencion.avisos(1, self.ana["id"])["para_mi"], 0)             # ya la tomó: no hay nada nuevo
        atencion.mensaje_cliente(1, SID, "¿tienen cera?")
        mia = atencion.avisos(1, self.ana["id"])
        self.assertEqual((mia["respuestas"], mia["para_mi"]), (1, 1))
        self.assertTrue(mia["items"][0]["mia"])
        otro = atencion.avisos(1, self.beto["id"])
        self.assertEqual(otro["para_mi"], 0)                                           # a Beto no le corresponde
        self.assertFalse(otro["items"][0]["mia"])
        atencion.responder(1, self.ana, d["id"], "Sí, tenemos")
        self.assertEqual(atencion.avisos(1, self.ana["id"])["para_mi"], 0)             # al responder el aviso se apaga

    def test_no_incluye_el_texto_de_los_mensajes(self):
        d = self.nueva()
        atencion.tomar(1, self.ana, d["id"])
        atencion.mensaje_cliente(1, SID, "mi secreto 123")
        self.assertNotIn("secreto", json.dumps(atencion.avisos(1, self.ana["id"]), ensure_ascii=False))

    def test_las_cerradas_no_avisan(self):
        d = self.nueva()
        atencion.tomar(1, self.ana, d["id"])
        atencion.mensaje_cliente(1, SID, "hola")
        atencion.cerrar(1, self.ana, d["id"], "Resuelto por el chat")
        self.assertEqual(atencion.avisos(1, self.ana["id"])["items"], [])

    def test_cada_empresa_ve_solo_lo_suyo(self):
        self.nueva()
        admin = self.usuario("root", "admin")
        r = empresas.crear(admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp", "ventas", "chatbot", "flujo"]})
        otra = r["id"] if "id" in r else r["empresa"]["id"]
        self.assertEqual(atencion.avisos(otra, None)["items"], [])


class TestContextoYNombre(VivoBase):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        app.sesiones.clear()
        app._catalogo_erp.clear()
        erp.crear_producto(1, self.dueno, {"codigo": "C1", "nombre": "Cera Premium", "precio": 12000, "stock": 10})

    def chat(self, texto, sesion=SID):
        return self.app.chat_web(self.app.ChatEntrada(mensaje=texto, session_id=sesion, empresa="pits"))

    def test_muestra_el_carrito_agrupado_con_total(self):
        self.chat("cera")
        self.chat("a")
        self.chat("a")
        d = self.nueva()
        r = atencion.contexto_cliente(1, d["id"])
        self.assertEqual(len(r["carrito"]), 1)
        self.assertEqual((r["carrito"][0]["nombre"], r["carrito"][0]["cantidad"]), ("Cera Premium", 2))
        self.assertEqual(r["total"], 24000)

    def test_sin_carrito_o_sin_sesion_viva_devuelve_vacio(self):
        self.assertEqual(atencion.contexto_cliente(1, self.nueva(SID2)["id"]), {"carrito": [], "total": 0})
        self.assertEqual(atencion.contexto_cliente(1, self.nueva("tot_" + "a" * 20, canal="totem")["id"]), {"carrito": [], "total": 0})

    def test_no_se_ve_el_contexto_de_otra_empresa(self):
        d = self.nueva()
        admin = self.usuario("root", "admin")
        r = empresas.crear(admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp", "ventas", "chatbot", "flujo"]})
        otra = r["id"] if "id" in r else r["empresa"]["id"]
        with self.assertRaises(ErrorNegocio) as cm:
            atencion.contexto_cliente(otra, d["id"])
        self.assertEqual(cm.exception.status, 404)

    def test_corregir_nombre(self):
        d = self.nueva(nombre="carrito") if False else derivaciones.crear(1, "web", SID, "usuario_solicita_persona", "", {"nombre": "carrito"})
        r = atencion.corregir_nombre(1, self.ana, d["id"], "  Pedro   Soto ")
        self.assertEqual(r["contacto_nombre"], "Pedro Soto")
        self.assertEqual(derivaciones.detalle(1, d["id"])["contacto_nombre"], "Pedro Soto")
        with self.assertRaises(ErrorNegocio):
            atencion.corregir_nombre(1, self.ana, d["id"], "x")

    def test_corregir_nombre_deja_registro_y_respeta_la_empresa(self):
        d = self.nueva()
        atencion.corregir_nombre(1, self.ana, d["id"], "Juan Pérez")
        import base
        with base.lectura() as c:
            f = c.execute("SELECT detalle FROM auditoria WHERE accion='derivacion.nombre'").fetchone()
        self.assertIn("Juan", str(f[0]))
        admin = self.usuario("root", "admin")
        r = empresas.crear(admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp", "ventas", "chatbot", "flujo"]})
        otra = r["id"] if "id" in r else r["empresa"]["id"]
        with self.assertRaises(ErrorNegocio):
            atencion.corregir_nombre(otra, self.ana, d["id"], "Intruso")


class TestRespuestasRapidas(VivoBase):
    def test_por_defecto_hay_frases_utiles(self):
        r = atencion.respuestas_rapidas(1)
        self.assertGreaterEqual(len(r), 4)
        self.assertTrue(all(isinstance(x, str) and x for x in r))

    def test_cada_empresa_puede_editarlas(self):
        empresas.guardar_config(self.dueno, 1, {"respuestas_rapidas": ["Hola {x}", "  ", "Un momento"]})
        self.assertEqual(atencion.respuestas_rapidas(1), ["Hola {x}", "Un momento"])
        empresas.guardar_config(self.dueno, 1, {"respuestas_rapidas": "Primera\nSegunda\n\n"})
        self.assertEqual(atencion.respuestas_rapidas(1), ["Primera", "Segunda"])

    def test_limites(self):
        with self.assertRaises(ErrorNegocio):
            empresas.guardar_config(self.dueno, 1, {"respuestas_rapidas": ["a"] * 13})
        with self.assertRaises(ErrorNegocio):
            empresas.guardar_config(self.dueno, 1, {"respuestas_rapidas": 5})
        with self.assertRaises(ErrorNegocio):
            empresas.guardar_config(self.dueno, 1, {"respuestas_rapidas": ["x" * 300]})     # máximo 200 caracteres por frase

    def test_si_la_lista_queda_vacia_vuelven_las_de_base(self):
        empresas.guardar_config(self.dueno, 1, {"respuestas_rapidas": ["Una"]})
        empresas.guardar_config(self.dueno, 1, {"respuestas_rapidas": []})
        self.assertEqual(atencion.respuestas_rapidas(1), list(atencion.RESPUESTAS_RAPIDAS_BASE))


class TestRutasMejoras(VivoBase):
    def setUp(self):
        super().setUp()
        import rutas_panel
        from test_rutas import FastAPI
        self.app = FastAPI()
        rutas_panel.registrar(self.app)
        self.d = self.nueva()

    def llamar(self, metodo, ruta, u=None, datos=None):
        from test_rutas import RutasBase
        rb = RutasBase.__new__(RutasBase)
        rb.app = self.app
        return RutasBase.llamar(rb, metodo, ruta, rutas_token(u) if u else None, "", datos)

    def codigo(self, *a, **k):
        from fastapi import HTTPException
        try:
            self.llamar(*a, **k)
        except HTTPException as e:
            return e.status_code
        return 200

    def test_permisos_de_las_rutas_nuevas(self):
        did = self.d["id"]
        for ruta in ("avisos", "respuestas-rapidas", f"{did}/contexto"):
            self.assertEqual(self.codigo("GET", "/api/panel/derivaciones/" + ruta), 401, ruta)
            self.assertEqual(self.codigo("GET", "/api/panel/derivaciones/" + ruta, self.vende), 403, ruta)
            self.assertEqual(self.codigo("GET", "/api/panel/derivaciones/" + ruta, self.ana), 200, ruta)
        self.assertEqual(self.codigo("POST", f"/api/panel/derivaciones/{did}/contacto", self.vende, datos={"nombre": "Zoe"}), 403)
        self.assertEqual(self.codigo("POST", f"/api/panel/derivaciones/{did}/contacto", self.ana, datos={"nombre": "Zoe Díaz"}), 200)

    def test_guardar_respuestas_rapidas_solo_quien_configura_el_chatbot(self):
        self.assertEqual(self.codigo("PUT", "/api/panel/derivaciones/respuestas-rapidas", self.ana, datos={"respuestas": ["Hola"]}), 403)
        self.assertEqual(self.codigo("PUT", "/api/panel/derivaciones/respuestas-rapidas", self.dueno, datos={"respuestas": ["Hola", "Chao"]}), 200)
        r = self.llamar("GET", "/api/panel/derivaciones/respuestas-rapidas", self.ana)
        self.assertEqual(r["respuestas"], ["Hola", "Chao"])

    def test_los_avisos_no_se_guardan_en_cache(self):
        r = self.llamar("GET", "/api/panel/derivaciones/avisos", self.ana)
        self.assertIn("no-store", r.headers.get("cache-control", ""))
        self.assertEqual(json.loads(r.body)["nuevas"], 1)
