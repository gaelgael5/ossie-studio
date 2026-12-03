"""Exclure un répertoire retire tout de suite ses objets raw, en base et du brouillon.

Ticket docflow 64e7b42f. Gael, 23/11/2026 : les objets des répertoires exclus
« devraient être déduits » des modifications de mon brouillon, sans attendre la
collecte suivante — le brouillon est exactement l'écart avec la branche publiée
(ticket aad1d3c6). Réinclure ne restaure rien : « la collecte suivante » les
rajoute, on ne reconstruit pas un schéma sans relire le code.

Raw vit en base, par espace (ticket 8e38a05e) : l'exclusion les retire aussi de la base,
tout de suite (même logique que la suppression d'une source, décision de Gael du
03/12/2026). Une seule règle, `prune_excluded`, sur l'état raw d'une source
(chemin relatif à `raw/` → contenu) : appliquée à `raw/` du brouillon, où la collecte
recopie encore raw jusqu'à la bascule (ticket 1e5b3664), et à la base.

La correspondance fichier d'origine → fichiers raw est lue dans les manifestes
techniques de `raw/` ; la règle d'exclusion est celle de la collecte
(`is_excluded`), pour que l'écran et la collecte suivante disent la même chose.
"""

from __future__ import annotations

import fnmatch
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import asyncpg
import yaml

from ossie_studio.parsers.contract_copies import (
    CONTRACTS_DIR,
    COPY_KINDS,
    CopyKind,
    dump_contracts_index,
    parse_contracts_index,
)
from ossie_studio.parsers.markdown import DOCS_DIR, DOCS_INDEX, dump_docs_index, parse_docs_index
from ossie_studio.sources.collect import is_excluded
from ossie_studio.sources.collect_core import (
    RAW_DIR,
    dump_tech_manifest,
    parse_tech_manifest,
)
from ossie_studio.sources.paths import safe_source_path
from ossie_studio.sources.raw_store import db_load_raw_files, db_prune_raw

_TECH_MANIFESTS = "manifest*.yaml"


@dataclass
class Pruned:
    """Ce que l'exclusion retire de l'état raw d'une source (chemins relatifs à
    `raw/`) et les index qu'elle réécrit (chemin → nouveau contenu)."""

    removed: list[str] = field(default_factory=list)
    rewritten: dict[str, str] = field(default_factory=dict)


def prune_excluded(files: Mapping[str, str], exclusions: list[str]) -> Pruned:
    """Ce qui ne vient que de fichiers exclus dans l'état raw `files` : schémas, leurs
    entrées de manifeste technique, documents Markdown et leur entrée d'index, copies
    de contrats et leur entrée d'index. Un schéma alimenté aussi par un fichier non
    exclu (classe partielle) reste. Seuls les index sont lus. Pure ; idempotente (un
    état déjà élagué ne donne rien)."""
    out = Pruned()
    excluded_dests: set[str] = set()
    kept_dests: set[str] = set()
    manifests = sorted(p for p in files if "/" not in p and fnmatch.fnmatchcase(p, _TECH_MANIFESTS))
    for index in manifests:
        try:
            tech = parse_tech_manifest(files[index])
        except (yaml.YAMLError, KeyError, TypeError, AttributeError):
            continue  # illisible : la collecte suivante le réécrira
        dropped = [src for src in tech.entries if is_excluded(src, exclusions)]
        for src, entry in tech.entries.items():
            (excluded_dests if src in dropped else kept_dests).update(entry.destinations)
        if dropped:
            for src in dropped:
                del tech.entries[src]
            out.rewritten[index] = dump_tech_manifest(tech)
    out.removed.extend(d for d in sorted(excluded_dests - kept_dests) if d in files)
    _prune_docs(files, exclusions, out)
    for kind in COPY_KINDS.values():
        _prune_contracts(files, exclusions, kind, out)
    for path in out.removed:
        out.rewritten.pop(path, None)
    return out


def _prune_docs(files: Mapping[str, str], exclusions: list[str], out: Pruned) -> None:
    if DOCS_INDEX not in files:
        return
    try:
        entries = parse_docs_index(files[DOCS_INDEX])
    except yaml.YAMLError:
        return
    dropped = [path for path in entries if is_excluded(path, exclusions)]
    for path in dropped:
        del entries[path]
        if f"{DOCS_DIR}/{path}" in files:
            out.removed.append(f"{DOCS_DIR}/{path}")
    if dropped:
        out.rewritten[DOCS_INDEX] = dump_docs_index(entries)


def _prune_contracts(
    files: Mapping[str, str], exclusions: list[str], kind: CopyKind, out: Pruned
) -> None:
    """Copies intégrales des contrats exclus (ticket e79d008f ; tous les formats
    depuis c6725ef9), d'après le contrat d'origine porté par l'index du format."""
    if kind.index not in files:
        return
    entries = parse_contracts_index(files[kind.index], kind.format)
    dropped = [path for path, e in entries.items() if is_excluded(e.source, exclusions)]
    for path in dropped:
        del entries[path]
        if f"{CONTRACTS_DIR}/{path}" in files:
            out.removed.append(f"{CONTRACTS_DIR}/{path}")
    if dropped:
        out.rewritten[kind.index] = dump_contracts_index(entries)


class _RawDir(Mapping[str, str]):
    """`raw/` d'une source sur disque, vu comme l'état raw (chemin → contenu) ; un
    contenu n'est lu qu'à la demande (seuls les index le sont)."""

    def __init__(self, raw_dir: Path) -> None:
        self._dir = raw_dir
        self._paths = sorted(
            p.relative_to(raw_dir).as_posix() for p in raw_dir.rglob("*") if p.is_file()
        )
        self._known = set(self._paths)

    def __getitem__(self, path: str) -> str:
        if path not in self._known:
            raise KeyError(path)
        try:
            return (self._dir / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return ""  # illisible : traité comme un index vide

    def __iter__(self) -> Iterator[str]:
        return iter(self._paths)

    def __len__(self) -> int:
        return len(self._paths)

    def __contains__(self, path: object) -> bool:
        return path in self._known


def prune_excluded_raw(workdir: Path, slug: str, exclusions: list[str]) -> list[str]:
    """Applique `prune_excluded` à `raw/` du brouillon (fichiers retirés, index
    réécrits). Rend les chemins retirés (relatifs à `raw/`). Idempotent."""
    raw_dir = safe_source_path(workdir, slug) / RAW_DIR
    if not raw_dir.is_dir():
        return []
    pruned = prune_excluded(_RawDir(raw_dir), exclusions)
    for path in pruned.removed:
        (raw_dir / path).unlink(missing_ok=True)
    for path, content in pruned.rewritten.items():
        (raw_dir / path).write_text(content, encoding="utf-8")
    return pruned.removed


async def db_prune_excluded_raw(
    conn: asyncpg.Connection, space_id: uuid.UUID, slug: str, exclusions: list[str]
) -> list[str]:
    """Applique `prune_excluded` au raw de la source en base (raw de l'espace) : les
    objets exclus en sortent tout de suite, la collecte suivante n'a plus rien à
    retirer. Rend les chemins retirés (relatifs à `raw/`). Idempotent."""
    files = await db_load_raw_files(conn, space_id, slug)
    if not files:
        return []
    pruned = prune_excluded(files, exclusions)
    if pruned.removed or pruned.rewritten:
        await db_prune_raw(conn, space_id, slug, rewritten=pruned.rewritten, removed=pruned.removed)
    return pruned.removed
