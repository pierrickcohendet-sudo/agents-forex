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
