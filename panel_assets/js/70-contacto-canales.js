'use strict';
// Panel de gestión · contacto canales
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ SOLICITUDES DE CONTACTO Y CANALES (administrador general)
var INTERES = { todas: 'Ecosistema completo (las 3)', api: 'Opción 1 · WhatsApp', app: 'Opción 2 · Chatbot web', totem: 'Opción 3 · Tótem' };
var contactoFiltro = '';
function apiAdmin(ruta) {
  return fetch('/api/admin/' + ruta, { credentials: 'same-origin' }).then(function (r) {
    if (r.status === 401) { irALogin(); throw new Error('Sesión expirada'); }
    if (!r.ok) { var e = new Error('No se pudo cargar (' + r.status + ')'); e.status = r.status; throw e; }
    return r.json();
  }, function () { throw new Error('No pudimos conectar con el servidor.'); });
}
function estadoCanal(est) {
  var m = { operativo: ['', 'Operativo'], demo: ['b-ama', 'Demo'], en_desarrollo: ['b-rojo', 'En desarrollo'] }[est] || ['b-ama', est];
  return badge(m[1], m[0]);
}
function vContacto() {
  return Promise.all([apiAdmin('solicitudes' + (contactoFiltro ? '?interes=' + encodeURIComponent(contactoFiltro) : '')), apiAdmin('resumen')]).then(function (r) {
    var lista = r[0].solicitudes, res = r[1];
    var cuenta = { '': res.solicitudes.total }; res.por_interes.forEach(function (x) { cuenta[x.id] = x.cantidad; });
    var chips = [['', 'Todas'], ['todas', 'Ecosistema completo'], ['api', 'WhatsApp'], ['app', 'Chatbot web'], ['totem', 'Tótem']].map(function (c) {
      return '<button type="button" class="chip" data-cf="' + c[0] + '" aria-pressed="' + (contactoFiltro === c[0]) + '">' + c[1] + ' <small>(' + (cuenta[c[0]] || 0) + ')</small></button>';
    }).join('');
    var correo = function (e) { return e === 'enviado' ? badge('Correo enviado') : e === 'pendiente' ? badge('Enviando…', 'b-ama') : e === 'no_configurado' ? badge('Solo guardada', 'b-ama') : badge(e, 'b-rojo'); };
    var h = '<h2>Solicitudes de contacto</h2><p class="sub">Quién pidió una demostración o cotización desde la web y qué solución le interesa.</p>';
    h += '<div class="grid kpis">' + kpi('Solicitudes', res.solicitudes.total, res.solicitudes.hoy + ' hoy') + kpi('Sin aviso por correo', res.solicitudes.sin_aviso_por_correo, 'guardadas, sin email enviado') +
      res.por_interes.map(function (x) { return kpi(INTERES[x.id] || x.nombre, x.cantidad, 'solicitudes'); }).join('') + '</div>';
    h += '<h3>Últimos 7 días</h3><div class="card">' + barras(res.dias.map(function (d, i) { return { dia: d, n: res.por_dia[i] }; }), 'dia', 'n') + '</div>';
    h += '<h3>Detalle</h3><div class="card"><div class="chips">' + chips + '</div>' + tabla(['N°', 'Fecha', 'Nombre', 'Empresa', 'Correo', 'Interés', 'Detalles', 'Aviso'], lista.map(function (x) {
      return '<tr><td>' + x.id + '</td><td>' + fecha(x.creada) + '</td><td>' + esc(x.nombre) + '</td><td>' + esc(x.empresa) + '</td><td><a href="mailto:' + encodeURIComponent(x.correo) + '">' + esc(x.correo) + '</a></td><td>' +
        esc(INTERES[x.solucion] || x.solucion) + '</td><td style="max-width:320px;white-space:pre-wrap;word-break:break-word">' + esc(x.detalle || '—') + '</td><td>' + correo(x.correo_estado) + '</td></tr>';
    }), 'Aún no hay solicitudes.') + '</div>';
    setTimeout(function () {
      Array.prototype.forEach.call($('vista').querySelectorAll('[data-cf]'), function (b) { b.addEventListener('click', function () { contactoFiltro = b.getAttribute('data-cf'); cargar(); }); });
    }, 0);
    return h;
  });
}
function vCanales() {
  return Promise.all([apiAdmin('canales'), get('/plataforma/errores', { dias: 7 }, true).catch(function () { return null; })]).then(function (rr) {
    var r = rr[0], er = rr[1];
    var propios = [['Gestión de clientes', 'Cuentas empresariales aisladas, con servicios asignables y activación o desactivación.', 'clientes'],
      ['Cuentas de administración', 'Administradores de Lia y administrador de cada empresa. Los trabajadores los gestiona cada empresa.', 'usuarios'],
      ['Atención por empresa', 'Cifras de uso del chatbot y de las solicitudes por canal, estado y trabajador, sin acceder al contenido.', 'inicio']];
    var h = '<h2>Canales y servicios</h2><p class="sub">Estado de cada canal de atención y de los servicios de la plataforma.</p><h3>Canales</h3><div class="grid canales">' + r.canales.map(function (x) {
      var met = x.metricas.length ? '<p style="font-size:13px;margin:0">' + x.metricas.map(function (m) { return esc(m.nombre) + ': <b>' + esc(m.valor) + '</b>'; }).join(' · ') + '</p>' : '';
      return '<div class="card' + (x.estado === 'en_desarrollo' ? ' prox' : '') + '"><div class="row" style="justify-content:space-between"><b>' + esc(x.nombre) + '</b>' + estadoCanal(x.estado) + '</div><p style="font-size:13px;margin:8px 0">' + esc(x.detalle) + '</p>' + met +
        (x.ruta && x.estado !== 'en_desarrollo' ? '<p style="margin:10px 0 0"><a class="btn sec" href="' + esc(x.ruta) + '">Abrir</a></p>' : '') + '</div>';
    }).join('') + '</div>';
    h += '<h3>Servicios de la plataforma</h3><div class="grid canales">' + propios.map(function (m) {
      return '<div class="card"><div class="row" style="justify-content:space-between"><b>' + esc(m[0]) + '</b>' + badge('Operativo') + '</div><p style="font-size:13px;margin:8px 0">' + esc(m[1]) + '</p><button class="btn sec" data-ir="' + m[2] + '">Abrir</button></div>';
    }).join('') + '</div>';
    if (er) {
      h += '<h3>Errores del sistema (últimos ' + er.dias + ' días)</h3><div class="card"><p class="sub" style="margin:0 0 10px">Errores inesperados, sin datos de clientes ni claves: solo el tipo de error, la página y el lugar del código. ' +
        (er.alerta_configurada ? 'Se avisa por correo cuando aparece uno nuevo.' : 'El aviso por correo no está activado (variable LIA_ALERTA_CORREO).') + '</p>' +
        tabla(['Error', 'Página', 'Dónde', '#Veces', 'Última vez'], er.items.map(function (x) {
          return '<tr><td>' + esc(x.tipo) + '</td><td>' + esc((x.metodo ? x.metodo + ' ' : '') + (x.ruta || '—')) + '</td><td>' + esc(x.lugar) + (x.funcion ? ' (' + esc(x.funcion) + ')' : '') + '</td><td class="num">' + x.veces + '</td><td>' + fecha(x.ultima) + '</td></tr>';
        }), 'No hubo errores inesperados en este período. 🎉') + '</div>';
    }
    setTimeout(function () {
      Array.prototype.forEach.call($('vista').querySelectorAll('[data-ir]'), function (el) { el.addEventListener('click', function () { irA(el.getAttribute('data-ir')); }); });
    }, 0);
    return h;
  });
}
