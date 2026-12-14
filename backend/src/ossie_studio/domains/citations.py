"""Un dataset renommé l'est aussi hors de son domaine (ticket docflow a35376b9,
critère 7).

Deux endroits désignent un dataset par son nom sans passer par le domaine :

- les définitions du glossaire, rubrique `datasets: [{domaine, dataset}]`
  (`definitions/links.py`) ;
- les objets de la cartographie dont une propriété est contrainte au domaine
  (`cartographie/constraints.py`, `contraintes: {prop: {domaine: <nom>}}`) : la
  valeur de la propriété est un nom de dataset ;
- les liens d'un objet vers un dataset (ticket 0318d40d), rangés dans l'annexe de
  l'objet (`cartographie/object_link_uses.py`) : ils suivent même sur un objet
  verrouillé, puisque le fichier de l'objet n'est pas touché.

Gael n'a pas tranché ; la valeur par défaut retenue par le ticket est de faire
suivre, impacts montrés dans la même confirmation que les liens du domaine. Ce
n'est pas un second mécanisme de suivi des liens du domaine (`manual._apply` les
tient seul) : ce sont les fichiers d'autres modules, réécrits seulement là où le
nom apparaît, dans le même enregistrement du brouillon.

Ce module trouve les citations (`file_find_citations`) puis les réécrit
(`file_write_citations`) ; qui a le droit de les réécrire et ce qui bloque est décidé
à part (`citation_rights`), avant toute écriture.

Une définition ou un objet illisible est laissé tel quel : il est déjà signalé par
la validation de son module, et rien ne permet d'y lire une citation sûre.
"""

from __future__ import annotations

from dataclasses import dataclass, field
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
from ossie_studio.cartographie.object_link_uses import (
    CitingLinks,
    file_links_citing_dataset,
    file_write_citing_links,
)
from ossie_studio.cartographie.referentiel_links import EXTEND_SUFFIX, read_extend_data
from ossie_studio.cartographie.space import save_object
from ossie_studio.cartographie.type_lock_rules import locked_object
from ossie_studio.definitions.format import definition_files
from ossie_studio.referentiels.model import dump_model
from ossie_studio.roundtrip import write_document


@dataclass(frozen=True)
class CitingDefinition:
    """Une définition qui cite le dataset : sa clé, son fichier et son contenu déjà
    réécrit en mémoire avec le nouveau nom."""

    key: str
    file: Path
    data: dict[str, Any]


@dataclass(frozen=True)
class CitingObject:
    """Un objet de cartographie qui cite le dataset, déjà réécrit en mémoire.
    `locked` : objet importé que son type verrouille (ticket 77515264) ; il ne se
    modifie que par son import, le renommage ne doit pas le réécrire."""

    obj: CartoObject
    locked: bool


@dataclass(frozen=True)
class Citations:
    definitions: list[CitingDefinition] = field(default_factory=list)
    objects: list[CitingObject] = field(default_factory=list)
    links: list[CitingLinks] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.definitions or self.objects or self.links)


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


def file_citing_definitions(root: Path, domain: str, old: str, new: str) -> list[CitingDefinition]:
    """Les définitions qui citent `domain/old`, réécrites en mémoire avec `new`. Le
    YAML est repris tel quel (`dump_model` sur le contenu lu) plutôt que relu en
    `Definition` : une rubrique mal formée ou inconnue n'est pas perdue au passage."""
    found: list[CitingDefinition] = []
    for path in definition_files(root):
        file = root / path
        try:
            data = yaml.safe_load(file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue
        if not isinstance(data, dict) or not _renamed_entries(data, domain, old, new):
            continue
        key = str(data.get("cle") or "") or path.rsplit("/", 1)[-1][: -len(".yaml")]
        found.append(CitingDefinition(key, file, data))
    return found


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


def file_citing_objects(root: Path, domain: str, old: str, new: str) -> list[CitingObject]:
    """Les objets de cartographie dont une propriété contrainte au domaine vaut
    `old`, réécrits en mémoire avec `new`, chacun avec son verrou d'objet importé."""
    found: list[CitingObject] = []
    for slug, props in _constrained_properties(root, domain).items():
        folder = root / OBJECTS_DIR / slug
        for file in sorted(folder.glob(f"*{OBJECT_SUFFIX}")) if folder.is_dir() else []:
            try:
                obj = parse_object(file.read_text(encoding="utf-8"))
            except (CartographieError, OSError, UnicodeDecodeError):
                continue
            if obj.type != slug or not _renamed_object(obj, props, old, new):
                continue
            found.append(CitingObject(obj, locked_object(root, slug, obj.key)))
    return found


def file_find_citations(root: Path, domain: str, old: str, new: str) -> Citations:
    """Les citations du dataset `domain/old` hors du domaine ; rien n'est écrit."""
    if old == new:
        return Citations()
    return Citations(
        file_citing_definitions(root, domain, old, new),
        file_citing_objects(root, domain, old, new),
        file_links_citing_dataset(root, domain, old, new),
    )


def file_write_citations(root: Path, citations: Citations) -> None:
    """Réécrit les citations trouvées, une fois le domaine écrit (la contrainte de
    domaine d'un objet vérifie que le nouveau nom y existe).

    Un objet de cartographie passe par `save_object`, le chemin de la fiche objet :
    mêmes règles (champs calculés, référentiels liés, contraintes) plutôt qu'une
    écriture directe qui les contournerait (décision de Gael, 05/12/2026). Un refus
    remonte (`CartographieError`) et annule tout l'enregistrement : la vue n'est pas
    rangée dans le brouillon. Les verrous sont vérifiés avant, par l'appelant
    (`citation_rights.check_citations`) : un objet verrouillé n'arrive pas ici."""
    for definition in citations.definitions:
        write_document(definition.file, definition.data, dump_model)
    for citing in citations.objects:
        if citing.locked:
            # Garde de dernier recours : l'appelant doit avoir refusé le renommage.
            raise CartographieError("object_locked", status=403, key=citing.obj.ref)
        save_object(root, citing.obj, create=False)
    file_write_citing_links(root, citations.links)
