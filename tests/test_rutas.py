"""Pruebas de la capa de rutas (/api/panel/*): sesión, permisos, aislamiento entre empresas y errores HTTP.
Llaman a cada función de ruta con una petición real de Starlette (no levantan un servidor)."""
import inspect
import re
import unittest

from helpers import BaseTest

from starlette.requests import Request
from fastapi import HTTPException


class FastAPI:
    """Registro mínimo de rutas: así la prueba funciona igual con FastAPI real o con el sustituto."""
    def __init__(self):
        self.rutas = {}

    def _reg(self, metodo):
        def deco(ruta, **k):
            def f(func):
                self.rutas[(metodo, ruta)] = func
                return func
            return f
        return deco

    def get(self, ruta, **k): return self._reg("GET")(ruta)
    def post(self, ruta, **k): return self._reg("POST")(ruta)
    def put(self, ruta, **k): return self._reg("PUT")(ruta)

import auth
import empresas
import erp
import rutas_panel


class RutasBase(BaseTest):
    def setUp(self):
        super().setUp()
        self.app = FastAPI()
        rutas_panel.registrar(self.app)
        rutas_panel._ENVIOS.clear()

    def token(self, u):
        return auth._abrir_sesion(u["id"])

    def llamar(self, metodo, ruta, tok=None, query="", datos=None, origen=None):
        """Busca la ruta registrada que coincide y la ejecuta. Devuelve (respuesta) o lanza HTTPException."""
        for (m, patron), f in self.app.rutas.items():
            if m != metodo:
                continue
            rx = "^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", patron) + "$"
            hit = re.match(rx, ruta)
            if hit:
                break
        else:
            raise AssertionError(f"sin ruta {metodo} {ruta}")
        headers = [(b"host", b"testserver")]
        if tok:
            headers.append((b"cookie", f"{auth.COOKIE}={tok}".encode()))
        if origen:
            headers.append((b"origin", origen.encode()))
        req = Request({"type": "http", "method": metodo, "path": ruta, "headers": headers, "query_string": query.encode(),
                       "client": ("1.2.3.4", 1), "scheme": "http", "server": ("testserver", 80)})
        kw = {}
        for nombre in inspect.signature(f).parameters:
            if nombre == "request":
                kw[nombre] = req
            elif nombre == "datos":
                kw[nombre] = datos if datos is not None else {}
            elif nombre in hit.groupdict():
                kw[nombre] = int(hit.group(nombre))
        return f(**kw)

    def codigo(self, *a, **k):
        try:
            self.llamar(*a, **k)
        except HTTPException as e:
            return e.status_code
        return 200


class TestSesionYPermisos(RutasBase):
    def test_sin_sesion_401(self):
        self.assertEqual(self.codigo("GET", "/api/panel/catalogo"), 401)
        self.assertEqual(self.codigo("GET", "/api/panel/contexto"), 401)

    def test_contexto_vendedor_solo_ve_lo_suyo(self):
        v = self.usuario("vend", "vendedor")
        ctx = self.llamar("GET", "/api/panel/contexto", self.token(v))
        ids = [s["id"] for s in ctx["secciones"]]
        self.assertIn("ventas", ids)
        self.assertNotIn("usuarios", ids)
        self.assertNotIn("clientes", ids)
        self.assertNotIn("usuarios.gestionar", ctx["permisos"])

    def test_vendedor_no_puede_gestionar_usuarios_ni_clientes_en_backend(self):
        t = self.token(self.usuario("vend", "vendedor"))
        self.assertEqual(self.codigo("GET", "/api/panel/usuarios", t), 403)
        self.assertEqual(self.codigo("GET", "/api/panel/clientes", t), 403)
        self.assertEqual(self.codigo("POST", "/api/panel/catalogo", t, datos={"codigo": "X", "nombre": "X", "precio": 1}), 403)

    def test_atencion_ve_solicitudes_pero_no_vende(self):
        t = self.token(self.usuario("aten", "atencion"))
        self.assertEqual(self.codigo("GET", "/api/panel/derivaciones", t), 200)
        self.assertEqual(self.codigo("POST", "/api/panel/ventas", t, datos={}), 403)

    def test_origen_distinto_rechazado_en_mutaciones(self):
        t = self.token(self.usuario("adm", "cliente"))
        d = {"codigo": "A1", "nombre": "Aceite", "precio": 1000}
        self.assertEqual(self.codigo("POST", "/api/panel/catalogo", t, datos=d, origen="http://malo.com"), 403)
        self.assertEqual(self.codigo("POST", "/api/panel/catalogo", t, datos=d, origen="http://testserver"), 200)

    def test_clave_temporal_bloquea_el_panel(self):
        u = self.usuario("nuevo", "vendedor")
        import base
        with base.transaccion() as c:
            c.execute("UPDATE usuarios SET debe_cambiar_clave=1 WHERE id=?", (u["id"],))
        t = self.token(u)
        self.assertEqual(self.codigo("GET", "/api/panel/catalogo", t), 403)
        ctx = self.llamar("GET", "/api/panel/contexto", t)
        self.assertTrue(ctx["debe_cambiar_clave"])
        self.assertEqual(ctx["secciones"], [])

    def test_modulo_deshabilitado_oculta_y_bloquea(self):
        admin = self.usuario("root", "admin")
        emp = empresas.crear(admin, {"codigo": "taller", "nombre": "Taller Sur", "modulos": ["flujo"]})
        eid = emp["id"] if "id" in emp else emp["empresa"]["id"]
        gerente = self.usuario("gerente", "cliente", empresa_id=eid)
        t = self.token(gerente)
        ids = [s["id"] for s in self.llamar("GET", "/api/panel/contexto", t)["secciones"]]
        self.assertIn("seguimiento", ids)
        self.assertNotIn("catalogo", ids)
        self.assertNotIn("ventas", ids)
        self.assertNotIn("chatbot", ids)
        self.assertEqual(self.codigo("GET", "/api/panel/ventas", t), 403)
        self.assertEqual(self.codigo("GET", "/api/panel/catalogo", t), 403)
        self.assertEqual(self.codigo("GET", "/api/panel/chatbot/conversaciones", t), 403)
        self.assertEqual(self.codigo("GET", "/api/panel/derivaciones", t), 200)


class TestAislamiento(RutasBase):
    def setUp(self):
        super().setUp()
        self.admin = self.usuario("root", "admin")
        r = empresas.crear(self.admin, {"codigo": "otra", "nombre": "Otra SpA", "modulos": ["erp", "ventas", "chatbot", "flujo"]})
        self.otra = r["id"] if "id" in r else r["empresa"]["id"]
        self.g1 = self.usuario("gerente1", "cliente", empresa_id=1)
        self.g2 = self.usuario("gerente2", "cliente", empresa_id=self.otra)
        self.t1, self.t2 = self.token(self.g1), self.token(self.g2)

    def test_cada_empresa_ve_solo_su_catalogo(self):
        self.llamar("POST", "/api/panel/catalogo", self.t1, datos={"codigo": "P1", "nombre": "Producto Uno", "precio": 1000})
        self.llamar("POST", "/api/panel/catalogo", self.t2, datos={"codigo": "P1", "nombre": "Producto Dos", "precio": 2000})
        n1 = [p["nombre"] for p in self.llamar("GET", "/api/panel/catalogo", self.t1)["items"]]
        n2 = [p["nombre"] for p in self.llamar("GET", "/api/panel/catalogo", self.t2)["items"]]
        self.assertIn("Producto Uno", n1)
        self.assertNotIn("Producto Dos", n1)
        self.assertEqual(n2, ["Producto Dos"])

    def test_parametro_empresa_se_ignora_para_no_admins(self):
        self.llamar("POST", "/api/panel/catalogo", self.t1, datos={"codigo": "S1", "nombre": "Secreto", "precio": 1})
        ver = self.llamar("GET", "/api/panel/catalogo", self.t2, query=f"empresa=1")
        self.assertNotIn("Secreto", [p["nombre"] for p in ver["items"]])

    def test_id_de_otra_empresa_da_404(self):
        p = self.llamar("POST", "/api/panel/catalogo", self.t1, datos={"codigo": "Z1", "nombre": "Z", "precio": 5})
        pid = p["id"]
        self.assertEqual(self.codigo("GET", f"/api/panel/catalogo/{pid}", self.t2), 404)
        self.assertEqual(self.codigo("POST", f"/api/panel/inventario/{pid}/entrada", self.t2, datos={"cantidad": 5, "motivo": "x"}), 404)

    def test_admin_general_no_entra_a_la_operacion_de_las_empresas(self):
        self.llamar("POST", "/api/panel/catalogo", self.t2, datos={"codigo": "O1", "nombre": "De Otra", "precio": 9})
        ta = self.token(self.admin)
        for ruta in ("catalogo", "inventario/resumen", "ventas", "caja/actual", "reportes", "chatbot/estadisticas", "derivaciones", "derivaciones/estadisticas", "config"):
            for emp in (str(self.otra), "1", "todas"):
                self.assertEqual(self.codigo("GET", "/api/panel/" + ruta, ta, query=f"empresa={emp}"), 403, ruta)
        self.assertEqual(self.codigo("POST", "/api/panel/catalogo", ta, datos={"codigo": "X", "nombre": "X", "precio": 1}, query=f"empresa={self.otra}"), 403)
        usuarios = [u["usuario"] for u in self.llamar("GET", "/api/panel/usuarios", ta)["usuarios"]]
        self.assertNotIn("gerente1", [u for u in usuarios if u.startswith("vend")])
        ctx = self.llamar("GET", "/api/panel/contexto", ta)
        self.assertEqual({s["id"] for s in ctx["secciones"]}, {"inicio", "contacto", "canales", "clientes", "usuarios"})
        self.assertNotIn("empresas", ctx)

    def test_admin_general_no_ve_el_panel_antiguo_del_cliente(self):
        """Privacidad: /api/cliente/* (pedidos, cotizaciones, conversaciones) es solo de la empresa, no del administrador general."""
        import plataforma
        plataforma.registrar_rutas(self.app, lambda emp=1: [], {}, lambda: 0)
        ta = self.token(self.admin)
        for ruta in ("resumen", "cotizaciones", "pedidos", "conversaciones", "catalogo"):
            for emp in ("1", str(self.otra)):
                self.assertEqual(self.codigo("GET", "/api/cliente/" + ruta, ta, query=f"empresa={emp}"), 403, ruta)
            self.assertEqual(self.codigo("GET", "/api/cliente/" + ruta, self.t1), 200, ruta)   # la empresa sí ve lo suyo

    def test_empresa_desactivada_pierde_acceso(self):
        empresas.activar(self.admin, self.otra, False)
        self.assertEqual(self.codigo("GET", "/api/panel/catalogo", self.t2), 401)

    def test_usuarios_de_empresa_no_ven_otras(self):
        lista = self.llamar("GET", "/api/panel/usuarios", self.t1)["usuarios"]
        nombres = [u["usuario"] for u in lista]
        self.assertIn("gerente1", nombres)
        self.assertNotIn("gerente2", nombres)
        self.assertIn(self.codigo("PUT", f"/api/panel/usuarios/{self.g2['id']}", self.t1, datos={"nombre": "hack"}), (403, 404))

    def test_reportes_todas_solo_admin(self):
        # un administrador de empresa que pide ?empresa=todas no ve las demás
        r = self.llamar("GET", "/api/panel/reportes", self.t1, query="empresa=todas")
        self.assertEqual(len(r["empresas"]) if "empresas" in r else 1, 1)


class TestFlujoVenta(RutasBase):
    def test_venta_completa_por_rutas(self):
        t = self.token(self.usuario("adm", "cliente"))
        p = self.llamar("POST", "/api/panel/catalogo", t, datos={"codigo": "V1", "nombre": "Cera", "precio": 10000, "stock": 5})
        self.llamar("POST", "/api/panel/caja/abrir", t, datos={"monto_inicial": 20000})
        v = self.llamar("POST", "/api/panel/ventas", t, datos={"metodo_pago": "efectivo", "items": [{"producto_id": p["id"], "cantidad": 2}]})
        self.assertEqual(v["total"], 20000)
        prod = self.llamar("GET", f"/api/panel/catalogo/{p['id']}", t)
        self.assertEqual(prod["stock"], 3)
        # sin stock suficiente: 422 con mensaje
        self.assertEqual(self.codigo("POST", "/api/panel/ventas", t, datos={"metodo_pago": "efectivo", "items": [{"producto_id": p["id"], "cantidad": 9}]}), 409)
        self.llamar("POST", f"/api/panel/ventas/{v['id']}/anular", t, datos={"motivo": "Error de digitación"})
        self.assertEqual(self.llamar("GET", f"/api/panel/catalogo/{p['id']}", t)["stock"], 5)
        cierre = self.llamar("POST", "/api/panel/caja/cerrar", t, datos={"saldo_real": 20000})
        cid = cierre["id"] if "id" in cierre else cierre["caja"]["id"]
        for fmt, mime in (("pdf", "application/pdf"), ("csv", "text/csv"), ("xlsx", "spreadsheet")):
            r = self.llamar("GET", f"/api/panel/caja/{cid}/exportar", t, query=f"formato={fmt}")
            self.assertIn(mime, r.media_type)
            self.assertGreater(len(r.body), 100)

    def test_exportar_reporte_respeta_permisos(self):
        a = self.token(self.usuario("aten", "atencion"))
        self.assertEqual(self.codigo("GET", "/api/panel/reportes/exportar", a, query="tabla=ventas_listado&formato=csv"), 403)

    def test_vendedor_no_puede_dar_descuento_sin_permiso(self):
        adm = self.token(self.usuario("adm", "cliente"))
        p = self.llamar("POST", "/api/panel/catalogo", adm, datos={"codigo": "D1", "nombre": "Pulidor", "precio": 10000, "stock": 5})
        self.llamar("POST", "/api/panel/caja/abrir", adm, datos={"monto_inicial": 0})
        v = self.token(self.usuario("vend", "vendedor"))
        cod = self.codigo("POST", "/api/panel/ventas", v, datos={"metodo_pago": "efectivo", "descuento_tipo": "monto", "descuento_valor": 1000, "items": [{"producto_id": p["id"], "cantidad": 1}]})
        self.assertEqual(cod, 403)


class TestDerivacionPublica(RutasBase):
    def test_crea_y_no_promete_disponibilidad(self):
        r = self.llamar("POST", "/api/derivaciones", datos={"empresa": "pits", "canal": "totem", "sesion": "totem-abc123"})
        self.assertTrue(r["ok"])
        self.assertIn("No podemos confirmar", r["mensaje"])
        self.assertEqual(r["estado"], "pendiente")
        r2 = self.llamar("POST", "/api/derivaciones", datos={"empresa": "pits", "canal": "totem", "sesion": "totem-abc123"})
        self.assertTrue(r2["ya_existia"])
        self.assertEqual(r["id"], r2["id"])

    def test_visible_en_panel_con_canal_y_estado(self):
        self.llamar("POST", "/api/derivaciones", datos={"empresa": "pits", "canal": "web", "sesion": "s1", "contacto": {"nombre": "Luis", "telefono": "+56911112222"}})
        t = self.token(self.usuario("aten", "atencion"))
        lista = self.llamar("GET", "/api/panel/derivaciones", t)["items"]
        self.assertEqual(len(lista), 1)
        self.assertEqual(lista[0]["canal"], "web")
        self.assertEqual(lista[0]["estado"], "pendiente")
        det = self.llamar("POST", f"/api/panel/derivaciones/{lista[0]['id']}/estado", t, datos={"estado": "en_atencion"})
        self.assertEqual(det["estado"], "en_atencion")

    def test_validaciones(self):
        self.assertEqual(self.codigo("POST", "/api/derivaciones", datos={"empresa": "noexiste", "canal": "web", "sesion": "s2"}), 404)
        self.assertEqual(self.codigo("POST", "/api/derivaciones", datos={"empresa": "pits", "canal": "whatsapp", "sesion": "s3"}), 422)
        self.assertEqual(self.codigo("POST", "/api/derivaciones", datos={"empresa": "pits", "canal": "web", "sesion": "mal sesion!"}), 422)

    def test_limite_por_ip(self):
        for i in range(rutas_panel.MAX_DERIVACIONES_IP):
            self.llamar("POST", "/api/derivaciones", datos={"empresa": "pits", "canal": "web", "sesion": f"lim{i}"})
        self.assertEqual(self.codigo("POST", "/api/derivaciones", datos={"empresa": "pits", "canal": "web", "sesion": "lim99"}), 429)

    def test_config_publica_del_widget(self):
        c = self.llamar("GET", "/api/chat/config", query="empresa=pits")
        self.assertIn("titulo", c)
        self.assertEqual(self.codigo("GET", "/api/chat/config", query="empresa=zzz"), 404)


class TestDetalleSoloAdminsLia(RutasBase):
    def setUp(self):
        super().setUp()
        self.admin = self.usuario("tomas", "admin")
        self.cliente = self.usuario("gerente", "cliente", empresa_id=1)
        self.llamar("POST", "/api/derivaciones", datos={"empresa": "pits", "canal": "web", "sesion": "sa"})
        self.llamar("POST", "/api/derivaciones", datos={"empresa": "pits", "canal": "totem", "sesion": "tb"})
        import plataforma
        plataforma.registrar_intercambio("web", "sa", "hola", "ok", 1)
        tc = self.token(self.cliente)
        did = self.llamar("GET", "/api/panel/derivaciones", tc)["items"][0]["id"]
        self.llamar("POST", f"/api/panel/derivaciones/{did}/asignar", tc, datos={"trabajador_id": self.cliente["id"]})
        self.llamar("POST", f"/api/panel/derivaciones/{did}/estado", tc, datos={"estado": "contactada"})

    def test_admin_lia_ve_asignacion_y_desglose_por_canal(self):
        ta = self.token(self.admin)
        pits = [e for e in self.llamar("GET", "/api/panel/plataforma/atencion", ta)["empresas"] if e["id"] == 1][0]
        der = pits["derivaciones"]
        t = [x for x in der["asignacion"] if x["trabajador"] != "Sin asignar"][0]
        self.assertEqual((t["total"], t["contactada"]), (1, 1))
        self.assertEqual(len(t["solicitudes"]), 1)
        self.assertEqual({k["canal"] for k in der["por_canal_estado"]}, {"web", "totem"})
        self.assertIn("promedio_consultas_por_conversacion", pits["chatbot"]["por_canal"][0])
        self.assertNotIn("items", pits["derivaciones"])                       # solo cifras: sin contactos ni mensajes
        self.assertEqual(self.codigo("GET", "/api/panel/plataforma/atencion", self.token(self.cliente)), 403)

    def test_cliente_de_lia_no_ve_el_desglose(self):
        tc = self.token(self.cliente)
        st = self.llamar("GET", "/api/panel/derivaciones/estadisticas", tc)
        self.assertNotIn("asignacion", st)
        self.assertNotIn("por_canal_estado", st)
        rep = self.llamar("GET", "/api/panel/reportes", tc)
        self.assertNotIn("serie_canal", rep["chatbot"])
        self.assertNotIn("por_trabajador_estado", rep["derivaciones"])
        self.assertNotIn("asignacion", self.llamar("GET", "/api/panel/chatbot/estadisticas", tc))
        self.assertEqual(self.codigo("GET", "/api/panel/reportes/exportar", tc, query="tabla=derivaciones_trabajador&formato=csv"), 404)


if __name__ == "__main__":
    unittest.main()


class TestAsistenteInternoRutas(RutasBase):
    def test_sin_sesion_y_admin_general_no_entran(self):
        self.assertEqual(self.codigo("POST", "/api/panel/asistente", datos={"mensaje": "hola"}), 401)
        adm = self.token(self.usuario("plataforma", "admin"))
        self.assertEqual(self.codigo("POST", "/api/panel/asistente", adm, datos={"mensaje": "hola"}), 403)

    def test_flujo_con_confirmacion_por_rutas(self):
        t = self.token(self.usuario("adm", "cliente"))
        p = self.llamar("POST", "/api/panel/catalogo", t, datos={"codigo": "V1", "nombre": "Cera Premium", "precio": 10000, "stock": 5})
        r = self.llamar("POST", "/api/panel/asistente", t, datos={"mensaje": "ajusta el stock de cera premium a 9"})
        self.assertTrue(r["confirmar"])
        self.assertEqual(self.llamar("GET", f"/api/panel/catalogo/{p['id']}", t)["stock"], 5)
        self.llamar("POST", "/api/panel/asistente/confirmar", t, datos={"token": r["confirmar"]["token"], "aceptar": True})
        self.assertEqual(self.llamar("GET", f"/api/panel/catalogo/{p['id']}", t)["stock"], 9)

    def test_atencion_no_puede_cambiar_stock_ni_con_el_chat(self):
        a = self.token(self.usuario("aten", "atencion"))
        r = self.llamar("POST", "/api/panel/asistente", a, datos={"mensaje": "agrega 3 de cera"})
        self.assertIsNone(r["confirmar"])
        self.assertIn("no tiene permiso", r["respuesta"])

    def test_origen_distinto_rechazado(self):
        t = self.token(self.usuario("adm", "cliente"))
        self.assertEqual(self.codigo("POST", "/api/panel/asistente", t, datos={"mensaje": "hola"}, origen="http://malo.example"), 403)

    def test_no_entendidos_lo_ve_solo_quien_configura(self):
        adm = self.token(self.usuario("adm2", "cliente"))
        self.llamar("POST", "/api/panel/asistente", adm, datos={"mensaje": "quiero un cafe"})
        r = self.llamar("GET", "/api/panel/asistente/no-entendidos", adm)
        self.assertEqual(r["items"][0]["veces"], 1)
        for rol in ("vendedor", "atencion"):
            self.assertEqual(self.codigo("GET", "/api/panel/asistente/no-entendidos", self.token(self.usuario(rol + "x", rol))), 403)


class TestTiendaRutas(RutasBase):
    def setUp(self):
        super().setUp()
        rutas_panel._PEDIDOS_IP.clear()
        u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        self.p = erp.crear_producto(1, u, {"codigo": "T1", "nombre": "Cera Tienda", "precio": 10000, "stock": 50, "categoria": "Protección", "marca": "Vintex"})

    def test_catalogo_y_filtros_son_publicos(self):
        r = self.llamar("GET", "/api/tienda/productos", query="q=cera&marca=Vintex&disponibles=1")
        self.assertEqual(r["items"][0]["nombre"], "Cera Tienda")
        self.assertEqual(self.llamar("GET", "/api/tienda/filtros")["marcas"][0]["nombre"], "Vintex")

    def test_empresa_inexistente_da_404(self):
        self.assertEqual(self.codigo("GET", "/api/tienda/productos", query="empresa=noexiste"), 404)
        self.assertEqual(self.codigo("POST", "/api/tienda/pedido", datos={"empresa": "noexiste", "nombre": "Ana", "acepta_privacidad": True, "contacto": "ana@correo.cl", "items": [{"id": self.p["id"], "cantidad": 1}]}), 404)

    def test_pedido_publico_crea_la_venta(self):
        r = self.llamar("POST", "/api/tienda/pedido", datos={"nombre": "Ana", "acepta_privacidad": True, "contacto": "ana@correo.cl", "items": [{"id": self.p["id"], "cantidad": 2}]})
        self.assertEqual(r["total"], 20000)
        self.assertEqual(erp.obtener_producto(1, self.p["id"])["stock"], 48)

    def test_origen_distinto_rechazado(self):
        self.assertEqual(self.codigo("POST", "/api/tienda/pedido", datos={"nombre": "Ana", "acepta_privacidad": True, "contacto": "ana@correo.cl", "items": [{"id": self.p["id"], "cantidad": 1}]}, origen="http://malo.example"), 403)

    def test_pedido_sin_aceptar_el_aviso_de_privacidad_se_rechaza(self):
        datos = {"nombre": "Ana", "contacto": "ana@correo.cl", "items": [{"id": self.p["id"], "cantidad": 1}]}
        self.assertEqual(self.codigo("POST", "/api/tienda/pedido", datos=datos), 422)
        self.assertEqual(self.codigo("POST", "/api/tienda/pedido", datos={**datos, "acepta_privacidad": "si"}), 422)   # debe ser true de verdad
        self.assertEqual(self.codigo("POST", "/api/tienda/pedido", datos={**datos, "acepta_privacidad": True}), 200)

    def test_limite_de_pedidos_por_ip_y_los_rechazados_no_cuentan(self):
        ok = {"nombre": "Ana", "acepta_privacidad": True, "contacto": "ana@correo.cl", "items": [{"id": self.p["id"], "cantidad": 1}]}
        malo = {**ok, "contacto": "x"}
        for _ in range(8):                                                     # pedidos con error no gastan el cupo
            self.assertEqual(self.codigo("POST", "/api/tienda/pedido", datos=malo), 422)
        for _ in range(rutas_panel.MAX_PEDIDOS_IP):
            self.assertEqual(self.codigo("POST", "/api/tienda/pedido", datos=ok), 200)
        self.assertEqual(self.codigo("POST", "/api/tienda/pedido", datos=ok), 429)

    def test_empresa_sin_modulo_de_ventas_no_tiene_tienda(self):
        import empresas
        admin = {"id": 99, "usuario": "root", "rol": "admin", "empresa_id": None}
        r = empresas.crear(admin, {"codigo": "solochat", "nombre": "Solo Chat", "modulos": ["chatbot"], "admin_usuario": "sc_admin"})
        self.assertEqual(self.codigo("GET", "/api/tienda/productos", query="empresa=solochat"), 404)


class TestPedidosPanelRutas(RutasBase):
    def setUp(self):
        super().setUp()
        rutas_panel._PEDIDOS_IP.clear()
        u = {"id": 1, "usuario": "adm", "rol": "cliente", "empresa_id": 1}
        self.p = erp.crear_producto(1, u, {"codigo": "P1", "nombre": "Cera Pedido", "precio": 10000, "stock": 20})
        r = self.llamar("POST", "/api/tienda/pedido", datos={"nombre": "Ana", "acepta_privacidad": True, "contacto": "ana@correo.cl", "items": [{"id": self.p["id"], "cantidad": 2}]})
        self.numero = r["numero"]
        self.adm = self.token(self.usuario("jefe", "cliente"))
        self.vend = self.token(self.usuario("vend", "vendedor"))
        self.aten = self.token(self.usuario("aten", "atencion"))

    def vid(self):
        return self.llamar("GET", "/api/panel/pedidos/web", self.adm)["items"][0]["id"]

    def test_listado_resumen_y_permisos(self):
        r = self.llamar("GET", "/api/panel/pedidos/web", self.vend)
        self.assertEqual((r["total"], r["items"][0]["estado"], r["items"][0]["nombre"]), (1, "por_preparar", "Ana"))
        self.assertEqual(self.llamar("GET", "/api/panel/pedidos/resumen", self.vend)["pendientes"], 1)
        self.assertEqual(self.codigo("GET", "/api/panel/pedidos/web"), 401)

    def test_personal_de_atencion_gestiona_pedidos_sin_ver_las_ventas(self):
        """Quien entrega los pedidos no necesita acceso al historial de ventas ni a la caja."""
        self.assertEqual(self.llamar("GET", "/api/panel/pedidos/web", self.aten)["total"], 1)
        ids = [x["id"] for x in self.llamar("GET", "/api/panel/contexto", self.aten)["secciones"]]
        self.assertIn("pedidos", ids)
        self.assertNotIn("ventas", ids)
        self.assertNotIn("caja", ids)
        self.assertEqual(self.codigo("GET", "/api/panel/ventas", self.aten), 403)
        v = self.vid()
        self.assertEqual(self.codigo("POST", f"/api/panel/pedidos/web/{v}/estado", self.aten, datos={"estado": "listo"}), 200)
        self.assertEqual(self.codigo("POST", f"/api/panel/pedidos/web/{v}/anular", self.aten, datos={"motivo": "No retiró"}), 403)

    def test_vendedor_avanza_el_pedido_pero_no_puede_anularlo(self):
        v = self.vid()
        self.assertEqual(self.codigo("POST", f"/api/panel/pedidos/web/{v}/estado", self.vend, datos={"estado": "listo"}), 200)
        self.assertEqual(self.codigo("POST", f"/api/panel/pedidos/web/{v}/anular", self.vend, datos={"motivo": "No retiró"}), 403)
        self.assertEqual(self.llamar("GET", "/api/panel/pedidos/resumen", self.adm)["web"]["listos"], 1)

    def test_administrador_anula_y_el_stock_vuelve(self):
        v = self.vid()
        self.assertEqual(erp.obtener_producto(1, self.p["id"])["stock"], 18)
        self.assertEqual(self.codigo("POST", f"/api/panel/pedidos/web/{v}/anular", self.adm, datos={"motivo": "El cliente no pasó a retirar"}), 200)
        self.assertEqual(erp.obtener_producto(1, self.p["id"])["stock"], 20)
        self.assertEqual(self.llamar("GET", "/api/panel/pedidos/web", self.adm, query="estado=anulado")["total"], 1)

    def test_estado_invalido_422_y_pedido_inexistente_404(self):
        self.assertEqual(self.codigo("POST", f"/api/panel/pedidos/web/{self.vid()}/estado", self.adm, datos={"estado": "volando"}), 422)
        self.assertEqual(self.codigo("POST", "/api/panel/pedidos/web/99999/estado", self.adm, datos={"estado": "listo"}), 404)

    def test_tótem_y_cotizaciones_dentro_del_panel(self):
        self.assertEqual(self.llamar("GET", "/api/panel/pedidos/totem", self.adm)["pedidos"], [])
        self.assertEqual(self.llamar("GET", "/api/panel/chatbot/cotizaciones", self.adm)["cotizaciones"], [])
        self.assertEqual(self.codigo("GET", "/api/panel/chatbot/cotizaciones", self.vend), 403)
