'use strict';
// Panel de gestión · catalogo
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ CATÁLOGO
var catFiltros = {}, catPag = 1;
function vCatalogo() {
  return get('/catalogo/opciones').then(function (op) {
    var h = '<div class="top"><div><h2>Catálogo</h2><p class="sub">Productos de la empresa. El stock se modifica desde Inventario.</p></div>' +
      (tiene('catalogo.editar') ? '<button class="btn" id="cat-nuevo">+ Nuevo producto</button>' : '') + '</div>';
    var f = catFiltros;
    h += '<div class="card"><div class="filtros" id="cat-f">' +
      '<label>Nombre o código<input data-f="q" value="' + esc(f.q || '') + '"></label>' +
      '<label>Categoría<select data-f="categoria">' + opciones(op.categorias, f.categoria, 'Todas') + '</select></label>' +
      '<label>Marca<select data-f="marca">' + opciones(op.marcas, f.marca, 'Todas') + '</select></label>' +
      '<label>Precio mínimo<input data-f="precio_min" type="number" min="0" value="' + esc(f.precio_min || '') + '"></label>' +
      '<label>Precio máximo<input data-f="precio_max" type="number" min="0" value="' + esc(f.precio_max || '') + '"></label>' +
      '<label>Disponibilidad<select data-f="stock">' + opciones([['con', 'Con stock'], ['sin', 'Sin stock'], ['bajo', 'Stock bajo'], ['sin_inicializar', 'Sin stock registrado']], f.stock, 'Todas') + '</select></label>' +
      '<label>Ubicación<input data-f="ubicacion" value="' + esc(f.ubicacion || '') + '"></label>' +
      '<label>Compatibilidad (vehículo)<input data-f="compatibilidad" value="' + esc(f.compatibilidad || '') + '"></label>' +
      '<label>Estado<select data-f="estado">' + opciones([['activo', 'Activos'], ['inactivo', 'Inactivos'], ['todos', 'Todos']], f.estado || 'activo') + '</select></label>' +
      '</div><div class="row"><button class="btn" id="cat-buscar">Buscar</button><button class="btn sec" id="cat-reset">Restablecer filtros</button></div></div>' +
      '<div id="cat-lista" style="margin-top:12px"><div class="vacio">Cargando…</div></div>';
    setTimeout(function () {
      var cont = $('cat-f');
      $('cat-buscar').addEventListener('click', function () { catFiltros = valorFiltros(cont); catPag = 1; listarCatalogo(); });
      $('cat-reset').addEventListener('click', function () { catFiltros = {}; catPag = 1; cargar(); });
      cont.addEventListener('keydown', function (e) { if (e.key === 'Enter') $('cat-buscar').click(); });
      var nuevo = $('cat-nuevo'); if (nuevo) nuevo.addEventListener('click', function () { formProducto(null); });
      listarCatalogo();
    }, 0);
    return h;
  });
}
function listarCatalogo() {
  var p = Object.assign({}, catFiltros, { pagina: catPag });
  get('/catalogo', p).then(function (r) {
    var puedeEd = tiene('catalogo.editar');
    $('cat-lista').innerHTML = '<div class="card">' + tabla(['Código', 'Producto', 'Categoría', 'Marca', '#Precio', 'Ubicación', '#Stock', 'Estado', ''], r.items.map(function (x) {
      return '<tr><td>' + esc(x.codigo) + '</td><td><b>' + esc(x.nombre) + '</b>' + (x.compatibilidad ? '<br><small>' + esc(x.compatibilidad) + '</small>' : '') + '</td><td>' + esc(x.categoria) + '</td><td>' + esc(x.marca) + '</td><td class="num">' + clp(x.precio) +
        '</td><td>' + esc(x.ubicacion) + '</td><td class="num">' + stockTxt(x) + '</td><td>' + (x.estado === 'activo' ? badge('Activo') : badge('Inactivo', 'b-gris')) + '</td><td class="num">' +
        (puedeEd ? '<button class="btn sec mini" data-ed="' + x.id + '">Editar</button> <button class="btn sec mini" data-es="' + x.id + '">' + (x.estado === 'activo' ? 'Desactivar' : 'Activar') + '</button>' : '') + '</td></tr>';
    }), 'No hay productos con esos filtros.') + paginador(r.total, r.pagina, r.por_pagina, function (n) { catPag = n; listarCatalogo(); }, 'cat-pag', 'Productos') + '</div>';
    var mapa = {}; r.items.forEach(function (x) { mapa[x.id] = x; });
    Array.prototype.forEach.call($('cat-lista').querySelectorAll('[data-ed]'), function (b) { b.addEventListener('click', function () { formProducto(mapa[b.getAttribute('data-ed')]); }); });
    Array.prototype.forEach.call($('cat-lista').querySelectorAll('[data-es]'), function (b) {
      b.addEventListener('click', function () {
        var x = mapa[b.getAttribute('data-es')], activar = x.estado !== 'activo';
        confirmar(activar ? 'Activar producto' : 'Desactivar producto', activar ? '«' + x.nombre + '» volverá a mostrarse en el catálogo y el chatbot.' : '«' + x.nombre + '» dejará de mostrarse en el catálogo, ventas y chatbot. Su historial se conserva.',
          activar ? 'Activar' : 'Desactivar', function () { return api('POST', '/catalogo/' + x.id + '/estado', { activo: activar }).then(function () { toast('Producto actualizado'); listarCatalogo(); }); });
      });
    });
  }, function (e) { $('cat-lista').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
}
function stockTxt(x) {
  if (!x.stock_inicializado) return '<span class="badge b-gris">Sin registrar</span>';
  if (x.stock <= 0) return '<span class="badge b-rojo"><i class="dot rojo"></i>Agotado</span>';
  if (x.stock_minimo > 0 && x.stock <= x.stock_minimo) return num(x.stock) + ' <span class="badge b-ama"><i class="dot ama"></i>Bajo</span>';
  return num(x.stock);
}
function formProducto(p) {
  var campos = [
    { n: 'codigo', l: 'Código único', req: 1, v: p && p.codigo, max: 40 }, { n: 'nombre', l: 'Nombre', req: 1, v: p && p.nombre, max: 150 },
    { n: 'precio', l: 'Precio (CLP)', t: 'number', req: 1, min: 0, v: p ? p.precio : '' }, { n: 'categoria', l: 'Categoría', v: p && p.categoria, max: 80 },
    { n: 'marca', l: 'Marca', v: p && p.marca, max: 80 }, { n: 'ubicacion', l: 'Ubicación física', v: p && p.ubicacion, max: 80, ph: 'Ej: Bodega A, estante 3' },
    { n: 'compatibilidad', l: 'Compatibilidad con vehículos', v: p && p.compatibilidad, max: 300 }, { n: 'descripcion', l: 'Descripción', t: 'area', v: p && p.descripcion, max: 1000 }
  ];
  if (!p) { campos.push({ n: 'stock', l: 'Stock inicial', t: 'number', min: 0, ayuda: 'Déjalo vacío si aún no cuentas el inventario.' }); }
  campos.push({ n: 'stock_minimo', l: 'Stock mínimo (alerta)', t: 'number', min: 0, v: p ? p.stock_minimo : 0 });
  formulario(p ? 'Editar producto' : 'Nuevo producto', campos, 'Guardar', function (d, m) {
    if (p) { delete d.stock; }
    return api(p ? 'PUT' : 'POST', '/catalogo' + (p ? '/' + p.id : ''), d).then(function () { m.cerrar(); toast('Producto guardado'); listarCatalogo(); });
  });
}
