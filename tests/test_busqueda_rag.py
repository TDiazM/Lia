"""Búsqueda de productos del chatbot: los productos que cumplen todas las palabras van primero y las palabras raras pesan más."""
from helpers import BaseTest  # noqa: F401  (debe ir antes que fastapi)
import unittest

from base import plegar


def _p(i, nombre, detalle="", precio=1000, stock=5, marca="", categoria=""):
    return {"id": i, "nombre": nombre, "precio": precio, "stock": stock, "marca": marca, "categoria": categoria,
            "nombre_n": plegar(nombre), "detalle_n": plegar(detalle)}


CATALOGO = [
    _p(1, "Cera Express Líquida Brillo", "cera liquida para auto", precio=9000),
    _p(2, "Black Wax Premium Cera para Autos Negros", "cera para autos negros", precio=15000),
    _p(3, "Toalla Microfibra Borde Negro 40x40", "toalla negra", precio=3000),
    _p(4, "Cera Pasta con Carnauba 230g", "cera en pasta carnauba", precio=12000, stock=2),
    _p(5, "Cera Rápida en Spray Carnauba", "mantenimiento", precio=8000),
    _p(6, "Limpiador de Tapicería y Alfombras", "limpia tapiceria", precio=7000),
    _p(7, "Limpiador de Parabrisas", "vidrios", precio=2500),
    _p(8, "Shampoo Ph Neutro 1,5 L", "lavado de autos", precio=6000),
    _p(10, "Motorlife Porta Celular", "soporte", precio=7000),
    _p(11, "Vonixx Moto-V Limpiador para Motocicletas", "limpia motos", precio=11990),
    _p(12, "Acabado Ceramico Spray", "ceramico", precio=15000),
]


class TestBusquedaRecuperacion(unittest.TestCase):
    def setUp(self):
        import app
        self.app = app
        self.original = app.cargar_catalogo
        app.cargar_catalogo = lambda empresa_id=1: CATALOGO
        self.addCleanup(setattr, app, "cargar_catalogo", self.original)

    def ids(self, consulta, n=5):
        return [r["id"] for r in self.app.buscar_productos(consulta, n)]

    def test_el_que_cumple_todas_las_palabras_va_primero(self):
        self.assertEqual(self.ids("cera en pasta carnauba")[0], 4)
        self.assertEqual(self.ids("cera para auto negro")[0], 2)

    def test_una_sola_palabra_sigue_funcionando_igual(self):
        self.assertEqual(set(self.ids("cera")), {1, 2, 4, 5})
        self.assertEqual(self.ids("shampoo"), [8])

    def test_producto_que_cumple_con_sinonimo_igual_aparece(self):
        self.assertIn(6, self.ids("limpia tapiz"))             # «tapiz» ~ «tapicería»

    def test_no_devuelve_productos_sin_relacion(self):
        self.assertEqual(self.ids("zzzz"), [])
        self.assertNotIn(7, self.ids("cera pasta"))

    def test_contexto_para_ia_trae_hechos_de_la_base(self):
        h = self.app.contexto_para_ia("cera pasta carnauba", 2)
        self.assertEqual(h[0]["id"], 4)
        self.assertEqual((h[0]["precio"], h[0]["stock"]), (12000, 2))      # precio y stock salen del catálogo
        self.assertLessEqual(len(h[0]["descripcion"]), 300)
        self.assertEqual(set(h[0]), {"id", "nombre", "precio", "stock", "marca", "categoria", "descripcion"})

    def test_relleno_en_ingles_no_se_corrige_a_otra_palabra(self):
        # «i want wash the car» llegó a mostrar «Entendí «anti»»: «want» se parecía a «anti»
        self.assertEqual(self.app.correcciones_de("i want wash the car"), {})
        self.assertEqual(self.app.correcciones_de("want"), {})

    def test_ante_dos_correcciones_igual_de_parecidas_gana_la_mas_usada(self):
        # «sera» se parece igual a «cera» y a «seal»; en el catálogo «cera» aparece en muchos más productos
        extra = CATALOGO + [_p(9, "Sonax Xtreme Spray+seal", "sellador", precio=16990)]
        self.app.cargar_catalogo = lambda empresa_id=1: extra
        self.assertEqual(self.app.correcciones_de("recomendación de sera"), {"sera": "cera"})

    def test_palabra_corta_no_coincide_con_la_marca_ni_con_otra_palabra_mas_larga(self):
        ids = self.ids("moto")
        self.assertEqual(ids, [11])                    # «Motorlife» no es «moto»; «motocicletas» sí (sinónimo)
        self.assertNotIn(12, self.ids("cera"))         # «cera» no encuentra «ceramico»
        self.assertIn(4, self.ids("ceras"))            # pero sí el plural

    def test_palabras_de_relleno_no_cuentan_como_busqueda(self):
        self.assertEqual(self.app.expandir_terminos("ayuda no se con que lavar mi moto")[0], ["lavar", "moto"])
        self.assertEqual(self.ids("ayuda no se con que lavar mi moto")[0], 11)

    def test_la_alternativa_barata_es_del_mismo_tipo_que_lo_pedido(self):
        # un shampoo no se compara con una esponja de «lavado», aunque «lavado» sea sinónimo de shampoo
        hechos = [{"id": 1, "nombre": "Vonixx V-Floc Shampoo Concentrado", "precio": 22990, "stock": 5, "marca": "", "categoria": "", "descripcion": ""},
                  {"id": 2, "nombre": "Sonax Esponja Multiuso Lavado", "precio": 3590, "stock": 5, "marca": "", "categoria": "", "descripcion": ""},
                  {"id": 3, "nombre": "Vintex Shampoo Ph Neutro", "precio": 5990, "stock": 5, "marca": "", "categoria": "", "descripcion": ""}]
        import ia
        t = ia.recomendacion_local(hechos, self.app._comparable_con("shampoo"))
        self.assertIn("Vintex Shampoo Ph Neutro", t)
        self.assertNotIn("Esponja", t)
        t2 = ia.recomendacion_local(hechos[:2], self.app._comparable_con("shampoo"))
        self.assertNotIn("Esponja", t2)

    def test_frases_de_varias_palabras_se_entienden_completas(self):
        self.assertEqual(self.app.expandir_terminos("lavar sin agua")[0], ["lavar", "waterless"])
        self.assertEqual(self.app.expandir_terminos("lavado en seco")[0], ["waterless"])
        self.assertEqual(self.app.expandir_terminos("quitar polvo de freno")[0], ["freno"])

    def test_los_tipeos_normales_se_siguen_corrigiendo(self):
        self.assertEqual(self.app.correcciones_de("shanpoo"), {"shanpoo": "shampoo"})


if __name__ == "__main__":
    unittest.main()
