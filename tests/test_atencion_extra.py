"""Atención en vivo: horario de atención, copia de la conversación al cerrar e indicador «escribiendo…»."""
from datetime import datetime

from helpers import BaseTest  # noqa: F401  (debe ir antes que fastapi)
from test_vivo import SID, VivoBase

import atencion
import derivaciones
import empresas
from base import ErrorNegocio


def cfg_horario(**extra):
    return {"horario_activo": True, "horario_dias": [0, 1, 2, 3, 4], "horario_desde": "09:00", "horario_hasta": "18:00", **extra}


class TestHorario(VivoBase):
    def test_en_horario_segun_dia_y_hora(self):
        cfg = {**empresas.obtener_config(1), **cfg_horario()}
        self.assertTrue(atencion.en_horario(cfg, datetime(2026, 12, 14, 10, 0)))      # lunes
        self.assertFalse(atencion.en_horario(cfg, datetime(2026, 12, 14, 18, 0)))     # justo al cierre
        self.assertFalse(atencion.en_horario(cfg, datetime(2026, 12, 14, 8, 59)))
        self.assertFalse(atencion.en_horario(cfg, datetime(2026, 12, 19, 11, 0)))     # sábado
        self.assertTrue(atencion.en_horario({**cfg, "horario_activo": False}, datetime(2026, 12, 19, 3, 0)))

    def test_texto_del_horario(self):
        self.assertEqual(atencion.texto_horario(cfg_horario()), "lunes a viernes de 09:00 a 18:00")
        self.assertEqual(atencion.texto_horario(cfg_horario(horario_dias=[0, 2, 4])), "lunes, miércoles, viernes de 09:00 a 18:00")

    def test_validaciones_de_configuracion(self):
        for malo in ({"horario_desde": "9:00"}, {"horario_dias": [7]}, {"horario_dias": "lunes"}, {"horario_activo": "si"},
                     {"horario_desde": "18:00", "horario_hasta": "09:00"}):
            with self.assertRaises(ErrorNegocio, msg=malo):
                empresas.guardar_config(self.dueno, 1, malo, "")
        cfg = empresas.guardar_config(self.dueno, 1, cfg_horario(horario_dias=[4, 1, 1]), "")
        self.assertEqual(cfg["horario_dias"], [1, 4])

    def test_el_chat_avisa_fuera_de_horario_solo_si_esta_activo(self):
        import app
        app.sesiones.clear()
        chat = lambda t, sid: app.chat_web(app.ChatEntrada(mensaje=t, session_id=sid, empresa="pits"))["respuesta"]  # noqa: E731
        sab = datetime(2026, 12, 19, 11, 0)
        from unittest import mock
        with mock.patch("base.ahora", return_value=sab):
            chat("quiero hablar con una persona", SID)
            self.assertNotIn("fuera de horario", chat("Pedro Soto 987654321", SID))      # horario sin activar
            empresas.guardar_config(self.dueno, 1, cfg_horario(), "")
            app.sesiones.clear()
            sid2 = "w" + "e" * 32
            chat("quiero hablar con una persona", sid2)
            r = chat("Ana Paz 912345678", sid2)
        self.assertIn("fuera de horario", r)
        self.assertIn("lunes a viernes de 09:00 a 18:00", r)


class TestCopiaAlCerrar(VivoBase):
    def preparar(self, correo="cli@correo.cl"):
        d = self.nueva(correo=correo) if correo else self.nueva()
        did = d["id"]
        atencion.tomar(1, self.ana, did)
        atencion.mensaje_cliente(1, SID, "Hola, busco cera")
        atencion.responder(1, self.ana, did, "Claro, te ayudo")
        return did

    def test_envia_copia_al_cliente_con_correo(self):
        did = self.preparar()
        atencion.cerrar(1, self.ana, did, "Se entregó la cotización")
        copia = [c for c in self.correos if c["para"] == ["cli@correo.cl"]]
        self.assertEqual(len(copia), 1)
        self.assertIn("Hola, busco cera", copia[0]["texto"])
        self.assertIn("Claro, te ayudo", copia[0]["texto"])
        self.assertIn("Se entregó la cotización", copia[0]["texto"])

    def test_no_envia_si_no_hay_correo_o_esta_apagado(self):
        did = self.preparar(correo="")
        atencion.cerrar(1, self.ana, did, "Resuelto por teléfono")
        self.assertFalse([c for c in self.correos if "cli@correo.cl" in c["para"]])
        empresas.guardar_config(self.dueno, 1, {"copia_cierre": False}, "")
        did2 = derivaciones.crear(1, "web", "w" + "f" * 32, "usuario_solicita_persona", "", {"nombre": "Luis", "correo": "luis@correo.cl"})["id"]
        atencion.tomar(1, self.ana, did2)
        atencion.mensaje_cliente(1, "w" + "f" * 32, "hola")
        atencion.cerrar(1, self.ana, did2, "Resuelto")
        self.assertFalse([c for c in self.correos if "luis@correo.cl" in c["para"]])


class TestEscribiendo(VivoBase):
    def setUp(self):
        super().setUp()
        atencion._ESCRIBIENDO.clear()

    def abrir(self):
        d = self.nueva()
        atencion.tomar(1, self.ana, d["id"])
        return d["id"]

    def test_el_cliente_ve_cuando_escribe_la_persona(self):
        did = self.abrir()
        self.assertFalse(atencion.mensajes_para_cliente(1, SID, 0)["escribiendo"])
        atencion.trabajador_escribe(1, self.ana, did)
        self.assertTrue(atencion.mensajes_para_cliente(1, SID, 0)["escribiendo"])

    def test_la_persona_ve_cuando_escribe_el_cliente(self):
        did = self.abrir()
        self.assertFalse(atencion.hilo(1, did)["cliente_escribe"])
        atencion.cliente_escribe(1, SID)
        self.assertTrue(atencion.hilo(1, did)["cliente_escribe"])

    def test_se_apaga_solo_pasados_los_segundos(self):
        did = self.abrir()
        atencion.cliente_escribe(1, SID)
        atencion._ESCRIBIENDO[(did, "cliente")] -= atencion.VENTANA_ESCRIBIENDO + 1
        self.assertFalse(atencion.hilo(1, did)["cliente_escribe"])

    def test_otro_trabajador_no_puede_marcar_ni_sesion_invalida(self):
        did = self.abrir()
        atencion.trabajador_escribe(1, self.beto, did)                      # no es quien atiende: no se marca
        self.assertFalse(atencion.mensajes_para_cliente(1, SID, 0)["escribiendo"])
        with self.assertRaises(ErrorNegocio):
            atencion.cliente_escribe(1, "sesion-mala")

    def test_sin_atencion_en_vivo_no_se_marca_nada(self):
        self.nueva()                                                         # pendiente: nadie atiende todavía
        atencion.cliente_escribe(1, SID)
        self.assertEqual(atencion._ESCRIBIENDO, {})
