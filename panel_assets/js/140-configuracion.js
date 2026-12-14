'use strict';
// Panel de gestión · configuracion
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ CONFIGURACIÓN
function vConfiguracion() {
  return get('/config').then(function (r) {
    var c = r.config;
    var h = '<h2>Configuración</h2><p class="sub">Reglas de ' + esc(r.empresa.nombre) + '.</p><div class="card"><form class="form" id="cf" style="max-width:480px">' +
      '<label style="display:flex;gap:8px;align-items:flex-start;font-weight:500"><input type="checkbox" id="cf-caja"' + (c.ventas_requieren_caja ? ' checked' : '') + '><span><b>Exigir caja abierta para vender</b><br><small>Si está activado, no se pueden registrar ventas con la caja cerrada.</small></span></label>' +
      '<label>Descuento máximo autorizado (%)<input id="cf-desc" type="number" min="0" max="100" value="' + esc(c.descuento_max_pct) + '"></label><div id="cf-msg"></div><button class="btn" type="submit">Guardar</button></form></div>';
    if (ctx.usuario.rol !== 'admin') h += '<div class="nota">La asignación de módulos la administra el equipo de la plataforma.</div>';
    setTimeout(function () {
      $('cf').addEventListener('submit', function (e) {
        e.preventDefault();
        api('PUT', '/config', { ventas_requieren_caja: $('cf-caja').checked, descuento_max_pct: Number($('cf-desc').value) }).then(function () { $('cf-msg').innerHTML = '<div class="ok">Configuración guardada.</div>'; }, function (er) { $('cf-msg').innerHTML = '<div class="aviso">' + esc(er.message) + '</div>'; });
      });
    }, 0);
    return h;
  });
}
