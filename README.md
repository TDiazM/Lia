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
| `/cliente` | Antiguo panel del cliente: ahora redirige al panel de gestión `/panel` (y al administrador general a `/admin`) |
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
| `/bodega` (o `/totem/bodega.html`) | Panel del trabajador: cambia el estado (1 Recibido, 2 En preparación, 3 Listo, 4 Entregado). **Exige iniciar sesión** con el permiso «pedidos.ver»; cada empresa ve solo sus pedidos |
| `POST /api/ticket` | Genera el ticket en PDF (ReportLab, 80 mm). Si el servidor no responde, el tótem imprime con `window.print()` |

- En `index.html` → opción 3 → **Ver demo del tótem / Ver panel de bodega / Ver ambas pantallas** (ventana "Modo demostración" con las dos pantallas lado a lado).
- En `index.html` la demo incrustada (`?embed=1`) funciona solo en el navegador (`localStorage` + `BroadcastChannel`), sin tocar el servidor. Los pedidos parten en #104. "Reiniciar demo" limpia todo.
- Con servidor, el tótem crea el pedido sin sesión (`POST /api/pedidos`) y recibe una clave secreta que guarda en su navegador; solo con esa clave consulta el estado de **su** pedido (`POST /api/pedidos/consulta`). Listar, cambiar estado y reiniciar pedidos exige sesión y permiso (`GET /api/pedidos`, `POST /api/pedidos/{n}/estado`, `POST /api/pedidos/reiniciar`).
- **Catálogo real:** con servidor, el tótem muestra los productos, precios y stock del inventario de la empresa (`/api/tienda/productos`; otra empresa con `?empresa=codigo`). Guarda una copia en el navegador: si el servidor no responde sigue mostrando el último catálogo conocido con un aviso («hace N min»); sin servidor y sin copia dice que no pudo cargar y no inventa productos. Los productos agotados no se pueden agregar y no se puede pedir más de lo que hay. Los productos de ejemplo («Lumina») solo se usan en la demostración (`?embed=1` o archivo abierto directo).
- El servidor **rehace el pedido con sus datos** si la empresa tiene catálogo real: el precio sale de la base (no del navegador), exige stock (si no alcanza responde 409 con el motivo y el tótem actualiza su carrito) y no descuenta el stock: la venta se registra al retirar y pagar. No hay pagos en línea.
- La lógica del tótem no comparte código con `/api/chat` ni con `widget.js`.

## Plataforma y base de datos

- Los datos nuevos (conversaciones del chatbot web, cotizaciones y pedidos del tótem) se guardan en la base de datos **PostgreSQL** indicada en la variable `DATABASE_URL`. Si no existe esa variable, el sistema usa un archivo local `data/plataforma.db` solo para desarrollo en el computador. **`data/plataforma.db` está en `.gitignore`: contiene datos reales, no la subas a GitHub.** El catálogo `data/pits.db` sí forma parte del proyecto.
- Los pedidos del tótem parten en el N° 104 y siguen aumentando. "Reiniciar demo" limpia el tablero pero **archiva** los pedidos (siguen visibles en el panel del cliente).
- Si el servidor no responde, el tótem sigue funcionando en modo local (localStorage), como antes; esos pedidos no quedan registrados en la plataforma.
- **Acceso a los paneles**: con usuario y contraseña, con dos roles: `admin` (panel `/admin`; no ve la operación interna de las empresas) y `cliente` (solo `/cliente`). Ver la sección siguiente.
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

### Cómo está armado `panel.html`
`panel.html` es solo la estructura de la página. Los estilos están en `panel_assets/panel.css` y el código en `panel_assets/js/`, un archivo por sección
(`10-inicio.js`, `40-ventas.js`, `50-caja.js`, …). Se cargan en orden numérico y comparten el mismo ámbito, así que **el orden importa**:
`00-base.js` (utilidades y ventanas) va primero y `999-iniciar.js` (arranque) al final. Para tocar una sección, edita solo su archivo.
El servidor los entrega en `/panel-assets/…` con un número de versión que cambia solo cuando editas algo, así el navegador nunca queda con una copia vieja.
`tests/test_panel_archivos.py` comprueba que no falte ni sobre ningún archivo y que cada uno sea JavaScript válido.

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

### Respaldo diario y cómo restaurar

Carpeta `deploy/`: `respaldo_pg.sh` (respaldo), `restaurar_pg.sh` (restaurar), `instalar_respaldo.sh` (lo deja programado todos los días a las 03:30 con systemd).

- El respaldo es un archivo comprimido (`pg_dump -Fc`) en `/var/backups/lia/lia_AAAA-MM-DD_HHMMSS.dump`, legible solo por root. Antes de darlo por bueno el script comprueba que el archivo se pueda leer y traiga las tablas.
- Rotación: borra los respaldos de más de 14 días (`LIA_RETENCION_DIAS`) y siempre deja los 3 más recientes. Carpeta cambiable con `LIA_RESPALDOS`.
- Toma `DATABASE_URL` del entorno o de `/etc/lia.env` (solo esa línea). La contraseña nunca se imprime.

Instalar (una vez): `sudo bash deploy/instalar_respaldo.sh`. Probarlo ya: `sudo systemctl start lia-respaldo.service` y luego `sudo ls -lh /var/backups/lia`.

Restaurar **primero en una base de prueba** (no toca la real):

```bash
sudo -u postgres createdb -O lia lia_prueba
sudo bash deploy/restaurar_pg.sh /var/backups/lia/ARCHIVO.dump postgresql://lia:CLAVE@localhost/lia_prueba
```

Restaurar sobre la base real (emergencia): `sudo systemctl stop lia`, luego `restaurar_pg.sh ARCHIVO.dump URL_REAL --sobre-produccion`, y `sudo systemctl start lia`. Sin esa bandera el script se niega a pisar la base en uso.

Respaldo manual puntual antes de actualizar: `python respaldo.py` (guarda en `respaldos/`).

## Cotizaciones del chat: envío por correo, vigencia y seguimiento

- **Enviar por correo desde el chat:** el cliente escribe «envíame la cotización por correo» (con su dirección en la misma frase o cuando el chat la pide). Solo funciona si el correo de salida está configurado (`PITS_SMTP_*`); si no, el chat ofrece descargar el PDF o hablar con una persona. El correo lleva el PDF adjunto y un texto fijo (el cliente no puede escribir texto libre en él). El chat nunca repite la dirección completa (`an***@correo.cl`).
- **Límites:** 3 por hora por sesión, 3 por día por dirección (nadie puede llenar de correos a un tercero), 10 por hora por IP y 150 por día por empresa. La dirección se valida (formato, largo, una sola dirección) y se guarda en la cotización solo si el envío resultó, para su seguimiento.
- **Vigencia del PDF:** los tickets se borran a las 24 h; los PDF de cotización duran `cotizacion_dias` (config.json) o `LIA_COTIZACION_DIAS`, por defecto 7 días (entre 1 y 365). La cotización guardada (productos y total) no se borra; el panel marca «Vencido» si el PDF ya no está.
- **Seguimiento** (Panel → Chatbot → «Cotizaciones por seguir»): lista las cotizaciones sin cerrar con más de N días (selector de 1 a 30; por defecto 2). Se marcan como contactada, vendida o descartada, con nota. El aviso «posible venta» indica que, después de cotizar, la empresa vendió alguno de esos productos: es una pista, la decide la persona. Si el cliente dejó su correo, un botón envía **un solo recordatorio** con texto fijo. Permiso nuevo: `cotizaciones.gestionar` (administrador de empresa y personal de atención). Cada empresa ve solo lo suyo.
- **Preguntas sin respuesta** (Panel → Chatbot): lo que los clientes buscaron y no se encontró, agrupado y por empresa (ya existía; ahora con pruebas).
- Propuestas (no implementadas) de pago en línea y de chatbot con IA: `docs/propuestas_pago_y_ia.md`.

## Seguridad (resumen verificado por pruebas, `tests/test_seguridad.py`)

| Qué | Cómo |
|---|---|
| Pedidos del tótem | Ver, cambiar estado y reiniciar exigen sesión y permiso; el administrador general no los ve (privacidad). Cada empresa ve solo los suyos. |
| Clave por pedido | El tótem recibe una clave al crear el pedido; en la base solo queda su hash. Sin la clave no se puede consultar ese pedido. |
| Límites de frecuencia | Chat: 20/min por sesión y 90/min por IP. Pedidos del tótem y tickets: por IP. Carrito: 120/min por sesión. |
| IP real detrás de un proxy | `X-Forwarded-For` se ignora salvo que la conexión venga de un proxy declarado en `LIA_PROXIES_CONFIABLES` (IPs o rangos separados por coma). Así nadie puede esquivar el límite inventando una IP. |
| CORS | Solo los dominios de `LIA_ORIGENES` (coma) o de `origenes_permitidos` en `config.json`. En producción (`LIA_ENTORNO=produccion` o con `DATABASE_URL`) el comodín `*` se ignora. Ejemplo: `LIA_ORIGENES=https://tienda.cl,https://www.tienda.cl`. |
| Sesiones del chat | Identificador de 24 a 64 caracteres generado con `crypto.getRandomValues`; los cortos se rechazan. |
| PDF | Nombre aleatorio de 128 bits (`Cotizacion_<32 hex>.pdf`), sin datos de la sesión; se borran a las 24 h. |

## Sesiones del chat en la base de datos

El carrito y el hilo de la conversación se guardan en la tabla `sesiones_chat` (módulo `sesiones_chat.py`): si el servicio se reinicia, el cliente conserva su carrito. Vencen solas a las 2 horas sin actividad (`sesion_chat_horas` en `config.json` o `LIA_SESION_HORAS`), se limpian cada minuto y hay un tope de 5000. Se usa una copia en memoria para ir rápido: está pensado para **un solo proceso** del servicio (como el actual). Lo temporal (tarjetas de un mensaje) no se guarda.

## Versiones de las librerías

`requirements.txt` fija rangos probados. Para dejar las versiones **exactas** de tu servidor: `python congelar_versiones.py` (corre las pruebas y, solo si pasan, escribe `requirements.lock`; instalar con `pip install -r requirements.lock`).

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

## Atención en vivo: ayudas para el trabajador
- **Nombre del cliente:** el bot ya no acepta como nombre palabras como «carrito», «cotizar» o «shampoo»; vuelve a preguntar. Si igual queda mal, el trabajador lo corrige con «✏️ Corregir nombre» (queda en la auditoría).
- **Avisos:** en Flujo de atención las tarjetas con una solicitud nueva o un cliente que respondió se destacan («🆕 Nueva», «💬 Cliente respondió»), el menú muestra un número, el título de la pestaña también, suena un tono corto (se apaga con el botón del tablero) y el tablero se actualiza solo cada 8 segundos. Los avisos solo llevan números y estados, nunca el texto de los mensajes.
- **Carrito junto al chat:** la ventana de la solicitud muestra los productos y el total del carrito del cliente.
- **Respuestas rápidas:** frases que se insertan con un clic en el cuadro de texto (el trabajador las revisa antes de enviar). El administrador de la empresa las edita en Chatbot → «Respuestas rápidas para el equipo».
- La conversación sigue abierta mientras la solicitud esté en Pendiente, En atención o Contactada; termina al cerrarla.
Pruebas: `tests/test_atencion_mejoras.py`.

## Registro de errores y aviso por correo
Si algo falla en el servidor, `errores.py` guarda **solo datos técnicos**: tipo de error, ruta sin números ni códigos (`/api/pdf/{id}.pdf`), método, archivo y línea, y hora.
**No guarda** mensajes del error, contenido enviado, cabeceras, IP, correos ni nombres de usuario. Se conserva 30 días. El administrador general lo ve en el panel (Canales → «Errores del sistema»).
Para recibir un correo cuando ocurra un error nuevo, define `LIA_ALERTA_CORREO=tu@correo.cl` (usa el mismo correo de envío ya configurado con `PITS_SMTP_*`);
se avisa una vez por tipo de error cada hora y como máximo 10 correos por hora. Sin esa variable solo se registra. Ver `tests/test_errores.py`.

## Pruebas automáticas en GitHub
`.github/workflows/tests.yml` corre todas las pruebas con PostgreSQL real en cada `push` y en cada pull request a `main` (pestaña **Actions** del repositorio).
Nota: esta configuración se escribió y se revisó, pero no pudo ejecutarse desde el entorno de desarrollo; la primera ejecución en GitHub es la prueba definitiva.

## Imágenes: optimizar sin perder los originales
`python optimizar_imagenes.py` crea copias más livianas en `imagenes_optimizadas/` (misma estructura de carpetas, máximo 1600 px) y **no toca los originales**; si una copia no resulta más liviana, no se guarda.
Opciones: `--max`, `--calidad`, `--solo-ver`. Tú decides qué copias usar en `img/productos/`. Ver `tests/test_imagenes.py`.

## Búsqueda de productos del chatbot (motor propio `busqueda.py`)

La búsqueda se reescribió como un motor ordenado (antes eran reglas sueltas). Sin librerías externas. Cómo decide:

1. **Raíces de palabras en español:** «lavar», «lavado» y «lava» son la misma palabra; «ceras» = «cera»; «tapiz» = «tapices». «Cera» no es «cerámico», «moto» no es la marca «Motorlife» y «motor» tampoco.
2. **Relleno ignorado:** «ayuda», «no sé», «poder», «quiero», «recomiéndame», «i want the»… no se buscan ni se «corrigen».
3. **Puntaje BM25** (el método clásico de los buscadores): una palabra poco común pesa más; un nombre corto que la contiene gana a uno largo; el nombre pesa 3 veces más que la descripción; la palabra exacta vale algo más que una parecida.
4. **Cobertura:** los productos que cumplen todas las palabras van antes. Lo que solo está en la descripción cubre menos que lo que está en el nombre. La primera palabra (el producto: «cera» en «cera para auto negro») manda sobre las siguientes.
5. **Sinónimos** (`keywords.json`): ayudan a encontrar, pero valen menos que la palabra escrita.
6. **Errores de tipeo:** solo si la palabra no existe en el catálogo, con criterio estricto (la primera letra solo puede cambiar por una que suena igual: «sera» → «cera»). Si dos opciones empatan, gana la más usada en tu catálogo.

Velocidad: 1 ms con 690 productos y unos 22 ms con 10.000. Pruebas: `tests/test_busqueda_motor.py` (incluye los casos reales que fallaron, contra `data/pits.db` si existe) y `tests/test_busqueda_rag.py`.

Para mejorar resultados sin tocar código, edita `keywords.json`:
- `sinonimos`: grupos de palabras equivalentes. La primera (la clave) es la principal y pesa más. Hay unos 50 grupos que unen lo que dice el cliente con lo que dice el catálogo, que está en parte en inglés (cera↔wax, cepillo↔brush, llantas↔tire/wheel, espuma↔foam, vidrio↔glass, cuero↔leather, pulir↔polish, rayones↔scratch/swirl, olor↔ambientador, hongos↔sanitizante…), y problemas corrientes (rayones, manchas, olores, óxido, vidrios empañados, faros amarillos).
- `frases`: expresiones de varias palabras que significan una sola cosa (`"sin agua": "waterless"`).
- Palabras que no son productos (saludos, «quitar», «auto», «quiero»…) están en `busqueda.py` (`RELLENO`).
Cuando un cliente no encuentre algo, agrega su palabra al grupo que corresponda y corre `tests/test_busqueda_clientes.py` (suma allí la frase como caso nuevo).

### Búsqueda (ajustes anteriores, ya incluidos en el motor)

El chatbot encuentra productos con una búsqueda propia, sin conexión a servicios externos ni claves.
Ahora ordena mejor los resultados:

- Las palabras poco comunes de la consulta pesan más que las comunes (en «cera en pasta carnauba», «carnauba» manda más que «cera»).
- Los productos que cumplen todas las palabras van antes que los que cumplen solo algunas. Un sinónimo (`keywords.json`) o un tipeo corregido también cuenta.
- Precio y stock salen siempre de la base de datos.

`app.contexto_para_ia(consulta, limite, empresa_id)` entrega los hechos de los productos más relevantes (nombre, precio, stock, marca, categoría y descripción). Está pensada para que, si algún día se conecta un modelo de lenguaje, este responda solo con datos reales. Sin ese modelo, esto es recuperación de información y no un sistema RAG completo.

Pruebas: `tests/test_busqueda_rag.py`.

## Asistente con modelo de lenguaje (RAG completo, opcional)

El chatbot ahora puede completar un sistema RAG: **busca** en el catálogo (`buscar_productos`), **entrega** los productos encontrados al modelo (`contexto_para_ia`) y el modelo **redacta** una respuesta corta con esos datos (`ia.py`). Viene **apagado**: sin clave, el chat responde exactamente como antes.

Para encenderlo, en el servidor (una línea por vez):

```
echo 'LIA_IA_CLAVE=tu-clave-de-la-api' | sudo tee -a /etc/lia.env
sudo systemctl restart lia
```

Variables opcionales: `LIA_IA_MODELO` (por defecto `claude-haiku-5-5`) y `LIA_IA_MAX_DIA` (tope de consultas al modelo por día, por defecto 500). Para apagarlo, borra la línea de `/etc/lia.env` y reinicia.

Resguardos:
- La clave solo vive en `/etc/lia.env`; no está en el código ni en los registros.
- Al modelo salen únicamente la consulta del cliente (con correos y teléfonos reemplazados) y los datos de los productos. Nunca nombre, contacto, carrito ni datos de otras empresas.
- Precios, stock y botones «Agregar» salen siempre de la base de datos. Si la respuesta del modelo menciona un precio que no corresponde, trae un enlace o es muy larga, se descarta y el cliente ve la respuesta de siempre.
- Si el servicio no responde, el chat sigue funcionando; tras 3 fallos seguidos se pausa 60 segundos.
- Las instrucciones al modelo indican que el texto del cliente y las descripciones son datos y no órdenes (defensa básica contra manipulación del chat).
- Por privacidad, el aviso a los clientes debe mencionar que el texto escrito en el chat se procesa con un proveedor externo (se incluye en la Etapa 6).

Pruebas: `tests/test_ia.py` (sin red, el envío se simula). Nota: la conexión real con el servicio no se pudo probar desde el entorno de desarrollo; al encenderlo, prueba con una consulta como «cera para auto negro».

### Opciones sin costo

1. **Recomendación local (activa por defecto, gratis, sin modelo):** cuando la búsqueda trae 2 o más productos, el chat agrega una línea «💡 Te sugiero…» con el producto más relevante que tenga stock y, si hay uno claramente más barato, lo ofrece como alternativa. Usa solo datos reales. Para apagarla: `LIA_RECOMENDACION_LOCAL=0`.
2. **Ollama (modelo en tu propio servidor, sin costo por uso ni datos hacia terceros):**
   ```
   curl -fsSL https://ollama.com/install.sh | sh
   ollama pull qwen2.5:3b
   echo 'LIA_IA_PROVEEDOR=ollama' | sudo tee -a /etc/lia.env
   sudo systemctl restart lia
   ```
   Necesita unos 4 GB de RAM libres para `qwen2.5:3b`; en un servidor pequeño usa `LIA_IA_MODELO=qwen2.5:1.5b`. Sin GPU responde en varios segundos; si tarda más de 25 s, el chat usa la respuesta de siempre. `LIA_IA_URL` cambia la dirección (por defecto `http://127.0.0.1:11434`).
3. **Anthropic (de pago por uso):** con `LIA_IA_CLAVE`, como se explicó arriba.

## Privacidad de datos personales (Ley 21.719) — `privacidad.py`
> Los textos son un **borrador técnico**: debe revisarlos un abogado antes de publicarlos como definitivos.

- **Aviso público:** `/privacidad?empresa=pits` (y `/api/privacidad`). Cada empresa puede poner su responsable y correo en el panel → **Privacidad**.
- **Consentimiento:** el formulario de la página y el pedido de la tienda exigen marcar «Acepto…» (el servidor también lo exige). El chat agrega una línea de aviso cada vez que pide datos. En cada registro queda la fecha y la versión del aviso aceptado (`consentimiento_en`, `aviso_version`).
- **Plazos de conservación** (se pueden cambiar con `LIA_RET_<CLAVE>` o en `config.json` → `retencion`; mínimo 7 y máximo 3650 días): conversaciones 90 d · solicitudes cerradas 180 d · solicitudes abiertas 365 d · correo de cotizaciones 90 d · pedidos retirados 90 d · formulario de la página 365 d · frases no entendidas 90 d · búsquedas sin resultado 180 d.
- **Limpieza automática:** al iniciar y cada 6 horas se anonimiza o borra lo vencido (las ventas se conservan, sin nombre ni contacto). Queda registro en `privacidad_log` y se puede ejecutar a mano desde el panel.
- **Derechos de las personas:** en el panel (permiso `privacidad.gestionar`, rol cliente) se busca por correo o teléfono, se descarga una copia en JSON o se borran los datos. Queda auditado sin guardar el dato. Desde el chat, la persona escribe «borrar mis datos» o «privacidad».
- El administrador general no ve ni gestiona datos de las empresas.

## Búsquedas sin resultado (`faltantes.py`)
Cuando el chatbot no encuentra ningún producto, anota la frase (sin tildes, sin correos ni teléfonos) y cuántas veces se repitió. En el panel → **Chatbot** aparece «Lo que piden y no encuentran», de más a menos repetidas, con el botón «Ya resuelto» para quitar una frase. Úsalo para comprar productos o agregar sinónimos en `keywords.json`. Se borra solo a los 180 días.

## Atención en vivo: horario, copia al cerrar y «escribiendo…»
- **Horario de atención** (panel → Chatbot → Configuración del asistente): se eligen los días y las horas. Si está activado y el cliente pide una persona fuera de horario, el chat se lo dice («atendemos lunes a viernes de 09:00 a 18:00…») y deja la solicitud registrada. No bloquea nada: solo informa.
- **Copia por correo al cerrar:** al cerrar una solicitud del chat web, si el cliente dejó su correo se le envía la conversación y la solución. Es una casilla de la misma configuración (viene activada). Si el servidor no tiene correo configurado, queda anotado en el historial de la solicitud.
- **«Escribiendo…»:** el cliente ve «escribiendo…» junto al nombre de quien lo atiende, y el trabajador ve «El cliente está escribiendo…» bajo el chat. Se guarda solo en memoria y desaparece a los 6 segundos sin teclas.

## Categorías sugeridas y fotos en el tótem
- `python sugerir_categorias.py` muestra (sin cambiar nada) qué categoría recibiría cada producto que no tiene una, según palabras de su nombre (82 % del catálogo actual). Con `--aplicar` las guarda tras confirmar y queda auditado; no toca productos que ya tienen categoría propia (salvo `--todas`). Las reglas están al inicio del archivo y se pueden editar.
- El tótem muestra la foto real del producto (carpeta `img/productos`) y, si no hay foto o no carga, el ícono de siempre.
- El administrador general ya no tiene el selector «Empresa que estás viendo»: no ve la operación interna de las empresas.


## Avisos al cliente de la tienda web: correo con QR y recordatorio por SMS (`notificaciones.py`)
Qué recibe el cliente que compra en la tienda:
1. **Al lanzar el pedido:** correo con el detalle, el total y un **código QR** para retirarlo (si dejó correo).
2. **Cuando el equipo marca el pedido «listo»** (en el panel o con el asistente): SMS (si dejó celular) y correo.
3. **Si pasan N días sin retirarlo** (por defecto 2): un único recordatorio por SMS (por correo si no dejó celular).
4. **Si se cancela el pedido:** correo avisándolo.

El QR contiene el código del pedido (`PITS-123-ab12cd34`). En «Pedidos» el buscador entiende ese texto: un lector de QR o de código de barras
conectado al computador lo escribe solo, y el pedido aparece. Si el código no coincide, no aparece.

Todo se envía en segundo plano: si falla un aviso, la compra y el trabajo del equipo no se ven afectados. En «Pedidos → Tienda web → Avisos al cliente» se
activan/desactivan, se elige el número de días del recordatorio, se escribe el texto de retiro (dirección y horario) y se ve el registro de los últimos envíos
(con el destino enmascarado). El botón «Enviarme un correo de prueba» sirve para comprobar el correo del servidor.

**Correo** (el mismo del resto del sistema, en `/etc/lia.env`):
```
PITS_SMTP_USER=tucorreo@gmail.com
PITS_SMTP_PASS=contraseña-de-aplicacion-de-16-letras      # Gmail: Cuenta Google → Seguridad → Contraseñas de aplicaciones
```
**SMS** (opcional; necesita una cuenta de pago de Twilio u otro proveedor compatible; sin estas variables simplemente no se envían SMS y queda anotado):
```
LIA_SMS_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
LIA_SMS_TOKEN=el-token-de-twilio
LIA_SMS_DESDE=+1XXXXXXXXXX                                 # número o remitente aprobado en Twilio
```
Después de editar `/etc/lia.env`: `sudo systemctl restart lia`. Las claves nunca van en el código ni en la base de datos.
Los SMS son solo para celulares (+56 9…); un teléfono fijo se omite. Cada SMS tiene costo según tu proveedor: por eso solo se envían dos por pedido como máximo.
Privacidad: se avisa solo a quien aceptó el aviso al comprar; «borrar mis datos» elimina también el correo y el celular del pedido.
