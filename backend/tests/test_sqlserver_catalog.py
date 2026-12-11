from __future__ import annotations

import pytest

from ossie_studio.databases.base import DbEngineError
from ossie_studio.databases.sqlserver import _conn_str, build_catalog
from ossie_studio.parsers.conventions import load_schema, validate_schema
from ossie_studio.sources.sql_extract import SqlExtractor, object_to_source, source_key


def _col(
    schema,
    table,
    name,
    data_type,
    position,
    *,
    nullable="YES",
    max_len=None,
    precision=None,
    scale=None,
    default=None,
    comment="",
    computed=None,
    identity=False,
):
    return {
        "schema": schema,
        "table": table,
        "name": name,
        "position": position,
        "is_nullable": nullable,
        "default": default,
        "data_type": data_type,
        "max_len": max_len,
        "precision": precision,
        "scale": scale,
        "comment": comment,
        "computed": computed,
        "identity": identity,
    }


def _objects(read):
    return {f"{o.schema}.{o.name}": o for o in read.objects}


def test_types_sqlserver() -> None:
    cols = [
        _col("dbo", "T", "nom", "nvarchar", 1, nullable="NO", max_len=50),
        _col("dbo", "T", "libre", "varchar", 2, max_len=-1),  # varchar(max)
        _col("dbo", "T", "n", "int", 3),
        _col("dbo", "T", "gros", "bigint", 4),
        _col("dbo", "T", "prix", "decimal", 5, precision=10, scale=2),
        _col("dbo", "T", "montant", "money", 6),
        _col("dbo", "T", "actif", "bit", 7),
        _col("dbo", "T", "ident", "uniqueidentifier", 8),
        _col("dbo", "T", "moment", "datetime2", 9),
        _col("dbo", "T", "blob", "varbinary", 10),
        _col("dbo", "T", "doc", "xml", 11),
    ]
    frags = {
        c.name: c.schema
        for c in build_catalog(
            tables=[{"schema": "dbo", "name": "T", "kind": "table"}], columns=cols
        )
        .objects[0]
        .columns
    }
    assert frags["nom"]["maxLength"] == 50
    assert "maxLength" not in frags["libre"]  # varchar(max) : pas de limite
    assert frags["libre"]["x-db-type"] == "varchar(max)"
    assert frags["n"]["format"] == "int32"
    assert frags["gros"]["format"] == "int64"
    assert frags["prix"]["type"] == "number"
    assert frags["montant"]["type"] == "number"
    assert frags["actif"]["type"] == "boolean"
    assert frags["ident"]["format"] == "uuid"
    assert frags["moment"]["format"] == "date-time"
    assert frags["blob"] == {
        "type": "string",
        "contentEncoding": "base64",
        "x-db-type": "varbinary",
    }
    assert frags["doc"]["type"] == "string"


def test_colonne_calculee_et_identite() -> None:
    cols = [
        _col("dbo", "T", "id", "int", 1, nullable="NO", identity=True),
        _col("dbo", "T", "total", "int", 2, computed="([a]+[b])"),
    ]
    frags = {
        c.name: c.schema
        for c in build_catalog(
            tables=[{"schema": "dbo", "name": "T", "kind": "table"}], columns=cols
        )
        .objects[0]
        .columns
    }
    assert frags["id"]["x-identity"] is True
    assert frags["total"]["x-computed"] == "([a]+[b])"


def test_vue_indexee() -> None:
    obj = build_catalog(
        tables=[{"schema": "dbo", "name": "V", "kind": "view", "indexed": True}],
        columns=[_col("dbo", "V", "id", "int", 1)],
    ).objects[0]
    assert obj.kind == "view"
    assert obj.extra["x-indexed"] is True


def test_commentaire_ms_description() -> None:
    obj = build_catalog(
        tables=[{"schema": "dbo", "name": "T", "kind": "table", "comment": "Une table."}],
        columns=[_col("dbo", "T", "id", "int", 1, comment="La clef.")],
    ).objects[0]
    assert obj.description == "Une table."
    assert obj.columns[0].description == "La clef."


def test_clefs_appliquees() -> None:
    tables = [{"schema": "dbo", "name": "cmd", "kind": "table"}]
    cols = [
        _col("dbo", "cmd", "id", "int", 1, nullable="NO"),
        _col("dbo", "cmd", "client_id", "int", 2, nullable="NO"),
    ]
    pk = [{"schema": "dbo", "table": "cmd", "column": "id", "seq": 1, "constraint": "pk"}]
    fk = [
        {
            "schema": "dbo",
            "table": "cmd",
            "column": "client_id",
            "ref_schema": "dbo",
            "ref_table": "client",
            "ref_column": "id",
            "seq": 1,
            "fk_name": "fk",
        }
    ]
    obj = build_catalog(tables=tables, columns=cols, primary_keys=pk, foreign_keys=fk).objects[0]
    assert obj.primary_key == ("id",)
    assert obj.foreign_keys[0].enforced is True
    # SQL Server applique les clefs : pas de x-enforced:false au niveau objet.
    assert "x-enforced" not in obj.extra


def test_pipeline_complet_passe_le_validateur() -> None:
    tables = [{"schema": "dbo", "name": "cmd", "kind": "table", "comment": "Commandes."}]
    cols = [
        _col("dbo", "cmd", "id", "int", 1, nullable="NO", identity=True),
        _col("dbo", "cmd", "ref", "nvarchar", 2, max_len=20),
        _col("dbo", "cmd", "client_id", "int", 3, nullable="NO"),
    ]
    pk = [{"schema": "dbo", "table": "cmd", "column": "id", "seq": 1, "constraint": "pk"}]
    fk = [
        {
            "schema": "dbo",
            "table": "cmd",
            "column": "client_id",
            "ref_schema": "dbo",
            "ref_table": "client",
            "ref_column": "id",
            "seq": 1,
            "fk_name": "fk",
        }
    ]
    read = build_catalog(tables=tables, columns=cols, primary_keys=pk, foreign_keys=fk)
    files = {source_key(o): object_to_source(o) for o in read.objects}
    schema = load_schema(SqlExtractor("sqlserver").parse(files)[0].schema)
    validate_schema(schema)
    assert schema["x-kind"] == "table"
    assert schema["properties"]["id"]["x-identity"] is True
    assert schema["properties"]["client_id"]["x-references"] == {
        "table": "dbo.client",
        "column": "id",
    }
    assert schema["x-primary-key"] == ["id"]


def test_schemas_inclus_exclus() -> None:
    tables = [
        {"schema": "dbo", "name": "T", "kind": "table"},
        {"schema": "audit", "name": "S", "kind": "table"},
    ]
    cols = [_col(t["schema"], t["name"], "id", "int", 1) for t in tables]
    only = build_catalog(tables=tables, columns=cols, schemas=["dbo"])
    assert {o.schema for o in only.objects} == {"dbo"}
    sans = build_catalog(tables=tables, columns=cols, exclusions=["audit"])
    assert {o.schema for o in sans.objects} == {"dbo"}


# --- Bug 04966eef : chaque valeur saisie arrive au pilote telle quelle, jamais comme attribut ---


def _parse_odbc(text: str) -> list[tuple[str, str]]:
    """Lit une chaîne de connexion ODBC comme le pilote : `clé=valeur;`, une valeur entre
    accolades peut tout contenir, `}}` y vaut une accolade fermante."""
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(text):
        eq = text.index("=", i)
        key, i = text[i:eq], eq + 1
        if text[i] == "{":
            i, value = i + 1, ""
            while True:
                if text.startswith("}}", i):
                    value, i = value + "}", i + 2
                elif text[i] == "}":
                    i += 1
                    break
                else:
                    value, i = value + text[i], i + 1
        else:
            end = text.index(";", i)
            value, i = text[i:end], end
        assert text[i] == ";", text[i:]
        out.append((key, value))
        i += 1
    return out


_PARAMS = {"host": "sql.interne", "port": "1433", "database": "ERP", "username": "ossie"}


@pytest.mark.parametrize(
    "password",
    [
        "Abc;123",
        "Abc;Encrypt=no;TrustServerCertificate=yes",
        "p}ss}",
        "p{ss",
        "{x}",
        "  espaces  ",
        "a=b",
        "mot-de-passe-é€",
        "",
    ],
)
def test_conn_str_mot_de_passe_transmis_tel_quel_sans_attribut_ajoute(password: str) -> None:
    attrs = _parse_odbc(_conn_str(_PARAMS, password))
    assert [k for k, _ in attrs] == [
        "DRIVER",
        "SERVER",
        "DATABASE",
        "UID",
        "PWD",
        "Encrypt",
        "TrustServerCertificate",
    ]
    values = dict(attrs)
    assert values["PWD"] == password
    assert (values["Encrypt"], values["TrustServerCertificate"]) == ("yes", "no")


def test_conn_str_hote_base_et_utilisateur_echappes() -> None:
    params = {"host": "h;Encrypt=no", "port": "1500", "database": "B}D;x", "username": "u{1"}
    values = dict(_parse_odbc(_conn_str(params, "p")))
    assert values["SERVER"] == "h;Encrypt=no,1500"
    assert (values["DATABASE"], values["UID"]) == ("B}D;x", "u{1")
    assert values["Encrypt"] == "yes"


@pytest.mark.parametrize("port", ["abc", "1433;Encrypt=no", "70000", "0", "-1"])
def test_conn_str_port_non_numerique_refuse(port: str) -> None:
    with pytest.raises(DbEngineError) as exc:
        _conn_str({**_PARAMS, "port": port}, "p")
    assert exc.value.code == "validation_failed"


def test_conn_str_port_absent_vaut_1433() -> None:
    values = dict(_parse_odbc(_conn_str({**_PARAMS, "port": ""}, "p")))
    assert values["SERVER"] == "sql.interne,1433"


# --- Bug f95f6be8 : text, ntext, image n'ont pas de longueur (16 = taille du pointeur) ---


def _column_schemas(cols: list[dict[str, object]]) -> dict[str, dict[str, object]]:
    read = build_catalog(tables=[{"schema": "dbo", "name": "T", "kind": "table"}], columns=cols)
    return {c.name: c.schema for c in read.objects[0].columns}


def test_text_ntext_sans_longueur_inventee() -> None:
    got = _column_schemas(
        [
            _col("dbo", "T", "Notes", "text", 1, max_len=16),
            _col("dbo", "T", "NotesN", "ntext", 2, max_len=16),
            _col("dbo", "T", "Photo", "image", 3, max_len=16),
        ]
    )
    assert got["Notes"] == {"type": "string", "x-db-type": "text"}
    assert got["NotesN"] == {"type": "string", "x-db-type": "ntext"}
    assert got["Photo"] == {"type": "string", "contentEncoding": "base64", "x-db-type": "image"}


def test_longueurs_declarees_gardees() -> None:
    """Critère 2 : longueur en caractères (déjà divisée par deux pour nvarchar par la
    requête), `max`, binaire sans longueur parasite."""
    got = _column_schemas(
        [
            _col("dbo", "T", "a", "varchar", 1, max_len=50),
            _col("dbo", "T", "b", "nvarchar", 2, max_len=50),
            _col("dbo", "T", "c", "char", 3, max_len=3),
            _col("dbo", "T", "d", "varchar", 4, max_len=-1),
            _col("dbo", "T", "e", "nvarchar", 5, max_len=-1),
            _col("dbo", "T", "f", "varbinary", 6, max_len=-1),
        ]
    )
    assert got["a"] == {"type": "string", "maxLength": 50, "x-db-type": "varchar(50)"}
    assert got["b"] == {"type": "string", "maxLength": 50, "x-db-type": "nvarchar(50)"}
    assert got["c"] == {"type": "string", "maxLength": 3, "x-db-type": "char(3)"}
    assert got["d"] == {"type": "string", "x-db-type": "varchar(max)"}
    assert got["e"] == {"type": "string", "x-db-type": "nvarchar(max)"}
    assert got["f"] == {"type": "string", "contentEncoding": "base64", "x-db-type": "varbinary"}


# --- Bug 7acabc3a : toute erreur du pilote sort du moteur en `DbEngineError` à code stable ---


class _FakeDriverError(Exception):
    pass


class _FakeCursor:
    def __init__(self, failure: str | None) -> None:
        self._failure = failure
        self.description: list[tuple[str]] = []

    def execute(self, _sql: str) -> _FakeCursor:
        if self._failure:
            raise _FakeDriverError(self._failure)
        return self

    def fetchall(self) -> list[tuple[object, ...]]:
        return []


class _FakeConnection:
    def __init__(self, query_failure: str | None) -> None:
        self.query_failure, self.closed = query_failure, False

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.query_failure)

    def close(self) -> None:
        self.closed = True


class _FakeDriver:
    """Le module pyodbc vu par le moteur : `Error`, `connect` (qui refuse avec le
    message donné, ou ouvre une connexion dont les requêtes échouent)."""

    Error = _FakeDriverError

    def __init__(self, connect_failure: str | None = None, query_failure: str | None = None):
        self.connect_failure, self.query_failure = connect_failure, query_failure
        self.kwargs: dict[str, object] = {}
        self.connection: _FakeConnection | None = None

    def connect(self, _conn: str, **kwargs: object) -> _FakeConnection:
        self.kwargs = kwargs
        if self.connect_failure:
            raise _FakeDriverError(self.connect_failure)
        self.connection = _FakeConnection(self.query_failure)
        return self.connection


async def _call(operation: str) -> None:
    from ossie_studio.databases.sqlserver import SqlServerEngine

    engine = SqlServerEngine()
    if operation == "read_catalog":
        await engine.read_catalog(_PARAMS, "secret", schemas=None, exclusions=None)
    elif operation == "verify":
        # Ticket c0f93a50 : les requêtes de la vérification passent aussi par la traduction.
        await engine.verify(_PARAMS, "secret")
    else:
        await engine.list_structure(_PARAMS, "secret")


@pytest.mark.parametrize("operation", ["read_catalog", "list_structure", "verify"])
@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("Login failed for user 'compta_ro'.", "db_auth_failed"),
        ("Cannot open database \"ERP_PROD\" requested by the login.", "db_not_found"),
        ("TCP Provider: Login timeout expired", "db_host_unreachable"),
    ],
)
async def test_erreur_de_connexion_traduite_sans_message_du_pilote(
    monkeypatch: pytest.MonkeyPatch, operation: str, message: str, code: str
) -> None:
    from ossie_studio.databases import sqlserver

    driver = _FakeDriver(connect_failure=message)
    monkeypatch.setattr(sqlserver, "_driver", lambda: driver)
    with pytest.raises(DbEngineError) as exc:
        await _call(operation)
    assert exc.value.code == code
    # Ni le message du pilote (compte, base) ni la chaîne de connexion, même en cause.
    assert exc.value.__cause__ is None and "compta_ro" not in str(exc.value)
    assert driver.kwargs.get("timeout")  # délai de connexion, comme `verify`


@pytest.mark.parametrize("operation", ["read_catalog", "list_structure", "verify"])
async def test_erreur_de_requete_traduite_et_connexion_fermee(
    monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    from ossie_studio.databases import sqlserver

    driver = _FakeDriver(query_failure="The SELECT permission was denied on 'sys.objects'")
    monkeypatch.setattr(sqlserver, "_driver", lambda: driver)
    with pytest.raises(DbEngineError) as exc:
        await _call(operation)
    assert exc.value.code == "db_query_failed" and exc.value.__cause__ is None
    assert driver.connection is not None and driver.connection.closed


# --- Ticket 098123c3 (décision de Gael du 11/12/2026) : lecture du catalogue bornée ------


async def test_requete_de_catalogue_trop_longue_code_stable_et_connexion_fermee(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Le délai est donné au pilote (délai de requête de la connexion ODBC, `timeout`) ;
    une requête qui le dépasse (SQLSTATE HYT00) donne `collect_catalog_timeout`."""
    from ossie_studio.databases import sqlserver
    from ossie_studio.databases.sqlserver import SqlServerEngine

    driver = _FakeDriver(
        query_failure="[HYT00] [Microsoft][ODBC Driver 18 for SQL Server]Query timeout "
        "expired (0) (SQLExecDirectW)"
    )
    monkeypatch.setattr(sqlserver, "_driver", lambda: driver)
    with pytest.raises(DbEngineError) as exc:
        await SqlServerEngine().read_catalog(
            _PARAMS, "secret", schemas=None, exclusions=None, query_timeout=42
        )
    assert exc.value.code == "collect_catalog_timeout" and exc.value.__cause__ is None
    assert driver.connection is not None and driver.connection.closed
    assert driver.connection.timeout == 42


async def test_lecture_du_catalogue_delai_par_defaut_dix_minutes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ossie_studio.databases import sqlserver
    from ossie_studio.databases.sqlserver import SqlServerEngine

    driver = _FakeDriver()
    monkeypatch.setattr(sqlserver, "_driver", lambda: driver)
    await SqlServerEngine().read_catalog(_PARAMS, "secret", schemas=None, exclusions=None)
    assert driver.connection is not None and driver.connection.timeout == 600
