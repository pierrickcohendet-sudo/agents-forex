"""Seuils sensibles (lot V9.4, B7) : niveaux qu'une source publique désigne comme sensibles pour une autorité, avec la
distance au cours en % et en pips. Table statique, sourcée et datée ; un seuil sans source publique n'y entre pas.

USD/JPY 160 : le ministère des Finances du Japon a publié ses interventions d'avril et mai 2024 (vente de dollars,
achat de yens) ; la première, le 29/04/2024, a suivi un passage de USD/JPY au-dessus de 160. Source : MoF,
« Foreign Exchange Intervention Operations » (mof.go.jp/english/policy/international_policy/reference/feio/).
"""
from __future__ import annotations

from core.technique_avancee import taille_pip

SEUILS = [
    {"paire": "USD/JPY", "niveau": 160.0, "sens": "hausse", "nature": "zone d'intervention du Japon",
     "explication": "le ministère des Finances du Japon est intervenu en avril 2024 après un passage au-dessus de 160",
     "source": "Ministère des Finances du Japon, Foreign Exchange Intervention Operations (interventions du 29/04 et du 01/05/2024)",
     "lien": "https://www.mof.go.jp/english/policy/international_policy/reference/feio/index.html", "releve_le": "2026-11-13"},
]


def position(s: dict, cours: float, serie: list | None = None) -> dict:
    """Lot V19 (partie 5) : phrase de position calculée en Python. Seuil de hausse franchi : « au-dessus de 160 depuis le
    JJ/MM » (premier jour de la série de clôtures au-dessus, cours du jour compris) ; sinon « à X % sous 160 »."""
    n = s["niveau"]
    franchi = cours > n if s.get("sens", "hausse") == "hausse" else cours < n
    cote = "au-dessus" if s.get("sens", "hausse") == "hausse" else "au-dessous"
    if not franchi:
        ecart = abs(n / cours - 1) * 100
        return {"franchi": False, "depuis": None,
                "texte": f"à {ecart:.2f} % {'sous' if cote == 'au-dessus' else 'au-dessus de'} {n:g}".replace(".", ",")}
    depuis, complet = None, False
    for d, v in sorted(serie or [], reverse=True):
        if (v > n) if cote == "au-dessus" else (v < n):
            depuis = str(d)[:10]
        else:
            complet = True
            break
    if depuis is None:
        return {"franchi": True, "depuis": None, "texte": f"{cote} de {n:g} (date du franchissement n/d)"}
    jj = f"{depuis[8:10]}/{depuis[5:7]}"
    return {"franchi": True, "depuis": depuis, "texte": f"{cote} de {n:g} depuis {'le' if complet else 'au moins le'} {jj}"}


def distances(cours: dict[str, float], series: dict[str, list] | None = None) -> list[dict]:
    """Pour chaque seuil dont la paire a un cours : distance en % et en pips (positive si le seuil est au-dessus), et
    phrase de position (lot V19)."""
    sortie = []
    for s in SEUILS:
        c = cours.get(s["paire"])
        if c is None:
            continue
        pos = position(s, c, (series or {}).get(s["paire"]))
        d_pct = round((s["niveau"] / c - 1) * 100, 2)
        d_pips = round((s["niveau"] - c) / taille_pip(s["paire"]), 0)
        proche = abs(d_pct) <= 0.5
        sortie.append({**s, "cours": c, "distance_pct": d_pct, "distance_pips": d_pips, "proche": proche,
                       "franchi": pos["franchi"], "depuis": pos["depuis"], "position": f"{s['paire']} {pos['texte']}",
                       "texte": (f"{s['paire']} à {abs(d_pct):.1f} % de {s['niveau']:g}".replace(".", ",")
                                 + f" ({abs(int(d_pips))} pips), {s['nature']}")})
    return sorted(sortie, key=lambda x: abs(x["distance_pct"]))
