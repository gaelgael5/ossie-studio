"""Plus de trigramme sur les objets de la cartographie (ticket cbd86bc0, phase 3 de l'epic
2908ef8e) : l'ancien `_key` (ticket 77a0c330) n'est plus lu, plus écrit, refusé quand un
agent ou un import le donne encore (Gael 11/12/2026 : « Refuser »), et retiré des fichiers
en une passe à la première écriture du brouillon (`trigram_cleanup.py`). Le trigramme des
types (`x-trigram`) est testé dans `test_cartographie_type_trigram.py`."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.diagram import model_document
from ossie_studio.cartographie.import_target import target_of
from ossie_studio.cartographie.model import (
    CartoObject,
    CartoType,
    object_document_schema,
    object_path,
)
from ossie_studio.cartographie.space import read_cartographie, save_object
from ossie_studio.cartographie.trigram_cleanup import remove_object_trigrams, without_object_trigram
from ossie_studio.doc_index.extract import index_file
from ossie_studio.drafts.migrations import AFTER_WRITE, BEFORE_WRITE
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface.document_type_base import DocumentError, Location
from ossie_studio.mcp_surface.document_type_stores import CartoObjectStore

TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "processus": ("Processus", "BusinessProcess"),
    "acces": ("Accès", "Access"),
}
# Ordre et style volontairement différents de ceux qu'écrirait Ossie (clés non triées,
# commentaire, guillemets) : le retrait ne doit faire bouger que la ligne `_key`.
MDM_FILE = (
    "# écrit à la main\n"
    "cle: APP-MDM\n"
    "_key: MDM\n"
    "type: application\n"
    "nom: 'Référentiel MDM'\n"
    "documentation: |\n"
    "  Le champ _key: n'est plus lu.\n"
    "proprietes:\n"
    "  criticite: haute\n"
)
MDM_DOC = "Le champ _key: n'est plus lu.\n"
MDM_CLEAN = MDM_FILE.replace("_key: MDM\n", "")
VENTE_FILE = "cle: PRC-VENTE\ntype: processus\nnom: Vente\n"
RELATION_FILE = (
    "cle: REL-VENTE-MDM\n_key: VMD\ntype: acces\nsource: processus/PRC-VENTE\n"
    "cible: application/APP-MDM\nnom: Lit\n"
)
# `_key` cité dans le texte, sans être une clé du fichier : le fichier ne bouge pas.
CITED_FILE = "cle: PRC-CITE\ntype: processus\nnom: Cite\ndocumentation: 'ancien _key: ABC'\n"


def _write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _text(root: Path, rel: str) -> str:
    return (root / rel).read_text(encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for slug, (title, arch) in TYPES.items():
        _write(
            tmp_path,
            f"cartographie/types/{slug}.schema.yaml",
            f"title: {title}\nx-archimate: {arch}\nx-trigram: {slug[:3].upper()}\ntype: object\n"
            "properties:\n  criticite:\n    type: string\n",
        )
    _write(tmp_path, object_path("application", "APP-MDM"), MDM_FILE)
    _write(tmp_path, object_path("processus", "PRC-VENTE"), VENTE_FILE)
    _write(tmp_path, object_path("acces", "REL-VENTE-MDM"), RELATION_FILE)
    _write(tmp_path, object_path("processus", "PRC-CITE"), CITED_FILE)
    return tmp_path


# --- Lecture et écriture ------------------------------------------------------------------


def test_read_cartographie_old_key_in_file_reports_no_problem_on_it(root: Path) -> None:
    space = read_cartographie(root)
    assert "application/APP-MDM" in space.objects
    mdm = object_path("application", "APP-MDM")
    assert [p for p in space.problems if p.path == mdm] == []


def test_save_object_on_file_with_old_key_drops_it(root: Path) -> None:
    obj = CartoObject("APP-MDM", "application", "Référentiel MDM", MDM_DOC, {"criticite": "haute"})
    save_object(root, obj, create=False)
    assert "_key: MDM" not in _text(root, object_path("application", "APP-MDM"))


def test_object_document_schema_has_no_old_key() -> None:
    schema = object_document_schema(
        CartoType(slug="application", title="Application", archimate="ApplicationComponent"),
        catalog().get("ApplicationComponent"),
    )
    assert "_key" not in schema["properties"]


def test_index_object_has_no_trigram_field() -> None:
    indexed = index_file(object_path("application", "APP-MDM"), MDM_FILE.encode())
    assert "trigram" not in indexed.documents[0].fields["object"]


def test_model_document_never_sends_old_key_to_component(root: Path) -> None:
    # Le contrat d'urban-archimate (`$defs/objet`) refuse toute clé inconnue.
    space = read_cartographie(root)
    assert "_key" not in model_document(space, space.objects["application/APP-MDM"][1])


# --- Écrivains qui donnent encore `_key` : refusés ------------------------------------------


def _location(type_slug: str, key: str) -> Location:
    return Location("carto_objet", {"type": type_slug, "key": key}, object_path(type_slug, key))


@pytest.mark.parametrize("value", ["MDM", "", None])
def test_mcp_write_with_old_key_refused_and_file_unchanged(root: Path, value: object) -> None:
    content = {"cle": "PRC-VENTE", "type": "processus", "nom": "Vente renommée", "_key": value}
    with pytest.raises(DocumentError) as exc:
        CartoObjectStore().write(root, _location("processus", "PRC-VENTE"), content, create=False)
    assert (exc.value.code, exc.value.field) == ("write_content_invalid", "$._key")
    assert "x-trigram" in exc.value.message and "Retirer _key" in exc.value.message
    assert _text(root, object_path("processus", "PRC-VENTE")) == VENTE_FILE


def test_mcp_read_object_never_shows_old_key(root: Path) -> None:
    found = CartoObjectStore().read(root, _location("application", "APP-MDM"))
    assert found is not None
    assert "_key" not in found.content and found.content["cle"] == "APP-MDM"
    # La version reste l'empreinte du fichier, celle que l'écriture compare.
    assert found.version == git_blob_sha(MDM_FILE.encode())


def test_mcp_write_without_old_key_accepted(root: Path) -> None:
    content = {"cle": "PRC-VENTE", "type": "processus", "nom": "Vente renommée"}
    CartoObjectStore().write(root, _location("processus", "PRC-VENTE"), content, create=False)
    assert "nom: Vente renommée\n" in _text(root, object_path("processus", "PRC-VENTE"))


def test_import_line_with_old_key_refused_on_that_field(root: Path) -> None:
    target = target_of(read_cartographie(root), "application")
    line = {"cle": "APP-CRM", "nom": "CRM", "_key": "CRM", "proprietes": {"criticite": "basse"}}
    problems = target.check([target.normalize(line)])
    assert problems, "une ligne qui rend _key doit être refusée"
    assert any("_key" in p.field and "x-trigram" in p.detail for p in problems), problems


def test_import_line_without_old_key_compares_equal_to_cleaned_object(root: Path) -> None:
    target = target_of(read_cartographie(root), "application")
    line = {"cle": "APP-MDM", "nom": "Référentiel MDM", "documentation": MDM_DOC,
            "proprietes": {"criticite": "haute"}}  # fmt: skip
    assert target.normalize(line) in target.current()


# --- Nettoyage des fichiers en une passe ----------------------------------------------------


def test_remove_object_trigrams_drops_only_the_key_line_everywhere(root: Path) -> None:
    remove_object_trigrams(root)
    assert _text(root, object_path("application", "APP-MDM")) == MDM_CLEAN
    assert _text(root, object_path("acces", "REL-VENTE-MDM")) == RELATION_FILE.replace(
        "_key: VMD\n", ""
    )


def test_remove_object_trigrams_leaves_other_files_untouched(root: Path) -> None:
    untouched = [object_path("processus", "PRC-VENTE"), object_path("processus", "PRC-CITE")]
    for rel in untouched:
        os.utime(root / rel, (1_000_000, 1_000_000))
    remove_object_trigrams(root)
    assert _text(root, untouched[0]) == VENTE_FILE
    assert _text(root, untouched[1]) == CITED_FILE
    # Pas même réécrits à l'identique : seul un fichier qui porte `_key` est touché.
    assert all((root / rel).stat().st_mtime == 1_000_000 for rel in untouched)


def test_remove_object_trigrams_second_run_changes_nothing(root: Path) -> None:
    remove_object_trigrams(root)
    rel = object_path("application", "APP-MDM")
    os.utime(root / rel, (1_000_000, 1_000_000))
    remove_object_trigrams(root)
    assert _text(root, rel) == MDM_CLEAN
    assert (root / rel).stat().st_mtime == 1_000_000


def test_remove_object_trigrams_skips_unreadable_and_linked_files(
    root: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    broken = "cle: APP-KO\n_key: KOO\nnom: [pas fermé\n"
    _write(root, object_path("application", "APP-KO"), broken)
    outside = tmp_path_factory.mktemp("dehors") / "serveur.yaml"
    outside.write_text("cle: APP-LIEN\n_key: LIE\n", encoding="utf-8")
    (root / object_path("application", "APP-LIEN")).symlink_to(outside)
    remove_object_trigrams(root)
    assert _text(root, object_path("application", "APP-KO")) == broken
    assert outside.read_text(encoding="utf-8") == "cle: APP-LIEN\n_key: LIE\n"
    assert _text(root, object_path("application", "APP-MDM")) == MDM_CLEAN


def test_remove_object_trigrams_without_objects_dir_does_nothing(tmp_path: Path) -> None:
    remove_object_trigrams(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_remove_object_trigrams_registered_after_each_draft_write() -> None:
    # Après, jamais avant : nettoyé avant, le fichier qu'un agent écrit aurait changé de
    # version au moment de la comparer (refus « version périmée » sans fin).
    assert remove_object_trigrams in AFTER_WRITE
    assert remove_object_trigrams not in BEFORE_WRITE


# Valeurs que deux lecteurs YAML ne lisent pas pareil : une relecture complète les réécrivait
# (`yes` → `true`, `010` → `8`, `1:30` → `90`, `~` → vide, date entre guillemets).
TRICKY = (
    "cle: APP-PIEGE\n_key: PGE\ntype: application\nnom: Piège\nproprietes:\n"
    "  a: yes\n  b: on\n  c: 010\n  d: 1:30\n  e: 1.10\n  f: ~\n  g: 2024-01-05\n"
    "  h:\n  - un\n  - 'deux'\n  i: 1e3\n  j: 0x1F\n"
)


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_remove_object_trigrams_keeps_every_other_byte(root: Path, eol: str) -> None:
    rel = object_path("application", "APP-PIEGE")
    (root / rel).write_bytes(TRICKY.replace("\n", eol).encode())
    remove_object_trigrams(root)
    expected = TRICKY.replace("_key: PGE\n", "").replace("\n", eol)
    assert (root / rel).read_bytes() == expected.encode()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("cle: A\n_key: 'AAA'  # note\nnom: A\n", "cle: A\nnom: A\n"),
        ("cle: A\nnom: A\n_key: AAA", "cle: A\nnom: A\n"),
        # Formes que le retrait de la ligne ne couvre pas : réécriture habituelle.
        ("{cle: A, _key: AAA, nom: A}\n", "{cle: A, nom: A}\n"),
        ("cle: A\n_key: |\n  AAA\nnom: A\n", "cle: A\nnom: A\n"),
    ],
)
def test_without_object_trigram_unusual_forms(text: str, expected: str) -> None:
    assert without_object_trigram("a.yaml", text) == expected


@pytest.mark.parametrize(
    "text",
    ["cle: A\nnom: A\n", "cle: A\ndocumentation: '_key: AAA'\n", "cle: [pas fermé\n_key: A\n"],
)
def test_without_object_trigram_nothing_to_remove(text: str) -> None:
    assert without_object_trigram("a.yaml", text) is None
