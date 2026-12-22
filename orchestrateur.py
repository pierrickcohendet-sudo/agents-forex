"""Orchestrateur du pipeline FX.

Chaîne quotidienne : collecte (technique -> macro -> news -> calendrier,
séquentielle) -> stratège -> traçabilité -> [lundi : auto-évaluation J-7]
-> critique -> sauvegarde -> Notion -> dashboard web (GitHub Pages).

Chaque étape est isolée : un échec de collecte dégrade le rapport (mention
"donnée non rafraîchie") sans l'empêcher ; un échec de publication notifie
(Slack/email) sans perdre le rapport. Seul un échec du stratège est fatal.

Mode --completer (remplissage progressif intra-journée) : relancé plusieurs
fois dans la journée, il réutilise le cache de scraping (jamais une 2e requête
sur les 6 sites le même jour — déjà garanti par core/scraping.py) et ne
retente QUE les devises/sections encore "analyse indisponible" du rapport déjà
sauvegardé aujourd'hui — tout ce qui a réussi reste intact. Upsert de l'entrée
du jour (Notion + JSON), jamais de doublon. S'il n'y a rien à compléter, le
run s'arrête immédiatement sans rien republier.

Usage :
    python orchestrateur.py                        # auto : hebdo le lundi, mensuel le 1er
    python orchestrateur.py --type quotidien
    python orchestrateur.py --type quotidien --completer   # passage de complément
    python orchestrateur.py --type hebdomadaire     # forcer le mode hebdo sans attendre lundi
    python orchestrateur.py --sans-notion --sans-web
"""
from __future__ import annotations

import argparse
import json
import time
import logging
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import yaml
from dotenv import load_dotenv

from agents import (agent_synthese_v9, agent_consequences, agent_critique, agent_paires, agent_rapport, collecte_intraday, agent_dossier_hebdo, agent_engrenages, agent_redacteur, agent_strategiste, agent_synthese,
                    collecte_calendrier, collecte_flux, collecte_historiques, collecte_macro, collecte_news,
                    collecte_technique)
from core import (bls, accueil, alertes_telephone, briefing, ecart_taux, fraicheur_blocs, alertes, profil_devises, collecte_cache, controle_qualite, quota_twelve, seance, sources, indicateurs, cours, dossiers, evaluation, hebdo, historique_5ans, impact, marche_taux, overrides, precedents,
                  publication_web,
                  registre_macro, saisies_manuelles, site_donnees, tableau_macro)
from core.llm import creer_fournisseur, journal_appels, reinitialiser_journal
from core.notifications import notifier_echec
from core.scraping import ClientScraping
from core.secrets import masquer_secrets
from core.tracabilite import valider_rapport

RACINE = Path(__file__).resolve().parent
log = logging.getLogger("orchestrateur")


class _FiltreSecrets(logging.Filter):
    """Filet de sécurité GLOBAL, appliqué à toute ligne de log (y compris
    log.exception et ses tracebacks complets) : les appels individuels
    masquent déjà les secrets à la source (voir core/secrets.py), mais un
    nouvel appel qui oublierait de le faire ne doit jamais faire fuiter une
    clé — ni dans data/logs/ (gitignored mais lisible sur le runner), ni sur
    la sortie standard d'un run GitHub Actions."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = masquer_secrets(record.getMessage())
        record.args = ()
        # exc_text n'est normalement calculé qu'au formatage (dans le Handler,
        # après les filtres) : le précalculer ici, masqué, pour que le
        # Formatter le réutilise tel quel (voir logging.Formatter.format —
        # il ne reformate exc_info QUE si exc_text est encore vide).
        if record.exc_info and not record.exc_text:
            record.exc_text = masquer_secrets(
                logging.Formatter().formatException(record.exc_info))
        return True


def initialiser_logs(dossier: Path) -> None:
    dossier.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s : %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(dossier / f"{date.today().isoformat()}.log", encoding="utf-8"),
        ],
    )
    logging.getLogger().addFilter(_FiltreSecrets())


ECHECS: list[str] = []   # étapes en échec de ce run (alertes de fin de run)
NON_REECRITS: list[str] = []   # lot V19 : fichiers publiés que leur étape n'a pas réécrits (échec silencieux)
FICHIER_ETAPE = re.compile(r"\(([a-z0-9_]+\.json)\)")


def etape(nom: str, fonction, *args, fatal: bool = False, defaut=None, **kwargs):
    """Exécute une étape ; loggue et notifie l'échec. fatal=True arrête le pipeline."""
    from core import chrono
    t0 = time.monotonic()
    m = FICHIER_ETAPE.search(nom)
    cible = RACINE / "docs" / "data" / m.group(1) if m else None
    avant = cible.stat().st_mtime if cible is not None and cible.exists() else None
    try:
        resultat = fonction(*args, **kwargs)
        log.info("Étape « %s » : OK", nom)
        chrono.noter(nom, time.monotonic() - t0)   # lot V18 : durée de chaque étape (runs trop longs)
        if cible is not None and resultat is None and (cible.stat().st_mtime if cible.exists() else None) == avant:
            _non_reecrit(cible.name, nom, "l'étape a tourné sans réécrire le fichier (erreur attrapée, voir le journal)")
        return resultat
    except Exception as exc:  # noqa: BLE001
        # Trace COMPLÈTE (fichier + ligne) dans data/logs/ ; la notification
        # Slack/email ne reçoit que le résumé.
        log.exception("Étape « %s » en échec", nom)
        ECHECS.append(f"{nom} ({type(exc).__name__})")
        if cible is not None:
            _non_reecrit(cible.name, nom, f"{type(exc).__name__}: {str(exc)[:120]}")
        notifier_echec(nom, f"{type(exc).__name__}: {exc}")
        if fatal:
            raise
        return defaut


def _noter_run(mode: str) -> None:
    """Lot V18 : heure du dernier run complet ou complément (data/cache/derniers_runs.json), lue par le décideur pour que
    les passages légers rattrapent un complément perdu."""
    chemin = RACINE / "data" / "cache" / "derniers_runs.json"
    try:
        d = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d[mode] = datetime.now(timezone.utc).isoformat(timespec="minutes")
    chemin.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def _non_reecrit(fichier: str, nom: str, raison: str) -> None:
    from core import ecritures
    ecritures.noter(RACINE, fichier, nom, raison)
    NON_REECRITS.append(fichier)


def _signaler_non_reecrits() -> None:
    """Lot V19 (partie 1) : avant chaque git push, les fichiers non réécrits de ce run : résumé du run, pastille rouge
    (fraicheur.json recalculé) et alerte ntfy (une par fichier et par jour)."""
    if not NON_REECRITS:
        return
    from core import ecritures
    ligne = ecritures.ligne_resume(ecritures.du_jour(RACINE))
    if ligne:
        _ecrire_resume_run(ligne, titre="Échecs silencieux")
    try:
        cfg = yaml.safe_load((RACINE / "config.yaml").read_text(encoding="utf-8"))
        fraicheur_blocs.ecrire(RACINE, cfg)
        _alertes_telephone(RACINE, cfg)
    except Exception as exc:  # noqa: BLE001
        log.warning("signalement des fichiers non réécrits : %s", exc)


def _registre_chiffres() -> dict:
    """Lot V18 : registre des chiffres clés (docs/data/chiffres.json) puis harmonisation des fichiers publiés."""
    from core import registre_chiffres
    _signaler_non_reecrits()   # lot V19
    r = registre_chiffres.publier(RACINE)
    log.info("Registre des chiffres : %s", r)
    return r


def type_de_rapport(force: str | None) -> str:
    if force and force != "auto":
        return force
    auj = date.today()
    if auj.day == 1:
        return "mensuel"
    if auj.weekday() == 0:  # lundi
        return "hebdomadaire"
    return "quotidien"


def _charger_rapport_existant(dossier_rapports: Path) -> dict | None:
    chemin = dossier_rapports / f"{date.today().isoformat()}.json"
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _lire_cache(dossier: Path, nom: str) -> dict:
    """Dernier cache d'une collecte (quel que soit le jour) : le mode --hebdo ne recollecte pas."""
    try:
        return json.loads((dossier / f"collecte_{nom}.json").read_text(encoding="utf-8")).get("donnees") or {}
    except (OSError, ValueError):
        return {}


def mode_hebdo(config: dict, donnees_dir: Path, dossier_rapports: Path, arguments) -> int:
    """Dossier hebdomadaire d'économiste : chiffres (Python) puis texte (LLM, un appel par engrenage + synthèse)."""
    log.info("=== Dossier hebdomadaire des 8 engrenages — semaine %s ===", agent_dossier_hebdo.semaine_iso())
    docs_data = RACINE / config["publication_web"]["dossier_docs"] / "data"
    chemin = docs_data / "dossiers_hebdo.json"
    try:
        existant = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        existant = None
    try:
        syntheses = json.loads((docs_data / agent_consequences.FICHIER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        syntheses = {}
    dossier_a_faire = agent_dossier_hebdo.a_faire(existant)
    consequences_a_faire = [t for t in ("hebdo", "mensuel") if agent_consequences.a_faire(syntheses, t)]
    if not dossier_a_faire and not consequences_a_faire:
        log.info("--hebdo : dossier et synthèse des conséquences de la semaine déjà complets — rien à faire")
        return 0
    cache = donnees_dir / "cache"
    historiques = etape("collecte historiques 5 ans", collecte_cache.avec_cache, "historiques", cache, date.today(), True,
                        collecte_historiques.collecter, config, defaut={"series": {}, "erreurs": ["étape en échec"]})
    try:
        rapport = json.loads((docs_data / "latest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rapport = None
    registre = registre_macro.charger(donnees_dir / "registre_macro.json")
    les_dossiers = etape("dossiers des engrenages (chiffres)", dossiers.ecrire, RACINE, historiques, registre,
                         _lire_cache(cache, "technique"), config, rapport, _lire_cache(cache, "flux"),
                         _lire_cache(cache, "news"), dossier_rapports, defaut=None)
    if not les_dossiers:
        notifier_echec("dossier hebdo", "dossiers chiffrés indisponibles — aucun appel LLM lancé")
        return 1
    les_precedents = {str(n): etape(f"précédents engrenage {n}", precedents.pour_engrenage, historiques, str(n), defaut=[])
                      for n in range(1, 9)}
    reinitialiser_journal()
    try:
        llm = creer_fournisseur(config)
    except Exception:  # noqa: BLE001
        log.exception("Fournisseur LLM indisponible")
        return 1
    # Synthèse hebdomadaire (et mensuelle le 1er) des conséquences : un appel regroupé chacune, repli Python.
    for type_ in consequences_a_faire:
        etape(f"synthèse {type_} des conséquences", agent_consequences.executer, type_, RACINE, config,
              les_dossiers, llm, defaut=None)
    if not dossier_a_faire:
        if not arguments.sans_web and config.get("publication_web", {}).get("actif", True):
            etape("noms des moteurs (contrôle)", _noms_moteurs, config, defaut={})
            etape("git push (synthèse des conséquences)", publication_web.pousser_git, config["publication_web"], RACINE,
                  "synthèse hebdomadaire des conséquences")
        return 0
    contenu = agent_dossier_hebdo.generer(config, llm, les_dossiers, les_precedents, rapport, existant)
    anciens = ((existant or {}).get("meta") or {}).get("appels_llm", []) if (existant or {}).get("semaine") == contenu["semaine"] else []
    contenu["meta"] = {"appels_llm": (anciens + journal_appels())[-60:],
                       "quota_llm": llm.etat_quota() if hasattr(llm, "etat_quota") else None}
    chemin.write_text(json.dumps(contenu, ensure_ascii=False, indent=1), encoding="utf-8")
    archive = donnees_dir / "hebdo" / f"engrenages_{contenu['semaine']}.json"
    archive.parent.mkdir(parents=True, exist_ok=True)
    archive.write_text(json.dumps(contenu, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = sum(1 for e in contenu["engrenages"].values() if e.get("statut") == "ok")
    log.info("Dossier hebdo : %d engrenage(s) rédigé(s) sur 8, synthèse %s, %d appel(s) LLM", ok,
             (contenu.get("synthese") or {}).get("statut"), len(journal_appels()))
    if not arguments.sans_notion:
        etape("publication Notion (dossier hebdo)", agent_redacteur.publier_dossier_hebdo, config, contenu,
              RACINE / "config.yaml")
    if not arguments.sans_web and config.get("publication_web", {}).get("actif", True):
        etape("git push (dossier hebdo)", publication_web.pousser_git, config["publication_web"], RACINE,
              "dossier hebdomadaire des engrenages")
    return 0


def main() -> int:
    parseur = argparse.ArgumentParser(description="Pipeline de rapport FX quotidien")
    parseur.add_argument("--type", choices=["auto", "quotidien", "hebdomadaire", "mensuel"],
                         default="auto")
    parseur.add_argument("--completer", action="store_true",
                         help="Passage de complément intra-journée : ne retente que les "
                              "devises/sections en échec du rapport déjà sauvegardé aujourd'hui, "
                              "réutilise le cache de scraping, upsert (jamais de doublon).")
    parseur.add_argument("--sans-notion", action="store_true")
    parseur.add_argument("--sans-web", action="store_true")
    parseur.add_argument("--hebdo", action="store_true",
                         help="Dossier hebdomadaire d'économiste des 8 engrenages (dimanche) : un appel LLM par "
                              "engrenage + synthèse finale, à partir des chiffres déjà calculés ; ne refait que ce "
                              "qui manque pour la semaine en cours.")
    parseur.add_argument("--moteurs", action="store_true",
                         help="Régénère seulement les dossiers des 8 moteurs (introductions du jour encore en Python), "
                              "par exemple au premier passage après la remise à zéro du quota, week-end compris.")
    parseur.add_argument("--leger", action="store_true",
                         help="Lot V18 : run léger (toutes les 15 min en semaine) : cotations, réels officiels, alertes, fraîcheur, "
                              "registre des chiffres ; aucun appel au modèle, un commit au plus et seulement si quelque chose a changé")
    parseur.add_argument("--lecture", action="store_true",
                         help="Lot V14 : lecture ForexFactory planifiée (5 à 10 min après une publication forte), puis "
                              "agenda, thermomètres et séance recalculés ; aucun appel au modèle.")
    arguments = parseur.parse_args()

    load_dotenv(RACINE / ".env")
    config = yaml.safe_load((RACINE / "config.yaml").read_text(encoding="utf-8"))
    donnees_dir = RACINE / config["chemins"]["donnees"]
    initialiser_logs(donnees_dir / "logs")
    dossier_rapports = donnees_dir / "rapports"
    dossier_rapports.mkdir(parents=True, exist_ok=True)

    if arguments.hebdo:
        return mode_hebdo(config, donnees_dir, dossier_rapports, arguments)
    if arguments.moteurs:
        return mode_moteurs(config)
    if arguments.lecture:
        return mode_lecture(config)
    if arguments.leger:
        return mode_leger(config)

    type_rapport = type_de_rapport(arguments.type)
    log.info("=== Pipeline FX — rapport %s du %s%s ===", type_rapport, date.today().isoformat(),
             " (complément)" if arguments.completer else "")

    # ---------------------------------------------------------- tableau macro
    # AVANT le test « rien à compléter » : un passage --completer qui n'a rien
    # d'autre à faire doit quand même collecter le créneau ForexFactory dû
    # (ex. 19:15), détecter les saisies manuelles Notion et publier le tableau.
    # Étape isolée : son échec ne bloque jamais le rapport.
    tableau = etape("tableau macro", tableau_macro.mettre_a_jour, config, RACINE,
                    RACINE / "config.yaml", avec_notion=not arguments.sans_notion, defaut=None)
    saisies_notion = (tableau or {}).get("saisies_overrides", {})

    # ------------------------------------------------------- mode --completer
    rapport_existant = None
    if arguments.completer:
        rapport_existant = _charger_rapport_existant(dossier_rapports)
        if rapport_existant is not None:
            # Lot V8.2 : bougies 30 min des paires suivies à chaque passage ; 4 h et 1 j des 36 paires une seconde fois
            # au passage de 13:15 Paris si le budget Twelve Data le permet. Avant la séance : paires.json recalculé ensuite.
            etape("bougies Twelve Data (passage horaire)", collecte_intraday.collecter, config, RACINE, None, "heure", defaut=None)
            # Mises à jour en séance : cotations, « réel » de l'agenda, thermomètres, santé, accueil (sans LLM)
            etape("mises à jour en séance", seance.rafraichir, RACINE, config, rapport_existant, defaut={})
            # Profil des devises (lot V6) : état, moteur du moment, banque centrale (100 % Python, sans LLM)
            etape("profil des devises", profil_devises.ecrire, RACINE, config, defaut=None)
        if rapport_existant is None:
            log.info("--completer sans rapport existant aujourd'hui : passage complet effectué à la place")
        else:
            a_completer = [d["devise"] for d in rapport_existant.get("devises", [])
                          if d.get("score_confluence") is None]
            # Synthèses approfondies manquantes / en échec : retentées SEULES (l'analyse de
            # base de ces devises est réutilisée telle quelle, jamais rappelée au LLM).
            cfg_synthese = config.get("synthese_approfondie") or {}
            synthese_manquantes = [d["devise"] for d in rapport_existant.get("devises", [])
                                   if agent_synthese.synthese_a_faire(d, cfg_synthese)]
            etat_manquant = not rapport_existant.get("synthese_globale", {}).get("etat_du_monde")
            collectes_a_refaire = [n for n in ("technique", "macro", "news")
                                   if collecte_cache.collecte_incomplete(
                                       donnees_dir / "cache", n, date.today())]
            engrenages_manquants = agent_engrenages.a_faire(rapport_existant.get("synthese_globale"),
                                                            config.get("engrenages") or {})
            # Lot V6.1 : le rapport du jour non rédigé (503 du matin par exemple) est aussi rejoué par les compléments
            rapport_manquant = agent_rapport.faut_rediger(rapport_jour_textes(RACINE, config), datetime.now(timezone.utc),
                                                         False)[0]
            if (not a_completer and not etat_manquant and not collectes_a_refaire
                    and not synthese_manquantes and not engrenages_manquants and not rapport_manquant):
                log.info("--completer : rien à compléter aujourd'hui (rapport déjà complet) — analyses inchangées")
                etape("emploi américain (BLS)", bls.collecter, RACINE, defaut=None)
                etape("synthèse V9 (synthese.json)", _synthese_v9, config, None, True, defaut=None)
                etape("dossiers des 8 moteurs (moteurs_dossiers.json)", _dossiers_moteurs, config, None, defaut=None)
                etape("documentaire hebdomadaire (documentaire.json)", _documentaire, config, None, defaut=None)
                etape("briefing du jour (briefing.json)", briefing.ecrire, RACINE, config, defaut=None)
                etape("alertes sur le téléphone (ntfy)", _alertes_telephone, RACINE, config, defaut=None)
                etape("leçons : index et encadrés (lecons_widgets.json)", _lecons, defaut=None)
                etape("fraîcheur des blocs (fraicheur.json)", fraicheur_blocs.ecrire, RACINE, config, defaut=None)
                etape("alertes de fin de run", _alertes_fin_run, RACINE, config, rapport_existant)
                etape("résumé du run : agenda et fraîcheur des données", _ecrire_resume_donnees, RACINE, config)
                if not arguments.sans_web:
                    if (tableau or {}).get("modifie"):
                        etape("site web (site.json)", site_donnees.ecrire, RACINE, config)
                    etape("archive du contexte (Journal)", _contexte, config, defaut={})
                    etape("noms des moteurs (contrôle)", _noms_moteurs, config, defaut={})
                    _noter_run("completer")
                    etape("registre des chiffres (une valeur par chiffre)", _registre_chiffres)   # lot V18
                    etape("git push (séance)", publication_web.pousser_git,
                          config["publication_web"], RACINE, "séance : cours, agenda et thermomètres")
                return 0
            log.info("--completer : %d devise(s) à retenter (%s)%s%s", len(a_completer),
                     ", ".join(a_completer) or "—", " + état du monde" if etat_manquant else "",
                     f" + collecte(s) en erreur : {', '.join(collectes_a_refaire)}"
                     if collectes_a_refaire else "")
            if synthese_manquantes:
                log.info("--completer : synthèse(s) approfondie(s) à retenter seule(s) : %s",
                         ", ".join(synthese_manquantes))
        heure_limite = str(config.get("completer", {}).get("heure_limite", "")).strip()
        if heure_limite:
            try:
                if datetime.now().time() >= datetime.strptime(heure_limite, "%H:%M").time():
                    log.info("--completer : après l'heure limite configurée (%s) — dernier passage "
                             "de la journée, le rapport sera finalisé tel quel", heure_limite)
            except ValueError:
                log.warning("completer.heure_limite mal formée dans config.yaml (%r attendu HH:MM)",
                           heure_limite)

    # Repli manuel (data/overrides/{date}.json) : priorité systématique sur la
    # donnée automatique, pour n'importe quel indicateur. Lecture seule — le
    # pipeline n'écrit jamais dans ce dossier.
    overrides_du_jour = overrides.charger(donnees_dir / "overrides", date.today())
    # Saisies faites dans le Tableau macro Notion : servent aussi à l'analyse ;
    # le fichier manuel du jour garde la priorité.
    overrides_du_jour = saisies_manuelles.fusionner_overrides(overrides_du_jour, saisies_notion)

    # ---------------------------------------------------------------- collecte
    # Séquentielle par construction : jamais d'appels parallèles sur les sites.
    # Twelve Data / FRED / RSS : en mode --completer, cache "1 collecte/jour"
    # (core/collecte_cache.py) — réutilise le résultat du run complet du
    # matin plutôt que de reconsommer du quota API pour des données qui n'ont
    # probablement pas bougé entre deux passages du même jour. Le scraping des
    # 6 sites a déjà sa propre protection équivalente (core/scraping.py).
    dossier_cache = donnees_dir / "cache"

    def _collecter(nom: str, fonction, *args):
        return collecte_cache.avec_cache(nom, dossier_cache, date.today(),
                                         arguments.completer, fonction, *args)

    vide = {"erreurs": ["étape en échec"]}
    technique = etape("collecte technique (Twelve Data)",
                      _collecter, "technique", collecte_technique.collecter, config,
                      defaut={**vide, "devises": {}, "graphiques": {}, "prix_cloture": {},
                              "correlations": {}})
    macro = etape("collecte macro (FRED)",
                  _collecter, "macro", collecte_macro.collecter, config,
                  defaut={**vide, "series": {}, "yield_curve": {"disponible": False},
                          "taux_directeurs": {}})
    news = etape("collecte news (RSS)",
                 _collecter, "news", collecte_news.collecter, config, config["scraping"]["user_agent"],
                 defaut={**vide, "articles": [], "flux": {}})
    client_scraping = ClientScraping(config["scraping"], donnees_dir / "cache")
    calendrier = etape("collecte calendrier (scraping faible empreinte)",
                       collecte_calendrier.collecter, config, client_scraping,
                       defaut={**vide, "evenements": [], "sites": {}, "non_rafraichies": []})
    # COT (CFTC), stocks de brut (EIA), indice or (FRED) : engrenages 5, 7 et 8. Une requête par
    # source et par jour (cache) ; une source en échec n'affecte qu'elle.
    flux = etape("collecte flux (CFTC, EIA, or)", _collecter, "flux", collecte_flux.collecter, config,
                 defaut={**vide, "cot": {}, "eia": None, "or": None})
    # Page Paire (lot V8.2) : bougies 30 min / 4 h / 1 j des paires suivies, 4 h / 1 j des 36 paires (Twelve Data,
    # budget de 500 crédits par jour, 8 par minute au plus, priorité suivies > majeures > croisées) ; un échec
    # laisse les bougies précédentes avec leur date.
    if not arguments.completer:
        etape("collecte bougies (36 paires)", collecte_intraday.collecter, config, RACINE, defaut=None)
    # Historiques 5 ans + dossiers chiffrés des engrenages (percentiles, variations, corrélations) :
    # calcul Python quotidien, AUCUN appel LLM ; docs/data/dossiers.json lu par le site.
    historiques = etape("collecte historiques 5 ans", _collecter, "historiques",
                        collecte_historiques.collecter, config, defaut={**vide, "series": {}})
    # Lot V8.2 : rendements 2 / 10 ans quotidiens sur 1 an (écart de taux de la page Paire), cache complété chaque jour
    etape("cache des rendements (écart de taux)", ecart_taux.mettre_a_jour_cache, config, historiques, defaut=None)
    # Lot V9 : rapport sur l'emploi américain détaillé (API publique du BLS, une requête ; une seconde le jour du NFP)
    etape("emploi américain (BLS)", bls.collecter, RACINE, defaut=None)
    # UNE valeur par indicateur sur tout le site : RSI, moyennes mobiles et volatilité de chaque devise
    # recalculés sur la série unique 5 ans (core/historique_5ans.py) AVANT scores, analyse et publication.
    harmonises = etape("indicateurs techniques (série unique 5 ans)", historique_5ans.harmoniser_technique,
                       technique, historique_5ans.charger(), defaut={})
    if harmonises:
        log.info("RSI harmonisés sur la série 5 ans : %s", harmonises)
    # Simulateur d'impact (§12, palier 11) : études d'événements sur 5 ans, sans LLM -> docs/data/impact.json.
    # AVANT les dossiers : la matrice d'impact y lit la confirmation sur 5 ans de ses règles par devise (lot V5).
    etape("simulateur d'impact (impact.json)", impact.ecrire, RACINE, historique_5ans.charger(), technique,
          registre_macro.charger(donnees_dir / "registre_macro.json"), config, defaut=None)
    dossiers_jour = etape("dossiers des engrenages (dossiers.json)", dossiers.ecrire, RACINE, historiques,
                          registre_macro.charger(donnees_dir / "registre_macro.json"), technique, config,
                          None, flux, news, dossier_rapports, defaut=None)
    # Cours des 9 devises (page Devises) : même série que le RSI et la MM200 -> docs/data/cours.json
    etape("cours des devises (cours.json)", cours.ecrire, RACINE, historique_5ans.charger(), technique, config,
          registre_macro.charger(donnees_dir / "registre_macro.json"), defaut=None)
    # Rendements 2 ans / 10 ans et spread vs USD (Tableau macro) : alimentent la ligne
    # « différentiel de taux » du score de confluence (pondérations inchangées).
    macro["taux_obligataires"] = (tableau or {}).get("resume_taux", {})
    macro["flux"] = flux
    # Une seule valeur par indicateur : les doublons de marché de la collecte macro prennent la valeur canonique
    # de l'historique 5 ans (même valeur, même date, même source que les dossiers et la matrice).
    unifies = etape("source unique des indicateurs de marché", indicateurs.unifier, macro, historiques, defaut=[])
    if unifies:
        log.info("Indicateurs alignés sur l'historique canonique : %s", " ; ".join(unifies))
    # Taux directeurs OFFICIELS (registre) à la place des valeurs de repli de config.yaml ;
    # le carry et les différentiels sont recalculés. La config reste le repli si le registre
    # n'a pas de valeur numérique pour la devise.
    etape("taux directeurs (registre)", marche_taux.appliquer_registre_taux, macro,
          registre_macro.charger(donnees_dir / "registre_macro.json"), config["tableau_macro"], historiques)

    if not technique["devises"] and not macro["series"]:
        notifier_echec("collecte", "aucune donnée technique NI macro — rapport annulé")
        return 1

    # ---------------------------------------------------------------- analyse
    reinitialiser_journal()
    # Lot V15 : le documentaire passe en priorité au premier run après la remise à zéro du quota Gemini (2 appels réservés :
    # chapitres 0 à 4, puis 5 à 8 et final), avant le rapport ; données du run précédent, faits recalculés plus loin.
    etape("documentaire (priorité du quota Gemini)", _documentaire, config, None, True, defaut=None)
    try:
        llm = creer_fournisseur(config)
        if hasattr(llm, "configurer_budget") and config["llm"].get("budget"):
            # Budget du jour : plafond du run du matin (complet), réserves engrenages / rapport (4 le lundi) / devises.
            llm.configurer_budget(config["llm"]["budget"], complet=not arguments.completer,
                                  lundi=date.today().weekday() == 0)
        rapport = etape("agent stratège", agent_strategiste.analyser,
                        config, llm, technique, macro, news, calendrier,
                        dossier_rapports, type_rapport, overrides_du_jour, rapport_existant,
                        extras_synthese={
                            "registre": registre_macro.charger(donnees_dir / "registre_macro.json"),
                            "h5": _historique_5ans(),   # lot V14 : 2 ans US quotidien (thermomètre du moteur 2)
                            "indice_surprise": (tableau or {}).get("indice_surprise", {}),
                            "dossiers": dossiers_jour},
                        fatal=True)
    except Exception:  # noqa: BLE001
        return 1

    rapport = valider_rapport(rapport, config.get("tracabilite", {}).get("mode", "marquer"))

    # Résumé du Tableau macro (remplissage, anomalies, indice de surprise 30 j) : compact,
    # le tableau complet vit dans le registre / Notion / docs/data/tableau_macro.json.
    if tableau and tableau.get("remplissage"):
        indice = tableau.get("indice_surprise", {})
        rapport["tableau_macro"] = {
            "remplissage": {t: {k: v[k] for k in ("valeur", "explique", "vide", "total", "taux_pct")}
                            for t, v in tableau["remplissage"].items()},
            "anomalies": (tableau.get("controles") or {}).get("anomalies", [])[:30],
            "indice_surprise_30j": indice,
        }
        for dev in rapport.get("devises", []):
            dev["indice_surprise_30j"] = indice.get(dev["devise"])

    # Dossiers : recalcul APRÈS l'analyse pour l'engrenage 1 (thème), qui dépend du rapport du jour.
    dossiers_theme = etape("dossiers des engrenages (thème)", dossiers.ecrire, RACINE, historiques,
                           registre_macro.charger(donnees_dir / "registre_macro.json"), technique, config,
                           rapport, flux, news, dossier_rapports, defaut=None)

    # Profil des devises (lot V6, partie A) : ancrage, moteur du moment, banque centrale, état — remplace les notes
    # de confluence en % à l'affichage. Copie compacte dans le rapport archivé (auto-évaluation par état).
    profil = etape("profil des devises", profil_devises.ecrire, RACINE, config, historique_5ans.charger(), technique,
                   defaut=None)
    if profil:
        rapport["profil_devises"] = profil_devises.compact(profil)

    # ------------------------------------------- contrôle qualité (chaque run)
    rapport["controle_qualite"] = etape(
        "contrôle qualité", controle_qualite.controler, rapport, config,
        defaut={"conforme": False, "nb_anomalies": 1,
                "anomalies": ["contrôle qualité en échec"]})
    # Une seule valeur par indicateur : deux briques qui publient deux chiffres différents = anomalie visible
    ecarts = etape("cohérence des indicateurs publiés", lambda: indicateurs.incoherences(
        indicateurs.publiees(rapport, dossiers_theme or dossiers_jour)), defaut=[])
    if ecarts and isinstance(rapport.get("controle_qualite"), dict):
        rapport["controle_qualite"].setdefault("anomalies", []).extend(f"indicateur publié deux fois : {e}" for e in ecarts)
        rapport["controle_qualite"]["nb_anomalies"] = len(rapport["controle_qualite"]["anomalies"])
        rapport["controle_qualite"]["conforme"] = False

    # -------------------------------- base hebdomadaire cumulative (chaque jour)
    dossier_hebdo = donnees_dir / "hebdo"
    etape("base hebdomadaire cumulative", hebdo.upsert_jour, dossier_hebdo, rapport)

    # Sparkline 7 jours (dashboard web) : relit la base qu'on vient d'écrire,
    # aucune nouvelle collecte. Un échec ne prive que du mini-graphique.
    def _injecter_historique() -> None:
        for dev in rapport.get("devises", []):
            dev["historique_score_7j"] = hebdo.historique_recent(
                dossier_hebdo, dev["devise"], date.today(), jours=7)
    etape("historique 7 jours (sparklines)", _injecter_historique)

    # ------------------------- auto-évaluation + analyse weekly (hebdo/mensuel)
    if type_rapport in ("hebdomadaire", "mensuel"):
        precedent = evaluation.charger_rapport_precedent(dossier_rapports, jours=7)
        if precedent:
            resultat = etape("auto-évaluation hebdomadaire", evaluation.evaluer,
                             precedent, rapport.get("prix_cloture", {}),
                             float(config.get("evaluation", {}).get("seuil_neutre_pct", 0.15)))
            if resultat:
                resultat["commentaire_llm"] = agent_strategiste.commenter_auto_evaluation(
                    llm, resultat)
                rapport["auto_evaluation"] = resultat
        else:
            log.info("Pas de rapport J-7 : auto-évaluation sautée (normal au démarrage)")

        def _analyse_weekly() -> dict:
            analyses = {}
            for devise in config["devises"]:
                contenu = hebdo.charger_semaine(dossier_hebdo, devise, date.today())
                if not contenu or not contenu.get("jours"):
                    continue
                metriques = hebdo.metriques_semaine(contenu)
                analyse = {
                    "semaine_iso": contenu["semaine_iso"],
                    "metriques": metriques,
                    "commentaire": agent_strategiste.commenter_analyse_weekly(
                        llm, devise, metriques),
                }
                hebdo.enregistrer_analyse(dossier_hebdo, devise, date.today(), analyse)
                analyses[devise] = analyse
            return analyses

        analyses = etape("analyse weekly (base cumulative)", _analyse_weekly, defaut={})
        if analyses:
            rapport["analyse_weekly"] = analyses

    # --------------------------------------------------------------- critique
    rapport = etape("agent critique", agent_critique.critiquer, llm, rapport,
                    defaut=rapport)

    # Synthèse MENSUELLE des conséquences (le 1er, ou premier passage du mois) : un appel regroupé, APRÈS les
    # engrenages (réserve de quota) ; repli 100 % Python si le modèle ou le quota manque. Aucun nouveau cron.
    etape("synthèse mensuelle des conséquences", agent_consequences.executer, "mensuel", RACINE, config,
          dossiers_theme or dossiers_jour, llm, defaut=None)
    # Journal (lot V5) : synthèse des « Mes paires » par le modèle, un appel groupé par jour, APRÈS les engrenages
    # et les devises (réserve de quota) ; la phrase Python reste si le modèle ou le quota manque.
    etape("synthèse des Mes paires (Journal)", agent_paires.executer, RACINE, config, llm, defaut={})
    # Rapport du jour : sections calculées en Python, communiqués officiels archivés, 2 appels groupés au plus (une fois
    # par jour, après les engrenages et la réserve de quota), repli 100 % Python ; copie Notion au run complet.
    rapport_jour_donnees = etape("rapport du jour", agent_rapport.executer, RACINE, config, llm,
                                 complet=not arguments.completer, defaut=None)
    # Lot V9 : Synthèse en 13 sections (faits Python, 4 appels groupés, secours Groq, repli Python contrôlé)
    etape("synthèse V9 (synthese.json)", _synthese_v9, config, llm, False, defaut=None)
    # Lot V12 : dossiers des 8 moteurs (onglet « 8 engrenages ») ; un appel groupé par jour pour les introductions, Groq en
    # secours, secours Python contrôlé
    etape("dossiers des 8 moteurs (moteurs_dossiers.json)", _dossiers_moteurs, config, llm, defaut=None)
    etape("documentaire hebdomadaire (documentaire.json)", _documentaire, config, llm, defaut=None)
    # Lot V8 : Briefing (page d'accueil), alertes sur le téléphone, fraîcheur des blocs — chacun isolé
    etape("briefing du jour (briefing.json)", briefing.ecrire, RACINE, config, defaut=None)
    etape("alertes sur le téléphone (ntfy)", _alertes_telephone, RACINE, config, defaut=None)
    etape("leçons : index et encadrés (lecons_widgets.json)", _lecons, defaut=None)
    etape("fraîcheur des blocs (fraicheur.json)", fraicheur_blocs.ecrire, RACINE, config, defaut=None)
    if rapport_jour_donnees and not arguments.completer and not arguments.sans_notion:
        # Lot V6.1 : une copie Notion en échec ne rend pas le run rouge ; l'erreur exacte va dans le récapitulatif.
        try:
            url = agent_redacteur.publier_rapport_jour(config, rapport_jour_donnees, RACINE / "config.yaml")
            log.info("Étape « rapport du jour dans Notion » : OK")
            _ecrire_resume_run(ligne_notion(url), titre="Copie Notion")
        except Exception as exc:  # noqa: BLE001
            message = agent_redacteur.erreur_notion(exc)
            log.warning("Rapport du jour dans Notion : copie en échec (%s)", message)
            _ecrire_resume_run(ligne_notion(None, message), titre="Copie Notion")

    # Journal léger des appels LLM (taille estimée + modèle utilisé) : en
    # --completer, s'ajoute à ceux du matin (plafonné) ; puis alerte qualité
    # si un prompt dépasse controle_qualite.seuil_prompt_tokens.
    precedents = ((rapport_existant or {}).get("meta", {}).get("appels_llm", []))
    rapport["meta"]["appels_llm"] = (precedents + journal_appels())[-80:]
    # État du disjoncteur du modèle principal pour CE passage (un passage --completer
    # s'ajoute à ceux du matin, plafonné) : voir core/llm.py, FournisseurAvecSecours.
    # Appels par modèle : ce run (journal) + compteur du jour (fichier d'état, plafond gratuit).
    if hasattr(llm, "etat_quota"):
        rapport["meta"]["quota_llm"] = llm.etat_quota()
    rapport["meta"]["resume_quota"] = ligne_quota(rapport["meta"].get("quota_llm"),
                                                  (rapport.get("synthese_globale") or {}).get("engrenages"))
    _ecrire_resume_run(rapport["meta"]["resume_quota"])
    # Page « Santé » : registre des sources, fraîcheur, certificats des chiffres (calcul Python, aucune requête de plus)
    etape("registre des sources (page Santé)", sources.ecrire, RACINE, config, rapport)
    etape("page d'accueil du jour (accueil.json)", accueil.ecrire, RACINE, config)
    if not arguments.completer:   # cotations de séance aussi au run complet (point de marché du matin)
        etape("cotations de séance", lambda: (RACINE / config["publication_web"]["dossier_docs"] / "data" / "seance.json").write_text(
            json.dumps(seance.cotations(os.environ.get("TWELVE_DATA_API_KEY", "").strip()), ensure_ascii=False, indent=1),
            encoding="utf-8"))
    etape("alertes de fin de run", _alertes_fin_run, RACINE, config, rapport)
    etape("résumé du run : agenda et fraîcheur des données", _ecrire_resume_donnees, RACINE, config)
    appels_run: dict[str, dict] = {}
    for e in rapport["meta"]["appels_llm"]:   # cumul du jour (passages --completer inclus, plafonné)
        c = appels_run.setdefault(e["modele"], {"appels": 0, "echecs": 0})
        c["appels"] += 1
        c["echecs"] += 0 if e.get("ok") else 1
    rapport["meta"]["appels_par_modele"] = appels_run
    if hasattr(llm, "etat_disjoncteur"):
        anciens = (rapport_existant or {}).get("meta", {}).get("disjoncteur", [])
        anciens = anciens if isinstance(anciens, list) else [anciens]
        rapport["meta"]["disjoncteur"] = (anciens + [{
            "heure": datetime.now(timezone.utc).strftime("%H:%M"), **llm.etat_disjoncteur()}])[-12:]
    etape("alerte taille des prompts", controle_qualite.signaler_prompts_volumineux,
          rapport, config)

    # ------------------------------------------------------------- sauvegarde
    chemin = dossier_rapports / f"{rapport['meta']['date_rapport']}.json"
    chemin.write_text(json.dumps(rapport, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("Rapport sauvegardé : %s", chemin)

    # ------------------------------------------------------------ publication
    if not arguments.sans_notion:
        url_notion = etape("publication Notion (base de données)", agent_redacteur.publier,
                           config, rapport, RACINE / "config.yaml")
        if url_notion:
            rapport["meta"]["notion_url"] = url_notion   # lien « Ouvrir dans Notion » du site web
    if not arguments.sans_web and config.get("publication_web", {}).get("actif", True):
        from core import chrono
        etape("durées des étapes", chrono.ecrire, RACINE, "completer" if arguments.completer else "complet")
        _noter_run("completer" if arguments.completer else "complet")
        etape("publication web (docs/)", publication_web.ecrire_donnees,
              rapport, RACINE / config["publication_web"]["dossier_docs"])
        etape("archive du contexte (Journal)", _contexte, config, defaut={})
        etape("noms des moteurs (contrôle)", _noms_moteurs, config, defaut={})
        etape("registre des chiffres (une valeur par chiffre)", _registre_chiffres)   # lot V18
        etape("git push (GitHub Pages)", publication_web.pousser_git,
              config["publication_web"], RACINE)

    critique = rapport.get("critique", {})
    log.info("=== Terminé : biais %s, relecture %s, %d donnée(s) non rafraîchie(s) ===",
             rapport["synthese_globale"]["biais_macro_global"],
             critique.get("validation", "?"), len(rapport.get("donnees_non_rafraichies", [])))
    return 0


def _synthese_v9(config: dict, llm, complement: bool) -> dict | None:
    """Synthèse V9. En complément horaire sans autre travail : le modèle n'est sollicité que si des sections du jour
    sont encore en rédaction automatique (503 du matin par exemple) ; sinon, faits rafraîchis et textes repris."""
    if llm is None and complement:
        try:
            ancien = json.loads((RACINE / config["publication_web"]["dossier_docs"] / "data" / "synthese.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, KeyError):
            ancien = {}
        if ancien.get("date") != date.today().isoformat() or ancien.get("redaction_automatique"):
            try:
                llm = creer_fournisseur(config)
                if hasattr(llm, "configurer_budget") and config["llm"].get("budget"):
                    llm.configurer_budget(config["llm"]["budget"], complet=False, lundi=date.today().weekday() == 0)
            except Exception as exc:  # noqa: BLE001
                log.warning("Synthèse V9 : modèle non initialisé (%s) — secours puis rédaction automatique", exc)
                llm = None
    # Lot V9, livraison 2 : communiqués officiels (votes, vocabulaire, projections) et probabilité de la Fed citée
    from core import actualites, communiques_v9, officiels_v94
    communiques_v9.mettre_a_jour(RACINE, config)
    officiels_v94.collecter(RACINE)   # lot V9.4 : ONS et Eurostat (ne lève jamais)
    try:
        actualites.calculer(RACINE)
    except Exception as exc:  # noqa: BLE001
        log.warning("actualités du jour non calculées : %s", exc)
    s = agent_synthese_v9.executer(RACINE, config, llm)
    if s:
        log.info("Synthèse V9 : %d section(s) rédigée(s) par %s, %d en rédaction automatique",
                 13 - len(s.get("redaction_automatique") or []), ", ".join(s.get("redige_par") or []) or "—",
                 len(s.get("redaction_automatique") or []))
    return s


def rapport_jour_textes(racine: Path, config: dict) -> dict | None:
    """Textes du rapport du jour déjà publiés aujourd'hui (None sinon)."""
    try:
        r = json.loads((Path(racine) / config.get("publication_web", {}).get("dossier_docs", "docs") / "data"
                        / "rapport_jour.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return r.get("textes") if r.get("date") == date.today().isoformat() else None


def ligne_quota(quota: dict | None, engrenages: dict | None) -> str:
    """« Gemini : 17/60, engrenages : fait » — lisible d'un coup d'œil dans le résumé du run."""
    q = quota or {}
    appels, plafond = q.get("appels_aujourdhui"), q.get("plafond_jour")
    statut = (engrenages or {}).get("statut")
    etat = "fait" if statut == "ok" else "abandonnée" if statut == "abandonnee" else "en attente"
    if statut != "ok" and (engrenages or {}).get("quota_atteint"):
        etat += " (quota du jour atteint ; directions et titre en calcul Python)"
    ligne = f"Gemini : {'n/d' if appels is None else appels}/{plafond or 'n/d'}, engrenages : {etat}"
    if q.get("refus_reserve_ce_run"):
        ligne += f" ; {q['refus_reserve_ce_run']} appel(s) refusé(s) pour garder la réserve des engrenages ({q.get('reserve_engrenages')})"
    if q.get("budget"):
        ligne += " — " + ligne_budget(q["budget"])
    return ligne


NOMS_CATEGORIES = {"engrenages": "engrenages", "rapport": "rapport du jour", "devises": "devises", "reste": "reste"}


def _alertes_telephone(racine: Path, config: dict) -> dict:
    """Notifications ntfy (lot V8) : jamais d'échec bloquant ; le nom du canal (secret) n'apparaît jamais."""
    resultat = alertes_telephone.executer(racine, config)
    if resultat.get("ligne"):
        _ecrire_resume_run(resultat["ligne"], titre="Alertes téléphone")
    return resultat


def ligne_notion(url: str | None, erreur: str | None = None) -> str:
    """Récapitulatif de chaque run complet (lot V7.1) : « Notion : copié (id) » ou « Notion : échec (erreur exacte) »."""
    if erreur:
        return f"Notion : échec ({erreur})"
    m = re.search(r"([0-9a-f]{32})", str(url or "").replace("-", ""))
    return f"Notion : copié ({m.group(1)})" if m else "Notion : échec (aucune page renvoyée : configuration Notion absente ?)"


def texte_pannes(b: dict) -> str:
    """« 12/20 » ; au-delà du plafond : « 32 (dont 32 avant le correctif) » (compteur repris d'avant le lot V7)."""
    n, plafond, avant = b.get("pannes_jour", 0), b.get("plafond_pannes", 20), b.get("pannes_avant_correctif") or 0
    if n <= plafond:
        return f"{n}/{plafond}"
    return f"{n} (dont {avant} avant le correctif)" if avant else f"{n} (au-delà du plafond de {plafond})"


def ligne_budget(b: dict) -> str:
    """« Budget (run complet, plafond 45) : prévu engrenages 1 analyse (≤ 2 requêtes)… ; consommé… ; échecs… »."""
    prevu = "; ".join(f"{NOMS_CATEGORIES.get(c, c)} {n} {'analyse' if n < 2 else 'analyses'} (≤ {b['prevu_appels_max'][c]} "
                      f"requêtes)" for c, n in (b.get("prevu_analyses") or {}).items())
    prioritaire = sum((b.get("prevu_appels_max") or {}).values())
    if b.get("plafond") is not None:
        prevu += f"; reste ≤ {max(0, b['plafond'] - prioritaire)}"
    conso = ", ".join(f"{NOMS_CATEGORIES.get(c, c)} {n}" for c, n in (b.get("consomme_run") or {}).items())
    jour = b.get("total_jour")
    echecs = ", ".join(f"{t} × {n}" for t, n in sorted((b.get("echecs_run") or {}).items())) or "aucun"
    ligne = (f"Budget ({'run ' + b.get('mode', '?')}{', lundi' if b.get('lundi') else ''}, plafond "
             f"{b.get('plafond') if b.get('plafond') is not None else 'n/d'}) : prévu {prevu} ; consommé ce run : {conso} "
             f"(jour : {jour}/{b.get('plafond') if b.get('plafond') is not None else 'n/d'}) ; échecs ce run : {echecs}")
    if b.get("pannes_jour") is not None:   # V6.1-bis : 503, 429, délais hors budget, comptés à part
        ligne += f" ; tentatives en panne (hors budget) : {b.get('pannes_run', 0)} ce run, {texte_pannes(b)} aujourd'hui"
    if b.get("plafond_run") is not None:
        ligne += f" ; réponses reçues ce run : {b.get('recues_run', 0)}/{b['plafond_run']}"
    if b.get("mode_panne"):
        ligne += " ; MODE PANNE : priorités seulement, 1 essai chacune, sans repli"
    analyses = b.get("analyses") or {}
    if analyses:
        ligne += " ; analyses : " + ", ".join(
            f"{k} {v['statut']}" + (f" ({v['echec']})" if v.get("echec") else "") for k, v in analyses.items())
    return ligne


def _secours_texte(config: dict):
    try:
        return agent_synthese_v9.Secours(((config.get("synthese_v9") or {}).get("secours")) or {}, RACINE)
    except Exception as exc:  # noqa: BLE001
        log.warning("secours Groq indisponible : %s", exc)
        return None


def _fabrique_documentaire(config: dict, complet: bool = False):
    """Lot V15 : gemini-3.5-flash puis gemini-3.5-flash-lite (budget « documentaire »), puis Groq (modèle du documentaire)."""
    def fabrique():
        from core import redaction_documentaire as rd
        gemini = None
        try:
            gemini = rd.chaine_gemini(config, complet=complet)
        except Exception as exc:  # noqa: BLE001 — clé absente, quota : Groq seul
            log.warning("documentaire : Gemini non initialisé (%s)", exc)
        groq = None
        try:
            groq = rd.secours_groq(config, RACINE)
        except Exception as exc:  # noqa: BLE001
            log.warning("documentaire : Groq non initialisé (%s)", exc)
        return gemini, groq
    return fabrique


def _partage_quota() -> str:
    """Partage du quota Gemini du jour par catégorie (lot V15), lu dans data/cache/quota_llm.json."""
    try:
        q = json.loads((RACINE / "data" / "cache" / "quota_llm.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "quota du jour illisible"
    cats = q.get("categories") or {}
    total = sum(int(v.get("appels", 0)) for v in (q.get("modeles") or {}).values())
    ordre = ["documentaire", "engrenages", "rapport", "devises", "reste"]
    morceaux = [f"{c} {cats.get(c, 0)}" for c in ordre if c in cats or c == "documentaire"]
    pannes = sum(int(v.get("pannes", 0)) for v in (q.get("modeles") or {}).values())
    return (f"{q.get('date')} : {total} réponses reçues — " + ", ".join(morceaux)
            + f" ; {pannes} tentatives en panne ; par modèle : "
            + ", ".join(f"{m} {v.get('appels', 0)}" for m, v in (q.get("modeles") or {}).items()))


def _fabrique_redaction(config: dict):
    """(modèle principal avec le budget d'un passage de complément, secours Groq) : créés seulement si une tentative est due."""
    def fabrique():
        llm = None
        try:
            llm = creer_fournisseur(config)
            if hasattr(llm, "configurer_budget") and config["llm"].get("budget"):
                llm.configurer_budget(config["llm"]["budget"], complet=False, lundi=date.today().weekday() == 0)
        except Exception as exc:  # noqa: BLE001 — quota épuisé, clé absente : Groq seul
            log.warning("modèle principal non initialisé (%s) : secours Groq seul", exc)
        return llm, _secours_texte(config)
    return fabrique


def _dossiers_moteurs(config: dict, llm) -> dict | None:
    """Lot V12 : moteurs_dossiers.json. Introductions : une tentative avant la remise à zéro du quota Gemini et une après
    (08:15 UTC, week-end compris) tant que la version du jour est en rédaction Python. Gemini hors quota ou en panne : Groq.
    Le récapitulatif du run donne « Moteurs : N par le modèle, M par Groq, K en Python »."""
    from agents import agent_moteurs
    d = agent_moteurs.executer(RACINE, config, llm, secours=_secours_texte(config) if llm is not None else None,
                               fabrique=_fabrique_redaction(config))
    if d and (d.get("redaction") or {}).get("ligne"):
        _ecrire_resume_run(d["redaction"]["ligne"], titre="Dossiers des 8 moteurs")
    return d


def _documentaire(config: dict, llm, complet: bool = False) -> dict | None:
    """Lot V13 : documentaire hebdomadaire de l'onglet « 8 engrenages » (docs/data/documentaire/). Titres du run accumulés
    pour la semaine ; récit de chaque moteur rédigé une fois par jour (après 08:15 UTC), Groq si Gemini est hors quota ou en
    panne, secours Python sinon ; récapitulatif « Documentaire : N par le modèle, M par Groq, K en Python »."""
    from core import documentaire
    articles = (((json.loads((RACINE / "data" / "cache" / "collecte_news.json").read_text(encoding="utf-8")) or {}).get("donnees") or {})
                .get("articles")) if (RACINE / "data" / "cache" / "collecte_news.json").exists() else None
    # Lot V15 : jamais le modèle principal du rapport ; la chaîne propre au documentaire est créée seulement si une rédaction est due
    d = documentaire.ecrire(RACINE, config, None, None, None, _fabrique_documentaire(config, complet), articles=articles)
    if d and (d.get("redaction") or {}).get("ligne"):
        _ecrire_resume_run(d["redaction"]["ligne"] + f" · lecture {d.get('lecture_min')} min", titre="Documentaire hebdomadaire")
    _ecrire_resume_run(_partage_quota(), titre="Partage du quota Gemini")
    return d


def mode_moteurs(config: dict) -> int:
    """Passage « --moteurs » (cron du week-end 08:15 UTC) : régénère seulement les dossiers des 8 moteurs si la version du
    jour est en rédaction Python, puis publie. Aucune autre collecte, aucun autre appel au modèle."""
    log.info("=== Dossiers des 8 moteurs seuls (--moteurs) ===")
    # Lot V16.2 : le week-end, la lecture ForexFactory due (base du matin, soir des prévisions de la semaine suivante,
    # créneau manqué) est faite ici aussi ; sans lecture due, aucune requête
    lu = etape("lecture ForexFactory (si due)", _lecture_ff, config, defaut=False)
    d = etape("dossiers des 8 moteurs (moteurs_dossiers.json)", _dossiers_moteurs, config, None, defaut=None)
    doc = etape("documentaire hebdomadaire (documentaire.json)", _documentaire, config, None, defaut=None)
    if (d or doc or lu) and config.get("publication_web", {}).get("actif", True):
        etape("registre des chiffres (une valeur par chiffre)", _registre_chiffres)   # lot V18
        etape("git push (dossiers des moteurs)", publication_web.pousser_git, config["publication_web"], RACINE,
              "dossiers des 8 moteurs et documentaire de la semaine")
    return 0


def _historique_5ans():
    """Cache 5 ans (séries quotidiennes FRED) ; None s'il est illisible (le moteur 2 garde alors le registre)."""
    try:
        from core import historique_5ans
        return historique_5ans.charger()
    except Exception as exc:  # noqa: BLE001
        log.warning("cache 5 ans illisible : %s", exc)
        return None


def _lecons() -> dict:
    """Lot V16 : index des leçons (docs/lecons/index.json, depuis les fichiers .md modifiables sur GitHub) et encadrés « Sur le
    site aujourd'hui » (docs/data/lecons_widgets.json). Le contenu des leçons n'est jamais réécrit."""
    from core import lecons, lecons_widgets
    idx = lecons.ecrire_index(RACINE)
    w = lecons_widgets.ecrire(RACINE)
    return {"lecons": len(idx["lecons"]), "erreurs": idx["erreurs"], "encadres": len((w or {}).get("widgets") or {})}


def _lecture_ff(config: dict) -> bool:
    """Lecture ForexFactory si une lecture planifiée est due (et reprise de l'historique), puis agenda, thermomètres et
    séance recalculés. -> True si la page a été lue."""
    tableau = etape("tableau macro (lecture planifiée)", tableau_macro.mettre_a_jour, config, RACINE, RACINE / "config.yaml",
                    avec_notion=False, defaut=None)
    ff = (tableau or {}).get("ff") or {}
    _ecrire_resume_run(f"page « mois » : {ff.get('statut') or 'n/d'} ({ff.get('note') or ''})"
                       + (f" ; historique : {ff['historique']}" if ff.get("historique") else ""), titre="Lecture ForexFactory")
    if ff.get("statut") != "frais":
        log.info("Lecture ForexFactory : rien de nouveau (%s)", ff.get("note"))
        return False
    etape("mises à jour en séance", seance.rafraichir, RACINE, config, _charger_rapport_existant(RACINE / config["chemins"]["donnees"] / "rapports"),
          defaut={})
    etape("leçons : index et encadrés (lecons_widgets.json)", _lecons, defaut=None)
    return True


INTERVALLE_COTATIONS_MIN = 30   # lot V18 : cotations relues au plus toutes les 30 min par le run léger
BUDGET_LEGER_TWELVE = 200        # crédits Twelve Data par jour réservés au run léger (plafond gratuit : 800)


def cotations_dues(seance_maj: str | None, credits_leger: int, maintenant: datetime | None = None) -> tuple[bool, str]:
    """Fonction pure (lot V18) : relire les 8 cotations (8 crédits) seulement si la dernière lecture a plus de 30 min et si
    le budget du run léger le permet."""
    maintenant = maintenant or datetime.now(timezone.utc)
    if credits_leger + 8 > BUDGET_LEGER_TWELVE:
        return False, f"budget Twelve Data du run léger atteint ({credits_leger}/{BUDGET_LEGER_TWELVE})"
    try:
        age = (maintenant - datetime.fromisoformat(str(seance_maj))).total_seconds() / 60
    except (TypeError, ValueError):
        return True, "aucune cotation lue"
    if age < INTERVALLE_COTATIONS_MIN:
        return False, f"cotations lues il y a {age:.0f} min"
    return True, f"cotations lues il y a {age:.0f} min"


def mode_leger(config: dict) -> int:
    """Lot V18 : run léger (du lundi au vendredi, 06:00-21:00 UTC, toutes les 15 min). Cotations (Twelve Data, quota
    respecté), réels officiels des publications du jour, séries FRED du jour, alertes existantes, fraîcheur, registre des
    chiffres. Aucun appel au modèle ; un commit au plus, seulement si un fichier publié a changé."""
    log.info("=== Run léger (--leger) ===")
    from core import quota_twelve, reels_officiels, seance as sc
    docs = RACINE / config.get("publication_web", {}).get("dossier_docs", "docs") / "data"
    try:
        maj = json.loads((docs / "seance.json").read_text(encoding="utf-8")).get("maj")
    except (OSError, ValueError):
        maj = None
    credits = int(((quota_twelve.etat() or {}).get("par_module") or {}).get("leger", 0)) if hasattr(quota_twelve, "etat") else 0
    dues, raison = cotations_dues(maj, credits)
    resume = {"cotations": raison}
    if dues:
        def _cotations():
            s = sc.cotations(os.environ.get("TWELVE_DATA_API_KEY", "").strip(), module="leger")
            if not s.get("raison"):
                (docs / "seance.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
            return s
        s = etape("cotations (run léger)", _cotations, defaut={})
        resume["cotations"] = (s or {}).get("raison") or f"{len((s or {}).get('cotations') or {})} cotations"
    resume["reels"] = etape("réels officiels de l'agenda", reels_officiels.rafraichir, RACINE, config, defaut={})
    resume["fred"] = etape("séries FRED du jour", sc.rafraichir_fred, RACINE, os.environ.get("FRED_API_KEY", "").strip(), defaut={})
    etape("alertes sur le téléphone (ntfy)", _alertes_telephone, RACINE, config, defaut=None)
    etape("fraîcheur des blocs (fraicheur.json)", fraicheur_blocs.ecrire, RACINE, config, defaut=None)
    _ecrire_resume_run(f"cotations : {resume['cotations']} ; réels officiels : {resume['reels']}", titre="Run léger")
    if config.get("publication_web", {}).get("actif", True):
        etape("registre des chiffres (une valeur par chiffre)", _registre_chiffres)
        etape("git push (run léger)", publication_web.pousser_git, config["publication_web"], RACINE,
              "run léger : cours, réels et fraîcheur")
    return 0


def mode_lecture(config: dict) -> int:
    """Passage « --lecture » (lot V14, A1.5) : la lecture ForexFactory planifiée 5 à 10 min après les publications fortes
    du jour (data/cache/ff_planning.json), puis le réel de l'agenda, les thermomètres et la séance recalculés, et publication.
    Aucun appel au modèle ; si aucune lecture n'est due, rien n'est publié."""
    log.info("=== Lecture ForexFactory planifiée (--lecture) ===")
    from core import reels_officiels
    lu = _lecture_ff(config)
    # lot V19 : la page « mois » est fermée (403) ; les réels officiels sont lus même sans lecture ForexFactory
    bilan = etape("réels officiels de l'agenda", reels_officiels.rafraichir, RACINE, config, defaut={}) or {}
    _ecrire_resume_run(f"réels officiels : {bilan}", titre="Réels officiels")
    if not lu and not bilan.get("appliques"):
        return 0
    if config.get("publication_web", {}).get("actif", True):
        etape("registre des chiffres (une valeur par chiffre)", _registre_chiffres)   # lot V18
        etape("git push (lecture ForexFactory)", publication_web.pousser_git, config["publication_web"], RACINE,
              "lecture ForexFactory : réels de l'agenda")
    return 0


def _contexte(config: dict) -> dict:
    """Lot V10 (B4) : instantané du contexte publié pour la « Lecture du site » du Journal (docs/data/contexte/)."""
    from core import contexte
    r = contexte.archiver(RACINE / config["publication_web"]["dossier_docs"] / "data")
    log.info("Contexte archivé : %s", r)
    return r


def _noms_moteurs(config: dict) -> dict:
    """Lot V10 : filet de sécurité avant publication — « engrenage » hors de l'onglet dédié remplacé par le nom du moteur,
    signalé dans le récapitulatif."""
    from core import noms_moteurs
    bilan = noms_moteurs.nettoyer_publication(RACINE / config["publication_web"]["dossier_docs"] / "data")
    _ecrire_resume_run(("aucun remplacement nécessaire" if not bilan else
                        f"{sum(bilan.values())} remplacement(s) automatique(s) du mot « engrenage » : "
                        + ", ".join(f"{k} ({v})" for k, v in sorted(bilan.items()))), titre="Noms des moteurs")
    return bilan


def _ecrire_resume_run(ligne: str, titre: str = "Quota LLM du jour") -> None:
    log.info("%s : %s", titre, ligne)
    resume = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume:
        try:
            with open(resume, "a", encoding="utf-8") as f:
                f.write(f"## {titre}\n\n{ligne}\n\n")
        except OSError:
            pass


def _alertes_fin_run(racine: Path, config: dict, rapport: dict | None) -> dict:
    """Échecs d'étape, fraîcheur (> 2 fois la normale), quota des engrenages -> alertes.json + issue GitHub."""
    docs = Path(racine) / config.get("publication_web", {}).get("dossier_docs", "docs") / "data"
    try:
        so = json.loads((docs / "sources.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        so = None
    actives = alertes.evaluer(ECHECS, publication_web.ECHEC_PUSH, so, rapport)
    donnees = alertes.ecrire(docs, actives)
    url = (config.get("publication_web") or {}).get("url_site") or "https://pierrickcohendet-sudo.github.io/agents-forex/"
    from core.notifications import notifier_alertes
    donnees["notification"] = notifier_alertes(actives, donnees["change"], alertes.corps_issue(actives, url))
    log.info("Alertes de fin de run : %d active(s) — %s", len(actives), donnees["notification"])
    return donnees


def lignes_resume_donnees(racine: Path, config: dict) -> list[str]:
    """Résumé du run : agenda (noms non traduits), fraîcheur (page Santé), quota Twelve Data, alertes."""
    docs = Path(racine) / config.get("publication_web", {}).get("dossier_docs", "docs") / "data"
    lignes = [quota_twelve.ligne_resume()]
    try:
        ag = json.loads((docs / "agenda.json").read_text(encoding="utf-8"))
        nt = ag.get("non_traduits") or []
        lignes.append(f"Agenda : {ag.get('n_evenements', 0)} évènement(s), consensus {ag.get('consensus', {}).get('etat', 'n/d')} ; "
                      + (f"{len(nt)} nom(s) non traduit(s) : {', '.join(nt[:20])}" if nt else "tous les noms traduits"))
    except (OSError, ValueError):
        lignes.append("Agenda : agenda.json absent")
    try:
        so = json.loads((docs / "sources.json").read_text(encoding="utf-8"))
        alertes = [s for s in so.get("sources") or [] if s.get("fraicheur", {}).get("etat") in ("orange", "rouge")]
        lignes.append("Fraîcheur : " + ("; ".join(f"{s['nom']} ({s['fraicheur']['texte']})" for s in alertes) if alertes
                                         else "aucune donnée plus vieille que deux fois sa fréquence"))
    except (OSError, ValueError):
        pass
    try:
        al = json.loads((docs / "alertes.json").read_text(encoding="utf-8"))
        lignes.append(f"Alertes actives : {len(al.get('actives') or [])}" + (f" — {al['actives'][0]['texte']}" if al.get("actives") else ""))
    except (OSError, ValueError):
        pass
    return lignes


def _ecrire_resume_donnees(racine: Path, config: dict) -> None:
    lignes = lignes_resume_donnees(racine, config)
    for l in lignes:
        log.info(l)
    resume = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume and lignes:
        try:
            with open(resume, "a", encoding="utf-8") as f:
                f.write("## Agenda et fraîcheur des données\n\n" + "\n".join(f"- {l}" for l in lignes) + "\n\n")
        except OSError:
            pass


def _sortie_avec_publication(code: int) -> int:
    """Run rouge si le commit n'a pas été poussé (jamais un vert mensonger) ; raison dans le résumé du run."""
    if not publication_web.ECHEC_PUSH:
        return code
    raison = publication_web.ECHEC_PUSH[-1]
    resume = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume:
        try:
            with open(resume, "a", encoding="utf-8") as f:
                f.write(f"## Publication en échec\n\nLe rapport a été calculé mais **n'a pas été poussé** : {raison}\n")
        except OSError:
            pass
    log.error("Publication en échec : %s", raison)
    return code or 1


if __name__ == "__main__":
    try:
        sys.exit(_sortie_avec_publication(main()))
    except KeyboardInterrupt:
        # Sans ceci, un Ctrl+C pendant une pause de scraping ne laisse AUCUNE
        # trace dans le log — le run semble s'être évaporé.
        logging.getLogger("orchestrateur").warning("Interrompu manuellement (Ctrl+C)")
        sys.exit(130)
