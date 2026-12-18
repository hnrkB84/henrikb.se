/* Håve-data – gemensam meny (18 dec 2026).
   Ersätter raden med flikar (.pagetabs) och hoppknapparna (.secnav, .toc) med EN menyknapp.
   Menyn listar alla delar av Håve-data och, om sidan har delar, "På den här sidan".
   Läggs in med <script src="../meny.js" defer></script> (startsidan: "meny.js"). Ändras bara här. */
(function () {
  const base = new URL('.', document.currentScript ? document.currentScript.src : location.href).pathname; // /hv71/
  const PAGES = [
    ['', 'Startsidan', 'Senaste och nästa match'],
    ['live/', 'Matchen', 'Varje match: chanser, skott, spelarna'],
    ['infor/', 'Inför matchen', 'Lagen sida vid sida, formen, målvakterna'],
    ['laget/', 'Laget', 'Hela säsongen, tur eller skicklighet'],
    ['spelare/', 'Spelarna', 'Lista över alla spelare, tryck för detaljer'],
    ['malvakter/', 'Målvakter', 'Räddningar och var i kassen'],
    ['skott/', 'Skotten', 'Skottkartan och zonerna'],
    ['prognos/', 'Prognos', 'Hur säsongen kan sluta'],
    ['domare/', 'Domarna', 'Domarligan och utvisningarna'],
    ['xg/', 'xG-modellen', 'Så räknas chanserna'],
    ['om/', 'Om projektet', 'Källor och metoder']
  ];
  const here = location.pathname.replace(/index\.html$/, '');
  const cur = PAGES.slice().sort((a, b) => b[0].length - a[0].length).find(p => here === base + p[0] || (p[0] && here.startsWith(base + p[0])));

  const css = `
.hvm-bar{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:0 0 14px}
.hvm-bar .crumb{margin:0!important}
.hvm-btn{all:unset;box-sizing:border-box;cursor:pointer;display:inline-flex;align-items:center;gap:8px;font:600 14.5px/1 var(--sans,system-ui);color:var(--cream,#F4F6FA);border:1px solid rgba(244,246,250,.22);border-radius:999px;padding:9px 14px 9px 12px;background:rgba(19,43,82,.6)}
.hvm-btn:hover,.hvm-btn:focus-visible{border-color:var(--sun,#FCD213)}
.hvm-btn svg{width:16px;height:16px;display:block}
.hvm-btn .hvm-cur{color:var(--sage,#A9B6CC);font-weight:500}
.hvm-fab{position:fixed;right:16px;bottom:18px;z-index:30;box-shadow:0 8px 24px rgba(0,0,0,.4);background:var(--raise,#132B52);opacity:0;transform:translateY(12px);pointer-events:none;transition:opacity .15s,transform .15s}
.hvm-fab.show{opacity:1;transform:none;pointer-events:auto}
.hvm-back{position:fixed;inset:0;z-index:40;background:rgba(3,10,24,.6)}
.hvm-back[hidden]{display:none}
.hvm-sheet{position:fixed;z-index:41;left:0;right:0;bottom:0;max-height:86vh;overflow-y:auto;background:var(--night,#0B1E3D);border-top:1px solid rgba(244,246,250,.16);border-radius:18px 18px 0 0;padding:10px 20px 26px;box-shadow:0 -10px 40px rgba(0,0,0,.45)}
.hvm-sheet[hidden]{display:none}
@media (min-width:720px){.hvm-sheet{left:auto;right:24px;top:70px;bottom:auto;width:380px;border-radius:14px;border:1px solid rgba(244,246,250,.16)}}
.hvm-grip{width:40px;height:4px;border-radius:2px;background:rgba(244,246,250,.25);margin:4px auto 12px}
@media (min-width:720px){.hvm-grip{display:none}}
.hvm-h{font:600 12.5px/1 var(--sans,system-ui);letter-spacing:.08em;text-transform:uppercase;color:var(--sage,#A9B6CC);margin:14px 0 6px}
.hvm-list{list-style:none;margin:0;padding:0}
.hvm-list a{display:flex;flex-direction:column;gap:2px;text-decoration:none;padding:10px 12px;border-radius:10px;color:var(--cream,#F4F6FA)}
.hvm-list a:hover,.hvm-list a:focus-visible{background:var(--raise,#132B52)}
.hvm-list a b{font:600 16px/1.2 var(--sans,system-ui)}
.hvm-list a span{font-size:13.5px;color:var(--sage,#A9B6CC);line-height:1.3}
.hvm-list a[aria-current="page"]{background:var(--raise,#132B52);box-shadow:inset 3px 0 0 var(--sun,#FCD213)}
.hvm-on a{padding:8px 12px}
.hvm-on a b{font-size:15px;font-weight:500}
.hvm-close{all:unset;cursor:pointer;float:right;font-size:26px;line-height:1;color:var(--sage,#A9B6CC);padding:2px 6px}
.pagetabs,.secnav,nav.toc{display:none!important}
body.hvm-noscroll{overflow:hidden}
.hvm-nav{display:flex;align-items:center;gap:6px}
.hvm-nav a{white-space:nowrap}
@media (max-width:440px){.hvm-nav a{display:none}}`;
  const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);

  const ICON = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4h12M2 8h12M2 12h12" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
  const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));

  function onPage() {
    // Delar på sidan: hoppknapparna om de finns, annars sidans h2 med id
    const out = [], seen = new Set();
    document.querySelectorAll('.secnav a[href^="#"], nav.toc a[href^="#"]').forEach(a => {
      const h = a.getAttribute('href'); if (!seen.has(h)) { seen.add(h); out.push([h, a.textContent.trim()]); }
    });
    if (!out.length) document.querySelectorAll('main section[id] > h2, section[id] > h2, main h2[id]').forEach(h => {
      const id = h.id || h.parentElement.id, t = h.textContent.trim();
      if (t && !seen.has('#' + id) && !h.closest('[hidden]')) { seen.add('#' + id); out.push(['#' + id, t]); }
    });
    return out;
  }

  const back = document.createElement('div'); back.className = 'hvm-back'; back.hidden = true;
  const sheet = document.createElement('div'); sheet.className = 'hvm-sheet'; sheet.hidden = true;
  sheet.setAttribute('role', 'dialog'); sheet.setAttribute('aria-modal', 'true'); sheet.setAttribute('aria-label', 'Meny för Håve-data');
  document.body.append(back, sheet);

  let lastBtn = null;
  function open(btn) {
    lastBtn = btn;
    const parts = onPage();
    sheet.innerHTML = `<div class="hvm-grip"></div><button class="hvm-close" type="button" aria-label="Stäng menyn">×</button>
      ${parts.length > 1 ? `<div class="hvm-h">På den här sidan</div><ul class="hvm-list hvm-on">${parts.map(([h, t]) => `<li><a href="${esc(h)}"><b>${esc(t)}</b></a></li>`).join('')}</ul>` : ''}
      <div class="hvm-h">Håve-data</div>
      <ul class="hvm-list">${PAGES.map(p => `<li><a href="${base + p[0]}"${cur === p ? ' aria-current="page"' : ''}><b>${esc(p[1])}</b><span>${esc(p[2])}</span></a></li>`).join('')}</ul>`;
    back.hidden = false; sheet.hidden = false; document.body.classList.add('hvm-noscroll');
    sheet.querySelector('.hvm-close').onclick = close;
    sheet.querySelectorAll('.hvm-on a').forEach(a => a.addEventListener('click', e => {
      const t = document.querySelector(a.getAttribute('href'));
      if (t) { e.preventDefault(); close(); t.scrollIntoView({behavior: 'smooth', block: 'start'}); }
    }));
    sheet.querySelector('a, button').focus();
  }
  function close() {
    back.hidden = true; sheet.hidden = true; document.body.classList.remove('hvm-noscroll');
    if (lastBtn) lastBtn.focus();
  }
  back.addEventListener('click', close);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !sheet.hidden) close(); });

  const mkBtn = cls => {
    const b = document.createElement('button'); b.type = 'button'; b.className = 'hvm-btn ' + cls;
    b.innerHTML = `${ICON}<span>Meny</span>`; b.setAttribute('aria-haspopup', 'dialog');
    b.onclick = () => open(b); return b;
  };

  // Knappen i sidhuvudet, bredvid "← Håve-data"
  const head = document.querySelector('.pagehead') || document.querySelector('header.top');
  const crumb = document.querySelector('.pagehead .crumb');
  const topBtn = mkBtn('hvm-top');
  if (crumb) {
    const bar = document.createElement('div'); bar.className = 'hvm-bar';
    crumb.parentNode.insertBefore(bar, crumb); bar.append(crumb, topBtn);
  } else {
    // Sidor utan "← Håve-data" (startsidan, Om): knappen i sidhuvudet uppe till höger
    const nav = document.querySelector('header.top nav') || document.querySelector('header.top');
    if (nav) { nav.classList.add('hvm-nav'); nav.appendChild(topBtn); }
  }
  // Flytande knapp när man scrollat förbi sidhuvudet
  const fab = mkBtn('hvm-fab'); document.body.appendChild(fab);
  const io = 'IntersectionObserver' in window ? new IntersectionObserver(es => es.forEach(e => fab.classList.toggle('show', !e.isIntersecting))) : null;
  if (io) io.observe(topBtn); else fab.classList.add('show');
})();
