"""Lot V18 : réels de l'agenda pris à la source officielle, quelques minutes après l'heure de publication.

Publications d'impact fort et moyen dont l'heure est passée depuis au moins DELAI_MIN minutes (et au plus 36 h) et pour
lesquelles une API gratuite existe : BLS (API v1 sans clé), BEA via FRED (le PIB américain, repris le jour même ; l'API de
la BEA exige une clé), ONS, Statistique Canada, Eurostat, ABS. Stats NZ exige une clé : non couvert (dit). ForexFactory
reste le secours. Le réel s'affiche dans la colonne existante ; sa source va dans l'infobulle existante (ecart.texte) et
dans « Sources et liens » (publie_releve). Une valeur officielle n'est retenue que si elle porte sur la période publiée ce
jour-là (date de publication de l'institut, sinon période attendue). Une lecture par publication (mémoire du jour).
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

DELAI_MIN = 3
ESSAIS_MAX = 6   # par publication (API v1 du BLS : 25 requêtes par jour sans clé)
ESSAIS_MAX_AUTRES = 24   # lot V19 : FRED reprend parfois la valeur 1 à 2 h après l'heure officielle (runs toutes les 15 min)
FENETRE_H = 36
MEMOIRE = Path("data") / "cache" / "reels_officiels.json"   # committé (data/cache) : GitHub Actions est sans état
RETENTION_J = 45   # lot V19 : réels gardés 45 jours et réappliqués à chaque reconstruction de l'agenda
UA = {"User-Agent": "agents-forex/1.0 (rapport FX personnel; reels officiels)", "Accept": "*/*"}

# (devise, ebase ForexFactory) -> source officielle. mode : aa (sur un an, %), mm (sur un mois, %), niveau (%), diff_k (variation, milliers)
SERIES = {
    # lot V19 : api.bls.gov interdit tout robot (robots.txt « Disallow: / ») : séries du BLS reprises par FRED (même série,
    # millésime du jour de publication, ALFRED)
    ("USD", 884): {"api": "fred", "serie": "CPIAUCNS", "mode": "aa", "libelle": "BLS via FRED (CPI, CPIAUCNS, sur un an)"},
    ("USD", 933): {"api": "fred", "serie": "CPILFENS", "mode": "aa", "libelle": "BLS via FRED (CPI hors alimentation et énergie, CPILFENS, sur un an)"},
    ("USD", 78): {"api": "fred", "serie": "CPIAUCSL", "mode": "mm", "libelle": "BLS via FRED (CPI, CPIAUCSL, sur un mois)"},
    ("USD", 79): {"api": "fred", "serie": "CPILFESL", "mode": "mm", "libelle": "BLS via FRED (CPI hors alimentation et énergie, CPILFESL, sur un mois)"},
    ("USD", 56): {"api": "fred", "serie": "UNRATE", "mode": "niveau", "libelle": "BLS via FRED (taux de chômage, UNRATE)"},
    ("USD", 66): {"api": "fred", "serie": "PAYEMS", "mode": "diff_k", "libelle": "BLS via FRED (emplois non agricoles, PAYEMS)"},
    ("USD", 2): {"api": "fred", "serie": "A191RL1Q225SBEA", "mode": "niveau", "trimestriel": True, "libelle": "BEA via FRED (PIB, A191RL1Q225SBEA, annualisé)", "repli": {"serie": "GDPC1", "mode": "taa", "libelle": "BEA via FRED (PIB réel GDPC1, variation trimestrielle annualisée calculée en Python, même définition que A191RL1Q225SBEA)"}},
    ("USD", 27): {"api": "fred", "serie": "A191RL1Q225SBEA", "mode": "niveau", "trimestriel": True, "libelle": "BEA via FRED (PIB, A191RL1Q225SBEA, annualisé)", "repli": {"serie": "GDPC1", "mode": "taa", "libelle": "BEA via FRED (PIB réel GDPC1, variation trimestrielle annualisée calculée en Python, même définition que A191RL1Q225SBEA)"}},
    ("USD", 28): {"api": "fred", "serie": "A191RL1Q225SBEA", "mode": "niveau", "trimestriel": True, "libelle": "BEA via FRED (PIB, A191RL1Q225SBEA, annualisé)", "repli": {"serie": "GDPC1", "mode": "taa", "libelle": "BEA via FRED (PIB réel GDPC1, variation trimestrielle annualisée calculée en Python, même définition que A191RL1Q225SBEA)"}},
    # lot V19 : PCE sous-jacent (sur un mois, à partir de l'indice) et indice des prix du PIB (annualisé)
    ("USD", 85): {"api": "fred", "serie": "PCEPILFE", "mode": "mm", "libelle": "BEA via FRED (PCE hors alimentation et énergie, PCEPILFE, sur un mois)"},
    ("USD", 46): {"api": "fred", "serie": "A191RI1Q225SBEA", "mode": "niveau", "trimestriel": True, "libelle": "BEA via FRED (indice des prix du PIB, A191RI1Q225SBEA, annualisé)"},
    ("GBP", 82): {"api": "officielle", "cle": "GBP|cpi"},
    ("GBP", 83): {"api": "officielle", "cle": "GBP|cpi_core"},
    ("GBP", 58): {"api": "officielle", "cle": "GBP|chomage"},
    ("GBP", 33): {"api": "officielle", "cle": "GBP|pib"},
    ("GBP", 35): {"api": "officielle", "cle": "GBP|pib"},
    ("CAD", 80): {"api": "officielle", "cle": "CAD|cpi"},
    ("CAD", 57): {"api": "officielle", "cle": "CAD|chomage"},
    ("CAD", 29): {"api": "officielle", "cle": "CAD|pib"},
    ("EUR", 166): {"api": "officielle", "cle": "EUR|cpi"},
    ("EUR", 59): {"api": "officielle", "cle": "EUR|chomage"},
    ("EUR", 42): {"api": "officielle", "cle": "EUR|pib"},
    ("AUD", 64): {"api": "abs", "requete": "ABS,LF,1.0.0/M13.3.1599.20.AUS.M", "mode": "niveau", "libelle": "ABS (enquête sur la population active, taux de chômage)"},
    # lot V19 (2.3) : autres publications fortes et moyennes, instituts gratuits, même définition que ForexFactory
    ("USD", 159): {"api": "fred", "serie": "CES0500000003", "mode": "mm", "libelle": "BLS via FRED (salaire horaire moyen, secteur privé, CES0500000003, sur un mois)"},
    ("USD", 86): {"api": "fred", "serie": "PPIFIS", "mode": "mm", "libelle": "BLS via FRED (PPI demande finale, PPIFIS, sur un mois)"},
    ("USD", 87): {"api": "fred", "serie": "PPIFES", "mode": "mm", "libelle": "BLS via FRED (PPI demande finale hors alimentation et énergie, PPIFES, sur un mois)"},
    ("USD", 102): {"api": "fred", "serie": "RSAFS", "mode": "mm", "libelle": "Census via FRED (ventes au détail, RSAFS, sur un mois)"},
    ("USD", 112): {"api": "fred", "serie": "RSFSXMV", "mode": "mm", "libelle": "Census via FRED (ventes au détail hors automobiles, RSFSXMV, sur un mois)"},
    ("USD", 11): {"api": "fred", "serie": "ICSA", "mode": "k", "periode": "aucune", "libelle": "Département du Travail via FRED (inscriptions au chômage, ICSA)"},
    ("USD", 325): {"api": "fred", "serie": "GACDFSA066MSFRBPHI", "mode": "indice", "periode": "courant",
                   "libelle": "Fed de Philadelphie via FRED (activité manufacturière, GACDFSA066MSFRBPHI)"},
    ("GBP", 180): {"api": "ons", "chemin": "employmentandlabourmarket/peopleinwork/earningsandworkinghours/timeseries/kac3/lms", "mode": "niveau",
                   "libelle": "ONS (rémunération totale, moyenne sur 3 mois sur un an, KAC3)"},
    ("GBP", 804): {"api": "ons", "chemin": "economy/grossdomesticproductgdp/timeseries/ecy2/mgdp", "mode": "mm",
                   "libelle": "ONS (PIB mensuel, indice ECY2, sur un mois)"},
    ("GBP", 105): {"api": "ons", "chemin": "businessindustryandtrade/retailindustry/timeseries/j5ek/drsi", "mode": "mm",
                   "libelle": "ONS (ventes au détail en volume, carburant compris, J5EK, sur un mois)"},
    ("CAD", 67): {"api": "statcan", "vecteur": 2062811, "mode": "diff_k1", "libelle": "Statistique Canada (emploi, EPA, v2062811)"},
    ("CAD", 659): {"api": "statcan", "vecteur": 108785714, "mode": "niveau", "libelle": "Statistique Canada (IPC-médian sur un an, v108785714)"},
    ("CAD", 657): {"api": "statcan", "vecteur": 108785715, "mode": "niveau", "libelle": "Statistique Canada (IPC-tronqué sur un an, v108785715)"},
    ("AUD", 73): {"api": "abs", "requete": "ABS,LF,1.0.0/M3.3.1599.20.AUS.M", "mode": "diff_k1", "libelle": "ABS (personnes en emploi, M3, variation sur un mois)"},
}
# lot V19 (2.3) : publications fortes et moyennes sans source gratuite ou de définition incertaine : « n/d » avec la raison
NON_MESURABLES = {
    ("USD", 253): "indice privé (ISM) : pas de source gratuite", ("USD", 53): "indice privé (Université du Michigan) : pas de source gratuite le jour même",
    ("USD", 54): "indice privé (Université du Michigan) : pas de source gratuite le jour même", ("USD", 236): "indice privé (Université du Michigan)",
    ("USD", 238): "indice privé (Université du Michigan)", ("USD", 208): "indice privé (Conference Board) : pas de source gratuite",
    ("EUR", 266): "PMI privé (S&P Global / HCOB)", ("EUR", 267): "PMI privé (S&P Global / HCOB)", ("EUR", 268): "PMI privé (S&P Global / HCOB)",
    ("EUR", 269): "PMI privé (S&P Global / HCOB)", ("GBP", 836): "PMI privé (S&P Global)", ("GBP", 837): "PMI privé (S&P Global)",
    ("NZD", 30): "Stats NZ exige une clé d'API", ("JPY", 174): "e-Stat exige une clé d'API",
    ("CAD", 664): "IPC-commun : série officielle sans valeur (v108785713)", ("CAD", 103): "ventes au détail : série Statistique Canada non retrouvée",
    ("CAD", 104): "ventes au détail : série Statistique Canada non retrouvée",
    ("GBP", 342): "emprunt net du secteur public : convention de signe de la série ONS (J5II) non vérifiée",
}
NON_COUVERTS = {"NZD": "Stats NZ exige une clé d'API", "JPY": "e-Stat exige une clé d'API", "CHF": "pas d'API simple de l'OFS",
                "CNY": "pas d'API officielle du NBS"}


def _mois_avant(d: date, n: int = 1) -> str:
    m = d.month - n
    a = d.year + (m - 1) // 12
    return f"{a:04d}-{(m - 1) % 12 + 1:02d}"


def periode_attendue(e_date: date, trimestriel: bool = False, regle: str | None = None) -> str | None:
    """Période publiée un jour donné : le mois précédent (mensuel) ; le trimestre précédent (trimestriel) ; le mois en cours
    (enquêtes régionales de la Fed) ; aucune (hebdomadaire : la date de publication de l'institut suffit)."""
    if regle == "aucune":
        return None
    if regle == "courant":
        return e_date.strftime("%Y-%m")
    if trimestriel:
        t = (e_date.month - 1) // 3   # trimestre courant 0..3 -> précédent
        a, q = (e_date.year, t) if t else (e_date.year - 1, 4)
        return f"{a}-Q{q}"
    return _mois_avant(e_date)


def formater(valeur: float, mode: str) -> str:
    """Même forme que ForexFactory : « 3.7% », « 165K », « 19.2K », « 12.3 »."""
    if mode == "diff_k":
        return f"{round(valeur):d}K"
    if mode == "diff_k1":
        return f"{valeur:.1f}K"
    if mode == "k":
        return f"{round(valeur / 1000):d}K"
    if mode == "indice":
        return f"{valeur:.1f}"
    return f"{valeur:.1f}%"


def lire_ons(rep: dict, mode: str = "niveau") -> dict | None:
    """Série ONS (JSON /data) -> {valeur, periode, publie_le} ; mode « mm » : variation sur un mois d'un indice."""
    pts = (rep or {}).get("months") or (rep or {}).get("quarters") or []
    pts = [p for p in pts if p.get("value") not in (None, "")]
    if not pts:
        return None
    from agents.collecte_officielles import MOIS, _date_londres
    p = pts[-1]
    v = float(p["value"])
    if mode == "mm":
        if len(pts) < 2:
            return None
        v = round((v / float(pts[-2]["value"]) - 1) * 100, 1)
    periode = f"{p['year']}-{MOIS[p['month'][:3].upper()]:02d}" if p.get("month") else f"{p['year']}-{p.get('quarter')}"
    return {"valeur": v, "periode": periode, "publie_le": _date_londres(((rep or {}).get("description") or {}).get("releaseDate"))}


def lire_statcan(rep: list, mode: str = "niveau") -> dict | None:
    pts = [p for p in ((rep or [{}])[0].get("object") or {}).get("vectorDataPoint") or [] if p.get("value") is not None]
    if not pts:
        return None
    d = pts[-1]
    v = float(d["value"])
    if mode in ("diff_k1", "diff_k", "mm"):
        if len(pts) < 2:
            return None
        v = round(v - float(pts[-2]["value"]), 1) if mode != "mm" else round((v / float(pts[-2]["value"]) - 1) * 100, 1)
    return {"valeur": v, "periode": d["refPer"][:7], "publie_le": str(d.get("releaseTime") or "")[:10] or None}


# ------------------------------------------------------------------ lecteurs (réponses déjà décodées : testés sans réseau)
def lire_bls(reponse: dict, serie: str, mode: str) -> dict | None:
    """Réponse JSON de l'API v1 du BLS -> {valeur, periode} du dernier mois publié."""
    for s in ((reponse or {}).get("Results") or {}).get("series") or []:
        if s.get("seriesID") != serie:
            continue
        pts = sorted(((f"{x['year']}-{x['period'][1:]}", float(x["value"])) for x in s.get("data") or []
                      if str(x.get("period", "")).startswith("M") and x.get("period") != "M13" and x.get("value") not in ("-", "")))
        if not pts:
            return None
        per, v = pts[-1]
        par = dict(pts)
        if mode == "niveau":
            return {"valeur": v, "periode": per}
        a, m = int(per[:4]), int(per[5:7])
        prec = par.get(f"{a - 1:04d}-{m:02d}") if mode == "aa" else par.get(_mois_avant(date(a, m, 1)))
        if prec is None:
            return None
        return {"valeur": round((v / prec - 1) * 100, 1) if mode in ("aa", "mm") else round(v - prec, 0), "periode": per}
    return None


def lire_fred(reponse: dict, mode: str = "niveau", trimestriel: bool = True, vintages: list[str] | None = None,
              e_date: str | None = None) -> dict | None:
    """Observations FRED -> {valeur, periode, publie_le}. publie_le = premier millésime FRED créé à partir du jour de la
    publication (series/vintagedates) : sans lui, la valeur peut être l'estimation précédente (realtime_start de la réponse
    vaut toujours le jour de la requête). mode « mm » : variation sur un mois d'un indice."""
    obs = sorted((o for o in (reponse or {}).get("observations") or [] if o.get("value") not in (".", None)), key=lambda x: x["date"])
    if not obs:
        return None
    o = obs[-1]
    v = float(o["value"])
    if mode in ("mm", "diff_k"):
        if len(obs) < 2:
            return None
        v = round((v / float(obs[-2]["value"]) - 1) * 100, 1) if mode == "mm" else round(v - float(obs[-2]["value"]), 0)
    elif mode == "taa":   # variation trimestrielle annualisée depuis les niveaux (définition du BEA)
        if len(obs) < 2:
            return None
        def bornes(txt):   # niveau publié arrondi à sa dernière décimale : intervalle de la vraie valeur
            demi = 0.5 * 10 ** -(len(txt.split(".")[1]) if "." in txt else 0)
            return float(txt) - demi, float(txt) + demi
        (c0, c1), (p0, p1) = bornes(o["value"]), bornes(obs[-2]["value"])
        bas, haut = (((c0 / p1) ** 4 - 1) * 100), (((c1 / p0) ** 4 - 1) * 100)
        if round(bas, 1) != round(haut, 1):   # l'arrondi au dixième dépend de décimales non publiées : pas de chiffre douteux
            return None
        v = round(((v / float(obs[-2]["value"])) ** 4 - 1) * 100, 1)
    elif mode == "aa":
        an = {x["date"]: float(x["value"]) for x in obs}.get(f"{int(o['date'][:4]) - 1:04d}{o['date'][4:]}")
        if an is None:
            return None
        v = round((v / an - 1) * 100, 1)
    mois = int(o["date"][5:7])
    periode = f"{o['date'][:4]}-Q{(mois - 1) // 3 + 1}" if trimestriel else o["date"][:7]
    publie = next((d for d in sorted(vintages or []) if not e_date or d >= e_date), None)
    return {"valeur": v, "periode": periode, "publie_le": publie, "verifier_periode": True}


def lire_abs_csv(texte: str, mode: str = "niveau") -> dict | None:
    from core.sources_officielles import lire_ocde_csv   # même format SDMX CSV (REF_AREA, FREQ, TIME_PERIOD, OBS_VALUE)
    import csv
    import io
    lignes = [l for l in csv.DictReader(io.StringIO(texte.lstrip("﻿"))) if l.get("OBS_VALUE")]
    if not lignes:
        return None
    lignes = sorted(lignes, key=lambda x: x["TIME_PERIOD"])
    l = lignes[-1]
    if mode in ("diff_k1", "diff_k"):
        if len(lignes) < 2:
            return None
        return {"valeur": round(float(l["OBS_VALUE"]) - float(lignes[-2]["OBS_VALUE"]), 1), "periode": l["TIME_PERIOD"]}
    return {"valeur": round(float(l["OBS_VALUE"]), 1), "periode": l["TIME_PERIOD"]}


# ------------------------------------------------------------------ décision
def candidates(agenda: dict, maintenant: datetime, faits: dict, essais: dict | None = None) -> list[dict]:
    """Publications fortes et moyennes passées depuis DELAI_MIN minutes (au plus FENETRE_H heures), couvertes par une API,
    pas encore lues pour ce réel."""
    sortie = []
    for j in agenda.get("jours") or []:
        for e in j.get("evenements") or []:
            if str(e.get("impact")).lower() not in ("fort", "moyen", "high", "medium") or not e.get("iso_utc"):
                continue
            t = datetime.fromisoformat(str(e["iso_utc"]).replace("Z", "+00:00"))
            if not (timedelta(minutes=DELAI_MIN) <= maintenant - t <= timedelta(hours=FENETRE_H)):
                continue
            spec = SERIES.get((e.get("devise"), e.get("ff_ebase")))
            plafond = ESSAIS_MAX if spec and spec.get("api") == "bls" else ESSAIS_MAX_AUTRES
            if not spec or str(e.get("ff_id")) in faits or (essais or {}).get(str(e.get("ff_id")), 0) >= plafond:
                continue
            sortie.append({"evenement": e, "spec": spec, "heure": t})
    return sortie


def decisions(agenda: dict, etats: dict, maintenant: datetime) -> list[tuple[dict, str, str]]:
    """Lot V19 (2.2) : décisions de taux passées sans réel -> (événement, valeur au format ForexFactory, source), si la
    source officielle a lu la réunion de ce jour-là. BCE : refinancement pour « Main Refinancing Rate », dépôt pour
    « Deposit Facility Rate » ; Fed : borne haute (comme ForexFactory)."""
    from core import agenda as ag
    sortie = []
    for j in agenda.get("jours") or []:
        for e in j.get("evenements") or []:
            nom = str(e.get("evenement_en") or "")
            if e.get("publie") or e.get("type") != "Réunion BC" or not ag.DECISION.search(nom) or "vote" in nom.lower() or not e.get("iso_utc"):
                continue
            if maintenant - datetime.fromisoformat(str(e["iso_utc"]).replace("Z", "+00:00")) < timedelta(minutes=DELAI_MIN):
                continue
            t = etats.get(e.get("devise")) or {}
            if t.get("statut") != "a_jour" or t.get("date_decision") != e.get("date_paris"):
                continue
            v, source = t.get("dernier_lu"), t.get("source")
            if e.get("devise") == "EUR" and "refinancing" in nom.lower():
                s = t.get("secondaire") or {}
                change = (t.get("date_effet") or "") >= e["date_paris"]   # le dépôt a changé à cette réunion
                if s.get("valeur") is None or (change and (s.get("date_effet") or "") < e["date_paris"]):
                    continue   # refinancement pas encore mis à jour : jamais l'ancien taux comme décision du jour
                v, source = s["valeur"], s.get("source")
            if v is None:
                continue
            sortie.append((e, f"{v:.2f}%", source))
    return sortie


def valide(lecture: dict | None, e_date: date, spec: dict) -> tuple[bool, str]:
    """La valeur officielle porte-t-elle sur la publication du jour ?"""
    if not lecture:
        return False, "aucune valeur lue"
    if lecture.get("verifier_periode") and not lecture.get("publie_le"):
        return False, f"aucun millésime FRED depuis le {e_date.strftime('%d/%m')} (valeur du jour pas encore reprise)"
    if lecture.get("publie_le"):
        ok = str(lecture["publie_le"])[:10] >= e_date.isoformat()
        if ok and lecture.get("verifier_periode"):
            attendu = periode_attendue(e_date, bool(spec.get("trimestriel")), spec.get("periode"))
            if attendu and str(lecture.get("periode")) != attendu:
                return False, f"période {lecture.get('periode')} (attendue : {attendu})"
        return ok, "date de publication de l'institut" if ok else f"dernière publication de l'institut : {lecture['publie_le']}"
    attendu = periode_attendue(e_date, bool(spec.get("trimestriel")))
    ok = str(lecture.get("periode")) == attendu
    return ok, f"période {lecture.get('periode')}" + ("" if ok else f" (attendue : {attendu})")


def appliquer(e: dict, valeur: str, libelle: str, maintenant: datetime, cfg_tm: dict) -> None:
    """Réel officiel dans la colonne existante : publie (s'il manque), source dans l'infobulle et dans « Sources et liens »."""
    from core import agenda as ag
    ff = e.get("publie")
    if not ff:
        e["publie"] = valeur
        e["publie_releve"] = {"source": libelle, "le": maintenant.isoformat(timespec="minutes")}
        if e.get("consensus"):
            e["ecart"] = ag.ecart(valeur, e["consensus"], ag._indicateur(e, cfg_tm), cfg_tm, e.get("type"), None, e.get("devise"),
                                  e.get("evenement_en"), e.get("date_paris"))
    e["sources"] = list(dict.fromkeys((e.get("sources") or []) + [libelle]))
    note = (f"source : {libelle}" if not ff else
            f"confirmé par {libelle}" if ag.nombre(ff)[0] == ag.nombre(valeur)[0] else f"{libelle} : {valeur} (ForexFactory : {ff})")
    e["ecart"] = {**(e.get("ecart") or {}), "texte": ((e.get("ecart") or {}).get("texte", "") + " · " if (e.get("ecart") or {}).get("texte") else "") + note}


# ------------------------------------------------------------------ mémoire (réappliquée à chaque reconstruction)
def fiche(e: dict) -> dict:
    """Champs gardés avec chaque réel : consensus et précédent de l'époque (surprises, moteur 3), identifiants FF."""
    return {k: e.get(c) for k, c in (("consensus", "consensus"), ("precedent", "precedent"), ("ebase", "ff_ebase"), ("impact", "impact"),
                                     ("type", "type"), ("iso_utc", "iso_utc"), ("evenement", "evenement"), ("heure_paris", "heure_paris"))}


def evenements_registre(faits: dict) -> list[dict]:
    """Lot V19 (2.5) : réels officiels au format des événements ForexFactory du registre macro (surprises, moteur 3). Une
    valeur seulement révisée (pas la première publication) n'a pas de consensus : aucune surprise n'en est tirée."""
    sortie = []
    for ff_id, f in (faits or {}).items():
        if f.get("decision") or not f.get("iso_utc") or not f.get("valeur"):
            continue
        ts = int(datetime.fromisoformat(str(f["iso_utc"]).replace("Z", "+00:00")).timestamp())
        sortie.append({"devise": f.get("devise"), "nom": f.get("nom"), "ebase_id": f.get("ebase"), "dateline": ts, "reel": f["valeur"],
                       "prevision": None if f.get("revisee") else f.get("consensus"), "precedent": f.get("precedent"), "revision": None,
                       "impact": f.get("impact"), "source": f.get("source"), "revisee": bool(f.get("revisee"))})
    return sortie


def entrees_archive(faits: dict) -> list[dict]:
    """Lot V19 (2.5) : réels officiels au format de data/cache/publications_archive.json."""
    return [{"date": f.get("date"), "heure_paris": f.get("heure_paris"), "iso_utc": f.get("iso_utc"), "devise": f.get("devise"),
             "evenement": f.get("evenement"), "evenement_en": f.get("nom"), "type": f.get("type") or ("Réunion BC" if f.get("decision") else "Chiffre"),
             "impact": f.get("impact"), "reel": f.get("valeur"), "consensus": None if f.get("revisee") else f.get("consensus"),
             "precedent": f.get("precedent"), "statut": "révisé" if f.get("revisee") else None, "source": f.get("source")}
            for f in (faits or {}).values() if f.get("date") and f.get("valeur")]
def lire_memoire(racine: str | Path) -> dict:
    try:
        return json.loads((Path(racine) / MEMOIRE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def reappliquer(agenda: dict, faits: dict, cfg_tm: dict) -> int:
    """Lot V19 : l'agenda est reconstruit à chaque run depuis les caches ForexFactory ; les réels officiels déjà lus
    (mémoire du dépôt) y sont remis, avec leur source et leur heure de relevé d'origine. -> nombre de réels remis."""
    n = 0
    for j in agenda.get("jours") or []:
        for e in j.get("evenements") or []:
            f = faits.get(str(e.get("ff_id")))
            if not f or e.get("publie") or f.get("date") not in (None, e.get("date_paris")):
                continue
            appliquer(e, f["valeur"], f.get("source") or "source officielle", datetime.fromisoformat(f["le"]), cfg_tm)
            n += 1
    return n


def lire_spec(spec: dict, e: dict, config: dict, session, cache: dict) -> tuple[dict | None, str | None, str]:
    """Lecture d'une source officielle pour une publication -> (lecture, libellé, mode). Réseau ; lève en cas d'échec."""
    import os
    from core import sources_officielles as so
    lecture, libelle, mode = None, spec.get("libelle"), spec.get("mode", "niveau")
    if spec["api"] == "bls":
        if "bls" not in cache:
            ok, pourquoi = so.robots_autorise("https://api.bls.gov/publicAPI/v1/timeseries/data/", session, {})
            if not ok:
                raise so.SourceRefusee(pourquoi)
            series = sorted({s["serie"] for s in SERIES.values() if s.get("api") == "bls"})
            cache["bls"] = session.post("https://api.bls.gov/publicAPI/v1/timeseries/data/", json={"seriesid": series},
                                            headers={**UA, "Content-Type": "application/json"}, timeout=40).json()
        lecture = lire_bls(cache["bls"], spec["serie"], mode)
    elif spec["api"] == "fred":
        cle = os.environ.get("FRED_API_KEY", "").strip()
        if not cle:
            raise so.SourceRefusee("FRED_API_KEY absente")
        # millésime du jour de publication (ALFRED) : premier millésime FRED à partir de ce jour, valeurs telles qu'à ce jour-là
        def millesime(serie):
            vint = (session.get("https://api.stlouisfed.org/fred/series/vintagedates", timeout=30,
                                params={"series_id": serie, "api_key": cle, "file_type": "json",
                                        "realtime_start": e["date_paris"]}).json() or {}).get("vintage_dates") or []
            return next((d for d in sorted(vint) if d >= e["date_paris"]), None)
        serie = spec["serie"]
        v0 = millesime(serie)
        if v0 is None and spec.get("repli"):   # lot V19 : même définition calculée depuis une série déjà mise à jour
            r = spec["repli"]
            v0 = millesime(r["serie"])
            if v0 is not None:
                serie, mode, libelle = r["serie"], r["mode"], r["libelle"]
        if v0 is None:
            return {"valeur": 0.0, "periode": None, "publie_le": None, "verifier_periode": True}, libelle, mode
        rep = session.get("https://api.stlouisfed.org/fred/series/observations", timeout=30,
                          params={"series_id": serie, "api_key": cle, "file_type": "json", "sort_order": "desc", "limit": 14,
                                  "realtime_start": v0, "realtime_end": v0})
        lecture = lire_fred(rep.json(), mode, bool(spec.get("trimestriel")), [v0], e["date_paris"])
    elif spec["api"] == "abs":
        url = f"https://data.api.abs.gov.au/rest/data/{spec['requete']}"
        ok, pourquoi = so.robots_autorise(url, session, {})
        if not ok:
            raise so.SourceRefusee(pourquoi)
        rep = session.get(url, params={"lastNObservations": 2}, timeout=40,
                          headers={**UA, "Accept": "application/vnd.sdmx.data+csv"})
        lecture = lire_abs_csv(rep.content.decode("utf-8", "replace"), mode)
    elif spec["api"] == "ons":
        url = f"https://www.ons.gov.uk/{spec['chemin']}/data"
        ok, pourquoi = so.robots_autorise(url, session, {})
        if not ok:
            raise so.SourceRefusee(pourquoi)
        lecture = lire_ons(session.get(url, headers=UA, timeout=40).json(), mode)
    elif spec["api"] == "statcan":
        url = "https://www150.statcan.gc.ca/t1/wds/rest/getDataFromVectorsAndLatestNPeriods"
        ok, pourquoi = so.robots_autorise(url, session, {})
        if not ok:
            raise so.SourceRefusee(pourquoi)
        lecture = lire_statcan(session.post(url, json=[{"vectorId": int(spec["vecteur"]), "latestN": 2}], headers=UA, timeout=40).json(), mode)
    else:   # instituts déjà lus par agents/collecte_officielles (ONS, Statistique Canada, Eurostat), lecture fraîche
        if "off" not in cache:
            from agents import collecte_officielles
            cache["off"] = collecte_officielles.collecter(config, session)
        v = (cache["off"].get("valeurs") or {}).get(spec["cle"])
        lecture = {"valeur": v["valeur"], "periode": v.get("periode"), "publie_le": v.get("publie_le")} if v else None
        libelle, mode = (v or {}).get("source"), "niveau"
    return lecture, libelle, mode


# ------------------------------------------------------------------ suivi : part des réels affichés (lot V19, partie 4)
DELAI_SUIVI_H = 3
JOURS_OUVRES_SUIVI = 5


def raison_sans_source(devise: str | None, ebase) -> str | None:
    """Raison pour laquelle une publication n'a pas de source officielle gratuite, sinon None (couverte)."""
    if (devise, ebase) in SERIES:
        return None
    return NON_MESURABLES.get((devise, ebase)) or NON_COUVERTS.get(devise) or "pas de source officielle gratuite dans la table"


def suivre(suivi: dict, agenda: dict, faits: dict, maintenant: datetime) -> dict:
    """Publications chiffrées fortes et moyennes sorties depuis plus de 3 h : réel affiché ou non, couverte ou non."""
    for j in agenda.get("jours") or []:
        for e in j.get("evenements") or []:
            if e.get("type") != "Chiffre" or e.get("impact") not in ("fort", "moyen") or not e.get("ff_id") or not e.get("iso_utc"):
                continue
            if not (e.get("consensus") or e.get("precedent")):
                continue
            t = datetime.fromisoformat(str(e["iso_utc"]).replace("Z", "+00:00"))
            if maintenant - t < timedelta(hours=DELAI_SUIVI_H):
                continue
            k = str(e["ff_id"])
            suivi[k] = {"date": e.get("date_paris"), "iso_utc": e["iso_utc"], "devise": e.get("devise"), "nom": e.get("evenement_en"),
                        "evenement": e.get("evenement"), "impact": e.get("impact"),
                        "affiche": bool(e.get("publie") or k in faits or (suivi.get(k) or {}).get("affiche")),
                        "sans_source": raison_sans_source(e.get("devise"), e.get("ff_ebase"))}
    limite = (maintenant - timedelta(days=RETENTION_J)).date().isoformat()
    return {k: v for k, v in suivi.items() if str(v.get("date")) >= limite}


def raisons_non_lus(agenda: dict, essais: dict | None, maintenant: datetime) -> None:
    """Lot V19 (partie 3) : publication chiffrée passée sans réel : « non lu », avec la raison (survol), et non « en attente ».
    V19.1 (27/12) : rien pour une ligne sans chiffre (compte rendu, rapport : ni consensus ni précédent) ; une publication
    faible n'est jamais lue à la source (fortes et moyennes seulement) : la raison le dit au lieu de « prochain run »."""
    for j in agenda.get("jours") or []:
        for e in j.get("evenements") or []:
            if e.get("type") != "Chiffre" or e.get("publie") or not e.get("iso_utc") \
                    or not (e.get("consensus") or e.get("precedent")):
                e.pop("raison_reel", None)
                continue
            t = datetime.fromisoformat(str(e["iso_utc"]).replace("Z", "+00:00"))
            if t > maintenant:
                e.pop("raison_reel", None)
                continue
            spec = SERIES.get((e.get("devise"), e.get("ff_ebase")))
            if spec and str(e.get("impact")).lower() in ("faible", "low"):
                e["raison_reel"] = "publication d'impact faible : le site ne lit à la source que les publications fortes et moyennes"
            elif spec:
                x = (essais or {}).get(str(e.get("ff_id")))
                n = int((x.get("n") if isinstance(x, dict) else x) or 0)
                nom_source = spec.get("libelle") or f"source officielle ({spec.get('cle') or spec.get('api')})"
                e["raison_reel"] = (f"{nom_source} : réel pas encore publié à la source"
                                    + (f" ({n} lecture{'s' if n > 1 else ''} sans la valeur du jour)" if n else " (lecture au prochain run)"))
            else:
                e["raison_reel"] = raison_sans_source(e.get("devise"), e.get("ff_ebase")) if e.get("ff_ebase") is not None \
                    else "pas de source officielle gratuite reliée à cette publication"


def jours_ouvres(fin: date, n: int) -> list[str]:
    sortie, d = [], fin
    while len(sortie) < n:
        if d.weekday() < 5:
            sortie.append(d.isoformat())
        d -= timedelta(days=1)
    return sortie


def indicateur_reels(suivi: dict, maintenant: datetime) -> dict:
    """Part des publications fortes et moyennes des 5 derniers jours ouvrés, sorties depuis plus de 3 h, dont le réel est
    affiché ; vert ≥ 80 %, orange 50-79 %, rouge en dessous. Les mesures sans source gratuite sont comptées à part."""
    jours = set(jours_ouvres(maintenant.date(), JOURS_OUVRES_SUIVI))
    dans = [v for v in (suivi or {}).values() if v.get("date") in jours]
    couvertes = [v for v in dans if not v.get("sans_source")]
    sans = [v for v in dans if v.get("sans_source")]
    affiches = [v for v in couvertes if v.get("affiche")]
    part = round(100 * len(affiches) / len(couvertes)) if couvertes else None
    etat = "nd" if part is None else "vert" if part >= 80 else "orange" if part >= 50 else "rouge"
    fmt = lambda v: f"{v['date'][8:10]}/{v['date'][5:7]} {v['devise']} {v.get('evenement') or v.get('nom')}"   # noqa: E731
    return {"part": part, "etat": etat, "couvertes": len(couvertes), "affichees": len(affiches),
            "jours": sorted(jours), "manquantes": [fmt(v) for v in couvertes if not v.get("affiche")],
            "sans_source": [f"{fmt(v)} : {v['sans_source']}" for v in sans],
            "texte": (f"Réels : {len(affiches)} sur {len(couvertes)} publications fortes et moyennes couvertes ({part} %) sur les "
                      f"5 derniers jours ouvrés ; {len(sans)} sans source gratuite, comptées à part") if part is not None
                     else f"Réels : aucune publication couverte sur les 5 derniers jours ouvrés ; {len(sans)} sans source gratuite"}


def completer(agenda: dict, racine: str | Path, config: dict, maintenant: datetime | None = None, session=None) -> dict:
    """Lot V19 : réels officiels dans un agenda déjà calculé (dictionnaire) : mémoire réappliquée, puis lectures dues.
    Appelé par agenda.ecrire (tous les modes qui publient l'agenda) et par rafraichir (run léger, lecture). -> bilan."""
    import os
    import requests
    from core import sources_officielles as so
    session = session or requests
    maintenant = maintenant or datetime.now(timezone.utc)
    racine = Path(racine)
    mem_chemin = racine / MEMOIRE
    memoire = lire_memoire(racine)
    limite = (maintenant - timedelta(days=RETENTION_J)).isoformat()
    faits = {k: v for k, v in (memoire.get("faits") or {}).items() if str(v.get("le")) >= limite}
    essais = {k: n for k, n in (memoire.get("essais") or {}).items() if k not in faits}
    cfg_tm = config.get("tableau_macro") or {}
    remis = reappliquer(agenda, faits, cfg_tm)
    cands = candidates(agenda, maintenant, faits, essais)
    bilan = {"dus": len(cands), "remis": remis, "appliques": [], "attente": [], "erreurs": []}
    try:   # lot V19 (2.2) : décisions de taux lues à la source officielle de chaque banque (cache, sans réseau ici)
        from core import taux_officiels
        etats = taux_officiels.etats_publies(taux_officiels.lire(racine), config, maintenant)
        for e, valeur, libelle in decisions(agenda, etats, maintenant):
            appliquer(e, valeur, libelle, maintenant, cfg_tm)
            faits[str(e.get("ff_id"))] = {"le": maintenant.isoformat(timespec="minutes"), "valeur": valeur, "source": libelle,
                                          "date": e.get("date_paris"), "devise": e.get("devise"), "nom": e.get("evenement_en"),
                                          **fiche(e), "heure_officielle": e.get("iso_utc"), "decision": True}
            bilan["appliques"].append(f"{e['devise']} {e.get('evenement_en')} : {valeur} ({libelle})")
    except Exception as exc:  # noqa: BLE001
        bilan["erreurs"].append(f"décisions de taux : {str(exc)[:120]}")
    cache: dict = {}
    for c in cands:
        e, spec = c["evenement"], c["spec"]
        essais[str(e.get("ff_id"))] = essais.get(str(e.get("ff_id")), 0) + 1
        try:
            lecture, libelle, mode = lire_spec(spec, e, config, session, cache)
            ok, pourquoi = valide(lecture, date.fromisoformat(e["date_paris"]), spec)
            if not ok:
                bilan["attente"].append(f"{e['devise']} {e.get('evenement_en')} : {pourquoi}")
                continue
            valeur = formater(lecture["valeur"], mode)
            appliquer(e, valeur, libelle, maintenant, cfg_tm)
            faits[str(e.get("ff_id"))] = {"le": maintenant.isoformat(timespec="minutes"), "valeur": valeur, "source": libelle,
                                          "date": e.get("date_paris"), "devise": e.get("devise"), "nom": e.get("evenement_en"),
                                          **fiche(e),
                                          "heure_officielle": c["heure"].isoformat(timespec="minutes"),
                                          "delai_min": round((maintenant - c["heure"]).total_seconds() / 60)}
            bilan["appliques"].append(f"{e['devise']} {e.get('evenement_en')} : {valeur} ({libelle})")
        except Exception as exc:  # noqa: BLE001 — une source en échec : ForexFactory reste le secours
            bilan["erreurs"].append(f"{e.get('devise')} {e.get('evenement_en')} : {str(exc)[:120]}")
    try:   # annotations seulement : une erreur ici ne doit jamais empêcher d'enregistrer la mémoire
        raisons_non_lus(agenda, essais, maintenant)
    except Exception as exc:  # noqa: BLE001
        bilan["erreurs"].append(f"raisons « non lu » : {type(exc).__name__}: {exc}")
    try:
        suivi = suivre(dict(memoire.get("suivi") or {}), agenda, faits, maintenant)
    except Exception as exc:  # noqa: BLE001
        bilan["erreurs"].append(f"suivi des réels : {type(exc).__name__}: {exc}")
        suivi = memoire.get("suivi") or {}
    if cands or bilan["appliques"] or not mem_chemin.exists() or suivi != (memoire.get("suivi") or {}):
        mem_chemin.parent.mkdir(parents=True, exist_ok=True)
        mem_chemin.write_text(json.dumps({"faits": faits, "essais": essais, "suivi": suivi}, ensure_ascii=False, indent=1), encoding="utf-8")
    return bilan


def rafraichir(racine: str | Path, config: dict, maintenant: datetime | None = None, session=None) -> dict:
    """Lit les réels officiels dus et met à jour docs/data/agenda.json. -> bilan."""
    chemin_ag = Path(racine) / "docs" / "data" / "agenda.json"
    try:
        agenda = json.loads(chemin_ag.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"raison": "agenda.json absent"}
    bilan = completer(agenda, racine, config, maintenant, session)
    if bilan["appliques"] or bilan["remis"]:
        chemin_ag.write_text(json.dumps(agenda, ensure_ascii=False, indent=1), encoding="utf-8")
    return bilan


def dus(agenda: dict, racine: str | Path, maintenant: datetime | None = None) -> int:
    """Lot V19 (décideur) : nombre de réels officiels à lire maintenant (sans réseau)."""
    maintenant = maintenant or datetime.now(timezone.utc)
    m = lire_memoire(racine)
    faits = m.get("faits") or {}
    return len(candidates(agenda, maintenant, faits, {k: n for k, n in (m.get("essais") or {}).items() if k not in faits}))
