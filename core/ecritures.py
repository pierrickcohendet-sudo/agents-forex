"""Lot V19 (partie 1) : plus d'échec silencieux.

Du 22/12 15:20 UTC au soir, briefing.json n'a plus été réécrit (une erreur de tri, attrapée et seulement journalisée) :
le site a gardé l'ancien fichier sans le dire. Désormais, un fichier publié qui n'est pas réécrit alors que son étape a
tourné est noté ici (data/cache/ecritures_manquees.json, 7 jours) : le résumé du run le dit, la pastille de son bloc passe
au rouge (fraicheur.json) et une alerte ntfy part, une par fichier et par jour (core/alertes_telephone).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

CHEMIN = Path("data") / "cache" / "ecritures_manquees.json"
GARDE_JOURS = 7


def lire(racine: str | Path) -> dict:
    try:
        return json.loads((Path(racine) / CHEMIN).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def noter(racine: str | Path, fichier: str, etape: str, raison: str, maintenant: datetime | None = None) -> None:
    """Ne lève jamais."""
    try:
        maintenant = maintenant or datetime.now(timezone.utc)
        d = lire(racine)
        jours = d.get("jours") or {}
        jour = maintenant.date().isoformat()
        jours.setdefault(jour, {})[fichier] = {"etape": etape, "raison": raison[:200], "heure": maintenant.isoformat(timespec="minutes")}
        limite = (maintenant.date() - timedelta(days=GARDE_JOURS)).isoformat()
        jours = {j: v for j, v in jours.items() if j >= limite}
        chemin = Path(racine) / CHEMIN
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(json.dumps({"jours": jours}, ensure_ascii=False, indent=1), encoding="utf-8")
        log.error("%s non réécrit (étape « %s ») : %s", fichier, etape, raison)
    except Exception as exc:  # noqa: BLE001
        log.warning("échec d'écriture non noté : %s", exc)


def du_jour(racine: str | Path, maintenant: datetime | None = None) -> dict:
    """{fichier: {etape, raison, heure}} des échecs du jour, sauf si le fichier a été réécrit depuis (genere_le ou date de
    modification postérieure à l'échec)."""
    maintenant = maintenant or datetime.now(timezone.utc)
    jour = (lire(racine).get("jours") or {}).get(maintenant.date().isoformat()) or {}
    sortie = {}
    for fichier, info in jour.items():
        p = Path(racine) / "docs" / "data" / fichier
        try:
            modifie = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
        except OSError:
            modifie = None
        if modifie and modifie > datetime.fromisoformat(info["heure"]) + timedelta(minutes=1):
            continue
        sortie[fichier] = info
    return sortie


def ligne_resume(echecs: dict) -> str | None:
    if not echecs:
        return None
    return "Fichiers publiés non réécrits : " + " ; ".join(f"{f} (étape « {i['etape']} », {i['raison']})" for f, i in sorted(echecs.items()))
