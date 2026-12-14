'use strict';
// Panel de gestión · avisos de atención
// Estos archivos comparten el mismo ámbito (se cargan en orden desde panel.html): el orden importa.

// ------------------------------------------------------------ AVISOS: nuevas solicitudes y clientes que respondieron
var avisosAt = { items: [], nuevas: 0, respuestas: 0, para_mi: 0 }, avisosPrimera = true, avisosFirma = '', tableroViejo = false;
var TITULO_BASE = document.title;
function sonidoActivo() { try { return localStorage.getItem('lia_sonido') !== '0'; } catch (e) { return true; } }
function fijarSonido(v) { try { localStorage.setItem('lia_sonido', v ? '1' : '0'); } catch (e) { } }
function pitido() {           // un tono corto generado por el navegador (sin archivos de audio)
  if (!sonidoActivo()) return;
  try {
    var AC = window.AudioContext || window.webkitAudioContext; if (!AC) return;
    var a = pitido.ctx || (pitido.ctx = new AC()); if (a.state === 'suspended') a.resume();
    var o = a.createOscillator(), g = a.createGain();
    o.type = 'sine'; o.frequency.value = 880; g.gain.value = 0.08; o.connect(g); g.connect(a.destination);
    o.start(); g.gain.exponentialRampToValueAtTime(0.0001, a.currentTime + 0.35); o.stop(a.currentTime + 0.4);
  } catch (e) { }
}
function avisoDe(id) {
  for (var i = 0; i < avisosAt.items.length; i++) if (avisosAt.items[i].id === Number(id)) return avisosAt.items[i];
  return null;
}
function refrescarAvisos() {
  if (!ctx || !tiene('derivaciones.ver')) return;
  get('/derivaciones/avisos').then(function (r) {
    if (!r || !Array.isArray(r.items)) return;
    var vistos = {};
    avisosAt.items.forEach(function (x) { vistos[x.tipo + x.id + ':' + x.ultimo] = 1; });
    var nuevo = r.items.filter(function (x) { return (x.tipo === 'nueva' || x.mia) && !vistos[x.tipo + x.id + ':' + x.ultimo]; })[0];
    var firma = r.items.map(function (x) { return x.tipo + x.id + ':' + x.ultimo + (x.mia ? 'm' : ''); }).join(',');
    var cambio = firma !== avisosFirma, antes = avisosAt.para_mi;
    avisosAt = r; avisosFirma = firma;
    document.title = (r.para_mi ? '(' + r.para_mi + ') ' : '') + TITULO_BASE;
    if (r.para_mi !== antes) pintarMenu();
    if (nuevo && !avisosPrimera) { pitido(); toast(nuevo.tipo === 'nueva' ? '🆕 Nueva solicitud de un cliente' : '💬 Un cliente respondió en la solicitud #' + nuevo.id); }
    avisosPrimera = false;
    // el tablero se actualiza solo cuando algo cambió. Si hay una ventana abierta se espera a que se cierre (no se pierde el cambio).
    if (cambio) tableroViejo = true;
    repintarTablero();
  }, function () { });
}
function repintarTablero() {
  if (!tableroViejo || seccion !== 'flujo' || document.querySelector('.fondo')) return;
  tableroViejo = false; cargar();
}
setInterval(function () { if (ctx) refrescarAvisos(); }, 8000);
setInterval(repintarTablero, 1500);          // al cerrar la ventana de una solicitud, el tablero se pone al día enseguida
