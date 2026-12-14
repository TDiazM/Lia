"""Asistente con modelo de lenguaje: apagado sin clave, respuestas revisadas, privacidad y caída del servicio. Sin red: se simula el envío."""
import os
import unittest
import urllib.error

from helpers import BaseTest

import erp
import ia

HECHOS = [{"id": 1, "nombre": "Cera Premium", "precio": 12000, "stock": 10, "marca": "X", "categoria": "Ceras", "descripcion": "cera de carnauba"}]
SES = "ws" + "y" * 24


def _resp(texto):
    return {"content": [{"type": "text", "text": texto}]}


class TestIA(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self._envio = ia._enviar
        ia.reiniciar()
        self.llamadas = []
        ia._enviar = self._falso
        self.respuesta = _resp("Te recomiendo la Cera Premium, deja un brillo profundo.")

    def tearDown(self):
        ia._enviar = self._envio
        os.environ.clear(); os.environ.update(self._env)
        ia.reiniciar()

    def _falso(self, cuerpo):
        self.llamadas.append(cuerpo)
        if isinstance(self.respuesta, Exception):
            raise self.respuesta
        return self.respuesta

    def test_sin_clave_esta_apagado_y_no_llama_a_nadie(self):
        os.environ.pop("LIA_IA_CLAVE", None)
        self.assertFalse(ia.activa())
        self.assertIsNone(ia.redactar("cera", HECHOS))
        self.assertEqual(self.llamadas, [])

    def test_con_clave_redacta_con_los_productos_como_unico_material(self):
        os.environ["LIA_IA_CLAVE"] = "clave-de-prueba"
        self.assertIn("Cera Premium", ia.redactar("quiero cera", HECHOS))
        c = self.llamadas[0]
        self.assertIn("$12.000", c["messages"][0]["content"])
        self.assertIn("no lo inventes", c["system"])
        self.assertNotIn("clave-de-prueba", str(c))             # la clave va en la cabecera, nunca en el contenido

    def test_correos_y_telefonos_no_salen_hacia_el_modelo(self):
        os.environ["LIA_IA_CLAVE"] = "k"
        ia.redactar("cera, soy ana@correo.cl y mi fono +56 9 1234 5678", HECHOS)
        enviado = self.llamadas[0]["messages"][0]["content"]
        self.assertNotIn("ana@correo.cl", enviado)
        self.assertNotIn("1234 5678", enviado)

    def test_descarta_respuestas_con_precio_inventado_enlaces_o_muy_largas(self):
        os.environ["LIA_IA_CLAVE"] = "k"
        for mala in ("Cuesta $9.990 hoy", "Mira https://oferta.cl", "x" * 800):
            self.respuesta = _resp(mala)
            self.assertIsNone(ia.redactar("cera", HECHOS), mala[:20])
        self.respuesta = _resp("Cuesta $12.000, buena compra.")
        self.assertIsNotNone(ia.redactar("cera", HECHOS))

    def test_si_el_servicio_falla_se_usa_la_respuesta_de_siempre_y_se_pausa(self):
        os.environ["LIA_IA_CLAVE"] = "k"
        self.respuesta = urllib.error.URLError("sin red")
        for _ in range(ia.FALLOS_PARA_PAUSAR):
            self.assertIsNone(ia.redactar("cera", HECHOS))
        self.assertFalse(ia.activa())                           # en pausa
        self.assertEqual(len(self.llamadas), ia.FALLOS_PARA_PAUSAR)
        self.assertIsNone(ia.redactar("cera", HECHOS))
        self.assertEqual(len(self.llamadas), ia.FALLOS_PARA_PAUSAR)   # en pausa no vuelve a llamar

    def test_tope_diario(self):
        os.environ["LIA_IA_CLAVE"] = "k"
        os.environ["LIA_IA_MAX_DIA"] = "2"
        for _ in range(2):
            self.assertIsNotNone(ia.redactar("cera", HECHOS))
        self.assertIsNone(ia.redactar("cera", HECHOS))
        self.assertEqual(ia.estado()["usadas_hoy"], 2)


class TestIAenElChat(BaseTest):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        app.sesiones.clear()
        app._catalogo_erp.clear()
        self._envio = ia._enviar
        ia.reiniciar()
        u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        erp.crear_producto(1, u, {"codigo": "C1", "nombre": "Cera Premium", "precio": 12000, "stock": 10})
        self.cuerpos = []
        ia._enviar = lambda c: (self.cuerpos.append(c), _resp("Mi recomendación es la Cera Premium."))[1]
        self._env = dict(os.environ)

    def tearDown(self):
        ia._enviar = self._envio
        os.environ.clear(); os.environ.update(self._env)
        ia.reiniciar()
        super().tearDown()

    def test_sin_clave_el_chat_responde_como_siempre(self):
        os.environ.pop("LIA_IA_CLAVE", None)
        r = self.app.procesar_mensaje("s1", "cera", 1)[0]
        self.assertIn("Encontré estas opciones", r)
        self.assertEqual(self.cuerpos, [])

    def test_con_clave_agrega_el_texto_y_mantiene_opciones_y_tarjetas(self):
        os.environ["LIA_IA_CLAVE"] = "k"
        r = self.app.procesar_mensaje("s1", "cera", 1)[0]
        self.assertIn("Mi recomendación es la Cera Premium.", r)
        self.assertIn("[a] Cera Premium - $12.000", r)           # la lista sigue saliendo de la base de datos
        self.assertTrue(self.app.obtener_sesion("s1", 1)["_tarjetas"]["productos"])

    def test_si_el_modelo_inventa_un_precio_el_cliente_ve_la_respuesta_normal(self):
        os.environ["LIA_IA_CLAVE"] = "k"
        ia._enviar = lambda c: _resp("Esta de $1.000 es una ganga")
        r = self.app.procesar_mensaje("s1", "cera", 1)[0]
        self.assertNotIn("ganga", r)
        self.assertIn("Encontré estas opciones", r)


if __name__ == "__main__":
    unittest.main()
