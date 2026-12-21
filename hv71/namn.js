// Korta namn i alla Håve-datas listor och tabeller (Henrik 21 dec 2026):
// "Jan Mysak" -> "J. Mysak", "William Ignberg Nilsson" -> "W. I-Nilsson", "Oskar Stål-Lyrenäs" -> "O. Stål-Lyrenäs".
// Hela namnet bara i löptext och som rubrik på spelarens egen vy.
window.kortNamn = n => {
  const w = String(n || '').trim().split(/\s+/);
  if (w.length < 2) return w[0] || '';
  const sur = w.slice(1);
  return `${w[0][0]}. ${sur.length > 1 ? sur.slice(0, -1).map(x => x[0]).join('') + '-' + sur[sur.length - 1] : sur[0]}`;
};
// Position kort: C, VF, HF, B, MV
window.POSK = {CE: 'C', LW: 'VF', RW: 'HF', LD: 'B', RD: 'B', GK: 'MV', G: 'MV'};
// Färg på en andel (%) – grön/röd bara när den ligger minst GR.andel_klart procentenheter från 50, annars neutral (regel 5).
window.andelKlass = v => v == null ? '' : v >= 50 + GR.andel_klart ? 'pos' : v <= 50 - GR.andel_klart ? 'neg' : '';
