// Lot V16 : parcours complet de l'onglet « Leçons », rejouable (Edge sans interface, protocole DevTools, profil temporaire).
// Usage : node outils/parcours_lecons.mjs <url de base> <dossier de sortie>
// À 1280 et 390 px : ouvrir #lecons/spread -> marquer comme lue -> modifier un paragraphe -> coller une capture -> écrire une
// note -> créer une leçon -> exporter puis réimporter -> revenir à la version d'origine -> supprimer les données de test.
// Captures à chaque étape, bilan dans parcours.json (une erreur JavaScript fait échouer le parcours).
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";

const [base, sortie] = process.argv.slice(2);
const EDGE = ["C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Microsoft/Edge/Application/msedge.exe"].find(existsSync);
const PORT = 9800 + Math.floor(Math.random() * 150);
mkdirSync(sortie, { recursive: true });
const profil = join(tmpdir(), "parcours-lecons-" + PORT);
const edge = spawn(EDGE, ["--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${profil}`, "--hide-scrollbars", "--no-first-run", "--lang=fr-FR", "about:blank"], { stdio: "ignore" });
const pause = ms => new Promise(r => setTimeout(r, ms));
let cible;
for (let i = 0; i < 40 && !cible; i++) { await pause(250); try { cible = (await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()).find(t => t.type === "page"); } catch (e) { /* Edge démarre */ } }
const ws = new WebSocket(cible.webSocketDebuggerUrl);
await new Promise(r => ws.addEventListener("open", r));
let n = 0; const attente = new Map(); const erreurs = [];
ws.addEventListener("message", ev => { const m = JSON.parse(ev.data); if (m.id && attente.has(m.id)) { attente.get(m.id)(m); attente.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") erreurs.push(m.params.exceptionDetails?.exception?.description || m.params.exceptionDetails?.text);
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") erreurs.push(m.params.args.map(a => a.value ?? a.description).join(" ")); });
const cdp = (method, params = {}, delai = 30000) => new Promise(r => { const id = ++n; const t = setTimeout(() => { attente.delete(id); r({ delai: true }); }, delai);
  attente.set(id, m => { clearTimeout(t); r(m); }); ws.send(JSON.stringify({ id, method, params })); });
const evaluer = async expr => { const r = await cdp("Runtime.evaluate", { expression: `(async () => { ${expr} })()`, awaitPromise: true, returnByValue: true, userGesture: true });
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || "erreur JS"); return r.result?.result?.value; };
const taper = async t => { await cdp("Input.insertText", { text: t }); await pause(150); };
const attendre = ms => evaluer(`await new Promise(r => setTimeout(r, ${ms})); return 1;`);
const capture = async (nom, largeur) => { await pause(400); const img = await cdp("Page.captureScreenshot", { format: "png" }, 60000);
  if (img.result) writeFileSync(join(sortie, `${nom}-${largeur}.png`), Buffer.from(img.result.data, "base64")); };
const IMAGE = `const c = document.createElement("canvas"); c.width = 800; c.height = 450; const g = c.getContext("2d"); g.fillStyle = "#0d1119"; g.fillRect(0, 0, 800, 450);
  g.strokeStyle = "#8AA4FF"; g.lineWidth = 5; g.beginPath(); for (let i = 0; i <= 16; i++) g[i ? "lineTo" : "moveTo"](i * 50, 380 - i * 14 + (i % 3) * 30); g.stroke();
  g.fillStyle = "#E8ECF4"; g.font = "28px sans-serif"; g.fillText("Capture de test : US 2Y − DE 2Y", 24, 48);
  const dt = new DataTransfer(); dt.items.add(new File([await new Promise(r => c.toBlob(r, "image/png"))], "capture.png", { type: "image/png" }));`;

await cdp("Page.enable"); await cdp("Runtime.enable");
const bilan = [];
const etape = (largeur, nom, ok, detail = "") => { bilan.push({ largeur, etape: nom, ok: !!ok, detail }); console.log(`${ok ? "ok   " : "ÉCHEC"} ${largeur} ${nom} ${detail}`); };
for (const largeur of [1280, 390]) {
  await cdp("Emulation.setDeviceMetricsOverride", { width: largeur, height: largeur > 700 ? 860 : 844, deviceScaleFactor: 1, mobile: false });
  // 1. ouvrir #lecons/spread
  await cdp("Page.navigate", { url: `${base}#lecons/spread` }); await pause(1500); await attendre(3500);
  etape(largeur, "1. ouvrir #lecons/spread", await evaluer(`return document.querySelector("#s-lecons.on #lcT")?.textContent === "Le yield spread (écart de taux)" && document.querySelectorAll("#s-lecons .lc-tile").length > 3;`));
  await capture("1-spread", largeur);
  // 2. marquer comme lue
  await evaluer(`document.querySelector("#lcLu").click(); return 1;`); await attendre(500);
  etape(largeur, "2. marquer comme lue", await evaluer(`return document.querySelector("#lcLu").getAttribute("aria-pressed") === "true" && /1 sur 15/.test(document.querySelector("#lcProg").textContent);`));
  // 3. modifier un paragraphe (éditeur par blocs)
  await evaluer(`document.querySelector("#lcEd").click(); return 1;`); await attendre(700);
  await evaluer(`const p = [...document.querySelectorAll("#lcDoc .ed-paragraphe .ed-texte")][0]; p.focus(); const r = document.createRange(); r.selectNodeContents(p); r.collapse(false); const s = getSelection(); s.removeAllRanges(); s.addRange(r); return 1;`);
  await taper(" Ajout de test : le spread se lit surtout en variation.");
  await attendre(900);
  await capture("3-edition", largeur);
  // 4. coller une capture dans l'éditeur
  await evaluer(`${IMAGE} const p = document.querySelector("#lcDoc .ed-paragraphe .ed-texte"); p.focus();
    p.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true })); return 1;`);
  await attendre(2500);
  etape(largeur, "4. coller une capture", await evaluer(`return document.querySelectorAll("#lcDoc .ed-image img").length >= 1;`));
  await evaluer(`document.querySelector("#lcEd").click(); return 1;`); await attendre(900);
  etape(largeur, "3. paragraphe modifié et gardé", await evaluer(`return document.querySelector("#lcDoc").textContent.includes("Ajout de test") && !!document.querySelector("#lcReset") && document.querySelectorAll("#lcDoc .lc-fig img").length >= 1;`));
  await capture("4-modifiee", largeur);
  // 5. écrire une note
  await evaluer(`const n = document.querySelector("#lcNotes"); n.focus(); return 1;`); await taper("Ma note de test sur EUR/USD.");
  await attendre(900);
  await cdp("Page.reload"); await pause(1500); await attendre(3500);
  etape(largeur, "5. note gardée après rechargement", await evaluer(`return document.querySelector("#lcNotes").textContent.includes("Ma note de test") && document.querySelector("#lcDoc").textContent.includes("Ajout de test");`));
  // 6. créer une leçon
  await evaluer(`(document.querySelector("#lcNew").offsetParent ? document.querySelector("#lcNew") : document.querySelector("#lcNew2")).click(); return 1;`); await attendre(900);
  await evaluer(`const t = document.querySelector("#lcT"); t.textContent = "Ma leçon de test"; const p = document.querySelector("#lcDoc .ed-paragraphe .ed-texte"); p.focus(); return 1;`);
  await taper(" Mon texte.");
  await evaluer(`const s = document.querySelector("#lcCat"); s.value = "Technique"; s.dispatchEvent(new Event("change", { bubbles: true })); return 1;`); await attendre(500);
  await evaluer(`document.querySelector("#lcEd").click(); return 1;`); await attendre(900);
  etape(largeur, "6. créer une leçon", await evaluer(`return document.querySelector("#lcT").textContent === "Ma leçon de test" && [...document.querySelectorAll("#lcPick option")].some(o => o.textContent.includes("Ma leçon de test")) && /16/.test(document.querySelector("#lcProg").textContent);`));
  await capture("6-nouvelle", largeur);
  // 7. exporter, puis réimporter (après effacement)
  const exp = await evaluer(`const L = await import("./site/lecons.js"); const d = await L.exporterTout(); window.__export = d; return { perso: d.perso.length, mes: d.mes.length, captures: d.captures.length, notes: Object.keys(d.notes).length };`);
  etape(largeur, "7a. exporter", exp.perso === 1 && exp.mes === 1 && exp.captures >= 1 && exp.notes === 1, JSON.stringify(exp));
  await evaluer(`const L = await import("./site/lecons.js"); await L.effacerTout(); await L.importerTout(JSON.parse(JSON.stringify(window.__export))); return 1;`);
  await cdp("Page.navigate", { url: `${base}#lecons/spread` }); await pause(1500); await attendre(3500);
  etape(largeur, "7b. réimporter", await evaluer(`return document.querySelector("#lcDoc").textContent.includes("Ajout de test") && document.querySelectorAll("#lcDoc .lc-fig img").length >= 1 && document.querySelector("#lcNotes").textContent.includes("Ma note de test") && document.querySelector("#lcLu").getAttribute("aria-pressed") === "true";`));
  // 8. revenir à la version d'origine
  await evaluer(`document.querySelector("#lcReset").click(); return 1;`); await attendre(700);
  etape(largeur, "8. version d'origine", await evaluer(`return !document.querySelector("#lcDoc").textContent.includes("Ajout de test") && !document.querySelector("#lcReset");`));
  await capture("8-origine", largeur);
  etape(largeur, "aucun défilement horizontal", await evaluer(`return document.documentElement.scrollWidth <= innerWidth + 1;`));
  // 9. supprimer les données de test
  await evaluer(`const L = await import("./site/lecons.js"); await L.effacerTout(); return 1;`);
  await cdp("Page.reload"); await pause(1500); await attendre(3000);
  etape(largeur, "9. données de test supprimées", await evaluer(`return /0 sur 15/.test(document.querySelector("#lcProg").textContent) && document.querySelector("#lcNotes").textContent === "";`));
}
etape("-", "aucune erreur JavaScript", erreurs.length === 0, erreurs.slice(0, 3).join(" | "));
writeFileSync(join(sortie, "parcours.json"), JSON.stringify({ base, bilan, erreurs }, null, 1));
ws.close(); edge.kill();
process.exit(bilan.every(b => b.ok) ? 0 : 1);
