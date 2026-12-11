"""Tienda en línea: catálogo público con filtros, y pedidos que se registran como venta de la «Tienda web»."""
import unittest

from helpers import BaseTest

import empresas
import erp
import tienda
from base import ErrorNegocio


class TestTienda(BaseTest):
    def setUp(self):
        super().setUp()
        self.u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        mk = lambda cod, nom, precio, stock, cat, marca: erp.crear_producto(1, self.u, {"codigo": cod, "nombre": nom, "precio": precio, "stock": stock, "categoria": cat, "marca": marca, "ubicacion": "Bodega 1", "stock_minimo": 4})  # noqa: E731
        self.sh = mk("S1", "Shampoo Neutro 500 ml", 5990, 10, "Lavado", "Vintex")
        self.sh2 = mk("S2", "Shampoo Concentrado 1,5 L", 22990, 3, "Lavado", "Vonixx")
        self.ce = mk("C1", "Cera Premium", 12000, 8, "Protección", "Vintex")
        self.ag = mk("A1", "Pulidor Agotado", 9000, 0, "Protección", "Sonax")
        erp.cambiar_estado_producto(1, self.u, mk("X1", "Producto Oculto", 100, 5, "Lavado", "Vintex")["id"], False)

    def nombres(self, **f):
        return [p["nombre"] for p in tienda.productos(1, f)["items"]]

    def test_solo_productos_activos_y_sin_datos_internos(self):
        r = tienda.productos(1, {})
        self.assertEqual(r["total"], 4)
        self.assertNotIn("Producto Oculto", self.nombres())
        for p in r["items"]:
            self.assertFalse({"ubicacion", "stock", "stock_minimo", "codigo", "costo"} & set(p), "no debe exponer datos internos")

    def test_filtros_de_busqueda_marca_categoria_precio_y_disponibilidad(self):
        self.assertEqual(self.nombres(q="shampoo"), ["Shampoo Concentrado 1,5 L", "Shampoo Neutro 500 ml"])
        self.assertEqual(self.nombres(marca="vonixx"), ["Shampoo Concentrado 1,5 L"])
        self.assertEqual(sorted(self.nombres(categoria="Protección")), ["Cera Premium", "Pulidor Agotado"])
        self.assertEqual(self.nombres(precio_min="10000", precio_max="20000"), ["Cera Premium"])
        self.assertNotIn("Pulidor Agotado", self.nombres(disponibles="1"))
        self.assertEqual(self.nombres(q="shampoo", marca="Vintex", precio_max="6000", disponibles="1"), ["Shampoo Neutro 500 ml"])

    def test_orden_y_paginacion(self):
        self.assertEqual(self.nombres(orden="precio_desc")[0], "Shampoo Concentrado 1,5 L")
        self.assertEqual(self.nombres(orden="precio_asc")[0], "Shampoo Neutro 500 ml")
        r = tienda.productos(1, {"por_pagina": 2, "pagina": 2, "orden": "precio_asc"})
        self.assertEqual((r["total"], len(r["items"])), (4, 2))

    def test_texto_de_disponibilidad(self):
        por = {p["nombre"]: p for p in tienda.productos(1, {})["items"]}
        self.assertEqual(por["Shampoo Neutro 500 ml"]["estado_texto"], "Disponible")
        self.assertEqual(por["Shampoo Concentrado 1,5 L"]["estado_texto"], "Quedan 3")
        self.assertEqual(por["Pulidor Agotado"]["estado_texto"], "Agotado")
        self.assertEqual(por["Pulidor Agotado"]["max"], 0)

    def test_opciones_de_filtro(self):
        f = tienda.filtros(1)
        self.assertEqual([c["nombre"] for c in f["categorias"]][:2], ["Lavado", "Protección"])
        self.assertIn("Vintex", [m["nombre"] for m in f["marcas"]])
        self.assertEqual((f["precio_min"], f["precio_max"]), (5990, 22990))

    def test_valores_raros_en_filtros_no_rompen(self):
        self.assertEqual(self.nombres(q="'; DROP TABLE erp_productos; --"), [])
        self.assertEqual(tienda.productos(1, {})["total"], 4)
        with self.assertRaises(ErrorNegocio):
            tienda.productos(1, {"precio_min": "abc"})
        with self.assertRaises(ErrorNegocio):
            tienda.productos(1, {"por_pagina": 5000})

    def test_pedido_descuenta_stock_y_queda_como_venta_de_la_tienda(self):
        r = tienda.crear_pedido(1, {"nombre": "Ana Pérez", "contacto": "+56 9 1234 5678",
                                    "items": [{"id": self.sh["id"], "cantidad": 2}, {"id": self.ce["id"], "cantidad": 1}], "precio": 1}, "1.2.3.4")
        self.assertEqual(r["total"], 2 * 5990 + 12000)                  # el precio lo pone el servidor, no el navegador
        self.assertEqual(erp.obtener_producto(1, self.sh["id"])["stock"], 8)
        v = erp.listar_ventas(1, {})["items"][0]
        self.assertEqual((v["vendedor"], v["metodo_pago"], v["estado"]), ("Tienda web", "otro", "completada"))
        self.assertIn("Ana Pérez", v["cliente"])
        self.assertIn("+56 9 1234 5678", v["cliente"])

    def test_no_exige_caja_abierta_ni_altera_el_efectivo_esperado(self):
        erp.abrir_caja(1, self.u, 10000)
        tienda.crear_pedido(1, {"nombre": "Ana", "contacto": "ana@correo.cl", "items": [{"id": self.ce["id"], "cantidad": 1}]})
        self.assertEqual(erp.caja_actual(1)["totales"]["saldo_esperado"], 10000)

    def test_stock_insuficiente_y_agotado_se_rechazan_sin_descontar(self):
        for pid, cant in ((self.sh2["id"], 5), (self.ag["id"], 1)):
            with self.assertRaises(ErrorNegocio):
                tienda.crear_pedido(1, {"nombre": "Ana", "contacto": "ana@correo.cl", "items": [{"id": pid, "cantidad": cant}]})
        self.assertEqual(erp.obtener_producto(1, self.sh2["id"])["stock"], 3)
        self.assertEqual(erp.listar_ventas(1, {})["total"], 0)

    def test_pedido_con_una_linea_sin_stock_no_descuenta_ninguna(self):
        with self.assertRaises(ErrorNegocio):
            tienda.crear_pedido(1, {"nombre": "Ana", "contacto": "ana@correo.cl", "items": [{"id": self.sh["id"], "cantidad": 2}, {"id": self.sh2["id"], "cantidad": 9}]})
        self.assertEqual(erp.obtener_producto(1, self.sh["id"])["stock"], 10)

    def test_validaciones_del_pedido(self):
        base_ = {"nombre": "Ana", "contacto": "ana@correo.cl", "items": [{"id": self.sh["id"], "cantidad": 1}]}
        malos = [{**base_, "nombre": ""}, {**base_, "nombre": "A"}, {**base_, "contacto": "hola"}, {**base_, "contacto": "1234"}, {**base_, "items": []},
                 {**base_, "items": [{"id": self.sh["id"], "cantidad": 0}]}, {**base_, "items": [{"id": self.sh["id"], "cantidad": 21}]},
                 {**base_, "items": [{"id": self.sh["id"], "cantidad": 15}, {"id": self.sh["id"], "cantidad": 10}]},
                 {**base_, "items": [{"id": 999999, "cantidad": 1}]}, {**base_, "items": "x"}]
        for d in malos:
            with self.assertRaises(ErrorNegocio, msg=str(d)):
                tienda.crear_pedido(1, d)
        self.assertEqual(erp.listar_ventas(1, {})["total"], 0)

    def test_producto_desactivado_no_se_puede_pedir(self):
        erp.cambiar_estado_producto(1, self.u, self.ce["id"], False)
        with self.assertRaises(ErrorNegocio):
            tienda.crear_pedido(1, {"nombre": "Ana", "contacto": "ana@correo.cl", "items": [{"id": self.ce["id"], "cantidad": 1}]})

    def test_anular_el_pedido_devuelve_el_stock(self):
        r = tienda.crear_pedido(1, {"nombre": "Ana", "contacto": "ana@correo.cl", "items": [{"id": self.sh["id"], "cantidad": 3}]})
        v = erp.listar_ventas(1, {"numero": r["numero"]})["items"][0]
        erp.anular_venta(1, self.u, v["id"], "El cliente no retiró el pedido")
        self.assertEqual(erp.obtener_producto(1, self.sh["id"])["stock"], 10)

    def test_cada_empresa_ve_y_vende_solo_lo_suyo(self):
        admin = {"id": 99, "usuario": "root", "rol": "admin", "empresa_id": None}
        r = empresas.crear(admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp"], "admin_usuario": "otra_admin"})
        eid = r.get("empresa", r).get("id")
        self.assertEqual(tienda.productos(eid, {})["total"], 0)
        with self.assertRaises(ErrorNegocio):
            tienda.crear_pedido(eid, {"nombre": "Ana", "contacto": "ana@correo.cl", "items": [{"id": self.sh["id"], "cantidad": 1}]})


if __name__ == "__main__":
    unittest.main()


class TestGestionDePedidos(TestTienda):
    def pedido(self, nombre="Ana Pérez", cant=2, pid=None):
        return tienda.crear_pedido(1, {"nombre": nombre, "contacto": "ana@correo.cl", "items": [{"id": pid or self.sh["id"], "cantidad": cant}]})

    def venta_id(self, numero):
        return erp.listar_ventas(1, {"numero": numero})["items"][0]["id"]

    def test_pedido_nuevo_aparece_por_preparar_con_sus_datos(self):
        r = self.pedido()
        lista = tienda.listar_pedidos(1, {})
        self.assertEqual(lista["total"], 1)
        p = lista["items"][0]
        self.assertEqual((p["numero"], p["estado"], p["nombre"], p["contacto"]), (r["numero"], "por_preparar", "Ana Pérez", "ana@correo.cl"))
        self.assertEqual(p["items"][0]["cantidad"], 2)
        self.assertEqual(tienda.resumen_pedidos(1)["por_preparar"], 1)

    def test_las_ventas_normales_no_son_pedidos_web(self):
        erp.abrir_caja(1, self.u, 0)
        erp.crear_venta(1, self.u, {"metodo_pago": "efectivo", "items": [{"producto_id": self.ce["id"], "cantidad": 1}]}, {"ventas.crear"})
        self.assertEqual(tienda.listar_pedidos(1, {"estado": "todos"})["total"], 0)

    def test_flujo_por_preparar_listo_retirado(self):
        vid = self.venta_id(self.pedido()["numero"])
        self.assertEqual(tienda.cambiar_estado(1, self.u, vid, "listo")["estado_texto"], "Listo para retirar")
        self.assertEqual(tienda.resumen_pedidos(1), {"por_preparar": 0, "listos": 1, "retirados": 0, "anulados": 0})
        tienda.cambiar_estado(1, self.u, vid, "retirado")
        self.assertEqual(tienda.listar_pedidos(1, {})["total"], 0)                      # ya no está entre los abiertos
        self.assertEqual(tienda.listar_pedidos(1, {"estado": "retirado"})["total"], 1)
        with self.assertRaises(ErrorNegocio):
            tienda.cambiar_estado(1, self.u, vid, "listo")                              # un retirado no vuelve atrás

    def test_anular_devuelve_el_stock_y_queda_anulado(self):
        vid = self.venta_id(self.pedido(cant=3)["numero"])
        self.assertEqual(erp.obtener_producto(1, self.sh["id"])["stock"], 7)
        tienda.anular_pedido(1, self.u, vid, "El cliente no pasó a retirar")
        self.assertEqual(erp.obtener_producto(1, self.sh["id"])["stock"], 10)
        self.assertEqual(tienda.listar_pedidos(1, {"estado": "anulado"})["items"][0]["estado"], "anulado")
        with self.assertRaises(ErrorNegocio):
            tienda.cambiar_estado(1, self.u, vid, "listo")

    def test_no_se_anula_un_pedido_retirado_ni_sin_motivo(self):
        vid = self.venta_id(self.pedido()["numero"])
        with self.assertRaises(ErrorNegocio):
            tienda.anular_pedido(1, self.u, vid, "x")
        tienda.cambiar_estado(1, self.u, vid, "retirado")
        with self.assertRaises(ErrorNegocio):
            tienda.anular_pedido(1, self.u, vid, "Motivo suficiente")

    def test_buscar_por_numero_o_nombre_y_estado_invalido(self):
        a = self.pedido("Ana Pérez"); b = self.pedido("Beto Soto")
        self.assertEqual([x["nombre"] for x in tienda.listar_pedidos(1, {"q": "beto"})["items"]], ["Beto Soto"])
        self.assertEqual(tienda.listar_pedidos(1, {"q": "#%d" % a["numero"]})["items"][0]["nombre"], "Ana Pérez")
        with self.assertRaises(ErrorNegocio):
            tienda.listar_pedidos(1, {"estado": "otro"})

    def test_pedido_inexistente_o_de_otra_empresa(self):
        with self.assertRaises(ErrorNegocio):
            tienda.cambiar_estado(1, self.u, 99999, "listo")
        vid = self.venta_id(self.pedido()["numero"])
        with self.assertRaises(ErrorNegocio):
            tienda.cambiar_estado(2, self.u, vid, "listo")
