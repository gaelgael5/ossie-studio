"""Plugin pytest des blocs (voir ``blocks.py``) : option ``--bloc`` et classement.

Chargé par ``addopts = -p tests.blocks_plugin`` (pyproject), donc actif quel que soit
le dossier de lancement. Sans ``--bloc``, rien n'est filtré : la suite complète reste
``pytest`` tout court.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.blocks import BLOCKS, DB_WITHOUT_FIXTURE, SANS_BASE, block_of_test_file

# Fixture qui crée la base PostgreSQL jetable ; tout test qui en dépend (même par
# une autre fixture) a besoin de PostgreSQL, les autres non.
_DB_FIXTURE = "test_database"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--bloc",
        action="append",
        default=[],
        metavar="NOM",
        help="ne lancer que ce bloc (répétable, ou séparé par des virgules) ; "
        f"« {SANS_BASE} » pour les tests qui n'utilisent aucune base. "
        f"Blocs : {', '.join([*BLOCKS, SANS_BASE])}",
    )


def _wanted(config: pytest.Config) -> set[str]:
    names = {n.strip() for raw in config.getoption("--bloc") for n in raw.split(",") if n.strip()}
    known = {*BLOCKS, SANS_BASE}
    unknown = sorted(names - known)
    if unknown:
        raise pytest.UsageError(
            f"Bloc inconnu : {', '.join(unknown)}. Blocs disponibles : "
            f"{', '.join(sorted(known))}. Rien n'a été lancé."
        )
    return names


def pytest_configure(config: pytest.Config) -> None:
    _wanted(config)  # un nom inconnu échoue tout de suite, avant toute collecte


def _file_block(item: pytest.Item) -> str:
    name = Path(str(item.path)).name
    found = block_of_test_file(name)
    if len(found) != 1:
        # Un test hors de tout bloc (ou dans deux) fait échouer la collecte : un
        # nouveau fichier de test ne peut pas être oublié.
        raise pytest.UsageError(
            f"{name} doit appartenir à exactement un bloc (trouvé : {found or 'aucun'}) ; "
            "voir backend/tests/blocks.py"
        )
    return found[0]


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    wanted = _wanted(config)
    kept: list[pytest.Item] = []
    dropped: list[pytest.Item] = []
    for item in items:
        # `fixturenames` est la fermeture complète des fixtures du test.
        file_block = _file_block(item)  # contrôle aussi les tests sans base
        uses_db = (
            _DB_FIXTURE in getattr(item, "fixturenames", ())
            or Path(str(item.path)).name in DB_WITHOUT_FIXTURE
        )
        family = file_block if uses_db else SANS_BASE
        (kept if not wanted or family in wanted else dropped).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept
