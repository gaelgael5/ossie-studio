"""Migrations de format du brouillon (`drafts/migrations.py`). Décision de Gael (ticket
29dcd999) : une migration qui échoue donne un refus nommé qui désigne le fichier en cause,
jamais une erreur 500."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.cartographie.format import migrate_before_write, stamp_after_write
from ossie_studio.drafts import migrations
from ossie_studio.drafts.migrations import DraftMigrationError, apply_write, migrating
from ossie_studio.tree_guard import LinkedPathError

LEGACY = "title: Processus métier\nx-archimate: BusinessProcess\ntype: object\n"


@pytest.fixture
def no_migrations(monkeypatch: pytest.MonkeyPatch) -> None:
    """Listes vides le temps du test : les listes globales ne sont jamais modifiées."""
    monkeypatch.setattr(migrations, "BEFORE_WRITE", [])
    monkeypatch.setattr(migrations, "AFTER_WRITE", [])


def _write_nothing(_view: Path) -> None:
    return None


def test_apply_write_migration_oserror_refus_nomme_avec_le_fichier_relatif(
    tmp_path: Path, no_migrations: None
) -> None:
    def broken(view: Path) -> None:
        (view / "cartographie").mkdir()
        (view / "cartographie" / "format.yaml").mkdir()
        (view / "cartographie" / "format.yaml").write_text("x")

    migrations.BEFORE_WRITE.append(broken)
    with pytest.raises(DraftMigrationError) as refused:
        apply_write(tmp_path, _write_nothing)
    assert refused.value.path == "cartographie/format.yaml"
    # Jamais le chemin absolu du serveur dans le détail rendu à l'écran.
    assert str(tmp_path) not in refused.value.detail
    assert refused.value.detail


def test_apply_write_migration_apres_ecriture_refus_nomme_aussi(
    tmp_path: Path, no_migrations: None
) -> None:
    def broken(view: Path) -> None:
        (view / "a.yaml").mkdir()
        (view / "a.yaml").read_text()

    migrations.AFTER_WRITE.append(broken)
    written: list[bool] = []
    with pytest.raises(DraftMigrationError) as refused:
        apply_write(tmp_path, lambda _v: written.append(True))
    assert written == [True]
    assert refused.value.path == "a.yaml"


def test_apply_write_erreur_sans_fichier_nomme_la_migration(
    tmp_path: Path, no_migrations: None
) -> None:
    """Repli : une erreur qui ne porte aucun fichier nomme la migration en cause."""

    def broken(_view: Path) -> None:
        raise ValueError("format inattendu")

    migrations.BEFORE_WRITE.append(broken)
    with pytest.raises(DraftMigrationError) as refused:
        apply_write(tmp_path, _write_nothing)
    assert refused.value.path.endswith("broken")
    assert refused.value.detail == "format inattendu"


def test_apply_write_fichier_hors_de_la_vue_non_divulgue(
    tmp_path: Path, no_migrations: None
) -> None:
    outside = tmp_path / "ailleurs"
    view = tmp_path / "vue"
    view.mkdir()

    def broken(_view: Path) -> None:
        raise FileNotFoundError(2, "No such file or directory", str(outside / "secret.yaml"))

    migrations.BEFORE_WRITE.append(broken)
    with pytest.raises(DraftMigrationError) as refused:
        apply_write(view, _write_nothing)
    assert str(tmp_path) not in refused.value.path
    assert refused.value.path.endswith("broken")


def test_apply_write_migrating_nomme_le_fichier_traite(tmp_path: Path, no_migrations: None) -> None:
    def broken(view: Path) -> None:
        with migrating(view, view / "cartographie" / "types" / "x.schema.yaml"):
            raise ValueError("dump impossible")

    migrations.BEFORE_WRITE.append(broken)
    with pytest.raises(DraftMigrationError) as refused:
        apply_write(tmp_path, _write_nothing)
    assert (refused.value.path, refused.value.detail) == (
        "cartographie/types/x.schema.yaml",
        "dump impossible",
    )


def test_apply_write_erreur_de_l_ecriture_elle_meme_non_enveloppee(
    tmp_path: Path, no_migrations: None
) -> None:
    def write(_view: Path) -> None:
        raise ValueError("refus de l'écrivain")

    with pytest.raises(ValueError, match="refus de l'écrivain"):
        apply_write(tmp_path, write)


def test_apply_write_lien_symbolique_dans_une_migration_reste_tel_quel(
    tmp_path: Path, no_migrations: None
) -> None:
    """Un lien refusé garde son refus propre (`draft_path_invalid` à l'appelant)."""

    def linked(_view: Path) -> None:
        raise LinkedPathError(Path("cartographie/format.yaml"))

    migrations.BEFORE_WRITE.append(linked)
    with pytest.raises(LinkedPathError):
        apply_write(tmp_path, _write_nothing)


def test_migration_cartographie_repere_en_dossier_refus_nomme(
    tmp_path: Path, no_migrations: None
) -> None:
    """Cas à couvrir : `cartographie/format.yaml` est un dossier dans Git, un type sur
    BusinessProcess sans `x-details` existe : poser le repère échoue."""
    types = tmp_path / "cartographie" / "types"
    types.mkdir(parents=True)
    (types / "processus-metier.schema.yaml").write_text(LEGACY)
    (tmp_path / "cartographie" / "format.yaml").mkdir()
    (tmp_path / "cartographie" / "format.yaml" / "x.txt").write_text("x")
    migrations.BEFORE_WRITE.append(migrate_before_write)
    migrations.AFTER_WRITE.append(stamp_after_write)
    with pytest.raises(DraftMigrationError) as refused:
        apply_write(tmp_path, _write_nothing)
    assert refused.value.path == "cartographie/format.yaml"
