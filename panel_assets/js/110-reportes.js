'use strict';
// Panel de gestión · reportes
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ REPORTES
var repF = {}, repEmpresa = null;
function vReportes() {
  var admin = ctx.usuario.rol === 'admin';
  var p = admin && repEmpresa === 'todas' ? { empresa: 'todas' } : {};
  return get('/reportes/opciones', p, !!p.empresa).then(function (op) {
    var f = repF;
    var h = '<div class="top"><div><h2>Reportes</h2><p class="sub">Ventas, caja, inventario, chatbot y solicitudes. Montos en CLP.</p></div></div>';
    h += '<div class="card"><div class="filtros" id="rep-f"><label>Desde<input type="date" data-f="desde" value="' + esc(f.desde || '') + '"></label><label>Hasta<input type="date" data-f="hasta" value="' + esc(f.hasta || '') + '"></label>' +
      '<label>Agrupar por<select data-f="granularidad">' + opciones([['dia', 'Día'], ['semana', 'Semana'], ['mes', 'Mes']], f.granularidad || 'dia') + '</select></label>' +
      '<label>Método de pago<select data-f="metodo_pago">' + opciones((op.metodos_pago || []).map(function (k) { return [k, METODOS[k] || k]; }), f.metodo_pago, 'Todos') + '</select></label>' +
      '<label>Categoría<select data-f="categoria">' + opciones(op.categorias || [], f.categoria, 'Todas') + '</select></label>' +
      '<label>Vendedor<select data-f="vendedor_id">' + opciones((op.vendedores || []).map(function (v) { return [v.id, v.nombre]; }), f.vendedor_id, 'Todos') + '</select></label>' +
      '<label>Canal del chatbot<select data-f="canal">' + opciones((op.canales || []).map(function (k) { return [k, CANAL[k] || k]; }), f.canal, 'Todos') + '</select></label>' +
      '<label>Producto<input id="rep-prod" list="rep-prods" placeholder="Código o nombre" value="' + esc(f._pl || '') + '"><datalist id="rep-prods"></datalist></label>' +
      (admin ? '<label>Cliente empresarial<select id="rep-emp">' + opciones([['todas', 'Todas las empresas']], repEmpresa, 'Empresa seleccionada arriba') + '</select></label>' : '') +
      '</div><div class="row"><button class="btn" id="rep-go">Generar reporte</button><button class="btn sec" id="rep-reset">Restablecer filtros</button></div></div><div id="rep-out" style="margin-top:12px"></div>';
    setTimeout(function () {
      var prods = {};
      $('rep-prod').addEventListener('input', function () {
        var v = this.value.trim(); f._pl = v;
        if (prods[v]) { f.producto_id = prods[v]; return; } f.producto_id = '';
        if (v.length < 2 || !tiene('catalogo.ver')) return;
        get('/catalogo', { q: v, estado: 'todos', por_pagina: 10 }).then(function (r) {
          r.items.forEach(function (x) { prods[x.codigo + ' · ' + x.nombre] = x.id; });
          $('rep-prods').innerHTML = r.items.map(function (x) { return '<option value="' + esc(x.codigo + ' · ' + x.nombre) + '"></option>'; }).join('');
        }, function () { });
      });
      $('rep-go').addEventListener('click', function () {
        repF = Object.assign(valorFiltros($('rep-f')), { producto_id: f.producto_id || '', _pl: f._pl || '' });
        var e = $('rep-emp'); if (e) { var nuevo = e.value || null; if (nuevo !== repEmpresa) { repEmpresa = nuevo; cargar(); return; } }
        generarReporte();
      });
      $('rep-reset').addEventListener('click', function () { repF = {}; repEmpresa = null; cargar(); });
      generarReporte();
    }, 0);
    return h;
  });
}
function parametrosReporte() {
  var p = {}; Object.keys(repF).forEach(function (k) { if (k.charAt(0) !== '_') p[k] = repF[k]; });
  if (repEmpresa === 'todas') p.empresa = 'todas';
  return p;
}
function generarReporte() {
  var p = parametrosReporte(); $('rep-out').innerHTML = '<div class="vacio">Generando…</div>';
  get('/reportes', p, !!p.empresa).then(function (r) {
    var h = '<div class="nota">Período: ' + fecha(r.periodo.desde).slice(0, 10) + ' al ' + fecha(r.periodo.hasta).slice(0, 10) + ' · ' + esc(repEmpresa === 'todas' ? 'Todas las empresas' : ctx.empresa.nombre) + '</div>';
    function bloque(titulo, tablaId, cuerpo) {
      return '<div class="card" style="margin-bottom:12px"><div class="row" style="justify-content:space-between"><b>' + esc(titulo) + '</b>' + (tablaId && tiene('reportes.exportar') ? '<span class="row" data-tb="' + tablaId + '">' + ['xlsx', 'csv', 'pdf'].map(function (f) { return '<button class="btn sec mini" data-exp="' + f + '">' + (f === 'xlsx' ? 'Excel' : f.toUpperCase()) + '</button>'; }).join('') + '</span>' : '') + '</div>' + cuerpo + '</div>';
    }
    if (r.ventas) {
      var v = r.ventas, s = v.resumen;
      if (s.anterior) h += '<div class="nota">Comparación con el período anterior de igual duración: ' + fecha(s.anterior.desde).slice(0, 10) + ' al ' + fecha(s.anterior.hasta).slice(0, 10) + '.</div>';
      h += '<div class="grid kpis">' + kpi('Ventas', num(s.ventas), variacion(s.ventas, s.anterior && s.anterior.ventas)) + kpi('Monto vendido', clp(s.monto), variacion(s.monto, s.anterior && s.anterior.monto)) + kpi('Ticket promedio', clp(s.ticket_promedio), variacion(s.ticket_promedio, s.anterior && s.anterior.ticket_promedio)) + kpi('Unidades', num(s.unidades), variacion(s.unidades, s.anterior && s.anterior.unidades)) + kpi('Anuladas', s.anuladas, clp(s.monto_anulado)) + '</div><div style="height:12px"></div>';
      h += bloque('Ventas por período', 'ventas_periodo', barras(v.serie, 'periodo', 'monto', clp));
      h += '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(300px,1fr))">' + bloque('Por método de pago', 'ventas_metodo_pago', hbarras(v.por_metodo.map(function (x) { return { m: METODOS[x.metodo] || x.metodo, monto: x.monto }; }), 'm', 'monto', clp)) +
        bloque('Por vendedor', 'ventas_vendedor', hbarras(v.por_vendedor, 'vendedor', 'monto', clp)) + bloque('Productos más vendidos', 'productos_mas_vendidos', hbarras(v.mas_vendidos, 'nombre', 'unidades')) + bloque('Productos menos vendidos', 'productos_menos_vendidos', hbarras(v.menos_vendidos, 'nombre', 'unidades')) + '</div>';
    }
    if (r.caja) {
      h += '<h3>Caja</h3>' + bloque('Ingresos y egresos', 'caja_ingresos_egresos', '<div class="grid kpis">' + kpi('Ventas netas', clp(r.caja.totales.ventas_netas)) + kpi('Ingresos manuales', clp(r.caja.totales.ingresos)) + kpi('Egresos', clp(r.caja.totales.egresos)) + '</div>' + barras(r.caja.serie, 'periodo', 'ventas', clp)) +
        bloque('Historial de cierres', 'caja_cierres', tabla(['Fecha', 'Responsable', '#Esperado', '#Real', '#Diferencia'], (r.caja.cierres || []).map(function (c) { return '<tr><td>' + esc(c.fecha) + '</td><td>' + esc(c.cerrada_por) + '</td><td class="num">' + clp(c.saldo_esperado) + '</td><td class="num">' + clp(c.saldo_real) + '</td><td class="num">' + clp(c.diferencia) + '</td></tr>'; }), 'No hubo cierres en el período.'));
    }
    if (r.inventario) {
      h += '<h3>Inventario</h3><div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(300px,1fr))">' + bloque('Movimientos por tipo', 'inventario_movimientos', hbarras(r.inventario.por_tipo.map(function (x) { return { t: TIPO_MOV[x.tipo] || x.tipo, n: x.unidades }; }), 't', 'n')) +
        bloque('Stock bajo', 'inventario_stock_bajo', tabla(['Producto', '#Stock', '#Mínimo'], r.inventario.stock_bajo.slice(0, 15).map(function (x) { return '<tr><td>' + esc(x.nombre) + '</td><td class="num">' + x.stock + '</td><td class="num">' + (x.stock_minimo || 0) + '</td></tr>'; }), 'Sin productos bajo el mínimo.')) + '</div>';
    }
    if (r.chatbot) {
      h += '<h3>Chatbot</h3><div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(300px,1fr))">' + bloque('Consultas por período (' + num(r.chatbot.consultas) + ')', 'chatbot_consultas', barras(r.chatbot.serie, 'periodo', 'consultas')) +
        bloque('Por canal', 'chatbot_canales', hbarras(r.chatbot.por_canal.map(function (x) { return { c: CANAL[x.canal] || x.canal, n: x.consultas != null ? x.consultas : x.cantidad }; }), 'c', 'n')) + '</div>';
      if (r.chatbot.serie_canal) {
        h += bloque('Desglose por canal: consultas y conversaciones (solo administradores de Lia)', 'chatbot_canales', tabla(['Canal', '#Consultas', '#Conversaciones', '#Consultas por conversación'], r.chatbot.por_canal.map(function (x) {
          return '<tr><td>' + esc(CANAL[x.canal] || x.canal) + '</td><td class="num">' + num(x.consultas) + '</td><td class="num">' + num(x.conversaciones) + '</td><td class="num">' + (x.promedio_consultas_por_conversacion || 0) + '</td></tr>';
        }))) + bloque('Detalle por período y canal', 'chatbot_canal_periodo', tabla(['Período', 'Canal', '#Consultas', '#Conversaciones'], r.chatbot.serie_canal.map(function (x) {
          return '<tr><td>' + esc(x.periodo) + '</td><td>' + esc(CANAL[x.canal] || x.canal) + '</td><td class="num">' + num(x.consultas) + '</td><td class="num">' + num(x.conversaciones) + '</td></tr>';
        })));
      }
    }
    if (r.derivaciones) {
      h += '<h3>Solicitudes derivadas</h3><div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(300px,1fr))">' + bloque('Por estado (total ' + r.derivaciones.total + ')', 'derivaciones_estado', hbarras(r.derivaciones.por_estado, 'etiqueta', 'cantidad')) +
        bloque('Por canal', 'derivaciones_canal', hbarras(r.derivaciones.por_canal.map(function (x) { return { c: CANAL[x.canal] || x.canal, cantidad: x.solicitudes != null ? x.solicitudes : x.cantidad }; }), 'c', 'cantidad')) + '</div>';
    }
    if (r.derivaciones && r.derivaciones.por_trabajador_estado) {
      var ce = function (n) { return '<td class="num">' + n + '</td>'; };
      h += bloque('Solicitudes por trabajador y estado (solo administradores de Lia)', 'derivaciones_trabajador', tabla(['Trabajador', '#Total', '#Pendientes', '#En atención', '#Contactadas', '#Cerradas'], r.derivaciones.por_trabajador_estado.map(function (x) {
        return '<tr><td>' + esc(x.trabajador) + '</td>' + ce(x.total) + ce(x.pendiente) + ce(x.en_atencion) + ce(x.contactada) + ce(x.cerrada) + '</tr>';
      }))) + bloque('Solicitudes por canal y estado (solo administradores de Lia)', 'derivaciones_canal_estado', tabla(['Canal', '#Total', '#Pendientes', '#En atención', '#Contactadas', '#Cerradas'], r.derivaciones.por_canal_estado.map(function (x) {
        return '<tr><td>' + esc(CANAL[x.canal] || x.canal) + '</td>' + ce(x.total) + ce(x.pendiente) + ce(x.en_atencion) + ce(x.contactada) + ce(x.cerrada) + '</tr>';
      })));
    }
    $('rep-out').innerHTML = h;
    Array.prototype.forEach.call($('rep-out').querySelectorAll('[data-tb]'), function (grp) {
      Array.prototype.forEach.call(grp.querySelectorAll('[data-exp]'), function (b) {
        b.addEventListener('click', function () { descargar('/reportes/exportar', Object.assign(parametrosReporte(), { tabla: grp.getAttribute('data-tb'), formato: b.getAttribute('data-exp') })); });
      });
    });
  }, function (e) { $('rep-out').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
}
