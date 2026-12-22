"""Lot V19 (2.2) : taux directeurs et décisions des 9 banques centrales, lus à leur source officielle.

Une source officielle par banque, gratuite et sans clé (sauf FRED, clé déjà utilisée) ; robots.txt vérifié ; un 403 est
noté, jamais contourné. En secours et en contrôle : les taux directeurs de la BRI (WS_CBPOL, quotidien, sans clé, mis à
jour environ une fois par semaine).

- BoC : Valet (V39079, taux cible du financement à un jour) ;
- BoE : base de données statistique (IUDBEDR, Bank Rate) ;
- BCE : API de données (FM, taux de dépôt DFR et de refinancement MRR_FR, dates de changement) ; ECBDFR (FRED) pour la
  fraîcheur quotidienne ;
- Fed : FRED DFEDTARU / DFEDTARL (bornes de la fourchette cible) ;
- RBA : tableau F1.1 (FIRMMCRTD, taux cible) ;
- BNS : portail de données (cube snbgwdzid, série LZ, taux directeur) ;
- BoJ : API de séries (IR01 MADR1Z@D, taux de base des prêts ; taux directeur = taux de base − 0,25 point, écart fixé
  par la BoJ depuis 2024 et contrôlé contre la BRI) ;
- RBNZ : site officiel refusé (403) : BRI seule ;
- PBoC : pas d'API officielle : BRI seule.

Règles : le taux affiché est le plus récent des taux officiels ; la date de décision (réunion) est distincte de la date
d'effet (premier jour du nouveau taux dans la série) ; si une réunion est passée et que la série n'a encore aucune donnée
au jour d'effet attendu, le taux est « décision du JJ/MM non lue » et l'ancien taux n'est jamais présenté comme à jour.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

CACHE = Path("data") / "cache" / "taux_officiels.json"
TTL_MIN = 120          # relu au plus toutes les 2 h ; aussitôt après une réunion non encore lue
JOURS_HISTO = 150
ECART_BOJ = 0.25       # taux de base des prêts − taux directeur (BoJ, depuis 2024)
TOLERANCE_BRI = 0.005

URL_VALET = "https://www.bankofcanada.ca/valet/observations/V39079/json"
URL_BOE = "https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp"
URL_BCE = "https://data-api.ecb.europa.eu/service/data/FM/B.U2.EUR.4F.KR.{serie}.LEV"
URL_FRED = "https://api.stlouisfed.org/fred/series/observations"
URL_RBA_F11 = "https://www.rba.gov.au/statistics/tables/csv/f1.1-data.csv"
URL_SNB = "https://data.snb.ch/api/cube/snbgwdzid/data/csv/en"
URL_BOJ = "https://www.stat-search.boj.or.jp/api/v1/getDataCode"
URL_BRI = "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/D.{zones}"

ZONES_BRI = {"USD": "US", "EUR": "XM", "GBP": "GB", "JPY": "JP", "CHF": "CH", "CAD": "CA", "AUD": "AU", "NZD": "NZ", "CNY": "CN"}
SOURCES = {"CAD": "Banque du Canada, Valet (V39079)", "GBP": "Banque d'Angleterre, base de données (IUDBEDR)",
           "EUR": "BCE, API de données (taux de dépôt, FM DFR)", "USD": "FRED (DFEDTARU / DFEDTARL, fourchette cible de la Fed)",
           "AUD": "RBA, tableau F1.1 (FIRMMCRTD)", "CHF": "BNS, portail de données (snbgwdzid, LZ)",
           "JPY": "BoJ, API de séries (MADR1Z@D − 0,25 point)", "NZD": None, "CNY": None}
SANS_SOURCE = {"NZD": "site de la RBNZ : accès automatisé refusé (403), jamais contourné", "CNY": "pas d'API officielle de la PBoC"}
SOURCE_BRI = "BRI (WS_CBPOL, taux directeurs)"


# ------------------------------------------------------------------ lecteurs (réponses déjà décodées : testés sans réseau)
def _pts(paires) -> list[tuple[str, float]]:
    out = {}
    for d, v in paires:
        try:
            if v not in (None, "", "NaN", "."):
                out[str(d)[:10]] = float(v)
        except (TypeError, ValueError):
            continue
    return sorted(out.items())


def lire_valet(rep: dict) -> list[tuple[str, float]]:
    return _pts((o.get("d"), (o.get("V39079") or {}).get("v")) for o in (rep or {}).get("observations") or [])


def lire_boe(texte: str) -> list[tuple[str, float]]:
    paires = []
    for l in (texte or "").splitlines():
        p = l.strip().split(",")
        if len(p) >= 2:
            try:
                paires.append((datetime.strptime(p[0].strip(), "%d %b %Y").date().isoformat(), p[1]))
            except ValueError:
                continue
    return _pts(paires)


def lire_sdmx_csv(texte: str, zone: str | None = None) -> list[tuple[str, float]]:
    lignes = csv.DictReader(io.StringIO((texte or "").lstrip("\ufeff")))
    return _pts((l.get("TIME_PERIOD"), l.get("OBS_VALUE")) for l in lignes if zone is None or l.get("REF_AREA") == zone)


def lire_bri(texte: str) -> dict[str, list[tuple[str, float]]]:
    par = {}
    for l in csv.DictReader(io.StringIO((texte or "").lstrip("\ufeff"))):
        par.setdefault(l.get("REF_AREA"), []).append((l.get("TIME_PERIOD"), l.get("OBS_VALUE")))
    return {z: _pts(p) for z, p in par.items()}


def lire_fred(rep: dict) -> list[tuple[str, float]]:
    return _pts((o.get("date"), o.get("value")) for o in (rep or {}).get("observations") or [])


def lire_rba_f11(texte: str, serie: str = "FIRMMCRTD") -> list[tuple[str, float]]:
    lignes = list(csv.reader(io.StringIO((texte or "").lstrip("\ufeff"))))
    col = next((l.index(serie) for l in lignes if serie in l), None)
    if col is None:
        return []
    paires = []
    for l in lignes:
        if len(l) > col and l[0][:2].isdigit():
            try:
                paires.append((datetime.strptime(l[0], "%d-%b-%Y").date().isoformat(), l[col]))
            except ValueError:
                try:
                    paires.append((datetime.strptime(l[0], "%d/%m/%Y").date().isoformat(), l[col]))
                except ValueError:
                    continue
    return _pts(paires)


def lire_snb(texte: str, code: str = "LZ") -> list[tuple[str, float]]:
    paires = []
    for l in (texte or "").splitlines():
        p = [x.strip('"') for x in l.split(";")]
        if len(p) >= 3 and p[1] == code:
            paires.append((p[0], p[2]))
    return _pts(paires)


def lire_boj(rep: dict, ecart: float = ECART_BOJ) -> list[tuple[str, float]]:
    s = ((rep or {}).get("RESULTSET") or [{}])[0]
    v = s.get("VALUES") or {}
    paires = [(f"{str(d)[:4]}-{str(d)[4:6]}-{str(d)[6:8]}", None if x is None else round(float(x) - ecart, 4))
              for d, x in zip(v.get("SURVEY_DATES") or [], v.get("VALUES") or [])]
    return _pts(paires)


# ------------------------------------------------------------------ calculs (purs)
def jour_ouvre_suivant(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def etat_serie(points: list[tuple[str, float]], changements_seuls: bool = False) -> dict | None:
    """Dernier taux, date d'effet (premier jour du dernier palier), taux précédent, dernière donnée."""
    if not points:
        return None
    d, v = points[-1]
    i = len(points) - 1
    while i > 0 and abs(points[i - 1][1] - v) < 1e-9:
        i -= 1
    effet = points[i][0] if (i > 0 or changements_seuls) else None
    avant = points[i - 1][1] if i > 0 else None
    return {"valeur": v, "date_effet": effet, "valeur_avant": avant, "derniere_donnee": None if changements_seuls else d}


def statut_decision(etat: dict | None, reunion: str | None, frais: str | None = None) -> tuple[bool, str | None]:
    """(lue, raison). Une réunion passée est lue si la série a changé depuis, ou si elle a une donnée au jour d'effet
    attendu (jour ouvré suivant la réunion) ou après : alors le taux a été maintenu."""
    if not reunion:
        return True, None
    if not etat:
        return False, "source muette"
    if etat.get("date_effet") and etat["date_effet"] >= reunion:
        return True, None
    derniere = max(x for x in (etat.get("derniere_donnee"), frais) if x) if (etat.get("derniere_donnee") or frais) else None
    if derniere and derniere >= jour_ouvre_suivant(date.fromisoformat(reunion)).isoformat():
        return True, None
    return False, f"dernière donnée de la source au {_jj_mm(derniere) if derniere else 'n/d'}"


def _jj_mm(iso: str | None) -> str:
    return f"{iso[8:10]}/{iso[5:7]}" if iso else "n/d"


def _fr(v: float | None) -> str | None:
    return None if v is None else f"{v:.2f}".replace(".", ",") + " %"


def derniere_reunion(cfg_bc: dict | None, aujourd: date, heure_passee: bool = True) -> str | None:
    from core import agenda as ag
    dates = [d for d in ag.dates_reunions(cfg_bc or {}, aujourd - timedelta(days=120), aujourd) if d < aujourd or (d == aujourd and heure_passee)]
    return max(dates).isoformat() if dates else None


def taux_affiche(devise: str, brut: dict, reunion: str | None) -> dict:
    """Le plus récent des taux officiels (source de la banque ou BRI), son statut et le contrôle BRI."""
    off, bri = brut.get("officiel") or {}, brut.get("bri") or {}
    e_off = etat_serie(off.get("points") or [], bool(off.get("changements_seuls"))) if off.get("points") else None
    e_bri = etat_serie(bri.get("points") or []) if bri.get("points") else None
    frais_off = off.get("frais")
    lu_off, r_off = statut_decision(e_off, reunion, frais_off) if e_off else (False, off.get("raison") or SANS_SOURCE.get(devise))
    lu_bri, r_bri = statut_decision(e_bri, reunion) if e_bri else (False, bri.get("raison") or "BRI muette")
    # le plus récent : la source qui a lu la dernière réunion ; à égalité, la source officielle de la banque
    if e_off and (lu_off or not lu_bri):
        choisi, source, etat, lu, raison = "officiel", off.get("source") or SOURCES.get(devise), e_off, lu_off, r_off
    elif e_bri:
        choisi, source, etat, lu, raison = "bri", SOURCE_BRI + (f", relais : {SANS_SOURCE[devise]}" if devise in SANS_SOURCE else
                                                              f", relais : {off.get('raison')}" if off.get("raison") else ""), e_bri, lu_bri, r_bri
    else:
        return {"devise": devise, "valeur": None, "texte": "n/d", "statut": "nd",
                "raison": "; ".join(x for x in (off.get("raison") or SANS_SOURCE.get(devise), bri.get("raison")) if x)}
    controle = None
    if e_bri and choisi == "officiel":
        ref = sorted(off.get("points_bri_comparables") or off.get("points") or [])
        if ref:   # taux officiel en vigueur à la dernière date de la BRI (palier : dernière valeur connue à cette date)
            d, vb = bri["points"][-1]
            avant = [v for x, v in ref if x <= d]
            if avant:
                controle = {"date": d, "bri": vb, "officiel": avant[-1], "concorde": abs(vb - avant[-1]) <= TOLERANCE_BRI}
    sortie = {"devise": devise, "choisi": choisi, "source": source, "valeur": etat["valeur"] if lu else None,
              "dernier_lu": etat["valeur"], "date_effet": etat.get("date_effet"), "valeur_avant": etat.get("valeur_avant"),
              "derniere_donnee": max(x for x in (etat.get("derniere_donnee"), frais_off if choisi == "officiel" else None) if x)
              if (etat.get("derniere_donnee") or (frais_off and choisi == "officiel")) else None,
              "reunion": reunion, "statut": "a_jour" if lu else "non_lue",
              "valeur_bri": e_bri["valeur"] if e_bri else None, "date_bri": (bri.get("points") or [[None]])[-1][0] if e_bri else None,
              "controle_bri": controle, "secondaire": brut.get("secondaire")}
    if lu:
        if reunion and etat.get("date_effet") and etat["date_effet"] >= reunion:
            sortie["date_decision"] = reunion
            sortie["texte_decision"] = f"décision du {_jj_mm(reunion)}, en vigueur le {_jj_mm(etat['date_effet'])}"
        elif reunion:
            sortie["date_decision"] = reunion
            sortie["texte_decision"] = f"maintenu le {_jj_mm(reunion)}"
        sortie["texte"] = _fr(etat["valeur"])
    else:
        sortie["texte"] = f"décision du {_jj_mm(reunion)} non lue"
        sortie["raison"] = f"{raison} ; dernier taux lu : {_fr(etat['valeur'])} ({source})"
    return sortie


def taux_apres_reunion(brut: dict, reunion: str, serie: str = "points") -> tuple[float | None, str | None]:
    """Lot V19 (2.5) : taux décidé à une réunion passée (reconstitution) -> (valeur, source). Séries quotidiennes : première
    donnée au jour d'effet attendu ou après ; séries de dates de changement (BCE) : changement publié dans les 14 jours
    suivant la réunion, sinon le taux en vigueur si une donnée quotidienne postérieure confirme le maintien."""
    effet = jour_ouvre_suivant(date.fromisoformat(reunion)).isoformat()
    fin = (date.fromisoformat(reunion) + timedelta(days=14)).isoformat()
    for cle in ("officiel", "bri"):
        b = brut.get(cle) or {}
        pts = sorted(b.get(serie if cle == "officiel" else "points") or [])
        if not pts:
            continue
        src = b.get("source") or (SOURCES.get(brut.get("devise")) if cle == "officiel" else SOURCE_BRI)
        if cle == "officiel" and b.get("changements_seuls"):
            ch = [v for d, v in pts if reunion <= d <= fin]
            if ch:
                return ch[0], src
            avant = [v for d, v in pts if d < reunion]
            if avant and (b.get("frais") or "") >= effet:
                return avant[-1], src
            continue
        apres = [v for d, v in pts if d >= effet]
        if apres:
            return apres[0], src if cle == "officiel" else SOURCE_BRI
    return None, None


# ------------------------------------------------------------------ collecte (réseau)
def collecter(session=None, aujourd: date | None = None) -> dict:
    """Lit chaque source ; une source en échec n'arrête pas les autres. -> {devise: {officiel, bri}, erreurs, collecte_le}."""
    import requests
    from core import sources_officielles as so
    session = session or requests
    aujourd = aujourd or datetime.now(timezone.utc).date()
    debut = aujourd - timedelta(days=JOURS_HISTO)
    robots: dict = {}
    H = so.UA_HONNETE
    sortie = {d: {"officiel": {}, "bri": {}} for d in ZONES_BRI}
    cle_fred = os.environ.get("FRED_API_KEY", "").strip()

    def get(url, **kw):
        ok, pourquoi = so.robots_autorise(url, session, robots)
        if not ok:
            raise so.SourceRefusee(pourquoi)
        r = session.get(url, headers={**H, **kw.pop("headers", {})}, timeout=kw.pop("timeout", 60), **kw)
        if r.status_code == 403 or (r.status_code == 200 and b"Access Denied" in r.content[:400]):
            raise so.SourceRefusee(f"accès automatisé refusé (403) le {aujourd.strftime('%d/%m/%Y')}, jamais contourné")
        if r.status_code >= 400:
            raise so.SourceRefusee(f"HTTP {r.status_code}")
        return r

    def fred(serie):
        if not cle_fred:
            raise so.SourceRefusee("FRED_API_KEY absente")
        return lire_fred(get(URL_FRED, params={"series_id": serie, "api_key": cle_fred, "file_type": "json",
                                               "observation_start": debut.isoformat()}).json())

    lecteurs = {
        "CAD": lambda: {"points": lire_valet(get(URL_VALET, params={"start_date": debut.isoformat()}).json())},
        "GBP": lambda: {"points": lire_boe(get(URL_BOE, params={"csv.x": "yes", "Datefrom": debut.strftime("%d/%b/%Y"), "Dateto": "now",
                                                                "SeriesCodes": "IUDBEDR", "CSVF": "TN", "UsingCodes": "Y", "VPD": "Y", "VFD": "N"}).text)},
        "EUR": lambda: _bce(get, fred),
        "USD": lambda: _fed(fred),
        "AUD": lambda: {"points": [p for p in lire_rba_f11(get(URL_RBA_F11).text) if p[0] >= debut.isoformat()]},
        "CHF": lambda: {"points": lire_snb(get(URL_SNB, params={"fromDate": debut.isoformat()}).text)},
        "JPY": lambda: {"points": lire_boj(get(URL_BOJ, params={"format": "json", "lang": "en", "db": "IR01", "code": "MADR1Z@D",
                                                                "startDate": debut.strftime("%Y%m")}).json())},
    }
    for devise, f in lecteurs.items():
        try:
            o = f()
            if not o.get("points"):
                raise ValueError("aucune valeur dans la réponse")
            sortie[devise]["officiel"] = {**o, "source": o.get("source") or SOURCES[devise], "statut": "lu"}
        except Exception as exc:  # noqa: BLE001 — une source en échec : la BRI prend le relais
            sortie[devise]["officiel"] = {"raison": f"{SOURCES[devise]} : {str(exc)[:140]}", "statut": "echec"}
    for devise in SANS_SOURCE:
        sortie[devise]["officiel"] = {"raison": SANS_SOURCE[devise], "statut": "sans_source"}
    try:
        par = lire_bri(get(URL_BRI.format(zones="+".join(ZONES_BRI.values())), params={"startPeriod": debut.isoformat(), "format": "csv"},
                           timeout=90).text)
        for devise, z in ZONES_BRI.items():
            sortie[devise]["bri"] = {"points": par.get(z) or [], "statut": "lu" if par.get(z) else "vide"}
    except Exception as exc:  # noqa: BLE001
        for devise in ZONES_BRI:
            sortie[devise]["bri"] = {"raison": f"BRI : {str(exc)[:140]}", "statut": "echec"}
    return {"collecte_le": datetime.now(timezone.utc).isoformat(timespec="minutes"), "devises": sortie}


def _bce(get, fred) -> dict:
    dfr = lire_sdmx_csv(get(URL_BCE.format(serie="DFR"), params={"lastNObservations": 6, "format": "csvdata"}, timeout=90).text)
    mrr = []
    for _ in range(2):   # l'API de la BCE répond parfois au-delà de 90 s : un second essai
        try:
            mrr = lire_sdmx_csv(get(URL_BCE.format(serie="MRR_FR"), params={"lastNObservations": 6, "format": "csvdata"}, timeout=120).text)
            break
        except Exception:  # noqa: BLE001
            continue
    try:
        quotidien = fred("ECBDFR")
    except Exception:  # noqa: BLE001
        quotidien = []
    m = etat_serie(mrr, True) if mrr else None
    src_m = "BCE, API de données (FM MRR_FR)"
    if not m:   # secours : FRED ECBMRRFR (quotidien), même taux de refinancement
        try:
            q = fred("ECBMRRFR")
            m, src_m = (etat_serie(q) if q else None), "FRED (ECBMRRFR, refinancement de la BCE ; API de la BCE sans réponse)"
        except Exception:  # noqa: BLE001
            m = None
    return {"points": dfr, "changements_seuls": True, "frais": quotidien[-1][0] if quotidien else None, "points_mrr": mrr,
            "points_bri_comparables": quotidien,
            "secondaire": {"type": "refinancement", "valeur": m["valeur"], "date_effet": m["date_effet"], "source": src_m} if m else None}


def _fed(fred) -> dict:
    haut, bas = fred("DFEDTARU"), fred("DFEDTARL")
    pb = dict(bas)
    milieu = [(d, round((v + pb[d]) / 2, 4)) for d, v in haut if d in pb]   # la BRI publie le milieu de la fourchette
    return {"points": haut, "points_bri_comparables": milieu,
            "secondaire": {"type": "borne basse", "valeur": bas[-1][1] if bas else None, "source": "FRED (DFEDTARL)"}}


# ------------------------------------------------------------------ cache, état publié
def lire(racine: str | Path) -> dict:
    try:
        return json.loads((Path(racine) / CACHE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def a_relire(cache: dict, config: dict, maintenant: datetime) -> bool:
    try:
        age = (maintenant - datetime.fromisoformat(cache["collecte_le"])).total_seconds() / 60
    except (KeyError, TypeError, ValueError):
        return True
    if age >= TTL_MIN:
        return True
    reunions = ((config or {}).get("agenda") or {}).get("reunions") or {}
    etats = etats_publies(cache, config, maintenant)
    return age >= 20 and any(e.get("statut") == "non_lue" for e in etats.values()) and bool(reunions)


def etats_publies(cache: dict, config: dict, maintenant: datetime | None = None) -> dict[str, dict]:
    maintenant = maintenant or datetime.now(timezone.utc)
    aujourd = maintenant.date()
    reunions = ((config or {}).get("agenda") or {}).get("reunions") or {}
    sortie = {}
    for devise, brut in ((cache or {}).get("devises") or {}).items():
        cfg = reunions.get(devise) or {}
        # réunion du jour : comptée passée à partir de 20:30 UTC (après la dernière annonce, la Fed à 19:00 ou 20:00 UTC)
        r = derniere_reunion(cfg, aujourd, heure_passee=maintenant.hour * 60 + maintenant.minute >= 20 * 60 + 30)
        sortie[devise] = taux_affiche(devise, brut, r)
    return sortie


def mettre_a_jour(racine: str | Path, config: dict, maintenant: datetime | None = None, session=None, forcer: bool = False) -> dict:
    """Relit les sources si le cache a plus de 2 h (ou plus de 20 min quand une réunion passée n'est pas lue). -> états."""
    maintenant = maintenant or datetime.now(timezone.utc)
    chemin = Path(racine) / CACHE
    cache = lire(racine)
    if forcer or a_relire(cache, config, maintenant):
        try:
            nouveau = collecter(session, maintenant.date())
            # une source en échec garde ses derniers points lus (datés) : jamais un taux plus ancien présenté comme frais
            for devise, b in (nouveau.get("devises") or {}).items():
                ancien = ((cache.get("devises") or {}).get(devise) or {})
                for k in ("officiel", "bri"):
                    if not b[k].get("points") and (ancien.get(k) or {}).get("points"):
                        b[k] = {**ancien[k], "raison": b[k].get("raison"), "statut": "cache"}
            cache = nouveau
            chemin.parent.mkdir(parents=True, exist_ok=True)
            chemin.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            log.warning("taux officiels non relus : %s", exc)
    return etats_publies(cache, config, maintenant)
