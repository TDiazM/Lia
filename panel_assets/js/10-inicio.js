'use strict';
// Panel de gestión · inicio
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ INICIO
var ateDesde = '', ateHasta = '', ateSeq = 0;
function ateHTML(a) {
  if (a.error) return '<div class="aviso"><b>No se pudieron cargar los datos.</b> ' + esc(a.error) + '</div>';
  var ce = function (e) { return e ? '<td class="num">' + e + '</td>' : '<td class="num" style="opacity:.4">0</td>'; };
  var h = a.periodo ? '<p class="sub" style="margin:14px 0 0">Período mostrado: del <b>' + fechaCL(a.periodo.desde) + '</b> al <b>' + fechaCL(a.periodo.hasta) + '</b>.</p>' : '';
  if (!a.empresas.length) return h + '<div class="nota">Ninguna empresa tiene contratado un servicio de atención.</div>';
  var total = 0; a.empresas.forEach(function (e) { total += e.chatbot.consultas + e.derivaciones.total; });
  if (!total) h += '<div class="nota">No hay registros de atención en este período. Prueba con otras fechas.</div>';
  a.empresas.forEach(function (e) {
    h += '<h3>' + esc(e.nombre) + '</h3><div class="grid kpis">' + kpi('Consultas', num(e.chatbot.consultas)) + kpi('Conversaciones', num(e.chatbot.conversaciones)) + kpi('Solicitudes derivadas', e.derivaciones.total, e.derivaciones.pendientes + ' pendientes', e.derivaciones.pendientes > 0) + '</div>';
    h += '<div class="card"><b>Por canal: consultas y conversaciones</b>' + tabla(['Canal', '#Consultas', '#Conversaciones', '#Consultas por conversación'], e.chatbot.por_canal.map(function (x) {
      return '<tr><td>' + esc(CANAL[x.canal] || x.canal) + '</td><td class="num">' + num(x.consultas) + '</td><td class="num">' + num(x.conversaciones) + '</td><td class="num">' + (x.promedio_consultas_por_conversacion || 0) + '</td></tr>';
    })) + '</div>';
    h += '<div class="card"><b>Solicitudes por canal y estado</b>' + tabla(['Canal', '#Total', '#Pendientes', '#En atención', '#Contactadas', '#Cerradas'], e.derivaciones.por_canal_estado.map(function (k) {
      return '<tr><td>' + esc(CANAL[k.canal] || k.canal) + '</td><td class="num"><b>' + k.total + '</b></td>' + ce(k.pendiente) + ce(k.en_atencion) + ce(k.contactada) + ce(k.cerrada) + '</tr>';
    })) + '</div>';
    h += '<div class="card"><b>Asignación por trabajador</b>' + tabla(['Trabajador', '#Total', '#Pendientes', '#En atención', '#Contactadas', '#Cerradas', 'N° de atención'], e.derivaciones.asignacion.map(function (t) {
      return '<tr><td><b>' + esc(t.trabajador) + '</b></td><td class="num"><b>' + t.total + '</b></td>' + ce(t.pendiente) + ce(t.en_atencion) + ce(t.contactada) + ce(t.cerrada) + '<td>' + t.solicitudes.map(numAtencion).join(' ') + '</td></tr>';
    })) + leyendaEstados() + '</div>';
  });
  return h;
}
function actualizarAte() {                 // solo se recarga esta sección: no se pierden las fechas ni la posición en la página
  var res = $('ate-res'), card = $('ate-card'); if (!res) return;
  var msg = revisarFechas(card); avisoFechas(card, msg); if (msg) return;
  var mi = ++ateSeq, ok = $('ate-ok'); ok.disabled = true; res.setAttribute('aria-busy', 'true'); res.style.minHeight = res.offsetHeight + 'px';   // evita que la página «salte» mientras carga
  res.innerHTML = '<div class="cargando">Cargando datos de atención…</div>';
  get('/plataforma/atencion', { desde: ateDesde, hasta: ateHasta }, true).then(function (a) {
    if (mi !== ateSeq || !$('ate-res')) return;
    if (a.periodo) { $('ate-d').value = ateDesde = a.periodo.desde; $('ate-h').value = ateHasta = a.periodo.hasta; prepararFechas($('ate-card')); }
    $('ate-res').innerHTML = ateHTML(a);
  }, function (e) { if (mi === ateSeq && $('ate-res')) $('ate-res').innerHTML = '<div class="aviso"><b>No se pudieron cargar los datos.</b> ' + esc(e.message) + '</div>'; })
    .then(function () { if ($('ate-ok')) { $('ate-ok').disabled = false; $('ate-res').removeAttribute('aria-busy'); $('ate-res').style.minHeight = ''; } });
}
function vInicio() {
  var tareas = [], claves = [];
  function pedir(k, p) { claves.push(k); tareas.push(p.catch(function () { return null; })); }
  if (tiene('plataforma.ver')) { pedir('plat', get('/plataforma/estadisticas', null, true)); pedir('sup', get('/plataforma/supervision', null, true)); pedir('ate', get('/plataforma/atencion', { desde: ateDesde, hasta: ateHasta }, true).catch(function (e) { return { error: e.message }; })); }
  if (tiene('inventario.ver')) { pedir('inv', get('/inventario/resumen')); pedir('alt', get('/inventario/alertas')); }
  if (tiene('ventas.ver')) pedir('sem', get('/inicio/semana'));
  if (tiene('caja.ver')) pedir('caja', get('/caja/actual'));
  if (tiene('derivaciones.ver')) pedir('der', get('/derivaciones/estadisticas'));
  if (tiene('pedidos.ver')) pedir('ped', get('/pedidos/resumen'));
  if (tiene('ventas.ver')) { var hoy = new Date().toLocaleDateString('en-CA', { timeZone: 'America/Santiago' }); pedir('ven', get('/ventas', { desde: hoy, hasta: hoy, estado: 'completada', por_pagina: 1 })); }
  return Promise.all(tareas).then(function (r) {
    var d = {}; claves.forEach(function (k, i) { d[k] = r[i]; });
    var h = '<h2>Inicio</h2><p class="sub">' + (ctx.usuario.rol === 'admin' ? 'Resumen de la plataforma.' : 'Resumen de ' + esc(ctx.empresa.nombre) + '.') + '</p>';
    if (d.plat) {
      var p = d.plat;
      h += '<div class="nota">Este panel es de la plataforma: muestra tus clientes y los servicios que contrataron. La operación interna de cada empresa (ventas, catálogo, caja, trabajadores, conversaciones) es privada de la empresa y no se muestra aquí.</div>';
      h += '<h3>Plataforma</h3><div class="grid kpis">' + kpi('Clientes activos', p.empresas.activas, 'de ' + p.empresas.total) + kpi('Cuentas de administración', p.usuarios.activos, 'de ' + p.usuarios.total) +
        kpi('Solicitudes de contacto', p.solicitudes_contacto, 'recibidas por la web') + '</div>';
      h += '<h3>Uso de módulos</h3><div class="grid kpis">' + p.modulos.map(function (m) { return kpi(m.nombre, m.empresas, 'empresa(s)'); }).join('') + '</div>';
    }
    if (d.sup) {
      h += '<h3>Clientes y servicios contratados</h3>' + tabla(['Cliente', 'Estado', 'Servicios contratados'],
        d.sup.empresas.map(function (e) {
          return '<tr><td>' + esc(e.nombre) + '</td><td>' + (e.activa ? badge('Activa') : badge('Desactivada', 'b-gris')) + '</td><td>' + esc(e.modulos.map(function (m) { return (MOD_NOMBRE[m] || m); }).join(', ') || '—') + '</td></tr>';
        }));
    }
    if (d.ate) {
      h += '<h3>Atención por empresa <span class="badge b-ama">Solo administradores de Lia</span></h3><div class="card" id="ate-card"><div class="filtros"><label>Desde<input type="date" id="ate-d"></label><label>Hasta<input type="date" id="ate-h"></label><div class="filtros-acc"><button class="btn sec" id="ate-ok" type="button">Aplicar</button></div></div><p class="sub" style="margin:8px 0 0">Solo cifras de uso del servicio por canal y estado. No incluye el contenido de las conversaciones ni los datos de los clientes de cada empresa.</p></div>' +
        '<div id="ate-res" aria-live="polite">' + ateHTML(d.ate) + '</div>';
      var inicial = d.ate;
      setTimeout(function () {
        if (!$('ate-ok')) return;
        if (inicial.periodo) { $('ate-d').value = ateDesde = inicial.periodo.desde; $('ate-h').value = ateHasta = inicial.periodo.hasta; }
        prepararFechas($('ate-card'));
        $('ate-ok').addEventListener('click', function () { ateDesde = $('ate-d').value; ateHasta = $('ate-h').value; actualizarAte(); });
      }, 0);
    }
    var k = '';
    if (d.ven) k += kpi('Ventas de hoy', d.ven.total, 'ventas completadas');
    if (d.caja) k += kpi('Caja', d.caja.abierta ? 'Abierta' : 'Cerrada', d.caja.abierta ? 'Saldo esperado ' + clp(d.caja.totales.saldo_esperado) : 'Ábrela en «Gestión de caja»', !d.caja.abierta && tiene('ventas.crear'));
    if (d.inv) k += kpi('Productos activos', num(d.inv.activos), num(d.inv.unidades) + ' unidades') + kpi('Agotados', d.inv.agotados, '', d.inv.agotados > 0) + kpi('Stock bajo', d.inv.stock_bajo, 'bajo el mínimo', d.inv.stock_bajo > 0) +
      (d.inv.sin_inicializar ? kpi('Sin stock registrado', d.inv.sin_inicializar, 'productos por inicializar') : '');
    if (d.ped) k += kpi('Pedidos por atender', d.ped.pendientes, d.ped.web.por_preparar + ' web por preparar · ' + d.ped.web.listos + ' listos para retirar', d.ped.pendientes > 0);
    if (d.der) k += kpi('Solicitudes pendientes', d.der.pendientes, d.der.abiertas + ' abiertas', d.der.pendientes > 0);
    if (k) h += '<h3>Tu negocio</h3><div class="grid kpis">' + k + '</div>';
    // Alertas de hoy: lo que requiere atención ahora
    var al = [];
    if (d.caja && !d.caja.abierta && tiene('ventas.crear')) al.push('<li>' + punto('pendiente') + 'La caja está cerrada. <a href="#caja" data-ir="caja">Abrir caja</a></li>');
    if (d.alt && d.alt.agotados.length) al.push('<li>' + punto('pendiente') + '<b>' + d.alt.agotados.length + '</b> producto(s) agotado(s): ' + esc(d.alt.agotados.slice(0, 4).map(function (x) { return x.nombre; }).join(', ')) + (d.alt.agotados.length > 4 ? '…' : '') + '</li>');
    if (d.alt && d.alt.bajos.length) al.push('<li>' + punto('en_atencion') + '<b>' + d.alt.bajos.length + '</b> producto(s) con stock bajo: ' + esc(d.alt.bajos.slice(0, 4).map(function (x) { return x.nombre + ' (' + x.stock + ')'; }).join(', ')) + (d.alt.bajos.length > 4 ? '…' : '') + '</li>');
    if (d.alt && d.alt.sin_inicializar) al.push('<li>' + punto('en_atencion') + '<b>' + d.alt.sin_inicializar + '</b> producto(s) sin stock registrado.</li>');
    if (d.ped && d.ped.web.por_preparar) al.push('<li>' + punto('pendiente') + '<b>' + d.ped.web.por_preparar + '</b> pedido(s) de la tienda web por preparar. <a href="#pedidos" data-ir="pedidos">Ver pedidos</a></li>');
    if (d.ped && d.ped.totem_nuevos) al.push('<li>' + punto('en_atencion') + '<b>' + d.ped.totem_nuevos + '</b> pedido(s) nuevo(s) del tótem. <a href="#pedidos" data-ir="pedidos" data-tab="totem">Ver pedidos</a></li>');
    if (d.der && d.der.pendientes) al.push('<li>' + punto('pendiente') + '<b>' + d.der.pendientes + '</b> solicitud(es) de clientes esperando respuesta. <a href="#flujo" data-ir="flujo">Ver solicitudes</a></li>');
    if (d.inv || d.caja || d.der || d.ped) {
      h += '<h3>Alertas de hoy</h3><div class="card">' + (al.length ? '<ul class="alertas">' + al.join('') + '</ul>' + (d.alt && (d.alt.agotados.length || d.alt.bajos.length) ? '<div class="row" style="margin-top:10px">' + (tiene('inventario.ver') ? '<button class="btn sec mini" data-ir="inventario">Ver inventario</button>' : '') + (tiene('compras.gestionar') ? '<button class="btn sec mini" data-ir="compras">Registrar una compra</button>' : '') + '</div>' : '') : '<p style="margin:0">' + punto('contactada') + 'Todo en orden: no hay alertas por ahora.</p>') + '</div>';
    }
    if (d.sem) {
      var rs = d.sem.ventas.resumen;
      h += '<h3>Ventas de los últimos 7 días</h3><div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(300px,1fr))"><div class="card"><b>' + clp(rs.monto) + '</b> en ' + num(rs.ventas) + ' venta(s)<br><span class="sub">' + esc(variacion(rs.monto, rs.anterior && rs.anterior.monto)) + '</span>' + barras(d.sem.ventas.serie, 'periodo', 'monto', clp) + '</div>' +
        '<div class="card"><b>Productos más vendidos</b><div style="height:8px"></div>' + hbarras(d.sem.ventas.mas_vendidos.slice(0, 5), 'nombre', 'unidades') + '</div></div>';
    }
    setTimeout(function () {
      Array.prototype.forEach.call($('vista').querySelectorAll('[data-ir]'), function (el) { el.addEventListener('click', function (e) { e.preventDefault(); if (el.getAttribute('data-tab')) pedTab = el.getAttribute('data-tab'); else if (el.getAttribute('data-ir') === 'pedidos') pedTab = 'web'; irA(el.getAttribute('data-ir')); }); });
    }, 0);
    if (!d.plat && !k) h += '<div class="nota">Usa el menú de la izquierda para ir a las secciones disponibles para tu usuario.</div>';
    return h;
  });
}
