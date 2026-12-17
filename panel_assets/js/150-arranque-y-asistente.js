'use strict';
// Panel de gestión · arranque y asistente
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ navegación y arranque
var VISTAS = { inicio: vInicio, catalogo: vCatalogo, inventario: vInventario, compras: vCompras, ventas: vVentas, pedidos: vPedidos, contacto: vContacto, canales: vCanales, caja: vCaja, chatbot: vChatbot, flujo: vFlujo, seguimiento: vSeguimiento, reportes: vReportes, clientes: vClientes, usuarios: vUsuarios, privacidad: vPrivacidad, configuracion: vConfiguracion };
function cargar() {
  var mi = ++seq; $vista.innerHTML = '<div class="vacio">Cargando…</div>'; refrescarAlertas(); refrescarPedidosResumen(); refrescarAvisos();
  Promise.resolve().then(function () { return VISTAS[seccion](); }).then(function (html) {
    if (mi !== seq) return; $vista.innerHTML = html; window.scrollTo(0, 0); prepararFechas($vista);
  }, function (e) { if (mi === seq) $vista.innerHTML = e.status === 403 ? '<div class="aviso"><b>Sin permiso.</b> ' + esc(e.message) + '</div>' : '<div class="aviso"><b>No se pudo cargar.</b> ' + esc(e.message) + '</div>'; });
}
function irA(id) {
  if (!ctx.secciones.some(function (s) { return s.id === id; })) id = 'inicio';
  seccion = id; try { history.replaceState(null, '', '#' + id); } catch (e) { }
  pintarMenu(); cargar();
}
var alertasN = 0;
function refrescarAlertas() {      // número de productos agotados o con stock bajo, visible en el menú
  if (!ctx || !tiene('inventario.ver')) return;
  get('/inventario/alertas').then(function (a) { var n = a.agotados.length + a.bajos.length; if (n !== alertasN) { alertasN = n; pintarMenu(); } }, function () { });
}
function pintarMenu() {
  $('menu').innerHTML = ctx.secciones.map(function (s) { return '<button data-s="' + esc(s.id) + '"' + (s.id === seccion ? ' aria-current="page"' : '') + '>' + esc(s.etiqueta) + (s.id === 'inventario' && alertasN ? '<span class="nb" title="Productos agotados o con stock bajo">' + alertasN + '</span>' : '') + (s.id === 'flujo' && avisosAt.para_mi ? '<span class="nb" title="Solicitudes que esperan tu atención">' + avisosAt.para_mi + '</span>' : '') + (s.id === 'pedidos' && pedResumen.pendientes ? '<span class="nb" title="Pedidos esperando al equipo">' + pedResumen.pendientes + '</span>' : '') + '</button>'; }).join('');
  Array.prototype.forEach.call($('menu').querySelectorAll('button'), function (b) { b.addEventListener('click', function () { irA(b.getAttribute('data-s')); }); });
}
function pintarEncabezado() {
  var admin = ctx.usuario.rol === 'admin';
  var nombre = ctx.empresa.nombre;
  if (admin && empAdmin && ctx.empresas) { var e = ctx.empresas.filter(function (x) { return String(x.id) === String(empAdmin); })[0]; if (e) nombre = e.nombre; }
  $('emp-nombre').textContent = nombre;
  var h = '';
  // El administrador general no elige empresa aquí: no ve la operación interna de los clientes (privacidad).
  MenuCuenta.montar($('cuenta'), { nombre: ctx.usuario.nombre || ctx.usuario.usuario, cargo: ctx.usuario.rol_etiqueta, onClave: formClave });
  $('acciones').innerHTML = h;
  var en = ['<a href="/chatbot">Chatbot de demostración</a>'];
  $('enlaces').innerHTML = en.join('');
}
function formClave(forzado) {
  var m = modal(forzado === true ? 'Define tu contraseña' : 'Cambiar contraseña', (forzado === true ? '<div class="nota">Ingresaste con una contraseña temporal. Debes definir una nueva para continuar.</div>' : '') +
    '<form class="form"><label>Contraseña actual<input type="password" id="ca" autocomplete="current-password" required></label><label>Contraseña nueva (mínimo 10 caracteres)<input type="password" id="cn" autocomplete="new-password" minlength="10" required></label><div id="cm"></div>' +
    '<div class="row"><button class="btn" type="submit">Guardar</button>' + (forzado === true ? '' : '<button class="btn sec" type="button" id="cc">Cancelar</button>') + '</div></form>');
  var cc = m.querySelector('#cc'); if (cc) cc.addEventListener('click', m.cerrar);
  m.querySelector('form').addEventListener('submit', function (e) {
    e.preventDefault();
    fetch('/api/auth/cambiar-clave', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ clave_actual: m.querySelector('#ca').value, clave_nueva: m.querySelector('#cn').value }) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(typeof j.detail === 'string' ? j.detail : 'No se pudo cambiar la contraseña'); }); })
      .then(function () { m.cerrar(); toast('Contraseña cambiada'); if (forzado === true) iniciar(); }, function (er) { m.querySelector('#cm').innerHTML = '<div class="aviso">' + esc(er.message) + '</div>'; });
  });
}
function iniciar() {
  fetch(API + '/contexto', { credentials: 'same-origin' }).then(function (r) { if (r.status === 401) { irALogin(); throw new Error('login'); } return r.json(); }).then(function (c) {
    ctx = c;
    if (c.debe_cambiar_clave) { $vista.innerHTML = '<div class="nota">Define una contraseña nueva para continuar.</div>'; $('menu').innerHTML = ''; formClave(true); return; }
    var h = (location.hash || '').slice(1);
    if (!h) { try { h = (sessionStorage.getItem('lia_volver_hash') || '').slice(1); sessionStorage.removeItem('lia_volver_hash'); } catch (e) { } }
    var partes = h.split('/'); h = partes[0];            // enlaces de los correos: #seguimiento/N abre esa solicitud
    if (VISTAS[h] && c.secciones.some(function (s) { return s.id === h; })) seccion = h;
    pintarEncabezado(); pintarMenu(); cargar(); montarAsistente();
    if (h === 'seguimiento' && /^\d{1,12}$/.test(partes[1] || '') && seccion === 'seguimiento') setTimeout(function () { detalleDerivacion(partes[1]); }, 400);
  }, function (e) { if (e.message !== 'login') $vista.innerHTML = '<div class="aviso">No pudimos conectar con el servidor.</div>'; });
}
// ------------------------------------------------------------ asistente interno (chat solo para el personal)
var asisListo = false;
function montarAsistente() {
  if (asisListo || !ctx || !ctx.empresa || !ctx.empresa.id || ctx.usuario.rol === 'admin') return;
  asisListo = true;
  var btn = document.createElement('button'); btn.type = 'button'; btn.className = 'asis-btn'; btn.textContent = '💬 Asistente'; btn.setAttribute('aria-expanded', 'false'); btn.setAttribute('aria-controls', 'asis');
  var p = document.createElement('div'); p.className = 'asis'; p.id = 'asis'; p.setAttribute('role', 'dialog'); p.setAttribute('aria-label', 'Asistente interno');
  p.innerHTML = '<div class="asis-cab"><div><b>Asistente interno</b><small>Solo para el equipo · pide confirmación antes de cambiar algo</small></div><div><button type="button" class="asis-lim" aria-label="Borrar la conversación">Limpiar</button><button type="button" class="asis-x" aria-label="Cerrar el asistente">×</button></div></div>' +
    '<div class="asis-msgs" id="asis-msgs" aria-live="polite"></div>' +
    '<form class="asis-form"><input id="asis-in" type="text" maxlength="300" autocomplete="off" placeholder="Escribe tu consulta…" aria-label="Mensaje para el asistente"><button class="asis-env" type="submit">Enviar</button></form>';
  document.body.appendChild(btn); document.body.appendChild(p);
  var msgs = p.querySelector('#asis-msgs'), inp = p.querySelector('#asis-in'), env = p.querySelector('.asis-env'), ocupado = false, saludado = false;
  function bajar() { msgs.scrollTop = msgs.scrollHeight; }
  var CLAVE = 'lia_asistente_' + (ctx.usuario.id || '0'), hist = [];
  function guardar() { try { sessionStorage.setItem(CLAVE, JSON.stringify(hist.slice(-40))); } catch (e) { } }
  function burbuja(clase, texto, noGuardar) { var d = document.createElement('div'); d.className = 'asis-m ' + clase; d.innerHTML = esc(texto).replace(/\n/g, '<br>'); msgs.appendChild(d); bajar(); if (!noGuardar && texto !== 'Escribiendo…') { hist.push({ c: clase, t: texto }); guardar(); } return d; }
  try { hist = JSON.parse(sessionStorage.getItem(CLAVE) || '[]') || []; } catch (e) { hist = []; }
  var previo = hist.slice(); hist = [];
  previo.forEach(function (x) { if (x && (x.c === 'bot' || x.c === 'user') && typeof x.t === 'string') burbuja(x.c, x.t); });
  if (hist.length) saludado = true;
  function fila(d) { var f = document.createElement('div'); f.className = 'asis-fila'; d.appendChild(f); return f; }
  var avisosEl = null, avisosTs = 0;
  function pintarAvisos(cont, avisos) {
    cont.innerHTML = '';
    avisos.forEach(function (a) {
      var x = document.createElement('div'); x.className = 'asis-av'; x.innerHTML = esc(a.texto);
      if (a.boton) { var fb = fila(x), bb = document.createElement('button'); bb.type = 'button'; bb.className = 'asis-op'; bb.textContent = a.boton.etiqueta;
        bb.addEventListener('click', function () { if (a.boton.ir) { irA(a.boton.ir.seccion); if (window.innerWidth <= 600) cerrar(); } else enviar(a.boton.mensaje, a.boton.etiqueta); }); fb.appendChild(bb); }
      cont.appendChild(x);
    });
    cont.setAttribute('aria-label', 'Avisos de hoy');
  }
  function refrescarAvisosChat() {     // los avisos del saludo se vuelven a calcular para que nunca muestren datos viejos
    if (!avisosEl || !avisosEl.isConnected) return;
    api('POST', '/asistente', { mensaje: 'hola' }).then(function (r) { if (avisosEl && avisosEl.isConnected) { pintarAvisos(avisosEl, r.avisos || []); avisosTs = Date.now(); } }, function () { });
  }
  function pintar(r) {
    var d = burbuja('bot', r.respuesta);
    if (r.avisos && r.avisos.length) { var cav = document.createElement('div'); d.appendChild(cav); pintarAvisos(cav, r.avisos); avisosEl = cav; avisosTs = Date.now(); }
    (r.tarjetas || []).forEach(function (t) {
      var x = document.createElement('div'); x.className = 'asis-t'; x.innerHTML = '<b>' + esc(t.nombre) + '</b><span>' + esc(t.detalle || '') + '</span>'; d.appendChild(x);
      if (t.id && t.acciones && t.acciones.length) {
        var fa = fila(x), mini = document.createElement('form'); mini.className = 'asis-mini'; mini.hidden = true; x.appendChild(mini);
        t.acciones.forEach(function (a) {
          var b = document.createElement('button'); b.type = 'button'; b.className = 'asis-op'; b.textContent = a.etiqueta; b.setAttribute('aria-label', a.etiqueta + ' ' + t.nombre);
          b.addEventListener('click', function () { formularioAccion(mini, a.tipo, t); }); fa.appendChild(b);
        });
      }
    });
    if (r.ir && ctx.secciones.some(function (x) { return x.id === r.ir.seccion; })) { var fi = fila(d), bi = document.createElement('button'); bi.type = 'button'; bi.className = 'asis-si'; bi.textContent = r.ir.etiqueta; bi.addEventListener('click', function () { irA(r.ir.seccion); if (window.innerWidth <= 600) cerrar(); }); fi.appendChild(bi); }
    if (r.descargas && r.descargas.length) {        // botones para bajar archivos (por ahora, el cierre de caja); solo rutas conocidas del panel
      var fd = fila(d);
      r.descargas.forEach(function (x) {
        if (!x || !/^\/caja\/\d+\/exportar$/.test(String(x.ruta || ''))) return;
        var b = document.createElement('button'); b.type = 'button'; b.className = 'asis-op'; b.textContent = '⬇ ' + x.etiqueta;
        b.setAttribute('aria-label', 'Descargar ' + x.etiqueta);
        b.addEventListener('click', function () { descargar(x.ruta, x.params || {}); }); fd.appendChild(b);
      });
    }
    if (r.opciones && r.opciones.length) { var f = fila(d); r.opciones.forEach(function (o) { var b = document.createElement('button'); b.type = 'button'; b.className = 'asis-op'; b.textContent = o.texto; b.addEventListener('click', function () { enviar(o.mensaje, o.etiqueta || o.texto); }); f.appendChild(b); }); }
    if (r.confirmar) {
      var f2 = fila(d), si = document.createElement('button'), no = document.createElement('button');
      si.type = no.type = 'button'; si.className = 'asis-si'; no.className = 'asis-no'; si.textContent = 'Sí, confirmar'; no.textContent = 'Cancelar';
      function decidir(ok) { si.disabled = no.disabled = true; confirmar(r.confirmar.token, ok); }
      si.addEventListener('click', function () { decidir(true); }); no.addEventListener('click', function () { decidir(false); });
      f2.appendChild(si); f2.appendChild(no);
    }
    if (r.sugerencias && r.sugerencias.length) { var f3 = fila(d); r.sugerencias.forEach(function (t) { var b = document.createElement('button'); b.type = 'button'; b.className = 'asis-sg'; b.textContent = t; b.addEventListener('click', function () { enviar(t); }); f3.appendChild(b); }); }
    bajar();
  }
  function formularioAccion(mini, tipo, t) {
    var pide = { entrada: 'Unidades a sumar', ajuste: 'Stock real contado', venta: 'Unidades a vender' }[tipo];
    mini.hidden = false;
    mini.innerHTML = '<input type="number" min="' + (tipo === 'ajuste' ? 0 : 1) + '" max="99999" inputmode="numeric" required aria-label="' + pide + '" placeholder="' + (tipo === 'ajuste' ? 'Stock real' : 'Cantidad') + '">' +
      (tipo === 'venta' ? '<select aria-label="Método de pago"><option value="efectivo">Efectivo</option><option value="debito">Débito</option><option value="credito">Crédito</option><option value="transferencia">Transferencia</option></select>' : '') +
      '<button type="submit" class="asis-si">Preparar</button>';
    var n = mini.querySelector('input'); n.focus();
    mini.onsubmit = function (e) {
      e.preventDefault(); var v = parseInt(n.value, 10); if (isNaN(v)) return;
      var pago = mini.querySelector('select') ? mini.querySelector('select').value : '';
      mini.hidden = true;
      if (tipo === 'entrada') enviar('agrega ' + v + ' de #' + t.id, 'Sumar ' + v + ' a ' + t.nombre);
      else if (tipo === 'ajuste') enviar('ajusta el stock de #' + t.id + ' a ' + v, 'Ajustar ' + t.nombre + ' a ' + v);
      else enviar('vende ' + v + ' de #' + t.id + ' en ' + pago, 'Vender ' + v + ' de ' + t.nombre);
    };
  }
  function terminar() { ocupado = false; env.disabled = false; }
  function enviar(mensaje, etiqueta) {
    mensaje = String(mensaje || '').trim(); if (!mensaje || ocupado) return;
    ocupado = true; env.disabled = true; burbuja('user', etiqueta || mensaje);
    var espera = burbuja('bot', 'Escribiendo…');
    api('POST', '/asistente', { mensaje: mensaje }).then(function (r) { espera.remove(); pintar(r); terminar(); }, function (e) { espera.remove(); burbuja('bot', 'No pude responder: ' + e.message); terminar(); });
  }
  function confirmar(token, ok) {
    ocupado = true; env.disabled = true;
    api('POST', '/asistente/confirmar', { token: token, aceptar: ok }).then(function (r) {
      pintar(r); terminar();
      if (ok && /^(Hecho|Venta N|Caja )/.test(r.respuesta)) { refrescarAlertas(); refrescarAvisosChat(); if (['inicio', 'inventario', 'ventas', 'caja', 'catalogo'].indexOf(seccion) >= 0) cargar(); }
    }, function (e) { burbuja('bot', 'No pude hacerlo: ' + e.message); terminar(); });
  }
  function saludar() {
    if (saludado) return;
    saludado = true; ocupado = true;
    api('POST', '/asistente', { mensaje: 'hola' }).then(function (r) { pintar(r); terminar(); }, function () { burbuja('bot', 'Hola, escríbeme tu consulta.'); terminar(); });
  }
  function limpiar() { msgs.innerHTML = ''; hist = []; try { sessionStorage.removeItem(CLAVE); } catch (e) { } saludado = false; saludar(); inp.focus(); }
  function abrir() {
    p.classList.add('abierto'); btn.style.display = 'none'; btn.setAttribute('aria-expanded', 'true');
    saludar();
    if (avisosEl && Date.now() - avisosTs > 15000) refrescarAvisosChat();
    setTimeout(function () { inp.focus(); }, 0);
  }
  function cerrar() { p.classList.remove('abierto'); btn.style.display = ''; btn.setAttribute('aria-expanded', 'false'); btn.focus(); }
  btn.addEventListener('click', abrir);
  p.querySelector('.asis-x').addEventListener('click', cerrar);
  p.querySelector('.asis-lim').addEventListener('click', function () { if (!ocupado) limpiar(); });
  p.addEventListener('keydown', function (e) { if (e.key === 'Escape') cerrar(); });
  p.querySelector('form').addEventListener('submit', function (e) { e.preventDefault(); var t = inp.value; inp.value = ''; enviar(t); });
}
