'use strict';
// Panel de gestión · pedidos
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ PEDIDOS (tienda en línea y tótem)
var pedTab = 'web', pedEstado = 'activos', pedQ = '', pedPag = 1, pedResumen = { pendientes: 0 };
var ESTADO_TOTEM = ['Pedido recibido', 'En preparación', 'Listo para retirar', 'Entregado'];
function vPedidos() {
  var h = '<div class="top"><div><h2>Pedidos</h2><p class="sub">Lo que piden tus clientes: desde la tienda en línea y desde el tótem. Los pedidos web ya descontaron el stock; el cliente los retira en la tienda y paga ahí.</p></div></div>';
  h += '<div class="tabs" role="tablist"><button class="tab" role="tab" data-pt="web" aria-selected="' + (pedTab === 'web') + '">Tienda web' + (pedResumen.web && pedResumen.web.por_preparar ? '<span class="nb">' + pedResumen.web.por_preparar + '</span>' : '') + '</button>' +
    '<button class="tab" role="tab" data-pt="totem" aria-selected="' + (pedTab === 'totem') + '">Tótem' + (pedResumen.totem_nuevos ? '<span class="nb">' + pedResumen.totem_nuevos + '</span>' : '') + '</button></div>';
  h += '<div id="ped-cuerpo"><div class="vacio">Cargando…</div></div>';
  setTimeout(function () {
    Array.prototype.forEach.call($('vista').querySelectorAll('[data-pt]'), function (b) { b.addEventListener('click', function () { pedTab = b.getAttribute('data-pt'); pedPag = 1; cargar(); }); });
    pintarPedidos();
  }, 0);
  return Promise.resolve(h);
}
function pintarPedidos() {
  var cont = $('ped-cuerpo'); if (!cont) return Promise.resolve();
  var tarea = pedTab === 'web' ? pintarPedidosWeb(cont) : pintarPedidosTotem(cont);
  return tarea.then(function () { refrescarPedidosResumen(); }, function (e) { if (cont.isConnected) cont.innerHTML = '<div class="aviso"><b>No se pudo cargar.</b> ' + esc(e.message) + '</div>'; });
}
function pintarPedidosWeb(cont) {
  return get('/pedidos/web', { estado: pedEstado, q: pedQ, pagina: pedPag, por_pagina: 25 }).then(function (r) {
    var puedeEstado = tiene('pedidos.gestionar'), puedeAnular = tiene('ventas.anular');
    var cls = { por_preparar: 'b-ama', listo: '', retirado: 'b-gris', anulado: 'b-rojo' };
    var enfocado = document.activeElement && document.activeElement.id === 'ped-q';
    var h = '<div class="card"><div class="filtros"><label>Mostrar<select id="ped-e">' + opciones([['activos', 'Por atender (por preparar y listos)'], ['por_preparar', 'Por preparar'], ['listo', 'Listos para retirar'], ['retirado', 'Retirados'], ['anulado', 'Anulados'], ['todos', 'Todos']], pedEstado) + '</select></label>' +
      '<label>Buscar<input id="ped-q" type="search" placeholder="N° de pedido, nombre o contacto" value="' + esc(pedQ) + '"></label></div></div>';
    h += '<div class="card" style="margin-top:12px">' + paginador(r.total, r.pagina, r.por_pagina, function (n) { pedPag = n; pintarPedidos(); }, 'ped-pag', 'Pedidos de la tienda web') +
      tabla(['N°', 'Fecha', 'Cliente', 'Productos', '#Total', 'Estado', ''], r.items.map(function (p) {
        var acc = '';
        if (p.estado === 'por_preparar' && puedeEstado) acc += '<button class="btn mini" data-pe="listo" data-id="' + p.id + '">Marcar listo</button> ';
        if ((p.estado === 'por_preparar' || p.estado === 'listo') && puedeEstado) acc += '<button class="btn mini' + (p.estado === 'listo' ? '' : ' sec') + '" data-pe="retirado" data-id="' + p.id + '">Marcar retirado</button> ';
        if ((p.estado === 'por_preparar' || p.estado === 'listo') && puedeAnular) acc += '<button class="btn mini peligro" data-pa="' + p.id + '" data-n="' + p.numero + '">Anular</button>';
        return '<tr><td>#' + p.numero + '</td><td>' + fecha(p.creada) + '</td><td><b>' + esc(p.nombre) + '</b><br><span class="sub" style="margin:0">' + esc(p.contacto) + '</span></td><td>' +
          p.items.map(function (i) { return esc(i.cantidad) + '× ' + esc(i.nombre); }).join('<br>') + '</td><td class="num">' + clp(p.total) + '</td><td>' + badge(p.estado_texto, cls[p.estado]) +
          (p.estado === 'anulado' && p.motivo_anulacion ? '<br><span class="sub" style="margin:0">' + esc(p.motivo_anulacion) + '</span>' : '') + '</td><td>' + acc + '</td></tr>';
      }), pedEstado === 'activos' && !pedQ ? 'No hay pedidos por atender. Cuando un cliente lance un pedido en la tienda, aparecerá aquí.' : 'No hay pedidos con ese filtro.') + '</div>';
    h += '<div id="ped-avisos"></div>';
    if (!cont.isConnected || pedTab !== 'web') return;
    var anterior = $('ped-q') ? $('ped-q').selectionStart : null;
    cont.innerHTML = h;
    var q = $('ped-q'); if (enfocado && q) { q.focus(); try { q.setSelectionRange(anterior, anterior); } catch (e) {} }
    $('ped-e').addEventListener('change', function () { pedEstado = this.value; pedPag = 1; pintarPedidos(); });
    var t; q.addEventListener('input', function () { clearTimeout(t); var v = this.value; t = setTimeout(function () { pedQ = v.trim(); pedPag = 1; pintarPedidos(); }, 350); });
    Array.prototype.forEach.call(cont.querySelectorAll('[data-pe]'), function (b) {
      b.addEventListener('click', function () {
        b.disabled = true;
        api('POST', '/pedidos/web/' + b.getAttribute('data-id') + '/estado', { estado: b.getAttribute('data-pe') }).then(function () { toast(b.getAttribute('data-pe') === 'listo' ? 'Pedido marcado como listo para retirar' : 'Pedido marcado como retirado'); pintarPedidos(); }, function (e) { b.disabled = false; toast(e.message, true); });
      });
    });
    Array.prototype.forEach.call(cont.querySelectorAll('[data-pa]'), function (b) {
      b.addEventListener('click', function () {
        confirmar('Anular pedido N° ' + b.getAttribute('data-n'), 'Se anula la venta y las unidades vuelven al inventario. Úsalo si el cliente no retiró el pedido o lo canceló. Queda registrado y no se puede deshacer.', 'Anular pedido', function (motivo) {
          return api('POST', '/pedidos/web/' + b.getAttribute('data-pa') + '/anular', { motivo: motivo }).then(function () { toast('Pedido anulado y stock devuelto'); pintarPedidos(); });
        }, 'Motivo de la anulación');
      });
    });
    pintarAvisosPedidos();
  });
}
// Avisos al cliente: correo de confirmación con QR y recordatorio por SMS (ver notificaciones.py)
function pintarAvisosPedidos() {
  var caja = $('ped-avisos'); if (!caja) return;
  get('/pedidos/avisos').then(function (r) {
    if (!caja.isConnected) return;
    var puede = tiene('pedidos.gestionar');
    var estadoServ = function (ok, nombre, ayuda) { return '<span class="badge ' + (ok ? '' : 'b-ama') + '">' + nombre + ': ' + (ok ? 'listo para enviar' : 'sin configurar') + '</span>' + (ok ? '' : ' <span class="sub" style="margin:0">' + ayuda + '</span>'); };
    var nombresEvento = { confirmacion: 'Confirmación con QR', listo: 'Pedido listo', recordatorio: 'Recordatorio', anulado: 'Pedido cancelado', prueba: 'Prueba' };
    var h = '<div class="card" style="margin-top:12px"><b>Avisos al cliente</b><p class="sub">Al comprar, el cliente recibe un correo con el detalle y un código QR para retirar. Cuando marcas el pedido como listo le llega un SMS, y si pasan unos días sin retirarlo, un recordatorio. Si falla un envío, la compra no se ve afectada.</p>' +
      '<div class="row" style="gap:10px;flex-wrap:wrap;margin-bottom:8px">' + estadoServ(r.correo_listo, 'Correo', 'Falta configurar el correo del servidor.') + estadoServ(r.sms_listo, 'SMS', 'Falta la cuenta de SMS del servidor (opcional).') + '</div>' +
      '<div class="filtros"><label style="flex-direction:row;gap:8px;align-items:center"><input type="checkbox" id="av-activo"' + (r.activo ? ' checked' : '') + (puede ? '' : ' disabled') + '> Avisar a los clientes</label>' +
      '<label>Recordar a los (días sin retirar; 0 = no recordar)<input id="av-dias" type="number" min="0" max="30" value="' + esc(r.dias) + '"' + (puede ? '' : ' disabled') + '></label>' +
      '<label style="flex:2">Texto de retiro para los correos (dirección y horario)<input id="av-retiro" maxlength="200" value="' + esc(r.retiro) + '" placeholder="Retira en Av. Ejemplo 123, lunes a viernes de 10 a 19 h"' + (puede ? '' : ' disabled') + '></label></div>' +
      (puede ? '<div class="row" style="margin-top:8px"><button class="btn" id="av-guardar">Guardar</button><button class="btn sec" id="av-probar">Enviarme un correo de prueba</button></div>' : '') +
      '<div style="margin-top:12px"><b style="font-size:13px">Últimos avisos</b>' +
      tabla(['Fecha', 'Pedido', 'Aviso', 'Canal', 'Destino', 'Resultado'], (r.registro || []).map(function (x) {
        var bien = x.estado === 'enviado';
        return '<tr><td>' + fecha(x.creado) + '</td><td>' + (x.pedido_numero ? '#' + x.pedido_numero : '—') + '</td><td>' + esc(nombresEvento[x.evento] || x.evento) + '</td><td>' + (x.canal === 'sms' ? 'SMS' : 'Correo') + '</td><td>' + esc(x.destino) + '</td><td>' +
          badge(bien ? 'Enviado' : (x.estado === 'no_configurado' ? 'Sin configurar' : (x.estado === 'telefono_no_valido' ? 'Celular no válido' : 'Falló')), bien ? '' : 'b-ama') + '</td></tr>';
      }), 'Todavía no se ha enviado ningún aviso.') + '</div></div>';
    caja.innerHTML = h;
    if (!puede) return;
    $('av-guardar').addEventListener('click', function () {
      var b = this; b.disabled = true;
      api('PUT', '/pedidos/avisos', { activo: $('av-activo').checked, dias: Number($('av-dias').value || 0), retiro: $('av-retiro').value.trim() })
        .then(function () { toast('Avisos guardados'); pintarAvisosPedidos(); }, function (e) { b.disabled = false; toast(e.message, true); });
    });
    $('av-probar').addEventListener('click', function () {
      var b = this; b.disabled = true;
      api('POST', '/pedidos/avisos/probar', {}).then(function (x) { toast('Correo de prueba enviado a ' + x.destino); pintarAvisosPedidos(); }, function (e) { b.disabled = false; toast(e.message, true); });
    });
  }, function () { if (caja.isConnected) caja.innerHTML = ''; });
}
function pintarPedidosTotem(cont) {
  return get('/pedidos/totem').then(function (r) {
    var puede = tiene('pedidos.gestionar');
    var h = '<div class="card"><div class="row" style="justify-content:space-between"><b>Pedidos del tótem</b><a class="btn sec mini" href="/bodega" target="_blank" rel="noopener">Abrir el panel de bodega ↗</a></div>' +
      tabla(['N°', 'Fecha', 'Productos', '#Total', 'Estado', ''], r.pedidos.map(function (p) {
        var sig = p.estado < 3 && !p.archivado && puede ? '<button class="btn mini" data-pt-n="' + p.numero + '" data-pt-e="' + (p.estado + 1) + '">Pasar a «' + esc(ESTADO_TOTEM[p.estado + 1]) + '»</button>' : '';
        return '<tr><td>#' + p.numero + '</td><td>' + fecha(p.creado) + '</td><td>' + p.items.map(function (i) { return esc(i.cant) + '× ' + esc(i.nombre); }).join('<br>') + '</td><td class="num">' + clp(p.total) + '</td><td>' +
          esc(ESTADO_TOTEM[p.estado] || p.estado) + (p.archivado ? ' ' + badge('archivado', 'b-gris') : '') + '</td><td>' + sig + '</td></tr>';
      }), 'Todavía no hay pedidos del tótem.') + '</div>';
    if (!cont.isConnected || pedTab !== 'totem') return;
    cont.innerHTML = h;
    Array.prototype.forEach.call(cont.querySelectorAll('[data-pt-n]'), function (b) {
      b.addEventListener('click', function () {
        b.disabled = true;
        api('POST', '/pedidos/totem/' + b.getAttribute('data-pt-n') + '/estado', { estado: Number(b.getAttribute('data-pt-e')) }).then(function () { pintarPedidos(); }, function (e) { b.disabled = false; toast(e.message, true); });
      });
    });
  });
}
function refrescarPedidosResumen() {
  if (!ctx || !tiene('pedidos.ver')) return;
  get('/pedidos/resumen').then(function (r) { var antes = pedResumen.pendientes; pedResumen = r; if (r.pendientes !== antes) pintarMenu(); }, function () { });
}
setInterval(function () {
  if (!ctx || document.hidden) return;
  if (seccion === 'pedidos' && $('ped-cuerpo') && !document.querySelector('.fondo') && !(document.activeElement && document.activeElement.id === 'ped-q')) pintarPedidos(); else refrescarPedidosResumen();
}, 15000);
