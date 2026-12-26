"""Ticket D13 : un JSON très imbriqué, dans un dépôt collecté, ne fait plus tomber tout un
parseur de contrats (`plugin_crashed`, sans nom de fichier). Il reste ignoré s'il n'a rien
d'un contrat, ou il est en erreur nommée, avec sa raison, s'il en porte la clé ; les autres
fichiers du parseur sont collectés."""

from __future__ import annotations

import json
from typing import Any

import pytest

from ossie_studio.parsers import avro, graphql, openapi
from ossie_studio.parsers.base import (
    STATUT_ERREUR,
    STATUT_IGNORE,
    STATUT_TRAITE,
    FileRow,
    ParserError,
    PluginContext,
    PluginResult,
)
from ossie_studio.parsers.graphql import TOO_DEEP
from ossie_studio.parsers.sqlserver_project import SqlServerProjectParser
from ossie_studio.sources.collect_core import checksum
from tests.test_contracts_graphql_wsdl import _INTROSPECTION, _Raw

# 20 000 crochets ouvrants puis autant de fermants : 40 Ko, au-delà de la pile du décodeur.
_DEPTH = 20000
_DEEP = ("[" * _DEPTH + "]" * _DEPTH).encode()

_BOUTIQUE = (
    b"openapi: 3.0.3\ninfo: {title: Boutique, version: '1.0'}\npaths: {}\n"
    b"components:\n  schemas:\n    Commande:\n      type: object\n"
    b"      properties:\n        id: {type: string}\n"
)
_AVSC = (
    b'{"type": "record", "name": "Commande", "namespace": "acme",'
    b' "fields": [{"name": "id", "type": "string"}]}'
)


def _deep_under(key: str, value: str = '"x"') -> bytes:
    """Un JSON très imbriqué qui porte `key` à sa racine."""
    return f'{{"{key}": {value}, "x": {"[" * _DEPTH}{"]" * _DEPTH}}}'.encode()


def _run(parser: Any, files: dict[str, bytes]) -> PluginResult:
    context = PluginContext(
        files=[FileRow(path=p, crc=checksum(d)) for p, d in sorted(files.items())],
        contents=files,
        raw=_Raw(),
        params={},
        force=False,
        branch="main",
    )
    return parser.run(context)  # type: ignore[no-any-return]


def _schemas(result: PluginResult) -> list[str]:
    return sorted(w.path for w in result.writes if w.path.endswith(".schema.yaml"))


def test_openapi_un_json_tres_imbrique_reste_ignore() -> None:
    result = _run(
        openapi.OpenApiParser(),
        {"api/boutique.yaml": _BOUTIQUE, "tests/fixtures/profond.json": _DEEP},
    )
    assert result.errors == []
    assert result.statuses.get("tests/fixtures/profond.json", STATUT_IGNORE) == STATUT_IGNORE
    assert result.statuses["api/boutique.yaml"] == STATUT_TRAITE
    assert _schemas(result) == ["api-boutique-1-0-commande.schema.yaml"]


def test_openapi_un_json_tres_imbrique_qui_porte_la_cle_est_en_erreur_nommee() -> None:
    deep = _deep_under("openapi", '"3.0.3"')
    assert openapi.sniff_contract("api/profond.json", deep) == openapi.CONTRACT_OPENAPI
    result = _run(
        openapi.OpenApiParser(), {"api/boutique.yaml": _BOUTIQUE, "api/profond.json": deep}
    )
    assert [(e.source, e.cause) for e in result.errors] == [("api/profond.json", "syntax")]
    assert "niveaux" in result.errors[0].detail  # la raison est dite : trop de niveaux
    assert result.statuses["api/profond.json"] == STATUT_ERREUR
    assert _schemas(result) == ["api-boutique-1-0-commande.schema.yaml"]


def test_avro_un_avsc_tres_imbrique_reste_ignore() -> None:
    result = _run(avro.AvroParser(), {"schemas/commande.avsc": _AVSC, "tests/profond.avsc": _DEEP})
    assert result.errors == []
    assert result.statuses.get("tests/profond.avsc", STATUT_IGNORE) == STATUT_IGNORE
    assert result.statuses["schemas/commande.avsc"] == STATUT_TRAITE
    assert len(_schemas(result)) == 1


def test_avro_un_avsc_tres_imbrique_qui_a_l_air_d_un_contrat_est_en_erreur_nommee() -> None:
    deep = _deep_under("type", '"record"')
    with pytest.raises(ParserError) as exc:
        avro.contract_schemas("tests/profond.avsc", deep)
    assert (exc.value.code, exc.value.detail) == ("syntax", TOO_DEEP)
    result = _run(avro.AvroParser(), {"schemas/commande.avsc": _AVSC, "tests/profond.avsc": deep})
    assert [(e.source, e.cause, e.detail) for e in result.errors] == [
        ("tests/profond.avsc", "syntax", TOO_DEEP)
    ]
    assert len(_schemas(result)) == 1


def test_graphql_une_introspection_tres_imbriquee_est_en_erreur_nommee() -> None:
    deep = _deep_under("__schema", "{}")
    assert graphql.sniff_contract("api/profond.json", deep) == graphql.CONTRACT_GRAPHQL
    with pytest.raises(ParserError) as exc:
        graphql.read_introspection(deep.decode())
    assert (exc.value.code, exc.value.detail) == ("syntax", TOO_DEEP)
    good = json.dumps(_INTROSPECTION).encode()
    result = _run(graphql.GraphQLParser(), {"api/schema.json": good, "api/profond.json": deep})
    assert [(e.source, e.cause, e.detail) for e in result.errors] == [
        ("api/profond.json", "syntax", TOO_DEEP)
    ]
    assert result.statuses["api/schema.json"] == STATUT_TRAITE


@pytest.mark.parametrize("raw", [b"", b"   ", b"[[[[]]]]", b'{"a": [[{"b": 1}]]}'])
def test_json_vide_ou_ordinaire_inchange(raw: bytes) -> None:
    assert openapi.sniff_contract("x/a.json", raw) is None
    assert avro.sniff_contract("x/a.avsc", raw) is None
    assert graphql.sniff_contract("x/a.json", raw) is None


# --- Projet SQL Server : schéma de colonne JSON ------------------------------------------

_PROJ = '<Project Sdk="Microsoft.Build.Sql/1.0.0"></Project>'
_TABLE = "CREATE TABLE dbo.Client ([Id] INT NOT NULL, [Profil] NVARCHAR(MAX) NULL);"
_PROFIL = '{"type": "object", "description": "Préférences du client"}'


def _sqlserver(schema: bytes) -> PluginResult:
    contents = {
        "db/db.sqlproj": _PROJ.encode(),
        "db/Client.sql": _TABLE.encode(),
        "db/dbo.Client.Profil.schema.json": schema,
    }
    ctx = PluginContext(
        files=[FileRow(path=p, crc="x") for p in contents],
        contents=contents,
        raw=_Raw(),
        params={},
        force=False,
        branch="main",
    )
    return SqlServerProjectParser().run(ctx)


def _client_ecrit(result: PluginResult) -> bool:
    return any(w.path.endswith("db.dbo.client.schema.yaml") for w in result.writes)


@pytest.mark.parametrize(
    ("schema", "detail"),
    [
        (_PROFIL.encode("cp1252"), "encodage"),
        (_DEEP, TOO_DEEP),
    ],
)
def test_sqlserver_schema_de_colonne_illisible_est_nomme(schema: bytes, detail: str) -> None:
    result = _sqlserver(schema)
    assert [(e.source, e.cause) for e in result.errors] == [
        ("db/dbo.Client.Profil.schema.json", "json_schema_invalid")
    ]
    assert detail in result.errors[0].detail
    assert _client_ecrit(result)  # la table voisine est collectée


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "utf-8"])
def test_sqlserver_schema_de_colonne_lisible_reste_lu(encoding: str) -> None:
    result = _sqlserver(_PROFIL.encode(encoding))
    assert result.errors == []
    assert any(w.path.endswith("db.dbo.client.profil.schema.yaml") for w in result.writes)
