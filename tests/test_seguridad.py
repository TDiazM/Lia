"""Pruebas de seguridad (Etapa 1): sesión y permisos en pedidos/bodega, tótem con clave, límites de frecuencia con proxy,
CORS, identificadores de sesión y nombres de PDF."""
import os
import re
import unittest
from unittest import mock

from helpers import BaseTest            # (debe ir primero: prepara FastAPI o su sustituto de pruebas)

from fastapi import HTTPException
from starlette.requests import Request

import auth
import base
import empresas
import plataforma
import rutas_panel
from test_rutas import FastAPI

AQUI = os.path.dirname(os.path.abspath(__file__))
SES = "q" * 30


def pedido(**k):
    return plataforma.PedidoEntrada(items=[{"id": "1", "nombre": "Cera", "precio": 5000, "cant": 2}])


def peticion(ip="1.2.3.4", headers=None, query="", cookie=None, ruta="/"):
    h = [(b"host", b"testserver")] + [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    if cookie:
        h.append((b"cookie", f"{auth.COOKIE}={cookie}".encode()))
    return Request({"type": "http", "method": "GET", "path": ruta, "headers": h, "query_string": query.encode(),
                    "client": (ip, 1), "scheme": "http", "server": ("testserver", 80)})


class SegBase(BaseTest):
    def setUp(self):
        super().setUp()
        base._LIMITES.clear()
        self.app_rutas = FastAPI()
        plataforma.registrar_rutas(self.app_rutas, lambda e=1: [], {}, lambda: 0)
        rutas_panel.registrar(self.app_rutas)
        self.atiende = self.usuario("alicia", "atencion", 1)
        self.vende = self.usuario("vico", "vendedor", 1)
        self.admin = self.usuario("root", "admin")
        import inspect
        self._inspect = inspect

    def llamar(self, metodo, ruta, u=None, datos=None, query="", origen=None, ip="1.2.3.4"):
        for (m, patron), f in self.app_rutas.rutas.items():
            if m != metodo:
                continue
            hit = re.match("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", patron) + "$", ruta)
            if hit:
                break
        else:
            raise AssertionError(f"sin ruta {metodo} {ruta}")
        headers = {"origin": origen} if origen else {}
        req = peticion(ip, headers, query, auth._abrir_sesion(u["id"]) if u else None, ruta)
        kw = {}
        for n in self._inspect.signature(f).parameters:
            if n == "request":
                kw[n] = req
            elif n == "datos":
                kw[n] = datos if datos is not None else {}
            elif n == "data":
                kw[n] = datos
            elif n in hit.groupdict():
                kw[n] = int(hit.group(n))
        return f(**kw)

    def codigo(self, *a, **k):
        try:
            self.llamar(*a, **k)
        except HTTPException as e:
            return e.status_code
        return 200

    def otra_empresa(self):
        r = empresas.crear(self.admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp"]})
        return r["id"] if "id" in r else r["empresa"]["id"]


class TestPedidosDelTotem(SegBase):
    def test_sin_sesion_no_se_puede_listar_cambiar_ni_reiniciar(self):
        n = plataforma.crear_pedido(pedido(), 1)["numero"]
        self.assertEqual(self.codigo("GET", "/api/pedidos"), 401)
        self.assertEqual(self.codigo("POST", f"/api/pedidos/{n}/estado", datos={"estado": 3}), 401)
        self.assertEqual(self.codigo("POST", "/api/pedidos/reiniciar"), 401)
        self.assertEqual(plataforma.listar_pedidos_activos(50, 1)[0]["estado"], 0)         # nada cambió
        self.assertEqual(len(plataforma.listar_pedidos_activos(50, 1)), 1)

    def test_con_permiso_la_bodega_ve_y_gestiona_solo_su_empresa(self):
        otra = self.otra_empresa()
        mio = plataforma.crear_pedido(pedido(), 1)["numero"]
        ajeno = plataforma.crear_pedido(pedido(), otra)["numero"]
        r = self.llamar("GET", "/api/pedidos", self.atiende)
        self.assertEqual([p["numero"] for p in r["pedidos"]], [mio])
        self.assertNotIn("token", str(r))
        self.assertNotIn("token_hash", str(r))
        self.assertEqual(self.llamar("POST", f"/api/pedidos/{mio}/estado", self.atiende, datos={"estado": 1})["estado"], 1)
        self.assertEqual(self.codigo("POST", f"/api/pedidos/{ajeno}/estado", self.atiende, datos={"estado": 1}), 404)
        self.llamar("POST", "/api/pedidos/reiniciar", self.atiende)
        self.assertEqual(plataforma.listar_pedidos_activos(50, 1), [])
        self.assertEqual(len(plataforma.listar_pedidos_activos(50, otra)), 1)               # reiniciar no toca a otras empresas

    def test_el_administrador_general_no_ve_pedidos_de_las_empresas(self):
        plataforma.crear_pedido(pedido(), 1)
        self.assertEqual(self.codigo("GET", "/api/pedidos", self.admin), 403)
        self.assertEqual(self.codigo("POST", "/api/pedidos/reiniciar", self.admin), 403)

    def test_permiso_insuficiente_y_datos_invalidos(self):
        sin = self.usuario("sinperm", "vendedor", 1, permisos_quitar=["pedidos.ver", "pedidos.gestionar"])
        with base.transaccion() as c:
            c.execute("UPDATE usuarios SET permisos_quitar=? WHERE id=?", ('["pedidos.ver","pedidos.gestionar"]', sin["id"]))
        n = plataforma.crear_pedido(pedido(), 1)["numero"]
        self.assertEqual(self.codigo("GET", "/api/pedidos", sin), 403)
        self.assertEqual(self.codigo("POST", f"/api/pedidos/{n}/estado", sin, datos={"estado": 1}), 403)
        for malo in (9, -1, "1", None, True):
            self.assertEqual(self.codigo("POST", f"/api/pedidos/{n}/estado", self.atiende, datos={"estado": malo}), 422, malo)
        self.assertEqual(self.codigo("POST", f"/api/pedidos/{n}/estado", self.atiende, datos={"estado": 1}, origen="http://malo.com"), 403)

    def test_el_totem_crea_sin_sesion_y_recibe_una_clave(self):
        r = self.llamar("POST", "/api/pedidos", datos=pedido())
        self.assertGreaterEqual(len(r["token"]), 20)
        self.assertNotIn("token_hash", r)
        with base.lectura() as c:
            guardado = c.execute("SELECT token_hash FROM pedidos WHERE numero=?", (r["numero"],)).fetchone()[0]
        self.assertNotEqual(guardado, r["token"])                      # en la base solo queda el hash
        self.assertEqual(len(guardado), 64)

    def test_el_totem_consulta_solo_su_pedido(self):
        a = self.llamar("POST", "/api/pedidos", datos=pedido())
        b = self.llamar("POST", "/api/pedidos", datos=pedido())
        ok = self.llamar("POST", "/api/pedidos/consulta", datos=plataforma.ConsultaPedidoEntrada(numero=a["numero"], token=a["token"]))
        self.assertEqual(ok["numero"], a["numero"])
        self.assertNotIn("token", ok)
        for numero, token in ((a["numero"], b["token"]), (b["numero"], a["token"]), (a["numero"], "x" * 22), (99999, a["token"])):
            self.assertEqual(self.codigo("POST", "/api/pedidos/consulta", datos=plataforma.ConsultaPedidoEntrada(numero=numero, token=token)), 404)

    def test_pedidos_antiguos_sin_clave_no_se_pueden_consultar(self):
        n = plataforma.crear_pedido(pedido(), 1)["numero"]
        with base.transaccion() as c:
            c.execute("UPDATE pedidos SET token_hash='' WHERE numero=?", (n,))
        self.assertEqual(self.codigo("POST", "/api/pedidos/consulta", datos=plataforma.ConsultaPedidoEntrada(numero=n, token="x" * 22)), 404)

    def test_el_totem_de_otra_empresa_crea_pedidos_en_esa_empresa(self):
        otra = self.otra_empresa()
        r = self.llamar("POST", "/api/pedidos", datos=pedido(), query="empresa=otra")
        self.assertEqual(len(plataforma.listar_pedidos_activos(50, otra)), 1)
        self.assertEqual(plataforma.listar_pedidos_activos(50, 1), [])
        self.assertEqual(self.codigo("POST", "/api/pedidos", datos=pedido(), query="empresa=noexiste"), 404)

    def test_limite_de_pedidos_por_ip(self):
        for _ in range(plataforma.MAX_PEDIDOS_TOTEM):
            self.llamar("POST", "/api/pedidos", datos=pedido(), ip="7.7.7.7")
        self.assertEqual(self.codigo("POST", "/api/pedidos", datos=pedido(), ip="7.7.7.7"), 429)
        self.assertEqual(self.codigo("POST", "/api/pedidos", datos=pedido(), ip="8.8.8.8"), 200)


class TestIpYLimites(BaseTest):
    def tearDown(self):
        os.environ.pop("LIA_PROXIES_CONFIABLES", None)
        super().tearDown()

    def test_sin_proxy_configurado_el_encabezado_no_cuenta(self):
        r = peticion("5.5.5.5", {"X-Forwarded-For": "9.9.9.9"})
        self.assertEqual(base.ip_cliente(r), "5.5.5.5")

    def test_con_proxy_confiable_se_usa_la_ip_real(self):
        os.environ["LIA_PROXIES_CONFIABLES"] = "127.0.0.1, 10.0.0.0/8"
        self.assertEqual(base.ip_cliente(peticion("127.0.0.1", {"X-Forwarded-For": "200.1.2.3"})), "200.1.2.3")
        # el cliente intenta inventar una IP: se toma la última que agregó nuestro proxy (derecha), no la inventada
        self.assertEqual(base.ip_cliente(peticion("127.0.0.1", {"X-Forwarded-For": "1.1.1.1, 200.1.2.3"})), "200.1.2.3")
        self.assertEqual(base.ip_cliente(peticion("127.0.0.1", {"X-Forwarded-For": "200.1.2.3, 10.1.1.1"})), "200.1.2.3")
        self.assertEqual(base.ip_cliente(peticion("127.0.0.1")), "127.0.0.1")

    def test_un_cliente_directo_no_puede_hacerse_pasar_por_otro(self):
        os.environ["LIA_PROXIES_CONFIABLES"] = "127.0.0.1"
        self.assertEqual(base.ip_cliente(peticion("6.6.6.6", {"X-Forwarded-For": "1.2.3.4"})), "6.6.6.6")

    def test_encabezado_basura_se_ignora(self):
        os.environ["LIA_PROXIES_CONFIABLES"] = "127.0.0.1"
        self.assertEqual(base.ip_cliente(peticion("127.0.0.1", {"X-Forwarded-For": "no-es-ip"})), "127.0.0.1")

    def test_limitar(self):
        base._LIMITES.clear()
        for _ in range(3):
            base.limitar("k", 3, 60)
        with self.assertRaises(base.ErrorNegocio) as cm:
            base.limitar("k", 3, 60)
        self.assertEqual(cm.exception.status, 429)
        base.limitar("otra", 3, 60)


class TestCors(unittest.TestCase):
    def setUp(self):
        self._env = {k: os.environ.pop(k, None) for k in ("LIA_ORIGENES", "LIA_ENTORNO", "DATABASE_URL")}

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_en_produccion_el_comodin_se_ignora(self):
        os.environ["LIA_ENTORNO"] = "produccion"
        self.assertEqual(base.origenes_cors({"origenes_permitidos": ["*"]}), [])
        self.assertEqual(base.origenes_cors({"origenes_permitidos": ["*", "https://pits.cl/"]}), ["https://pits.cl"])

    def test_postgresql_cuenta_como_produccion(self):
        os.environ["DATABASE_URL"] = "postgresql://x"
        self.assertEqual(base.origenes_cors({"origenes_permitidos": ["*"]}), [])

    def test_la_variable_de_entorno_manda_sobre_config_json(self):
        os.environ["LIA_ORIGENES"] = "https://a.cl, https://b.cl"
        self.assertEqual(base.origenes_cors({"origenes_permitidos": ["https://otro.cl"]}), ["https://a.cl", "https://b.cl"])

    def test_en_desarrollo_se_permite_el_comodin(self):
        self.assertEqual(base.origenes_cors({"origenes_permitidos": ["*"]}), ["*"])

    def test_config_json_ya_no_trae_el_comodin(self):
        import json
        with open(os.path.join(AQUI, "..", "config.json"), encoding="utf-8") as f:
            self.assertNotIn("*", json.load(f).get("origenes_permitidos", []))


class TestChatYPdf(BaseTest):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        app.sesiones.clear()
        base._LIMITES.clear()

    def test_el_identificador_de_sesion_debe_ser_largo(self):
        for malo in ("web_demo", "ws1", "a" * 23, "con espacio" + "x" * 20, "a" * 65):
            with self.assertRaises(Exception):
                self.app.ChatEntrada(mensaje="hola", session_id=malo)
            with self.assertRaises(Exception):
                self.app.CarritoEntrada(session_id=malo)
        self.app.ChatEntrada(mensaje="hola", session_id=SES)
        with self.assertRaises(HTTPException):
            self.app.carrito_ver("corto", "pits")

    def test_limite_de_mensajes_por_sesion(self):
        for _ in range(self.app.MAX_CHAT_SESION):
            self.app.chat_web(self.app.ChatEntrada(mensaje="hola", session_id=SES))
        with self.assertRaises(HTTPException) as cm:
            self.app.chat_web(self.app.ChatEntrada(mensaje="hola", session_id=SES))
        self.assertEqual(cm.exception.status_code, 429)
        self.app.chat_web(self.app.ChatEntrada(mensaje="hola", session_id="otra" * 8))      # otra sesión no se ve afectada

    def test_limite_de_mensajes_por_ip_aunque_cambien_de_sesion(self):
        req = peticion("4.4.4.4")
        for i in range(self.app.MAX_CHAT_IP):
            self.app.chat_web(self.app.ChatEntrada(mensaje="hola", session_id=f"s{i:03d}" + "k" * 24), req)
        with self.assertRaises(HTTPException) as cm:
            self.app.chat_web(self.app.ChatEntrada(mensaje="hola", session_id="nueva" * 6), req)
        self.assertEqual(cm.exception.status_code, 429)

    def test_limite_de_tickets_por_ip(self):
        req = peticion("3.3.3.3")
        ticket = self.app.TicketEntrada(numero=1, items=[{"nombre": "Cera", "cantidad": 1, "precio": 1000}])
        with mock.patch.object(self.app, "generar_pdf_ticket", return_value="Ticket_" + "a" * 32 + ".pdf"):
            for _ in range(20):
                self.app.crear_ticket(ticket, req)
            with self.assertRaises(HTTPException) as cm:
                self.app.crear_ticket(ticket, req)
        self.assertEqual(cm.exception.status_code, 429)

    def test_los_pdf_tienen_nombre_aleatorio_que_no_revela_la_sesion(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, mock.patch.object(self.app, "PDF_DIR", d):
            items = [{"nombre": "Cera", "precio": 1000, "id": 1}]
            a = self.app.generar_pdf_cotizacion(items, SES)
            b = self.app.generar_pdf_cotizacion(items, SES)
            for n in (a, b):
                self.assertRegex(n, r"^Cotizacion_[0-9a-f]{32}\.pdf$")
                self.assertNotIn(SES[:10], n)
            self.assertNotEqual(a, b)
            t = self.app.generar_pdf_ticket(self.app.TicketEntrada(numero=7, items=[{"nombre": "Cera", "cantidad": 1, "precio": 1000}]))
            self.assertRegex(t, r"^Ticket_[0-9a-f]{32}\.pdf$")
            self.assertNotIn("_7_", t)

    def test_solo_se_descargan_pdf_con_nombre_aleatorio(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d, mock.patch.object(self.app, "PDF_DIR", d):
            for nombre in ("Cotizacion_cliente_20261214_101010.pdf", "Ticket_7_20261214_101010.pdf", "../x.pdf", "Cotizacion_" + "g" * 32 + ".pdf"):
                with open(os.path.join(d, "x.pdf"), "wb") as f:
                    f.write(b"%PDF")
                with self.assertRaises(HTTPException) as cm:
                    self.app.descargar_pdf(nombre)
                self.assertEqual(cm.exception.status_code, 404)

    def test_los_pdf_antiguos_se_siguen_limpiando(self):
        import tempfile
        import time
        with tempfile.TemporaryDirectory() as d, mock.patch.object(self.app, "PDF_DIR", d):
            viejo = os.path.join(d, "Cotizacion_cliente_20200101_101010.pdf")
            nuevo = os.path.join(d, "Cotizacion_" + "a" * 32 + ".pdf")
            for r in (viejo, nuevo):
                open(r, "wb").write(b"%PDF")
                os.utime(r, (time.time() - 10 * 86400,) * 2)
            self.app.limpiar_pdfs_viejos()
            self.assertEqual(os.listdir(d), [])


class TestPaginaBodega(BaseTest):
    def setUp(self):
        super().setUp()
        import app
        self.app = app
        self.vende = self.usuario("vico", "vendedor", 1)
        self.admin = self.usuario("root", "admin")

    def abrir(self, u=None, query=""):
        r = self.app._pagina_bodega(peticion(cookie=auth._abrir_sesion(u["id"]) if u else None, query=query, ruta="/bodega"))
        return r.status_code, getattr(r, "headers", {}).get("location", "")

    def test_sin_sesion_redirige_al_login(self):
        codigo, destino = self.abrir()
        self.assertEqual(codigo, 302)
        self.assertIn("/login", destino)

    def test_con_permiso_abre_la_pagina(self):
        self.assertEqual(self.abrir(self.vende)[0], 200)

    def test_el_administrador_general_no_entra_a_la_bodega_de_las_empresas(self):
        self.assertEqual(self.abrir(self.admin)[0], 403)

    def test_la_demo_incrustada_funciona_sin_sesion(self):
        self.assertEqual(self.abrir(query="embed=1")[0], 200)


class TestJavascriptDelTotem(unittest.TestCase):
    def leer(self, nombre):
        with open(os.path.join(AQUI, "..", "totem", nombre), encoding="utf-8") as f:
            return f.read()

    def test_el_totem_no_usa_math_random(self):
        self.assertNotIn("Math.random", self.leer("totem.js"))

    def test_el_totem_consulta_solo_sus_pedidos_con_clave(self):
        js = self.leer("store.js")
        self.assertIn("/consulta", js)
        self.assertIn("if (!ES_BODEGA) { sondearPropios(); return; }", js)

    def test_la_demo_incrustada_no_toca_el_servidor(self):
        self.assertIn("return !EMBED &&", self.leer("store.js"))


if __name__ == "__main__":
    unittest.main()
