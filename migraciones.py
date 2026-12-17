"""
Migraciones de la base de datos de la plataforma (data/plataforma.db).

Se ejecutan solas al arrancar el servidor (las llama plataforma.iniciar) y son seguras de repetir:
nunca borran datos. Lo que hacen:

  1. Crean las tablas nuevas (empresas, módulos, catálogo/inventario, ventas, caja, derivaciones, auditoría).
  2. Agregan la columna empresa_id a conversaciones, cotizaciones y pedidos (los datos existentes quedan en la empresa 1).
  3. Reconstruyen la tabla usuarios para admitir los roles nuevos (vendedor, atencion) y la empresa de cada usuario,
     conservando todos los usuarios y contraseñas.
  4. Crean la empresa 1 con los datos actuales (config.json) y le habilitan todos los módulos, para que nada de lo
     que ya funcionaba deje de verse.
  5. Si el catálogo ERP de la empresa 1 está vacío, lo llenan una sola vez con los productos de data/pits.db
     (el stock queda "sin inicializar": no se inventan cantidades).
"""
import json
import os
import re
import sqlite3

import base
import db

VERSION = 1
MODULOS_INICIALES = ("erp", "chatbot", "flujo", "ventas")

DDL = """
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL, aplicada TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS empresas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    codigo TEXT NOT NULL UNIQUE COLLATE NOCASE,
    nombre TEXT NOT NULL,
    contacto_nombre TEXT NOT NULL DEFAULT '',
    contacto_correo TEXT NOT NULL DEFAULT '',
    contacto_telefono TEXT NOT NULL DEFAULT '',
    notas TEXT NOT NULL DEFAULT '',
    activa INTEGER NOT NULL DEFAULT 1,
    config_json TEXT NOT NULL DEFAULT '{}',
    creada TEXT NOT NULL,
    actualizada TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS empresa_modulos (
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    modulo TEXT NOT NULL,
    activo INTEGER NOT NULL DEFAULT 1,
    actualizado TEXT NOT NULL,
    PRIMARY KEY (empresa_id, modulo)
);

CREATE TABLE IF NOT EXISTS erp_productos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    codigo TEXT NOT NULL COLLATE NOCASE,
    nombre TEXT NOT NULL COLLATE NOCASE,
    descripcion TEXT NOT NULL DEFAULT '',
    categoria TEXT NOT NULL DEFAULT '' COLLATE NOCASE,
    marca TEXT NOT NULL DEFAULT '' COLLATE NOCASE,
    compatibilidad TEXT NOT NULL DEFAULT '',
    precio INTEGER NOT NULL DEFAULT 0 CHECK (precio >= 0),
    ubicacion TEXT NOT NULL DEFAULT '',
    stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
    stock_minimo INTEGER NOT NULL DEFAULT 0 CHECK (stock_minimo >= 0),
    stock_inicializado INTEGER NOT NULL DEFAULT 0,
    estado TEXT NOT NULL DEFAULT 'activo' CHECK (estado IN ('activo','inactivo')),
    busqueda TEXT NOT NULL DEFAULT '',
    creado TEXT NOT NULL,
    actualizado TEXT NOT NULL,
    UNIQUE (empresa_id, codigo)
);
CREATE INDEX IF NOT EXISTS idx_erp_prod_emp ON erp_productos(empresa_id, estado);

CREATE TABLE IF NOT EXISTS erp_movimientos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL,
    producto_id INTEGER NOT NULL REFERENCES erp_productos(id),
    tipo TEXT NOT NULL CHECK (tipo IN ('entrada','salida','ajuste','venta','anulacion')),
    cantidad INTEGER NOT NULL,
    stock_antes INTEGER NOT NULL,
    stock_despues INTEGER NOT NULL,
    motivo TEXT NOT NULL DEFAULT '',
    referencia TEXT NOT NULL DEFAULT '',
    usuario_id INTEGER,
    usuario TEXT NOT NULL DEFAULT '',
    creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_erp_mov_emp ON erp_movimientos(empresa_id, creado);
CREATE INDEX IF NOT EXISTS idx_erp_mov_prod ON erp_movimientos(producto_id);

CREATE TABLE IF NOT EXISTS erp_cajas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    fecha TEXT NOT NULL,
    abierta_por_id INTEGER,
    abierta_por TEXT NOT NULL DEFAULT '',
    apertura TEXT NOT NULL,
    monto_inicial INTEGER NOT NULL CHECK (monto_inicial >= 0),
    estado TEXT NOT NULL DEFAULT 'abierta' CHECK (estado IN ('abierta','cerrada')),
    cierre TEXT,
    cerrada_por_id INTEGER,
    cerrada_por TEXT NOT NULL DEFAULT '',
    saldo_esperado INTEGER,
    saldo_real INTEGER,
    diferencia INTEGER,
    observacion TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_erp_caja_abierta ON erp_cajas(empresa_id) WHERE estado = 'abierta';
CREATE INDEX IF NOT EXISTS idx_erp_caja_emp ON erp_cajas(empresa_id, fecha);

CREATE TABLE IF NOT EXISTS erp_ventas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    numero INTEGER NOT NULL,
    caja_id INTEGER REFERENCES erp_cajas(id),
    vendedor_id INTEGER,
    vendedor TEXT NOT NULL DEFAULT '',
    cliente TEXT NOT NULL DEFAULT '',
    subtotal INTEGER NOT NULL,
    descuento INTEGER NOT NULL DEFAULT 0,
    descuento_detalle TEXT NOT NULL DEFAULT '',
    total INTEGER NOT NULL,
    metodo_pago TEXT NOT NULL CHECK (metodo_pago IN ('efectivo','debito','credito','transferencia','otro')),
    estado TEXT NOT NULL DEFAULT 'completada' CHECK (estado IN ('completada','anulada')),
    motivo_anulacion TEXT NOT NULL DEFAULT '',
    anulada_por TEXT NOT NULL DEFAULT '',
    anulada_en TEXT,
    creada TEXT NOT NULL,
    UNIQUE (empresa_id, numero)
);
CREATE INDEX IF NOT EXISTS idx_erp_ventas_emp ON erp_ventas(empresa_id, creada);

CREATE TABLE IF NOT EXISTS erp_venta_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    venta_id INTEGER NOT NULL REFERENCES erp_ventas(id),
    producto_id INTEGER NOT NULL,
    codigo TEXT NOT NULL,
    nombre TEXT NOT NULL,
    categoria TEXT NOT NULL DEFAULT '',
    precio_unitario INTEGER NOT NULL,
    cantidad INTEGER NOT NULL CHECK (cantidad > 0),
    subtotal INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_erp_items_venta ON erp_venta_items(venta_id);

CREATE TABLE IF NOT EXISTS erp_proveedores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    nombre TEXT NOT NULL COLLATE NOCASE,
    rut TEXT NOT NULL DEFAULT '',
    contacto TEXT NOT NULL DEFAULT '',
    telefono TEXT NOT NULL DEFAULT '',
    correo TEXT NOT NULL DEFAULT '',
    notas TEXT NOT NULL DEFAULT '',
    activo INTEGER NOT NULL DEFAULT 1,
    creado TEXT NOT NULL,
    UNIQUE (empresa_id, nombre)
);
CREATE TABLE IF NOT EXISTS erp_compras (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    numero INTEGER NOT NULL,
    proveedor_id INTEGER NOT NULL REFERENCES erp_proveedores(id),
    documento TEXT NOT NULL DEFAULT '',
    total INTEGER NOT NULL DEFAULT 0,
    estado TEXT NOT NULL DEFAULT 'recibida' CHECK (estado IN ('recibida','anulada')),
    usuario TEXT NOT NULL DEFAULT '',
    observacion TEXT NOT NULL DEFAULT '',
    motivo_anulacion TEXT NOT NULL DEFAULT '',
    anulada_por TEXT NOT NULL DEFAULT '',
    anulada_en TEXT,
    creada TEXT NOT NULL,
    UNIQUE (empresa_id, numero)
);
CREATE INDEX IF NOT EXISTS idx_erp_compras_emp ON erp_compras(empresa_id, creada);
CREATE TABLE IF NOT EXISTS erp_compra_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    compra_id INTEGER NOT NULL REFERENCES erp_compras(id),
    producto_id INTEGER NOT NULL,
    codigo TEXT NOT NULL,
    nombre TEXT NOT NULL,
    cantidad INTEGER NOT NULL CHECK (cantidad > 0),
    costo_unitario INTEGER NOT NULL DEFAULT 0,
    subtotal INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_erp_compra_items ON erp_compra_items(compra_id);

CREATE TABLE IF NOT EXISTS erp_caja_mov (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    caja_id INTEGER NOT NULL REFERENCES erp_cajas(id),
    empresa_id INTEGER NOT NULL,
    tipo TEXT NOT NULL CHECK (tipo IN ('venta','anulacion','ingreso','egreso')),
    metodo_pago TEXT NOT NULL DEFAULT 'efectivo',
    monto INTEGER NOT NULL CHECK (monto > 0),
    descripcion TEXT NOT NULL DEFAULT '',
    venta_id INTEGER,
    usuario_id INTEGER,
    usuario TEXT NOT NULL DEFAULT '',
    creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_erp_cajamov_caja ON erp_caja_mov(caja_id);

CREATE TABLE IF NOT EXISTS derivaciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    canal TEXT NOT NULL,
    sesion TEXT NOT NULL DEFAULT '',
    conversacion_id INTEGER,
    motivo TEXT NOT NULL,
    detalle TEXT NOT NULL DEFAULT '',
    contacto_nombre TEXT NOT NULL DEFAULT '',
    contacto_telefono TEXT NOT NULL DEFAULT '',
    contacto_correo TEXT NOT NULL DEFAULT '',
    estado TEXT NOT NULL DEFAULT 'pendiente' CHECK (estado IN ('pendiente','en_atencion','contactada','cerrada')),
    asignado_id INTEGER,
    asignado_nombre TEXT NOT NULL DEFAULT '',
    contexto_json TEXT NOT NULL DEFAULT '[]',
    creada TEXT NOT NULL,
    actualizada TEXT NOT NULL,
    cerrada_en TEXT
);
CREATE INDEX IF NOT EXISTS idx_deriv_emp ON derivaciones(empresa_id, estado, creada);

CREATE TABLE IF NOT EXISTS derivacion_hist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    derivacion_id INTEGER NOT NULL REFERENCES derivaciones(id),
    estado TEXT NOT NULL,
    usuario_id INTEGER,
    usuario TEXT NOT NULL DEFAULT '',
    nota TEXT NOT NULL DEFAULT '',
    creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_deriv_hist ON derivacion_hist(derivacion_id);

CREATE TABLE IF NOT EXISTS derivacion_chat (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    derivacion_id INTEGER NOT NULL REFERENCES derivaciones(id),
    empresa_id INTEGER NOT NULL,
    autor TEXT NOT NULL CHECK (autor IN ('cliente','trabajador','sistema')),
    usuario_id INTEGER,
    nombre TEXT NOT NULL DEFAULT '',
    texto TEXT NOT NULL,
    creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_deriv_chat ON derivacion_chat(derivacion_id, id);

CREATE TABLE IF NOT EXISTS sesiones_chat (
    clave TEXT PRIMARY KEY,
    datos TEXT NOT NULL,
    visto REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sesiones_chat_visto ON sesiones_chat(visto);

CREATE TABLE IF NOT EXISTS errores_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    huella TEXT NOT NULL,
    tipo TEXT NOT NULL,
    ruta TEXT NOT NULL DEFAULT '',
    metodo TEXT NOT NULL DEFAULT '',
    lugar TEXT NOT NULL DEFAULT '',
    funcion TEXT NOT NULL DEFAULT '',
    creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_errores_log_creado ON errores_log(creado);

CREATE TABLE IF NOT EXISTS auditoria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER,
    usuario_id INTEGER,
    usuario TEXT NOT NULL DEFAULT '',
    accion TEXT NOT NULL,
    entidad TEXT NOT NULL DEFAULT '',
    entidad_id TEXT,
    detalle TEXT NOT NULL DEFAULT '',
    ip TEXT NOT NULL DEFAULT '',
    creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_fecha ON auditoria(creado);
CREATE INDEX IF NOT EXISTS idx_audit_emp ON auditoria(empresa_id, creado);
CREATE INDEX IF NOT EXISTS idx_audit_usuario ON auditoria(usuario_id, creado);

CREATE TABLE IF NOT EXISTS asistente_no_entendido (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL,
    usuario_id INTEGER,
    usuario TEXT NOT NULL DEFAULT '',
    mensaje TEXT NOT NULL,
    creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_asist_noent ON asistente_no_entendido(empresa_id, creado);

CREATE TABLE IF NOT EXISTS privacidad_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ejecutada TEXT NOT NULL,
    resumen TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS busquedas_sin_resultado (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL,
    frase TEXT NOT NULL,
    veces INTEGER NOT NULL DEFAULT 1,
    primera TEXT NOT NULL,
    ultima TEXT NOT NULL,
    UNIQUE (empresa_id, frase)
);
CREATE INDEX IF NOT EXISTS idx_busq_sin ON busquedas_sin_resultado(empresa_id, veces);

CREATE TABLE IF NOT EXISTS tienda_pedidos (
    venta_id INTEGER PRIMARY KEY REFERENCES erp_ventas(id),
    empresa_id INTEGER NOT NULL,
    nombre TEXT NOT NULL DEFAULT '',
    contacto TEXT NOT NULL DEFAULT '',
    estado TEXT NOT NULL DEFAULT 'por_preparar' CHECK (estado IN ('por_preparar','listo','retirado')),
    actualizado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tienda_ped ON tienda_pedidos(empresa_id, estado);
CREATE TABLE IF NOT EXISTS notificaciones_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    empresa_id INTEGER NOT NULL,
    pedido_numero INTEGER,
    canal TEXT NOT NULL,
    evento TEXT NOT NULL,
    destino TEXT NOT NULL DEFAULT '',
    estado TEXT NOT NULL DEFAULT '',
    creado TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notif_log ON notificaciones_log(empresa_id, id);
"""

CONFIG_EMPRESA_POR_DEFECTO = {
    "ventas_requieren_caja": True,   # no se puede vender sin una caja abierta
    "descuento_max_pct": 30,         # tope de descuento por venta (porcentaje del subtotal)
    "asistente_nombre": "",          # título del chatbot (vacío = el de widget.js)
    "asistente_bienvenida": "",      # primer mensaje del chatbot (vacío = el de widget.js)
    "asistente_color": "",           # color principal del widget, formato #RRGGBB (vacío = el de widget.js)
    "horario_activo": False,         # si está activo, fuera de horario el chat avisa que se responderá el siguiente día hábil
    "horario_dias": [0, 1, 2, 3, 4], # días de atención (0 = lunes ... 6 = domingo)
    "horario_desde": "09:00",
    "horario_hasta": "18:00",
    "copia_cierre": True,            # al cerrar una solicitud, enviar al cliente (si dejó correo) una copia de la conversación
    "tienda_avisos_activo": True,    # avisar al cliente de la tienda web (correo con QR, SMS de recordatorio)
    "tienda_recordatorio_dias": 2,   # días sin retirar un pedido «listo» antes del recordatorio (0 = no recordar)
    "tienda_retiro_info": "",        # texto de retiro que va en los correos (dirección, horario)
}


def _columnas(c, tabla: str) -> set:
    return db.columnas_de(c, tabla)


def _existe_tabla(c, tabla: str) -> bool:
    return db.existe_tabla(c, tabla)


def _agregar_columna(c, tabla: str, columna: str, definicion: str):
    if _existe_tabla(c, tabla) and columna not in _columnas(c, tabla):
        c.execute(f'ALTER TABLE "{tabla}" ADD COLUMN {columna} {definicion}')


def _migrar_usuarios(c):
    """Reconstruye 'usuarios' (SQLite no permite cambiar un CHECK): conserva ids, contraseñas y sesiones."""
    if not _existe_tabla(c, "usuarios") or "empresa_id" in _columnas(c, "usuarios"):
        return
    c.execute(
        """CREATE TABLE usuarios_nueva (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario TEXT NOT NULL UNIQUE COLLATE NOCASE,
            rol TEXT NOT NULL CHECK (rol IN ('admin','cliente','vendedor','atencion')),
            sal BLOB NOT NULL,
            clave_hash BLOB NOT NULL,
            activo INTEGER NOT NULL DEFAULT 1,
            creado TEXT NOT NULL,
            empresa_id INTEGER REFERENCES empresas(id),
            nombre TEXT NOT NULL DEFAULT '',
            permisos_extra TEXT NOT NULL DEFAULT '[]',
            permisos_quitar TEXT NOT NULL DEFAULT '[]',
            debe_cambiar_clave INTEGER NOT NULL DEFAULT 0,
            ultimo_acceso TEXT
        )"""
    )
    c.execute(
        "INSERT INTO usuarios_nueva (id, usuario, rol, sal, clave_hash, activo, creado, empresa_id) "
        "SELECT id, usuario, rol, sal, clave_hash, activo, creado, CASE WHEN rol='admin' THEN NULL ELSE 1 END FROM usuarios"
    )
    c.execute("DROP TABLE usuarios")
    c.execute("ALTER TABLE usuarios_nueva RENAME TO usuarios")


def _marca_y_codigo(detalle: str):
    """Del texto 'Variant SKU: X | Title: ... | Vendor: Y' del catálogo base saca SKU, marca y descripción."""
    partes = re.split(r"\s\|\s(?=(?:Variant SKU|Title|Body \(HTML\)|Vendor|Variant Price|Type|Tags):)", detalle or "")
    datos = {}
    for p in partes:
        if ":" in p:
            k, v = p.split(":", 1)
            datos[k.strip()] = v.strip()
    return datos.get("Variant SKU", ""), datos.get("Vendor", ""), datos.get("Body (HTML)", "")


def _importar_catalogo_base(c, empresa_id: int) -> int:
    """Copia, una sola vez, el catálogo de data/pits.db al catálogo ERP de la empresa. No toca pits.db."""
    if c.execute("SELECT COUNT(*) FROM erp_productos WHERE empresa_id=?", (empresa_id,)).fetchone()[0]:
        return 0
    if db.es_postgres() or not os.path.exists(base.PITS_DB_PATH):   # en PostgreSQL el catálogo llega con migrar_a_postgres.py
        return 0
    origen = sqlite3.connect(base.PITS_DB_PATH)
    try:
        filas = origen.execute("SELECT id, categoria, nombre, precio, detalle FROM productos ORDER BY id").fetchall()
    except sqlite3.Error:
        return 0
    finally:
        origen.close()
    ahora = base.ahora_iso()
    usados = set()
    n = 0
    for pid, categoria, nombre, precio, detalle in filas:
        sku, marca, cuerpo = _marca_y_codigo(detalle)
        codigo = re.sub(r"[^\w\-./]", "", sku)[:40] or f"PITS-{pid:04d}"
        if codigo.lower() in usados:
            codigo = f"PITS-{pid:04d}"
        usados.add(codigo.lower())
        nombre = (nombre or "").strip()[:200]
        desc = cuerpo[:1500]
        cat = "" if (categoria or "").startswith("products_export") else (categoria or "")[:80]
        busqueda = base.plegar(" ".join([codigo, nombre, desc, marca, cat]))
        c.execute(
            "INSERT INTO erp_productos (empresa_id, codigo, nombre, descripcion, categoria, marca, precio, busqueda, creado, actualizado) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (empresa_id, codigo, nombre, desc, cat, marca[:80], int(precio or 0), busqueda, ahora, ahora),
        )
        n += 1
    return n


def _config_json_inicial() -> str:
    return json.dumps(CONFIG_EMPRESA_POR_DEFECTO, ensure_ascii=False)


def migrar():
    """Aplica todas las migraciones pendientes. Idempotente."""
    c = db.conectar(base.DB_PATH, timeout=30, isolation_level=None)
    try:
        db.iniciar_escritura(c)
        try:
            for sentencia in [s for s in DDL.split(";\n") if s.strip()]:
                c.execute(sentencia)
            if db.es_postgres():
                # La tabla de usuarios se crea antes que la de empresas: aquí se une con su empresa (una sola vez).
                c.execute("DO $$ BEGIN ALTER TABLE usuarios ADD CONSTRAINT usuarios_empresa_fk "
                          "FOREIGN KEY (empresa_id) REFERENCES empresas(id); "
                          "EXCEPTION WHEN duplicate_object THEN NULL; END $$")

            _migrar_usuarios(c)
            for tabla in ("conversaciones", "cotizaciones", "pedidos"):
                _agregar_columna(c, tabla, "empresa_id", "INTEGER NOT NULL DEFAULT 1")
            # Atención en vivo: correo de cada usuario y datos de seguimiento de la solicitud
            _agregar_columna(c, "pedidos", "token_hash", "TEXT NOT NULL DEFAULT ''")     # clave secreta del pedido del tótem (solo su hash)
            _agregar_columna(c, "usuarios", "correo", "TEXT NOT NULL DEFAULT ''")
            # Cotizaciones del chat: envío por correo y seguimiento de las que no se convirtieron en venta
            _agregar_columna(c, "cotizaciones", "contacto_correo", "TEXT NOT NULL DEFAULT ''")
            _agregar_columna(c, "cotizaciones", "correo_estado", "TEXT NOT NULL DEFAULT ''")
            _agregar_columna(c, "cotizaciones", "seguimiento_estado", "TEXT NOT NULL DEFAULT 'pendiente'")
            _agregar_columna(c, "cotizaciones", "seguimiento_nota", "TEXT NOT NULL DEFAULT ''")
            _agregar_columna(c, "cotizaciones", "seguimiento_en", "TEXT")
            _agregar_columna(c, "cotizaciones", "recordatorio_en", "TEXT")
            _agregar_columna(c, "derivaciones", "escalada_en", "TEXT")
            _agregar_columna(c, "derivaciones", "contacto_pedido_en", "TEXT")
            _agregar_columna(c, "derivaciones", "solucion", "TEXT NOT NULL DEFAULT ''")
            # Avisos al cliente de la tienda web (correo con QR, SMS de recordatorio)
            _agregar_columna(c, "tienda_pedidos", "correo", "TEXT NOT NULL DEFAULT ''")
            _agregar_columna(c, "tienda_pedidos", "telefono", "TEXT NOT NULL DEFAULT ''")
            _agregar_columna(c, "tienda_pedidos", "codigo", "TEXT NOT NULL DEFAULT ''")
            _agregar_columna(c, "tienda_pedidos", "avisado_listo_en", "TEXT")
            _agregar_columna(c, "tienda_pedidos", "recordatorio_en", "TEXT")
            # Privacidad: cuándo y con qué versión del aviso se aceptó el tratamiento de los datos
            for tabla in ("derivaciones", "tienda_pedidos", "cotizaciones", "solicitudes"):
                _agregar_columna(c, tabla, "consentimiento_en", "TEXT")
                _agregar_columna(c, tabla, "aviso_version", "TEXT NOT NULL DEFAULT ''")

            ahora = base.ahora_iso()
            if not c.execute("SELECT 1 FROM empresas LIMIT 1").fetchone():
                nombre = "PITS DETAILING"
                try:
                    with open(os.path.join(base.BASE_DIR, "config.json"), encoding="utf-8") as f:
                        nombre = json.load(f).get("nombre_empresa", nombre)
                except (OSError, ValueError):
                    pass
                c.execute(
                    "INSERT INTO empresas (id, codigo, nombre, activa, config_json, creada, actualizada) VALUES (1,'pits',?,1,?,?,?)",
                    (nombre, _config_json_inicial(), ahora, ahora),
                )
                if db.es_postgres():     # la empresa 1 se creó con id explícito: el contador sigue desde ahí
                    c.execute("SELECT setval(pg_get_serial_sequence('empresas','id'), (SELECT MAX(id) FROM empresas))")
                for m in MODULOS_INICIALES:
                    c.execute("INSERT INTO empresa_modulos (empresa_id, modulo, activo, actualizado) VALUES (1,?,1,?)", (m, ahora))
            # Los usuarios no-admin que quedaran sin empresa (por ejemplo creados a mano) se asocian a la empresa 1
            c.execute("UPDATE usuarios SET empresa_id=1 WHERE empresa_id IS NULL AND rol!='admin'")

            _importar_catalogo_base(c, 1)

            c.execute("DELETE FROM schema_version")
            c.execute("INSERT INTO schema_version (version, aplicada) VALUES (?,?)", (VERSION, ahora))
            db.terminar(c, True)
        except BaseException:
            db.terminar(c, False)
            raise
    finally:
        c.close()
