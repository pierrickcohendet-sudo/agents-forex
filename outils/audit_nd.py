"""Lot V17 : audit des « n/d » des données fondamentales (taux, rendements, inflation, emploi, PIB, PMI, balances).

Lit docs/data/tableau_macro.json (colonne « Actuel », 13 indicateurs × 9 devises) et liste, devise par devise, chaque
case sans valeur avec sa raison. Avec --avant <fichier>, compare deux publications (nombre de « n/d » par devise).
Aucune requête réseau.

Usage :
  python outils/audit_nd.py                       # audit du fichier publié
  python outils/audit_nd.py --avant ancien.json   # avant / après
  python outils/audit_nd.py --json                # sortie JSON
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
SANS_OBJET = ("référence (États-Unis)",)


def auditer(tableau: dict) -> dict:
    """{devise: {"nd": [{indicateur, libelle, raison}], "sans_objet": [...]}} + total."""
    libelles = {i["id"]: i["libelle"] for i in tableau.get("indicateurs") or []}
    sortie: dict = {"par_devise": {}, "total": 0}
    for devise in tableau.get("devises") or []:
        nd, so = [], []
        for ind in libelles:
            c = (((tableau.get("cellules") or {}).get(ind) or {}).get(devise) or {}).get("Actuel") or {}
            if c.get("etat") == "valeur":
                continue
            ligne = {"indicateur": ind, "libelle": libelles[ind], "raison": c.get("texte") or c.get("valeur") or "n/d"}
            (so if ligne["raison"] in SANS_OBJET else nd).append(ligne)
        sortie["par_devise"][devise] = {"nd": nd, "sans_objet": so}
        sortie["total"] += len(nd)
    return sortie


def comparer(avant: dict, apres: dict) -> list[dict]:
    lignes = []
    for devise in apres["par_devise"]:
        a = {x["indicateur"] for x in (avant["par_devise"].get(devise) or {}).get("nd") or []}
        b = {x["indicateur"] for x in apres["par_devise"][devise]["nd"]}
        lignes.append({"devise": devise, "avant": len(a), "apres": len(b), "combles": sorted(a - b), "nouveaux": sorted(b - a)})
    return lignes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("fichier", nargs="?", default=str(RACINE / "docs" / "data" / "tableau_macro.json"))
    ap.add_argument("--avant")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    apres = auditer(json.loads(Path(a.fichier).read_text(encoding="utf-8")))
    comp = comparer(auditer(json.loads(Path(a.avant).read_text(encoding="utf-8"))), apres) if a.avant else None
    if a.json:
        print(json.dumps({"apres": apres, "comparaison": comp}, ensure_ascii=False, indent=1))
        return 0
    for devise, d in apres["par_devise"].items():
        print(f"{devise} : {len(d['nd'])} n/d")
        for x in d["nd"]:
            print(f"   - {x['libelle']} : {x['raison']}")
    print(f"Total : {apres['total']} n/d (hors cases sans objet)")
    if comp:
        print("\nAvant -> après :")
        for l in comp:
            print(f"   {l['devise']} : {l['avant']} -> {l['apres']}" + (f" (comblés : {', '.join(l['combles'])})" if l["combles"] else "")
                  + (f" (nouveaux : {', '.join(l['nouveaux'])})" if l["nouveaux"] else ""))
        print(f"   Total : {sum(l['avant'] for l in comp)} -> {sum(l['apres'] for l in comp)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
