"""Fotos de productos en la tienda: el servidor las publica y la página las muestra (con la inicial como respaldo)."""
import os
import shutil
import tempfile
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestFotosTienda(unittest.TestCase):
    def test_la_pagina_usa_el_campo_imagen_y_solo_rutas_de_img_productos(self):
        with open(os.path.join(RAIZ, "demo-tienda.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn("p.imagen", html)
        self.assertIn(r"/^\/img\/productos\/[\w.-]+$/", html)          # nunca javascript: ni sitios ajenos
        self.assertIn("foto.alt", html)                                 # texto alternativo
        self.assertIn("foto.remove()", html)                            # si falla, queda la inicial

    def test_el_servidor_publica_la_carpeta_img(self):
        with open(os.path.join(RAIZ, "app.py"), encoding="utf-8") as f:
            self.assertIn('app.mount("/img"', f.read())

    def test_nombre_de_archivo_y_busqueda_de_la_foto(self):
        import tienda
        self.assertEqual(tienda.nombre_foto("Ambientador Chemical Guys Chuy Bubblegum (chicle)"),
                         "ambientador-chemical-guys-chuy-bubblegum-chicle")
        carpeta = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, carpeta, True)
        open(os.path.join(carpeta, "cera-premium.webp"), "wb").close()
        antes = (tienda.IMG_DIR, dict(tienda._fotos))
        self.addCleanup(lambda: (setattr(tienda, "IMG_DIR", antes[0]), tienda._fotos.update(antes[1])))
        tienda.IMG_DIR = carpeta
        tienda._fotos.update(mtime=None, mapa={})
        self.assertEqual(tienda._foto("Cera Premium"), "/img/productos/cera-premium.webp")
        self.assertIsNone(tienda._foto("Producto sin foto"))


if __name__ == "__main__":
    unittest.main()
