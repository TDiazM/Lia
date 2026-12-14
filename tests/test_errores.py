"""Etapa 5: registro de errores sin datos personales y aviso por correo."""
import asyncio
import json
import os
import unittest
from unittest import mock

from helpers import BaseTest
from test_cotizaciones import _SMTPFalso
from test_seguridad import SegBase, peticion

import base
import errores
import plataforma


def falla(secreto):
    """Función con un dato sensible en una variable local y en el mensaje."""
    cliente = "ana.perez@correo.cl"          # noqa: F841
    raise ValueError(f"no se pudo guardar a {secreto}")


def capturar(secreto="Ana Pérez 12.345.678-9 ana@correo.cl clave-123"):
    try:
        falla(secreto)
    except ValueError as e:
        return e


class TestErrores(BaseTest):
    def setUp(self):
        super().setUp()
        errores._avisos.clear()
        errores._vistos.clear()
        _SMTPFalso.enviados, _SMTPFalso.falla = [], False
        self.env = mock.patch.dict(os.environ, {"PITS_SMTP_USER": "tienda@ejemplo.cl", "PITS_SMTP_PASS": "x", "LIA_ALERTA_CORREO": "dev@ejemplo.cl, otro@ejemplo.cl"})
        self.env.start()
        self.smtp = mock.patch.object(plataforma.smtplib, "SMTP", _SMTPFalso)
        self.smtp.start()

    def tearDown(self):
        self.smtp.stop()
        self.env.stop()
        super().tearDown()

    def todo_guardado(self):
        with base.lectura() as c:
            return json.dumps([dict(f) for f in c.execute("SELECT * FROM errores_log").fetchall()], ensure_ascii=False)

    def test_no_guarda_datos_personales_ni_el_mensaje(self):
        errores.registrar(capturar(), "/api/panel/ventas/15?cliente=ana@correo.cl&clave=1234", "POST")
        guardado = self.todo_guardado()
        for dato in ("Ana", "12.345.678", "ana@correo.cl", "ana.perez", "clave", "1234", "no se pudo guardar", "cliente="):
            self.assertNotIn(dato, guardado)
        r = json.loads(guardado)[0]
        self.assertEqual((r["tipo"], r["metodo"], r["ruta"]), ("ValueError", "POST", "/api/panel/ventas/{n}"))
        self.assertTrue(r["lugar"].startswith("test_errores.py:") or r["lugar"].startswith("base"))
        self.assertEqual(r["funcion"], "falla")

    def test_las_rutas_pierden_numeros_y_tokens(self):
        self.assertEqual(errores.ruta_segura("/api/pdf/Cotizacion_" + "a" * 32 + ".pdf?x=1"), "/api/pdf/{id}.pdf")
        self.assertEqual(errores.ruta_segura("/api/pedidos/104/estado?token=abc"), "/api/pedidos/{n}/estado")
        self.assertEqual(errores.ruta_segura("/api/carrito/" + "q" * 30), "/api/carrito/{id}")
        self.assertNotIn("q" * 30, errores.ruta_segura("/api/carrito/" + "q" * 30))

    def test_el_correo_de_aviso_no_lleva_datos(self):
        errores.registrar(capturar(), "/api/panel/clientes/7?correo=ana@correo.cl", "GET")
        self.assertEqual({m["To"] for m in _SMTPFalso.enviados}, {"dev@ejemplo.cl", "otro@ejemplo.cl"})
        cuerpo = _SMTPFalso.enviados[0].get_content() + _SMTPFalso.enviados[0]["Subject"]
        self.assertIn("ValueError", cuerpo)
        self.assertIn("/api/panel/clientes/{n}", cuerpo)
        for dato in ("Ana", "ana@correo.cl", "12.345.678", "clave-123"):
            self.assertNotIn(dato, cuerpo)

    def test_el_mismo_error_se_avisa_una_vez_por_hora(self):
        for _ in range(5):
            errores.registrar(capturar(), "/api/x", "GET")
        self.assertEqual(len(_SMTPFalso.enviados), 2)          # un correo por destinatario, una sola vez
        with base.lectura() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM errores_log").fetchone()[0], 5)      # pero los 5 quedan registrados

    def test_tope_de_correos_por_hora(self):
        for i in range(errores.MAX_CORREOS_HORA + 5):
            try:
                exec(f"raise KeyError('x')" if i % 2 else f"raise OSError('x')")
            except Exception as e:  # noqa: BLE001
                errores.registrar(e, f"/api/ruta{i % 7}x/y" + "a" * i, "GET")      # rutas distintas = errores distintos
        self.assertLessEqual(len(_SMTPFalso.enviados) // 2, errores.MAX_CORREOS_HORA)

    def test_sin_destinatarios_o_sin_correo_no_envia_nada(self):
        with mock.patch.dict(os.environ, {"LIA_ALERTA_CORREO": ""}):
            errores.registrar(capturar(), "/api/a", "GET")
        with mock.patch.dict(os.environ, {"PITS_SMTP_USER": "", "PITS_SMTP_PASS": ""}):
            errores.registrar(capturar(), "/api/b", "GET")
        with mock.patch.dict(os.environ, {"LIA_ALERTA_CORREO": "no-es-correo, a b@c.cl"}):
            self.assertEqual(errores.destinos(), [])
        self.assertEqual(_SMTPFalso.enviados, [])

    def test_si_el_correo_falla_el_registro_igual_funciona(self):
        _SMTPFalso.falla = True
        r = errores.registrar(capturar(), "/api/a", "GET")
        self.assertEqual(r["tipo"], "ValueError")

    def test_registrar_nunca_lanza_errores(self):
        with mock.patch.object(base, "transaccion", side_effect=RuntimeError("base caída")):
            r = errores.registrar(capturar(), "/api/a", "GET")
        self.assertEqual(r["tipo"], "ValueError")
        self.assertIsInstance(errores.registrar(None, None, None), dict)

    def test_se_borran_los_de_mas_de_30_dias(self):
        errores.registrar(capturar(), "/api/vieja", "GET")
        with base.transaccion() as c:
            c.execute("UPDATE errores_log SET creado=?", ("2020-01-01T00:00:00",))
        errores.registrar(capturar(), "/api/nueva", "GET")
        with base.lectura() as c:
            self.assertEqual([f[0] for f in c.execute("SELECT ruta FROM errores_log").fetchall()], ["/api/nueva"])

    def test_resumen_agrupa(self):
        for _ in range(3):
            errores.registrar(capturar(), "/api/a", "GET")
        errores.registrar(KeyError("z"), "/api/b", "GET")
        r = errores.resumen(7)
        self.assertEqual(r["total"], 4)
        self.assertEqual((r["items"][0]["tipo"], r["items"][0]["veces"]), ("ValueError", 3))
        self.assertTrue(r["alerta_configurada"])
        self.assertNotIn("Ana", json.dumps(r))

    def test_el_manejador_global_responde_generico_y_registra(self):
        import app
        req = peticion(ruta="/api/panel/ventas/15")
        resp = asyncio.run(app._error_inesperado(req, capturar()))
        self.assertEqual(resp.status_code, 500)
        cuerpo = resp.body.decode()
        self.assertNotIn("Ana", cuerpo)
        self.assertNotIn("no se pudo", cuerpo)
        self.assertIn("/api/panel/ventas/{n}", self.todo_guardado())


class TestRutaDeErrores(SegBase):
    def test_solo_el_administrador_general_ve_los_errores(self):
        errores.registrar(KeyError("x"), "/api/a", "GET")
        self.assertEqual(self.codigo("GET", "/api/panel/plataforma/errores"), 401)
        self.assertEqual(self.codigo("GET", "/api/panel/plataforma/errores", self.atiende), 403)
        r = self.llamar("GET", "/api/panel/plataforma/errores", self.admin)
        self.assertEqual(r["total"], 1)


if __name__ == "__main__":
    unittest.main()
