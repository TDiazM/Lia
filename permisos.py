"""
Roles, permisos y módulos de la plataforma.

Cómo se decide qué puede hacer un usuario:
  permisos efectivos = (permisos de su rol + extras - quitados) ∩ (lo que permiten los módulos habilitados a su empresa)

Roles:
  admin     Administrador general de la plataforma (quien ofrece el servicio). No pertenece a una empresa y NO entra a
            la operación interna de ninguna (catálogo, inventario, ventas, caja, trabajadores, conversaciones): gestiona
            clientes, servicios contratados, cuentas de administrador de empresa y estadísticas generales de uso.
  cliente   Administrador de una empresa cliente (nombre histórico del rol; se mantiene por compatibilidad).
  vendedor  Personal de ventas de una empresa.
  atencion  Personal de atención (recibe las solicitudes derivadas desde el chatbot).

Módulos (los habilita el administrador general, por empresa, de forma independiente o combinada):
  erp      ERP con chatbot: catálogo, inventario, ventas, caja, reportes, chatbot y derivación a personal.
  chatbot  Chatbot independiente: asistente, conversaciones, historial, derivación y estadísticas de atención.
  flujo    Flujo de atención: flujo de solicitudes, seguimiento, asignación, historial y estadísticas.
  ventas   Sistema de ventas: ventas, consulta de productos, control de stock, caja y reportes de ventas.
"""

PERMISOS = {
    "catalogo.ver": "Ver el catálogo de productos",
    "catalogo.editar": "Crear, editar y desactivar productos",
    "inventario.ver": "Ver el inventario, las alertas y el historial de movimientos",
    "inventario.mover": "Registrar entradas y salidas de productos",
    "inventario.ajustar": "Hacer ajustes manuales y definir el stock mínimo",
    "inventario.exportar": "Exportar la información del inventario",
    "compras.ver": "Ver proveedores y compras",
    "compras.gestionar": "Registrar compras, anularlas y administrar proveedores",
    "ventas.ver": "Ver el historial de ventas",
    "ventas.crear": "Registrar ventas",
    "ventas.descuento": "Aplicar descuentos en una venta",
    "ventas.anular": "Anular ventas",
    "pedidos.ver": "Ver los pedidos de la tienda en línea y del tótem",
    "pedidos.gestionar": "Preparar y entregar pedidos (marcarlos listos o retirados)",
    "caja.ver": "Ver la caja y los cierres anteriores",
    "caja.operar": "Abrir y cerrar la caja y registrar ingresos y egresos",
    "reportes.ver": "Ver los reportes",
    "reportes.exportar": "Exportar reportes",
    "chatbot.ver": "Ver conversaciones, historial y estadísticas del chatbot",
    "chatbot.configurar": "Configurar el asistente",
    "cotizaciones.gestionar": "Dar seguimiento a las cotizaciones del chatbot (marcarlas y enviar un recordatorio)",
    "derivaciones.ver": "Ver las solicitudes derivadas a personal",
    "derivaciones.gestionar": "Atender, asignar y cerrar solicitudes derivadas",
    "usuarios.gestionar": "Administrar los usuarios de la empresa",
    "config.editar": "Cambiar la configuración de la empresa",
    "privacidad.gestionar": "Atender solicitudes de privacidad: ver plazos de conservación y exportar o borrar los datos de una persona",
}

# Solo el administrador general (no se pueden delegar a un rol de empresa)
PERMISOS_PLATAFORMA = {
    "clientes.gestionar": "Crear y administrar clientes empresariales y sus módulos",
    "plataforma.ver": "Ver estadísticas generales y registros de actividad de toda la plataforma",
}

# Siempre disponibles para quien los tenga en su rol, aunque la empresa no tenga ningún módulo
SIN_MODULO = {"usuarios.gestionar", "config.editar", "privacidad.gestionar"}

ROLES = {
    "admin": "Administrador general",
    "cliente": "Administrador de empresa",
    "vendedor": "Vendedor",
    "atencion": "Personal de atención",
}
ROLES_EMPRESA = ("cliente", "vendedor", "atencion")

ROL_PERMISOS = {
    "admin": set(PERMISOS_PLATAFORMA) | {"usuarios.gestionar"},       # sin permisos operativos de empresa: privacidad de los clientes
    "cliente": set(PERMISOS),
    "vendedor": {"catalogo.ver", "inventario.ver", "ventas.ver", "ventas.crear", "caja.ver", "caja.operar", "pedidos.ver", "pedidos.gestionar"},
    "atencion": {"catalogo.ver", "inventario.ver", "chatbot.ver", "cotizaciones.gestionar", "derivaciones.ver", "derivaciones.gestionar", "pedidos.ver", "pedidos.gestionar"},
}

_ERP = {p for p in PERMISOS if p.split(".")[0] in ("catalogo", "inventario", "compras", "ventas", "caja", "reportes", "chatbot", "cotizaciones", "derivaciones", "pedidos")}
MODULOS = {
    "erp": {
        "nombre": "ERP con chatbot",
        "descripcion": "Catálogo, inventario, gestión de ventas, control de caja, reportes, chatbot con IA y derivación a personal.",
        "permisos": _ERP,
    },
    "chatbot": {
        "nombre": "Chatbot independiente",
        "descripcion": "Chatbot con IA, configuración del asistente, conversaciones, historial, derivación a personal y estadísticas de atención.",
        "permisos": {"chatbot.ver", "chatbot.configurar", "cotizaciones.gestionar", "derivaciones.ver", "derivaciones.gestionar", "reportes.ver", "reportes.exportar", "catalogo.ver"},
    },
    "flujo": {
        "nombre": "Módulo de flujo",
        "descripcion": "Flujo de atención, gestión y seguimiento de solicitudes, asignación a trabajadores, historial y estadísticas.",
        "permisos": {"derivaciones.ver", "derivaciones.gestionar", "reportes.ver", "reportes.exportar"},
    },
    "ventas": {
        "nombre": "Sistema de ventas",
        "descripcion": "Registro de ventas, consulta de productos, control de stock, historial, métodos de pago, caja, cierre y reportes de ventas.",
        "permisos": {"catalogo.ver", "inventario.ver", "ventas.ver", "ventas.crear", "ventas.descuento", "ventas.anular", "pedidos.ver", "pedidos.gestionar",
                     "caja.ver", "caja.operar", "reportes.ver", "reportes.exportar"},
    },
}

# Secciones del menú del panel: (id, etiqueta, permiso que se necesita, módulos que la habilitan o None = no depende de módulo)
SECCIONES = [
    ("inicio", "Inicio", None, None),
    ("catalogo", "Catálogo", "catalogo.ver", None),
    ("inventario", "Inventario", "inventario.ver", None),
    ("compras", "Compras y proveedores", "compras.ver", None),
    ("ventas", "Ventas", "ventas.ver", None),
    ("pedidos", "Pedidos", "pedidos.ver", None),
    ("caja", "Gestión de caja", "caja.ver", None),
    ("chatbot", "Chatbot", "chatbot.ver", None),
    ("flujo", "Flujo de atención", "derivaciones.ver", {"flujo"}),
    ("seguimiento", "Seguimiento de solicitudes", "derivaciones.ver", None),
    ("reportes", "Reportes", "reportes.ver", None),
    ("contacto", "Solicitudes de contacto", "plataforma.ver", None),
    ("canales", "Canales y servicios", "plataforma.ver", None),
    ("clientes", "Clientes", "clientes.gestionar", None),
    ("usuarios", "Usuarios", "usuarios.gestionar", None),
    ("privacidad", "Privacidad", "privacidad.gestionar", None),
    ("configuracion", "Configuración", "config.editar", None),
]


def permisos_validos() -> set:
    return set(PERMISOS)


def techo_modulos(modulos_activos) -> set:
    """Permisos que las empresas pueden usar según sus módulos habilitados."""
    techo = set(SIN_MODULO)
    for m in modulos_activos:
        techo |= MODULOS.get(m, {}).get("permisos", set())
    return techo


def efectivos(usuario: dict, modulos_activos) -> set:
    """Permisos efectivos de un usuario dentro de una empresa con esos módulos."""
    rol = usuario.get("rol")
    base = set(ROL_PERMISOS.get(rol, set()))
    if rol != "admin":
        base |= set(usuario.get("permisos_extra") or []) & permisos_validos()
        base -= set(usuario.get("permisos_quitar") or [])
    plataforma = base & set(PERMISOS_PLATAFORMA)       # no dependen de los módulos de ninguna empresa
    return (base - plataforma) & techo_modulos(modulos_activos) | plataforma


def secciones_visibles(permisos: set, modulos_activos) -> list:
    activos = set(modulos_activos)
    salida = []
    for sid, etiqueta, perm, mods in SECCIONES:
        if perm is not None and perm not in permisos:
            continue
        if mods is not None and not (mods & activos):
            continue
        salida.append({"id": sid, "etiqueta": etiqueta})
    return salida
