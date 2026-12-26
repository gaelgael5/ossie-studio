"""Ticket B7 : un fichier d'un dépôt collecté au-delà de la borne (`MAX_ANALYSED_FILE_BYTES`)
n'est jamais chargé en entier. Sa taille et son empreinte sont lues sur le disque, par
morceaux ; le compte rendu reste celui du ticket e4b892f0 (`file_too_large`, « ignoré »
pour un fichier que rien ne lit, `too_large` du parseur Markdown pour un `.md`)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ossie_studio.models import GitSpace
from ossie_studio.sources.collect import (
    FILE_TOO_LARGE,
    MAX_ANALYSED_FILE_BYTES,
    SOURCE_CHANGED,
    CollectionError,
    OversizedFile,
    SourceCollector,
    _scan_source_files,
)
from ossie_studio.sources.collect_core import checksum
from tests.test_collect_service import (
    _BIG,
    _base_branch,
    _collect,
    _make_bare_with,
    _push,
    _raw,
    _schema,
)
from tests.test_collect_service import setup as setup  # fixture réutilisée

_BIG_NAMES = frozenset({"gros.schema.json", "Acme.csproj", "photo.png", "LISEZMOI.md"})


def _never_loaded(monkeypatch: pytest.MonkeyPatch, names: frozenset[str]) -> None:
    """`read_bytes` échoue sur ces fichiers : leur contenu ne doit jamais être chargé."""
    real = Path.read_bytes

    def read_bytes(self: Path) -> bytes:
        if self.name in names:
            raise AssertionError(f"{self.name} chargé en entier")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)


def _tree(root: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)


def test_un_fichier_au_dela_de_la_borne_n_est_pas_charge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    big = b"0123456789" * 300_000  # 3 Mo, sur plusieurs morceaux de lecture
    _tree(
        tmp_path,
        {
            "petit.txt": b"abc",
            "borne.txt": b"x" * 10,
            "vide.txt": b"",
            "gros.bin": big,
        },
    )
    (tmp_path / "lien.bin").symlink_to(tmp_path / "gros.bin")
    _never_loaded(monkeypatch, frozenset({"gros.bin", "lien.bin"}))
    scan = _scan_source_files(tmp_path, max_bytes=10)
    # Exactement à la borne : lu ; vide : lu ; lien symbolique : toujours ignoré.
    assert scan.files == {"petit.txt": b"abc", "borne.txt": b"x" * 10, "vide.txt": b""}
    assert scan.oversized == {
        "gros.bin": OversizedFile(path=tmp_path / "gros.bin", size=len(big), crc=checksum(big))
    }
    # L'empreinte est celle du contenu entier : la même d'un passage à l'autre.
    assert _scan_source_files(tmp_path, max_bytes=10).oversized == scan.oversized
    # Sans borne, tout est chargé, comme avant.
    monkeypatch.undo()
    assert _scan_source_files(tmp_path).files["gros.bin"] == big


def test_un_fichier_disparu_entre_la_mesure_et_la_lecture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path, {"a.txt": b"abc"})
    real = Path.stat

    def stat(self: Path, *args: object, **kwargs: object) -> object:
        result = real(self, *args, **kwargs)  # type: ignore[arg-type]
        if self.name == "a.txt" and not kwargs and not args:
            self.unlink()
        return result

    monkeypatch.setattr(Path, "stat", stat)
    with pytest.raises(CollectionError) as caught:
        _scan_source_files(tmp_path, max_bytes=10)
    assert caught.value.code == SOURCE_CHANGED


async def test_collecte_sans_charger_les_gros_fichiers_meme_compte_rendu(
    setup: tuple[SourceCollector, GitSpace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    gros = json.dumps({"title": "Gros", "type": "object", "description": _BIG})
    src, work = _make_bare_with(
        tmp_path,
        "src",
        {
            "a.schema.json": _schema("A"),
            "gros.schema.json": gros,
            "Acme/Acme.csproj": f"<Project><!-- {_BIG} --></Project>",
            "assets/photo.png": _BIG,
            "LISEZMOI.md": f"# Titre\n\n{_BIG}",
        },
    )
    _never_loaded(monkeypatch, _BIG_NAMES)
    for _ in range(2):  # rejeu : le même résultat
        report = await _collect(collector, space, src)
        errors = {e.source: (e.cause, e.detail) for e in report.errors}
        assert errors["gros.schema.json"] == (FILE_TOO_LARGE, "5121 KB > 5120 KB")
        assert errors["Acme/Acme.csproj"][0] == FILE_TOO_LARGE
        assert errors["LISEZMOI.md"] == ("too_large", "5121 KB > 512 KB (taille_max_ko)")
        assert "assets/photo.png" not in errors
        statuts = {f.path: f.statut for f in report.files}
        assert statuts["assets/photo.png"] == "ignoré"
        assert statuts["gros.schema.json"] == "erreur"
        raw = _raw(tmp_path, space)
        assert (raw / "a.schema.yaml").is_file()
        assert not (raw / "gros.schema.yaml").exists()

    # Retiré du dépôt : plus aucune trace au compte rendu.
    monkeypatch.undo()
    for rel in ("gros.schema.json", "Acme/Acme.csproj", "assets/photo.png", "LISEZMOI.md"):
        (work / rel).unlink()
    _push(work)
    report = await _collect(collector, space, src)
    assert report.errors == []
    assert {f.path for f in report.files} == {"a.schema.json"}


async def test_un_gros_md_accepte_par_son_propre_reglage_est_lu(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Markdown garde son réglage (décision du 19/12/2026) : au-delà de la borne mais
    sous son `taille_max_ko`, le document est chargé à son tour et copié."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, _ = _make_bare_with(tmp_path, "src", {"LISEZMOI.md": f"# Titre\n\n{_BIG}"})
    report = await collector.collect(
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="api",
        source_clone_url=src,
        source_branch="main",
        source_username="x",
        source_token=None,
        author_email="a@a",
        force=False,
        parsers=["markdown"],
        plugin_params={"markdown": {"taille_max_ko": "6000"}},
    )
    assert report.errors == []
    assert {f.path: f.statut for f in report.files} == {"LISEZMOI.md": "traité"}


async def test_rechercher_les_contrats_ne_charge_pas_un_gros_fichier(
    setup: tuple[SourceCollector, GitSpace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    small = "type Query { livre: String }\n"
    src, _ = _make_bare_with(
        tmp_path,
        "src",
        {"api/petit.graphql": small, "api/gros.graphql": f"# {_BIG}\n{small}"},
    )
    _never_loaded(monkeypatch, frozenset({"gros.graphql"}))
    found = await collector.find_contracts(
        space=space,
        source_slug="api",
        source_clone_url=src,
        source_branch="main",
        source_username="x",
        source_token=None,
    )
    assert [c.path for c in found] == ["api/petit.graphql"]
    assert MAX_ANALYSED_FILE_BYTES == 5 * 1024 * 1024  # la borne n'a pas bougé
