import unittest

from helpers import BaseTest  # noqa: F401

import auth
import base
import derivaciones
import empresas
import permisos
import plataforma
import usuarios_srv
from base import ErrorNegocio


class PlataformaBase(BaseTest):
    def setUp(self):
        super().setUp()
        self.admin = self.usuario("root", "admin")
        self.dueno = self.usuario("dueno", "cliente", 1)
        self.atiende = self.usuario("alicia", "atencion", 1)
        self.vende = self.usuario("vico", "vendedor", 1)


class TestPermisos(PlataformaBase):
    MODS_TODOS = ["erp", "chatbot", "flujo", "ventas"]

    def test_roles_base(self):
        e = permisos.efectivos(self.vende, ["erp"])
        self.assertIn("ventas.crear", e)
        self.assertNotIn("ventas.anular", e)
        self.assertNotIn("catalogo.editar", e)
        self.assertIn("derivaciones.gestionar", permisos.efectivos(self.atiende, ["erp"]))
        self.assertIn("usuarios.gestionar", permisos.efectivos(self.dueno, []))      # sin módulos igual administra su cuenta

    def test_modulos_limitan_lo_que_ve_la_empresa(self):
        solo_chatbot = permisos.efectivos(self.dueno, ["chatbot"])
        self.assertIn("chatbot.ver", solo_chatbot)
        self.assertNotIn("ventas.crear", solo_chatbot)
        self.assertNotIn("inventario.ver", solo_chatbot)
        sec = [s["id"] for s in permisos.secciones_visibles(solo_chatbot, ["chatbot"])]
        self.assertIn("chatbot", sec)
        self.assertIn("seguimiento", sec)
        self.assertNotIn("ventas", sec)
        self.assertNotIn("flujo", sec)                                               # 'flujo' solo con el módulo de flujo
        self.assertNotIn("clientes", sec)
        solo_ventas = permisos.efectivos(self.dueno, ["ventas"])
        self.assertTrue({"ventas.crear", "caja.operar", "inventario.ver"} <= solo_ventas)
        self.assertNotIn("inventario.mover", solo_ventas)                            # el módulo de ventas solo controla/consulta stock
        self.assertNotIn("chatbot.ver", solo_ventas)

    def test_flujo_y_combinaciones(self):
        e = permisos.efectivos(self.dueno, ["flujo"])
        self.assertTrue({"derivaciones.ver", "derivaciones.gestionar"} <= e)
        self.assertNotIn("catalogo.ver", e)
        combinado = permisos.efectivos(self.dueno, ["flujo", "ventas"])
        self.assertTrue({"derivaciones.ver", "ventas.crear"} <= combinado)

    def test_admin_general_y_plataforma(self):
        e = permisos.efectivos(self.admin, [])
        self.assertTrue({"clientes.gestionar", "plataforma.ver", "usuarios.gestionar"} <= e)
        self.assertNotIn("ventas.crear", e)                                          # la empresa elegida no tiene módulos
        for u in (self.dueno, self.vende, self.atiende):
            self.assertFalse({"clientes.gestionar", "plataforma.ver"} & permisos.efectivos(u, self.MODS_TODOS))

    def test_extras_y_quitados(self):
        u = {**self.vende, "permisos_extra": ["ventas.anular"], "permisos_quitar": ["ventas.crear"]}
        e = permisos.efectivos(u, ["erp"])
        self.assertIn("ventas.anular", e)
        self.assertNotIn("ventas.crear", e)
        # no se puede dar un permiso de plataforma ni inventado
        u2 = {**self.vende, "permisos_extra": ["clientes.gestionar", "inventado"]}
        self.assertNotIn("clientes.gestionar", permisos.efectivos(u2, self.MODS_TODOS))


class TestEmpresas(PlataformaBase):
    def test_migracion_dejo_empresa_1_con_todo(self):
        e = empresas.obtener(1)
        self.assertEqual((e["codigo"], e["activa"], sorted(e["modulos"])), ("pits", True, ["chatbot", "erp", "flujo", "ventas"]))

    def test_crear_empresa_con_administrador(self):
        r = empresas.crear(self.admin, {"codigo": "taller-sur", "nombre": "Taller Sur", "modulos": ["ventas", "chatbot"], "admin_usuario": "sur_admin", "contacto_correo": "a@b.cl"})
        self.assertEqual(sorted(r["empresa"]["modulos"]), ["chatbot", "ventas"])
        clave = r["admin"]["clave_temporal"]
        self.assertGreaterEqual(len(clave), 10)
        fila = auth._verificar("sur_admin", clave)
        self.assertIsNotNone(fila)
        self.assertEqual((fila["rol"], fila["empresa_id"], fila["debe_cambiar_clave"]), ("cliente", r["empresa"]["id"], 1))
        with base.lectura() as c:     # la clave nunca queda en texto plano
            self.assertNotIn(clave.encode(), bytes(c.execute("SELECT clave_hash FROM usuarios WHERE usuario='sur_admin'").fetchone()[0]))
        for malo in ({"codigo": "Taller Sur", "nombre": "x"}, {"codigo": "taller-sur", "nombre": "dup"}, {"codigo": "ok-1", "nombre": ""},
                     {"codigo": "ok-2", "nombre": "x", "modulos": ["inventado"]}, {"codigo": "ok-3", "nombre": "x", "contacto_correo": "malo"},
                     {"codigo": "ok-4", "nombre": "x", "admin_usuario": "root"}):
            with self.assertRaises(ErrorNegocio):
                empresas.crear(self.admin, malo)

    def test_desactivar_empresa_bloquea_login_y_chatbot(self):
        r = empresas.crear(self.admin, {"codigo": "emp-dos", "nombre": "Dos", "modulos": ["chatbot"], "admin_usuario": "dos_admin"})
        eid = r["empresa"]["id"]
        self.assertIsNotNone(auth._verificar("dos_admin", r["admin"]["clave_temporal"]))
        self.assertEqual(empresas.id_por_codigo("emp-dos"), eid)
        empresas.activar(self.admin, eid, False)
        self.assertIsNone(auth._verificar("dos_admin", r["admin"]["clave_temporal"]))
        self.assertIsNone(empresas.id_por_codigo("emp-dos"))
        with self.assertRaises(ErrorNegocio):
            derivaciones.crear(eid, "web", "s1", "otro")
        empresas.activar(self.admin, eid, True)
        self.assertIsNotNone(auth._verificar("dos_admin", r["admin"]["clave_temporal"]))

    def test_modulos_y_config(self):
        r = empresas.crear(self.admin, {"codigo": "emp-tres", "nombre": "Tres", "modulos": []})
        eid = r["empresa"]["id"]
        self.assertEqual(empresas.fijar_modulos(self.admin, eid, ["erp", "flujo"])["modulos"], ["erp", "flujo"])
        self.assertEqual(empresas.fijar_modulos(self.admin, eid, ["flujo"])["modulos"], ["flujo"])
        with self.assertRaises(ErrorNegocio):
            empresas.fijar_modulos(self.admin, eid, ["nada"])
        cfg = empresas.guardar_config(self.dueno, 1, {"descuento_max_pct": 15, "asistente_color": "#112233", "ventas_requieren_caja": False})
        self.assertEqual((cfg["descuento_max_pct"], cfg["ventas_requieren_caja"]), (15, False))
        for malo in ({"asistente_color": "rojo"}, {"descuento_max_pct": 101}, {"ventas_requieren_caja": "si"}, {}):
            with self.assertRaises(ErrorNegocio):
                empresas.guardar_config(self.dueno, 1, malo)

    def test_estadisticas_y_actividad(self):
        s = empresas.estadisticas_plataforma()
        self.assertEqual((s["empresas"]["total"], s["usuarios"]["total"]), (1, 2))      # solo cuentas de administración
        self.assertEqual(len(empresas.supervision()), 1)
        for clave in ("ventas", "productos", "conversaciones", "derivaciones"):        # la operación de las empresas no se expone
            self.assertNotIn(clave, s)
        for clave in ("ultima_venta", "caja_abierta", "derivaciones_pendientes", "ultimo_movimiento_stock"):
            self.assertNotIn(clave, empresas.supervision()[0])
        empresas.fijar_modulos(self.admin, 1, ["erp"])
        a = empresas.actividad({"accion": "empresa."})
        self.assertEqual(a["items"][0]["accion"], "empresa.modulos")
        self.assertEqual(empresas.actividad({}, empresa_id=999)["total"], 0)


class TestUsuarios(PlataformaBase):
    def test_empresa_solo_ve_y_administra_los_suyos(self):
        otra = empresas.crear(self.admin, {"codigo": "otra", "nombre": "Otra", "modulos": ["erp"], "admin_usuario": "otra_adm"})["empresa"]["id"]
        mios = [u["usuario"] for u in usuarios_srv.listar(self.dueno)]
        self.assertEqual(sorted(mios), ["alicia", "dueno", "vico"])               # no aparece root (admin) ni los de otra
        ajeno = auth._con().execute("SELECT id FROM usuarios WHERE usuario='otra_adm'").fetchone()["id"]
        for fn in (lambda: usuarios_srv.activar(self.dueno, ajeno, False), lambda: usuarios_srv.restablecer_clave(self.dueno, ajeno),
                   lambda: usuarios_srv.editar(self.dueno, ajeno, {"nombre": "x"}), lambda: usuarios_srv.fijar_permisos(self.dueno, ajeno, [], [])):
            with self.assertRaises(ErrorNegocio) as cm:
                fn()
            self.assertEqual(cm.exception.status, 404)
        self.assertEqual(sorted(u["usuario"] for u in usuarios_srv.listar(self.admin)), ["dueno", "otra_adm", "root"])     # solo admins y administradores de empresa
        self.assertEqual(len(usuarios_srv.listar(self.admin, otra)), 1)
        vico = auth._con().execute("SELECT id FROM usuarios WHERE usuario='vico'").fetchone()["id"]            # un trabajador: Lia no lo ve ni lo toca
        for fn in (lambda: usuarios_srv.editar(self.admin, vico, {"nombre": "x"}), lambda: usuarios_srv.restablecer_clave(self.admin, vico)):
            with self.assertRaises(ErrorNegocio) as cm:
                fn()
            self.assertEqual(cm.exception.status, 404)
        with self.assertRaises(ErrorNegocio) as cm:
            usuarios_srv.crear(self.admin, {"usuario": "nuevo", "rol": "vendedor", "empresa_id": 1})
        self.assertEqual(cm.exception.status, 403)

    def test_id_de_trabajador_no_choca_con_admin_de_lia(self):
        auth.crear_usuario("tomas", "ClaveSegura#123", rol="admin") if hasattr(auth, "crear_usuario") else None
        r = usuarios_srv.crear(self.dueno, {"usuario": "tomas", "rol": "vendedor", "nombre": "Tomás"})
        self.assertEqual(r["usuario"]["usuario"], "pits.tomas")
        with self.assertRaises(ErrorNegocio) as cm:                                 # repetido dentro de la misma empresa
            usuarios_srv.crear(self.dueno, {"usuario": "pits.tomas", "rol": "vendedor"})
        self.assertEqual(cm.exception.status, 409)

    def test_crear_usuario_con_clave_temporal(self):
        r = usuarios_srv.crear(self.dueno, {"usuario": "nuevo.vendedor", "rol": "vendedor", "nombre": "Nuevo", "empresa_id": 999})
        self.assertEqual((r["usuario"]["empresa_id"], r["usuario"]["debe_cambiar_clave"]), (1, True))   # ignora la empresa pedida: usa la suya
        self.assertEqual(r["usuario"]["usuario"], "pits.nuevo.vendedor")          # el acceso lleva el código de la empresa
        self.assertIsNotNone(auth._verificar("pits.nuevo.vendedor", r["clave_temporal"]))
        with self.assertRaises(ErrorNegocio) as cm:
            usuarios_srv.crear(self.dueno, {"usuario": "quiere.admin", "rol": "admin"})
        self.assertEqual(cm.exception.status, 403)
        for malo in ({"usuario": "ab", "rol": "vendedor"}, {"usuario": "nuevo.vendedor", "rol": "vendedor"}, {"usuario": "x y z", "rol": "vendedor"}, {"usuario": "okok", "rol": "jefe"}):
            with self.assertRaises(ErrorNegocio):
                usuarios_srv.crear(self.dueno, malo)
        n = usuarios_srv.crear(self.admin, {"usuario": "otro.admin", "rol": "admin"})
        self.assertIsNone(n["usuario"]["empresa_id"])

    def test_restablecer_clave_cierra_sesiones_y_obliga_a_cambiarla(self):
        uid = self.vende["id"]
        token = auth._abrir_sesion(uid)
        r = usuarios_srv.restablecer_clave(self.dueno, uid)
        self.assertIsNone(auth._verificar("vico", "clave-segura-123"))             # la anterior ya no sirve
        fila = auth._verificar("vico", r["clave_temporal"])
        self.assertEqual(fila["debe_cambiar_clave"], 1)
        with base.lectura() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM sesiones WHERE usuario_id=?", (uid,)).fetchone()[0], 0)
        auth.cambiar_clave_usuario("vico", "otra-clave-larga-9")
        self.assertEqual(auth._verificar("vico", "otra-clave-larga-9")["debe_cambiar_clave"], 0)
        self.assertTrue(token)

    def test_desactivar_y_protecciones(self):
        usuarios_srv.activar(self.dueno, self.vende["id"], False)
        self.assertIsNone(auth._verificar("vico", "clave-segura-123"))
        usuarios_srv.activar(self.dueno, self.vende["id"], True)
        self.assertIsNotNone(auth._verificar("vico", "clave-segura-123"))
        with self.assertRaises(ErrorNegocio):
            usuarios_srv.activar(self.dueno, self.dueno["id"], False)              # a sí mismo no
        with self.assertRaises(ErrorNegocio):
            usuarios_srv.activar(self.admin, self.admin["id"], False)
        # no se puede dejar la plataforma sin admin: el único otro admin no puede quedar solo desactivado por el mismo
        otro = usuarios_srv.crear(self.admin, {"usuario": "admin2", "rol": "admin"})["usuario"]["id"]
        usuarios_srv.activar(self.admin, otro, False)
        with self.assertRaises(ErrorNegocio):
            usuarios_srv.editar(self.admin, self.admin["id"], {"rol": "cliente", "empresa_id": 1})   # y a sí mismo no cambia su rol

    def test_permisos_individuales(self):
        u = usuarios_srv.fijar_permisos(self.dueno, self.vende["id"], ["ventas.anular"], ["caja.operar"])
        self.assertEqual((u["permisos_extra"], u["permisos_quitar"]), (["ventas.anular"], ["caja.operar"]))
        with self.assertRaises(ErrorNegocio):
            usuarios_srv.fijar_permisos(self.dueno, self.vende["id"], ["clientes.gestionar"], [])
        with self.assertRaises(ErrorNegocio):
            usuarios_srv.fijar_permisos(self.admin, self.admin["id"], [], [])
        # al guardar sus permisos se leen desde la base en la sesión
        with base.lectura() as c:
            f = c.execute("SELECT permisos_extra FROM usuarios WHERE id=?", (self.vende["id"],)).fetchone()
        self.assertIn("ventas.anular", f[0])

    def test_actividad_del_usuario(self):
        usuarios_srv.crear(self.dueno, {"usuario": "tercero", "rol": "atencion"})
        usuarios_srv.activar(self.dueno, self.vende["id"], False)
        acts = usuarios_srv.actividad_usuario(self.dueno, self.dueno["id"])
        self.assertEqual([a["accion"] for a in acts][:2], ["usuario.desactivar", "usuario.crear"])

    def test_usuarios_existentes_siguen_funcionando_por_cli(self):
        uid = auth.crear_usuario("cli.admin", "una-clave-larga-1", "admin")            # como crear_usuario.py
        self.assertIsInstance(uid, int)
        self.assertEqual(auth._verificar("cli.admin", "una-clave-larga-1")["rol"], "admin")


class TestDerivaciones(PlataformaBase):
    def test_crear_y_ver_historial(self):
        plataforma.registrar_intercambio("web", "w_abc", "busco cera", "No encontré productos")
        d = derivaciones.crear(1, "web", "w_abc", "producto_no_encontrado", "busco cera", {"nombre": "Pedro", "telefono": "+56 9 1234 5678", "correo": "p@x.cl"}, ["busco cera"])
        self.assertEqual((d["estado"], d["canal"], d["motivo"], d["contacto_nombre"]), ("pendiente", "web", "producto_no_encontrado", "Pedro"))
        det = derivaciones.detalle(1, d["id"])
        self.assertEqual([m["rol"] for m in det["historial_conversacion"]], ["cliente", "bot"])
        self.assertEqual(det["historial_estados"][0]["estado"], "pendiente")

    def test_no_duplica_solicitud_abierta_de_la_misma_sesion(self):
        a = derivaciones.crear(1, "web", "s1", "usuario_solicita_persona")
        b = derivaciones.crear(1, "web", "s1", "otro", contacto={"telefono": "987654321"})
        self.assertEqual(a["id"], b["id"])
        self.assertTrue(b["ya_existia"])
        self.assertEqual(b["contacto_telefono"], "987654321")
        derivaciones.cambiar_estado(1, self.atiende, a["id"], "cerrada")
        self.assertNotEqual(derivaciones.crear(1, "web", "s1", "otro")["id"], a["id"])       # cerrada: se puede crear otra

    def test_totem_deja_historial(self):
        d = derivaciones.crear(1, "totem", "t_1", "usuario_solicita_persona", "Necesito ayuda con mi pedido")
        det = derivaciones.detalle(1, d["id"])
        self.assertEqual(len(det["historial_conversacion"]), 2)
        self.assertEqual(det["canal"], "totem")

    def test_validaciones(self):
        for malo in (dict(canal="whatsapp", sesion="s", motivo="otro"), dict(canal="web", sesion="mala sesion!", motivo="otro"),
                     dict(canal="web", sesion="s", motivo="otro", contacto={"correo": "no-correo"}),
                     dict(canal="web", sesion="s", motivo="otro", contacto={"telefono": "abc"})):
            with self.assertRaises(ErrorNegocio):
                derivaciones.crear(1, **malo)
        self.assertEqual(derivaciones.crear(1, "web", "s9", "motivo-raro")["motivo"], "otro")

    def test_estados_asignacion_y_estadisticas(self):
        d = derivaciones.crear(1, "web", "s1", "usuario_solicita_persona")
        x = derivaciones.cambiar_estado(1, self.atiende, d["id"], "en_atencion", "La llamo")
        self.assertEqual((x["estado"], x["asignado_nombre"]), ("en_atencion", "alicia"))      # quien atiende queda como responsable
        with self.assertRaises(ErrorNegocio):
            derivaciones.cambiar_estado(1, self.atiende, d["id"], "en_atencion")
        with self.assertRaises(ErrorNegocio):
            derivaciones.cambiar_estado(1, self.atiende, d["id"], "inventado")
        derivaciones.cambiar_estado(1, self.atiende, d["id"], "contactada")
        x = derivaciones.cambiar_estado(1, self.atiende, d["id"], "cerrada", "Resuelto")
        self.assertIsNotNone(x["cerrada_en"])
        self.assertEqual([h["estado"] for h in x["historial_estados"] if not h["nota"].startswith("Correo")], ["pendiente", "en_atencion", "contactada", "cerrada"])
        d2 = derivaciones.crear(1, "totem", "t1", "producto_no_encontrado")
        self.assertEqual([t["usuario"] for t in derivaciones.asignables(1)], ["alicia", "dueno"])   # el vendedor no atiende solicitudes
        derivaciones.asignar(1, self.dueno, d2["id"], self.atiende["id"])
        self.assertEqual(derivaciones.detalle(1, d2["id"])["estado"], "en_atencion")
        with self.assertRaises(ErrorNegocio):
            derivaciones.asignar(1, self.dueno, d2["id"], self.vende["id"])
        st = derivaciones.estadisticas(1)
        self.assertEqual((st["total"], st["cerradas"], st["abiertas"], st["pendientes"]), (2, 1, 1, 0))
        self.assertIsNotNone(st["minutos_primera_atencion"])
        self.assertEqual(len(derivaciones.listar(1, {"estado": "abiertas"})["items"]), 1)
        self.assertEqual(derivaciones.listar(1, {"canal": "totem"})["total"], 1)
        self.assertEqual(derivaciones.listar(1, {"asignado_id": "ninguno"})["total"], 0)

    def test_aislamiento_entre_empresas(self):
        e2 = empresas.crear(self.admin, {"codigo": "emp-b", "nombre": "B", "modulos": ["flujo"]})["empresa"]["id"]
        d = derivaciones.crear(1, "web", "s1", "otro")
        derivaciones.crear(e2, "web", "s1", "otro")                        # misma sesión, otra empresa: es otra solicitud
        self.assertEqual(derivaciones.listar(e2, {})["total"], 1)
        with self.assertRaises(ErrorNegocio):
            derivaciones.detalle(e2, d["id"])
        with self.assertRaises(ErrorNegocio):
            derivaciones.cambiar_estado(e2, self.admin, d["id"], "cerrada")


class TestAislamientoPanelCliente(PlataformaBase):
    def test_conversaciones_de_cada_empresa_no_se_mezclan(self):
        e2 = empresas.crear(self.admin, {"codigo": "emp-c", "nombre": "C", "modulos": ["chatbot"]})["empresa"]["id"]
        plataforma.registrar_intercambio("web", "w_1", "hola", "hola!", 1)
        plataforma.registrar_intercambio("web", "w_1", "hola", "hola!", e2)    # misma sesión de navegador, otra empresa
        self.assertEqual(len(plataforma.listar_conversaciones(50, 1)), 1)
        self.assertEqual(len(plataforma.listar_conversaciones(50, e2)), 1)
        conv_e2 = plataforma.listar_conversaciones(50, e2)[0]["id"]
        with self.assertRaises(Exception):
            plataforma.detalle_conversacion(conv_e2, 1)
        self.assertEqual(plataforma.resumen(0, e2)["conversaciones"]["total"], 1)
        self.assertEqual(plataforma.resumen(0, 1)["conversaciones"]["total"], 1)


class TestFechasHistoricas(PlataformaBase):
    """Las consultas históricas no aceptan fechas futuras ni rangos al revés (también desde el servidor)."""

    def test_rango_valido_y_hoy_aceptado(self):
        hoy = base.hoy()
        self.assertEqual(base.rango_fechas(hoy, hoy), (hoy, hoy))
        self.assertEqual(base.rango_fechas("", None), (None, None))

    def test_futuro_y_orden_rechazados(self):
        from datetime import datetime, timedelta
        manana = (datetime.strptime(base.hoy(), "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        with self.assertRaises(ErrorNegocio) as c:
            base.rango_fechas("2020-01-01", manana)
        self.assertIn("futuras", str(c.exception))
        with self.assertRaises(ErrorNegocio):
            base.rango_fechas(manana, None)
        with self.assertRaises(ErrorNegocio) as c:
            base.rango_fechas("2024-05-10", "2024-05-01")
        self.assertIn("posterior", str(c.exception))

    def test_atencion_por_empresa_valida_y_devuelve_periodo(self):
        from datetime import datetime, timedelta
        manana = (datetime.strptime(base.hoy(), "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        with self.assertRaises(ErrorNegocio):
            empresas.atencion_por_empresa({"desde": "2024-01-01", "hasta": manana})
        with self.assertRaises(ErrorNegocio):
            empresas.atencion_por_empresa({"desde": "2024-02-01", "hasta": "2024-01-01"})
        r = empresas.atencion_por_empresa({})
        self.assertEqual(r["periodo"]["hasta"], base.hoy())
        self.assertIsInstance(r["empresas"], list)
        solo_hasta = empresas.atencion_por_empresa({"hasta": "2024-03-31"})      # solo «Hasta» en el pasado: no debe fallar
        self.assertEqual((solo_hasta["periodo"]["desde"], solo_hasta["periodo"]["hasta"]), ("2024-03-02", "2024-03-31"))

    def test_otros_listados_rechazan_fechas_futuras(self):
        import erp
        import reportes
        manana = "2999-01-01"
        with self.assertRaises(ErrorNegocio):
            reportes.generar([1], {"desde": "2024-01-01", "hasta": manana}, ("ventas",))
        with self.assertRaises(ErrorNegocio):
            erp.listar_movimientos(1, {"hasta": manana})
        with self.assertRaises(ErrorNegocio):
            derivaciones.listar(1, {"desde": manana})


if __name__ == "__main__":
    unittest.main()
