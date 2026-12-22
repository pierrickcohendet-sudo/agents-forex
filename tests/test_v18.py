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


# ------------------------------------------------------------------ 2. une seule valeur par chiffre
import json  # noqa: E402

from core import registre_chiffres as rc  # noqa: E402
from core import reels_officiels as ro  # noqa: E402

D18 = RACINE / "tests" / "donnees" / "v18"


def test_regle_de_choix_plus_recente_puis_priorite():
    fred = {"valeur": 4.78, "date": "2026-12-10", "source": "FRED (DGS2)"}
    tresor = {"valeur": 4.74, "date": "2026-12-11", "source": "Trésor américain (courbe des taux quotidienne)"}
    assert rc.choisir([fred, tresor])["valeur"] == 4.74 and rc.choisir([fred, tresor])["raison"] == "plus récente"
    meme = {**fred, "date": "2026-12-11"}
    assert rc.choisir([meme, tresor])["source"].startswith("Trésor")                   # même date : le Trésor avant FRED
    quote = {"valeur": 1.07834, "date": "2026-12-12T02:32+00:00", "source": "Twelve Data (/quote)"}
    cloture = {"valeur": 1.07826, "date": "2026-12-11", "source": "série unique 5 ans"}
    assert rc.choisir([cloture, quote])["valeur"] == 1.07834                          # la clôture vaut fin du 11/12
    assert rc.choisir([{**quote, "date": "2026-12-11T15:00+00:00"}, cloture])["valeur"] == 1.07826
    assert rc.choisir([{"valeur": None, "date": "2026-12-11"}]) is None


def _docs(tmp_path):
    """Fichiers publiés minimaux avec les écarts constatés le 07/12 (EUR/USD, US 2 ans, VIX, indice or)."""
    D = tmp_path / "docs" / "data"
    (D / "paires").mkdir(parents=True)
    ecrire = lambda n, d: (D / n).write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")  # noqa: E731
    ecrire("briefing.json", {"marches": [
        {"actif": "EUR/USD", "niveau": 1.0872, "heure": "2026-12-07T09:00+00:00", "unite": "%", "serie_30j": [["2026-12-04", 1.0858]], "source": "x"},
        {"actif": "US 2 ans", "niveau": 4.79, "heure": "2026-12-04", "unite": "pb", "serie_30j": [["2026-12-03", 4.86], ["2026-12-04", 4.79]], "source": "Trésor"},
        {"actif": "VIX", "niveau": 21.67, "heure": "2026-12-04", "unite": "pts", "serie_30j": [["2026-12-04", 21.67]], "source": "FRED"}]})
    pts = [[f"2026-{m:02d}-{j:02d}", 1.08] for m in range(3, 12) for j in (1, 8, 15, 22, 29)][:200] + [["2026-12-04", 1.0858]]
    ecrire("cours.json", {"devises": {"EUR": {"points": pts, "mm200": [["2026-12-04", 1.09]], "dernier": 1.0858, "date": "2026-12-04"}}})
    ecrire("paires.json", {"fiches": {"EUR/USD": {"cours_jour": {"cours": 1.0872, "heure": "2026-12-07T09:00+00:00"}}}})
    ecrire("dossiers.json", {"engrenages": {"1": {"tuiles": [{"id": "vix", "valeur": 18.46, "date": "2026-12-03", "texte": "18,46", "unite": "pts"},
                                                             {"id": "us2a", "valeur": 4.86, "date": "2026-12-03", "texte": "4,86 %", "unite": "%"},
                                                             {"id": "indice_or", "valeur": 2287.0, "date": "2026-12-03", "texte": "2 287"}]}}})
    ecrire("tableau_macro.json", {"cellules": {"rendement_2a": {"USD": {"Actuel": {"etat": "valeur", "valeur": "4,86 %", "date": "2026-12-03"}}}},
                                  "lignes": [{"indicateur": "rendement_2a", "devise": "USD", "Actuel": "4,86 %"}]})
    ecrire("paires/EUR-USD.json", {"chandeliers": {"30min": {"bougies": [["2026-12-07 09:00:00", 1.0860, 1.0875, 1.0855, 1.0869]],
                                                              "annotations": {"type": "dernier", "valeur": 1.0869}}}})
    return D


def test_harmonisation_meme_valeur_dans_tous_les_fichiers(tmp_path):
    _docs(tmp_path)
    hist = {"series": {"USD_2a": {"source": "Trésor américain (courbe des taux quotidienne)", "points": [["2026-12-03", 4.86], ["2026-12-04", 4.79]]},
                       "vix": {"source": "FRED (VIXCLS)", "points": [["2026-12-03", 18.46], ["2026-12-04", 21.67]]},
                       "indice_or": {"source": "FRED (NASDAQQGLDI)", "points": [["2026-12-04", 2290.0]]}}}
    seance = {"cotations": {"EUR/USD": {"prix": 1.0872, "heure_utc": "2026-12-07T09:12+00:00", "source": "Twelve Data (/quote)"}}}
    reg = rc.construire(hist, seance, json.loads((tmp_path / "docs/data/cours.json").read_text(encoding="utf-8")))
    avant = rc.divergences(tmp_path, reg)
    assert {"fx.EURUSD", "taux.US2A", "vol.VIX", "idx.OR_NASDAQ"} <= set(avant)
    with mock_lecons():
        rc.harmoniser(tmp_path, reg)
    assert rc.divergences(tmp_path, reg) == {}                      # objectif : 0 chiffre divergent
    D = tmp_path / "docs" / "data"
    c = json.loads((D / "cours.json").read_text(encoding="utf-8"))["devises"]["EUR"]
    assert c["points"][-1] == ["2026-12-07", 1.0872] and c["dernier"] == 1.0872             # l'écran lit le dernier point
    b = {m["actif"]: m for m in json.loads((D / "briefing.json").read_text(encoding="utf-8"))["marches"]}
    assert b["VIX"]["niveau"] == 21.67 and b["US 2 ans"]["niveau"] == 4.79
    bg = json.loads((D / "paires" / "EUR-USD.json").read_text(encoding="utf-8"))["chandeliers"]["30min"]["bougies"][-1]
    assert bg[4] == 1.0872 and bg[2] >= 1.0872                                              # bougie en cours = cours du registre
    tm = json.loads((D / "tableau_macro.json").read_text(encoding="utf-8"))
    assert tm["cellules"]["rendement_2a"]["USD"]["Actuel"]["valeur"] == "4,79 %" and tm["lignes"][0]["Actuel"] == "4,79 %"
    dos = json.loads((D / "dossiers.json").read_text(encoding="utf-8"))["engrenages"]["1"]["tuiles"]
    assert [t["valeur"] for t in dos] == [21.67, 4.79, 2290.0]


def mock_lecons():
    from unittest import mock
    return mock.patch("core.lecons_widgets.ecrire", return_value=None)


def test_or_deux_chiffres_deux_libelles():
    assert "proxy" in rc.DEFINITIONS["idx.OR_NASDAQ"]["libelle"] and "XAU/USD" in rc.DEFINITIONS["mp.OR_XAUUSD"]["libelle"]
    assert rc.DEFINITIONS["idx.OR_NASDAQ"]["serie"] != rc.DEFINITIONS["mp.OR_XAUUSD"]["serie"]


# ------------------------------------------------------------------ 3.1 contrôle croisé des cours
BCE = rc.lire_bce_xml((D18 / "bce_90j.xml").read_text(encoding="utf-8"))


def test_bce_lecture_et_orientation():
    t = BCE["2026-12-11"]
    assert t["USD"] == 1.082 and t["JPY"] == 174.42
    assert rc.cours_bce(t, "EUR") == 1.082 and round(rc.cours_bce(t, "JPY"), 3) == round(174.42 / 1.082, 3)   # yens pour 1 dollar
    assert round(rc.cours_bce(t, "GBP"), 4) == round(1.082 / t["GBP"], 4)                                      # dollars pour 1 livre


def test_bce_relaie_h10_en_retard():
    series = {"FX_EUR": {"source": "FRED (DEXUSEU, Fed H.10)", "points": [["2026-12-04", 1.0841]]}}
    assert rc.relayer_h10(series, {"historique": BCE}, date_(2026, 12, 13)) == ["EUR"]
    assert series["FX_EUR"]["points"][-1] == ["2026-12-11", 1.082] and "relais BCE" in series["FX_EUR"]["source"]
    frais = {"FX_EUR": {"points": [["2026-12-11", 1.08]]}}
    assert rc.relayer_h10(frais, {"historique": BCE}, date_(2026, 12, 14)) == []                               # 1 jour ouvré : pas de relais


def test_controle_croise_signale_au_dela_de_0_3_pct(tmp_path):
    cours = {"devises": {"EUR": {"points": [["2026-12-11", 1.07826]]}, "JPY": {"points": [["2026-12-11", 1 / 161.394448]]}}}
    c = {x["paire"]: x for x in rc.controle_croise(cours, {"series": {}}, {"historique": BCE})}
    assert c["EUR/USD"]["alerte"] and c["EUR/USD"]["ecart_bce_pct"] == -0.35
    assert not c["USD/JPY"]["alerte"]
    D = tmp_path / "docs" / "data"
    D.mkdir(parents=True)
    (D / "fraicheur.json").write_text(json.dumps({"blocs": {"cours": {"series": [], "maj": "2026-12-12T08:00:00+00:00"}}}), encoding="utf-8")
    assert rc.signaler_fraicheur(tmp_path, list(c.values())) == 1
    f = json.loads((D / "fraicheur.json").read_text(encoding="utf-8"))
    assert f["blocs"]["cours"]["etat"] == "orange" and "EUR/USD (contrôle croisé du 11/12)" in f["blocs"]["cours"]["texte"]


def date_(*a):
    from datetime import date
    return date(*a)


# ------------------------------------------------------------------ 3.2 réels de l'agenda à la source officielle
BLS = json.loads((D18 / "bls_v1_extrait.json").read_text(encoding="utf-8"))


def test_lecteur_bls_sans_reseau():
    assert ro.lire_bls(BLS, "CUUR0000SA0", "aa") == {"valeur": 3.7, "periode": "2026-11"}
    assert ro.lire_bls(BLS, "LNS14000000", "niveau") == {"valeur": 4.0, "periode": "2026-11"}
    assert ro.lire_bls(BLS, "CES0000000001", "diff_k")["valeur"] == -6.0
    assert ro.formater(-6.0, "diff_k") == "-6K" and ro.formater(3.7, "aa") == "3.7%"


def test_reel_officiel_valide_seulement_pour_la_publication_du_jour():
    spec = ro.SERIES[("USD", 884)]
    assert ro.valide({"valeur": 3.7, "periode": "2026-11"}, date_(2026, 12, 10), spec)[0]
    assert not ro.valide({"valeur": 3.7, "periode": "2026-10"}, date_(2026, 12, 10), spec)[0]             # ancien mois : attendre
    assert ro.valide({"valeur": 3.6, "periode": "2026-10", "publie_le": "2026-11-18"}, date_(2026, 11, 18), spec)[0]
    assert ro.periode_attendue(date_(2026, 10, 29), trimestriel=True) == "2026-Q3"
    assert ro.lire_abs_csv("REF_AREA,FREQ,TIME_PERIOD,OBS_VALUE\nAUS,M,2026-09,4.74\nAUS,M,2026-10,4.86483265\n") == {"valeur": 4.9, "periode": "2026-10"}


def test_reel_officiel_dans_la_colonne_et_l_infobulle_existantes():
    e = {"devise": "USD", "evenement_en": "CPI y/y", "consensus": "3.6%", "type": "Chiffre", "date_paris": "2026-12-10"}
    ro.appliquer(e, "3.7%", "BLS (CPI)", datetime(2026, 12, 10, 13, 34, tzinfo=UTC), {"indicateurs": {}})
    assert e["publie"] == "3.7%" and e["publie_releve"]["source"] == "BLS (CPI)" and "source : BLS (CPI)" in e["ecart"]["texte"]
    ff = {"devise": "USD", "publie": "3.7%", "sources": ["ForexFactory"], "ecart": {"texte": "au-dessus"}}
    ro.appliquer(ff, "3.7%", "BLS (CPI)", datetime(2026, 12, 10, 13, 40, tzinfo=UTC), {})
    assert ff["publie"] == "3.7%" and ff["ecart"]["texte"] == "au-dessus · confirmé par BLS (CPI)" and "BLS (CPI)" in ff["sources"]


def test_candidates_delai_impact_et_essais():
    ag = {"jours": [{"evenements": [
        {"ff_id": 1, "devise": "USD", "ff_ebase": 884, "impact": "fort", "iso_utc": "2026-12-10T13:30:00+00:00"},
        {"ff_id": 2, "devise": "USD", "ff_ebase": 884, "impact": "faible", "iso_utc": "2026-12-10T13:30:00+00:00"},
        {"ff_id": 3, "devise": "NZD", "ff_ebase": 173, "impact": "fort", "iso_utc": "2026-12-10T13:30:00+00:00"}]}]}
    assert ro.candidates(ag, datetime(2026, 12, 10, 13, 31, tzinfo=UTC), {}) == []                      # moins de 3 min
    assert [c["evenement"]["ff_id"] for c in ro.candidates(ag, datetime(2026, 12, 10, 13, 40, tzinfo=UTC), {})] == [1]
    assert ro.candidates(ag, datetime(2026, 12, 10, 13, 40, tzinfo=UTC), {}, {"1": ro.ESSAIS_MAX_AUTRES}) == []   # V19 : FRED, 24 essais


# ------------------------------------------------------------------ 3.3 run léger
def test_run_leger_heures_rattrapage_et_complement():
    dm = _decideur()
    wf = yaml.safe_load((RACINE / ".github" / "workflows" / "rapport.yml").read_text(encoding="utf-8"))
    crons = [c["cron"] for c in wf[True]["schedule"]] if True in wf else [c["cron"] for c in wf["on"]["schedule"]]
    assert "0,15,30,45 6-20 * * 1-5" in crons and "0 21 * * 1-5" in crons
    assert wf["concurrency"]["group"] == "rapport-fx" and wf["concurrency"]["cancel-in-progress"] is False   # même groupe
    lun = lambda h, m: datetime(2026, 12, 14, h, m, tzinfo=UTC)  # noqa: E731
    assert dm.decider("schedule", "0,15,30,45 6-20 * * 1-5", {}, False, [], "1", lun(7, 0))[0] == "leger"   # avant 08:15
    assert dm.decider("schedule", "0,15,30,45 6-20 * * 1-5", {}, False, [], "1", lun(8, 30))[0] == "complet"
    assert dm.decider("workflow_dispatch", "", {"declencheur": "externe", "creneau": "leger"}, True, [], "1", lun(10, 30),
                      derniers={"completer": "2026-12-14T09:16+00:00"})[0] == "completer"                    # complément perdu
    assert dm.decider("workflow_dispatch", "", {"declencheur": "externe", "creneau": "leger"}, True, [], "1", lun(10, 0),
                      derniers={"completer": "2026-12-14T09:16+00:00"})[0] == "leger"


def test_run_leger_quota_twelve():
    import orchestrateur as o
    t = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
    assert o.cotations_dues("2026-12-14T09:40:00+00:00", 0, t) == (False, "cotations lues il y a 20 min")
    assert o.cotations_dues("2026-12-14T09:20:00+00:00", 0, t)[0]
    assert not o.cotations_dues("2026-12-14T09:00:00+00:00", o.BUDGET_LEGER_TWELVE - 4, t)[0]
    assert o.BUDGET_LEGER_TWELVE + 500 + 40 <= 800        # bougies (500) + marge (40) + run léger : sous le plafond gratuit
    src = (RACINE / "orchestrateur.py").read_text(encoding="utf-8")
    debut = src.index("def mode_leger")
    corps = src[debut:src.index("\ndef ", debut + 10)]
    assert "llm" not in corps.lower().replace("aucun appel au modèle", "") and corps.count("pousser_git") == 1


def test_point_du_jour_sans_heure_n_est_pas_une_cloture():
    """22/12 : la série unique porte un point du jour (valeur en cours) ; la cotation de 14:18 est plus récente."""
    from datetime import date as _d
    quote = {"valeur": 161.654, "date": "2026-12-22T14:18+00:00", "source": "Twelve Data (/quote)"}
    jour = {"valeur": 161.681, "date": "2026-12-22", "source": "série unique 5 ans"}
    assert rc.choisir([jour, quote], _d(2026, 12, 22))["valeur"] == 161.654
    assert rc.choisir([jour, quote], _d(2026, 12, 23))["valeur"] == 161.681     # le lendemain : c'est une clôture
