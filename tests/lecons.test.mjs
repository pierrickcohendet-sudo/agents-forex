// Lot V16 : onglet « Leçons », fonctions pures (sans DOM ni réseau) : rendu Markdown (titres, tableaux, citations, listes,
// liens, marqueurs), fusion de la version de base et de mes modifications, différences, recherche, export et import.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

globalThis.document = { querySelector: () => null, documentElement: { dataset: {} } };
const L = await import("../docs/site/lecons.js");

const fichier = readFileSync(new URL("../docs/lecons/spread.md", import.meta.url), "utf-8");
const { meta, corps } = L.frontMatter(fichier);
assert.equal(meta.id, "spread");
assert.equal(meta.titre, "Le yield spread (écart de taux)");
assert.equal(meta.ordre, 5);

// ---- rendu Markdown
const html = L.md(corps);
assert.match(html, /<h2>Définition<\/h2>/);
assert.match(html, /<h2>Quel spread pour quelle paire<\/h2>/);
assert.match(html, /<table><tr><th>Spread<\/th><th>Paire<\/th><th>Si le spread ↑<\/th><\/tr>/);     // tableau, ligne de séparation retirée
assert.ok(!/---/.test(html.match(/<table>.*?<\/table>/s)[0]));
assert.match(html, /<blockquote class="citation"><p><b>Spread ↑<\/b> → la devise qui rémunère le plus est généralement favorisée\.<br>/);
assert.ok(!html.includes("Mes notes"));                                                                // « Mes notes » : zone à part
const md2 = "## Titre\n\n### Sous-titre\n\nTexte **gras** et *italique* avec [un lien](https://youtu.be/9pM8WJw5pDU).\n\n- un\n- deux\n\n1. premier\n2. second\n\n[[image : mes trendlines]]\n\n[[tableau-banques]]\n\n## Mes notes\n\n*(à compléter)*";
const h2 = L.md(md2, { banques: () => "<div id=bq></div>" });
assert.match(h2, /<h3>Sous-titre<\/h3>/);
assert.match(h2, /<b>gras<\/b> et <i>italique<\/i> avec <a href="https:\/\/youtu\.be\/9pM8WJw5pDU" target="_blank" rel="noopener">un lien<\/a>/);
assert.match(h2, /<ul><li>un<\/li><li>deux<\/li><\/ul><ol><li>premier<\/li><li>second<\/li><\/ol>/);
assert.match(h2, /data-image-vide="[^"]+"[^>]*>.*<b>mes trendlines<\/b>/);
assert.match(h2, /<div id=bq><\/div>/);
assert.ok(!h2.includes("à compléter"));
assert.ok(!L.md('Texte <script>alert(1)</script> [x](javascript:alert(1))').includes("<script>"));   // pas de HTML étranger
assert.ok(!L.md("[x](javascript:alert(1))").includes("href"));

// ---- blocs : sérialisation des blocs propres aux leçons
const blocs = L.mdVersBlocs(md2);
const types = blocs.map(b => b.type);
assert.deepEqual(types, ["titre", "sous-titre", "paragraphe", "puce", "puce", "numero", "numero", "image-vide", "banques"]);
const ser = L.serialiser([...blocs, { id: "t1", type: "tableau", lignes: [["A", "<script>x</script>B"], ["1", "2"]] }]);
assert.deepEqual(ser.at(-1), { id: "t1", type: "tableau", lignes: [["A", "xB"], ["1", "2"]] });
assert.deepEqual(ser.find(b => b.type === "image-vide"), { id: blocs[7].id, type: "image-vide", legende: "mes trendlines" });

// ---- fusion : version de base et version modifiée
const base = { corps, empreinte: L.empreinte(corps) };
let f = L.fusion(base, null);
assert.equal(f.source, "base"); assert.equal(f.base_changee, false);
const perso = { blocs: [{ id: "p", type: "paragraphe", texte: "ma version" }], base_empreinte: L.empreinte(corps), base_corps: corps };
f = L.fusion(base, perso);
assert.equal(f.source, "perso"); assert.equal(f.blocs[0].texte, "ma version"); assert.equal(f.base_changee, false);
const base2 = { corps: corps + "\nUne ligne ajoutée sur GitHub.\n" };
f = L.fusion(base2, perso);
assert.equal(f.source, "perso"); assert.equal(f.base_changee, true);                              // « La version de base a changé »
const d = L.differences(perso.base_corps, base2.corps);
assert.deepEqual(d.filter(x => x.t !== "=" && x.texte.trim()), [{ t: "+", texte: "Une ligne ajoutée sur GitHub." }]);
assert.deepEqual(L.differences("a\nb\nc", "a\nc\nd").filter(x => x.t !== "="), [{ t: "-", texte: "b" }, { t: "+", texte: "d" }]);
// lot V17.1 : version de base illisible (404 en ligne) : mes modifications restent, jamais « base changée », rien d'inventé
const illisible = { meta: {}, corps: "", empreinte: "", erreur: "lecons/courbe.md : 404" };
f = L.fusion(illisible, perso);
assert.equal(f.source, "perso"); assert.equal(f.blocs[0].texte, "ma version"); assert.equal(f.base_changee, false);
f = L.fusion(illisible, null);
assert.equal(f.source, "indisponible"); assert.deepEqual(f.blocs, []); assert.equal(f.base_changee, false);

// ---- recherche et progression
const lecons = [{ id: "spread", titre: "Le yield spread", resume: "écart" }, { id: "vix", titre: "Le VIX", resume: "peur" }];
assert.deepEqual(L.chercher(lecons, { spread: corps, vix: "" }, {}, "EUR/USD").map(l => l.id), ["spread"]);
assert.deepEqual(L.chercher(lecons, {}, { vix: "<p>mon exemple AUD/JPY</p>" }, "aud/jpy").map(l => l.id), ["vix"]);   // dans mes notes
assert.deepEqual(L.progression(lecons, { spread: "lu", vix: "revoir" }), { n: 2, lues: 1, revoir: 1 });

// ---- export et import
const exp = L.exporter({ perso: [{ id: "spread", blocs: [] }], mes: [{ id: "perso-1", titre: "Ma leçon" }], notes: { spread: "note" },
  etat: { spread: "lu" }, banques: { USD: { p: "Neutre" } }, captures: [{ id: "c1", donnees: "data:image/webp;base64,AA" }] }, "2026-11-28T07:00:00Z");
assert.equal(exp.format, "fxdesk-lecons"); assert.equal(exp.version, 1);
const json = JSON.parse(JSON.stringify(exp));
const imp = L.importer(json, { perso: [{ id: "vix", blocs: [] }], notes: { vix: "autre" }, etat: { vix: "revoir" } });
assert.deepEqual(imp.perso.map(p => p.id).sort(), ["spread", "vix"]);
assert.deepEqual(imp.notes, { vix: "autre", spread: "note" });
assert.deepEqual(imp.etat, { vix: "revoir", spread: "lu" });
assert.equal(imp.banques.USD.p, "Neutre"); assert.equal(imp.mes[0].titre, "Ma leçon"); assert.equal(imp.captures[0].id, "c1");
assert.throws(() => L.importer({ format: "autre" }), /pas un export des leçons/);

console.log("lecons.test.mjs : tous les tests passent");
