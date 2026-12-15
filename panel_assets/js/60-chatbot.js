'use strict';
// Panel de gestión · chatbot
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ COTIZACIONES POR SEGUIR (dentro de Chatbot)
var SEG_ESTADO = { pendiente: 'Pendiente', contactada: 'Contactada', vendida: 'Vendida', descartada: 'Descartada' };
function htmlSeguir(d) {
  var puede = tiene('cotizaciones.gestionar');
  var sel = [1, 2, 3, 7, 14, 30].map(function (n) { return '<option value="' + n + '"' + (n === d.dias ? ' selected' : '') + '>' + n + (n === 1 ? ' día' : ' días') + '</option>'; }).join('');
  var h = '<p class="sub" style="margin:0 0 10px">Cotizaciones del chat que siguen sin cerrarse. Contacta al cliente y marca el resultado. Una «posible venta» es solo una pista: significa que después de cotizar se vendió alguno de esos productos; tú decides si fue la misma persona.</p>' +
    '<div class="row" style="margin-bottom:10px"><label style="display:flex;gap:8px;align-items:center">Con más de <select id="cs-dias" style="width:auto">' + sel + '</select> sin cerrar</label><span class="sub">' + d.total + ' cotizaciones · ' + clp(d.monto) + ' por recuperar</span></div>';
  return h + tabla(['N°', 'Fecha', 'Productos', '#Total', 'Aviso', 'Estado', puede ? 'Acciones' : ''], d.items.map(function (c) {
    var aviso = c.posible_venta ? '<span class="badge b-ama">Posible venta #' + c.posible_venta.numero + '</span>' : '';
    var acc = '';
    if (puede) {
      acc = '<select data-cs-estado="' + c.id + '" style="width:auto"><option value="">Marcar como…</option>' + ['contactada', 'vendida', 'descartada'].map(function (e) { return '<option value="' + e + '">' + SEG_ESTADO[e] + '</option>'; }).join('') + '</select>';
      if (c.tiene_correo && !c.recordatorio_en) acc += ' <button class="btn sec mini" data-cs-rec="' + c.id + '" title="Se envía una sola vez, con un texto fijo">Enviar recordatorio a ' + esc(c.correo) + '</button>';
      else if (c.recordatorio_en) acc += ' <span class="sub">Recordatorio enviado</span>';
    }
    return '<tr><td>' + c.id + '</td><td>' + fecha(c.creada) + '</td><td>' + c.items.map(function (i) { return esc(i.nombre); }).join('<br>') + (c.nota ? '<br><small>' + esc(c.nota) + '</small>' : '') + '</td><td class="num">' + clp(c.total) + '</td><td>' + aviso + '</td><td>' + esc(SEG_ESTADO[c.estado] || c.estado) + '</td>' + (puede ? '<td>' + acc + '</td>' : '<td></td>') + '</tr>';
  }), 'No hay cotizaciones pendientes de seguimiento con ese plazo.');
}
function enlazarSeguir() {
  var caja = $('cs-caja');
  if (!caja) return;
  function recargar(dias) { return get('/chatbot/cotizaciones/seguimiento', { dias: dias }).then(function (d) { caja.innerHTML = htmlSeguir(d); enlazarSeguir(); }, function (e) { toast(e.message, true); }); }
  var dias = $('cs-dias');
  if (dias) dias.addEventListener('change', function () { recargar(dias.value); });
  Array.prototype.forEach.call(caja.querySelectorAll('[data-cs-estado]'), function (el) {
    el.addEventListener('change', function () {
      if (!el.value) return;
      var nota = el.value === 'contactada' || el.value === 'descartada' ? (window.prompt('Nota (opcional, máximo 300 caracteres):', '') || '') : '';
      api('POST', '/chatbot/cotizaciones/' + el.getAttribute('data-cs-estado') + '/seguimiento', { estado: el.value, nota: nota }).then(function () { toast('Guardado'); recargar(dias ? dias.value : 2); }, function (e) { toast(e.message, true); });
    });
  });
  Array.prototype.forEach.call(caja.querySelectorAll('[data-cs-rec]'), function (b) {
    b.addEventListener('click', function () {
      if (!window.confirm('Se enviará UN correo de recordatorio al cliente, con un texto fijo. ¿Continuar?')) return;
      b.disabled = true;
      api('POST', '/chatbot/cotizaciones/' + b.getAttribute('data-cs-rec') + '/recordatorio', {}).then(function () { toast('Recordatorio enviado'); recargar(dias ? dias.value : 2); }, function (e) { toast(e.message, true); b.disabled = false; });
    });
  });
}

// ------------------------------------------------------------ CHATBOT
function vChatbot() {
  var puedeCfg = tiene('chatbot.configurar');
  return Promise.all([get('/chatbot/conversaciones'), get('/chatbot/estadisticas'), puedeCfg ? get('/chatbot/config') : Promise.resolve(null), get('/chatbot/sin-respuesta').catch(function () { return null; }), puedeCfg ? get('/asistente/no-entendidos').catch(function () { return null; }) : Promise.resolve(null), get('/chatbot/cotizaciones').catch(function () { return null; }), get('/chatbot/cotizaciones/seguimiento').catch(function () { return null; }), get('/chatbot/busquedas-sin-resultado').catch(function () { return null; })]).then(function (r) {
    var conv = r[0].conversaciones, st = r[1], cfg = r[2], sinResp = r[3], noEnt = r[4], cots = r[5], seg = r[6], falt = r[7];
    var h = '<h2>Chatbot</h2><p class="sub">Conversaciones del asistente en el chatbot web y el tótem. El asistente usa el catálogo y el stock actualizados del ERP.</p>';
    h += '<div class="grid kpis">' + kpi('Consultas (período)', num(st.chatbot.consultas)) + kpi('Conversaciones', num(st.chatbot.conversaciones)) + (st.derivaciones ? kpi('Solicitudes derivadas', st.derivaciones.total, st.derivaciones.pendientes + ' pendientes') : '') + '</div>';
    h += '<div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(300px,1fr));margin-top:16px"><div class="card"><b>Consultas por día</b>' + barras(st.chatbot.serie, 'periodo', 'consultas') + '</div><div class="card"><b>Distribución por canal</b>' + hbarras(st.chatbot.por_canal.map(function (x) { return { canal: CANAL[x.canal] || x.canal, n: x.consultas != null ? x.consultas : x.cantidad }; }), 'canal', 'n') + '</div></div>';
    if (st.chatbot.serie_canal) {
      h += '<h3>Desglose por canal <span class="badge b-ama">Solo administradores de Lia</span></h3><div class="card">' + tabla(['Canal', '#Consultas', '#Conversaciones', '#Consultas por conversación'], st.chatbot.por_canal.map(function (x) {
        return '<tr><td>' + esc(CANAL[x.canal] || x.canal) + '</td><td class="num">' + num(x.consultas) + '</td><td class="num">' + num(x.conversaciones) + '</td><td class="num">' + (x.promedio_consultas_por_conversacion || 0) + '</td></tr>';
      })) + '</div>';
    }
    if (cfg) {
      h += '<h3>Configuración del asistente</h3><div class="card"><form class="form2" id="cb-cfg"><label>Nombre del asistente<input id="cb-n" maxlength="60" value="' + esc(cfg.asistente_nombre) + '"></label><label>Color del chatbot (botón y encabezado del chat)<span class="row" style="gap:8px;flex-wrap:nowrap"><input type="color" id="cb-cp" value="' + esc(/^#[0-9a-fA-F]{6}$/.test(cfg.asistente_color || '') ? cfg.asistente_color : '#5E7A5D') + '" style="width:56px;padding:2px;height:38px;flex:none"><input id="cb-c" maxlength="20" value="' + esc(cfg.asistente_color) + '" placeholder="#5E7A5D"></span></label>' +
        '<label style="grid-column:1/-1">Mensaje de bienvenida<textarea id="cb-b" rows="2" maxlength="300">' + esc(cfg.asistente_bienvenida) + '</textarea></label><fieldset style="grid-column:1/-1;border:1px solid #d8e0cf;border-radius:10px;padding:10px 14px"><legend>Horario de atención</legend>' +
        '<label style="display:flex;gap:8px;align-items:center;font-weight:500"><input type="checkbox" id="cb-h-on"' + (cfg.horario_activo ? ' checked' : '') + '> Avisar al cliente cuando pida una persona fuera de horario</label>' +
        '<div class="row" style="gap:12px;flex-wrap:wrap;margin:8px 0">' + ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo'].map(function (n, i) { return '<label style="display:flex;gap:4px;align-items:center;font-weight:400"><input type="checkbox" class="cb-h-dia" value="' + i + '"' + ((cfg.horario_dias || []).indexOf(i) >= 0 ? ' checked' : '') + '> ' + n + '</label>'; }).join('') + '</div>' +
        '<div class="row" style="gap:12px"><label>Desde<input type="time" id="cb-h-d" value="' + esc(cfg.horario_desde || '09:00') + '"></label><label>Hasta<input type="time" id="cb-h-h" value="' + esc(cfg.horario_hasta || '18:00') + '"></label></div></fieldset>' +
        '<label style="grid-column:1/-1;display:flex;gap:8px;align-items:center;font-weight:500"><input type="checkbox" id="cb-copia"' + (cfg.copia_cierre !== false ? ' checked' : '') + '> Al cerrar una solicitud, enviar al cliente una copia de la conversación (solo si dejó su correo)</label>' +
        '<div style="grid-column:1/-1"><div id="cb-m"></div><button class="btn" type="submit">Guardar configuración</button></div></form>' +
        '</div>' +
        '<h3>Respuestas rápidas para el equipo</h3><div class="card"><p class="sub" style="margin:0 0 10px">Frases que tu equipo puede insertar con un clic al conversar con un cliente. Una por línea (hasta 12). Si las dejas vacías se usan las de base.</p>' +
        '<form class="form" id="cb-rap"><textarea id="cb-rap-t" rows="6" maxlength="2600" aria-label="Respuestas rápidas"></textarea><div id="cb-rap-m"></div><div><button class="btn" type="submit">Guardar respuestas rápidas</button></div></form></div>';
    }
    if (sinResp) {
      h += '<h3>Preguntas sin respuesta</h3><div class="card"><p class="sub" style="margin:0 0 10px">Lo que los clientes buscaron y el asistente no encontró. Sirve para saber qué productos conviene agregar al catálogo.</p>' + tabla(['Pregunta del cliente', '#Veces', 'Tipo', 'Última vez'], sinResp.items.map(function (x) {
        return '<tr><td>' + esc(x.pregunta) + '</td><td class="num">' + x.veces + '</td><td>' + (x.tipo === 'fuera_de_tema' ? 'Fuera del tema' : 'Producto no encontrado') + '</td><td>' + fecha(x.ultima) + '</td></tr>';
      }), 'Todavía no hay preguntas sin respuesta.') + '</div>';
    }
    if (falt) {
      h += '<h3>Lo que piden y no encuentran</h3><div class="card"><p class="sub" style="margin:0 0 10px">Búsquedas de clientes que no devolvieron ningún producto, de las más repetidas a las menos (' + num(falt.total) + ' en total). Sirven para decidir qué productos comprar o qué sinónimos agregar. No guardan datos personales y se borran solas a los 180 días.</p>' + tabla(['Frase', '#Veces', 'Última vez'].concat(puedeCfg ? [''] : []), falt.items.map(function (x) {
        return '<tr><td>' + esc(x.frase) + '</td><td class="num">' + x.veces + '</td><td>' + esc(fecha(x.ultima)) + '</td>' + (puedeCfg ? '<td><button class="btn sec" data-quitar-falt="' + esc(x.frase) + '" type="button">Ya resuelto</button></td>' : '') + '</tr>';
      }), 'Todavía no hay búsquedas sin resultado.') + '</div>';
      setTimeout(function () {
        Array.prototype.forEach.call(document.querySelectorAll('[data-quitar-falt]'), function (b) {
          b.addEventListener('click', function () { api('POST', '/chatbot/busquedas-sin-resultado/descartar', { frase: b.getAttribute('data-quitar-falt') }).then(function () { cargar(); }, function (er) { toast(er.message, true); }); });
        });
      }, 0);
    }
    if (noEnt) {
      h += '<h3>Lo que el asistente interno no entendió</h3><div class="card"><p class="sub" style="margin:0 0 10px">Frases que escribió el personal y el asistente interno no supo responder. Sirven para saber qué enseñarle.</p>' + tabla(['Frase', '#Veces', 'Última vez'], noEnt.items.map(function (x) {
        return '<tr><td>' + esc(x.frase) + '</td><td class="num">' + x.veces + '</td><td>' + fecha(x.ultima) + '</td></tr>';
      }), 'Todo lo que le han preguntado, lo ha entendido.') + '</div>';
    }
    if (seg) h += '<h3>Cotizaciones por seguir</h3><div class="card" id="cs-caja">' + htmlSeguir(seg) + '</div>';
    if (cots) {
      h += '<h3>Cotizaciones generadas por el chatbot</h3><div class="card"><p class="sub" style="margin:0 0 10px">Los PDF que los clientes descargaron desde el chat. Sirven para hacer seguimiento: si cotizó, es una venta posible.</p>' + tabla(['N°', 'Fecha', 'Canal', 'Productos', '#Total', 'PDF'], cots.cotizaciones.map(function (c) {
        return '<tr><td>' + c.id + '</td><td>' + fecha(c.creada) + '</td><td>' + esc(CANAL[c.canal] || c.canal) + '</td><td>' + c.items.map(function (i) { return esc(i.nombre); }).join('<br>') + '</td><td class="num">' + clp(c.total) + '</td><td>' +
          (c.archivo && c.pdf_disponible ? '<a href="/api/pdf/' + encodeURIComponent(c.archivo) + '" target="_blank" rel="noopener">Descargar</a>' : (c.archivo ? '<span class="sub">Vencido</span>' : '—')) + '</td></tr>';
      }), 'Todavía no hay cotizaciones.') + '</div>';
    }
    h += '<h3>Conversaciones recientes</h3><div class="card">' + tabla(['Fecha', 'Canal', '#Mensajes', 'Último mensaje', ''], conv.map(function (c) {
      return '<tr><td>' + fecha(c.actualizada) + '</td><td>' + esc(CANAL[c.canal] || c.canal) + '</td><td class="num">' + c.n_mensajes + '</td><td>' + esc((c.ultimo_mensaje || '').slice(0, 90)) + '</td><td class="num"><button class="btn sec mini" data-cv="' + c.id + '">Ver</button></td></tr>';
    }), 'Aún no hay conversaciones.') + '</div>';
    setTimeout(function () {
      enlazarSeguir();
      var cp = $('cb-cp'), ct = $('cb-c');
      if (cp && ct) { cp.addEventListener('input', function () { ct.value = cp.value.toUpperCase(); }); ct.addEventListener('input', function () { if (/^#[0-9a-fA-F]{6}$/.test(ct.value)) cp.value = ct.value; }); }
      var fr = $('cb-rap');
      if (fr) {
        get('/derivaciones/respuestas-rapidas').then(function (r) { $('cb-rap-t').value = (r.respuestas || []).join('\n'); }, function () { });
        fr.addEventListener('submit', function (e) {
          e.preventDefault();
          api('PUT', '/derivaciones/respuestas-rapidas', { respuestas: $('cb-rap-t').value.split('\n') }).then(function (r) { $('cb-rap-t').value = r.respuestas.join('\n'); $('cb-rap-m').innerHTML = '<div class="ok">Respuestas guardadas.</div>'; },
            function (er) { $('cb-rap-m').innerHTML = '<div class="aviso">' + esc(er.message) + '</div>'; });
        });
      }
      var f = $('cb-cfg');
      if (f) f.addEventListener('submit', function (e) {
        e.preventDefault();
        api('PUT', '/chatbot/config', { asistente_nombre: $('cb-n').value, asistente_color: $('cb-c').value, asistente_bienvenida: $('cb-b').value, horario_activo: $('cb-h-on').checked, horario_dias: Array.prototype.map.call(document.querySelectorAll('.cb-h-dia:checked'), function (x) { return Number(x.value); }), horario_desde: $('cb-h-d').value, horario_hasta: $('cb-h-h').value, copia_cierre: $('cb-copia').checked }).then(function () { $('cb-m').innerHTML = '<div class="ok">Configuración guardada.</div>'; }, function (er) { $('cb-m').innerHTML = '<div class="aviso">' + esc(er.message) + '</div>'; });
      });
      Array.prototype.forEach.call($('vista').querySelectorAll('[data-cv]'), function (b) {
        b.addEventListener('click', function () {
          get('/chatbot/conversaciones/' + b.getAttribute('data-cv')).then(function (d) {
            var ms = d.mensajes || [];
            var m = modal('Conversación · ' + (CANAL[d.canal] || d.canal), '<div class="chat">' + ms.map(function (x) { return '<div class="msg ' + (x.rol === 'cliente' ? 'm-cliente' : 'm-bot') + '">' + esc(x.texto) + '<br><small>' + fecha(x.creado) + '</small></div>'; }).join('') + '</div><div class="row" style="margin-top:12px"><button class="btn sec" id="cv-ok">Cerrar</button></div>');
            m.querySelector('#cv-ok').addEventListener('click', m.cerrar);
          }, function (e) { toast(e.message, true); });
        });
      });
    }, 0);
    return h;
  });
}
