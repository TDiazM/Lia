"""Etapa 4: cotización por correo desde el chat, vigencia del PDF, seguimiento de cotizaciones y preguntas sin respuesta."""
import os
import time
import unittest
from unittest import mock

from helpers import BaseTest
from test_seguridad import SegBase

import base
import cotizaciones
import erp
import plataforma

SES = "c" * 30


class _SMTPFalso:
    """Reemplaza smtplib.SMTP: guarda los mensajes que se habrían enviado."""
    enviados = []
    falla = False

    def __init__(self, *a, **k):
        if _SMTPFalso.falla:
            raise OSError("sin red")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, *a):
        pass

    def send_message(self, msg):
        _SMTPFalso.enviados.append(msg)


class Base(BaseTest):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        app.sesiones.clear()
        base._LIMITES.clear()
        _SMTPFalso.enviados, _SMTPFalso.falla = [], False
        self.env = mock.patch.dict(os.environ, {"PITS_SMTP_USER": "tienda@ejemplo.cl", "PITS_SMTP_PASS": "x"})
        self.env.start()
        self.smtp = mock.patch.object(plataforma.smtplib, "SMTP", _SMTPFalso)
        self.smtp.start()
        self.u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        r = erp.crear_producto(1, self.u, {"codigo": "C1", "nombre": "Cera Premium", "precio": 12000, "stock": 10})
        self.pid = r["id"] if "id" in r else r["producto"]["id"]

    def tearDown(self):
        self.smtp.stop()
        self.env.stop()
        super().tearDown()

    def chat(self, texto, ses=SES, ip="1.1.1.1"):
        return self.app.procesar_mensaje(ses, texto, 1, ip)

    def con_carrito(self, ses=SES):
        self.chat("cera", ses)
        self.chat("a", ses)


class TestCotizacionPorCorreo(Base):
    def test_pide_el_correo_y_lo_envia_con_el_pdf(self):
        self.con_carrito()
        r, _ = self.chat("envíame la cotización por correo")
        self.assertIn("¿A qué correo", r)
        r, pdf = self.chat("ana.perez@correo.cl")
        self.assertIn("an***@correo.cl", r)
        self.assertNotIn("ana.perez@correo.cl", r)               # el chat nunca repite la dirección completa
        self.assertTrue(pdf)
        self.assertEqual(len(_SMTPFalso.enviados), 1)
        msg = _SMTPFalso.enviados[0]
        self.assertEqual(msg["To"], "ana.perez@correo.cl")
        adjuntos = list(msg.iter_attachments())
        self.assertEqual(len(adjuntos), 1)
        self.assertTrue(adjuntos[0].get_content().startswith(b"%PDF"))
        self.assertIn("Cera Premium", msg.get_body().get_content())
        self.assertEqual(self.app.obtener_sesion(SES, 1)["carrito"], [])
        with base.lectura() as c:
            f = c.execute("SELECT contacto_correo, correo_estado FROM cotizaciones").fetchone()
        self.assertEqual((f[0], f[1]), ("ana.perez@correo.cl", "enviado"))

    def test_con_el_correo_en_la_misma_frase(self):
        self.con_carrito()
        r, _ = self.chat("mándame la cotización por correo a luis@dominio.cl")
        self.assertIn("lu***@dominio.cl", r)
        self.assertEqual(len(_SMTPFalso.enviados), 1)

    def test_despues_de_cotizar_se_puede_enviar_la_misma(self):
        self.con_carrito()
        self.chat("cotizar")
        r, pdf = self.chat("enviar la cotización por correo a luis@dominio.cl")
        self.assertIn("lu***@dominio.cl", r)
        with base.lectura() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM cotizaciones").fetchone()[0], 1)    # no crea una segunda

    def test_carrito_vacio(self):
        r, _ = self.chat("enviar cotización por correo a luis@dominio.cl")
        self.assertIn("carrito está vacío", r)
        self.assertEqual(_SMTPFalso.enviados, [])

    def test_correo_invalido_y_cancelar(self):
        self.con_carrito()
        self.chat("enviar cotización por correo")
        r, _ = self.chat("no tengo")
        self.assertIn("No reconocí", r)
        r, _ = self.chat("cancelar")
        self.assertIn("Está bien", r)
        self.assertEqual(_SMTPFalso.enviados, [])
        self.assertEqual(len(self.app.obtener_sesion(SES, 1)["carrito"]), 1)       # el carrito sigue ahí

    def test_se_rinde_tras_dos_intentos_fallidos(self):
        self.con_carrito()
        self.chat("enviar cotización por correo")
        self.chat("xx")
        r, _ = self.chat("yy")
        self.assertIn("No pude leer", r)
        self.assertNotIn("esperando_correo_cot", self.app.obtener_sesion(SES, 1))

    def test_no_se_puede_inyectar_otro_destinatario(self):
        self.con_carrito()
        self.chat("enviar cotización por correo")
        self.chat("ana@correo.cl\nBcc: victima@otro.cl")
        msg = _SMTPFalso.enviados[0]
        self.assertEqual(msg["To"], "ana@correo.cl")
        self.assertIsNone(msg["Bcc"])

    def test_correos_demasiado_largos_o_raros_se_rechazan(self):
        from app import _correo_en_texto as f
        self.assertIsNone(f("a" * 70 + "@dominio.cl"))
        self.assertIsNone(f("a..b@dominio.cl"))
        self.assertIsNone(f("sin arroba"))
        self.assertEqual(f("Mi correo es Ana@Correo.CL, gracias"), "ana@correo.cl")

    def test_limite_por_direccion_no_se_puede_llenar_de_correos_a_un_tercero(self):
        for i in range(self.app.MAX_COT_CORREO_DIRECCION):
            ses = f"s{i}" + "z" * 28
            self.con_carrito(ses)
            self.chat("enviar cotización por correo a victima@otro.cl", ses)
        ses = "sn" + "z" * 28
        self.con_carrito(ses)
        r, _ = self.chat("enviar cotización por correo a victima@otro.cl", ses)
        self.assertIn("ya se enviaron varias", r)
        self.assertEqual(len(_SMTPFalso.enviados), self.app.MAX_COT_CORREO_DIRECCION)

    def test_limite_por_sesion_y_por_ip(self):
        for i in range(self.app.MAX_COT_CORREO_SESION):
            self.con_carrito()
            self.chat(f"enviar cotización por correo a p{i}@otro.cl")
        self.con_carrito()
        r, _ = self.chat("enviar cotización por correo a otro@otro.cl")
        self.assertIn("ya se enviaron varias", r)
        base._LIMITES.clear()
        for i in range(self.app.MAX_COT_CORREO_IP):
            ses = f"i{i}" + "q" * 28
            self.con_carrito(ses)
            self.chat(f"enviar cotización por correo a q{i}@otro.cl", ses, ip="9.9.9.9")
        ses = "in" + "q" * 28
        self.con_carrito(ses)
        r, _ = self.chat("enviar cotización por correo a zz@otro.cl", ses, ip="9.9.9.9")
        self.assertIn("ya se enviaron varias", r)

    def test_si_el_correo_falla_se_ofrece_el_pdf_y_no_se_guarda_la_direccion(self):
        _SMTPFalso.falla = True
        self.con_carrito()
        r, pdf = self.chat("enviar cotización por correo a luis@dominio.cl")
        self.assertIn("No pude enviar", r)
        self.assertTrue(pdf)
        with base.lectura() as c:
            f = c.execute("SELECT contacto_correo, correo_estado FROM cotizaciones").fetchone()
        self.assertEqual(f[0], "")
        self.assertTrue(f[1].startswith("error"))

    def test_sin_correo_configurado_se_mantiene_el_mensaje_anterior(self):
        with mock.patch.dict(os.environ, {"PITS_SMTP_USER": "", "PITS_SMTP_PASS": ""}):
            self.con_carrito()
            r, _ = self.chat("enviar cotización por correo")
        self.assertIn("no puedo enviar la cotización por correo", r)

    def test_otros_medios_siguen_ofreciendo_una_persona(self):
        self.con_carrito()
        r, _ = self.chat("mándame la cotización por el celular")
        self.assertIn("no puedo enviar", r)
        self.assertEqual(_SMTPFalso.enviados, [])


class TestVigenciaDelPdf(Base):
    def _crear(self, nombre, dias):
        os.makedirs(self.app.PDF_DIR, exist_ok=True)
        ruta = os.path.join(self.app.PDF_DIR, nombre)
        open(ruta, "wb").write(b"%PDF")
        os.utime(ruta, (time.time() - dias * 86400,) * 2)
        return ruta

    def test_las_cotizaciones_duran_mas_que_los_tickets(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, mock.patch.object(self.app, "PDF_DIR", d):
            cot3, cot9 = "Cotizacion_" + "a" * 32 + ".pdf", "Cotizacion_" + "b" * 32 + ".pdf"
            tic2 = "Ticket_" + "c" * 32 + ".pdf"
            for n, dias in ((cot3, 3), (cot9, 9), (tic2, 2)):
                self._crear(n, dias)
            self.app.limpiar_pdfs_viejos()
            self.assertEqual(sorted(os.listdir(d)), [cot3])

    def test_el_plazo_es_configurable(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, mock.patch.object(self.app, "PDF_DIR", d), mock.patch.dict(os.environ, {"LIA_COTIZACION_DIAS": "30"}):
            n = "Cotizacion_" + "a" * 32 + ".pdf"
            self._crear(n, 20)
            self.app.limpiar_pdfs_viejos()
            self.assertEqual(os.listdir(d), [n])
        self.assertEqual(cotizaciones.dias_de_vida_pdf({}), 7)
        self.assertEqual(cotizaciones.dias_de_vida_pdf({"cotizacion_dias": 14}), 14)
        self.assertEqual(cotizaciones.dias_de_vida_pdf({"cotizacion_dias": "x"}), 7)
        self.assertEqual(cotizaciones.dias_de_vida_pdf({"cotizacion_dias": 9999}), 365)
        self.assertEqual(cotizaciones.dias_de_vida_pdf({"cotizacion_dias": 0.2}), 1)

    def test_la_cotizacion_guardada_no_depende_del_pdf(self):
        self.con_carrito()
        self.chat("cotizar")
        lista = plataforma.listar_cotizaciones(10, 1)
        self.assertEqual(len(lista), 1)
        self.assertTrue(lista[0]["pdf_disponible"])
        os.remove(os.path.join(self.app.PDF_DIR, lista[0]["archivo"]))
        self.assertFalse(plataforma.listar_cotizaciones(10, 1)[0]["pdf_disponible"])
        self.assertEqual(plataforma.listar_cotizaciones(10, 1)[0]["items"][0]["nombre"], "Cera Premium")


class TestSeguimiento(Base, SegBase):
    def setUp(self):
        super().setUp()           # Base -> SegBase -> BaseTest (una sola base de pruebas)
        self.otra = self.otra_empresa()

    def cot(self, emp=1, dias=5, items=None, correo=""):
        items = items or [{"id": self.pid, "nombre": "Cera Premium", "precio": 12000}]
        cid = plataforma.registrar_cotizacion("web", "s" * 30, "", items, emp)
        antes = (base.ahora() - __import__("datetime").timedelta(days=dias)).isoformat(timespec="seconds")
        with base.transaccion() as c:
            c.execute("UPDATE cotizaciones SET creada=?, contacto_correo=? WHERE id=?", (antes, correo, cid))
        return cid

    def test_solo_aparecen_las_que_pasaron_el_plazo_y_siguen_abiertas(self):
        vieja, nueva, cerrada = self.cot(dias=5), self.cot(dias=0), self.cot(dias=9)
        cotizaciones.marcar(1, self.u, cerrada, "descartada")
        r = cotizaciones.por_seguir(1, 2)
        self.assertEqual([i["id"] for i in r["items"]], [vieja])
        self.assertEqual(r["monto"], 12000)
        self.assertEqual({i["id"] for i in cotizaciones.por_seguir(1, 0)["items"]}, {vieja, nueva})     # plazo configurable

    def test_cada_empresa_ve_solo_las_suyas(self):
        mia, ajena = self.cot(1), self.cot(self.otra)
        self.assertEqual([i["id"] for i in cotizaciones.por_seguir(1)["items"]], [mia])
        self.assertEqual([i["id"] for i in cotizaciones.por_seguir(self.otra)["items"]], [ajena])
        with self.assertRaises(base.ErrorNegocio) as cm:
            cotizaciones.marcar(1, self.u, ajena, "vendida")
        self.assertEqual(cm.exception.status, 404)

    def test_posible_venta(self):
        cid = self.cot(dias=5)
        self.assertIsNone(cotizaciones.por_seguir(1)["items"][0]["posible_venta"])
        erp.crear_venta(1, self.u, {"metodo_pago": "efectivo", "items": [{"producto_id": self.pid, "cantidad": 1}]}, set(), exigir_caja=False)
        pv = cotizaciones.por_seguir(1)["items"][0]["posible_venta"]
        self.assertEqual(pv["numero"], 1)

    def test_una_venta_anterior_a_la_cotizacion_no_cuenta(self):
        erp.crear_venta(1, self.u, {"metodo_pago": "efectivo", "items": [{"producto_id": self.pid, "cantidad": 1}]}, set(), exigir_caja=False)
        with base.transaccion() as c:
            c.execute("UPDATE erp_ventas SET creada=?", ((base.ahora() - __import__("datetime").timedelta(days=10)).isoformat(timespec="seconds"),))
        self.cot(dias=5)
        self.assertIsNone(cotizaciones.por_seguir(1)["items"][0]["posible_venta"])

    def test_marcar_estados_y_nota(self):
        cid = self.cot()
        r = cotizaciones.marcar(1, self.u, cid, "contactada", "Llamé y quedó de pasar el sábado")
        self.assertEqual(r["estado"], "contactada")
        self.assertEqual(cotizaciones.por_seguir(1)["items"][0]["nota"], "Llamé y quedó de pasar el sábado")
        for malo in ("", "borrada", "VENDIDA "):
            with self.assertRaises(base.ErrorNegocio):
                cotizaciones.marcar(1, self.u, cid, malo)
        cotizaciones.marcar(1, self.u, cid, "vendida")
        self.assertEqual(cotizaciones.por_seguir(1)["items"], [])

    def test_recordatorio_una_sola_vez_y_con_texto_fijo(self):
        cid = self.cot(correo="ana@correo.cl")
        r = cotizaciones.enviar_recordatorio(1, self.u, cid, "PITS")
        self.assertEqual(r["estado"], "contactada")
        msg = _SMTPFalso.enviados[0]
        self.assertEqual(msg["To"], "ana@correo.cl")
        self.assertIn("Cera Premium", msg.get_content())
        with self.assertRaises(base.ErrorNegocio) as cm:
            cotizaciones.enviar_recordatorio(1, self.u, cid, "PITS")
        self.assertEqual(cm.exception.status, 409)
        self.assertEqual(len(_SMTPFalso.enviados), 1)

    def test_recordatorio_requiere_correo_y_estar_abierta(self):
        sin = self.cot()
        with self.assertRaises(base.ErrorNegocio):
            cotizaciones.enviar_recordatorio(1, self.u, sin, "PITS")
        cerrada = self.cot(correo="a@b.cl")
        cotizaciones.marcar(1, self.u, cerrada, "descartada")
        with self.assertRaises(base.ErrorNegocio):
            cotizaciones.enviar_recordatorio(1, self.u, cerrada, "PITS")
        ajena = self.cot(self.otra, correo="a@b.cl")
        with self.assertRaises(base.ErrorNegocio) as cm:
            cotizaciones.enviar_recordatorio(1, self.u, ajena, "PITS")
        self.assertEqual(cm.exception.status, 404)

    def test_recordatorio_con_el_correo_caido_no_queda_como_enviado(self):
        cid = self.cot(correo="ana@correo.cl")
        _SMTPFalso.falla = True
        with self.assertRaises(base.ErrorNegocio):
            cotizaciones.enviar_recordatorio(1, self.u, cid, "PITS")
        _SMTPFalso.falla = False
        cotizaciones.enviar_recordatorio(1, self.u, cid, "PITS")          # se puede reintentar

    def test_el_listado_oculta_la_direccion_completa(self):
        self.cot(correo="ana.perez@correo.cl")
        i = cotizaciones.por_seguir(1)["items"][0]
        self.assertEqual(i["correo"], "an***@correo.cl")
        self.assertNotIn("ana.perez", str(i))

    # ---- rutas: sesión y permisos
    def test_rutas_exigen_sesion_y_permiso(self):
        cid = self.cot(correo="ana@correo.cl")
        self.assertEqual(self.codigo("GET", "/api/panel/chatbot/cotizaciones/seguimiento"), 401)
        self.assertEqual(self.codigo("POST", f"/api/panel/chatbot/cotizaciones/{cid}/seguimiento", datos={"estado": "vendida"}), 401)
        self.assertEqual(self.codigo("GET", "/api/panel/chatbot/cotizaciones/seguimiento", self.admin), 403)           # admin general: privacidad
        self.assertEqual(self.codigo("GET", "/api/panel/chatbot/cotizaciones/seguimiento", self.vende), 403)           # vendedor no ve el chatbot
        self.assertEqual(self.codigo("POST", f"/api/panel/chatbot/cotizaciones/{cid}/recordatorio", self.vende), 403)
        r = self.llamar("GET", "/api/panel/chatbot/cotizaciones/seguimiento", self.atiende)
        self.assertEqual([i["id"] for i in r["items"]], [cid])
        self.llamar("POST", f"/api/panel/chatbot/cotizaciones/{cid}/seguimiento", self.atiende, datos={"estado": "contactada", "nota": "ok"})
        self.assertEqual(self.codigo("POST", f"/api/panel/chatbot/cotizaciones/{cid}/seguimiento", self.atiende, datos={"estado": "x"}), 422)
        self.assertEqual(self.codigo("POST", f"/api/panel/chatbot/cotizaciones/{cid}/seguimiento", self.atiende, datos={"estado": "vendida"}, origen="http://malo.com"), 403)

    def test_permiso_nuevo_en_los_roles_correctos(self):
        import permisos
        self.assertIn("cotizaciones.gestionar", permisos.ROL_PERMISOS["cliente"])
        self.assertIn("cotizaciones.gestionar", permisos.ROL_PERMISOS["atencion"])
        self.assertNotIn("cotizaciones.gestionar", permisos.ROL_PERMISOS["vendedor"])
        self.assertNotIn("cotizaciones.gestionar", permisos.ROL_PERMISOS["admin"])


class TestPreguntasSinRespuesta(Base):
    def test_cada_empresa_ve_las_suyas_y_agrupa_repetidas(self):
        import empresas
        otra = empresas.crear({"id": 0, "rol": "admin", "usuario": "root"}, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp", "chatbot"]})
        otra = otra["id"] if "id" in otra else otra["empresa"]["id"]
        for ses in ("a" * 30, "b" * 30):
            self.app.procesar_mensaje(ses, "cera inexistente xyz", 1)
        plataforma.registrar_intercambio("web", "a" * 30, "polvo de unicornio", "No encontré productos para eso.", 1)
        plataforma.registrar_intercambio("web", "z" * 30, "bujías", "No encontré productos para eso.", otra)
        propias = plataforma.preguntas_sin_respuesta(1)
        textos = [i["pregunta"] for i in propias["items"]]
        self.assertIn("polvo de unicornio", textos)
        self.assertNotIn("bujías", textos)
        self.assertEqual([i["pregunta"] for i in plataforma.preguntas_sin_respuesta(otra)["items"]], ["bujías"])
        for i in range(2):
            plataforma.registrar_intercambio("web", "c" * 30, "Polvo de Unicornio", "No encontré productos para eso.", 1)
        g = [i for i in plataforma.preguntas_sin_respuesta(1)["items"] if i["pregunta"].lower() == "polvo de unicornio"][0]
        self.assertEqual(g["veces"], 3)


if __name__ == "__main__":
    unittest.main()


class TestPedidoDelTotemConCatalogoReal(SegBase):
    """El tótem con catálogo real: precio y stock los decide el servidor."""

    def setUp(self):
        super().setUp()
        self.u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        a = erp.crear_producto(1, self.u, {"codigo": "A1", "nombre": "Cera Premium", "precio": 12000, "stock": 5})
        b = erp.crear_producto(1, self.u, {"codigo": "A2", "nombre": "Cera Agotada", "precio": 8000, "stock": 0})
        self.a = a["id"] if "id" in a else a["producto"]["id"]
        self.b = b["id"] if "id" in b else b["producto"]["id"]

    def pedir(self, *items):
        return plataforma.PedidoEntrada(items=[{"id": str(i), "nombre": "x", "precio": p, "cant": c} for i, p, c in items])

    def test_el_precio_lo_pone_el_servidor(self):
        r = self.llamar("POST", "/api/pedidos", datos=self.pedir((self.a, 1, 2)))        # el navegador dice «$1»
        self.assertEqual(r["total"], 24000)
        self.assertEqual(r["items"][0]["nombre"], "Cera Premium")
        self.assertEqual(r["items"][0]["precio"], 12000)

    def test_sin_stock_o_de_mas_se_rechaza_con_409(self):
        self.assertEqual(self.codigo("POST", "/api/pedidos", datos=self.pedir((self.b, 8000, 1))), 409)
        self.assertEqual(self.codigo("POST", "/api/pedidos", datos=self.pedir((self.a, 12000, 6))), 409)
        self.assertEqual(self.codigo("POST", "/api/pedidos", datos=self.pedir((self.a, 12000, 3), (self.a, 12000, 3))), 409)   # la suma pasa el stock
        self.assertEqual(plataforma.listar_pedidos_activos(50, 1), [])

    def test_productos_inventados_o_de_otra_empresa_se_rechazan(self):
        self.assertEqual(self.codigo("POST", "/api/pedidos", datos=self.pedir((999999, 1, 1))), 409)
        plataforma_demo = plataforma.PedidoEntrada(items=[{"id": "sh1", "nombre": "Demo", "precio": 1, "cant": 1}])
        self.assertEqual(self.codigo("POST", "/api/pedidos", datos=plataforma_demo), 409)         # ids de demostración no valen con catálogo real
        otra = self.otra_empresa()
        self.assertEqual(self.codigo("POST", "/api/pedidos", datos=self.pedir((self.a, 12000, 1)), query="empresa=otra"), 200)  # otra empresa sin catálogo: modo demostración

    def test_no_descuenta_el_stock(self):
        self.llamar("POST", "/api/pedidos", datos=self.pedir((self.a, 12000, 2)))
        import tienda
        self.assertEqual(tienda.por_ids(1, [self.a])[self.a]["max"], 5)

    def test_acepta_pedido_repetido_del_mismo_producto_sumando(self):
        r = self.llamar("POST", "/api/pedidos", datos=self.pedir((self.a, 1, 1), (self.a, 1, 2)))
        self.assertEqual(r["items"], [{"id": str(self.a), "nombre": "Cera Premium", "precio": 12000, "cant": 3}])
