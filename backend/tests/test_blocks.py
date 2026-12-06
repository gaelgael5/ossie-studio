"""Contrôle des blocs de tests : aucun fichier de test oublié, aucun en double.

Ce fichier est dans le bloc « socle » et ne touche aucune base.
"""

from __future__ import annotations

from pathlib import Path

from tests.blocks import (
    BLOCKS,
    CODE_BLOCKS,
    SANS_BASE,
    block_of_test_file,
    blocks_for_change,
    list_test_files,
)

TESTS_DIR = Path(__file__).parent
ROOT = TESTS_DIR.parent.parent


def test_every_test_file_is_in_exactly_one_block() -> None:
    problems = {}
    for name in list_test_files(TESTS_DIR):
        found = block_of_test_file(name)
        if len(found) != 1:
            problems[name] = found
    assert not problems, f"fichiers sans bloc ou dans plusieurs blocs : {problems}"


def test_every_pattern_matches_a_file() -> None:
    # Un motif qui ne retient plus rien est un reste : on le retire.
    names = list_test_files(TESTS_DIR)
    from fnmatch import fnmatch

    dead = [p for ps in BLOCKS.values() for p in ps if not any(fnmatch(n, p) for n in names)]
    assert not dead, f"motifs sans fichier : {dead}"


def test_code_blocks_point_to_existing_blocks_and_paths() -> None:
    for path, blocks in CODE_BLOCKS.items():
        assert (ROOT / path).exists(), f"{path} n'existe plus"
        assert set(blocks) <= set(BLOCKS), f"{path} : bloc inconnu {blocks}"
    assert SANS_BASE not in BLOCKS


def test_files_with_their_own_database_exist() -> None:
    from tests.blocks import DB_WITHOUT_FIXTURE

    for name in DB_WITHOUT_FIXTURE:
        assert (TESTS_DIR / name).exists(), f"{name} n'existe plus : retirer de DB_WITHOUT_FIXTURE"


def test_change_in_code_dir_selects_its_block() -> None:
    blocks, _ = blocks_for_change(["backend/src/ossie_studio/cartographie/x.py"], ROOT)
    assert blocks == {"cartographie"}


def test_changed_test_file_alone_selects_its_block() -> None:
    blocks, _ = blocks_for_change(["backend/tests/test_teams.py"], ROOT)
    assert blocks == {"comptes-droits"}


def test_shared_or_unmapped_file_selects_everything() -> None:
    for path in (
        "backend/src/ossie_studio/app.py",
        "backend/src/ossie_studio/db/migrations/0001_x.sql",
        "backend/src/ossie_studio/slugs.py",
        "backend/tests/conftest.py",
        "backend/pyproject.toml",
        "backend/src/ossie_studio/nouveau_dossier/x.py",
    ):
        blocks, why = blocks_for_change([path], ROOT)
        assert blocks is None and why, path


def test_screen_and_docs_only_select_nothing() -> None:
    blocks, _ = blocks_for_change(["frontend/src/App.tsx", "docs/x.md"], ROOT)
    assert blocks == set()
    blocks, _ = blocks_for_change([], ROOT)
    assert blocks == set()


def test_mixed_change_unions_blocks_and_shared_wins() -> None:
    blocks, _ = blocks_for_change(
        ["backend/src/ossie_studio/domains/a.py", "backend/src/ossie_studio/teams/b.py"], ROOT
    )
    assert blocks == {"domaines", "comptes-droits"}
    blocks, _ = blocks_for_change(
        ["backend/src/ossie_studio/domains/a.py", "backend/src/ossie_studio/app.py"], ROOT
    )
    assert blocks is None
