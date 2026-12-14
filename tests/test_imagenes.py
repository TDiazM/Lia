"""Etapa 5: el optimizador de imágenes crea copias y nunca modifica los originales."""
import hashlib
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import optimizar_imagenes as oi  # noqa: E402


def _hash(ruta):
    with open(ruta, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class TestOptimizarImagenes(unittest.TestCase):
    def setUp(self):
        from PIL import Image
        self.Image = Image
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        os.makedirs(os.path.join(self.dir, "fotos"))
        # imagen grande con ruido suave (comprime bien en JPEG) y una PNG con colores planos
        import random
        random.seed(1)
        im = Image.new("RGB", (2400, 1800))
        im.putdata([(x % 256, (x // 7) % 256, random.randint(0, 255)) for x in range(2400 * 1800)])
        self.jpg = os.path.join(self.dir, "fotos", "grande.jpg")
        im.save(self.jpg, quality=100)
        self.png = os.path.join(self.dir, "plano.png")
        Image.new("RGB", (800, 600), (200, 30, 30)).save(self.png, compress_level=0)
        with open(os.path.join(self.dir, "notas.txt"), "w") as f:
            f.write("no es imagen")

    def test_crea_copias_mas_livianas_y_no_toca_originales(self):
        antes = {self.jpg: _hash(self.jpg), self.png: _hash(self.png)}
        r = oi.procesar(self.dir)
        self.assertEqual(r["revisadas"], 2)
        self.assertEqual(r["optimizadas"], 2)
        self.assertGreater(r["ahorro_bytes"], 0)
        for ruta, h in antes.items():
            self.assertEqual(_hash(ruta), h)            # originales intactos
        c1 = os.path.join(self.dir, oi.SALIDA, "fotos", "grande.jpg")
        c2 = os.path.join(self.dir, oi.SALIDA, "plano.png")
        self.assertLess(os.path.getsize(c1), os.path.getsize(self.jpg))
        self.assertLess(os.path.getsize(c2), os.path.getsize(self.png))

    def test_reduce_el_tamano_maximo(self):
        oi.procesar(self.dir, maximo=1000)
        with self.Image.open(os.path.join(self.dir, oi.SALIDA, "fotos", "grande.jpg")) as im:
            self.assertEqual(max(im.size), 1000)

    def test_si_no_mejora_no_guarda_copia(self):
        oi.procesar(self.dir)                           # primera pasada
        copia = os.path.join(self.dir, oi.SALIDA, "plano.png")
        # una imagen ya mínima no debe generar copia
        chica = os.path.join(self.dir, "chica.png")
        self.Image.new("RGB", (4, 4), (1, 2, 3)).save(chica, optimize=True)
        r = oi.optimizar_archivo(chica, os.path.join(self.dir, "salida_chica.png"))
        self.assertIsNone(r)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "salida_chica.png")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "salida_chica.png.tmp")))
        self.assertTrue(os.path.exists(copia))

    def test_no_vuelve_a_procesar_su_propia_carpeta_de_salida(self):
        oi.procesar(self.dir)
        r = oi.procesar(self.dir)
        self.assertEqual(r["revisadas"], 2)             # no cuenta imagenes_optimizadas/

    def test_solo_ver_no_crea_nada(self):
        r = oi.procesar(self.dir, solo_ver=True)
        self.assertEqual(r["revisadas"], 2)
        self.assertFalse(os.path.exists(os.path.join(self.dir, oi.SALIDA)))

    def test_archivo_danado_se_informa_y_continua(self):
        with open(os.path.join(self.dir, "roto.jpg"), "wb") as f:
            f.write(b"no soy una imagen")
        r = oi.procesar(self.dir)
        self.assertEqual(r["revisadas"], 3)
        self.assertEqual(r["optimizadas"], 2)
        self.assertTrue(any(isinstance(d, str) and d.startswith("error") for _, d in r["detalle"]))

    def test_carpeta_sin_imagenes(self):
        vacia = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, vacia, True)
        self.assertEqual(oi.main([vacia]), 0)
        self.assertFalse(os.path.exists(os.path.join(vacia, oi.SALIDA)))


if __name__ == "__main__":
    unittest.main()
