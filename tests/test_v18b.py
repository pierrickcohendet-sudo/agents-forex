"""Lot V18b : « Ce qui est dans les prix » (Briefing) et pertinence des publications (Agenda), dans le design actuel."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import yaml

from core import agenda as ag
from core import briefing as bf

RACINE = Path(__file__).resolve().parents[1]
CONFIG = yaml.safe_load((RACINE / "config.yaml").read_text(encoding="utf-8"))
UTC = timezone.utc


# ------------------------------------------------------------------ B. pertinence (les 3 cas du prompt)
def _e(impact, type_, nom, cote=None):
    return {"impact": impact, "type": type_, "evenement_en": nom, "reaction": {"cote": cote} if cote else None}


def test_pertinence_fed_ipc_sous_jacent_et_conference_de_la_boc():
    fed = _e("fort", "Réunion BC", "Federal Funds Rate", {"au_dessus": {"n": 21, "mediane": 0.128}, "au_dessous": {"n": 0, "mediane": None}})
    assert ag.pertinence(fed, "taux_directeur")["note"] == 96                 # 55 + 20 + min(25, 15,36 + 5,25)
    core = _e("fort", "Chiffre", "Core CPI m/m", {"au_dessus": {"n": 39, "mediane": 0.041}})
    assert ag.pertinence(core, "cpi_core")["note"] == 90                       # 55 + 20 + 4,92 + 9,75
    assert ag.pertinence(_e("fort", "Conférence", "BOC Press Conference"), None)["note"] == 55
    assert ag.pertinence(_e("faible", "Chiffre", "Mortgage Approvals"), None) is None            # cellule vide pour les faibles
    assert ag.pertinence(_e("moyen", "Chiffre", "Core PCE Price Index m/m"), None)["note"] == 50  # 30 + 20 (inflation)
    assert ag.pertinence(_e("fort", "Réunion BC", "BOC Rate Statement"), "taux_directeur")["note"] == 75
    p = ag.pertinence(fed, "taux_directeur")
    assert p["pourquoi"] == "impact fort, publication qui déplace les anticipations de taux, réaction passée de +0,13 % sur 21 cas."


def test_pertinence_plafond_99():
    e = _e("fort", "Chiffre", "Non-Farm Employment Change", {"au_dessus": {"n": 80, "mediane": 0.9}})
    assert ag.pertinence(e, "emploi")["note"] == 99


def test_scenarios_au_dessus_en_dessous():
    s = ag.scenarios(_e("fort", "Chiffre", "x", {"au_dessus": {"n": 21, "mediane": 0.128}, "au_dessous": {"n": 4, "mediane": -0.05}}))
    assert s[0] == {"cas": "Au-dessus de la prévision", "mediane": 0.128, "n": 21, "faible": False, "texte": "+0,13 %", "note": None}
    assert s[1]["texte"] == "−0,05 %" and s[1]["note"] == "trop peu pour conclure"
    assert ag.scenarios(_e("fort", "Chiffre", "x"))[0]["texte"] == "pas d'historique"


# ------------------------------------------------------------------ A. « Ce qui est dans les prix »
def _agenda():
    ev = lambda d, h, dev, eb, prec, cons: {"date_paris": d, "heure_paris": h, "iso_utc": f"{d}T{h}:00+00:00", "devise": dev, "ff_ebase": eb,  # noqa: E731
                                            "precedent": prec, "consensus": cons, "type": "Réunion BC", "impact": "fort"}
    return {"aujourdhui": "2026-12-07", "jours": [
        {"date": "2026-12-08", "evenements": [ev("2026-12-08", "04:30", "AUD", 21, "4.85%", "4.85%")]},
        {"date": "2026-12-09", "evenements": [ev("2026-12-09", "02:00", "NZD", 23, "2.75%", "3.00%"), ev("2026-12-09", "20:00", "USD", 1, "4.00%", "4.25%")]},
        {"date": "2026-12-15", "evenements": [ev("2026-12-15", "13:00", "EUR", 12, "2.65%", "2.40%")]}],     # hors des 7 jours
        "banques_centrales": [{"devise": "AUD", "banque": "Banque de réserve d'Australie (RBA)"}, {"devise": "NZD", "banque": "Banque de réserve de Nouvelle-Zélande (RBNZ)"},
                              {"devise": "USD", "banque": "Réserve fédérale (Fed)", "prochaine": "2027-01-27"}]}


REG = {"chiffres": {"taux.US2A": {"valeur": 4.79, "date": "2026-12-07", "source": "Trésor américain"}, "dir.USD": {"valeur": 3.89, "date": "2026-12-04"},
                    "taux.AU2A": {"valeur": 4.67, "date": "2026-12-02", "source": "RBA (tableau F2)"}, "dir.AUD": {"valeur": 4.85, "date": "2026-11-03"},
                    "dir.NZD": {"valeur": 2.75, "date": "2026-10-28"}}}


def test_dans_les_prix_sept_jours_phrases_et_nd():
    with mock.patch("core.sources_officielles.refus_connus", return_value={"NZD_2a": "RBNZ (tableau B2) : accès automatisé refusé (403)"}):
        d = bf.dans_les_prix(_agenda(), REG, CONFIG, datetime(2026, 12, 7, 12, tzinfo=UTC))
    assert [l["devise"] for l in d["lignes"]] == ["AUD", "NZD", "USD"]                       # BCE du 15/12 : hors des 7 jours
    assert d["sous_titre"].startswith("Les 3 banques centrales qui décident cette semaine · consensus ForexFactory")
    aud, nzd, usd = d["lignes"]
    assert aud["quand"] == "mar. 08/12 · 04:30 Paris" and aud["reunion"] == {"texte": "statu quo attendu", "classe": "", "pb": 0}
    assert aud["anticipations"]["pb"] == -18 and aud["ensuite"].startswith("Au-delà de cette réunion, le marché attend plutôt des baisses : le 2 ans est 0,18 point en dessous")
    assert nzd["reunion"] == {"texte": "hausse de 25 pb attendue", "classe": "warn", "pb": 25}
    assert nzd["anticipations"]["pb"] is None and "403" in nzd["anticipations"]["raison"]
    assert nzd["ensuite"] == "Au-delà de cette réunion : n/d, faute de rendement à 2 ans gratuit pour cette devise."
    assert usd["anticipations"]["texte"] == "+90 pb" and usd["actuel"] == "4,00 %" and usd["attendu"] == "4,25 %"
    assert usd["anticipations"]["infobulle"] == "2 ans 4,79 % (Trésor américain, 07/12) − taux directeur 3,89 %"
    assert usd["ensuite"] == "Au-delà de cette réunion, le marché attend encore d'autres hausses : le 2 ans est 0,90 point au-dessus du taux directeur."
    assert "Fed d'Atlanta, courbe OIS de la BoE" in d["note"]


def test_seuils_de_la_phrase():
    assert "une hausse de plus" in bf.phrase_ensuite(30) and "pas de mouvement net" in bf.phrase_ensuite(-10)
    assert "encore d'autres hausses" in bf.phrase_ensuite(51) and "plutôt des baisses" in bf.phrase_ensuite(-16)
    assert bf.reunion("2.65%", "2.40%") == {"texte": "baisse de 25 pb attendue", "classe": "acc", "pb": -25}


def test_aucune_decision_cette_semaine():
    a = _agenda()
    a["aujourdhui"] = "2026-12-21"
    d = bf.dans_les_prix(a, REG, CONFIG, datetime(2026, 12, 21, 12, tzinfo=UTC))
    assert d["lignes"] == [] and d["aucune"] == "Aucune décision de banque centrale cette semaine. Prochaine réunion connue : Réserve fédérale (Fed), le 27/01/2027."


def test_deux_ans_du_registre_meme_valeur_partout(tmp_path):
    """Le 2 ans du bloc vient du registre (chiffres.json) : le test « même valeur partout » le couvre."""
    from core import registre_chiffres as rc
    D = tmp_path / "docs" / "data"
    D.mkdir(parents=True)
    with mock.patch("core.sources_officielles.refus_connus", return_value={}):
        prix = bf.dans_les_prix(_agenda(), REG, CONFIG, datetime(2026, 12, 7, 12, tzinfo=UTC))
    (D / "briefing.json").write_text(json.dumps({"marches": [{"actif": "US 2 ans", "niveau": 4.79, "heure": "2026-12-07"}], "dans_les_prix": prix}),
                                     encoding="utf-8")
    rel = {(r["id"], r["ou"]): r["valeur"] for r in rc.releves(tmp_path)}
    assert rel[("taux.US2A", "dans_les_prix[USD].y2")] == rel[("taux.US2A", "marches[US 2 ans]")] == 4.79
    assert rc.divergences(tmp_path, REG) == {}


def test_affichage_dans_le_design_actuel():
    js = (RACINE / "docs/site/ecran_briefing.js").read_text(encoding="utf-8")
    i_journee, i_prix, i_dec = js.index("<h2>Ta journée</h2>"), js.index("<h2>Ce qui est dans les prix</h2>"), js.index("<h2>Jour de décision</h2>")
    assert i_journee < i_prix < i_dec                                       # entre « Ta journée » et « Jour de décision »
    assert 'class="card"><div class="dec-l">' in js and 'class="dtab px-tab"' in js and 'class="chip ' in js
    ag_js = (RACINE / "docs/site/ecran_agenda.js").read_text(encoding="utf-8")
    assert "<th>Pertinence</th><th></th>" in ag_js and 'colspan="8"' not in ag_js and "Réaction passée" in ag_js
    css = (RACINE / "docs/site/v14.css").read_text(encoding="utf-8")
    assert "td:nth-child(9){grid-area:l}" in css and "td:nth-child(8){display:none}" in css
