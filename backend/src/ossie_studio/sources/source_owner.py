"""Propriétaire d'une source : un objet de la cartographie (ticket 83d5fc46, epic 672f74a7).

Gael, 17/12/2026 : « Dans le paramétrage des sources je veux ajouter le mapping avec un
objet de la carto. ce qui fait qu'a l'exposition je serais capable de remplir le owner
automatiquement. »

Mêmes règles que le propriétaire d'un contrat (`contrats/owner.py`), dont les contrôles et
les codes d'erreur sont repris tels quels : un seul objet, d'un type associable aux sources,
désigné « type/CLÉ » ; contrôlé **au choix** seulement. Un propriétaire déjà en place qui a
disparu ou dont le type a été décoché depuis est signalé par la liste des sources
(`owner_problem`), jamais effacé ni refusé : modifier le libellé d'une source ne doit pas
exiger de réparer d'abord son propriétaire (même règle que le préréglage de nommage).
"""

from __future__ import annotations

from pathlib import Path

from ossie_studio.cartographie.space import Cartographie, read_cartographie
from ossie_studio.contrats.format import ContractError
from ossie_studio.contrats.owner import resolve_owner, resolve_owner_unread
from ossie_studio.sources.manifest import ManifestError, SourceManifest, parse_manifest
from ossie_studio.sources.paths import MANIFEST_FILENAME, is_valid_source_slug, safe_source_path
from ossie_studio.sources.source_error import SourceError

# Le propriétaire en place n'est plus un objet de la cartographie, ou plus d'un type
# associable aux sources : la liste des sources le signale (critère 2 du ticket).
OWNER_UNKNOWN = "unknown"
OWNER_TYPE_NOT_ALLOWED = "type_not_allowed"


def _current_manifest(root: Path, slug: str) -> SourceManifest | None:
    """Le manifeste actuel de la source ; None sans manifeste lisible (déclaration)."""
    path = safe_source_path(root, slug) / MANIFEST_FILENAME
    try:
        return parse_manifest(path.read_text(encoding="utf-8")) if path.is_file() else None
    except (ManifestError, OSError, UnicodeDecodeError):
        return None


def _current_owner(root: Path, slug: str) -> str:
    """Le propriétaire écrit dans le manifeste actuel de la source ; vide sans manifeste
    lisible (déclaration)."""
    manifest = _current_manifest(root, slug)
    return manifest.owner if manifest is not None else ""


def source_contract_domain(root: Path, source: str) -> str:
    """Le domaine des contrats exposés depuis la source (Gael, 19/12/2026) : celui du
    manifeste, vide sans domaine ou sans source lisible. Un défaut seulement : la fenêtre
    d'exposition le présélectionne s'il est parmi les domaines connus, l'agent le prend
    quand il ne nomme pas de domaine. Un domaine sans contrat ni fichier n'est pas refusé :
    l'exposition le crée, comme un domaine saisi."""
    if not is_valid_source_slug(source):
        return ""
    try:
        manifest = _current_manifest(root, source)
    except (ValueError, OSError):  # chemin hors de `sources/` ou lien : aucun domaine
        return ""
    return manifest.contract_domain if manifest is not None else ""


def check_source_owner(root: Path, manifest: SourceManifest, *, reads_cartographie: bool) -> None:
    """Refuse un propriétaire nouvellement choisi qui n'est pas un objet existant d'un type
    associable aux sources (codes de `contrats/owner.py`, l'objet cité). Celui déjà en place,
    réécrit tel quel, n'est pas revérifié. Sans `cartographie:read`, seulement le retirer ou
    le garder (`resolve_owner_unread`) : choisir un objet dirait sinon lesquels existent.
    Lu dans la même écriture que le manifeste, sous le verrou de la vue."""
    if not manifest.owner:
        return
    current = _current_owner(root, manifest.slug)
    try:
        if not reads_cartographie:
            resolve_owner_unread(current, manifest.owner)
        elif manifest.owner != current:
            resolve_owner(read_cartographie(root), manifest.owner)
    except ContractError as exc:
        status = 403 if exc.code == "forbidden" else 400
        raise SourceError(
            exc.code, status, **({"detail": exc.detail} if exc.detail else {})
        ) from None


def owner_problem(space: Cartographie, owner: str) -> str | None:
    """Ce qui ne va plus avec le propriétaire en place : `unknown` (objet supprimé ou
    renommé), `type_not_allowed` (type décoché depuis), ou None."""
    if not owner:
        return None
    try:
        resolve_owner(space, owner)
    except ContractError as exc:
        not_allowed = exc.code == "contract_owner_type_not_allowed"
        return OWNER_TYPE_NOT_ALLOWED if not_allowed else OWNER_UNKNOWN
    return None


def valid_source_owner(root: Path, source: str) -> str:
    """Le propriétaire de la source `source` à reporter sur un contrat exposé : celui du
    manifeste s'il désigne encore un objet existant d'un type associable, sinon vide (un
    propriétaire signalé n'est ni prérempli ni posé, critère 3 du ticket). Une source
    absente ou illisible n'a pas de propriétaire."""
    if not is_valid_source_slug(source):
        return ""
    try:
        owner = _current_owner(root, source)
    except (ValueError, OSError):  # chemin hors de `sources/` ou lien : pas de propriétaire
        return ""
    if not owner:
        return ""
    return owner if owner_problem(read_cartographie(root), owner) is None else ""


def owner_for_new_contract(
    root: Path, source: str, given: str | None, *, reads_cartographie: bool
) -> str:
    """Le propriétaire d'un contrat créé à l'exposition (critère 3 du ticket) : `given` None
    (l'agent n'en dit rien) prend celui de la source ; sinon la valeur de la fenêtre,
    préremplie avec celui de la source, modifiable et vidable, contrôlée comme
    `PUT contrats/{clé}/proprietaire`. Sans lecture de la cartographie, seul le propriétaire
    de la source ou aucun : il n'est pas un choix de la personne, et l'écran ne propose
    rien d'autre. Lève ContractError (codes de `contrats/owner.py`, ou `forbidden`)."""
    source_owner = valid_source_owner(root, source)
    if given is None:
        return source_owner
    if not reads_cartographie:
        return resolve_owner_unread(source_owner, given)
    return resolve_owner(read_cartographie(root), given)


def owner_for_existing_contract(root: Path, source: str, current: str) -> str:
    """Le propriétaire à poser sur un contrat existant qui reçoit une version exposée : celui
    de la source quand le contrat n'en a pas, sinon rien (vide) — un propriétaire en place,
    même signalé, n'est jamais remplacé (critère 3 du ticket)."""
    return "" if current else valid_source_owner(root, source)
