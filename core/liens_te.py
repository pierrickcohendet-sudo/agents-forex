"""Lot V17 : liens « Voir sur Trading Economics ↗ » (table de correspondance, aucune requête vers leur site).

Règle : ne JAMAIS lire tradingeconomics.com de façon automatique — sa licence est personnelle, sans republication, et
son API est payante. Le site ne fait que proposer un lien à ouvrir à la main ; les chiffres affichés viennent de leur
source officielle. Les adresses suivent le modèle public https://tradingeconomics.com/<pays>/<indicateur>.
"""
from __future__ import annotations

import re

BASE = "https://tradingeconomics.com"
LIBELLE = "Voir sur Trading Economics ↗"
PAYS = {"USD": "united-states", "EUR": "euro-area", "GBP": "united-kingdom", "JPY": "japan", "CHF": "switzerland",
        "CAD": "canada", "AUD": "australia", "NZD": "new-zealand", "CNY": "china"}
# Rendements de la zone euro : le Bund allemand, comme sur le site (Bundesbank)
PAYS_OBLIGATIONS = {**PAYS, "EUR": "germany"}
INDICATEURS = {
    "taux_directeur": "interest-rate",
    "cpi": "inflation-cpi",
    "cpi_core": "core-inflation-rate",
    "pib": "gdp-growth",
    "pmi_manufacturier": "manufacturing-pmi",
    "pmi_services": "services-pmi",
    "chomage": "unemployment-rate",
    "emploi": "employment-change",
    "ventes_detail": "retail-sales",
    "balance_commerciale": "balance-of-trade",
    "ppi": "producer-prices-change",
    "confiance_consommateurs": "consumer-confidence",
    "rendement_2a": "2-year-note-yield",
    "rendement_10a": "government-bond-yield",
}
# Exceptions par pays (nom de l'indicateur suivi pour cette devise)
PARTICULIERS = {("emploi", "USD"): "non-farm-payrolls", ("emploi", "GBP"): "claimant-count-change"}
# Marchés (sans pays)
MARCHES = {"dollar": f"{BASE}/united-states/currency", "brent": f"{BASE}/commodity/brent-crude-oil",
           "wti": f"{BASE}/commodity/crude-oil", "or": f"{BASE}/commodity/gold"}
# Événements ForexFactory -> indicateur (mots du titre, du plus précis au plus général)
MOTS = [
    (r"\b(core|trimmed mean|median)\b.*\b(cpi|pce)\b|\bcore pce\b", "cpi_core"),
    (r"\bcpi\b|\binflation\b", "cpi"),
    (r"\bppi\b", "ppi"),
    (r"\bgdp\b", "pib"),
    (r"\bmanufacturing pmi\b|\bism manufacturing\b", "pmi_manufacturier"),
    (r"\bservices pmi\b|\bism services\b|\bnon-manufacturing pmi\b", "pmi_services"),
    (r"\bunemployment rate\b", "chomage"),
    (r"\bnon-farm employment change\b|\bemployment change\b|\bclaimant count\b", "emploi"),
    (r"\bretail sales\b|\bhousehold spending\b", "ventes_detail"),
    (r"\btrade balance\b", "balance_commerciale"),
    (r"\bconsumer confidence\b|\bconsumer sentiment\b", "confiance_consommateurs"),
    (r"\b(funds rate|refinancing rate|bank rate|policy rate|cash rate|overnight rate|loan prime rate|interest rate)\b",
     "taux_directeur"),
]


# Tuiles des 8 moteurs (core/tuiles.py) -> page suivie ; une tuile calculée (pente, écarts, RSI…) n'a pas de lien
TUILES = {"fed": ("taux_directeur", "USD"), "us2a": ("rendement_2a", "USD"), "bce": ("taux_directeur", "EUR"),
          "eur2a": ("rendement_2a", "EUR"), "boe": ("taux_directeur", "GBP"), "boj": ("taux_directeur", "JPY"),
          "jp2a": ("rendement_2a", "JPY"), "rba": ("taux_directeur", "AUD"), "core_us": ("cpi_core", "USD"),
          "taux_reel_us": ("cpi_core", "USD"), "balance_cad": ("balance_commerciale", "CAD")}
TUILES_MARCHES = {"dette_us": f"{BASE}/united-states/government-debt-to-gdp", "solde_us": f"{BASE}/united-states/government-budget",
                  "stocks": f"{BASE}/united-states/crude-oil-stocks-change"}


def lien_tuile(ident: str | None) -> str | None:
    if ident in TUILES_MARCHES:
        return TUILES_MARCHES[ident]
    return lien(*TUILES[ident]) if ident in TUILES else None


def lien(indicateur: str | None, devise: str | None) -> str | None:
    """Adresse de la page Trading Economics de l'indicateur pour ce pays, ou None (aucune page suivie)."""
    if not indicateur or not devise:
        return None
    pays = (PAYS_OBLIGATIONS if indicateur in ("rendement_2a", "rendement_10a") else PAYS).get(devise)
    slug = PARTICULIERS.get((indicateur, devise)) or INDICATEURS.get(indicateur)
    return f"{BASE}/{pays}/{slug}" if pays and slug else None


def indicateur_evenement(nom: str | None, devise: str | None, ebase_id: int | None = None,
                         correspondances: dict | None = None) -> str | None:
    """Indicateur d'une publication ForexFactory : identifiant de la configuration d'abord, sinon les mots du titre."""
    for indicateur, par_devise in (correspondances or {}).items():
        for e in ((par_devise or {}).get(devise) or {}).get("ff") or []:
            if (ebase_id is not None and e.get("id") == ebase_id) or (nom and e.get("nom") == nom):
                return indicateur
    t = str(nom or "").lower()
    return next((ind for motif, ind in MOTS if re.search(motif, t)), None)


# Publications voisines mais différentes de la page suivie : pas de lien plutôt qu'un lien trompeur
EXCLUS = [r"\badp\b", r"\btokyo\b", r"\bbrc\b", r"\bism\b.*\bprices\b", r"\bspeaks?\b", r"\bminutes\b",
          r"\binflation gauge\b", r"\bratingdog\b", r"\bgdp price\b", r"\binflation expectations\b", r"\bcb consumer\b",
          r"\bivey\b", r"\bhousehold spending\b", r"\bboj core\b"]
# Pages dédiées (indicateur sans ligne dans le tableau macro)
SPECIAUX = [(r"\bcore pce\b", "core-pce-price-index"), (r"\bpce price\b", "pce-price-index"),
            (r"\bism manufacturing pmi\b", "business-confidence"), (r"\bism services pmi\b", "non-manufacturing-pmi")]
# Publications nationales de la zone euro : le pays du titre, pas la zone euro
PREFIXES_PAYS = {"french": "france", "german": "germany", "italian": "italy", "spanish": "spain"}


def lien_evenement(nom: str | None, devise: str | None, ebase_id: int | None = None,
                   correspondances: dict | None = None) -> str | None:
    t = str(nom or "").lower()
    if any(re.search(m, t) for m in EXCLUS) or (devise == "USD" and "goods trade balance" in t):   # US : solde « avancé » des biens
        return None
    pays = PREFIXES_PAYS.get(t.split(" ", 1)[0]) if devise == "EUR" else None
    for motif, slug in SPECIAUX:
        if re.search(motif, t) and PAYS.get(devise):
            return f"{BASE}/{pays or PAYS[devise]}/{slug}"
    url = lien(indicateur_evenement(nom, devise, ebase_id, correspondances), devise)
    if url and pays:
        url = url.replace(f"{BASE}/{PAYS['EUR']}/", f"{BASE}/{pays}/").replace(f"{BASE}/{PAYS_OBLIGATIONS['EUR']}/", f"{BASE}/{pays}/")
    return url
