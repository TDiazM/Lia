/*
 * Asistente de cotizaciones - widget incrustable.
 *
 * Uso (pegar antes de </body>):
 *   <script src="https://TU-SERVIDOR/widget.js" defer></script>
 *
 * Atributos opcionales en la etiqueta <script>:
 *   data-api="https://TU-SERVIDOR"   (por defecto, el mismo origen que widget.js)
 *   data-titulo="Asistente Pits"     (título del encabezado)
 *   data-color="#283627"             (color principal, formato hexadecimal)
 *   data-empresa="mi-tienda"          (código de la empresa en la plataforma; por defecto "pits").
 *                                     Si no pones título ni color, se usan los que la empresa configuró en su panel.
 *
 * Todo vive dentro de un Shadow DOM: no hereda ni rompe los estilos del sitio donde se incrusta.
 * API pública:  window.PitsChat.open(), window.PitsChat.send("texto")
 */
(function () {
  'use strict';
  if (window.PitsChat) return;

  var script = document.currentScript;
  var ds = (script && script.dataset) || {};

  function origenDeScript() {
    try {
      if (script && script.src) return new URL(script.src, location.href).origin;
    } catch (e) {}
    return '';
  }
  var API = (ds.api || origenDeScript() || (location.protocol === 'file:' ? 'http://localhost:8000' : '')).replace(/\/$/, '');
  var TITULO = (ds.titulo || 'Asistente de cotizaciones').slice(0, 40);
  var COLOR = /^#[0-9a-f]{3,8}$/i.test(ds.color || '') ? ds.color : '#283627';
  var ACENTO = '#C9796A';
  var EMPRESA = /^[a-z0-9_-]{1,40}$/.test(ds.empresa || '') ? ds.empresa : 'pits';
  var BIENVENIDA = '👋 ¡Hola! Dime qué producto buscas (ej: shampoo, cera, microfibra). Luego agrega opciones al carrito (letra o botón +) y pide tu cotización en PDF.';

  // Identificador de sesión: 128 bits aleatorios del navegador (crypto.getRandomValues). Es el "secreto" que permite
  // leer los mensajes de la atención en vivo, así que nunca se genera con Math.random.
  function nuevaSesion() {
    var c = window.crypto || window.msCrypto;
    if (!c || !c.getRandomValues) return 'w_sin_atencion_en_vivo';   // navegador sin crypto: el chat funciona, pero sin atención en vivo
    var b = new Uint8Array(16); c.getRandomValues(b);
    var h = ''; for (var i = 0; i < b.length; i++) h += ('0' + b[i].toString(16)).slice(-2);
    return 'w' + h;
  }
  var sessionId = null;
  try { sessionId = sessionStorage.getItem('pits_widget_session'); } catch (e) {}
  if (!sessionId || !/^w[0-9a-f]{32}$/.test(sessionId)) {     // los identificadores antiguos (Math.random) se reemplazan
    sessionId = nuevaSesion();
    try { sessionStorage.setItem('pits_widget_session', sessionId); } catch (e) {}
  }

  var CSS = [
    ':host{all:initial}',
    '*{box-sizing:border-box;font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}',
    '.burbuja{position:fixed;right:20px;bottom:20px;z-index:2147483000;width:60px;height:60px;border-radius:50%;border:0;cursor:pointer;background:' + COLOR + ';color:#fff;font-size:26px;box-shadow:0 6px 20px rgba(0,0,0,.28);display:flex;align-items:center;justify-content:center}',
    '.burbuja:hover{transform:scale(1.05)}',
    '.burbuja:focus-visible,.cerrar:focus-visible,.enviar:focus-visible,.chip:focus-visible,.mas:focus-visible,input:focus-visible{outline:3px solid ' + ACENTO + ';outline-offset:2px}',
    '.panel{position:fixed;right:20px;bottom:92px;z-index:2147483000;width:min(380px,calc(100vw - 24px));height:min(560px,calc(100vh - 116px));background:#fff;border-radius:16px;box-shadow:0 12px 40px rgba(0,0,0,.3);display:none;flex-direction:column;overflow:hidden;border:1px solid #e5e0cf}',
    '.panel.abierto{display:flex}',
    '.cab{background:' + COLOR + ';color:#fff;padding:12px 14px;display:flex;align-items:center;justify-content:space-between;gap:8px}',
    '.cab strong{font-size:15px}',
    '.estado{font-size:11px;opacity:.85;display:block;margin-top:2px}',
    '.cerrar{background:transparent;border:0;color:#fff;font-size:22px;cursor:pointer;line-height:1;padding:4px 8px;border-radius:8px}',
    '.msgs{flex:1;overflow-y:auto;padding:12px;background:#faf7ee;display:flex;flex-direction:column;gap:8px}',
    '.m{max-width:88%;padding:9px 12px;border-radius:14px;font-size:13.5px;line-height:1.45;word-wrap:break-word;overflow-wrap:anywhere}',
    '.bot{background:#fff;color:#1f2a1e;border:1px solid #ebdcb4;border-top-left-radius:4px;align-self:flex-start}',
    '.user{background:' + COLOR + ';color:#fff;border-top-right-radius:4px;align-self:flex-end}',
    '.persona{background:#eef6ea;color:#1f2a1e;border:1px solid #b9d3ae;border-top-left-radius:4px;align-self:flex-start}',
    '.persona b{display:block;font-size:11.5px;color:#3d5a33;margin-bottom:2px}',
    '.aviso-vivo{align-self:center;background:#fff3d6;color:#6a5316;border:1px solid #ebdcb4;border-radius:12px;padding:6px 10px;font-size:12px;text-align:center}',
    '.fila{display:flex;gap:8px;align-items:flex-start;margin:5px 0}',
    '.mas{flex:none;background:' + ACENTO + ';color:#fff;border:0;border-radius:8px;padding:4px 9px;font-size:12px;font-weight:600;cursor:pointer}',
    '.mas:hover{filter:brightness(.92)}',
    '.tarjs{display:flex;flex-direction:column;gap:8px;margin:8px 0 4px}',
    '.tarj{display:flex;gap:10px;align-items:center;background:#faf7ee;border:1px solid #ebdcb4;border-radius:12px;padding:8px 10px}',
    '.ico{flex:none;width:42px;height:42px;border-radius:10px;background:#e6f0e2;display:flex;align-items:center;justify-content:center;font-size:22px}',
    '.info{flex:1;min-width:0;display:flex;flex-direction:column;gap:2px}',
    '.info b{font-size:13px;font-weight:600;line-height:1.3}',
    '.info .sub{font-size:11.5px;color:#5c6b5a}',
    '.pre{font-weight:700;color:' + COLOR + ';font-size:13.5px}',
    '.stk{font-size:11.5px;font-weight:600;margin-left:6px}',
    '.stk.disponible{color:#2f7d4a}.stk.bajo{color:#b7791f}.stk.agotado{color:#b4413a}',
    '.agr{flex:none;background:' + ACENTO + ';color:#fff;border:0;border-radius:9px;padding:7px 10px;font-size:12px;font-weight:600;cursor:pointer}',
    '.agr:hover{filter:brightness(.92)}.agr:focus-visible{outline:3px solid ' + ACENTO + ';outline-offset:2px}',
    '.tambien{margin-top:6px;font-size:12px;color:#5c6b5a}',
    '.tambien .chip{margin:4px 4px 0 0}',
    '.pdf{display:inline-block;margin-top:8px;background:' + ACENTO + ';color:#fff;text-decoration:none;padding:7px 12px;border-radius:8px;font-weight:600;font-size:13px}',
    '.chips{display:flex;flex-wrap:wrap;gap:6px;padding:8px 12px 0;background:#faf7ee}',
    '.chip{border:1px solid #cde2c7;background:#fff;color:#283627;border-radius:999px;padding:4px 10px;font-size:12px;cursor:pointer}',
    '.chip.fuerte{background:' + ACENTO + ';border-color:' + ACENTO + ';color:#fff;font-weight:600}',
    '.form{display:flex;gap:8px;padding:10px 12px;background:#faf7ee;border-top:1px solid #ebdcb4}',
    '.form input{flex:1;border:1px solid #cdbf93;border-radius:10px;padding:9px 11px;font-size:14px;background:#fff;color:#1f2a1e;min-width:0}',
    '.enviar{border:0;background:' + COLOR + ';color:#fff;border-radius:10px;padding:0 14px;font-size:14px;font-weight:600;cursor:pointer}',
    '.enviar:disabled{opacity:.5;cursor:default}',
    '@media (prefers-reduced-motion:no-preference){.burbuja{transition:transform .15s}}'
  ].join('');

  var host = document.createElement('div');
  host.setAttribute('data-pits-chat', '');
  var root = host.attachShadow({ mode: 'open' });

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  var style = document.createElement('style');
  style.textContent = CSS;

  var burbuja = el('button', 'burbuja', '💬');
  burbuja.type = 'button';
  burbuja.setAttribute('aria-label', 'Abrir asistente de cotizaciones');
  burbuja.setAttribute('aria-expanded', 'false');

  var panel = el('div', 'panel');
  panel.setAttribute('role', 'dialog');
  panel.setAttribute('aria-label', TITULO);

  var cab = el('div', 'cab');
  var tit = el('div');
  tit.appendChild(el('strong', null, TITULO));
  var estado = el('span', 'estado', 'Conectando…');
  tit.appendChild(estado);
  var cerrar = el('button', 'cerrar', '×');
  cerrar.type = 'button';
  cerrar.setAttribute('aria-label', 'Cerrar asistente');
  cab.appendChild(tit);
  cab.appendChild(cerrar);

  var msgs = el('div', 'msgs');
  msgs.setAttribute('role', 'log');
  msgs.setAttribute('aria-live', 'polite');

  var chips = el('div', 'chips');
  [['shampoo', false], ['cera', false], ['microfibra', false], ['carrito', false], ['📄 Cotizar (PDF)', true], ['🙋 Hablar con una persona', false]].forEach(function (c) {
    var b = el('button', 'chip' + (c[1] ? ' fuerte' : ''), c[0]);
    b.type = 'button';
    b.addEventListener('click', function () { enviar(c[1] ? 'cotizar' : (c[0].indexOf('persona') > 0 ? 'quiero hablar con una persona' : c[0])); });
    chips.appendChild(b);
  });

  var form = el('form', 'form');
  var input = el('input');
  input.type = 'text';
  input.maxLength = 200;
  input.placeholder = 'Escribe un producto…';
  input.setAttribute('aria-label', 'Mensaje');
  input.autocomplete = 'off';
  var btn = el('button', 'enviar', 'Enviar');
  btn.type = 'submit';
  form.appendChild(input);
  form.appendChild(btn);

  // Personalización que la empresa define en su panel (solo si el sitio no fijó título o color a mano)
  fetch(API + '/api/chat/config?empresa=' + encodeURIComponent(EMPRESA)).then(function (r) { return r.ok ? r.json() : null; }).then(function (cfg) {
    if (!cfg) return;
    if (cfg.titulo && !ds.titulo) { var f = tit.querySelector('strong'); if (f) f.textContent = String(cfg.titulo).slice(0, 40); panel.setAttribute('aria-label', String(cfg.titulo).slice(0, 40)); }
    if (cfg.bienvenida) BIENVENIDA = String(cfg.bienvenida).slice(0, 300);
    if (/^#[0-9a-f]{3,8}$/i.test(cfg.color || '') && !ds.color) {
      var e = document.createElement('style');
      e.textContent = '.burbuja,.cab,.user,.enviar{background:' + cfg.color + '!important}';
      root.appendChild(e);
    }
  }).catch(function () {});

  panel.appendChild(cab);
  panel.appendChild(msgs);
  panel.appendChild(chips);
  panel.appendChild(form);
  root.appendChild(style);
  root.appendChild(burbuja);
  root.appendChild(panel);

  function bajar() { msgs.scrollTop = msgs.scrollHeight; }

  function burbujaUsuario(texto) {
    msgs.appendChild(el('div', 'm user', texto));
    bajar();
  }

  // Tarjeta de producto: ícono, nombre, precio, disponibilidad y botón para agregar a la cotización
  function dibujarTarjetas(lista) {
    var cont = el('div', 'tarjs');
    lista.forEach(function (p) {
      var t = el('div', 'tarj');
      t.appendChild(el('div', 'ico', p.icono || '📦'));
      var info = el('div', 'info');
      info.appendChild(el('b', null, p.nombre));
      var linea = el('div');
      linea.appendChild(el('span', 'pre', p.precio));
      if (p.stock_texto) linea.appendChild(el('span', 'stk ' + (p.disponibilidad || ''), p.stock_texto));
      info.appendChild(linea);
      var sub = [p.marca, p.categoria].filter(Boolean).join(' · ');
      if (sub) info.appendChild(el('span', 'sub', sub));
      t.appendChild(info);
      var b = el('button', 'agr', '+ Agregar'); b.type = 'button';
      b.setAttribute('aria-label', 'Agregar ' + p.nombre + ' a la cotización');
      b.addEventListener('click', function () { enviar(p.letra, p.nombre); });
      t.appendChild(b);
      cont.appendChild(t);
    });
    return cont;
  }

  // Convierte la respuesta del servidor en nodos DOM (sin innerHTML: el texto nunca se interpreta como HTML)
  function burbujaBot(texto, pdfUrl, extra) {
    var m = el('div', 'm bot');
    var tarjetas = extra && extra.productos && extra.productos.length ? extra.productos : null;
    var puestas = false;
    String(texto).split('\n').forEach(function (linea, i) {
      var op = linea.match(/^\[(\d+|[a-z])\]\s*(.*)$/);
      if (tarjetas && op) {             // las opciones [a] [b]… se dibujan como tarjetas de producto
        if (!puestas) { puestas = true; m.appendChild(dibujarTarjetas(tarjetas)); }
        return;
      }
      if (tarjetas && /^👉/.test(linea)) return;   // con tarjetas ya hay botón «Agregar»
      if (op) {
        var fila = el('div', 'fila');
        var mas = el('button', 'mas', '+ ' + op[1].toUpperCase());
        mas.type = 'button';
        mas.setAttribute('aria-label', 'Agregar opción ' + op[1].toUpperCase() + ' al carrito');
        mas.addEventListener('click', function () { enviar(op[1], op[2] || op[1]); });
        fila.appendChild(mas);
        fila.appendChild(el('span', null, op[2]));
        m.appendChild(fila);
      } else {
        if (i > 0 && m.lastChild && m.lastChild.className !== 'fila') m.appendChild(document.createElement('br'));
        m.appendChild(document.createTextNode(linea));
      }
    });
    if (extra && extra.sugerencias && extra.sugerencias.length) {
      var t = el('div', 'tambien', 'También te puede servir:');
      t.appendChild(document.createElement('br'));
      extra.sugerencias.forEach(function (sg) {
        var c = el('button', 'chip', sg); c.type = 'button';
        c.addEventListener('click', function () { enviar(sg); });
        t.appendChild(c);
      });
      m.appendChild(t);
    }
    if (pdfUrl) {
      m.appendChild(document.createElement('br'));
      var a = el('a', 'pdf', '📄 Descargar cotización PDF');
      a.href = API + pdfUrl;
      a.target = '_blank';
      a.rel = 'noopener';
      m.appendChild(a);
    }
    msgs.appendChild(m);
    bajar();
    return m;
  }

  function setEstado(texto) { estado.textContent = texto; }
  function estadoVivo() { setEstado(atiende ? 'Te atiende ' + atiende + (personaEscribe ? ' · escribiendo…' : '') : 'En línea'); }

  // ---- atención en vivo: cuando hay una solicitud abierta se consultan mensajes nuevos cada 3 segundos
  var sondeo = null, ultimoId = 0, atiende = '', sondeando = false, personaEscribe = false, ultimoAviso = 0;
  var CLAVE_VIVO = 'pits_vivo';
  function burbujaPersona(nombre, texto) {
    var m = el('div', 'm persona');
    m.appendChild(el('b', null, nombre || 'Equipo'));
    m.appendChild(document.createTextNode(String(texto)));          // texto plano: nunca HTML
    msgs.appendChild(m);
    bajar();
  }
  function detenerSondeo() {
    if (sondeo) { clearInterval(sondeo); sondeo = null; }
    atiende = '';
    try { sessionStorage.removeItem(CLAVE_VIVO); } catch (e) {}
  }
  function sondear() {
    if (sondeando || document.hidden) return;
    sondeando = true;
    fetch(API + '/api/chat/mensajes?empresa=' + encodeURIComponent(EMPRESA) + '&session_id=' + encodeURIComponent(sessionId) + '&desde=' + ultimoId, { cache: 'no-store' })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (d) {
        (d.mensajes || []).forEach(function (m) {
          if (m.id > ultimoId) ultimoId = m.id;
          if (m.autor === 'trabajador') burbujaPersona(m.nombre, m.texto);
          else msgs.appendChild(el('div', 'aviso-vivo', m.texto));
        });
        if ((d.mensajes || []).length) { abrir(); bajar(); }
        personaEscribe = !!d.escribiendo;
        if (d.atiende) { atiende = d.atiende; estadoVivo(); }
        if (!d.abierta) { detenerSondeo(); setEstado('En línea'); }
      })
      .catch(function () { /* sin conexión o límite de frecuencia: se reintenta en el próximo ciclo */ })
      .then(function () { sondeando = false; });
  }
  function iniciarSondeo() {
    if (sondeo || !/^w[0-9a-f]{32}$/.test(sessionId)) return;
    try { sessionStorage.setItem(CLAVE_VIVO, '1'); } catch (e) {}
    sondeo = setInterval(sondear, 3000);
    sondear();
  }
  document.addEventListener('visibilitychange', function () { if (!document.hidden && sondeo) sondear(); });
  // el cliente está escribiendo: se avisa a la persona que lo atiende (como máximo cada 2,5 s)
  input.addEventListener('input', function () {
    if (!sondeo || !atiende || !input.value) return;
    var t = Date.now(); if (t - ultimoAviso < 2500) return; ultimoAviso = t;
    fetch(API + '/api/chat/escribiendo', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ empresa: EMPRESA, session_id: sessionId }) }).catch(function () {});
  });

  var enviando = false;
  function enviar(texto, etiqueta) {
    texto = String(texto || '').trim();
    if (!texto || enviando) return Promise.resolve();
    enviando = true;
    btn.disabled = true;
    abrir();
    burbujaUsuario(etiqueta ? String(etiqueta) : texto);   // se muestra el nombre del producto; al servidor va la letra
    var espera = burbujaBot('Escribiendo…');
    return fetch(API + '/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mensaje: texto, session_id: sessionId, empresa: EMPRESA })
    })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (d) {
        espera.remove();
        if (d.respuesta) burbujaBot(d.respuesta, d.pdf, d);       // con una persona atendiendo, el bot no responde
        setEstado(d.atencion && d.atencion.atiende ? 'Te atiende ' + d.atencion.atiende : 'En línea');
        if (d.atencion && d.atencion.abierta) iniciarSondeo();
        try { window.dispatchEvent(new CustomEvent('pitschat:respuesta')); } catch (e) {}   // la tienda actualiza su carrito
      })
      .catch(function () {
        espera.remove();
        burbujaBot('No pude conectar con el asistente. Intenta de nuevo en unos minutos.');
        setEstado('Sin conexión');
      })
      .then(function () { enviando = false; btn.disabled = false; });
  }

  var saludado = false;
  function abrir() {
    panel.classList.add('abierto');
    burbuja.setAttribute('aria-expanded', 'true');
    if (!saludado) {
      saludado = true;
      burbujaBot(BIENVENIDA);
      // El chequeo inicial solo informa mientras el estado siga en 'Conectando…' (un chat fallido o exitoso manda)
      var soloSiPendiente = function (t) { if (estado.textContent === 'Conectando…') setEstado(t); };
      fetch(API + '/api/health').then(function (r) { soloSiPendiente(r.ok ? 'En línea' : 'Sin conexión'); }).catch(function () { soloSiPendiente('Sin conexión'); });
    }
    setTimeout(function () { input.focus(); }, 0);
  }
  function cerrarPanel() {
    panel.classList.remove('abierto');
    burbuja.setAttribute('aria-expanded', 'false');
    burbuja.focus();
  }

  burbuja.addEventListener('click', function () { panel.classList.contains('abierto') ? cerrarPanel() : abrir(); });
  cerrar.addEventListener('click', cerrarPanel);
  panel.addEventListener('keydown', function (e) { if (e.key === 'Escape') cerrarPanel(); });
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var t = input.value;
    input.value = '';
    enviar(t);
  });

  try { if (sessionStorage.getItem(CLAVE_VIVO) === '1') iniciarSondeo(); } catch (e) {}   // recarga de página con atención abierta

  window.PitsChat = { open: abrir, close: cerrarPanel, send: enviar };

  function montar() { document.body.appendChild(host); }
  if (document.body) montar(); else document.addEventListener('DOMContentLoaded', montar);
})();
