"""Lot V17 : taux réel US recalculé avec l'inflation sous-jacente la plus récente (code pur, aucun LLM).

taux réel = taux effectif des fed funds du dernier jour connu (DFF) − inflation sous-jacente sur un an la plus récente.
Candidats pour l'inflation : FRED (CPILFESL, glissement sur 12 mois calculé ici), ForexFactory (« Core CPI y/y » publié),
BLS (variation sur un an calculée à partir de l'indice). Choix : core.sources_officielles.choisir (la plus récente,
puis l'institut officiel, FRED, l'agrégateur, ForexFactory). Si le BLS a publié un mois plus récent dont la variation
sur un an n'est pas calculable (indice d'octobre 2025 jamais publié : interruption de collecte), la raison est dite.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from core import sources_officielles as so

MOIS_FR = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
CHEMIN_BLS = Path(__file__).resolve().parents[1] / "data" / "cache" / "bls_emploi.json"


def mois_fr(periode: str) -> str:
    return f"{MOIS_FR[int(periode[5:7]) - 1]} {periode[:4]}"


def _glissement(points: list[tuple[str, float]]) -> list[tuple[str, float]]:
    par_mois = {d[:7]: v for d, v in points}
    return [(d[:7], round((v / par_mois[f"{int(d[:4]) - 1:04d}-{d[5:7]}"] - 1) * 100, 2))
            for d, v in points if par_mois.get(f"{int(d[:4]) - 1:04d}-{d[5:7]}")]


def inflation_recente(historiques: dict, registre: dict, bls: dict | None) -> dict:
    """{valeur, periode, publie, source, origine, raison_choix, mois_plus_recent?, raison_mois_plus_recent?} ou {valeur: None, raison}."""
    candidats = []
    pts = [(str(d)[:10], float(v)) for d, v in (((historiques or {}).get("series") or {}).get("USD_core_indice") or {}).get("points") or []]
    g = _glissement(pts)
    if g:
        candidats.append({"valeur": g[-1][1], "periode": g[-1][0], "publie": None, "origine": "fred",
                          "source": "FRED (CPILFESL, glissement sur 12 mois calculé en Python)"})
    a = (((registre or {}).get("cases") or {}).get("USD|cpi_core") or {}).get("actuel") or {}
    if a.get("valeur_num") is not None and not a.get("origine"):
        candidats.append({"valeur": float(a["valeur_num"]), "periode": None, "publie": a.get("date_pub"),
                          "origine": "forexfactory", "source": "ForexFactory (Core CPI y/y, réel publié)"})
    prix = ((bls or {}).get("prix") or {}).get("cpi") or {}
    core_aa = prix.get("core_annuel") or {}
    if core_aa.get("valeur") is not None and prix.get("mois"):
        candidats.append({"valeur": float(core_aa["valeur"]), "periode": prix["mois"], "publie": None, "origine": "officielle",
                          "source": "Bureau of Labor Statistics (CPI hors alimentation et énergie, sur un an)"})
    retenu = so.choisir(candidats)
    if retenu is None:
        return {"valeur": None, "raison": "aucune inflation sous-jacente US sur un an disponible"}
    if retenu.get("periode") is None and retenu.get("publie"):
        # ForexFactory seul : la période est le mois précédant la publication
        jour = date.fromisoformat(str(retenu["publie"])[:10])
        retenu["periode"] = f"{jour.year if jour.month > 1 else jour.year - 1:04d}-{(jour.month - 2) % 12 + 1:02d}"
    if not retenu.get("publie") and a.get("date_pub") and g and retenu.get("periode") == g[-1][0]:
        retenu["publie"] = a.get("date_pub")   # même publication : date du réel ForexFactory
    mois_bls = prix.get("mois")
    if mois_bls and mois_bls > str(retenu.get("periode") or "") and core_aa.get("valeur") is None:
        mm = (prix.get("composantes") or {}).get("core")
        retenu["mois_plus_recent"] = mois_bls
        retenu["raison_mois_plus_recent"] = (
            f"{mois_fr(mois_bls)} publié par le BLS" + (f" ({mm:+.1f} % sur un mois)".replace(".", ",") if mm is not None else "")
            + ", mais variation sur un an non calculable : "
            + str(core_aa.get("raison") or "indice de référence manquant").replace("variation annuelle non calculable : ", ""))
    return retenu


def taux_reel_actuel(historiques: dict, registre: dict, bls: dict | None = None) -> dict:
    """Cellule du taux réel du jour : {valeur, unite, date, source, inflation: {...}, note}."""
    if bls is None:
        try:
            bls = json.loads(CHEMIN_BLS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            bls = None
    dff = [(str(d)[:10], float(v)) for d, v in (((historiques or {}).get("series") or {}).get("USD_taux_effectif") or {}).get("points") or []]
    inf = inflation_recente(historiques, registre, bls)
    if not dff or inf.get("valeur") is None:
        return {"valeur": None, "raison": inf.get("raison") or "taux effectif des fed funds indisponible"}
    d_dff, v_dff = dff[-1]
    note = (f"taux effectif du {so.jj_mm_aaaa(d_dff)} ({str(v_dff).replace('.', ',')} %) − inflation sous-jacente de "
            f"{mois_fr(inf['periode'])} ({str(inf['valeur']).replace('.', ',')} %"
            + (f", publiée le {so.jj_mm_aaaa(str(inf['publie'])[:10])}" if inf.get("publie") else "") + ")")
    if inf.get("raison_mois_plus_recent"):
        note += f" ; {inf['raison_mois_plus_recent']}"
    return {"valeur": round(v_dff - inf["valeur"], 2), "unite": "%", "date": d_dff,
            "source": f"calcul : FRED (DFF) − {inf['source']}",
            "inflation": {k: inf.get(k) for k in ("valeur", "periode", "publie", "source", "raison_choix",
                                                  "mois_plus_recent", "raison_mois_plus_recent")},
            "note": note}
