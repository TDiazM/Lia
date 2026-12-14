"""Etapa 5: el panel está dividido en un CSS y un JS por sección. Estas pruebas cuidan que no falte ni sobre nada."""
import os
import re
import subprocess
import unittest

from helpers import BaseTest

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(AQUI)
JS = os.path.join(RAIZ, "panel_assets", "js")


def _orden(nombre):
    return int(re.match(r"(\d+)-", nombre).group(1))


class TestPanelDividido(BaseTest):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        with open(os.path.join(RAIZ, "panel.html"), encoding="utf-8") as f:
            self.html = f.read()

    def test_el_html_carga_todos_los_scripts_en_orden_y_ninguno_sobra(self):
        en_html = re.findall(r'<script src="/panel-assets/js/([\w.-]+)\?v=\{\{V\}\}"></script>', self.html)
        en_disco = sorted(os.listdir(JS), key=_orden)
        self.assertEqual(en_html, en_disco)
        self.assertEqual(en_html[-1], "999-iniciar.js")           # el arranque va al final

    def test_no_queda_codigo_en_linea_en_el_panel(self):
        sin_src = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", self.html)
        self.assertEqual(sin_src, [])
        self.assertNotIn("<style>", self.html)
        self.assertIn('href="/panel-assets/panel.css?v={{V}}"', self.html)

    def test_cada_archivo_es_javascript_valido_y_estricto(self):
        node = subprocess.run(["which", "node"], capture_output=True, text=True).stdout.strip()
        for nombre in os.listdir(JS):
            ruta = os.path.join(JS, nombre)
            with open(ruta, encoding="utf-8") as f:
                self.assertTrue(f.read().startswith("'use strict';"), nombre)
            if node:
                r = subprocess.run([node, "--check", ruta], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{nombre}: {r.stderr[:300]}")

    def test_ninguna_funcion_esta_declarada_en_dos_archivos(self):
        vistos = {}
        for nombre in sorted(os.listdir(JS), key=_orden):
            with open(os.path.join(JS, nombre), encoding="utf-8") as f:
                for m in re.finditer(r"^function\s+([\w$]+)\s*\(", f.read(), re.M):
                    self.assertNotIn(m.group(1), vistos, f"{m.group(1)}: {vistos.get(m.group(1))} y {nombre}")
                    vistos[m.group(1)] = nombre

    def test_las_secciones_del_menu_tienen_su_vista(self):
        with open(os.path.join(JS, "150-arranque-y-asistente.js"), encoding="utf-8") as f:
            contenido = f.read()
        import permisos
        for sec in permisos.SECCIONES:
            self.assertIn(sec[0] + ":", contenido, sec[0])

    def test_la_ruta_sirve_el_panel_con_version_y_sin_cache(self):
        r = self.app.panel_gestion()
        cuerpo = r.body.decode()
        self.assertNotIn("{{V}}", cuerpo)
        self.assertRegex(cuerpo, r"/panel-assets/js/00-base\.js\?v=\d+")
        self.assertEqual(r.headers["cache-control"], "no-cache")

    def test_la_version_cambia_si_cambia_un_archivo(self):
        antes = self.app._version_panel()
        ruta = os.path.join(JS, "999-iniciar.js")
        viejo = os.stat(ruta)
        try:
            os.utime(ruta, (viejo.st_atime, max(viejo.st_mtime, __import__('time').time()) + 1000))
            self.assertNotEqual(self.app._version_panel(), antes)
        finally:
            os.utime(ruta, (viejo.st_atime, viejo.st_mtime))


if __name__ == "__main__":
    unittest.main()
