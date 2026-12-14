"""Frases de clientes contra el catálogo real de Pits (data/pits.db): cada una debe traer, entre los 3 primeros, un producto que sirva.
Si el archivo no existe (por ejemplo en otro equipo), se omite. Para agregar un caso, suma una línea a CASOS."""
from helpers import BaseTest  # noqa: F401  (debe ir antes que fastapi)
import json
import os
import sqlite3
import unittest

import busqueda
from base import plegar

AQUI = os.path.dirname(__file__)
DB = os.path.join(AQUI, "..", "data", "pits.db")

# (lo que dice el cliente, [palabras: alguna debe aparecer en el nombre de uno de los 3 primeros])
CASOS=[ # frase del cliente, [palabras esperadas en el top 3 (alguna)]
("mi auto tiene olor a humedad",["sanitiz","ambientador","aroma","bactericida","fresh"]),
("quiero sacar los rayones",["scratch","swirl","polish","pulid","compound","corte","retocador","lapiz"]),
("vidrios empañados",["antiempan","vidrio","glass","clarity","vidros"]),
("necesito algo para los vidrios",["vidrio","glass","vidros"]),
("limpiar el parabrisas",["parabrisas","vidrio","glass","vidros"]),
("faros amarillos",["faro","foco","headlight","restaur","renov"]),
("faros opacos",["faro","foco","headlight","renov"]),
("plasticos desteñidos",["plast","renovador","restaur","trim"]),
("el tablero esta blanco",["tablero","plast","trim","renov","interior","protect"]),
("pintura opaca",["pintura","polish","pulid","brillo","cera","compound","paint","shine"]),
("quiero que brille mi auto",["brillo","shine","cera","wax","detailer","gloss"]),
("proteger la pintura",["sellador","coating","ceramic","cera","wax","protect","paint","ceramico"]),
("como lavar mi auto",["shampoo","lava","wash"]),
("lavar sin agua",["waterless","seco"]),
("lavado en seco",["waterless","seco"]),
("espuma para lavar",["foam","espuma","snow"]),
("snowfoam",["foam","snow","espuma"]),
("limpiar las llantas",["llanta","wheel","neum"]),
("brillo para neumaticos",["neum","tire","llanta"]),
("polvo de frenos en las llantas",["wheel","ferric","iron","llanta","descontaminante","hierro"]),
("quitar oxido",["rust","iron","oxid","ferric","hierro","descontaminante"]),
("quitar alquitran",["tar","alquitr","removedor","remover"]),
("quitar insectos",["bug","insect"]),
("limpiar el cuero",["leather","cuero"]),
("asientos de cuero",["leather","cuero"]),
("cuerina",["leather","cuero","vinilo"]),
("limpiar la alfombra",["carpet","alfombra","tapic","interior"]),
("limpiar el motor",["motor","desengras","engine"]),
("desengrasante",["desengras","degreas","removex"]),
("quitagrasa",["desengras","degreas","removex"]),
("secar el auto",["toalla","drying","seca","dryer","microfibra","towel"]),
("toalla para secar",["toalla","towel","drying","dryer","secado"]),
("gamuza",["toalla","towel","chamois","secad","microfibra","drying"]),
("paño microfibra",["microfibra","paño","pano","microfiber"]),
("guantes para lavar",["guante","mitt","glove","chenille"]),
("balde",["bucket","cubeta","balde"]),
("cubo para lavar",["bucket","cubeta"]),
("manguera",["hose","manguera"]),
("arcilla",["clay"]),
("barra de arcilla",["clay"]),
("cepillo para llantas",["cepillo","brush"]),
("brocha",["brocha","brush","cepillo"]),
("pincel de detailing",["brush","brocha","cepillo","pincel"]),
("esponja",["esponja","sponge","aplicador"]),
("aplicador",["aplicador","applicator"]),
("pulidora",["pulidora","polisher"]),
("necesito pulir mi auto",["pulid","polish","compound","pulimento","pad"]),
("pulir faros",["faro","polish","pulid","headlight"]),
("compuesto abrasivo",["compound","compuesto","polish","corte","cutting"]),
("cera para auto negro",["black","negro"]),
("cera liquida",["cera","wax"]),
("encerar",["cera","wax"]),
("wax",["wax","cera"]),
("sellador ceramico",["ceram","sellador","coating"]),
("coating",["coating"]),
("hidrofobico",["hidro","ceram","sellador","coating","hydro"]),
("proteccion uv",["uv","protect","solar","sellador","cera"]),
("ambientador",["ambientador"]),
("perfume para auto",["ambientador","aroma","fresher","scent","perfume"]),
("mal olor",["ambientador","sanitiz","aroma","fresh"]),
("hongos",["sanitiz","bactericida","moho","antihongo"]),
("desinfectante",["sanitiz","bactericida","desinfect"]),
("limpiador multiuso",["multiuso","limpiador","cleaner"]),
("all purpose cleaner",["multiuso","cleaner","purpose","limpiador"]),
("limpia vidrios",["vidrio","glass","vidros"]),
("cubre asientos",["cubre","asiento"]),
("cobertor para auto",["cobertor","funda"]),
("funda",["cobertor","funda"]),
("bateria",["bateria","battery","terminal","cargador"]),
("cargador de bateria",["cargador","bateria"]),
("kit de lavado",["kit","set","lavado","pack"]),
("regalo",["kit","set","pack","combo"]),
("cromo",["cromo","chrome","metal"]),
("pulir metales",["metal","cromo","polish"]),
("aluminio",["aluminio","metal","alumax","cromo"]),
("pintar",["pintura","paint","lapiz","retocador"]),
("retocar pintura",["lapiz","retocador","retoque","pintura"]),
("arena",["sand"]),
("moto",["moto"]),
("lavar moto",["moto"]),
("quitar olor a cigarro",["ambientador","sanitiz","aroma","olor","fresh","bactericida"]),
("limpiar el volante",["volante","interior","limpiador","leather"]),
("quiero un shampoo ph neutro",["shampoo"]),
("shampo",["shampoo"]),
("shanpu",["shampoo"]),
("champu para autos",["shampoo"]),
("cera en pasta",["pasta","paste"]),
("silicona",["silicon"]),
("silicona para gomas",["silicon","goma","neum","tire","protect"]),
("renovador de plasticos",["plast","renov"]),
("limpiador de tapiz",["tapic","tapiz","tapice","estofado"]),
("tapicería",["tapic","tapiz","tapice"]),
("neumatico",["neum","tire","llanta"]),
("wheel cleaner",["wheel","llanta","neum","rueda"]),
("tire shine",["tire","neum","shine","llanta"]),
("leather cleaner",["leather","cuero"]),
("glass cleaner",["glass","vidrio","vidros"]),
("clay bar",["clay"]),
("iron remover",["iron","ferric","hierro","descontaminante"]),
("black",["black","negro"]),
("foam cannon",["foam","espuma","snow"]),
("car wash",["wash","shampoo"]),
("microfiber towel",["microfib","toalla","towel","pano"]),
("brush",["brush","cepillo","brocha"]),
("polisher",["polisher","pulidora"]),
("ceramic coating",["ceram","coating","sellador"]),
]


@unittest.skipUnless(os.path.exists(DB), "no está data/pits.db")
class TestFrasesDeClientes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app
        con = sqlite3.connect(DB)
        cat = [{"id": i, "nombre": n, "precio": pr, "stock": 5, "marca": "", "categoria": "", "nombre_n": plegar(n), "detalle_n": plegar(d or "")}
               for i, n, pr, d in con.execute("SELECT id, nombre, precio, detalle FROM productos")]
        con.close()
        cls.app, cls.cat, cls._orig = app, cat, app.cargar_catalogo
        app.cargar_catalogo = lambda empresa_id=1: cat

    @classmethod
    def tearDownClass(cls):
        cls.app.cargar_catalogo = cls._orig

    def test_cada_frase_trae_algo_util(self):
        fallos = []
        for frase, esperadas in CASOS:
            top = [r["nombre_n"] for r in self.app.buscar_productos(frase, 5)[:3]]
            if esperadas and not any(e in n for n in top for e in esperadas):
                fallos.append(f"{frase!r} -> {top}")
        self.assertEqual(fallos, [], "frases sin un resultado útil:\n" + "\n".join(fallos))

    def test_lo_que_no_se_vende_no_inventa_resultados(self):
        for frase in ("cloro", "xqzwv", "bus"):
            self.assertEqual(self.app.buscar_productos(frase, 5), [], frase)


if __name__ == "__main__":
    unittest.main()
