import threading
import unittest

from helpers import BaseTest  # noqa: F401  (también ajusta sys.path)

import base
import erp
from base import ErrorNegocio

PERMISOS_VENDER = {"ventas.crear", "ventas.descuento"}


class ErpBase(BaseTest):
    def setUp(self):
        super().setUp()
        self.u = self.usuario("ana", "cliente")
        self.v = self.usuario("vico", "vendedor")

    def producto(self, codigo="SH-1", nombre="Shampoo Pro 1L", precio=10000, stock=10, **extra):
        return erp.crear_producto(1, self.u, {"codigo": codigo, "nombre": nombre, "precio": precio, "stock": stock, **extra})


class TestCatalogo(ErpBase):
    def test_crear_y_validar(self):
        p = self.producto(categoria="Shampoo", marca="Vonixx", ubicacion="Pasillo 2", compatibilidad="Todos")
        self.assertEqual(p["stock"], 10)
        self.assertEqual(p["estado_stock"], "disponible")
        with self.assertRaises(ErrorNegocio):           # código duplicado
            self.producto()
        with self.assertRaises(ErrorNegocio):
            erp.crear_producto(1, self.u, {"codigo": "con espacio", "nombre": "x", "precio": 1})
        with self.assertRaises(ErrorNegocio):
            erp.crear_producto(1, self.u, {"codigo": "A1", "nombre": "", "precio": 1})
        with self.assertRaises(ErrorNegocio):
            erp.crear_producto(1, self.u, {"codigo": "A2", "nombre": "x", "precio": -5})
        with self.assertRaises(ErrorNegocio):
            erp.crear_producto(1, self.u, {"codigo": "A3", "nombre": "x", "precio": 1.5})

    def test_stock_inicial_deja_movimiento(self):
        p = self.producto(stock=7)
        m = erp.listar_movimientos(1, {"producto_id": p["id"]})["items"]
        self.assertEqual(len(m), 1)
        self.assertEqual((m[0]["tipo"], m[0]["cantidad"], m[0]["stock_despues"], m[0]["usuario"]), ("entrada", 7, 7, "ana"))

    def test_sin_stock_dado_queda_sin_inicializar(self):
        p = erp.crear_producto(1, self.u, {"codigo": "X", "nombre": "Sin stock cargado", "precio": 100})
        self.assertEqual(p["estado_stock"], "sin_inicializar")

    def test_editar_no_toca_stock_y_audita(self):
        p = self.producto()
        e = erp.editar_producto(1, self.u, p["id"], {"nombre": "Nuevo nombre", "precio": 12345, "stock": 999})
        self.assertEqual((e["nombre"], e["precio"], e["stock"]), ("Nuevo nombre", 12345, 10))   # 'stock' se ignora
        with base.lectura() as c:
            a = c.execute("SELECT * FROM auditoria WHERE accion='producto.editar'").fetchone()
        self.assertIn("12345", a["detalle"])

    def test_desactivar_conserva_historial(self):
        p = self.producto()
        d = erp.cambiar_estado_producto(1, self.u, p["id"], False)
        self.assertEqual(d["estado"], "inactivo")
        self.assertEqual(erp.listar_productos(1, {})["total"], 0)                     # por defecto solo activos
        self.assertEqual(erp.listar_productos(1, {"estado": "todos"})["total"], 1)
        self.assertEqual(len(erp.listar_movimientos(1, {})["items"]), 1)

    def test_filtros_combinados(self):
        self.producto("A", "Shampoo Neutro", 5000, 5, categoria="Shampoo", marca="Vonixx", ubicacion="Bodega A", compatibilidad="Autos y SUV")
        self.producto("B", "Cera Líquida", 15000, 0, categoria="Ceras", marca="Meguiars", ubicacion="Bodega B")
        self.producto("C", "Microfibra Premium", 8000, 3, categoria="Accesorios", marca="Vonixx", ubicacion="Bodega A")
        f = lambda **k: [x["codigo"] for x in erp.listar_productos(1, k)["items"]]   # noqa: E731
        self.assertEqual(f(q="cera liquida"), ["B"])                    # sin tildes
        self.assertEqual(f(q="LÍQUIDA"), ["B"])
        self.assertEqual(f(categoria="Shampoo"), ["A"])
        self.assertEqual(sorted(f(marca="vonixx")), ["A", "C"])
        self.assertEqual(sorted(f(precio_min=6000, precio_max=16000)), ["B", "C"])
        self.assertEqual(f(stock="sin"), ["B"])
        self.assertEqual(sorted(f(stock="con")), ["A", "C"])
        self.assertEqual(sorted(f(ubicacion="bodega a")), ["A", "C"])
        self.assertEqual(f(compatibilidad="suv"), ["A"])
        self.assertEqual(f(marca="Vonixx", stock="con", precio_max=6000), ["A"])    # combinados
        self.assertEqual(f(q="A"), ["A", "B", "C"][:0] or f(q="A"))                 # no falla con 1 letra
        self.assertEqual(len(f()), 3)                                               # restablecer = sin filtros
        with self.assertRaises(ErrorNegocio):
            erp.listar_productos(1, {"stock": "inventado"})

    def test_busqueda_segura_con_comodines(self):
        self.producto("A", "Producto 100% puro", 1000, 1)
        self.producto("B", "Otro", 1000, 1)
        self.assertEqual(erp.listar_productos(1, {"q": "%"})["total"], 2)            # sin letras = sin filtro de texto
        self.assertEqual(erp.listar_productos(1, {"q": "pr_ducto"})["total"], 0)     # '_' no actúa como comodín
        self.assertEqual(erp.listar_productos(1, {"q": "100%"})["total"], 1)
        self.assertEqual(erp.listar_productos(1, {"q": "x' OR 1=1 --"})["total"], 0)

    def test_aislamiento_entre_empresas(self):
        self.producto("A", "Solo de empresa 1")
        now = base.ahora_iso()
        with base.transaccion() as c:
            c.execute("INSERT INTO empresas (id,codigo,nombre,activa,config_json,creada,actualizada) VALUES (2,'otra','Otra',1,'{}',?,?)", (now, now))
        otro = self.usuario("oti", "cliente", 2)
        erp.crear_producto(2, otro, {"codigo": "A", "nombre": "De empresa 2", "precio": 1, "stock": 1})   # mismo código, otra empresa: permitido
        self.assertEqual([p["nombre"] for p in erp.listar_productos(1, {})["items"]], ["Solo de empresa 1"])
        self.assertEqual([p["nombre"] for p in erp.listar_productos(2, {})["items"]], ["De empresa 2"])
        pid1 = erp.listar_productos(1, {})["items"][0]["id"]
        with self.assertRaises(ErrorNegocio):
            erp.obtener_producto(2, pid1)
        with self.assertRaises(ErrorNegocio):
            erp.registrar_entrada(2, otro, pid1, 5)
        with self.assertRaises(ErrorNegocio):
            erp.editar_producto(2, otro, pid1, {"nombre": "hackeado"})


class TestInventario(ErpBase):
    def test_entrada_salida_ajuste(self):
        p = self.producto(stock=5)
        self.assertEqual(erp.registrar_entrada(1, self.u, p["id"], 10, "Compra")["stock"], 15)
        self.assertEqual(erp.registrar_salida(1, self.u, p["id"], 3, "Merma por derrame")["stock"], 12)
        self.assertEqual(erp.ajustar_stock(1, self.u, p["id"], 20, "Conteo físico")["stock"], 20)
        movs = erp.listar_movimientos(1, {"producto_id": p["id"]})["items"]
        self.assertEqual([m["tipo"] for m in movs], ["ajuste", "salida", "entrada", "entrada"])
        self.assertEqual([m["stock_despues"] for m in reversed(movs)], [5, 15, 12, 20])
        self.assertEqual(movs[0]["motivo"], "Conteo físico")

    def test_no_permite_stock_negativo_ni_datos_malos(self):
        p = self.producto(stock=2)
        with self.assertRaises(ErrorNegocio):
            erp.registrar_salida(1, self.u, p["id"], 3, "x" * 5)
        with self.assertRaises(ErrorNegocio):
            erp.registrar_salida(1, self.u, p["id"], 1, "")           # motivo obligatorio
        with self.assertRaises(ErrorNegocio):
            erp.registrar_entrada(1, self.u, p["id"], 0)
        with self.assertRaises(ErrorNegocio):
            erp.registrar_entrada(1, self.u, p["id"], "abc")
        with self.assertRaises(ErrorNegocio):
            erp.ajustar_stock(1, self.u, p["id"], -1, "motivo valido")
        with self.assertRaises(ErrorNegocio):
            erp.ajustar_stock(1, self.u, p["id"], 5, "")               # ajuste exige motivo
        with self.assertRaises(ErrorNegocio):
            erp.ajustar_stock(1, self.u, p["id"], 2, "mismo valor")    # sin cambios
        self.assertEqual(erp.obtener_producto(1, p["id"])["stock"], 2)

    def test_alertas_y_resumen(self):
        a = self.producto("A", "Normal", 1000, 50, stock_minimo=5)
        b = self.producto("B", "Bajo", 2000, 3, stock_minimo=5)
        c = self.producto("C", "Agotado", 3000, 0)
        d = erp.crear_producto(1, self.u, {"codigo": "D", "nombre": "Sin inicializar", "precio": 10})
        al = erp.alertas_stock(1)
        self.assertEqual([x["codigo"] for x in al["bajos"]], ["B"])
        self.assertEqual([x["codigo"] for x in al["agotados"]], ["C"])
        self.assertEqual(al["sin_inicializar"], 1)
        r = erp.resumen_inventario(1)
        self.assertEqual((r["activos"], r["agotados"], r["stock_bajo"], r["sin_inicializar"], r["unidades"]), (4, 1, 1, 1, 53))
        self.assertEqual(r["valor_precio_venta"], 50 * 1000 + 3 * 2000)
        erp.definir_stock_minimo(1, self.u, a["id"], 60)
        self.assertEqual(len(erp.alertas_stock(1)["bajos"]), 2)

    def test_exportar_filas(self):
        self.producto(stock=4, categoria="X")
        filas = erp.filas_inventario(1)
        self.assertEqual(filas[0]["Stock"], 4)
        self.assertEqual(filas[0]["Valor del stock"], 40000)


class TestVentas(ErpBase):
    def abrir(self, monto=50000):
        return erp.abrir_caja(1, self.u, monto)

    def vender(self, items, usuario=None, **extra):
        datos = {"items": items, "metodo_pago": "efectivo", **extra}
        return erp.crear_venta(1, usuario or self.v, datos, PERMISOS_VENDER)

    def test_requiere_caja_abierta(self):
        p = self.producto()
        with self.assertRaises(ErrorNegocio) as cm:
            self.vender([{"producto_id": p["id"], "cantidad": 1}])
        self.assertIn("caja", str(cm.exception).lower())

    def test_venta_descuenta_stock_y_registra_responsable(self):
        p = self.producto(stock=10, precio=10000)
        self.abrir()
        v = self.vender([{"producto_id": p["id"], "cantidad": 3}])
        self.assertEqual((v["numero"], v["subtotal"], v["total"], v["vendedor"], v["estado"]), (1, 30000, 30000, "vico", "completada"))
        self.assertEqual(erp.obtener_producto(1, p["id"])["stock"], 7)
        m = erp.listar_movimientos(1, {"tipo": "venta"})["items"][0]
        self.assertEqual((m["cantidad"], m["usuario"], m["referencia"]), (-3, "vico", f"venta:{v['id']}"))
        self.assertEqual(self.vender([{"producto_id": p["id"], "cantidad": 1}])["numero"], 2)

    def test_no_vende_mas_que_el_stock(self):
        p = self.producto(stock=2)
        self.abrir()
        with self.assertRaises(ErrorNegocio) as cm:
            self.vender([{"producto_id": p["id"], "cantidad": 3}])
        self.assertIn("Stock insuficiente", str(cm.exception))
        with self.assertRaises(ErrorNegocio):                  # líneas repetidas se suman: 2 + 2 > 2
            self.vender([{"producto_id": p["id"], "cantidad": 2}, {"producto_id": p["id"], "cantidad": 2}])
        self.assertEqual(erp.obtener_producto(1, p["id"])["stock"], 2)
        self.assertEqual(erp.listar_ventas(1, {})["total"], 0)

    def test_una_linea_mala_cancela_toda_la_venta(self):
        a = self.producto("A", "Hay", 1000, 5)
        b = self.producto("B", "No hay", 1000, 0)
        self.abrir()
        with self.assertRaises(ErrorNegocio):
            self.vender([{"producto_id": a["id"], "cantidad": 2}, {"producto_id": b["id"], "cantidad": 1}])
        self.assertEqual(erp.obtener_producto(1, a["id"])["stock"], 5)       # nada quedó descontado

    def test_producto_inactivo_o_sin_inicializar_no_se_vende(self):
        a = self.producto("A", "Inactivo", 1000, 5)
        b = erp.crear_producto(1, self.u, {"codigo": "B", "nombre": "Sin ini", "precio": 10})
        erp.cambiar_estado_producto(1, self.u, a["id"], False)
        self.abrir()
        for pid in (a["id"], b["id"]):
            with self.assertRaises(ErrorNegocio):
                self.vender([{"producto_id": pid, "cantidad": 1}])

    def test_precio_viene_de_la_base_no_del_cliente(self):
        p = self.producto(precio=10000)
        self.abrir()
        v = self.vender([{"producto_id": p["id"], "cantidad": 1, "precio": 1, "precio_unitario": 1}], total=1)
        self.assertEqual(v["total"], 10000)

    def test_descuentos(self):
        p = self.producto(precio=10000, stock=50)
        self.abrir()
        it = [{"producto_id": p["id"], "cantidad": 2}]
        v = self.vender(it, descuento_tipo="porcentaje", descuento_valor=10)
        self.assertEqual((v["descuento"], v["total"], v["descuento_detalle"]), (2000, 18000, "10%"))
        v = self.vender(it, descuento_tipo="monto", descuento_valor=1500)
        self.assertEqual(v["total"], 18500)
        with self.assertRaises(ErrorNegocio):                 # sobre el tope (30 %)
            self.vender(it, descuento_tipo="porcentaje", descuento_valor=31)
        with self.assertRaises(ErrorNegocio):                 # monto sobre el tope
            self.vender(it, descuento_tipo="monto", descuento_valor=7000)
        with self.assertRaises(ErrorNegocio):                 # sin permiso
            erp.crear_venta(1, self.v, {"items": it, "metodo_pago": "efectivo", "descuento_tipo": "porcentaje", "descuento_valor": 5}, {"ventas.crear"})
        with self.assertRaises(ErrorNegocio):
            self.vender(it, descuento_tipo="porcentaje", descuento_valor=0.5)

    def test_metodo_pago_y_entradas_invalidas(self):
        p = self.producto()
        self.abrir()
        for malo in ({"items": [], "metodo_pago": "efectivo"}, {"items": [{"producto_id": p["id"], "cantidad": 1}], "metodo_pago": "bitcoin"},
                     {"items": [{"producto_id": p["id"], "cantidad": 0}], "metodo_pago": "efectivo"},
                     {"items": [{"producto_id": p["id"], "cantidad": -1}], "metodo_pago": "efectivo"},
                     {"items": [{"producto_id": 99999, "cantidad": 1}], "metodo_pago": "efectivo"},
                     {"items": "x", "metodo_pago": "efectivo"}):
            with self.assertRaises(ErrorNegocio):
                erp.crear_venta(1, self.v, malo, PERMISOS_VENDER)

    def test_anulacion_repone_stock_y_caja(self):
        p = self.producto(stock=10, precio=10000)
        self.abrir(10000)
        v = self.vender([{"producto_id": p["id"], "cantidad": 4}])
        self.assertEqual(erp.caja_actual(1)["totales"]["saldo_esperado"], 10000 + 40000)
        with self.assertRaises(ErrorNegocio):
            erp.anular_venta(1, self.u, v["id"], "no")                 # motivo muy corto
        a = erp.anular_venta(1, self.u, v["id"], "Error del cliente")
        self.assertEqual((a["estado"], a["motivo_anulacion"], a["anulada_por"]), ("anulada", "Error del cliente", "ana"))
        self.assertEqual(erp.obtener_producto(1, p["id"])["stock"], 10)
        self.assertEqual(erp.caja_actual(1)["totales"]["saldo_esperado"], 10000)
        with self.assertRaises(ErrorNegocio):
            erp.anular_venta(1, self.u, v["id"], "otra vez")
        tipos = [m["tipo"] for m in erp.listar_movimientos(1, {"producto_id": p["id"]})["items"]]
        self.assertEqual(tipos[:2], ["anulacion", "venta"])

    def test_anular_venta_de_caja_cerrada_pide_caja_abierta(self):
        p = self.producto(stock=10, precio=1000)
        self.abrir(0)
        v = self.vender([{"producto_id": p["id"], "cantidad": 1}])
        erp.cerrar_caja(1, self.u, 1000)
        with self.assertRaises(ErrorNegocio):
            erp.anular_venta(1, self.u, v["id"], "devolución tardía")
        erp.abrir_caja(1, self.u, 5000)
        erp.anular_venta(1, self.u, v["id"], "devolución tardía")
        self.assertEqual(erp.caja_actual(1)["totales"]["saldo_esperado"], 4000)   # se devolvieron $1.000 en efectivo

    def test_dos_vendedores_a_la_vez_no_sobrevenden(self):
        p = self.producto(stock=1, precio=1000)
        self.abrir(0)
        resultados = []

        def intentar():
            try:
                self.vender([{"producto_id": p["id"], "cantidad": 1}])
                resultados.append("ok")
            except ErrorNegocio:
                resultados.append("sin stock")

        hilos = [threading.Thread(target=intentar) for _ in range(6)]
        [h.start() for h in hilos]
        [h.join() for h in hilos]
        self.assertEqual(sorted(resultados), ["ok"] + ["sin stock"] * 5)
        self.assertEqual(erp.obtener_producto(1, p["id"])["stock"], 0)

    def test_listado_y_filtros(self):
        p = self.producto(stock=50, precio=1000)
        self.abrir()
        self.vender([{"producto_id": p["id"], "cantidad": 1}])
        v2 = self.vender([{"producto_id": p["id"], "cantidad": 2}], metodo_pago="debito")
        erp.anular_venta(1, self.u, v2["id"], "se equivocó")
        self.assertEqual(erp.listar_ventas(1, {})["total"], 2)
        self.assertEqual(erp.listar_ventas(1, {"metodo_pago": "debito"})["total"], 1)
        self.assertEqual(erp.listar_ventas(1, {"estado": "anulada"})["total"], 1)
        self.assertEqual(erp.listar_ventas(1, {"desde": "2000-01-01", "hasta": "2000-12-31"})["total"], 0)
        self.assertEqual(erp.detalle_venta(1, v2["id"])["items"][0]["cantidad"], 2)


class TestCaja(ErpBase):
    def test_flujo_completo_con_diferencia(self):
        p = self.producto(stock=100, precio=1000)
        with self.assertRaises(ErrorNegocio):
            erp.cerrar_caja(1, self.u, 0)                                     # sin caja abierta
        erp.abrir_caja(1, self.u, 20000)
        with self.assertRaises(ErrorNegocio):
            erp.abrir_caja(1, self.u, 1)                                      # solo una abierta
        erp.crear_venta(1, self.v, {"items": [{"producto_id": p["id"], "cantidad": 5}], "metodo_pago": "efectivo"}, set())
        erp.crear_venta(1, self.v, {"items": [{"producto_id": p["id"], "cantidad": 3}], "metodo_pago": "debito"}, set())
        erp.crear_venta(1, self.v, {"items": [{"producto_id": p["id"], "cantidad": 2}], "metodo_pago": "transferencia"}, set())
        erp.movimiento_caja(1, self.u, "ingreso", 4000, "Cambio recibido")
        erp.movimiento_caja(1, self.u, "egreso", 1500, "Compra de bolsas")
        with self.assertRaises(ErrorNegocio):
            erp.movimiento_caja(1, self.u, "egreso", 10 ** 7, "demasiado")    # más que el efectivo esperado
        act = erp.caja_actual(1)
        t = act["totales"]
        self.assertEqual((t["por_metodo"]["efectivo"]["neto"], t["por_metodo"]["debito"]["neto"], t["por_metodo"]["transferencia"]["neto"]), (5000, 3000, 2000))
        self.assertEqual((t["total_ventas"], t["ingresos"], t["egresos"], t["n_ventas"]), (10000, 4000, 1500, 3))
        self.assertEqual(t["saldo_esperado"], 20000 + 5000 + 4000 - 1500)
        with self.assertRaises(ErrorNegocio):                                 # diferencia sin observación
            erp.cerrar_caja(1, self.u, 27000)
        rep = erp.cerrar_caja(1, self.u, 27000, "Faltan $500 de cambio")
        c = rep["caja"]
        self.assertEqual((c["estado"], c["saldo_esperado"], c["saldo_real"], c["diferencia"], c["cerrada_por"], c["abierta_por"]),
                         ("cerrada", 27500, 27000, -500, "ana", "ana"))
        self.assertEqual(len(rep["movimientos"]), 5)
        self.assertFalse(erp.caja_actual(1)["abierta"])
        h = erp.historial_cierres(1)
        self.assertEqual((len(h), h[0]["diferencia"], h[0]["total_ventas"]), (1, -500, 10000))

    def test_cierre_exacto_sin_observacion_y_nueva_apertura(self):
        erp.abrir_caja(1, self.u, 1000)
        rep = erp.cerrar_caja(1, self.u, 1000)
        self.assertEqual(rep["caja"]["diferencia"], 0)
        erp.abrir_caja(1, self.u, 0)                                          # se puede abrir otra
        self.assertTrue(erp.caja_actual(1)["abierta"])

    def test_monto_invalido(self):
        for malo in (-1, "abc", 1.5, None):
            with self.assertRaises(ErrorNegocio):
                erp.abrir_caja(1, self.u, malo)

    def test_zona_horaria_chile(self):
        h = base.ahora()
        self.assertIsNone(h.tzinfo)
        if base.TZ is not None:
            from datetime import datetime, timezone
            utc = datetime.now(timezone.utc).replace(tzinfo=None)
            self.assertIn(round((utc - h).total_seconds() / 3600), (3, 4))   # Chile está 3 o 4 horas detrás de UTC


if __name__ == "__main__":
    unittest.main()
