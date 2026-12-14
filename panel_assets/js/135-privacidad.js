'use strict';
// Panel de gestión · privacidad (Ley 21.719). Texto del aviso = BORRADOR para revisión de un abogado.

function _privTr(celdas) { return '<tr>' + celdas.map(function (c) { return '<td' + (typeof c === 'number' ? ' class="num"' : '') + '>' + esc(c == null ? '' : c) + '</td>'; }).join('') + '</tr>'; }
function _privBloque(titulo, cols, filas) {
  if (!filas.length) return '';
  return '<h4>' + esc(titulo) + ' (' + filas.length + ')</h4>' + tabla(cols, filas.map(_privTr), '');
}

function vPrivacidad() {
  return get('/privacidad').then(function (r) {
    var h = '<h2>Privacidad</h2><p class="sub">Qué datos personales guarda el sistema, por cuánto tiempo y cómo atender a una persona que pide ver o borrar los suyos.</p>' +
      '<div class="nota"><b>Borrador:</b> el texto del aviso de privacidad debe revisarlo un abogado antes de publicarlo como definitivo.</div>' +
      '<div class="card"><h3>Aviso público</h3><p>Tus clientes lo ven en <a href="' + esc(r.aviso_url) + '" target="_blank" rel="noopener">' + esc(r.aviso_url) + '</a> (versión ' + esc(r.version) + ').</p>' +
      '<form class="form2" id="pv-cfg"><label>Responsable de los datos<input id="pv-resp" maxlength="120" value="' + esc(r.responsable) + '"></label>' +
      '<label>Correo para consultas de privacidad<input id="pv-mail" maxlength="150" type="email" value="' + esc(r.correo) + '" placeholder="privacidad@tuempresa.cl"></label>' +
      '<div id="pv-m"></div><button class="btn" type="submit">Guardar</button></form></div>' +
      '<div class="card"><h3>Cuánto tiempo se guardan los datos</h3>' + tabla(['Dato', '#Días'], r.plazos.map(function (p) { return _privTr([p.descripcion, p.dias]); }), '') +
      '<p class="sub">Pasado el plazo, el sistema anonimiza o borra solo cada día. Las ventas se conservan sin nombre ni contacto.</p>' +
      '<button class="btn sec" id="pv-limpiar" type="button">Ejecutar limpieza ahora</button><div id="pv-lm"></div>' +
      (r.limpiezas.length ? '<h4>Últimas limpiezas</h4>' + tabla(['Fecha', 'Resultado'], r.limpiezas.map(function (l) {
        return _privTr([fecha(l.ejecutada), Object.keys(l.resumen).map(function (k) { return k + ': ' + l.resumen[k]; }).join(' · ')]);
      }), '') : '') + '</div>' +
      '<div class="card"><h3>Atender a una persona</h3><p class="sub">Escribe el correo o el teléfono que la persona dejó. Puedes entregarle una copia de sus datos o borrarlos.</p>' +
      '<form class="form2" id="pv-bus"><label>Correo o teléfono<input id="pv-q" maxlength="150" required></label>' +
      '<div class="row"><button class="btn" type="submit">Ver sus datos</button><button class="btn peligro" type="button" id="pv-borrar">Borrar sus datos</button></div></form><div id="pv-res"></div></div>';
    setTimeout(function () {
      $('pv-cfg').addEventListener('submit', function (e) {
        e.preventDefault();
        api('PUT', '/privacidad', { privacidad_responsable: $('pv-resp').value, privacidad_correo: $('pv-mail').value }).then(
          function () { $('pv-m').innerHTML = '<div class="ok">Guardado.</div>'; },
          function (er) { $('pv-m').innerHTML = '<div class="aviso">' + esc(er.message) + '</div>'; });
      });
      $('pv-limpiar').addEventListener('click', function () {
        api('POST', '/privacidad/limpiar', {}).then(function () { toast('Limpieza ejecutada.'); cargar(); }, function (er) { toast(er.message, true); });
      });
      $('pv-bus').addEventListener('submit', function (e) {
        e.preventDefault();
        api('POST', '/privacidad/exportar', { contacto: $('pv-q').value }).then(function (d) {
          var total = d.solicitudes.length + d.cotizaciones.length + d.pedidos.length;
          var h2 = total ? '' : '<div class="vacio">No hay datos asociados a ese ' + esc(d.consulta) + '.</div>';
          h2 += _privBloque('Solicitudes de atención', ['N°', 'Fecha', 'Nombre', 'Contacto', 'Estado', '#Mensajes'], d.solicitudes.map(function (x) { return [x.id, fecha(x.fecha), x.nombre, x.correo || x.telefono, x.estado, x.conversacion_con_el_equipo.length]; }));
          h2 += _privBloque('Cotizaciones', ['N°', 'Fecha', 'Correo'], d.cotizaciones.map(function (x) { return [x.id, fecha(x.fecha), x.correo]; }));
          h2 += _privBloque('Pedidos de la tienda', ['Pedido', 'Fecha', 'Nombre', 'Contacto', 'Estado'], d.pedidos.map(function (x) { return [x.numero, fecha(x.fecha), x.nombre, x.contacto, x.estado]; }));
          if (total) h2 += '<button class="btn sec" id="pv-desc" type="button">Descargar copia (JSON)</button>';
          $('pv-res').innerHTML = h2;
          if (total) $('pv-desc').addEventListener('click', function () {
            var a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: 'application/json' })); a.download = 'datos-persona.json'; a.click();
          });
        }, function (er) { $('pv-res').innerHTML = '<div class="aviso">' + esc(er.message) + '</div>'; });
      });
      $('pv-borrar').addEventListener('click', function () {
        var q = $('pv-q').value.trim();
        if (!q) { toast('Escribe el correo o teléfono.', true); return; }
        if (!confirm('Se borrarán los datos personales asociados a «' + q + '». Esto no se puede deshacer. ¿Continuar?')) return;
        api('POST', '/privacidad/borrar', { contacto: q, confirmar: true }).then(function (d) {
          $('pv-res').innerHTML = '<div class="ok">Listo: se anonimizaron ' + d.solicitudes + ' solicitud(es), ' + d.cotizaciones + ' cotización(es) y ' + d.pedidos + ' pedido(s).</div>';
        }, function (er) { $('pv-res').innerHTML = '<div class="aviso">' + esc(er.message) + '</div>'; });
      });
    }, 0);
    return h;
  });
}
