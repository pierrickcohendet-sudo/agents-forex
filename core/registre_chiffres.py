"""Lot V18 : une seule valeur par chiffre clé, dans tous les fichiers publiés (code pur sauf la lecture des caches).

Registre `docs/data/chiffres.json` : une entrée par chiffre clé, identifiant stable (`fx.EURUSD`, `taux.US2A`, `vol.VIX`…),
valeur, date de la valeur, heure de relevé, source principale, source de contrôle et méthode.

Règle de choix (écrite ici, testée) : la valeur la plus RÉCENTE parmi les sources autorisées ; à date égale, l'ordre
PRIORITE (institut ou banque centrale, puis FRED, puis cotation Twelve Data, puis série unique calculée). Une valeur
datée d'un jour sans heure vaut pour la fin de ce jour (clôture) ; une cotation garde son heure.

Les producteurs (Briefing, Synthèse, Tableau de bord, Paires, Agenda, documentaire, leçons) tournent à des heures
différentes : avant chaque publication, `harmoniser` aligne sur le registre les champs « valeur courante » de chaque
fichier publié (liste EMPLACEMENTS, structure des fichiers inchangée), et `divergences` vérifie qu'un même identifiant a
la même valeur partout. Deux choses différentes gardent deux identifiants et un libellé explicite : l'indice or du
Nasdaq (proxy, NASDAQQGLDI) et l'or au comptant (XAU/USD).
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

# Priorité à date égale (plus petit = prioritaire)
PRIORITE = {"officielle": 1, "tresor": 1, "banque_centrale": 1, "fred": 2, "cotation": 3, "serie": 4}

# identifiant -> définition : libellé explicite, unité, décimales, série canonique (historique 5 ans), paire cotée
DEFINITIONS: dict[str, dict] = {
    "fx.EURUSD": {"libelle": "EUR/USD", "unite": "", "dec": 5, "paire": "EUR/USD", "devise": "EUR"},
    "fx.GBPUSD": {"libelle": "GBP/USD", "unite": "", "dec": 5, "paire": "GBP/USD", "devise": "GBP"},
    "fx.USDJPY": {"libelle": "USD/JPY", "unite": "", "dec": 3, "paire": "USD/JPY", "devise": "JPY"},
    "fx.USDCHF": {"libelle": "USD/CHF", "unite": "", "dec": 5, "paire": "USD/CHF", "devise": "CHF"},
    "fx.USDCAD": {"libelle": "USD/CAD", "unite": "", "dec": 5, "paire": "USD/CAD", "devise": "CAD"},
    "fx.AUDUSD": {"libelle": "AUD/USD", "unite": "", "dec": 5, "paire": "AUD/USD", "devise": "AUD"},
    "fx.NZDUSD": {"libelle": "NZD/USD", "unite": "", "dec": 5, "paire": "NZD/USD", "devise": "NZD"},
    "fx.USDCNY": {"libelle": "USD/CNY", "unite": "", "dec": 4, "paire": "USD/CNY", "devise": "CNY"},
    "taux.US2A": {"libelle": "Rendement 2 ans US", "unite": "%", "dec": 2, "serie": "USD_2a"},
    "taux.US10A": {"libelle": "Rendement 10 ans US", "unite": "%", "dec": 2, "serie": "USD_10a"},
    "taux.US30A": {"libelle": "Rendement 30 ans US", "unite": "%", "dec": 2, "serie": "USD_30a"},
    "taux.US_EFFECTIF": {"libelle": "Taux effectif des fed funds", "unite": "%", "dec": 2, "serie": "USD_taux_effectif"},
    "taux.DE2A": {"libelle": "Rendement 2 ans allemand", "unite": "%", "dec": 2, "serie": "EUR_2a"},
    "taux.DE10A": {"libelle": "Rendement 10 ans allemand", "unite": "%", "dec": 2, "serie": "EUR_10a"},
    "taux.GB2A": {"libelle": "Rendement 2 ans britannique", "unite": "%", "dec": 2, "serie": "GBP_2a"},
    "taux.GB10A": {"libelle": "Rendement 10 ans britannique", "unite": "%", "dec": 2, "serie": "GBP_10a"},
    "taux.JP2A": {"libelle": "Rendement 2 ans japonais", "unite": "%", "dec": 3, "serie": "JPY_2a"},
    "taux.JP10A": {"libelle": "Rendement 10 ans japonais", "unite": "%", "dec": 3, "serie": "JPY_10a"},
    "taux.CA2A": {"libelle": "Rendement 2 ans canadien", "unite": "%", "dec": 2, "serie": "CAD_2a"},
    "taux.CA10A": {"libelle": "Rendement 10 ans canadien", "unite": "%", "dec": 2, "serie": "CAD_10a"},
    "taux.AU2A": {"libelle": "Rendement 2 ans australien", "unite": "%", "dec": 2, "serie": "AUD_2a"},
    "taux.AU10A": {"libelle": "Rendement 10 ans australien", "unite": "%", "dec": 2, "serie": "AUD_10a"},
    "vol.VIX": {"libelle": "VIX", "unite": "pts", "dec": 2, "serie": "vix"},
    "idx.SP500": {"libelle": "S&P 500", "unite": "pts", "dec": 2, "serie": "sp500"},
    "idx.DOLLAR_LARGE": {"libelle": "Indice dollar large de la Fed", "unite": "", "dec": 4, "serie": "dollar_large"},
    "mp.BRENT": {"libelle": "Brent ($/baril)", "unite": "$", "dec": 2, "serie": "brent"},
    "mp.WTI": {"libelle": "WTI ($/baril)", "unite": "$", "dec": 2, "serie": "wti"},
    "mp.OR_XAUUSD": {"libelle": "Or au comptant (XAU/USD)", "unite": "$/once", "dec": 2, "serie": "or_xau"},
    "idx.OR_NASDAQ": {"libelle": "Indice or du Nasdaq (NASDAQQGLDI, proxy, pas le prix de l'once)", "unite": "pts", "dec": 2,
                      "serie": "indice_or"},
}
PAIRES = {d["paire"]: k for k, d in DEFINITIONS.items() if d.get("paire")}
CHEMIN = Path("docs") / "data" / "chiffres.json"


# ------------------------------------------------------------------ outils
def _instant(t, aujourdhui=None) -> datetime | None:
    """« 2026-12-11 » -> fin de journée UTC (clôture) ; le jour même (`aujourdhui`), un point sans heure n'est pas encore une
    clôture : il vaut le début du jour (toute cotation horodatée du jour est plus récente). « …T02:32+00:00 » -> cet instant."""
    s = str(t or "").strip()
    if not s:
        return None
    try:
        if len(s) == 10:
            if aujourdhui is not None and s == aujourdhui.isoformat():
                return datetime.fromisoformat(s).replace(hour=0, minute=1, tzinfo=timezone.utc)
            return datetime.fromisoformat(s).replace(hour=23, minute=59, tzinfo=timezone.utc)
        if len(s) == 7:   # « 2026-04 » : fin du mois (approximation sans effet sur le choix : séries mensuelles seules)
            return datetime.fromisoformat(s + "-28").replace(hour=23, minute=59, tzinfo=timezone.utc)
        d = datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _type_source(source: str) -> str:
    s = str(source or "").lower()
    if "trésor" in s or "treasury" in s:
        return "tresor"
    if "/quote" in s or "cotation" in s:
        return "cotation"
    if s.startswith("fred") or "fred (" in s:
        return "fred"
    if any(m in s for m in ("bundesbank", "banque d'angleterre", "ministère des finances", "banque du canada", "rba", "rbnz", "bns")):
        return "banque_centrale"
    return "serie"


def choisir(candidats: list[dict], aujourdhui=None) -> dict | None:
    """La valeur la plus récente ; à instant égal, la source la mieux placée dans PRIORITE. -> candidat avec « raison »."""
    inst = lambda c: _instant(c.get("date"), aujourdhui)  # noqa: E731
    ok = [c for c in candidats if c and c.get("valeur") is not None and inst(c)]
    if not ok:
        return None
    ok.sort(key=lambda c: (-inst(c).timestamp(), PRIORITE.get(c.get("type") or _type_source(c.get("source")), 9)))
    meilleur = dict(ok[0])
    autres = ok[1:]
    meilleur["raison"] = ("seule source" if not autres else "plus récente" if inst(autres[0]) < inst(meilleur)
                          else "même date : source prioritaire")
    return meilleur


def _points(historiques: dict, cle: str) -> list[tuple[str, float]]:
    s = ((historiques or {}).get("series") or {}).get(cle) or {}
    return [(str(p[0])[:10], float(p[1])) for p in s.get("points") or [] if p and p[1] is not None]


def _lire(chemin: Path) -> dict:
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------ construction
DEUX_ANS = {"USD": "taux.US2A", "EUR": "taux.DE2A", "GBP": "taux.GB2A", "JPY": "taux.JP2A", "CAD": "taux.CA2A", "AUD": "taux.AU2A"}


def taux_directeurs(sortie: dict, banques: list[dict] | None) -> None:
    """Lot V18b : dir.<devise>, taux directeur de chaque banque centrale (Agenda, registre macro) ; pour la Fed, le taux
    effectif des fed funds (taux.US_EFFECTIF), comparable au rendement à 2 ans."""
    for b in banques or []:
        dev, ident = b.get("devise"), f"dir.{b.get('devise')}"
        if dev == "USD" and (sortie.get("taux.US_EFFECTIF") or {}).get("valeur") is not None:
            e = sortie["taux.US_EFFECTIF"]
            sortie[ident] = {**e, "id": ident, "libelle": f"Taux directeur de la Fed (taux effectif ; {b.get('type_taux') or 'fourchette cible'} "
                                                          f"{b.get('taux_texte') or ''})".replace(" )", ")")}
        elif b.get("taux") is not None:
            sortie[ident] = {"id": ident, "libelle": f"Taux directeur ({b.get('court') or dev}, {b.get('type_taux') or 'taux directeur'})",
                             "unite": "%", "valeur": round(float(b["taux"]), 2), "date": str(b.get("date_taux") or "")[:10],
                             "source": b.get("source_taux") or "registre macro", "methode": "taux de la banque centrale (Agenda)",
                             "controle": None}
        else:
            sortie[ident] = {"id": ident, "libelle": f"Taux directeur ({dev})", "valeur": None, "raison": b.get("raison_taux") or "taux absent"}


def construire(historiques: dict, seance: dict | None = None, cours: dict | None = None, ecb: dict | None = None,
               maintenant: datetime | None = None, banques: list[dict] | None = None) -> dict:
    """Registre complet à partir des caches canoniques : historique 5 ans (séries officielles, Trésor, FRED, Twelve Data),
    cotations de séance (Twelve Data /quote), clôtures de la série unique (cours.json), cours de référence de la BCE
    (contrôle des changes)."""
    maintenant = maintenant or datetime.now(timezone.utc)
    sortie = {}
    serie_src = (historiques or {}).get("series") or {}
    for ident, d in DEFINITIONS.items():
        candidats = []
        if d.get("serie"):
            pts = _points(historiques, d["serie"])
            if pts:
                src = (serie_src.get(d["serie"]) or {}).get("source") or "historique 5 ans"
                # Trésor fusionné avec FRED : la source de la dernière valeur est le Trésor (publié le soir même)
                candidats.append({"valeur": pts[-1][1], "date": pts[-1][0], "source": src,
                                  "type": "tresor" if src.startswith("Trésor") else _type_source(src)})
        if d.get("paire"):
            q = ((seance or {}).get("cotations") or {}).get(d["paire"]) or {}
            if q.get("prix") is not None:
                candidats.append({"valeur": float(q["prix"]), "date": q.get("heure_utc"), "source": q.get("source") or "Twelve Data (/quote)",
                                  "type": "cotation"})
            c = ((cours or {}).get("devises") or {}).get(d["devise"]) or {}
            if c.get("dernier") and c.get("date"):
                v = float(c["dernier"])
                v = round(1 / v, 6) if d["paire"].startswith("USD/") and v else v   # cours.json : dollars US pour 1 unité
                candidats.append({"valeur": v, "date": c["date"], "source": (cours or {}).get("source") or "série unique 5 ans (clôture)",
                                  "type": "serie"})
        r = choisir(candidats, maintenant.date())
        if r is None:
            sortie[ident] = {"id": ident, "libelle": d["libelle"], "valeur": None, "raison": "aucune source disponible"}
            continue
        entree = {"id": ident, "libelle": d["libelle"], "unite": d["unite"], "valeur": round(r["valeur"], d["dec"]),
                  "date": str(r["date"])[:16] if "T" in str(r["date"]) else str(r["date"])[:10],
                  "releve_le": maintenant.isoformat(timespec="minutes"), "source": r["source"], "methode": r["raison"],
                  "controle": None}
        autres = [c for c in candidats if c is not r and c.get("source") != r["source"]]
        if autres:
            a = autres[0]
            entree["controle"] = {"source": a["source"], "valeur": round(a["valeur"], d["dec"]), "date": str(a["date"])[:16],
                                  "ecart_pct": round((r["valeur"] / a["valeur"] - 1) * 100, 3) if a["valeur"] else None}
        if d.get("paire") and ecb:
            ref = controle_bce(d["paire"], ecb)
            if ref:
                entree["controle_bce"] = {**ref, "ecart_pct": round((r["valeur"] / ref["valeur"] - 1) * 100, 3)}
        sortie[ident] = entree
    taux_directeurs(sortie, banques)
    return {"genere_le": maintenant.isoformat(timespec="seconds"),
            "regle": "valeur la plus récente parmi les sources autorisées ; à date égale : institut ou banque centrale, FRED, "
                     "cotation Twelve Data, série unique calculée",
            "chiffres": sortie}


def controle_bce(paire: str, ecb: dict) -> dict | None:
    """Cours de référence de la BCE (euros) croisé en paire contre dollar. ecb = {"date", "taux": {"USD": 1.08, "JPY": …}}."""
    t = (ecb or {}).get("taux") or {}
    usd = t.get("USD")
    if not usd:
        return None
    base, cot = paire.split("/")
    if paire == "EUR/USD":
        v = usd
    elif cot == "USD" and t.get(base):
        v = usd / t[base]
    elif base == "USD" and t.get(cot):
        v = t[cot] / usd
    else:
        return None
    return {"source": "BCE (cours de référence, 14:15 CET)", "valeur": round(v, 6), "date": ecb.get("date")}


def ecrire(racine: str | Path, maintenant: datetime | None = None) -> dict:
    racine = Path(racine)
    cache = racine / "data" / "cache"
    hist = (_lire(cache / "collecte_historiques.json").get("donnees")) or {}
    reg = construire(hist, _lire(racine / "docs" / "data" / "seance.json"), _lire(racine / "docs" / "data" / "cours.json"),
                     _lire(cache / "bce_reference.json").get("dernier"), maintenant,
                     _lire(racine / "docs" / "data" / "agenda.json").get("banques_centrales"))
    (racine / CHEMIN).parent.mkdir(parents=True, exist_ok=True)
    (racine / CHEMIN).write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    return reg


# ------------------------------------------------------------------ format des textes
def fr(v: float, dec: int) -> str:
    s = f"{abs(v):,.{dec}f}".replace(",", " ").replace(".", ",")
    return ("−" if v < 0 else "") + s


def texte(e: dict, dec: int | None = None) -> str:
    d = DEFINITIONS.get(e["id"], {})
    dec = d.get("dec", 2) if dec is None else dec
    u = {"%": " %", "pts": "", "$": " $", "$/once": " $", "": ""}.get(e.get("unite") or "", "")
    return fr(e["valeur"], dec) + u


# ------------------------------------------------------------------ emplacements des valeurs courantes
# Chaque emplacement : fichier publié, fonction qui renvoie [(identifiant, objet, clé valeur, clé date, clé source, mise en forme)].
BRIEFING = {"EUR/USD": "fx.EURUSD", "GBP/USD": "fx.GBPUSD", "USD/JPY": "fx.USDJPY", "US 2 ans": "taux.US2A",
            "Or (XAU/USD)": "mp.OR_XAUUSD", "Brent": "mp.BRENT", "VIX": "vol.VIX"}
TUILES = {"vix": "vol.VIX", "us2a": "taux.US2A", "eur2a": "taux.DE2A", "jp2a": "taux.JP2A", "dix_usd": "taux.US10A",
          "dix_eur": "taux.DE10A", "dix_gbp": "taux.GB10A", "dix_jpy": "taux.JP10A", "USD_10a": "taux.US10A",
          "dollar_large": "idx.DOLLAR_LARGE", "sp500": "idx.SP500", "indice_or": "idx.OR_NASDAQ", "reaction_indice_or": "idx.OR_NASDAQ",
          "brent": "mp.BRENT", "wti": "mp.WTI", "fed": "taux.US_EFFECTIF", "reaction_fx_jpy": "fx.USDJPY",
          "reaction_fx_chf": ("fx.USDCHF", "inverse")}   # tuile « force du franc » : dollars pour 1 CHF
GRAPHIQUES_DOC = {"vix": "vol.VIX", "USD_2a": "taux.US2A", "USD_10a": "taux.US10A", "brent": "mp.BRENT", "wti": "mp.WTI",
                  "indice_or": "idx.OR_NASDAQ", "dollar_large": "idx.DOLLAR_LARGE", "sp500": "idx.SP500"}
INDICATEURS_DOC = {"VIX": "vol.VIX", "Rendement 2 ans US": "taux.US2A", "Rendement 2 ans allemand": "taux.DE2A",
                   "Rendement 2 ans japonais": "taux.JP2A", "Taux effectif Fed": "taux.US_EFFECTIF"}
LECONS = {"us2": "taux.US2A", "us10": "taux.US10A", "vix": "vol.VIX", "brent": "mp.BRENT", "wti": "mp.WTI", "or": "idx.OR_NASDAQ",
          "dollar_large": "idx.DOLLAR_LARGE", "usdjpy": "fx.USDJPY", "usdcad": "fx.USDCAD", "audjpy": None}
TABLEAU = {("rendement_2a", "USD"): "taux.US2A", ("rendement_10a", "USD"): "taux.US10A", ("rendement_2a", "EUR"): "taux.DE2A",
           ("rendement_10a", "EUR"): "taux.DE10A", ("rendement_2a", "GBP"): "taux.GB2A", ("rendement_10a", "GBP"): "taux.GB10A",
           ("rendement_2a", "JPY"): "taux.JP2A", ("rendement_10a", "JPY"): "taux.JP10A", ("rendement_2a", "CAD"): "taux.CA2A",
           ("rendement_10a", "CAD"): "taux.CA10A", ("rendement_2a", "AUD"): "taux.AU2A"}
FX_SERIE = {"fx.USDJPY", "fx.USDCHF", "fx.USDCAD", "fx.USDCNY"}
PERIODES = {"30min": timedelta(minutes=30), "4h": timedelta(hours=4), "1j": timedelta(days=1)}


def _ddm(date_: str) -> str:
    return f"{date_[8:10]}/{date_[5:7]}" if len(str(date_)) >= 10 else str(date_)


def releves(racine: str | Path) -> list[dict]:
    """Toutes les valeurs courantes publiées pour un identifiant du registre : [{id, fichier, ou, valeur, date}]."""
    D = Path(racine) / "docs" / "data"
    sortie = []

    def noter(ident, fichier, ou, valeur, date_, dec=None):
        inverse = isinstance(ident, tuple)
        ident = ident[0] if inverse else ident
        if ident and valeur is not None:
            v = float(valeur)
            sortie.append({"id": ident, "fichier": fichier, "ou": ou, "valeur": (1 / v if inverse and v else v), "date": date_,
                           "dec": dec if dec is not None else (4 if inverse else None)})

    b = _lire(D / "briefing.json")
    for m in b.get("marches") or []:
        noter(BRIEFING.get(m.get("actif")), "briefing.json", f"marches[{m.get('actif')}]", m.get("niveau"), m.get("heure"))
    for l in ((b.get("dans_les_prix") or {}).get("lignes")) or []:
        a = l.get("anticipations") or {}
        if a.get("y2") is not None:
            noter(DEUX_ANS.get(l.get("devise")), "briefing.json", f"dans_les_prix[{l.get('devise')}].y2", a["y2"], a.get("y2_date"))
        if a.get("dir") is not None:
            noter(f"dir.{l.get('devise')}", "briefing.json", f"dans_les_prix[{l.get('devise')}].dir", a["dir"], a.get("dir_date"))
    c = _lire(D / "cours.json")
    for dev, v in (c.get("devises") or {}).items():
        ident = next((k for k, d in DEFINITIONS.items() if d.get("devise") == dev), None)
        if ident and v.get("dernier"):
            val = float(v["dernier"])
            noter(ident, "cours.json", f"devises.{dev}.dernier", round(1 / val, DEFINITIONS[ident]["dec"]) if ident in FX_SERIE else val, v.get("date"))
        if ident and v.get("points"):
            val = float(v["points"][-1][1])
            noter(ident, "cours.json", f"devises.{dev}.points[-1] (affiché)", round(1 / val, DEFINITIONS[ident]["dec"]) if ident in FX_SERIE else val,
                  v["points"][-1][0])
    p = _lire(D / "paires.json")
    for paire, f in (p.get("fiches") or {}).items():
        cj = f.get("cours_jour") or {}
        noter(PAIRES.get(paire), "paires.json", f"fiches.{paire}.cours_jour", cj.get("cours"), cj.get("heure"))
    dos = _lire(D / "dossiers.json")
    for n, e in (dos.get("engrenages") or {}).items():
        for t in e.get("tuiles") or []:
            noter(TUILES.get(t.get("id")), "dossiers.json", f"engrenages.{n}.tuiles.{t.get('id')}", t.get("valeur"), t.get("date"))
    lw = _lire(D / "lecons_widgets.json")
    for nom, w in (lw.get("widgets") or {}).items():
        for cle, ch in (w.get("chiffres") or {}).items():
            if isinstance(ch, dict):
                noter(LECONS.get(cle), "lecons_widgets.json", f"widgets.{nom}.{cle}", ch.get("valeur"), ch.get("date"))
    tm = _lire(D / "tableau_macro.json")
    for (ind, dev), ident in TABLEAU.items():
        a = (((tm.get("cellules") or {}).get(ind) or {}).get(dev) or {}).get("Actuel") or {}
        val = re.match(r"\s*(-?\d+(?:,(\d+))?)\s*%", str(a.get("valeur") or ""))
        if val:
            noter(ident, "tableau_macro.json", f"cellules.{ind}.{dev}", float(val.group(1).replace(",", ".")), a.get("date"),
                  len(val.group(2) or ""))
    doc = _lire(D / "documentaire.json")
    for k, ch in (doc.get("chapitres") or {}).items():
        for g in ch.get("graphiques") or []:
            if g.get("derniere"):
                noter(GRAPHIQUES_DOC.get(g.get("cle")), "documentaire.json", f"chapitres.{k}.graphiques.{g.get('cle')}", g["derniere"][1], g["derniere"][0])
    return sortie


def divergences(racine: str | Path, registre: dict | None = None) -> dict:
    """{identifiant: [emplacements]} pour chaque chiffre publié avec plusieurs valeurs (comparées à la précision affichée
    de chaque emplacement), ou, si un registre est donné, différent de la valeur du registre."""
    rel = releves(racine)
    R = ((registre or {}).get("chiffres")) or {}
    par = {}
    for r in rel:
        par.setdefault(r["id"], []).append(r)
    sortie = {}
    for ident, liste in par.items():
        dec_reg = DEFINITIONS.get(ident, {}).get("dec", 4)
        ref = (R.get(ident) or {}).get("valeur")
        if ref is None:
            ref = liste[0]["valeur"]
        ecarts = [x for x in liste if round(float(x["valeur"]), min(dec_reg, x["dec"] if x.get("dec") is not None else dec_reg))
                  != round(float(ref), min(dec_reg, x["dec"] if x.get("dec") is not None else dec_reg))]
        if ecarts:
            sortie[ident] = [f"{x['fichier']} {x['ou']} = {x['valeur']} ({x['date']})" for x in liste]
    return sortie


def harmoniser(racine: str | Path, registre: dict) -> dict:
    """Aligne sur le registre les valeurs courantes de chaque fichier publié (structure inchangée). -> {fichier: nb}."""
    D = Path(racine) / "docs" / "data"
    R = (registre or {}).get("chiffres") or {}
    bilan = {}

    def ok(ident):
        e = R.get(ident) or {}
        return e if e.get("valeur") is not None else None

    def ecrire_si(fichier: str, d: dict, n: int):
        if n:
            (D / fichier).write_text(json.dumps(d, ensure_ascii=False, indent=1 if fichier != "paires.json" else None), encoding="utf-8")
        bilan[fichier] = n

    # Briefing : niveau, heure, source ; variation sur un jour recalculée face à la dernière clôture antérieure
    b = _lire(D / "briefing.json")
    n = 0
    for m in b.get("marches") or []:
        e = ok(BRIEFING.get(m.get("actif")))
        if not e or (m.get("niveau") == e["valeur"] and str(m.get("heure")) == e["date"]):
            continue
        serie = [p for p in m.get("serie_30j") or [] if p and p[1] is not None]
        jour = e["date"][:10]
        if not e["id"].startswith("fx.") and serie and serie[-1][0] == jour:
            serie[-1][1] = e["valeur"]
        elif not e["id"].startswith("fx.") and serie and serie[-1][0] < jour:
            serie.append([jour, e["valeur"]])
        ref = next((p[1] for p in reversed(serie) if p[0] < jour), None)
        if ref:
            m["variation_j1"] = round((e["valeur"] - ref) * 100, 1) if m.get("unite") == "pb" else round((e["valeur"] / ref - 1) * 100, 2)
        m.update(niveau=e["valeur"], heure=e["date"], source=e["source"] if m.get("unite") != "pb" or e["source"] else m.get("source"))
        m["serie_30j"] = serie[-len(m.get("serie_30j") or serie):] if serie else m.get("serie_30j")
        n += 1
    if "dans_les_prix" in b:   # lot V18b : recalculé avec le registre final (même 2 ans et même taux partout)
        try:
            from core import briefing as bf
            nouveau = bf.dans_les_prix(_lire(D / "agenda.json"), registre, None)
            if nouveau != b["dans_les_prix"]:
                b["dans_les_prix"] = nouveau
                n += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("bloc « Ce qui est dans les prix » non recalculé : %s", exc)
    ecrire_si("briefing.json", b, n)
    # Cours des devises : dernier (dollars US pour 1 unité) et sa date
    c = _lire(D / "cours.json")
    n = 0
    for dev, v in (c.get("devises") or {}).items():
        ident = next((k for k, d in DEFINITIONS.items() if d.get("devise") == dev), None)
        e = ok(ident)
        if not e:
            continue
        dollars = round(1 / e["valeur"], 9) if ident in FX_SERIE else e["valeur"]
        pts, mm = v.get("points") or [], v.get("mm200")
        jour = e["date"][:10]
        change = v.get("dernier") != dollars or v.get("date") != e["date"]
        # l'écran affiche le dernier point de la série : le cours du registre devient le point du jour (MM200 recalculée)
        if pts and pts[-1][0] < jour:
            pts.append([jour, dollars])
            change = True
        elif pts and pts[-1][0] == jour and pts[-1][1] != dollars:
            pts[-1][1] = dollars
            change = True
        if change and isinstance(mm, list) and mm and len(pts) >= 200:
            moyenne = round(sum(x[1] for x in pts[-200:]) / 200, 6)
            if mm[-1][0] == jour:
                mm[-1][1] = moyenne
            elif mm[-1][0] < jour:
                mm.append([jour, moyenne])
        if change:
            v.update(dernier=dollars, date=e["date"])
            n += 1
    ecrire_si("cours.json", c, n)
    # Paires : cours du jour et bougie en cours (si l'heure du registre tombe dans sa période)
    p = _lire(D / "paires.json")
    n = 0
    for paire, f in (p.get("fiches") or {}).items():
        e = ok(PAIRES.get(paire))
        cj = f.get("cours_jour")
        if e and isinstance(cj, dict) and (cj.get("cours") != e["valeur"] or cj.get("heure") != e["date"]):
            cj.update(cours=e["valeur"], heure=e["date"], source=e["source"])
            n += 1
    ecrire_si("paires.json", p, n)
    nb = 0
    for paire, ident in PAIRES.items():
        e = ok(ident)
        chemin = D / "paires" / f"{paire.replace('/', '-')}.json"
        if not e or not chemin.exists() or "T" not in e["date"]:
            continue
        d = _lire(chemin)
        t = _instant(e["date"])
        change = False
        for per, bloc in (d.get("chandeliers") or {}).items():
            bougies = (bloc or {}).get("bougies") or []
            if not bougies or per not in PERIODES:
                continue
            dern = bougies[-1]
            debut = _instant(str(dern[0])[:16] if len(str(dern[0])) > 10 else str(dern[0]) + "T00:00")
            if debut and debut <= t < debut + PERIODES[per] and dern[4] != e["valeur"]:
                dern[4] = e["valeur"]
                dern[2], dern[3] = max(dern[2], e["valeur"]), min(dern[3], e["valeur"])
                ann = bloc.get("annotations")
                if isinstance(ann, dict) and ann.get("type") == "dernier":
                    ann.update(valeur=e["valeur"], texte=fr(e["valeur"], 4),
                               detail=f"{paire} : cours {fr(e['valeur'], 4)} ({_ddm(e['date'])} {e['date'][11:16]} UTC, {e['source']})")
                change = True
        if change:
            chemin.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            nb += 1
    bilan["paires/*.json"] = nb
    # Dossiers : tuiles (valeur, date, texte, source)
    dos = _lire(D / "dossiers.json")
    n = 0
    for eng in (dos.get("engrenages") or {}).values():
        for tl in eng.get("tuiles") or []:
            cible = TUILES.get(tl.get("id"))
            inverse = isinstance(cible, tuple)
            e = ok(cible[0] if inverse else cible)
            if not e:
                continue
            dec = 4 if inverse else DEFINITIONS[e["id"]]["dec"]
            v = round(1 / e["valeur"], dec) if inverse else e["valeur"]
            if tl.get("valeur") == v and str(tl.get("date")) == e["date"] and tl.get("source") == e["source"]:
                continue
            tl.update(valeur=v, date=e["date"], source=e["source"] + (" (inversé : dollars pour 1 unité)" if inverse else ""),
                      texte=(fr(v, dec) + (" %" if tl.get("unite") == "%" else "")) if tl.get("texte") else tl.get("texte"))
            n += 1
    ecrire_si("dossiers.json", dos, n)
    # Tableau macro : rendements (Actuel)
    tm = _lire(D / "tableau_macro.json")
    n = 0
    for (ind, dev), ident in TABLEAU.items():
        e = ok(ident)
        a = (((tm.get("cellules") or {}).get(ind) or {}).get(dev) or {}).get("Actuel")
        if not e or not isinstance(a, dict) or a.get("etat") != "valeur":
            continue
        mensuel = "[mensuel]" in str(a.get("valeur"))
        if mensuel:
            continue   # 10 ans mensuel de l'OCDE : autre série, gardée telle quelle avec son étiquette
        val = fr(e["valeur"], 2) + " %"
        if a.get("valeur") == val and a.get("date") == e["date"][:10] and a.get("source") == e["source"]:
            continue
        a.update(valeur=val, texte=f"{val} ({_ddm(e['date'])})", date=e["date"][:10], source=e["source"])
        for ligne in tm.get("lignes") or []:
            if ligne.get("indicateur") == ind and ligne.get("devise") == dev:
                ligne.update(Actuel=val, source=e["source"])
        n += 1
    ecrire_si("tableau_macro.json", tm, n)
    # Documentaire : dernière valeur des graphiques et des indicateurs expliqués
    doc = _lire(D / "documentaire.json")
    n = 0
    for ch in (doc.get("chapitres") or {}).values():
        for g in ch.get("graphiques") or []:
            e = ok(GRAPHIQUES_DOC.get(g.get("cle")))
            if e and g.get("derniere") and (g["derniere"][1] != e["valeur"] or g["derniere"][0] != e["date"][:10]) and e["date"][:10] >= g["derniere"][0]:
                g["derniere"] = [e["date"][:10], e["valeur"]]
                g["source"] = e["source"]
                n += 1
        for i in ch.get("indicateurs") or []:
            e = ok(INDICATEURS_DOC.get(i.get("libelle")))
            if e and str(i.get("date"))[:10] <= e["date"][:10] and (i.get("date") != e["date"][:10] or i.get("source") != e["source"]
                                                                   or i.get("texte") != texte(e)):
                i.update(texte=texte(e), date=e["date"][:10], source=e["source"])
                n += 1
    ecrire_si("documentaire.json", doc, n)
    # Leçons : encadrés recalculés (ils lisent le registre ; phrases comprises), sans réseau
    try:
        from core import lecons_widgets
        bilan["lecons_widgets.json"] = 1 if lecons_widgets.ecrire(Path(racine)) else 0
    except Exception as exc:  # noqa: BLE001
        log.warning("encadrés des leçons non recalculés : %s", exc)
    return bilan


def publier(racine: str | Path, maintenant: datetime | None = None) -> dict:
    """Registre puis harmonisation, juste avant chaque publication. -> {registre, harmonisation, divergences restantes}."""
    reg = ecrire(racine, maintenant)
    bilan = harmoniser(racine, reg)
    reste = divergences(racine, reg)
    try:   # contrôle croisé des cours (Twelve Data, BCE, Fed H.10) signalé dans fraicheur.json
        cache = Path(racine) / "data" / "cache"
        controles = controle_croise(_lire(Path(racine) / "docs" / "data" / "cours.json"),
                                    _lire(cache / "collecte_historiques.json").get("donnees") or {}, _lire(cache / "bce_reference.json"))
        bilan["controle_cours"] = signaler_fraicheur(racine, controles)
    except Exception as exc:  # noqa: BLE001
        log.warning("contrôle croisé des cours non fait : %s", exc)
    if reste:
        log.warning("chiffres encore divergents après harmonisation : %s", ", ".join(reste))
    return {"chiffres": len(reg["chiffres"]), "harmonisation": bilan, "divergences": sorted(reste)}


# ------------------------------------------------------------------ cours de référence de la BCE (contrôle et relais de H.10)
URL_BCE_90J = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"
DEVISES_FX = {"EUR": False, "GBP": False, "JPY": True, "CHF": True, "CAD": True, "AUD": False, "NZD": False, "CNY": True}  # True : cotée en unités par dollar
SEUIL_CONTROLE_PCT = 0.3
RETARD_H10_JOURS = 2


def lire_bce_xml(texte: str) -> dict[str, dict[str, float]]:
    """Fichier XML de la BCE -> {date: {devise: unités pour 1 EUR}} (bibliothèque standard)."""
    import xml.etree.ElementTree as ET
    sortie = {}
    for c in ET.fromstring(texte).iter():
        if c.get("time"):
            sortie[c.get("time")] = {x.get("currency"): float(x.get("rate")) for x in c if x.get("currency") and x.get("rate")}
    return dict(sorted(sortie.items()))


def cours_bce(taux: dict[str, float], devise: str) -> float | None:
    """Cours d'une devise dans l'orientation de la Fed H.10 (dollars pour 1 unité, ou unités pour 1 dollar)."""
    usd = taux.get("USD")
    if not usd:
        return None
    if devise == "EUR":
        return usd
    r = taux.get(devise)
    if not r:
        return None
    return r / usd if DEVISES_FX.get(devise) else usd / r


def collecter_bce(dossier_cache: str | Path, aujourdhui=None, session=None) -> dict:
    """Une lecture par jour (robots.txt vérifié) -> data/cache/bce_reference.json {date, dernier, historique}."""
    from core import sources_officielles as so
    import requests
    from datetime import date as _d
    aujourdhui = aujourdhui or _d.today()
    chemin = Path(dossier_cache) / "bce_reference.json"
    ancien = _lire(chemin)
    if ancien.get("date") == aujourdhui.isoformat() and ancien.get("historique"):
        return ancien
    session = session or requests
    ok, pourquoi = so.robots_autorise(URL_BCE_90J, session, {})
    if not ok:
        return {**ancien, "raison": pourquoi}
    rep = session.get(URL_BCE_90J, headers=so.UA_HONNETE, timeout=60)
    if rep.status_code == 403:
        return {**ancien, "raison": "BCE : accès automatisé refusé (403), jamais contourné"}
    rep.raise_for_status()
    hist = lire_bce_xml(rep.content.decode("utf-8", "replace"))
    if not hist:
        return {**ancien, "raison": "fichier de la BCE vide"}
    d = max(hist)
    sortie = {"date": aujourdhui.isoformat(), "source": "BCE (cours de référence, 14:15 CET)", "dernier": {"date": d, "taux": hist[d]},
              "historique": hist}
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(sortie, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return sortie


def relayer_h10(series: dict, bce: dict, aujourdhui=None) -> list[str]:
    """Fed H.10 (FRED, publiée avec une semaine de retard) : au-delà de 2 jours ouvrés de retard, les cours de la BCE
    complètent la série FX_<devise> pour les jours manquants (source dite). -> devises relayées."""
    from datetime import date as _d
    from core.fraicheur_blocs import jours_ouvres
    aujourdhui = aujourdhui or _d.today()
    hist = (bce or {}).get("historique") or {}
    relayees = []
    for dev in DEVISES_FX:
        s = series.get(f"FX_{dev}")
        if not s or not s.get("points") or not hist:
            continue
        derniere = str(s["points"][-1][0])[:10]
        if jours_ouvres(_d.fromisoformat(derniere), aujourdhui) <= RETARD_H10_JOURS:
            continue
        ajouts = [[j, round(v, 6)] for j, t in sorted(hist.items()) if j > derniere and (v := cours_bce(t, dev))]
        if ajouts:
            s["points"] += ajouts
            s["relais_bce"] = {"depuis": ajouts[0][0], "jusqu_au": ajouts[-1][0],
                               "raison": f"Fed H.10 en retard (dernière valeur {derniere}) : cours de référence de la BCE"}
            s["source"] = str(s.get("source") or "").split(" ; relais BCE")[0] + f" ; relais BCE depuis le {ajouts[0][0]}"
            relayees.append(dev)
    return relayees


def controle_croise(cours: dict, historiques: dict, bce: dict, seuil: float = SEUIL_CONTROLE_PCT) -> list[dict]:
    """Twelve Data (clôture de la série unique), BCE et Fed H.10 à la même date (la plus récente commune avec la BCE).
    -> [{paire, date, twelve, bce, h10, ecart_bce_pct, ecart_h10_pct, alerte}]"""
    hist = (bce or {}).get("historique") or {}
    sortie = []
    for dev, inverse in DEVISES_FX.items():
        c = ((cours or {}).get("devises") or {}).get(dev) or {}
        closes = {str(p[0])[:10]: float(p[1]) for p in c.get("points") or []}   # dollars pour 1 unité
        communs = sorted(set(closes) & set(hist))
        if not communs:
            continue
        j = communs[-1]
        tw = closes[j] if not inverse else (1 / closes[j] if closes[j] else None)
        bc = cours_bce(hist[j], dev)
        h10s = (((historiques or {}).get("series") or {}).get(f"FX_{dev}") or {})
        relais = (h10s.get("relais_bce") or {}).get("depuis")
        h10 = next((float(p[1]) for p in h10s.get("points") or [] if str(p[0])[:10] == j and not (relais and j >= relais)), None)
        paire = f"USD/{dev}" if inverse else f"{dev}/USD"
        e_bce = round((tw / bc - 1) * 100, 2) if tw and bc else None
        e_h10 = round((tw / h10 - 1) * 100, 2) if tw and h10 else None
        alerte = any(e is not None and abs(e) > seuil for e in (e_bce, e_h10))
        sortie.append({"paire": paire, "date": j, "twelve": round(tw, 6) if tw else None, "bce": round(bc, 6) if bc else None,
                       "h10": round(h10, 6) if h10 else None, "ecart_bce_pct": e_bce, "ecart_h10_pct": e_h10, "alerte": alerte})
    return sortie


def signaler_fraicheur(racine: str | Path, controles: list[dict]) -> int:
    """Ajoute le contrôle croisé au bloc « cours » de fraicheur.json (même structure : séries datées, état, texte) ; le
    point de fraîcheur existant nomme l'écart le plus fort. -> nombre d'écarts au-delà du seuil."""
    from core import fraicheur_blocs as fb
    chemin = Path(racine) / "docs" / "data" / "fraicheur.json"
    f = _lire(chemin)
    if not f.get("blocs"):
        return 0
    lignes = []
    for c in controles:
        ecarts = [f"BCE {fr(c['bce'], 4)} ({'+' if (c['ecart_bce_pct'] or 0) > 0 else ''}{fr(c['ecart_bce_pct'], 2)} %)" if c.get("bce") else None,
                  f"Fed H.10 {fr(c['h10'], 4)} ({'+' if (c['ecart_h10_pct'] or 0) > 0 else ''}{fr(c['ecart_h10_pct'], 2)} %)" if c.get("h10") else None]
        texte = (f"{c['paire']} (contrôle croisé du {_ddm(c['date'])}) : Twelve Data {fr(c['twelve'], 4)} ; "
                 + " ; ".join(x for x in ecarts if x)
                 + (f" : écart au-delà de {fr(SEUIL_CONTROLE_PCT, 1)} %" if c["alerte"] else " : sources concordantes"))
        lignes.append({"nom": f"{c['paire']} (contrôle croisé)", "derniere": c["date"], "retard": 0, "normal": 1,
                       "etat": "orange" if c["alerte"] else "vert", "texte": texte, "controle": c})
    for bloc in ("cours", "paires"):
        b = f["blocs"].get(bloc)
        if not b:
            continue
        series = [s for s in b.get("series") or [] if not str(s.get("nom", "")).endswith("(contrôle croisé)")] + lignes
        maj = fb._horodatage(b.get("maj"))
        f["blocs"][bloc] = {**fb.etat_bloc(series, maj), "maj": b.get("maj")}
    f["controle_cours"] = {"regle": f"Twelve Data, BCE et Fed H.10 comparés à la même date ; écart signalé au-delà de {SEUIL_CONTROLE_PCT} %",
                           "paires": controles}
    chemin.write_text(json.dumps(f, ensure_ascii=False, indent=1), encoding="utf-8")
    return sum(1 for c in controles if c["alerte"])
