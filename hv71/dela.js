/* Håve-data – dela-knapp. Standard på alla analyssidor.
   Lägg in på en sida med:  <script src="../dela.js" defer></script>
   Knappen hamnar under ögonblicksrutan (.snap) eller sidhuvudet, och en gång till sist på sidan.
   Mobil: telefonens egen dela-meny. Dator: länken kopieras. */
(function () {
  'use strict';
  var css = '.dela{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:14px 0 4px}' +
    '.dela button{display:inline-flex;align-items:center;gap:8px;font:600 15px/1 var(--sans,inherit);' +
    'color:#0b1730;background:#FCD213;border:0;border-radius:999px;padding:11px 18px;cursor:pointer;min-height:44px}' +
    '.dela button:hover{filter:brightness(1.08)}.dela button:focus-visible{outline:3px solid #fff;outline-offset:2px}' +
    '.dela .klar{font-size:14px;color:var(--sage,#a9b6cc)}' +
    '.dela-slut{margin:28px 0 8px;padding:18px;border-radius:14px;background:var(--raise,#13294d)}' +
    '.dela-slut p{margin:0 0 10px;font-size:15.5px}';
  var st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

  var url = location.origin + location.pathname;
  var titel = (document.querySelector('h1') || {}).textContent || document.title;
  var ikon = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12v7a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-7"/>' +
    '<path d="M12 3v13"/><path d="M7 8l5-5 5 5"/></svg>';

  function knapp(text) {
    var d = document.createElement('div'); d.className = 'dela';
    d.innerHTML = '<button type="button">' + ikon + '<span>' + text + '</span></button><span class="klar" aria-live="polite"></span>';
    var b = d.querySelector('button'), klar = d.querySelector('.klar');
    b.addEventListener('click', function () {
      if (navigator.share) {
        navigator.share({ title: titel.trim(), text: titel.trim() + ' – Håve-data', url: url }).catch(function () {});
        return;
      }
      var visa = function (t) { klar.textContent = t; setTimeout(function () { klar.textContent = ''; }, 4000); };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(function () { visa('Länken är kopierad – klistra in den där du vill dela.'); },
          function () { visa(url); });
      } else { visa(url); }
    });
    return d;
  }

  function init() {
    var topp = document.querySelector('.pagehead .snap') || document.querySelector('.pagehead');
    if (topp) topp.parentNode.insertBefore(knapp('Dela'), topp.nextSibling);
    var main = document.querySelector('main') || document.body;
    var slut = document.createElement('div'); slut.className = 'dela-slut';
    slut.innerHTML = '<p><b>Tyckte du det här var intressant?</b> Skicka det vidare.</p>';
    slut.appendChild(knapp('Dela sidan'));
    main.appendChild(slut);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
