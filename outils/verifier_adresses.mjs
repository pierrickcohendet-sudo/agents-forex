// Vérifie que chaque onglet et chaque adresse de détail s'ouvre sans erreur (correctif du 11/11/2026).
// Usage : node outils/verifier_adresses.mjs <url de base> [--mobile] [--filtre=devises] [--en-ligne]
//   --en-ligne (lot V17.1) : base GitHub Pages par défaut, et d'abord une passe HTTP sur les FICHIERS publiés (toutes
//   les leçons .md, index.json, les ressources de index.html, jusqu'à 5 fichiers de chaque type présent dans docs/) :
//   un type de fichier que GitHub Pages ne sert pas (ex. .md transformé par Jekyll) échoue ici. À lancer après chaque
//   push qui ajoute un type de fichier nouveau.
//   ex. node outils/verifier_adresses.mjs "http://localhost:4173/"
//       node outils/verifier_adresses.mjs "https://pierrickcohendet-sudo.github.io/agents-forex/"
// Edge sans interface piloté par le protocole DevTools, sans dépendance. Deux passes :
//   1. chargement complet de chaque adresse (premier passage : sans service worker, puis avec le service worker en cache) ;
//   2. changement d'adresse dans une page déjà ouverte (écran déjà construit : liens entre onglets, recherche rapide).
// Échec si : erreur console ou exception, écran en erreur, ou cible absente (fiche de la devise, paire choisie, dossier N).
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { execSync } from "node:child_process";
import { join } from "node:path";
import { tmpdir } from "node:os";

const pause = ms => new Promise(r => setTimeout(r, ms));
const enLigne = process.argv.includes("--en-ligne");
const EN_LIGNE = "https://pierrickcohendet-sudo.github.io/agents-forex/";
const base = process.argv.slice(2).find(a => !a.startsWith("--")) || (enLigne ? EN_LIGNE : "http://localhost:4173/");
const mobile = process.argv.includes("--mobile");
let echecsFichiers = 0;
// Lot V18 : publication ouverte par #agenda/e=… prise dans l'agenda publié (un identifiant écrit en dur sort de la semaine)
let FF_ID_AGENDA = "152602";
try {
  const ag = await (await fetch(new URL("data/agenda.json", base), { cache: "no-store" })).json();
  const e = (ag.jours || []).flatMap(j => j.evenements || []).find(x => x.ff_id && ["fort", "moyen", "high", "medium"].includes(String(x.impact).toLowerCase()));
  if (e) FF_ID_AGENDA = String(e.ff_id);
} catch (e) { /* agenda illisible : identifiant de secours */ }
if (enLigne) {
  // Passe HTTP sur les fichiers publiés : code de chaque adresse (sans cache), sans navigateur
  // Erreur RÉSEAU (« fetch failed ») : deux nouveaux essais espacés ; un code HTTP (404…) est noté tel quel, sans nouvel essai
  const lire = async (chemin, essais = 3) => { for (let i = 1; ; i++) { try { return await fetch(new URL(chemin, base), { cache: "no-store", redirect: "follow" }); }
    catch (e) { if (i >= essais) throw e; await pause(1500 * i); } } };
  const code = async chemin => { try { return (await lire(chemin)).status; } catch (e) { return `réseau (${e.message})`; } };
  const chemins = new Set(["lecons/index.json", "data/latest.json", "manifest.webmanifest", "sw.js"]);
  try {
    const idx = await (await lire("lecons/index.json")).json();
    for (const l of idx.lecons || []) chemins.add(`lecons/${l.fichier || l.id + ".md"}`);
  } catch (e) { console.log(`ÉCHEC lecons/index.json illisible en ligne (${e.message})`); echecsFichiers++; }
  const html = await (await lire("")).text();
  for (const m of html.matchAll(/(?:src|href)="([^"#:]+?)(?:\?[^"]*)?"/g)) if (!m[1].startsWith("/") && !m[1].startsWith("data:")) chemins.add(m[1]);
  const parType = {};
  for (const f of execSync("git ls-files docs", { encoding: "utf8" }).split(/\r?\n/).filter(Boolean)) {
    const rel = f.slice(5), nom = rel.split("/").pop();
    if (nom.startsWith(".") || !nom.includes(".")) continue;   // .nojekyll et fichiers cachés : jamais servis
    const ext = nom.split(".").pop().toLowerCase();
    (parType[ext] ||= []).push(rel);
  }
  for (const liste of Object.values(parType)) for (const rel of liste.slice(-5)) chemins.add(rel);
  const resultats = {};
  for (const c of chemins) {
    const r = await code(c); const ext = c.split(".").pop().toLowerCase();
    (resultats[ext] ||= { ok: 0, ko: [] });
    if (r === 200) resultats[ext].ok++; else { resultats[ext].ko.push(`${c} : ${r}`); echecsFichiers++; }
  }
  for (const [ext, r] of Object.entries(resultats).sort()) console.log(`${r.ko.length ? "ÉCHEC" : "ok   "} fichiers .${ext} : ${r.ok} en 200${r.ko.length ? " ; " + r.ko.join(" ; ") : ""}`);
  console.log(`${chemins.size} fichiers publiés vérifiés, ${echecsFichiers} échec(s) — ${base}`);
}
const filtre = (process.argv.find(a => a.startsWith("--filtre=")) || "").slice(9);   // ex. --filtre=devises (vérification ciblée)
const EDGE = ["C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Microsoft/Edge/Application/msedge.exe"].find(existsSync);
const PORT = 9800 + Math.floor(Math.random() * 150);
const profil = join(tmpdir(), "verif-adresses-" + PORT);
const edge = spawn(EDGE, ["--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${profil}`, "--no-first-run", "about:blank"], { stdio: "ignore" });

let cible;
for (let i = 0; i < 40 && !cible; i++) {
  await pause(250);
  try { cible = (await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()).find(t => t.type === "page"); } catch (e) { /* Edge démarre */ }
}
const ws = new WebSocket(cible.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener("open", r));
let n = 0; const attente = new Map(); let erreurs = [];
ws.addEventListener("message", ev => {
  const m = JSON.parse(ev.data);
  if (m.id && attente.has(m.id)) { attente.get(m.id)(m); attente.delete(m.id); return; }
  if (m.method === "Runtime.exceptionThrown") erreurs.push(m.params.exceptionDetails?.exception?.description || m.params.exceptionDetails?.text);
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") erreurs.push(m.params.args.map(a => a.value ?? a.description).join(" "));
  if (m.method === "Log.entryAdded" && m.params.entry.level === "error" && !/favicon/.test(m.params.entry.url || "")) erreurs.push(`${m.params.entry.text} ${m.params.entry.url || ""}`);
});
// Délai maximal de 20 s par commande : une page rechargée pendant une évaluation ne bloque pas le test.
const cdp = (method, params = {}) => new Promise(r => { const id = ++n; const t = setTimeout(() => { attente.delete(id); r({ delai: true }); }, 20000);
  attente.set(id, m => { clearTimeout(t); r(m); }); ws.send(JSON.stringify({ id, method, params })); });
const evaluer = async expr => (await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true })).result?.result?.value;
await cdp("Page.enable"); await cdp("Runtime.enable"); await cdp("Log.enable");
await cdp("Emulation.setDeviceMetricsOverride", mobile ? { width: 390, height: 844, deviceScaleFactor: 1, mobile: false } : { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });

const sansSlash = base.replace(/#.*$/, "");
const donnees = await (await fetch(new URL("data/paires.json", sansSlash))).json();
const PAIRES = donnees.paires || [];
const DEVISES = ["USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "CNY"];
const ONGLETS = ["briefing", "synthese", "tableau", "paire", "devises", "agenda", "engrenages", "journal", "lecons", "scenarios", "sante", "archives"];
const adresses = [
  ...ONGLETS.map(o => [o, `typeof document.querySelector("#s-${o}") === "object" && !!document.querySelector("#s-${o}.on")`]),
  ...DEVISES.map(d => [`devises/${d}`, `!!document.querySelector('#s-devises.on .dv.cible[data-devise="${d}"]') && !!document.querySelector("#fiche-${d}")?.open && Math.abs(document.querySelector("#fiche-${d}").getBoundingClientRect().top) < innerHeight`]),
  ...PAIRES.map(p => [`paire/${p.replace("/", "-")}`, `document.querySelector("#s-paire.on #ppSel")?.value === "${p}"`]),
  ...Array.from({ length: 8 }, (_, i) => [`engrenages/g=${i + 1}`, `document.querySelector('#s-engrenages.on #mlist .mt[data-n="${i + 1}"]')?.getAttribute("aria-current") === "true"`]),
  ["engrenages/g=2/devises", `document.querySelector('#s-engrenages.on #mlist .mt[data-n="2"]')?.getAttribute("aria-current") === "true" && document.querySelector('#s-engrenages.on #dossier [data-t="devises"]')?.getAttribute("aria-selected") === "true"`],
  ["engrenages/g=8/actualites", `document.querySelector('#s-engrenages.on #dossier [data-t="news"]')?.getAttribute("aria-selected") === "true"`],
  ["engrenages/USD-2", `!!document.querySelector('#s-engrenages.on td.c.on[data-d="USD"][data-n="2"]') && document.querySelector("#s-engrenages.on #mxSide")?.textContent.includes("USD")`],
  ["engrenages/JPY-2", `!!document.querySelector('#s-engrenages.on td.c.on[data-d="JPY"][data-n="2"]') && document.querySelector("#s-engrenages.on #mxSide")?.textContent.includes("160")`],
  ["engrenages/hebdo", `!!document.querySelector("#s-engrenages.on details.detaille[open]")`],
  // Lot V16 : leçons (une leçon, la recherche)
  ["lecons/spread", `document.querySelector("#s-lecons.on #lcT")?.textContent === "Le yield spread (écart de taux)" && document.querySelectorAll("#s-lecons.on .lc-tile").length > 3 && !document.querySelector("#s-lecons.on .lc-err")`],
  ["lecons/courbe", `/courbe/i.test(document.querySelector("#s-lecons.on #lcT")?.textContent || "") && !document.querySelector("#s-lecons.on .lc-err") && document.querySelector("#s-lecons.on #lcDoc")?.textContent.trim().length > 200`],
  ["lecons/banques", `document.querySelectorAll("#s-lecons.on .lc-bt tr").length === 10`],
  ["lecons/recherche=VIX", `document.querySelector("#s-lecons.on #lcQ")?.value === "VIX" && document.querySelectorAll("#s-lecons.on .lc-item").length > 0 && document.querySelectorAll("#s-lecons.on .lc-item").length < 15`],
  // Lot V14 : agenda façon ForexFactory (période, devise, panneau d'une publication par son identifiant ForexFactory)
  ["agenda/jour", `document.querySelector('#s-agenda.on #agPer [data-p="jour"]')?.getAttribute("aria-pressed") === "true"`],
  ["agenda/suiv", `document.querySelector('#s-agenda.on #agPer [data-p="suiv"]')?.getAttribute("aria-pressed") === "true" && document.querySelectorAll("#s-agenda.on tr.ag-ev").length > 0`],
  ["agenda/USD", `[...document.querySelectorAll("#s-agenda.on tr.ag-ev:not(.ag-glob) .ag-cur")].every(c => c.textContent === "USD") && document.querySelectorAll("#s-agenda.on tr.ag-ev").length > 0`],
  ["agenda/e=" + (process.env.FF_ID || FF_ID_AGENDA), `!!document.querySelector("#s-agenda.on tr.ag-ev.open + tr.ag-det .ag-dg")`],
  // Lot V13 : documentaire par défaut, chapitre, vue tableau, semaine archivée (les adresses V12 ci-dessus ouvrent la vue tableau)
  ["engrenages", `!document.querySelector("#s-engrenages.on #dzDoc").hidden && document.querySelectorAll("#s-engrenages.on #dzDoc .chap").length >= 9`],
  ["engrenages/c3", `document.querySelector("#s-engrenages.on .toc a.on")?.textContent.includes("Chiffres") && Math.abs(document.querySelector("#s-engrenages.on #c3").getBoundingClientRect().top) < 140`],
  ["engrenages/tableau", `document.querySelector("#s-engrenages.on #dzDoc").hidden && !document.querySelector("#s-engrenages.on #dzTab").hidden && !!document.querySelector("#s-engrenages.on #mlist")`],
  ["engrenages/s=2026-S47", `!document.querySelector("#s-engrenages.on #dzDoc").hidden && /16 au 20 novembre 2026/.test(document.querySelector("#s-engrenages.on #dzDoc").textContent)`],
];

if (filtre) adresses.splice(0, adresses.length, ...adresses.filter(([a]) => a.includes(filtre)));

// Attend la fin de construction de l'écran (plus de squelette de chargement), au plus 12 s.
const pret = `(async () => { for (let i = 0; i < 60; i++) { await new Promise(r => setTimeout(r, 200));
  const s = document.querySelector(".screen.on"); if (s && !s.querySelector(".skel")) { await new Promise(r => setTimeout(r, 400)); return 1; } } return 0; })()`;
const verdict = cond => `(() => { const s = document.querySelector(".screen.on");
  return { ecran: s?.id || null, erreur: s?.dataset.erreur === "1" ? s.textContent.slice(0, 200) : null,
           bandeau: document.querySelector("#erreurGlobale:not([hidden])")?.textContent || null, cible: (() => { try { return ${cond}; } catch (e) { return false; } })(),
           debord: document.documentElement.scrollWidth > innerWidth + 1, sw: !!navigator.serviceWorker?.controller }; })()`;

const cibleAtteinte = cond => `(async () => { for (let i = 0; i < 40; i++) { try { if (${cond}) return 1; } catch (e) { /* écran en cours */ }
  await new Promise(r => setTimeout(r, 200)); } return 0; })()`;

let echecs = 0;
function noter(mode, adr, v) {
  const pb = [];
  if (!v) pb.push("page non évaluée");
  else {
    if (v.erreur) pb.push(`écran en erreur : ${v.erreur}`);
    if (v.bandeau) pb.push(`bandeau d'erreur : ${v.bandeau}`);
    if (!v.cible) pb.push("cible non ouverte");
    if (v.debord) pb.push("débordement horizontal");
  }
  if (erreurs.length) pb.push(`console : ${erreurs.slice(0, 3).join(" | ")}`);
  if (pb.length) echecs++;
  console.log(`${pb.length ? "ÉCHEC" : "ok   "} ${mode.padEnd(10)} #${adr}${v?.sw ? " (service worker)" : ""}${pb.length ? " — " + pb.join(" ; ") : ""}`);
}

// Passe 1 : chargement complet de chaque adresse
for (const [adr, cond] of adresses) {
  await cdp("Page.navigate", { url: "about:blank" }); await pause(150);
  erreurs = [];
  await cdp("Page.navigate", { url: `${sansSlash}#${adr}` });
  await pause(600);
  await evaluer(pret); await evaluer(cibleAtteinte(cond));
  noter("chargement", adr, await evaluer(verdict(cond)));
}
// Passe 2 : même page, changement d'adresse (écrans déjà construits)
await cdp("Page.navigate", { url: `${sansSlash}#briefing` }); await pause(600); await evaluer(pret);
for (const [adr, cond] of adresses) {
  erreurs = [];
  await evaluer(`document.querySelector("#erreurGlobale")?.setAttribute("hidden", ""); location.hash = ${JSON.stringify("#" + adr)}`);
  await pause(300);
  await evaluer(pret); await evaluer(cibleAtteinte(cond));
  noter("navigation", adr, await evaluer(verdict(cond)));
}
console.log(`${adresses.length * 2} vérifications, ${echecs} échec(s) — ${base}${mobile ? " (téléphone 390 px)" : " (PC 1280 px)"}`);
ws.close(); edge.kill();
process.exit(echecs || echecsFichiers ? 1 : 0);
