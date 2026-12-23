"""Liens d'un objet de la cartographie vers un contrat, un dataset ou une page de l'espace
Documentation (epic 59fd0084, ticket 0318d40d).

Gael, 14/12/2026 : « Je suis dans un flux. Je voudrais accrocher un contrat. Et je voudrais
que ce soit possible même si l'objet est verrouillé. » Sa règle (commit 0583efa4) : « le
verrouillage ne sert qu'à empêcher de modifier l'objet, pas à empêcher de le référencer ».

Décisions :
- **rangés hors du fichier de l'objet**, dans un fichier annexe par objet. Le verrou ne porte
  que sur le fichier de l'objet, et un import qui réécrit l'objet ne touche pas à l'annexe :
  les liens survivent aux deux. C'est la forme des BPMN, DMN et séquences rattachés, dont le
  lien est rangé côté document ;
- **aucune sorte permise par défaut** (Gael : « c'est le paramétrage qui le donne ») : la
  section `liens_permis` du `.extend.yaml` du type ouvre chaque sorte ;
- une sorte décochée **ne détruit rien** : ses liens restent lus, affichés et retirables ;
  seul un ajout est refusé.

Emplacement : `cartographie/liens/<type>/<clé en minuscules>.yaml`, le chemin de l'objet
(`object_path`) avec `liens` à la place de `objets`. Un dossier à part plutôt qu'un fichier
voisin de l'objet : les lecteurs des objets parcourent `cartographie/objets/` et y prennent
tout `.yaml` pour un objet (`read_cartographie` signalerait l'annexe comme objet mal rangé).

Format (`version: 1`), chaque section facultative, le fichier supprimé quand il n'en reste
aucune :

    version: 1
    contrats:            # même forme que l'ancienne propriété `contrats` des flux
      - contrat: CTR-COMMANDES
        operation: POST /commandes      # ou `fichier` pour un contrat de fichiers
        schema: commande                # facultatif, sous une opération
        version: v2                     # facultatif, sous un schéma
    datasets:
      - domaine: ventes
        dataset: commandes
    documentation:
      - document: architecture/guide    # identité d'une page de l'espace Documentation

L'ordre de chaque liste est celui de la personne, et il est gardé.
"""

from __future__ import annotations

import posixpath
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.model import (
    CARTO_DIR,
    FLOW_ARCHIMATE,
    FLOW_CONTRACTS,
    OBJECT_SUFFIX,
    flow_contracts_schema,
)
from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.referentiels.model import dump_model
from ossie_studio.roundtrip import write_document
from ossie_studio.tree_guard import check_write_target

LINKS_DIR = f"{CARTO_DIR}/liens"
LINKS_VERSION = 1
VERSION_KEY = "version"

# Les sortes de lien, telles que le réglage du type et l'API les nomment.
CONTRACT = "contrat"
DATASET = "dataset"
DOCUMENT = "documentation"
KINDS = (CONTRACT, DATASET, DOCUMENT)
# La section de l'annexe qui range chaque sorte.
SECTIONS = {CONTRACT: FLOW_CONTRACTS, DATASET: "datasets", DOCUMENT: "documentation"}

# La section du `.extend.yaml` d'un type : les sortes permises, une liste.
ALLOWED_KEY = "liens_permis"

DATASET_DOMAIN = "domaine"
DATASET_NAME = "dataset"
DOCUMENT_ID = "document"

# Bien au-delà d'un usage réel : borne une requête mal formée.
MAX_LINKS = 500


def _item_schemas() -> dict[str, dict[str, Any]]:
    return {
        # La forme de l'ancienne propriété `contrats` des flux, reprise telle quelle : les
        # liens migrés se relisent sans conversion.
        CONTRACT: flow_contracts_schema()["items"],
        DATASET: {
            "type": "object",
            "properties": {
                DATASET_DOMAIN: {"type": "string", "minLength": 1},
                DATASET_NAME: {"type": "string", "minLength": 1},
            },
            "required": [DATASET_DOMAIN, DATASET_NAME],
            "additionalProperties": False,
        },
        DOCUMENT: {
            "type": "object",
            "properties": {DOCUMENT_ID: {"type": "string", "minLength": 1}},
            "required": [DOCUMENT_ID],
            "additionalProperties": False,
        },
    }


_VALIDATORS = {kind: Draft202012Validator(schema) for kind, schema in _item_schemas().items()}


def links_path(type_slug: str, key: str) -> str:
    """Le chemin de l'annexe d'un objet, déduit du type et de la clé (jamais choisi)."""
    return f"{LINKS_DIR}/{type_slug}/{key.lower()}{OBJECT_SUFFIX}"


def links_location(path: str) -> tuple[str, str] | None:
    """(type, nom de fichier sans extension) d'un chemin d'annexe ; None ailleurs."""
    rel = path.removeprefix(f"{LINKS_DIR}/")
    parts = rel.split("/")
    if rel == path or len(parts) != 2 or not parts[1].endswith(OBJECT_SUFFIX):
        return None
    return parts[0], posixpath.splitext(parts[1])[0]


# --- Réglage du type ------------------------------------------------------------------------


def parse_allowed(data: Mapping[str, Any]) -> frozenset[str]:
    """La section `liens_permis` (déjà lue) ; absente : aucune sorte permise."""
    raw = data.get(ALLOWED_KEY)
    if raw is None:
        return frozenset()
    if not isinstance(raw, list) or any(k not in KINDS for k in raw):
        raise CartographieError(
            "type_extend_unreadable", detail=f"{ALLOWED_KEY} : une liste parmi {', '.join(KINDS)}"
        )
    return frozenset(raw)


def allowed_section(kinds: Iterable[str]) -> list[str] | None:
    """Ce qui s'écrit dans le fichier, dans l'ordre de `KINDS` ; rien : la section part."""
    wanted = set(kinds)
    return [k for k in KINDS if k in wanted] or None


def allowed_list(data: Mapping[str, Any]) -> list[str]:
    """Les sortes permises que le fichier d'extension écrit, dans l'ordre de `KINDS` ;
    section absente ou illisible : aucune (ticket 8349628a, lecture par le MCP)."""
    try:
        allowed = parse_allowed(data)
    except CartographieError:
        return []
    return [k for k in KINDS if k in allowed]


def allowed_payload(kinds: Iterable[str]) -> dict[str, bool]:
    wanted = set(kinds)
    return {k: k in wanted for k in KINDS}


# --- L'annexe -------------------------------------------------------------------------------


@dataclass(frozen=True)
class ObjectLinks:
    """Les liens d'un objet, par sorte, dans l'ordre écrit."""

    contracts: tuple[dict[str, Any], ...] = ()
    datasets: tuple[dict[str, Any], ...] = ()
    documents: tuple[dict[str, Any], ...] = ()

    def of(self, kind: str) -> tuple[dict[str, Any], ...]:
        return {CONTRACT: self.contracts, DATASET: self.datasets, DOCUMENT: self.documents}[kind]

    def __bool__(self) -> bool:
        return bool(self.contracts or self.datasets or self.documents)

    def document(self) -> dict[str, Any]:
        out: dict[str, Any] = {VERSION_KEY: LINKS_VERSION}
        for kind in KINDS:
            items = self.of(kind)
            if items:
                out[SECTIONS[kind]] = [dict(i) for i in items]
        return out

    def payload(self) -> dict[str, list[dict[str, Any]]]:
        return {SECTIONS[kind]: [dict(i) for i in self.of(kind)] for kind in KINDS}


def links_of(by_kind: Mapping[str, Iterable[Mapping[str, Any]]]) -> ObjectLinks:
    """Des listes par sorte (clés de `KINDS`) → ObjectLinks, doublons retirés."""

    def items(kind: str) -> tuple[dict[str, Any], ...]:
        return merged(by_kind.get(kind) or ())

    return ObjectLinks(items(CONTRACT), items(DATASET), items(DOCUMENT))


def merged(*lists: Iterable[Mapping[str, Any]]) -> tuple[dict[str, Any], ...]:
    """Les entrées de `lists` bout à bout, dans l'ordre, chaque entrée une seule fois."""
    out: list[dict[str, Any]] = []
    for items in lists:
        for item in items:
            plain = dict(item)
            if plain not in out:
                out.append(plain)
    return tuple(out)


def parse_links(text: str) -> ObjectLinks:
    """Lit une annexe. Les entrées qui ne sont pas des dictionnaires sont écartées (rien à
    y lire) ; les autres sont gardées telles quelles, même mal formées, pour être signalées
    (`links_problems`) plutôt que perdues. Lève CartographieError « object_links_unreadable »."""
    try:
        data = load_schema(text)
    except SchemaReadError as exc:
        raise CartographieError("object_links_unreadable", detail=str(exc)) from None
    if data is None:
        return ObjectLinks()
    if not isinstance(data, dict):
        raise CartographieError("object_links_unreadable", detail="not a mapping")
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for kind in KINDS:
        section = data.get(SECTIONS[kind])
        if section is None:
            continue
        if not isinstance(section, list):
            raise CartographieError(
                "object_links_unreadable", detail=f"{SECTIONS[kind]} : une liste"
            )
        by_kind[kind] = [i for i in section if isinstance(i, dict)]
    return links_of(by_kind)


def links_problems(path: str, links: ObjectLinks) -> list[Problem]:
    """Les entrées mal formées, une par entrée (`field` : `<section>/<rang>`)."""
    out: list[Problem] = []
    for kind in KINDS:
        for rank, item in enumerate(links.of(kind)):
            errors = sorted(_VALIDATORS[kind].iter_errors(item), key=lambda e: e.message)
            if errors:
                where = f"{SECTIONS[kind]}/{rank}"
                out.append(Problem(path, "object_link_invalid", errors[0].message, field=where))
    return out


def read_links_file(root: Path, type_slug: str, key: str) -> ObjectLinks:
    """L'annexe d'un objet telle qu'écrite (absente : aucun lien)."""
    file = root / links_path(type_slug, key)
    if not file.is_file():
        return ObjectLinks()
    try:
        text = file.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise CartographieError("object_links_unreadable", detail=str(exc)) from None
    return parse_links(text)


def write_links_file(root: Path, type_slug: str, key: str, links: ObjectLinks) -> None:
    """Écrit l'annexe ; sans lien, elle est supprimée (pas de fichier vide qui traîne)."""
    target = root / links_path(type_slug, key)
    if links:
        write_document(target, links.document(), dump_model)
        return
    if target.is_file():
        check_write_target(target)
        target.unlink()


def delete_links_file(root: Path, type_slug: str, key: str) -> None:
    """Avec l'objet supprimé partent ses liens : un objet recréé sous la même clé
    hériterait sinon de liens posés sur un autre."""
    write_links_file(root, type_slug, key, ObjectLinks())


# --- L'ancienne place des contrats d'un flux ------------------------------------------------


def legacy_contracts(properties: Mapping[str, Any], archimate: str | None) -> list[Any] | None:
    """Les contrats encore rangés dans `proprietes.contrats` d'un flux (avant migration,
    `contract_links_migration`) ; None si l'objet n'en porte pas. Seul un type fondé sur
    ArchiMate `Flow` est concerné : un autre type peut avoir sa propre propriété `contrats`."""
    if archimate != FLOW_ARCHIMATE:
        return None
    value = properties.get(FLOW_CONTRACTS)
    return value if isinstance(value, list) and value else None


def with_legacy_contracts(links: ObjectLinks, legacy: Iterable[Any] | None) -> ObjectLinks:
    """Les liens effectifs : ceux de l'annexe, puis les contrats restés à l'ancienne place
    (une vue publiée que rien n'a encore migrée), sans doublon. L'annexe d'abord : après
    une fusion Git qui garde les deux places, ce qui a été écrit par la nouvelle route
    garde son ordre."""
    old = [i for i in legacy or () if isinstance(i, dict)]
    if not old:
        return links
    return ObjectLinks(merged(links.contracts, old), links.datasets, links.documents)


@dataclass
class LinksIndex:
    """Les liens effectifs de tous les objets d'une vue, par `type/CLÉ`, et les problèmes
    des annexes (illisibles, orphelines, entrées mal formées)."""

    links: dict[str, ObjectLinks] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)
    # Les types dont un objet porte encore des contrats à l'ancienne place.
    legacy_types: set[str] = field(default_factory=set)
