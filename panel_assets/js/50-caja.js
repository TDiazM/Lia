'use strict';
// Panel de gestión · caja
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ CAJA
function resumenCaja(r) {
  var t = r.totales, pm = t.por_metodo || {};
  return '<div class="grid kpis">' + kpi('Monto inicial', clp(r.caja.monto_inicial)) + kpi('Ventas netas', clp(t.total_neto), t.n_ventas + ' venta(s)') + kpi('Ingresos manuales', clp(t.ingresos)) + kpi('Egresos', clp(t.egresos)) +
    kpi('Saldo esperado (efectivo)', clp(t.saldo_esperado), 'inicial + ventas en efectivo + ingresos − egresos') + '</div>' +
    '<h3>Ventas por método de pago</h3>' + tabla(['Método', '#Ventas', '#Anulaciones', '#Neto'], Object.keys(pm).map(function (k) {
      return '<tr><td>' + esc(METODOS[k] || k) + '</td><td class="num">' + clp(pm[k].ventas) + '</td><td class="num">' + clp(pm[k].anulaciones) + '</td><td class="num">' + clp(pm[k].neto) + '</td></tr>';
    }));
}
function vCaja() {
  return Promise.all([get('/caja/actual'), get('/caja/historial', { limite: 30 })]).then(function (r) {
    var c = r[0], hist = r[1].cierres, op = tiene('caja.operar');
    var h = '<div class="top"><div><h2>Gestión de caja</h2><p class="sub">Apertura, movimientos y cierre diario. Montos en CLP, hora de Chile.</p></div></div>';
    if (c.abierta) {
      h += '<div class="card"><div class="row" style="justify-content:space-between"><div>' + badge('Caja abierta', 'b-ama') + ' Abierta por <b>' + esc(c.caja.abierta_por) + '</b> el ' + fecha(c.caja.apertura) + '</div>' +
        (op ? '<span class="row"><button class="btn sec" id="c-ing">Registrar ingreso</button><button class="btn sec" id="c-egr">Registrar egreso</button><button class="btn" id="c-cerrar">Cerrar caja</button></span>' : '') + '</div></div>' +
        resumenCaja(c) + '<h3>Movimientos</h3>' + tabla(['Hora', 'Tipo', 'Detalle', 'Pago', '#Monto', 'Responsable'], c.movimientos.map(function (m) {
          return '<tr><td>' + fecha(m.creado) + '</td><td>' + esc(m.tipo) + '</td><td>' + esc(m.descripcion) + '</td><td>' + esc(METODOS[m.metodo_pago] || m.metodo_pago || '') + '</td><td class="num">' + clp(m.monto) + '</td><td>' + esc(m.usuario) + '</td></tr>';
        }), 'Aún no hay movimientos.');
    } else {
      h += '<div class="card"><p><b>La caja está cerrada.</b> ' + (op ? 'Ábrela para comenzar el día.' : 'Un usuario con permiso debe abrirla.') + '</p>' +
        (op ? '<form id="c-abrir" class="form" style="max-width:360px"><label>Monto inicial en caja (CLP)<input id="c-monto" type="number" min="0" required value="0"></label><label>Observación (opcional)<input id="c-obs" maxlength="200"></label><div id="c-msg"></div><button class="btn" type="submit">Abrir caja</button></form>' : '') + '</div>';
    }
    h += '<h3>Cierres anteriores</h3><div class="card">' + tabla(['Fecha', 'Abrió', 'Cerró', '#Inicial', '#Ventas', '#Esperado', '#Real', '#Diferencia', 'Informe'], hist.map(function (x) {
      return '<tr><td>' + esc(x.fecha) + '</td><td>' + esc(x.abierta_por) + '<br><small>' + fecha(x.apertura) + '</small></td><td>' + (x.estado === 'abierta' ? badge('Abierta', 'b-ama') : esc(x.cerrada_por) + '<br><small>' + fecha(x.cierre) + '</small>') + '</td><td class="num">' + clp(x.monto_inicial) + '</td><td class="num">' + clp(x.total_ventas) +
        '</td><td class="num">' + (x.saldo_esperado == null ? '—' : clp(x.saldo_esperado)) + '</td><td class="num">' + (x.saldo_real == null ? '—' : clp(x.saldo_real)) + '</td><td class="num">' + (x.diferencia == null ? '—' : (x.diferencia ? '<b style="color:var(--terra-600)">' + clp(x.diferencia) + '</b>' : '$0')) +
        '</td><td><button class="btn sec mini" data-cx="' + x.id + '">Ver</button> ' + ['pdf', 'xlsx', 'csv'].map(function (f) { return '<button class="btn sec mini" data-cd="' + x.id + ':' + f + '">' + (f === 'xlsx' ? 'Excel' : f.toUpperCase()) + '</button>'; }).join(' ') + '</td></tr>';
    }), 'Todavía no hay cierres.') + '</div>';
    setTimeout(function () {
      var fa = $('c-abrir');
      if (fa) fa.addEventListener('submit', function (e) {
        e.preventDefault();
        api('POST', '/caja/abrir', { monto_inicial: Number($('c-monto').value), observacion: $('c-obs').value }).then(function () { toast('Caja abierta'); cargar(); }, function (er) { $('c-msg').innerHTML = '<div class="aviso">' + esc(er.message) + '</div>'; });
      });
      ['ing', 'egr'].forEach(function (k) {
        var b = $('c-' + k); if (!b) return;
        b.addEventListener('click', function () {
          formulario(k === 'ing' ? 'Registrar ingreso' : 'Registrar egreso', [{ n: 'monto', l: 'Monto (CLP)', t: 'number', req: 1, min: 1 }, { n: 'descripcion', l: 'Descripción', req: 1, max: 200 }], 'Registrar', function (d, m) {
            return api('POST', '/caja/movimiento', { tipo: k === 'ing' ? 'ingreso' : 'egreso', monto: d.monto, descripcion: d.descripcion }).then(function () { m.cerrar(); toast('Movimiento registrado'); cargar(); });
          });
        });
      });
      var cb = $('c-cerrar');
      if (cb) cb.addEventListener('click', function () {
        formulario('Cerrar caja', [{ n: 'saldo_real', l: 'Efectivo contado en caja (CLP)', t: 'number', req: 1, min: 0, ayuda: 'Saldo esperado: ' + clp(c.totales.saldo_esperado) }, { n: 'observacion', l: 'Observación (opcional)', max: 300 }], 'Cerrar caja', function (d, m) {
          return api('POST', '/caja/cerrar', d).then(function (res) {
            m.cerrar(); toast('Caja cerrada · diferencia ' + clp(res.caja.diferencia)); cargar();
          });
        }, '<div class="nota">Al cerrar, las ventas quedan en el cierre y no se pueden registrar más hasta abrir una nueva caja.</div>');
      });
      Array.prototype.forEach.call($('vista').querySelectorAll('[data-cd]'), function (b) { b.addEventListener('click', function () { var t = b.getAttribute('data-cd').split(':'); descargar('/caja/' + t[0] + '/exportar', { formato: t[1] }); }); });
      Array.prototype.forEach.call($('vista').querySelectorAll('[data-cx]'), function (b) {
        b.addEventListener('click', function () {
          get('/caja/' + b.getAttribute('data-cx') + '/reporte').then(function (r) {
            var mc = modal('Cierre de caja · ' + r.caja.fecha, '<dl><dt>Abrió</dt><dd>' + esc(r.caja.abierta_por) + ' · ' + fecha(r.caja.apertura) + '</dd><dt>Cerró</dt><dd>' + (r.caja.cerrada_por ? esc(r.caja.cerrada_por) + ' · ' + fecha(r.caja.cierre) : '—') + '</dd><dt>Observación</dt><dd>' + esc(r.caja.observacion || '—') + '</dd></dl>' +
              resumenCaja(r) + '<div class="row" style="margin-top:12px"><button class="btn sec" id="x-ok">Cerrar</button></div>', true);
            mc.querySelector('#x-ok').addEventListener('click', mc.cerrar);
          }, function (e) { toast(e.message, true); });
        });
      });
    }, 0);
    return h;
  });
}
