"""Lot V18 : fiabilité et fraîcheur, sans changement visuel.

Partie 1 : runs (cause du trou du 07-08/12/2026, garde-fou, alerte ntfy, délai) et correctif V16.1 des récits.
"""
from __future__ import annotations

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import yaml

from core import documentaire as doc
from core import redaction_documentaire as rd

RACINE = Path(__file__).resolve().parents[1]


def _decideur():
    spec = importlib.util.spec_from_file_location("decider_mode_v18", RACINE / "outils" / "decider_mode.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


UTC = timezone.utc


# ------------------------------------------------------------------ 1.1 runs
def test_lecture_courte_ne_bloque_plus_le_run_du_matin():
    """08/12/2026 : lecture ForexFactory de 08:08 (1 min) ; cron-job.org à 08:15 -> « rien » (garde-fou), rapport à 11:54."""
    dm = _decideur()
    runs = [{"databaseId": 1, "createdAt": "2026-12-08T08:08:07Z", "startedAt": "2026-12-08T08:08:10Z",
             "updatedAt": "2026-12-08T08:09:09Z", "status": "completed", "conclusion": "success", "event": "schedule"}]
    maintenant = datetime(2026, 12, 8, 8, 15, 45, tzinfo=UTC)
    mode, raison = dm.decider("workflow_dispatch", "", {"declencheur": "externe", "creneau": "matin"}, False, runs, "2", maintenant)
    assert mode == "complet", raison
    # un vrai run (plus de 5 min) ou un run en cours bloque toujours le doublon
    long = [{**runs[0], "updatedAt": "2026-12-08T08:14:59Z", "startedAt": "2026-12-08T08:08:10Z"}]
    assert dm.decider("workflow_dispatch", "", {"declencheur": "externe", "creneau": "matin"}, False, long, "2", maintenant)[0] == "rien"
    encours = [{**runs[0], "status": "in_progress", "conclusion": None}]
    assert dm.decider("schedule", "15 8 * * 1-5", {}, False, encours, "2", maintenant)[0] == "rien"


def test_alerte_aucune_donnee_depuis_plus_de_2h():
    dm = _decideur()
    veille = datetime(2026, 12, 7, 21, 58, tzinfo=UTC)
    assert dm.alerte_absence(veille, datetime(2026, 12, 8, 8, 15, tzinfo=UTC)) is None          # depuis 07:00 : 1 h 15
    m = dm.alerte_absence(veille, datetime(2026, 12, 8, 9, 15, tzinfo=UTC))
    assert m and "2 h 15" in m and "07/12 à 21:58 UTC" in m
    assert dm.alerte_absence(datetime(2026, 12, 8, 9, 0, tzinfo=UTC), datetime(2026, 12, 8, 10, 15, tzinfo=UTC)) is None
    assert dm.alerte_absence(veille, datetime(2026, 12, 8, 22, 30, tzinfo=UTC)) is None          # hors fenêtre 07-22 UTC
    assert dm.alerte_absence(veille, datetime(2026, 12, 12, 12, 0, tzinfo=UTC)) is None          # samedi


def test_workflow_delai_et_quota_garde_si_annule():
    wf = yaml.safe_load((RACINE / ".github" / "workflows" / "rapport.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["rapport"]
    assert job["timeout-minutes"] >= 70   # le run complet dure 39 à 57 min
    quota = next(s for s in job["steps"] if s.get("name", "").startswith("Garder le compteur"))
    assert "cancelled()" in quota["if"]
    dec = next(s for s in job["steps"] if s.get("name") == "Décider du mode")
    assert "startedAt,updatedAt" in dec["run"] and "NTFY_TOPIC" in dec["env"]


def test_duree_des_etapes(tmp_path):
    from core import chrono
    chrono.ETAPES.clear()
    chrono.noter("collecte bougies (36 paires)", 712.4)
    chrono.noter("petite étape", 0.4)
    run = chrono.ecrire(tmp_path, "complet")
    assert run["etapes"] == [["collecte bougies (36 paires)", 712.4]] and run["mode"] == "complet"


# ------------------------------------------------------------------ 1.2 correctif V16.1 des récits
HUMEURS = rd.humeur_jours([("2026-12-04", 18.0), ("2026-12-07", 17.2), ("2026-12-08", 19.0), ("2026-12-09", 19.1)],
                          ["2026-12-07", "2026-12-08", "2026-12-09"])


def test_humeur_jour_par_jour_calculee():
    assert [h["code"] for h in HUMEURS] == ["recule", "monte", "stable"]
    assert HUMEURS[0]["humeur"] == "la peur recule" and HUMEURS[0]["variation"] == -0.8
    f = rd.fait_humeur(HUMEURS)
    assert f["texte"].startswith("Humeur du marché jour par jour") and "lundi 07/12 : VIX 17,20 (−0,80), la peur recule" in f["texte"]


def test_peur_refusee_un_jour_de_recul():
    ctx = {"humeurs": HUMEURS, "alignes": 3, "evaluables": 7}
    assert rd.controle_contexte(["Lundi, la peur a dominé les marchés."], ctx)            # recul ce jour-là
    assert rd.controle_contexte(["Le 07/12, la prudence l'emportait."], ctx)
    assert not rd.controle_contexte(["Lundi, la peur recule nettement."], ctx)            # le texte dit le recul
    assert not rd.controle_contexte(["Mardi, la peur est revenue."], ctx)                 # mardi : la peur monte
    c = rd.controler({"paragraphes": ["Lundi, l'aversion au risque a dominé. " + "mot " * 130]}, [], None, ctx)
    assert c["bloquant"] and "le 07/12 alors que la peur recule" in c["vocabulaire"][0]


def test_majorite_refusee_si_alignement_minoritaire():
    assert rd.controle_contexte(["Une majorité de moteurs pousse le dollar."], {"alignes": 3, "evaluables": 7})
    assert rd.controle_contexte(["La majorité des moteurs est alignée."], {"alignes": 4, "evaluables": 8})   # moitié : refusé
    assert not rd.controle_contexte(["Une majorité de moteurs pousse le dollar."], {"alignes": 5, "evaluables": 7})
    p = rd.prompt_groupe({"1": {"nom": "x", "question": "q", "faits": []}}, {"humeurs": HUMEURS, "alignes": 3, "evaluables": 7})
    assert "HUMEUR JOUR PAR JOUR" in p and "la peur recule" in p and "n'écris pas « majorité »" in p


def test_titre_aversion_un_jour_de_recul_nuance_dans_les_faits():
    ch = {"numero": 1, "etat": {}}
    jours = [{"date": "2026-12-07", "titre": "Aversion au risque, dollar soutenu", "alignes": 3, "humeur": HUMEURS[0]},
             {"date": "2026-12-08", "titre": "Signaux mixtes", "alignes": 2, "humeur": HUMEURS[1]}]
    f = next(x for x in rd.faits_chapitre(ch, {}, jours) if x["sens"] == "évolution du thème")
    assert "mais la peur recule ce jour-là" in f["texte"]
    assert not rd.controle_contexte([f["texte"]], {"humeurs": HUMEURS})


def test_thermometre_change_regeneration_ou_phrase_depuis():
    avant = {"libelle": "le thermomètre « VIX »", "etat": "calme", "direction": "Risque neutre", "valeur": "16,2", "date": "2026-12-07"}
    apres = {**avant, "etat": "seuil franchi", "direction": "Risk off", "valeur": "24,1", "date": "2026-12-09"}
    assert doc.thermo_change(avant, apres) and not doc.thermo_change(avant, dict(avant)) and not doc.thermo_change(None, apres)
    phrase = doc.phrase_depuis(avant, apres)
    assert phrase.startswith("Depuis ce récit : le thermomètre « VIX » est passé de « calme » à « seuil franchi »")
    assert "« Risque neutre » devient « Risk off »" in phrase and "(au 09/12, 24,1)" in phrase
    entree = {"semaine": "2026-S50", "jour": "2026-12-09", "forts": []}
    midi = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    assert doc.doit_rediger_recit(entree, "2026-S50", midi, [], thermos_changes=["6"])[0] is True
    assert doc.doit_rediger_recit(entree, "2026-S50", midi, [], thermos_changes=[])[0] is False
