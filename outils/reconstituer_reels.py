"""Lot V19 (2.5) : reconstitution des réels depuis le 03/12/2026 (page « mois » ForexFactory fermée, 403).

Pour chaque publication forte ou moyenne passée (et chaque décision de taux) vue dans l'historique git de
docs/data/agenda.json :
- consensus et précédent de l'époque : dernière version d'agenda.json antérieure à l'heure de publication ;
- réel : source officielle (core/reels_officiels.SERIES ; FRED au millésime du jour, ALFRED) ou décision de taux lue à
  la source de la banque (core/taux_officiels) ; une valeur qui n'est plus celle de la première publication est marquée
  « révisée » et n'a pas de consensus (aucune surprise calculée) ;
- sans source gratuite : « n/d » avec la raison.
Les réels vont dans la mémoire du dépôt (data/cache/reels_officiels.json), d'où l'Agenda, l'archive des publications et
le registre macro (surprises, moteur 3) les reprennent à chaque run. Bilan : data/cache/reconstitution_reels.json.

    .venv/Scripts/python.exe outils/reconstituer_reels.py [--depuis 2026-12-03] [--jusqu-au 2026-12-22]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from core import agenda as agm  # noqa: E402
from core import reels_officiels as ro  # noqa: E402
from core import taux_officiels as to  # noqa: E402

BILAN = Path("data") / "cache" / "reconstitution_reels.json"


def publications_git(depuis: str, jusqu: str, racine: Path = RACINE) -> list[dict]:
    """Publications fortes et moyennes (chiffres et décisions) vues dans l'historique d'agenda.json, avec le consensus de la
    dernière version antérieure à l'heure de publication."""
    log = subprocess.run(["git", "log", f"--since={(date.fromisoformat(depuis) - timedelta(days=10)).isoformat()}", "--format=%H %cI",
                          "--", "docs/data/agenda.json"], capture_output=True, text=True, cwd=racine).stdout.split("\n")
    pubs: dict[str, dict] = {}
    for ligne in reversed([l for l in log if l.strip()]):
        h, quand = ligne.split()
        t = datetime.fromisoformat(quand.replace("Z", "+00:00"))
        try:
            a = json.loads(subprocess.run(["git", "show", f"{h}:docs/data/agenda.json"], capture_output=True, text=True,
                                          encoding="utf-8", cwd=racine).stdout)
        except ValueError:
            continue
        for j in a.get("jours") or []:
            for e in j.get("evenements") or []:
                if e.get("impact") not in ("fort", "moyen") or e.get("type") not in ("Chiffre", "Réunion BC"):
                    continue
                if not (depuis <= str(e.get("date_paris")) <= jusqu) or not e.get("iso_utc"):
                    continue
                nom = str(e.get("evenement_en") or "")
                if e["type"] == "Réunion BC" and (not agm.DECISION.search(nom) or "vote" in nom.lower()):
                    continue   # décision de taux seulement (jamais le décompte des votes)
                if e["type"] == "Chiffre" and not (e.get("consensus") or e.get("precedent")):
                    continue   # pas une publication chiffrée (communiqué, audition, rapport)
                k = str(e.get("ff_id"))
                p = pubs.setdefault(k, {**e, "vu_dans": 0, "consensus_commit": None})
                p["vu_dans"] += 1
                if t < datetime.fromisoformat(str(e["iso_utc"]).replace("Z", "+00:00")):
                    p.update({c: e.get(c) for c in ("consensus", "precedent", "date_paris", "iso_utc", "heure_paris", "evenement", "ff_ebase")},
                             consensus_commit=h[:10], consensus_le=quand)
    # identifiant ForexFactory manquant : ligne de la page « mois » gelée sans fiche, écartée ; ebase manquant : repris d'une
    # autre publication de même nom et de même devise
    ebases = {(p.get("devise"), p.get("evenement_en")): p.get("ff_ebase") for p in pubs.values() if p.get("ff_ebase")}
    for p in pubs.values():
        p["ff_ebase"] = p.get("ff_ebase") or ebases.get((p.get("devise"), p.get("evenement_en")))
    return sorted((p for p in pubs.values() if p.get("ff_id")), key=lambda p: p["iso_utc"])


def reconstituer(pubs: list[dict], config: dict, maintenant: datetime, session=None, brut_taux: dict | None = None) -> list[dict]:
    import requests
    session = session or requests
    cache: dict = {}
    sortie = []
    for e in pubs:
        cle = (e.get("devise"), e.get("ff_ebase"))
        r = {"ff_id": e.get("ff_id"), "date": e.get("date_paris"), "devise": e.get("devise"), "nom": e.get("evenement_en"),
             "impact": e.get("impact"), "type": e.get("type"), "consensus": e.get("consensus"), "consensus_commit": e.get("consensus_commit"),
             "valeur": None, "source": None, "revisee": False, "raison": None}
        if datetime.fromisoformat(str(e["iso_utc"]).replace("Z", "+00:00")) > maintenant - timedelta(minutes=ro.DELAI_MIN):
            continue
        try:
            if e.get("type") == "Réunion BC":
                brut = {**((brut_taux or {}).get(e["devise"]) or {}), "devise": e["devise"]}
                serie = "points_mrr" if e["devise"] == "EUR" and "refinancing" in str(e.get("evenement_en")).lower() else "points"
                v, src = to.taux_apres_reunion(brut, e["date_paris"], serie)
                if serie == "points_mrr" and src and "DFR" in src:
                    src = "BCE, API de données (FM MRR_FR, refinancement)"
                if v is None:
                    r["raison"] = "décision non lue : la source officielle et la BRI n'ont pas encore de donnée au jour d'effet"
                else:
                    r.update(valeur=f"{v:.2f}%", source=src)
            elif cle in ro.SERIES:
                spec = ro.SERIES[cle]
                lecture, libelle, mode = ro.lire_spec(spec, e, config, session, cache)
                ok, pourquoi = ro.valide(lecture, date.fromisoformat(e["date_paris"]), spec)
                if not ok:
                    r["raison"] = f"source officielle : {pourquoi}"
                else:
                    publie = str(lecture.get("publie_le") or "")[:10]
                    # FRED reprend parfois la valeur le lendemain : jusqu'à 3 jours, c'est encore la première publication
                    tard = publie and publie > (date.fromisoformat(e["date_paris"]) + timedelta(days=3 if spec["api"] == "fred" else 0)).isoformat()
                    r.update(valeur=ro.formater(lecture["valeur"], mode), source=libelle, revisee=bool(tard), publie_le=publie or None)
                    if tard:
                        r["raison"] = f"valeur de la publication du {publie[8:10]}/{publie[5:7]} (révisée) : aucune surprise calculée"
            elif cle in ro.NON_MESURABLES:
                r["raison"] = ro.NON_MESURABLES[cle]
            else:
                r["raison"] = ro.NON_COUVERTS.get(e.get("devise")) or "pas de source officielle gratuite dans la table (core/reels_officiels.SERIES)"
        except Exception as exc:  # noqa: BLE001 — une source en échec n'arrête pas les autres
            r["raison"] = f"source en échec : {str(exc)[:140]}"
        r["fiche"] = ro.fiche(e)
        sortie.append(r)
    return sortie


def enregistrer(resultats: list[dict], racine: Path, maintenant: datetime) -> dict:
    """Mémoire du dépôt : les réels reconstitués s'ajoutent ; un réel déjà lu en direct n'est jamais remplacé."""
    chemin = racine / ro.MEMOIRE
    m = ro.lire_memoire(racine)
    faits = m.get("faits") or {}
    ajoutes = 0
    for r in resultats:
        if not r.get("valeur") or str(r["ff_id"]) in faits:
            continue
        faits[str(r["ff_id"])] = {"le": maintenant.isoformat(timespec="minutes"), "valeur": r["valeur"], "source": r["source"],
                                  "date": r["date"], "devise": r["devise"], "nom": r["nom"], **r["fiche"],
                                  "reconstitue": True, "revisee": r["revisee"], "decision": r["type"] == "Réunion BC" or None}
        ajoutes += 1
    suivi = m.get("suivi") or {}
    for r in resultats:   # suivi des réels affichés (indicateur « réels », partie 4) : chiffres seulement
        if r.get("type") == "Chiffre" and r.get("ff_id"):
            suivi[str(r["ff_id"])] = {"date": r["date"], "iso_utc": (r.get("fiche") or {}).get("iso_utc"), "devise": r["devise"], "nom": r["nom"],
                                      "evenement": (r.get("fiche") or {}).get("evenement"), "impact": r.get("impact"),
                                      "affiche": bool(r.get("valeur")) or bool((suivi.get(str(r["ff_id"])) or {}).get("affiche")),
                                      "sans_source": None if r.get("valeur") or (r["devise"], (r.get("fiche") or {}).get("ebase")) in ro.SERIES
                                      else r.get("raison")}
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps({"faits": faits, "essais": m.get("essais") or {}, "suivi": suivi}, ensure_ascii=False, indent=1), encoding="utf-8")
    bilan = {"genere_le": maintenant.isoformat(timespec="minutes"), "publications": len(resultats),
             "retrouves": sum(1 for r in resultats if r.get("valeur")), "revisees": sum(1 for r in resultats if r.get("revisee")),
             "nd": [{k: r.get(k) for k in ("date", "devise", "nom", "impact", "raison")} for r in resultats if not r.get("valeur")],
             "ajoutes": ajoutes, "detail": [{k: v for k, v in r.items() if k != "fiche"} for r in resultats]}
    (racine / BILAN).write_text(json.dumps(bilan, ensure_ascii=False, indent=1), encoding="utf-8")
    return bilan


def main() -> int:
    import yaml
    p = argparse.ArgumentParser()
    p.add_argument("--depuis", default="2026-12-03")
    p.add_argument("--jusqu-au", dest="jusqu", default=date.today().isoformat())
    a = p.parse_args()
    if not os.environ.get("FRED_API_KEY") and (RACINE / ".env").exists():
        for l in (RACINE / ".env").read_text(encoding="utf-8").splitlines():
            if l.startswith("FRED_API_KEY="):
                os.environ["FRED_API_KEY"] = l.split("=", 1)[1].strip().strip('"')
    config = yaml.safe_load((RACINE / "config.yaml").read_text(encoding="utf-8"))
    maintenant = datetime.now(timezone.utc)
    pubs = publications_git(a.depuis, a.jusqu)
    to.mettre_a_jour(RACINE, config, maintenant, forcer=True)
    brut = (to.lire(RACINE).get("devises") or {})
    res = reconstituer(pubs, config, maintenant, brut_taux=brut)
    b = enregistrer(res, RACINE, maintenant)
    print(f"{b['publications']} publications fortes et moyennes, {b['retrouves']} réels retrouvés ({b['revisees']} révisés), "
          f"{len(b['nd'])} n/d, {b['ajoutes']} ajoutés à la mémoire")
    for r in b["detail"]:
        print(f"  {r['date']} {r['devise']} {str(r['nom'])[:38]:38} cons {r.get('consensus') or '-':>7} -> {r.get('valeur') or 'n/d':>7}"
              f"{' (révisée)' if r.get('revisee') else ''}  {r.get('source') or r.get('raison')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
