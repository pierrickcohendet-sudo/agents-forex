// Lot V18 : compare deux dossiers de captures PNG pixel par pixel (Node seul, sans dépendance).
// Usage : node outils/comparer_captures.mjs <avant> <après> [seuil=24]
// Pour chaque fichier : nombre de pixels qui diffèrent (écart d'une composante > seuil) et rectangle englobant.
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { inflateSync } from "node:zlib";

function decoder(chemin) {
  const b = readFileSync(chemin);
  let p = 8, l, h, type, idat = [];
  while (p < b.length) {
    const n = b.readUInt32BE(p), t = b.toString("ascii", p + 4, p + 8), d = b.subarray(p + 8, p + 8 + n);
    if (t === "IHDR") { l = d.readUInt32BE(0); h = d.readUInt32BE(4); type = d[9]; if (d[8] !== 8 || d[12]) throw new Error("PNG non géré"); }
    if (t === "IDAT") idat.push(d);
    p += 12 + n;
  }
  const bpp = { 2: 3, 6: 4, 0: 1, 4: 2 }[type], brut = inflateSync(Buffer.concat(idat)), ligne = l * bpp, px = Buffer.alloc(ligne * h);
  for (let y = 0; y < h; y++) {
    const f = brut[y * (ligne + 1)], src = y * (ligne + 1) + 1, dst = y * ligne;
    for (let x = 0; x < ligne; x++) {
      const a = x >= bpp ? px[dst + x - bpp] : 0, u = y ? px[dst - ligne + x] : 0, c = x >= bpp && y ? px[dst - ligne + x - bpp] : 0;
      let v = brut[src + x];
      if (f === 1) v += a; else if (f === 2) v += u; else if (f === 3) v += (a + u) >> 1;
      else if (f === 4) { const q = a + u - c, pa = Math.abs(q - a), pb = Math.abs(q - u), pc = Math.abs(q - c); v += pa <= pb && pa <= pc ? a : pb <= pc ? u : c; }
      px[dst + x] = v & 255;
    }
  }
  return { l, h, bpp, px };
}

const [A, B, s = "24"] = process.argv.slice(2);
const seuil = +s;
let differents = 0;
const fichiers = readdirSync(A).filter(f => f.endsWith(".png")).sort();
for (const f of fichiers) {
  let a, b;
  try { a = decoder(join(A, f)); b = decoder(join(B, f)); } catch (e) { console.log(`${f} : ${e.message}`); differents++; continue; }
  if (a.l !== b.l || a.h !== b.h) { console.log(`${f} : tailles différentes ${a.l}×${a.h} / ${b.l}×${b.h}`); differents++; continue; }
  let n = 0, x0 = 1e9, y0 = 1e9, x1 = -1, y1 = -1;
  for (let y = 0; y < a.h; y++) for (let x = 0; x < a.l; x++) {
    const i = (y * a.l + x) * a.bpp, j = (y * b.l + x) * b.bpp;
    if (Math.abs(a.px[i] - b.px[j]) > seuil || Math.abs(a.px[i + 1] - b.px[j + 1]) > seuil || Math.abs(a.px[i + 2] - b.px[j + 2]) > seuil) {
      n++; if (x < x0) x0 = x; if (y < y0) y0 = y; if (x > x1) x1 = x; if (y > y1) y1 = y;
    }
  }
  if (n) {
    differents++;
    let bandes = "";
    if (process.env.BANDES) {   // bandes de lignes qui diffèrent (repérer ce qui a changé : horloge, pied de page…)
      const lignes = [];
      for (let y = 0; y < a.h; y++) { let k = 0; for (let x = 0; x < a.l; x++) { const i = (y * a.l + x) * a.bpp, j = (y * b.l + x) * b.bpp; if (Math.abs(a.px[i] - b.px[j]) > seuil) k++; } if (k) lignes.push(y); }
      const g = []; for (const y of lignes) { if (g.length && y - g[g.length - 1][1] <= 3) g[g.length - 1][1] = y; else g.push([y, y]); }
      bandes = " ; bandes " + g.map(([u, v]) => `${u}-${v}`).join(", ");
    }
    console.log(`${f} : ${n} pixels différents, zone (${x0},${y0})-(${x1},${y1})${bandes}`);
  }
}
console.log(`${differents} capture(s) différente(s) sur ${fichiers.length}`);
