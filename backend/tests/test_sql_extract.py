from __future__ import annotations

import pytest

from ossie_studio.databases.base import ENGINES, CatalogColumn, CatalogForeignKey, CatalogObject
from ossie_studio.parsers.base import (
    STATUT_ERREUR,
    STATUT_INCHANGE,
    STATUT_TRAITE,
    FileRow,
    PluginContext,
    PluginResult,
)
from ossie_studio.parsers.conventions import is_schema_name, load_schema, validate_schema
from ossie_studio.sources.collect_core import (
    KEY_COLLISION,
    TechEntry,
    TechManifest,
    checksum,
    dump_tech_manifest,
    parse_tech_manifest,
    schema_index_name,
)
from ossie_studio.sources.sql_extract import (
    SQL_DIALECTS,
    SqlExtractor,
    object_to_source,
    source_key,
    sql_extractor,
    sql_schemas,
)
from ossie_studio.sources.tri import compile_rules, object_excluded, with_sql_schema


def _extract(obj: CatalogObject) -> dict:
    files = {source_key(obj): object_to_source(obj)}
    objects = SqlExtractor("postgres").parse(files)
    assert len(objects) == 1
    schema = load_schema(objects[0].schema)
    validate_schema(schema)  # critère 7 : passe le validateur des conventions
    return schema


def _col(
    name: str, fragment: dict, *, required: bool, position: int, default=None, desc=""
) -> CatalogColumn:
    return CatalogColumn(
        name=name,
        schema=fragment,
        required=required,
        position=position,
        default=default,
        description=desc,
    )


def test_table_colonnes_et_obligatoires() -> None:
    obj = CatalogObject(
        schema="app",
        name="client",
        kind="table",
        description="Un client.",
        columns=(
            _col(
                "id",
                {"type": "string", "format": "uuid", "x-db-type": "uuid"},
                required=True,
                position=1,
            ),
            _col(
                "nom",
                {"type": "string", "maxLength": 50, "x-db-type": "character varying(50)"},
                required=True,
                position=2,
                desc="Nom complet.",
            ),
            _col(
                "age",
                {"type": "integer", "format": "int32", "x-db-type": "integer"},
                required=False,
                position=3,
                default=None,
            ),
        ),
        primary_key=("id",),
    )
    schema = _extract(obj)
    assert schema["$id"] == "app-client.schema.yaml"
    assert schema["title"] == "client"
    assert schema["x-kind"] == "table"
    assert schema["description"] == "Un client."
    assert "x-language" not in schema  # SQL : pas d'objet de code, pas de x-visibility
    assert schema["properties"]["nom"]["maxLength"] == 50
    assert schema["properties"]["nom"]["description"] == "Nom complet."
    assert schema["properties"]["id"]["x-position"] == 1
    assert set(schema["required"]) == {"id", "nom"}
    assert schema["x-primary-key"] == ["id"]


def test_valeur_par_defaut_et_enum() -> None:
    obj = CatalogObject(
        schema="app",
        name="t",
        kind="table",
        columns=(
            _col(
                "etat",
                {"enum": ["actif", "inactif"], "x-db-type": "statut"},
                required=True,
                position=1,
                default="'actif'::statut",
            ),
        ),
    )
    schema = _extract(obj)
    etat = schema["properties"]["etat"]
    assert etat["enum"] == ["actif", "inactif"]
    assert etat["x-default"] == "'actif'::statut"


def test_clefs_etrangeres_sur_la_colonne() -> None:
    obj = CatalogObject(
        schema="app",
        name="commande",
        kind="table",
        columns=(
            _col("id", {"type": "integer", "x-db-type": "bigint"}, required=True, position=1),
            _col("client_id", {"type": "string", "format": "uuid"}, required=True, position=2),
        ),
        primary_key=("id",),
        unique_keys=(("id",),),
        foreign_keys=(
            CatalogForeignKey(
                columns=("client_id",),
                ref_schema="app",
                ref_object="client",
                ref_columns=("id",),
            ),
        ),
    )
    schema = _extract(obj)
    assert schema["properties"]["client_id"]["x-references"] == {
        "table": "app.client",
        "column": "id",
    }
    assert schema["x-unique-keys"] == [["id"]]


def test_fk_non_appliquee() -> None:
    obj = CatalogObject(
        schema="app",
        name="t",
        kind="table",
        columns=(_col("ref_id", {"type": "integer"}, required=False, position=1),),
        foreign_keys=(
            CatalogForeignKey(
                columns=("ref_id",),
                ref_schema="app",
                ref_object="autre",
                ref_columns=("id",),
                enforced=False,
            ),
        ),
    )
    schema = _extract(obj)
    assert schema["properties"]["ref_id"]["x-references"]["enforced"] is False


def test_vue_depend_de() -> None:
    obj = CatalogObject(
        schema="app",
        name="v",
        kind="view",
        columns=(_col("id", {"type": "integer"}, required=False, position=1),),
        depends_on=("app.commande",),
    )
    schema = _extract(obj)
    assert schema["x-kind"] == "view"
    assert schema["x-depends-on"] == ["app.commande"]


def test_extra_au_niveau_objet() -> None:
    obj = CatalogObject(
        schema="app",
        name="v",
        kind="view",
        columns=(_col("id", {"type": "integer"}, required=False, position=1),),
        extra={"x-indexed": True},
    )
    schema = _extract(obj)
    assert schema["x-indexed"] is True


def test_source_deterministe_et_structure_seule() -> None:
    obj = CatalogObject(
        schema="app",
        name="t",
        kind="table",
        columns=(_col("id", {"type": "integer"}, required=True, position=1),),
    )
    # Deux sérialisations du même objet → mêmes octets (checksum stable).
    assert object_to_source(obj) == object_to_source(obj)


def test_cle_schema_objet() -> None:
    obj = CatalogObject(schema="dbo", name="Order", kind="table", columns=())
    assert source_key(obj) == "dbo.Order"
    objects = SqlExtractor("postgres").parse({source_key(obj): object_to_source(obj)})
    assert objects[0].key == "dbo-order"


# --- Nom du schéma SQL d'un objet collecté (règle de tri « Schéma SQL », ticket ad8e0181) ---


class _Raw:
    """Le raw d'une source en mémoire, comme le socle le présente à un plugin."""

    def __init__(self) -> None:
        self.files: dict[str, str] = {}

    def read_index(self, name: str) -> str | None:
        return self.files.get(name)

    def read_output(self, path: str) -> str | None:
        return self.files.get(path)

    def list_outputs(self) -> dict[str, str]:
        return dict(self.files)

    def find_schema(self, name: str) -> str | None:
        return None

    def apply(self, result: PluginResult) -> None:
        for action in result.writes:
            self.files[action.path] = action.content
        for dest in result.deletes:
            self.files.pop(dest, None)


def _collect(
    dialect: str, objects: list[CatalogObject], raw: _Raw | None = None, *, force: bool = False
) -> tuple[_Raw, PluginResult]:
    """Une collecte de ces objets par l'extracteur du dialecte, appliquée à `raw`."""
    raw = raw or _Raw()
    files = {source_key(o): object_to_source(o) for o in objects}
    context = PluginContext(
        files=[FileRow(path=p, crc=checksum(d)) for p, d in sorted(files.items())],
        contents=files,
        raw=raw,
        params={},
        force=force,
        branch="main",
    )
    result = sql_extractor(dialect).run(context)
    raw.apply(result)
    return raw, result


def _table(schema: str, name: str, column: str = "ID") -> CatalogObject:
    return CatalogObject(
        schema=schema,
        name=name,
        kind="table",
        columns=(_col(column, {"type": "string"}, required=False, position=1),),
    )


def _schemas_of(raw: _Raw, dialect: str) -> dict[str, str]:
    """Fichier raw → schéma SQL, comme un lecteur le calcule : entrées du manifeste
    technique de l'extracteur et titre de chaque schéma écrit."""
    manifest = parse_tech_manifest(raw.files[schema_index_name(dialect)])
    entries = [(source, e.parser, e.destinations) for source, e in manifest.entries.items()]
    titles = {
        name: str(load_schema(text).get("title") or "")
        for name, text in raw.files.items()
        if is_schema_name(name)
    }
    return sql_schemas(entries, titles)


def test_schema_sql_d_un_objet_collecte_ecarte_par_la_regle() -> None:
    """Le scénario du ticket : `STAGING.ORDERS` collecté par l'extracteur est écarté par
    une règle « Schéma SQL » de motif `STAGING`, `APP.ORDERS` ne l'est pas."""
    raw, _result = _collect("snowflake", [_table("STAGING", "ORDERS"), _table("APP", "ORDERS")])
    found = _schemas_of(raw, "snowflake")
    assert found == {"staging-orders.schema.yaml": "STAGING", "app-orders.schema.yaml": "APP"}
    rules = compile_rules([{"target": "sql-schema", "pattern": "STAGING", "kind": "glob"}])
    docs = {
        name: with_sql_schema(load_schema(raw.files[name]), sql_schema)
        for name, sql_schema in found.items()
    }
    assert object_excluded(docs["staging-orders.schema.yaml"], rules) is not None
    assert object_excluded(docs["app-orders.schema.yaml"], rules) is None


@pytest.mark.parametrize(
    ("schema", "name"),
    [
        ("RAW_SALES", "ORDERS"),
        ("RAW", "SALES_ORDERS"),
        ("my-schema", "t"),
        ("a.b", "t"),  # point dans le schéma
        ("dbo", "v1.0"),  # point dans l'objet
        ("a.b", "c.d"),  # point des deux côtés : rien à deviner, le nom de l'objet est connu
    ],
)
def test_schema_sql_exact_quel_que_soit_le_nom(schema: str, name: str) -> None:
    raw, _result = _collect("postgres", [_table(schema, name)])
    assert list(_schemas_of(raw, "postgres").values()) == [schema]


def test_schema_sql_ignore_ce_qui_ne_vient_pas_d_une_base() -> None:
    """Une source Git n'a pas de schéma SQL : ni un fichier C#, ni un projet SQL Server
    (clé de travail = chemin de fichier), même quand le chemin finit comme `x.Titre`."""
    entries = [
        ("src/Domain.Order", "csharp", ["domain-order.schema.yaml"]),
        ("A/dbo.Client", "sqlserver-projet", ["dbo-client.schema.yaml"]),
    ]
    titles = {"domain-order.schema.yaml": "Order", "dbo-client.schema.yaml": "Client"}
    assert sql_schemas(entries, titles) == {}


def test_schema_sql_absent_quand_rien_ne_le_dit_surement() -> None:
    """Pas de devinette : titre absent, titre qui n'est pas la fin de la clé, schéma
    vide, ou deux objets d'origine pour un même fichier (collision d'avant le ticket
    37a9e957) que le titre ne départage pas."""
    dest = "a-b-c.schema.yaml"
    assert sql_schemas([("A.B", "postgres", ["a-b.schema.yaml"])], {}) == {}
    assert sql_schemas([("A.B", "postgres", ["a-b.schema.yaml"])], {"a-b.schema.yaml": "X"}) == {}
    assert sql_schemas([(".B", "postgres", ["b.schema.yaml"])], {"b.schema.yaml": "B"}) == {}
    both = [("A-B.C", "postgres", [dest]), ("A_B.C", "postgres", [dest])]
    assert sql_schemas(both, {dest: "C"}) == {}
    # Le titre départage : l'objet écrit est celui de `RAW_SALES`.
    merged = "raw-sales-orders.schema.yaml"
    fused = [
        ("RAW.SALES_ORDERS", "snowflake", [merged]),
        ("RAW_SALES.ORDERS", "snowflake", [merged]),
    ]
    assert sql_schemas(fused, {merged: "ORDERS"}) == {merged: "RAW_SALES"}


def test_dialectes_sql_couvrent_tous_les_moteurs_a_catalogue() -> None:
    """Garde : un moteur SQL ajouté sans entrer dans `SQL_DIALECTS` verrait la règle
    « Schéma SQL » sans effet sur ses objets, sans aucun message."""
    assert set(ENGINES) - {"salesforce"} == SQL_DIALECTS


# --- Deux objets du catalogue pour une même clé raw (ticket 37a9e957) ------------------------
#
# `RAW.SALES_ORDERS` et `RAW_SALES.ORDERS` ont tous deux la clé `raw-sales-orders`. La forme
# des clés ne change pas (les assets et les domaines la citent) : la collision est une
# erreur de collecte sur les deux objets, et aucun n'est écrit à la place de l'autre.

MERGED = "raw-sales-orders.schema.yaml"
_SALES_ORDERS = ("RAW", "SALES_ORDERS", "A")
_ORDERS = ("RAW_SALES", "ORDERS", "B")


def _errors(result: PluginResult) -> dict[str, tuple[str, str]]:
    return {e.source: (e.cause, e.detail) for e in result.errors}


def _columns(raw: _Raw, name: str = MERGED) -> list[str]:
    return list(load_schema(raw.files[name])["properties"])


def _raw_schemas(raw: _Raw) -> list[str]:
    return sorted(name for name in raw.files if is_schema_name(name))


def test_deux_tables_de_meme_cle_sont_en_erreur_et_aucune_n_est_ecrite() -> None:
    """Le scénario du ticket : deux objets lus, plus jamais un seul écrit en silence."""
    raw, result = _collect(
        "snowflake", [_table(*_SALES_ORDERS), _table(*_ORDERS), _table("APP", "T")]
    )
    assert _raw_schemas(raw) == ["app-t.schema.yaml"]
    detail = f"{MERGED}: SALES_ORDERS (RAW.SALES_ORDERS), ORDERS (RAW_SALES.ORDERS)"
    assert _errors(result) == {
        "RAW.SALES_ORDERS": (KEY_COLLISION, detail),
        "RAW_SALES.ORDERS": (KEY_COLLISION, detail),
    }
    assert result.statuses == {
        "APP.T": STATUT_TRAITE,
        "RAW.SALES_ORDERS": STATUT_ERREUR,
        "RAW_SALES.ORDERS": STATUT_ERREUR,
    }
    assert (result.added, result.modified, result.deleted) == (1, 0, 0)


@pytest.mark.parametrize(
    ("one", "other", "key"),
    [
        (("dbo", "Order"), ("dbo", "order"), "dbo-order"),  # casse (identifiants entre guillemets)
        (("s", "a-b"), ("s", "a_b"), "s-a-b"),  # caractère spécial
        (("dbo", "a.b"), ("dbo", "a_b"), "dbo-a-b"),  # point dans le nom
        (("$", "#"), ("%", "!"), "objet"),  # que des caractères spéciaux : clé `objet`
    ],
    ids=["casse", "special", "point", "objet"],
)
def test_collision_cas_limites(one: tuple[str, str], other: tuple[str, str], key: str) -> None:
    raw, result = _collect("postgres", [_table(*one), _table(*other)])
    assert _raw_schemas(raw) == []
    errors = _errors(result)
    assert set(errors) == {".".join(one), ".".join(other)}
    for cause, detail in errors.values():
        assert cause == KEY_COLLISION
        assert detail.startswith(f"{key}.schema.yaml: ")
        assert ".".join(one) in detail and ".".join(other) in detail


def test_collision_apparue_plus_tard_l_objet_deja_ecrit_n_est_pas_ecrase() -> None:
    """Une table arrive dans le catalogue avec la clé d'une table déjà collectée : les
    deux sont en erreur, l'objet raw existant (et l'asset qui le retient) reste tel quel."""
    raw, first = _collect("snowflake", [_table(*_SALES_ORDERS)])
    assert first.errors == [] and _columns(raw) == ["A"]
    raw, second = _collect("snowflake", [_table(*_SALES_ORDERS), _table(*_ORDERS)], raw)
    assert set(_errors(second)) == {"RAW.SALES_ORDERS", "RAW_SALES.ORDERS"}
    assert _columns(raw) == ["A"]
    assert (second.added, second.modified, second.deleted) == (0, 0, 0)
    # Tant que la collision dure, elle est redite à chaque collecte.
    raw, third = _collect("snowflake", [_table(*_SALES_ORDERS), _table(*_ORDERS)], raw)
    assert set(_errors(third)) == {"RAW.SALES_ORDERS", "RAW_SALES.ORDERS"}
    assert _columns(raw) == ["A"]


def test_collision_levee_l_objet_restant_est_ecrit() -> None:
    """Une des deux tables quitte le catalogue (ou la source l'exclut) : l'autre est
    collectée normalement, sous la même clé qu'avant."""
    raw, _first = _collect("snowflake", [_table(*_SALES_ORDERS), _table(*_ORDERS)])
    raw, second = _collect("snowflake", [_table(*_ORDERS)], raw)
    assert second.errors == [] and second.added == 1
    assert _columns(raw) == ["B"]
    assert second.statuses == {"RAW_SALES.ORDERS": STATUT_TRAITE}


def _fused_before_fix() -> _Raw:
    """Le raw laissé par une collecte d'avant la correction : les deux tables au
    manifeste, un seul fichier (celui de la dernière écrite), aucune erreur."""
    raw = _Raw()
    a, b = _table(*_SALES_ORDERS), _table(*_ORDERS)
    other = _table("APP", "T")
    for name, written in ((MERGED, b), ("app-t.schema.yaml", other)):
        files = {source_key(written): object_to_source(written)}
        raw.files[name] = SqlExtractor("snowflake").parse(files)[0].schema
    entries = {
        source_key(o): TechEntry(checksum(object_to_source(o)), [dest], "main", "snowflake")
        for o, dest in ((a, MERGED), (b, MERGED), (other, "app-t.schema.yaml"))
    }
    manifest = TechManifest(parsers={"snowflake": SqlExtractor.version}, entries=entries)
    raw.files[schema_index_name("snowflake")] = dump_tech_manifest(manifest)
    return raw


def test_fusion_d_avant_la_correction_signalee_a_la_collecte_suivante() -> None:
    """Source déjà collectée : les deux tables, inchangées, ne seraient pas relues. Elles
    le sont (elles se partagent un fichier raw), et la collision est enfin dite ; le
    fichier existant reste, les autres objets ne sont pas relus."""
    raw = _fused_before_fix()
    objects = [_table(*_SALES_ORDERS), _table(*_ORDERS), _table("APP", "T")]
    raw, result = _collect("snowflake", objects, raw)
    assert set(_errors(result)) == {"RAW.SALES_ORDERS", "RAW_SALES.ORDERS"}
    assert result.statuses["APP.T"] == STATUT_INCHANGE
    assert _columns(raw) == ["B"] and _raw_schemas(raw) == ["app-t.schema.yaml", MERGED]
    assert (result.added, result.modified, result.deleted, result.unchanged) == (0, 0, 0, 1)


def test_fusion_d_avant_la_correction_une_table_disparue_l_autre_est_ecrite() -> None:
    present = [_table(*_SALES_ORDERS), _table("APP", "T")]
    raw, result = _collect("snowflake", present, _fused_before_fix())
    assert result.errors == []
    assert _columns(raw) == ["A"] and result.modified == 1


def test_fusion_d_avant_la_correction_les_deux_tables_disparues_le_fichier_part() -> None:
    """Garde : relire les entrées qui se partagent un fichier ne doit pas faire oublier
    qu'elles ont disparu — le fichier raw resterait pour toujours."""
    raw, result = _collect("snowflake", [_table("APP", "T")], _fused_before_fix())
    assert result.errors == [] and result.deleted == 1
    assert _raw_schemas(raw) == ["app-t.schema.yaml"]
