'use strict';
// Panel de gestión · usuarios
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ USUARIOS
var usrEmpresa = '';
function vUsuarios() {
  var admin = ctx.usuario.rol === 'admin';
  return Promise.all([get('/usuarios/meta', null, true), get('/usuarios', admin && usrEmpresa ? { empresa: usrEmpresa } : null, true)]).then(function (r) {
    var meta = r[0], lista = r[1].usuarios;
    var h = '<div class="top"><div><h2>Usuarios</h2><p class="sub">Cuentas, roles y permisos. Las contraseñas son temporales: cada persona define la suya al ingresar.</p></div><button class="btn" id="us-nuevo">+ Nuevo usuario</button></div>';
    if (admin) h += '<div class="card"><label style="max-width:320px">Filtrar por empresa<select id="us-emp">' + opciones(meta.empresas.map(function (e) { return [e.id, e.nombre]; }), usrEmpresa, 'Todas') + '</select></label></div><div style="height:10px"></div>';
    h += '<div class="card">' + tabla(['Usuario', 'Nombre', 'Rol', admin ? 'Empresa' : '', 'Estado', 'Último acceso', ''].filter(function (x) { return x !== ''; }).concat(['']), lista.map(function (u) {
      return '<tr><td><b>' + esc(u.usuario) + '</b></td><td>' + esc(u.nombre) + (u.correo ? '<br><small>' + esc(u.correo) + '</small>' : '') + '</td><td>' + esc(u.rol_etiqueta) + (u.permisos_extra.length || u.permisos_quitar.length ? ' <span class="badge b-ama" title="Permisos ajustados">ajustado</span>' : '') + '</td>' + (admin ? '<td>' + esc(u.empresa || '—') + '</td>' : '') +
        '<td>' + (u.activo ? badge('Activo') : badge('Inactivo', 'b-gris')) + (u.debe_cambiar_clave ? ' ' + badge('Clave temporal', 'b-ama') : '') + '</td><td>' + fecha(u.ultimo_acceso) + '</td><td class="num"><button class="btn sec mini" data-ue="' + u.id + '">Editar</button> <button class="btn sec mini" data-up="' + u.id + '">Permisos</button> <button class="btn sec mini" data-uc="' + u.id + '">Restablecer clave</button> <button class="btn sec mini" data-ua="' + u.id + '">' + (u.activo ? 'Desactivar' : 'Activar') + '</button> <button class="btn sec mini" data-uh="' + u.id + '">Actividad</button></td></tr>';
    })) + '</div>';
    setTimeout(function () {
      var mapa = {}; lista.forEach(function (u) { mapa[u.id] = u; });
      var se = $('us-emp'); if (se) se.addEventListener('change', function () { usrEmpresa = this.value; cargar(); });
      $('us-nuevo').addEventListener('click', function () {
        var campos = [{ n: 'usuario', l: 'ID de trabajador', req: 1, max: 30, ayuda: 'Ej.: tomas. Para entrar usará «código-de-empresa.ID» (ej.: pits.tomas), así no se mezcla con los administradores de Lia. Letras, números, punto, guion o @.' }, { n: 'nombre', l: 'Nombre completo', max: 100 }, { n: 'correo', l: 'Correo (para avisos de solicitudes)', t: 'email', max: 150, ayuda: 'Opcional. Aquí recibe el aviso cuando le asignen una solicitud de atención.' },
          { n: 'rol', l: 'Rol', t: 'select', req: 1, op: meta.roles.map(function (x) { return [x.id, x.etiqueta]; }), v: 'vendedor' }];
        if (admin) campos.push({ n: 'empresa_id', l: 'Empresa', t: 'select', op: meta.empresas.map(function (e) { return [e.id, e.nombre]; }), vacio: 'Selecciona…', v: usrEmpresa });
        formulario('Nuevo usuario', campos, 'Crear usuario', function (d, m) {
          return api('POST', '/usuarios', d, true).then(function (res) { m.cerrar(); toast('Usuario creado'); mostrarClave('Usuario creado', res.usuario.usuario, res.clave_temporal); cargar(); });
        }, '<div class="nota">Roles: ' + meta.roles.map(function (x) { return '<b>' + esc(x.etiqueta) + '</b>'; }).join(', ') + '. Después puedes ajustar permisos individuales.</div>');
      });
      function bind(attr, fn) { Array.prototype.forEach.call($('vista').querySelectorAll('[' + attr + ']'), function (b) { b.addEventListener('click', function () { fn(mapa[b.getAttribute(attr)]); }); }); }
      bind('data-ue', function (u) {
        var campos = [{ n: 'nombre', l: 'Nombre completo', v: u.nombre, max: 100 }, { n: 'correo', l: 'Correo (para avisos de solicitudes)', t: 'email', v: u.correo, max: 150 }, { n: 'rol', l: 'Rol', t: 'select', op: meta.roles.map(function (x) { return [x.id, x.etiqueta]; }), v: u.rol }];
        if (admin && u.rol !== 'admin') campos.push({ n: 'empresa_id', l: 'Empresa', t: 'select', op: meta.empresas.map(function (e) { return [e.id, e.nombre]; }), v: u.empresa_id });
        formulario('Editar usuario · ' + u.usuario, campos, 'Guardar', function (d, m) {
          var cambios = {}; Object.keys(d).forEach(function (k) { if (String(d[k]) !== String(u[k] == null ? '' : u[k])) cambios[k] = d[k]; });
          if (!Object.keys(cambios).length) { m.cerrar(); return; }
          return api('PUT', '/usuarios/' + u.id, cambios, true).then(function () { m.cerrar(); toast('Usuario actualizado'); cargar(); });
        });
      });
      bind('data-up', function (u) {
        var rolInfo = meta.roles.filter(function (x) { return x.id === u.rol; })[0] || { permisos: [] };
        var actuales = rolInfo.permisos.filter(function (p) { return u.permisos_quitar.indexOf(p) < 0; }).concat(u.permisos_extra);
        var m = modal('Permisos · ' + u.usuario, '<p class="sub">Parte de los permisos del rol <b>' + esc(u.rol_etiqueta) + '</b>. Marca o desmarca para ajustar. Solo se aplican los de los módulos habilitados para la empresa.</p><div class="perms">' +
          meta.permisos.filter(function (p) { return u.rol === 'admin' ? true : p.id.indexOf('clientes.') !== 0 && p.id.indexOf('plataforma.') !== 0; }).map(function (p) {
            return '<label><input type="checkbox" data-p="' + esc(p.id) + '"' + (actuales.indexOf(p.id) >= 0 ? ' checked' : '') + '> <span>' + esc(p.etiqueta) + '</span></label>';
          }).join('') + '</div><div id="p-msg"></div><div class="row" style="margin-top:12px"><button class="btn" id="p-ok">Guardar permisos</button><button class="btn sec" id="p-no">Cancelar</button></div>', true);
        m.querySelector('#p-no').addEventListener('click', m.cerrar);
        m.querySelector('#p-ok').addEventListener('click', function () {
          var marcados = Array.prototype.map.call(m.querySelectorAll('[data-p]:checked'), function (x) { return x.getAttribute('data-p'); });
          var todos = Array.prototype.map.call(m.querySelectorAll('[data-p]'), function (x) { return x.getAttribute('data-p'); });
          var extra = marcados.filter(function (p) { return rolInfo.permisos.indexOf(p) < 0; });
          var quitar = todos.filter(function (p) { return marcados.indexOf(p) < 0 && rolInfo.permisos.indexOf(p) >= 0; });
          api('PUT', '/usuarios/' + u.id + '/permisos', { extra: extra, quitar: quitar }, true).then(function () { m.cerrar(); toast('Permisos actualizados'); cargar(); }, function (e) { m.querySelector('#p-msg').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
        });
      });
      bind('data-uc', function (u) {
        confirmar('Restablecer contraseña', 'Se generará una contraseña temporal para ' + u.usuario + ' y se cerrarán sus sesiones abiertas.', 'Restablecer', function (_, m) {
          return api('POST', '/usuarios/' + u.id + '/clave', {}, true).then(function (res) { setTimeout(function () { mostrarClave('Contraseña restablecida', res.usuario, res.clave_temporal); cargar(); }, 0); });
        });
      });
      bind('data-ua', function (u) {
        var act = !u.activo;
        confirmar(act ? 'Activar usuario' : 'Desactivar usuario', act ? u.usuario + ' podrá volver a ingresar.' : u.usuario + ' no podrá ingresar y se cerrarán sus sesiones. Su historial se conserva.', act ? 'Activar' : 'Desactivar',
          function () { return api('POST', '/usuarios/' + u.id + '/activo', { activo: act }, true).then(function () { toast('Usuario actualizado'); cargar(); }); });
      });
      bind('data-uh', function (u) {
        get('/usuarios/' + u.id + '/actividad', null, true).then(function (r) {
          var m = modal('Actividad · ' + u.usuario, tabla(['Fecha', 'Acción', 'Detalle'], r.actividad.map(function (a) { return '<tr><td>' + fecha(a.creado) + '</td><td>' + esc(a.accion) + '</td><td><small>' + esc(a.entidad) + (a.entidad_id ? ' #' + esc(a.entidad_id) : '') + '</small></td></tr>'; }), 'Sin actividad registrada.') + '<div class="row" style="margin-top:12px"><button class="btn sec" id="h-ok">Cerrar</button></div>', true);
          m.querySelector('#h-ok').addEventListener('click', m.cerrar);
        }, function (e) { toast(e.message, true); });
      });
    }, 0);
    return h;
  });
}
