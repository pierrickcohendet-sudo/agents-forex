"""Onglet « Leçons » (lot V16) : le cours de l'utilisateur, un fichier Markdown par leçon dans docs/lecons/.

Le contenu des leçons appartient à l'utilisateur : ce module ne le réécrit jamais, il le découpe (une fois, depuis le
carnet lecons.md) et en tire l'index docs/lecons/index.json, régénéré à chaque run pour que l'utilisateur puisse modifier
ou ajouter une leçon directement sur GitHub (sur téléphone par exemple).

Format d'un fichier :
    ---
    id: spread
    cat: Fondamental
    titre: "Le yield spread (écart de taux)"
    resume: "…"
    widget: spread
    ordre: 5
    ---
    ## Définition
    …
"""
from __future__ import annotations

import json
import re
from pathlib import Path

CATEGORIES = ["Méthode", "Fondamental", "Marchés", "Technique", "Mes leçons"]
WIDGETS = {"aucun", "taux", "reel", "spread", "courbe", "banques", "petrole", "vix", "dxy"}
ENTETE = re.compile(r"^===lecon\s+(.*)$", re.M)
ATTR = re.compile(r'(\w+)=("([^"]*)"|\S+)')


def _attributs(ligne: str) -> dict:
    return {k: (q if q is not None and v.startswith('"') else v) for k, v, q in ATTR.findall(ligne)}


def _yaml_val(v) -> str:
    if isinstance(v, int):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)   # chaîne entre guillemets doubles : valide en YAML


def front_matter(meta: dict) -> str:
    return "---\n" + "".join(f"{k}: {_yaml_val(meta[k])}\n" for k in ("id", "cat", "titre", "resume", "widget", "ordre") if k in meta) + "---\n"


def lire_front_matter(texte: str) -> tuple[dict, str]:
    """-> (métadonnées, corps Markdown). Lève ValueError si l'en-tête manque ou si un champ obligatoire est absent."""
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", texte, re.S)
    if not m:
        raise ValueError("en-tête --- … --- absent")
    meta = {}
    for ligne in m.group(1).splitlines():
        if not ligne.strip() or ligne.lstrip().startswith("#"):
            continue
        k, _, v = ligne.partition(":")
        v = v.strip()
        if v.startswith('"'):
            v = json.loads(v)
        elif re.fullmatch(r"-?\d+", v):
            v = int(v)
        meta[k.strip()] = v
    for k in ("id", "cat", "titre"):
        if not meta.get(k):
            raise ValueError(f"champ « {k} » absent")
    meta.setdefault("resume", "")
    meta.setdefault("widget", "aucun")
    return meta, m.group(2)


def decouper(source: str) -> list[dict]:
    """Carnet « ===lecon id=… cat=… titre="…" resume="…" widget=… » -> [{id, cat, titre, resume, widget, ordre, md}]."""
    blocs = ENTETE.split(source)
    sortie = []
    for i in range(1, len(blocs), 2):
        meta = _attributs(blocs[i])
        meta["ordre"] = len(sortie) + 1
        meta["md"] = blocs[i + 1].strip() + "\n"
        sortie.append(meta)
    return sortie


def ecrire_fichiers(lecons: list[dict], dossier: Path) -> list[Path]:
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    chemins = []
    for l in lecons:
        p = dossier / f"{l['id']}.md"
        p.write_text(front_matter(l) + "\n" + l["md"], encoding="utf-8")
        chemins.append(p)
    return chemins


def index(dossier: Path) -> dict:
    """Index des leçons (un fichier .md par leçon), trié par catégorie puis par ordre. Une leçon illisible est signalée
    dans « erreurs » sans casser les autres."""
    dossier = Path(dossier)
    lecons, erreurs = [], []
    for p in sorted(dossier.glob("*.md")):
        if p.name == "lecons.md":
            continue
        try:
            meta, corps = lire_front_matter(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            erreurs.append(f"{p.name} : {exc}")
            continue
        if meta["id"] != p.stem:
            erreurs.append(f"{p.name} : id « {meta['id']} » différent du nom du fichier")
        cat = meta["cat"] if meta["cat"] in CATEGORIES else "Mes leçons"
        lecons.append({"id": p.stem, "cat": cat, "titre": meta["titre"], "resume": meta.get("resume", ""),
                       "widget": meta.get("widget") if meta.get("widget") in WIDGETS else "aucun",
                       "ordre": meta.get("ordre", 999), "fichier": p.name, "mots": len(re.findall(r"\w+", corps))})
    lecons.sort(key=lambda l: (CATEGORIES.index(l["cat"]), l["ordre"], l["titre"]))
    return {"categories": CATEGORIES, "lecons": lecons, "erreurs": erreurs,
            "note": "Index généré par core/lecons.py à chaque run ; le contenu des leçons n'est jamais réécrit par un modèle."}


def ecrire_index(racine: Path) -> dict:
    dossier = Path(racine) / "docs" / "lecons"
    d = index(dossier)
    (dossier / "index.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


if __name__ == "__main__":   # découpe unique du carnet : python -m core.lecons docs/lecons/lecons.md
    import sys
    racine = Path(__file__).resolve().parents[1]
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else racine / "docs" / "lecons" / "lecons.md"
    ls = decouper(src.read_text(encoding="utf-8"))
    ecrire_fichiers(ls, racine / "docs" / "lecons")
    print(len(ls), "leçons ;", ecrire_index(racine)["erreurs"] or "index sans erreur")
