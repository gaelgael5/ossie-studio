"""Droits du fichier `.env` créé par `dev-deploy.sh` (lisible par son propriétaire seul)."""

import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "dev-deploy.sh"
START = 'step 3 "volumes hôte"'
END = 'DATA_ROOT="$(_env_get DATA_ROOT)"'


def _env_block() -> str:
    """Lignes du script qui créent et complètent `.env`, rejouées seules."""
    text = SCRIPT.read_text(encoding="utf-8")
    start = text.index(START)
    end = text.index(END, start)
    return text[start:end]


def _run(env_file: Path, extra: str = "") -> None:
    script = (
        "set -euo pipefail\numask 022\nstep() { :; }\n"
        f'ENV_FILE="{env_file}"\n{_env_block()}\n{extra}\n'
    )
    subprocess.run(["bash", "-c", script], check=True)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.skipif(os.name != "posix", reason="droits POSIX")
def test_env_cree_en_600(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    _run(env_file, "_env_set SESSION_SECRET abc\n_env_set SESSION_SECRET def")
    assert _mode(env_file) == 0o600
    assert env_file.read_text() == "SESSION_SECRET=def\n"


@pytest.mark.skipif(os.name != "posix", reason="droits POSIX")
def test_env_existant_trop_ouvert_repasse_en_600(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("POSTGRES_PASSWORD=x\r\n")
    env_file.chmod(0o644)
    _run(env_file)
    assert _mode(env_file) == 0o600
    assert env_file.read_text() == "POSTGRES_PASSWORD=x\n"
