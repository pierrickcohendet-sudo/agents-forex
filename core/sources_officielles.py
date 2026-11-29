"""Lot V17 : lecteurs des sources officielles gratuites et choix entre sources (code pur, aucun LLM).

Règles :
- jamais tradingeconomics.com (licence personnelle, sans republication, API payante) : on prend les mêmes chiffres à
  leur source officielle ;
- robots.txt respecté (RFC 9309 : 4xx = pas de restriction, 5xx ou injoignable = abstention), lu une fois par jour ;
- un refus (403) n'est jamais contourné ; User-Agent honnête ;
- chaque valeur garde sa source, sa date (ou sa période) ; une série arrêtée est refusée avec sa raison, jamais
  présentée comme fraîche.

Lecteurs (tous testés sur des extraits enregistrés, tests/donnees/v17/) :
  lire_boe_courbe   Banque d'Angleterre, courbe nominale zéro-coupon (fichier « GLC Nominal daily data »), 2 et 10 ans
  lire_rba_f2       Banque de réserve d'Australie, tableau F2 (CSV), obligations d'État 2 et 10 ans
  lire_rbnz_b2      Banque de réserve de Nouvelle-Zélande, tableau B2 (xlsx), obligations d'État 2 et 10 ans
  lire_snb_mensuel  Banque nationale suisse, cube « rendoblim » (CSV), rendements mensuels de la Confédération
  lire_ocde_csv     OCDE, API SDMX (CSV), inflation et inflation sous-jacente
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

UA_HONNETE = {"User-Agent": "agents-forex/1.0 (rapport FX personnel; une requete par source et par jour)", "Accept": "*/*"}   # ASCII seul (en-tete HTTP)
MOIS_EN = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}

# Priorité entre sources (point 3 du lot) : à date égale, l'institut officiel l'emporte, puis FRED, puis un agrégateur
# (OCDE ; DBnomics n'est pas utilisé, son robots.txt interdit l'API), puis ForexFactory (le réel du jour).
PRIORITE = {"officielle": 1, "marche": 1, "fred": 2, "agregateur": 3, "forexfactory": 4}
TOLERANCE_MEME_PUBLICATION_J = 3
DELAI_PUBLICATION_MAX_J = 100   # une période (mois, trimestre) est publiée au plus ~3 mois après sa fin


class SourceRefusee(Exception):
    """Source non lisible pour une raison à afficher telle quelle (robots.txt, série arrêtée, format inattendu)."""


# ------------------------------------------------------------------ robots.txt
def robots_autorise(url: str, session, cache: dict | None = None, agent: str = "agents-forex") -> tuple[bool, str]:
    """(autorisé, explication). Une lecture de robots.txt par hôte (cache fourni par l'appelant, valable un jour)."""
    parties = urlsplit(url)
    hote = f"{parties.scheme}://{parties.netloc}"
    if cache is not None and hote in cache:
        regles = cache[hote]
    else:
        try:
            rep = session.get(f"{hote}/robots.txt", headers=UA_HONNETE, timeout=30)
            statut = rep.status_code
            texte = rep.text if statut < 400 else ""
        except Exception as exc:  # noqa: BLE001
            statut, texte = None, f"injoignable ({str(exc)[:60]})"
        regles = {"statut": statut, "texte": texte}
        if cache is not None:
            cache[hote] = regles
    return decision_robots(regles.get("statut"), regles.get("texte") or "", url, agent)


def decision_robots(statut: int | None, texte: str, url: str, agent: str = "agents-forex") -> tuple[bool, str]:
    """RFC 9309 : 2xx = règles appliquées ; 4xx = aucune restriction ; 5xx ou injoignable = abstention."""
    if statut is None or statut >= 500:
        return False, f"robots.txt injoignable ({statut or 'réseau'}) : abstention"
    if statut >= 400:
        return True, f"robots.txt absent ({statut}) : aucune restriction"
    rp = RobotFileParser()
    rp.parse(texte.splitlines())
    ok = rp.can_fetch(agent, url)
    return ok, "autorisé par robots.txt" if ok else "interdit par robots.txt : jamais lu"


# ------------------------------------------------------------------ xlsx sans dépendance
_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def xlsx_feuille(contenu: bytes, nom: str | None = None) -> list[dict[str, str | None]]:
    """Lignes d'une feuille xlsx (bibliothèque standard seulement) : [{"A": "…", "B": "…"}, …]. Feuille par nom, sinon la première."""
    z = zipfile.ZipFile(io.BytesIO(contenu))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    feuilles = [(s.get("name"), rels[s.get(_REL)]) for s in wb.find("m:sheets", _NS)]
    choix = next((cible for n, cible in feuilles if n == nom), None) if nom else feuilles[0][1]
    if choix is None:
        raise SourceRefusee(f"feuille « {nom} » absente (feuilles : {', '.join(n for n, _ in feuilles)})")
    chemin = choix.lstrip("/")
    chemin = chemin if chemin.startswith("xl/") else f"xl/{chemin}"
    partages = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", _NS):
            partages.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
    lignes = []
    for row in ET.fromstring(z.read(chemin)).iter(f"{{{_NS['m']}}}row"):
        ligne: dict[str, str | None] = {}
        for c in row.findall("m:c", _NS):
            col = re.match(r"[A-Z]+", c.get("r") or "")
            if not col:
                continue
            v = c.find("m:v", _NS)
            if v is None:
                t = c.find("m:is/m:t", _NS)
                val = t.text if t is not None else None
            elif c.get("t") == "s":
                val = partages[int(v.text)]
            else:
                val = v.text
            ligne[col.group(0)] = val
        lignes.append(ligne)
    return lignes


def date_excel(serie: str | float) -> str:
    return (date(1899, 12, 30) + timedelta(days=int(float(serie)))).isoformat()


def _colonne(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _nombre(v) -> float | None:
    try:
        x = float(str(v).strip())
    except (TypeError, ValueError):
        return None
    return x if x == x else None   # NaN exclu


# ------------------------------------------------------------------ Banque d'Angleterre
def lire_boe_courbe(contenu: bytes, maturites=(2, 10)) -> dict[int, list[tuple[str, float]]]:
    """Fichier BoE (xlsx, ou zip qui le contient) : feuille « 4. spot curve », ligne « years: » = maturités en années,
    1re colonne = date (numéro de série Excel). -> {2: [(date ISO, %)], 10: [...]} triés par date croissante."""
    if contenu[:2] == b"PK" and "xl/workbook.xml" not in zipfile.ZipFile(io.BytesIO(contenu)).namelist():
        z = zipfile.ZipFile(io.BytesIO(contenu))
        noms = [n for n in z.namelist() if "Nominal" in n and n.endswith(".xlsx")]
        if not noms:
            raise SourceRefusee("archive BoE sans fichier « Nominal »")
        sortie: dict[int, dict[str, float]] = {m: {} for m in maturites}
        for n in sorted(noms):
            for m, pts in lire_boe_courbe(z.read(n), maturites).items():
                sortie[m].update(pts)
        return {m: sorted(p.items()) for m, p in sortie.items()}
    lignes = xlsx_feuille(contenu, "4. spot curve")
    entete = next((l for l in lignes if str(l.get("A") or "").strip().lower().startswith("years")), None)
    if entete is None:
        raise SourceRefusee("format BoE inattendu : ligne des maturités (« years: ») absente")
    colonnes = {}
    for col, val in entete.items():
        x = _nombre(val)
        if x is not None and x in maturites:
            colonnes[int(x)] = col
    manquantes = [m for m in maturites if m not in colonnes]
    if manquantes:
        raise SourceRefusee(f"format BoE inattendu : maturité(s) {manquantes} absente(s)")
    sortie = {m: [] for m in maturites}
    for l in lignes:
        a = str(l.get("A") or "").strip()
        if not re.fullmatch(r"\d{5}(\.0+)?", a):
            continue
        jour = date_excel(a)
        for m, col in colonnes.items():
            v = _nombre(l.get(col))
            if v is not None:
                sortie[m].append((jour, round(v, 4)))
    return {m: sorted(p) for m, p in sortie.items()}


# ------------------------------------------------------------------ Banque de réserve d'Australie
def _date_rba(texte: str) -> str | None:
    t = texte.strip()
    m = re.fullmatch(r"(\d{1,2})-([A-Z][a-z]{2})-(\d{4})", t)
    if m and m.group(2) in MOIS_EN:
        return f"{int(m.group(3)):04d}-{MOIS_EN[m.group(2)]:02d}-{int(m.group(1)):02d}"
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", t)
    if m:
        return f"{int(m.group(3)):04d}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    return t if m else None


def lire_rba_f2(texte: str, series=("FCMYGBAG2D", "FCMYGBAG10D")) -> dict[str, list[tuple[str, float]]]:
    """Tableau F2 de la RBA (CSV) : en-têtes descriptifs, ligne « Series ID », puis « date, valeurs… ».
    -> {code: [(date ISO, %)]} triés par date croissante."""
    lignes = list(csv.reader(io.StringIO(texte.lstrip("﻿"))))
    i_id = next((i for i, l in enumerate(lignes) if l and l[0].strip().lower() == "series id"), None)
    if i_id is None:
        raise SourceRefusee("format RBA inattendu : ligne « Series ID » absente")
    codes = [c.strip() for c in lignes[i_id]]
    manquantes = [s for s in series if s not in codes]
    if manquantes:
        raise SourceRefusee(f"format RBA inattendu : série(s) {', '.join(manquantes)} absente(s)")
    sortie = {s: [] for s in series}
    for l in lignes[i_id + 1:]:
        if not l:
            continue
        jour = _date_rba(l[0])
        if not jour:
            continue
        for s in series:
            j = codes.index(s)
            v = _nombre(l[j]) if j < len(l) else None
            if v is not None:
                sortie[s].append((jour, v))
    return {s: sorted(p) for s, p in sortie.items()}


# ------------------------------------------------------------------ Banque de réserve de Nouvelle-Zélande
def lire_rbnz_b2(contenu: bytes, series=("INM.DG102.NZZCF", "INM.DG110.NZZCF")) -> dict[str, list[tuple[str, float]]]:
    """Tableau B2 de la RBNZ (xlsx, feuille « Data ») : ligne « Series Id », puis dates (série Excel) et valeurs."""
    lignes = xlsx_feuille(contenu, "Data")
    entete = next((l for l in lignes if str(l.get("A") or "").strip().lower() == "series id"), None)
    if entete is None:
        raise SourceRefusee("format RBNZ inattendu : ligne « Series Id » absente")
    colonnes = {v.strip(): col for col, v in entete.items() if v}
    manquantes = [s for s in series if s not in colonnes]
    if manquantes:
        raise SourceRefusee(f"format RBNZ inattendu : série(s) {', '.join(manquantes)} absente(s)")
    sortie = {s: [] for s in series}
    for l in lignes:
        a = str(l.get("A") or "").strip()
        if not re.fullmatch(r"\d{5}(\.0+)?", a):
            continue
        for s in series:
            v = _nombre(l.get(colonnes[s]))
            if v is not None:
                sortie[s].append((date_excel(a), v))
    return {s: sorted(p) for s, p in sortie.items()}


# ------------------------------------------------------------------ Banque nationale suisse
def lire_snb_mensuel(texte: str, code: str = "2J") -> tuple[list[tuple[str, float]], str | None]:
    """Cube « rendoblim » (CSV « Date;D0;Value ») -> ([(AAAA-MM, %)], date de publication du cube)."""
    publication = None
    points = []
    for l in csv.reader(io.StringIO(texte.lstrip("﻿")), delimiter=";"):
        if len(l) >= 2 and l[0] == "PublishingDate":
            publication = l[1][:10]
        if len(l) >= 3 and l[1] == code and re.fullmatch(r"\d{4}-\d{2}", l[0]):
            v = _nombre(l[2])
            if v is not None:
                points.append((l[0], v))
    return sorted(points), publication


# ------------------------------------------------------------------ OCDE (SDMX)
def lire_ocde_csv(texte: str) -> dict[tuple[str, str, str], list[tuple[str, float]]]:
    """CSV SDMX de l'OCDE (jeu des prix) -> {(zone, fréquence, dépense): [(période, valeur)]} triés par période."""
    sortie: dict[tuple[str, str, str], list[tuple[str, float]]] = {}
    lecteur = csv.DictReader(io.StringIO(texte.lstrip("﻿")))
    requis = {"REF_AREA", "FREQ", "TIME_PERIOD", "OBS_VALUE"}
    if not requis <= set(lecteur.fieldnames or []):
        raise SourceRefusee("format OCDE inattendu : colonnes " + ", ".join(sorted(requis - set(lecteur.fieldnames or []))) + " absentes")
    for l in lecteur:
        v = _nombre(l.get("OBS_VALUE"))
        if v is None:
            continue
        cle = (l["REF_AREA"], l["FREQ"], l.get("EXPENDITURE") or "_T")
        sortie.setdefault(cle, []).append((l["TIME_PERIOD"], v))
    return {k: sorted(p) for k, p in sortie.items()}


# ------------------------------------------------------------------ fraîcheur et périodes
def fin_periode(periode: str | None) -> date | None:
    """« 2026-09 » -> 30/09/2026 ; « 2026-Q3 » -> 30/09/2026 ; « 2026-09-15 » -> ce jour ; « 2026 » -> 31/12/2026."""
    if not periode:
        return None
    p = str(periode).strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p):
            return date.fromisoformat(p)
        m = re.fullmatch(r"(\d{4})-?Q([1-4])", p)
        if m:
            a, t = int(m.group(1)), int(m.group(2))
            return (date(a + (t == 4), 1 if t == 4 else 3 * t + 1, 1) - timedelta(days=1))
        m = re.fullmatch(r"(\d{4})-(\d{2})", p)
        if m:
            a, mo = int(m.group(1)), int(m.group(2))
            return date(a + (mo == 12), 1 if mo == 12 else mo + 1, 1) - timedelta(days=1)
        if re.fullmatch(r"\d{4}", p):
            return date(int(p), 12, 31)
    except ValueError:
        return None
    return None


def jj_mm_aaaa(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if len(iso) >= 10 else (f"{iso[5:7]}/{iso[:4]}" if len(iso) >= 7 else iso)


def verifier_fraicheur(points: list[tuple[str, float]], aujourdhui: date, max_jours: int, nom: str) -> None:
    """Refuse une série dont la dernière observation est plus vieille que `max_jours` (série arrêtée ou fichier figé)."""
    if not points:
        raise SourceRefusee(f"{nom} : aucune observation")
    fin = fin_periode(points[-1][0])
    if fin is None:
        raise SourceRefusee(f"{nom} : date illisible ({points[-1][0]})")
    age = (aujourdhui - fin).days
    if age > max_jours:
        raise SourceRefusee(f"{nom} : série arrêtée au {jj_mm_aaaa(points[-1][0])} ({age} jours), jamais présentée comme fraîche")


# ------------------------------------------------------------------ choix entre sources
def choisir(candidats: list[dict]) -> dict | None:
    """Point 3 du lot : garde la valeur la plus RÉCENTE, à récence égale la source la mieux placée
    (institut officiel, puis FRED, puis agrégateur, puis ForexFactory). Candidat : {valeur, origine, periode?, publie?}.
    Récence : fin de la période de référence si les deux la donnent, sinon date de publication (même publication à
    3 jours près : égalité), sinon la priorité seule. -> le candidat retenu, avec « raison_choix »."""
    valides = [c for c in candidats if c and c.get("valeur") is not None]
    if not valides:
        return None

    def rang(c):
        return PRIORITE.get(c.get("origine") or "forexfactory", 9)

    meilleur = valides[0]
    for c in valides[1:]:
        meilleur = _comparer(meilleur, c, rang)
    autres = [c for c in valides if c is not meilleur]
    raison = "seule source" if not autres else ("plus récente" if any(_plus_recent(meilleur, c) for c in autres)
                                               else "même publication : source prioritaire")
    return {**meilleur, "raison_choix": raison}


def _recence(a: dict, b: dict) -> int:
    """>0 si a est plus récent que b, <0 si plus ancien, 0 si indiscernable."""
    fa, fb = fin_periode(a.get("periode")), fin_periode(b.get("periode"))
    if fa and fb and fa != fb:
        return 1 if fa > fb else -1
    if fa and fb:
        return 0
    pa, pb = a.get("publie"), b.get("publie")
    if pa and pb:
        ecart = (date.fromisoformat(str(pa)[:10]) - date.fromisoformat(str(pb)[:10])).days
        return 0 if abs(ecart) <= TOLERANCE_MEME_PUBLICATION_J else (1 if ecart > 0 else -1)
    # Publication connue d'un côté, période seule de l'autre : une période est publiée APRÈS sa fin, en général moins
    # de DELAI_PUBLICATION_MAX_J jours plus tard.
    if pa and fb and not fa:
        jour = date.fromisoformat(str(pa)[:10])
        return -1 if jour < fb else (1 if (jour - fb).days > DELAI_PUBLICATION_MAX_J else 0)
    if pb and fa and not fb:
        return -_recence(b, a)
    return 0


def _plus_recent(a: dict, b: dict) -> bool:
    return _recence(a, b) > 0


def _comparer(a: dict, b: dict, rang) -> dict:
    r = _recence(a, b)
    if r:
        return a if r > 0 else b
    return a if rang(a) <= rang(b) else b


# ------------------------------------------------------------------ collecte du jour (réseau)
URL_BOE_MOIS = "https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/latest-yield-curve-data.zip"
URL_BOE_ARCHIVE = "https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/glcnominalddata.zip"
URL_RBA_F2 = "https://www.rba.gov.au/statistics/tables/csv/f2-data.csv"
URL_RBNZ_B2 = "https://www.rbnz.govt.nz/-/media/project/sites/rbnz/files/statistics/series/b/b2/hb2-daily.xlsx"
URL_SNB_RENDOBLIM = "https://data.snb.ch/api/cube/rendoblim/data/csv/en"
FRAICHEUR_QUOTIDIEN_J = 10
FRAICHEUR_MENSUEL_J = 75
ANNEES_HISTORIQUE = 5


def telecharger(url: str, session, robots: dict) -> bytes:
    """GET honnête, après robots.txt. 403 : refus noté, jamais contourné."""
    ok, pourquoi = robots_autorise(url, session, robots)
    if not ok:
        raise SourceRefusee(pourquoi)
    rep = session.get(url, headers=UA_HONNETE, timeout=120)
    if rep.status_code == 403:
        raise SourceRefusee(f"accès automatisé refusé (403) le {date.today().strftime('%d/%m/%Y')}, jamais contourné")
    if rep.status_code >= 400:
        raise SourceRefusee(f"HTTP {rep.status_code}")
    return rep.content


def _fusion_boe(chemin, mois: dict[int, list], debut: date, session, robots: dict) -> tuple[dict[int, list], str | None]:
    """Historique BoE persistant (data/cache/boe_courbe.json, 5 ans) : complété chaque jour par le fichier du mois ;
    amorcé UNE fois par l'archive complète (39 Mo) s'il ne couvre pas 5 ans. -> (points, note)."""
    import json
    from pathlib import Path
    chemin = Path(chemin)
    try:
        stock = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stock = {}
    points = {m: dict(map(tuple, (stock.get("points") or {}).get(str(m)) or [])) for m in mois}
    note = None
    if not all(points[m] and min(points[m]) <= (debut + timedelta(days=30)).isoformat() for m in mois):
        archive = lire_boe_courbe(telecharger(URL_BOE_ARCHIVE, session, robots), tuple(mois))
        for m, pts in archive.items():
            points[m].update((d, v) for d, v in pts if d >= debut.isoformat())
        note = f"historique amorcé par l'archive BoE le {date.today().strftime('%d/%m/%Y')}"
    for m, pts in mois.items():
        points[m].update(pts)
    limite = debut.isoformat()
    propre = {m: sorted((d, v) for d, v in p.items() if d >= limite) for m, p in points.items()}
    chemin.write_text(json.dumps({"maj": date.today().isoformat(), "source": "Banque d'Angleterre (courbe nominale zéro-coupon)",
                                  "points": {str(m): [[d, v] for d, v in p] for m, p in propre.items()}},
                                 ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return propre, (note or stock.get("note"))


def collecter_fichiers(dossier_cache, aujourdhui: date | None = None, session=None) -> dict:
    """Une requête par fichier et par jour : BoE (courbe nominale), RBA F2, RBNZ B2, BNS « rendoblim ».
    -> {"series": {"GBP|2a": {points, source, frequence}, …}, "refus": {"AUD|2a": raison, …}, "robots": {hôte: décision}}.
    Les refus (robots.txt, 403, série arrêtée) vont dans « refus », jamais dans « erreurs » : le cache du jour n'est
    donc pas recollecté à chaque run (une requête par jour, comme demandé)."""
    import requests
    from pathlib import Path
    aujourdhui = aujourdhui or date.today()
    session = session or requests.Session()
    debut = aujourdhui - timedelta(days=int(365.25 * ANNEES_HISTORIQUE) + 62)
    robots: dict = {}
    sortie: dict = {"series": {}, "refus": {}, "erreurs": [], "notes": {}}

    def ranger(cle, points, source, frequence):
        max_j = FRAICHEUR_MENSUEL_J if frequence == "mensuel" else FRAICHEUR_QUOTIDIEN_J
        try:
            verifier_fraicheur(points, aujourdhui, max_j, source)
            sortie["series"][cle] = {"source": source, "frequence": frequence,
                                     "points": [[d, v] for d, v in points if d >= debut.isoformat()[:len(d)]]}
        except SourceRefusee as exc:
            sortie["refus"][cle] = str(exc)

    # Banque d'Angleterre : 2 et 10 ans (le 10 ans remplace le « par yield » de l'IADB, que robots.txt interdit)
    try:
        mois = lire_boe_courbe(telecharger(URL_BOE_MOIS, session, robots))
        pts, note = _fusion_boe(Path(dossier_cache) / "boe_courbe.json", mois, debut, session, robots)
        if note:
            sortie["notes"]["GBP"] = note
        for m in (2, 10):
            ranger(f"GBP|{m}a", pts[m], f"Banque d'Angleterre (courbe nominale zéro-coupon, {m} ans)", "quotidien")
    except SourceRefusee as exc:
        sortie["refus"]["GBP|2a"] = sortie["refus"]["GBP|10a"] = f"Banque d'Angleterre : {exc}"
    except Exception as exc:  # noqa: BLE001
        sortie["erreurs"].append(f"Banque d'Angleterre : {str(exc)[:120]}")
    # RBA, tableau F2 (CSV) : 2 et 10 ans
    try:
        f2 = lire_rba_f2(telecharger(URL_RBA_F2, session, robots).decode("utf-8", "replace"))
        ranger("AUD|2a", f2["FCMYGBAG2D"], "RBA (tableau F2, obligations d'État 2 ans)", "quotidien")
        ranger("AUD|10a", f2["FCMYGBAG10D"], "RBA (tableau F2, obligations d'État 10 ans)", "quotidien")
    except SourceRefusee as exc:
        sortie["refus"]["AUD|2a"] = sortie["refus"]["AUD|10a"] = f"RBA (tableau F2) : {exc}"
    except Exception as exc:  # noqa: BLE001
        sortie["erreurs"].append(f"RBA (tableau F2) : {str(exc)[:120]}")
    # RBNZ, tableau B2 (xlsx) : 2 et 10 ans
    try:
        b2 = lire_rbnz_b2(telecharger(URL_RBNZ_B2, session, robots))
        ranger("NZD|2a", b2["INM.DG102.NZZCF"], "RBNZ (tableau B2, obligations d'État 2 ans)", "quotidien")
        ranger("NZD|10a", b2["INM.DG110.NZZCF"], "RBNZ (tableau B2, obligations d'État 10 ans)", "quotidien")
    except SourceRefusee as exc:
        sortie["refus"]["NZD|2a"] = sortie["refus"]["NZD|10a"] = f"RBNZ (tableau B2) : {exc}"
    except Exception as exc:  # noqa: BLE001
        sortie["erreurs"].append(f"RBNZ (tableau B2) : {str(exc)[:120]}")
    # BNS : rendements mensuels de la Confédération, 2 ans
    try:
        pts, publication = lire_snb_mensuel(telecharger(URL_SNB_RENDOBLIM, session, robots).decode("utf-8", "replace"))
        ranger("CHF|2a", pts, "BNS (rendements de la Confédération, 2 ans, mensuel)", "mensuel")
        if "CHF|2a" in sortie["refus"] and publication:
            sortie["refus"]["CHF|2a"] += f" ; dernière publication du cube : {jj_mm_aaaa(publication)}"
    except SourceRefusee as exc:
        sortie["refus"]["CHF|2a"] = f"BNS (cube rendoblim) : {exc}"
    except Exception as exc:  # noqa: BLE001
        sortie["erreurs"].append(f"BNS (cube rendoblim) : {str(exc)[:120]}")
    sortie["robots"] = {h: {"statut": r.get("statut")} for h, r in robots.items()}
    sortie["verifie_le"] = aujourdhui.isoformat()
    return sortie


def series_du_jour(dossier_cache, aujourdhui: date | None = None) -> dict:
    """Cache du jour partagé (tableau macro et historiques 5 ans) : une collecte par jour au plus."""
    from core import collecte_cache
    jour = aujourdhui or date.today()
    return collecte_cache.avec_cache("sources_officielles", dossier_cache, jour, True, collecter_fichiers, dossier_cache, jour)


def refus_connus(dossier_cache=None) -> dict[str, str]:
    """Raisons datées des fichiers officiels refusés lors de la dernière collecte (sans réseau) : {"AUD_2a": raison}."""
    import json
    from pathlib import Path
    dossier = Path(dossier_cache or Path(__file__).resolve().parent.parent / "data" / "cache")
    try:
        brut = json.loads((dossier / "collecte_sources_officielles.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    refus = ((brut.get("donnees") or {}).get("refus")) or {}
    return {k.replace("|", "_"): v for k, v in refus.items()}
