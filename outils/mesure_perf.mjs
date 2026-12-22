// Lot V18 : mesure de vitesse sur téléphone, méthode Lighthouse reproduite (Lighthouse n'est pas installé : son
// installation est un téléchargement à valider). Edge sans interface, profil vierge à chaque passage (pas de cache ni de
// service worker), écran 412 × 823, processeur ralenti 4 fois, réseau « 4G lent » (150 ms, 1,6 Mbit/s).
// Mesures : FCP, LCP, CLS, temps de blocage total (tâches > 50 ms après le FCP, 10 s), octets transférés, requêtes.
// Score estimé : courbes et poids de Lighthouse 10 (mobile) sur FCP, LCP, TBT et CLS (le Speed Index n'est pas mesuré :
// ses 10 % sont répartis au prorata). Ce n'est pas le score officiel de Lighthouse.
// Usage : node outils/mesure_perf.mjs <url> [passages=3] [sortie.json]
import { spawn } from "node:child_process";
import { existsSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";

const [url, n = "3", sortie] = process.argv.slice(2);
const EDGE = ["C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe", "C:/Program Files/Microsoft/Edge/Application/msedge.exe"].find(existsSync);
const pause = ms => new Promise(r => setTimeout(r, ms));
// Lighthouse 10, mobile : (p10, médiane) de la loi log-normale de chaque mesure, et poids
const COURBES = { fcp: [1800, 3000, 10], lcp: [2500, 4000, 25], tbt: [200, 600, 30], cls: [0.1, 0.25, 25] };
function note(v, p10, med) {   // 1 - CDF log-normale (approximation d'erf), comme Lighthouse
  const mu = Math.log(med), sigma = (Math.log(med) - Math.log(p10)) / 1.28155;
  const z = (Math.log(Math.max(v, 1e-6)) - mu) / (sigma * Math.SQRT2);
  const t = 1 / (1 + 0.3275911 * Math.abs(z)), erf = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-z * z);
  return Math.max(0, Math.min(1, (1 - Math.sign(z) * erf) / 2));
}

async function passage(i) {
  const port = 9300 + Math.floor(Math.random() * 400);
  const edge = spawn(EDGE, ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${join(tmpdir(), `perf-${port}-${i}`)}`, "--no-first-run", "about:blank"], { stdio: "ignore" });
  let cible;
  for (let k = 0; k < 40 && !cible; k++) { await pause(250); try { cible = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(t => t.type === "page"); } catch (e) { /* démarrage */ } }
  const ws = new WebSocket(cible.webSocketDebuggerUrl);
  await new Promise(r => ws.addEventListener("open", r));
  let id = 0; const att = new Map(); let octets = 0, requetes = 0; const urls = new Map(), liste = [];
  ws.addEventListener("message", ev => { const m = JSON.parse(ev.data); if (m.id && att.has(m.id)) { att.get(m.id)(m); att.delete(m.id); }
    if (m.method === "Network.responseReceived") urls.set(m.params.requestId, m.params.response.url);
    if (m.method === "Network.loadingFinished") { octets += m.params.encodedDataLength || 0; requetes++; liste.push([urls.get(m.params.requestId), m.params.encodedDataLength]); } });
  const cdp = (method, params = {}) => new Promise(r => { const k = ++id; att.set(k, r); ws.send(JSON.stringify({ id: k, method, params })); });
  await cdp("Network.enable"); await cdp("Page.enable"); await cdp("Runtime.enable");
  await cdp("Network.setCacheDisabled", { cacheDisabled: true });
  await cdp("Emulation.setDeviceMetricsOverride", { width: 412, height: 823, deviceScaleFactor: 1.75, mobile: true });
  await cdp("Emulation.setCPUThrottlingRate", { rate: 4 });
  await cdp("Network.emulateNetworkConditions", { offline: false, latency: 150, downloadThroughput: 1.6 * 1024 * 1024 / 8, uploadThroughput: 750 * 1024 / 8 });
  await cdp("Page.addScriptToEvaluateOnNewDocument", { source: `
    window.__m = { lcp: 0, cls: 0, longues: [] };
    new PerformanceObserver(l => { for (const e of l.getEntries()) { window.__m.lcp = e.startTime; window.__m.lcpEl = (e.element?.tagName || "") + "." + String(e.element?.className || "").split(" ")[0] + " " + String(e.element?.textContent || "").slice(0, 40); } }).observe({ type: "largest-contentful-paint", buffered: true });
    new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__m.cls += e.value; }).observe({ type: "layout-shift", buffered: true });
    new PerformanceObserver(l => { for (const e of l.getEntries()) window.__m.longues.push([e.startTime, e.duration]); }).observe({ type: "longtask", buffered: true });` });
  await cdp("Page.navigate", { url });
  await pause(14000);
  const r = await cdp("Runtime.evaluate", { returnByValue: true, expression: `(() => { const fcp = performance.getEntriesByName("first-contentful-paint")[0]?.startTime || null;
    const tbt = window.__m.longues.filter(([t]) => fcp && t >= fcp && t <= fcp + 10000).reduce((s, [, d]) => s + Math.max(0, d - 50), 0);
    return { fcp, lcp: window.__m.lcp || fcp, cls: Math.round(window.__m.cls * 1000) / 1000, tbt: Math.round(tbt),
             ecran: document.querySelector(".screen.on")?.id || null, lcp_element: window.__m.lcpEl || null }; })()` });
  ws.close(); edge.kill();
  return { ...r.result.result.value, octets, requetes, ...(process.env.PERF_DETAIL ? { liste } : {}) };
}

const res = [];
for (let i = 0; i < +n; i++) res.push(await passage(i));
const med = k => { const v = res.map(x => x[k]).filter(x => x != null).sort((a, b) => a - b); return v[Math.floor(v.length / 2)]; };
const m = { fcp: med("fcp"), lcp: med("lcp"), tbt: med("tbt"), cls: med("cls"), octets: med("octets"), requetes: med("requetes") };
let total = 0, poids = 0;
for (const [k, [p10, mediane, w]] of Object.entries(COURBES)) if (m[k] != null) { total += note(m[k], p10, mediane) * w; poids += w; }
m.score_estime = Math.round(100 * total / poids);
console.log(JSON.stringify({ url, passages: res, mediane: m }, null, 1));
if (sortie) writeFileSync(sortie, JSON.stringify({ url, passages: res, mediane: m }, null, 1));
