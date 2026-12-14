"""Motor de búsqueda (busqueda.py): raíces, relleno, tipeos, marcas y los casos reales que fallaron en el chat."""
from helpers import BaseTest  # noqa: F401  (debe ir antes que fastapi)
import os
import sqlite3
import unittest

import busqueda
from base import plegar


def _p(i, nombre, detalle="", precio=1000):
    return {"id": i, "nombre": nombre, "precio": precio, "stock": 5, "marca": "", "categoria": "",
            "nombre_n": plegar(nombre), "detalle_n": plegar(detalle)}


class TestRaiz(unittest.TestCase):
    def test_junta_plurales_generos_y_verbos(self):
        r = busqueda.raiz
        self.assertEqual({r("lavar"), r("lavado"), r("lava"), r("lavados")}, {"lav"})
        self.assertEqual({r("cera"), r("ceras")}, {"cer"})
        self.assertEqual({r("negro"), r("negra"), r("negros")}, {"negr"})
        self.assertEqual(r("tapiz"), r("tapices"))
        self.assertEqual(r("aromatizante"), r("aromatizar"))

    def test_no_junta_palabras_distintas(self):
        r = busqueda.raiz
        self.assertNotEqual(r("cera"), r("ceramico"))
        self.assertNotEqual(r("moto"), r("motor"))
        self.assertNotEqual(r("moto"), r("motorlife"))

    def test_numeros_y_palabras_cortas_quedan_igual(self):
        self.assertEqual(busqueda.raiz("500"), "500")
        self.assertEqual(busqueda.raiz("gel"), "gel")
        self.assertEqual(busqueda.tokens("500ml 1,5l"), ["500", "ml", "1", "5", "l"])


CAT = [
    _p(1, "Motorlife Shampoo Auto 2l", "shampoo para lavar autos"),
    _p(2, "Motorlife Porta Celular para Moto", "soporte"),
    _p(3, "Vonixx Moto-V Limpiador para Motocicletas", "limpia motos"),
    _p(4, "Cera Liquida Brillo", "cera"),
    _p(5, "Cera en Pasta Carnauba", "cera carnauba"),
    _p(6, "Cera Spray Rapida", "cera"),
    _p(7, "Sonax Xtreme Spray+seal", "sellador"),
    _p(8, "Meguiars Citrus Power Cleaner Plus", "limpiador"),
    _p(9, "Esponja Multiuso Lavado", "esponja"),
    _p(10, "Acabado Ceramico", "ceramico"),
    _p(11, "Limpiador Concentrado Motor", "desengrasante de motor"),
]
SIN = [["shampoo", "shampu", "lavado", "jabon"], ["moto", "motos", "motocicleta", "motocicletas"],
       ["cera", "sellador"]]
RELLENO = busqueda.RELLENO


class TestMotor(unittest.TestCase):
    def setUp(self):
        self.ix = busqueda.Indice(CAT, SIN)

    def buscar(self, q, n=5):
        res, corr = self.ix.buscar(busqueda.terminos_de(plegar(q), RELLENO), RELLENO)
        return [CAT[pos]["id"] for _, pos in res[:n]], corr

    def test_relleno_no_se_busca(self):
        self.assertEqual(busqueda.terminos_de("ayuda no se con que poder lavar mi moto", RELLENO), ["lavar", "moto"])
        self.assertEqual(busqueda.terminos_de("i want the wash", RELLENO), ["wash"])

    def test_poder_no_se_corrige_a_power(self):
        ids, corr = self.buscar("no se con que poder lavar")
        self.assertEqual(corr, {})
        self.assertNotIn(8, ids)

    def test_sera_se_corrige_a_cera_y_no_a_seal(self):
        ids, corr = self.buscar("recomendación de sera")
        self.assertEqual(corr, {"sera": "cera"})
        self.assertEqual(set(ids[:3]), {4, 5, 6})

    def test_moto_no_es_la_marca_ni_motor(self):
        ids, _ = self.buscar("moto")
        self.assertIn(3, ids)
        self.assertNotIn(1, ids)                # Motorlife
        ids, _ = self.buscar("motor")
        self.assertEqual(ids[0], 11)
        self.assertNotIn(1, ids)

    def test_cera_no_trae_ceramico_y_el_plural_si_funciona(self):
        ids, _ = self.buscar("ceras")
        self.assertNotIn(10, ids)
        self.assertTrue({4, 5, 6} <= set(ids))      # (el «sellador» entra solo como sinónimo)

    def test_gana_el_que_cumple_todas_las_palabras(self):
        ids, _ = self.buscar("cera pasta carnauba")
        self.assertEqual(ids[0], 5)

    def test_un_tipeo_normal_se_corrige_y_texto_sin_sentido_no_trae_nada(self):
        ids, corr = self.buscar("shanpoo")
        self.assertEqual(corr, {"shanpoo": "shampoo"})
        self.assertEqual(ids[0], 1)
        self.assertEqual(self.buscar("xqzwv"), ([], {}))

    def test_champo_encuentra_shampoo_antes_que_los_parientes_lejanos(self):
        ids, _ = self.buscar("un champo")
        self.assertEqual(ids[0], 1)                         # shampoo
        self.assertLess(ids.index(1), ids.index(9) if 9 in ids else 99)   # antes que la esponja «de lavado»

    def test_catalogo_vacio_no_falla(self):
        ix = busqueda.Indice([], SIN)
        self.assertEqual(ix.buscar(["cera"], RELLENO), ([], {}))

    def test_cada_catalogo_tiene_su_indice(self):
        a, b = [_p(1, "Cera A")], [_p(1, "Shampoo B")]
        ia, ib = busqueda.indice_de(a, []), busqueda.indice_de(b, [])
        self.assertIsNot(ia, ib)
        self.assertIs(ia, busqueda.indice_de(a, []))


@unittest.skipUnless(os.path.exists(os.path.join(os.path.dirname(__file__), "..", "data", "pits.db")), "no está data/pits.db")
class TestCatalogoReal(unittest.TestCase):
    """Las consultas reales que fallaron en el chat, contra el catálogo original de Pits."""

    @classmethod
    def setUpClass(cls):
        con = sqlite3.connect(os.path.join(os.path.dirname(__file__), "..", "data", "pits.db"))
        cls.cat = [_p(i, n, d or "", pr) for i, n, pr, d in con.execute("SELECT id, nombre, precio, detalle FROM productos")]
        con.close()
        import json
        kw = json.load(open(os.path.join(os.path.dirname(__file__), "..", "keywords.json"), encoding="utf-8"))
        grupos = [[plegar(k)] + [plegar(s) for s in v] for k, v in kw.get("sinonimos", {}).items()]
        cls.ix = busqueda.Indice(cls.cat, grupos)

    def top(self, q, n=3):
        res, corr = self.ix.buscar(busqueda.terminos_de(plegar(q), RELLENO), RELLENO)
        return [self.cat[pos]["nombre_n"] for _, pos in res[:n]], corr

    def test_lavar_mi_moto(self):
        nombres, _ = self.top("ayuda no se con que lavar mi moto", 1)
        self.assertIn("moto-v", nombres[0])

    def test_poder_lavar_no_se_convierte_en_power(self):
        nombres, corr = self.top("no se con que poder lavar", 5)
        self.assertEqual(corr, {})
        self.assertFalse(any("power" in n for n in nombres))

    def test_sera_es_cera(self):
        nombres, corr = self.top("recomendación de sera")
        self.assertEqual(corr, {"sera": "cera"})
        self.assertTrue(all("cera" in n for n in nombres))

    def test_shampoo_no_trae_esponjas_ni_cera_trae_ceramicos(self):
        self.assertTrue(all("shampoo" in n for n in self.top("shampoo", 5)[0]))
        self.assertFalse(any("ceramic" in n or "cerámic" in n for n in self.top("cera", 5)[0]))

    def test_un_champo_trae_shampoos(self):
        self.assertTrue(all("shampoo" in n for n in self.top("un champo", 5)[0]))

    def test_want_wash_the_car(self):
        nombres, corr = self.top("i want wash the car")
        self.assertEqual(corr, {})
        self.assertTrue(all("wash" in n for n in nombres))

    def test_desengrasante_motor_no_trae_parabrisas(self):
        self.assertFalse(any("parabrisas" in n for n in self.top("desengrasante motor", 5)[0]))


if __name__ == "__main__":
    unittest.main()
