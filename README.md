# Lia

Lia es el ecosistema de atención y cotizaciones de Pits Detailing: un asistente que busca productos en un catálogo de productos en base de datos (PostgreSQL),
arma un carrito y genera una cotización en PDF. Incluye una página de demostración (`index.html`).

## Rutas del proyecto (un solo servidor)

Al arrancar el servidor (`uvicorn app:app --port 8000`) todo se abre desde `http://localhost:8000/`.

| Ruta | Qué abre |
|---|---|
| `/` | Página principal (centro de navegación de las 3 soluciones) |
| `/whatsapp` | Opción 1 · WhatsApp: página "Próximamente" (aún no implementada) |
| `/chatbot` | Opción 2 · Demo del chatbot web incrustable (antes `/demo`, que ahora redirige aquí) |
| `/totem` | Opción 3 · Tótem de autoatención |
| `/bodega` | Panel de bodega del tótem (se comunica con `/totem` en tiempo real) |
| `/login` | Inicio de sesión (te lleva a tu panel según tu rol). `/plataforma` redirige aquí |
| `/admin` | Panel del **administrador** (quien ofrece el servicio): solicitudes de contacto por interés, canales y configuración |
| `/cliente` | Panel del **cliente** (el negocio que contrata): pedidos, cotizaciones, conversaciones y catálogo |
| `/widget.js` | Script incrustable del chatbot |
| `/nav.js` | Barra de navegación compartida de las demos (Volver al inicio + menú) |
| `/api/chat`, `/api/pdf/{archivo}`, `/api/ticket`, `/api/health` | Backend (sin cambios; `/api/chat` ahora también registra la conversación) |
| `POST /api/contacto` | Formulario de contacto de la página principal (guarda la solicitud y avisa por correo si está configurado) |
| `/api/pedidos` (GET/POST), `/api/pedidos/{n}/estado`, `/api/pedidos/reiniciar` | Pedidos del tótem guardados en el servidor |
| `/api/cliente/*`, `/api/admin/*`, `/api/auth/*` | Datos de cada panel (con sesión y rol) e inicio/cierre de sesión |

`/totem/totem.html` y `/totem/bodega.html` siguen funcionando como antes.

## Puesta en marcha

```bash
pip install -r requirements.txt
python ingest.py                  # data/Pitsdata.xlsx -> data/pits.db (ejecutar al cambiar el Excel)
uvicorn app:app --port 8000       # abre http://localhost:8000
```

## Cómo se usa el chat

| Escribes            | Resultado                                   |
|---------------------|---------------------------------------------|
| `shampoo`, `cera`   | Lista hasta 5 opciones numeradas            |
| `1`, `1 y 3`, `1,2` | Agrega esas opciones al carrito             |
| `carrito` / `vaciar`| Ver o limpiar el carrito                    |
| `cotizar`           | Genera el PDF y entrega el enlace de descarga |

## Archivos

- `app.py`: API FastAPI (`POST /api/chat`, `GET /api/pdf/{archivo}`, `GET /api/health`, `GET /` sirve la demo).
- `ingest.py`: convierte el Excel en `data/pits.db` (limpia HTML y caracteres que el PDF no soporta).
- `config.json`: nombre de la empresa, moneda y orígenes CORS permitidos (en producción reemplaza `"*"` por tu dominio).
- `keywords.json`: sinónimos de búsqueda (ej. shampoo = shampu, champú).
- `api_logger.py`: bitácora técnica en `logs/bitacora_apis.log`.
- `revisar_imports.py`: lista paquetes instalados que el código no importa.

Los PDF se guardan en `cotizaciones/` y se eliminan automáticamente después de 24 horas.

## Incrustar el chatbot en una tienda (ej. Shopify)

1. Publica la API en un servidor con HTTPS (el sitio de la tienda no puede cargar scripts `http://`).
2. En `config.json`, reemplaza `"origenes_permitidos": ["*"]` por el dominio de la tienda, por ejemplo `["https://mitienda.cl"]`.
3. En Shopify: *Tienda en línea > Temas > Editar código > `theme.liquid`* y pega antes de `</body>`:

```html
<script src="https://TU-SERVIDOR/widget.js" defer></script>
```

Atributos opcionales: `data-titulo="Asistente Pits"`, `data-color="#283627"`, `data-api="https://TU-SERVIDOR"`.
Para ver cómo queda, abre `http://localhost:8000/demo` (maqueta con marca neutra, no es un sitio real).
El catálogo del asistente es una copia del Excel: al cambiar productos o precios, actualiza `data/Pitsdata.xlsx` y ejecuta `python ingest.py`.

## Demo del Tótem de Autoatención (opción 3 de `index.html`)

Simulación interactiva e independiente del chatbot (carpeta `totem/`, HTML/CSS/JS sin dependencias).

| Ruta | Qué es |
|---|---|
| `/totem/totem.html` | Pantalla del cliente (formato vertical 9:16): bienvenida → catálogo → carrito → resumen → envío a bodega → seguimiento → ticket |
| `/totem/bodega.html` | Panel del trabajador: cambia el estado (1 Recibido, 2 En preparación, 3 Listo, 4 Entregado) |
| `POST /api/ticket` | Genera el ticket en PDF (ReportLab, 80 mm). Si el servidor no responde, el tótem imprime con `window.print()` |

- En `index.html` → opción 3 → **Ver demo del tótem / Ver panel de bodega / Ver ambas pantallas** (ventana "Modo demostración" con las dos pantallas lado a lado).
- Sincronización tótem ↔ bodega: `localStorage` + `BroadcastChannel` (mismo navegador y origen; sin backend ni base de datos). Los pedidos parten en #104. "Reiniciar demo" limpia todo.
- Productos y marca ("Lumina") son datos de ejemplo en `totem/catalogo.js`. No hay pagos reales.
- La lógica del tótem no comparte código con `/api/chat` ni con `widget.js`.

## Plataforma y base de datos

- Los datos nuevos (conversaciones del chatbot web, cotizaciones y pedidos del tótem) se guardan en la base de datos **PostgreSQL** indicada en la variable `DATABASE_URL`. Si no existe esa variable, el sistema usa un archivo local `data/plataforma.db` solo para desarrollo en el computador. **`data/plataforma.db` está en `.gitignore`: contiene datos reales, no la subas a GitHub.** El catálogo `data/pits.db` sí forma parte del proyecto.
- Los pedidos del tótem parten en el N° 104 y siguen aumentando. "Reiniciar demo" limpia el tablero pero **archiva** los pedidos (siguen visibles en el panel del cliente).
- Si el servidor no responde, el tótem sigue funcionando en modo local (localStorage), como antes; esos pedidos no quedan registrados en la plataforma.
- **Acceso a los paneles**: con usuario y contraseña, con dos roles: `admin` (panel `/admin`; también puede abrir `/cliente` para dar soporte) y `cliente` (solo `/cliente`). Ver la sección siguiente.
- Limitaciones: WhatsApp no está implementado; el tótem usa un catálogo de ejemplo (no `pits.db`); `/api/chat` y `/api/pedidos` siguen abiertos con CORS `*`; las conversaciones se guardan sin política de retención; Clientes, Reportes avanzados y Usuarios y permisos no están desarrollados.

## Formulario de contacto y aviso por correo

Las solicitudes del formulario de la página principal se guardan en `data/plataforma.db` y las ve el administrador en `/admin` → pestaña **Solicitudes** (filtradas por interés: ecosistema completo, WhatsApp, chatbot web o tótem). Si además configuras un correo, te llega un email por cada solicitud (con *Responder a* = correo del cliente). Si el correo falla o no está configurado, la solicitud igual queda guardada.

Variables de entorno (nunca se escriben en el código ni se suben a GitHub):

| Variable | Qué es |
|---|---|
| `PITS_SMTP_USER` | Tu correo Gmail que envía el aviso |
| `PITS_SMTP_PASS` | **Contraseña de aplicación** de Google (no tu clave normal; requiere verificación en 2 pasos) |
| `PITS_SMTP_TO` | (opcional) Dónde recibir los avisos; por defecto el mismo `PITS_SMTP_USER` |
| `PITS_SMTP_HOST` / `PITS_SMTP_PORT` | (opcional) Por defecto `smtp.gmail.com` / `587` |

PowerShell, antes de arrancar el servidor (valen solo para esa ventana):

```
$env:PITS_SMTP_USER = "tucorreo@gmail.com"
$env:PITS_SMTP_PASS = "xxxx xxxx xxxx xxxx"
python -m uvicorn app:app --port 8001
```

Protecciones: límite de 5 envíos cada 10 minutos por IP, campo trampa anti-robots y validación del correo. Los avisos no se pueden ver desde el exterior: la lista de solicitudes solo está en el panel.

## Usuarios y roles

No hay usuarios ni contraseñas por defecto: se crean desde la terminal, en la carpeta del proyecto. La contraseña se pide por teclado (mínimo 10 caracteres) y se guarda cifrada (scrypt + sal); nunca queda escrita en un archivo.

```
python crear_usuario.py tomas admin       # administrador: panel /admin
python crear_usuario.py minegocio cliente # cliente: panel /cliente
python crear_usuario.py tomas --cambiar   # cambia la contraseña de un usuario existente
```

Luego entra a `/login`. Cada usuario también puede cambiar su contraseña desde su panel. Detalles de seguridad: sesión por cookie `HttpOnly` + `SameSite=Strict` (12 horas), bloqueo temporal tras 5 intentos fallidos por usuario (30 por IP), y rechazo de peticiones de sesión que vengan de otros sitios. En internet usa siempre HTTPS (la cookie se marca `Secure` cuando detecta HTTPS).

Qué **no** está protegido todavía: el panel de bodega (`/bodega`) y `/api/pedidos` siguen abiertos, como en la demo original, para que el tótem y la bodega funcionen sin iniciar sesión; `/api/pdf/{archivo}` y `/api/chat` también siguen abiertos. Un modelo de varios clientes en una sola plataforma (cada uno con sus datos aislados) no está desarrollado: hoy cada negocio usa su propia instalación.


## Plataforma modular multi-cliente (panel de gestión `/panel`)

La plataforma ahora admite **varios clientes empresariales** en una misma instalación, cada uno con sus datos aislados
y solo los módulos que el administrador general le asigne. **WhatsApp sigue sin implementarse** (no hay API, webhooks ni dependencias).

### Módulos
| Módulo | Qué habilita |
|---|---|
| `erp` ERP con chatbot | Catálogo, inventario, ventas, caja, reportes, chatbot y derivación a personal |
| `chatbot` Chatbot independiente | Conversaciones, configuración del asistente, derivaciones y estadísticas |
| `flujo` Flujo de atención | Flujo y seguimiento de solicitudes derivadas, asignación a trabajadores |
| `ventas` Sistema de ventas | Ventas, stock, caja, cierre y reportes de ventas |

### Roles y permisos
- **Administrador general** (`admin`): gestiona clientes, módulos, usuarios de cualquiera, ve estadísticas y actividad de toda la plataforma.
- **Administrador de empresa** (`cliente`): todo lo de sus módulos y gestión de sus usuarios.
- **Vendedor**: ver catálogo e inventario, vender, ver ventas y operar la caja.
- **Atención**: ver catálogo, ver conversaciones y atender/asignar/cerrar solicitudes derivadas.

Los permisos efectivos son *(permisos del rol + extras − quitados)* limitados por los módulos de la empresa. Se verifican **en el servidor**
en cada ruta (`rutas_panel.py`); el menú del frontend solo oculta lo que no corresponde. La lista completa está en `permisos.py`.

### Secciones del panel
Inicio, Catálogo (filtros combinables), Inventario (entradas/salidas/ajustes con motivo y responsable, alertas, exportación), Ventas (descuentos con tope,
anulación con motivo, sin sobreventa), Gestión de caja (apertura, ingresos/egresos, cierre con diferencia, informe PDF/Excel/CSV), Chatbot, Flujo de atención,
Seguimiento de solicitudes (Pendiente → En atención → Contactada → Cerrada), Reportes con gráficos y exportación, Clientes, Usuarios y Configuración.
Montos en CLP y hora de Chile (`America/Santiago`).

### Reglas de negocio adoptadas (cámbialas si no coinciden)
- El saldo esperado de caja = monto inicial + ventas en **efectivo** + ingresos − egresos. Débito, crédito y transferencia se informan aparte.
- Por defecto se exige caja abierta para vender (configurable por empresa). Una sola caja abierta por empresa.
- Descuento máximo por defecto: 30 % (configurable); solo con el permiso `ventas.descuento`.
- Los productos sin stock registrado (importados) **no se pueden vender** hasta registrar su conteo con un ajuste.
- Las contraseñas de usuarios nuevos o restablecidos son temporales: se muestran una sola vez y la persona debe cambiarlas al ingresar.
- El chatbot **no afirma que haya alguien disponible**: la solicitud queda «Pendiente» y se informa así al cliente.

### Migración y arranque
No hay pasos manuales: al iniciar, `migraciones.migrar()` es idempotente y **conserva los datos existentes** (usuarios, conversaciones, cotizaciones, pedidos).
Crea la empresa 1 («pits») con todos los módulos, asigna los datos actuales a ella e importa **una sola vez** los productos de `data/pits.db` al ERP.
Haz una copia de `data/plataforma.db` antes de la primera ejecución. Después el catálogo se gestiona desde `/panel` (ya no desde `ingest.py`, que sigue funcionando para `pits.db`).

```
pip install -r requirements.txt
uvicorn app:app --reload
# abre http://localhost:8000/login  (los usuarios existentes siguen valiendo; vendedor/atención entran a /panel)
python -m unittest discover -s tests -p "test_*.py"
```

### Chatbot por empresa
`<script src="https://TU-SERVIDOR/widget.js" data-empresa="codigo-de-la-empresa" defer></script>` — usa el catálogo y el stock de esa empresa;
título, bienvenida y color se configuran en `/panel` > Chatbot. El tótem y el chatbot tienen el botón «Hablar con una persona».


## Base de datos: PostgreSQL

El sistema usa **PostgreSQL** como base de datos profesional (la variable `DATABASE_URL` indica dónde está).

| Variable | Ejemplo |
|---|---|
| `DATABASE_URL` | `postgresql://lia:TU_CLAVE@localhost:5432/lia` |

Si `DATABASE_URL` no existe, el sistema usa el archivo `data/plataforma.db` (solo para probar en un computador).

### Instalación en el servidor (Ubuntu / AWS)

```bash
sudo apt update && sudo apt install -y postgresql
sudo -u postgres psql -c "CREATE USER lia WITH PASSWORD 'TU_CLAVE';"
sudo -u postgres psql -c "CREATE DATABASE lia OWNER lia;"
sudo -u postgres psql -d lia -c "CREATE EXTENSION IF NOT EXISTS citext;"
source venv/bin/activate && pip install -r requirements.txt
```

Agrega la línea `DATABASE_URL=postgresql://lia:TU_CLAVE@localhost:5432/lia` al archivo `/etc/lia.env` y reinicia el servicio (`sudo systemctl restart lia`).

### Pasar los datos que ya existían (una sola vez)

Con el servicio detenido y la variable `DATABASE_URL` definida:

```bash
python migrar_a_postgres.py            # copia data/plataforma.db a PostgreSQL y verifica las cantidades
```

El archivo anterior no se modifica. Después de comprobar que todo funciona puedes guardarlo como respaldo.

### Respaldos

```bash
pg_dump -U lia -h localhost lia > respaldo_$(date +%F).sql
```

## Atención en vivo (hablar con una persona en el mismo chat)

1. El cliente pide una persona en el chatbot web: el chat le pide su nombre (obligatorio) y, si quiere, teléfono o correo.
2. Se registra la solicitud y se avisa por correo al administrador de la empresa (usuarios con rol «Administrador de empresa» que tengan correo).
3. El administrador asigna un trabajador desde **Seguimiento de solicitudes**; el trabajador recibe un correo con el motivo, los datos del cliente y un
   enlace directo (`/panel#seguimiento/N`, exige iniciar sesión).
4. Si en **5 minutos** nadie la asigna, se avisa a los trabajadores que pueden atender y **uno solo** puede tomarla («Tomar esta solicitud»).
5. Mientras una persona atiende, el bot no responde en ese chat. El trabajador escribe desde el panel y el cliente lo ve en el mismo chat
   («Ahora te atiende …»). Si el cliente dejó teléfono, aparece el botón «Llamar».
6. El trabajador anota la solución y cierra la solicitud: el bot vuelve a responder.

Configuración (variables de entorno, nunca en el código):

| Variable | Para qué sirve |
|---|---|
| `LIA_URL_PUBLICA` | Dirección pública para los enlaces de los correos, por ejemplo `http://54.172.203.247:8000`. Sin ella, el correo indica dónde buscar la solicitud. |
| `PITS_SMTP_USER`, `PITS_SMTP_PASS`, `PITS_SMTP_HOST`, `PITS_SMTP_PORT` | Correo de salida (los mismos del formulario de contacto). Si el correo falla, la solicitud igual se guarda y el resultado queda anotado en su historial. |

Cada usuario tiene un campo **Correo** (Usuarios → Nuevo / Editar). Sin correo no recibe avisos.

Seguridad: el identificador de sesión del chat se genera con `crypto.getRandomValues` (128 bits); un cliente solo puede leer los mensajes de su propia
sesión; el trabajador solo ve solicitudes de su empresa y solo responde quien la tiene asignada; los mensajes se muestran siempre como texto; las
consultas públicas tienen límite de frecuencia (40 por minuto por IP y sesión).

Antes de actualizar una base con datos: `python respaldo.py` (copia de SQLite, o `pg_dump` si existe `DATABASE_URL`) y se guarda en `respaldos/`.
