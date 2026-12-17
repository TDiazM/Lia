"""Avisos al cliente de la tienda web: correo de confirmación con QR, SMS de recordatorio y registro de envíos."""
import email
import os
import re
import unittest
from unittest import mock

from helpers import BaseTest

import base
import empresas
import erp
import notificaciones
import plataforma
import privacidad
import tienda
from base import ErrorNegocio

SMS_ENV = {"LIA_SMS_SID": "ACtest", "LIA_SMS_TOKEN": "secreto", "LIA_SMS_DESDE": "+15005550006"}
SMTP_ENV = {"PITS_SMTP_USER": "tienda@ejemplo.cl", "PITS_SMTP_PASS": "clave"}


class Base(BaseTest):
    def setUp(self):
        super().setUp()
        self.enviar_real = plataforma.enviar_correo            # la función verdadera, antes de reemplazarla por la de prueba
        self.u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        self.p = erp.crear_producto(1, self.u, {"codigo": "C1", "nombre": "Cera Premium", "precio": 12000, "stock": 20, "categoria": "Protección", "marca": "Vintex",
                                                "ubicacion": "B1", "stock_minimo": 2})
        self.correos, self.smss = [], []
        self._parches = [
            mock.patch.object(plataforma, "enviar_correo", side_effect=self._falso_correo),
            mock.patch("notificaciones.urllib.request.urlopen", side_effect=self._falso_sms),
            mock.patch.dict(os.environ, SMS_ENV),
        ]
        for x in self._parches:
            x.start()
            self.addCleanup(x.stop)

    def _falso_correo(self, destinos, asunto, texto, adjuntos=None, html=None, imagenes=None):
        self.correos.append({"destinos": destinos, "asunto": asunto, "texto": texto, "html": html, "imagenes": imagenes})
        return "enviado"

    def _falso_sms(self, req, timeout=0):
        self.smss.append({"url": req.full_url, "cuerpo": req.data.decode(), "auth": req.get_header("Authorization")})
        r = mock.MagicMock()
        r.status = 201
        r.__enter__.return_value = r
        return r

    def pedido(self, **extra):
        d = {"nombre": "Ana Pérez", "correo": "ana@correo.cl", "telefono": "+56 9 1234 5678", "acepta_privacidad": True, "items": [{"id": self.p["id"], "cantidad": 2}]}
        d.update(extra)
        return tienda.crear_pedido(1, d)

    def fila(self, vid):
        with base.lectura() as c:
            return dict(c.execute("SELECT * FROM tienda_pedidos WHERE venta_id = (SELECT id FROM erp_ventas WHERE numero = ? AND empresa_id = 1)", (vid,)).fetchone())

    def log(self):
        with base.lectura() as c:
            return [dict(f) for f in c.execute("SELECT * FROM notificaciones_log ORDER BY id").fetchall()]

    def vid(self, numero):
        return self.fila(numero)["venta_id"]


class TestConfirmacionPorCorreo(Base):
    def test_al_comprar_llega_un_correo_con_el_detalle_y_el_qr(self):
        r = self.pedido()
        self.assertEqual(len(self.correos), 1)
        m = self.correos[0]
        self.assertEqual(m["destinos"], ["ana@correo.cl"])
        self.assertNotIn("N°", m["asunto"] + m["texto"] + m["html"])            # el número interno de venta no se muestra al cliente
        self.assertIn("Cera Premium", m["html"])
        self.assertIn("cid:qr", m["html"])
        self.assertIn("$24.000", m["html"])
        f = self.fila(r["numero"])
        self.assertRegex(f["codigo"], r"^[0-9a-f]{8}$")
        self.assertIn(f["codigo"].upper(), m["texto"])
        self.assertIn(f["codigo"].upper(), m["html"])
        self.assertEqual(r["codigo"], f["codigo"].upper())
        self.assertEqual([i[0] for i in m["imagenes"]], ["qr"])
        self.assertTrue(m["imagenes"][0][1].startswith(b"\x89PNG"))

    def test_el_registro_guarda_el_destino_enmascarado(self):
        self.pedido()
        reg = self.log()
        self.assertEqual([(x["canal"], x["evento"], x["estado"]) for x in reg], [("correo", "confirmacion", "enviado")])
        self.assertNotIn("ana@correo.cl", reg[0]["destino"])
        self.assertTrue(reg[0]["destino"].startswith("a***@"))

    def test_sin_correo_no_se_envia_nada_al_comprar(self):
        self.pedido(correo="", telefono="+56 9 1234 5678")
        self.assertEqual(self.correos, [])
        self.assertEqual(self.smss, [])          # el SMS es solo para recordar, no para confirmar

    def test_campo_antiguo_contacto_sigue_funcionando(self):
        a = self.pedido(correo="", telefono="", contacto="luis@correo.cl")
        self.assertEqual(self.fila(a["numero"])["correo"], "luis@correo.cl")
        b = self.pedido(correo="", telefono="", contacto="9 8765 4321")
        f = self.fila(b["numero"])
        self.assertEqual((f["correo"], f["telefono"]), ("", "9 8765 4321"))

    def test_validaciones(self):
        for datos, texto in (({"correo": "", "telefono": ""}, "correo o un celular"), ({"correo": "ana@", "telefono": ""}, "correo válido"),
                             ({"correo": "", "telefono": "1234"}, "Celular")):
            with self.assertRaises(ErrorNegocio) as e:
                self.pedido(**datos)
            self.assertIn(texto, e.exception.mensaje)

    def test_si_el_envio_falla_la_compra_igual_se_registra(self):
        with mock.patch.object(notificaciones, "_correo_de_pedido", side_effect=RuntimeError("smtp caído")):
            r = self.pedido()
        self.assertTrue(r["ok"])
        self.assertEqual(self.fila(r["numero"])["estado"], "por_preparar")

    def test_avisos_desactivados_no_envian_nada(self):
        empresas.guardar_config(self.u, 1, {"tienda_avisos_activo": False})
        r = self.pedido()
        tienda.cambiar_estado(1, self.u, self.vid(r["numero"]), "listo")
        self.assertEqual((self.correos, self.smss, self.log()), ([], [], []))

    def test_la_respuesta_dice_a_que_correo_se_envio_solo_si_el_correo_esta_listo(self):
        self.assertEqual(self.pedido()["correo_aviso"], "")
        with mock.patch.dict(os.environ, SMTP_ENV):
            self.assertTrue(self.pedido()["correo_aviso"].startswith("a***@"))

    def test_incluye_el_texto_de_retiro_configurado(self):
        empresas.guardar_config(self.u, 1, {"tienda_retiro_info": "Retira en Av. Ejemplo 123, lunes a viernes"})
        self.pedido()
        self.assertIn("Av. Ejemplo 123", self.correos[0]["html"])
        self.assertIn("Av. Ejemplo 123", self.correos[0]["texto"])


class TestSmsYRecordatorio(Base):
    def listo(self, r):
        return tienda.cambiar_estado(1, self.u, self.vid(r["numero"]), "listo")

    def test_al_marcar_listo_llega_un_sms_y_un_correo(self):
        r = self.pedido()
        self.listo(r)
        self.assertEqual(len(self.smss), 1)
        s = self.smss[0]
        self.assertIn("api.twilio.com/2010-04-01/Accounts/ACtest/Messages.json", s["url"])
        self.assertTrue(s["auth"].startswith("Basic "))
        self.assertIn("%2B56912345678", s["cuerpo"])               # número en formato internacional
        self.assertIn("esta+listo+para+retirar", s["cuerpo"])
        self.assertIn(self.fila(r["numero"])["codigo"].upper(), s["cuerpo"])             # el SMS lleva el código de retiro
        self.assertNotIn(f"N+{r['numero']}", s["cuerpo"])
        self.assertEqual([m["asunto"].split(": ", 1)[1] for m in self.correos], ["Recibimos tu pedido", "Tu pedido está listo"])
        self.assertEqual([(x["canal"], x["evento"]) for x in self.log()], [("correo", "confirmacion"), ("sms", "listo"), ("correo", "listo")])

    def test_volver_a_listo_no_repite_el_aviso(self):
        r = self.pedido()
        self.listo(r)
        tienda.cambiar_estado(1, self.u, self.vid(r["numero"]), "por_preparar")
        self.listo(r)
        self.assertEqual(len(self.smss), 1)

    def test_sms_sin_configurar_se_anota_y_no_falla(self):
        with mock.patch.dict(os.environ, {k: "" for k in SMS_ENV}):
            r = self.pedido()
            self.assertEqual(self.listo(r)["estado"], "listo")
        self.assertEqual(self.smss, [])
        self.assertIn(("sms", "listo", "no_configurado"), [(x["canal"], x["evento"], x["estado"]) for x in self.log()])

    def test_celular_fijo_o_invalido_no_envia_sms(self):
        r = self.pedido(telefono="22 345 6789")                    # fijo: 9 dígitos que no empiezan con 9
        self.listo(r)
        self.assertEqual(self.smss, [])
        self.assertIn(("sms", "telefono_no_valido"), [(x["canal"], x["estado"]) for x in self.log()])

    def test_error_del_proveedor_se_anota_sin_romper(self):
        import urllib.error
        r = self.pedido()
        with mock.patch("notificaciones.urllib.request.urlopen", side_effect=urllib.error.HTTPError("u", 401, "x", {}, None)):
            self.listo(r)
        self.assertIn(("sms", "error: HTTP401"), [(x["canal"], x["estado"]) for x in self.log()])

    def envejecer(self, r, dias):
        viejo = (base.ahora() - __import__("datetime").timedelta(days=dias)).isoformat(timespec="seconds")
        with base.transaccion() as c:
            c.execute("UPDATE tienda_pedidos SET avisado_listo_en = ?, actualizado = ? WHERE venta_id = ?", (viejo, viejo, self.vid(r["numero"])))

    def test_recordatorio_a_los_dos_dias_una_sola_vez(self):
        r = self.pedido()
        self.listo(r)
        self.assertEqual(notificaciones.procesar_recordatorios(), 0)                # recién listo: todavía no
        self.envejecer(r, 3)
        self.assertEqual(notificaciones.procesar_recordatorios(), 1)
        self.assertEqual(len(self.smss), 2)
        self.assertIn("recordatorio", self.smss[1]["cuerpo"])
        self.assertIn(self.fila(r["numero"])["codigo"].upper(), self.smss[1]["cuerpo"])
        self.assertEqual(notificaciones.procesar_recordatorios(), 0)                # no se insiste
        self.assertEqual(len(self.smss), 2)

    def test_sin_celular_el_recordatorio_va_por_correo(self):
        r = self.pedido(telefono="")
        self.listo(r)
        self.envejecer(r, 3)
        notificaciones.procesar_recordatorios()
        self.assertEqual(self.smss, [])
        self.assertIn("Recordatorio", self.correos[-1]["asunto"])

    def test_no_recuerda_pedidos_retirados_ni_si_esta_apagado(self):
        a = self.pedido()
        self.listo(a)
        self.envejecer(a, 5)
        tienda.cambiar_estado(1, self.u, self.vid(a["numero"]), "retirado")
        self.assertEqual(notificaciones.procesar_recordatorios(), 0)
        b = self.pedido()
        self.listo(b)
        self.envejecer(b, 5)
        empresas.guardar_config(self.u, 1, {"tienda_recordatorio_dias": 0})
        self.assertEqual(notificaciones.procesar_recordatorios(), 0)

    def test_pedido_anulado_avisa_por_correo(self):
        r = self.pedido()
        tienda.anular_pedido(1, self.u, self.vid(r["numero"]), "cliente no vino")
        self.assertIn("fue cancelado", self.correos[-1]["asunto"])
        self.assertNotIn("cid:qr", self.correos[-1]["html"])
        self.assertIsNone(self.correos[-1]["imagenes"])


class TestQrYFormatos(Base):
    def test_qr_es_una_imagen_png_legible(self):
        png = notificaciones.generar_qr_png("PITS-7-0a1b2c3d")
        self.assertTrue(png.startswith(b"\x89PNG"))
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest("sin OpenCV para leer el QR")
        img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(cv2.QRCodeDetector().detectAndDecode(img)[0], "PITS-7-0a1b2c3d")

    def test_buscar_en_pedidos_con_lo_que_lee_el_lector_de_qr(self):
        r = self.pedido()
        f = self.fila(r["numero"])
        n = lambda q: tienda.listar_pedidos(1, {"estado": "todos", "q": q})["total"]  # noqa: E731
        self.assertEqual(n(f"PITS-{r['numero']}-{f['codigo']}"), 1)
        self.assertEqual(n(f"PITS-{r['numero']}"), 1)
        self.assertEqual(n(f"PITS-{r['numero']}-ffffffff"), 0)                      # código equivocado: no aparece
        self.assertEqual(n(f"#{r['numero']}"), 1)
        self.assertEqual(n("ana"), 1)
        self.assertEqual(n(f["codigo"].upper()), 1)                                 # el código que dice el cliente (B332B837)
        self.assertEqual(n("ffffffff"), 0)

    def test_el_codigo_de_retiro_siempre_lleva_una_letra(self):
        for _ in range(300):
            t = notificaciones.token_nuevo()
            self.assertRegex(t, r"^[0-9a-f]{8}$")
            self.assertFalse(t.isdigit())

    def test_leer_qr(self):
        self.assertEqual(notificaciones.leer_qr("PITS-12-0a1b2c3d"), (12, "0a1b2c3d"))
        self.assertEqual(notificaciones.leer_qr(" pits-12 "), (12, ""))
        self.assertIsNone(notificaciones.leer_qr("Ana Pérez"))
        self.assertIsNone(notificaciones.leer_qr("pits-12-xyz"))
        self.assertEqual(notificaciones.leer_qr("B332B837"), (None, "b332b837"))
        self.assertIsNone(notificaciones.leer_qr("12345678"))                       # solo dígitos: es un número, no un código

    def test_normalizar_telefono(self):
        for entrada, esperado in (("+56 9 1234 5678", "+56912345678"), ("9 1234 5678", "+56912345678"), ("56912345678", "+56912345678"),
                                  ("1234 5678", "+56912345678"), ("+1 415 555 2671", "+14155552671"), ("22 345 6789", ""), ("", ""), ("123", "")):
            self.assertEqual(notificaciones.normalizar_telefono(entrada), esperado, entrada)

    def test_enmascarar(self):
        self.assertEqual(notificaciones.enmascarar("ana@correo.cl"), "a***@correo.cl")
        self.assertEqual(notificaciones.enmascarar("+56912345678"), "+56 9 **** 5678")
        self.assertEqual(notificaciones.enmascarar(""), "***")

    def test_el_correo_real_lleva_html_con_el_qr_incrustado(self):
        enviados = []

        class SMTPFalso:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def starttls(self):
                pass

            def login(self, *a):
                pass

            def send_message(self, msg):
                enviados.append(msg)
        png = notificaciones.generar_qr_png("PITS-1-abcd1234")
        with mock.patch.dict(os.environ, SMTP_ENV), mock.patch("plataforma.smtplib.SMTP", SMTPFalso):
            res = self.enviar_real(["ana@correo.cl"], "Asunto", "texto plano", html="<p>hola <img src='cid:qr'></p>", imagenes=[("qr", png)])
        self.assertEqual(res, "enviado")
        msg = email.message_from_bytes(enviados[0].as_bytes())
        tipos = [p.get_content_type() for p in msg.walk()]
        self.assertIn("text/plain", tipos)
        self.assertIn("text/html", tipos)
        self.assertIn("image/png", tipos)
        img = next(p for p in msg.walk() if p.get_content_type() == "image/png")
        self.assertEqual(img["Content-ID"], "<qr>")
        self.assertEqual(img.get_payload(decode=True), png)


class TestPanelYPrivacidad(Base):
    def test_resumen_del_panel_y_prueba_de_correo(self):
        self.pedido()
        r = notificaciones.resumen_panel(1)
        self.assertEqual((r["activo"], r["dias"], r["sms_listo"]), (True, 2, True))
        self.assertEqual(len(r["registro"]), 1)
        with mock.patch.dict(os.environ, {k: "" for k in SMTP_ENV}):
            with self.assertRaises(ErrorNegocio) as e:
                notificaciones.probar_correo(1, "yo@correo.cl")
            self.assertIn("no está configurado", e.exception.mensaje)
        with mock.patch.dict(os.environ, SMTP_ENV):
            self.assertEqual(notificaciones.probar_correo(1, "yo@correo.cl")["destino"], "y***@correo.cl")
            with self.assertRaises(ErrorNegocio):
                notificaciones.probar_correo(1, "no-es-correo")
        self.assertEqual(self.correos[-1]["destinos"], ["yo@correo.cl"])

    def test_configuracion_valida_los_valores(self):
        for malo in ({"tienda_recordatorio_dias": 31}, {"tienda_recordatorio_dias": -1}, {"tienda_avisos_activo": "si"}):
            with self.assertRaises(ErrorNegocio):
                empresas.guardar_config(self.u, 1, malo)
        cfg = empresas.guardar_config(self.u, 1, {"tienda_recordatorio_dias": 5})
        self.assertEqual(cfg["tienda_recordatorio_dias"], 5)

    def test_borrar_datos_de_una_persona_quita_correo_celular_y_codigo(self):
        r = self.pedido()
        self.assertEqual(privacidad.exportar(1, "ana@correo.cl")["pedidos"][0]["numero"], self.vid(r["numero"]))
        self.assertEqual(len(privacidad.exportar(1, "9 1234 5678")["pedidos"]), 1)      # también por celular
        privacidad.borrar(1, "ana@correo.cl")
        f = self.fila(r["numero"])
        self.assertEqual((f["correo"], f["telefono"], f["codigo"], f["contacto"]), ("", "", "", ""))
        tienda.cambiar_estado(1, self.u, self.vid(r["numero"]), "listo")
        self.assertEqual(self.smss, [])                                                  # ya no se le avisa

    def test_la_limpieza_borra_el_registro_viejo_junto_con_los_pedidos(self):
        r = self.pedido()
        tienda.cambiar_estado(1, self.u, self.vid(r["numero"]), "retirado")
        viejo = (base.ahora() - __import__("datetime").timedelta(days=400)).isoformat(timespec="seconds")
        with base.transaccion() as c:
            c.execute("UPDATE notificaciones_log SET creado = ?", (viejo,))
            c.execute("UPDATE tienda_pedidos SET actualizado = ?", (viejo,))
        privacidad.purgar()
        self.assertEqual(self.log(), [])
        f = self.fila(r["numero"])
        self.assertEqual((f["correo"], f["telefono"]), ("", ""))


if __name__ == "__main__":
    unittest.main()
