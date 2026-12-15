"""Búsquedas sin resultado: se anotan sin datos personales, se agrupan y se pueden descartar."""
from helpers import BaseTest  # noqa: F401  (debe ir antes que fastapi)
from test_vivo import SID, VivoBase

import base
import faltantes
import privacidad
from base import transaccion


class TestFaltantes(VivoBase):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        app.sesiones.clear()

    def chat(self, t, sid=SID):
        return self.app.chat_web(self.app.ChatEntrada(mensaje=t, session_id=sid, empresa="pits"))["respuesta"]

    def test_normaliza_y_quita_datos_personales(self):
        self.assertEqual(faltantes.normalizar("  ¡CLORO   Líquido! "), "cloro liquido")
        self.assertEqual(faltantes.normalizar("cloro juan@correo.cl +56 9 1234 5678"), "cloro")
        self.assertEqual(faltantes.normalizar("ab"), "")
        self.assertEqual(faltantes.normalizar("987654321"), "")

    def test_agrupa_y_ordena_por_veces(self):
        for t in ("Cloro", "cloro!", "CLORO", "pintura roja"):
            faltantes.anotar(1, t)
        r = faltantes.ranking(1)
        self.assertEqual([(x["frase"], x["veces"]) for x in r["items"]], [("cloro", 3), ("pintura roja", 1)])
        self.assertEqual(r["total"], 4)

    def test_cada_empresa_ve_solo_lo_suyo(self):
        faltantes.anotar(1, "cloro")
        self.assertEqual(faltantes.ranking(2)["items"], [])

    def test_el_chat_anota_lo_que_no_encuentra(self):
        self.assertIn("No encontré", self.chat("zzqxw plimpf"))
        self.assertEqual(faltantes.ranking(1)["items"][0]["frase"], "zzqxw plimpf")

    def test_descartar(self):
        faltantes.anotar(1, "cloro")
        self.assertEqual(faltantes.descartar(1, "Cloro"), 1)
        self.assertEqual(faltantes.ranking(1)["items"], [])

    def test_se_borran_a_los_180_dias(self):
        faltantes.anotar(1, "cloro")
        faltantes.anotar(1, "pintura")
        with transaccion() as c:
            c.execute("UPDATE busquedas_sin_resultado SET ultima=? WHERE frase='cloro'", ("2020-01-01T00:00:00",))
        self.assertEqual(privacidad.purgar()["busquedas"], 1)
        self.assertEqual([x["frase"] for x in faltantes.ranking(1)["items"]], ["pintura"])
