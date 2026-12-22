from __future__ import annotations

import warnings
from pathlib import Path

import pytest
from pydantic import ValidationError

from ossie_studio.config import Settings

TEST_MASTER_KEY = "aa" * 32


def _base_kwargs(tmp_path: Path) -> dict[str, object]:
    work = tmp_path / "work"
    sources = tmp_path / "sources"
    work.mkdir()
    sources.mkdir()
    return {
        "database_url": "postgresql://u:p@localhost:5432/db",
        "work_volume_path": work,
        "sources_volume_path": sources,
        "secrets_master_key": TEST_MASTER_KEY,
        "_env_file": None,
    }


def test_session_secret_trop_court_refuse(tmp_path: Path) -> None:
    kwargs = _base_kwargs(tmp_path)
    with pytest.raises(ValidationError):
        Settings(session_secret="court", **kwargs)  # type: ignore[arg-type]


def test_master_key_non_hex_refuse(tmp_path: Path) -> None:
    kwargs = _base_kwargs(tmp_path)
    kwargs["secrets_master_key"] = "pas-hexadecimal" * 4
    with pytest.raises(ValidationError):
        Settings(session_secret="0123456789abcdef0123456789abcdef", **kwargs)  # type: ignore[arg-type]


def test_variable_obligatoire_absente_echoue(tmp_path: Path) -> None:
    kwargs = _base_kwargs(tmp_path)
    del kwargs["database_url"]
    with pytest.raises(ValidationError):
        Settings(session_secret="0123456789abcdef0123456789abcdef", **kwargs)  # type: ignore[arg-type]


def test_clef_inconnue_refusee(tmp_path: Path) -> None:
    kwargs = _base_kwargs(tmp_path)
    kwargs["cle_inconnue"] = "x"
    with pytest.raises(ValidationError):
        Settings(session_secret="0123456789abcdef0123456789abcdef", **kwargs)  # type: ignore[arg-type]


def test_asyncpg_dsn_retire_le_prefixe_sqlalchemy(tmp_path: Path) -> None:
    kwargs = _base_kwargs(tmp_path)
    kwargs["database_url"] = "postgresql+asyncpg://u:p@localhost:5432/db"
    settings = Settings(session_secret="0123456789abcdef0123456789abcdef", **kwargs)  # type: ignore[arg-type]
    assert settings.asyncpg_dsn() == "postgresql://u:p@localhost:5432/db"


# --- Secrets en fichiers (ticket b19c6d37) ---------------------------------------------------
# La stack d'installation donne les secrets en fichiers de /run/secrets, jamais en variables
# d'environnement, que `docker compose config` (et le journal de Komodo) écrit en clair.

SESSION = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def secrets_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "secrets"
    folder.mkdir()
    monkeypatch.setattr("ossie_studio.config.SECRETS_DIR", folder)
    for name in ("DATABASE_URL", "DATABASE_PASSWORD", "SESSION_SECRET", "SECRETS_MASTER_KEY"):
        monkeypatch.delenv(name, raising=False)
    return folder


def test_secrets_lus_dans_leurs_fichiers(tmp_path: Path, secrets_dir: Path) -> None:
    kwargs = _base_kwargs(tmp_path)
    del kwargs["secrets_master_key"]
    kwargs["database_url"] = "postgresql://ossie_app@db:5432/ossie_studio"
    (secrets_dir / "session_secret").write_text(SESSION)
    (secrets_dir / "secrets_master_key").write_text(TEST_MASTER_KEY)
    (secrets_dir / "database_password").write_text("motdepasse")
    settings = Settings(**kwargs)  # type: ignore[arg-type]
    assert settings.session_secret.get_secret_value() == SESSION
    assert settings.master_key_bytes() == bytes.fromhex(TEST_MASTER_KEY)
    assert settings.asyncpg_dsn() == "postgresql://ossie_app:motdepasse@db:5432/ossie_studio"


def test_adresse_complete_de_la_base_lue_dans_son_fichier(
    tmp_path: Path, secrets_dir: Path
) -> None:
    # Base externe (deploy/compose.base-externe.yaml) : l'adresse entière, mot de passe compris.
    kwargs = _base_kwargs(tmp_path)
    del kwargs["database_url"]
    (secrets_dir / "database_url").write_text("postgresql://u:p@serveur:5432/db?sslmode=require\n")
    settings = Settings(session_secret=SESSION, **kwargs)  # type: ignore[arg-type]
    assert settings.asyncpg_dsn() == "postgresql://u:p@serveur:5432/db?sslmode=require"


def test_variable_d_environnement_l_emporte_sur_le_fichier(
    tmp_path: Path, secrets_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kwargs = _base_kwargs(tmp_path)
    (secrets_dir / "session_secret").write_text("f" * 32)
    monkeypatch.setenv("SESSION_SECRET", SESSION)
    settings = Settings(**kwargs)  # type: ignore[arg-type]
    assert settings.session_secret.get_secret_value() == SESSION


def test_mot_de_passe_a_part_encode_dans_l_adresse(tmp_path: Path, secrets_dir: Path) -> None:
    kwargs = _base_kwargs(tmp_path)
    kwargs["database_url"] = "postgresql+asyncpg://ossie_app@db:5432/ossie_studio?ssl=prefer"
    (secrets_dir / "database_password").write_text("a@b:c/d%e")
    settings = Settings(session_secret=SESSION, **kwargs)  # type: ignore[arg-type]
    assert (
        settings.asyncpg_dsn()
        == "postgresql://ossie_app:a%40b%3Ac%2Fd%25e@db:5432/ossie_studio?ssl=prefer"
    )


@pytest.mark.parametrize(
    ("database_url", "password", "message"),
    [
        ("postgresql://u:p@db:5432/db", "autre", "donné deux fois"),
        ("postgresql://db:5432/db", "autre", "doit nommer le compte"),
        ("postgresql://u@db:5432/db", "", "est vide"),
    ],
)
def test_mot_de_passe_a_part_refuse(
    tmp_path: Path, secrets_dir: Path, database_url: str, password: str, message: str
) -> None:
    kwargs = _base_kwargs(tmp_path)
    kwargs["database_url"] = database_url
    (secrets_dir / "database_password").write_text(password)
    with pytest.raises(ValidationError, match=message):
        Settings(session_secret=SESSION, **kwargs)  # type: ignore[arg-type]


def test_sans_dossier_de_secrets_ni_avertissement_ni_mot_de_passe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ossie_studio.config.SECRETS_DIR", tmp_path / "absent")
    monkeypatch.delenv("DATABASE_PASSWORD", raising=False)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        settings = Settings(session_secret=SESSION, **_base_kwargs(tmp_path))  # type: ignore[arg-type]
    assert settings.database_password is None
    assert settings.asyncpg_dsn() == "postgresql://u:p@localhost:5432/db"
