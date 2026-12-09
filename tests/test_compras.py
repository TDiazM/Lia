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


if __name__ == "__main__":
    unittest.main()
