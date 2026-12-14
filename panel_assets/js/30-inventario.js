'use strict';
// Panel de gestión · inventario
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ INVENTARIO
var invFiltros = {}, invPag = 1, movPag = 1, movFiltros = {};
function vInventario() {
  return Promise.all([get('/inventario/resumen'), get('/inventario/alertas'), get('/catalogo/opciones')]).then(function (r) {
    var s = r[0], a = r[1], op = r[2];
    var h = '<div class="top"><div><h2>Inventario</h2><p class="sub">Entradas, salidas y ajustes con responsable y motivo. Las ventas descuentan stock automáticamente.</p></div>' +
      '<div class="row">' + botonesExport('/inventario/exportar', {}, 'inventario.exportar') + '</div></div>';
    h += '<div class="grid kpis">' + kpi('Productos activos', num(s.activos), num(s.inactivos) + ' inactivos') + kpi('Unidades en stock', num(s.unidades)) + kpi('Valor a precio de venta', clp(s.valor_precio_venta)) +
      kpi('Agotados', s.agotados, '', s.agotados > 0) + kpi('Stock bajo', s.stock_bajo, 'bajo el mínimo', s.stock_bajo > 0) + kpi('Movimientos de hoy', s.movimientos_hoy) + '</div>';
    if (a.sin_inicializar) h += '<div class="nota">' + a.sin_inicializar + ' producto(s) todavía no tienen el stock registrado. Hasta que lo registres no se controlan ni se pueden vender. Usa «Ajuste» para ingresar el conteo real.</div>';
    if (a.agotados.length || a.bajos.length) {
      h += '<h3>Alertas</h3><div class="card">' + tabla(['Alerta', 'Código', 'Producto', 'Ubicación', '#Stock', '#Mínimo'],
        a.agotados.map(function (x) { return '<tr><td>' + badge('Agotado', 'b-rojo').replace('">', '"><i class="dot rojo"></i>') + '</td><td>' + esc(x.codigo) + '</td><td>' + esc(x.nombre) + '</td><td>' + esc(x.ubicacion) + '</td><td class="num">' + x.stock + '</td><td class="num">' + x.stock_minimo + '</td></tr>'; })
          .concat(a.bajos.map(function (x) { return '<tr><td>' + badge('Stock bajo', 'b-ama').replace('">', '"><i class="dot ama"></i>') + '</td><td>' + esc(x.codigo) + '</td><td>' + esc(x.nombre) + '</td><td>' + esc(x.ubicacion) + '</td><td class="num">' + x.stock + '</td><td class="num">' + x.stock_minimo + '</td></tr>'; }))) + '</div>';
    }
    h += '<h3>Productos y stock</h3><div class="card"><div class="filtros" id="inv-f"><label>Nombre o código<input data-f="q" value="' + esc(invFiltros.q || '') + '"></label>' +
      '<label>Categoría<select data-f="categoria">' + opciones(op.categorias, invFiltros.categoria, 'Todas') + '</select></label>' +
      '<label>Disponibilidad<select data-f="stock">' + opciones([['con', 'Con stock'], ['sin', 'Sin stock'], ['bajo', 'Stock bajo'], ['sin_inicializar', 'Sin stock registrado']], invFiltros.stock, 'Todas') + '</select></label>' +
      '<label>Ubicación<input data-f="ubicacion" value="' + esc(invFiltros.ubicacion || '') + '"></label></div>' +
      '<div class="row"><button class="btn" id="inv-buscar">Buscar</button><button class="btn sec" id="inv-reset">Restablecer</button></div><div id="inv-lista" style="margin-top:10px"></div></div>';
    h += '<h3>Historial de movimientos</h3><div class="card"><div class="filtros" id="mov-f"><label>Desde<input type="date" data-f="desde" value="' + esc(movFiltros.desde || '') + '"></label><label>Hasta<input type="date" data-f="hasta" value="' + esc(movFiltros.hasta || '') + '"></label>' +
      '<label>Tipo<select data-f="tipo">' + opciones(Object.keys(TIPO_MOV).map(function (k) { return [k, TIPO_MOV[k]]; }), movFiltros.tipo, 'Todos') + '</select></label>' +
      '<div class="filtros-acc"><button class="btn" id="mov-buscar">Filtrar</button><button class="btn sec" id="mov-reset">Restablecer</button></div></div><div id="mov-lista" class="sep-lista"></div></div>';
    setTimeout(function () {
      $('inv-buscar').addEventListener('click', function () { invFiltros = valorFiltros($('inv-f')); invPag = 1; listarInv(); });
      $('inv-reset').addEventListener('click', function () { invFiltros = {}; invPag = 1; cargar(); });
      $('mov-buscar').addEventListener('click', function () { movFiltros = valorFiltros($('mov-f')); movPag = 1; listarMov(); });
      $('mov-reset').addEventListener('click', function () { movFiltros = {}; movPag = 1; cargar(); });
      enlazarExport($('vista'), '/inventario/exportar', function () { return {}; });
      listarInv(); listarMov();
    }, 0);
    return h;
  });
}
function listarInv() {
  get('/inventario/productos', Object.assign({ estado: 'activo' }, invFiltros, { pagina: invPag })).then(function (r) {
    var mover = tiene('inventario.mover'), ajustar = tiene('inventario.ajustar'), mapa = {};
    r.items.forEach(function (x) { mapa[x.id] = x; });
    $('inv-lista').innerHTML = tabla(['Código', 'Producto', 'Ubicación', '#Stock', '#Mínimo', ''], r.items.map(function (x) {
      return '<tr><td>' + esc(x.codigo) + '</td><td>' + esc(x.nombre) + '</td><td>' + esc(x.ubicacion) + '</td><td class="num">' + stockTxt(x) + '</td><td class="num">' + x.stock_minimo + '</td><td class="num">' +
        (mover ? '<button class="btn sec mini" data-m="entrada:' + x.id + '">Entrada</button> <button class="btn sec mini" data-m="salida:' + x.id + '">Salida</button> ' : '') +
        (ajustar ? '<button class="btn sec mini" data-m="ajuste:' + x.id + '">Ajuste</button> <button class="btn sec mini" data-m="minimo:' + x.id + '">Mínimo</button>' : '') + '</td></tr>';
    }), 'No hay productos con esos filtros.') + paginador(r.total, r.pagina, r.por_pagina, function (n) { invPag = n; listarInv(); }, 'inv-pag', 'Productos y stock');
    Array.prototype.forEach.call($('inv-lista').querySelectorAll('[data-m]'), function (b) {
      b.addEventListener('click', function () { var t = b.getAttribute('data-m').split(':'); formMovimiento(t[0], mapa[t[1]]); });
    });
  }, function (e) { $('inv-lista').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
}
function formMovimiento(tipo, x) {
  var titulo = { entrada: 'Registrar entrada', salida: 'Registrar salida', ajuste: 'Ajuste manual de stock', minimo: 'Stock mínimo' }[tipo];
  var info = '<p><b>' + esc(x.nombre) + '</b> (' + esc(x.codigo) + ') · stock actual: ' + (x.stock_inicializado ? num(x.stock) : 'sin registrar') + '</p>';
  var campos = tipo === 'minimo' ? [{ n: 'minimo', l: 'Stock mínimo', t: 'number', req: 1, min: 0, v: x.stock_minimo, ayuda: 'Se alertará cuando el stock llegue a este número o menos.' }]
    : tipo === 'ajuste' ? [{ n: 'stock', l: 'Stock real contado', t: 'number', req: 1, min: 0, v: x.stock_inicializado ? x.stock : '' }, { n: 'motivo', l: 'Motivo del ajuste', req: 1, max: 300, ph: 'Ej: conteo físico, merma, error de registro' }]
      : [{ n: 'cantidad', l: 'Cantidad', t: 'number', req: 1, min: 1 }, { n: 'motivo', l: tipo === 'salida' ? 'Motivo de la salida' : 'Motivo / referencia', req: tipo === 'salida', max: 300, ph: tipo === 'entrada' ? 'Ej: compra a proveedor' : 'Ej: merma, uso interno' }];
  formulario(titulo, campos, 'Guardar', function (d, m) {
    return api('POST', '/inventario/' + x.id + '/' + tipo, d).then(function () { m.cerrar(); toast('Inventario actualizado'); cargar(); });
  }, info);
}
function listarMov() {
  get('/inventario/movimientos', Object.assign({}, movFiltros, { pagina: movPag })).then(function (r) {
    $('mov-lista').innerHTML = tabla(['Fecha', 'Producto', 'Tipo', '#Cantidad', '#Stock antes', '#Stock después', 'Motivo', 'Responsable'], r.items.map(function (m) {
      return '<tr><td>' + fecha(m.creado) + '</td><td>' + esc(m.codigo) + ' · ' + esc(m.nombre) + '</td><td>' + esc(TIPO_MOV[m.tipo] || m.tipo) + '</td><td class="num">' + (m.cantidad > 0 ? '+' : '') + m.cantidad + '</td><td class="num">' + m.stock_antes + '</td><td class="num">' + m.stock_despues +
        '</td><td>' + esc(m.motivo) + '</td><td>' + esc(m.usuario) + '</td></tr>';
    }), 'No hay movimientos en este período.') + paginador(r.total, r.pagina, r.por_pagina, function (n) { movPag = n; listarMov(); }, 'mov-pag', 'Movimientos');
  }, function (e) { $('mov-lista').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
}
