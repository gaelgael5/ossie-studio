"""Vue « Modifications » : mon brouillon regroupé par source et par nature.

Ticket docflow aad1d3c6. Gael, 23/11/2026 : « une vue qui liste les
modifications est importante, mais plutôt à côté des infos de publication ».
Le brouillon EST l'écart entre ma vue et la branche publiée (après publication
il ne garde que ce qui diffère encore) : la vue le range au lieu d'aligner des
chemins de fichiers. S'y ajoutent les assets orphelins (objet raw absent de ma
vue), qu'ils soient dans mon brouillon ou déjà publiés : sans cela, une
disparition publiée ne se verrait nulle part, l'explorateur n'ayant plus de
vignette à montrer.

Raw n'est plus une modification du brouillon (epic « Raw hors du dépôt de travail »,
ticket 1e5b3664) : la collecte n'écrit plus que la base, et ce qui a changé à la
dernière collecte se voit dans l'Explorateur. Le bloc ne montre donc plus d'objets raw
(il reste manifestes, assets et autres fichiers des sources) ; la suppression d'un
`sources/<slug>/raw/` resté d'un dépôt d'avant l'epic (avis « Retirer » de la page
Publier) s'y résume en un nombre de fichiers par source (`raw_removed`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ossie_studio.parsers.conventions import is_schema_name
from ossie_studio.sources.asset_files import asset_name_of, is_extend_name
from ossie_studio.sources.collect_core import RAW_DIR
from ossie_studio.sources.explorer import list_source_slugs
from ossie_studio.sources.explorer_graph import ReferenceGraph
from ossie_studio.sources.paths import ASSETS_DIR, SOURCES_DIR, is_raw_path, plain_assets_dir
from ossie_studio.tree_guard import is_plain_file


@dataclass(frozen=True)
class ChangedObject:
    file: str
    title: str
    state: str  # created | modified | deleted
    folder: str | None  # dossier dans l'explorateur (mode par défaut) ; None : plus d'objet
    # Fichier du brouillon que la fenêtre de fusion ouvre (ticket 173c6ed6) : le
    # schéma, ou le `.extend.yaml` d'un asset ; None : hors du brouillon (orphelin).
    path: str | None = None


@dataclass(frozen=True)
class ChangedFile:
    path: str
    state: str


@dataclass
class SourceChanges:
    slug: str
    label: str
    assets: list[ChangedObject] = field(default_factory=list)
    orphans: list[ChangedObject] = field(default_factory=list)
    other: list[ChangedFile] = field(default_factory=list)
    # Fichiers de `raw/` (resté d'un dépôt d'avant l'epic) dont le brouillon porte la
    # suppression : un nombre, pas des objets.
    raw_removed: int = 0


def asset_names(workdir: Path) -> dict[str, set[str]]:
    """Fichiers d'assets de chaque source, dans la copie lue (ma vue)."""
    out: dict[str, set[str]] = {}
    for slug in list_source_slugs(workdir):
        # Ticket aa40657e (règle de `tree_guard`) : un `assets/` atteint à travers un lien
        # symbolique, ou un fichier lié, n'est pas un asset de la vue (il deviendrait un
        # « orphelin ») ; `plain_assets_dir` refuse aussi un slug hors règle.
        directory = plain_assets_dir(workdir, slug)
        if directory is not None and directory.is_dir():
            out[slug] = {
                p.name
                for p in directory.iterdir()
                if is_schema_name(p.name) and is_plain_file(workdir, p)
            }
    return out


def is_collected_raw(path: str) -> bool:
    """Objet raw d'une source (`sources/<slug>/raw/<schéma>`) : produit par la
    collecte, sa fusion se consulte sans se modifier (Gael, 28/11, ticket
    173c6ed6 : « sur la partie source il faut ouvrir la fusion mais elle est en
    read only »). Depuis la bascule (ticket 1e5b3664), un tel fichier dans un brouillon
    ne peut être que du raw resté d'un dépôt d'avant l'epic : toujours en lecture
    seule."""
    parts = path.split("/", 2)
    return (
        len(parts) == 3 and parts[0] == SOURCES_DIR and _direct_child(parts[2], RAW_DIR) is not None
    )


def _direct_child(rest: str, directory: str) -> str | None:
    """Nom du fichier de schéma directement sous `directory/` dans `rest`, sinon None."""
    prefix = f"{directory}/"
    if not rest.startswith(prefix):
        return None
    name = rest[len(prefix) :]
    return name if is_schema_name(name) else None


def _extend_child(rest: str) -> str | None:
    """Nom du schéma d'asset dont `rest` est le `.extend.yaml`, sinon None."""
    prefix = f"{ASSETS_DIR}/"
    if not rest.startswith(prefix):
        return None
    name = rest[len(prefix) :]
    return asset_name_of(name) if is_extend_name(name) else None


def group_changes(
    objects: list[tuple[str, str]],
    graph: ReferenceGraph,
    labels: dict[str, str],
    assets: dict[str, set[str]],
) -> tuple[list[SourceChanges], list[ChangedFile]]:
    """(changements par source, fichiers hors des sources). `objects` : (chemin,
    état) des objets du brouillon ; `assets` : fichiers d'assets de ma vue."""
    by_source: dict[str, SourceChanges] = {}

    def source(slug: str) -> SourceChanges:
        if slug not in by_source:
            by_source[slug] = SourceChanges(slug=slug, label=labels.get(slug) or slug)
        return by_source[slug]

    def changed(slug: str, name: str, state: str, path: str) -> ChangedObject:
        target = graph.target((slug, name)) if state != "deleted" else None
        return ChangedObject(
            file=name,
            title=target["title"] if target else name,
            state=state,
            folder=target["folder"] if target else None,
            path=path,
        )

    outside: list[ChangedFile] = []
    # Un asset et son `.extend.yaml` font une seule ligne ; la fusion ouvre le
    # schéma de l'asset s'il est dans le brouillon, sinon son `.extend.yaml`.
    asset_rows: dict[tuple[str, str], ChangedObject] = {}
    for path, state in objects:
        parts = path.split("/", 2)
        if len(parts) < 3 or parts[0] != SOURCES_DIR:
            outside.append(ChangedFile(path=path, state=state))
            continue
        slug, rest = parts[1], parts[2]
        if is_raw_path(path) and state == "deleted":
            # Retrait de raw resté dans le dépôt : compté, pas listé objet par objet.
            source(slug).raw_removed += 1
        elif (name := _direct_child(rest, ASSETS_DIR)) is not None:
            asset_rows[(slug, name)] = changed(slug, name, state, path)
        elif (name := _extend_child(rest)) is not None:
            # Le travail humain d'un asset (`.extend.yaml`, ticket 7a284e55) est
            # une modification de cet asset, pas un fichier à part.
            asset_rows.setdefault((slug, name), changed(slug, name, "modified", path))
        else:
            source(slug).other.append(ChangedFile(path=path, state=state))
    for (slug, _name), row in sorted(asset_rows.items()):
        source(slug).assets.append(row)
    for slug, names in sorted(assets.items()):
        for name in sorted(names):
            if graph.located((slug, name)) is None:
                source(slug).orphans.append(
                    ChangedObject(file=name, title=name, state="orphan", folder=None)
                )
    return [by_source[s] for s in sorted(by_source)], outside
