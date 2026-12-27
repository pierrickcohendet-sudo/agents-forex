"""Lot V19 : Briefing débloqué, réels de l'Agenda sans la page « mois », agenda juste, fraîcheur honnête, textes."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml

from core import briefing

RACINE = Path(__file__).resolve().parents[1]
CONFIG = yaml.safe_load((RACINE / "config.yaml").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ partie 1 : briefing.ecrire entier
@pytest.fixture
def depot(tmp_path):
    D = tmp_path / "docs" / "data"
    D.mkdir(parents=True)
    for f in ("rapport_jour.json", "dossiers.json", "agenda.json", "paires.json", "seance.json", "cours.json"):
        if (RACINE / "docs" / "data" / f).exists():
            shutil.copy(RACINE / "docs" / "data" / f, D / f)
    (tmp_path / "data" / "cache").mkdir(parents=True)
    return tmp_path


def _banques(depot, banques, jours=None):
    p = depot / "docs" / "data" / "agenda.json"
    a = json.loads(p.read_text(encoding="utf-8"))
    a["aujourdhui"] = "2026-12-22"
    a["banques_centrales"] = banques
    a["jours"] = jours if jours is not None else []
    p.write_text(json.dumps(a, ensure_ascii=False), encoding="utf-8")


def test_briefing_ecrit_deux_banques_le_meme_jour(depot):
    """22/12 : la Fed et la BoC le 27/01/2027 ; la comparaison des dictionnaires plantait l'écriture."""
    _banques(depot, [{"devise": "USD", "banque": "Réserve fédérale (Fed)", "prochaine": "2027-01-27"},
                     {"devise": "CAD", "banque": "Banque du Canada (BoC)", "prochaine": "2027-01-27"},
                     {"devise": "CNY", "banque": "Banque populaire de Chine (PBoC)", "prochaine": "2027-01-20"}])
    d = briefing.ecrire(depot, CONFIG)
    assert d is not None and json.loads((depot / "docs/data/briefing.json").read_text(encoding="utf-8"))["dans_les_prix"]
    assert d["dans_les_prix"]["aucune"] == ("Aucune décision de banque centrale cette semaine. Prochaines réunions connues : "
                                            "Réserve fédérale (Fed) et Banque du Canada (BoC), le 27/01/2027.")   # LPR de la PBoC écarté


def test_briefing_ecrit_aucune_decision_ni_date(depot):
    _banques(depot, [{"devise": "NZD", "banque": "Banque de réserve de Nouvelle-Zélande (RBNZ)", "prochaine": None}])
    d = briefing.ecrire(depot, CONFIG)
    assert d["dans_les_prix"]["lignes"] == [] and "prochaine réunion n/d" in d["dans_les_prix"]["aucune"]


def test_briefing_ecrit_lpr_seul_si_rien_d_autre(depot):
    _banques(depot, [{"devise": "CNY", "banque": "Banque populaire de Chine (PBoC)", "prochaine": "2027-01-20"},
                     {"devise": "NZD", "banque": "Banque de réserve de Nouvelle-Zélande (RBNZ)"}])
    d = briefing.ecrire(depot, CONFIG)
    assert "Banque populaire de Chine (PBoC), le 20/01/2027" in d["dans_les_prix"]["aucune"]


# ------------------------------------------------------------------ partie 2.1 : réels officiels dans tous les modes
from datetime import datetime, timezone   # noqa: E402

from core import reels_officiels as ro   # noqa: E402

UTC = timezone.utc


def _ag_pce(publie=None):
    e = {"ff_id": 148238, "ff_ebase": 85, "devise": "USD", "evenement_en": "Core PCE Price Index m/m", "impact": "fort", "type": "Chiffre",
         "date_paris": "2026-12-23", "iso_utc": "2026-12-23T13:30:00+00:00", "consensus": "0.2%", "precedent": "0.3%", "publie": publie}
    return {"jours": [{"date": "2026-12-23", "evenements": [e]}]}, e


def test_pce_dans_la_table_et_millesime_fred():
    assert ro.SERIES[("USD", 85)]["serie"] == "PCEPILFE" and ro.SERIES[("USD", 85)]["mode"] == "mm"
    obs = {"observations": [{"date": "2026-10-01", "value": "126.0"}, {"date": "2026-11-01", "value": "126.252"}]}
    lec = ro.lire_fred(obs, "mm", False, ["2026-11-25", "2026-12-23"], "2026-12-23")
    assert lec == {"valeur": 0.2, "periode": "2026-11", "publie_le": "2026-12-23", "verifier_periode": True}
    assert ro.valide(lec, datetime(2026, 12, 23).date(), ro.SERIES[("USD", 85)]) == (True, "date de publication de l'institut")
    # FRED n'a pas encore repris la valeur du jour : la valeur d'octobre n'est jamais affichée comme celle du 23/12
    vieux = ro.lire_fred(obs, "mm", False, ["2026-11-25"], "2026-12-23")
    assert ro.valide(vieux, datetime(2026, 12, 23).date(), ro.SERIES[("USD", 85)])[0] is False
    # millésime du jour mais période en retard (révision d'un ancien mois) : refusé
    retard = ro.lire_fred({"observations": obs["observations"][:1] + [{"date": "2026-09-01", "value": "125.8"}]}, "mm", False, ["2026-12-23"], "2026-12-23")
    assert ro.valide(retard, datetime(2026, 12, 23).date(), ro.SERIES[("USD", 85)])[0] is False


def test_reels_remis_apres_reconstruction_de_l_agenda(tmp_path):
    """L'agenda est reconstruit à chaque run depuis les caches ForexFactory : le réel officiel lu revient de la mémoire."""
    (tmp_path / "data" / "cache").mkdir(parents=True)
    (tmp_path / ro.MEMOIRE).write_text(json.dumps({"faits": {"148238": {
        "le": "2026-12-23T13:41+00:00", "valeur": "0.2%", "source": "BEA via FRED (PCE…)", "date": "2026-12-23"}}, "essais": {}}), encoding="utf-8")
    ag, e = _ag_pce()
    b = ro.completer(ag, tmp_path, CONFIG, datetime(2026, 12, 24, 9, tzinfo=UTC))
    assert b["remis"] == 1 and e["publie"] == "0.2%" and e["publie_releve"]["le"] == "2026-12-23T13:41+00:00"
    assert e["ecart"] and "source : BEA via FRED" in e["ecart"]["texte"]
    ag2, e2 = _ag_pce("0.3%")   # ForexFactory a déjà un réel : on n'écrase pas
    assert ro.completer(ag2, tmp_path, CONFIG, datetime(2026, 12, 24, 9, tzinfo=UTC))["remis"] == 0 and e2["publie"] == "0.3%"


def test_reels_dus_pour_le_decideur(tmp_path):
    ag, _ = _ag_pce()
    assert ro.dus(ag, tmp_path, datetime(2026, 12, 23, 13, 40, tzinfo=UTC)) == 1
    assert ro.dus(ag, tmp_path, datetime(2026, 12, 23, 13, 31, tzinfo=UTC)) == 0      # moins de 3 min après l'heure
    assert ro.dus(ag, tmp_path, datetime(2026, 12, 26, 13, 40, tzinfo=UTC)) == 0      # au-delà de 36 h


def test_reels_appeles_dans_agenda_ecrire_et_lecture():
    src = (RACINE / "core" / "agenda.py").read_text(encoding="utf-8")
    assert "reels_officiels.completer(donnees, racine, config)" in src
    orch = (RACINE / "orchestrateur.py").read_text(encoding="utf-8")
    i = orch.index("def mode_lecture")
    assert "reels_officiels.rafraichir" in orch[i:i + 1200]
    assert "reels_officiels.dus(" in (RACINE / "outils" / "decider_mode.py").read_text(encoding="utf-8")


# ------------------------------------------------------------------ partie 2.2 : décisions de taux à la source officielle
from core import taux_officiels as to   # noqa: E402

DONNEES = RACINE / "tests" / "donnees" / "v19"


def test_lecteurs_des_sources_officielles():
    assert to.lire_valet({"observations": [{"d": "2026-12-09", "V39079": {"v": "2.50"}}, {"d": "2026-12-10", "V39079": {"v": "2.75"}}]})[-1] == ("2026-12-10", 2.75)
    assert to.lire_boe("DATE,IUDBEDR\n04 Nov 2026,3.75\n05 Nov 2026,4\n21 Dec 2026,4\n") == [("2026-11-04", 3.75), ("2026-11-05", 4.0), ("2026-12-21", 4.0)]
    assert to.lire_snb('"Date";"D0";"Value"\n"2026-12-17";"LZ";"0"\n"2026-12-17";"SARON";"0.01"\n"2026-12-18";"LZ";"0"') == [("2026-12-17", 0.0), ("2026-12-18", 0.0)]
    boj = {"RESULTSET": [{"VALUES": {"SURVEY_DATES": [20260923, 20260924, 20261221], "VALUES": [1.25, 1.5, 1.75]}}]}
    assert to.lire_boj(boj) == [("2026-09-23", 1.0), ("2026-09-24", 1.25), ("2026-12-21", 1.5)]      # taux de base − 0,25 point
    bri = "FREQ,REF_AREA,TIME_PERIOD,OBS_VALUE\nD,CA,2026-12-09,2.5\nD,CA,2026-12-10,2.75\nD,NZ,2026-12-10,3\n"
    assert to.lire_bri(bri) == {"CA": [("2026-12-09", 2.5), ("2026-12-10", 2.75)], "NZ": [("2026-12-10", 3.0)]}
    rba = "F1.1 INTEREST RATES\nSeries ID,FIRMMCRTD,FIRMMCRID\n08-Dec-2026,4.85,4.84\n09-Dec-2026,4.85,4.85\n"
    assert to.lire_rba_f11(rba) == [("2026-12-08", 4.85), ("2026-12-09", 4.85)]


def _brut(points, bri=None, **kw):
    return {"officiel": {"points": points, **kw}, "bri": {"points": bri or []}}


def test_decision_lue_maintien_et_non_lue():
    # BoC : hausse décidée le 09/12, en vigueur le 10/12
    t = to.taux_affiche("CAD", _brut([("2026-12-08", 2.5), ("2026-12-09", 2.5), ("2026-12-10", 2.75), ("2026-12-21", 2.75)],
                                     [("2026-12-11", 2.75)]), "2026-12-09")
    assert (t["texte"], t["statut"], t["date_decision"], t["date_effet"]) == ("2,75 %", "a_jour", "2026-12-09", "2026-12-10")
    assert t["texte_decision"] == "décision du 09/12, en vigueur le 10/12" and t["controle_bri"]["concorde"] is True
    # BoE : maintien le 17/12 (données jusqu'au 21/12, taux inchangé depuis le 05/11)
    t = to.taux_affiche("GBP", _brut([("2026-11-04", 3.75), ("2026-11-05", 4.0), ("2026-12-21", 4.0)]), "2026-12-17")
    assert (t["texte"], t["texte_decision"]) == ("4,00 %", "maintenu le 17/12")
    # BoJ : réunion du 18/12, série arrêtée au 20/12 (effet attendu le 21/12) : jamais l'ancien taux comme à jour
    t = to.taux_affiche("JPY", _brut([("2026-09-24", 1.25), ("2026-12-20", 1.25)], [("2026-12-15", 1.25)]), "2026-12-18")
    assert t["statut"] == "non_lue" and t["valeur"] is None and t["texte"] == "décision du 18/12 non lue"
    assert "dernier taux lu : 1,25 %" in t["raison"]
    # BCE : date de changement publiée le jour de la décision, en vigueur 6 jours plus tard
    t = to.taux_affiche("EUR", _brut([("2026-09-16", 2.5), ("2026-12-23", 2.75)], changements_seuls=True, frais="2026-12-21"), "2026-12-17")
    assert t["texte_decision"] == "décision du 17/12, en vigueur le 23/12" and t["valeur"] == 2.75
    # RBNZ : site refusé (403) : la BRI prend le relais, sourcée
    t = to.taux_affiche("NZD", {"officiel": {"raison": to.SANS_SOURCE["NZD"]}, "bri": {"points": [("2026-12-09", 2.75), ("2026-12-10", 3.0)]}}, "2026-12-09")
    assert t["texte"] == "3,00 %" and t["choisi"] == "bri" and "403" in t["source"]


def test_le_plus_recent_des_taux_officiels():
    """La source de la banque est en retard sur la réunion, la BRI l'a lue : la BRI fait foi."""
    t = to.taux_affiche("CHF", _brut([("2026-12-09", 0.25)], [("2026-12-10", 0.25), ("2026-12-11", 0.0)]), "2026-12-10")
    assert t["choisi"] == "bri" and t["texte"] == "0,00 %"


def test_registre_et_agenda_sans_ancien_taux():
    from core import agenda as agm
    from core import registre_macro as rm
    reg = {"cases": {}}
    rm._case(reg, "taux_directeur", "CAD")["actuel"] = {"valeur": "2.50%", "date_pub": "2026-10-28", "source": "ForexFactory"}
    rm._case(reg, "taux_directeur", "JPY")["actuel"] = {"valeur": "<1.25%", "date_pub": "2026-10-30", "source": "ForexFactory"}
    etats = {"CAD": to.taux_affiche("CAD", _brut([("2026-12-09", 2.5), ("2026-12-10", 2.75)]), "2026-12-09"),
             "JPY": to.taux_affiche("JPY", _brut([("2026-09-24", 1.25), ("2026-12-20", 1.25)]), "2026-12-18")}
    assert rm.integrer_taux_officiels(reg, etats) == 2
    assert rm.valeur_cellule(reg["cases"]["CAD|taux_directeur"], "Actuel", "%").startswith("2,75")
    assert rm.valeur_cellule(reg["cases"]["JPY|taux_directeur"], "Actuel", "%") == "décision du 18/12 non lue"
    ligne = {"devise": "JPY", "taux": 1.25, "taux_texte": "<1.25%"}
    agm.appliquer_taux_officiel(ligne, etats["JPY"], {})
    assert ligne["taux"] is None and ligne["taux_texte"] == "décision du 18/12 non lue"


def test_decision_dans_l_agenda_bce_refinancement_avec_refinancement():
    t = to.taux_affiche("EUR", _brut([("2026-09-16", 2.5), ("2026-12-23", 2.75)], changements_seuls=True, frais="2026-12-21",
                                     secondaire={"type": "refinancement", "valeur": 2.9, "date_effet": "2026-12-23", "source": "BCE (MRR)"}), "2026-12-17")
    t["secondaire"] = {"type": "refinancement", "valeur": 2.9, "date_effet": "2026-12-23", "source": "BCE (MRR)"}
    ev = lambda nom: {"ff_id": nom, "devise": "EUR", "type": "Réunion BC", "evenement_en": nom, "date_paris": "2026-12-17",  # noqa: E731
                      "iso_utc": "2026-12-17T13:15:00+00:00"}
    ag = {"jours": [{"evenements": [ev("Main Refinancing Rate"), ev("Deposit Facility Rate")]}]}
    d = ro.decisions(ag, {"EUR": t}, datetime(2026, 12, 18, tzinfo=UTC))
    assert [(e["evenement_en"], v) for e, v, _ in d] == [("Main Refinancing Rate", "2.90%"), ("Deposit Facility Rate", "2.75%")]
    t2 = {**t, "secondaire": {"valeur": 2.65, "date_effet": "2026-09-16"}}   # refinancement pas encore mis à jour
    assert [e["evenement_en"] for e, _, _ in ro.decisions(ag, {"EUR": t2}, datetime(2026, 12, 18, tzinfo=UTC))] == ["Deposit Facility Rate"]


# ------------------------------------------------------------------ partie 2.3 : autres publications, même définition
def test_bls_jamais_lu_series_par_fred():
    """api.bls.gov : robots.txt « Disallow: / » : aucune série n'y est lue ; les mêmes séries passent par FRED."""
    assert not [k for k, s in ro.SERIES.items() if s.get("api") == "bls"]
    assert ro.SERIES[("USD", 884)]["serie"] == "CPIAUCNS" and ro.SERIES[("USD", 884)]["mode"] == "aa"   # sur un an : non corrigé
    assert ro.SERIES[("USD", 78)]["serie"] == "CPIAUCSL" and ro.SERIES[("USD", 78)]["mode"] == "mm"     # sur un mois : corrigé


def test_lecteurs_fred_sur_un_an_variation_et_hebdomadaire():
    obs = [{"date": f"2025-{m:02d}-01", "value": str(300 + m)} for m in range(10, 13)] + \
          [{"date": f"2026-{m:02d}-01", "value": str(310 + m)} for m in range(1, 12)]
    lec = ro.lire_fred({"observations": obs}, "aa", False, ["2026-12-10"], "2026-12-10")
    assert lec["valeur"] == round((321 / 311 - 1) * 100, 1) and lec["periode"] == "2026-11"
    nfp = ro.lire_fred({"observations": [{"date": "2026-10-01", "value": "159215"}, {"date": "2026-11-01", "value": "159209"}]}, "diff_k", False, ["2026-12-04"], "2026-12-04")
    assert ro.formater(nfp["valeur"], "diff_k") == "-6K"
    icsa = ro.lire_fred({"observations": [{"date": "2026-12-05", "value": "193000"}]}, "k", False, ["2026-12-10"], "2026-12-10")
    assert ro.formater(icsa["valeur"], "k") == "193K"
    assert ro.valide(icsa, datetime(2026, 12, 10).date(), ro.SERIES[("USD", 11)])[0] is True       # hebdomadaire : pas de période attendue
    philly = {"valeur": 2.3, "periode": "2026-12", "publie_le": "2026-12-17", "verifier_periode": True}
    assert ro.valide(philly, datetime(2026, 12, 17).date(), ro.SERIES[("USD", 325)])[0] is True    # enquête du mois en cours


def test_lecteurs_ons_statcan_abs():
    ons = {"months": [{"year": "2026", "month": "October", "value": "103.3"}, {"year": "2026", "month": "November", "value": "103.6"}],
           "description": {"releaseDate": "2026-12-18T00:00:00.000Z"}}
    assert ro.lire_ons(ons, "mm") == {"valeur": 0.3, "periode": "2026-11", "publie_le": "2026-12-18"}
    sc = [{"object": {"vectorDataPoint": [{"refPer": "2026-10-01", "value": 21100.1}, {"refPer": "2026-11-01", "value": 21124.0, "releaseTime": "2026-12-04T08:30"}]}}]
    assert ro.lire_statcan(sc, "diff_k1") == {"valeur": 23.9, "periode": "2026-11", "publie_le": "2026-12-04"}
    assert ro.formater(23.9, "diff_k1") == "23.9K"
    abs_csv = "DATAFLOW,MEASURE,TIME_PERIOD,OBS_VALUE\nX,M3,2026-10,14713.17275221\nX,M3,2026-11,14731.06854569\n"
    assert ro.lire_abs_csv(abs_csv, "diff_k1") == {"valeur": 17.9, "periode": "2026-11"}


def test_non_mesurables_avec_raison():
    assert "privé" in ro.NON_MESURABLES[("USD", 253)] and "clé" in ro.NON_MESURABLES[("NZD", 30)]
    assert not set(ro.NON_MESURABLES) & set(ro.SERIES)


# ------------------------------------------------------------------ partie 2.5 : reconstitution depuis le 03/12
def test_taux_apres_reunion_passee():
    brut = {"devise": "CAD", "officiel": {"points": [("2026-12-08", 2.5), ("2026-12-09", 2.5), ("2026-12-10", 2.75)], "source": "Valet"}}
    assert to.taux_apres_reunion(brut, "2026-12-09") == (2.75, "Valet")
    bce = {"devise": "EUR", "officiel": {"points": [("2026-09-16", 2.5), ("2026-12-23", 2.75)], "changements_seuls": True, "frais": "2026-12-21",
                                         "points_mrr": [("2026-09-16", 2.65), ("2026-12-23", 2.9)], "source": "BCE"}}
    assert to.taux_apres_reunion(bce, "2026-12-17", "points_mrr")[0] == 2.9
    assert to.taux_apres_reunion(bce, "2026-10-29")[0] == 2.5           # maintien confirmé par une donnée quotidienne postérieure
    boj = {"devise": "JPY", "officiel": {"points": [("2026-09-24", 1.25), ("2026-12-20", 1.25)]}, "bri": {"points": [("2026-12-15", 1.25)]}}
    assert to.taux_apres_reunion(boj, "2026-12-18") == (None, None)      # décision non lue


def test_reels_vers_registre_et_archive_revisee_sans_surprise():
    from core import registre_macro as rm
    faits = {"1": {"valeur": "0.2%", "source": "BLS via FRED (CPI…)", "date": "2026-12-10", "devise": "USD", "nom": "CPI m/m", "ebase": 78,
                   "consensus": "-0.1%", "precedent": "0.3%", "impact": "fort", "iso_utc": "2026-12-10T13:30:00+00:00"},
             "2": {"valeur": "0.1%", "source": "ONS", "date": "2026-12-16", "devise": "GBP", "nom": "CPI y/y", "ebase": 82, "consensus": "3.7%",
                   "iso_utc": "2026-12-16T07:00:00+00:00", "revisee": True},
             "3": {"valeur": "4.00%", "decision": True, "date": "2026-12-17", "devise": "GBP", "iso_utc": "2026-12-17T12:00:00+00:00"}}
    ev = ro.evenements_registre(faits)
    assert [e["ebase_id"] for e in ev] == [78, 82] and ev[1]["prevision"] is None            # révisée : aucune surprise
    tm = {"correspondances": {"cpi": {"USD": {"ff": [{"id": 78}]}}}}
    reg = {"cases": {}}
    rm._case(reg, "cpi", "USD")["actuel"] = {"valeur": "0.3%", "dateline": 1764000000, "date_pub": "2026-11-13", "consensus": "0.2%"}
    assert rm.integrer_reels_officiels(reg, ev, tm) == 1
    a = reg["cases"]["USD|cpi"]["actuel"]
    assert (a["valeur"], a["consensus"], a["origine"]) == ("0.2%", "-0.1%", "reel_officiel") and "FRED" in a["source"]
    assert reg["cases"]["USD|cpi"]["historique"][-1]["valeur"] == "0.3%"
    assert rm.integrer_reels_officiels(reg, ev, tm) == 0                                     # déjà intégrée
    arch = ro.entrees_archive(faits)
    assert {a["evenement_en"]: a["consensus"] for a in arch if a["devise"] == "GBP" and a["type"] == "Chiffre"} == {"CPI y/y": None}


def test_reconstitution_n_ecrase_pas_un_reel_lu_en_direct(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("reconstituer_reels", RACINE / "outils" / "reconstituer_reels.py")
    rr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rr)
    (tmp_path / "data" / "cache").mkdir(parents=True)
    (tmp_path / ro.MEMOIRE).write_text(json.dumps({"faits": {"7": {"valeur": "1.0%", "le": "2026-12-10T13:40+00:00"}}}), encoding="utf-8")
    res = [{"ff_id": 7, "valeur": "9.9%", "source": "x", "date": "2026-12-10", "devise": "USD", "nom": "CPI", "type": "Chiffre", "revisee": False, "fiche": {}},
           {"ff_id": 8, "valeur": "0.5%", "source": "y", "date": "2026-12-11", "devise": "USD", "nom": "PPI", "type": "Chiffre", "revisee": False, "fiche": {}},
           {"ff_id": 9, "valeur": None, "raison": "PMI privé", "date": "2026-12-16", "devise": "EUR", "nom": "PMI", "type": "Chiffre", "fiche": {}}]
    b = rr.enregistrer(res, tmp_path, datetime(2026, 12, 22, 23, tzinfo=UTC))
    m = ro.lire_memoire(tmp_path)["faits"]
    assert m["7"]["valeur"] == "1.0%" and m["8"]["reconstitue"] is True and b["ajoutes"] == 1
    assert b["nd"] == [{"date": "2026-12-16", "devise": "EUR", "nom": "PMI", "impact": None, "raison": "PMI privé"}]


# ------------------------------------------------------------------ partie 2.6 et 4 : page « mois » fermée, fraîcheur honnête
def test_page_mois_fermee_bandeau_exact(tmp_path):
    from core import agenda as agm
    (tmp_path / "blacklist_403.json").write_text(json.dumps({"forexfactory_mois": {"compteur": 2, "derniere": "2026-12-03"}}), encoding="utf-8")
    assert agm.page_mois_fermee(tmp_path) == "2026-12-03"
    p = agm.fraicheur_sources_agenda("2026-12-22T21:15+00:00", "2026-12-03", datetime(2026, 12, 22, 22, tzinfo=UTC))
    assert p["texte"] == "Prévisions de la semaine lues dans le flux public ForexFactory le 22/12 à 22:15, réels lus aux sources officielles"
    assert p["alerte"] is False and p["page_mois"] == "page « mois » fermée par le site (403) depuis le 03/12"
    assert agm.fraicheur_sources_agenda("2026-12-20T08:00+00:00", "2026-12-03", datetime(2026, 12, 22, 22, tzinfo=UTC))["alerte"] is True


def test_source_ff_mois_derniere_lecture_reussie_pas_une_tentative(tmp_path):
    from core import sources
    (tmp_path / "forexfactory_requetes.json").write_text(json.dumps({"date": "2026-12-22", "horodatages": ["2026-12-22T08:00:00+00:00"]}), encoding="utf-8")
    (tmp_path / "calendrier_mois.json").write_text(json.dumps({"maj": "2026-12-02T09:16:00+00:00", "evenements": []}), encoding="utf-8")
    (tmp_path / "blacklist_403.json").write_text(json.dumps({"forexfactory_mois": {"compteur": 2, "derniere": "2026-12-03"}}), encoding="utf-8")
    ctx = {"cache": tmp_path, "historiques": {}, "config": {}}
    assert sources.derniere_donnee({"budget_ff": True}, ctx)[0] == "2026-12-02"
    cfg = {"sources": [{"id": "ff_mois", "nom": "ForexFactory · page mois", "mesure": {"budget_ff": True}, "frequence": "quotidienne"}]}
    s = sources.registre(cfg, ctx, datetime(2026, 12, 22).date())[0]
    assert s["fraicheur"]["etat"] == "rouge" and "fermée par le site (403) depuis le 03/12/2026" in s["fraicheur"]["texte"]


def test_decideur_ne_planifie_plus_de_lecture_ff():
    src = (RACINE / "outils" / "decider_mode.py").read_text(encoding="utf-8")
    assert "page_mois_fermee" in src and src.index("page_mois_fermee") < src.index("reels_officiels.dus(")


# ------------------------------------------------------------------ partie 1 : plus d'échec silencieux
def test_fichier_non_reecrit_resume_pastille_et_alerte(tmp_path, monkeypatch):
    import orchestrateur as orch
    from core import alertes_telephone, ecritures, fraicheur_blocs
    (tmp_path / "docs" / "data").mkdir(parents=True)
    (tmp_path / "docs" / "data" / "briefing.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(orch, "RACINE", tmp_path)
    monkeypatch.setattr(orch, "NON_REECRITS", [])
    assert orch.etape("briefing du jour (briefing.json)", lambda: None) is None        # erreur attrapée par l'écrivain : None
    assert orch.NON_REECRITS == ["briefing.json"]
    echecs = ecritures.du_jour(tmp_path)
    assert echecs["briefing.json"]["etape"] == "briefing du jour (briefing.json)"
    assert "briefing.json (étape « briefing du jour (briefing.json) »" in ecritures.ligne_resume(echecs)
    blocs = fraicheur_blocs.calculer({"briefing": {}}, {}, datetime.now(UTC), echecs)
    rouge = [b for b in blocs.values() if "briefing.json non réécrit" in b.get("texte", "")]
    assert rouge and rouge[0]["etat"] == "rouge"
    m = alertes_telephone.messages({}, {"jours": []}, datetime.now(UTC), echecs)
    assert [x["titre"] for x in m] == ["Site : briefing.json non réécrit"] and m[0]["cles"][0].startswith("ecriture:")
    # le fichier réécrit ensuite : l'échec du jour disparaît
    def ecrit():
        (tmp_path / "docs" / "data" / "briefing.json").write_text('{"ok": 1}', encoding="utf-8")
        return {"ok": 1}
    import os
    import time
    time.sleep(0.01)
    orch.etape("briefing du jour (briefing.json)", ecrit)
    p = tmp_path / "docs" / "data" / "briefing.json"
    os.utime(p, (time.time() + 120, time.time() + 120))
    assert ecritures.du_jour(tmp_path) == {}


def test_indicateur_reels_et_alerte_reel_absent():
    m = datetime(2026, 12, 22, 21, tzinfo=UTC)
    ag = {"jours": [{"evenements": [
        {"ff_id": 1, "type": "Chiffre", "impact": "fort", "devise": "USD", "ff_ebase": 78, "evenement_en": "CPI m/m", "evenement": "IPC", "consensus": "0.2%",
         "iso_utc": "2026-12-22T13:30:00+00:00", "date_paris": "2026-12-22", "heure_paris": "14:30", "publie": None},
        {"ff_id": 2, "type": "Chiffre", "impact": "moyen", "devise": "USD", "ff_ebase": 208, "evenement_en": "CB Consumer Confidence", "consensus": "101.6",
         "iso_utc": "2026-12-22T15:00:00+00:00", "date_paris": "2026-12-22"},
        {"ff_id": 3, "type": "Chiffre", "impact": "fort", "devise": "USD", "ff_ebase": 102, "evenement_en": "Retail Sales m/m", "consensus": "0.1%",
         "iso_utc": "2026-12-22T13:30:00+00:00", "date_paris": "2026-12-22", "publie": "0.3%"},
        {"ff_id": 4, "type": "Chiffre", "impact": "fort", "devise": "USD", "ff_ebase": 79, "evenement_en": "Core CPI m/m", "consensus": "0.2%",
         "iso_utc": "2026-12-22T19:30:00+00:00", "date_paris": "2026-12-22"}]}]}   # sortie depuis moins de 3 h : pas encore suivie
    s = ro.suivre({}, ag, {}, m)
    assert set(s) == {"1", "2", "3"} and s["2"]["sans_source"].startswith("indice privé")
    i = ro.indicateur_reels(s, m)
    assert (i["part"], i["etat"], i["couvertes"], i["affichees"]) == (50, "orange", 2, 1)
    assert i["manquantes"] == ["22/12 USD IPC"] and i["sans_source"][0].startswith("22/12 USD CB Consumer Confidence : indice privé")
    from core import alertes_telephone
    msg = alertes_telephone.messages({}, ag, m)
    assert [x["titre"] for x in msg if x["cles"][0].startswith("reel_absent")] == ["USD : réel non lu après 3 h"]


# ------------------------------------------------------------------ partie 3 : agenda, page gelée, pertinence, « non lu »
def test_page_gelee_retiree_dans_la_semaine_du_flux_et_date_a_confirmer_apres():
    from core import agenda as agm
    m = datetime(2026, 12, 22, 21, tzinfo=UTC)
    flux = json.dumps([{"title": "Final GDP q/q", "country": "USD", "date": "2026-12-23T08:30:00-05:00", "impact": "High", "forecast": "4.3%"}])
    mois = [{"id": 1, "dateline": int(datetime(2026, 12, 21, 7, tzinfo=UTC).timestamp()), "nom": "CPI y/y", "devise": "GBP", "impact": "High", "prevision": "3.5%"},
            {"id": 2, "dateline": int(datetime(2026, 12, 23, 13, 30, tzinfo=UTC).timestamp()), "nom": "Final GDP q/q", "devise": "USD", "impact": "High"},
            {"id": 3, "dateline": int(datetime(2026, 12, 30, 13, 30, tzinfo=UTC).timestamp()), "nom": "Unemployment Claims", "devise": "USD", "impact": "High", "prevision": "225K"}]
    d = agm.calculer(flux, [], None, {}, maintenant=m, mois=mois, mois_ferme="2026-12-03", verifs={"semaine": "2026-12-22T21:00+00:00"})
    evts = {(e["devise"], e["evenement_en"]): e for j in d["jours"] for e in j["evenements"]}
    assert ("GBP", "CPI y/y") not in evts                                      # page gelée seule, semaine couverte : retirée
    assert any(r["action"] == "retirée" and "GBP CPI y/y" in r["evenement"] for r in d["rapprochements_ff"])
    assert not evts[("USD", "Final GDP q/q")].get("date_a_confirmer")          # confirmée par le flux
    ic = evts[("USD", "Unemployment Claims")]
    assert ic["date_a_confirmer"] and "pertinence" not in ic and "à confirmer" in ic["raison_date"]
    # page « mois » ouverte : comportement inchangé
    d2 = agm.calculer(flux, [], None, {}, maintenant=m, mois=mois)
    assert any(e["evenement_en"] == "CPI y/y" for j in d2["jours"] for e in j["evenements"])


def test_pertinence_reaction_a_partir_de_5_cas_et_references():
    from core import agenda as agm
    e = {"impact": "fort", "type": "Chiffre", "evenement_en": "Retail Sales m/m",
         "reaction": {"cote": {"au_dessus": {"n": 4, "mediane": 0.4}}}}
    assert agm.pertinence(e, None)["note"] == 55 and "réaction" not in agm.pertinence(e, None)["pourquoi"]
    e["reaction"]["cote"]["au_dessus"]["n"] = 5
    assert agm.pertinence(e, None)["note"] == 55 + 25


def test_publication_passee_sans_reel_non_lu_avec_raison():
    m = datetime(2026, 12, 23, 18, tzinfo=UTC)
    ag = {"jours": [{"evenements": [
        {"type": "Chiffre", "devise": "USD", "ff_ebase": 85, "ff_id": 9, "iso_utc": "2026-12-23T13:30+00:00", "consensus": "0.2%"},
        {"type": "Chiffre", "devise": "USD", "ff_ebase": 208, "ff_id": 8, "iso_utc": "2026-12-23T15:00+00:00", "precedent": "88.7"},
        {"type": "Chiffre", "devise": "USD", "ff_ebase": 85, "ff_id": 7, "iso_utc": "2026-12-24T13:30+00:00", "consensus": "0.2%"},
        # entrée « officielle » de SERIES sans libellé (bug du 23/12 : KeyError, mémoire non enregistrée)
        {"type": "Chiffre", "devise": "GBP", "ff_ebase": 82, "ff_id": 6, "iso_utc": "2026-12-23T07:00+00:00", "consensus": "3.5%"}]}]}
    ro.raisons_non_lus(ag, {"9": 2}, m)   # la mémoire garde le nombre d'essais (entier)
    a, b, c, g = ag["jours"][0]["evenements"]
    assert g["raison_reel"].startswith("source officielle (GBP|cpi)")
    assert a["raison_reel"].startswith("BEA via FRED") or "FRED" in a["raison_reel"]
    assert "2 lectures sans la valeur du jour" in a["raison_reel"]
    assert b["raison_reel"].startswith("indice privé (Conference Board)") and "raison_reel" not in c
    js = (RACINE / "docs" / "site" / "ecran_agenda.js").read_text(encoding="utf-8")
    assert ">non lu</span>" in js and "en attente" not in js and "date à confirmer" in js


# ------------------------------------------------------------------ partie 5 : documentaire
def test_position_usdjpy_160_calculee_en_python():
    from core import seuils
    s = seuils.SEUILS[0]
    serie = [("2026-12-04", 159.6), ("2026-12-05", 160.4), ("2026-12-08", 159.9), ("2026-12-09", 161.12), ("2026-12-18", 161.67)]
    p = seuils.position(s, 161.68, serie)
    assert p == {"franchi": True, "depuis": "2026-12-09", "texte": "au-dessus de 160 depuis le 09/12"}
    assert seuils.position(s, 158.4, serie)["texte"] == "à 1,01 % sous 160"
    assert seuils.position(s, 161.0, [("2026-12-01", 161.5)])["texte"] == "au-dessus de 160 depuis au moins le 01/12"
    d = seuils.distances({"USD/JPY": 161.68}, {"USD/JPY": serie})[0]
    assert d["position"] == "USD/JPY au-dessus de 160 depuis le 09/12" and d["franchi"]


def test_controle_refuse_approche_si_franchit_indice_or_et_semaine_terminee():
    from core import redaction_documentaire as rd
    ctx = {"statut": "en cours", "seuils_franchis": [{"paire": "USD/JPY", "niveau": 160.0, "depuis": "2026-12-09"}]}
    def voc(t, c=ctx):
        return rd.controle_contexte([t], c)
    assert voc("La paire USD/JPY évolue à seulement −0,96 % du seuil critique de 160.")
    assert voc("Si le cours USD/JPY franchit le seuil de 160 yens, une intervention pourrait suivre.")
    assert voc("USD/JPY approche de 160.")
    assert not voc("USD/JPY est au-dessus de 160 depuis le 09/12, zone où le Japon est déjà intervenu.")
    assert not voc("USD/JPY approche de 160.", {"statut": "en cours", "seuils_franchis": []})   # seuil pas franchi : permis
    assert voc("L'indice représentant l'or a reculé de 0,60 %, glissant de 2 215,29 dollars à 2 201,94 dollars l'once.", None)
    assert not voc("L'indice représentant l'or a reculé de 0,60 % (de 2 215,29 à 2 201,94 points).", None)
    assert voc("La semaine s'est terminée sans grand fracas, mais avec une direction claire.")
    assert not voc("La semaine s'est terminée sans grand fracas.", {"statut": "complète"})
    p = rd.prompt_groupe({"final": {"nom": "x", "faits": [{"texte": "t", "sens": "s", "date": "2026-12-21", "nature": "n", "unite": "u"}]}}, ctx)
    assert '"date": "2026-12-21"' in p and '"nature": "n"' in p and '"unite": "u"' in p
    assert "SEUIL DÉJÀ FRANCHI : USD/JPY est au-dessus de 160 depuis le 09/12" in p and "SEMAINE EN COURS" in p


def test_faits_portent_unite_date_nature():
    from core import redaction_documentaire as rd
    f = rd._mouvement("Or (indice proxy)", {"valeur": -0.6, "unite": "%", "du": "2026-12-18", "au": "2026-12-21", "debut": 2215.29, "fin": 2201.94}, None)
    assert "2 201,94 points d'indice)" in f["texte"] and "dollar" not in f["texte"] and f["date"] == "2026-12-21"
    assert f["nature"] == "variation entre le 18/12 et le 21/12" and f["unite"].startswith("variation en %")


def test_recit_refuse_reecrit_au_prochain_run_sans_appel_en_plus(tmp_path):
    from core import documentaire as doc
    sem = "2026-S52"
    mauvais = {"paragraphes": ["La semaine s'est terminée sans grand fracas. " + "mot " * 150], "semaine": sem, "redige_par": "gemini"}
    cache = {"ia": {k: dict(mauvais) for k in ["0", "1", "2", "3", "4", "5", "6", "7", "8", "final"]},
             "groupes": {g: {"semaine": sem, "jour": "2026-12-22", "forts": [], "thermos": {}} for g in ("g1", "g2")}}
    (tmp_path / "data" / "cache").mkdir(parents=True)
    (tmp_path / doc.CACHE_RECITS).write_text(json.dumps(cache), encoding="utf-8")
    d = {"semaine": sem, "statut": "en cours", "chapitres": {str(i): {"numero": i, "nom": f"m{i}", "faits": [{"texte": "f", "sens": "s"}],
                                                                       "publications": [], "etat": {}} for i in range(1, 9)},
         "bref_faits": [{"texte": "b", "sens": "s"}], "final": {"faits": [{"texte": "f", "sens": "s"}]}, "jours_couverts": []}
    appels = []
    class Faux:
        def generer(self, *a, **k):
            appels.append(1)
            raise RuntimeError("pas de réseau")
    out = doc.rediger(d, tmp_path, datetime(2026, 12, 22, 21, tzinfo=UTC), llm=Faux(), secours=None)
    assert all("réécrit" in out["redaction"]["journal"][g]["motif"] for g in ("g1", "g2"))
    assert out["bref_recit"] is None                                           # texte refusé non affiché : encadré de faits
    # au run suivant le même jour : pas de nouvelle tentative
    out2 = doc.rediger(d, tmp_path, datetime(2026, 12, 22, 22, tzinfo=UTC), llm=Faux(), secours=None)
    assert all("réécrit" not in out2["redaction"]["journal"][g]["motif"] for g in ("g1", "g2"))


def test_pib_us_repli_gdpc1_meme_definition():
    obs = {"observations": [{"date": "2026-07-01", "value": "24663.36"}, {"date": "2026-04-01", "value": "24408.011"}]}
    l = ro.lire_fred(obs, "taa", True, ["2026-12-23"], "2026-12-23")
    assert l["valeur"] == 4.3 and l["periode"] == "2026-Q3" and l["publie_le"] == "2026-12-23"   # 4,2508 ± 0,0001
    ambigu = {"observations": [{"date": "2026-07-01", "value": "101.05"}, {"date": "2026-04-01", "value": "100"}]}   # 4,24 à 4,29
    assert ro.lire_fred(ambigu, "taa", True, ["2026-12-23"], "2026-12-23") is None
    assert ro.SERIES[("USD", 28)]["repli"]["serie"] == "GDPC1"


def test_page_mois_fermee_ne_rougit_pas_les_blocs(tmp_path):
    from core import fraicheur_blocs as fb
    dd = tmp_path / "docs" / "data"
    dd.mkdir(parents=True)
    m = datetime(2026, 12, 23, 22, tzinfo=UTC)
    (dd / "agenda.json").write_text(json.dumps({"genere_le": m.isoformat()}), encoding="utf-8")
    src = [{"id": "ff_mois", "nom": "ForexFactory · page « mois »", "derniere_donnee": "2026-12-02",
            "fraicheur": {"etat": "rouge", "texte": "fermée par le site (403) depuis le 03/12/2026, jamais contournée"}},
           {"id": "ff_flux", "nom": "ForexFactory · flux", "derniere_donnee": "2026-12-23", "fraicheur": {"etat": "vert", "texte": "0 jour"}}]
    (dd / "sources.json").write_text(json.dumps({"sources": src}), encoding="utf-8")   # lu par la branche de repli
    d = fb.ecrire(tmp_path, {}, m)
    assert d["blocs"]["agenda"]["etat"] == "vert" and "page « mois »" not in d["blocs"]["agenda"]["texte"]


def test_lecture_mensuelle_officielle_confirme_le_reel_officiel_sans_effacer_sa_surprise():
    """Bug vu en ligne le 23/12 : l'IPC GBP du 17/12 (consensus 3,5 %) remplacé par la lecture ONS du mois, sans
    consensus, puis réintégré à chaque run : surprise perdue (GBP « n/d ») et historique rempli de doublons."""
    from core import registre_macro as rm, controles_macro as cm
    tm = {"correspondances": {"cpi": {"GBP": {"ff": [{"id": 82}]}}}, "ordre_devises": ["GBP"],
          "indicateurs": {"cpi": {"poids_surprise": 3, "echelle_surprise": 0.1}}}
    reg = {"cases": {}}
    rm._case(reg, "cpi", "GBP")["historique"] = [{"valeur": "3.6%", "date_pub": "2026-12-16", "consensus": None, "source": "ONS"}] * 3
    ev = ro.evenements_registre({"9": {"valeur": "3.6%", "source": "ONS (D7G7)", "date": "2026-12-17", "devise": "GBP", "nom": "CPI y/y",
                                       "ebase": 82, "consensus": "3.5%", "impact": "fort", "iso_utc": "2026-12-17T07:00:00+00:00"}})
    collecte = {"valeurs": {"GBP|cpi": {"valeur": 3.6, "periode": "2026-11", "publie_le": "2026-12-16", "source": "ONS (D7G7, IPC sur un an)"}}}
    for _ in range(3):   # trois runs
        rm.integrer_reels_officiels(reg, ev, tm)
        rm.integrer_officielles(reg, collecte)
    c = reg["cases"]["GBP|cpi"]
    assert c["actuel"]["consensus"] == "3.5%" and c["actuel"]["statut_valeur"] == "confirmé"
    assert len([x for x in c["historique"] if x["date_pub"] == "2026-12-16"]) == 1
    i = cm.indice_surprise(reg, tm, datetime(2026, 12, 23).date())["GBP"]
    assert i["n"] == 1 and i.get("indice_brut") is not None                  # la surprise compte (n/d : moins de 3)


# ------------------------------------------------------------------ V19.1 (27/12) : constats en ligne du week-end
def test_non_lu_seulement_pour_une_ligne_chiffree_et_raison_des_faibles():
    m = datetime(2026, 12, 27, 18, tzinfo=UTC)
    ag = {"jours": [{"evenements": [
        # compte rendu : ni consensus ni précédent -> jamais « non lu »
        {"type": "Chiffre", "devise": "JPY", "ff_ebase": 999, "ff_id": 1, "iso_utc": "2026-12-22T23:50+00:00", "impact": "faible"},
        # PIB britannique définitif du 22/12 : classé faible, couvert par la table mais jamais lu (fortes et moyennes seulement)
        {"type": "Chiffre", "devise": "GBP", "ff_ebase": 35, "ff_id": 2, "iso_utc": "2026-12-22T07:00+00:00", "impact": "faible",
         "consensus": "0.7%", "precedent": "0.7%"},
        {"type": "Chiffre", "devise": "GBP", "ff_ebase": 35, "ff_id": 3, "iso_utc": "2026-12-22T07:00+00:00", "impact": "moyen",
         "consensus": "0.7%"}]}]}
    ro.raisons_non_lus(ag, {}, m)
    a, b, c = ag["jours"][0]["evenements"]
    assert "raison_reel" not in a
    assert b["raison_reel"].startswith("publication d'impact faible") and "prochain run" not in b["raison_reel"]
    assert "pas encore publié à la source" in c["raison_reel"]
    js = (RACINE / "docs" / "site" / "ecran_agenda.js").read_text(encoding="utf-8")
    assert '&& !!(e.consensus || e.precedent)' in js


def test_retard_du_flux_hors_week_end():
    from core import agenda as agm
    lu = "2026-12-25T09:24+00:00"   # vendredi (dernier run complet de la semaine)
    p = agm.fraicheur_sources_agenda(lu, "2026-12-03", datetime(2026, 12, 27, 20, tzinfo=UTC))   # dimanche soir
    assert p["alerte"] is False and p["retard_hors_week_end_h"] == 14.6 and p["retard_h"] > 58
    assert "sans lecture" not in p["texte"]
    p = agm.fraicheur_sources_agenda(lu, "2026-12-03", datetime(2026, 12, 28, 10, tzinfo=UTC))   # lundi 10:00 sans lecture
    assert p["alerte"] is True and p["texte"].endswith("; plus de 24 h (hors week-end) sans lecture du flux")
    assert agm.heures_hors_week_end(datetime(2026, 12, 26, 1, tzinfo=UTC), datetime(2026, 12, 27, 23, tzinfo=UTC)) == 0


def test_agenda_ne_reste_pas_affiche_sous_les_autres_onglets():
    """V19.1 (27/12, vu sur les captures) : « .ag14{display:flex} » (v14.css, chargée après v7.css) l'emportait sur
    « .screen{display:none} » : une fois ouvert, l'Agenda restait affiché au-dessus de la Synthèse, du Tableau de bord…"""
    import re
    css = (RACINE / "docs" / "site" / "v14.css").read_text(encoding="utf-8")
    regle = re.search(r"(?m)^\.ag14\{([^}]*)\}", css)
    assert regle and "display" not in regle.group(1) and "flex-direction:column" in regle.group(1)
    v7 = (RACINE / "docs" / "site" / "v7.css").read_text(encoding="utf-8")
    assert re.search(r"\.screen\s*\{\s*display:\s*none", v7) and re.search(r"\.screen\.on\s*\{\s*display:\s*flex", v7)
