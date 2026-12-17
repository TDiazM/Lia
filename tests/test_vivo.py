"""Pruebas de la atención en vivo: avisos por correo, asignación, aviso a los 5 minutos y chat entre cliente y trabajador."""
import os
import re
import unittest
from datetime import timedelta
from unittest import mock

from helpers import BaseTest

import atencion
import base
import derivaciones
import erp
import plataforma
import usuarios_srv
from base import ErrorNegocio

SID = "w" + "a1" * 16            # identificador de sesión del widget (128 bits en hexadecimal)
SID2 = "w" + "b2" * 16
AQUI = os.path.dirname(os.path.abspath(__file__))


def _poner_correo(uid, correo):
    with base.transaccion() as c:
        c.execute("UPDATE usuarios SET correo=? WHERE id=?", (correo, uid))


def _retroceder(did, minutos):
    """Hace que la solicitud parezca creada hace `minutos` minutos."""
    t = (base.ahora() - timedelta(minutes=minutos)).isoformat(timespec="seconds")
    with base.transaccion() as c:
        c.execute("UPDATE derivaciones SET creada=? WHERE id=?", (t, did))


class VivoBase(BaseTest):
    def setUp(self):
        super().setUp()
        self.correos = []
        self.estado_correo = "enviado"

        def falso(destinos, asunto, texto, adjuntos=None, html=None, imagenes=None):
            self.correos.append({"para": list(destinos), "asunto": asunto, "texto": texto})
            return self.estado_correo if destinos else "sin_destino"
        self._p = mock.patch.object(plataforma, "enviar_correo", falso)
        self._p.start()
        self.dueno = self.usuario("dueno", "cliente", 1)
        self.ana = self.usuario("ana", "atencion", 1)
        self.beto = self.usuario("beto", "atencion", 1)
        self.vende = self.usuario("vico", "vendedor", 1)
        _poner_correo(self.dueno["id"], "dueno@empresa.cl")
        _poner_correo(self.ana["id"], "ana@empresa.cl")
        _poner_correo(self.beto["id"], "beto@empresa.cl")

    def tearDown(self):
        self._p.stop()
        os.environ.pop("LIA_URL_PUBLICA", None)
        super().tearDown()

    def nueva(self, sesion=SID, canal="web", **contacto):
        return derivaciones.crear(1, canal, sesion, "usuario_solicita_persona", "", {"nombre": "Pedro", **contacto})


class TestCorreoDeUsuarios(VivoBase):
    def test_crear_y_editar_correo(self):
        r = usuarios_srv.crear(self.dueno, {"usuario": "nuevo", "rol": "vendedor", "correo": "nuevo@x.cl"})
        self.assertEqual(r["usuario"]["correo"], "nuevo@x.cl")
        e = usuarios_srv.editar(self.dueno, r["usuario"]["id"], {"correo": "otro@x.cl"})
        self.assertEqual(e["correo"], "otro@x.cl")
        e = usuarios_srv.editar(self.dueno, r["usuario"]["id"], {"correo": ""})
        self.assertEqual(e["correo"], "")

    def test_correo_invalido_se_rechaza(self):
        with self.assertRaises(ErrorNegocio):
            usuarios_srv.crear(self.dueno, {"usuario": "malo", "rol": "vendedor", "correo": "no-es-correo"})
        with self.assertRaises(ErrorNegocio):
            usuarios_srv.editar(self.dueno, self.ana["id"], {"correo": "x@@y"})

    def test_el_listado_incluye_el_correo(self):
        lista = {u["usuario"]: u for u in usuarios_srv.listar(self.dueno)}
        self.assertEqual(lista["ana"]["correo"], "ana@empresa.cl")


class TestAvisosPorCorreo(VivoBase):
    def test_solicitud_nueva_avisa_al_administrador_de_la_empresa(self):
        os.environ["LIA_URL_PUBLICA"] = "http://1.2.3.4:8000/"
        d = self.nueva(telefono="+56 9 1111 2222")
        self.assertEqual(len(self.correos), 1)
        c = self.correos[0]
        self.assertEqual(c["para"], ["dueno@empresa.cl"])          # solo el administrador (rol cliente), no el personal de atención
        self.assertIn(f"http://1.2.3.4:8000/panel#seguimiento/{d['id']}", c["texto"])
        self.assertIn("Pedro", c["texto"])
        self.assertIn("+56 9 1111 2222", c["texto"])
        notas = [h["nota"] for h in derivaciones.detalle(1, d["id"])["historial_estados"]]
        self.assertTrue(any(n.startswith("Correo a el administrador: enviado") for n in notas))

    def test_sin_direccion_publica_el_correo_indica_donde_buscar(self):
        self.nueva()
        self.assertNotIn("http", self.correos[0]["texto"])
        self.assertIn("Seguimiento de solicitudes", self.correos[0]["texto"])

    def test_si_falla_el_correo_la_solicitud_igual_se_guarda(self):
        self.estado_correo = "error: SMTPAuthenticationError"
        d = self.nueva()
        self.assertEqual(derivaciones.detalle(1, d["id"])["estado"], "pendiente")
        notas = " ".join(h["nota"] for h in derivaciones.detalle(1, d["id"])["historial_estados"])
        self.assertIn("falló el envío (SMTPAuthenticationError)", notas)

    def test_si_el_aviso_lanza_una_excepcion_la_solicitud_se_guarda(self):
        with mock.patch.object(atencion, "avisar_nueva", side_effect=RuntimeError("boom")):
            d = self.nueva(sesion=SID2)
        self.assertEqual(derivaciones.detalle(1, d["id"])["estado"], "pendiente")

    def test_sin_correo_cargado_queda_anotado(self):
        _poner_correo(self.dueno["id"], "")
        d = self.nueva()
        notas = " ".join(h["nota"] for h in derivaciones.detalle(1, d["id"])["historial_estados"])
        self.assertIn("nadie tiene correo cargado", notas)

    def test_no_se_vuelve_a_avisar_si_la_misma_sesion_repite_el_pedido(self):
        self.nueva()
        self.nueva()
        self.assertEqual(len(self.correos), 1)

    def test_asignar_avisa_al_trabajador_con_los_datos_del_cliente(self):
        os.environ["LIA_URL_PUBLICA"] = "https://lia.ejemplo.cl"
        d = self.nueva(telefono="+56 9 1111 2222", correo="pedro@x.cl")
        self.correos.clear()
        derivaciones.asignar(1, self.dueno, d["id"], self.ana["id"])
        self.assertEqual(len(self.correos), 1)
        c = self.correos[0]
        self.assertEqual(c["para"], ["ana@empresa.cl"])
        for dato in ("Pedro", "+56 9 1111 2222", "pedro@x.cl", "Motivo", f"https://lia.ejemplo.cl/panel#seguimiento/{d['id']}"):
            self.assertIn(dato, c["texto"])

    def test_asignarse_a_si_mismo_no_manda_correo(self):
        d = self.nueva()
        self.correos.clear()
        derivaciones.asignar(1, self.ana, d["id"], self.ana["id"])
        self.assertEqual(self.correos, [])

    def test_el_chat_del_cliente_recibe_ahora_te_atiende(self):
        d = self.nueva()
        derivaciones.asignar(1, self.dueno, d["id"], self.ana["id"])
        r = atencion.mensajes_para_cliente(1, SID, 0, "1.1.1.1")
        self.assertTrue(r["abierta"])
        self.assertEqual(r["atiende"], "ana")
        self.assertIn("Ahora te atiende ana.", [m["texto"] for m in r["mensajes"]])


class TestTomarYEscalar(VivoBase):
    def test_solo_uno_puede_tomar_la_solicitud(self):
        d = self.nueva()
        r = atencion.tomar(1, self.ana, d["id"])
        self.assertEqual((r["estado"], r["asignado_id"]), ("en_atencion", self.ana["id"]))
        with self.assertRaises(ErrorNegocio) as cm:
            atencion.tomar(1, self.beto, d["id"])
        self.assertEqual(cm.exception.status, 409)
        self.assertIn("ana", cm.exception.mensaje)
        self.assertEqual(derivaciones.detalle(1, d["id"])["asignado_id"], self.ana["id"])

    def test_quien_no_puede_atender_no_puede_tomar(self):
        d = self.nueva()
        with self.assertRaises(ErrorNegocio) as cm:
            atencion.tomar(1, self.vende, d["id"])
        self.assertEqual(cm.exception.status, 403)

    def test_no_se_toma_una_solicitud_de_otra_empresa(self):
        import empresas
        admin = self.usuario("root", "admin")
        r = empresas.crear(admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp"]})
        eid = r["id"] if "id" in r else r["empresa"]["id"]
        d = derivaciones.crear(eid, "web", SID2, "usuario_solicita_persona")
        with self.assertRaises(ErrorNegocio) as cm:
            atencion.tomar(1, self.ana, d["id"])
        self.assertEqual(cm.exception.status, 404)

    def test_no_se_toma_una_solicitud_cerrada(self):
        d = self.nueva()
        derivaciones.cambiar_estado(1, self.ana, d["id"], "cerrada")
        with self.assertRaises(ErrorNegocio) as cm:
            atencion.tomar(1, self.beto, d["id"])
        self.assertEqual(cm.exception.status, 409)

    def test_a_los_5_minutos_se_avisa_a_los_trabajadores_una_sola_vez(self):
        os.environ["LIA_URL_PUBLICA"] = "http://1.2.3.4:8000"
        d = self.nueva()
        self.assertEqual(atencion.revisar_escaladas(), 0)             # recién creada: todavía no
        _retroceder(d["id"], 6)
        self.correos.clear()
        self.assertEqual(atencion.revisar_escaladas(), 1)
        self.assertEqual(len(self.correos), 1)
        self.assertEqual(sorted(self.correos[0]["para"]), ["ana@empresa.cl", "beto@empresa.cl", "dueno@empresa.cl"])
        self.assertNotIn("vico", " ".join(self.correos[0]["para"]))
        self.assertIn(f"/panel#seguimiento/{d['id']}", self.correos[0]["texto"])
        self.assertEqual(atencion.revisar_escaladas(), 0)             # no se repite
        self.assertEqual(len(self.correos), 1)

    def test_no_se_escala_si_ya_esta_asignada_ni_si_es_muy_antigua(self):
        a = self.nueva()
        b = self.nueva(sesion=SID2)
        _retroceder(a["id"], 6)
        _retroceder(b["id"], 600)                                      # de hace 10 horas: no se manda un aviso masivo tras actualizar
        atencion.tomar(1, self.ana, a["id"])
        self.correos.clear()
        self.assertEqual(atencion.revisar_escaladas(), 0)
        self.assertEqual(self.correos, [])

    def test_escalada_concurrente_solo_avisa_una_vez(self):
        d = self.nueva()
        _retroceder(d["id"], 6)
        self.correos.clear()
        total = atencion.revisar_escaladas() + atencion.revisar_escaladas()
        self.assertEqual(total, 1)


class TestChatEnVivo(VivoBase):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        app.sesiones.clear()
        app._catalogo_erp.clear()
        erp.crear_producto(1, self.dueno, {"codigo": "C1", "nombre": "Cera Premium", "precio": 12000, "stock": 10})

    def chat(self, texto, sesion=SID):
        return self.app.chat_web(self.app.ChatEntrada(mensaje=texto, session_id=sesion, empresa="pits"))

    def test_flujo_completo(self):
        r = self.chat("quiero hablar con una persona")
        self.assertIn("¿Cómo te llamas?", r["respuesta"])
        r = self.chat("Pedro Soto")
        self.assertIn("No puedo asegurar", r["respuesta"])
        self.assertTrue(r["atencion"]["abierta"])
        d = derivaciones.listar(1, {})["items"][0]
        self.assertEqual((d["estado"], d["contacto_nombre"]), ("pendiente", "Pedro Soto"))
        # mientras nadie la tome, el bot sigue ayudando
        self.assertIn("Cera Premium", self.chat("cera")["respuesta"])
        # el trabajador la toma: el bot calla
        atencion.tomar(1, self.ana, d["id"])
        r = self.chat("hola, ¿me ayudan con la cera?")
        self.assertTrue(r["silencio"])
        self.assertEqual(r["respuesta"], "")
        self.assertEqual(r["atencion"]["atiende"], "ana")
        # el trabajador responde y el cliente lo ve
        atencion.responder(1, self.ana, d["id"], "Hola Pedro, soy Ana. ¿Qué cera buscas?")
        poll = atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")
        textos = [(m["autor"], m["texto"]) for m in poll["mensajes"]]
        self.assertIn(("trabajador", "Hola Pedro, soy Ana. ¿Qué cera buscas?"), textos)
        self.assertEqual(poll["atiende"], "ana")
        ultimo = poll["mensajes"][-1]["id"]
        self.assertEqual(atencion.mensajes_para_cliente(1, SID, ultimo, "9.9.9.9")["mensajes"], [])     # solo lo nuevo
        # el trabajador ve el mensaje del cliente
        hilo = atencion.hilo(1, d["id"])
        self.assertIn(("cliente", "hola, ¿me ayudan con la cera?"), [(m["autor"], m["texto"]) for m in hilo["mensajes"]])
        # anota la solución y cierra: el bot vuelve a responder
        r = atencion.cerrar(1, self.ana, d["id"], "Le recomendé la cera premium")
        self.assertEqual((r["estado"], r["solucion"]), ("cerrada", "Le recomendé la cera premium"))
        poll = atencion.mensajes_para_cliente(1, SID, ultimo, "9.9.9.9")
        self.assertFalse(poll["abierta"])
        self.assertTrue(any("La atención terminó" in m["texto"] for m in poll["mensajes"]))
        self.assertNotIn("cera premium", " ".join(m["texto"] for m in poll["mensajes"]).lower().replace("cera premium?", ""))   # la nota interna no se muestra
        self.assertIn("Cera Premium", self.chat("cera")["respuesta"])

    def test_el_chat_sigue_abierto_cuando_la_solicitud_pasa_a_contactada(self):
        """«Contactada» no corta la conversación: el cliente sigue recibiendo lo que escribe el trabajador y puede responderle."""
        self.chat("quiero hablar con una persona")
        self.chat("Pedro Soto")
        d = derivaciones.listar(1, {})["items"][0]
        atencion.tomar(1, self.ana, d["id"])
        derivaciones.cambiar_estado(1, self.ana, d["id"], "contactada")
        atencion.responder(1, self.ana, d["id"], "Te escribo ahora, Pedro")
        poll = atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")
        self.assertTrue(poll["abierta"])
        self.assertEqual(poll["atiende"], "ana")
        self.assertIn(("trabajador", "Te escribo ahora, Pedro"), [(m["autor"], m["texto"]) for m in poll["mensajes"]])
        r = self.chat("gracias, ¿tienen cera?")                 # el cliente responde: va al trabajador y el bot calla
        self.assertTrue(r["silencio"])
        self.assertIn(("cliente", "gracias, ¿tienen cera?"), [(m["autor"], m["texto"]) for m in atencion.hilo(1, d["id"])["mensajes"]])
        atencion.cerrar(1, self.ana, d["id"], "Listo")           # al cerrar sí termina
        self.assertFalse(atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")["abierta"])

    def test_la_nota_de_solucion_no_se_le_muestra_al_cliente(self):
        self.chat("quiero hablar con una persona")
        self.chat("Pedro")
        d = derivaciones.listar(1, {})["items"][0]
        atencion.tomar(1, self.ana, d["id"])
        atencion.cerrar(1, self.ana, d["id"], "NOTA INTERNA SECRETA")
        poll = atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")
        self.assertNotIn("SECRETA", str(poll))

    def test_un_cliente_solo_lee_los_mensajes_de_su_sesion(self):
        d = self.nueva()
        atencion.tomar(1, self.ana, d["id"])
        atencion.responder(1, self.ana, d["id"], "mensaje privado para SID")
        ajeno = atencion.mensajes_para_cliente(1, SID2, 0, "9.9.9.9")
        self.assertEqual(ajeno["mensajes"], [])
        self.assertFalse(ajeno["abierta"])
        propio = atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")
        self.assertIn("mensaje privado para SID", str(propio))

    def test_otra_empresa_no_lee_la_sesion(self):
        import empresas
        admin = self.usuario("root", "admin")
        r = empresas.crear(admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp"]})
        eid = r["id"] if "id" in r else r["empresa"]["id"]
        d = self.nueva()
        atencion.tomar(1, self.ana, d["id"])
        atencion.responder(1, self.ana, d["id"], "solo empresa 1")
        self.assertEqual(atencion.mensajes_para_cliente(eid, SID, 0, "9.9.9.9")["mensajes"], [])

    def test_identificadores_cortos_o_adivinables_no_sirven(self):
        for malo in ("w_abc123", "s1", "web_" + "a" * 20, "w" + "A" * 32, ""):
            with self.assertRaises(ErrorNegocio) as cm:
                atencion.mensajes_para_cliente(1, malo, 0, "9.9.9.9")
            self.assertEqual(cm.exception.status, 404)

    def test_sesion_sin_formato_del_widget_no_silencia_al_bot(self):
        antigua = "web_" + "c3" * 12                         # formato de otra página (no del widget): no puede leer respuestas
        d = derivaciones.crear(1, "web", antigua, "usuario_solicita_persona")
        atencion.tomar(1, self.ana, d["id"])
        r = self.chat("cera", sesion=antigua)               # el bot sigue atendiendo
        self.assertIn("Cera Premium", r["respuesta"])

    def test_solo_el_asignado_puede_responder_y_cerrar(self):
        d = self.nueva()
        with self.assertRaises(ErrorNegocio):
            atencion.responder(1, self.ana, d["id"], "sin asignar")
        atencion.tomar(1, self.ana, d["id"])
        for f in (lambda: atencion.responder(1, self.beto, d["id"], "intruso"), lambda: atencion.cerrar(1, self.beto, d["id"], "intruso")):
            with self.assertRaises(ErrorNegocio) as cm:
                f()
            self.assertEqual(cm.exception.status, 403)
        derivaciones.asignar(1, self.dueno, d["id"], self.beto["id"])       # reasignada: ahora responde Beto
        atencion.responder(1, self.beto, d["id"], "ahora te atiendo yo")
        with self.assertRaises(ErrorNegocio):
            atencion.responder(1, self.ana, d["id"], "ya no es mía")

    def test_el_trabajador_solo_ve_solicitudes_de_su_empresa(self):
        import empresas
        admin = self.usuario("root", "admin")
        r = empresas.crear(admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp"]})
        eid = r["id"] if "id" in r else r["empresa"]["id"]
        otra = derivaciones.crear(eid, "web", SID2, "usuario_solicita_persona")
        with self.assertRaises(ErrorNegocio) as cm:
            atencion.hilo(1, otra["id"])
        self.assertEqual(cm.exception.status, 404)
        with self.assertRaises(ErrorNegocio):
            atencion.responder(1, self.ana, otra["id"], "hola")

    def test_cerrar_exige_anotar_la_solucion(self):
        d = self.nueva()
        atencion.tomar(1, self.ana, d["id"])
        with self.assertRaises(ErrorNegocio):
            atencion.cerrar(1, self.ana, d["id"], "  ")
        self.assertEqual(derivaciones.detalle(1, d["id"])["estado"], "en_atencion")

    def test_el_totem_no_tiene_chat_en_vivo(self):
        d = self.nueva(sesion="t_1", canal="totem")
        atencion.tomar(1, self.ana, d["id"])
        with self.assertRaises(ErrorNegocio) as cm:
            atencion.responder(1, self.ana, d["id"], "hola")
        self.assertEqual(cm.exception.status, 409)

    def test_los_mensajes_se_guardan_y_entregan_como_texto_sin_cambios(self):
        self.chat("quiero hablar con una persona")
        self.chat("Pedro")
        d = derivaciones.listar(1, {})["items"][0]
        atencion.tomar(1, self.ana, d["id"])
        raro = "<img src=x onerror=alert(1)> & <b>hola</b>"
        self.chat(raro)
        atencion.responder(1, self.ana, d["id"], raro)
        self.assertEqual(atencion.hilo(1, d["id"])["mensajes"][-2]["texto"], raro)
        self.assertEqual(atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")["mensajes"][-1]["texto"], raro)

    def test_al_pedir_de_nuevo_no_se_vuelve_a_pedir_el_nombre(self):
        self.chat("quiero hablar con una persona")
        self.chat("Pedro")
        r = self.chat("necesito un asesor")
        self.assertNotIn("¿Cómo te llamas?", r["respuesta"])
        self.assertEqual(len(derivaciones.listar(1, {})["items"]), 1)

    def test_sin_respuesta_se_pide_telefono_o_correo_una_sola_vez(self):
        self.chat("quiero hablar con una persona")
        self.chat("Pedro")
        d = derivaciones.listar(1, {})["items"][0]
        self.assertEqual(atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")["mensajes"], [])      # antes de 5 min no se pide nada
        _retroceder(d["id"], 6)
        poll = atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")
        self.assertEqual(len(poll["mensajes"]), 1)
        self.assertIn("teléfono o correo", poll["mensajes"][0]["texto"])
        self.assertIn("No puedo asegurar", poll["mensajes"][0]["texto"])
        self.assertEqual(len(atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")["mensajes"]), 1)   # no se repite
        r = self.chat("mi correo es pedro@x.cl")
        self.assertIn("agregué tus datos", r["respuesta"])
        self.assertEqual(derivaciones.detalle(1, d["id"])["contacto_correo"], "pedro@x.cl")

    def test_no_se_pide_contacto_si_ya_lo_dejo(self):
        self.chat("quiero hablar con una persona")
        self.chat("Pedro +56 9 1234 5678")
        d = derivaciones.listar(1, {})["items"][0]
        _retroceder(d["id"], 30)
        self.assertEqual(atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")["mensajes"], [])

    def test_en_atencion_sin_respuesta_del_trabajador_tambien_se_pide_contacto(self):
        d = self.nueva()
        atencion.tomar(1, self.ana, d["id"])
        atencion.mensaje_cliente(1, SID, "¿hay alguien?")
        t = (base.ahora() - timedelta(minutes=7)).isoformat(timespec="seconds")
        with base.transaccion() as c:
            c.execute("UPDATE derivacion_chat SET creado=? WHERE autor='cliente'", (t,))
        textos = [m["texto"] for m in atencion.mensajes_para_cliente(1, SID, 0, "9.9.9.9")["mensajes"]]
        self.assertTrue(any("teléfono o correo" in x for x in textos))

    def test_limite_de_frecuencia_en_consultas_y_mensajes(self):
        self.nueva()
        for _ in range(40):
            atencion.mensajes_para_cliente(1, SID, 0, "5.5.5.5")
        with self.assertRaises(ErrorNegocio) as cm:
            atencion.mensajes_para_cliente(1, SID, 0, "5.5.5.5")
        self.assertEqual(cm.exception.status, 429)
        atencion.mensajes_para_cliente(1, SID, 0, "6.6.6.6")            # otra IP no se ve afectada
        d = derivaciones.listar(1, {})["items"][0]
        atencion.tomar(1, self.ana, d["id"])
        for _ in range(15):
            atencion.mensaje_cliente(1, SID, "hola")
        with self.assertRaises(ErrorNegocio) as cm:
            atencion.mensaje_cliente(1, SID, "hola")
        self.assertEqual(cm.exception.status, 429)

    def test_mensaje_de_cliente_se_limita_a_500_caracteres(self):
        d = self.nueva()
        atencion.tomar(1, self.ana, d["id"])
        atencion.mensaje_cliente(1, SID, "x" * 900)
        self.assertEqual(len(atencion.hilo(1, d["id"])["mensajes"][-1]["texto"]), 500)


class TestRutasEnVivo(BaseTest):
    """Las rutas HTTP: permisos del panel y consulta pública del widget."""

    def setUp(self):
        super().setUp()
        import rutas_panel
        from test_rutas import FastAPI
        self.app = FastAPI()
        rutas_panel.registrar(self.app)
        self.ana = self.usuario("ana", "atencion", 1)
        self.vende = self.usuario("vico", "vendedor", 1)
        self.d = derivaciones.crear(1, "web", SID, "usuario_solicita_persona", "", {"nombre": "Pedro"})

    def llamar(self, metodo, ruta, u=None, query="", datos=None):
        from test_rutas import RutasBase
        rb = RutasBase.__new__(RutasBase)
        rb.app = self.app
        return RutasBase.llamar(rb, metodo, ruta, rutas_token(u) if u else None, query, datos)

    def codigo(self, *a, **k):
        from fastapi import HTTPException
        try:
            self.llamar(*a, **k)
        except HTTPException as e:
            return e.status_code
        return 200

    def test_el_vendedor_no_puede_tomar_ni_responder(self):
        did = self.d["id"]
        self.assertEqual(self.codigo("POST", f"/api/panel/derivaciones/{did}/tomar", self.vende), 403)
        self.assertEqual(self.codigo("GET", f"/api/panel/derivaciones/{did}/chat", self.vende), 403)
        self.assertEqual(self.codigo("POST", f"/api/panel/derivaciones/{did}/mensaje", self.vende, datos={"texto": "hola"}), 403)

    def test_atencion_toma_responde_y_cierra(self):
        did = self.d["id"]
        r = self.llamar("POST", f"/api/panel/derivaciones/{did}/tomar", self.ana)
        self.assertEqual(r["estado"], "en_atencion")
        self.assertEqual(self.codigo("POST", f"/api/panel/derivaciones/{did}/mensaje", self.ana, datos={"texto": "Hola"}), 200)
        hilo = self.llamar("GET", f"/api/panel/derivaciones/{did}/chat", self.ana)
        self.assertEqual(hilo["mensajes"][-1]["texto"], "Hola")
        self.assertEqual(self.codigo("POST", f"/api/panel/derivaciones/{did}/cerrar", self.ana, datos={"solucion": ""}), 422)
        self.assertEqual(self.codigo("POST", f"/api/panel/derivaciones/{did}/cerrar", self.ana, datos={"solucion": "Resuelto"}), 200)

    def test_sin_sesion_el_panel_responde_401(self):
        self.assertEqual(self.codigo("POST", f"/api/panel/derivaciones/{self.d['id']}/tomar"), 401)

    def test_consulta_publica_del_widget(self):
        self.llamar("POST", f"/api/panel/derivaciones/{self.d['id']}/tomar", self.ana)
        r = self.llamar("GET", "/api/chat/mensajes", query=f"session_id={SID}&empresa=pits&desde=0")
        cuerpo = r.body.decode() if hasattr(r, "body") else str(r)
        self.assertIn("Ahora te atiende ana", cuerpo)
        self.assertIn("no-store", r.headers.get("cache-control", ""))
        self.assertEqual(self.codigo("GET", "/api/chat/mensajes", query="session_id=corto&empresa=pits"), 404)
        self.assertEqual(self.codigo("GET", "/api/chat/mensajes", query=f"session_id={SID}&empresa=noexiste"), 404)


def rutas_token(u):
    import auth
    return auth._abrir_sesion(u["id"])


class TestSeguridadDelWidget(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(AQUI, "..", "widget.js"), encoding="utf-8") as f:
            self.js = f.read()

    def test_el_identificador_usa_crypto_y_no_math_random(self):
        codigo = re.sub(r"//.*", "", self.js)
        self.assertIn("getRandomValues", codigo)
        self.assertNotIn("Math.random", codigo)

    def test_los_mensajes_se_pintan_como_texto(self):
        codigo = re.sub(r"//.*", "", self.js)
        self.assertNotIn("innerHTML", codigo)
        self.assertNotIn("insertAdjacentHTML", codigo)
        self.assertNotIn("document.write", codigo)

    def test_la_consulta_cada_3_segundos_solo_con_solicitud_abierta(self):
        self.assertIn("setInterval(sondear, 3000)", self.js)
        self.assertIn("if (d.atencion && d.atencion.abierta) iniciarSondeo()", self.js)
        self.assertIn("if (!d.abierta) { detenerSondeo()", self.js)

    def test_las_paginas_no_generan_sesiones_con_math_random(self):
        for nombre in ("demo-tienda.html", "index.html"):
            with open(os.path.join(AQUI, "..", nombre), encoding="utf-8") as f:
                self.assertNotIn("Math.random", f.read(), nombre)


if __name__ == "__main__":
    unittest.main()
