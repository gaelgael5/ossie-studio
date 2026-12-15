"""Lire et remplacer les liens d'un objet (ticket 0318d40d) : la fiche, l'API et l'agent
passent par ici.

Ce qui ne s'applique **pas** : le verrou de l'objet (`type_lock_rules.refuse_locked`), quelle
qu'en soit la cause (type, fiche, extrémité d'une relation). Gael (commit 0583efa4) : « le
verrouillage ne sert qu'à empêcher de modifier l'objet, pas à empêcher de le référencer ».
Seule l'annexe est écrite, jamais le fichier de l'objet ; le reste de l'objet reste
verrouillé.

Ce qui s'applique :
- le réglage du type (`liens_permis`) : une entrée **ajoutée** d'une sorte non permise est
  refusée (`object_link_not_allowed`) ; garder ou retirer une entrée déjà posée passe
  toujours, décocher ne détruisant rien ;
- la forme de chaque entrée (même schéma que l'ancienne propriété `contrats` pour un
  contrat) ;
- une clé de fichier d'un contrat de fichiers inconnue est refusée quand la référence est
  nouvelle (ticket 9d0054a7, critère 5, déplacé ici de l'écriture de l'objet) : celle déjà
  posée reste signalée, sinon retirer un fichier d'un contrat bloquerait tout le reste.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.contract_links_migration import (
    allow_contracts,
    move_object_contracts,
)
from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.model import FLOW_CONTRACTS, is_valid_key, object_ref
from ossie_studio.cartographie.object_link_targets import described_links
from ossie_studio.cartographie.object_links import (
    CONTRACT,
    KINDS,
    SECTIONS,
    ObjectLinks,
    allowed_payload,
    links_of,
    links_problems,
    write_links_file,
)
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.slugs import is_valid_slug


def _found(space: Cartographie, type_slug: str, key: str) -> tuple[str, str]:
    """(désignation, chemin du fichier) de l'objet ; type et clé viennent de l'URL ou de
    l'agent, validés avant d'en faire un chemin. Lève `object_not_found`."""
    ref = object_ref(type_slug, key)
    if not is_valid_slug(type_slug) or not is_valid_key(key) or ref not in space.objects:
        raise CartographieError("object_not_found", status=404, key=ref)
    return ref, space.objects[ref][0]


def links_payload(root: Path, space: Cartographie, type_slug: str, key: str) -> dict[str, Any]:
    """Les liens de l'objet (chaque entrée avec `broken`) et les sortes permises par son
    type (`allowed`, une case par sorte)."""
    ref, _path = _found(space, type_slug, key)
    links = space.object_links.get(ref, ObjectLinks())
    return {
        "allowed": allowed_payload(space.allowed_links.get(type_slug, ())),
        **described_links(root, links),
    }


def file_object_links(
    root: Path, type_slug: str, key: str, cat: Catalog | None = None
) -> dict[str, Any]:
    return links_payload(root, read_cartographie(root, cat or catalog()), type_slug, key)


def _new_file_problems(
    root: Path, path: str, wanted: ObjectLinks, current: ObjectLinks
) -> list[Problem]:
    # Import tardif : l'espace Contrats lit la cartographie (clés), pas l'inverse.
    from ossie_studio.contrats.files_model import is_valid_item_key
    from ossie_studio.contrats.operations import ContractIndex, flow_refs, ref_detail

    known = {(r.contract, r.fichier) for r in flow_refs(list(current.contracts))}
    refs = [
        r
        for r in flow_refs(list(wanted.contracts))
        if r.fichier and is_valid_item_key(r.fichier) and (r.contract, r.fichier) not in known
    ]
    if not refs:
        return []
    # Les fichiers se lisent sans raw : un contrat de fichiers n'a que des versions
    # écrites dans Ossie.
    index = ContractIndex(root, None)
    return [
        Problem(path, b.code, ref_detail(b.ref), field=FLOW_CONTRACTS)
        for b in index.broken(refs)
        if b.code == "flow_file_unknown" and b.ref is not None
    ]


def file_save_object_links(
    root: Path,
    type_slug: str,
    key: str,
    wanted: Mapping[str, list[dict[str, Any]]],
    cat: Catalog | None = None,
) -> dict[str, Any]:
    """Remplace les liens de l'objet par `wanted` (une liste par sorte de `KINDS`, une
    sorte absente : vide). Rend les liens écrits, comme `file_object_links`."""
    cat = cat or catalog()
    space = read_cartographie(root, cat)
    ref, path = _found(space, type_slug, key)
    # Un flux pas encore migré : ses contrats passent d'abord dans l'annexe. Sinon la
    # migration d'après l'écriture les y remettrait, et un contrat retiré ici reviendrait.
    if move_object_contracts(root, type_slug, key):
        # Gael, 14/12/2026 : A, la migration coche contrat sur les types de flux qui en
        # portent déjà. Le dernier flux non migré du type l'est ici, la migration d'après
        # l'écriture ne le verrait plus : la case est cochée tout de suite.
        allow_contracts(root, [type_slug])
        space = read_cartographie(root, cat)
    current = space.object_links.get(ref, ObjectLinks())
    links = links_of({kind: wanted.get(kind) or [] for kind in KINDS})
    problems = links_problems(path, links)
    if problems:
        raise CartographieError("object_invalid", problems=problems)
    allowed = space.allowed_links.get(type_slug, frozenset())
    for kind in KINDS:
        added = [i for i in links.of(kind) if i not in current.of(kind)]
        if added and kind not in allowed:
            raise CartographieError(
                "object_link_not_allowed", status=403, kind=kind, slug=type_slug, key=ref
            )
    if CONTRACT in allowed:
        problems = _new_file_problems(root, path, links, current)
        if problems:
            raise CartographieError("object_invalid", problems=problems)
    write_links_file(root, type_slug, key, links)
    return file_object_links(root, type_slug, key, cat)


def wanted_from(body: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Le corps d'une requête (sections de l'annexe : `contrats`, `datasets`,
    `documentation`) → listes par sorte."""
    return {kind: list(body.get(SECTIONS[kind]) or []) for kind in KINDS}
