/* Lot V16 — onglet « Leçons » : fonctions pures (testées par tests/lecons.test.mjs) et stockage sur l'appareil.
   Le contenu des leçons est celui de l'utilisateur : docs/lecons/<id>.md (version de base, modifiable sur GitHub) et ses
   modifications, ses notes, ses captures et l'état lu / à revoir, gardés dans IndexedDB (base « fxdesk-lecons »), jamais
   envoyés ailleurs. Aucun texte n'est réécrit par un modèle. */
import { bloc, nettoyerHtml, serialiser as serialiserJournal } from "./journal_v4.js";

export const CATEGORIES = ["Méthode", "Fondamental", "Marchés", "Technique", "Mes leçons"];
export const POSTURES = ["", "Hawkish", "Légèrement hawkish", "Neutre", "Légèrement dovish", "Dovish"];
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

/* ---------------------------------------------------------------- front matter et Markdown */
export function frontMatter(texte) {
  const m = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/.exec(String(texte || ""));
  if (!m) return { meta: {}, corps: String(texte || "") };
  const meta = {};
  for (const l of m[1].split(/\r?\n/)) {
    const i = l.indexOf(":"); if (i < 0) continue;
    const k = l.slice(0, i).trim(); let v = l.slice(i + 1).trim();
    if (v.startsWith('"')) { try { v = JSON.parse(v); } catch (e) { v = v.slice(1, -1); } } else if (/^-?\d+$/.test(v)) v = Number(v);
    meta[k] = v;
  }
  return { meta, corps: m[2] };
}

/* Gras, italique, liens http(s). */
export function enLigne(s) {
  return esc(s).replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>").replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<i>$2</i>")
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
}
const cellules = r => r.replace(/^\s*\||\|\s*$/g, "").split("|").map(c => c.trim());
export const sansNotes = md => String(md || "").replace(/\n## Mes notes[\s\S]*$/, "").replace(/^## Mes notes[\s\S]*$/, "");

/* Markdown de l'utilisateur -> blocs (ceux de l'éditeur du Journal, plus « tableau », « image-vide » et « banques »). */
export function mdVersBlocs(md) {
  const L = sansNotes(md).split(/\r?\n/), sortie = [];
  let i = 0;
  const b = (type, extra = {}) => sortie.push({ ...bloc(type), ...extra });
  while (i < L.length) {
    const l = L[i];
    if (!l.trim()) { i++; continue; }
    let m;
    if ((m = /^(#{2,3}) (.*)$/.exec(l))) { b(m[1].length === 2 ? "titre" : "sous-titre", { texte: enLigne(m[2]) }); i++; continue; }
    if ((m = /^\[\[image\s*:\s*(.*)\]\]$/.exec(l.trim()))) { b("image-vide", { legende: m[1].trim() }); delete sortie[sortie.length - 1].texte; i++; continue; }
    if (l.trim() === "[[tableau-banques]]") { b("banques"); delete sortie[sortie.length - 1].texte; i++; continue; }
    if (l.trim().startsWith("|")) {
      const rows = []; while (i < L.length && L[i].trim().startsWith("|")) { rows.push(L[i]); i++; }
      const lignes = rows.filter((r, k) => !(k === 1 && /^[\s|:-]+$/.test(r))).map(r => cellules(r).map(enLigne));
      b("tableau", { lignes }); delete sortie[sortie.length - 1].texte; continue;
    }
    if (l.startsWith(">")) {
      const q = []; while (i < L.length && L[i].startsWith(">")) { q.push(L[i].replace(/^>\s?/, "")); i++; }
      b("citation", { texte: q.filter(x => x.trim()).map(enLigne).join("<br>") }); continue;
    }
    if (/^- /.test(l)) { while (i < L.length && /^- /.test(L[i])) { b("puce", { texte: enLigne(L[i].slice(2)) }); i++; } continue; }
    if (/^\d+\. /.test(l)) { while (i < L.length && /^\d+\. /.test(L[i])) { b("numero", { texte: enLigne(L[i].replace(/^\d+\. /, "")) }); i++; } continue; }
    const p = []; while (i < L.length && L[i].trim() && !/^(#{2,3} |\||>|- |\d+\. |\[\[)/.test(L[i].trim())) { p.push(L[i]); i++; }
    b("paragraphe", { texte: p.map(enLigne).join("<br>") });
  }
  return sortie;
}

/* Sérialisation des blocs d'une leçon : ceux du Journal (nettoyés) plus les blocs propres aux leçons. */
export function serialiser(blocs) {
  return (blocs || []).map(b => {
    if (b.type === "tableau") return { id: String(b.id), type: "tableau", lignes: (b.lignes || []).map(r => r.map(c => nettoyerHtml(c))) };
    if (b.type === "image-vide") return { id: String(b.id), type: "image-vide", legende: String(b.legende || "") };
    if (b.type === "banques") return { id: String(b.id), type: "banques" };
    return serialiserJournal([b])[0];
  }).filter(Boolean);
}

/* Blocs -> HTML de lecture ; urlDe(capture) donne l'adresse d'une image locale ; banques() rend le tableau vivant. */
export function blocsVersHtml(blocs, { urlDe = () => null, banques = () => "" } = {}) {
  let o = "", liste = null;
  const fermer = () => { if (liste) { o += `</${liste}>`; liste = null; } };
  for (const b of blocs || []) {
    const t = b.type === "puce" ? "ul" : b.type === "numero" ? "ol" : null;
    if (t !== liste) { fermer(); if (t) { o += `<${t}>`; liste = t; } }
    if (t) { o += `<li>${nettoyerHtml(b.texte)}</li>`; continue; }
    if (b.type === "titre") o += `<h2>${nettoyerHtml(b.texte)}</h2>`;
    else if (b.type === "sous-titre") o += `<h3>${nettoyerHtml(b.texte)}</h3>`;
    else if (b.type === "paragraphe") o += b.texte ? `<p>${nettoyerHtml(b.texte)}</p>` : "";
    else if (b.type === "citation" || b.type === "encadre") o += `<blockquote class="${b.type}"><p>${nettoyerHtml(b.texte)}</p></blockquote>`;
    else if (b.type === "case") o += `<p class="case">${b.coche ? "☑" : "☐"} ${nettoyerHtml(b.texte)}</p>`;
    else if (b.type === "separateur") o += "<hr>";
    else if (b.type === "tableau") {
      const [tete, ...corps] = b.lignes || [];
      o += `<div class="lc-tw"><table>${tete ? `<tr>${tete.map(c => `<th>${nettoyerHtml(c)}</th>`).join("")}</tr>` : ""}${corps.map(r => `<tr>${r.map(c => `<td>${nettoyerHtml(c)}</td>`).join("")}</tr>`).join("")}</table></div>`;
    } else if (b.type === "image") {
      const u = urlDe(b.capture);
      o += u ? `<figure class="lc-fig"><img src="${esc(u)}" alt="${esc(b.legende || "capture")}" data-zoom><figcaption>${esc(b.legende || "")}</figcaption></figure>`
        : `<div class="lc-img vide">Image introuvable sur cet appareil${b.legende ? ` (${esc(b.legende)})` : ""}</div>`;
    } else if (b.type === "image-vide") {
      o += `<div class="lc-img" data-image-vide="${esc(b.id)}" tabindex="0" role="button"><span class="plus">＋</span><b>${esc(b.legende || "Capture")}</b><span>Glisse, colle ou choisis une capture : elle reste sur ton appareil</span></div>`;
    } else if (b.type === "banques") o += banques();
  }
  fermer();
  return o;
}

/* Rendu direct d'un Markdown de leçon (lecture de la version de base). */
export const md = (texte, opts) => blocsVersHtml(mdVersBlocs(texte), opts);

/* ---------------------------------------------------------------- version de base et version de l'utilisateur */
export function empreinte(texte) {
  let h = 5381; const s = String(texte || "");
  for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) >>> 0;
  return h.toString(36);
}
/* base : {corps} (fichier .md) ; perso : {blocs, base_empreinte, base_corps} ou null.
   -> {source : "base" | "perso", blocs, base_changee} */
export function fusion(base, perso) {
  // Lot V17.1 : version de base illisible (404…) : jamais « La version de base a changé », les modifications restent
  if (!perso || !perso.blocs) return { source: base?.erreur ? "indisponible" : "base", blocs: base?.erreur ? [] : mdVersBlocs(base?.corps || ""), base_changee: false };
  const changee = !!base && !base.erreur && perso.base_empreinte && perso.base_empreinte !== empreinte(base.corps) && !perso.base_gardee_pour?.includes(empreinte(base.corps));
  return { source: "perso", blocs: perso.blocs, base_changee: !!changee };
}
/* Différences ligne à ligne entre deux versions de base (plus longue sous-suite commune). */
export function differences(a, b) {
  const A = String(a || "").split(/\r?\n/), B = String(b || "").split(/\r?\n/);
  const n = A.length, m = B.length, T = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) T[i][j] = A[i] === B[j] ? T[i + 1][j + 1] + 1 : Math.max(T[i + 1][j], T[i][j + 1]);
  const o = []; let i = 0, j = 0;
  while (i < n && j < m) {
    if (A[i] === B[j]) { o.push({ t: "=", texte: A[i] }); i++; j++; }
    else if (T[i + 1][j] >= T[i][j + 1]) o.push({ t: "-", texte: A[i++] });
    else o.push({ t: "+", texte: B[j++] });
  }
  while (i < n) o.push({ t: "-", texte: A[i++] });
  while (j < m) o.push({ t: "+", texte: B[j++] });
  return o;
}

/* Recherche dans les titres, résumés, texte et notes. */
export function chercher(lecons, textes, notes, mot) {
  const q = String(mot || "").toLowerCase().trim();
  if (!q) return lecons;
  return lecons.filter(l => `${l.titre} ${l.resume} ${textes[l.id] || ""} ${String(notes[l.id] || "").replace(/<[^>]+>/g, " ")}`.toLowerCase().includes(q));
}
export function progression(lecons, etat) {
  return { n: lecons.length, lues: lecons.filter(l => etat[l.id] === "lu").length, revoir: lecons.filter(l => etat[l.id] === "revoir").length };
}

/* ---------------------------------------------------------------- export et import (fonctions pures, captures en data URL) */
export function exporter({ perso = [], mes = [], notes = {}, etat = {}, banques = {}, captures = [] }, maintenant = new Date().toISOString()) {
  return { format: "fxdesk-lecons", version: 1, exporte_le: maintenant, perso, mes, notes, etat, banques, captures };
}
export function importer(doc, existant = {}) {
  if (!doc || doc.format !== "fxdesk-lecons") throw new Error("fichier qui n'est pas un export des leçons");
  const fusionner = (a, b) => Object.values(Object.fromEntries([...(a || []), ...(b || [])].map(x => [x.id, x])));
  return {
    perso: fusionner(existant.perso, doc.perso), mes: fusionner(existant.mes, doc.mes),
    notes: { ...(existant.notes || {}), ...(doc.notes || {}) }, etat: { ...(existant.etat || {}), ...(doc.etat || {}) },
    banques: { ...(existant.banques || {}), ...(doc.banques || {}) }, captures: fusionner(existant.captures, doc.captures),
  };
}

/* ---------------------------------------------------------------- stockage IndexedDB (navigateur seulement) */
const BASE = "fxdesk-lecons";
let base = null;
function ouvrir() {
  if (!base) base = new Promise((ok, ko) => {
    if (typeof indexedDB === "undefined") { ko(new Error("IndexedDB indisponible dans ce navigateur")); return; }
    const r = indexedDB.open(BASE, 1);
    r.onupgradeneeded = () => {
      const db = r.result;
      for (const s of ["perso", "mes", "captures"]) if (!db.objectStoreNames.contains(s)) db.createObjectStore(s, { keyPath: "id" });
      if (!db.objectStoreNames.contains("kv")) db.createObjectStore("kv", { keyPath: "cle" });
    };
    r.onsuccess = () => ok(r.result);
    r.onerror = () => ko(r.error || new Error("stockage local refusé (navigation privée ?)"));
    r.onblocked = () => ko(new Error("base bloquée par un autre onglet"));
  });
  return base;
}
async function tx(store, mode, action) {
  const db = await ouvrir();
  return new Promise((ok, ko) => {
    const t = db.transaction(store, mode), r = action(t.objectStore(store));
    t.oncomplete = () => ok(r?.result); t.onerror = () => ko(t.error); t.onabort = () => ko(t.error || new Error("transaction annulée"));
  });
}
export const stock = {
  tous: s => tx(s, "readonly", st => st.getAll()),
  lire: (s, id) => tx(s, "readonly", st => st.get(id)),
  ecrire: (s, o) => tx(s, "readwrite", st => st.put(o)),
  supprimer: (s, id) => tx(s, "readwrite", st => st.delete(id)),
  vider: s => tx(s, "readwrite", st => st.clear()),
  kv: async cle => (await tx("kv", "readonly", st => st.get(cle)))?.valeur,
  kvEcrire: (cle, valeur) => tx("kv", "readwrite", st => st.put({ cle, valeur })),
};
const versDataURL = blob => new Promise((ok, ko) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = ko; r.readAsDataURL(blob); });

/* Export complet (aussi utilisé par l'export global du Journal). */
export async function exporterTout() {
  const caps = await stock.tous("captures");
  return exporter({
    perso: await stock.tous("perso"), mes: await stock.tous("mes"), notes: (await stock.kv("notes")) || {},
    etat: (await stock.kv("etat")) || {}, banques: (await stock.kv("banques")) || {},
    captures: await Promise.all(caps.map(async c => ({ ...c, blob: undefined, donnees: await versDataURL(c.blob), type: c.blob?.type }))),
  });
}
export async function importerTout(doc) {
  const existant = { perso: await stock.tous("perso"), mes: await stock.tous("mes"), notes: (await stock.kv("notes")) || {},
    etat: (await stock.kv("etat")) || {}, banques: (await stock.kv("banques")) || {} };
  const r = importer(doc, existant);
  for (const p of r.perso) await stock.ecrire("perso", p);
  for (const p of r.mes) await stock.ecrire("mes", p);
  await stock.kvEcrire("notes", r.notes); await stock.kvEcrire("etat", r.etat); await stock.kvEcrire("banques", r.banques);
  for (const c of doc.captures || []) if (c.donnees) await stock.ecrire("captures", { ...c, donnees: undefined, type: undefined, blob: await (await fetch(c.donnees)).blob() });
  return { perso: (doc.perso || []).length, mes: (doc.mes || []).length, captures: (doc.captures || []).length };
}
const pl = (n, un, plusieurs) => `${n} ${n > 1 ? plusieurs : un}`;
/* « 1 leçon modifiée, 2 leçons à moi, 3 captures » (accords sans « (s) »). */
export const resumeLecons = r => `${pl(r.perso, "leçon modifiée", "leçons modifiées")}, ${pl(r.mes, "leçon à moi", "leçons à moi")}, ${pl(r.captures, "capture", "captures")}`;
export async function effacerTout() { for (const s of ["perso", "mes", "captures", "kv"]) await stock.vider(s); }
