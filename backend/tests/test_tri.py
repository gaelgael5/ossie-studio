from __future__ import annotations

import pytest

from ossie_studio.sources.tri import (
    SQL_SCHEMA_KEY,
    TriRule,
    compile_rules,
    field_excluded,
    object_excluded,
    rule_label,
    validate_tri_rules,
    with_sql_schema,
)


def test_validate_ok_et_erreurs_nomment_la_regle() -> None:
    assert validate_tri_rules([]) == []
    assert validate_tri_rules(None) == []
    good = [{"target": "object-name", "pattern": "*Dto", "kind": "glob"}]
    assert validate_tri_rules(good) == []
    # Chaque erreur nomme la règle par son index.
    bad = [
        {"target": "nope", "pattern": "x", "kind": "glob"},
        {"target": "object-name", "pattern": "(", "kind": "regex"},  # regex invalide
        {"target": "field-name", "pattern": "", "kind": "glob"},  # motif vide
        {"target": "object-name", "pattern": "x", "kind": "fuzzy"},  # genre invalide
    ]
    errors = validate_tri_rules(bad)
    assert "triage[0]:target_invalid" in errors
    assert "triage[1]:pattern_invalid" in errors
    assert "triage[2]:pattern_required" in errors
    assert "triage[3]:kind_invalid" in errors


def test_validate_rejette_non_liste_et_cle_inconnue() -> None:
    assert validate_tri_rules({"target": "x"}) == ["triage_invalid"]
    assert "triage[0]:unknown_key" in validate_tri_rules(
        [{"target": "object-name", "pattern": "x", "kind": "glob", "oops": 1}]
    )


def test_object_excluded_par_nom_glob() -> None:
    rules = compile_rules([{"target": "object-name", "pattern": "*Dto", "kind": "glob"}])
    assert object_excluded({"title": "UserDto"}, rules) is not None
    assert object_excluded({"title": "User"}, rules) is None


def test_object_excluded_par_type_et_regex() -> None:
    rules = compile_rules([{"target": "object-type", "pattern": "^view$", "kind": "regex"}])
    assert object_excluded({"title": "V", "x-kind": "view"}, rules) is not None
    assert object_excluded({"title": "T", "x-kind": "table"}, rules) is None


def _sql_object(sql_schema: str, table: str = "ORDERS") -> dict[str, str]:
    """Un objet d'une base tel que les lecteurs le donnent aux règles : le `$id` que
    produit l'extracteur (sans point : `staging-orders`), et le schéma SQL posé à côté."""
    key = f"{sql_schema}.{table}".lower().replace(".", "-").replace("_", "-")
    return with_sql_schema({"$id": f"{key}.schema.yaml", "title": table}, sql_schema)


def test_object_excluded_par_schema_sql_pose_par_le_lecteur() -> None:
    """Ticket ad8e0181 : le schéma SQL n'est pas dans le `$id` de l'extracteur ; la
    règle le lit là où le lecteur l'a posé, d'après le manifeste technique."""
    rules = compile_rules([{"target": "sql-schema", "pattern": "STAGING", "kind": "glob"}])
    assert _sql_object("STAGING")[SQL_SCHEMA_KEY] == "STAGING"
    assert object_excluded(_sql_object("STAGING"), rules) is not None
    assert object_excluded(_sql_object("APP"), rules) is None


@pytest.mark.parametrize(
    ("kind", "pattern"),
    [
        ("glob", "staging"),
        ("glob", "STAGING"),
        ("glob", "Stag*"),
        ("regex", "^stag"),
        ("regex", "^STAGING$"),
    ],
)
@pytest.mark.parametrize("catalog_name", ["STAGING", "staging"])
def test_object_excluded_par_schema_sql_sans_tenir_compte_de_la_casse(
    kind: str, pattern: str, catalog_name: str
) -> None:
    """Snowflake rend `STAGING`, PostgreSQL `staging` : la même règle écarte les deux."""
    rules = compile_rules([{"target": "sql-schema", "pattern": pattern, "kind": kind}])
    assert object_excluded(_sql_object(catalog_name), rules) is not None
    assert object_excluded(_sql_object("APP"), rules) is None


def test_la_casse_reste_stricte_pour_les_autres_cibles() -> None:
    rules = compile_rules([{"target": "object-name", "pattern": "*dto", "kind": "glob"}])
    assert object_excluded({"title": "UserDto"}, rules) is None


@pytest.mark.parametrize("sql_schema", ["RAW_SALES", "raw-sales", "raw.sales"])
def test_object_excluded_par_schema_sql_nom_avec_souligne_tiret_ou_point(sql_schema: str) -> None:
    """Le nom du catalogue est comparé tel quel : `RAW_SALES`, `raw-sales` et `raw.sales`
    ont tous `raw-sales-…` pour `$id`, sans être le même schéma."""
    exact = compile_rules([{"target": "sql-schema", "pattern": sql_schema, "kind": "glob"}])
    assert object_excluded(_sql_object(sql_schema), exact) is not None
    for other in {"RAW_SALES", "raw-sales", "raw.sales", "RAW"} - {sql_schema}:
        assert object_excluded(_sql_object(other), exact) is None


@pytest.mark.parametrize(("kind", "pattern"), [("glob", "*"), ("regex", ".*"), ("glob", "staging")])
def test_object_excluded_par_schema_sql_n_ecarte_rien_sans_schema_connu(
    kind: str, pattern: str
) -> None:
    """Un objet d'une source Git (ou d'un projet SQL Server) n'a pas de schéma SQL
    connu : la règle ne s'y applique pas, même si son `$id` porte des points."""
    rules = compile_rules([{"target": "sql-schema", "pattern": pattern, "kind": kind}])
    assert object_excluded({"$id": "staging.orders.schema.yaml", "title": "orders"}, rules) is None
    assert object_excluded({"$id": "dbo-client.schema.yaml", "title": "Client"}, rules) is None


def test_with_sql_schema_ne_touche_pas_au_schema_donne() -> None:
    """Le schéma réduit vient des faits gardés en base : il est partagé, jamais modifié."""
    doc = {"title": "ORDERS"}
    assert with_sql_schema(doc, "STAGING") == {"title": "ORDERS", SQL_SCHEMA_KEY: "STAGING"}
    assert doc == {"title": "ORDERS"}
    assert with_sql_schema(doc, "") is doc


def test_object_excluded_par_chemin_fichier() -> None:
    rules = compile_rules([{"target": "file-path", "pattern": "*/generated/*", "kind": "glob"}])
    schema = {"title": "X", "x-source": [{"file": "src/generated/x.cs", "line": 3}]}
    assert object_excluded(schema, rules) is not None
    assert object_excluded({"title": "X", "x-source": [{"file": "src/x.cs"}]}, rules) is None


def test_field_excluded() -> None:
    rules = compile_rules([{"target": "field-name", "pattern": "ETL_*", "kind": "glob"}])
    assert field_excluded("ETL_LOAD_TS", rules) is not None
    assert field_excluded("id", rules) is None
    # Une règle de champ n'écarte pas l'objet entier.
    assert object_excluded({"title": "ETL_X"}, rules) is None


def test_rule_label() -> None:
    assert rule_label(TriRule("object-name", "*Dto", "glob", "DTO")) == "DTO"
    assert rule_label(TriRule("object-name", "*Dto", "glob")) == "object-name glob: *Dto"
