"""Les cibles des références posées sur les colonnes d'un contrat de fichiers (epic
5be349e8, ticket f48544d8) : savoir si une cible existe dans la vue, et proposer celles
qu'une personne peut choisir.

Une cible absente (supprimée, renommée, jamais créée) n'est jamais refusée à l'écriture ni
retirée du contrat : c'est la publication qui bloque (même principe que l'epic 80ce1589,
contrainte entre référentiels). Supprimer une cible encore référencée reste donc permis.

Chaque espace est lu une fois, au premier besoin : une vue sans référence vers la
cartographie ne la lit pas.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from functools import cached_property
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.diagram import diagram_path as model_file
from ossie_studio.cartographie.diagram import list_diagrams, parse_diagram
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.object_link_targets import DatasetIndex
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.contrats.column_metadata import (
    TARGET_DATASET,
    TARGET_DEFINITION,
    TARGET_MODEL,
    TARGET_OBJECT,
    TARGET_REFERENTIEL,
)
from ossie_studio.definitions.format import read_definitions
from ossie_studio.domains.documents import DomainError, list_domain_names, read_domain
from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import load_model
from ossie_studio.referentiels.repo import is_internal, list_referentiels, model_path
from ossie_studio.tree_guard import is_plain_file, read_plain_text

# Les capacités qui ouvrent chaque genre de cible à la lecture (règle 7 du ticket : la liste
# ne montre que ce que la personne peut lire). Les datasets sont lus avec la curation, comme
# la fiche d'un domaine.
READ_CAPABILITY = {
    TARGET_REFERENTIEL: "referentiels:read",
    TARGET_DEFINITION: "definitions:read",
    TARGET_OBJECT: "cartographie:read",
    TARGET_DATASET: "curation:read",
    TARGET_MODEL: "cartographie:read",
}
INTERNAL_REFERENTIEL_READ = "referentiels:internal_read"


class TargetIndex:
    """Les cibles existantes de la vue `root`, chaque espace lu au premier besoin."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._datasets = DatasetIndex(root)

    @cached_property
    def referentiels(self) -> set[str]:
        return set(list_referentiels(self.root))

    @cached_property
    def definitions(self) -> set[str]:
        return {d.key for d in read_definitions(self.root).definitions}

    @cached_property
    def space(self) -> Cartographie:
        return read_cartographie(self.root)

    @cached_property
    def models(self) -> set[str]:
        return set(list_diagrams(self.root))

    def exists(self, target: str, ref: str) -> bool:
        checks: dict[str, Callable[[], bool]] = {
            TARGET_REFERENTIEL: lambda: ref in self.referentiels,
            TARGET_DEFINITION: lambda: ref in self.definitions,
            TARGET_OBJECT: lambda: ref in self.space.objects,
            TARGET_DATASET: lambda: self._dataset_exists(ref),
            TARGET_MODEL: lambda: ref in self.models,
        }
        check = checks.get(target)
        return check() if check is not None else False

    def _dataset_exists(self, ref: str) -> bool:
        domain, _sep, dataset = ref.partition("/")
        return self._datasets.exists(domain, dataset)


# --- Ce que l'écran propose ---------------------------------------------------------------


def _choice(kind: str, ref: str, label: str, key: str = "") -> dict[str, str]:
    return {"kind": kind, "ref": ref, "label": label or ref, "key": key}


def _referentiel_title(root: Path, name: str) -> str:
    target = root / model_path(name)
    if not is_plain_file(root, target):
        return name
    try:
        model = load_model(read_plain_text(root, target))
    except (ReferentielError, OSError, UnicodeDecodeError):
        return name  # illisible : signalé par sa propre validation, choisi par son nom
    return str(model.get("title") or name) if isinstance(model, dict) else name


def _referentiels(root: Path, internal: bool) -> list[dict[str, str]]:
    # Un référentiel à usage interne n'est montré qu'à qui le lit (ticket 46a4c5cb) : son
    # existence même n'est pas révélée.
    return [
        _choice(TARGET_REFERENTIEL, name, _referentiel_title(root, name), name)
        for name in list_referentiels(root)
        if internal or not is_internal(root, name)
    ]


def _definitions(root: Path) -> list[dict[str, str]]:
    return [
        _choice(TARGET_DEFINITION, d.key, d.term, d.key) for d in read_definitions(root).definitions
    ]


def _datasets(root: Path) -> list[dict[str, str]]:
    out = []
    for name in list_domain_names(root):
        try:
            domain = read_domain(root, name)
        except DomainError:
            continue  # illisible : signalé par la validation des domaines
        if domain is None:
            continue
        for dataset in domain.datasets:
            ref = f"{name}/{dataset.name}"
            out.append(
                _choice(TARGET_DATASET, ref, f"{domain.label or name} · {dataset.name}", ref)
            )
    return out


def _models(root: Path) -> list[dict[str, str]]:
    out = []
    for slug in list_diagrams(root):
        name = slug
        target = root / model_file(slug)
        if is_plain_file(root, target):
            try:
                name = parse_diagram(read_plain_text(root, target)).name or slug
            except (CartographieError, OSError, UnicodeDecodeError):
                pass  # illisible : choisi par son slug, signalé par la validation des modèles
        out.append(_choice(TARGET_MODEL, slug, name, slug))
    return out


def _objects(root: Path) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Les types de la cartographie (chacun une entrée de la liste des types d'objet) et
    leurs objets, relations exclues : une colonne désigne un élément, pas un lien."""
    space = read_cartographie(root)
    cat = catalog()

    def element(archimate: str) -> bool:
        base = cat.get(archimate)
        return base is None or not base.is_relation

    types = [
        {"slug": slug, "title": t.title or slug}
        for slug, t in sorted(space.types.items())
        if element(t.archimate)
    ]
    objects = [
        _choice(TARGET_OBJECT, ref, obj.name, obj.key) | {"type": obj.type}
        for ref, (_path, obj) in sorted(space.objects.items())
        if not obj.is_relation
    ]
    return types, objects


def reference_choices(root: Path, capabilities: Iterable[str]) -> dict[str, Any]:
    """Les genres de cible que la personne peut lire, les types de la cartographie, et les
    cibles proposées (genre, désignation, libellé, clé ; `type` pour un objet)."""
    held = set(capabilities)
    readable = [kind for kind, cap in READ_CAPABILITY.items() if cap in held]
    choices: list[dict[str, str]] = []
    types: list[dict[str, str]] = []
    if TARGET_REFERENTIEL in readable:
        choices += _referentiels(root, INTERNAL_REFERENTIEL_READ in held)
    if TARGET_DEFINITION in readable:
        choices += _definitions(root)
    if TARGET_DATASET in readable:
        choices += _datasets(root)
    if TARGET_MODEL in readable:
        choices += _models(root)
    if TARGET_OBJECT in readable:
        types, objects = _objects(root)
        choices += objects
    return {"kinds": readable, "types": types, "choices": choices}
