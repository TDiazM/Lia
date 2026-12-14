"""Etapa 2: las sesiones del chat sobreviven a un reinicio del servicio y vencen solas."""
import os
import time
import unittest

from helpers import BaseTest

import base
import erp

SES = "r" * 30


class TestSesionesEnBaseDeDatos(BaseTest):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        app.sesiones.clear()
        base._LIMITES.clear()
        self.u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        r = erp.crear_producto(1, self.u, {"codigo": "C1", "nombre": "Cera Premium", "precio": 12000, "stock": 10})
        self.pid = r["id"] if "id" in r else r["producto"]["id"]

    def reiniciar(self):
        """Simula reiniciar el servicio: se pierde la memoria, la base de datos queda."""
        dict.clear(self.app.sesiones)

    def test_el_carrito_sobrevive_a_un_reinicio(self):
        self.app.procesar_mensaje(SES, "cera", 1)
        self.app.procesar_mensaje(SES, "a", 1)                 # elige la opción: va al carrito
        antes = list(self.app.obtener_sesion(SES, 1)["carrito"])
        self.assertTrue(antes)
        self.reiniciar()
        self.assertEqual(self.app.sesiones, {})
        self.assertEqual(self.app.obtener_sesion(SES, 1)["carrito"], antes)

    def test_las_opciones_conservan_su_numero_tras_reiniciar(self):
        self.app.procesar_mensaje(SES, "cera", 1)
        self.reiniciar()
        opciones = self.app.obtener_sesion(SES, 1)["ultimas_opciones"]
        self.assertIn(1, opciones)                            # llave entera, no el texto "1"
        r, _ = self.app.procesar_mensaje(SES, "a", 1)
        self.assertIn("Cera Premium", r)

    def test_la_conversacion_en_curso_sobrevive(self):
        self.app.procesar_mensaje(SES, "cera", 1)
        sesion = self.app.obtener_sesion(SES, 1)
        sesion["esperando_nombre"] = 1
        self.app.guardar_sesion(sesion)
        self.reiniciar()
        self.assertEqual(self.app.obtener_sesion(SES, 1).get("esperando_nombre"), 1)

    def test_el_carrito_de_la_tienda_se_guarda(self):
        self.app.carrito_fijar(self.app.CarritoEntrada(session_id=SES, empresa="pits", id=self.pid, cantidad=2))
        self.reiniciar()
        self.assertEqual(self.app.carrito_ver(SES, "pits")["unidades"], 2)
        self.app.carrito_vaciar(self.app.CarritoEntrada(session_id=SES, empresa="pits"))
        self.reiniciar()
        self.assertEqual(self.app.carrito_ver(SES, "pits")["unidades"], 0)

    def test_las_tarjetas_temporales_no_se_guardan(self):
        self.app.procesar_mensaje(SES, "cera", 1)
        with base.lectura() as c:
            datos = c.execute("SELECT datos FROM sesiones_chat").fetchone()[0]
        self.assertNotIn("_tarjetas", datos)
        self.assertNotIn("_clave", datos)

    def test_una_sesion_vencida_se_descarta(self):
        self.app.procesar_mensaje(SES, "cera", 1)
        with base.transaccion() as c:
            c.execute("UPDATE sesiones_chat SET visto=?", (time.time() - 3 * 3600,))
        self.reiniciar()
        self.assertEqual(self.app.obtener_sesion(SES, 1)["carrito"], [])
        self.assertEqual(self.app.obtener_sesion(SES, 1)["ultimas_opciones"], {})

    def test_una_sesion_en_memoria_que_vencio_tambien_se_reinicia(self):
        self.app.procesar_mensaje(SES, "cera", 1)
        self.app.sesiones[next(iter(self.app.sesiones))]["visto"] = time.time() - 3 * 3600
        with base.transaccion() as c:
            c.execute("UPDATE sesiones_chat SET visto=?", (time.time() - 3 * 3600,))
        self.assertEqual(self.app.obtener_sesion(SES, 1)["ultimas_opciones"], {})

    def test_la_limpieza_borra_las_vencidas_y_respeta_el_tope(self):
        import sesiones_chat as sc
        ahora = time.time()
        for i in range(5):
            sc.guardar(f"vieja{i}", {"carrito": []}, ahora - 5 * 3600)
        sc.guardar("reciente", {"carrito": []}, ahora)
        sc.limpiar(2 * 3600, ahora, forzar=True)
        with base.lectura() as c:
            claves = [f[0] for f in c.execute("SELECT clave FROM sesiones_chat").fetchall()]
        self.assertEqual(claves, ["reciente"])
        viejo = sc.MAX_SESIONES
        try:
            sc.MAX_SESIONES = 3
            for i in range(6):
                sc.guardar(f"s{i}", {"carrito": []}, ahora - 60 + i)
            sc.limpiar(2 * 3600, ahora, forzar=True)
            with base.lectura() as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM sesiones_chat").fetchone()[0], 3)
        finally:
            sc.MAX_SESIONES = viejo

    def test_vida_configurable(self):
        import sesiones_chat as sc
        self.assertEqual(sc.horas_de_vida({}), 2)
        self.assertEqual(sc.horas_de_vida({"sesion_chat_horas": 6}), 6)
        self.assertEqual(sc.horas_de_vida({"sesion_chat_horas": "basura"}), 2)
        self.assertEqual(sc.horas_de_vida({"sesion_chat_horas": 99999}), 24 * 30)
        os.environ["LIA_SESION_HORAS"] = "1"
        try:
            self.assertEqual(sc.horas_de_vida({"sesion_chat_horas": 6}), 1)
        finally:
            del os.environ["LIA_SESION_HORAS"]

    def test_dos_empresas_no_comparten_sesion(self):
        self.app.procesar_mensaje(SES, "cera", 1)
        self.reiniciar()
        self.assertEqual(self.app.obtener_sesion(SES, 2)["ultimas_opciones"], {})
        self.assertTrue(self.app.obtener_sesion(SES, 1)["ultimas_opciones"])

    def test_si_la_base_falla_el_chat_sigue(self):
        from unittest import mock
        with mock.patch.object(self.app.sesiones_chat, "guardar", side_effect=RuntimeError("caída")):
            r, _ = self.app.procesar_mensaje(SES, "cera", 1)
        self.assertIn("Cera Premium", r)


if __name__ == "__main__":
    unittest.main()
