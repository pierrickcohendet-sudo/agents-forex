"""Briefing du jour (lot V8) : page d'accueil « utile en séance », calculée en Python -> docs/data/briefing.json.

Titre du jour (décision de banque centrale aujourd'hui, sinon le thème), trois lignes Contexte / Scénario / Paire, tableau
« Jour de décision » (précédent / attendu / publié pour le taux, les votes et le discours, réaction de la paire principale
après publication), publications du jour (heures UTC exactes : le site n'y calcule que les comptes à rebours), bandes des
sessions à l'heure de Paris (heures locales des places : changements d'heure été/hiver compris), paires à regarder en
premier, seuils au bord, bandeau de 8 marchés. Réécrit à chaque run (les runs horaires remplissent « publié »).
Aide à la décision : aucun ordre d'achat ou de vente.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from core import noms_moteurs as nm

log = logging.getLogger(__name__)

PAIRE_PRINCIPALE = {"USD": "EUR/USD", "EUR": "EUR/USD", "GBP": "GBP/USD", "JPY": "USD/JPY", "CHF": "USD/CHF",
                    "CAD": "USD/CAD", "AUD": "AUD/USD", "NZD": "NZD/USD", "CNY": "USD/CNY"}
# Heures locales d'ouverture des places (convention de marché) : converties chaque jour à l'heure de Paris.
SESSIONS = [("Asie", "Asia/Tokyo", 9, 18), ("Londres", "Europe/London", 8, 17), ("New York", "America/New_York", 8, 17)]
MARCHES = ["Indice dollar (formule du DXY, non officiel)", "EUR/USD", "GBP/USD", "USD/JPY", "US 2 ans", "Or (XAU/USD)", "Brent", "VIX"]
CONVICTION = {"faible": "faible", "moyen": "moyenne", "fort": "forte", "eleve": "élevée"}
CAS_LECTURE = {"hausse": ("Hausse, ton restrictif", "Hausse, ton accommodant"),
               "baisse": ("Baisse, ton accommodant", "Baisse, ton restrictif"),
               "statu_quo": ("Maintien, ton restrictif", "Maintien, ton accommodant")}


def _zone(nom: str):
    from zoneinfo import ZoneInfo
    return ZoneInfo(nom)


def _lire(chemin: Path) -> dict | None:
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def sessions_paris(jour: date) -> list[dict]:
    """Bandes des sessions en heures décimales de Paris (ex. Londres 9,0 → 18,0 en hiver), selon les heures locales."""
    paris = _zone("Europe/Paris")
    sortie = []
    for nom, tz, h1, h2 in SESSIONS:
        z = _zone(tz)
        debut = datetime.combine(jour, time(h1), z).astimezone(paris)
        fin = datetime.combine(jour, time(h2), z).astimezone(paris)
        d = debut.hour + debut.minute / 60 + (-24 if debut.date() < jour else 0)
        f = fin.hour + fin.minute / 60 + (-24 if fin.date() < jour else 24 if fin.date() > jour else 0)
        sortie.append({"nom": nom, "debut": round(d, 2), "fin": round(f, 2), "fuseau": tz,
                       "texte": f"{nom} : {h1:02d}:00–{h2:02d}:00 heure locale ({tz})"})
    return sortie


def _sans_prefixe(t: str, prefixe: str) -> str:
    return re.sub("^" + re.escape(prefixe), "", t or "").strip()


def titre_du_jour(rj: dict, aujourd: str) -> tuple[str, dict | None]:
    """« Journée Banque d'Angleterre : hausse attendue de 25 pb à 13:00 » s'il y a une décision aujourd'hui, sinon le thème."""
    bq = next((b for b in rj.get("banques") or [] if b.get("date") == aujourd), None)
    if bq:
        nom = re.sub(r"\s*\(.*\)", "", bq.get("banque") or bq.get("court") or "Banque centrale")
        b = bq.get("badge") or {}
        attente = (f"{b['texte']} de {abs(b['pb'])} pb" if b.get("pb") and b.get("sens") in ("hausse", "baisse")
                   else b.get("texte") or "décision")
        return f"Journée {nom} : {attente} à {bq.get('heure') or 'heure n/d'}", bq
    return (rj.get("theme") or {}).get("titre") or "Thème du jour n/d", None


def lignes_contexte(rj: dict, entete: dict) -> list[list[str]]:
    t, ess = rj.get("theme") or {}, (rj.get("essentiel") or {}).get("lignes") or []
    trouve = lambda p: next((x for x in ess if x.startswith(p)), None)   # noqa: E731
    scen = trouve("Le mieux confirmé à ce jour : ") or trouve("Aucun scénario")
    paire = trouve("Paire à suivre en premier : ")
    devises = next((x for x in ess if "Soutenue" in x or "Sous pression" in x or "sans direction" in x), None)
    contexte = (f"{t.get('titre', 'Thème n/d')} : {entete.get('alignes', 'n/d')} moteurs sur {entete.get('evaluables', 'n/d')} "
                f"suivent le thème, conviction {CONVICTION.get(t.get('conviction'), t.get('conviction') or 'n/d')}.")
    return [["Contexte", contexte],
            ["Scénario", _sans_prefixe(scen or "n/d : scénarios absents du rapport", "Le mieux confirmé à ce jour : ")],
            ["Paire", (_sans_prefixe(paire, "Paire à suivre en premier : ").rstrip(".") if paire else "n/d")
             + (f". Devises : {devises}" if devises else "")]]


def _ts(iso: str | None) -> float | None:
    try:
        return datetime.fromisoformat(str(iso)).timestamp()
    except (TypeError, ValueError):
        return None


def reaction(paire: str, iso_decision: str, fiche: dict | None, cotations: dict) -> dict | None:
    """Variation de la paire depuis la CLÔTURE de la bougie 30 min qui précède l'heure de publication (bougie de 12:30
    pour une décision à 13:00, close à 13:00), au cours de séance (Twelve Data). Correctif V9 (0.6) : jamais depuis une
    bougie plus ancienne (08:00 le jour de la BoE) ; si la bougie n'est pas encore collectée : n/d avec la raison."""
    t0 = _ts(iso_decision)
    q = (cotations or {}).get(paire) or {}
    bougies = (((fiche or {}).get("chandeliers") or {}).get("30min") or {}).get("bougies") or []
    if t0 is None:
        return None
    attendue = datetime.fromtimestamp(t0 - 1800, tz=timezone.utc)
    lib = attendue.astimezone(_zone("Europe/Paris")).strftime("%H:%M")
    if q.get("prix") is None or _ts(q.get("heure_utc")) is None or _ts(q.get("heure_utc")) <= t0:
        return {"paire": paire, "variation_pct": None, "raison": "cours de séance postérieur à la publication pas encore relevé"}
    ref = next((b for b in bougies if abs((_ts(str(b[0]).replace(" ", "T") + "+00:00") or 0) - (t0 - 1800)) < 60), None)
    if ref is None:
        return {"paire": paire, "variation_pct": None,
                "raison": f"bougie 30 min de {lib} (Paris) pas encore collectée : réaction mesurée au passage horaire suivant"}
    return {"paire": paire, "variation_pct": round((q["prix"] / ref[4] - 1) * 100, 2), "depuis": ref[0], "depuis_paris": lib,
            "cours": q["prix"], "heure_utc": q.get("heure_utc"),
            "source": f"Twelve Data (clôture de la bougie 30 min de {lib}, cours de séance)"}


def jour_de_decision(bq: dict, evenements: list[dict], rj: dict, paires: dict | None, cotations: dict) -> dict:
    devise = bq.get("devise")
    du_jour = [e for e in evenements if e.get("devise") == devise]
    bc = [e for e in du_jour if e.get("type") == "Réunion BC"]
    votes = next((e for e in bc if re.search(r"vote", (e.get("evenement_en") or "") + (e.get("evenement") or ""), re.I)), None)
    taux = next((e for e in bc if e is not votes), None)
    discours = next((e for e in du_jour if e.get("type") == "Discours" and e.get("impact") == "fort"), None)
    ligne = lambda lib, e, prec, att: {"libelle": lib, "precedent": prec, "attendu": att,   # noqa: E731
                                       "publie": (e or {}).get("publie"), "heure": (e or {}).get("heure_paris") or bq.get("heure"),
                                       "iso_utc": (e or {}).get("iso_utc")}
    # Correctif V9 (0.5) : le précédent est celui publié avant la décision (ForexFactory), figé ; le taux du registre
    # passe au nouveau niveau dès la publication (BoE du 05/11 : 4,00 % affiché au lieu de 3,75 %)
    lignes = [ligne("Taux directeur", taux, (taux or {}).get("precedent") or bq.get("taux_precedent") or bq.get("taux"), bq.get("consensus"))]
    if votes:
        lignes.append(ligne("Votes du comité", votes, votes.get("precedent"), votes.get("consensus")))
    lignes.append(ligne("Discours du gouverneur", discours, None, None) if discours else
                  {"libelle": "Discours du gouverneur", "precedent": None, "attendu": None, "publie": None, "heure": None,
                   "raison": "aucun discours à fort impact à l'Agenda aujourd'hui"})
    paire = PAIRE_PRINCIPALE.get(devise)
    fiche = ((paires or {}).get("fiches") or {}).get(paire)
    a_bougies = bool((((fiche or {}).get("chandeliers") or {}).get("30min") or {}).get("bougies"))
    sens = (bq.get("badge") or {}).get("sens") or "statu_quo"
    interp = {x[0].split(" (")[0]: x[1] for x in rj.get("interpretation") or [] if isinstance(x, list) and len(x) == 2}
    cas = [{"titre": "Si " + c[0].lower() + c[1:].replace(", ton", " avec ton"), "lecture": interp.get(c)}
           for c in CAS_LECTURE.get(sens, ()) if interp.get(c)]
    return {"banque": bq.get("banque"), "court": bq.get("court"), "devise": devise, "heure": bq.get("heure"),
            "badge": bq.get("badge"), "lignes": lignes, "cas": cas,
            "paire": paire, "paire_bougies": a_bougies,
            # bougies 30 min de la paire principale, copiées ici : la page d'accueil ne charge pas paires.json
            "bougies_30min": (((fiche or {}).get("chandeliers") or {}).get("30min") or {}).get("bougies") if a_bougies else None,
            "raison_bougies": None if a_bougies else "bougies 30 min collectées seulement pour les paires suivies (Journal)",
            "reaction": reaction(paire, (taux or {}).get("iso_utc"), fiche, cotations) if (taux or {}).get("publie") else None,
            "note": "Le tableau se remplit à la publication ; le run horaire suivant ajoute le résultat et la réaction."}


# ------------------------------------------------------------------ lot V18b : « Ce qui est dans les prix »
JOURS_ABR = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]
ECHELLE_BARRE_PB = 150   # ±150 pb : barre pleine
NOTE_PRIX = ("Au-dessus de 0, le marché attend des taux plus hauts sur deux ans. Approximation ; pour la Fed et la BoE, le site "
             "affichera les probabilités tirées des contrats à terme (Fed d'Atlanta, courbe OIS de la BoE).")


def _pct(v) -> str:
    return f"{float(v):.2f}".replace(".", ",") + " %"


def phrase_ensuite(ecart_pb: float | None) -> str:
    """« Et ensuite » (seuils du lot V18b) : au-delà de +50 pb, d'autres hausses ; +15 à +50, une hausse de plus ;
    −15 à +15, pas de mouvement net ; en dessous de −15, plutôt des baisses."""
    if ecart_pb is None:
        return "Au-delà de cette réunion : n/d, faute de rendement à 2 ans gratuit pour cette devise."
    points = f"{abs(ecart_pb) / 100:.2f}".replace(".", ",")
    sens = "au-dessus du" if ecart_pb >= 0 else "en dessous du"
    if ecart_pb > 50:
        attente = "le marché attend encore d'autres hausses"
    elif ecart_pb > 15:
        attente = "le marché attend une hausse de plus"
    elif ecart_pb >= -15:
        attente = "le marché n'attend pas de mouvement net"
    else:
        attente = "le marché attend plutôt des baisses"
    return f"Au-delà de cette réunion, {attente} : le 2 ans est {points} point {sens} taux directeur."


def reunion(precedent, consensus) -> dict:
    """Pastille « À la réunion » : écart entre le consensus et le taux actuel (ForexFactory), en pb."""
    p, c = nombre_taux(precedent), nombre_taux(consensus)
    if p is None or c is None:
        return {"texte": "consensus n/d", "classe": "", "pb": None}
    pb = round((c - p) * 100)
    if pb > 0:
        return {"texte": f"hausse de {pb} pb attendue", "classe": "warn", "pb": pb}
    if pb < 0:
        return {"texte": f"baisse de {abs(pb)} pb attendue", "classe": "acc", "pb": pb}
    return {"texte": "statu quo attendu", "classe": "", "pb": 0}


def nombre_taux(v):
    import re
    m = re.match(r"\s*[<>]?\s*(-?\d+(?:[.,]\d+)?)", str(v or ""))
    return float(m.group(1).replace(",", ".")) if m else None


def dans_les_prix(agenda: dict | None, registre: dict | None, config: dict | None, maintenant: datetime | None = None) -> dict:
    """Décisions de banques centrales des 7 prochains jours (Agenda) ; rendement à 2 ans et taux directeur du registre des
    chiffres (docs/data/chiffres.json : même valeur partout). Tout est calculé ici ; le navigateur n'affiche que du texte."""
    import yaml
    from core import registre_chiffres as rc
    from core.sources_officielles import refus_connus
    if config is None:
        try:
            config = yaml.safe_load((Path(__file__).resolve().parents[1] / "config.yaml").read_text(encoding="utf-8"))
        except OSError:
            config = {}
    maintenant = maintenant or datetime.now(timezone.utc)
    agenda = agenda or {}
    aujourd = date.fromisoformat(agenda.get("aujourdhui") or maintenant.astimezone(_zone("Europe/Paris")).date().isoformat())
    fin = aujourd + timedelta(days=7)
    corr = ((config.get("tableau_macro") or {}).get("correspondances") or {}).get("taux_directeur") or {}
    ids = {d: {f.get("id") for f in (m.get("ff") or [])} for d, m in corr.items()}
    banques = {b["devise"]: b for b in agenda.get("banques_centrales") or []}
    R = (registre or {}).get("chiffres") or {}
    absents = {f"{d}_{m}": s.get("absent") for d, par in (((config.get("tableau_macro") or {}).get("taux_obligataires") or {}).get("sources") or {}).items()
               for m, s in (par or {}).items() if (s or {}).get("absent")}
    refus = refus_connus()
    lignes = []
    for j in agenda.get("jours") or []:
        if not (aujourd.isoformat() <= str(j.get("date")) < fin.isoformat()):
            continue
        for e in j.get("evenements") or []:
            dev = e.get("devise")
            if e.get("ff_ebase") not in ids.get(dev, set()):
                continue
            b = banques.get(dev) or {}
            jour = date.fromisoformat(e["date_paris"])
            y2 = R.get(rc.DEUX_ANS.get(dev, "")) or {}
            dr = R.get(f"dir.{dev}") or {}
            if y2.get("valeur") is not None and dr.get("valeur") is not None:
                ecart = round((y2["valeur"] - dr["valeur"]) * 100)
                anticip = {"pb": ecart, "texte": f"{'+' if ecart > 0 else '−' if ecart < 0 else ''}{abs(ecart)} pb",
                           "barre": max(-1.0, min(1.0, ecart / ECHELLE_BARRE_PB)),
                           "infobulle": f"2 ans {_pct(y2['valeur'])} ({y2.get('source')}, {str(y2.get('date'))[8:10]}/{str(y2.get('date'))[5:7]}) − "
                                        f"taux directeur {_pct(dr['valeur'])}",
                           "y2": y2["valeur"], "y2_date": y2.get("date"), "dir": dr["valeur"], "dir_date": dr.get("date")}
            else:
                raison = (refus.get(f"{dev}_2a") or absents.get(f"{dev}_2a") or ("taux directeur absent" if y2.get("valeur") is not None
                                                                                  else "pas de rendement à 2 ans gratuit pour cette devise"))
                anticip = {"pb": None, "raison": raison}
            lignes.append({"devise": dev, "banque": b.get("banque") or dev, "court": b.get("court"), "iso_utc": e.get("iso_utc"),
                           "quand": f"{JOURS_ABR[jour.weekday()]} {jour.strftime('%d/%m')} · {e.get('heure_paris')} Paris",
                           "actuel": _pct(nombre_taux(e.get("precedent"))) if nombre_taux(e.get("precedent")) is not None else None,
                           "attendu": _pct(nombre_taux(e.get("consensus"))) if nombre_taux(e.get("consensus")) is not None else None,
                           "publie": e.get("publie"), "reunion": reunion(e.get("precedent"), e.get("consensus")),
                           "anticipations": anticip, "ensuite": phrase_ensuite(anticip["pb"])})
    lignes.sort(key=lambda l: l.get("iso_utc") or "")
    sortie = {"titre": "Ce qui est dans les prix", "lignes": lignes, "note": NOTE_PRIX,
              "sous_titre": (f"Les {len(lignes)} banque{'s' if len(lignes) > 1 else ''} centrale{'s' if len(lignes) > 1 else ''} qui "
                             f"décide{'nt' if len(lignes) > 1 else ''} cette semaine · consensus ForexFactory · anticipations : écart entre le "
                             "rendement à 2 ans et le taux directeur"),
              "sources": "Agenda (ForexFactory) ; registre des chiffres (docs/data/chiffres.json)"}
    if not lignes:
        # lot V19 : tri sur la date seule (deux banques le même jour : la comparaison des dictionnaires plantait l'écriture) ;
        # toutes les banques du même jour sont nommées ; le LPR de la PBoC (fixing mensuel) seulement s'il n'y a rien d'autre
        connues = [(b["prochaine"], b) for b in banques.values() if b.get("prochaine") and b["prochaine"] >= aujourd.isoformat()]
        hors_lpr = [x for x in connues if x[1].get("devise") != "CNY"]
        prochaines = sorted(hors_lpr or connues, key=lambda x: x[0])
        if prochaines:
            p = prochaines[0][0]
            noms = [b.get("banque") or b.get("devise") for d, b in prochaines if d == p]
            liste = noms[0] if len(noms) == 1 else ", ".join(noms[:-1]) + " et " + noms[-1]
            sortie["aucune"] = (f"Aucune décision de banque centrale cette semaine. Prochaine{'s' if len(noms) > 1 else ''} réunion"
                                f"{'s' if len(noms) > 1 else ''} connue{'s' if len(noms) > 1 else ''} : {liste}, le {p[8:10]}/{p[5:7]}/{p[:4]}.")
        else:
            sortie["aucune"] = "Aucune décision de banque centrale cette semaine ; prochaine réunion n/d (aucune date au calendrier collecté)."
    return sortie


def calculer(rj: dict, dossiers: dict | None, agenda: dict | None, paires: dict | None, seance: dict | None,
             maintenant: datetime | None = None, registre: dict | None = None) -> dict:
    maintenant = maintenant or datetime.now(timezone.utc)
    aujourd = (agenda or {}).get("aujourdhui") or maintenant.astimezone(_zone("Europe/Paris")).date().isoformat()
    entete = ((dossiers or {}).get("cockpit") or {}).get("entete") or {}
    jour = next((j for j in (agenda or {}).get("jours") or [] if j.get("date") == aujourd), {}) or {}
    champs = ("iso_utc", "heure_paris", "heure_connue", "devise", "evenement", "type", "impact", "precedent", "consensus",
              "publie", "votes", "badge", "ecart")
    evenements = [{k: e.get(k) for k in champs} for e in jour.get("evenements") or [] if e.get("iso_utc")]
    titre, bq = titre_du_jour(rj, aujourd)
    top = rj.get("watchlist_top3") or []
    tw = (rj.get("textes") or {}).get("watchlist") or {}
    lignes_m = {l.get("actif"): l for l in (rj.get("point_marche") or {}).get("lignes") or []}
    return {
        "genere_le": maintenant.isoformat(timespec="seconds"), "date": aujourd, "rapport_genere_le": rj.get("genere_le"),
        "titre": titre, "titre_source": "décision de banque centrale du jour (Agenda)" if bq else "thème du jour (8 moteurs du marché)",
        "lignes": lignes_contexte(rj, entete),
        "sessions": sessions_paris(date.fromisoformat(aujourd)),
        "evenements": evenements,
        "dans_les_prix": dans_les_prix(agenda, registre, None, maintenant),   # lot V18b
        "decision": jour_de_decision(bq, evenements, rj, paires, (seance or {}).get("cotations") or {}) if bq else None,
        "paires": [{"paire": w["paire"], "libelle": w.get("libelle"), "score": w.get("score"),
                    "texte": (tw.get(w["paire"]) or {}).get("haussier") or (w.get("scenario_haussier") or {}).get("texte")}
                   for w in top[:3]],
        "au_bord": ((dossiers or {}).get("cockpit") or {}).get("au_bord") or (rj.get("tableau_de_bord") or {}).get("au_bord") or [],
        "marches": [lignes_m[a] for a in MARCHES if a in lignes_m],
        "mention": "Aide à la décision : aucun ordre d'achat ou de vente.",
    }


def _paires_completes(docs: Path) -> dict:
    """paires.json léger + détail (bougies) des paires suivies et des paires principales des banques centrales."""
    from core import paires as pm
    leger = _lire(docs / "paires.json") or {}
    return pm.lire_complet(docs, sorted(set(leger.get("mes_paires") or []) | set(PAIRE_PRINCIPALE.values())))


def ecrire(racine: str | Path, config: dict, maintenant: datetime | None = None) -> dict | None:
    """Écrit docs/data/briefing.json à partir des JSON déjà publiés du run ; ne lève jamais."""
    try:
        docs = Path(racine) / config.get("publication_web", {}).get("dossier_docs", "docs") / "data"
        rj = _lire(docs / "rapport_jour.json")
        if not rj:
            return None
        from core import registre_chiffres as rc   # lot V18b : même registre que chiffres.json (même règle, mêmes caches)
        cache = Path(racine) / "data" / "cache"
        registre = rc.construire((_lire(cache / "collecte_historiques.json") or {}).get("donnees") or {}, _lire(docs / "seance.json"),
                                 _lire(docs / "cours.json"), (_lire(cache / "bce_reference.json") or {}).get("dernier"), maintenant,
                                 (_lire(docs / "agenda.json") or {}).get("banques_centrales"))
        donnees = calculer(rj, _lire(docs / "dossiers.json"), _lire(docs / "agenda.json"), _paires_completes(docs),
                           _lire(docs / "seance.json"), maintenant, registre)
        (docs / "briefing.json").write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
        return donnees
    except Exception as exc:  # noqa: BLE001
        log.error("briefing.json non écrit : %s", exc)
        return None
