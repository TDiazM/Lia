'use strict';
// Panel de gestión · solicitudes
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ SOLICITUDES DERIVADAS (flujo y seguimiento)
var derFiltros = { estado: 'abiertas' }, derPag = 1;
function etiquetaEstado(e) { return '<span class="badge ' + (e === 'pendiente' ? 'b-rojo' : e === 'cerrada' ? 'b-gris' : e === 'en_atencion' ? 'b-ama' : '') + '">' + punto(e) + esc(ESTADO_DER[e] || e) + '</span>'; }
function vFlujo() {
  return Promise.all([get('/derivaciones', { por_pagina: 100, estado: '' }), get('/derivaciones/avisos').catch(function () { return null; })]).then(function (rr) {
    var r = rr[0]; if (rr[1] && Array.isArray(rr[1].items)) avisosAt = rr[1];
    var cols = ['pendiente', 'en_atencion', 'contactada', 'cerrada'], por = {};
    cols.forEach(function (c) { por[c] = []; });
    r.items.forEach(function (d) { if (por[d.estado]) por[d.estado].push(d); });
    var h = '<h2>Flujo de atención</h2><p class="sub">Solicitudes de clientes que pidieron hablar con una persona, ordenadas por estado. Haz clic en una tarjeta para atenderla. Las cerradas muestran las más recientes. Se actualiza sola.</p>' +
      '<div class="row" style="margin:0 0 10px"><button class="btn sec chico" id="fl-sonido" type="button">' + (sonidoActivo() ? '🔔 Sonido de avisos: activado' : '🔕 Sonido de avisos: apagado') + '</button></div>' +
      '<div class="tablero">' + cols.map(function (c) {
        var items = c === 'cerrada' ? por[c].slice(0, 10) : por[c];
        return '<div class="col"><h4>' + esc(ESTADO_DER[c]) + ' (' + por[c].length + ')</h4>' + (items.length ? items.map(function (d) {
          var av = avisoDe(d.id), etq = av ? '<span class="etq ' + (av.tipo === 'nueva' ? 'nueva' : 'resp') + '">' + (av.tipo === 'nueva' ? '🆕 Nueva' : '💬 Cliente respondió') + '</span>' : '';
          return '<div class="tarjeta' + (av && (av.tipo === 'nueva' || av.mia) ? ' espera' : '') + '" data-d="' + d.id + '" tabindex="0">' + etq + '<b>#' + d.id + ' · ' + esc(d.motivo_etiqueta) + '</b><br>' + esc(d.contacto_nombre || 'Sin nombre') + '<br><small>' + esc(CANAL[d.canal] || d.canal) + ' · ' + fecha(d.creada) + (d.asignado_nombre ? ' · ' + esc(d.asignado_nombre) : '') + '</small></div>';
        }).join('') : '<div class="vacio" style="padding:8px">Nada aquí</div>') + '</div>';
      }).join('') + '</div>';
    setTimeout(function () {
      enlazarTarjetas();
      var bs = $('fl-sonido');
      if (bs) bs.addEventListener('click', function () { fijarSonido(!sonidoActivo()); bs.textContent = sonidoActivo() ? '🔔 Sonido de avisos: activado' : '🔕 Sonido de avisos: apagado'; if (sonidoActivo()) pitido(); });
    }, 0);
    return h;
  });
}
function enlazarTarjetas() {
  Array.prototype.forEach.call($('vista').querySelectorAll('[data-d]'), function (t) {
    function abrir() { detalleDerivacion(t.getAttribute('data-d')); }
    t.addEventListener('click', abrir); t.addEventListener('keydown', function (e) { if (e.key === 'Enter') abrir(); });
  });
}
function vSeguimiento() {
  return Promise.all([get('/derivaciones/estadisticas'), get('/derivaciones/asignables')]).then(function (r) {
    var st = r[0], asig = r[1].trabajadores;
    var h = '<div class="top"><div><h2>Seguimiento de solicitudes</h2><p class="sub">Historial y estado de las solicitudes derivadas desde el chatbot web y el tótem.</p></div>' + (tiene('reportes.exportar') ? '<div class="row">' + botonesExport() + '</div>' : '') + '</div>';
    h += '<div class="grid kpis">' + kpi('Total', st.total) + kpi('Pendientes', st.pendientes, '', st.pendientes > 0) + kpi('Abiertas', st.abiertas) + kpi('Cerradas', st.cerradas) + kpi('Primera atención', st.minutos_primera_atencion == null ? '—' : st.minutos_primera_atencion + ' min', 'promedio') + '</div>';
    h += '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(260px,1fr));margin-top:16px"><div class="card"><b>Por estado</b>' + hbarras(st.por_estado, 'etiqueta', 'cantidad') + '</div><div class="card"><b>Por canal</b>' + hbarras(st.por_canal.map(function (x) { return { c: CANAL[x.canal] || x.canal, cantidad: x.cantidad }; }), 'c', 'cantidad') + '</div><div class="card"><b>Por trabajador</b>' + hbarras(st.por_trabajador, 'trabajador', 'cantidad') + '</div></div>';
    if (st.asignacion) {
      var celdaEst = function (e) { return e ? '<td class="num">' + e + '</td>' : '<td class="num" style="opacity:.4">0</td>'; };
      h += '<h3>Asignación por trabajador <span class="badge b-ama">Solo administradores de Lia</span></h3><div class="card">' + tabla(['Trabajador', '#Total', '#Pendientes', '#En atención', '#Contactadas', '#Cerradas', 'N° de solicitudes asignadas'], st.asignacion.map(function (t) {
        var nums = t.solicitudes.map(numAtencion).join(' ');
        return '<tr><td><b>' + esc(t.trabajador) + '</b></td><td class="num"><b>' + t.total + '</b></td>' + celdaEst(t.pendiente) + celdaEst(t.en_atencion) + celdaEst(t.contactada) + celdaEst(t.cerrada) + '<td>' + nums + '</td></tr>';
      })) + '' + leyendaEstados() + '</div>';
      h += '<h3>Solicitudes por canal y estado <span class="badge b-ama">Solo administradores de Lia</span></h3><div class="card">' + tabla(['Canal', '#Total', '#Pendientes', '#En atención', '#Contactadas', '#Cerradas'], st.por_canal_estado.map(function (k) {
        return '<tr><td>' + esc(CANAL[k.canal] || k.canal) + '</td><td class="num"><b>' + k.total + '</b></td>' + celdaEst(k.pendiente) + celdaEst(k.en_atencion) + celdaEst(k.contactada) + celdaEst(k.cerrada) + '</tr>';
      })) + '</div>';
    }
    h += '<h3>Solicitudes</h3><div class="card"><div class="filtros" id="der-f"><label>Estado<select data-f="estado">' + opciones([['abiertas', 'Abiertas'], ['pendiente', 'Pendientes'], ['en_atencion', 'En atención'], ['contactada', 'Contactadas'], ['cerrada', 'Cerradas']], derFiltros.estado, 'Todas') + '</select></label>' +
      '<label>Canal<select data-f="canal">' + opciones([['web', 'Chatbot web'], ['totem', 'Tótem']], derFiltros.canal, 'Todos') + '</select></label>' +
      '<label>Asignado a<select data-f="asignado_id">' + opciones(asig.map(function (a) { return [a.id, a.nombre || a.usuario]; }), derFiltros.asignado_id, 'Todos') + '</select></label>' +
      '<label>Desde<input type="date" data-f="desde" value="' + esc(derFiltros.desde || '') + '"></label><label>Hasta<input type="date" data-f="hasta" value="' + esc(derFiltros.hasta || '') + '"></label></div>' +
      '<div class="row"><button class="btn" id="der-buscar">Filtrar</button><button class="btn sec" id="der-reset">Restablecer</button></div><div id="der-lista" style="margin-top:10px"></div></div>';
    setTimeout(function () {
      $('der-buscar').addEventListener('click', function () { derFiltros = valorFiltros($('der-f')); derPag = 1; listarDer(); });
      $('der-reset').addEventListener('click', function () { derFiltros = { estado: 'abiertas' }; derPag = 1; cargar(); });
      enlazarExport($('vista'), '/reportes/exportar', function () { return Object.assign({ tabla: 'solicitudes_derivadas' }, derFiltros); });
      listarDer();
    }, 0);
    return h;
  });
}
function listarDer() {
  get('/derivaciones', Object.assign({}, derFiltros, { pagina: derPag })).then(function (r) {
    $('der-lista').innerHTML = tabla(['N°', 'Fecha', 'Canal', 'Motivo', 'Contacto', 'Estado', 'Asignado a', ''], r.items.map(function (d) {
      return '<tr><td>' + d.id + '</td><td>' + fecha(d.creada) + '</td><td>' + esc(CANAL[d.canal] || d.canal) + '</td><td>' + esc(d.motivo_etiqueta) + '</td><td>' + esc(d.contacto_nombre || '—') + '<br><small>' + esc([d.contacto_telefono, d.contacto_correo].filter(Boolean).join(' · ')) + '</small></td><td>' + etiquetaEstado(d.estado) +
        '</td><td>' + esc(d.asignado_nombre || '—') + '</td><td class="num"><button class="btn sec mini" data-d="' + d.id + '">Abrir</button></td></tr>';
    }), 'No hay solicitudes con esos filtros.') + paginador(r.total, r.pagina, r.por_pagina, function (n) { derPag = n; listarDer(); }, 'der-pag', 'Solicitudes');
    enlazarTarjetas();
  }, function (e) { $('der-lista').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
}
function pintarHilo(caja, mensajes) {
  caja.innerHTML = mensajes.length ? mensajes.map(function (x) {
    if (x.autor === 'sistema') return '<div class="msg m-sis" data-id="' + x.id + '">' + esc(x.texto) + '</div>';
    var mio = x.autor === 'trabajador';
    return '<div class="msg ' + (mio ? 'm-cliente' : 'm-bot') + '" data-id="' + x.id + '"><b>' + esc(mio ? (x.nombre || 'Equipo') : (x.nombre || 'Cliente')) + '</b><br>' + esc(x.texto) + '<br><small>' + fecha(x.creado) + '</small></div>';
  }).join('') : '<div class="vacio">Todavía no hay mensajes en este chat.</div>';
  caja.scrollTop = caja.scrollHeight;
}
function detalleDerivacion(id) {
  var gest = tiene('derivaciones.gestionar');
  Promise.all([get('/derivaciones/' + id), gest ? get('/derivaciones/asignables') : Promise.resolve({ trabajadores: [] }), get('/derivaciones/' + id + '/chat')]).then(function (r) {
    var d = r[0], asig = r[1].trabajadores, hilo = r[2];
    var yo = ctx.usuario.id, abierta = d.estado !== 'cerrada', web = d.canal === 'web', mia = d.asignado_id === yo;
    var tel = String(d.contacto_telefono || '').replace(/[^\d+]/g, '');
    var html = '<dl><dt>Estado</dt><dd>' + etiquetaEstado(d.estado) + '</dd><dt>Fecha y hora</dt><dd>' + fecha(d.creada) + '</dd><dt>Canal de origen</dt><dd>' + esc(CANAL[d.canal] || d.canal) + '</dd><dt>Motivo</dt><dd>' + esc(d.motivo_etiqueta) + (d.detalle ? ' · ' + esc(d.detalle) : '') +
      '</dd><dt>Contacto</dt><dd>' + esc(d.contacto_nombre || 'Sin nombre') + (gest && abierta ? ' <button class="btn sec chico" id="dd-nombre" type="button" title="Corregir el nombre del cliente">✏️ Corregir nombre</button>' : '') + (d.contacto_telefono ? ' · ' + esc(d.contacto_telefono) : '') + (d.contacto_correo ? ' · ' + esc(d.contacto_correo) : '') + (!d.contacto_telefono && !d.contacto_correo ? ' <small>(no dejó teléfono ni correo)</small>' : '') +
      '</dd><dt>Trabajador asignado</dt><dd>' + esc(d.asignado_nombre || 'Sin asignar') + '</dd>' + (d.solucion ? '<dt>Solución</dt><dd>' + esc(d.solucion) + '</dd>' : '') + '</dl>';
    var acciones = '';
    if (gest && abierta && !d.asignado_id) acciones += '<button class="btn" id="dd-tomar">Tomar esta solicitud</button>';
    if (gest && abierta && d.asignado_id && !mia) acciones += '<button class="btn sec" id="dd-mia">Asignármela</button>';
    if (tel.length >= 6 && abierta) acciones += '<a class="btn sec" id="dd-llamar" href="tel:' + esc(tel) + '">📞 Llamar a ' + esc(d.contacto_telefono) + '</a>';
    if (acciones) html += '<div class="row" style="margin:10px 0">' + acciones + '</div>';
    // La ventana se divide en pestañas: «Atender» (chat y cierre), «Gestionar» (asignar y estado) e «Historial» (opcional).
    var pAtender = '', pHistorial = '', pGestion = '';
    if (web) {
      pAtender += '<div id="dd-ctx"></div><h3>Chat con el cliente</h3><div class="chat hilo" id="dd-hilo" aria-live="polite"></div><div class="sub" id="dd-escribe" hidden>✏️ El cliente está escribiendo…</div>';
      if (gest && abierta && mia) pAtender += '<div class="rapidas" id="dd-rap" aria-label="Respuestas rápidas"></div><div class="envio"><input id="dd-texto" maxlength="1000" placeholder="Escribe tu respuesta al cliente…" aria-label="Respuesta al cliente"><button class="btn" id="dd-enviar">Enviar</button></div><div id="dd-chatmsg"></div>';
      else if (abierta) pAtender += '<div class="nota" style="margin-top:8px">' + (d.asignado_id ? 'Solo quien tiene asignada la solicitud puede responder.' : 'Toma la solicitud para responder al cliente.') + '</div>';
      if (gest && abierta && mia) pAtender += '<h3>Cerrar la solicitud</h3><div class="envio"><input id="dd-solucion" maxlength="500" placeholder="¿Cómo se resolvió? (queda anotado)" aria-label="Solución"><button class="btn sec" id="dd-cerrar-sol">Cerrar solicitud</button></div><div id="dd-solmsg"></div>';
    }
    pHistorial += '<h3>Historial de la conversación con el asistente</h3><div class="chat">' + (d.historial_conversacion.length ? d.historial_conversacion.map(function (x) { return '<div class="msg ' + (x.rol === 'cliente' ? 'm-cliente' : 'm-bot') + '">' + esc(x.texto) + '<br><small>' + fecha(x.creado) + '</small></div>'; }).join('') : '<div class="vacio">Sin mensajes registrados.</div>') + '</div>';
    pHistorial += '<h3>Seguimiento</h3>' + tabla(['Fecha', 'Estado', 'Por', 'Nota'], d.historial_estados.map(function (h) { return '<tr><td>' + fecha(h.creado) + '</td><td>' + esc(ESTADO_DER[h.estado] || h.estado) + '</td><td>' + esc(h.usuario) + '</td><td>' + esc(h.nota) + '</td></tr>'; }));
    if (gest) {
      pGestion += '<div class="filtros"><label>Asignar a<select id="dd-asig">' + opciones(asig.map(function (a) { return [a.id, a.nombre || a.usuario]; }), d.asignado_id, 'Sin asignar') + '</select></label>' +
        '<label>Nuevo estado<select id="dd-est">' + opciones(Object.keys(ESTADO_DER).map(function (k) { return [k, ESTADO_DER[k]]; }), d.estado) + '</select></label><label>Nota (opcional)<input id="dd-nota" maxlength="300"></label></div><div id="dd-msg"></div>' +
        '<div class="row"><button class="btn" id="dd-guardar">Guardar cambios</button></div>';
    } else pGestion = '<div class="nota">No tienes permiso para gestionar solicitudes.</div>';
    var pestanas = (web ? [['atender', 'Atender', pAtender]] : []).concat([['gestionar', 'Gestionar', pGestion], ['historial', 'Historial', pHistorial]]);
    var inicial = pestanas[0][0];
    html += '<div class="tabs" role="tablist" style="margin-top:12px">' + pestanas.map(function (t) { return '<button class="tab" role="tab" type="button" data-pt="' + t[0] + '" aria-selected="' + (t[0] === inicial) + '">' + t[1] + '</button>'; }).join('') + '</div>' +
      pestanas.map(function (t) { return '<div class="pestana" role="tabpanel" data-pp="' + t[0] + '"' + (t[0] === inicial ? '' : ' hidden') + '>' + t[2] + '</div>'; }).join('') +
      '<div class="row" style="margin-top:12px"><button class="btn sec" id="dd-cerrar">Cerrar ventana</button></div>';
    var m = modal('Solicitud #' + d.id, html, true);
    m.querySelector('#dd-cerrar').addEventListener('click', m.cerrar);
    Array.prototype.forEach.call(m.querySelectorAll('[data-pt]'), function (bt) {
      bt.addEventListener('click', function () {
        var quiero = bt.getAttribute('data-pt');
        Array.prototype.forEach.call(m.querySelectorAll('[data-pt]'), function (x) { x.setAttribute('aria-selected', String(x === bt)); });
        Array.prototype.forEach.call(m.querySelectorAll('[data-pp]'), function (x) { x.hidden = x.getAttribute('data-pp') !== quiero; });
        var c = m.querySelector('#dd-hilo'); if (quiero === 'atender' && c) c.scrollTop = c.scrollHeight;
      });
    });
    function reabrir() { m.cerrar(); detalleDerivacion(id); if (seccion === 'seguimiento') listarDer(); }
    function accion(btn, ruta, cuerpo, destinoMsg) {
      if (!btn) return;
      btn.addEventListener('click', function () {
        btn.disabled = true;
        api('POST', ruta, cuerpo ? cuerpo() : {}).then(function () { toast('Listo'); reabrir(); },
          function (e) { btn.disabled = false; var z = m.querySelector(destinoMsg || '#dd-msg'); if (z) z.innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; else toast(e.message, true); });
      });
    }
    accion(m.querySelector('#dd-tomar'), '/derivaciones/' + id + '/tomar');
    accion(m.querySelector('#dd-mia'), '/derivaciones/' + id + '/asignar', function () { return { trabajador_id: yo }; });
    var sol = m.querySelector('#dd-solucion');
    accion(m.querySelector('#dd-cerrar-sol'), '/derivaciones/' + id + '/cerrar', function () { return { solucion: sol.value }; }, '#dd-solmsg');
    if (web) {
      var caja = m.querySelector('#dd-hilo'), ultimo = 0;
      pintarHilo(caja, hilo.mensajes); hilo.mensajes.forEach(function (x) { if (x.id > ultimo) ultimo = x.id; });
      var enviar = m.querySelector('#dd-enviar'), texto = m.querySelector('#dd-texto');
      // carrito del cliente junto al chat (se actualiza con el chat)
      var cx = m.querySelector('#dd-ctx');
      var cargarCtx = function () {
        if (!cx) return;
        get('/derivaciones/' + id + '/contexto').then(function (r) {
          cx.innerHTML = (r.carrito || []).length ? '<div class="ctx"><b>🛒 Carrito del cliente</b><ul>' + r.carrito.map(function (p) { return '<li>' + esc(p.cantidad) + ' × ' + esc(p.nombre) + ' — ' + clp(p.precio * p.cantidad) + '</li>'; }).join('') + '</ul><b>Total: ' + clp(r.total) + '</b></div>' : '<div class="nota">🛒 El cliente todavía no tiene productos en el carrito.</div>';
        }, function () { });
      };
      cargarCtx();
      // respuestas rápidas: insertan la frase en el cuadro de texto para revisarla antes de enviar
      var rap = m.querySelector('#dd-rap');
      if (rap && texto) get('/derivaciones/respuestas-rapidas').then(function (r) {
        (r.respuestas || []).forEach(function (t) {
          var b = document.createElement('button'); b.type = 'button'; b.className = 'chip'; b.textContent = t.length > 40 ? t.slice(0, 38) + '…' : t; b.title = t;
          b.addEventListener('click', function () { texto.value = (texto.value ? texto.value + ' ' : '') + t; texto.focus(); });
          rap.appendChild(b);
        });
      }, function () { });
      var bn = m.querySelector('#dd-nombre');
      if (bn) bn.addEventListener('click', function () {
        var f = modal('Corregir nombre del cliente', '<form class="form"><label>Nombre<input id="nn" maxlength="100" value="' + esc(d.contacto_nombre || '') + '" required></label><div id="nn-m"></div><div class="row"><button class="btn" type="submit">Guardar</button></div></form>');
        f.querySelector('form').addEventListener('submit', function (e) {
          e.preventDefault();
          api('POST', '/derivaciones/' + id + '/contacto', { nombre: f.querySelector('#nn').value }).then(function () { f.cerrar(); toast('Nombre actualizado'); reabrir(); if (seccion === 'flujo') cargar(); },
            function (er) { f.querySelector('#nn-m').innerHTML = '<div class="aviso">' + esc(er.message) + '</div>'; });
        });
      });
      if (enviar) {
        var mandar = function () {
          var t = texto.value.trim(); if (!t) return;
          enviar.disabled = true;
          api('POST', '/derivaciones/' + id + '/mensaje', { texto: t }).then(function (h) {
            texto.value = ''; enviar.disabled = false; refrescarAvisos(); pintarHilo(caja, h.mensajes); ultimo = h.mensajes.length ? h.mensajes[h.mensajes.length - 1].id : ultimo; texto.focus();
          }, function (e) { enviar.disabled = false; m.querySelector('#dd-chatmsg').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
        };
        enviar.addEventListener('click', mandar);
        var ultAviso = 0;
        texto.addEventListener('input', function () {
          var t = Date.now(); if (!texto.value || t - ultAviso < 2500) return; ultAviso = t;
          api('POST', '/derivaciones/' + id + '/escribiendo', {}).catch(function () { });
        });
        texto.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); mandar(); } });
      }
      // mientras la ventana está abierta y la solicitud sigue abierta, se buscan mensajes nuevos cada 5 segundos
      if (abierta) {
        var reloj = setInterval(function () {
          if (!document.body.contains(m)) { clearInterval(reloj); return; }
          if (document.hidden) return;
          cargarCtx();
          get('/derivaciones/' + id + '/chat').then(function (h) {
            var ult = h.mensajes.length ? h.mensajes[h.mensajes.length - 1].id : 0;
            if (ult !== ultimo) { ultimo = ult; pintarHilo(caja, h.mensajes); }
            var ind = m.querySelector('#dd-escribe'); if (ind) ind.hidden = !h.cliente_escribe;
          }, function () { });
        }, 3000);
      }
    }
    var g = m.querySelector('#dd-guardar');
    if (g) g.addEventListener('click', function () {
      var asignar = m.querySelector('#dd-asig').value, estado = m.querySelector('#dd-est').value, nota = m.querySelector('#dd-nota').value, pasos = [];
      if (String(asignar || '') !== String(d.asignado_id || '') && asignar) pasos.push(function () { return api('POST', '/derivaciones/' + d.id + '/asignar', { trabajador_id: Number(asignar), nota: nota }); });
      if (estado !== d.estado) pasos.push(function () { return api('POST', '/derivaciones/' + d.id + '/estado', { estado: estado, nota: nota }); });
      if (!pasos.length) { m.querySelector('#dd-msg').innerHTML = '<div class="nota">No hay cambios para guardar.</div>'; return; }
      g.disabled = true;
      pasos.reduce(function (p, f) { return p.then(f); }, Promise.resolve()).then(function () { m.cerrar(); toast('Solicitud actualizada'); cargar(); },
        function (e) { g.disabled = false; m.querySelector('#dd-msg').innerHTML = '<div class="aviso">' + esc(e.message) + '</div>'; });
    });
  }, function (e) { toast(e.message, true); });
}
