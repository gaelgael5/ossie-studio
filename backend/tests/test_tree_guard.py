"""Aucun lien symbolique d'un dépôt n'est suivi (tickets 280c9dc9, 15e80eea, dc80d3d8) :
la garde commune aux lectures et aux écritures, éprouvée sur de vrais liens."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from ossie_studio.cartographie.decision import (
    decision_path,
    delete_decision,
    new_decision_xml,
    save_decision,
)
from ossie_studio.cartographie.diagram import (
    Diagram,
    Graphic,
    delete_diagram,
    diagram_path,
    graphic_path,
    rules_path,
    save_diagram,
)
from ossie_studio.cartographie.dmn_settings import DMN_SETTINGS_PATH, write_dmn_settings
from ossie_studio.cartographie.process import (
    delete_process,
    new_process_xml,
    process_path,
    save_process,
)
from ossie_studio.cartographie.sequence import (
    delete_sequence,
    new_annex,
    new_sequence_mermaid,
    save_sequence,
    sequence_path,
)
from ossie_studio.contrats.files import create_files_version
from ossie_studio.contrats.format import (
    FORMAT_FILES,
    Contract,
    ContractError,
    contract_file,
    files_content_file,
    save_contract,
)
from ossie_studio.governance import classification_rules, tag_rules
from ossie_studio.governance.relation_profiles import (
    RelationProfile,
    delete_profile,
    profile_path,
    write_profile,
)
from ossie_studio.governance.repo import Tag, delete_tag, read_tags, write_tag
from ossie_studio.imports.contracts import create_contract as create_import_contract
from ossie_studio.imports.contracts import delete_contract as delete_import_contract
from ossie_studio.imports.declaration import ImportDeclaration
from ossie_studio.imports.errors import ImportsError
from ossie_studio.imports.files import delete_import, write_import
from ossie_studio.imports.provenance import write_created
from ossie_studio.mcp_surface.contrat_documents import ContratStore, _file, locate_contrat
from ossie_studio.mcp_surface.document_type_base import DocumentError
from ossie_studio.repo_files import DiskFiles
from ossie_studio.schema_extend import extend_path_of, read_extend, write_sections
from ossie_studio.sources.module_views import module_view_path, store_module_link
from ossie_studio.tree_guard import (
    LinkedPathError,
    crosses_link,
    crosses_link_to,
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


def test_crosses_link_to_supprimer_le_lien_lui_meme(tmp_path: Path) -> None:
    """Ticket 15e80eea (décision de Gael du 11/12/2026) : pour une suppression, seul le
    chemin jusqu'au lien compte ; un dossier parent lié, une sortie de la racine ou la
    racine elle-même restent refusés."""
    root = tmp_path / "vue"
    (root / "governance").mkdir(parents=True)
    outside = tmp_path / "dehors"
    outside.mkdir()
    os.symlink(str(outside / "secret.env"), root / "governance" / "regles.yaml")
    os.symlink(str(outside), root / "lie")
    link = root / "governance" / "regles.yaml"
    assert crosses_link_to(root, link)  # écrire : refusé
    assert not crosses_link_to(root, link, itself=False)  # supprimer : permis
    assert crosses_link_to(root, root / "lie" / "a.yaml", itself=False)
    assert crosses_link_to(root, root / "governance" / "..", itself=False)
    assert crosses_link_to(root, tmp_path / "ailleurs.yaml", itself=False)
    assert crosses_link_to(root, root, itself=False)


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


# --- Écrivains directs (ticket cfe61975) ------------------------------------------------------
#
# Six écrivains n'écrivaient pas par `roundtrip.write_document` et ne passaient par aucune
# garde : `Path.write_text` suivait le lien, jusqu'à un fichier hors de la vue. Chacun est
# éprouvé sur un arbre extrait par git, sous les trois formes : fichier lié vers une cible
# absente (créée hors de la vue), fichier lié vers une cible existante (écrasée), dossier
# parent lié. Une forme qui n'atteint pas l'écriture (un contrôle la refuse avant) n'est pas
# jouée pour cet écrivain.

_CTR_KEY = "CTR-LIEN"
_NOW = "2026-12-11T10:00:00Z"


def _seed_contract(root: Path) -> None:
    contract = Contract(key=_CTR_KEY, name="Contrat lié", format=FORMAT_FILES, domain="tests")
    assert save_contract(root, contract, create=True) == []


def _seeded_tree(
    tmp_path: Path, seed: Callable[[Path], object] | None, links: dict[str, str]
) -> LinkedTree:
    """L'arbre extrait par git avec `links`, et les fichiers que `seed` écrit dans un
    dossier ordinaire (un contrat déjà présent, par exemple)."""
    # Un fichier au moins : git refuse un commit vide.
    files: dict[str, str] = {"LISEZMOI.txt": "vue\n"}
    if seed is not None:
        seeded = tmp_path / "graine"
        seeded.mkdir()
        seed(seeded)
        files |= {
            p.relative_to(seeded).as_posix(): p.read_text(encoding="utf-8")
            for p in seeded.rglob("*")
            if p.is_file()
        }
    return linked_tree(
        tmp_path, files=files, links=links, outside_files={"existant.txt": "DEHORS\n"}
    )


_EMPTY_MODEL = Diagram(
    id="MOD-VIDE", rules=rules_path("standard"), graphic=graphic_path("vide"), name="Vide"
)

# Écrivain -> (fichier écrit, fonction d'écriture selon `create`, graine, formes jouées).
_DIRECT_WRITERS: dict[str, tuple[str, Callable[[Path, bool], object], Any, tuple[str, ...]]] = {
    "processus": (
        process_path("PRC-X"),
        lambda root, create: save_process(
            root, "PRC-X", new_process_xml("PRC-X", "X"), create=create
        ),
        None,
        ("cible_absente", "cible_existante", "dossier_parent"),
    ),
    "decision": (
        decision_path("DEC-X"),
        lambda root, create: save_decision(
            root, "DEC-X", new_decision_xml("DEC-X", "X"), create=create
        ),
        None,
        ("cible_absente", "cible_existante", "dossier_parent"),
    ),
    "sequence": (
        sequence_path("SEQ-X"),
        lambda root, create: save_sequence(
            root, "SEQ-X", new_sequence_mermaid(), new_annex("X"), create=create
        ),
        None,
        ("cible_absente", "cible_existante", "dossier_parent"),
    ),
    # Le fichier de règles n'est écrit que s'il manque : une cible existante n'est pas
    # réécrite, la forme n'est pas jouée.
    "regles_d_un_modele": (
        rules_path("standard"),
        lambda root, _create: save_diagram(root, "vide", _EMPTY_MODEL, Graphic(), create=True),
        None,
        ("cible_absente", "dossier_parent"),
    ),
    "reglages_dmn": (
        DMN_SETTINGS_PATH,
        lambda root, _create: write_dmn_settings(
            root, {"admis": {"decision": ["Principle"]}, "styles": {}}
        ),
        None,
        ("cible_absente", "cible_existante", "dossier_parent"),
    ),
    # Le dossier `contrats/` porte aussi le manifeste : lié, le contrat est introuvable
    # avant toute écriture ; la forme n'est pas jouée.
    "contrat_de_fichiers": (
        contract_file("tests", _CTR_KEY, files_content_file("1.0")),
        lambda root, _create: create_files_version(root, _CTR_KEY, "1.0", now=_NOW),
        _seed_contract,
        ("cible_absente", "cible_existante"),
    ),
}

_CASES = [
    pytest.param(name, form, id=f"{name}-{form}")
    for name, (_rel, _write, _seed, forms) in _DIRECT_WRITERS.items()
    for form in forms
]


@pytest.mark.parametrize(("writer", "form"), _CASES)
def test_ecrivain_direct_n_ecrit_jamais_a_travers_un_lien(
    tmp_path: Path, writer: str, form: str
) -> None:
    """Ticket cfe61975 : le fichier écrit, lié (cible absente ou existante), ou atteint à
    travers un dossier lié, est refusé ; rien n'est créé ni écrasé hors de la vue. Par la
    route, le refus devient `draft_path_invalid` (`DraftWorkdir.commit_to_branch`)."""
    rel, write, seed, _forms = _DIRECT_WRITERS[writer]
    link, target = {
        "cible_absente": (rel, "{outside}/cree.txt"),
        "cible_existante": (rel, "{outside}/existant.txt"),
        "dossier_parent": (rel.rsplit("/", 1)[0], "{outside}"),
    }[form]
    tree = _seeded_tree(tmp_path, seed, {link: target})
    # Une cible existante se modifie (create=False) ; les autres formes se créent.
    with pytest.raises((LinkedPathError, ContractError)) as refused:
        write(tree.root, form != "cible_existante")
    if isinstance(refused.value, ContractError):
        assert refused.value.code == "draft_path_invalid"
    assert tree.intact()


@pytest.mark.parametrize("writer", list(_DIRECT_WRITERS))
def test_ecrivain_direct_ecrit_toujours_un_fichier_ordinaire(tmp_path: Path, writer: str) -> None:
    """Ticket cfe61975, critère 2 : sans lien, chaque écrivain écrit comme avant."""
    rel, write, seed, _forms = _DIRECT_WRITERS[writer]
    tree = _seeded_tree(tmp_path, seed, {})
    write(tree.root, True)
    assert (tree.root / rel).is_file()
    assert tree.intact()


@pytest.mark.parametrize(
    ("rel", "remove"),
    [
        (process_path("PRC-X"), lambda root: delete_process(root, "PRC-X")),
        (decision_path("DEC-X"), lambda root: delete_decision(root, "DEC-X")),
        (sequence_path("SEQ-X"), lambda root: delete_sequence(root, "SEQ-X")),
        (diagram_path("vide"), lambda root: delete_diagram(root, "vide")),
    ],
    ids=["processus", "decision", "sequence", "modele"],
)
def test_suppression_ne_passe_pas_par_un_dossier_lie(
    tmp_path: Path, rel: str, remove: Callable[[Path], None]
) -> None:
    """Défaut voisin vu en corrigeant cfe61975 : supprimer un document dont le dossier
    est un lien supprimait le fichier de même nom hors de la vue (`unlink` suit les
    dossiers liés). Refusé, rien n'est supprimé dehors."""
    name = rel.rsplit("/", 1)[1]
    tree = linked_tree(
        tmp_path,
        files={},
        links={rel.rsplit("/", 1)[0]: "{outside}"},
        outside_files={name: "DEHORS\n"},
    )
    with pytest.raises(LinkedPathError):
        remove(tree.root)
    assert tree.intact()


# --- Suppressions directes de la gouvernance et des extensions (ticket 792a7773) ------------------


@pytest.mark.parametrize(
    ("rel", "remove"),
    [
        (
            classification_rules.rule_path("r-x"),
            lambda root: classification_rules.delete_classification_rule(root, "r-x"),
        ),
        (
            classification_rules.BUILTIN_STATE_FILE,
            lambda root: classification_rules.write_builtin_disabled(root, set()),
        ),
        (
            classification_rules.CLASSIFICATION_REMOVALS_FILE,
            lambda root: classification_rules.write_classification_removals(root, []),
        ),
        (tag_rules.rule_path("r-x"), lambda root: tag_rules.delete_tag_rule(root, "r-x")),
        (tag_rules.BUILTIN_STATE_FILE, lambda root: tag_rules.write_builtin_disabled(root, set())),
        (tag_rules.TAG_REMOVALS_FILE, lambda root: tag_rules.write_tag_removals(root, [])),
        (profile_path("p-x"), lambda root: delete_profile(root, "p-x")),
        (
            extend_path_of("schemas/x.schema.yaml"),
            lambda root: write_sections(root, "schemas/x.schema.yaml", {"a": None}),
        ),
    ],
    ids=[
        "regle_classification",
        "classification_fournies_desactivees",
        "classification_retraits",
        "regle_tag",
        "tags_fournis_desactives",
        "tag_retraits",
        "profil_relations",
        "extension_schema",
    ],
)
def test_suppression_directe_ne_passe_pas_par_un_dossier_lie(
    tmp_path: Path, rel: str, remove: Callable[[Path], None]
) -> None:
    """Ticket 792a7773 : ces suppressions ne passaient par aucun contrôle ; un dossier
    parent lié faisait supprimer le fichier de même nom hors de la vue. Refusé, rien
    n'est supprimé dehors. (Le contenu dehors est un objet YAML : l'extension de schéma
    le lisait, puis le supprimait une fois sa dernière section retirée.)"""
    name = rel.rsplit("/", 1)[1]
    tree = linked_tree(
        tmp_path,
        files={},
        links={rel.rsplit("/", 1)[0]: "{outside}"},
        outside_files={name: "a: 1\n"},
    )
    with pytest.raises(LinkedPathError):
        remove(tree.root)
    assert tree.intact()


def test_profil_de_relations_ne_cree_rien_par_un_dossier_lie(tmp_path: Path) -> None:
    """Ticket 792a7773 : `write_profile` créait le dossier des profils avant l'écriture
    contrôlée, donc hors de la vue quand `governance` est un lien (et, hors brouillon,
    y écrivait le profil). Refusé, rien n'est créé dehors."""
    tree = linked_tree(tmp_path, files={}, links={"governance": "{outside}"})
    with pytest.raises(LinkedPathError):
        write_profile(tree.root, RelationProfile(id="p-x", name="P", rules=()))
    assert not (tree.outside / "relation-profiles").exists()
    assert tree.intact()


def test_extension_de_schema_liee_n_est_pas_lue(tmp_path: Path) -> None:
    """Ticket 792a7773, défaut voisin : le fichier d'extension était lu à travers un lien
    (son contenu, pris dehors, s'affichait comme extension du schéma). Il n'existe pas."""
    rel = extend_path_of("schemas/x.schema.yaml")
    tree = linked_tree(tmp_path, files={}, links={rel: "{secret}"})
    (tree.secret).write_text("a: secret\n", encoding="utf-8")
    tree.outside_files["secret.env"] = "a: secret\n"
    assert read_extend(tree.root, "schemas/x.schema.yaml") == {}
    assert tree.intact()


# --- Autres écrivains directs (ticket bed6872e) -----------------------------------------------

_LINK = {"from": {"side": "top", "at": 0.5}, "to": "auto"}
_IMPORT = ImportDeclaration("poids", "Poids", "csv", separator=";")
_IMPORT_CSV = b"code;nom\nA;Alpha\n"
_IMPORT_TEMPLATE = '{"code": $.code, "nom": $.nom}'
_IMPORT_OPENAPI = (
    "openapi: 3.1.0\ninfo:\n  title: API\n  version: 1.0.0\npaths:\n  /a:\n    get:\n"
    "      responses:\n        '200':\n          description: ok\n"
)


def _write_contract_document(root: Path) -> None:
    content = {
        "domaine": "tests",
        "cle": _CTR_KEY,
        "nom": "Contrat lié",
        "format": FORMAT_FILES,
        "documents": [{"cle": "guide", "sujet": "Le guide"}],
    }
    ContratStore().write(root, locate_contrat(root, {"key": _CTR_KEY}), content, create=False)


# Écrivain -> (chemin lié, fonction d'écriture, graine). Le lien vise une cible absente
# hors de la vue ; les formes « dossier » visent le dossier qui contient le fichier.
_MORE_WRITERS: dict[str, tuple[str, Callable[[Path], object], Any]] = {
    "lien_d_un_module-fichier": (
        module_view_path("crm", "app"),
        lambda root: store_module_link(
            root, module_view_path("crm", "app"), "module-lib.schema.yaml", _LINK
        ),
        None,
    ),
    "lien_d_un_module-dossier": (
        module_view_path("crm", "app").rsplit("/", 1)[0],
        lambda root: store_module_link(
            root, module_view_path("crm", "app"), "module-lib.schema.yaml", _LINK
        ),
        None,
    ),
    "import-modele": (
        "r/imports/poids.jslt",
        lambda root: write_import(
            root, "r/imports", _IMPORT, _IMPORT_TEMPLATE, _IMPORT_CSV, create=True
        ),
        None,
    ),
    "import-exemple": (
        "r/imports/poids.exemple.csv",
        lambda root: write_import(
            root, "r/imports", _IMPORT, _IMPORT_TEMPLATE, _IMPORT_CSV, create=True
        ),
        None,
    ),
    "import-dossier": (
        "r/imports",
        lambda root: write_import(
            root, "r/imports", _IMPORT, _IMPORT_TEMPLATE, _IMPORT_CSV, create=True
        ),
        None,
    ),
    "provenance-fichier": (
        "r/imports/poids.provenance.yaml",
        lambda root: write_created(root, "r/imports", "poids", {"A"}),
        None,
    ),
    "provenance-dossier": (
        "r/imports",
        lambda root: write_created(root, "r/imports", "poids", {"A"}),
        None,
    ),
    "contrat_d_import-dossier": (
        "contrats-imports",
        lambda root: create_import_contract(
            root, "CTR-IMP", "Imp", "v1", "api.yaml", _IMPORT_OPENAPI.encode()
        ),
        None,
    ),
    "document_redige_par_l_agent-fichier": (
        contract_file("tests", _CTR_KEY, "documents/guide.md"),
        _write_contract_document,
        _seed_contract,
    ),
}


@pytest.mark.parametrize("writer", list(_MORE_WRITERS))
def test_autre_ecrivain_n_ecrit_jamais_a_travers_un_lien(tmp_path: Path, writer: str) -> None:
    """Ticket bed6872e : un fichier lié vers une cible absente, ou un dossier lié, est
    refusé ; rien n'est créé hors de la vue."""
    rel, write, seed = _MORE_WRITERS[writer]
    target = "{outside}" if writer.endswith("-dossier") else "{outside}/cree.txt"
    tree = _seeded_tree(tmp_path, seed, {rel: target})
    with pytest.raises((LinkedPathError, ContractError, DocumentError)):
        write(tree.root)
    assert tree.intact()


@pytest.mark.parametrize("writer", sorted({w.rsplit("-", 1)[0] for w in _MORE_WRITERS}))
def test_autre_ecrivain_ecrit_toujours_un_fichier_ordinaire(tmp_path: Path, writer: str) -> None:
    """Ticket bed6872e, critère 2 : sans lien, chaque écrivain écrit comme avant."""
    name = next(w for w in _MORE_WRITERS if w.startswith(writer + "-"))
    rel, write, seed = _MORE_WRITERS[name]
    tree = _seeded_tree(tmp_path, seed, {})
    write(tree.root)
    assert (tree.root / rel).exists()
    assert tree.intact()


def _seeded_import(root: Path) -> None:
    write_import(root, "r/imports", _IMPORT, _IMPORT_TEMPLATE, _IMPORT_CSV, create=True)
    write_created(root, "r/imports", "poids", {"A"})


@pytest.mark.parametrize(
    "remove",
    [
        lambda root: delete_import(root, "r/imports", "poids"),
        lambda root: write_created(root, "r/imports", "poids", set()),
    ],
    ids=["import", "provenance"],
)
def test_suppression_d_un_import_ne_passe_pas_par_un_dossier_lie(
    tmp_path: Path, remove: Callable[[Path], None]
) -> None:
    """Ticket bed6872e : le dossier des imports est un lien vers un dossier du serveur qui
    porte les mêmes noms de fichiers ; la suppression ne les touche pas."""
    seeded = tmp_path / "graine"
    seeded.mkdir()
    _seeded_import(seeded)
    names = {p.name: p.read_text(encoding="utf-8") for p in (seeded / "r/imports").iterdir()}
    tree = linked_tree(
        tmp_path, files={"LISEZMOI.txt": "vue\n"}, links={"r/imports": "{outside}"},
        outside_files=names,
    )  # fmt: skip
    with pytest.raises((LinkedPathError, ImportsError)):
        remove(tree.root)
    assert tree.intact()


def test_suppression_d_un_contrat_d_import_ne_passe_pas_par_un_dossier_lie(
    tmp_path: Path,
) -> None:
    """Ticket bed6872e : `contrats-imports/` est un lien vers un dossier du serveur qui
    porte un contrat de même clé ; le supprimer ne retire pas ce dossier."""
    seeded = tmp_path / "graine"
    seeded.mkdir()
    create_import_contract(seeded, "CTR-IMP", "Imp", "v1", "api.yaml", _IMPORT_OPENAPI.encode())
    tree = linked_tree(
        tmp_path, files={"LISEZMOI.txt": "vue\n"}, links={"contrats-imports": "{outside}/ci"}
    )
    shutil.copytree(seeded / "contrats-imports", tree.outside / "ci")
    with pytest.raises(LinkedPathError):
        delete_import_contract(tree.root, "CTR-IMP")
    assert (tree.outside / "ci" / "ctr-imp" / "contrat.yaml").is_file()
