"""Blocs Mermaid d'un fichier Markdown : un diagramme par bloc (ticket 945275bd).

Le parseur `mermaid` lit les blocs ` ```mermaid ` des `.md` / `.markdown` **du dépôt**
(jamais la copie du parseur `markdown`) et en fait des diagrammes raw,
`raw/diagrams/<fichier>/<rang>.mmd`. Le parseur `markdown` recopie toujours le document
sans changement.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from ossie_studio.models import GitSpace
from ossie_studio.parsers import mermaid
from ossie_studio.parsers.diagrams import (
    CAUSE_SYNTAX,
    CAUSE_UNCLOSED,
    analyze_copy,
)
from ossie_studio.parsers.mermaid import (
    MERMAID_PARSER_VERSION,
    MermaidParser,
    markdown_blocks,
    read_markdown,
)
from ossie_studio.parsers.registry import conflicting_glob
from ossie_studio.sources.collect import SourceCollector
from ossie_studio.sources.explorer import collect_source_entries
from tests.test_collect_service import (
    _base_branch,
    _make_bare_with,
    _nothing_written,
    _push,
    _raw,
    setup,
)

__all__ = ["setup"]  # fixture importée : pytest la trouve dans ce module

_CLASSES = """classDiagram
  class Commande {
    +String numero
  }
  Commande --> Client
"""
_ER = """erDiagram
  CLIENT ||--o{ COMMANDE : passe
"""
_SEQUENCE = """sequenceDiagram
  participant C as Client
  C->>API: commande
"""
_ARCHI = f"""# Architecture

Les classes :

```mermaid
{_CLASSES}```

Et les données :

```mermaid
{_ER}```
"""


def _diagrams(path: str, text: str) -> list[tuple[int, str, str | None]]:
    """(ligne, genre, cause d'erreur) de chaque diagramme copié."""
    return [
        (d.line, d.kind, d.error[0] if d.error else None)
        for d in read_markdown(path, text)
        if d.copied
    ]


# --- lecture des blocs ---------------------------------------------------------------


def test_deux_blocs_deux_diagrammes() -> None:
    diagrams = read_markdown("docs/archi.md", _ARCHI)
    assert [(d.kind, d.elements) for d in diagrams] == [
        ("class", ("Commande", "Client")),
        ("er", ("CLIENT", "COMMANDE")),
    ]
    # Le texte du diagramme est celui du bloc, sans les clôtures.
    assert diagrams[0].text == _CLASSES
    assert diagrams[0].line == 6  # première ligne du diagramme dans le fichier


def test_markdown_sans_bloc_mermaid() -> None:
    text = "# Titre\n\n```python\nprint('mermaid')\n```\n"
    assert read_markdown("README.md", text) == []
    assert not mermaid.sniff("README.md", text.encode())
    assert not mermaid.sniff("README.md", b"# rien\n")


def test_variantes_reconnues() -> None:
    text = (
        "~~~mermaid\n" + _SEQUENCE + "~~~\n\n"
        "- un point de liste\n"
        "  ```mermaid\n" + "".join(f"  {line}\n" for line in _ER.splitlines()) + "  ```\n\n"
        "``` Mermaid\n" + _CLASSES + "```\n\n"
        "````\n```mermaid\nflowchart LR\n  X --> Y\n```\n````\n"
    )
    found = read_markdown("docs/x.md", text)
    # Le bloc montré en exemple dans un bloc de quatre accents graves n'en est pas un.
    assert [d.kind for d in found] == ["sequence", "er", "class"]
    # Le bloc indenté dans la liste perd son indentation.
    assert found[1].text == _ER


def test_cloture_plus_longue_et_autre_bloc_ouvert() -> None:
    text = "````mermaid\nflowchart LR\n  A --> B\n```\n  C --> D\n````\n"
    [found] = read_markdown("x.md", text)
    # ``` ne ferme pas un bloc ouvert par quatre accents graves.
    assert found.text == "flowchart LR\n  A --> B\n```\n  C --> D\n"
    # Un bloc d'une autre clôture (~~~) n'est pas fermé par ```.
    [b] = markdown_blocks("~~~mermaid\nflowchart LR\n```\n~~~\n")
    assert b.closed and b.text == "flowchart LR\n```\n"


def test_bloc_vide_ignore_et_hors_rang() -> None:
    text = "```mermaid\n```\n\n```mermaid\n   \n```\n\n```mermaid\n" + _ER + "```\n"
    assert _diagrams("x.md", text) == [(9, "er", None)]
    assert not mermaid.sniff("x.md", b"```mermaid\n```\n")


def test_bloc_non_ferme_signale_les_precedents_copies() -> None:
    text = _ARCHI + "\n```mermaid\nflowchart LR\n  A --> B\n"
    found = read_markdown("docs/archi.md", text)
    assert [(d.kind, d.copied) for d in found] == [
        ("class", True),
        ("er", True),
        ("other", False),
    ]
    last = found[-1]
    assert last.error == (CAUSE_UNCLOSED, "line 20: ```mermaid block never closed")
    # Un Markdown dont le seul bloc n'est pas fermé est retenu, pour être signalé.
    assert mermaid.sniff("x.md", b"```mermaid\nflowchart LR\n")


def test_mermaid_mal_forme_signale_avec_la_ligne_du_fichier() -> None:
    text = "# T\n\n```mermaid\nflowchart LR\n  subgraph S\n  A --> B\n```\n"
    [found] = read_markdown("x.md", text)
    assert found.copied and found.kind == "flowchart"
    assert found.error is not None and found.error[0] == CAUSE_SYNTAX
    assert found.error[1].startswith("line 5:")  # `subgraph` est à la ligne 5 du fichier


def test_copie_d_un_bloc_relue_comme_un_mmd() -> None:
    facts = analyze_copy("docs/archi.md/2.mmd", _ER)
    assert facts is not None
    assert (facts.origin, facts.block, facts.format, facts.kind) == (
        "docs/archi.md",
        2,
        "mermaid",
        "er",
    )


def test_motifs_partages_avec_le_parseur_markdown() -> None:
    parser = MermaidParser()
    assert parser.handles("docs/archi.md") and parser.handles("docs/A.Markdown")
    # Les Markdown restent au parseur `markdown` : pas de conflit de motifs.
    assert conflicting_glob(["markdown", "mermaid", "plantuml"]) is None
    assert MERMAID_PARSER_VERSION == "1.2"


# --- collecte ------------------------------------------------------------------------


async def _collect(collector: SourceCollector, space: GitSpace, url: str):  # type: ignore[no-untyped-def]
    return await collector.collect(
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
        author_email="a@a",
        force=False,
        parsers=["markdown", "mermaid"],
    )


def _copies(raw: Path) -> list[str]:
    root = raw / "diagrams"
    if not root.exists():
        return []
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


async def test_collecte_un_diagramme_par_bloc_le_document_inchange(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critères 1, 2, 8 : un diagramme par bloc, dans la liste de l'Explorateur avec son
    origine ; le document recopié tel quel ; un `.mmd` et un `.md` du même nom ne se
    heurtent pas ; un Markdown sans bloc ne donne rien."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    files = {
        "docs/archi.md": _ARCHI,
        "docs/a.md": "```mermaid\n" + _SEQUENCE + "```\n",
        "docs/a.mmd": _SEQUENCE,
        "README.md": "# Dépôt\n\nSans diagramme.\n",
    }
    url, _ = _make_bare_with(tmp_path, "src", files)
    report = await _collect(collector, space, url)
    assert report.errors == []
    raw = _raw(tmp_path, space)
    assert _copies(raw) == [
        "docs/a.md/1.mmd",
        "docs/a.mmd/1.mmd",
        "docs/archi.md/1.mmd",
        "docs/archi.md/2.mmd",
    ]
    assert (raw / "diagrams/docs/archi.md/2.mmd").read_text("utf-8") == _ER
    # Le parseur `markdown` recopie toujours le document, à l'octet près.
    assert (raw / "docs/docs/archi.md").read_bytes() == _ARCHI.encode()
    statuts = {f.path: f.statut for f in report.files}
    assert statuts["docs/archi.md"] == "traité"
    tech = yaml.safe_load((raw / "manifest-mermaid.yaml").read_text("utf-8"))
    assert "README.md" not in str(tech)

    entries = collect_source_entries(raw.parents[2], "api")
    assert [(d.origin, d.block, d.format, d.kind) for d in entries.diagrams] == [
        ("docs/a.md", 1, "mermaid", "sequence"),
        ("docs/a.mmd", 1, "mermaid", "sequence"),
        ("docs/archi.md", 1, "mermaid", "class"),
        ("docs/archi.md", 2, "mermaid", "er"),
    ]


async def test_collecte_incrementale_blocs_retires_et_fichier_supprime(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critère 7 : rien n'est réécrit sans changement ; un bloc retiré perd sa copie ;
    un Markdown supprimé perd toutes les siennes."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "src", {"docs/archi.md": _ARCHI, "README.md": "# R\n"})
    await _collect(collector, space, url)
    raw = _raw(tmp_path, space)

    again = await _collect(collector, space, url)
    assert (again.read, again.added, again.modified, again.deleted) == (0, 0, 0, 0)

    (work / "docs/archi.md").write_text(_ARCHI.split("Et les données")[0], encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, url)
    assert report.deleted == 1
    assert _copies(raw) == ["docs/archi.md/1.mmd"]

    (work / "docs/archi.md").unlink()
    _push(work)
    report = await _collect(collector, space, url)
    assert _copies(raw) == []


async def test_bloc_non_ferme_signale_a_chaque_collecte(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critères 4 et 6 : le bloc non fermé est signalé avec sa ligne, les blocs d'avant
    sont copiés ; un bloc mal formé est copié et signalé. Tant que le fichier ne change
    pas, chaque collecte le signale encore (le bloc non fermé n'a pas de copie)."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    broken = "# T\n\n```mermaid\nflowchart LR\n  subgraph S\n  A --> B\n```\n"
    files = {
        "docs/archi.md": _ARCHI + "\n```mermaid\nflowchart LR\n  A --> B\n",
        "docs/casse.md": broken,
    }
    url, _ = _make_bare_with(tmp_path, "src", files)
    report = await _collect(collector, space, url)
    errors = {(e.source, e.cause, e.detail) for e in report.errors}
    assert errors == {
        ("docs/archi.md", CAUSE_UNCLOSED, "#3 line 20: ```mermaid block never closed"),
        ("docs/casse.md", CAUSE_SYNTAX, "line 5: 'subgraph' without 'end'"),
    }
    raw = _raw(tmp_path, space)
    assert _copies(raw) == ["docs/archi.md/1.mmd", "docs/archi.md/2.mmd", "docs/casse.md/1.mmd"]

    again = await _collect(collector, space, url)
    assert again.read == 0
    assert {(e.source, e.cause) for e in again.errors} == {
        ("docs/archi.md", CAUSE_UNCLOSED),
        ("docs/casse.md", CAUSE_SYNTAX),
    }


async def test_rechercher_les_diagrammes_des_markdown(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", {"docs/archi.md": _ARCHI, "README.md": "# R\n"})
    found = await collector.find_diagrams(
        space=space,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
    )
    assert [(d.path, d.block, d.format, d.kind, d.line) for d in found] == [
        ("docs/archi.md", 1, "mermaid", "class", 6),
        ("docs/archi.md", 2, "mermaid", "er", 16),
    ]
    await _nothing_written(collector, tmp_path, space)
