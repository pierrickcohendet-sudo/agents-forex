"""Valeurs publiées par les instituts officiels (lot Verrouillage, point 7 « licéité ») : API publiques sans clé.

Remplace progressivement l'extraction de la page « mois » de ForexFactory pour la VALEUR PUBLIÉE des indicateurs
phares : ONS (Royaume-Uni), Statistique Canada (WDS), Eurostat (zone euro). Une requête par série et par jour.
Chaque valeur garde sa source, sa période et sa date de publication. Configuration : config.yaml >
publications_officielles. Les séries des autres devises restent sur ForexFactory, avec la raison (page Santé).
"""
from __future__ import annotations

import logging
from datetime import date

import requests

from core.secrets import masquer_secrets

log = logging.getLogger(__name__)
UA = {"User-Agent": "agents-forex/1.0 (donnees publiques)", "Accept": "application/json"}
MOIS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def _ons(serie: dict, session) -> dict:
    rep = session.get(f"https://www.ons.gov.uk/{serie['chemin']}/data", headers=UA, timeout=40)
    rep.raise_for_status()
    d = rep.json()
    points = d.get("months") or d.get("quarters") or []
    if not points:
        raise ValueError("série ONS sans points mensuels ni trimestriels")
    p = points[-1]
    if p.get("month"):
        periode = f"{p['year']}-{MOIS[p['month'][:3].upper()]:02d}"
    else:
        periode = f"{p['year']}-{p.get('quarter') or p['date'][-2:]}"
    return {"valeur": float(p["value"]), "periode": periode, "publie_le": _date_londres((d.get("description") or {}).get("releaseDate"))}


def _date_londres(iso: str | None) -> str | None:
    """L'ONS code la date de publication à minuit heure de Londres (« 2026-10-20T23:00:00.000Z » = 21/10)."""
    if not iso:
        return None
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(ZoneInfo("Europe/London")).date().isoformat()
    except Exception:  # noqa: BLE001
        return str(iso)[:10]


def _statcan(serie: dict, session) -> dict:
    rep = session.post("https://www150.statcan.gc.ca/t1/wds/rest/getDataFromVectorsAndLatestNPeriods",
                       json=[{"vectorId": int(serie["vecteur"]), "latestN": 2}], headers=UA, timeout=40)
    rep.raise_for_status()
    pts = rep.json()[0]["object"]["vectorDataPoint"]
    dernier = pts[-1]
    valeur = float(dernier["value"])
    if serie.get("calcul") == "mm":   # variation mensuelle en % à partir du niveau (IPC, PIB mensuel)
        valeur = round((valeur / float(pts[-2]["value"]) - 1) * 100, 1)
    return {"valeur": valeur, "periode": dernier["refPer"][:7], "publie_le": str(dernier.get("releaseTime") or "")[:10] or None}


def _eurostat(serie: dict, session) -> dict:
    rep = session.get(f"https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/{serie['jeu']}",
                      params={**serie.get("filtres", {}), "lastTimePeriod": 3}, headers=UA, timeout=40)
    rep.raise_for_status()
    d = rep.json()
    if not d.get("value"):
        raise ValueError("Eurostat : aucune valeur pour ces filtres")
    temps = list(d["dimension"]["time"]["category"]["index"])
    i = max(int(k) for k in d["value"])          # période la plus récente renseignée (la dernière peut être vide)
    return {"valeur": float(d["value"][str(i)]), "periode": temps[i], "publie_le": str(d.get("updated") or "")[:10] or None}


URL_OCDE = "https://sdmx.oecd.org/public/rest/data/{flux}/{cle}"


def _ocde(serie: dict, session, memoire: dict | None = None) -> dict:
    """Lot V17 : API SDMX de l'OCDE (CC BY 4.0, sans clé, robots.txt sans restriction). Une requête par jeu et par jour :
    plusieurs séries du même jeu partagent la réponse (`memoire`). Période la plus récente ; pas de date de publication."""
    from core import sources_officielles as so
    url = URL_OCDE.format(flux=serie["flux"], cle=serie["requete"])
    memoire = memoire if memoire is not None else {}
    if url not in memoire:
        ok, pourquoi = so.robots_autorise(url, session, memoire.setdefault("_robots", {}))
        if not ok:
            raise so.SourceRefusee(pourquoi)
        rep = session.get(url, params={"lastNObservations": 2, "dimensionAtObservation": "AllDimensions"},
                          headers={**so.UA_HONNETE, "Accept": "application/vnd.sdmx.data+csv; charset=utf-8"}, timeout=60)
        if rep.status_code == 403:
            raise so.SourceRefusee("OCDE : accès automatisé refusé (403), jamais contourné")
        rep.raise_for_status()
        memoire[url] = so.lire_ocde_csv(rep.content.decode("utf-8", "replace"))
    points = memoire[url].get(tuple(serie["serie"]))
    if not points:
        raise so.SourceRefusee(f"OCDE : série {'.'.join(serie['serie'])} absente de la réponse")
    so.verifier_fraicheur(points, date.today(), int(serie.get("fraicheur_max_jours", 200)), serie["libelle"])
    periode, valeur = points[-1]
    return {"valeur": round(float(valeur), 2), "periode": periode, "publie_le": None, "origine": "agregateur"}


def _snb(serie: dict, session) -> dict:
    """Lot V17 : portail de données de la BNS (cube CSV « Date;D0;Value »), robots.txt sans interdiction. Période la plus
    récente ; la date de mise en ligne du cube est gardée à part (ce n'est pas la date de publication de l'OFS)."""
    from core import sources_officielles as so
    url = f"https://data.snb.ch/api/cube/{serie['cube']}/data/csv/en"
    ok, pourquoi = so.robots_autorise(url, session, {})
    if not ok:
        raise so.SourceRefusee(pourquoi)
    rep = session.get(url, headers=so.UA_HONNETE, timeout=60)
    if rep.status_code == 403:
        raise so.SourceRefusee("BNS : accès automatisé refusé (403), jamais contourné")
    rep.raise_for_status()
    points, en_ligne = so.lire_snb_mensuel(rep.content.decode("utf-8", "replace"), serie["code"])
    so.verifier_fraicheur(points, date.today(), int(serie.get("fraicheur_max_jours", 75)), serie["libelle"])
    periode, valeur = points[-1]
    return {"valeur": round(float(valeur), 2), "periode": periode, "publie_le": None, "mis_en_ligne": en_ligne}


SOURCES = {"ons": _ons, "statcan": _statcan, "eurostat": _eurostat, "ocde": _ocde, "snb": _snb}


def collecter(config: dict, session=requests) -> dict:
    cfg = config.get("publications_officielles") or {}
    from core.sources_officielles import SourceRefusee
    sortie = {"valeurs": {}, "erreurs": [], "refus": {}, "collecte_le": date.today().isoformat()}
    if not cfg.get("actif", True):
        return sortie
    memoire_ocde: dict = {}
    for s in cfg.get("series") or []:
        cle = f"{s['devise']}|{s['indicateur']}"
        try:
            v = _ocde(s, session, memoire_ocde) if s["source"] == "ocde" else SOURCES[s["source"]](s, session)
            sortie["valeurs"][cle] = {**v, "source": s["libelle"], "unite": s.get("unite", "%")}
        except SourceRefusee as exc:   # lot V17 : refus ou série arrêtée, raison datée (pas une erreur : pas de nouvel essai)
            sortie["refus"][cle] = str(exc)
        except Exception as exc:  # noqa: BLE001 — une série en échec n'affecte qu'elle
            sortie["erreurs"].append(f"{cle} ({s['source']}) : {masquer_secrets(str(exc))[:150]}")
    log.info("Publications officielles : %d valeur(s), %d erreur(s)", len(sortie["valeurs"]), len(sortie["erreurs"]))
    return sortie
