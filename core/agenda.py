"""Agenda macro (lot V5, complément) : semaine en cours + semaine suivante, 9 devises. Calcul Python, sans LLM.

Sources, par ordre de préférence (chaque ligne garde la sienne, avec sa date de vérification) :
- calendriers officiels des 9 banques centrales (config.yaml, agenda.reunions : source, URL, date de vérification) ;
- page « mois » ForexFactory déjà lue pour le tableau macro (data/cache/calendrier_mois.json : heure, impact,
  précédent, consensus, réel — aucune requête de plus) ;
- flux public JSON ForexFactory de la semaine (data/cache/scrape_forexfactory.json : consensus) ;
- FRED releases/dates (dates des publications US, une requête par jour, data/cache/collecte_agenda_fred.json) ;
- magasin glissant des évènements publiés et registre macro (prochaine publication, taux actuels).
Une valeur absente est « n/d » avec la raison ; un nom non traduit garde l'anglais (liste dans le résumé du run).
Heure de Paris : zoneinfo gère les changements d'heure (Europe le 25/10, États-Unis le 01/11).
"""
from __future__ import annotations

import json
import logging
import re
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from core import registre_macro as rm, tableau_macro
from core import noms_moteurs as nm
from core import indicateurs_cles
from core import ff_historique

log = logging.getLogger(__name__)

DEVISES = ["USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "CNY"]
BANQUES = {"USD": "Réserve fédérale (Fed)", "EUR": "Banque centrale européenne (BCE)", "GBP": "Banque d'Angleterre (BoE)",
           "JPY": "Banque du Japon (BoJ)", "CHF": "Banque nationale suisse (BNS)", "CAD": "Banque du Canada (BoC)",
           "AUD": "Banque de réserve d'Australie (RBA)", "NZD": "Banque de réserve de Nouvelle-Zélande (RBNZ)",
           "CNY": "Banque populaire de Chine (PBoC)"}
COURTS = {"USD": "Fed", "EUR": "BCE", "GBP": "BoE", "JPY": "BoJ", "CHF": "BNS", "CAD": "BoC", "AUD": "RBA", "NZD": "RBNZ",
          "CNY": "PBoC"}
# Siège de chaque banque (globe de la page Agenda) : latitude, longitude
SIEGES = {"USD": (38.89, -77.05), "EUR": (50.11, 8.70), "GBP": (51.51, -0.09), "JPY": (35.69, 139.77),
          "CHF": (46.95, 7.44), "CAD": (45.42, -75.70), "AUD": (-33.87, 151.21), "NZD": (-41.29, 174.78),
          "CNY": (39.91, 116.36)}
# Paire principale de chaque devise (réaction passée) ; USD : EUR/USD lu à l'envers
PAIRE_PRINCIPALE = {"USD": ("EUR/USD", -1), "EUR": ("EUR/USD", 1), "GBP": ("GBP/USD", 1), "JPY": ("USD/JPY", -1),
                    "CHF": ("USD/CHF", -1), "CAD": ("USD/CAD", -1), "AUD": ("AUD/USD", 1), "NZD": ("NZD/USD", 1),
                    "CNY": ("USD/CNY", -1)}
IMPACTS = {"high": "fort", "medium": "moyen", "low": "faible", "holiday": "férié", "non-economic": "faible"}
POINTS = {"fort": "●●●", "moyen": "●●○", "faible": "●○○"}
TYPES = ("Réunion BC", "Conférence", "Discours", "Grand rendez-vous", "Adjudication", "Chiffre")
DECISION = re.compile(r"federal funds rate|main refinancing rate|deposit facility rate|official bank rate|overnight rate"
                      r"|^cash rate|official cash rate|boj policy rate|snb policy rate|loan prime rate", re.I)
CONFERENCE = re.compile(r"press conference", re.I)
DISCOURS = re.compile(r"\b(speaks|testifies|testimony)\b", re.I)
GRAND = re.compile(r"imf meetings|\bg7\b|\bg20\b|opec|jackson hole|forum on central banking|economic summit|election", re.I)
# Évènement -> engrenage concerné (dossier) ; mots-clés en anglais (titres ForexFactory)
ENGRENAGES = [(2, r"rate|monetary policy|press conference|fomc|minutes|refinancing|lpr|speaks|testifies"),
              (3, r"cpi|ppi|employment|non-farm|unemployment|gdp|pmi|retail|claims|wage|earnings|sentiment|confidence|ism"),
              (8, r"trade balance|crude|oil|current account|opec")]
# Évènement USD -> indicateur du simulateur d'impact (#scenarios/i=…)
SIMULATEUR = [(r"federal funds rate", "fed"), (r"core cpi", "cpi_core_us"), (r"\bcpi\b", "cpi_us"), (r"gdp", "pib_us")]
MIN_CAS = 20
SOURCE_MOIS = "ForexFactory, page « mois » (extraction de page, déjà lue pour le tableau macro)"
SOURCE_SEMAINE = "ForexFactory, flux public JSON de la semaine"
SOURCE_REGISTRE = "registre macro (ForexFactory, prochaine publication)"


def fuseau(nom: str = "Europe/Paris"):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(nom)
    except Exception:  # noqa: BLE001 — base tz absente : approximation (heure d'hiver)
        return timezone(timedelta(hours=1 if nom.startswith("Europe") else 0))


def fuseau_paris():
    return fuseau("Europe/Paris")


def engrenage(titre: str) -> int | None:
    t = titre.lower()
    return next((n for n, motif in ENGRENAGES if re.search(motif, t)), None)


def simulateur(devise: str, titre: str) -> str | None:
    if devise != "USD":
        return None
    t = titre.lower()
    return next((i for motif, i in SIMULATEUR if re.search(motif, t)), None)


def type_evenement(titre: str) -> str:
    if DECISION.search(titre):
        return "Réunion BC"
    if CONFERENCE.search(titre):
        return "Conférence"
    if DISCOURS.search(titre):
        return "Discours"
    if GRAND.search(titre):
        return "Grand rendez-vous"
    return "Chiffre"


# ------------------------------------------------------------------ traduction
class Traducteur:
    """Nom exact, sinon pays + qualificatif + base + unité, sinon discours « <fonction> <Nom> Speaks ». Garde l'anglais
    et le note quand rien ne correspond (résumé du run)."""

    def __init__(self, cfg: dict | None):
        cfg = cfg or {}
        self.exact = cfg.get("traductions") or {}
        self.bases = {**(cfg.get("bases") or {})}
        self.prefixes = sorted((cfg.get("prefixes") or {}).items(), key=lambda kv: -len(kv[0]))
        self.qualifs = sorted((cfg.get("qualificatifs") or {}).items(), key=lambda kv: -len(kv[0]))
        self.suffixes = sorted((cfg.get("suffixes") or {}).items(), key=lambda kv: -len(kv[0]))
        self.orateurs = sorted((cfg.get("orateurs") or {}).items(), key=lambda kv: -len(kv[0]))
        self.non_traduits: set[str] = set()

    def _base(self, texte: str) -> str | None:
        return self.bases.get(texte) or self.exact.get(texte)

    def _discours(self, titre: str) -> str | None:
        m = re.match(r"^(?P<avant>.+?)\s+(?P<verbe>Speaks|Testifies)$", titre)
        if not m:
            return None
        avant, verbe = m["avant"], ("Discours" if m["verbe"] == "Speaks" else "Audition")
        for role, fr in self.orateurs:
            if avant == role:
                return f"{verbe} : {fr}"
            if avant.startswith(role + " "):
                return f"{verbe} de {avant[len(role) + 1:]}, {fr}"
        return None

    def traduire(self, titre: str) -> tuple[str, bool]:
        titre = (titre or "").strip()
        if titre in self.exact:
            return self.exact[titre], True
        discours = self._discours(titre)
        if discours:
            return discours, True
        reste, pays, qualif, suffixe = titre, "", "", ""
        for en, fr in self.prefixes:
            if reste.startswith(en):
                reste, pays = reste[len(en):], fr
                break
        for en, fr in self.qualifs:
            if reste.startswith(en):
                reste, qualif = reste[len(en):], fr
                break
        for en, fr in self.suffixes:
            if reste.endswith(en):
                reste, suffixe = reste[: -len(en)], fr
                break
        base = self._base(reste)
        if base:
            texte = f"{pays}{base}{suffixe}" + (f", {qualif}" if qualif else "")
            return texte[0].upper() + texte[1:], True
        self.non_traduits.add(titre)
        return titre, False


# ------------------------------------------------------------------ lecture des valeurs
def nombre(v) -> tuple[float | None, str | None]:
    """'4.00%' -> (4.0, None) ; '<1.25%' -> (1.25, '<') ; illisible -> (None, None)."""
    return tableau_macro.lire_taux(v)


_RE_VOTES = re.compile(r"^\s*\d+\s*-\s*\d+(?:\s*-\s*\d+)*\s*$")


def est_taux(valeur) -> bool:
    """Valeur exprimée en % (« 4.00% », « <1.25% ») ; une répartition de votes « 7-0-2 » n'en est pas une."""
    t = str(valeur or "")
    return "%" in t and not _RE_VOTES.match(t.replace("%", ""))


def texte_votes(consensus, precedent) -> str | None:
    """« votes attendus 7-0-2, précédent 3-0-6 » : affiché tel quel, jamais converti en badge de taux."""
    if not consensus or not _RE_VOTES.match(str(consensus)):
        return None
    return f"votes attendus {consensus}" + (f", précédent {precedent}" if precedent and _RE_VOTES.match(str(precedent)) else "")


def badge_decision(consensus, reference) -> dict | None:
    """Décision de banque centrale : « hausse / baisse / statu quo attendu » si le consensus diffère du taux actuel."""
    if not est_taux(consensus) or not est_taux(reference):   # lot V7.1 : seules des valeurs en % donnent un badge de taux
        return None
    c, bc = nombre(consensus)
    r, br = nombre(reference)
    if c is None or r is None:
        return None
    if bc or br:   # taux publié comme une borne (BoJ « <1,25 % ») : comparaison seulement si les deux sont identiques
        return {"sens": "statu_quo", "texte": "statu quo attendu", "pb": 0} if (c, bc) == (r, br) else None
    pb = round((c - r) * 100)
    if pb > 0:
        return {"sens": "hausse", "texte": "hausse attendue", "pb": pb}
    if pb < 0:
        return {"sens": "baisse", "texte": "baisse attendue", "pb": pb}
    return {"sens": "statu_quo", "texte": "statu quo attendu", "pb": 0}


# ------------------------------------------------------------------ fenêtre et semaine de référence
def fenetre(maintenant: datetime) -> tuple[datetime, datetime]:
    """Du lundi de la semaine en cours (00:00, Paris) au dimanche de la semaine suivante inclus."""
    paris = fuseau_paris()
    jour = maintenant.astimezone(paris).date()
    lundi = jour - timedelta(days=jour.weekday())
    debut = datetime(lundi.year, lundi.month, lundi.day, tzinfo=paris)
    return debut, debut + timedelta(days=14)


def semaine_reference(maintenant: datetime) -> tuple[str, str]:
    """Semaine « cette semaine » du globe : la semaine en cours, ou la suivante le week-end."""
    jour = maintenant.astimezone(fuseau_paris()).date()
    lundi = jour - timedelta(days=jour.weekday()) + (timedelta(days=7) if jour.weekday() >= 5 else timedelta(0))
    return lundi.isoformat(), (lundi + timedelta(days=6)).isoformat()


# ------------------------------------------------------------------ construction des lignes
class Agenda:
    def __init__(self, config: dict | None, maintenant: datetime):
        self.cfg = (config or {}).get("agenda") or {}
        self.trad = Traducteur(self.cfg)
        self.non_marche = set(self.cfg.get("non_marche") or [])
        self.maintenant = maintenant
        self.paris = fuseau_paris()
        self.debut, self.fin = fenetre(maintenant)
        self.lignes: dict[tuple, dict] = {}
        self.discrets: dict[tuple, dict] = {}

    def dans_fenetre(self, quand: datetime) -> bool:
        return self.debut <= quand.astimezone(self.paris) < self.fin

    def ajouter(self, devise: str, titre_en: str, quand: datetime, impact: str, precedent=None, consensus=None, publie=None,
                source: str = "", heure_connue: bool = True, verifie_le: str | None = None, titre_fr: str | None = None,
                type_force: str | None = None, extra: dict | None = None) -> dict | None:
        if devise not in DEVISES or not self.dans_fenetre(quand):
            return None
        local = quand.astimezone(self.paris)
        jour = local.date().isoformat()
        impact_fr = IMPACTS.get(str(impact or "").lower(), "n/d")
        if titre_en in self.non_marche or impact_fr == "férié":
            texte, _ = self.trad.traduire(titre_en)
            d = self.discrets.setdefault((jour, texte), {"date_paris": jour, "texte": texte, "texte_en": titre_en, "devises": [], "source": source,
                                                         "type": "Férié" if impact_fr == "férié" else "Hors marché",
                                                         "iso_utc": quand.astimezone(timezone.utc).isoformat(timespec="minutes"),
                                                         "heure_paris": "journée", "impact": impact_fr, "ff": []})
            if devise not in d["devises"]:
                d["devises"].append(devise)
            if extra and extra.get("ff_id"):
                d["ff"].append({"devise": devise, "ff_id": extra["ff_id"], "ff_url": extra.get("ff_url")})
            return None
        cle = (devise, jour, titre_en.lower())
        if cle in self.lignes:   # même évènement vu par une autre source : on complète sans écraser
            e = self.lignes[cle]
            for champ, v in (("precedent", precedent), ("consensus", consensus), ("publie", publie)):
                if e.get(champ) in (None, "") and v not in (None, ""):
                    e[champ] = v
                    e["sources_champs"][champ] = source
            if source not in e["sources"]:
                e["sources"].append(source)
            return e
        fr, ok = (titre_fr, True) if titre_fr else self.trad.traduire(titre_en)
        typ = type_force or type_evenement(titre_en)
        impact_fr, releve = indicateurs_cles.relever(devise, titre_en, impact_fr)   # lot V14 (V13.1)
        sans_heure = not heure_connue or (local.hour, local.minute) == (0, 0)
        e = {"iso_utc": quand.astimezone(timezone.utc).isoformat(timespec="minutes"), "date_paris": jour,
             "heure_paris": "journée" if sans_heure else local.strftime("%H:%M"), "heure_connue": not sans_heure,
             "devise": devise, "evenement": fr, "evenement_en": titre_en, "traduit": ok, "type": typ,
             "impact": impact_fr, "points": POINTS.get(impact_fr, "○○○"),
             "precedent": precedent or None, "consensus": consensus or None, "publie": publie or None,
             "source": source, "sources": [source], "sources_champs": {}, "verifie_le": verifie_le,
             "engrenage": engrenage(titre_en), "simulateur": simulateur(devise, titre_en)}
        e["sources_champs"] = {c: source for c in ("precedent", "consensus", "publie") if e[c]}
        if releve:
            e["impact_releve"] = releve
        if extra:
            e.update(extra)
        self.lignes[cle] = e
        return e

    def chercher(self, devise: str, jour: str, motif: re.Pattern | str) -> dict | None:
        motif = re.compile(motif, re.I) if isinstance(motif, str) else motif
        return next((e for (d, j, t), e in self.lignes.items() if d == devise and j == jour and motif.search(t)), None)


def _quand_ff(iso: str) -> datetime | None:
    try:
        return datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None


FF = "https://www.forexfactory.com"
MOIS_FF = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
FUSEAU_LIEN_FF = "Europe/Paris"
# Vérifié le 26/11/2026 (une requête, outils/verifier_lien_ff.py) : ForexFactory écrit le jour du lien « day= » dans le
# fuseau de CELUI QUI LIT la page (441 liens sur 441 à la date de Paris depuis un poste en France ; date de New York pour
# les runners GitHub). Le lien est donc construit à la date de Paris, celle du lecteur du site, avec l'identifiant.


def lien_ff(ff_id, dateline=None, url: str | None = None, fuseau: str = FUSEAU_LIEN_FF) -> str | None:
    """Lot V14 (A1.1) : lien d'une publication sur ForexFactory,
    https://www.forexfactory.com/calendar?day=nov25.2026#detail=<id>, jour à la date de Paris. Sans date : le lien fourni
    par la page (« url »), tel quel ; sans identifiant : la page du jour ; rien : None."""
    if dateline is None:
        if url and str(url).startswith("/"):
            return FF + str(url)
        return str(url) if url and str(url).startswith("http") else None
    if not ff_id and url:
        m = re.search(r"#detail=(\d+)", str(url))
        ff_id = int(m.group(1)) if m else None
    j = datetime.fromtimestamp(int(dateline), tz=timezone.utc).astimezone(_zone(fuseau)).date()
    jour = f"{MOIS_FF[j.month - 1]}{j.day}.{j.year}"
    return f"{FF}/calendar?day={jour}" + (f"#detail={ff_id}" if ff_id else "")


def _zone(nom: str):
    from zoneinfo import ZoneInfo
    return ZoneInfo(nom)


def _extra_ff(it: dict) -> dict:
    x = {"ff_id": it.get("id"), "ff_url": lien_ff(it.get("id"), it.get("dateline"), it.get("url")), "ff_ebase": it.get("ebase_id")}
    if it.get("revision"):
        x["revision"] = it["revision"]
    if it.get("reel") and it.get("reel_vu_le"):
        x["publie_releve"] = {"source": SOURCE_MOIS, "le": it["reel_vu_le"]}
    return x


def _depuis_mois(ag: Agenda, mois: list[dict] | None, verifie_le: str | None) -> None:
    for it in mois or []:
        if not it.get("dateline") or not it.get("nom"):
            continue
        quand = datetime.fromtimestamp(int(it["dateline"]), tz=timezone.utc)
        devise = str(it.get("devise") or "").upper()
        if devise == "ALL":   # lot V14 (A1.4) : réunions de l'OPEP+, G20… gardées avec la pastille « Événement »
            _evenement_global(ag, it, quand)
            continue
        ag.ajouter(devise, str(it["nom"])[:150], quand, it.get("impact") or "",
                   it.get("precedent"), it.get("prevision"), it.get("reel"), SOURCE_MOIS, verifie_le=verifie_le,
                   extra=_extra_ff(it))


def _evenement_global(ag: Agenda, it: dict, quand: datetime) -> None:
    if not ag.dans_fenetre(quand):
        return
    local = quand.astimezone(ag.paris)
    texte, _ = ag.trad.traduire(str(it["nom"]))
    ag.discrets[(local.date().isoformat(), texte)] = {
        "date_paris": local.date().isoformat(), "heure_paris": local.strftime("%H:%M"), "iso_utc": quand.isoformat(timespec="minutes"),
        "texte": texte, "texte_en": it.get("nom"), "devises": ["Toutes"], "type": "Événement",
        "impact": IMPACTS.get(str(it.get("impact") or "").lower(), "n/d"), "source": SOURCE_MOIS,
        "ff": [{"devise": "All", "ff_id": it.get("id"), "ff_url": lien_ff(it.get("id"), it.get("dateline"), it.get("url"))}]}


def _depuis_semaine(ag: Agenda, ff_brut: str | None, verifie_le: str | None) -> None:
    try:
        items = json.loads(ff_brut) if ff_brut else []
    except ValueError:
        items = []
    for it in items:
        quand = _quand_ff(it.get("date"))
        if quand is None:
            continue
        ag.ajouter(str(it.get("country", "")).upper(), str(it.get("title", ""))[:150], quand, str(it.get("impact", "")),
                   it.get("previous") or None, it.get("forecast") or None, it.get("actual") or None, SOURCE_SEMAINE,
                   verifie_le=verifie_le)


def _depuis_glissants(ag: Agenda, glissants: list[dict] | None) -> None:
    for g in glissants or []:
        if not g.get("reel"):
            continue
        for (d, j, t), e in ag.lignes.items():
            if d == g.get("devise") and t == str(g.get("evenement", "")).lower() and j == g.get("date") and not e["publie"]:
                e["publie"] = g["reel"]
                e["sources_champs"]["publie"] = "magasin glissant des publications (ForexFactory)"


def _depuis_registre(ag: Agenda, registre: dict | None) -> None:
    for cle_case, case in ((registre or {}).get("cases") or {}).items():
        prev = case.get("prevision") or {}
        if not prev.get("dateline"):
            continue
        quand = datetime.fromtimestamp(int(prev["dateline"]), tz=timezone.utc)
        devise = case.get("devise") or cle_case.split("|")[0]
        titre = str(prev.get("nom_ff") or case.get("indicateur"))
        actuel = case.get("actuel") or {}
        e = ag.ajouter(devise, titre, quand, str(prev.get("impact") or ""),
                       None if actuel.get("origine") else actuel.get("valeur"), prev.get("valeur"), None, SOURCE_REGISTRE)
        if e is not None and actuel.get("origine") and e.get("precedent") is None:   # USD : taux effectif FRED (DFF)
            e["raison_precedent"] = f"valeur du registre = {actuel.get('source') or 'valeur de repli'}, pas la dernière publication"


LIENS_SOURCES = [("FRED", "https://fred.stlouisfed.org/releases/calendar"),
                 ("TreasuryDirect", "https://www.treasurydirect.gov/auctions/upcoming/")]
GLOBAUX = re.compile(r"opec|opep|jmmc|g20|g7", re.I)


def rapprocher_ff(ag: Agenda, mois: list[dict] | None) -> list[dict]:
    """Lot V14 (A1.1) : lignes sans identifiant ForexFactory (le 25/11 : 4 sur 170).
    - registre macro dont la date de prochaine publication est périmée (BOJ Core CPI au 24/11 alors que ForexFactory l'a
      déplacé au 25/11) : même devise et même nom à moins de 10 jours -> doublon retiré si la ligne ForexFactory existe,
      sinon identifiant repris ;
    - grand rendez-vous de la configuration (réunion de l'OPEP+) : événement « All » de ForexFactory à moins de 3 jours ;
    - sources officielles absentes de ForexFactory (FRED, TreasuryDirect) : pas d'identifiant, raison et lien de la source.
    -> journal des rapprochements."""
    journal = []
    par_nom: dict[tuple, list[dict]] = {}
    for it in mois or []:
        if it.get("dateline") and it.get("nom"):
            par_nom.setdefault((str(it.get("devise") or "").upper(), str(it["nom"]).strip().lower()), []).append(it)
    ids = {e.get("ff_id") for e in ag.lignes.values() if e.get("ff_id")}
    for cle_l, e in list(ag.lignes.items()):
        if e.get("ff_id"):
            continue
        t = datetime.fromisoformat(e["iso_utc"])
        cands = [it for it in par_nom.get((e["devise"], str(e.get("evenement_en") or "").strip().lower()), [])
                 if abs(int(it["dateline"]) - t.timestamp()) <= 10 * 86400]
        if not cands and e.get("type") == "Grand rendez-vous" and GLOBAUX.search(f"{e.get('evenement')} {e.get('evenement_en')}"):
            mot = "jmmc" if re.search("jmmc", f"{e.get('evenement')} {e.get('evenement_en')}", re.I) else None
            cands = [it for (dv, nom), l in par_nom.items() if dv == "ALL" and GLOBAUX.search(nom) and (not mot or mot in nom)
                     for it in l if abs(int(it["dateline"]) - t.timestamp()) <= 3 * 86400]
        if cands:
            it = min(cands, key=lambda x: abs(int(x["dateline"]) - t.timestamp()))
            quand_ff = datetime.fromtimestamp(int(it["dateline"]), tz=timezone.utc)
            if it.get("id") in ids and str(it.get("devise")).upper() != "ALL":
                del ag.lignes[cle_l]
                journal.append({"evenement": f"{e['devise']} {e.get('evenement_en')}", "date": e["date_paris"], "action": "doublon retiré",
                                "raison": f"date périmée ({e['sources'][0]}) : ForexFactory la publie le "
                                          f"{quand_ff.astimezone(ag.paris).strftime('%d/%m à %H:%M')} (identifiant {it.get('id')})"})
                continue
            e.update(_extra_ff(it))
            if str(it.get("devise")).upper() == "ALL":   # le rendez-vous prend l'heure ForexFactory, plus précise
                local = quand_ff.astimezone(ag.paris)
                e.update(iso_utc=quand_ff.isoformat(timespec="minutes"), date_paris=local.date().isoformat(),
                         heure_paris=local.strftime("%H:%M"), heure_connue=True, devises_concernees=e.get("devises_concernees"))
                for k in [k for k, d in ag.discrets.items() if any(x.get("ff_id") == it.get("id") for x in d.get("ff") or [])]:
                    ag.discrets.pop(k, None)
            ids.add(it.get("id"))
            journal.append({"evenement": f"{e['devise']} {e.get('evenement_en')}", "date": e["date_paris"], "action": "identifiant repris",
                            "raison": f"rapproché de « {it.get('nom')} » ({it.get('devise')}, identifiant {it.get('id')})"})
            continue
        src = e.get("source") or ""
        e["ff_id"], e["ff_url"] = None, None
        e["ff_raison"] = f"absent du calendrier ForexFactory : publication annoncée par {src.split(' (')[0] or 'une autre source'}"
        e["lien_source"] = next((u for k, u in LIENS_SOURCES if k in src), None)
        journal.append({"evenement": f"{e['devise']} {e.get('evenement_en')}", "date": e["date_paris"], "action": "sans identifiant",
                        "raison": e["ff_raison"]})
    return journal


SOURCES_GELEES = {SOURCE_MOIS, SOURCE_REGISTRE}   # dates lues sur la page « mois », fermée (403) depuis le 03/12


def semaine_du_flux(ff_brut: str | None, paris) -> tuple[str, str] | None:
    """Lundi et dimanche (Paris) de la semaine couverte par le flux public JSON, sinon None."""
    try:
        items = json.loads(ff_brut) if ff_brut else []
    except ValueError:
        return None
    jours = sorted(q.astimezone(paris).date() for q in (_quand_ff(it.get("date")) for it in items) if q)
    if not jours:
        return None
    lundi = jours[-1] - timedelta(days=jours[-1].weekday())
    return lundi.isoformat(), (lundi + timedelta(days=6)).isoformat()


def trier_page_gelee(ag: Agenda, ff_brut: str | None) -> list[dict]:
    """Lot V19 (partie 3), page « mois » fermée : le flux JSON fait foi pour la semaine qu'il couvre ; une ligne venue
    seulement de la page gelée y est retirée (aucune confirmation par un calendrier officiel). Les semaines suivantes,
    une date venue seulement de la page gelée porte « date à confirmer ». -> journal des retraits."""
    couverte = semaine_du_flux(ff_brut, ag.paris)
    journal = []
    for cle, e in list(ag.lignes.items()):
        if not set(e.get("sources") or []) <= SOURCES_GELEES:
            continue
        if couverte and couverte[0] <= e["date_paris"] <= couverte[1]:
            del ag.lignes[cle]
            journal.append({"evenement": f"{e['devise']} {e.get('evenement_en')}", "date": e["date_paris"], "action": "retirée",
                            "raison": "date lue seulement sur la page « mois » gelée (403 depuis le 03/12), absente du flux de la "
                                      "semaine et d'un calendrier officiel"})
        else:
            e["date_a_confirmer"] = True
            e["raison_date"] = "date lue sur la page « mois » ForexFactory avant sa fermeture (403, 03/12) ; à confirmer par le flux de la semaine"
    return journal


def nommer_feries(ag: Agenda) -> None:
    """« Jour férié » (ForexFactory : Bank Holiday) -> nom du jour férié quand il est connu (Thanksgiving le 26/11)."""
    try:
        from core.documentaire import jours_feries
    except Exception:  # noqa: BLE001
        return
    cache: dict[int, dict] = {}
    pays = {"USD": "États-Unis", "JPY": "Japon", "GBP": "Royaume-Uni", "EUR": "zone euro", "CHF": "Suisse", "CAD": "Canada",
            "AUD": "Australie", "NZD": "Nouvelle-Zélande", "CNY": "Chine"}
    for d in ag.discrets.values():
        if d.get("type") != "Férié":
            continue
        a = int(d["date_paris"][:4])
        noms = cache.setdefault(a, jours_feries(a)).get(d["date_paris"]) or []
        cibles = [pays.get(x, x) for x in d.get("devises") or []]
        nom = next((n for n in noms if any(c in n for c in cibles)), None) or (noms[0] if noms and len(cibles) > 1 else None)
        d["nom_ferie"] = nom or f"Jour férié ({', '.join(cibles)})"


RETARD_PREVISIONS_H = 24


def fraicheur_previsions(maj: str | None, maintenant: datetime) -> dict:
    """Lot V16.2 : date de la dernière lecture de la page « mois » ForexFactory (prévisions et précédents) ; alerte au-delà
    de 24 h (les 27 et 28/11, aucune lecture : les 100 publications du 30/11 au 04/12 sont restées sans prévision)."""
    if not maj:
        return {"maj": None, "retard_h": None, "alerte": True, "texte": "Prévisions : page « mois » ForexFactory jamais lue"}
    try:
        t = datetime.fromisoformat(str(maj))
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return {"maj": maj, "retard_h": None, "alerte": True, "texte": f"Prévisions : date de lecture illisible ({maj})"}
    h = round((maintenant - t).total_seconds() / 3600, 1)
    p = t.astimezone(fuseau_paris())
    return {"maj": t.isoformat(timespec="minutes"), "retard_h": h, "alerte": h > RETARD_PREVISIONS_H,
            "texte": f"Prévisions mises à jour le {p:%d/%m} à {p:%H:%M}" + (f" : plus de {RETARD_PREVISIONS_H} h sans lecture" if h > RETARD_PREVISIONS_H else "")}


def page_mois_fermee(dossier_cache: str | Path, seuil: int = 2) -> str | None:
    """Lot V19 (2.6) : date depuis laquelle la page « mois » ForexFactory est fermée par le site (403, liste persistante de
    core/scraping), sinon None. Jamais contournée."""
    try:
        b = json.loads((Path(dossier_cache) / "blacklist_403.json").read_text(encoding="utf-8")).get("forexfactory_mois") or {}
    except (OSError, ValueError):
        return None
    return b.get("derniere") if int(b.get("compteur") or 0) >= seuil else None


def heures_hors_week_end(debut: datetime, fin: datetime) -> float:
    """V19.1 (27/12) : heures écoulées de debut à fin, samedis et dimanches (UTC) exclus. Le flux de la semaine n'est lu que
    par les runs des jours ouvrés : un week-end sans lecture n'est pas un retard (bandeau orange tout le week-end du 26/12)."""
    debut, fin = debut.astimezone(timezone.utc), fin.astimezone(timezone.utc)
    total, t = 0.0, debut
    while t < fin:
        bout = min(fin, datetime.combine(t.date() + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc))
        if t.weekday() < 5:
            total += (bout - t).total_seconds()
        t = bout
    return total / 3600


def fraicheur_sources_agenda(semaine_lu: str | None, ferme_depuis: str, maintenant: datetime) -> dict:
    """Lot V19 (2.6) : la page « mois » est fermée ; phrase exacte du bandeau : prévisions de la semaine lues dans le flux
    public (date et heure), réels lus aux sources officielles. Alerte si le flux de la semaine a plus de 24 h."""
    ferme = f"page « mois » fermée par le site (403) depuis le {ferme_depuis[8:10]}/{ferme_depuis[5:7]}"
    try:
        t = datetime.fromisoformat(str(semaine_lu))
        t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return {"maj": None, "retard_h": None, "alerte": True, "page_mois": ferme,
                "texte": f"Prévisions de la semaine : flux public ForexFactory non lu ; réels lus aux sources officielles ; {ferme}"}
    h = round((maintenant - t).total_seconds() / 3600, 1)
    ho = round(heures_hors_week_end(t, maintenant), 1)   # V19.1 : le week-end ne compte pas
    p = t.astimezone(fuseau_paris())
    heure = f" à {p:%H:%M}" if "T" in str(semaine_lu) else ""
    return {"maj": t.isoformat(timespec="minutes"), "retard_h": h, "retard_hors_week_end_h": ho, "alerte": ho > RETARD_PREVISIONS_H,
            "page_mois": ferme,
            "texte": f"Prévisions de la semaine lues dans le flux public ForexFactory le {p:%d/%m}{heure}, réels lus aux sources officielles"
                     + (f" ; plus de {RETARD_PREVISIONS_H} h (hors week-end) sans lecture du flux" if ho > RETARD_PREVISIONS_H else "")}


def texte_precedent(precedent, revision) -> str | None:
    """« précédent 49,3, révisé 49,5 » : ForexFactory donne dans « previous » la valeur publiée à l'origine et dans
    « revision » la valeur révisée (vérifié sur 22 cas sur 23 du calendrier du 25/11 : « previous » = réel publié le mois
    d'avant)."""
    if precedent in (None, ""):
        return None
    t = f"précédent {_fr_txt(precedent)}"
    if revision not in (None, "") and str(revision) != str(precedent):
        t += f", révisé {_fr_txt(revision)}"
    return t


def _fr_txt(v) -> str:
    t = re.sub(r"(\d)\.(\d)", r"\1,\2", str(v))
    return re.sub(r"(\d)%", r"\1 %", t)


def dates_reunions(cfg_bc: dict | None, debut: date, fin: date) -> list[date]:
    """Dates officielles (config) entre debut et fin inclus ; PBoC : le 20 du mois, reporté au lundi si week-end."""
    cfg_bc = cfg_bc or {}
    if cfg_bc.get("regle") == "lpr_20":
        sortie, a, m = [], debut.year, debut.month
        while date(a, m, 1) <= fin:
            d = date(a, m, 20)
            d += timedelta(days=(7 - d.weekday()) % 7 if d.weekday() >= 5 else 0)
            if debut <= d <= fin:
                sortie.append(d)
            a, m = (a + 1, 1) if m == 12 else (a, m + 1)
        return sortie
    return [date.fromisoformat(str(d)) for d in cfg_bc.get("dates") or [] if debut <= date.fromisoformat(str(d)) <= fin]


def _depuis_officiels(ag: Agenda, reunions: dict) -> None:
    """Chaque réunion officielle de la fenêtre : confirme la ligne ForexFactory du jour, ou crée la ligne."""
    for devise, cfg_bc in (reunions or {}).items():
        for d in dates_reunions(cfg_bc, ag.debut.date(), (ag.fin - timedelta(days=1)).date()):
            jour = d.isoformat()
            officiel = {"source": cfg_bc.get("source"), "url": cfg_bc.get("url"), "verifie_le": cfg_bc.get("verifie_le"),
                        "statut": cfg_bc.get("statut"), "note": cfg_bc.get("note")}
            existante = ag.chercher(devise, jour, DECISION)
            if existante:
                existante["officiel"] = officiel
                continue
            heure, connue = (cfg_bc.get("heure") or "12:00"), bool(cfg_bc.get("heure"))
            quand = datetime.fromisoformat(f"{jour}T{heure}").replace(tzinfo=fuseau(cfg_bc.get("fuseau") or "UTC"))
            nom = "LPR 1 an (PBoC)" if cfg_bc.get("regle") == "lpr_20" else f"Décision de politique monétaire ({COURTS[devise]})"
            e = ag.ajouter(devise, f"{COURTS[devise]} policy decision", quand, "high", source=cfg_bc.get("source") or "",
                           heure_connue=connue, verifie_le=cfg_bc.get("verifie_le"), titre_fr=nom, type_force="Réunion BC",
                           extra={"officiel": officiel, "engrenage": 2})
            if e is not None and not connue:
                e["raison_heure"] = "heure donnée par ForexFactory la semaine de la réunion"


def _depuis_fred(ag: Agenda, fred: dict | None, cfg_fred: dict | None) -> None:
    for r in (fred or {}).get("dates") or []:
        conf = (cfg_fred or {}).get(r.get("release_name"))
        if not conf:
            continue
        nom, impact, motif = conf[0], conf[1], conf[2] if len(conf) > 2 else conf[0]
        jour = r.get("date")
        existante = ag.chercher("USD", jour, motif)
        if existante:
            existante.setdefault("confirme_par", []).append(f"FRED releases/dates : {r['release_name']}")
            continue
        quand = datetime.fromisoformat(f"{jour}T00:00").replace(tzinfo=fuseau("America/New_York"))
        e = ag.ajouter("USD", r["release_name"], quand, {"fort": "high", "moyen": "medium"}.get(impact, "low"),
                       source="FRED releases/dates (calendrier des publications)", heure_connue=False,
                       verifie_le=(fred or {}).get("collecte_le"), titre_fr=nom, type_force="Chiffre")
        if e is not None:
            e["raison_heure"] = "FRED donne la date, pas l'heure (ForexFactory la donne la semaine de la publication)"
            e["raison_consensus"] = "consensus publié par ForexFactory la semaine de la publication"


def _depuis_tresor(ag: Agenda, tresor: dict | None) -> None:
    """Adjudications du Trésor US (TreasuryDirect, API officielle) : Notes, Bonds et TIPS ; Bills écartés (trop nombreux,
    peu d'effet de marché). Heure de clôture des offres compétitives, heure de New York."""
    for t in (tresor or {}).get("adjudications") or []:
        if t.get("type") not in ("Note", "Bond", "TIPS"):
            continue
        try:
            h = datetime.strptime(t.get("heure") or "1:00 PM", "%I:%M %p")
            quand = datetime.fromisoformat(f"{t['date']}T{h:%H:%M}").replace(tzinfo=fuseau("America/New_York"))
        except (KeyError, ValueError):
            continue
        long_terme = t.get("duree", "").startswith(("10-", "20-", "30-")) or t.get("type") == "Bond"
        nom = f"Adjudication du Trésor US : {t['type'].replace('Bond', 'obligation').replace('Note', 'note')} {t.get('duree', '')}".strip()
        ag.ajouter("USD", f"Treasury {t.get('type')} {t.get('duree')} auction", quand, "medium" if long_terme else "low",
                   source="TreasuryDirect (adjudications à venir, API officielle)", verifie_le=(tresor or {}).get("collecte_le"),
                   titre_fr=nom.replace("-Year", " ans").replace("-Week", " semaines"), type_force="Adjudication",
                   extra={"engrenage": 4})


def _depuis_grands(ag: Agenda, grands: list[dict] | None) -> list[dict]:
    """Grands rendez-vous : dans l'agenda s'ils tombent dans la fenêtre ; tous ceux à venir dans la liste à part."""
    a_venir = []
    aujourd = ag.maintenant.astimezone(ag.paris).date().isoformat()
    for g in grands or []:
        if str(g.get("fin") or g["date"]) < aujourd:
            continue
        a_venir.append({k: g.get(k) for k in ("date", "fin", "titre", "devises", "statut", "source", "verifie_le")})
        quand = datetime.fromisoformat(f"{g['date']}T00:00").replace(tzinfo=ag.paris)
        for devise in (g.get("devises") or ["USD"])[:1]:
            deja = ag.chercher(devise, g["date"], GRAND)   # même rendez-vous déjà vu par ForexFactory : on le complète
            if deja:
                deja.update({"evenement": g["titre"], "statut_source": g.get("statut"), "devises_concernees": g.get("devises"),
                             "officiel": {"source": g.get("source"), "verifie_le": g.get("verifie_le"), "statut": g.get("statut")}})
                continue
            ag.ajouter(devise, g["titre"], quand, "high", source=g.get("source") or "", heure_connue=False,
                       verifie_le=g.get("verifie_le"), titre_fr=g["titre"], type_force="Grand rendez-vous",
                       extra={"statut_source": g.get("statut"), "devises_concernees": g.get("devises")})
    return sorted(a_venir, key=lambda g: g["date"])


# ------------------------------------------------------------------ écart réel contre consensus (finition n°1)
MOTS_INDICATEURS = [(r"unemployment rate", "chomage"), (r"claimant|unemployment claims", "chomage"),
                    (r"core cpi|trimmed|median cpi|common cpi", "cpi_core"), (r"\bcpi\b", "cpi"), (r"gdp", "pib"),
                    (r"manufacturing pmi", "pmi_manufacturier"), (r"services pmi|non-manufacturing pmi|ivey", "pmi_services"),
                    (r"employment change|non-farm", "emploi"), (r"retail sales|household spending", "ventes_detail"),
                    (r"trade balance", "balance_commerciale"), (r"rate$|policy rate|cash rate|refinancing", "taux_directeur")]


def _indicateur(e: dict, cfg_tm: dict) -> str | None:
    """Indicateur du registre d'un évènement : correspondance ForexFactory exacte, sinon mots-clés."""
    nom = e.get("evenement_en", "")
    for ind, par_devise in (cfg_tm.get("correspondances") or {}).items():
        for f in ((par_devise or {}).get(e.get("devise")) or {}).get("ff") or []:
            if f.get("nom", "").lower() == nom.lower():
                return ind
    return next((ind for motif, ind in MOTS_INDICATEURS if re.search(motif, nom, re.I)), None)


def ecart(publie, consensus, indicateur: str | None, cfg_tm: dict, type_evt: str | None = None,
          index_hist: dict | None = None, devise: str | None = None, evenement_en: str | None = None,
          date_pub: str | None = None) -> dict | None:
    """Réel contre consensus : sens (au-dessus / en dessous / conforme), écart dans l'unité publiée, écart en écarts
    habituels de l'indicateur (σ, échelle du registre) ; favorable à la devise selon le sens de la variable (chômage :
    inverse) ; « marqué » si |écart| ≥ 0,5 point ou ≥ 1 σ."""
    p, c = nombre(publie)[0], nombre(consensus)[0]
    if p is None or c is None:
        return None
    d = round(p - c, 4)
    pourcent = str(publie).strip().endswith("%")
    suffixe = (str(publie).strip()[-1] if str(publie).strip()[-1:] in "KMBT" else "")
    cfg_ind = ((cfg_tm.get("indicateurs") or {}).get(indicateur) or {}) if indicateur else {}
    echelle = cfg_ind.get("echelle_surprise_absolue") if suffixe and cfg_ind.get("echelle_surprise_absolue") else cfg_ind.get("echelle_surprise")
    base_z, raison_z = ("registre", None) if echelle else (None, None)
    if suffixe and cfg_ind.get("echelle_surprise_absolue"):
        mult = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}[suffixe]
        z = round(d * mult / float(echelle), 2)
    elif echelle and not (suffixe and not pourcent):
        z = round(d / float(echelle), 2)
    else:
        # Lot V13 (D1, D2) : échelle du registre absente, ou en points de % pour un chiffre en milliers : écart habituel
        # des écarts historiques au consensus (même publication, sinon sa famille), dans l'unité réelle
        from core import surprises
        zh = surprises.z_publication(publie, consensus, devise, evenement_en, index_hist or {}, date_pub) if index_hist is not None else {"z": None, "raison": "archive des publications absente"}
        z, echelle = zh["z"], zh.get("echelle")
        base_z, raison_z = zh.get("base"), zh.get("raison")
    inverse = cfg_ind.get("sens") == "inverse"
    sens = "conforme" if d == 0 else "au-dessus" if d > 0 else "en dessous"
    if type_evt == "Réunion BC" and pourcent:
        pb = round(d * 100)
        texte = "conforme au consensus" if pb == 0 else f"{'au-dessus' if pb > 0 else 'en dessous'} du consensus ({pb:+d} pb)"
    else:
        u = " pt" if pourcent else suffixe
        texte = "conforme au consensus" if d == 0 else f"{sens} du consensus ({d:+g}{u}{f', {z:+.1f} σ' if z is not None else ''})"
    return {"sens": sens, "ecart": d, "unite": "point" if pourcent else (suffixe or "unité"), "z": z, "indicateur": indicateur,
            "favorable": None if d == 0 else ((d > 0) != inverse), "inverse": inverse,
            "marque": d != 0 and ((pourcent and abs(d) >= 0.5) or (z is not None and abs(z) >= 1)),
            "texte": re.sub(r"-(?=\d)", "−", texte.replace(".", ",")), "echelle": echelle, "base_z": base_z, "raison_z": raison_z}


NOMS_ENGRENAGES = {1: "thème", 2: "politique monétaire", 3: "données économiques", 4: "politique budgétaire",
                   5: "marchés", 6: "géopolitique", 7: "flux", 8: "offre"}
# Indicateur (registre) -> clé de la lecture classique du simulateur et variable des scénarios (rapport du jour)
LIENS_INDICATEURS = {("USD", "pib"): ("pib_us", None), ("USD", "cpi"): ("cpi_us", "surprise_cpi_us"),
                     ("USD", "cpi_core"): ("cpi_core_us", "surprise_cpi_us"), ("USD", "taux_directeur"): ("fed", None)}


def pourquoi(ag: "Agenda", config: dict) -> None:
    """Lot V6 : « Pourquoi c'est important » (une ligne Python) sur chaque évènement fort : devises touchées (lecture
    classique du simulateur), engrenage et scénario du rapport du jour dont une condition dépend de cette publication."""
    cfg_tm = config.get("tableau_macro") or {}
    lc = (config.get("simulateur") or {}).get("lecture_classique") or {}
    scen = ((config.get("rapport") or {}).get("scenarios")) or []
    for e in ag.lignes.values():
        if e.get("impact") != "fort":
            continue
        ind = _indicateur(e, cfg_tm)
        cle_lc, var = LIENS_INDICATEURS.get((e["devise"], ind), (None, None))
        if e["devise"] == "USD" and re.search(r"PCE", e.get("evenement_en") or ""):
            var = "surprise_pce_us"
        autres = [d for d in (lc.get(cle_lc) or {}) if d != e["devise"]][:4]
        morceaux = [e["devise"] + (f" et par ricochet {', '.join(autres)}" if autres else "")]
        if e.get("engrenage"):
            morceaux.append(nm.avec_explication(e["engrenage"]))
        elif e.get("type") == "Réunion BC":
            morceaux.append(nm.avec_explication(2))
        titres = [x["titre"] for x in scen if var and any(c[0] == var for c in x.get("conditions") or [])]
        if titres:
            morceaux.append(f"scénario « {titres[0]} »")
        e["pourquoi"] = "Pourquoi c'est important : " + " · ".join(morceaux) + "."


def ecarts(ag: "Agenda", cfg_tm: dict, archive_surprises: dict | None = None) -> None:
    from core import surprises
    index = surprises.ecarts_archives(archive_surprises) if archive_surprises is not None else None
    for e in ag.lignes.values():
        if e.get("publie") and e.get("consensus"):
            e["ecart"] = ecart(e["publie"], e["consensus"], _indicateur(e, cfg_tm), cfg_tm, e.get("type"),
                               index, e.get("devise"), e.get("evenement_en"), e.get("date_paris"))


# ------------------------------------------------------------------ statut de chaque chiffre
PROVISOIRE = re.compile(r"\b(advance|prelim|flash)\b", re.I)
# Évènement USD -> série ALFRED dont les millésimes disent si la publication précédente a été révisée
REVISION_ALFRED = [(r"non-farm", "PAYEMS"), (r"gdp", "GDP"), (r"\bcpi\b", "CPIAUCSL")]


def statuts(ag: Agenda, revisions: dict | None) -> None:
    """Statut de chaque chiffre : estimation (consensus), provisoire (1re estimation, flash, prélim.), révisé (millésime
    ALFRED changé, ou révision publiée par ForexFactory), confirmé (valeur publiée définitive ou confirmée par l'institut)."""
    rev = (revisions or {}).get("series") or {}
    for e in ag.lignes.values():
        s = {}
        if e.get("consensus"):
            s["consensus"] = "estimation"
        if e.get("publie"):
            s["publie"] = "provisoire" if PROVISOIRE.search(e.get("evenement_en", "")) else "confirmé"
        if e.get("precedent"):
            serie = next((sid for motif, sid in REVISION_ALFRED if e["devise"] == "USD" and re.search(motif, e.get("evenement_en", ""), re.I)), None)
            r = ((rev.get(serie) or {}).get("avant_derniere" if e.get("publie") else "derniere")) if serie else None
            if e.get("revision") or (r and r.get("revise")):
                s["precedent"] = "révisé"
                e["revision_detail"] = e.get("revision") or r.get("detail")
            else:
                s["precedent"] = "confirmé"
        e["statuts"] = s


# ------------------------------------------------------------------ réaction passée
def _reaction_simulateur(e: dict, impact: dict | None) -> dict | None:
    couple = ((impact or {}).get("couples") or {}).get(f"{e['simulateur']}|USD") if e.get("simulateur") else None
    sc = (couple or {}).get("scenarios") or {}
    if not sc.get("hausse|1") or not sc.get("baisse|1"):
        return None
    cote = {}
    for nom, s in (("au_dessus", sc["hausse|1"].get("demain") or {}), ("au_dessous", sc["baisse|1"].get("demain") or {})):
        cote[nom] = {"n": s.get("n"), "mediane": s.get("mediane"), "wilson": s.get("borne_wilson_90"),
                     "faible": (s.get("n") or 0) < MIN_CAS}
    return {"mesure": "force de l'USD (panier), séance suivante, en %", "cote": cote,
            "source": "simulateur d'impact : publications ALFRED sur 15-20 ans et cours sur 5 ans",
            "lien": f"#scenarios/i={e['simulateur']}",
            "lecture": "au-dessus / au-dessous de la publication précédente (variation de la publication)"}


def _reaction_archive(e: dict, archive: dict | None, series: dict) -> dict | None:
    paire, sens = PAIRE_PRINCIPALE[e["devise"]]
    pts = series.get(paire) or []
    if not pts:
        return None
    dates = [d for d, _ in pts]
    valeurs = dict(pts)
    cas = {"au_dessus": [], "au_dessous": []}
    for p in ((archive or {}).get("publications") or {}).values():
        if p.get("devise") != e["devise"] or str(p.get("nom", "")).lower() != e["evenement_en"].lower():
            continue
        r, _ = nombre(p.get("reel"))
        ref, _ = nombre(p.get("prevision") or p.get("precedent"))
        if r is None or ref is None or r == ref:
            continue
        j = p.get("date")
        avant = [d for d in dates if d <= j]
        apres = [d for d in dates if d > j]
        if not avant or not apres:
            continue
        var = sens * (valeurs[apres[0]] / valeurs[avant[-1]] - 1) * 100
        cas["au_dessus" if r > ref else "au_dessous"].append(var)
    if not cas["au_dessus"] and not cas["au_dessous"]:
        return None
    from core.impact import borne_basse_wilson
    cote = {}
    for nom, vs in cas.items():
        attendu = 1 if nom == "au_dessus" else -1
        cote[nom] = {"n": len(vs), "mediane": round(statistics.median(vs), 3) if vs else None,
                     "wilson": borne_basse_wilson(sum(1 for v in vs if v * attendu > 0), len(vs)) if vs else None,
                     "faible": len(vs) < MIN_CAS}
    return {"mesure": f"force de la devise lue sur {paire}, séance suivante, en %", "cote": cote,
            "source": "archive des publications du site (depuis le 24/10/2026) et cours sur 5 ans",
            "lien": "#scenarios", "lecture": "réel au-dessus / au-dessous du consensus (ou du précédent sans consensus)"}


def reactions(ag: Agenda, impact: dict | None, archive: dict | None, series: dict) -> None:
    for e in ag.lignes.values():
        if e["impact"] != "fort" or e["type"] not in ("Chiffre", "Réunion BC"):
            continue
        r = _reaction_simulateur(e, impact) or _reaction_archive(e, archive, series)
        e["reaction"] = r
        if r is None:
            e["raison_reaction"] = ("pas d'historique des publications passées pour cet évènement (ALFRED ne couvre que "
                                    "les États-Unis ; archive du site commencée le 24/10/2026)")


# ------------------------------------------------------------------ lot V18b : pertinence et scénarios
INDICATEURS_CLES = {"taux_directeur", "cpi", "cpi_core", "pib", "emploi", "chomage"}   # décision de taux, inflation, PIB, emploi
# Même famille reconnue par le nom ForexFactory quand l'indicateur n'a pas de ligne au tableau macro (PCE, payrolls…)
MOTS_CLES = re.compile(r"\b(cpi|pce|inflation|gdp|non-farm|payrolls|employment change|unemployment rate)\b", re.I)
MOTS_DECISION = re.compile(r"\b(funds rate|policy rate|cash rate|bank rate|overnight rate|refinancing rate|loan prime rate|interest rate decision)\b", re.I)


MIN_CAS_REACTION = 5


def pertinence(e: dict, indicateur: str | None) -> dict | None:
    """Score de 0 à 99 (fonction pure, testée) pour les publications d'impact moyen et fort : base 55 (fort) ou 30
    (moyen) ; +20 pour une décision de taux, une inflation, un PIB ou un emploi ; + min(25, |réaction médiane| × 120 +
    min(10, nombre de cas / 4)) quand une réaction passée existe (le côté le plus parlant) ; plafond 99."""
    if e.get("impact") not in ("fort", "moyen"):
        return None
    note = 55 if e["impact"] == "fort" else 30
    nom = str(e.get("evenement_en") or "")
    decision = e.get("type") == "Réunion BC" and (indicateur == "taux_directeur" or bool(MOTS_DECISION.search(nom)))
    cle = decision or (e.get("type") != "Réunion BC" and (indicateur in INDICATEURS_CLES - {"taux_directeur"} or bool(MOTS_CLES.search(nom))))
    morceaux = [f"impact {e['impact']}"]
    if cle:
        note += 20
        morceaux.append("publication qui déplace les anticipations de taux")
    cote = ((e.get("reaction") or {}).get("cote")) or {}
    meilleur = None
    for c in cote.values():
        # lot V19 (partie 3) : la réaction passée ne compte qu'à partir de 5 cas
        if c and (c.get("n") or 0) >= MIN_CAS_REACTION and c.get("mediane") is not None:
            bonus = min(25.0, abs(c["mediane"]) * 120 + min(10.0, c["n"] / 4))
            if meilleur is None or bonus > meilleur[0]:
                meilleur = (bonus, c)
    if meilleur:
        note += meilleur[0]
        m = meilleur[1]["mediane"]
        morceaux.append(f"réaction passée de {'+' if m > 0 else '−' if m < 0 else ''}{abs(m):.2f} % sur {meilleur[1]['n']} cas".replace(".", ","))
    note = min(99, int(round(note)))
    return {"note": note, "pourquoi": ", ".join(morceaux) + ".", "cle": bool(cle)}


def scenarios(e: dict) -> list[dict]:
    """Deux lignes : réel au-dessus / en dessous de la prévision, réaction médiane la séance suivante (Python)."""
    cote = ((e.get("reaction") or {}).get("cote")) or {}
    sortie = []
    for cle, libelle in (("au_dessus", "Au-dessus de la prévision"), ("au_dessous", "En dessous de la prévision")):
        c = cote.get(cle) or {}
        if not c.get("n") or c.get("mediane") is None:
            sortie.append({"cas": libelle, "mediane": None, "n": 0, "texte": "pas d'historique"})
            continue
        m = c["mediane"]
        sortie.append({"cas": libelle, "mediane": m, "n": c["n"], "faible": c["n"] < 10,
                       "texte": f"{'+' if m > 0 else '−' if m < 0 else ''}{abs(m):.2f} %".replace(".", ","),
                       "note": "trop peu pour conclure" if c["n"] < 10 else None})
    return sortie


def pertinences(ag: "Agenda", cfg_tm: dict) -> None:
    for e in ag.lignes.values():
        p = pertinence(e, _indicateur(e, cfg_tm))
        if p:
            e["pertinence"] = p
            e["scenarios"] = scenarios(e)


# ------------------------------------------------------------------ banques centrales
def _references_taux(registre: dict | None, macro: dict | None, taux_off: dict | None = None) -> dict[str, dict]:
    """Taux actuel servant de référence au badge : registre ; USD : borne haute de la fourchette cible (FRED DFEDTARU),
    car ForexFactory publie la décision de la Fed comme une borne haute. Lot V19 : taux officiel lu à jour en priorité
    (BCE : refinancement, comparé au refinancement de ForexFactory)."""
    refs = {}
    for devise in DEVISES:
        actuel = (((registre or {}).get("cases") or {}).get(rm.cle("taux_directeur", devise)) or {}).get("actuel") or {}
        if actuel.get("valeur") and not actuel.get("origine"):
            refs[devise] = {"valeur": actuel["valeur"], "source": f"registre macro ({actuel.get('source') or 'ForexFactory'})",
                            "date": actuel.get("date_pub")}
    haute = (((macro or {}).get("series") or {}).get("fed_cible_haute")) or {}
    if haute.get("valeur") is not None:
        refs["USD"] = {"valeur": f"{float(haute['valeur']):.2f}%", "source": "FRED (DFEDTARU, borne haute de la fourchette cible)",
                       "date": haute.get("date")}
    for devise, t in (taux_off or {}).items():
        if t.get("statut") != "a_jour" or t.get("dernier_lu") is None:
            continue
        v = ((t.get("secondaire") or {}).get("valeur") if devise == "EUR" else t["dernier_lu"])
        if v is not None:
            refs[devise] = {"valeur": f"{float(v):.2f}%", "source": (t.get("secondaire") or {}).get("source") if devise == "EUR" else t.get("source"),
                            "date": t.get("date_decision") or t.get("date_effet")}
    return refs


def badges(ag: Agenda, refs: dict[str, dict]) -> None:
    for e in ag.lignes.values():
        if e["type"] != "Réunion BC":
            continue
        ref = e.get("precedent") or (refs.get(e["devise"]) or {}).get("valeur")
        b = badge_decision(e.get("consensus"), ref)
        votes = texte_votes(e.get("consensus"), e.get("precedent"))
        if votes:
            e["votes"] = votes
        if b:
            b["reference"] = ref
            b["source_reference"] = "précédent publié" if e.get("precedent") else (refs.get(e["devise"]) or {}).get("source")
        e["badge"] = b
        if b is None:
            e["raison_badge"] = ("consensus non publié" if not e.get("consensus") else
                                 "taux publié comme une borne : pas de comparaison chiffrée" if "<" in str(e.get("consensus")) + str(ref)
                                 else "taux actuel n/d")


def taux_principal(devise: str, actuel: dict, macro: dict | None) -> dict:
    """Taux affiché et son type. Fed : fourchette cible (FRED DFEDTARL / DFEDTARU) ; BCE : taux de dépôt automatique
    (FRED ECBDFR ou API de la BCE), le refinancement du registre en information secondaire ; sinon le registre."""
    series = (macro or {}).get("series") or {}
    if devise == "USD":
        bas, haut = series.get("fed_cible_basse") or {}, series.get("fed_cible_haute") or {}
        if bas.get("valeur") is not None and haut.get("valeur") is not None:
            return {"texte": f"{bas['valeur']:.2f}–{haut['valeur']:.2f}%", "valeur": haut["valeur"], "type": "fourchette cible",
                    "source": "FRED (DFEDTARL / DFEDTARU)", "date": haut.get("date"),
                    "secondaire": f"taux effectif {actuel.get('valeur')}" if actuel.get("valeur") else None}
    if devise == "EUR":
        dep = ((macro or {}).get("taux_directeurs") or {}).get("EUR") or {}
        if dep.get("type") == "dépôt" and dep.get("taux") is not None:
            return {"texte": f"{dep['taux']:.2f}%", "valeur": dep["taux"], "type": "dépôt", "source": dep.get("source"),
                    "date": dep.get("date"),
                    "secondaire": f"refinancement {actuel.get('valeur')} (registre macro)" if actuel.get("valeur") else None}
        return {"texte": actuel.get("valeur"), "valeur": None, "type": "refinancement",
                "source": actuel.get("source"), "date": actuel.get("date_pub"),
                "secondaire": None, "raison": "taux de dépôt n/d (ECBDFR et API BCE indisponibles) : refinancement affiché"}
    return {"texte": actuel.get("valeur"), "valeur": None, "type": "taux directeur", "source": actuel.get("source"),
            "date": actuel.get("date_pub"), "secondaire": None}


def appliquer_taux_officiel(ligne: dict, t: dict | None, cfg_bc: dict | None, macro: dict | None = None) -> None:
    """Lot V19 (2.2) : taux de la banque lu à sa source officielle (BRI en secours) ; date de décision et date d'effet
    distinctes ; une réunion passée non lue n'affiche jamais l'ancien taux comme à jour."""
    if not t or t.get("statut") == "nd":
        if t:
            ligne["raison_taux_officiel"] = t.get("raison")
        return
    commun = {"statut_taux": t["statut"], "date_decision": t.get("date_decision"), "date_effet": t.get("date_effet"),
              "texte_decision": t.get("texte_decision"), "valeur_bri": t.get("valeur_bri"), "date_bri": t.get("date_bri"),
              "controle_bri": t.get("controle_bri"), "derniere_donnee_taux": t.get("derniere_donnee")}
    ligne.update(commun)
    if t["statut"] == "non_lue":
        ligne.update(taux=None, borne=None, taux_texte=t["texte"], raison_taux=t.get("raison"), source_taux=t.get("source"),
                     date_taux=t.get("reunion"), variation_pb=None, date_variation=None,
                     raison_variation=f"{t['texte']} : variation n/d")
        return
    v = t["dernier_lu"]
    ligne.update(taux=v, borne=None, source_taux=t.get("source"), date_taux=t.get("date_decision") or t.get("date_effet"), raison_taux=None)
    if ligne["devise"] != "USD" or not ligne.get("taux_texte") or "–" not in str(ligne.get("taux_texte")):
        ligne["taux_texte"] = f"{v:.2f}%"
    if ligne["devise"] == "USD":   # le taux effectif (FRED DFF), jamais la borne haute présentée comme « effectif »
        dff = ((macro or {}).get("taux_directeurs") or {}).get("USD") or {}
        ligne["taux_secondaire"] = f"taux effectif {dff['taux']:.2f}% (FRED DFF, {dff.get('date')})" if dff.get("taux") is not None else None
    if ligne["devise"] == "EUR":
        s = t.get("secondaire") or {}
        ligne["type_taux"] = "dépôt"
        ligne["taux_secondaire"] = f"refinancement {s['valeur']:.2f}% ({s.get('source')})" if s.get("valeur") is not None else None
    if t.get("date_effet") and t.get("valeur_avant") is not None:
        effet = date.fromisoformat(t["date_effet"])
        avant = [d for d in dates_reunions(cfg_bc or {}, effet - timedelta(days=90), effet) if d <= effet]
        ligne["variation_pb"] = round((v - t["valeur_avant"]) * 100)
        ligne["date_variation"] = max(avant).isoformat() if avant else t["date_effet"]
        ligne["raison_variation"] = None


def banques_centrales(registre: dict | None, config: dict | None, ag: Agenda, refs: dict[str, dict],
                      macro: dict | None = None, taux_off: dict | None = None) -> list[dict]:
    infos = tableau_macro.infos_taux(registre or {}, DEVISES)
    officiels = ((config or {}).get("agenda") or {}).get("reunions") or {}
    aujourd = ag.maintenant.astimezone(ag.paris).date()
    sem_debut, sem_fin = semaine_reference(ag.maintenant)
    sortie = []
    for devise in DEVISES:
        case = ((registre or {}).get("cases") or {}).get(rm.cle("taux_directeur", devise)) or {}
        actuel = case.get("actuel") or {}
        valeur, borne = tableau_macro.lire_taux(actuel.get("valeur"))
        i = infos.get(devise) or {}
        cfg_bc = officiels.get(devise) or {}
        reunions = [{"date": d.isoformat(), "source": cfg_bc.get("source"), "statut": cfg_bc.get("statut")}
                    for d in dates_reunions(cfg_bc, aujourd, aujourd + timedelta(days=400))]
        if not reunions and i.get("prochaine") and all(r["date"] != i["prochaine"][:10] for r in reunions) and i["prochaine"][:10] >= aujourd.isoformat():
            reunions.append({"date": i["prochaine"][:10], "source": "registre macro (ForexFactory)", "statut": "secondaire"})
        reunions = sorted(reunions, key=lambda r: r["date"])[:3]
        prochaine = reunions[0]["date"] if reunions else None
        # La décision de taux, jamais le décompte des votes (BoE « MPC Official Bank Rate Votes » : consensus « 7-0-2 »)
        candidates = [e for e in ag.lignes.values() if e["devise"] == devise and e["type"] == "Réunion BC"
                      and e["date_paris"] == prochaine and not re.search(r"vote", e.get("evenement_en") or "", re.I)]
        ligne = next((e for e in candidates if re.search(r"rate|taux", e.get("evenement_en") or e.get("evenement") or "", re.I)),
                     candidates[0] if candidates else None)
        tp = taux_principal(devise, actuel, macro)
        if tp.get("valeur") is not None:
            valeur, borne = tp["valeur"], None
        sortie.append({
            "devise": devise, "banque": BANQUES[devise], "court": COURTS[devise], "siege": SIEGES[devise],
            "taux": valeur, "borne": borne, "taux_texte": tp.get("texte") or actuel.get("valeur"), "type_taux": tp["type"],
            "taux_secondaire": tp.get("secondaire"), "raison_taux": tp.get("raison"),
            "date_taux": tp.get("date") or actuel.get("date_pub"),
            "source_taux": tp.get("source") or actuel.get("source"), "reference_badge": refs.get(devise),
            "variation_pb": i.get("variation_pb"),
            "date_variation": i.get("date_decision") if i.get("variation_pb") is not None else None,
            "raison_variation": i.get("raison_variation"), "prochaine": prochaine,
            "heure_prochaine": (ligne or {}).get("heure_paris"),
            "cette_semaine": bool(prochaine and sem_debut <= prochaine <= sem_fin),
            "consensus_prochaine": (ligne or {}).get("consensus"), "badge": (ligne or {}).get("badge"),
            "reunions": reunions, "calendrier": {k: cfg_bc.get(k) for k in ("source", "url", "verifie_le", "statut", "note")},
            "raison_reunions": None if len(reunions) >= 3 else
            (cfg_bc.get("note") or "calendrier officiel au-delà non publié") + " : réunions suivantes n/d"})
        appliquer_taux_officiel(sortie[-1], (taux_off or {}).get(devise), cfg_bc, macro)
    return sortie


# ------------------------------------------------------------------ calcul d'ensemble
def calculer(ff_brut: str | None, glissants: list[dict] | None, registre: dict | None, config: dict | None,
             maintenant: datetime | None = None, mois: list[dict] | None = None, fred: dict | None = None,
             impact: dict | None = None, archive: dict | None = None, series: dict | None = None,
             macro: dict | None = None, verifs: dict | None = None, tresor: dict | None = None,
             revisions: dict | None = None, archive_surprises: dict | None = None,
             historique_ff: dict | None = None, taux_off: dict | None = None, mois_ferme: str | None = None) -> dict:
    maintenant = maintenant or datetime.now(timezone.utc)
    ag = Agenda(config, maintenant)
    cfg = ag.cfg
    verifs = verifs or {}
    _depuis_mois(ag, mois, verifs.get("mois"))
    _depuis_semaine(ag, ff_brut, verifs.get("semaine"))
    _depuis_glissants(ag, glissants)
    _depuis_registre(ag, registre)
    _depuis_officiels(ag, cfg.get("reunions") or {})
    _depuis_fred(ag, fred, cfg.get("fred_publications") or {})
    _depuis_tresor(ag, tresor)
    grands = _depuis_grands(ag, cfg.get("grands_rendez_vous"))
    rapprochements = rapprocher_ff(ag, mois)
    retires_gele = trier_page_gelee(ag, ff_brut) if mois_ferme else []   # lot V19 (partie 3)
    refs = _references_taux(registre, macro, taux_off)
    badges(ag, refs)
    reactions(ag, impact, archive, series or {})
    pertinences(ag, (config or {}).get("tableau_macro") or {})   # lot V18b
    for e in ag.lignes.values():   # lot V19 : date venue seulement de la page gelée : pas de pertinence
        if e.get("date_a_confirmer"):
            e.pop("pertinence", None)
            e.pop("scenarios", None)
    statuts(ag, revisions)
    ecarts(ag, (config or {}).get("tableau_macro") or {}, archive_surprises)
    pourquoi(ag, config or {})
    for e in ag.lignes.values():
        if not e.get("consensus"):
            e.setdefault("raison_consensus", "pas de consensus publié" if e["type"] in ("Chiffre", "Réunion BC") else
                         "sans objet (pas un chiffre)")
        e["sources_champs"] = e.get("sources_champs") or {}
        # Lot V14 : précédent et valeur révisée dans le bon sens ; historique des 6 dernières valeurs ; relevé du réel
        e["precedent_texte"] = texte_precedent(e.get("precedent"), e.get("revision"))
        if e["type"] == "Chiffre":
            e["historique"] = ff_historique.historique(e["devise"], e.get("evenement_en"), e["iso_utc"][:10],
                                                       archive_surprises, historique_ff)
        if e.get("publie") and not e.get("publie_releve"):
            src = e["sources_champs"].get("publie") or e.get("source")
            le = verifs.get("semaine") if src == SOURCE_SEMAINE else verifs.get("mois") if src == SOURCE_MOIS else None
            e["publie_releve"] = {"source": src, "le": le}
    evts = sorted(ag.lignes.values(), key=lambda e: e["iso_utc"])
    nommer_feries(ag)
    jours = []
    for k in range(14):
        d = (ag.debut.date() + timedelta(days=k)).isoformat()
        du_jour = [e for e in evts if e["date_paris"] == d]
        disc = [v for (j, _), v in ag.discrets.items() if j == d]
        if du_jour or disc or (ag.debut.date() + timedelta(days=k)).weekday() < 5:
            jours.append({"date": d, "evenements": du_jour, "discrets": disc,
                          "n_forts": sum(1 for e in du_jour if e["impact"] == "fort")})
    comptes = {t: sum(1 for e in evts if e["type"] == t) for t in TYPES}
    sem_debut, sem_fin = semaine_reference(maintenant)
    consensus_ok = bool(ff_brut) or bool(mois)
    return {"genere_le": maintenant.isoformat(timespec="seconds"), "fuseau": "Europe/Paris",
            "debut": ag.debut.date().isoformat(), "fin": (ag.fin - timedelta(days=1)).date().isoformat(),
            "semaine_reference": {"debut": sem_debut, "fin": sem_fin},
            "aujourdhui": maintenant.astimezone(ag.paris).date().isoformat(),
            "jours": jours, "n_evenements": len(evts), "comptes": comptes,
            "n_forts": sum(1 for e in evts if e["impact"] == "fort"),
            "banques_centrales": banques_centrales(registre, config, ag, refs, macro, taux_off),
            "grands_rendez_vous": grands, "grands_rendez_vous_absents": cfg.get("grands_rendez_vous_absents"),
            "prises_de_parole": [e for e in evts if e["type"] in ("Discours", "Conférence")],
            "non_traduits": sorted(ag.trad.non_traduits),
            "consensus": {"source": "ForexFactory", "etat": "fonctionne" if consensus_ok else "n/d",
                          "raison": None if consensus_ok else "flux ForexFactory non collecté (ni semaine ni page « mois »)",
                          "attribution": "Consensus : ForexFactory (flux public JSON de la semaine et page « mois »)"},
            "sources": {"mois": {"evenements": len(mois or []), "verifie_le": verifs.get("mois")},
                        "semaine": {"present": bool(ff_brut), "verifie_le": verifs.get("semaine")},
                        "fred": {"dates": len((fred or {}).get("dates") or []), "erreurs": (fred or {}).get("erreurs") or [],
                                 "verifie_le": (fred or {}).get("collecte_le")},
                        "officiels": {d: {k: c.get(k) for k in ("source", "verifie_le", "statut")}
                                      for d, c in (cfg.get("reunions") or {}).items()}},
            "raison_vide": None if evts else "aucune source de calendrier disponible",
            "rapprochements_ff": rapprochements + retires_gele,
            "previsions": (fraicheur_sources_agenda(verifs.get("semaine"), mois_ferme, maintenant) if mois_ferme
                           else fraicheur_previsions(verifs.get("mois"), maintenant)),
            "ff": {"avec_lien": sum(1 for e in evts if e.get("ff_url")), "sans_lien": sum(1 for e in evts if not e.get("ff_url")),
                   "format_lien": "https://www.forexfactory.com/calendar?day=<mois><jour>.<année>#detail=<identifiant>",
                   "historique": ff_historique.etat(historique_ff or {}, maintenant.date())},
            "note": "Valeur publiée dès qu'elle existe dans les données collectées. Aide à la décision, jamais un ordre."}


def prochain_rendez_vous(agenda_donnees: dict | None, impacts=("fort",)) -> dict | None:
    """Premier évènement à fort impact, à venir, rattaché à un engrenage (cockpit : « peut faire basculer »)."""
    maintenant = datetime.now(timezone.utc).isoformat(timespec="minutes")
    a_venir = (agenda_donnees or {}).get("aujourdhui") is not None
    for j in (agenda_donnees or {}).get("jours") or []:
        for e in j["evenements"]:
            if e["impact"] in impacts and e.get("engrenage") and not e.get("publie") and (not a_venir or e["iso_utc"] >= maintenant):
                return e
    return None


# ------------------------------------------------------------------ caches et collectes
def lire_caches(racine: Path) -> tuple[str | None, list[dict]]:
    cache = Path(racine) / "data" / "cache"
    try:
        ff = json.loads((cache / "scrape_forexfactory.json").read_text(encoding="utf-8")).get("contenu")
    except (OSError, ValueError):
        ff = None
    try:
        glissants = json.loads((cache / "evenements_glissants.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        glissants = []
    return ff, glissants if isinstance(glissants, list) else []


def _lire_json(chemin: Path) -> dict | list | None:
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def memoriser_mois(evenements: list[dict], dossier_cache: str | Path, maintenant: datetime | None = None) -> None:
    """Page « mois » ForexFactory déjà lue (tableau macro) : garde les évènements de -14 j à +60 j pour l'agenda, sans
    requête de plus ; archive les publications (réel) pour la réaction passée."""
    maintenant = maintenant or datetime.now(timezone.utc)
    chemin = Path(dossier_cache) / "calendrier_mois.json"
    ancien = _lire_json(chemin) or {}
    bas, haut = (maintenant - timedelta(days=14)).timestamp(), (maintenant + timedelta(days=60)).timestamp()
    garde = {str(e.get("id") or (e.get("devise"), e.get("nom"), e.get("dateline"))): e for e in ancien.get("evenements") or []}
    lu_le = maintenant.isoformat(timespec="minutes")
    for e in evenements or []:
        if e.get("dateline"):
            k = str(e.get("id") or (e.get("devise"), e.get("nom"), e.get("dateline")))
            avant = garde.get(k) or {}
            # Lot V14 : identifiant, lien et identifiant de type ForexFactory gardés jusqu'à agenda.json ; heure à laquelle
            # le réel a été relevé pour la première fois (fraîcheur affichée sur le site)
            garde[k] = {**{c: e.get(c) for c in ("id", "devise", "nom", "impact", "dateline", "reel", "prevision", "precedent",
                                                  "revision", "url", "ebase_id")},
                        "reel_vu_le": (avant.get("reel_vu_le") if avant.get("reel") == e.get("reel") and avant.get("reel_vu_le") else
                                       lu_le if e.get("reel") else None)}
    liste = sorted((e for e in garde.values() if bas <= int(e["dateline"]) <= haut), key=lambda e: int(e["dateline"]))
    chemin.write_text(json.dumps({"maj": maintenant.isoformat(timespec="seconds"), "evenements": liste}, ensure_ascii=False),
                      encoding="utf-8")
    archiver_publications(evenements, Path(dossier_cache).parent / "archives" / "publications.json")


def archiver_publications(evenements: list[dict], chemin: Path) -> None:
    archive = _lire_json(chemin) or {}
    pubs = archive.get("publications") or {}
    for e in evenements or []:
        if not e.get("reel") or not e.get("dateline") or str(e.get("impact", "")).lower() not in ("high", "medium"):
            continue
        jour = datetime.fromtimestamp(int(e["dateline"]), tz=timezone.utc).date().isoformat()
        pubs[f"{e.get('devise')}|{e.get('nom')}|{jour}"] = {"devise": e.get("devise"), "nom": e.get("nom"), "date": jour,
                                                           "reel": e.get("reel"), "prevision": e.get("prevision"),
                                                           "precedent": e.get("precedent"), "impact": str(e.get("impact", "")).lower(),
                                                           "revision": e.get("revision")}
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps({"debut": archive.get("debut") or date.today().isoformat(), "publications": pubs},
                                 ensure_ascii=False, indent=0), encoding="utf-8")


def collecter_fred(cle: str, aujourdhui: date, jours: int = 15) -> dict:
    """FRED releases/dates : UNE requête (dates des publications US à venir, sans heure)."""
    import requests
    from core.secrets import masquer_secrets
    if not cle:
        return {"dates": [], "erreurs": ["FRED_API_KEY absente"], "collecte_le": aujourdhui.isoformat()}
    try:
        rep = requests.get("https://api.stlouisfed.org/fred/releases/dates",
                           params={"api_key": cle, "file_type": "json", "realtime_start": aujourdhui.isoformat(),
                                   "realtime_end": (aujourdhui + timedelta(days=jours)).isoformat(),
                                   "include_release_dates_with_no_data": "true", "sort_order": "asc", "limit": 1000},
                           timeout=30)
        rep.raise_for_status()
        dates = [{"date": d["date"], "release_name": d["release_name"]} for d in rep.json().get("release_dates", [])]
        return {"dates": dates, "erreurs": [], "collecte_le": aujourdhui.isoformat()}
    except Exception as exc:  # noqa: BLE001
        return {"dates": [], "erreurs": [masquer_secrets(str(exc))[:200]], "collecte_le": aujourdhui.isoformat()}


def collecter_tresor(aujourdhui: date) -> dict:
    """TreasuryDirect : adjudications annoncées à venir (API officielle, une requête par jour)."""
    import requests
    from core.secrets import masquer_secrets
    try:
        rep = requests.get("https://www.treasurydirect.gov/TA_WS/securities/upcoming", params={"format": "json"},
                           headers={"User-Agent": "agents-forex/1.0"}, timeout=30)
        rep.raise_for_status()
        sortie = [{"type": x.get("securityType"), "duree": x.get("securityTerm"), "date": str(x.get("competitiveAuctionCloseDate"))[:10],
                   "heure": x.get("competitiveAuctionCloseTime"), "cusip": x.get("cusip")} for x in rep.json()]
        return {"adjudications": sortie, "erreurs": [], "collecte_le": aujourdhui.isoformat()}
    except Exception as exc:  # noqa: BLE001
        return {"adjudications": [], "erreurs": [masquer_secrets(str(exc))[:200]], "collecte_le": aujourdhui.isoformat()}


def collecter_revisions(cle: str, aujourdhui: date) -> dict:
    """ALFRED : la dernière observation publiée a-t-elle changé d'un millésime à l'autre ? (3 séries, 3 requêtes)."""
    import requests
    from core.secrets import masquer_secrets
    sortie = {"series": {}, "erreurs": [], "collecte_le": aujourdhui.isoformat()}
    if not cle:
        sortie["erreurs"].append("FRED_API_KEY absente")
        return sortie
    for sid in ("PAYEMS", "GDP", "CPIAUCSL"):
        try:
            rep = requests.get("https://api.stlouisfed.org/fred/series/observations",
                               params={"series_id": sid, "api_key": cle, "file_type": "json", "realtime_start": (aujourdhui - timedelta(days=120)).isoformat(),
                                       "realtime_end": "9999-12-31", "observation_start": (aujourdhui - timedelta(days=200)).isoformat()}, timeout=30)
            rep.raise_for_status()
            sortie["series"][sid] = analyser_millesimes(rep.json().get("observations") or [])
        except Exception as exc:  # noqa: BLE001
            sortie["erreurs"].append(f"{sid} : {masquer_secrets(str(exc))[:150]}")
    return sortie


def analyser_millesimes(observations: list[dict]) -> dict:
    """Observations ALFRED (plusieurs millésimes par période) -> révision de la dernière et de l'avant-dernière période.
    Avant une publication, son « précédent » est la dernière période ; après, c'est l'avant-dernière, que la
    publication a pu réviser."""
    par_periode: dict[str, list] = {}
    for o in observations:
        if o.get("value") not in (".", None):
            par_periode.setdefault(o["date"], []).append((o["realtime_start"], o["value"]))
    periodes = sorted(par_periode)

    def etat(p):
        valeurs = [v for _, v in sorted(par_periode[p])]
        return {"periode": p, "revise": len(set(valeurs)) > 1,
                "detail": f"période {p} : {valeurs[0]} puis {valeurs[-1]} (ALFRED)" if len(set(valeurs)) > 1 else None}
    return {"derniere": etat(periodes[-1]) if periodes else None, "avant_derniere": etat(periodes[-2]) if len(periodes) > 1 else None}


def _series_principales(h5, technique) -> dict:
    from core import paires
    sortie = {}
    for paire, _ in set(PAIRE_PRINCIPALE.values()):
        try:
            sortie[paire] = paires.serie_paire(h5, technique, paire)
        except Exception:  # noqa: BLE001
            sortie[paire] = []
    return sortie


def ajouter_liens_te(donnees: dict, config: dict) -> int:
    """Lot V17 : champ « te » de chaque publication (lien Trading Economics à ouvrir à la main, aucune requête)."""
    from core import liens_te
    corr = ((config.get("tableau_macro") or {}).get("correspondances")) or {}
    n = 0
    for j in donnees.get("jours") or []:
        for e in (j.get("evenements") or []) + (j.get("discrets") or []):
            if isinstance(e, dict):
                e["te"] = liens_te.lien_evenement(e.get("evenement_en") or e.get("evenement"), e.get("devise"), e.get("ff_ebase"), corr)
                n += bool(e["te"])
    return n


def ecrire(racine: str | Path, registre: dict | None, config: dict, h5=None, technique: dict | None = None) -> dict | None:
    try:
        import os
        from core import collecte_cache
        racine = Path(racine)
        cache = racine / "data" / "cache"
        ff, glissants = lire_caches(racine)
        mois = _lire_json(cache / "calendrier_mois.json") or {}
        semaine = _lire_json(cache / "scrape_forexfactory.json") or {}
        aujourd = datetime.now(timezone.utc).date()
        try:
            fred = collecte_cache.avec_cache("agenda_fred", cache, aujourd, True, collecter_fred,
                                             os.environ.get("FRED_API_KEY", "").strip(), aujourd)
        except Exception as exc:  # noqa: BLE001
            fred = {"dates": [], "erreurs": [str(exc)[:200]]}
        docs = racine / config.get("publication_web", {}).get("dossier_docs", "docs") / "data"
        macro = (_lire_json(cache / "collecte_macro.json") or {}).get("donnees")
        try:
            tresor = collecte_cache.avec_cache("agenda_tresor", cache, aujourd, True, collecter_tresor, aujourd)
        except Exception as exc:  # noqa: BLE001
            tresor = {"adjudications": [], "erreurs": [str(exc)[:200]]}
        try:
            revisions = collecte_cache.avec_cache("agenda_revisions", cache, aujourd, True, collecter_revisions,
                                                  os.environ.get("FRED_API_KEY", "").strip(), aujourd)
        except Exception as exc:  # noqa: BLE001
            revisions = {"series": {}, "erreurs": [str(exc)[:200]]}
        try:   # lot V19 (2.2) : taux et décisions des banques centrales à leur source officielle (cache de 2 h)
            from core import taux_officiels
            taux_off = taux_officiels.mettre_a_jour(racine, config)
        except Exception as exc:  # noqa: BLE001
            log.warning("taux officiels non lus : %s", exc)
            taux_off = {}
        donnees = calculer(ff, glissants, registre, config, mois=mois.get("evenements"), fred=fred, taux_off=taux_off,
                           impact=_lire_json(docs / "impact.json"),
                           archive=_lire_json(racine / "data" / "archives" / "publications.json"),
                           series=_series_principales(h5, technique) if h5 is not None else {}, macro=macro,
                           verifs={"mois": mois.get("maj") or None, "semaine": semaine.get("lu_le") or semaine.get("date")},
                           mois_ferme=page_mois_fermee(cache),
                           tresor=tresor, revisions=revisions,
                           archive_surprises=ff_historique.fusionner_archives(_lire_json(cache / "publications_archive.json") or {},
                                                                              ff_historique.lire(cache)),
                           historique_ff=ff_historique.lire(cache))
        try:   # lot V19 : réels officiels (mémoire du dépôt réappliquée, puis lectures dues), dans tous les modes
            from core import reels_officiels
            donnees["reels_officiels"] = {k: v for k, v in reels_officiels.completer(donnees, racine, config).items()
                                          if k in ("dus", "remis", "appliques", "attente", "erreurs")}
        except Exception as exc:  # noqa: BLE001 — une source en échec ne casse pas l'agenda
            log.warning("réels officiels non lus : %s", exc)
        ajouter_liens_te(donnees, config)
        (docs / "agenda.json").write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
        try:   # lot V14 (A1.5) : lectures ForexFactory de demain, 7 min après les publications fortes
            from core import ff_planning
            if page_mois_fermee(cache):   # lot V19 : page fermée (403) : aucune lecture planifiée qui ne partirait pas
                raise StopIteration("page « mois » fermée (403)")
            reste = not ff_historique.etat(ff_historique.lire(cache), aujourd)["termine"]
            ff_planning.mettre_a_jour(cache, donnees, plafond=int(((config.get("tableau_macro") or {}).get("forexfactory") or {})
                                                                  .get("plafond_requetes_par_jour", 6)),
                                      reserve=ff_planning.RESERVE_HISTORIQUE if reste else 0)
        except StopIteration:
            pass
        except Exception as exc:  # noqa: BLE001
            log.warning("planning des lectures ForexFactory non écrit : %s", exc)
        from core import publications_archive   # lot V9 : chaque « publié » archivé dès sa sortie
        publications_archive.mettre_a_jour(donnees, racine)
        return donnees
    except Exception as exc:  # noqa: BLE001
        log.error("agenda.json non écrit : %s", exc)
        from core import ecritures   # lot V19 : plus d'échec silencieux
        ecritures.noter(racine, "agenda.json", "agenda (dans les dossiers des engrenages)", f"{type(exc).__name__}: {str(exc)[:120]}")
        return None
