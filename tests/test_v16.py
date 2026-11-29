"""Lot V16 : onglet « Leçons » — découpe du carnet et index, encadrés « Sur le site aujourd'hui » (dates, n/d avec raison,
mouvement de la courbe sur 4 cas, zone du VIX), aucun modèle."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from unittest import mock

from core import lecons, lecons_widgets as lw

RACINE = Path(__file__).resolve().parents[1]
CARNET = RACINE / "docs" / "design" / "sources" / "lecons_carnet.md"
M = datetime(2026, 11, 28, 7, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------ découpe et index
def test_decoupe_du_carnet_en_15_lecons():
    ls = lecons.decouper(CARNET.read_text(encoding="utf-8"))
    assert len(ls) == 15
    assert [l["id"] for l in ls][:3] == ["routine", "sites", "obligations"]
    sp = next(l for l in ls if l["id"] == "spread")
    assert (sp["cat"], sp["widget"], sp["titre"]) == ("Fondamental", "spread", "Le yield spread (écart de taux)")
    assert sp["md"].startswith("## Définition") and "===lecon" not in sp["md"]


def test_fichiers_et_index(tmp_path):
    ls = lecons.decouper(CARNET.read_text(encoding="utf-8"))
    lecons.ecrire_fichiers(ls, tmp_path)
    meta, corps = lecons.lire_front_matter((tmp_path / "banques.md").read_text(encoding="utf-8"))
    assert meta["id"] == "banques" and meta["widget"] == "banques" and "[[tableau-banques]]" in corps
    (tmp_path / "abimee.md").write_text("pas d'en-tête", encoding="utf-8")
    d = lecons.index(tmp_path)
    assert len(d["lecons"]) == 15 and any("abimee.md" in e for e in d["erreurs"])
    cats = [l["cat"] for l in d["lecons"]]
    assert cats == sorted(cats, key=lecons.CATEGORIES.index)            # Méthode, Fondamental, Marchés, Technique
    assert {k for k in d["lecons"][0]} >= {"id", "cat", "titre", "resume", "widget", "ordre"}


def test_index_du_depot_a_jour():
    d = json.loads((RACINE / "docs" / "lecons" / "index.json").read_text(encoding="utf-8"))
    assert d == {**lecons.index(RACINE / "docs" / "lecons")} and not d["erreurs"] and len(d["lecons"]) == 15


def test_titre_avec_deux_points_et_guillemets(tmp_path):
    l = {"id": "x", "cat": "Méthode", "titre": 'Le « VIX » : indice "peur"', "resume": "a : b", "widget": "vix", "ordre": 1, "md": "## A\n"}
    lecons.ecrire_fichiers([l], tmp_path)
    meta, _ = lecons.lire_front_matter((tmp_path / "x.md").read_text(encoding="utf-8"))
    assert meta["titre"] == 'Le « VIX » : indice "peur"' and meta["resume"] == "a : b"


# ------------------------------------------------------------------ encadrés
@pytest.mark.parametrize("d2,d10,attendu", [(-20, -5, "bull steepening"), (5, 20, "bear steepening"),
                                             (20, 5, "bear flattening"), (-5, -20, "bull flattening")])
def test_mouvement_de_la_courbe_quatre_cas(d2, d10, attendu):
    assert lw.mouvement_courbe(d2, d10)["mouvement"] == attendu
    assert lw.mouvement_courbe(-7, -7)["mouvement"] == "parallèle"
    assert lw.mouvement_courbe(None, 3)["raison"]


@pytest.mark.parametrize("v,zone", [(12, "calme"), (17, "normal"), (22, "nervosité"), (26.8, "stress"), (40, "panique")])
def test_zone_du_vix(v, zone):
    assert lw.zone_vix(v) == zone


def _series():
    jours = [f"2026-{m:02d}-{j:02d}" for m in (9, 10, 11) for j in range(1, 29)]
    s = lambda base, pas: {"points": [[d, round(base + pas * i, 4)] for i, d in enumerate(jours)], "source": "test"}   # noqa: E731
    return {"USD_2a": s(4.9, -0.003), "USD_10a": s(5.2, -0.003), "EUR_2a": s(3.2, -0.001), "JPY_2a": s(1.7, 0.0005),
            "vix": s(20, 0.08), "indice_or": s(2200, -0.5), "brent": s(95, -0.05), "wti": s(85, -0.04),
            "FX_CAD": s(1.38, 0.0005), "dollar_large": s(122, 0.02), "USD_reel_10a": s(2.8, 0.0)}


def test_encadres_dates_sources_et_nd():
    paires = {"fiches": {"USD/JPY": {"cours_jour": {"cours": 159.58, "heure": "2026-11-27T21:18+00:00", "source": "Twelve Data (/quote)"}}}}
    dossiers = {"engrenages": {"2": {"tuiles": [{"libelle": "Taux réel US (directeur − core)", "texte": "1,18 %", "date": "2026-09-01",
                                                  "source": "calcul : DFF − CPI core"}]}}}
    latest = {"devises": [{"devise": "USD", "carry": {"taux_directeur": 3.88}}]}
    agenda = {"banques_centrales": [{"devise": "USD", "court": "Fed", "type_taux": "fourchette cible", "taux_secondaire": "taux effectif 3.88%",
                                     "date_taux": "2026-11-27", "source_taux": "FRED", "prochaine": "2026-12-09"}]}
    with mock.patch("core.sources_officielles.refus_connus", return_value={}):   # lot V17 : sans le cache du jour
        d = lw.calculer(_series(), paires, dossiers, latest, agenda, M)["widgets"]
    us2 = d["taux"]["chiffres"]["us2"]
    assert us2["date"] == "2026-11-28" and us2["source"] == "test" and us2["variation_5"].endswith("pb sur 5 séances")
    assert d["reel"]["chiffres"]["reel_site"]["alerte"].startswith("inflation publiée le 01/09")      # plus de 45 jours
    assert {k: v for k, v in d["spread"]["chiffres"]["us_uk"].items() if k != "te"} == {"valeur": None, "texte": "n/d", "raison": "n/d, pas de 2 ans gratuit", "pays": "Royaume-Uni"}
    assert d["spread"]["chiffres"]["us_de"]["texte"].endswith(" pb") and d["spread"]["chiffres"]["us_de"]["date"] == "2026-11-28"
    assert d["courbe"]["chiffres"]["pente"]["forme"] == "normale" and d["courbe"]["chiffres"]["mouvement"]["mouvement"]
    assert d["vix"]["chiffres"]["vix"]["zone"] == "stress"
    assert d["vix"]["chiffres"]["audjpy"]["raison"].startswith("cours du jour de AUD/JPY absent")
    assert d["petrole"]["chiffres"]["correlation"]["raison"] or d["petrole"]["chiffres"]["correlation"]["valeur"] is not None
    bc = d["banques"]["lignes"]
    assert bc[0]["texte"] == "3,88 %" and bc[0]["prochaine"] == "2026-12-09" and bc[1]["raison"] == "taux absent de latest.json"
    texte = json.dumps(d, ensure_ascii=False)
    assert "percentile" not in texte


def test_encadres_sans_donnees_ne_cassent_pas():
    d = lw.calculer({}, {}, {}, {}, {}, M)["widgets"]
    assert d["taux"]["chiffres"]["us2"]["raison"] == "série USD_2a absente du cache"
    assert d["reel"]["chiffres"]["reel_site"]["raison"] == "taux réel absent des dossiers du jour"
    assert d["courbe"]["chiffres"]["pente"]["raison"]


def test_correlation():
    a = [(f"2026-10-{i:02d}", 100 + i) for i in range(1, 29)] + [(f"2026-11-{i:02d}", 128 + (i % 3)) for i in range(1, 29)]
    b = [(d, 2 * v) for d, v in a]
    assert lw.correlation(a, b, 40) == 1.0
    assert lw.correlation(a[:10], b[:10], 60) is None


def test_fonctions_pures_javascript():
    import subprocess
    r = subprocess.run(["node", str(RACINE / "tests" / "lecons.test.mjs")], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    assert "tous les tests passent" in r.stdout
