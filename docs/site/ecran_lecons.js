/* Lot V16 — onglet « Leçons » (maquette docs/design/maquette_v16_lecons.html) : le cours de l'utilisateur.
   Version de base : docs/lecons/<id>.md (lue à chaque chargement, réseau d'abord) ; modifications, notes, captures, état lu /
   à revoir et colonnes « Ma posture / Ma lecture » : sur l'appareil (IndexedDB « fxdesk-lecons »), jamais envoyés ailleurs.
   Seuls chiffres générés : l'encadré « Sur le site aujourd'hui » (docs/data/lecons_widgets.json, Python).
   Adresses : #lecons, #lecons/<id>, #lecons/recherche=<mot>. */
import { h, esc, donnees, lienTE } from "./v7_commun.js";
import * as L from "./lecons.js";
import { editeur } from "./journal_editeur.js";
import { nettoyerHtml } from "./journal_v4.js";

const DERNIERE = "fxdesk-lecons-derniere";
const ddm = iso => iso ? `${String(iso).slice(8, 10)}/${String(iso).slice(5, 7)}` : "n/d";

async function texte(url) {
  const r = await fetch(url, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${url} : ${r.status}`);
  return r.text();
}

function sparkSvg(v) {
  if (!v || v.length < 2) return "";
  const mn = Math.min(...v), mx = Math.max(...v), w = 160, hh = 30;
  const p = v.map((y, i) => `${(i / (v.length - 1) * w).toFixed(1)},${(hh - 2 - (y - mn) / (mx - mn || 1) * (hh - 4)).toFixed(1)}`).join(" ");
  return `<svg viewBox="0 0 ${w} ${hh}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${p}" fill="none" stroke="var(--accent)" stroke-width="1.6" vector-effect="non-scaling-stroke"/></svg>`;
}
const LIBELLES_TUILES = { us2: "US 2 ans", us10: "US 10 ans", reel_site: "Taux réel US (site)", tips_10a: "Rendement réel 10 ans (TIPS)", or: "Indice or (proxy Nasdaq)",
  us_de: "US 2Y − Allemagne 2Y", us_jp: "US 2Y − Japon 2Y", us_uk: "US 2Y − Royaume-Uni 2Y", us_ca: "US 2Y − Canada 2Y", us_au: "US 2Y − Australie 2Y",
  us_nz: "US 2Y − Nouvelle-Zélande 2Y", usdjpy: "USD/JPY", pente: "Pente 10Y − 2Y", mouvement: "Mouvement de la semaine", brent: "Brent", wti: "WTI",
  usdcad: "USD/CAD", correlation: "Corrélation Brent / USD/CAD (60 séances)", vix: "VIX", audjpy: "AUD/JPY (baromètre du risque)", dollar_large: "Indice dollar large (Fed)" };
function tuile(cle, c) {
  if (!c) return "";
  if (cle === "mouvement") return `<div class="lc-tile"><span>${LIBELLES_TUILES[cle]}</span><b class="mv">${esc(c.texte || "n/d")}</b><small>${esc(c.lecture || c.raison || "")}</small></div>`;
  const sous = c.valeur === null && c.texte === "n/d" ? esc(c.raison || "donnée indisponible")
    : [c.date ? ddm(c.date) : "", c.variation_5, c.variation_20, c.zone, c.forme ? `courbe ${c.forme}` : "", c.alerte].filter(Boolean).map(esc).join(" · ");
  return `<div class="lc-tile${c.alerte ? " alerte" : ""}" title="${esc(c.source || c.raison || "")}"><span>${esc(LIBELLES_TUILES[cle] || cle)}</span><b>${esc(c.texte || "n/d")}</b><small>${sous}</small>${c.te ? `<small>${lienTE(c.te)}</small>` : ""}${sparkSvg(c.spark)}</div>`;
}

export async function ecranLecons(section, parametre) {
  section.classList.add("lc16");
  section.innerHTML = `<div class="lc-pick"><select id="lcPick" aria-label="Choisir une leçon"></select><button type="button" class="lc-btn" id="lcNew2">+ Leçon</button></div>
    <div class="lc"><aside class="lc-side"><div><span class="eyebrow">Mon carnet</span><h2 class="lc-h2">Leçons</h2></div>
      <input class="lc-search" id="lcQ" type="search" placeholder="Chercher (spread, RSI, VIX…)" aria-label="Chercher dans les leçons et mes notes">
      <div class="lc-prog" id="lcProg"></div><nav id="lcList" aria-label="Leçons"></nav>
      <button type="button" class="lc-new" id="lcNew">+ Nouvelle leçon</button></aside>
    <section class="lc-main" id="lcMain"><div class="card skel" style="height:420px"></div></section></div>
    <input type="file" id="lcFichier" accept="image/*" hidden><input type="file" id="lcImport" accept="application/json,.json" hidden>`;
  const q = s => section.querySelector(s);
  let index;
  try { index = JSON.parse(await texte("lecons/index.json")); }
  catch (e) { q("#lcMain").innerHTML = `<div class="empty">Leçons indisponibles (${esc(e.message)}).</div>`; return; }
  const bases = {};
  async function chargerBase(l) {   // lot V17.1 : une base illisible garde son erreur, rien n'est inventé ni écrasé
    try { const t = await texte(`lecons/${l.fichier || l.id + ".md"}`); const f = L.frontMatter(t); bases[l.id] = { ...f, empreinte: L.empreinte(f.corps) }; }
    catch (e) { bases[l.id] = { meta: {}, corps: "", empreinte: "", erreur: e.message }; }
  }
  await Promise.all(index.lecons.map(chargerBase));
  const W = (await donnees("lecons_widgets")) || {};
  let stockOk = true, perso = {}, mes = [], notes = {}, etat = {}, bq = {}, caps = {};
  async function charger() {
    try {
      perso = Object.fromEntries((await L.stock.tous("perso")).map(p => [p.id, p])); mes = await L.stock.tous("mes");
      notes = (await L.stock.kv("notes")) || {}; etat = (await L.stock.kv("etat")) || {}; bq = (await L.stock.kv("banques")) || {};
      caps = Object.fromEntries((await L.stock.tous("captures")).map(c => [c.id, c]));
    } catch (e) { stockOk = false; }
  }
  await charger();
  const urls = new Map();
  const urlDe = id => { const c = caps[id]; if (!c?.blob) return c?.dataURL || null; if (!urls.has(id)) urls.set(id, URL.createObjectURL(c.blob)); return urls.get(id); };
  const tous = () => [...index.lecons, ...mes.map(m => ({ ...m, perso: true, widget: "aucun" }))];
  let cur = null, edition = false, ed = null, voirDiff = false;
  const lecon = id => tous().find(l => l.id === id);
  const textesRecherche = () => Object.fromEntries(tous().map(l => [l.id, perso[l.id] ? L.blocsVersHtml(perso[l.id].blocs).replace(/<[^>]+>/g, " ") : l.perso ? L.blocsVersHtml(l.blocs || []).replace(/<[^>]+>/g, " ") : bases[l.id]?.corps || ""]));

  function nav() {
    const liste = L.chercher(tous(), textesRecherche(), notes, q("#lcQ").value);
    q("#lcList").innerHTML = L.CATEGORIES.map(c => { const it = liste.filter(l => l.cat === c); return it.length ? `<div class="lc-cat">${c}</div>` + it.map(l =>
      `<button type="button" class="lc-item ${l.id === cur ? "on" : ""}" data-id="${esc(l.id)}" aria-current="${l.id === cur}"><span class="lc-dot ${etat[l.id] || ""}" title="${etat[l.id] === "lu" ? "lue" : etat[l.id] === "revoir" ? "à revoir" : "pas encore lue"}"></span><span>${esc(perso[l.id]?.titre || l.titre)}</span></button>`).join("") : ""; }).join("")
      || '<span class="small">Aucune leçon ne contient ce mot.</span>';
    const p = L.progression(tous(), etat);
    q("#lcProg").innerHTML = `<span>${p.lues} sur ${p.n} leçons lues${p.revoir ? ` · ${p.revoir} à revoir` : ""}</span><div class="bar"><i style="width:${p.n ? p.lues / p.n * 100 : 0}%"></i></div>`;
    q("#lcPick").innerHTML = L.CATEGORIES.map(c => { const it = tous().filter(l => l.cat === c); return it.length ? `<optgroup label="${c}">${it.map(l =>
      `<option value="${esc(l.id)}" ${l.id === cur ? "selected" : ""}>${etat[l.id] === "lu" ? "✓ " : etat[l.id] === "revoir" ? "↻ " : ""}${esc(perso[l.id]?.titre || l.titre)}</option>`).join("")}</optgroup>` : ""; }).join("");
  }

  function tableauBanques() {
    const lignes = W.widgets?.banques?.lignes || [];
    if (!lignes.length) return '<p class="small">Tableau des banques centrales indisponible (lecons_widgets.json absent : prochain run).</p>';
    return `<div class="lc-tw lc-bt"><table><tr><th>Banque centrale</th><th>Taux (site)</th><th>Prochaine réunion</th><th>Ma posture</th><th>Ma lecture et indicateurs clés</th></tr>${lignes.map(b => {
      const m = bq[b.devise] || {};
      return `<tr><td><b>${esc(b.banque)}</b> · ${esc(b.devise)}${b.te ? `<small>${lienTE(b.te)}</small>` : ""}</td><td><b>${esc(b.texte)}</b><small>${esc(b.type)}${b.detail ? " · " + esc(b.detail) : ""} · ${ddm(b.date)}</small></td>
        <td>${b.prochaine ? ddm(b.prochaine) : "n/d"}</td><td><select class="lc-sel" data-bc="${esc(b.devise)}" aria-label="Ma posture pour ${esc(b.banque)}">${L.POSTURES.map(o => `<option ${m.p === o ? "selected" : ""}>${esc(o)}</option>`).join("")}</select></td>
        <td contenteditable="true" data-bcl="${esc(b.devise)}" aria-label="Ma lecture pour ${esc(b.banque)}">${nettoyerHtml(m.l || "")}</td></tr>`; }).join("")}</table></div>
      <p class="small">Taux : ${esc(W.widgets.banques.lignes[0]?.source || "")}. « Ma posture » et « Ma lecture » sont à toi et restent sur cet appareil.</p>`;
  }

  async function enregistrerPerso(l, blocs, extra = {}) {
    if (l.perso) {
      const m = mes.find(x => x.id === l.id); Object.assign(m, { blocs, ...extra, modifie_le: new Date().toISOString() });
      await L.stock.ecrire("mes", m);
    } else {
      const b = bases[l.id], p = perso[l.id] || { id: l.id, base_empreinte: b.empreinte, base_corps: b.corps };
      perso[l.id] = { ...p, blocs, ...extra, modifie_le: new Date().toISOString() };
      await L.stock.ecrire("perso", perso[l.id]);
    }
  }
  async function garderCaptures(liste, id) {
    for (const c of liste || []) if (!caps[c.id]) { caps[c.id] = { ...c, lecon: id }; await L.stock.ecrire("captures", caps[c.id]); }
  }

  function afficher() {
    const l = lecon(cur); if (!l) return;
    try { localStorage.setItem(DERNIERE, cur); } catch (e) { /* préférence seulement */ }
    const b = bases[l.id], f = l.perso ? { source: "perso", blocs: l.blocs || [], base_changee: false } : L.fusion(b, perso[l.id]);
    const titre = perso[l.id]?.titre || l.titre, resume = perso[l.id]?.resume || l.resume;
    const wid = l.widget && l.widget !== "aucun" && l.widget !== "banques" ? W.widgets?.[l.widget] : null;
    const diff = f.base_changee && voirDiff ? L.differences(perso[l.id].base_corps, b.corps) : null;
    q("#lcMain").innerHTML = `<header class="lc-top"><div class="lc-tools"><span class="lc-pill">${esc(l.cat)}</span>${f.source === "perso" && !l.perso ? '<span class="small">modifiée par moi</span>' : ""}${l.perso ? '<span class="small">ma leçon</span>' : ""}</div>
      <h1 id="lcT" ${edition ? 'contenteditable="true"' : ""}>${esc(titre)}</h1><p class="res" id="lcR" ${edition ? 'contenteditable="true"' : ""}>${esc(resume)}</p>
      <div class="lc-tools"><button type="button" class="lc-btn" id="lcEd" aria-pressed="${edition}"${f.source === "indisponible" ? ' disabled title="version de base indisponible"' : ""}>${edition ? "✓ Terminer" : "✎ Modifier la leçon"}</button>
        <button type="button" class="lc-btn ok" id="lcLu" aria-pressed="${etat[l.id] === "lu"}">✓ Lue</button><button type="button" class="lc-btn wa" id="lcRv" aria-pressed="${etat[l.id] === "revoir"}">↻ À revoir</button>
        ${f.source === "perso" && !l.perso && !b?.erreur ? '<button type="button" class="lc-btn" id="lcReset">Revenir à la version d\'origine</button>' : ""}${l.perso ? '<button type="button" class="lc-btn" id="lcSuppr">Supprimer cette leçon</button>' : ""}</div>
      ${edition && l.perso ? `<label class="small">Catégorie <select class="lc-sel" id="lcCat">${L.CATEGORIES.map(c => `<option ${c === l.cat ? "selected" : ""}>${c}</option>`).join("")}</select></label>` : ""}
      ${!l.perso && b?.erreur ? `<div class="lc-edithint lc-err" role="alert"><b>Leçon illisible</b> (${esc(b.erreur)}) : la version de base n'est pas disponible ; tes modifications sur cet appareil restent intactes. <button type="button" class="lc-btn" id="lcRetry">Réessayer</button></div>` : ""}
      ${f.base_changee ? `<div class="lc-edithint" role="status"><b>La version de base a changé</b> (fichier modifié sur GitHub depuis ta modification). <button type="button" class="lc-btn" id="lcDiff">${voirDiff ? "Masquer les différences" : "Voir les différences"}</button> <button type="button" class="lc-btn" id="lcGarder">Garder la mienne</button></div>` : ""}
      ${diff ? `<pre class="lc-diff">${diff.filter(x => x.t !== "=" ).map(x => `<span class="${x.t === "+" ? "plus" : "moins"}">${x.t} ${esc(x.texte)}</span>`).join("\n") || "aucune différence de texte"}</pre>` : ""}
      ${edition ? '<div class="lc-edithint">Mode édition : tape « / » pour choisir un bloc (titre, liste, encadré, tableau…), colle une capture (Ctrl+V) ou dépose-la sur un cadre « ＋ ». Les modifications restent sur cet appareil ; « Exporter mes leçons » les sauvegarde.</div>' : ""}
      ${stockOk ? "" : '<div class="lc-edithint">Stockage local indisponible (navigation privée ?) : la lecture fonctionne, mais tes modifications et notes ne seront pas gardées.</div>'}</header>
      ${wid ? `<div class="lc-live"><div class="hd"><b>Sur le site aujourd'hui</b><span class="small">données du pipeline, date sous chaque chiffre · ${ddm(W.genere_le)}</span></div><div class="lc-tiles">${Object.entries(wid.chiffres || {}).map(([k, c]) => tuile(k, c)).join("")}</div><p>${esc(wid.phrase || "")}</p></div>` : ""}
      ${l.widget === "banques" && W.widgets?.banques ? `<div class="lc-live"><div class="hd"><b>Sur le site aujourd'hui</b><span class="small">${ddm(W.genere_le)}</span></div><p>${esc(W.widgets.banques.phrase)}</p></div>` : ""}
      <article class="lc-doc" id="lcDoc"></article>
      <div class="lc-notesbloc"><h2 class="lc-h2">Mes notes</h2><div class="lc-notes" id="lcNotes" contenteditable="true" data-ph="Écris ici ce que tu retiens, tes exemples de trades, tes questions…" aria-label="Mes notes">${nettoyerHtml(notes[l.id] || "")}</div></div>
      <div class="lc-foot">${l.perso ? "Leçon écrite par moi sur cet appareil." : "Leçon de mon carnet (docs/lecons/" + esc(l.id) + ".md), modifiable sur GitHub ; mes modifications restent sur cet appareil."} Les chiffres de l'encadré « Sur le site aujourd'hui » sont mis à jour à chaque run.
        <div class="lc-tools" style="margin-top:10px"><button type="button" class="lc-btn" id="lcExp">Exporter mes leçons</button><button type="button" class="lc-btn" id="lcImp">Importer</button><button type="button" class="lc-btn" id="lcEff">Effacer mes données de leçons</button><span class="small" id="lcEtat" aria-live="polite"></span></div></div>`;
    const doc = q("#lcDoc");
    if (edition) {
      ed?.detruire?.();
      ed = editeur({ blocs: f.blocs, captures: Object.values(caps), compresser: async fi => (await import("./journal.js")).compresser(fi),
        enregistrer: async (blocs, captures) => { await garderCaptures(captures, l.id); await enregistrerPerso(l, blocs); },
        serialiser: L.serialiser, sansModele: true, unites: false, libelle: `Leçon : ${titre}`,
        extra: {
          tableau: { libelle: "Tableau", nouveau: () => ({ type: "tableau", lignes: [["Colonne 1", "Colonne 2"], ["", ""]] }),
            rendre: (bl, sauver) => { const d = h("div", "lc-tw ed-tableau"); d.innerHTML = `<table>${(bl.lignes || []).map((r, i) => `<tr>${r.map(c => `<${i ? "td" : "th"} contenteditable="true">${nettoyerHtml(c)}</${i ? "td" : "th"}>`).join("")}</tr>`).join("")}</table>
                <div class="lc-tools"><button type="button" class="lc-btn" data-t="ligne">+ ligne</button><button type="button" class="lc-btn" data-t="col">+ colonne</button></div>`;
              d.addEventListener("input", sauver);
              d.querySelector('[data-t="ligne"]').onclick = () => { const n = (bl.lignes[0] || [""]).length; const tr = document.createElement("tr"); tr.innerHTML = Array(n).fill('<td contenteditable="true"></td>').join(""); d.querySelector("table").appendChild(tr); sauver(); };
              d.querySelector('[data-t="col"]').onclick = () => { d.querySelectorAll("tr").forEach((tr, i) => tr.insertAdjacentHTML("beforeend", i ? '<td contenteditable="true"></td>' : '<th contenteditable="true">Colonne</th>')); sauver(); };
              return d; },
            lire: (el, bl) => { bl.lignes = [...el.querySelectorAll("tr")].map(tr => [...tr.children].map(c => nettoyerHtml(c.innerHTML))); } },
          "image-vide": { rendre: bl => { const d = h("div", "lc-img"); d.dataset.imageIci = "1"; d.setAttribute("role", "button"); d.innerHTML = `<span class="plus">＋</span><b>${esc(bl.legende || "Capture")}</b><span>Glisse, colle ou choisis une capture</span>`; return d; } },
          banques: { rendre: () => h("div", "lc-img fixe", "Tableau des 9 banques centrales : taux et prochaine réunion mis à jour par le site ; ta posture et ta lecture se remplissent hors du mode édition.") },
        } });
      doc.replaceChildren(ed);
    } else {
      doc.innerHTML = L.blocsVersHtml(f.blocs, { urlDe, banques: tableauBanques });
    }
    // ---- actions
    q("#lcEd").onclick = async () => {
      if (edition) {
        const blocs = ed?.enCours?.(); ed?.detruire?.(); ed = null;
        await enregistrerPerso(l, blocs || f.blocs, { titre: q("#lcT").textContent.trim() || titre, resume: q("#lcR").textContent.trim() || resume });
        if (l.perso) Object.assign(mes.find(x => x.id === l.id), { titre: q("#lcT").textContent.trim() || titre, resume: q("#lcR").textContent.trim() || resume });
      }
      edition = !edition; nav(); afficher();
    };
    const marquer = async v => { etat[l.id] = etat[l.id] === v ? "" : v; await L.stock.kvEcrire("etat", etat).catch(() => {}); nav(); afficher(); };
    q("#lcLu").onclick = () => marquer("lu"); q("#lcRv").onclick = () => marquer("revoir");
    if (q("#lcReset")) q("#lcReset").onclick = async () => { delete perso[l.id]; await L.stock.supprimer("perso", l.id); edition = false; nav(); afficher(); };
    if (q("#lcSuppr")) q("#lcSuppr").onclick = async () => { if (!confirm("Supprimer cette leçon et son contenu de cet appareil ?")) return; mes = mes.filter(x => x.id !== l.id); await L.stock.supprimer("mes", l.id); cur = index.lecons[0].id; edition = false; nav(); afficher(); };
    if (q("#lcDiff")) q("#lcDiff").onclick = () => { voirDiff = !voirDiff; afficher(); };
    if (q("#lcRetry")) q("#lcRetry").onclick = async e => { e.target.disabled = true; e.target.textContent = "Chargement…"; await chargerBase(l); afficher(); };
    if (q("#lcGarder")) q("#lcGarder").onclick = async () => { perso[l.id] = { ...perso[l.id], base_empreinte: b.empreinte, base_corps: b.corps }; await L.stock.ecrire("perso", perso[l.id]); voirDiff = false; afficher(); };
    let minut = null;
    q("#lcNotes").oninput = e => { clearTimeout(minut); minut = setTimeout(async () => { notes[l.id] = nettoyerHtml(e.target.innerHTML); await L.stock.kvEcrire("notes", notes).catch(() => {}); }, 400); };
    section.querySelectorAll(".lc-sel").forEach(s => s.onchange = async () => { (bq[s.dataset.bc] = bq[s.dataset.bc] || {}).p = s.value; await L.stock.kvEcrire("banques", bq).catch(() => {}); });
    section.querySelectorAll("[data-bcl]").forEach(s => s.oninput = async () => { (bq[s.dataset.bcl] = bq[s.dataset.bcl] || {}).l = nettoyerHtml(s.innerHTML); await L.stock.kvEcrire("banques", bq).catch(() => {}); });
    // captures sur les cadres « ＋ » en lecture : la leçon devient « modifiée par moi »
    const poser = async (id, fichierImg) => {
      const c = await (await import("./journal.js")).compresser(fichierImg);
      const cap = { id: crypto.randomUUID(), ...c, lecon: l.id };
      caps[cap.id] = cap; await L.stock.ecrire("captures", cap);
      const blocs = f.blocs.map(x => x.id === id ? { id: x.id, type: "image", capture: cap.id, legende: x.legende || "", unite: null } : x);
      await enregistrerPerso(l, L.serialiser(blocs)); afficher(); nav();
    };
    doc.querySelectorAll("[data-image-vide]").forEach(z => {
      z.onclick = () => { const inp = q("#lcFichier"); inp.onchange = () => { if (inp.files[0]) poser(z.dataset.imageVide, inp.files[0]); inp.value = ""; }; inp.click(); };
      z.onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); z.click(); } };
      z.ondragover = e => e.preventDefault();
      z.ondrop = e => { e.preventDefault(); const fi = [...(e.dataTransfer?.files || [])].find(x => x.type.startsWith("image/")); if (fi) poser(z.dataset.imageVide, fi); };
    });
    doc.onpaste = e => {   // capture collée en lecture : dans le premier cadre « ＋ » libre
      const fi = [...(e.clipboardData?.files || [])].find(x => x.type.startsWith("image/")); const z = doc.querySelector("[data-image-vide]");
      if (fi && z && !edition) { e.preventDefault(); poser(z.dataset.imageVide, fi); }
    };
    doc.onclick = e => { const img = e.target.closest("img[data-zoom]"); if (!img) return;
      const zz = h("div", "ed-zoom"); zz.setAttribute("role", "dialog"); zz.tabIndex = -1; zz.innerHTML = `<img alt="${esc(img.alt)}" src="${img.src}"><button type="button" class="iconbtn" aria-label="Fermer">✕</button>`;
      zz.onclick = () => zz.remove(); zz.onkeydown = ev => { if (ev.key === "Escape") zz.remove(); }; document.body.appendChild(zz); zz.focus(); };
    // export / import / effacement
    const etatTxt = t => { q("#lcEtat").textContent = t; };
    q("#lcExp").onclick = async () => { try { const d = await L.exporterTout(); const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(d)], { type: "application/json" }));
      a.download = `lecons-fxdesk-${new Date().toISOString().slice(0, 10)}.json`; document.body.appendChild(a); a.click(); a.remove(); etatTxt(`Exporté : ${L.resumeLecons({ perso: d.perso.length, mes: d.mes.length, captures: d.captures.length })}.`); }
      catch (e) { etatTxt(`Export impossible : ${e.message}`); } };
    q("#lcImp").onclick = () => q("#lcImport").click();
    q("#lcImport").onchange = async () => { try { const r = await L.importerTout(JSON.parse(await q("#lcImport").files[0].text())); await charger(); etatTxt(`Importé : ${L.resumeLecons(r)}.`); nav(); afficher(); }
      catch (e) { etatTxt(`Import impossible : ${e.message}`); } q("#lcImport").value = ""; };
    q("#lcEff").onclick = async () => { if (!confirm("Effacer de cet appareil toutes tes modifications, notes, captures et leçons créées ? (exporte-les d'abord si tu veux les garder)")) return;
      await L.effacerTout(); await charger(); edition = false; if (!lecon(cur)) cur = index.lecons[0].id; nav(); afficher(); etatTxt("Données de leçons effacées de cet appareil."); };
  }

  function aller(id) {
    if (!lecon(id)) return false;
    if (edition && ed) { const blocs = ed.enCours(); enregistrerPerso(lecon(cur), blocs); ed.detruire?.(); ed = null; }
    edition = false; voirDiff = false; cur = id; nav(); afficher();
    return true;
  }
  q("#lcList").onclick = e => { const b = e.target.closest("[data-id]"); if (b) { history.replaceState(null, "", `#lecons/${b.dataset.id}`); aller(b.dataset.id); scrollTo(0, 0); } };
  q("#lcPick").onchange = e => { history.replaceState(null, "", `#lecons/${e.target.value}`); aller(e.target.value); };
  q("#lcQ").oninput = nav;
  const nouvelle = async () => {
    const id = "perso-" + Date.now().toString(36);
    const m = { id, cat: "Mes leçons", titre: "Nouvelle leçon", resume: "Une phrase pour résumer la leçon.", blocs: L.serialiser(L.mdVersBlocs("## L'idée\n\nÉcris ici…")), cree_le: new Date().toISOString() };
    mes.push(m); await L.stock.ecrire("mes", m).catch(() => {});
    cur = id; edition = true; nav(); afficher(); history.replaceState(null, "", `#lecons/${id}`);
    const c = q("#lcT"); c?.focus();
  };
  q("#lcNew").onclick = nouvelle; q("#lcNew2").onclick = nouvelle;
  // catégorie d'une leçon à moi : choisie dans le mode édition (liste sous le titre)
  section.addEventListener("change", async e => {
    if (e.target.id !== "lcCat") return;
    const m = mes.find(x => x.id === cur); if (!m) return;
    m.cat = e.target.value; await L.stock.ecrire("mes", m).catch(() => {}); nav();
  });

  section.allerA = async p => {
    const m = /^recherche=(.*)$/.exec(p || "");
    if (m) { q("#lcQ").value = decodeURIComponent(m[1]); nav(); const premier = q("#lcList [data-id]"); if (premier) aller(premier.dataset.id); return true; }
    return p ? aller(decodeURIComponent(p)) : false;
  };
  section.vueParDefaut = () => {};
  let premiere = null;
  try { premiere = localStorage.getItem(DERNIERE); } catch (e) { premiere = null; }
  cur = lecon(premiere) ? premiere : index.lecons[0].id;
  nav(); afficher();
  if (parametre) section.cible = await section.allerA(parametre);
}
