"""
API del panel de gestión (/api/panel/*) y rutas públicas de derivación (/api/derivaciones, /api/chat/config).

Cada ruta del panel pasa SIEMPRE por _contexto(), que:
  1. exige una sesión iniciada (401),
  2. en las operaciones que modifican datos, rechaza peticiones que vengan de otros sitios (protección CSRF),
  3. obliga a cambiar la contraseña temporal antes de seguir (403),
  4. determina la empresa del usuario (el administrador general puede elegir otra con ?empresa=N para dar soporte),
  5. calcula los permisos efectivos = rol + ajustes del usuario, limitados por los módulos que tiene la empresa,
  6. exige el permiso de la ruta (403).
El frontend también oculta lo que no corresponde, pero la verificación real ocurre aquí, en el servidor.
"""
import functools
import threading
import time
from types import SimpleNamespace

from fastapi import Body, HTTPException, Request
from fastapi.responses import JSONResponse, Response

import auth
import compras
import base
import cotizaciones
import db
import atencion
import derivaciones
import empresas
import erp
import errores
import faltantes
import interno
import notificaciones
import permisos
import plataforma
import privacidad
import reportes
import tienda
import usuarios_srv
from base import ErrorNegocio, transaccion as db_transaccion

_ENVIOS = {}                 # ip -> instantes de las últimas solicitudes públicas de derivación
_ENVIOS_LOCK = threading.Lock()
MAX_DERIVACIONES_IP = 10
MAX_PEDIDOS_IP = 5
_PEDIDOS_IP = {}              # ip -> instantes de los últimos pedidos de la tienda
VENTANA_SEG = 600


def api(func):
    """Convierte los errores de negocio en respuestas HTTP con un mensaje claro."""
    @functools.wraps(func)
    def envoltura(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except ErrorNegocio as e:
            raise HTTPException(status_code=e.status, detail=e.mensaje)
        except db.errores.Error as e:
            if any(m in str(e).lower() for m in ("locked", "busy", "could not connect", "too many connections", "deadlock")):
                raise HTTPException(status_code=503, detail="El sistema está ocupado. Inténtalo de nuevo en unos segundos.")
            raise
    return envoltura


def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _contexto(request: Request, permiso: str = None, mutar: bool = False, plataforma_global: bool = False) -> SimpleNamespace:
    u = auth.usuario_actual(request)
    if u is None:
        raise HTTPException(status_code=401, detail="Inicia sesión para continuar")
    if mutar:
        auth._mismo_origen(request)
    if u["debe_cambiar_clave"]:
        raise HTTPException(status_code=403, detail="Debes cambiar tu contraseña temporal antes de continuar.")
    if u["rol"] == "admin":
        # El administrador general no opera dentro de ninguna empresa: no hay empresa en su contexto, así que
        # cualquier ruta operativa (catálogo, ventas, caja...) le responde 403 aunque pase ?empresa=N.
        emp_id = 0
        emp = {"id": 0, "codigo": "", "nombre": "Plataforma Lia", "activa": True, "modulos": []}
    else:
        emp_id = u.get("empresa_id")
        if not emp_id:
            raise HTTPException(status_code=403, detail="Tu usuario no pertenece a ninguna empresa.")
        emp = empresas.obtener(emp_id)
        if emp is None:
            raise HTTPException(status_code=404, detail="Empresa no encontrada.")
    perms = permisos.efectivos(u, emp["modulos"])
    if permiso and permiso not in perms:
        raise HTTPException(status_code=403, detail="Tu usuario no tiene permiso para esta operación (o el módulo no está habilitado).")
    return SimpleNamespace(u=u, empresa=emp, emp=emp_id, modulos=emp["modulos"], perms=perms, ip=_ip(request))


def tiene_permiso(u: dict, permiso: str) -> bool:
    """¿Este usuario (ya autenticado) tiene el permiso en su empresa? El administrador general nunca opera dentro de una empresa."""
    if u.get("rol") == "admin" or u.get("debe_cambiar_clave") or not u.get("empresa_id"):
        return False
    emp = empresas.obtener(u["empresa_id"])
    return bool(emp) and permiso in permisos.efectivos(u, emp["modulos"])


def _q(request: Request) -> dict:
    return dict(request.query_params)


def _archivo(datos_nombre_mime) -> Response:
    datos, mime, nombre = datos_nombre_mime
    return Response(content=datos, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{nombre}"', "Cache-Control": "no-store"})


def _cuerpo(datos) -> dict:
    return datos if isinstance(datos, dict) else {}


def registrar(app):
    P = "/api/panel"

    # ================================================================ contexto
    @app.get(P + "/contexto")
    @api
    def contexto(request: Request):
        u = auth.usuario_actual(request)
        if u is None:
            raise HTTPException(status_code=401, detail="Inicia sesión para continuar")
        if u["debe_cambiar_clave"]:
            return {"usuario": {"usuario": u["usuario"], "rol": u["rol"]}, "debe_cambiar_clave": True, "secciones": [], "permisos": []}
        c = _contexto(request)
        r = {
            "usuario": {"id": u["id"], "usuario": u["usuario"], "nombre": u["nombre"], "rol": u["rol"], "rol_etiqueta": permisos.ROLES.get(u["rol"], u["rol"])},
            "debe_cambiar_clave": False,
            "empresa": {"id": c.emp, "codigo": c.empresa["codigo"], "nombre": c.empresa["nombre"], "activa": c.empresa["activa"]},
            "modulos": [{"id": m, "nombre": permisos.MODULOS[m]["nombre"]} for m in c.modulos],
            "permisos": sorted(c.perms),
            "secciones": permisos.secciones_visibles(c.perms, c.modulos),
        }
        return r

    # ================================================================ catálogo
    @app.get(P + "/catalogo")
    @api
    def catalogo_listar(request: Request):
        c = _contexto(request, "catalogo.ver")
        return erp.listar_productos(c.emp, _q(request))

    @app.get(P + "/catalogo/opciones")
    @api
    def catalogo_opciones(request: Request):
        c = _contexto(request, "catalogo.ver")
        return erp.opciones_filtros(c.emp)

    @app.get(P + "/catalogo/{pid}")
    @api
    def catalogo_ver(pid: int, request: Request):
        c = _contexto(request, "catalogo.ver")
        return erp.obtener_producto(c.emp, pid)

    @app.post(P + "/catalogo")
    @api
    def catalogo_crear(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "catalogo.editar", mutar=True)
        return erp.crear_producto(c.emp, c.u, _cuerpo(datos), c.ip)

    @app.put(P + "/catalogo/{pid}")
    @api
    def catalogo_editar(pid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "catalogo.editar", mutar=True)
        return erp.editar_producto(c.emp, c.u, pid, _cuerpo(datos), c.ip)

    @app.post(P + "/catalogo/{pid}/estado")
    @api
    def catalogo_estado(pid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "catalogo.editar", mutar=True)
        activo = _cuerpo(datos).get("activo")
        if not isinstance(activo, bool):
            raise HTTPException(status_code=422, detail="Indica si el producto queda activo o inactivo.")
        return erp.cambiar_estado_producto(c.emp, c.u, pid, activo, c.ip)

    # ================================================================ inventario
    @app.get(P + "/inventario/resumen")
    @api
    def inv_resumen(request: Request):
        c = _contexto(request, "inventario.ver")
        return erp.resumen_inventario(c.emp)

    @app.get(P + "/inventario/alertas")
    @api
    def inv_alertas(request: Request):
        c = _contexto(request, "inventario.ver")
        return erp.alertas_stock(c.emp)

    @app.get(P + "/inventario/productos")
    @api
    def inv_productos(request: Request):
        c = _contexto(request, "inventario.ver")
        return erp.listar_productos(c.emp, _q(request))

    @app.get(P + "/inventario/movimientos")
    @api
    def inv_movimientos(request: Request):
        c = _contexto(request, "inventario.ver")
        return erp.listar_movimientos(c.emp, _q(request))

    @app.get(P + "/inventario/exportar")
    @api
    def inv_exportar(request: Request):
        c = _contexto(request, "inventario.exportar")
        return _archivo(reportes.exportar_tabla("inventario", "Inventario", erp.filas_inventario(c.emp), _q(request).get("formato", "xlsx"),
                                                f"{c.empresa['nombre']} · Generado el {base.ahora().strftime('%d/%m/%Y %H:%M')} (hora de Chile)"))

    @app.post(P + "/inventario/{pid}/entrada")
    @api
    def inv_entrada(pid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "inventario.mover", mutar=True)
        d = _cuerpo(datos)
        return erp.registrar_entrada(c.emp, c.u, pid, d.get("cantidad"), d.get("motivo", ""), c.ip)

    @app.post(P + "/inventario/{pid}/salida")
    @api
    def inv_salida(pid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "inventario.mover", mutar=True)
        d = _cuerpo(datos)
        return erp.registrar_salida(c.emp, c.u, pid, d.get("cantidad"), d.get("motivo", ""), c.ip)

    @app.post(P + "/inventario/{pid}/ajuste")
    @api
    def inv_ajuste(pid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "inventario.ajustar", mutar=True)
        d = _cuerpo(datos)
        return erp.ajustar_stock(c.emp, c.u, pid, d.get("stock"), d.get("motivo", ""), c.ip)

    @app.post(P + "/inventario/{pid}/minimo")
    @api
    def inv_minimo(pid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "inventario.ajustar", mutar=True)
        return erp.definir_stock_minimo(c.emp, c.u, pid, _cuerpo(datos).get("minimo"), c.ip)

    # ================================================================ ventas
    @app.get(P + "/ventas/buscar")
    @api
    def ventas_buscar(request: Request):
        c = _contexto(request, "ventas.crear")
        return {"items": erp.buscar_para_venta(c.emp, _q(request).get("q", ""))}

    @app.get(P + "/ventas")
    @api
    def ventas_listar(request: Request):
        c = _contexto(request, "ventas.ver")
        return erp.listar_ventas(c.emp, _q(request))

    @app.get(P + "/ventas/{vid}")
    @api
    def ventas_ver(vid: int, request: Request):
        c = _contexto(request, "ventas.ver")
        return erp.detalle_venta(c.emp, vid)

    @app.post(P + "/ventas")
    @api
    def ventas_crear(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "ventas.crear", mutar=True)
        return erp.crear_venta(c.emp, c.u, _cuerpo(datos), c.perms, c.ip)

    @app.post(P + "/ventas/{vid}/anular")
    @api
    def ventas_anular(vid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "ventas.anular", mutar=True)
        return erp.anular_venta(c.emp, c.u, vid, _cuerpo(datos).get("motivo", ""), c.ip)

    # ================================================================ pedidos (tienda en línea y tótem) y cotizaciones
    @app.get(P + "/pedidos/resumen")
    @api
    def pedidos_resumen(request: Request):
        c = _contexto(request, "pedidos.ver")
        web = tienda.resumen_pedidos(c.emp)
        totem = [p for p in plataforma.listar_pedidos_activos(200, c.emp) if p["estado"] == 0]
        return {"web": web, "totem_nuevos": len(totem), "pendientes": web["por_preparar"] + len(totem)}

    @app.get(P + "/pedidos/web")
    @api
    def pedidos_web_listar(request: Request):
        c = _contexto(request, "pedidos.ver")
        return tienda.listar_pedidos(c.emp, _q(request))

    @app.post(P + "/pedidos/web/{vid}/estado")
    @api
    def pedidos_web_estado(vid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "pedidos.gestionar", mutar=True)
        return tienda.cambiar_estado(c.emp, c.u, vid, str(_cuerpo(datos).get("estado") or ""), c.ip)

    @app.post(P + "/pedidos/web/{vid}/anular")
    @api
    def pedidos_web_anular(vid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "ventas.anular", mutar=True)
        return tienda.anular_pedido(c.emp, c.u, vid, _cuerpo(datos).get("motivo", ""), c.ip)

    # avisos al cliente de la tienda web (correo con QR, aviso de listo y recordatorio)
    @app.get(P + "/pedidos/avisos")
    @api
    def pedidos_avisos(request: Request):
        c = _contexto(request, "pedidos.ver")
        return notificaciones.resumen_panel(c.emp)

    @app.put(P + "/pedidos/avisos")
    @api
    def pedidos_avisos_guardar(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "pedidos.gestionar", mutar=True)
        claves = {"activo": "tienda_avisos_activo", "dias": "tienda_recordatorio_dias", "retiro": "tienda_retiro_info"}
        d = {destino: _cuerpo(datos)[k] for k, destino in claves.items() if k in _cuerpo(datos)}
        empresas.guardar_config(c.u, c.emp, d, c.ip)
        return notificaciones.resumen_panel(c.emp)

    @app.post(P + "/pedidos/avisos/probar")
    @api
    def pedidos_avisos_probar(request: Request):
        c = _contexto(request, "pedidos.gestionar", mutar=True)
        with base.lectura() as cx:
            f = cx.execute("SELECT correo FROM usuarios WHERE id = ?", (c.u["id"],)).fetchone()
        return notificaciones.probar_correo(c.emp, f["correo"] if f else "")

    @app.get(P + "/pedidos/totem")
    @api
    def pedidos_totem_listar(request: Request):
        c = _contexto(request, "pedidos.ver")
        return {"pedidos": plataforma.listar_pedidos_todos(100, c.emp)}

    @app.post(P + "/pedidos/totem/{numero}/estado")
    @api
    def pedidos_totem_estado(numero: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "pedidos.gestionar", mutar=True)
        estado = base.entero(_cuerpo(datos).get("estado"), "Estado", 0, 3)
        return plataforma.cambiar_estado_pedido(numero, estado, c.emp)

    @app.get(P + "/chatbot/cotizaciones")
    @api
    def chatbot_cotizaciones(request: Request):
        c = _contexto(request, "chatbot.ver")
        return {"cotizaciones": plataforma.listar_cotizaciones(50, c.emp)}

    @app.get(P + "/chatbot/cotizaciones/seguimiento")
    @api
    def chatbot_cotizaciones_seguimiento(request: Request):
        """Cotizaciones sin cerrar con más de N días (por defecto 2): las que conviene contactar."""
        c = _contexto(request, "chatbot.ver")
        dias = base.entero(_q(request).get("dias") or cotizaciones.DIAS_POR_DEFECTO, "Días", 0, 365)
        return cotizaciones.por_seguir(c.emp, dias)

    @app.post(P + "/chatbot/cotizaciones/{cot_id}/seguimiento")
    @api
    def chatbot_cotizacion_marcar(cot_id: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "cotizaciones.gestionar", mutar=True)
        d = _cuerpo(datos)
        return cotizaciones.marcar(c.emp, c.u, cot_id, str(d.get("estado") or ""), d.get("nota") or "", c.ip)

    @app.post(P + "/chatbot/cotizaciones/{cot_id}/recordatorio")
    @api
    def chatbot_cotizacion_recordatorio(cot_id: int, request: Request):
        c = _contexto(request, "cotizaciones.gestionar", mutar=True)
        return cotizaciones.enviar_recordatorio(c.emp, c.u, cot_id, c.empresa["nombre"], c.ip)

    # ================================================================ proveedores y compras
    @app.get(P + "/proveedores")
    @api
    def proveedores_listar(request: Request):
        c = _contexto(request, "compras.ver")
        return {"items": compras.listar_proveedores(c.emp, _q(request))}

    @app.post(P + "/proveedores")
    @api
    def proveedores_crear(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "compras.gestionar", mutar=True)
        return compras.crear_proveedor(c.emp, c.u, _cuerpo(datos), c.ip)

    @app.put(P + "/proveedores/{pid}")
    @api
    def proveedores_editar(pid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "compras.gestionar", mutar=True)
        return compras.editar_proveedor(c.emp, c.u, pid, _cuerpo(datos), c.ip)

    @app.post(P + "/proveedores/{pid}/estado")
    @api
    def proveedores_estado(pid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "compras.gestionar", mutar=True)
        return compras.cambiar_estado_proveedor(c.emp, c.u, pid, bool(_cuerpo(datos).get("activo")), c.ip)

    @app.get(P + "/compras")
    @api
    def compras_listar(request: Request):
        c = _contexto(request, "compras.ver")
        return compras.listar_compras(c.emp, _q(request))

    @app.get(P + "/compras/{cid}")
    @api
    def compras_ver(cid: int, request: Request):
        c = _contexto(request, "compras.ver")
        return compras.detalle_compra(c.emp, cid)

    @app.post(P + "/compras")
    @api
    def compras_crear(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "compras.gestionar", mutar=True)
        return compras.crear_compra(c.emp, c.u, _cuerpo(datos), c.ip)

    @app.post(P + "/compras/{cid}/anular")
    @api
    def compras_anular(cid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "compras.gestionar", mutar=True)
        return compras.anular_compra(c.emp, c.u, cid, _cuerpo(datos).get("motivo", ""), c.ip)

    # ================================================================ caja
    @app.get(P + "/caja/actual")
    @api
    def caja_actual(request: Request):
        c = _contexto(request, "caja.ver")
        return erp.caja_actual(c.emp)

    @app.get(P + "/caja/historial")
    @api
    def caja_historial(request: Request):
        c = _contexto(request, "caja.ver")
        return {"cierres": erp.historial_cierres(c.emp, _q(request))}

    @app.post(P + "/caja/abrir")
    @api
    def caja_abrir(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "caja.operar", mutar=True)
        d = _cuerpo(datos)
        return erp.abrir_caja(c.emp, c.u, d.get("monto_inicial"), d.get("observacion", ""), c.ip)

    @app.post(P + "/caja/movimiento")
    @api
    def caja_movimiento(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "caja.operar", mutar=True)
        d = _cuerpo(datos)
        return erp.movimiento_caja(c.emp, c.u, d.get("tipo"), d.get("monto"), d.get("descripcion", ""), c.ip)

    @app.post(P + "/caja/cerrar")
    @api
    def caja_cerrar(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "caja.operar", mutar=True)
        d = _cuerpo(datos)
        return erp.cerrar_caja(c.emp, c.u, d.get("saldo_real"), d.get("observacion", ""), c.ip)

    @app.get(P + "/caja/{cid}/reporte")
    @api
    def caja_reporte(cid: int, request: Request):
        c = _contexto(request, "caja.ver")
        return erp.reporte_caja(c.emp, cid)

    @app.get(P + "/caja/{cid}/exportar")
    @api
    def caja_exportar(cid: int, request: Request):
        c = _contexto(request, "caja.ver")
        return _archivo(reportes.exportar_caja(erp.reporte_caja(c.emp, cid), _q(request).get("formato", "pdf"), c.empresa["nombre"]))

    # ================================================================ chatbot
    @app.get(P + "/chatbot/conversaciones")
    @api
    def chatbot_conversaciones(request: Request):
        c = _contexto(request, "chatbot.ver")
        try:
            limite = int(_q(request).get("limite", 100))
        except ValueError:
            limite = 100
        return {"conversaciones": plataforma.listar_conversaciones(limite, c.emp)}

    @app.get(P + "/chatbot/conversaciones/{conv_id}")
    @api
    def chatbot_conversacion(conv_id: int, request: Request):
        c = _contexto(request, "chatbot.ver")
        return plataforma.detalle_conversacion(conv_id, c.emp)

    @app.get(P + "/chatbot/estadisticas")
    @api
    def chatbot_estadisticas(request: Request):
        c = _contexto(request, "chatbot.ver")
        secciones = {"chatbot"} | ({"derivaciones"} if "derivaciones.ver" in c.perms else set())
        return reportes.generar([c.emp], _q(request), secciones, detallado="plataforma.ver" in c.perms)

    @app.get(P + "/chatbot/sin-respuesta")
    @api
    def chatbot_sin_respuesta(request: Request):
        c = _contexto(request, "chatbot.ver")
        q = _q(request)
        return plataforma.preguntas_sin_respuesta(c.emp, q.get("desde"), q.get("hasta"))

    @app.get(P + "/chatbot/busquedas-sin-resultado")
    @api
    def chatbot_busquedas_sin_resultado(request: Request):
        c = _contexto(request, "chatbot.ver")
        return faltantes.ranking(c.emp)

    @app.post(P + "/chatbot/busquedas-sin-resultado/descartar")
    @api
    def chatbot_busqueda_descartar(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "chatbot.configurar", mutar=True)
        return {"quitadas": faltantes.descartar(c.emp, _cuerpo(datos).get("frase", ""))}

    @app.get(P + "/chatbot/config")
    @api
    def chatbot_config(request: Request):
        c = _contexto(request, "chatbot.ver")
        cfg = empresas.obtener_config(c.emp)
        return ({k: cfg.get(k, "") for k in ("asistente_nombre", "asistente_bienvenida", "asistente_color")}
                | {k: cfg.get(k) for k in ("horario_activo", "horario_dias", "horario_desde", "horario_hasta", "copia_cierre")}
                | {"codigo_empresa": c.empresa["codigo"]})

    @app.put(P + "/chatbot/config")
    @api
    def chatbot_config_guardar(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "chatbot.configurar", mutar=True)
        claves = ("asistente_nombre", "asistente_bienvenida", "asistente_color", "horario_activo", "horario_dias", "horario_desde", "horario_hasta", "copia_cierre")
        d = {k: v for k, v in _cuerpo(datos).items() if k in claves}
        cfg = empresas.guardar_config(c.u, c.emp, d, c.ip)
        return {k: cfg.get(k, "") for k in claves}

    # ================================================================ privacidad de datos personales (Ley 21.719)
    @app.get(P + "/privacidad")
    @api
    def privacidad_resumen(request: Request):
        c = _contexto(request, "privacidad.gestionar")
        return privacidad.resumen_panel(c.emp)

    @app.put(P + "/privacidad")
    @api
    def privacidad_guardar(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "privacidad.gestionar", mutar=True)
        d = {k: v for k, v in _cuerpo(datos).items() if k in ("privacidad_responsable", "privacidad_correo")}
        empresas.guardar_config(c.u, c.emp, d, c.ip)
        return privacidad.resumen_panel(c.emp)

    @app.post(P + "/privacidad/exportar")
    @api
    def privacidad_exportar(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "privacidad.gestionar", mutar=True)
        return privacidad.exportar(c.emp, _cuerpo(datos).get("contacto"), c.u, c.ip)

    @app.post(P + "/privacidad/borrar")
    @api
    def privacidad_borrar(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "privacidad.gestionar", mutar=True)
        d = _cuerpo(datos)
        if d.get("confirmar") is not True:
            raise ErrorNegocio("Confirma que entiendes que el borrado no se puede deshacer.")
        return privacidad.borrar(c.emp, d.get("contacto"), c.u, c.ip)

    @app.post(P + "/privacidad/limpiar")
    @api
    def privacidad_limpiar(request: Request):
        c = _contexto(request, "privacidad.gestionar", mutar=True)
        res = privacidad.purgar()
        with db_transaccion() as cur:
            base.auditar(cur, c.emp, c.u, "privacidad.limpiar", "plazos", "", res, c.ip)
        return {"limpieza": res, **privacidad.resumen_panel(c.emp)}

    # ================================================================ pedidos del tótem para la bodega (con sesión y permiso)
    # Antes eran públicas: cualquiera podía verlos, cambiarlos o borrarlos. Ahora cada empresa ve y gestiona solo los suyos.
    @app.get("/api/pedidos")
    @api
    def bodega_listar(request: Request):
        c = _contexto(request, "pedidos.ver")
        return {"pedidos": plataforma.listar_pedidos_activos(50, c.emp)}

    @app.post("/api/pedidos/reiniciar")
    @api
    def bodega_reiniciar(request: Request):
        c = _contexto(request, "pedidos.gestionar", mutar=True)
        return {"archivados": plataforma.archivar_pedidos(c.emp)}

    @app.post("/api/pedidos/{numero}/estado")
    @api
    def bodega_estado(numero: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "pedidos.gestionar", mutar=True)
        e = _cuerpo(datos).get("estado")
        if not isinstance(e, int) or isinstance(e, bool) or not 0 <= e <= 3:
            raise ErrorNegocio("Estado no válido.")
        return plataforma.cambiar_estado_pedido(numero, e, c.emp)

    # ================================================================ derivaciones (solicitudes a personal)
    @app.get(P + "/derivaciones")
    @api
    def deriv_listar(request: Request):
        c = _contexto(request, "derivaciones.ver")
        return derivaciones.listar(c.emp, _q(request))

    @app.get(P + "/derivaciones/estadisticas")
    @api
    def deriv_estadisticas(request: Request):
        c = _contexto(request, "derivaciones.ver")
        q = _q(request)
        return derivaciones.estadisticas(c.emp, q.get("desde"), q.get("hasta"), detallado="plataforma.ver" in c.perms)

    @app.get(P + "/derivaciones/asignables")
    @api
    def deriv_asignables(request: Request):
        c = _contexto(request, "derivaciones.ver")
        return {"trabajadores": derivaciones.asignables(c.emp)}

    @app.get(P + "/derivaciones/avisos")
    @api
    def deriv_avisos(request: Request):
        c = _contexto(request, "derivaciones.ver")
        return JSONResponse(atencion.avisos(c.emp, c.u.get("id")), headers={"Cache-Control": "no-store"})

    @app.get(P + "/derivaciones/respuestas-rapidas")
    @api
    def deriv_respuestas_rapidas(request: Request):
        c = _contexto(request, "derivaciones.ver")
        return {"respuestas": atencion.respuestas_rapidas(c.emp)}

    @app.put(P + "/derivaciones/respuestas-rapidas")
    @api
    def deriv_respuestas_rapidas_guardar(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "chatbot.configurar", mutar=True)
        empresas.guardar_config(c.u, c.emp, {"respuestas_rapidas": _cuerpo(datos).get("respuestas", [])}, c.ip)
        return {"respuestas": atencion.respuestas_rapidas(c.emp)}

    @app.get(P + "/derivaciones/{did}")
    @api
    def deriv_ver(did: int, request: Request):
        c = _contexto(request, "derivaciones.ver")
        return derivaciones.detalle(c.emp, did)

    @app.post(P + "/derivaciones/{did}/estado")
    @api
    def deriv_estado(did: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "derivaciones.gestionar", mutar=True)
        d = _cuerpo(datos)
        return derivaciones.cambiar_estado(c.emp, c.u, did, d.get("estado"), d.get("nota", ""), c.ip)

    @app.post(P + "/derivaciones/{did}/tomar")
    @api
    def deriv_tomar(did: int, request: Request):
        c = _contexto(request, "derivaciones.gestionar", mutar=True)
        return atencion.tomar(c.emp, c.u, did, c.ip)

    @app.get(P + "/derivaciones/{did}/chat")
    @api
    def deriv_chat(did: int, request: Request):
        c = _contexto(request, "derivaciones.ver")
        return atencion.hilo(c.emp, did, request.query_params.get("desde"))

    @app.get(P + "/derivaciones/{did}/contexto")
    @api
    def deriv_contexto(did: int, request: Request):
        c = _contexto(request, "derivaciones.ver")
        return atencion.contexto_cliente(c.emp, did)

    @app.post(P + "/derivaciones/{did}/contacto")
    @api
    def deriv_corregir_nombre(did: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "derivaciones.gestionar", mutar=True)
        return atencion.corregir_nombre(c.emp, c.u, did, _cuerpo(datos).get("nombre", ""), c.ip)

    @app.post(P + "/derivaciones/{did}/mensaje")
    @api
    def deriv_mensaje(did: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "derivaciones.gestionar", mutar=True)
        return atencion.responder(c.emp, c.u, did, _cuerpo(datos).get("texto", ""), c.ip)

    @app.post(P + "/derivaciones/{did}/escribiendo")
    @api
    def deriv_escribiendo(did: int, request: Request):
        c = _contexto(request, "derivaciones.gestionar", mutar=True)
        return atencion.trabajador_escribe(c.emp, c.u, did)

    @app.post(P + "/derivaciones/{did}/cerrar")
    @api
    def deriv_cerrar(did: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "derivaciones.gestionar", mutar=True)
        return atencion.cerrar(c.emp, c.u, did, _cuerpo(datos).get("solucion", ""), c.ip)

    @app.post(P + "/derivaciones/{did}/asignar")
    @api
    def deriv_asignar(did: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "derivaciones.gestionar", mutar=True)
        d = _cuerpo(datos)
        return derivaciones.asignar(c.emp, c.u, did, d.get("trabajador_id"), d.get("nota", ""), c.ip)

    # ================================================================ reportes
    def _empresas_reporte(c, request):
        """Administrador general: puede pedir ?empresa=todas para ver todos sus clientes juntos."""
        if c.u["rol"] == "admin" and request.query_params.get("empresa") == "todas":
            return [e["id"] for e in empresas.listar()], set(permisos.ROL_PERMISOS["admin"])
        return [c.emp], c.perms

    @app.get(P + "/reportes/opciones")
    @api
    def reportes_opciones(request: Request):
        c = _contexto(request, "reportes.ver")
        ids, _ = _empresas_reporte(c, request)
        return reportes.opciones(ids)

    # ================================================================ tienda en línea (pública, sin sesión)
    def _empresa_tienda(codigo) -> int:
        eid = empresas.id_por_codigo(codigo or "pits")
        emp = empresas.obtener(eid) if eid else None
        if emp is None or not ({"erp", "ventas"} & set(emp["modulos"])):
            raise HTTPException(status_code=404, detail="La tienda no está disponible.")
        return eid

    @app.get("/api/tienda/filtros")
    @api
    def tienda_filtros(request: Request):
        return tienda.filtros(_empresa_tienda(_q(request).get("empresa")))

    @app.get("/api/tienda/productos")
    @api
    def tienda_productos(request: Request):
        q = _q(request)
        return tienda.productos(_empresa_tienda(q.get("empresa")), q)

    @app.post("/api/tienda/pedido")
    @api
    def tienda_pedido(request: Request, datos: dict = Body(...)):
        """Lanza el pedido del carrito: lo registra como venta de la Tienda web y descuenta el stock. Limita los pedidos por IP."""
        auth._mismo_origen(request)
        ip = _ip(request)
        ahora = time.time()
        with _ENVIOS_LOCK:
            recientes = [t for t in _PEDIDOS_IP.get(ip, []) if ahora - t < VENTANA_SEG]
            if len(recientes) >= MAX_PEDIDOS_IP:
                _PEDIDOS_IP[ip] = recientes
                raise HTTPException(status_code=429, detail="Hiciste varios pedidos seguidos. Espera unos minutos o habla con el equipo.")
            recientes.append(ahora)
            _PEDIDOS_IP[ip] = recientes
            if len(_PEDIDOS_IP) > 5000:
                _PEDIDOS_IP.clear()
        d = _cuerpo(datos)
        if d.get("acepta_privacidad") is not True:
            raise HTTPException(status_code=422, detail="Para lanzar el pedido debes aceptar el aviso de privacidad.")
        try:
            return tienda.crear_pedido(_empresa_tienda(d.get("empresa")), d, ip)
        except ErrorNegocio:
            with _ENVIOS_LOCK:                       # un pedido rechazado (sin stock, datos incompletos) no cuenta para el límite
                lista = _PEDIDOS_IP.get(ip, [])
                if lista:
                    lista.pop()
            raise

    # ================================================================ asistente interno (chat solo para trabajadores)
    @app.post(P + "/asistente")
    @api
    def asistente(request: Request, datos: dict = Body(...)):
        """Chat interno: consultas, ayuda y acciones con confirmación. Cada respuesta respeta los permisos del trabajador."""
        c = _contexto(request, mutar=True)
        if not c.emp:
            raise HTTPException(status_code=403, detail="El asistente interno es para el personal de una empresa.")
        return interno.responder(c, _cuerpo(datos).get("mensaje", ""))

    @app.get(P + "/asistente/no-entendidos")
    @api
    def asistente_no_entendidos(request: Request):
        """Frases que el asistente interno no entendió: sirven para saber qué enseñarle."""
        c = _contexto(request, "chatbot.configurar")
        return {"items": interno.no_entendidos(c.emp)}

    @app.post(P + "/asistente/confirmar")
    @api
    def asistente_confirmar(request: Request, datos: dict = Body(...)):
        c = _contexto(request, mutar=True)
        if not c.emp:
            raise HTTPException(status_code=403, detail="El asistente interno es para el personal de una empresa.")
        d = _cuerpo(datos)
        return interno.confirmar(c, d.get("token", ""), bool(d.get("aceptar")))

    @app.get(P + "/inicio/semana")
    @api
    def inicio_semana(request: Request):
        """Resumen de los últimos 7 días para el inicio del panel: ventas por día, más vendidos y comparación con la semana anterior."""
        c = _contexto(request, "ventas.ver")
        from datetime import timedelta
        hoy = base.hoy()
        desde = (base.ahora().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=6)).strftime("%Y-%m-%d")
        return reportes.generar([c.emp], {"desde": desde, "hasta": hoy, "granularidad": "dia"}, {"ventas"})

    @app.get(P + "/reportes")
    @api
    def reportes_ver(request: Request):
        c = _contexto(request, "reportes.ver")
        ids, perms = _empresas_reporte(c, request)
        return reportes.generar(ids, _q(request), _secciones_reporte(perms), detallado="plataforma.ver" in perms)

    @app.get(P + "/reportes/exportar")
    @api
    def reportes_exportar(request: Request):
        c = _contexto(request, "reportes.exportar")
        ids, perms = _empresas_reporte(c, request)
        q = _q(request)
        tabla, formato = q.get("tabla", ""), q.get("formato", "xlsx")
        sub = f"{c.empresa['nombre'] if len(ids) == 1 else 'Todas las empresas'} · Generado el {base.ahora().strftime('%d/%m/%Y %H:%M')} (hora de Chile) · Montos en CLP"
        if tabla == "ventas_listado":
            if "ventas.ver" not in perms:
                raise HTTPException(status_code=403, detail="Tu usuario no tiene permiso para exportar ventas.")
            filas = [{"N°": v["numero"], "Fecha": v["creada"].replace("T", " "), "Vendedor": v["vendedor"], "Cliente": v["cliente"], "Método de pago": v["metodo_pago"],
                      "Subtotal (CLP)": v["subtotal"], "Descuento (CLP)": v["descuento"], "Total (CLP)": v["total"], "Estado": v["estado"]}
                     for v in erp.listar_ventas(c.emp, {**q, "por_pagina": 200, "pagina": 1})["items"]]
            return _archivo(reportes.exportar_tabla("ventas", "Ventas", filas, formato, sub))
        if tabla == "movimientos_inventario":
            if "inventario.ver" not in perms:
                raise HTTPException(status_code=403, detail="Tu usuario no tiene permiso para exportar movimientos de inventario.")
            filas = [{"Fecha": m["creado"].replace("T", " "), "Código": m["codigo"], "Producto": m["nombre"], "Tipo": m["tipo"], "Cantidad": m["cantidad"],
                      "Stock antes": m["stock_antes"], "Stock después": m["stock_despues"], "Motivo": m["motivo"], "Responsable": m["usuario"]}
                     for m in erp.listar_movimientos(c.emp, {**q, "por_pagina": 500, "pagina": 1})["items"]]
            return _archivo(reportes.exportar_tabla("movimientos_inventario", "Movimientos de inventario", filas, formato, sub))
        if tabla == "solicitudes_derivadas":
            if "derivaciones.ver" not in perms:
                raise HTTPException(status_code=403, detail="Tu usuario no tiene permiso para exportar solicitudes.")
            filas = [{"N°": d["id"], "Fecha": d["creada"].replace("T", " "), "Canal": d["canal"], "Motivo": d["motivo_etiqueta"], "Estado": d["estado_etiqueta"],
                      "Asignado a": d["asignado_nombre"], "Contacto": d["contacto_nombre"], "Teléfono": d["contacto_telefono"], "Correo": d["contacto_correo"]}
                     for d in derivaciones.listar(c.emp, {**q, "por_pagina": 200, "pagina": 1})["items"]]
            return _archivo(reportes.exportar_tabla("solicitudes", "Solicitudes derivadas a personal", filas, formato, sub))
        todas = reportes.tablas(reportes.generar(ids, q, _secciones_reporte(perms), detallado="plataforma.ver" in perms))
        if tabla not in todas:
            raise HTTPException(status_code=404, detail="Esa tabla no existe o no tienes permiso para verla.")
        titulo, filas = todas[tabla]
        return _archivo(reportes.exportar_tabla(tabla, titulo, filas, formato, sub))

    def _secciones_reporte(perms) -> set:
        mapa = {"ventas": "ventas.ver", "caja": "caja.ver", "inventario": "inventario.ver", "chatbot": "chatbot.ver", "derivaciones": "derivaciones.ver"}
        return {s for s, p in mapa.items() if p in perms}

    # ================================================================ clientes empresariales (solo administrador general)
    @app.get(P + "/clientes")
    @api
    def clientes_listar(request: Request):
        _contexto(request, "clientes.gestionar")
        return {"clientes": empresas.listar(),
                "modulos": [{"id": k, "nombre": v["nombre"], "descripcion": v["descripcion"]} for k, v in permisos.MODULOS.items()]}

    @app.post(P + "/clientes")
    @api
    def clientes_crear(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "clientes.gestionar", mutar=True)
        return empresas.crear(c.u, _cuerpo(datos), c.ip)

    @app.put(P + "/clientes/{eid}")
    @api
    def clientes_editar(eid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "clientes.gestionar", mutar=True)
        return empresas.editar(c.u, eid, _cuerpo(datos), c.ip)

    @app.post(P + "/clientes/{eid}/activo")
    @api
    def clientes_activar(eid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "clientes.gestionar", mutar=True)
        activa = _cuerpo(datos).get("activa")
        if not isinstance(activa, bool):
            raise HTTPException(status_code=422, detail="Indica si la cuenta queda activa o desactivada.")
        return empresas.activar(c.u, eid, activa, c.ip)

    @app.put(P + "/clientes/{eid}/modulos")
    @api
    def clientes_modulos(eid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "clientes.gestionar", mutar=True)
        return empresas.fijar_modulos(c.u, eid, _cuerpo(datos).get("modulos"), c.ip)

    @app.get(P + "/plataforma/estadisticas")
    @api
    def plataforma_estadisticas(request: Request):
        _contexto(request, "plataforma.ver")
        return empresas.estadisticas_plataforma()

    @app.get(P + "/plataforma/supervision")
    @api
    def plataforma_supervision(request: Request):
        _contexto(request, "plataforma.ver")
        return {"empresas": empresas.supervision()}

    @app.get(P + "/plataforma/errores")
    @api
    def plataforma_errores(request: Request):
        """Errores inesperados del sistema (sin datos personales). Solo el administrador general."""
        _contexto(request, "plataforma.ver")
        return errores.resumen(base.entero(_q(request).get("dias") or 7, "Días", 1, 30))

    @app.get(P + "/plataforma/atencion")
    @api
    def plataforma_atencion(request: Request):
        _contexto(request, "plataforma.ver")
        return empresas.atencion_por_empresa(_q(request))

    @app.get(P + "/actividad")
    @api
    def actividad(request: Request):
        c = _contexto(request)
        if "plataforma.ver" in c.perms:
            return empresas.actividad(_q(request), solo_plataforma=True)       # solo acciones de la plataforma, no la operación de las empresas
        if "usuarios.gestionar" in c.perms:
            return empresas.actividad(_q(request), empresa_id=c.emp)         # un administrador de empresa solo ve la actividad de la suya
        raise HTTPException(status_code=403, detail="Tu usuario no tiene permiso para ver la actividad.")

    # ================================================================ usuarios
    @app.get(P + "/usuarios/meta")
    @api
    def usuarios_meta(request: Request):
        c = _contexto(request, "usuarios.gestionar")
        return usuarios_srv.meta(c.u)

    @app.get(P + "/usuarios")
    @api
    def usuarios_listar(request: Request):
        c = _contexto(request, "usuarios.gestionar")
        return {"usuarios": usuarios_srv.listar(c.u, request.query_params.get("empresa") or None)}

    @app.post(P + "/usuarios")
    @api
    def usuarios_crear(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "usuarios.gestionar", mutar=True)
        return usuarios_srv.crear(c.u, _cuerpo(datos), c.ip)

    @app.put(P + "/usuarios/{uid}")
    @api
    def usuarios_editar(uid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "usuarios.gestionar", mutar=True)
        return usuarios_srv.editar(c.u, uid, _cuerpo(datos), c.ip)

    @app.post(P + "/usuarios/{uid}/activo")
    @api
    def usuarios_activar(uid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "usuarios.gestionar", mutar=True)
        activo = _cuerpo(datos).get("activo")
        if not isinstance(activo, bool):
            raise HTTPException(status_code=422, detail="Indica si el usuario queda activo o desactivado.")
        return usuarios_srv.activar(c.u, uid, activo, c.ip)

    @app.post(P + "/usuarios/{uid}/clave")
    @api
    def usuarios_clave(uid: int, request: Request):
        c = _contexto(request, "usuarios.gestionar", mutar=True)
        return usuarios_srv.restablecer_clave(c.u, uid, c.ip)

    @app.put(P + "/usuarios/{uid}/permisos")
    @api
    def usuarios_permisos(uid: int, request: Request, datos: dict = Body(...)):
        c = _contexto(request, "usuarios.gestionar", mutar=True)
        d = _cuerpo(datos)
        return usuarios_srv.fijar_permisos(c.u, uid, d.get("extra", []), d.get("quitar", []), c.ip)

    @app.get(P + "/usuarios/{uid}/actividad")
    @api
    def usuarios_actividad(uid: int, request: Request):
        c = _contexto(request, "usuarios.gestionar")
        return {"actividad": usuarios_srv.actividad_usuario(c.u, uid)}

    # ================================================================ configuración de la empresa
    CLAVES_CONFIG = ("ventas_requieren_caja", "descuento_max_pct")

    @app.get(P + "/config")
    @api
    def config_ver(request: Request):
        c = _contexto(request, "config.editar")
        cfg = empresas.obtener_config(c.emp)
        return {"empresa": {"id": c.emp, "codigo": c.empresa["codigo"], "nombre": c.empresa["nombre"]}, "config": {k: cfg[k] for k in CLAVES_CONFIG}}

    @app.put(P + "/config")
    @api
    def config_guardar(request: Request, datos: dict = Body(...)):
        c = _contexto(request, "config.editar", mutar=True)
        d = {k: v for k, v in _cuerpo(datos).items() if k in CLAVES_CONFIG}
        cfg = empresas.guardar_config(c.u, c.emp, d, c.ip)
        return {"config": {k: cfg[k] for k in CLAVES_CONFIG}}

    # ================================================================ rutas PÚBLICAS (chatbot web y tótem)
    @app.get("/api/chat/config")
    @api
    def chat_config(request: Request):
        """Título, bienvenida y color del asistente de una empresa (los usa widget.js)."""
        eid = empresas.id_por_codigo(request.query_params.get("empresa", "pits"))
        if eid is None:
            raise HTTPException(status_code=404, detail="Empresa no encontrada.")
        cfg = empresas.obtener_config(eid)
        return {"titulo": cfg.get("asistente_nombre", ""), "bienvenida": cfg.get("asistente_bienvenida", ""), "color": cfg.get("asistente_color", "")}

    @app.post("/api/chat/escribiendo")
    @api
    def chat_escribiendo(request: Request, datos: dict = Body(...)):
        """El widget avisa que el cliente está escribiendo mientras lo atiende una persona."""
        d = _cuerpo(datos)
        eid = empresas.id_por_codigo(str(d.get("empresa") or "pits"))
        if eid is None:
            raise HTTPException(status_code=404, detail="Empresa no encontrada.")
        return atencion.cliente_escribe(eid, str(d.get("session_id") or ""), _ip(request))

    @app.get("/api/chat/mensajes")
    @api
    def chat_mensajes(request: Request):
        """El widget pregunta por mensajes nuevos de la persona que lo atiende. Solo responde por la sesión que lo pide."""
        q = request.query_params
        eid = empresas.id_por_codigo(q.get("empresa", "pits"))
        if eid is None:
            raise HTTPException(status_code=404, detail="Empresa no encontrada.")
        r = atencion.mensajes_para_cliente(eid, q.get("session_id", ""), q.get("desde"), _ip(request))
        return JSONResponse(r, headers={"Cache-Control": "no-store"})

    @app.post("/api/derivaciones")
    @api
    def derivacion_publica(request: Request, datos: dict = Body(...)):
        """El botón «Hablar con una persona» (tótem y chatbot). Solo registra la solicitud; no garantiza que alguien esté disponible."""
        ip = _ip(request)
        ahora = time.time()
        with _ENVIOS_LOCK:
            recientes = [t for t in _ENVIOS.get(ip, []) if ahora - t < VENTANA_SEG]
            if len(recientes) >= MAX_DERIVACIONES_IP:
                _ENVIOS[ip] = recientes
                raise HTTPException(status_code=429, detail="Demasiadas solicitudes. Inténtalo más tarde.")
            recientes.append(ahora)
            _ENVIOS[ip] = recientes
            if len(_ENVIOS) > 5000:
                _ENVIOS.clear()
        d = _cuerpo(datos)
        eid = empresas.id_por_codigo(d.get("empresa") or "pits")
        if eid is None:
            raise HTTPException(status_code=404, detail="Empresa no encontrada.")
        r = derivaciones.crear(eid, str(d.get("canal") or "web"), str(d.get("sesion") or ""), str(d.get("motivo") or "usuario_solicita_persona"),
                               str(d.get("detalle") or ""), d.get("contacto"), d.get("contexto"), ip)
        return {"ok": True, "id": r["id"], "estado": r["estado"], "ya_existia": bool(r.get("ya_existia")), "mensaje": MENSAJE_DERIVACION}


MENSAJE_DERIVACION = ("Tu solicitud quedó registrada y pendiente de revisión por el equipo. "
                      "No podemos confirmar que haya alguien disponible en este momento ni cuándo te responderán.")
