"""Categorías sugeridas para productos, fotos en el tótem y panel sin selector de empresa para el admin general."""
import os

from helpers import BaseTest

import base
import erp
import sugerir_categorias as sc

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def leer(*ruta):
    with open(os.path.join(RAIZ, *ruta), encoding="utf-8") as f:
        return f.read()


class TestReglas(BaseTest):
    def test_palabras_completas_no_parciales(self):
        self.assertEqual(sc.sugerir("Motorlife Cubre Volante Classic"), "Interior y tapiz")      # «moto» no debe coincidir con «Motorlife»
        self.assertEqual(sc.sugerir("Porta Celular para Moto"), "Herramientas y accesorios")
        self.assertEqual(sc.sugerir("Casco Integral"), "Moto")
        self.assertEqual(sc.sugerir("Shampoo Auto 2l"), "Lavado y shampoo")
        self.assertEqual(sc.sugerir("Set 4 Paños Microfibra"), "Microfibras, paños y esponjas")
        self.assertEqual(sc.sugerir("Cera Pasta Carnauba"), "Ceras y protección")
        self.assertEqual(sc.sugerir("Producto Misterioso 123"), "")

    def test_propuesta_no_toca_lo_que_ya_tiene_categoria(self):
        u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        mk = lambda cod, nom, cat: erp.crear_producto(1, u, {"codigo": cod, "nombre": nom, "precio": 1000, "stock": 1, "categoria": cat, "marca": "X", "ubicacion": "B", "stock_minimo": 0})  # noqa: E731
        a = mk("A1", "Shampoo Neutro", "")
        b = mk("A2", "Cera Premium", "products_export_1")
        c = mk("A3", "Microfibra Suave", "Mi categoría propia")
        mk("A4", "Cosa Rara", "")
        cambios = {x["id"]: x["despues"] for x in sc.propuesta(1)}
        self.assertEqual(cambios, {a["id"]: "Lavado y shampoo", b["id"]: "Ceras y protección"})
        self.assertIn(c["id"], {x["id"] for x in sc.propuesta(1, todas=True)})
        self.assertEqual(sc.aplicar(1, sc.propuesta(1)), 2)
        with base.lectura() as cx:
            cat = cx.execute("SELECT categoria FROM erp_productos WHERE id=?", (a["id"],)).fetchone()[0]
            prop = cx.execute("SELECT categoria FROM erp_productos WHERE id=?", (c["id"],)).fetchone()[0]
            aud = cx.execute("SELECT COUNT(*) FROM auditoria WHERE accion='catalogo.categorias_sugeridas'").fetchone()[0]
        self.assertEqual((cat, prop, aud), ("Lavado y shampoo", "Mi categoría propia", 1))
        self.assertEqual(sc.propuesta(1), [])                                                    # idempotente


class TestArchivosDelFrontend(BaseTest):
    def test_totem_usa_fotos_reales_con_respaldo(self):
        cat, tot = leer("totem", "catalogo.js"), leer("totem", "totem.js")
        self.assertIn("imagenHTML", cat)
        self.assertIn("foto-real", cat)
        self.assertNotIn("C.imagenSVG(p)", tot)               # el tótem ya no dibuja siempre el ícono
        self.assertIn(r"/^\/img\/productos\/[\w.-]+$/", cat)  # solo rutas propias, nunca una URL externa
        self.assertIn(".foto-real", leer("totem", "totem.css"))

    def test_el_admin_general_no_elige_empresa_en_el_panel(self):
        js = leer("panel_assets", "js", "150-arranque-y-asistente.js")
        self.assertNotIn("sel-emp", js)
        self.assertNotIn("Empresa que estás viendo", js)
