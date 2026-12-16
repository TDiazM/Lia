'use strict';
// Panel de gestión · base
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

var API = '/api/panel';
var ctx = null, seccion = 'inicio', empAdmin = null, seq = 0;
var $vista = document.getElementById('vista');
var ESTADO_DER = { pendiente: 'Pendiente', en_atencion: 'En atención', contactada: 'Contactada', cerrada: 'Cerrada' };
var CANAL = { web: 'Chatbot web', totem: 'Tótem' };
var MOD_NOMBRE = { erp: 'ERP con chatbot', chatbot: 'Chatbot independiente', flujo: 'Módulo de flujo', ventas: 'Sistema de ventas' };
var METODOS = { efectivo: 'Efectivo', debito: 'Débito', credito: 'Crédito', transferencia: 'Transferencia', otro: 'Otro' };
var TIPO_MOV = { entrada: 'Entrada', salida: 'Salida', ajuste: 'Ajuste', venta: 'Venta', anulacion: 'Anulación de venta' };

// ------------------------------------------------------------ utilidades
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
function clp(n) { return '$' + Number(n || 0).toLocaleString('es-CL'); }
function num(n) { return Number(n || 0).toLocaleString('es-CL'); }
function fecha(iso) {
  if (!iso) return '—';
  var m = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/.exec(iso);
  return m ? m[3] + '/' + m[2] + '/' + m[1] + (m[4] ? ' ' + m[4] + ':' + m[5] : '') : esc(iso);
}
function tiene(p) { return ctx && ctx.permisos.indexOf(p) >= 0; }
function $(id) { return document.getElementById(id); }
function kpi(l, n, s, alerta) { return '<div class="card kpi' + (alerta ? ' alerta' : '') + '"><div class="l">' + esc(l) + '</div><div class="n' + (String(n).length >= 10 ? ' largo' : '') + '">' + esc(n) + '</div>' + (s ? '<div class="s">' + esc(s) + '</div>' : '') + '</div>'; }
function variacion(actual, anterior) {      // texto de comparación con el período anterior
  if (anterior == null) return '';
  if (!anterior) return actual ? '▲ nuevo: antes no había' : 'igual que antes (0)';
  var pct = Math.round((actual - anterior) / anterior * 100);
  return (pct > 0 ? '▲ +' : pct < 0 ? '▼ ' : '= ') + pct + '% vs período anterior';
}
function badge(t, cls) { return '<span class="badge ' + (cls || '') + '">' + esc(t) + '</span>'; }
function tabla(cols, filas, vacio) {
  if (!filas.length) return '<div class="vacio">' + esc(vacio || 'No hay registros.') + '</div>';
  return '<div class="scroll"><table><thead><tr>' + cols.map(function (c) {
    var n = c.charAt(0) === '#'; return '<th' + (n ? ' class="num"' : '') + '>' + esc(n ? c.slice(1) : c) + '</th>';
  }).join('') + '</tr></thead><tbody>' + filas.join('') + '</tbody></table></div>';
}
function qs(o) {
  var p = [];
  Object.keys(o || {}).forEach(function (k) { if (o[k] !== '' && o[k] != null && o[k] !== false) p.push(encodeURIComponent(k) + '=' + encodeURIComponent(o[k])); });
  return p.join('&');
}
function opciones(lista, sel, vacio) {
  return (vacio != null ? '<option value="">' + esc(vacio) + '</option>' : '') + lista.map(function (o) {
    var v = Array.isArray(o) ? o[0] : o, t = Array.isArray(o) ? o[1] : o;
    return '<option value="' + esc(v) + '"' + (String(v) === String(sel) ? ' selected' : '') + '>' + esc(t) + '</option>';
  }).join('');
}
function toast(msg, error) {
  var d = document.createElement('div'); d.textContent = msg; if (error) d.className = 'err';
  $('toast').appendChild(d); setTimeout(function () { d.remove(); }, error ? 6000 : 3500);
}
function irALogin() { try { if (location.hash) sessionStorage.setItem('lia_volver_hash', location.hash); } catch (e) { } location.href = '/login?volver=' + encodeURIComponent('/panel'); }

function api(metodo, ruta, cuerpo, global) {
  var url = API + ruta;
  if (!global && ctx && ctx.usuario && ctx.usuario.rol === 'admin' && empAdmin) url += (url.indexOf('?') < 0 ? '?' : '&') + 'empresa=' + encodeURIComponent(empAdmin);
  var op = { method: metodo, credentials: 'same-origin', headers: {} };
  if (cuerpo !== undefined && cuerpo !== null) { op.headers['Content-Type'] = 'application/json'; op.body = JSON.stringify(cuerpo); }
  return fetch(url, op).then(function (r) {
    return r.json().catch(function () { return {}; }).then(function (j) {
      if (r.status === 401) { irALogin(); throw new Error('Sesión expirada'); }
      if (!r.ok) {
        var d = j.detail, msg = typeof d === 'string' ? d : (Array.isArray(d) ? d.map(function (x) { return x.msg; }).join('. ') : 'Error ' + r.status);
        var e = new Error(msg); e.status = r.status; throw e;
      }
      return j;
    });
  }, function () { throw new Error('No pudimos conectar con el servidor.'); });
}
function get(ruta, params, global) { return api('GET', ruta + (params && qs(params) ? '?' + qs(params) : ''), null, global); }
function descargar(ruta, params) {
  var p = Object.assign({}, params || {});
  if (ctx.usuario.rol === 'admin' && empAdmin && !p.empresa) p.empresa = empAdmin;
  location.href = API + ruta + '?' + qs(p);
}

// ------------------------------------------------------------ ventanas y formularios
function modal(titulo, html, ancho) {
  var f = document.createElement('div'); f.className = 'fondo'; f.setAttribute('role', 'dialog'); f.setAttribute('aria-modal', 'true');
  f.innerHTML = '<div class="modal' + (ancho ? ' ancho' : '') + '"><h3>' + esc(titulo) + '</h3><div class="cuerpo">' + html + '</div></div>';
  document.body.appendChild(f);
  function cerrar() { f.remove(); document.removeEventListener('keydown', tecla); }
  function tecla(e) { if (e.key === 'Escape') cerrar(); }
  document.addEventListener('keydown', tecla);
  f.addEventListener('mousedown', function (e) { if (e.target === f) cerrar(); });
  f.cerrar = cerrar;
  var primero = f.querySelector('input,select,textarea'); if (primero) primero.focus();
  return f;
}
// Formulario genérico: campos = [{n, l, t, req, v, op, ph, max, min, step, ayuda}]
function campo(c) {
  var v = c.v == null ? '' : c.v, id = 'f_' + c.n, at = (c.req ? ' required' : '') + (c.max ? ' maxlength="' + c.max + '"' : '') + (c.ph ? ' placeholder="' + esc(c.ph) + '"' : '');
  var h;
  if (c.t === 'select') h = '<select id="' + id + '"' + at + '>' + opciones(c.op, v, c.vacio) + '</select>';
  else if (c.t === 'area') h = '<textarea id="' + id + '" rows="3"' + at + '>' + esc(v) + '</textarea>';
  else h = '<input id="' + id + '" type="' + (c.t || 'text') + '" value="' + esc(v) + '"' + at + (c.min != null ? ' min="' + c.min + '"' : '') + (c.step ? ' step="' + c.step + '"' : '') + '>';
  return '<label>' + esc(c.l) + (c.req ? ' *' : '') + h + (c.ayuda ? '<small style="font-weight:400">' + esc(c.ayuda) + '</small>' : '') + '</label>';
}
function formulario(titulo, campos, textoBoton, enviar, extra) {
  var m = modal(titulo, '<form class="form" novalidate>' + (extra || '') + '<div class="form2">' + campos.map(campo).join('') + '</div><div id="f_msg"></div>' +
    '<div class="row"><button class="btn" type="submit">' + esc(textoBoton) + '</button><button class="btn sec" type="button" id="f_cancel">Cancelar</button></div></form>');
  m.querySelector('#f_cancel').addEventListener('click', m.cerrar);
  m.querySelector('form').addEventListener('submit', function (ev) {
    ev.preventDefault();
    var datos = {}, falta = null;
    campos.forEach(function (c) {
      var el = m.querySelector('#f_' + c.n), v = el.value;
      if (c.req && !String(v).trim() && !falta) falta = c.l;
      datos[c.n] = c.t === 'number' ? (v === '' ? '' : Number(v)) : v;
    });
    if (falta) { m.querySelector('#f_msg').innerHTML = '<div class="aviso">Completa el campo «' + esc(falta) + '».</div>'; return; }
    var btn = m.querySelector('button[type=submit]'); btn.disabled = true;
    Promise.resolve(enviar(datos, m)).then(function () { }, function (e) {
      btn.disabled = false; m.querySelector('#f_msg').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>';
    });
  });
  return m;
}
function confirmar(titulo, texto, textoBoton, accion, pedirMotivo) {
  var m = modal(titulo, '<p>' + esc(texto) + '</p>' + (pedirMotivo ? '<label>' + esc(pedirMotivo) + ' *<input id="c_motivo" maxlength="300"></label>' : '') + '<div id="c_msg"></div>' +
    '<div class="row" style="margin-top:12px"><button class="btn peligro" id="c_ok">' + esc(textoBoton) + '</button><button class="btn sec" id="c_no">Cancelar</button></div>');
  m.querySelector('#c_no').addEventListener('click', m.cerrar);
  m.querySelector('#c_ok').addEventListener('click', function () {
    var motivo = pedirMotivo ? m.querySelector('#c_motivo').value.trim() : '';
    if (pedirMotivo && motivo.length < 3) { m.querySelector('#c_msg').innerHTML = '<div class="aviso">Escribe el motivo.</div>'; return; }
    this.disabled = true;
    Promise.resolve(accion(motivo, m)).then(function () { m.cerrar(); }, function (e) { m.querySelector('#c_ok').disabled = false; m.querySelector('#c_msg').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
  });
}
function mostrarClave(titulo, usuario, clave) {
  var m = modal(titulo, '<p>Usuario: <b>' + esc(usuario) + '</b></p><p>Contraseña temporal (se muestra una sola vez; la persona deberá cambiarla al ingresar):</p><div class="clave">' + esc(clave) + '</div>' +
    '<div class="nota">Anótala o entrégasela ahora. Después no se puede volver a ver; si se pierde, restablece la contraseña.</div><button class="btn" id="k_ok">Listo</button>');
  m.querySelector('#k_ok').addEventListener('click', m.cerrar);
}
function paginador(total, pagina, porPagina, alCambiar, id, titulo) {
  var pags = Math.max(1, Math.ceil(total / porPagina));
  var h = '<div class="pag"><span class="pag-t">' + esc(titulo || 'Resultados') + '</span><div class="pag-c"><span>' + num(total) + ' resultado(s) · página ' + pagina + ' de ' + pags + '</span>' +
    '<button class="btn sec mini" data-pg="' + (pagina - 1) + '"' + (pagina <= 1 ? ' disabled' : '') + '>‹ Anterior</button>' +
    '<button class="btn sec mini" data-pg="' + (pagina + 1) + '"' + (pagina >= pags ? ' disabled' : '') + '>Siguiente ›</button></div></div>';
  setTimeout(function () {
    var cont = $(id); if (!cont) return;
    if (cont.parentNode && cont.parentNode.firstChild !== cont) cont.parentNode.insertBefore(cont, cont.parentNode.firstChild);   // los controles van arriba de la tabla
    Array.prototype.forEach.call(cont.querySelectorAll('[data-pg]'), function (b) { b.addEventListener('click', function () { alCambiar(Number(b.getAttribute('data-pg'))); }); });
  }, 0);
  return '<div id="' + id + '">' + h + '</div>';
}
// ---- fechas: nunca futuras (hora de Chile), «Desde» no puede pasar de «Hasta»
function hoyCL() { return new Date().toLocaleDateString('en-CA', { timeZone: 'America/Santiago' }); }
function fechaCL(iso) { return iso ? iso.slice(8, 10) + '/' + iso.slice(5, 7) + '/' + iso.slice(0, 4) : ''; }
function prepararFechas(raiz) {
  var hoy = hoyCL();
  Array.prototype.forEach.call((raiz || document).querySelectorAll('input[type=date]'), function (el) {
    el.max = hoy;
    if (!el.getAttribute('data-ok')) { el.setAttribute('data-ok', '1'); el.addEventListener('change', function () { vincularFechas(el.closest('.card') || document); }); }
  });
  Array.prototype.forEach.call((raiz || document).querySelectorAll('.card'), vincularFechas);
}
function vincularFechas(card) {
  var f = card.querySelectorAll ? card.querySelectorAll('input[type=date]') : [];
  if (f.length < 2) return;
  var hoy = hoyCL(); f[0].max = f[1].value && f[1].value < hoy ? f[1].value : hoy; f[1].min = f[0].value || ''; f[1].max = hoy;
}
function revisarFechas(card) {
  var f = card.querySelectorAll('input[type=date]'); if (!f.length) return '';
  var hoy = hoyCL(), d = f[0], h = f[1];
  if ((d.validity && d.validity.badInput) || (h && h.validity && h.validity.badInput)) return 'Hay una fecha incompleta o no válida. Revísala o bórrala.';
  if (d.value && d.value > hoy) return '«Desde»: no se pueden consultar fechas futuras (hoy es ' + fechaCL(hoy) + ').';
  if (h && h.value && h.value > hoy) return '«Hasta»: no se pueden consultar fechas futuras (hoy es ' + fechaCL(hoy) + ').';
  if (h && d.value && h.value && d.value > h.value) return 'La fecha «Desde» no puede ser posterior a «Hasta».';
  return '';
}
function avisoFechas(card, msg) {
  var viejo = card.querySelector('.fechas-msg'); if (viejo) viejo.parentNode.removeChild(viejo);
  if (!msg) return;
  var d = document.createElement('div'); d.className = 'aviso fechas-msg'; d.setAttribute('role', 'alert'); d.textContent = msg;
  var ref = card.querySelector('.filtros') || card; ref.parentNode.insertBefore(d, ref.nextSibling);
}
document.addEventListener('click', function (e) {          // se valida antes de que cualquier botón de filtro consulte al servidor
  var b = e.target.closest ? e.target.closest('button') : null;
  if (!b || !/^(Filtrar|Aplicar|Buscar|Generar)/i.test((b.textContent || '').trim())) return;
  var card = b.closest('.card'); if (!card || !card.querySelector('input[type=date]')) return;
  var msg = revisarFechas(card); avisoFechas(card, msg);
  if (msg) { e.preventDefault(); e.stopImmediatePropagation(); }
}, true);
// ---- indicadores de estado con círculos de color
var PTO = { pendiente: 'rojo', en_atencion: 'ama', contactada: 'verde', cerrada: 'gris' };
function punto(est) { return '<i class="dot ' + (PTO[est] || 'gris') + '" aria-hidden="true"></i>'; }
function leyendaEstados() {
  return '<div class="leyenda" aria-label="Significado de los colores">' + [['pendiente', 'Pendiente'], ['en_atencion', 'En atención'], ['contactada', 'Contactada'], ['cerrada', 'Cerrada']].map(function (x) { return '<span>' + punto(x[0]) + x[1] + '</span>'; }).join('') + '</div>';
}
function numAtencion(x) {
  return '<span class="badge ' + (x.estado === 'pendiente' ? 'b-rojo' : x.estado === 'cerrada' ? 'b-gris' : x.estado === 'en_atencion' ? 'b-ama' : '') + '" title="' + esc(x.etiqueta) + '">' + punto(x.estado) + '#' + x.id + '</span>';
}
function barras(items, kx, ky, fmt) {
  if (!items || !items.length) return '<div class="vacio">Sin datos en el período.</div>';
  var max = 1; items.forEach(function (i) { max = Math.max(max, i[ky] || 0); });
  return '<div class="bars">' + items.map(function (i) {
    return '<div class="bar" title="' + esc(i[kx]) + ': ' + esc((fmt || num)(i[ky])) + '"><i style="height:' + Math.round((i[ky] || 0) / max * 100) + '%"></i><span>' + esc(String(i[kx]).slice(-5)) + '</span></div>';
  }).join('') + '</div>';
}
function hbarras(items, kx, ky, fmt) {
  if (!items || !items.length) return '<div class="vacio">Sin datos en el período.</div>';
  var max = 1; items.forEach(function (i) { max = Math.max(max, i[ky] || 0); });
  return items.map(function (i) {
    return '<div class="hb"><span>' + esc(i[kx]) + '</span><div><i style="width:' + Math.round((i[ky] || 0) / max * 100) + '%"></i></div><b>' + esc((fmt || num)(i[ky])) + '</b></div>';
  }).join('');
}
function botonesExport(ruta, params, perm) {
  if (perm && !tiene(perm)) return '';
  return '<span class="row">' + ['xlsx', 'csv', 'pdf'].map(function (f) { return '<button class="btn sec mini" data-exp="' + f + '">' + (f === 'xlsx' ? 'Excel' : f.toUpperCase()) + '</button>'; }).join('') + '</span>';
}
function enlazarExport(cont, ruta, obtenerParams) {
  Array.prototype.forEach.call(cont.querySelectorAll('[data-exp]'), function (b) {
    b.addEventListener('click', function () { var p = obtenerParams(); p.formato = b.getAttribute('data-exp'); descargar(ruta, p); });
  });
}
function valorFiltros(cont) {
  var o = {}; Array.prototype.forEach.call(cont.querySelectorAll('[data-f]'), function (el) { o[el.getAttribute('data-f')] = el.value; }); return o;
}
