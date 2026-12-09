"""Aucun lien symbolique d'un dépôt n'est suivi (tickets 280c9dc9, 15e80eea, dc80d3d8) :
la garde commune aux lectures et aux écritures, éprouvée sur de vrais liens."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ossie_studio.governance.repo import Tag, delete_tag, read_tags, write_tag
from ossie_studio.mcp_surface.contrat_documents import _file
from ossie_studio.repo_files import DiskFiles
from ossie_studio.tree_guard import (
    LinkedPathError,
    crosses_link,
    is_plain_dir,
    is_plain_file,
    plain_path,
    read_plain_bytes,
    read_plain_text,
)
from tests.link_repo import LinkedTree, linked_tree


def _tree(tmp_path: Path) -> tuple[Path, Path]:
    """Une racine avec un fichier ordinaire, et un secret hors de la racine."""
    root = tmp_path / "racine"
    (root / "dossier").mkdir(parents=True)
    (root / "dossier" / "a.yaml").write_text("a: 1\n")
    secret = tmp_path / "secret.env"
    secret.write_text("MOT_DE_PASSE=hunter2\n")
    return root, secret


def test_crosses_link_fichier_ordinaire_rend_faux(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    assert crosses_link(root, root / "dossier" / "a.yaml") is False
    assert crosses_link(root, root) is False
    assert is_plain_file(root, root / "dossier" / "a.yaml")
    assert is_plain_dir(root, root / "dossier")
    assert plain_path(root, root / "dossier" / "a.yaml") == root / "dossier" / "a.yaml"
    assert read_plain_text(root, root / "dossier" / "a.yaml") == "a: 1\n"
    assert read_plain_bytes(root, root / "dossier" / "a.yaml") == b"a: 1\n"


def test_crosses_link_chemin_absent_rend_faux(tmp_path: Path) -> None:
    """Un chemin à créer n'est pas un lien : l'écriture d'un fichier nouveau passe."""
    root, _ = _tree(tmp_path)
    assert crosses_link(root, root / "nouveau" / "sous" / "b.yaml") is False
    # Un fichier à la place d'un dossier attendu : pas un lien non plus.
    assert crosses_link(root, root / "dossier" / "a.yaml" / "x") is False
    assert not is_plain_file(root, root / "nouveau" / "b.yaml")
    assert not is_plain_dir(root, root / "nouveau")


@pytest.mark.parametrize(
    "target",
    ["absolu", "../../secret.env", "a.yaml", "nulle-part"],
    ids=["cible_absolue", "relatif_sortant", "cible_dans_la_racine", "lien_casse"],
)
def test_crosses_link_fichier_lie_rend_vrai(tmp_path: Path, target: str) -> None:
    root, secret = _tree(tmp_path)
    link = root / "dossier" / "lien.yaml"
    os.symlink(str(secret) if target == "absolu" else target, link)
    assert crosses_link(root, link) is True
    assert not is_plain_file(root, link)
    with pytest.raises(LinkedPathError):
        plain_path(root, link)
    with pytest.raises(OSError):
        read_plain_bytes(root, link)
    with pytest.raises(OSError):
        read_plain_text(root, link)


def test_crosses_link_dossier_parent_lie_rend_vrai(tmp_path: Path) -> None:
    root, secret = _tree(tmp_path)
    os.symlink(str(secret.parent), root / "ailleurs")
    assert (root / "ailleurs" / "secret.env").is_file()  # sans garde, le lien est suivi
    assert crosses_link(root, root / "ailleurs" / "secret.env") is True
    assert crosses_link(root, root / "ailleurs" / "pas-encore" / "x.yaml") is True
    assert not is_plain_dir(root, root / "ailleurs")
    assert not is_plain_file(root, root / "ailleurs" / "secret.env")


def test_crosses_link_chaine_de_liens_rend_vrai(tmp_path: Path) -> None:
    root, secret = _tree(tmp_path)
    os.symlink(str(secret), root / "dossier" / "deuxieme")
    os.symlink("deuxieme", root / "dossier" / "premier")
    assert crosses_link(root, root / "dossier" / "premier") is True


def test_crosses_link_boucle_de_liens_rend_vrai(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    os.symlink("boucle", root / "boucle")
    assert crosses_link(root, root / "boucle") is True
    assert crosses_link(root, root / "boucle" / "x") is True


def test_crosses_link_chemin_hors_racine_rend_vrai(tmp_path: Path) -> None:
    root, secret = _tree(tmp_path)
    assert crosses_link(root, secret) is True
    assert crosses_link(root, root / "dossier" / ".." / ".." / "secret.env") is True
    assert crosses_link(root, root / "/etc/passwd") is True


def test_crosses_link_racine_derriere_un_lien_n_est_pas_refusee(tmp_path: Path) -> None:
    """Le volume peut être monté derrière un lien : seuls les segments sous la racine
    comptent."""
    root, _ = _tree(tmp_path)
    os.symlink(str(root), tmp_path / "volume")
    via = tmp_path / "volume"
    assert crosses_link(via, via / "dossier" / "a.yaml") is False


def test_crosses_link_segment_illisible_rend_vrai(tmp_path: Path) -> None:
    root, _ = _tree(tmp_path)
    assert crosses_link(root, root / ("x" * 5000)) is True  # nom trop long
    assert crosses_link(root, root / "a\0b") is True  # octet nul


# --- L'accès commun aux fichiers d'une vue (`repo_files.DiskFiles`, ticket 15e80eea) ----
# Gouvernance, processus, décisions, séquences et diagrammes lisent par lui : un lien
# poussé dans le dépôt n'y est ni listé ni lu.


def _linked_governance(tmp_path: Path) -> LinkedTree:
    return linked_tree(
        tmp_path,
        files={
            "governance/tags/pii.yaml": "label: PII\n",
            "governance/tags/sous/a.yaml": "label: A\n",
        },
        links={
            "governance/tags/secret.yaml": "{secret}",
            "governance/tags/interne.yaml": "pii.yaml",
            "governance/tags/casse.yaml": "nulle-part.yaml",
            "governance/tags/lie": "{outside}",
            "governance/certifications": "{outside}",
        },
        outside_files={"dehors.yaml": "label: DEHORS\n"},
    )


@pytest.mark.parametrize("recursive", [True, False])
def test_disk_files_ne_liste_aucun_fichier_derriere_un_lien(
    tmp_path: Path, recursive: bool
) -> None:
    tree = _linked_governance(tmp_path)
    files = DiskFiles(tree.root)
    expected = ["governance/tags/pii.yaml"]
    if recursive:
        expected.append("governance/tags/sous/a.yaml")
    assert files.files_in("governance/tags", ".yaml", recursive=recursive) == expected
    # Un dossier lui-même lié, ou atteint à travers un dossier lié : vide.
    assert (tree.root / "governance/certifications/dehors.yaml").is_file()
    assert files.files_in("governance/certifications", ".yaml", recursive=recursive) == []
    assert files.files_in("governance/tags/lie", ".yaml", recursive=recursive) == []


def test_disk_files_ne_lit_aucun_fichier_derriere_un_lien(tmp_path: Path) -> None:
    tree = _linked_governance(tmp_path)
    files = DiskFiles(tree.root)
    assert files.is_file("governance/tags/pii.yaml")
    assert files.read_text("governance/tags/pii.yaml") == "label: PII\n"
    for rel in (
        "governance/tags/secret.yaml",
        "governance/tags/interne.yaml",
        "governance/tags/casse.yaml",
        "governance/tags/lie/dehors.yaml",
        "governance/certifications/dehors.yaml",
    ):
        assert not files.is_file(rel), rel
        with pytest.raises(OSError):
            files.read_text(rel)


def test_gouvernance_ne_lit_pas_un_tag_derriere_un_lien(tmp_path: Path) -> None:
    tree = _linked_governance(tmp_path)
    assert [tag.id for tag in read_tags(tree.root)] == ["pii", "sous/a"]


@pytest.mark.parametrize(
    "tag_id",
    ["secret", "interne", "casse", "lie/dehors"],
    ids=["absolu", "interne", "casse", "dossier"],
)
def test_gouvernance_n_ecrit_ni_ne_supprime_a_travers_un_lien(tmp_path: Path, tag_id: str) -> None:
    """Tickets 280c9dc9 et 15e80eea : écrire ou supprimer un tag dont le fichier est un
    lien, ou est atteint à travers un dossier lié, ne touche rien hors de l'arbre."""
    tree = _linked_governance(tmp_path)
    with pytest.raises(LinkedPathError):
        write_tag(tree.root, Tag(id=tag_id, description="PWNED"))
    assert delete_tag(tree.root, tag_id) is False
    assert tree.intact()
    assert (tree.root / "governance/tags/pii.yaml").read_text() == "label: PII\n"
    # Un tag ordinaire s'écrit et se supprime toujours.
    write_tag(tree.root, Tag(id="neuf", description="ok"))
    assert delete_tag(tree.root, "neuf") is True


def test_contrat_lu_par_un_agent_derriere_un_lien_absent(tmp_path: Path) -> None:
    """Ticket 15e80eea : la surface MCP des contrats lit ses fichiers sans passer par
    l'écran ; un fichier lié, ou atteint à travers un dossier lié, est absent pour elle."""
    tree = linked_tree(
        tmp_path,
        files={"contrats/d.api.contrat.yaml": "cle: API\n"},
        links={"contrats/d.api.v1.version.yaml": "{secret}", "contrats/lie": "{outside}"},
    )
    assert _file(tree.root, "contrats/d.api.v1.version.yaml", bytes) is None
    assert _file(tree.root, "contrats/lie/secret.env", bytes) is None
    found = _file(tree.root, "contrats/d.api.contrat.yaml", bytes)
    assert found is not None and found.content == b"cle: API\n"
