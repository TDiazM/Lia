'use strict';
// Panel de gestión · compras
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ COMPRAS Y PROVEEDORES
var comFiltros = {}, comPag = 1, proveedores = [];
function vCompras() {
  var gestion = tiene('compras.gestionar');
  return get('/proveedores', { estado: 'todos' }).then(function (r) {
    proveedores = r.items;
    var h = '<div class="top"><div><h2>Compras y proveedores</h2><p class="sub">Registra lo que compras a tus proveedores: al recibirlo, el stock sube solo y queda en el historial de movimientos.</p></div>' +
      (gestion ? '<div class="row"><button class="btn" id="com-nueva">+ Nueva compra</button><button class="btn sec" id="prov-nuevo">+ Nuevo proveedor</button></div>' : '') + '</div>';
    h += '<h3>Compras</h3><div class="card"><div class="filtros" id="com-f"><label>Desde<input type="date" data-f="desde" value="' + esc(comFiltros.desde || '') + '"></label><label>Hasta<input type="date" data-f="hasta" value="' + esc(comFiltros.hasta || '') + '"></label>' +
      '<label>Proveedor<select data-f="proveedor_id">' + opciones(proveedores.map(function (p) { return [String(p.id), p.nombre]; }), comFiltros.proveedor_id, 'Todos') + '</select></label>' +
      '<label>Estado<select data-f="estado">' + opciones([['recibida', 'Recibidas'], ['anulada', 'Anuladas']], comFiltros.estado, 'Todas') + '</select></label>' +
      '<div class="filtros-acc"><button class="btn" id="com-buscar">Filtrar</button><button class="btn sec" id="com-reset">Restablecer</button></div></div><div id="com-lista" class="sep-lista"></div></div>';
    h += '<h3>Proveedores</h3><div class="card" id="prov-lista">' + tablaProveedores() + '</div>';
    setTimeout(function () {
      $('com-buscar').addEventListener('click', function () { comFiltros = valorFiltros($('com-f')); comPag = 1; listarCompras(); });
      $('com-reset').addEventListener('click', function () { comFiltros = {}; comPag = 1; cargar(); });
      if (gestion) {
        $('com-nueva').addEventListener('click', formCompra);
        $('prov-nuevo').addEventListener('click', function () { formProveedor(null); });
        enlazarProveedores();
      }
      listarCompras();
    }, 0);
    return h;
  });
}
function tablaProveedores() {
  var gestion = tiene('compras.gestionar');
  return tabla(['Proveedor', 'RUT', 'Contacto', 'Teléfono', '#Compras', '#Total comprado', 'Estado', ''], proveedores.map(function (p) {
    return '<tr><td><b>' + esc(p.nombre) + '</b></td><td>' + esc(p.rut) + '</td><td>' + esc(p.contacto) + (p.correo ? '<br><small>' + esc(p.correo) + '</small>' : '') + '</td><td>' + esc(p.telefono) + '</td><td class="num">' + p.compras + '</td><td class="num">' + clp(p.total_comprado) + '</td><td>' + (p.activo ? badge('Activo') : badge('Inactivo', 'b-gris')) + '</td>' +
      '<td class="num">' + (gestion ? '<button class="btn sec mini" data-pe="' + p.id + '">Editar</button> <button class="btn sec mini" data-pa="' + p.id + '">' + (p.activo ? 'Desactivar' : 'Activar') + '</button>' : '') + '</td></tr>';
  }), 'Aún no tienes proveedores. Crea el primero con «Nuevo proveedor».');
}
function enlazarProveedores() {
  var raiz = $('prov-lista');
  Array.prototype.forEach.call(raiz.querySelectorAll('[data-pe]'), function (b) { b.addEventListener('click', function () { formProveedor(proveedores.filter(function (p) { return String(p.id) === b.getAttribute('data-pe'); })[0]); }); });
  Array.prototype.forEach.call(raiz.querySelectorAll('[data-pa]'), function (b) {
    b.addEventListener('click', function () {
      var p = proveedores.filter(function (x) { return String(x.id) === b.getAttribute('data-pa'); })[0];
      api('POST', '/proveedores/' + p.id + '/estado', { activo: !p.activo }).then(function () { toast(p.activo ? 'Proveedor desactivado' : 'Proveedor activado'); cargar(); }, function (e) { toast(e.message, true); });
    });
  });
}
function formProveedor(p) {
  formulario(p ? 'Editar proveedor' : 'Nuevo proveedor', [
    { n: 'nombre', l: 'Nombre', req: true, max: 120, v: p && p.nombre }, { n: 'rut', l: 'RUT', max: 20, v: p && p.rut },
    { n: 'contacto', l: 'Persona de contacto', max: 100, v: p && p.contacto }, { n: 'telefono', l: 'Teléfono', max: 40, v: p && p.telefono },
    { n: 'correo', l: 'Correo', max: 120, v: p && p.correo }, { n: 'notas', l: 'Notas', max: 300, v: p && p.notas }
  ], p ? 'Guardar cambios' : 'Crear proveedor', function (d, m) {
    return (p ? api('PUT', '/proveedores/' + p.id, d) : api('POST', '/proveedores', d)).then(function () { m.cerrar(); toast(p ? 'Proveedor actualizado' : 'Proveedor creado'); cargar(); });
  });
}
function listarCompras() {
  get('/compras', Object.assign({}, comFiltros, { pagina: comPag })).then(function (r) {
    $('com-lista').innerHTML = tabla(['N°', 'Fecha', 'Proveedor', 'N° documento', '#Unidades', '#Total', 'Estado', ''], r.items.map(function (c) {
      return '<tr><td>' + c.numero + '</td><td>' + fecha(c.creada) + '</td><td>' + esc(c.proveedor) + '</td><td>' + esc(c.documento) + '</td><td class="num">' + num(c.unidades) + '</td><td class="num">' + clp(c.total) + '</td><td>' + (c.estado === 'anulada' ? badge('Anulada', 'b-rojo') : badge('Recibida')) + '</td><td class="num"><button class="btn sec mini" data-c="' + c.id + '">Ver</button></td></tr>';
    }), 'No hay compras con esos filtros.') + paginador(r.total, r.pagina, r.por_pagina, function (n) { comPag = n; listarCompras(); }, 'com-pag', 'Compras');
    Array.prototype.forEach.call($('com-lista').querySelectorAll('[data-c]'), function (b) { b.addEventListener('click', function () { detalleCompra(b.getAttribute('data-c')); }); });
  }, function (e) { $('com-lista').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
}
function detalleCompra(id) {
  get('/compras/' + id).then(function (c) {
    var m = modal('Compra N° ' + c.numero, '<dl><dt>Fecha</dt><dd>' + fecha(c.creada) + '</dd><dt>Proveedor</dt><dd>' + esc(c.proveedor) + '</dd><dt>N° documento</dt><dd>' + esc(c.documento || '—') + '</dd><dt>Registrada por</dt><dd>' + esc(c.usuario) + '</dd>' +
      (c.observacion ? '<dt>Observación</dt><dd>' + esc(c.observacion) + '</dd>' : '') + '<dt>Estado</dt><dd>' + (c.estado === 'anulada' ? badge('Anulada', 'b-rojo') : badge('Recibida')) + '</dd>' +
      (c.estado === 'anulada' ? '<dt>Anulación</dt><dd>' + esc(c.motivo_anulacion) + ' · por ' + esc(c.anulada_por) + ' · ' + fecha(c.anulada_en) + '</dd>' : '') + '</dl>' +
      tabla(['Producto', '#Cant.', '#Costo unit.', '#Subtotal'], c.items.map(function (i) { return '<tr><td>' + esc(i.codigo) + ' · ' + esc(i.nombre) + '</td><td class="num">' + i.cantidad + '</td><td class="num">' + clp(i.costo_unitario) + '</td><td class="num">' + clp(i.subtotal) + '</td></tr>'; })) +
      '<p style="text-align:right"><b style="font-size:18px">Total ' + clp(c.total) + '</b></p><div class="row">' + (c.estado === 'recibida' && tiene('compras.gestionar') ? '<button class="btn peligro" id="c-anular">Anular compra</button>' : '') + '<button class="btn sec" id="c-cerrar">Cerrar</button></div>', true);
    m.querySelector('#c-cerrar').addEventListener('click', m.cerrar);
    var a = m.querySelector('#c-anular');
    if (a) a.addEventListener('click', function () {
      m.cerrar();
      confirmar('Anular compra N° ' + c.numero, 'Se descontará del inventario lo que esta compra sumó. Si parte de esa mercadería ya se vendió, no se podrá anular.', 'Anular compra', function (motivo) {
        return api('POST', '/compras/' + c.id + '/anular', { motivo: motivo }).then(function () { toast('Compra anulada'); cargar(); });
      }, 'Motivo de la anulación');
    });
  }, function (e) { toast(e.message, true); });
}
function formCompra() {
  var activos = proveedores.filter(function (p) { return p.activo; });
  if (!activos.length) { toast('Primero crea un proveedor activo.', true); return; }
  var lineas = [], tmr = null;
  var m = modal('Nueva compra', '<div class="form"><div class="form2"><label>Proveedor *<select id="nc-prov">' + opciones(activos.map(function (p) { return [String(p.id), p.nombre]; }), String(activos[0].id)) + '</select></label>' +
    '<label>N° de documento del proveedor<input id="nc-doc" maxlength="40" placeholder="Factura o guía (opcional)"></label>' +
    '<label style="grid-column:1/-1">Observación<input id="nc-obs" maxlength="300"></label></div>' +
    '<label>Buscar producto por nombre o código<input id="nc-buscar" autocomplete="off" placeholder="Escribe para buscar…"></label><div id="nc-res"></div>' +
    '<div id="nc-lineas" class="lineas-compra"></div><div id="nc-msg"></div><div class="row" style="justify-content:space-between"><b id="nc-total" style="font-size:18px"></b><span class="row"><button class="btn" id="nc-ok">Registrar compra</button><button class="btn sec" id="nc-no">Cancelar</button></span></div></div>', true);
  function totales() {      // actualiza subtotales y total sin redibujar (así no se pierde el cursor al pasar de un campo a otro)
    $('nc-total').textContent = 'Total: ' + clp(lineas.reduce(function (s, l) { return s + l.cantidad * l.costo; }, 0));
    Array.prototype.forEach.call($('nc-lineas').querySelectorAll('[data-sub]'), function (td) { var l = lineas[Number(td.getAttribute('data-sub'))]; td.textContent = clp(l.cantidad * l.costo); });
  }
  function pintar() {
    var tot = lineas.reduce(function (s, l) { return s + l.cantidad * l.costo; }, 0);
    $('nc-lineas').innerHTML = tabla(['Producto', '#Cantidad', '#Costo unitario', '#Subtotal', ''], lineas.map(function (l, i) {
      return '<tr><td>' + esc(l.codigo) + ' · ' + esc(l.nombre) + '</td><td class="num"><input type="number" min="1" value="' + l.cantidad + '" data-nq="' + i + '"></td><td class="num"><input type="number" min="0" value="' + l.costo + '" data-nc="' + i + '"></td><td class="num" data-sub="' + i + '">' + clp(l.cantidad * l.costo) + '</td><td class="num"><button class="btn sec mini" data-nr="' + i + '">Quitar</button></td></tr>';
    }), 'Busca y agrega los productos que recibiste.');
    $('nc-total').textContent = 'Total: ' + clp(tot);
    Array.prototype.forEach.call($('nc-lineas').querySelectorAll('[data-nq]'), function (el) { el.addEventListener('change', function () { lineas[Number(el.getAttribute('data-nq'))].cantidad = Math.max(1, Number(el.value) || 1); totales(); }); });
    Array.prototype.forEach.call($('nc-lineas').querySelectorAll('[data-nc]'), function (el) { el.addEventListener('change', function () { lineas[Number(el.getAttribute('data-nc'))].costo = Math.max(0, Number(el.value) || 0); totales(); }); });
    Array.prototype.forEach.call($('nc-lineas').querySelectorAll('[data-nr]'), function (el) { el.addEventListener('click', function () { lineas.splice(Number(el.getAttribute('data-nr')), 1); pintar(); }); });
  }
  pintar();
  $('nc-buscar').addEventListener('input', function () {
    clearTimeout(tmr); var q = this.value.trim();
    if (!q) { $('nc-res').innerHTML = ''; return; }
    tmr = setTimeout(function () {
      get('/inventario/productos', { q: q, por_pagina: 8 }).then(function (r) {
        $('nc-res').innerHTML = r.items.length ? '<div class="scroll"><table><tbody>' + r.items.map(function (x) { return '<tr><td>' + esc(x.codigo) + '</td><td>' + esc(x.nombre) + '</td><td class="num">stock ' + num(x.stock) + '</td><td class="num"><button class="btn mini" data-na="' + x.id + '">Agregar</button></td></tr>'; }).join('') + '</tbody></table></div>' : '<div class="vacio">Sin resultados.</div>';
        Array.prototype.forEach.call($('nc-res').querySelectorAll('[data-na]'), function (b) {
          b.addEventListener('click', function () {
            var x = r.items.filter(function (i) { return String(i.id) === b.getAttribute('data-na'); })[0];
            var ya = lineas.filter(function (l) { return l.id === x.id; })[0];
            if (ya) ya.cantidad++; else lineas.push({ id: x.id, codigo: x.codigo, nombre: x.nombre, cantidad: 1, costo: 0 });
            $('nc-buscar').value = ''; $('nc-res').innerHTML = ''; pintar(); $('nc-buscar').focus();
          });
        });
      }, function (e) { $('nc-res').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
    }, 250);
  });
  m.querySelector('#nc-no').addEventListener('click', m.cerrar);
  m.querySelector('#nc-ok').addEventListener('click', function () {
    var btn = this;
    if (!lineas.length) { $('nc-msg').innerHTML = '<div class="aviso">Agrega al menos un producto.</div>'; return; }
    btn.disabled = true;
    api('POST', '/compras', { proveedor_id: Number($('nc-prov').value), documento: $('nc-doc').value, observacion: $('nc-obs').value,
      items: lineas.map(function (l) { return { producto_id: l.id, cantidad: l.cantidad, costo_unitario: l.costo }; }) })
      .then(function (c) { m.cerrar(); toast('Compra N° ' + c.numero + ' registrada · el stock ya se actualizó'); cargar(); }, function (e) { btn.disabled = false; $('nc-msg').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
  });
}
