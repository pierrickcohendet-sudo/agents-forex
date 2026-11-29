"""Lot V17 : données fondamentales complétées par des sources officielles gratuites (jamais Trading Economics).

Lecteurs testés sur des extraits enregistrés (tests/donnees/v17/, aucun appel réseau) :
- boe_courbe_mois.zip, rbnz_b2_extrait.xlsx, snb_rendoblim_extrait.csv, snb_plkoprinfla_extrait.csv, ocde_prix.csv :
  vrais fichiers téléchargés le 29/11/2026, raccourcis (même structure interne) ;
- rba_f2_format.csv : construit selon le format du tableau F2 (le fichier réel a été lu une fois par le lecteur le
  29/11/2026 : 2 ans à 4,586 % au 25/11 ; une seconde requête a reçu un 403, jamais contourné) — valeurs d'essai.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from unittest import mock

import pytest
import yaml

from core import liens_te, marche_taux as mt, registre_macro as rm, sources_officielles as so, taux_reel

RACINE = Path(__file__).resolve().parents[1]
D = RACINE / "tests" / "donnees" / "v17"
CONFIG = yaml.safe_load((RACINE / "config.yaml").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ lecteurs
def test_boe_courbe_nominale_2_et_10_ans():
    r = so.lire_boe_courbe((D / "boe_courbe_mois.zip").read_bytes())
    assert r[2][-1] == ("2026-11-26", 4.6605) and r[10][-1] == ("2026-11-26", 5.1435)
    assert len(r[2]) == len(r[10]) >= 5 and all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", d) for d, _ in r[2])
    assert [d for d, _ in r[2]] == sorted(d for d, _ in r[2])


def test_rba_f2_selon_le_format_du_tableau():
    r = so.lire_rba_f2((D / "rba_f2_format.csv").read_text(encoding="utf-8"))
    assert r["FCMYGBAG2D"][-1] == ("2026-11-25", 4.586) and r["FCMYGBAG10D"][-1] == ("2026-11-25", 4.823)
    assert len(r["FCMYGBAG2D"]) == 4
    with pytest.raises(so.SourceRefusee, match="Series ID"):
        so.lire_rba_f2("Title,x\n17-Nov-2026,1\n")


def test_rbnz_b2_lu_puis_refuse_car_fige():
    r = so.lire_rbnz_b2((D / "rbnz_b2_extrait.xlsx").read_bytes())
    assert r["INM.DG102.NZZCF"][-1] == ("2025-08-22", 3.04)
    with pytest.raises(so.SourceRefusee, match="série arrêtée au 22/08/2025"):
        so.verifier_fraicheur(r["INM.DG102.NZZCF"], date(2026, 11, 29), so.FRAICHEUR_QUOTIDIEN_J, "RBNZ")


def test_bns_rendements_arretes_et_inflation_sous_jacente_fraiche():
    pts, pub = so.lire_snb_mensuel((D / "snb_rendoblim_extrait.csv").read_text(encoding="utf-8"), "2J")
    assert pts[-1] == ("2025-07", -0.083) and pub == "2025-09-01"
    with pytest.raises(so.SourceRefusee, match="07/2025"):
        so.verifier_fraicheur(pts, date(2026, 11, 29), so.FRAICHEUR_MENSUEL_J, "BNS")
    k1, en_ligne = so.lire_snb_mensuel((D / "snb_plkoprinfla_extrait.csv").read_text(encoding="utf-8"), "K1")
    assert k1[-1] == ("2026-10", 0.5) and en_ligne == "2026-11-23"
    so.verifier_fraicheur(k1, date(2026, 11, 29), 75, "BNS")   # fraîche : pas d'exception


def test_ocde_prix_nzd_frais_suisse_arretee():
    r = so.lire_ocde_csv((D / "ocde_prix.csv").read_text(encoding="utf-8"))
    assert r[("NZL", "Q", "_TXCP01_NRG")][-1] == ("2026-Q3", 2.454096)
    assert r[("CHE", "M", "_TXCP01_NRG")][-1][0] == "2025-12"
    assert ("CHN", "M", "_TXCP01_NRG") not in r          # pas de série chinoise hors alimentation et énergie
    assert so.fin_periode("2026-Q3") == date(2026, 9, 30) and so.fin_periode("2026-12") == date(2026, 12, 31)


def test_xlsx_sans_dependance_et_dates_excel():
    assert so.date_excel(46352) == "2026-11-26" and so._colonne(0) == "A" and so._colonne(26) == "AA"
    with pytest.raises(so.SourceRefusee, match="feuille"):
        so.xlsx_feuille((D / "rbnz_b2_extrait.xlsx").read_bytes(), "absente")


# ------------------------------------------------------------------ robots.txt
DBNOMICS = "User-agent: *\nDisallow: /\n"
BOE = "User-agent: *\nDisallow: /boeapps/iadb\nDisallow: /search\n"


def test_robots_rfc9309():
    assert so.decision_robots(200, DBNOMICS, "https://api.db.nomics.world/v22/series/OECD")[0] is False
    assert so.decision_robots(200, BOE, "https://www.bankofengland.co.uk/boeapps/iadb/fromshowcolumns.asp")[0] is False
    assert so.decision_robots(200, BOE, so.URL_BOE_MOIS)[0] is True
    assert so.decision_robots(404, "", "https://sdmx.oecd.org/public/rest/data/x") == (True, "robots.txt absent (404) : aucune restriction")
    assert so.decision_robots(503, "", "https://x.org/a")[0] is False and so.decision_robots(None, "", "https://x.org/a")[0] is False


def test_robots_lu_une_fois_par_hote():
    s = mock.Mock()
    s.get.return_value = mock.Mock(status_code=200, text=BOE)
    cache: dict = {}
    for _ in range(3):
        so.robots_autorise(so.URL_BOE_MOIS, s, cache)
    assert s.get.call_count == 1


def test_user_agent_honnete_et_ascii():
    """Le « ê » de « requête » faisait répondre 400 à la BNS : tous les User-Agent du pipeline sont en ASCII."""
    so.UA_HONNETE["User-Agent"].encode("ascii")
    assert "Mozilla" not in mt.UA and "Chrome" not in mt.UA
    for f in list((RACINE / "core").glob("*.py")) + list((RACINE / "agents").glob("*.py")):
        for ua in re.findall(r'"User-Agent":\s*"([^"]+)"', f.read_text(encoding="utf-8")):
            ua.encode("ascii")


# ------------------------------------------------------------------ collecte du jour (réseau simulé)
class Session:
    """Réponses enregistrées : BoE (extrait réel), RBA 403, RBNZ figée, BNS arrêtée ; robots.txt sans restriction."""

    def __init__(self):
        self.urls = []

    def get(self, url, **k):
        self.urls.append(url)
        if url.endswith("/robots.txt"):
            return mock.Mock(status_code=200, text="User-agent: *\nDisallow: /boeapps/iadb\n")
        if url == so.URL_BOE_MOIS:
            return mock.Mock(status_code=200, content=(D / "boe_courbe_mois.zip").read_bytes())
        if url == so.URL_RBA_F2:
            return mock.Mock(status_code=403, content=b"Access Denied")
        if url == so.URL_RBNZ_B2:
            return mock.Mock(status_code=200, content=(D / "rbnz_b2_extrait.xlsx").read_bytes())
        if url == so.URL_SNB_RENDOBLIM:
            return mock.Mock(status_code=200, content=(D / "snb_rendoblim_extrait.csv").read_bytes())
        raise AssertionError(f"requête inattendue : {url}")


def test_collecte_du_jour_refus_dates_sans_erreur(tmp_path):
    hist = {"points": {"2": [["2021-10-15", 0.3]], "10": [["2021-10-15", 0.9]]}}   # historique déjà amorcé : pas d'archive
    (tmp_path / "boe_courbe.json").write_text(json.dumps(hist), encoding="utf-8")
    s = Session()
    r = so.collecter_fichiers(tmp_path, date(2026, 11, 29), s)
    assert r["series"]["GBP|2a"]["points"][-1] == ["2026-11-26", 4.6605] and r["series"]["GBP|2a"]["points"][0] == ["2021-10-15", 0.3]
    assert "403" in r["refus"]["AUD|2a"] and "jamais contourné" in r["refus"]["AUD|2a"]
    assert "série arrêtée au 22/08/2025" in r["refus"]["NZD|2a"]
    assert "07/2025" in r["refus"]["CHF|2a"] and "dernière publication du cube : 01/09/2025" in r["refus"]["CHF|2a"]
    assert r["erreurs"] == []                         # refus ≠ erreurs : le cache du jour n'est pas recollecté
    assert so.URL_BOE_ARCHIVE not in s.urls and sum(u.endswith("robots.txt") for u in s.urls) == 4
    assert all("tradingeconomics" not in u and "db.nomics" not in u for u in s.urls)


def test_collecte_refuse_si_robots_interdit(tmp_path):
    s = mock.Mock()
    s.get.return_value = mock.Mock(status_code=200, text=DBNOMICS)
    r = so.collecter_fichiers(tmp_path, date(2026, 11, 29), s)
    assert all("interdit par robots.txt" in v for v in r["refus"].values()) and len(r["refus"]) == 7
    assert all(c.args[0].endswith("/robots.txt") for c in s.get.call_args_list)


def test_marche_taux_officiel_et_repli_ocde():
    cfg = {"ordre_devises": ["USD", "AUD", "NZD"], "taux_obligataires": {"jours_variation": 7, "sources": {
        "AUD": {"2a": {"type": "officiel", "source": "RBA 2 ans"}},
        "NZD": {"2a": {"type": "officiel", "source": "RBNZ 2 ans"},
                "10a": {"type": "officiel", "source": "RBNZ 10 ans", "repli": {"type": "fred_mensuel", "serie": "IRLTLT01NZM156N", "source": "OCDE"}}}}}}
    officiels = {"series": {"AUD|2a": {"frequence": "quotidien", "points": [["2026-11-17", 4.62], ["2026-11-25", 4.586]]}},
                 "refus": {"NZD|2a": "RBNZ (tableau B2) : 403", "NZD|10a": "RBNZ (tableau B2) : 403"}}
    # copie fraîche du module : tests/test_tableau_macro.py remplace marche_taux.collecter pour toute la session
    import importlib.util
    spec = importlib.util.spec_from_file_location("marche_taux_v17", RACINE / "core" / "marche_taux.py")
    mt2 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mt2)
    with mock.patch.object(mt2.so, "series_du_jour", return_value=officiels), \
            mock.patch.object(mt2, "lire_fred", return_value=[("2026-10-01", 5.01), ("2026-09-01", 5.2)]):
        r = mt2.collecter(cfg, "cle")
    assert r["series"]["AUD|2a"]["valeur"] == 4.586 and r["series"]["AUD|2a"]["precedente"] == 4.62
    assert r["series"]["NZD|10a"]["source"] == "OCDE" and r["series"]["NZD|10a"]["repli_de"] == "RBNZ (tableau B2) : 403"
    assert "NZD|2a" not in r["series"] and r["refus"]["NZD|2a"] == "RBNZ (tableau B2) : 403" and r["erreurs"] == []
    reg = {"cases": {}}
    mt.integrer(reg, r, {**cfg, "ordre_devises": ["USD", "AUD", "NZD"]})
    assert reg["cases"]["NZD|rendement_2a"]["absent"] == "RBNZ (tableau B2) : 403"


# ------------------------------------------------------------------ choix entre sources
def test_choix_plus_recente_puis_priorite():
    off = {"valeur": 2.6, "origine": "officielle", "periode": "2026-09"}
    ff = {"valeur": 2.6, "origine": "forexfactory", "publie": "2026-10-14"}
    agr = {"valeur": 2.5, "origine": "agregateur", "periode": "2026-08"}
    assert so.choisir([ff, off])["origine"] == "officielle"                       # même publication : l'officiel
    assert so.choisir([ff, off])["raison_choix"] == "même publication : source prioritaire"
    assert so.choisir([agr, off])["origine"] == "officielle" and so.choisir([agr, off])["raison_choix"] == "plus récente"
    neuf = {"valeur": 2.4, "origine": "forexfactory", "publie": "2027-01-14"}   # publié > 100 jours après la fin d'août
    assert so.choisir([agr, neuf])["origine"] == "forexfactory"
    vieux = {"valeur": 2.4, "origine": "forexfactory", "publie": "2026-07-10"}  # publié avant la fin de la période
    assert so.choisir([vieux, agr])["origine"] == "agregateur"
    fred = {"valeur": 2.6, "origine": "fred", "periode": "2026-09"}
    assert so.choisir([fred, off])["origine"] == "officielle" and so.choisir([fred, ff])["origine"] == "fred"
    assert so.choisir([None, {"valeur": None}]) is None


def test_registre_agregateur_refus_et_cases_redevenues_couvertes():
    cfg_tm = {"correspondances": {"cpi_core": {"NZD": {"ff": [], "etiquette": "OCDE"}, "CHF": {"ff": []}, "CNY": {"absent": "aucune source"}}}}
    reg = {"cases": {"NZD|cpi_core": {"statut": "non_applicable", "absent": "non couvert par ForexFactory", "actuel": None,
                                      "precedent": None, "prevision": None, "historique": []}}}
    rm.integrer_evenements(reg, [], cfg_tm)
    assert reg["cases"]["NZD|cpi_core"]["statut"] == "a_initialiser" and reg["cases"]["NZD|cpi_core"]["absent"] is None
    assert reg["cases"]["CNY|cpi_core"]["statut"] == "non_applicable"
    b = rm.integrer_officielles(reg, {"valeurs": {"NZD|cpi_core": {"valeur": 2.45, "periode": "2026-Q3", "publie_le": None,
                                                                   "origine": "agregateur", "source": "OCDE"}},
                                      "refus": {"CHF|cpi_core": "OCDE : série arrêtée au 12/2025"}})
    a = reg["cases"]["NZD|cpi_core"]["actuel"]
    assert a["origine"] == "agregateur" and a["valeur"] == "2.5%" and "statut_valeur" not in a and a["choix"] == "seule source"
    assert reg["cases"]["CHF|cpi_core"]["absent"] == "OCDE : série arrêtée au 12/2025" and b["refus"] == 1
    assert rm.texte_officiel(reg["cases"]["NZD|cpi_core"], "Actuel", "%").endswith("(pér. T3/26)")


def test_repli_fred_se_rafraichit():
    reg = {"cases": {"CHF|balance_commerciale": {"statut": "ok", "actuel": {"valeur": "5.4B", "periode": "2026-06", "origine": "fred",
                                                                             "source": "FRED (XTEXVA01CHM667S)"}}}}
    fred = {"valeurs": {"CHF|balance_commerciale": {"valeur": "1.3B", "periode": "2026-09", "precedente": "5.6B",
                                                    "serie": "XTEXVA01CHM667S", "usage": "repli"}}}
    assert rm.integrer_fred(reg, fred) == 1 and reg["cases"]["CHF|balance_commerciale"]["actuel"]["valeur"] == "1.3B"


def test_config_sources_v17():
    tm_src = CONFIG["tableau_macro"]["taux_obligataires"]["sources"]
    assert tm_src["GBP"]["2a"]["type"] == tm_src["AUD"]["2a"]["type"] == "officiel"
    assert tm_src["AUD"]["10a"]["repli"]["type"] == "fred_mensuel"
    ids = {s["id"]: s for s in CONFIG["sources"]}
    for i in ("boe_courbes", "rba_f2", "rbnz_b2", "bns", "ocde", "dbnomics", "tradingeconomics"):
        assert ids[i].get("robots") and ids[i].get("conditions"), i
    assert ids["dbnomics"]["retiree"] and "Disallow: /" in ids["dbnomics"]["robots"]
    assert {s["source"] for s in CONFIG["publications_officielles"]["series"]} >= {"ocde", "snb"}


def test_jamais_de_requete_vers_trading_economics():
    """Aucun code ne lit tradingeconomics.com : l'adresse n'apparaît que dans la table des liens."""
    for f in list((RACINE / "core").glob("*.py")) + list((RACINE / "agents").glob("*.py")) + [RACINE / "orchestrateur.py"]:
        if f.name != "liens_te.py":
            assert not re.search(r"https?://(www\.)?tradingeconomics", f.read_text(encoding="utf-8")), f.name
    assert "requests" not in (RACINE / "core" / "liens_te.py").read_text(encoding="utf-8")


# ------------------------------------------------------------------ liens Trading Economics
def test_liens_trading_economics_table():
    assert liens_te.lien("cpi_core", "USD") == "https://tradingeconomics.com/united-states/core-inflation-rate"
    assert liens_te.lien("rendement_2a", "EUR") == "https://tradingeconomics.com/germany/2-year-note-yield"
    assert liens_te.lien("emploi", "USD") == "https://tradingeconomics.com/united-states/non-farm-payrolls"
    assert liens_te.lien("taux_directeur", "CNY") == "https://tradingeconomics.com/china/interest-rate"
    assert liens_te.lien("inconnu", "USD") is None and liens_te.lien("cpi", "XXX") is None
    for ind in CONFIG["tableau_macro"]["indicateurs"]:
        if ind == "spread_2a_usd":
            continue
        for d in CONFIG["tableau_macro"]["ordre_devises"]:
            assert re.fullmatch(r"https://tradingeconomics\.com/[a-z-]+/[a-z0-9-]+", liens_te.lien(ind, d)), (ind, d)


@pytest.mark.parametrize("nom,devise,attendu", [
    ("Core CPI y/y", "USD", "united-states/core-inflation-rate"), ("CPI y/y", "GBP", "united-kingdom/inflation-cpi"),
    ("Non-Farm Employment Change", "USD", "united-states/non-farm-payrolls"), ("Cash Rate", "AUD", "australia/interest-rate"),
    ("Flash Manufacturing PMI", "EUR", "euro-area/manufacturing-pmi"), ("Trimmed Mean CPI m/m", "AUD", "australia/core-inflation-rate"),
    ("GDP q/q", "NZD", "new-zealand/gdp-growth"), ("Claimant Count Change", "GBP", "united-kingdom/claimant-count-change")])
def test_lien_d_une_publication(nom, devise, attendu):
    assert liens_te.lien_evenement(nom, devise, None, CONFIG["tableau_macro"]["correspondances"]) == f"https://tradingeconomics.com/{attendu}"


def test_aucune_page_pour_un_discours():
    assert liens_te.lien_evenement("Fed Chair Powell Speaks", "USD") is None


@pytest.mark.parametrize("nom,devise,attendu", [
    ("French Flash Manufacturing PMI", "EUR", "france/manufacturing-pmi"), ("German Prelim CPI m/m", "EUR", "germany/inflation-cpi"),
    ("Spanish Unemployment Change", "EUR", None), ("Core PCE Price Index m/m", "USD", "united-states/core-pce-price-index"),
    ("ADP Non-Farm Employment Change", "USD", None), ("Tokyo Core CPI y/y", "JPY", None), ("BRC Retail Sales Monitor y/y", "GBP", None),
    ("ISM Manufacturing Prices", "USD", None), ("ISM Manufacturing PMI", "USD", "united-states/business-confidence"),
    ("MI Inflation Gauge m/m", "AUD", None), ("Ivey PMI", "CAD", None), ("Prelim GDP Price Index q/q", "USD", None),
    ("Goods Trade Balance", "USD", None), ("Goods Trade Balance", "AUD", "australia/balance-of-trade"), ("BOJ Core CPI y/y", "JPY", None)])
def test_liens_precis_ou_absents(nom, devise, attendu):
    """Un lien vers une page voisine mais différente induirait en erreur : pays du titre pour la zone euro, sinon rien."""
    r = liens_te.lien_evenement(nom, devise, None, CONFIG["tableau_macro"]["correspondances"])
    assert r == (f"https://tradingeconomics.com/{attendu}" if attendu else None)


def test_liens_dans_agenda_tuiles_et_paires():
    from core import agenda, ecart_taux
    d = {"jours": [{"evenements": [{"evenement_en": "Core CPI y/y", "devise": "USD", "ff_ebase": 933},
                                   {"evenement_en": "FOMC Member Speaks", "devise": "USD"}], "discrets": []}]}
    assert agenda.ajouter_liens_te(d, CONFIG) == 1
    assert d["jours"][0]["evenements"][0]["te"].endswith("/united-states/core-inflation-rate") and d["jours"][0]["evenements"][1]["te"] is None
    assert liens_te.lien_tuile("us2a").endswith("/united-states/2-year-note-yield") and liens_te.lien_tuile("pente_us") is None
    e = ecart_taux.calculer_paire("GBP/USD", {"series": {}}, [], {}, date(2026, 11, 29))
    assert e["te"]["GBP_2a"].endswith("/united-kingdom/2-year-note-yield") and e["te"]["USD_10a"].endswith("/united-states/government-bond-yield")


# ------------------------------------------------------------------ taux réel
def _hist():
    pts = [[f"{a}-{m:02d}-01", 300 + (a - 2024) * 12 + m] for a in (2024, 2025, 2026) for m in range(1, 13)
           if not (a == 2025 and m == 10) and (a, m) <= (2026, 9)]
    return {"series": {"USD_core_indice": {"points": pts}, "USD_taux_effectif": {"points": [["2026-11-25", 3.88], ["2026-11-26", 3.88]]}}}


def test_taux_reel_inflation_la_plus_recente_et_raison_d_octobre():
    reg = {"cases": {"USD|cpi_core": {"actuel": {"valeur_num": 4.0, "date_pub": "2026-10-14"}}}}
    bls = {"prix": {"cpi": {"mois": "2026-10", "composantes": {"core": 0.3}, "core_annuel": {
        "valeur": None, "raison": "variation annuelle non calculable : valeur de 2025-10 non publiée par le BLS (interruption de collecte)"}}}}
    r = taux_reel.taux_reel_actuel(_hist(), reg, bls)
    inf = r["inflation"]
    assert inf["periode"] == "2026-09" and inf["publie"] == "2026-10-14" and inf["origine"] if "origine" in inf else True
    assert r["date"] == "2026-11-26" and r["valeur"] == round(3.88 - inf["valeur"], 2)
    assert inf["mois_plus_recent"] == "2026-10" and "+0,3 % sur un mois" in inf["raison_mois_plus_recent"]
    assert "valeur de 2025-10 non publiée par le BLS" in inf["raison_mois_plus_recent"]
    assert "variation annuelle non calculable : variation" not in r["note"] and "septembre 2026" in r["note"]


def test_taux_reel_sans_donnee():
    assert taux_reel.taux_reel_actuel({"series": {}}, {"cases": {}}, {})["valeur"] is None


# ------------------------------------------------------------------ audit
def test_audit_des_nd_avant_apres():
    import importlib.util
    spec = importlib.util.spec_from_file_location("audit_nd", RACINE / "outils" / "audit_nd.py")
    audit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit)
    t = lambda etat_gbp: {"devises": ["USD", "GBP"], "indicateurs": [{"id": "rendement_2a", "libelle": "Rendement 2 ans"},  # noqa: E731
                                                                     {"id": "spread_2a_usd", "libelle": "Spread"}],
                          "cellules": {"rendement_2a": {"USD": {"Actuel": {"etat": "valeur"}}, "GBP": {"Actuel": {"etat": etat_gbp, "texte": "raison"}}},
                                       "spread_2a_usd": {"USD": {"Actuel": {"etat": "explique", "texte": "référence (États-Unis)"}},
                                                         "GBP": {"Actuel": {"etat": "valeur"}}}}}
    avant, apres = audit.auditer(t("explique")), audit.auditer(t("valeur"))
    assert avant["total"] == 1 and apres["total"] == 0 and avant["par_devise"]["USD"]["sans_objet"]
    assert audit.comparer(avant, apres)[1] == {"devise": "GBP", "avant": 1, "apres": 0, "combles": ["rendement_2a"], "nouveaux": []}
