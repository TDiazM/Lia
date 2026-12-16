"""Privacidad (Ley 21.719): aviso, consentimiento, limpieza por plazos, derechos de acceso y borrado, y comandos del chat."""
import json
import os
from datetime import timedelta

from helpers import BaseTest  # noqa: F401  (debe ir antes que fastapi)
from test_vivo import SID, VivoBase

import base
import db
import derivaciones
import empresas
import erp
import plataforma
import privacidad
import tienda
from base import ErrorNegocio, transaccion


def _vieja(dias):
    return (base.ahora() - timedelta(days=dias)).isoformat(timespec="seconds")


class TestPrivacidad(VivoBase):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        app.sesiones.clear()
        self.u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}

    def chat(self, t, sid=SID):
        return self.app.chat_web(self.app.ChatEntrada(mensaje=t, session_id=sid, empresa="pits"))["respuesta"]

    def deriv(self, nombre="Pedro Soto", correo="pedro@correo.cl", tel="+56 9 1234 5678", sesion=None):
        r = derivaciones.crear(1, "web", sesion or SID, "usuario_solicita_persona", "quiero ayuda",
                               {"nombre": nombre, "telefono": tel, "correo": correo}, ["hola"])
        return r["id"]

    # ---- aviso
    def test_aviso_publico_con_borrador_y_secciones(self):
        a = privacidad.aviso(1)
        self.assertTrue(a["borrador"])
        titulos = [s["titulo"] for s in a["secciones"]]
        self.assertIn("Tus derechos", titulos)
        self.assertIn("Cuánto tiempo los guardamos", titulos)
        html = privacidad.aviso_html(1)
        self.assertIn("Borrador", html)
        self.assertNotIn("<script", html)

    def test_aviso_escapa_el_nombre_del_responsable(self):
        empresas.guardar_config(self.u, 1, {"privacidad_responsable": "<b>X</b> & Cía"}, "")
        self.assertNotIn("<b>X</b>", privacidad.aviso_html(1))
        self.assertIn("&lt;b&gt;X&lt;/b&gt;", privacidad.aviso_html(1))

    def test_correo_de_privacidad_se_valida(self):
        with self.assertRaises(ErrorNegocio):
            empresas.guardar_config(self.u, 1, {"privacidad_correo": "no-es-correo"}, "")
        empresas.guardar_config(self.u, 1, {"privacidad_correo": "priv@pits.cl"}, "")
        self.assertEqual(privacidad.aviso(1)["correo"], "priv@pits.cl")

    # ---- plazos
    def test_plazos_por_defecto_y_limites(self):
        self.assertEqual(privacidad.dias("conversaciones"), 90)
        os.environ["LIA_RET_CONVERSACIONES"] = "1"
        try:
            self.assertEqual(privacidad.dias("conversaciones"), 7)           # mínimo
            os.environ["LIA_RET_CONVERSACIONES"] = "99999"
            self.assertEqual(privacidad.dias("conversaciones"), 3650)         # máximo
            os.environ["LIA_RET_CONVERSACIONES"] = "abc"
            self.assertEqual(privacidad.dias("conversaciones"), 90)
        finally:
            os.environ.pop("LIA_RET_CONVERSACIONES", None)

    # ---- consentimiento
    def test_chat_agrega_el_aviso_cuando_pide_datos(self):
        r = self.chat("quiero hablar con una persona")
        self.assertIn("¿Cómo te llamas?", r)
        self.assertIn("Escribe «privacidad»", r)
        self.assertNotIn("/privacidad?", r)             # nada de rutas sueltas dentro del chat
        self.assertNotIn("/privacidad", self.chat("hola", "w" + "d" * 32))

    def test_contacto_por_chat_queda_con_consentimiento(self):
        self.chat("quiero hablar con una persona")
        self.chat("Pedro Soto 987654321")
        with base.lectura() as c:
            f = c.execute("SELECT consentimiento_en, aviso_version FROM derivaciones ORDER BY id DESC LIMIT 1").fetchone()
        self.assertTrue(f["consentimiento_en"])
        self.assertEqual(f["aviso_version"], privacidad.VERSION_AVISO)

    def test_formulario_de_contacto_exige_aceptar(self):
        datos = {"nombre": "Ana", "empresa": "X", "correo": "ana@x.cl", "solucion": "todas", "detalle": ""}
        ent = plataforma.ContactoEntrada(**datos)
        self.assertFalse(ent.acepta_privacidad)
        sid = plataforma.guardar_solicitud(plataforma.ContactoEntrada(**datos, acepta_privacidad=True))
        with base.lectura() as c:
            f = c.execute("SELECT consentimiento_en, aviso_version FROM solicitudes WHERE id=?", (sid,)).fetchone()
        self.assertTrue(f["consentimiento_en"])

    def test_pedido_de_tienda_guarda_consentimiento(self):
        p = erp.crear_producto(1, self.u, {"codigo": "S1", "nombre": "Shampoo", "precio": 5000, "stock": 5, "categoria": "L", "marca": "V", "ubicacion": "B", "stock_minimo": 1})
        r = tienda.crear_pedido(1, {"nombre": "Ana Paz", "contacto": "ana@x.cl", "acepta_privacidad": True, "items": [{"id": p["id"], "cantidad": 1}]})
        with base.lectura() as c:
            f = c.execute("SELECT consentimiento_en FROM tienda_pedidos WHERE nombre='Ana Paz'").fetchone()
        self.assertTrue(f["consentimiento_en"])
        self.assertTrue(r["ok"])

    # ---- limpieza
    def test_limpieza_anonimiza_solicitudes_cerradas_viejas_y_respeta_las_recientes(self):
        vieja, reciente = self.deriv("Vieja Uno", "v@x.cl"), self.deriv("Nueva Dos", "n@x.cl", sesion="w" + "b" * 32)
        with transaccion() as c:
            c.execute("UPDATE derivaciones SET estado='cerrada', cerrada_en=?, actualizada=? WHERE id=?", (_vieja(400), _vieja(400), vieja))
            c.execute("INSERT INTO derivacion_chat (derivacion_id, empresa_id, autor, nombre, texto, creado) VALUES (?,?,?,?,?,?)", (vieja, 1, "cliente", "Vieja", "mi dato", _vieja(400)))
        res = privacidad.purgar()
        self.assertEqual(res["solicitudes"], 1)
        with base.lectura() as c:
            v = c.execute("SELECT contacto_nombre, contacto_correo, contacto_telefono, detalle FROM derivaciones WHERE id=?", (vieja,)).fetchone()
            n = c.execute("SELECT contacto_nombre, contacto_correo FROM derivaciones WHERE id=?", (reciente,)).fetchone()
            ch = c.execute("SELECT COUNT(*) FROM derivacion_chat WHERE derivacion_id=?", (vieja,)).fetchone()[0]
        self.assertEqual((v["contacto_nombre"], v["contacto_correo"], v["contacto_telefono"], v["detalle"]), (privacidad.ANONIMO, "", "", ""))
        self.assertEqual(ch, 0)
        self.assertEqual((n["contacto_nombre"], n["contacto_correo"]), ("Nueva Dos", "n@x.cl"))
        self.assertEqual(privacidad.purgar()["solicitudes"], 0)                # idempotente

    def test_limpieza_borra_conversaciones_viejas_sin_romper_derivaciones(self):
        plataforma.registrar_intercambio("web", SID, "hola", "buenas", 1)
        self.deriv()
        with transaccion() as c:
            c.execute("UPDATE derivaciones SET conversacion_id=(SELECT id FROM conversaciones LIMIT 1)")
        with transaccion() as c:
            c.execute("UPDATE conversaciones SET actualizada=?", (_vieja(200),))
        self.assertGreaterEqual(privacidad.purgar()["conversaciones"], 1)
        with base.lectura() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM mensajes").fetchone()[0], 0)

    def test_limpieza_anonimiza_pedidos_retirados_pero_conserva_la_venta(self):
        p = erp.crear_producto(1, self.u, {"codigo": "S1", "nombre": "Shampoo", "precio": 5000, "stock": 5, "categoria": "L", "marca": "V", "ubicacion": "B", "stock_minimo": 1})
        r = tienda.crear_pedido(1, {"nombre": "Ana Paz", "contacto": "ana@x.cl", "acepta_privacidad": True, "items": [{"id": p["id"], "cantidad": 1}]})
        with transaccion() as c:
            vid = c.execute("SELECT venta_id FROM tienda_pedidos").fetchone()[0]
            c.execute("UPDATE tienda_pedidos SET estado='retirado', actualizado=?", (_vieja(200),))
        self.assertEqual(privacidad.purgar()["pedidos"], 1)
        with base.lectura() as c:
            t = c.execute("SELECT nombre, contacto FROM tienda_pedidos WHERE venta_id=?", (vid,)).fetchone()
            v = c.execute("SELECT cliente, total FROM erp_ventas WHERE id=?", (vid,)).fetchone()
        self.assertEqual((t["nombre"], t["contacto"]), (privacidad.ANONIMO, ""))
        self.assertNotIn("Ana", v["cliente"])
        self.assertEqual(v["total"], r["total"])                                # la venta se conserva

    def test_la_limpieza_deja_registro_sin_datos_personales(self):
        privacidad.purgar()
        ult = privacidad.ultimas_limpiezas()
        self.assertEqual(len(ult), 1)
        self.assertTrue(all(isinstance(v, int) for v in ult[0]["resumen"].values()))

    # ---- derechos de las personas
    def test_exportar_y_borrar_por_correo_o_telefono(self):
        self.deriv("Pedro Soto", "pedro@correo.cl", "+56 9 1234 5678")
        self.deriv("Otra Persona", "otra@correo.cl", "+56 9 8888 8888", sesion="w" + "c" * 32)
        x = privacidad.exportar(1, "PEDRO@correo.cl", self.u)
        self.assertEqual(len(x["solicitudes"]), 1)
        self.assertEqual(x["solicitudes"][0]["nombre"], "Pedro Soto")
        self.assertEqual(len(privacidad.exportar(1, "912345678", self.u)["solicitudes"]), 1)      # por teléfono (últimos 8 dígitos)
        res = privacidad.borrar(1, "pedro@correo.cl", self.u)
        self.assertEqual(res["solicitudes"], 1)
        self.assertEqual(privacidad.exportar(1, "pedro@correo.cl", self.u)["solicitudes"], [])
        self.assertEqual(len(privacidad.exportar(1, "otra@correo.cl", self.u)["solicitudes"]), 1)  # la otra persona no se toca

    def test_borrar_se_audita_sin_guardar_el_dato(self):
        self.deriv()
        privacidad.borrar(1, "pedro@correo.cl", self.u)
        with base.lectura() as c:
            filas = c.execute("SELECT accion, detalle FROM auditoria WHERE accion LIKE 'privacidad.%'").fetchall()
        self.assertTrue(filas)
        self.assertNotIn("pedro", json.dumps([dict(f) for f in filas]).lower())

    def test_no_se_puede_buscar_con_texto_vago_ni_en_otra_empresa(self):
        for v in ("", "ana", "123", "@"):
            with self.assertRaises(ErrorNegocio):
                privacidad.exportar(1, v, self.u)
        self.deriv()
        adm = {"id": 99, "usuario": "root", "rol": "admin", "empresa_id": None}
        e2 = empresas.crear(adm, {"codigo": "otra", "nombre": "Otra", "modulos": ["chatbot"]})
        eid = e2.get("id") or (e2.get("empresa") or {}).get("id")
        self.assertEqual(privacidad.exportar(eid, "pedro@correo.cl", self.u)["solicitudes"], [])

    # ---- chat
    def test_borrar_mis_datos_desde_el_chat(self):
        self.chat("quiero hablar con una persona")
        self.chat("Pedro Soto pedro@correo.cl")
        r = self.chat("borrar mis datos")
        self.assertIn("Eliminé", r)
        self.assertEqual(privacidad.exportar(1, "pedro@correo.cl", self.u)["solicitudes"], [])
        with base.lectura() as c:
            nombre = c.execute("SELECT contacto_nombre FROM derivaciones").fetchone()[0]
        self.assertEqual(nombre, privacidad.ANONIMO)

    def test_privacidad_en_el_chat_con_url_publica_da_el_enlace_completo(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"LIA_URL_PUBLICA": "https://lia.ejemplo.cl/"}):
            r = self.chat("privacidad")
        self.assertIn("https://lia.ejemplo.cl/privacidad?empresa=pits", r)

    def test_pregunta_por_privacidad_en_el_chat(self):
        r = self.chat("que hacen con mis datos personales")
        self.assertIn("90 días", r)
        self.assertIn("borrar mis datos", r)
        self.assertNotIn("/privacidad?", r)             # sin URL pública configurada no se muestra ninguna ruta

    def test_frases_de_borrado_se_reconocen(self):
        from base import plegar
        for t in ("borrar mis datos", "quiero eliminar mis datos", "elimina mi correo", "mis datos borralos"):
            self.assertTrue(privacidad.pide_borrar_datos(plegar(t)), t)
        for t in ("quiero un shampoo", "borrar carrito", "datos del producto"):
            self.assertFalse(privacidad.pide_borrar_datos(plegar(t)), t)
