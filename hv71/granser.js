// Håve-data: ALLA gränser för värderande text på ett ställe.
// Läses av sidorna (<script src="../granser.js">) och av Python-skripten (scripts/hv71/gr.py).
// Regler (beslutade med Henrik 20 dec 2026):
//  1. Varje påstående prövas för sig – två tal slås aldrig ihop till ett omdöme om båda.
//  2. Allt jämförs mot SHL-snittet (eller 50 % / PDO 100 / 0 mot förväntat).
//  3. Samma gräns för samma sak överallt, lika långt åt båda hållen.
//  4. Gränsen passar underlaget (andelar i stället för fasta tal, större gräns för små urval).
//  5. Under gränsen: neutral text, bara siffran och snittet.
//  6. Inga spådomar ("kan svalna", "brukar krympa").
//  7. Båda hållen skrivs.
// Bara rader som börjar med // får vara kommentarer (Python plockar bort dem).
window.GR = {
// ===== Vem räknas med (Henrik 21 dec 2026: samma regel överallt) =====
// Utespelare: minst så många minuters istid för att få plats/nivå och inte gråas.
"min_istid": 100,
// Målvakter: minst så många skott på mål emot för plats.
"min_skott_mv": 150,
// Tekningar: minst så många för plats i SHL.
"min_tekningar": 30,
// Form/ändrad istid: ordinarie = högst form_miss missade matcher i fönstret och minst form_andel av matcherna före.
"form_miss": 1,
"form_andel": 0.75,
// Ändrad istid: minst så många sekunder per match OCH större än slumpen (90 %).
"istid_andring": 60,
// HV71:s vinstchans före matchen: >= favorit = HV71 favorit, <= 1 - favorit = motståndaren favorit, däremellan jämnt.
// >= klar = klar favorit, <= 1 - klar = klar underdog.
"favorit": 0.55,
"klar": 0.70,
// "Om samma chanser spelas om" (efter matchen): >= chanser = HV71 hade mer av chanserna, <= 1 - chanser = motståndarna.
"chanser": 0.60,
// Andel av chanserna (xG) under pågående match: >= live = mer av chanserna, <= 1 - live = motståndarna.
"live": 0.55,
// Andel av chanserna 5 mot 5 (procentenheter från 50): mindre = jämnt, klart = tydlig skillnad.
"andel_jamnt": 1,
"andel_klart": 3,
// Powerplay och boxplay: procentenheter från SHL-snittet för "starkt"/"svagt".
"pp": 3,
"pk": 3,
// Målvakter, mål mot förväntat: säsong (lag) och en enskild match.
"gk_lag": 3,
"gk_match": 0.5,
// PDO 5 mot 5: avstånd från 100 för "högt"/"lågt". Lag hela säsongen respektive en spelare på isen (mindre urval).
"pdo_lag": 1.5,
"pdo_spelare": 4,
// Form: senaste matchernas andel av chanserna mot säsongen (procentenheter).
"form": 4,
// Trend på lagsidan: förändring i rullande snitt (procentenheter), och mål mot chanser.
"trend": 3,
"trend_mal": 8,
// Skottkvalitet (borde gå in, procentenheter) och skott per match mot SHL-snittet.
"skottkval": 0.5,
"skott": 2,
// Skottlägen lag mot lag på lagsidan: relativ skillnad i xG per skott.
"skottlage": 0.05,
// Tekningar: procentenheter från SHL-snittet.
"tekning": 2,
// Utvisningar per match och utvisningsminuter per match mot SHL-snittet.
"utv": 0.5,
"utvmin": 1,
// Mål mot förväntade mål (lag, spelare, skott): skillnaden måste vara minst max(min, roten ur förväntade mål).
"mal_min": 2,
// Matcher med "klart mest chanser" som förlorats/vunnits: skillnad i antal för att tabellen ska kallas elak/snäll.
"tur_matcher": 2,
// Tabellplats mot plats på chanser: antal platser.
"tabell": 4,
// Var i kassen: vit ram när en ruta har minst net_mal mål och minst net_andel (andel) mer än SHL-snittet.
"net_mal": 3,
"net_andel": 0.10,
// Poäng per match: mindre skillnad än så räknas som jämnt.
"ppg": 0.1,
// "Det stack ut" efter en match: bland de två yttersta av HV71:s matcher hittills, minst ut_avvik standardavvikelser från
// snittet, tidigast efter ut_matcher matcher, högst ut_max saker. Tre spelare med minst ut_trio av lagets poäng (minst ut_poang poäng).
"ut_matcher": 10,
"ut_avvik": 1.5,
"ut_max": 3,
"ut_poang": 8,
"ut_trio": 0.70,
// Istid under match: minst så många spelade matcher för att jämföra med spelarens eget snitt.
"live_matcher": 5
};
