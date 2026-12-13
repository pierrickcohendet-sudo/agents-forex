"""Lot V18 : durée de chaque étape du pipeline (diagnostic des runs trop longs, sans accès aux journaux de GitHub).

orchestrateur.etape() note chaque étape ; avant la publication du run complet ou du complément, les durées sont écrites
dans data/cache/durees_etapes.json (15 derniers runs, étapes de plus de 5 s) et résumées dans le résumé du run GitHub.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

DEBUT = time.monotonic()
ETAPES: list[tuple[str, float]] = []
GARDES = 15
SEUIL_S = 5.0


def noter(nom: str, duree_s: float) -> None:
    ETAPES.append((nom, round(duree_s, 1)))


def ecrire(racine: str | Path, mode: str) -> dict:
    chemin = Path(racine) / "data" / "cache" / "durees_etapes.json"
    try:
        ancien = json.loads(chemin.read_text(encoding="utf-8")).get("runs") or []
    except (OSError, ValueError):
        ancien = []
    run = {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "mode": mode,
           "total_min": round((time.monotonic() - DEBUT) / 60, 1),
           "etapes": sorted(([n, d] for n, d in ETAPES if d >= SEUIL_S), key=lambda x: -x[1])}
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps({"runs": (ancien + [run])[-GARDES:]}, ensure_ascii=False, indent=1), encoding="utf-8")
    resume = os.environ.get("GITHUB_STEP_SUMMARY")
    if resume:
        with open(resume, "a", encoding="utf-8") as f:
            f.write(f"## Durée des étapes ({run['total_min']} min avant publication)\n\n"
                    + "\n".join(f"- {n} : {d:.0f} s" for n, d in run["etapes"][:15]) + "\n\n")
    return run
