"""Encadrés « Sur le site aujourd'hui » de l'onglet Leçons (lot V16) -> docs/data/lecons_widgets.json.

Chaque chiffre porte sa valeur, sa date et sa source ; une valeur absente est « n/d » avec sa raison. La phrase qui
accompagne chaque encadré est construite en Python à partir de gabarits (aucun modèle). Sources : séries quotidiennes de
data/cache/collecte_historiques.json (Trésor américain / FRED, Bundesbank, ministère des Finances du Japon, Banque du
Canada…), cours du jour de docs/data/paires.json (Twelve Data), taux réel des dossiers (docs/data/dossiers.json),
taux directeurs (docs/data/latest.json, champ carry) et réunions (docs/data/agenda.json).
"""
from __future__ import annotations

import json
import logging
import math
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from core import taux_reel

log = logging.getLogger(__name__)

PAYS_2A = {"DE": ("EUR_2a", "Allemagne"), "JP": ("JPY_2a", "Japon"), "UK": ("GBP_2a", "Royaume-Uni"), "CA": ("CAD_2a", "Canada"),
           "AU": ("AUD_2a", "Australie"), "NZ": ("NZD_2a", "Nouvelle-Zélande")}
ORDRE_BC = ["USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "CNY"]
INFLATION_VIEILLE_J = 45


def _lire(p: Path) -> dict:
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def fr(v, d: int = 2) -> str:
    if v is None:
        return "n/d"
    return ("−" if v < 0 else "") + f"{abs(v):,.{d}f}".replace(",", " ").replace(".", ",")


def sgn(v, d: int = 0, u: str = "") -> str:
    if v is None:
        return "n/d"
    return ("+" if v > 0 else "−" if v < 0 else "") + f"{abs(v):,.{d}f}".replace(",", " ").replace(".", ",") + u


def ddm(iso) -> str:
    s = str(iso or "")
    return f"{s[8:10]}/{s[5:7]}" if len(s) >= 10 else "n/d"


def nd(raison: str) -> dict:
    return {"valeur": None, "texte": "n/d", "raison": raison}


def chiffre(valeur, texte: str, date_: str | None, source: str | None, **extra) -> dict:
    return {"valeur": valeur, "texte": texte, "date": date_, "source": source, "raison": None, **extra}


def variation(points: list, seances: int, en_pb: bool = False, relative: bool = False) -> float | None:
    """Variation entre le dernier point et celui d'il y a `seances` séances (pb : ×100 ; relative : en %)."""
    if len(points) <= seances:
        return None
    a, b = points[-1 - seances][1], points[-1][1]
    if relative:
        return round((b / a - 1) * 100, 2) if a else None
    return round((b - a) * (100 if en_pb else 1), 2 if not en_pb else 0)


def spark(points: list, n: int = 60) -> list:
    return [round(v, 4) for _, v in points[-n:]]


def zone_vix(v: float | None) -> str | None:
    if v is None:
        return None
    return "calme" if v < 15 else "normal" if v < 20 else "nervosité" if v < 25 else "stress" if v < 35 else "panique"


def mouvement_courbe(d2: float | None, d10: float | None, seuil_pb: float = 1.0) -> dict:
    """Mouvement de la courbe sur la semaine, à partir des variations du 2 ans et du 10 ans (en pb).
    bull = les taux baissent ; bear = ils montent ; steepening = la pente (10 ans − 2 ans) augmente ; flattening = elle baisse."""
    if d2 is None or d10 is None:
        return {"mouvement": None, "texte": "n/d", "raison": "variation du 2 ans ou du 10 ans indisponible"}
    pente = d10 - d2
    if abs(pente) < seuil_pb:
        return {"mouvement": "parallèle", "texte": "déplacement parallèle", "lecture": "les taux courts et longs bougent ensemble : la pente ne change pas",
                "pente_pb": round(pente)}
    moyenne = (d2 + d10) / 2
    if pente > 0:
        m = ("bull steepening", "le 2 ans baisse plus vite que le 10 ans : le marché anticipe des baisses de taux") if moyenne < 0 else \
            ("bear steepening", "le 10 ans monte plus vite que le 2 ans : inflation, croissance ou prime de risque budgétaire en hausse")
    else:
        m = ("bear flattening", "le 2 ans monte plus vite que le 10 ans : la banque centrale durcit le ton") if moyenne > 0 else \
            ("bull flattening", "le 10 ans baisse plus vite que le 2 ans : peur sur la croissance, recherche de sécurité")
    return {"mouvement": m[0], "texte": m[0], "lecture": m[1], "pente_pb": round(pente)}


def correlation(a: list, b: list, n: int = 60) -> float | None:
    """Corrélation des variations quotidiennes de deux séries [(date, valeur)] sur les n dernières séances communes."""
    da, db = dict(a), dict(b)
    jours = sorted(set(da) & set(db))
    if len(jours) < n + 1:
        return None
    jours = jours[-(n + 1):]
    ra = [da[jours[i]] / da[jours[i - 1]] - 1 for i in range(1, len(jours)) if da[jours[i - 1]]]
    rb = [db[jours[i]] / db[jours[i - 1]] - 1 for i in range(1, len(jours)) if db[jours[i - 1]]]
    if len(ra) != len(rb) or len(ra) < 20:
        return None
    try:
        return round(statistics.correlation(ra, rb), 2)
    except statistics.StatisticsError:
        return None


# ------------------------------------------------------------------ calcul
def calculer(series: dict, paires: dict, dossiers: dict, latest: dict, agenda: dict, maintenant: datetime, registre: dict | None = None) -> dict:
    """series : {nom: {"points": [[date, valeur]], "source"}} ; fonction pure (testée sans disque)."""
    # lot V18 : registre des chiffres (docs/data/chiffres.json) : la valeur courante de chaque série est celle du registre
    from core import registre_chiffres as rc
    par_serie = {d["serie"]: (registre or {}).get("chiffres", {}).get(k) for k, d in rc.DEFINITIONS.items() if d.get("serie")}

    def pts(nom):
        s = series.get(nom) or {}
        p = [(str(d)[:10], float(v)) for d, v in s.get("points") or [] if v is not None]
        e = par_serie.get(nom) or {}
        if e.get("valeur") is not None and len(str(e.get("date"))) >= 10:
            j = str(e["date"])[:10]
            if p and p[-1][0] == j:
                p[-1] = (j, float(e["valeur"]))
            elif not p or p[-1][0] < j:
                p.append((j, float(e["valeur"])))
        return p

    def src(nom):
        e = par_serie.get(nom) or {}
        p = [x for x in (series.get(nom) or {}).get("points") or [] if x and x[1] is not None]
        if e.get("source") and (not p or str(p[-1][0])[:10] <= str(e.get("date"))[:10]):
            return e["source"]
        return (series.get(nom) or {}).get("source")

    def dernier(nom, d=2, u=""):
        p = pts(nom)
        if not p:
            return nd(f"série {nom} absente du cache")
        return chiffre(p[-1][1], fr(p[-1][1], d) + u, p[-1][0], src(nom), spark=spark(p))

    def cours(paire, d=2):
        f = ((paires.get("fiches") or {}).get(paire) or {}).get("cours_jour") or {}
        if f.get("cours") is None:
            return nd(f"cours du jour de {paire} absent de paires.json")
        return chiffre(f["cours"], fr(f["cours"], d), str(f.get("heure") or "")[:16], f.get("source") or "Twelve Data")

    us2, us10 = pts("USD_2a"), pts("USD_10a")
    w = {}

    # taux
    t2, t10 = dernier("USD_2a", 2, " %"), dernier("USD_10a", 2, " %")
    v2, v10 = variation(us2, 5, en_pb=True), variation(us10, 5, en_pb=True)
    t2["variation_5"], t10["variation_5"] = sgn(v2, 0, " pb sur 5 séances"), sgn(v10, 0, " pb sur 5 séances")
    w["taux"] = {"chiffres": {"us2": t2, "us10": t10},
                 "phrase": (f"Le 2 ans américain est à {t2['texte']} ({ddm(t2.get('date'))}) : c'est ce que le marché attend de la Fed. "
                            + (f"Il a {'baissé' if v2 < 0 else 'monté' if v2 > 0 else 'peu bougé'} de {fr(abs(v2), 0)} pb sur 5 séances : le marché anticipe "
                               f"une Fed {'un peu moins' if v2 < 0 else 'un peu plus'} sévère." if v2 else "")
                            if t2["valeur"] is not None else "Le 2 ans américain est indisponible aujourd'hui.")}

    # réel
    tuile = next((t for e in (dossiers.get("engrenages") or {}).values() for t in e.get("tuiles") or []
                  if str(t.get("libelle") or "").startswith("Taux réel US")), None)
    if tuile and tuile.get("texte") not in (None, "n/d"):
        inf = tuile.get("inflation") or {}
        # lot V17 : l'âge se compte depuis la PUBLICATION de l'inflation utilisée (sinon depuis la date de la tuile)
        d_inf = str(inf.get("publie") or tuile.get("date") or "")[:10]
        age = (maintenant.date() - date.fromisoformat(d_inf)).days if d_inf else None
        pourquoi = f" ; {inf['raison_mois_plus_recent']}" if inf.get("raison_mois_plus_recent") else ""
        reel = chiffre(None, tuile["texte"], str(tuile.get("date") or "")[:10], tuile.get("source"), inflation_du=d_inf,
                       age_jours=age, periode_inflation=inf.get("periode"), note=tuile.get("note"),
                       alerte=(f"inflation publiée le {ddm(d_inf)} ({age} jours){pourquoi}" if age and age > INFLATION_VIEILLE_J else None))
    else:
        reel = nd("taux réel absent des dossiers du jour")
    tips = dernier("USD_reel_10a", 2, " %")
    or_ = dernier("indice_or", 0)
    or_["variation_5"] = sgn(variation(pts("indice_or"), 5, relative=True), 2, " % sur 5 séances")
    w["reel"] = {"chiffres": {"reel_site": reel, "tips_10a": tips, "or": or_, "us10": t10},
                 "phrase": ((f"Le taux réel du site ({reel['texte']}) utilise l'inflation sous-jacente "
                             + (f"de {taux_reel.mois_fr(reel['periode_inflation'])}, " if reel.get("periode_inflation") else "")
                             + f"publiée le {ddm(reel.get('inflation_du'))} : la donnée a {reel.get('age_jours')} jours. "
                             + (f"C'est pourtant la plus récente calculable : {(tuile.get('inflation') or {}).get('raison_mois_plus_recent')}. "
                                if (tuile.get("inflation") or {}).get("raison_mois_plus_recent") else "")
                             if reel.get("alerte") else "")
                            + (f"Le rendement réel à 10 ans des TIPS est à {tips['texte']} ({ddm(tips.get('date'))}) : quand il monte, "
                               "le dollar est soutenu et l'or souffre." if tips["valeur"] is not None else ""))}

    # spread
    sp = {}
    for code, (nom, pays) in PAYS_2A.items():
        p = pts(nom)
        if not p or not us2:
            from core.sources_officielles import refus_connus   # lot V17 : la raison datée du fichier officiel
            raison = refus_connus().get(nom) or ("aucune source gratuite exploitable" if nom.startswith("CNY") else "pas de 2 ans gratuit")
            sp[code] = {**nd(f"n/d, {raison}" if not p else "2 ans américain absent"), "pays": pays}
            continue
        du = dict(us2)
        communs = [(d_, du[d_] - v) for d_, v in p if d_ in du]
        if not communs:
            sp[code] = {**nd("aucune date commune avec le 2 ans américain"), "pays": pays}
            continue
        d_, s_ = communs[-1]
        sp[code] = chiffre(round(s_ * 100), sgn(s_ * 100, 0, " pb"), d_, f"calcul : US 2 ans − {pays} 2 ans ({src(nom)})", pays=pays,
                           variation_5=sgn(variation(communs, 5, en_pb=True), 0, " pb sur 5 séances"),
                           variation_20=sgn(variation(communs, 20, en_pb=True), 0, " pb sur 4 semaines"),
                           us2=dict(us2)[d_], local=dict(p)[d_])
    jpy = cours("USD/JPY")
    de, jp = sp.get("DE") or {}, sp.get("JP") or {}
    w["spread"] = {"chiffres": {**{f"us_{k.lower()}": v for k, v in sp.items()}, "usdjpy": jpy},
                   "phrase": (f"Placer à 2 ans aux États-Unis rapporte {de.get('texte')} de plus qu'en Allemagne et {jp.get('texte')} de plus "
                              f"qu'au Japon ({ddm(de.get('date'))}). Sur 4 semaines, l'écart a varié de {str(de.get('variation_20', 'n/d')).replace(' sur 4 semaines', '')} "
                              f"face à l'Allemagne et de {str(jp.get('variation_20', 'n/d')).replace(' sur 4 semaines', '')} face au Japon.") if de.get("valeur") is not None and jp.get("valeur") is not None
                   else "Écarts de taux indisponibles aujourd'hui."}

    # courbe
    pente = (round((us10[-1][1] - us2[-1][1]) * 100) if us2 and us10 and us2[-1][0] == us10[-1][0] else None)
    forme = None if pente is None else "inversée" if pente < 0 else "plate" if pente < 15 else "normale"
    mv = mouvement_courbe(v2, v10)
    w["courbe"] = {"chiffres": {"us2": t2, "us10": t10,
                                "pente": chiffre(pente, sgn(pente, 0, " pb"), us2[-1][0] if us2 else None, "calcul : 10 ans − 2 ans", forme=forme)
                                if pente is not None else nd("2 ans et 10 ans pas à la même date"),
                                "mouvement": mv},
                   "phrase": (f"Le 10 ans est {'au-dessus' if pente >= 0 else 'en dessous'} du 2 ans de {abs(pente)} pb : la courbe est {forme}. "
                              + (f"Cette semaine : {mv['texte']} ({mv.get('lecture')})." if mv.get("mouvement") else "")) if pente is not None else "Courbe indisponible."}

    # banques centrales
    bcs = {b["devise"]: b for b in (agenda.get("banques_centrales") or [])}
    carry = {d["devise"]: (d.get("carry") or {}) for d in (latest.get("devises") or [])}
    lignes = []
    for dev in ORDRE_BC:
        b, c = bcs.get(dev) or {}, carry.get(dev) or {}
        taux = c.get("taux_directeur")
        lignes.append({"devise": dev, "banque": b.get("court") or dev, "nom": b.get("banque"),
                       "taux": taux, "texte": fr(taux, 2) + " %" if taux is not None else "n/d",
                       "type": b.get("type_taux") or "n/d", "detail": b.get("taux_secondaire") or b.get("taux_texte"),
                       "date": b.get("date_taux") or (latest.get("meta") or {}).get("date_rapport"),
                       "source": f"latest.json (carry) ; {b.get('source_taux') or 'source n/d'}",
                       "prochaine": b.get("prochaine"), "raison": None if taux is not None else "taux absent de latest.json"})
    w["banques"] = {"lignes": lignes, "phrase": "Les taux viennent des données du site (date et type sous chaque taux). Les colonnes « Ma posture » et "
                                                "« Ma lecture » sont à toi : elles restent sur ton appareil."}

    # pétrole
    br, wt = dernier("brent", 2, " $"), dernier("wti", 2, " $")
    br["variation_5"] = sgn(variation(pts("brent"), 5, relative=True), 2, " % sur 5 séances")
    cad = cours("USD/CAD", 4)
    fx_cad = pts("FX_CAD")   # dollars canadiens par dollar américain (Fed H.10)
    corr = correlation(pts("brent"), fx_cad, 60)
    w["petrole"] = {"chiffres": {"brent": br, "wti": wt, "usdcad": cad,
                                 "correlation": chiffre(corr, fr(corr, 2), fx_cad[-1][0] if fx_cad else None,
                                                        "calcul : variations quotidiennes du Brent et de USD/CAD (Fed H.10), 60 séances")
                                 if corr is not None else nd("moins de 60 séances communes entre le Brent et USD/CAD")},
                    "phrase": (f"Le Brent est à {br['texte']} ({ddm(br.get('date'))}). Sur 60 séances, sa corrélation avec USD/CAD est de {fr(corr, 2)} : "
                               + ("ils vont bien en sens inverse, le lien pétrole–dollar canadien fonctionne." if corr is not None and corr < -0.2 else
                                  "le lien habituel est faible en ce moment : à vérifier avant de s'en servir.")) if corr is not None and br["valeur"] is not None
                    else "Pétrole ou corrélation indisponible aujourd'hui."}

    # VIX
    vix = dernier("vix", 2)
    z = zone_vix(vix["valeur"])
    vix["zone"] = z
    audjpy = cours("AUD/JPY")
    w["vix"] = {"chiffres": {"vix": vix, "usdjpy": jpy, "audjpy": audjpy},
                "phrase": (f"VIX à {vix['texte']} ({ddm(vix.get('date'))}) : ambiance de {z}. "
                           + ("Dans cette zone, le yen, le franc suisse et le dollar sont généralement recherchés ; AUD/JPY, le baromètre du risque, "
                              "a tendance à baisser." if z in ("stress", "panique", "nervosité") else
                              "Les devises liées à la croissance (AUD, NZD, CAD) sont plutôt favorisées.")) if vix["valeur"] is not None else "VIX indisponible."}

    # dollar
    dx = dernier("dollar_large", 2)
    dx["variation_5"] = sgn(variation(pts("dollar_large"), 5, relative=True), 2, " % sur 5 séances")
    w["dxy"] = {"chiffres": {"dollar_large": dx, "vix": vix},
                "phrase": (f"L'indice dollar large de la Fed est à {dx['texte']} ({ddm(dx.get('date'))}), {dx['variation_5']}. "
                           + (f"Avec un VIX en zone de {z}, une hausse du dollar correspond au côté « peur » du sourire du dollar." if z in ("stress", "panique")
                              else "")) if dx["valeur"] is not None else "Indice dollar indisponible."}
    ajouter_liens_te(w)
    return {"genere_le": maintenant.isoformat(timespec="seconds"), "widgets": w,
            "note": "Chiffres calculés en Python à partir des données du site, chacun avec sa date et sa source ; phrases construites par gabarits, sans modèle."}


# Lot V17 : lien « Voir sur Trading Economics ↗ » de chaque chiffre (table core/liens_te.py, aucune requête vers leur site)
TE_CHIFFRES = {"us2": ("rendement_2a", "USD"), "us10": ("rendement_10a", "USD"), "reel_site": ("cpi_core", "USD"),
               "us_de": ("rendement_2a", "EUR"), "us_jp": ("rendement_2a", "JPY"), "us_uk": ("rendement_2a", "GBP"),
               "us_ca": ("rendement_2a", "CAD"), "us_au": ("rendement_2a", "AUD"), "us_nz": ("rendement_2a", "NZD")}
TE_MARCHES = {"brent": "brent", "wti": "wti", "dollar_large": "dollar"}   # lot V18 : pas de lien pour l'indice or (proxy), différent de l'or au comptant


def ajouter_liens_te(w: dict) -> None:
    from core import liens_te
    for bloc in w.values():
        for cle, c in (bloc.get("chiffres") or {}).items():
            if isinstance(c, dict):
                c["te"] = (liens_te.lien(*TE_CHIFFRES[cle]) if cle in TE_CHIFFRES else liens_te.MARCHES.get(TE_MARCHES.get(cle)))
        for ligne in bloc.get("lignes") or []:
            ligne["te"] = liens_te.lien("taux_directeur", ligne.get("devise"))


def ecrire(racine: Path, maintenant: datetime | None = None) -> dict | None:
    try:
        racine = Path(racine)
        maintenant = maintenant or datetime.now(timezone.utc)
        docs = racine / "docs" / "data"
        series = (_lire(racine / "data" / "cache" / "collecte_historiques.json").get("donnees") or {}).get("series") or {}
        d = calculer(series, _lire(docs / "paires.json"), _lire(docs / "dossiers.json"), _lire(docs / "latest.json"),
                     _lire(docs / "agenda.json"), maintenant, _lire(docs / "chiffres.json"))
        (docs / "lecons_widgets.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        return d
    except Exception as exc:  # noqa: BLE001 — l'onglet Leçons garde son texte sans les encadrés
        log.error("lecons_widgets.json non écrit : %s", exc)
        return None
