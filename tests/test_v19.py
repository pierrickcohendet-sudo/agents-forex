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
