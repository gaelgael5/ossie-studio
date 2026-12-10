"""Trigramme des objets de la cartographie (`_key`, ticket 77a0c330, epic 2908ef8e) :
propriété de base de tout objet, relations comprises ; trois lettres A-Z (saisie mise en
majuscules) ; facultative dans ce lot ; unique dans toute la cartographie de la vue ;
gardée par les écritures qui ne la donnent pas ; signalée en double par la validation ;
jamais transmise au composant `urban-archimate`."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.diagram import model_document
from ossie_studio.cartographie.errors import CartographieError, Problem
from ossie_studio.cartographie.import_target import target_of
from ossie_studio.cartographie.model import (
    CartoObject,
    normalized_trigram,
    object_document_schema,
    object_path,
    parse_object,
)
from ossie_studio.cartographie.space import read_cartographie, save_object, save_objects
from ossie_studio.doc_index.extract import index_file
from ossie_studio.mcp_surface.document_type_base import Location
from ossie_studio.mcp_surface.document_type_stores import CartoObjectStore
from ossie_studio.mcp_surface.write_errors import translate

TYPES = {
    "application": ("Application", "ApplicationComponent"),
    "processus": ("Processus", "BusinessProcess"),
    "document-metier": ("Document métier", "BusinessObject"),
    "acces": ("Accès", "Access"),
}
MDM_FILE = "cle: APP-MDM\n_key: MDM\ntype: application\nnom: Référentiel MDM\n"
VENTE_FILE = "cle: PRC-VENTE\ntype: processus\nnom: Vente\n"
MDM_HOLDER = "Application APP-MDM (Référentiel MDM)"


def _write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for slug, (title, arch) in TYPES.items():
        _write(
            tmp_path,
            f"cartographie/types/{slug}.schema.yaml",
            f"title: {title}\nx-archimate: {arch}\ntype: object\n",
        )
    _write(tmp_path, object_path("application", "APP-MDM"), MDM_FILE)
    _write(tmp_path, object_path("processus", "PRC-VENTE"), VENTE_FILE)
    _write(
        tmp_path,
        object_path("document-metier", "OBJ-COMMANDE"),
        "cle: OBJ-COMMANDE\ntype: document-metier\nnom: Commande\n",
    )
    return tmp_path


def _text(root: Path, type_slug: str, key: str) -> str:
    return (root / object_path(type_slug, key)).read_text(encoding="utf-8")


def _problems(exc: pytest.ExceptionInfo[CartographieError]) -> list[Problem]:
    assert exc.value.code == "object_invalid"
    return exc.value.problems


def _app(key: str, trigram: str | None, name: str = "Une application") -> CartoObject:
    return CartoObject(key=key, type="application", name=name, trigram=trigram)


# --- Forme -------------------------------------------------------------------------------


def test_normalized_trigram_lowercase_with_blanks_uppercased() -> None:
    assert normalized_trigram("  mdm ") == "MDM"


def test_normalized_trigram_non_ascii_letter_not_uppercased_into_valid() -> None:
    # « ß ».upper() donne « SS » : passer en majuscules avant de vérifier la forme
    # ferait de « mß » le trigramme valide « MSS ».
    assert normalized_trigram("mß") == "mß"


def test_save_object_lowercase_trigram_written_uppercase_after_key(root: Path) -> None:
    save_object(root, _app("APP-CRM", " crm "), create=True)
    assert _text(root, "application", "APP-CRM").startswith("cle: APP-CRM\n_key: CRM\ntype:")
    assert parse_object(_text(root, "application", "APP-CRM")).trigram == "CRM"


def test_save_object_without_trigram_accepted_without_key_line(root: Path) -> None:
    save_object(root, _app("APP-CRM", None), create=True)
    assert "_key" not in _text(root, "application", "APP-CRM")


@pytest.mark.parametrize("given", ["MD", "MDMX", "M1M", "MDÉ", "mß", "M M"])
def test_save_object_malformed_trigram_refused_on_key_field(root: Path, given: str) -> None:
    with pytest.raises(CartographieError) as exc:
        save_object(root, _app("APP-CRM", given), create=True)
    assert [(p.code, p.field) for p in _problems(exc)] == [("object_trigram_invalid", "_key")]
    assert not (root / object_path("application", "APP-CRM")).exists()


# --- Unicité dans toute la cartographie ----------------------------------------------------


def test_save_object_process_with_trigram_of_application_refused_naming_it(root: Path) -> None:
    obj = CartoObject(key="PRC-ACHAT", type="processus", name="Achat", trigram="mdm")
    with pytest.raises(CartographieError) as exc:
        save_object(root, obj, create=True)
    found = _problems(exc)
    assert [(p.code, p.field, p.detail) for p in found] == [
        ("object_trigram_taken", "_key", MDM_HOLDER)
    ]


def test_save_object_relation_with_taken_trigram_refused_naming_holder(root: Path) -> None:
    relation = CartoObject(
        key="REL-VENTE-COMMANDE",
        type="acces",
        name="Écrit la commande",
        source="processus/PRC-VENTE",
        target="document-metier/OBJ-COMMANDE",
        trigram="MDM",
    )
    with pytest.raises(CartographieError) as exc:
        save_object(root, relation, create=True)
    assert [(p.code, p.detail) for p in _problems(exc)] == [("object_trigram_taken", MDM_HOLDER)]


def test_save_object_relation_with_free_trigram_written_in_relation(root: Path) -> None:
    relation = CartoObject(
        key="REL-VENTE-COMMANDE",
        type="acces",
        name="Écrit la commande",
        source="processus/PRC-VENTE",
        target="document-metier/OBJ-COMMANDE",
        trigram="vco",
    )
    save_object(root, relation, create=True)
    assert "_key: VCO\n" in _text(root, "acces", "REL-VENTE-COMMANDE")


def test_save_object_own_trigram_given_again_is_not_a_duplicate(root: Path) -> None:
    save_object(root, _app("APP-MDM", "MDM", name="MDM renommé"), create=False)
    assert parse_object(_text(root, "application", "APP-MDM")).trigram == "MDM"


def test_save_object_change_to_free_trigram_accepted(root: Path) -> None:
    save_object(root, _app("APP-MDM", "REF", name="Référentiel MDM"), create=False)
    assert parse_object(_text(root, "application", "APP-MDM")).trigram == "REF"


def test_save_object_change_to_taken_trigram_refused(root: Path) -> None:
    obj = CartoObject(key="PRC-VENTE", type="processus", name="Vente", trigram="MDM")
    with pytest.raises(CartographieError) as exc:
        save_object(root, obj, create=False)
    assert [p.code for p in _problems(exc)] == ["object_trigram_taken"]
    assert _text(root, "processus", "PRC-VENTE") == VENTE_FILE


# --- Gardé, vidé, octets inchangés --------------------------------------------------------


def test_save_object_trigram_not_given_keeps_existing(root: Path) -> None:
    # Panneau latéral d'un modèle, inspecteur, import : ils ne donnent pas le trigramme.
    save_object(root, _app("APP-MDM", None, name="Nouveau nom"), create=False)
    text = _text(root, "application", "APP-MDM")
    assert "_key: MDM\n" in text and "nom: Nouveau nom\n" in text


def test_save_object_empty_trigram_removes_key(root: Path) -> None:
    save_object(root, _app("APP-MDM", "", name="Référentiel MDM"), create=False)
    assert "_key" not in _text(root, "application", "APP-MDM")


def test_save_object_untouched_object_without_trigram_keeps_its_bytes(root: Path) -> None:
    save_object(root, _app("APP-CRM", "CRM"), create=True)
    obj = CartoObject(key="PRC-VENTE", type="processus", name="Vente")
    save_object(root, obj, create=False)
    assert _text(root, "processus", "PRC-VENTE") == VENTE_FILE


def test_save_object_yaml_boolean_words_round_trip_as_trigrams(root: Path) -> None:
    # YES et OFF sont des booléens en YAML 1.1 : sans guillemets, ils se reliraient True.
    save_object(root, _app("APP-OUI", "yes"), create=True)
    save_object(root, _app("APP-OFF", "off"), create=True)
    save_object(root, _app("APP-OUI", None, name="Renommée"), create=False)
    space = read_cartographie(root)
    assert space.objects["application/APP-OUI"][1].trigram == "YES"
    assert space.objects["application/APP-OFF"][1].trigram == "OFF"


# --- Lecture et validation avant publication -----------------------------------------------


def test_read_cartographie_hand_written_duplicate_reported_on_both_files(root: Path) -> None:
    _write(
        root,
        object_path("processus", "PRC-ACHAT"),
        "cle: PRC-ACHAT\n_key: MDM\ntype: processus\nnom: Achat\n",
    )
    found = {
        (p.path, p.detail)
        for p in read_cartographie(root).problems
        if p.code == "object_trigram_duplicate"
    }
    assert found == {
        (object_path("application", "APP-MDM"), "Processus PRC-ACHAT (Achat)"),
        (object_path("processus", "PRC-ACHAT"), MDM_HOLDER),
    }


def test_read_cartographie_hand_written_lowercase_trigram_reported(root: Path) -> None:
    _write(root, object_path("processus", "PRC-VENTE"), VENTE_FILE + "_key: vte\n")
    found = [p for p in read_cartographie(root).problems if p.code == "object_trigram_invalid"]
    assert [(p.path, p.field, p.detail) for p in found] == [
        (object_path("processus", "PRC-VENTE"), "_key", "vte")
    ]


def test_save_object_existing_duplicate_kept_unchanged_is_not_refused(root: Path) -> None:
    # Deux brouillons publiés chacun de leur côté : le doublon est signalé, et ne bloque
    # ni l'objet qui le porte déjà (valeur inchangée) ni les autres écritures.
    _write(
        root,
        object_path("processus", "PRC-ACHAT"),
        "cle: PRC-ACHAT\n_key: MDM\ntype: processus\nnom: Achat\n",
    )
    obj = CartoObject(key="PRC-ACHAT", type="processus", name="Achat renommé")
    save_object(root, obj, create=False)
    save_object(root, _app("APP-CRM", "CRM"), create=True)
    assert "_key: MDM\n" in _text(root, "processus", "PRC-ACHAT")


# --- Lot (import, MCP) ---------------------------------------------------------------------


def test_save_objects_swapping_two_trigrams_in_one_batch_accepted(root: Path) -> None:
    save_object(root, _app("APP-CRM", "CRM"), create=True)
    save_objects(
        root,
        [
            (_app("APP-MDM", "CRM", name="Référentiel MDM"), False),
            (_app("APP-CRM", "MDM"), False),
        ],
    )
    space = read_cartographie(root)
    assert space.objects["application/APP-MDM"][1].trigram == "CRM"
    assert space.objects["application/APP-CRM"][1].trigram == "MDM"


def test_save_objects_same_trigram_twice_in_batch_refused(root: Path) -> None:
    with pytest.raises(CartographieError) as exc:
        save_objects(root, [(_app("APP-A", "abc"), True), (_app("APP-B", "ABC"), True)])
    assert [p.code for p in _problems(exc)] == ["object_trigram_taken"]
    assert not (root / object_path("application", "APP-A")).exists()


def test_save_objects_trigram_taken_by_existing_object_refused(root: Path) -> None:
    with pytest.raises(CartographieError) as exc:
        save_objects(root, [(_app("APP-A", "MDM"), True)])
    assert [(p.code, p.detail) for p in _problems(exc)] == [("object_trigram_taken", MDM_HOLDER)]


def test_save_objects_object_without_trigram_keeps_existing_one(root: Path) -> None:
    # Le chemin d'un import : la ligne ne donne pas de trigramme, l'objet garde le sien.
    save_objects(root, [(_app("APP-MDM", None, name="Renommé par l'import"), False)])
    assert read_cartographie(root).objects["application/APP-MDM"][1].trigram == "MDM"


def test_publication_validation_duplicate_trigram_blocks_on_both_files(root: Path) -> None:
    from ossie_studio.doc_index.rules import CartoRule

    _write(
        root,
        object_path("processus", "PRC-ACHAT"),
        "cle: PRC-ACHAT\n_key: MDM\ntype: processus\nnom: Achat\n",
    )
    found = {
        (f.path, f.level)
        for f in CartoRule().check(root)
        if f.message_code == "object_trigram_duplicate"
    }
    assert found == {
        (object_path("application", "APP-MDM"), "error"),
        (object_path("processus", "PRC-ACHAT"), "error"),
    }


def test_import_line_without_trigram_compares_equal_to_object_with_one(root: Path) -> None:
    target = target_of(read_cartographie(root), "application")
    line = {"cle": "APP-MDM", "nom": "Référentiel MDM"}
    assert target.normalize(line) in target.current()


def test_import_line_trigram_normalized_like_the_file(root: Path) -> None:
    target = target_of(read_cartographie(root), "application")
    line = {"cle": "APP-CRM", "nom": "CRM", "_key": " crm"}
    assert target.normalize(line)["_key"] == "CRM"


# --- Surface MCP ---------------------------------------------------------------------------


def _location(type_slug: str, key: str) -> Location:
    return Location("carto_objet", {"type": type_slug, "key": key}, object_path(type_slug, key))


def test_mcp_read_object_returns_trigram(root: Path) -> None:
    found = CartoObjectStore().read(root, _location("application", "APP-MDM"))
    assert found is not None and found.content["_key"] == "MDM"


def test_mcp_schema_declares_trigram() -> None:
    from ossie_studio.cartographie.model import CartoType

    schema = object_document_schema(
        CartoType(slug="application", title="Application", archimate="ApplicationComponent"),
        catalog().get("ApplicationComponent"),
    )
    assert schema["properties"]["_key"] == {"type": "string", "pattern": "^[A-Z]{3}$"}


def _mcp_refusals(root: Path, content: dict[str, object], create: bool) -> list[dict[str, object]]:
    location = _location(str(content["type"]), str(content["cle"]))
    with pytest.raises(CartographieError) as exc:
        CartoObjectStore().write(root, location, content, create=create)
    refusals = translate(
        exc.value, base="$", content_path="$", content=content, standard="carto-objet",
        space=read_cartographie(root),
    )  # fmt: skip
    return [r.payload() for r in refusals]


def test_mcp_write_malformed_trigram_refused_with_expected_form(root: Path) -> None:
    content = {"cle": "APP-CRM", "type": "application", "nom": "CRM", "_key": "M1M"}
    [refusal] = _mcp_refusals(root, content, create=True)
    assert refusal["path"] == "$._key"
    assert "trois lettres" in str(refusal["message"])


def test_mcp_write_taken_trigram_refused_naming_holder(root: Path) -> None:
    content = {"cle": "PRC-VENTE", "type": "processus", "nom": "Vente", "_key": "mdm"}
    [refusal] = _mcp_refusals(root, content, create=False)
    assert refusal["path"] == "$._key"
    assert MDM_HOLDER in str(refusal["message"])


def test_mcp_write_without_trigram_keeps_it(root: Path) -> None:
    content = {"cle": "APP-MDM", "type": "application", "nom": "Renommé"}
    CartoObjectStore().write(root, _location("application", "APP-MDM"), content, create=False)
    assert "_key: MDM\n" in _text(root, "application", "APP-MDM")


def test_mcp_write_empty_trigram_removes_it(root: Path) -> None:
    content = {"cle": "APP-MDM", "type": "application", "nom": "Référentiel MDM", "_key": ""}
    CartoObjectStore().write(root, _location("application", "APP-MDM"), content, create=False)
    assert "_key" not in _text(root, "application", "APP-MDM")


# --- Index et composant du dessin ----------------------------------------------------------


def test_index_keeps_trigram_of_object() -> None:
    indexed = index_file(object_path("application", "APP-MDM"), MDM_FILE.encode())
    assert indexed.documents[0].fields["object"]["trigram"] == "MDM"


def test_model_document_never_sends_trigram_to_component(root: Path) -> None:
    # Le contrat d'urban-archimate (`$defs/objet`) refuse toute clé inconnue : un objet
    # qui porte un trigramme ferait refuser l'ouverture du modèle.
    space = read_cartographie(root)
    assert "_key" not in model_document(space, space.objects["application/APP-MDM"][1])
