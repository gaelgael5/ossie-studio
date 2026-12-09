from __future__ import annotations

import pytest

from ossie_studio.parsers.conventions import (
    ConventionError,
    SchemaReadError,
    dump_schema,
    is_schema_name,
    load_schema,
    schema_file,
    schema_key,
    validate_schema,
)

# --- Exemples conformes (critère 4) ------------------------------------------

CLASSE_PUBLIQUE = {
    "$id": "app.commande.schema.yaml",
    "title": "Commande",
    "type": "object",
    "x-language": "csharp",
    "x-kind": "class",
    "x-visibility": "public",
    "properties": {
        "numero": {"type": "string", "x-visibility": "public"},
        "ligne": {"$ref": "app.ligne.schema.yaml", "x-visibility": "public"},
    },
    "required": ["numero"],
}

CLASSE_INTERNE = {
    "$id": "app.interne.schema.yaml",
    "title": "Interne",
    "type": "object",
    "x-language": "csharp",
    "x-visibility": "internal",
    "properties": {},
}

ENUMERATION = {
    "$id": "app.statut.schema.yaml",
    "title": "Statut",
    "enum": ["ouvert", "fermé"],
    "x-language": "csharp",
    "x-kind": "enum",
    "x-visibility": "public",
}

CLASSE_HERITEE = {
    "$id": "app.commande-web.schema.yaml",
    "title": "CommandeWeb",
    "x-language": "csharp",
    "x-visibility": "public",
    "allOf": [{"$ref": "app.commande.schema.yaml"}],
    "properties": {"origine": {"type": "string", "x-visibility": "public"}},
}

TABLE_SQL = {
    "$id": "ventes.commandes.schema.yaml",
    "title": "commandes",
    "type": "object",
    "x-engine": "postgres",
    "x-kind": "table",
    "properties": {
        "id": {"type": "integer"},
        "client_id": {"type": "integer", "x-references": "ventes.clients.schema.yaml"},
    },
}


@pytest.mark.parametrize(
    "schema",
    [CLASSE_PUBLIQUE, CLASSE_INTERNE, ENUMERATION, CLASSE_HERITEE, TABLE_SQL],
)
def test_exemples_conformes_passent(schema: dict) -> None:
    validate_schema(schema)


# --- Refus (critère 2) -------------------------------------------------------


def test_refus_sans_id() -> None:
    with pytest.raises(ConventionError) as exc:
        validate_schema({"type": "object"})
    assert exc.value.rule == "missing_id"


def test_refus_clef_non_standard_sans_x() -> None:
    with pytest.raises(ConventionError) as exc:
        validate_schema({"$id": "a.schema.yaml", "type": "object", "discriminator": "k"})
    assert exc.value.rule == "unknown_key"
    assert exc.value.detail == "discriminator"


def test_refus_clef_non_standard_imbriquee() -> None:
    with pytest.raises(ConventionError) as exc:
        validate_schema(
            {"$id": "a.schema.yaml", "properties": {"x": {"type": "string", "bogus": 1}}}
        )
    assert exc.value.rule == "unknown_key"


def test_refus_objet_code_sans_visibilite() -> None:
    with pytest.raises(ConventionError) as exc:
        validate_schema({"$id": "a.schema.yaml", "type": "object", "x-language": "csharp"})
    assert exc.value.rule == "visibility_missing"


def test_refus_visibilite_hors_liste() -> None:
    with pytest.raises(ConventionError) as exc:
        validate_schema(
            {"$id": "a.schema.yaml", "x-language": "csharp", "x-visibility": "friend"}
        )
    assert exc.value.rule == "visibility_invalid"


def test_refus_champ_de_code_sans_visibilite() -> None:
    with pytest.raises(ConventionError) as exc:
        validate_schema(
            {
                "$id": "a.schema.yaml",
                "x-language": "csharp",
                "x-visibility": "public",
                "properties": {"x": {"type": "string"}},
            }
        )
    assert exc.value.rule == "field_visibility_missing"


def test_table_sql_sans_visibilite_est_acceptee() -> None:
    # Pas de x-language → pas d'exigence de visibilité.
    validate_schema({"$id": "s.t.schema.yaml", "type": "object", "x-engine": "postgres"})


# --- Déterminisme ------------------------------------------------------------


def test_dump_deterministe_et_trie() -> None:
    schema = {"$id": "a.schema.yaml", "type": "object", "title": "A"}
    first = dump_schema(schema)
    second = dump_schema(dict(reversed(list(schema.items()))))
    assert first == second
    assert first.endswith("\n")
    # Clefs triées : $id avant title avant type.
    assert list(load_schema(first).keys()) == ["$id", "title", "type"]


def test_fichier_de_schema_yaml_sans_collision_avec_les_index() -> None:
    """Ticket 5cc1cb07 : `<clé>.schema.yaml` ; les index YAML de raw/ n'en sont pas."""
    assert schema_file("app.order") == "app.order.schema.yaml"
    assert schema_key("app.order.schema.yaml") == "app.order"
    assert is_schema_name("app.order.schema.yaml")
    for index in ("manifest.yaml", "manifest-csharp.yaml", "docs-index.yaml", "a.json"):
        assert not is_schema_name(index)
    assert not is_schema_name("docs/a.schema.yaml")


def test_dump_schema_yaml_deterministe_et_fidele() -> None:
    schema = {
        "title": "Commande",
        "$id": "app.commande.schema.yaml",
        "x-date": "2026-11-22",  # reste une chaîne (pas de date implicite)
        "x-flag": "yes",
        "x-description": "Articles.\n\n```mermaid\ngraph TD; A-->B\n```\n",
        "properties": {"b": {"type": "string"}, "a": {"type": "integer"}},
    }
    text = dump_schema(schema)
    assert load_schema(text) == schema
    assert dump_schema(load_schema(text)) == text  # mêmes octets : pas de faux diff
    assert text.startswith("$id: app.commande.schema.yaml\n")  # clés triées
    assert "x-description: |\n  Articles.\n" in text  # bloc littéral lisible
    assert load_schema('{"a": 1}') == {"a": 1}  # un JSON se lit encore


def test_load_schema_illisible() -> None:
    with pytest.raises(SchemaReadError):
        load_schema("a: [b")


# --- Bug 4bda1580 : `required` racine mal formé, refusé comme erreur du fichier ---------


@pytest.mark.parametrize(
    "value",
    [True, 3, "id", [{"a": 1}], ["id", 2]],
    ids=["bool", "nombre", "texte", "dicts", "mixte"],
)
def test_validate_schema_required_racine_mal_forme_leve_shape_invalid(value: object) -> None:
    schema = {"$id": "o.schema.yaml", "type": "object", "required": value}
    with pytest.raises(ConventionError) as exc:
        validate_schema(schema)
    assert (exc.value.rule, exc.value.detail) == ("shape_invalid", "required")


def test_validate_schema_required_absent_nul_ou_imbrique_reste_accepte() -> None:
    """`null` vaut absence ; `required: true` sur une propriété est la forme draft-03,
    collectée sans dommage : seul le `required` racine est lu comme une liste."""
    validate_schema({"$id": "o.schema.yaml", "required": None})
    validate_schema(
        {"$id": "o.schema.yaml", "properties": {"id": {"type": "string", "required": True}}}
    )


@pytest.mark.parametrize("value", ["plusieurs", "2", True, 1.5, [1]])
def test_validate_schema_min_items_non_entier_leve_shape_invalid(value: object) -> None:
    prop = {"type": "array", "minItems": value, "items": {"$ref": "l.schema.yaml"}}
    with pytest.raises(ConventionError) as exc:
        validate_schema({"$id": "o.schema.yaml", "properties": {"lignes": prop}})
    assert (exc.value.rule, exc.value.detail) == ("shape_invalid", "minItems")


def test_validate_schema_min_items_entier_reste_accepte() -> None:
    prop = {"type": "array", "minItems": 1, "items": {"$ref": "l.schema.yaml"}}
    validate_schema({"$id": "o.schema.yaml", "properties": {"lignes": prop, "n": True}})


@pytest.mark.parametrize(
    ("value", "expected"),
    [(["a", "b"], {"a", "b"}), (True, set()), (3, set()), (None, set()), ([{"a": 1}, "b"], {"b"})],
    ids=["liste", "bool", "nombre", "nul", "dicts"],
)
def test_required_names_ne_garde_que_les_chaines_d_une_liste(
    value: object, expected: set[str]
) -> None:
    from ossie_studio.parsers.conventions import required_names

    assert required_names({"required": value}) == expected


# --- Bug 65d21f93 : mot-clé de schéma de la mauvaise forme, refusé comme erreur du fichier ---
#
# `_walk` supposait un dictionnaire sous `properties`… et une liste sous `allOf`… :
# `AttributeError` (dictionnaire attendu) ou acceptation silencieuse (une chaîne se lit
# caractère par caractère). Imbriqué ou à la racine, même refus.

_MAP_KEYS = ["properties", "patternProperties", "$defs", "dependentSchemas"]
_LIST_KEYS = ["allOf", "anyOf", "oneOf", "prefixItems"]


@pytest.mark.parametrize("key", _MAP_KEYS)
@pytest.mark.parametrize(
    "value",
    [["id", "name"], [], "id", 0, 3],
    ids=["liste", "liste-vide", "texte", "zero", "nombre"],
)
@pytest.mark.parametrize("nested", [False, True], ids=["racine", "imbrique"])
def test_validate_schema_cle_de_dictionnaire_mal_formee_leve_shape_invalid(
    key: str, value: object, nested: bool
) -> None:
    node: dict[str, object] = {key: value}
    schema = {"$id": "o.schema.yaml", **({"properties": {"a": node}} if nested else node)}
    with pytest.raises(ConventionError) as exc:
        validate_schema(schema)
    assert (exc.value.rule, exc.value.detail) == ("shape_invalid", key)


@pytest.mark.parametrize("key", _LIST_KEYS)
@pytest.mark.parametrize("value", [{"a": {}}, "x", 3], ids=["dict", "texte", "nombre"])
def test_validate_schema_cle_de_liste_mal_formee_leve_shape_invalid(
    key: str, value: object
) -> None:
    with pytest.raises(ConventionError) as exc:
        validate_schema({"$id": "o.schema.yaml", key: value})
    assert (exc.value.rule, exc.value.detail) == ("shape_invalid", key)


def test_validate_schema_formes_admises_restent_acceptees() -> None:
    """Valeur nulle (absence), schémas booléens, `items` et `additionalProperties`
    booléens : formes JSON Schema valides, admises comme avant."""
    validate_schema(
        {
            "$id": "o.schema.yaml",
            "properties": {"a": True, "b": {"type": "array", "items": False}},
            "patternProperties": None,
            "additionalProperties": False,
            "allOf": None,
            "anyOf": [True, {"type": "string"}],
        }
    )
