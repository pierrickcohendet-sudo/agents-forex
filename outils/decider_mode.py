"""Décide du mode d'un run « rapport-fx » : complet, completer, hebdo ou rien (étape « Décider du mode » du workflow).

Déclencheurs :
- crons GitHub (secours, parfois retardés de plusieurs heures) ;
- service externe (cron-job.org, docs/GUIDE_DECLENCHEUR.md) : workflow_dispatch avec declencheur=externe et
  creneau=matin | heure | dimanche ;
- lancement manuel (workflow_dispatch, cases « completer » / « hebdo ») : jamais bloqué par le garde-fou.

Règles :
- lot V14 : cron « 7,37 * * * 0-5 » (ou créneau externe « lecture ») : lecture ForexFactory planifiée (mode lecture) si
  une lecture de data/cache/ff_planning.json est due, sinon rien ;
- dimanche (cron 07:15 ou créneau externe « dimanche ») : hebdo ;
- samedi et dimanche 08:15 UTC (cron « 15 8 * * 0,6 » ou créneau externe « moteurs ») : moteurs (dossiers des 8 moteurs seuls) ;
- sans rapport du jour (data/rapports/AAAA-MM-JJ.json, date UTC) : run complet (rattrapage) ;
- avec rapport du jour : complément (le secours de 08:45 ne fait rien) ;
- garde-fou anti-doublon : un déclenchement automatique (cron ou externe) arrivé moins de 20 minutes après un autre
  run « rapport-fx » réussi ou encore en cours ne fait rien (le cron GitHub et cron-job.org tombent au même quart d'heure).
  Lot V18 : un run réussi de moins de 5 minutes (lecture ForexFactory, passage « rien ») ne compte pas — le 08/12/2026, une
  lecture de 08:08 (1 min) a fait sauter le run complet de 08:15, et le rapport n'est arrivé qu'à 11:54.
- lot V18 : alerte ntfy « aucune donnée publiée depuis plus de 2 h » en semaine entre 07:00 et 22:00 UTC, envoyée par les
  passages horaires (cron-job.org) d'après l'heure du dernier commit de données (git log), une fois par heure au plus.

Usage dans le workflow : python3 outils/decider_mode.py  (variables d'environnement EVT, CRON, IN_*, RUNS_JSON, RUN_ID)
Écrit « mode=… » dans $GITHUB_OUTPUT et la raison dans le journal. Python standard seulement (avant l'installation).
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ECART_MIN = 20
DUREE_RUN_LEGER_MIN = 5     # un run terminé en moins de 5 min n'a rien produit d'un run complet (lecture ou « rien »)
ACTIFS = {"in_progress", "queued", "waiting", "requested", "pending"}
ALERTE_ABSENCE_H = 2
FENETRE_ALERTE_UTC = (7, 22)


def _date(iso: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def doublon(runs: list[dict], run_id: str | int | None, maintenant: datetime, ecart_min: int = ECART_MIN) -> dict | None:
    """Autre run réussi ou en cours, créé moins de `ecart_min` minutes avant maintenant (le run courant exclu)."""
    for r in runs or []:
        if str(r.get("databaseId") or r.get("id")) == str(run_id):
            continue
        cree = _date(r.get("createdAt") or r.get("created_at"))
        if cree is None or not timedelta(0) <= maintenant - cree < timedelta(minutes=ecart_min):
            continue
        statut, conclusion = r.get("status"), r.get("conclusion")
        if statut in ACTIFS:
            return r
        if conclusion == "success":
            debut = _date(r.get("startedAt") or r.get("run_started_at")) or cree
            fin = _date(r.get("updatedAt") or r.get("updated_at"))
            if fin is not None and fin - debut < timedelta(minutes=DUREE_RUN_LEGER_MIN):
                continue   # lot V18 : run léger (lecture, « rien ») : il n'a pas fait le travail du passage
            return r
    return None


def alerte_absence(dernier_commit: datetime | None, maintenant: datetime) -> str | None:
    """Lot V18. En semaine entre 07:00 et 22:00 UTC : message si aucune donnée n'a été publiée depuis plus de 2 h. L'écart se
    compte depuis le dernier commit, ou depuis 07:00 UTC le matin (la nuit, l'absence de run est normale)."""
    if maintenant.weekday() >= 5 or not FENETRE_ALERTE_UTC[0] <= maintenant.hour < FENETRE_ALERTE_UTC[1]:
        return None
    ouverture = maintenant.replace(hour=FENETRE_ALERTE_UTC[0], minute=0, second=0, microsecond=0)
    reference = max(dernier_commit, ouverture) if dernier_commit else ouverture
    ecart = maintenant - reference
    if ecart <= timedelta(hours=ALERTE_ABSENCE_H):
        return None
    h, m = divmod(int(ecart.total_seconds() // 60), 60)
    quand = dernier_commit.strftime("%d/%m à %H:%M UTC") if dernier_commit else "n/d"
    return (f"Aucune donnée publiée depuis {h} h {m:02d} (dernier commit du robot : {quand}). "
            "Voir l'onglet Actions du dépôt : run annulé, bloqué ou non déclenché.")


def envoyer_ntfy(sujet: str, texte: str) -> bool:
    """POST https://ntfy.sh/<canal> (bibliothèque standard : étape avant l'installation). Le canal n'apparaît jamais dans le journal."""
    import urllib.request
    try:
        req = urllib.request.Request(f"https://ntfy.sh/{sujet}", data=texte.encode("utf-8"), method="POST",
                                     headers={"Title": "Pipeline FX : runs interrompus", "Priority": "high", "Tags": "warning"})
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"Alerte ntfy non envoyée ({type(exc).__name__})")
        return False


def dernier_commit_git() -> datetime | None:
    import subprocess
    try:
        return _date(subprocess.run(["git", "log", "-1", "--format=%cI"], capture_output=True, text=True, timeout=20).stdout.strip())
    except Exception:  # noqa: BLE001
        return None


CRON_MOTEURS = "15 8 * * 0,6"   # samedi et dimanche, après la remise à zéro du quota Gemini
# Lot V18 : run léger toutes les 15 min en semaine, 06:00-21:00 UTC (cron GitHub en secours de cron-job.org « leger »)
CRONS_LEGER = ("0,15,30,45 6-20 * * 1-5", "0 21 * * 1-5")
COMPLEMENT_DU_MIN = 65   # un passage léger fait le complément horaire si le dernier a plus de 65 min (passage perdu dans la file)
CRON_LECTURES = "7,37 * * * *"   # lot V14 : lectures ForexFactory planifiées (ne fait rien si aucune n'est due)


def lecture_due(planning: dict | None, budget: dict | None, maintenant: datetime, plafond: int = 6) -> tuple[bool, str]:
    """Lot V16.2 : même règle que la collecte (core/ff_planning.lecture_due) — un créneau passé et non couvert est honoré
    par le premier run qui suit, veille comprise ; jamais au-delà du plafond."""
    import sys as _sys
    racine = str(Path(__file__).resolve().parents[1])
    if racine not in _sys.path:
        _sys.path.insert(0, racine)
    from core import ff_planning
    jours = (planning or {}).get("jours") or {}
    j, v = maintenant.date().isoformat(), (maintenant.date() - timedelta(days=1)).isoformat()
    b = budget or {}
    if b.get("date") == j:
        faites, veille = b.get("horodatages") or [], b.get("veille") or {}
        faites_veille = veille.get("horodatages") or [] if veille.get("date") == v else []
    elif b.get("date") == v:
        faites, faites_veille = [], b.get("horodatages") or []
    else:
        faites, faites_veille = [], []
    return ff_planning.lecture_due(jours.get(j), jours.get(v), faites, faites_veille, maintenant, plafond)


def decider_leger(rapport_existe: bool, derniers: dict | None, maintenant: datetime) -> tuple[str, str]:
    """Lot V18 (fonction pure). Passage léger : rattrapage complet sans rapport du jour après 08:15 UTC ; complément si le
    dernier complément (ou run complet) a plus de 65 min entre 09:00 et 22:00 UTC (un passage horaire remplacé dans la file
    de concurrence n'est jamais perdu) ; sinon run léger."""
    ouvre = maintenant.weekday() < 5
    if ouvre and not rapport_existe and maintenant.strftime("%H:%M") >= "08:15":
        return "complet", "passage léger sans rapport du jour : run complet (rattrapage)"
    dernier = max((d for d in (_date((derniers or {}).get("completer")), _date((derniers or {}).get("complet"))) if d), default=None)
    if ouvre and rapport_existe and 9 <= maintenant.hour < 22 and (dernier is None or maintenant - dernier > timedelta(minutes=COMPLEMENT_DU_MIN)):
        return "completer", f"passage léger : dernier complément {dernier.strftime('%H:%M') if dernier else 'n/d'} UTC, plus de {COMPLEMENT_DU_MIN} min"
    return "leger", "run léger : cotations, réels officiels, alertes, fraîcheur"


def decider(evt: str, cron: str, entrees: dict, rapport_existe: bool, runs: list[dict] | None = None,
            run_id: str | None = None, maintenant: datetime | None = None, lecture: tuple[bool, str] | None = None,
            derniers: dict | None = None) -> tuple[str, str]:
    maintenant = maintenant or datetime.now(timezone.utc)
    if (evt == "schedule" and cron in CRONS_LEGER) or (evt == "workflow_dispatch" and entrees.get("declencheur") == "externe"
                                                      and (entrees.get("creneau") or "") == "leger"):
        return decider_leger(rapport_existe, derniers, maintenant)
    if (evt == "schedule" and cron == CRON_LECTURES) or (evt == "workflow_dispatch" and entrees.get("declencheur") == "externe"
                                                         and (entrees.get("creneau") or "") == "lecture"):
        ok, raison = lecture or (False, "planning des lectures non lu")
        return ("lecture", raison) if ok else ("rien", raison)
    vrai = lambda k: str(entrees.get(k, "")).lower() == "true"
    externe = evt == "workflow_dispatch" and entrees.get("declencheur") == "externe"
    creneau = entrees.get("creneau") or ""
    automatique = evt == "schedule" or externe
    if automatique:
        d = doublon(runs or [], run_id, maintenant)
        if d:
            return "rien", (f"garde-fou : un autre run rapport-fx ({d.get('event')}, {d.get('status')}"
                            f"{'/' + str(d.get('conclusion')) if d.get('conclusion') else ''}) a démarré à "
                            f"{d.get('createdAt') or d.get('created_at')}, moins de {ECART_MIN} min avant")
    if (evt == "schedule" and cron == "15 7 * * 0") or (externe and creneau == "dimanche") or (evt == "workflow_dispatch" and vrai("hebdo")):
        return "hebdo", "dossier hebdomadaire des engrenages"
    if (evt == "schedule" and cron == CRON_MOTEURS) or (externe and creneau == "moteurs"):
        return "moteurs", "week-end 08:15 UTC : dossiers des 8 moteurs après la remise à zéro du quota (si encore en Python)"
    if evt == "workflow_dispatch" and not externe:
        return ("completer", "lancement manuel : complément") if vrai("completer") else ("complet", "lancement manuel : run complet")
    if evt == "schedule" and cron == "45 8 * * 1-5" and rapport_existe:
        return "rien", "secours 08:45 : le rapport du jour existe déjà"
    if rapport_existe:   # jamais un second run complet le même jour : il consommerait le quota Gemini une seconde fois
        return "completer", "rapport du jour présent : complément"
    return "complet", "aucun rapport du jour : run complet" + (" (rattrapage)" if creneau == "heure" or cron.startswith("15 9-21") else "")


def main() -> int:
    env = os.environ
    maintenant = datetime.now(timezone.utc)
    rapport = Path("data/rapports") / f"{maintenant.date().isoformat()}.json"
    try:
        runs = json.loads(env.get("RUNS_JSON") or "[]")
    except ValueError:
        runs = []
        print("Liste des runs illisible : garde-fou anti-doublon inactif pour ce passage.")
    entrees = {k: env.get(f"IN_{k.upper()}", "") for k in ("completer", "hebdo", "declencheur", "creneau")}
    def lire(chemin):
        try:
            return json.loads(Path(chemin).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    lecture = lecture_due(lire("data/cache/ff_planning.json"), lire("data/cache/forexfactory_requetes.json"), maintenant)
    try:   # lot V19 (2.6) : page « mois » fermée par le site (403) : aucune lecture ForexFactory qui ne partirait pas
        from core.agenda import page_mois_fermee
        if page_mois_fermee(Path("data/cache")):
            lecture = (False, "page « mois » ForexFactory fermée (403)")
    except Exception as exc:  # noqa: BLE001
        print(f"Page « mois » : état non lu ({exc})")
    if not lecture[0]:   # lot V19 : la page « mois » est fermée (403) ; le passage « lecture » lit aussi les réels officiels dus
        try:
            from core import reels_officiels
            n = reels_officiels.dus(lire("docs/data/agenda.json") or {}, Path("."), maintenant)
            if n:
                lecture = (True, f"{n} réel(s) officiel(s) à lire")
        except Exception as exc:  # noqa: BLE001
            print(f"Réels officiels dus : non évalués ({exc})")
    mode, raison = decider(env.get("EVT", ""), env.get("CRON", ""), entrees, rapport.exists(), runs, env.get("RUN_ID"), maintenant,
                           lecture, lire("data/cache/derniers_runs.json"))
    print(f"Événement : {env.get('EVT')} {env.get('CRON')} {entrees} -> mode : {mode} ({raison})")
    # Lot V18 : alerte « aucune donnée depuis plus de 2 h », envoyée par les passages horaires seulement (une fois par heure)
    horaire = (entrees.get("creneau") in ("heure", "matin")) or str(env.get("CRON", "")).startswith(("15 9-21", "15 8"))
    message = alerte_absence(dernier_commit_git(), maintenant) if horaire else None
    if message:
        print("Alerte : " + message)
        if env.get("NTFY_TOPIC"):
            envoyer_ntfy(env["NTFY_TOPIC"], message)
    sortie = env.get("GITHUB_OUTPUT")
    if sortie:
        with open(sortie, "a", encoding="utf-8") as f:
            f.write(f"mode={mode}\n")
    resume = env.get("GITHUB_STEP_SUMMARY")
    if resume:
        with open(resume, "a", encoding="utf-8") as f:
            f.write(f"## Mode du run\n\n{mode} : {raison}\n\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
