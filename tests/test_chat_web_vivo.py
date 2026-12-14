"""La página del chatbot web (index.html) también debe permitir hablar con una persona: mismo tipo de sesión y consulta de mensajes que el widget."""
import os
import re
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestChatWebVivo(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(RAIZ, "index.html"), encoding="utf-8") as f:
            self.html = f.read()

    def test_usa_sesion_de_128_bits_compatible_con_atencion_en_vivo(self):
        self.assertIn("/^w[0-9a-f]{32}$/", self.html)
        self.assertNotIn("'web_'", self.html)          # el formato antiguo no puede leer mensajes del trabajador
        self.assertIn("getRandomValues(b)", self.html)

    def test_consulta_mensajes_y_los_muestra_como_texto(self):
        self.assertIn("/api/chat/mensajes", self.html)
        self.assertIn("burbujaPersona", self.html)
        self.assertRegex(self.html, r"escapeHtml\(texto\)")      # nunca HTML del trabajador

    def test_el_formato_coincide_con_el_del_servidor(self):
        import atencion
        self.assertTrue(atencion.es_sesion_viva("w" + "0f" * 16))
        self.assertTrue(re.fullmatch(atencion._SESION_VIVA.pattern, "w" + "ab" * 16))


if __name__ == "__main__":
    unittest.main()
