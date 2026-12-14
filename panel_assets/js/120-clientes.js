'use strict';
// Panel de gestión · clientes
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ CLIENTES (administrador general)
function vClientes() {
  return get('/clientes', null, true).then(function (r) {
    var mods = r.modulos;
    var h = '<div class="top"><div><h2>Clientes</h2><p class="sub">Cuentas empresariales de la plataforma. Cada una ve solo su propia información y solo los módulos que le asignes.</p></div><button class="btn" id="cl-nuevo">+ Nuevo cliente</button></div>';
    h += '<div class="card">' + tabla(['Cliente', 'Código', 'Módulos', '#Usuarios', '#Productos', '#Ventas', 'Estado', ''], r.clientes.map(function (c) {
      return '<tr><td><b>' + esc(c.nombre) + '</b><br><small>' + esc(c.contacto_nombre) + ' ' + esc(c.contacto_correo) + '</small></td><td>' + esc(c.codigo) + '</td><td>' + esc(c.modulos.map(function (m) { return (mods.filter(function (x) { return x.id === m; })[0] || { nombre: m }).nombre; }).join(', ') || '—') + '</td><td class="num">' + c.usuarios + '</td><td class="num">' + c.productos + '</td><td class="num">' + c.ventas +
        '</td><td>' + (c.activa ? badge('Activa') : badge('Desactivada', 'b-gris')) + '</td><td class="num"><button class="btn sec mini" data-ce="' + c.id + '">Editar</button> <button class="btn sec mini" data-cm="' + c.id + '">Módulos</button> <button class="btn sec mini" data-ca="' + c.id + '">' + (c.activa ? 'Desactivar' : 'Activar') + '</button> <button class="btn sec mini" data-cv="' + c.id + '">Ver como soporte</button></td></tr>';
    })) + '</div>';
    setTimeout(function () {
      var mapa = {}; r.clientes.forEach(function (c) { mapa[c.id] = c; });
      $('cl-nuevo').addEventListener('click', function () {
        formulario('Nuevo cliente empresarial', [
          { n: 'nombre', l: 'Nombre de la empresa', req: 1, max: 100 }, { n: 'codigo', l: 'Código (para su chatbot)', req: 1, max: 30, ph: 'mi-tienda', ayuda: 'Minúsculas, números y guiones.' },
          { n: 'contacto_nombre', l: 'Persona de contacto', max: 100 }, { n: 'contacto_correo', l: 'Correo', max: 150 }, { n: 'contacto_telefono', l: 'Teléfono', max: 30 },
          { n: 'admin_usuario', l: 'Usuario del administrador de la empresa', max: 40, ayuda: 'Si lo completas se crea con una contraseña temporal.' }
        ], 'Crear cliente', function (d, m) {
          d.modulos = Array.prototype.map.call(m.querySelectorAll('[data-mod]:checked'), function (x) { return x.value; });
          return api('POST', '/clientes', d, true).then(function (res) {
            m.cerrar(); toast('Cliente creado'); if (res.admin) mostrarClave('Administrador creado', res.admin.usuario, res.admin.clave_temporal); cargar();
          });
        }, '<fieldset style="border:1px solid var(--mint-200);border-radius:10px"><legend style="font-size:12px;font-weight:700">Módulos habilitados</legend>' + mods.map(function (x) { return '<label style="display:flex;gap:8px;font-weight:500"><input type="checkbox" data-mod value="' + esc(x.id) + '"><span><b>' + esc(x.nombre) + '</b><br><small>' + esc(x.descripcion) + '</small></span></label>'; }).join('') + '</fieldset>');
      });
      function bind(attr, fn) { Array.prototype.forEach.call($('vista').querySelectorAll('[' + attr + ']'), function (b) { b.addEventListener('click', function () { fn(mapa[b.getAttribute(attr)]); }); }); }
      bind('data-ce', function (c) {
        formulario('Editar cliente', [{ n: 'nombre', l: 'Nombre', req: 1, v: c.nombre, max: 100 }, { n: 'contacto_nombre', l: 'Contacto', v: c.contacto_nombre, max: 100 }, { n: 'contacto_correo', l: 'Correo', v: c.contacto_correo, max: 150 }, { n: 'contacto_telefono', l: 'Teléfono', v: c.contacto_telefono, max: 30 }, { n: 'notas', l: 'Notas internas', t: 'area', v: c.notas, max: 500 }], 'Guardar',
          function (d, m) { return api('PUT', '/clientes/' + c.id, d, true).then(function () { m.cerrar(); toast('Cliente actualizado'); cargar(); }); });
      });
      bind('data-cm', function (c) {
        var m = modal('Módulos de ' + c.nombre, '<div class="form">' + mods.map(function (x) { return '<label style="display:flex;gap:8px;font-weight:500"><input type="checkbox" data-mod value="' + esc(x.id) + '"' + (c.modulos.indexOf(x.id) >= 0 ? ' checked' : '') + '><span><b>' + esc(x.nombre) + '</b><br><small>' + esc(x.descripcion) + '</small></span></label>'; }).join('') +
          '<div class="nota">Al quitar un módulo, sus secciones desaparecen para esa empresa y el servidor rechaza esas operaciones. Los datos no se borran.</div><div id="m-msg"></div><div class="row"><button class="btn" id="m-ok">Guardar módulos</button><button class="btn sec" id="m-no">Cancelar</button></div></div>');
        m.querySelector('#m-no').addEventListener('click', m.cerrar);
        m.querySelector('#m-ok').addEventListener('click', function () {
          var sel = Array.prototype.map.call(m.querySelectorAll('[data-mod]:checked'), function (x) { return x.value; });
          api('PUT', '/clientes/' + c.id + '/modulos', { modulos: sel }, true).then(function () { m.cerrar(); toast('Módulos actualizados'); cargar(); }, function (e) { m.querySelector('#m-msg').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
        });
      });
      bind('data-ca', function (c) {
        var act = !c.activa;
        confirmar(act ? 'Activar cliente' : 'Desactivar cliente', act ? c.nombre + ' volverá a poder ingresar.' : 'Se cerrarán las sesiones de todos los usuarios de ' + c.nombre + ' y el chatbot dejará de responder para esa empresa. Sus datos se conservan.', act ? 'Activar' : 'Desactivar',
          function () { return api('POST', '/clientes/' + c.id + '/activo', { activa: act }, true).then(function () { toast('Cliente actualizado'); cargar(); }); });
      });
      bind('data-cv', function (c) { empAdmin = String(c.id); pintarEncabezado(); irA('inicio'); });
    }, 0);
    return h;
  });
}
