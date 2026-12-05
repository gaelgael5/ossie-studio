"""Un dataset renommé l'est aussi hors de son domaine (ticket docflow a35376b9,
critère 7).

Deux endroits désignent un dataset par son nom sans passer par le domaine :

- les définitions du glossaire, rubrique `datasets: [{domaine, dataset}]`
  (`definitions/links.py`) ;
- les objets de la cartographie dont une propriété est contrainte au domaine
  (`cartographie/constraints.py`, `contraintes: {prop: {domaine: <nom>}}`) : la
  valeur de la propriété est un nom de dataset.

Gael n'a pas tranché ; la valeur par défaut retenue par le ticket est de faire
suivre, impacts montrés dans la même confirmation que les liens du domaine. Ce
n'est pas un second mécanisme de suivi des liens du domaine (`manual._apply` les
tient seul) : ce sont les fichiers d'autres modules, réécrits seulement là où le
nom apparaît, dans le même enregistrement du brouillon.

Une définition ou un objet illisible est laissé tel quel : il est déjà signalé par
la validation de son module, et rien ne permet d'y lire une citation sûre.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from ossie_studio.cartographie.constraints import DOMAIN, parse_constraints, text_of
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import (
    OBJECT_SUFFIX,
    OBJECTS_DIR,
    TYPE_SUFFIX,
    TYPES_DIR,
    CartoObject,
    parse_object,
)
from ossie_studio.cartographie.referentiel_links import EXTEND_SUFFIX, read_extend_data
from ossie_studio.definitions.format import definition_files
from ossie_studio.domains.manual import Impact
from ossie_studio.referentiels.model import dump_model
from ossie_studio.roundtrip import write_document

DEFINITION = "definition"
CARTO_OBJECT = "carto_object"
FOLLOWS = "follows"


def _renamed_entries(data: dict[str, Any], domain: str, old: str, new: str) -> bool:
    """Remplace dans la rubrique `datasets` les entrées `{domaine, dataset: old}`."""
    entries = data.get("datasets")
    touched = False
    for entry in entries if isinstance(entries, list) else []:
        if (
            isinstance(entry, dict)
            and str(entry.get("domaine") or "").strip() == domain
            and str(entry.get("dataset") or "").strip() == old
        ):
            entry["dataset"] = new
            touched = True
    return touched


def file_follow_definitions(
    root: Path, domain: str, old: str, new: str, *, write: bool
) -> list[Impact]:
    """Les définitions qui citent `domain/old`, réécrites avec `new` si `write`.
    Le YAML est repris tel quel (`dump_model` sur le contenu lu) plutôt que relu en
    `Definition` : une rubrique mal formée ou inconnue n'est pas perdue au passage."""
    impacts: list[Impact] = []
    for path in definition_files(root):
        file = root / path
        try:
            data = yaml.safe_load(file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue
        if not isinstance(data, dict) or not _renamed_entries(data, domain, old, new):
            continue
        key = str(data.get("cle") or "") or path.rsplit("/", 1)[-1][: -len(".yaml")]
        impacts.append(Impact(DEFINITION, key, FOLLOWS))
        if write:
            write_document(file, data, dump_model)
    return impacts


def _constrained_properties(root: Path, domain: str) -> dict[str, list[str]]:
    """Par slug de type : ses propriétés contraintes au domaine `domain`."""
    types_dir = root / TYPES_DIR
    out: dict[str, list[str]] = {}
    for file in sorted(types_dir.glob(f"*{EXTEND_SUFFIX}")) if types_dir.is_dir() else []:
        slug = file.name[: -len(EXTEND_SUFFIX)]
        if not (types_dir / f"{slug}{TYPE_SUFFIX}").is_file():
            continue
        try:
            constraints = parse_constraints(read_extend_data(root, slug))
        except CartographieError:
            continue
        props = [c.property for c in constraints if c.kind == DOMAIN and c.target == domain]
        if props:
            out[slug] = props
    return out


def _renamed_object(obj: CartoObject, props: list[str], old: str, new: str) -> bool:
    touched = False
    for prop in props:
        # Même comparaison que la règle de contrainte (forme texte de la valeur).
        if text_of(obj.properties.get(prop)) == old:
            obj.properties[prop] = new
            touched = True
    return touched


def file_follow_constraints(
    root: Path, domain: str, old: str, new: str, *, write: bool
) -> list[Impact]:
    """Les objets de cartographie dont une propriété contrainte au domaine vaut
    `old`, réécrits avec `new` si `write` (même écriture que `space.save_object`).
    Les règles de l'objet ne sont pas revérifiées : seule la valeur suivie change,
    et elle désigne un dataset qui existe après le renommage."""
    impacts: list[Impact] = []
    for slug, props in _constrained_properties(root, domain).items():
        folder = root / OBJECTS_DIR / slug
        for file in sorted(folder.glob(f"*{OBJECT_SUFFIX}")) if folder.is_dir() else []:
            try:
                obj = parse_object(file.read_text(encoding="utf-8"))
            except (CartographieError, OSError, UnicodeDecodeError):
                continue
            if obj.type != slug or not _renamed_object(obj, props, old, new):
                continue
            impacts.append(Impact(CARTO_OBJECT, obj.ref, FOLLOWS))
            if write:
                write_document(file, obj.document(), dump_model)
    return impacts


def follow_dataset_rename(
    root: Path, domain: str, old: str, new: str, *, write: bool
) -> list[Impact]:
    """Les citations du dataset `domain/old` hors du domaine ; `write` faux : liste
    seulement (confirmation), rien n'est écrit."""
    if old == new:
        return []
    return [
        *file_follow_definitions(root, domain, old, new, write=write),
        *file_follow_constraints(root, domain, old, new, write=write),
    ]
