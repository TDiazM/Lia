"""Proveedores y compras: el stock sube al recibir una compra, baja al anularla, y cada empresa ve solo lo suyo."""
import unittest

from helpers import BaseTest

import compras
import empresas
import erp
from base import ErrorNegocio


class TestCompras(BaseTest):
    def setUp(self):
        super().setUp()
        self.u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        self.p = erp.crear_producto(1, self.u, {"codigo": "C1", "nombre": "Cera", "precio": 12000, "stock": 5})
        self.prov = compras.crear_proveedor(1, self.u, {"nombre": "Distribuidora Sur", "rut": "76.111.222-3", "telefono": "+56 9 1111 2222"})

    def _compra(self, cant=10, costo=7000):
        return compras.crear_compra(1, self.u, {"proveedor_id": self.prov["id"], "documento": "F-100",
                                                "items": [{"producto_id": self.p["id"], "cantidad": cant, "costo_unitario": costo}]})

    def test_proveedor_duplicado_y_desactivar(self):
        with self.assertRaises(ErrorNegocio):
            compras.crear_proveedor(1, self.u, {"nombre": "distribuidora sur"})
        compras.cambiar_estado_proveedor(1, self.u, self.prov["id"], False)
        self.assertEqual(compras.listar_proveedores(1), [])
        self.assertEqual(len(compras.listar_proveedores(1, {"estado": "todos"})), 1)
        with self.assertRaises(ErrorNegocio):
            self._compra()

    def test_compra_suma_stock_y_deja_movimiento(self):
        c = self._compra(10, 7000)
        self.assertEqual(c["total"], 70000)
        self.assertEqual(c["numero"], 1)
        self.assertEqual(erp.obtener_producto(1, self.p["id"])["stock"], 15)
        movs = erp.listar_movimientos(1, {})["items"]
        self.assertTrue(any(m["tipo"] == "entrada" and "Compra #1" in m["motivo"] for m in movs))
        self.assertEqual(self._compra(1)["numero"], 2)

    def test_anular_compra_devuelve_el_stock(self):
        c = self._compra(10)
        r = compras.anular_compra(1, self.u, c["id"], "Se recibió mal")
        self.assertEqual(r["estado"], "anulada")
        self.assertEqual(erp.obtener_producto(1, self.p["id"])["stock"], 5)
        with self.assertRaises(ErrorNegocio):
            compras.anular_compra(1, self.u, c["id"], "Otra vez")

    def test_no_se_puede_anular_si_el_stock_ya_se_vendio(self):
        c = self._compra(10)
        erp.registrar_salida(1, self.u, self.p["id"], 14, "Venta mostrador")       # quedan 1; la compra sumó 10
        with self.assertRaises(ErrorNegocio):
            compras.anular_compra(1, self.u, c["id"], "Anular compra")
        self.assertEqual(erp.obtener_producto(1, self.p["id"])["stock"], 1)

    def test_validaciones(self):
        with self.assertRaises(ErrorNegocio):
            compras.crear_compra(1, self.u, {"proveedor_id": self.prov["id"], "items": []})
        with self.assertRaises(ErrorNegocio):
            compras.crear_compra(1, self.u, {"proveedor_id": self.prov["id"], "items": [{"producto_id": self.p["id"], "cantidad": 0}]})
        with self.assertRaises(ErrorNegocio):
            compras.crear_compra(1, self.u, {"proveedor_id": 999, "items": [{"producto_id": self.p["id"], "cantidad": 1}]})
        with self.assertRaises(ErrorNegocio):
            compras.listar_compras(1, {"hasta": "2999-01-01"})

    def test_aislamiento_entre_empresas(self):
        c = self._compra()
        admin = {"id": 99, "usuario": "root", "rol": "admin", "empresa_id": None}
        otra = empresas.crear(admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp"], "admin_usuario": "otra_admin"})
        eid = otra["empresa"]["id"] if "empresa" in otra else otra["id"]
        self.assertEqual(compras.listar_proveedores(eid), [])
        self.assertEqual(compras.listar_compras(eid, {})["total"], 0)
        with self.assertRaises(ErrorNegocio):
            compras.detalle_compra(eid, c["id"])


class TestPonerStock(BaseTest):
    def test_deja_todo_en_10_y_conserva_el_historial(self):
        import poner_stock
        u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        a = erp.crear_producto(1, u, {"codigo": "A", "nombre": "Uno", "precio": 1000, "stock": 3})
        b = erp.crear_producto(1, u, {"codigo": "B", "nombre": "Dos", "precio": 1000, "stock": 10})
        c = erp.crear_producto(1, u, {"codigo": "C", "nombre": "Tres", "precio": 1000})        # sin stock registrado
        r = poner_stock.poner_stock_general(1, 10)
        self.assertEqual((r["productos"], r["ajustados"], r["ya_estaban"]), (3, 2, 1))
        for p in (a, b, c):
            self.assertEqual(erp.obtener_producto(1, p["id"])["stock"], 10)
        self.assertTrue(any(m["tipo"] == "ajuste" and "Ajuste general" in m["motivo"] for m in erp.listar_movimientos(1, {})["items"]))
        self.assertEqual(poner_stock.poner_stock_general(1, 10)["ajustados"], 0)               # repetirlo no cambia nada


if __name__ == "__main__":
    unittest.main()


class TestPrepararPruebas(BaseTest):
    def test_ubicacion_y_minimo_para_todos_sin_tocar_el_stock(self):
        import preparar_pruebas
        u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        a = erp.crear_producto(1, u, {"codigo": "A", "nombre": "Cera", "precio": 1000, "stock": 10})
        b = erp.crear_producto(1, u, {"codigo": "B", "nombre": "Shampoo", "precio": 2000, "stock": 3, "ubicacion": "Estante 9"})
        r = preparar_pruebas.preparar(1, "Bodega 1", 4)
        self.assertEqual(r["productos"], 2)
        for p in (a, b):
            x = erp.obtener_producto(1, p["id"])
            self.assertEqual((x["ubicacion"], x["stock_minimo"]), ("Bodega 1", 4))
        self.assertEqual(erp.obtener_producto(1, b["id"])["stock"], 3)
        self.assertEqual(erp.obtener_producto(1, b["id"])["estado_stock"], "bajo")      # 3 ≤ 4: ahora sí hay alerta
        self.assertEqual(erp.obtener_producto(1, a["id"])["estado_stock"], "disponible")
        preparar_pruebas.preparar(1, "Bodega 1", 4)        # repetirlo no falla
