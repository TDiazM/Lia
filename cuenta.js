/*
 * Menú de cuenta compartido (paneles de administración de Lia, cliente y empresarial ERP).
 *
 * Uso:  MenuCuenta.montar(elemento, { nombre: 'Tomás', cargo: 'Administrador general', onClave: function () {...} })
 * Muestra el nombre del usuario como botón; al abrirlo aparecen su cargo (solo informativo),
 * «Cambiar contraseña» y «Cerrar sesión». Se cierra al elegir una opción, al hacer clic fuera o con Escape.
 * El nombre y el cargo vienen siempre de la sesión: nada está escrito a mano.
 */
(function () {
  'use strict';
  if (window.MenuCuenta) return;

  var CSS = [
    '.cuenta{position:relative;display:inline-block;font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}',
    '.cuenta-btn{display:inline-flex;align-items:center;gap:9px;background:var(--cream-50,#FAF7EE);color:var(--forest-950,#283627);border:1px solid var(--mint-200,#CDE2C7);border-radius:999px;padding:5px 12px 5px 6px;font:inherit;font-size:14px;font-weight:600;cursor:pointer;max-width:240px}',
    '.cuenta-btn:hover,.cuenta-btn[aria-expanded=true]{background:var(--mint-100,#E8F2E5)}',
    '.cuenta-btn:focus-visible,.cuenta-op:focus-visible{outline:2px solid var(--terra,#C9796A);outline-offset:2px}',
    '.cuenta-ini{flex:none;width:28px;height:28px;border-radius:50%;background:var(--forest-800,#5E7A5D);color:#fff;display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:800;text-transform:uppercase}',
    '.cuenta-nom{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}',
    '.cuenta-flecha{flex:none;font-size:10px;opacity:.7;transition:transform .15s}',
    '.cuenta-btn[aria-expanded=true] .cuenta-flecha{transform:rotate(180deg)}',
    '.cuenta-menu{position:absolute;right:0;top:calc(100% + 8px);min-width:240px;z-index:60;background:#fff;border:1px solid var(--mint-200,#CDE2C7);border-radius:14px;box-shadow:0 12px 32px rgba(40,54,39,.18);padding:6px;display:none}',
    '.cuenta-menu.abierto{display:block}',
    '.cuenta-info{padding:10px 12px 9px;border-bottom:1px solid var(--mint-200,#CDE2C7);margin-bottom:4px}',
    '.cuenta-info b{display:block;font-size:14px;color:var(--forest-950,#283627);word-break:break-word}',
    '.cuenta-info span{display:block;font-size:12px;color:rgba(40,54,39,.7);margin-top:1px}',
    '.cuenta-op{display:block;width:100%;text-align:left;background:none;border:0;font:inherit;font-size:14px;font-weight:600;color:var(--forest-950,#283627);padding:9px 12px;border-radius:9px;cursor:pointer}',
    '.cuenta-op:hover{background:var(--mint-100,#E8F2E5)}',
    '.cuenta-op.salir{color:var(--terra-600,#B56354)}',
    '@media (max-width:560px){.cuenta-menu{min-width:220px}.cuenta-btn{max-width:190px}}',
    '@media (prefers-reduced-motion:reduce){.cuenta-flecha{transition:none}}'
  ].join('');

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }

  function salir() {
    function ir() { location.href = '/login'; }
    fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin' }).then(ir, ir);
  }

  var abierto = null;   // un solo menú abierto a la vez

  function cerrar() {
    if (!abierto) return;
    abierto.menu.classList.remove('abierto');
    abierto.btn.setAttribute('aria-expanded', 'false');
    abierto = null;
  }
  document.addEventListener('click', function (e) { if (abierto && !abierto.raiz.contains(e.target)) cerrar(); });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && abierto) { var b = abierto.btn; cerrar(); b.focus(); } });

  function montar(contenedor, op) {
    if (!document.getElementById('cuenta-css')) {
      var st = document.createElement('style'); st.id = 'cuenta-css'; st.textContent = CSS; document.head.appendChild(st);
    }
    var nombre = op.nombre || '';
    contenedor.innerHTML =
      '<div class="cuenta">' +
        '<button type="button" class="cuenta-btn" aria-haspopup="true" aria-expanded="false">' +
          '<span class="cuenta-ini" aria-hidden="true">' + esc(nombre.charAt(0) || '?') + '</span>' +
          '<span class="cuenta-nom">' + esc(nombre) + '</span><span class="cuenta-flecha" aria-hidden="true">▼</span>' +
        '</button>' +
        '<div class="cuenta-menu" role="menu">' +
          '<div class="cuenta-info"><b>' + esc(nombre) + '</b><span>' + esc(op.cargo || '') + '</span></div>' +
          '<button type="button" class="cuenta-op" role="menuitem" data-a="clave">Cambiar contraseña</button>' +
          '<button type="button" class="cuenta-op salir" role="menuitem" data-a="salir">Cerrar sesión</button>' +
        '</div>' +
      '</div>';
    var raiz = contenedor.querySelector('.cuenta'), btn = raiz.querySelector('.cuenta-btn'), menu = raiz.querySelector('.cuenta-menu');
    btn.addEventListener('click', function () {
      var estaba = abierto && abierto.menu === menu;
      cerrar();
      if (!estaba) { menu.classList.add('abierto'); btn.setAttribute('aria-expanded', 'true'); abierto = { raiz: raiz, menu: menu, btn: btn }; }
    });
    menu.addEventListener('click', function (e) {
      var o = e.target.closest('[data-a]'); if (!o) return;
      cerrar();
      if (o.getAttribute('data-a') === 'salir') salir();
      else if (typeof op.onClave === 'function') op.onClave();
    });
  }

  window.MenuCuenta = { montar: montar };
})();
