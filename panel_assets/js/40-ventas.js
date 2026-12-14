'use strict';
// Panel de gestión · ventas
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ VENTAS
var venFiltros = {}, venPag = 1, carrito = [];
function vVentas() {
  var puedeCrear = tiene('ventas.crear');
  var h = '<div class="top"><div><h2>Ventas</h2><p class="sub">Registro y historial de ventas. El stock y la caja se actualizan solos.</p></div></div>';
  if (puedeCrear) {
    h += '<div class="card"><h3 style="margin-top:0">Nueva venta</h3><div id="v-caja"></div><label>Buscar producto por nombre o código<input id="v-buscar" autocomplete="off" placeholder="Escribe para buscar…"></label><div id="v-res"></div>' +
      '<div id="v-carro"></div></div>';
  }
  if (tiene('ventas.ver')) {
    h += '<h3>Historial</h3><div class="card"><div class="filtros" id="ven-f"><label>Desde<input type="date" data-f="desde" value="' + esc(venFiltros.desde || '') + '"></label><label>Hasta<input type="date" data-f="hasta" value="' + esc(venFiltros.hasta || '') + '"></label>' +
      '<label>Método de pago<select data-f="metodo_pago">' + opciones(Object.keys(METODOS).map(function (k) { return [k, METODOS[k]]; }), venFiltros.metodo_pago, 'Todos') + '</select></label>' +
      '<label>Estado<select data-f="estado">' + opciones([['completada', 'Completadas'], ['anulada', 'Anuladas']], venFiltros.estado, 'Todas') + '</select></label>' +
      '<label>N° de venta<input data-f="numero" type="number" min="1" value="' + esc(venFiltros.numero || '') + '"></label></div>' +
      '<div class="row"><button class="btn" id="ven-buscar">Filtrar</button><button class="btn sec" id="ven-reset">Restablecer</button>' + (tiene('reportes.exportar') ? botonesExport() : '') + '</div><div id="ven-lista" style="margin-top:10px"></div></div>';
  }
  setTimeout(function () {
    if (puedeCrear) iniciarMostrador();
    if (tiene('ventas.ver')) {
      $('ven-buscar').addEventListener('click', function () { venFiltros = valorFiltros($('ven-f')); venPag = 1; listarVentas(); });
      $('ven-reset').addEventListener('click', function () { venFiltros = {}; venPag = 1; cargar(); });
      enlazarExport($('vista'), '/reportes/exportar', function () { return Object.assign({ tabla: 'ventas_listado' }, venFiltros); });
      listarVentas();
    }
  }, 0);
  return Promise.resolve(h);
}
// Comprobante interno (no es boleta ni factura): se abre en una ventana lista para imprimir
function comprobanteHTML(v, paga) {
  var f = function (n) { return clp(n); };
  var filas = v.items.map(function (i) { return '<tr><td>' + esc(i.nombre) + '<br><small>' + esc(i.codigo) + '</small></td><td class="r">' + i.cantidad + '</td><td class="r">' + f(i.precio_unitario) + '</td><td class="r">' + f(i.subtotal) + '</td></tr>'; }).join('');
  var pago = (paga && v.metodo_pago === 'efectivo' && paga >= v.total) ? '<tr><td colspan="3">Pagó con</td><td class="r">' + f(paga) + '</td></tr><tr><td colspan="3">Vuelto</td><td class="r">' + f(paga - v.total) + '</td></tr>' : '';
  return '<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Comprobante N° ' + v.numero + '</title><style>body{font-family:Arial,sans-serif;font-size:13px;color:#111;max-width:340px;margin:16px auto}h1{font-size:17px;margin:0}h2{font-size:12px;font-weight:400;margin:2px 0 10px;color:#444}table{width:100%;border-collapse:collapse}td,th{padding:4px 2px;border-bottom:1px dashed #bbb;text-align:left;vertical-align:top}th{font-size:11px}.r{text-align:right}.t td{font-weight:700;font-size:15px;border-bottom:0}.aviso{margin-top:12px;font-size:11px;color:#444;text-align:center}.anulada{color:#b00;font-weight:700;text-align:center;margin:8px 0}@media print{button{display:none}}</style></head><body>' +
    '<h1>' + esc((ctx.empresa && ctx.empresa.nombre) || 'Comprobante') + '</h1><h2>Comprobante interno N° ' + v.numero + '</h2>' +
    '<div>Fecha: ' + fecha(v.creada) + '<br>Atendió: ' + esc(v.vendedor || '—') + (v.cliente ? '<br>Cliente: ' + esc(v.cliente) : '') + '<br>Pago: ' + esc(METODOS[v.metodo_pago] || v.metodo_pago) + '</div>' +
    (v.estado === 'anulada' ? '<div class="anulada">VENTA ANULADA</div>' : '') +
    '<table><thead><tr><th>Producto</th><th class="r">Cant.</th><th class="r">Precio</th><th class="r">Subtotal</th></tr></thead><tbody>' + filas + '</tbody><tfoot>' +
    (v.descuento ? '<tr><td colspan="3">Subtotal</td><td class="r">' + f(v.subtotal) + '</td></tr><tr><td colspan="3">Descuento' + (v.descuento_detalle ? ' (' + esc(v.descuento_detalle) + ')' : '') + '</td><td class="r">−' + f(v.descuento) + '</td></tr>' : '') +
    '<tr class="t"><td colspan="3">TOTAL</td><td class="r">' + f(v.total) + '</td></tr>' + pago + '</tfoot></table>' +
    '<p class="aviso">Comprobante interno. No es boleta ni factura.<br>Gracias por su compra.</p><script>window.onload=function(){setTimeout(function(){window.print()},250)}<\/script></body></html>';
}
function imprimirComprobante(v, paga) {
  var w = window.open('', '_blank', 'width=420,height=640');
  if (!w) { toast('El navegador bloqueó la ventana. Permite las ventanas emergentes para imprimir.', true); return; }
  w.document.open(); w.document.write(comprobanteHTML(v, paga)); w.document.close();
}
function ventaRegistrada(v, paga) {
  var vuelto = (v.metodo_pago === 'efectivo' && paga && paga >= v.total) ? '<p class="vuelto">Pagó con ' + clp(paga) + ' · Vuelto: ' + clp(paga - v.total) + '</p>' : '';
  var m = modal('Venta N° ' + v.numero + ' registrada', '<p style="font-size:22px;font-weight:700;margin:0 0 6px">Total ' + clp(v.total) + '</p>' + vuelto +
    '<p class="sub">El stock y la caja ya se actualizaron.</p><div class="row"><button class="btn" id="vr-imp">🖨️ Imprimir comprobante</button><button class="btn sec" id="vr-ok">Nueva venta</button></div>');
  m.querySelector('#vr-imp').addEventListener('click', function () { imprimirComprobante(v, paga); });
  m.querySelector('#vr-ok').addEventListener('click', function () { m.cerrar(); var b = $('v-buscar'); if (b) b.focus(); });
}
function agregarAlCarro(x) {
  var ya = carrito.filter(function (c) { return c.id === x.id; })[0];
  if (ya) { if (ya.cantidad < x.stock) ya.cantidad++; else toast('No hay más stock disponible de ese producto', true); }
  else carrito.push({ id: x.id, codigo: x.codigo, nombre: x.nombre, precio: x.precio, stock: x.stock, cantidad: 1 });
  if (x.stock_minimo != null && x.stock <= x.stock_minimo) toast('Quedan pocas unidades de «' + x.nombre + '» (' + x.stock + ').');
  pintarCarro();
}
var ultimaPaga = 0;
function iniciarMostrador() {
  var tmr = null;
  get('/caja/actual').catch(function () { return null; }).then(function (c) {
    if (c && !c.abierta) $('v-caja').innerHTML = '<div class="nota">La caja está cerrada. Si la empresa exige caja abierta para vender, ábrela primero en «Gestión de caja».</div>';
  });
  $('v-buscar').addEventListener('keydown', function (e) {     // Enter (o lector de código de barras): agrega el producto de código exacto o el único resultado
    if (e.key !== 'Enter') return;
    e.preventDefault(); clearTimeout(tmr);
    var q = this.value.trim(); if (!q) return;
    get('/ventas/buscar', { q: q }).then(function (r) {
      var ok = r.items.filter(function (i) { return !(i.stock_inicializado === false || i.stock <= 0); });
      var exacto = ok.filter(function (i) { return String(i.codigo).toLowerCase() === q.toLowerCase(); })[0];
      var x = exacto || (ok.length === 1 ? ok[0] : null);
      if (x) { agregarAlCarro(x); $('v-buscar').value = ''; $('v-res').innerHTML = ''; $('v-buscar').focus(); }
      else if (!ok.length) toast('No hay productos con stock para «' + q + '».', true);
      else toast('Hay varios resultados: elige uno de la lista.', true);
    }, function (er) { toast(er.message, true); });
  });
  $('v-buscar').addEventListener('input', function () {
    clearTimeout(tmr); var q = this.value.trim();
    if (!q) { $('v-res').innerHTML = ''; return; }
    tmr = setTimeout(function () {
      get('/ventas/buscar', { q: q }).then(function (r) {
        $('v-res').innerHTML = r.items.length ? '<div class="scroll"><table><tbody>' + r.items.map(function (x) {
          var sinStock = x.stock_inicializado === false || x.stock <= 0;
          return '<tr><td>' + esc(x.codigo) + '</td><td>' + esc(x.nombre) + '</td><td class="num">' + clp(x.precio) + '</td><td class="num">' + (x.stock_inicializado === false ? 'sin stock registrado' : num(x.stock) + ' disp.') + '</td><td class="num"><button class="btn mini" data-add="' + x.id + '"' + (sinStock ? ' disabled' : '') + '>Agregar</button></td></tr>';
        }).join('') + '</tbody></table></div>' : '<div class="vacio">Sin resultados.</div>';
        Array.prototype.forEach.call($('v-res').querySelectorAll('[data-add]'), function (b) {
          b.addEventListener('click', function () {
            var x = r.items.filter(function (i) { return String(i.id) === b.getAttribute('data-add'); })[0];
            var ya = carrito.filter(function (c) { return c.id === x.id; })[0];
            if (ya) { if (ya.cantidad < x.stock) ya.cantidad++; else toast('No hay más stock disponible de ese producto', true); } else carrito.push({ id: x.id, codigo: x.codigo, nombre: x.nombre, precio: x.precio, stock: x.stock, cantidad: 1 });
            pintarCarro();
          });
        });
      }, function (e) { $('v-res').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
    }, 250);
  });
  pintarCarro();
}
function pintarCarro() {
  var sub = carrito.reduce(function (s, c) { return s + c.precio * c.cantidad; }, 0);
  var h = '<h3>Detalle</h3>' + tabla(['Producto', '#Precio', '#Cantidad', '#Subtotal', ''], carrito.map(function (c, i) {
    return '<tr><td>' + esc(c.codigo) + ' · ' + esc(c.nombre) + '</td><td class="num">' + clp(c.precio) + '</td><td class="num"><input type="number" min="1" max="' + c.stock + '" value="' + c.cantidad + '" data-q="' + i + '" style="width:80px"></td><td class="num">' + clp(c.precio * c.cantidad) +
      '</td><td class="num"><button class="btn sec mini" data-rm="' + i + '">Quitar</button></td></tr>';
  }), 'Aún no agregaste productos.');
  if (carrito.length) {
    h += '<div class="filtros" style="margin-top:10px"><label>Método de pago<select id="v-metodo">' + opciones(Object.keys(METODOS).map(function (k) { return [k, METODOS[k]]; }), 'efectivo') + '</select></label>' +
      '<label>Cliente (opcional)<input id="v-cliente" maxlength="100"></label>' +
      (tiene('ventas.descuento') ? '<label>Descuento<select id="v-dtipo"><option value="">Sin descuento</option><option value="porcentaje">Porcentaje (%)</option><option value="monto">Monto (CLP)</option></select></label><label>Valor del descuento<input id="v-dval" type="number" min="0" value="0"></label>' : '') +
      '<label id="v-pl">Paga con (solo efectivo)<input id="v-paga" type="number" min="0" placeholder="Monto recibido"></label></div>' +
      '<div class="row" style="justify-content:space-between"><b style="font-size:18px">Subtotal: ' + clp(sub) + '</b><span class="row"><button class="btn sec" id="v-vaciar">Vaciar</button><button class="btn" id="v-confirmar">Confirmar venta</button></span></div><div id="v-msg"></div>';
  }
  $('v-carro').innerHTML = h;
  Array.prototype.forEach.call($('v-carro').querySelectorAll('[data-q]'), function (el) { el.addEventListener('change', function () { var c = carrito[Number(el.getAttribute('data-q'))]; c.cantidad = Math.max(1, Math.min(c.stock, parseInt(el.value, 10) || 1)); pintarCarro(); }); });
  Array.prototype.forEach.call($('v-carro').querySelectorAll('[data-rm]'), function (el) { el.addEventListener('click', function () { carrito.splice(Number(el.getAttribute('data-rm')), 1); pintarCarro(); }); });
  if (carrito.length) {
    var ajustarPaga = function () { $('v-pl').style.display = $('v-metodo').value === 'efectivo' ? '' : 'none'; };
    $('v-metodo').addEventListener('change', ajustarPaga); ajustarPaga();
    $('v-vaciar').addEventListener('click', function () { carrito = []; pintarCarro(); });
    $('v-confirmar').addEventListener('click', function () {
      var btn = this, d = { metodo_pago: $('v-metodo').value, cliente: $('v-cliente').value, items: carrito.map(function (c) { return { producto_id: c.id, cantidad: c.cantidad }; }) };
      if ($('v-dtipo') && $('v-dtipo').value) { d.descuento_tipo = $('v-dtipo').value; d.descuento_valor = Number($('v-dval').value) || 0; }
      btn.disabled = true;
      var paga = Number($('v-paga') && $('v-paga').value) || 0;
      api('POST', '/ventas', d).then(function (v) {
        carrito = []; cargar(); ventaRegistrada(v, paga);
      }, function (e) { btn.disabled = false; $('v-msg').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
    });
  }
}
function listarVentas() {
  get('/ventas', Object.assign({}, venFiltros, { pagina: venPag })).then(function (r) {
    $('ven-lista').innerHTML = tabla(['N°', 'Fecha', 'Vendedor', 'Cliente', 'Pago', '#Descuento', '#Total', 'Estado', ''], r.items.map(function (v) {
      return '<tr><td>' + v.numero + '</td><td>' + fecha(v.creada) + '</td><td>' + esc(v.vendedor) + '</td><td>' + esc(v.cliente) + '</td><td>' + esc(METODOS[v.metodo_pago] || v.metodo_pago) + '</td><td class="num">' + clp(v.descuento) + '</td><td class="num">' + clp(v.total) +
        '</td><td>' + (v.estado === 'anulada' ? badge('Anulada', 'b-rojo') : badge('Completada')) + '</td><td class="num"><button class="btn sec mini" data-v="' + v.id + '">Ver</button></td></tr>';
    }), 'No hay ventas con esos filtros.') + paginador(r.total, r.pagina, r.por_pagina, function (n) { venPag = n; listarVentas(); }, 'ven-pag', 'Ventas');
    Array.prototype.forEach.call($('ven-lista').querySelectorAll('[data-v]'), function (b) { b.addEventListener('click', function () { detalleVenta(b.getAttribute('data-v')); }); });
  }, function (e) { $('ven-lista').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
}
function detalleVenta(id) {
  get('/ventas/' + id).then(function (v) {
    var m = modal('Venta N° ' + v.numero, '<dl><dt>Fecha</dt><dd>' + fecha(v.creada) + '</dd><dt>Vendedor</dt><dd>' + esc(v.vendedor) + '</dd><dt>Cliente</dt><dd>' + esc(v.cliente || '—') + '</dd><dt>Método de pago</dt><dd>' + esc(METODOS[v.metodo_pago] || v.metodo_pago) +
      '</dd><dt>Estado</dt><dd>' + (v.estado === 'anulada' ? badge('Anulada', 'b-rojo') : badge('Completada')) + '</dd>' +
      (v.estado === 'anulada' ? '<dt>Anulación</dt><dd>' + esc(v.motivo_anulacion) + ' · por ' + esc(v.anulada_por) + ' · ' + fecha(v.anulada_en) + '</dd>' : '') + '</dl>' +
      tabla(['Producto', '#Precio', '#Cant.', '#Subtotal'], v.items.map(function (i) { return '<tr><td>' + esc(i.codigo) + ' · ' + esc(i.nombre) + '</td><td class="num">' + clp(i.precio_unitario) + '</td><td class="num">' + i.cantidad + '</td><td class="num">' + clp(i.subtotal) + '</td></tr>'; })) +
      '<p style="text-align:right">Subtotal ' + clp(v.subtotal) + (v.descuento ? ' · Descuento −' + clp(v.descuento) + (v.descuento_detalle ? ' (' + esc(v.descuento_detalle) + ')' : '') : '') + '<br><b style="font-size:18px">Total ' + clp(v.total) + '</b></p>' +
      '<div class="row"><button class="btn" id="v-imprimir">🖨️ Imprimir comprobante</button>' + (v.estado === 'completada' && tiene('ventas.anular') ? '<button class="btn peligro" id="v-anular">Anular venta</button>' : '') + '<button class="btn sec" id="v-cerrar">Cerrar</button></div>', true);
    m.querySelector('#v-cerrar').addEventListener('click', m.cerrar);
    m.querySelector('#v-imprimir').addEventListener('click', function () { imprimirComprobante(v, 0); });
    var a = m.querySelector('#v-anular');
    if (a) a.addEventListener('click', function () {
      m.cerrar();
      confirmar('Anular venta N° ' + v.numero, 'Se devolverá el stock y se descontará de la caja. Esta acción queda registrada y no se puede deshacer.', 'Anular venta', function (motivo) {
        return api('POST', '/ventas/' + v.id + '/anular', { motivo: motivo }).then(function () { toast('Venta anulada'); cargar(); });
      }, 'Motivo de la anulación');
    });
  }, function (e) { toast(e.message, true); });
}
