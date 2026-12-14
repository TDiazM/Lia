# Propuestas: pago en línea y chatbot con IA

> **Estado: solo propuesta.** No se implementó nada de esto. Sirve para decidir con información. Las tarifas cambian: antes de contratar, pide la cotización vigente a cada proveedor.
> Reglas que se respetan en ambos casos: sin WhatsApp, sin eliminar funciones ni datos, sin dependencias nuevas salvo que el proveedor lo exija (y entonces se avisa), cada empresa solo ve lo suyo, y ninguna clave va escrita en el código (van en `/etc/lia.env`).

---

## 1. Pago en línea (Webpay y Mercado Pago)

### Qué resuelve
Hoy el cliente arma su pedido en la tienda o en el tótem y paga al retirar. Con pago en línea podría pagar antes, y la tienda sabría que el pedido es firme.

### Cómo se vería (en palabras simples)
1. El cliente arma el carrito y toca **«Pagar»**.
2. Lia revisa precio y stock en su base de datos y **reserva** las unidades por unos 15 minutos.
3. Lia lo lleva a la página segura de Webpay o de Mercado Pago. **Los datos de la tarjeta nunca pasan por Lia**: eso reduce mucho el riesgo y la responsabilidad legal.
4. El proveedor avisa a Lia que el pago salió bien (confirmación servidor a servidor, no solo la pantalla del cliente).
5. Recién ahí el pedido pasa a «pagado», se descuenta el stock y aparece en Pedidos. Si el pago falla o se vence, las unidades se liberan solas.

### Comparación de los dos proveedores

| | **Webpay Plus (Transbank)** | **Mercado Pago (Checkout Pro)** |
|---|---|---|
| Confianza del cliente chileno | La más conocida: tarjetas, débito, prepago | Muy conocida; permite pagar con saldo de Mercado Pago |
| Costo | Comisión por venta, sin mensualidad fija. Rango típico publicado: unos 1,3 %–1,8 % débito y 2,95 %–3,5 % crédito (+ IVA); depende del banco y de lo que negocies | Su página muestra 2,59 % + IVA (tasa general 3,19 % + IVA) con abono según plazo elegido |
| Abono del dinero | 24 h hábiles débito, 48 h crédito | Según el plazo que elijas (más rápido = más comisión) |
| Para empezar | Hay que contratar con Transbank o un banco y pasar su validación de la integración (días a semanas) | Se abre cuenta y se prueba con claves de prueba el mismo día |
| Esfuerzo de desarrollo estimado | Medio: flujo con redirección y confirmación, más reembolsos | Bajo-medio: crear la «preferencia» de pago y recibir el aviso (webhook) |
| Ideal para | Cuando el negocio ya tiene o puede obtener contrato Transbank | Para partir rápido y probar si los clientes pagan en línea |

**Recomendación:** construir una pequeña capa `pagos.py` que habla con «un proveedor» de forma genérica, y conectar **primero Mercado Pago** (se puede probar sin contrato) y **después Webpay** si el negocio lo contrata. Así el resto de Lia no cambia cuando se agregue el segundo.

### Qué habría que construir
- **Base de datos:** estado del pedido (pendiente de pago, pagado, vencido, reembolsado), identificador del pago del proveedor y reserva de stock con vencimiento. Migración con respaldo previo, como en las etapas anteriores.
- **Rutas:** crear el pago, recibir la confirmación del proveedor (verificando su firma, y consultándole directamente el estado antes de creer el aviso), y pantalla de «gracias / falló».
- **Seguridad:** claves del proveedor solo en variables de entorno; la confirmación debe ser **idempotente** (si llega dos veces no descuenta dos veces); el monto se calcula siempre en el servidor, nunca viene del navegador; límite de intentos por IP; registro de auditoría de cada cobro y reembolso.
- **Panel:** el vendedor ve si el pedido está pagado, y puede pedir reembolso (permiso propio, con registro).
- **Pruebas:** con las claves de prueba de cada proveedor y un simulador de confirmaciones (pago duplicado, vencido, monto distinto, firma falsa).
- **Datos que ve el administrador general de Lia:** ninguno del contenido de los pedidos de las empresas (se mantiene la privacidad).

### Qué decisiones necesito de ti
1. ¿Se parte por Mercado Pago, por Webpay o por ambos?
2. ¿Quién es la persona/empresa que contrata (la comisión y el IVA los asume el negocio)?
3. ¿Cuánto tiempo se reserva el stock mientras se paga (propuesta: 15 min)?
4. ¿Se permite el pago en línea en el tótem o solo en la tienda web? (propuesta: solo tienda web al inicio).
5. Política de reembolso y de pedidos no retirados.

### Etapas y tiempo estimado (referencial)
1. Capa de pagos + Mercado Pago en modo prueba — 2 a 3 días de trabajo.
2. Reserva de stock con vencimiento y panel — 1 a 2 días.
3. Pruebas de errores y revisión de seguridad — 1 día.
4. Pasar a producción con claves reales y una venta de prueba — medio día.
5. Webpay Plus (después de tener contrato) — 2 a 3 días.

### Riesgos
- Cobros duplicados o pedidos «pagados» sin stock → se evita con reserva, idempotencia y consulta directa al proveedor.
- Cambios de tarifas o de condiciones → revisar contrato cada año.
- Obligaciones tributarias (boleta/factura electrónica por ventas en línea): **hay que confirmarlas con el contador**; esta propuesta no las cubre.

---

## 2. Chatbot con IA (precios y stock solo desde la base de datos)

### Idea central
Hoy el chatbot entiende texto con reglas y busca en la base. Eso es **exacto pero rígido** (si el cliente escribe algo inesperado, no entiende). Un modelo de IA entiende mejor lo que la persona quiere decir, **pero puede inventar**. Por eso la propuesta es:

> **La IA entiende y redacta. La base de datos decide los hechos.**

Cualquier precio, stock, nombre de producto o total que vea el cliente sale de la base de datos de la empresa, nunca de la «memoria» del modelo.

### Cómo funcionaría
1. El cliente escribe: *«necesito algo para sacar la grasa del motor y un paño»*.
2. Lia manda el mensaje a la IA junto con **herramientas** que ella puede pedir (la IA no accede a la base directamente):
   - `buscar_productos(texto)` → Lia busca en el catálogo de **esa empresa** y devuelve productos reales con precio y stock.
   - `agregar_al_carrito(producto_id, cantidad)` → Lia valida y agrega.
   - `generar_cotizacion()` / `pedir_persona()` → usan lo que ya existe hoy.
3. La IA decide qué herramienta usar y escribe una respuesta amable.
4. **Antes de mostrar la respuesta**, Lia la revisa: cualquier monto o cantidad que aparezca debe coincidir con los datos que entregaron las herramientas. Si algo no coincide, se descarta y se responde con el chatbot actual (que es exacto).

### Medidas de seguridad y calidad
- **Sin inventos:** la IA no recibe el catálogo completo ni puede escribir precios; solo recibe resultados de búsqueda y las tarjetas de producto las pinta Lia desde la base (como ya se hace hoy).
- **Alcance limitado:** solo habla de productos, cotizaciones y pedidos de esa empresa; lo demás se responde «eso no lo tengo» y se ofrece una persona, igual que ahora.
- **Instrucciones maliciosas:** el texto del cliente se trata como dato, no como orden; la IA no tiene herramientas que borren o cambien datos ni acceso a otras empresas.
- **Respaldo:** si la IA falla, tarda o se supera el presupuesto, se usa automáticamente el chatbot actual. El cliente no nota la caída.
- **Límites de gasto:** tope mensual por empresa (se corta solo al llegar) y límites de mensajes por sesión/IP (ya existen).
- **Privacidad:** lo que el cliente escribe viaja al proveedor de IA. Hay que avisarlo en el chat (se alinea con la Etapa 6: aviso de privacidad y consentimiento) y no enviar nombre, teléfono ni correo del cliente a la IA.
- **Medición:** registrar (sin datos personales) cuántas respuestas fueron descartadas por no coincidir con la base, para saber si funciona bien.

### Costo estimado
Precios publicados por Anthropic (por millón de tokens; un token es más o menos media palabra): Claude Haiku 5.5, **US$ 0,10 de entrada y US$ 0,50 de salida** (hasta 100 mil tokens por consulta); Claude Sonnet 5.5, **US$ 2 y US$ 10**.

Supuesto de ejemplo: 1.000 conversaciones al mes, 8 mensajes cada una, unos 3.000 tokens de entrada y 200 de salida por mensaje (instrucciones + resultados de búsqueda).

| Modelo | Entrada (24 M tokens) | Salida (1,6 M tokens) | Total aprox. al mes |
|---|---|---|---|
| Haiku 5.5 | US$ 2,4 | US$ 0,8 | **≈ US$ 3** |
| Sonnet 5.5 | US$ 48 | US$ 16 | **≈ US$ 64** |

Con «caché» de instrucciones repetidas el costo baja todavía más. Son estimaciones: el gasto real depende del largo de las conversaciones. **Recomendación:** empezar con Haiku 5.5 y pasar a Sonnet solo si las pruebas muestran que entiende peor de lo necesario.

### Qué habría que construir
- Módulo `ia.py` que llama al proveedor (clave en `/etc/lia.env`, nunca en el código), define las herramientas y valida la respuesta.
- Interruptor por empresa en Configuración (apagado por defecto) y tope de gasto mensual.
- Registro de uso (cuántos mensajes, cuántos descartados, costo estimado) visible para el administrador de la empresa; el administrador general ve solo totales de uso, no conversaciones.
- Pruebas con un «modelo falso» que simula respuestas buenas, con precios inventados, con intentos de manipulación y con caídas.

### Etapas y tiempo estimado (referencial)
1. Herramientas y validación con modelo falso (sin gastar) — 2 a 3 días.
2. Conexión real con Haiku 5.5 en una empresa de prueba — 1 día.
3. Registro de uso, tope de gasto y panel — 1 a 2 días.
4. Prueba con conversaciones reales (con consentimiento) y ajustes — 1 semana de observación.

### Decisiones que necesito de ti
1. ¿Se acepta enviar el texto que escribe el cliente a un proveedor externo de IA (con aviso de privacidad)?
2. Tope mensual de gasto por empresa (propuesta: US$ 10 al inicio).
3. ¿Se activa para todos los clientes de Lia o solo para quien lo contrate (módulo aparte)?

---

## Fuentes consultadas (diciembre 2026)
- Comparativa de comisiones y plazos de Webpay: guiadesoftware.com/blog/mejor-pasarela-pago-chile
- Comparador de botones de pago bancarios: tasas.cl/boton-de-pago
- Mercado Pago Chile, Checkout Pro: mercadopago.cl/herramientas-para-vender/check-out
- Precios de Claude Haiku 5.5 y Sonnet 5.5: platform.claude.com/docs/en/about-claude/pricing (y notas de lanzamiento de octubre de 2026)
