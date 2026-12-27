"""Ticket D6 : un nom de fichier qui n'est pas de l'UTF-8, ou un Markdown qui contient un
caractère nul, faisait échouer toute la collecte à l'inscription en base, sans nommer le
fichier. Le fichier est maintenant nommé au compte rendu ; les autres sont collectés."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.db.text import REPLACEMENT as R
from ossie_studio.models import GitSpace
from ossie_studio.sources.collect import FILE_NAME_UNREADABLE, SourceCollector, _scan_source_files
from tests.test_collect_service import _base_branch, _collect, _make_bare_with, _push, _raw
from tests.test_collect_service import setup as setup  # fixture réutilisée

_LIVRE = "namespace Acme; public class Livre { public string Titre { get; set; } }\n"


def _name(raw: bytes) -> str:
    """Un nom de fichier tel que Python le lit sur le disque (`surrogateescape`)."""
    return raw.decode("utf-8", "surrogateescape")


def test_le_parcours_ecarte_un_nom_illisible_avant_toute_lecture(tmp_path: Path) -> None:
    files = {
        "src/Livre.cs": b"x",
        _name(b"docs/r\xe9sum\xe9.txt"): b"notes",
        _name(b"docs/r\xe8sum\xe8.txt"): b"notes",  # même nom affichable
        _name(b"d\xe9p\xf4t/a.txt"): b"a",  # dossier au nom illisible : tous ses fichiers
        _name(b"d\xe9p\xf4t/b.txt"): b"b",
        "docs/résumé 😀.md": b"# ok",  # UTF-8 valide : inchangé
    }
    for rel, data in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(data)
    scan = _scan_source_files(tmp_path, max_bytes=100)
    assert scan.files == {"src/Livre.cs": b"x", "docs/résumé 😀.md": b"# ok"}
    assert sorted(scan.unreadable) == [
        (f"docs/r{R}sum{R}.txt", "docs/r\\xe8sum\\xe8.txt"),
        (f"docs/r{R}sum{R}.txt", "docs/r\\xe9sum\\xe9.txt"),
        (f"d{R}p{R}t/a.txt", "d\\xe9p\\xf4t/a.txt"),
        (f"d{R}p{R}t/b.txt", "d\\xe9p\\xf4t/b.txt"),
    ]
    # Deux noms que le nom affichable confond : une seule entrée, qui les nomme tous deux.
    assert scan.unreadable_names()[f"docs/r{R}sum{R}.txt"] == (
        "docs/r\\xe8sum\\xe8.txt, docs/r\\xe9sum\\xe9.txt"
    )


async def test_un_nom_illisible_est_nomme_et_la_collecte_reussit(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(
        tmp_path,
        "src",
        {
            "src/Livre.cs": _LIVRE,
            _name(b"docs/r\xe9sum\xe9.txt"): "notes",
            _name(b"docs/r\xe8sum\xe8.txt"): "notes",
        },
    )
    shown = f"docs/r{R}sum{R}.txt"
    for _ in range(2):  # rejeu : le même résultat
        report = await _collect(collector, space, url)
        both = "docs/r\\xe8sum\\xe8.txt, docs/r\\xe9sum\\xe9.txt"
        assert [(e.source, e.cause, e.detail) for e in report.errors] == [
            (shown, FILE_NAME_UNREADABLE, both)
        ]
        rows = sorted(
            (f.path, f.statut, f.message) for f in report.files if f.path != "src/Livre.cs"
        )
        assert rows == [(shown, "erreur", f"{FILE_NAME_UNREADABLE}\n{both}")]
        assert (_raw(tmp_path, space) / "acme-livre.schema.yaml").is_file()

    # Retiré du dépôt : plus aucune trace.
    for raw in (b"docs/r\xe9sum\xe9.txt", b"docs/r\xe8sum\xe8.txt"):
        (work / _name(raw)).unlink()
    _push(work)
    report = await _collect(collector, space, url)
    assert report.errors == []
    assert {f.path for f in report.files} == {"src/Livre.cs"}


async def test_un_markdown_qui_contient_un_caractere_nul_est_nomme(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(
        tmp_path,
        "src",
        {
            "src/Livre.cs": _LIVRE,
            "docs/notes.md": "# Notes\n\nligne\x00suite\n",
            "docs/guide.md": "# Guide\n\nTexte.\n",
        },
    )
    report = await _collect(collector, space, url)
    assert [(e.source, e.cause, e.detail) for e in report.errors] == [
        ("docs/notes.md", "unreadable", "byte 0x00 at offset 14 (NUL)")
    ]
    raw = _raw(tmp_path, space)
    assert (raw / "docs" / "docs" / "guide.md").is_file() or any(
        p.name == "guide.md" for p in raw.rglob("*.md")
    )
    assert not any(p.name == "notes.md" for p in raw.rglob("*.md"))
    assert (raw / "acme-livre.schema.yaml").is_file()
