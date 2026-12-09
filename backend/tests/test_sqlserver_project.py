from __future__ import annotations

import json

import pytest
import yaml

from ossie_studio.parsers.base import FileRow, PluginContext, PluginResult
from ossie_studio.parsers.conventions import load_schema, validate_schema
from ossie_studio.parsers.sqlserver_project import (
    FUNCTIONS_INDEX,
    SqlServerProjectParser,
    split_batches,
)


class FakeRaw:
    def __init__(self, files: dict[str, str] | None = None) -> None:
        self._files = files or {}

    def read_index(self, name: str) -> str | None:
        return self._files.get(name)

    def read_output(self, path: str) -> str | None:
        return self._files.get(path)

    def list_outputs(self) -> dict[str, str]:
        return dict(self._files)

    def find_schema(self, name: str) -> str | None:
        return None


def _run(
    files: dict[str, str | bytes], *, force: bool = False, raw: FakeRaw | None = None
) -> PluginResult:
    contents = {p: (c.encode("utf-8") if isinstance(c, str) else c) for p, c in files.items()}
    ctx = PluginContext(
        files=[FileRow(path=p, crc="x") for p in contents],
        contents=contents,
        raw=raw or FakeRaw(),
        params={},
        force=force,
        branch="main",
    )
    return SqlServerProjectParser().run(ctx)


def _schemas(result: PluginResult) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for w in result.writes:
        if w.path.endswith(".schema.yaml"):
            schema = load_schema(w.content)
            validate_schema(schema)  # critère 11 : tout passe le validateur
            out[w.path] = schema
    return out


_PROJ = '<Project Sdk="Microsoft.Build.Sql/1.0.0"></Project>'


def test_table_complete() -> None:
    sql = """CREATE TABLE [ventes].[Commande] (
  [Id] BIGINT NOT NULL IDENTITY(1,1),
  [Ref] NVARCHAR(20) NOT NULL,
  [Prix] DECIMAL(18,2) NULL,
  [Total] AS ([Prix] * 2),
  [Cree] DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME(),
  CONSTRAINT [PK] PRIMARY KEY ([Id]),
  CONSTRAINT [UQ] UNIQUE ([Ref])
);"""
    schemas = _run({"db/db.sqlproj": _PROJ, "db/Commande.sql": sql})
    s = _schemas(schemas)["ventes-commande.schema.yaml"]
    assert s["x-kind"] == "table" and s["x-engine"] == "sqlserver"
    props = s["properties"]
    assert props["Id"]["x-identity"] is True and props["Id"]["format"] == "int64"
    assert props["Ref"]["maxLength"] == 20
    assert props["Prix"]["type"] == "number" and props["Prix"]["x-db-type"] == "DECIMAL(18,2)"
    assert props["Total"]["x-computed"] == "([Prix] * 2)"
    assert props["Cree"]["x-default"] == "SYSUTCDATETIME()"
    assert set(s["required"]) == {"Id", "Ref", "Cree"}
    assert s["x-primary-key"] == ["Id"] and s["x-unique-keys"] == [["Ref"]]


def test_contrainte_et_description_fichiers_separes() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/Commande.sql": "CREATE TABLE ventes.Commande ([Id] INT NOT NULL, [ClientId] INT NOT NULL);",
        "db/fk.sql": "ALTER TABLE ventes.Commande ADD CONSTRAINT fk FOREIGN KEY ([ClientId]) "
        "REFERENCES ventes.Client([Id]);",
        "db/desc.sql": "EXEC sp_addextendedproperty @name=N'MS_Description', "
        "@value=N'Les commandes', @level0type=N'SCHEMA', @level0name=N'ventes', "
        "@level1type=N'TABLE', @level1name=N'Commande';",
    }
    s = _schemas(_run(files))["ventes-commande.schema.yaml"]
    assert s["description"] == "Les commandes"
    assert s["properties"]["ClientId"]["x-references"] == {"table": "ventes.Client", "column": "Id"}


def test_vue_derivee_et_calculee() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/V.sql": "CREATE VIEW ventes.Vue AS SELECT c.[Id], c.[Ref] AS R, c.[Prix]*2 AS D "
        "FROM ventes.Commande c;",
    }
    s = _schemas(_run(files))["ventes-vue.schema.yaml"]
    assert s["x-kind"] == "view"
    assert s["properties"]["Id"]["x-derived-from"] == "ventes.Commande.Id"
    assert s["properties"]["R"]["x-derived-from"] == "ventes.Commande.Ref"
    assert "x-expression" in s["properties"]["D"]
    assert "type" not in s["properties"]["Id"]  # on ne recopie pas le type


def test_db_type_tel_quecrit() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/T.sql": "CREATE TABLE dbo.T ([a] DECIMAL(18,2) NULL, [b] REAL NULL, [c] NTEXT NULL);",
    }
    props = _schemas(_run(files))["dbo-t.schema.yaml"]["properties"]
    assert props["a"]["x-db-type"] == "DECIMAL(18,2)"
    assert props["b"]["x-db-type"] == "REAL"
    assert props["c"]["x-db-type"] == "NTEXT"


def test_go_crochets_sqlcmd_commentaires() -> None:
    sql = """-- commentaire
CREATE TABLE [dbo].[A] ([x] INT NOT NULL);
GO
/* bloc */
CREATE TABLE [dbo].[B] ([y] NVARCHAR($(Taille)) NULL);
GO"""
    schemas = _schemas(_run({"db/db.sqlproj": _PROJ, "db/f.sql": sql}))
    assert "dbo-a.schema.yaml" in schemas and "dbo-b.schema.yaml" in schemas


def test_colonne_json_convention() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/Commande.sql": "CREATE TABLE ventes.Commande ([Details] NVARCHAR(MAX) NULL);",
        "db/ventes.Commande.Details.schema.json": '{"type":"object"}',
    }
    schemas = _schemas(_run(files))
    col = schemas["ventes-commande.schema.yaml"]["properties"]["Details"]
    assert col["type"] == "string"
    assert col["contentMediaType"] == "application/json"
    assert col["contentSchema"] == {"$ref": "ventes-commande-details.schema.yaml"}
    content = schemas["ventes-commande-details.schema.yaml"]
    assert content["x-kind"] == "json-content"
    assert content["x-json-column"] == "ventes.Commande.Details"


def test_colonne_json_dbo_et_insensible_casse() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/Commande.sql": "CREATE TABLE Commande ([Details] NVARCHAR(MAX) NULL);",
        "db/commande.details.schema.json": '{"type":"object"}',  # casse différente, dbo
    }
    schemas = _schemas(_run(files))
    assert "contentSchema" in schemas["dbo-commande.schema.yaml"]["properties"]["Details"]
    assert "dbo-commande-details.schema.yaml" in schemas


def test_json_schema_draft07_converti() -> None:
    draft = json.dumps(
        {
            "$schema": "http://json-schema.org/draft-07/schema#",
            "type": "object",
            "definitions": {"l": {"type": "object"}},
            "properties": {
                "items": {"type": "array", "items": {"$ref": "#/definitions/l"}},
                "ext": {"$ref": "autre.schema.yaml#/X"},
            },
        }
    )
    files = {
        "db/db.sqlproj": _PROJ,
        "db/T.sql": "CREATE TABLE dbo.T ([d] NVARCHAR(MAX) NULL);",
        "db/T.d.schema.json": draft,
    }
    content = _schemas(_run(files))["dbo-t-d.schema.yaml"]
    assert "$defs" in content and "definitions" not in content
    assert content["properties"]["items"]["items"]["$ref"] == "#/$defs/l"
    assert content["properties"]["ext"]["x-unresolved-type"] == "autre.schema.yaml#/X"


def test_signalements() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/T.sql": "CREATE TABLE dbo.T ([n] INT NOT NULL, [d] NVARCHAR(MAX) NULL);",
        "db/dbo.T.d.schema.json": '{"type":"object"}',  # ok
        "db/dbo.T.n.schema.json": '{"type":"object"}',  # colonne non chaîne
        "db/dbo.Absente.c.schema.json": '{"type":"object"}',  # orphelin
    }
    result = _run(files)
    causes = {(e.source, e.cause) for e in result.errors}
    assert ("db/dbo.T.n.schema.json", "json_schema_not_string") in causes
    assert ("db/dbo.Absente.c.schema.json", "json_schema_orphan") in causes


def test_doublon_colonne_json() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/T.sql": "CREATE TABLE dbo.T ([d] NVARCHAR(MAX) NULL);",
        "db/dbo.T.d.schema.json": '{"type":"object"}',
        "db/sub/T.d.schema.json": '{"type":"object"}',  # même colonne, deux fichiers
    }
    result = _run(files)
    causes = {e.cause for e in result.errors}
    assert "json_schema_duplicate" in causes
    # Aucun des deux n'est retenu : la colonne garde son type simple.
    schemas = _schemas(result)
    assert "contentSchema" not in schemas["dbo-t.schema.yaml"]["properties"]["d"]


def test_json_invalide_signale() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/T.sql": "CREATE TABLE dbo.T ([d] NVARCHAR(MAX) NULL);",
        "db/dbo.T.d.schema.json": "{pas du json",
    }
    result = _run(files)
    assert any(e.cause == "json_schema_invalid" for e in result.errors)


def test_sqlproj_exclusions_et_ancien_format() -> None:
    sdk = {
        "db/db.sqlproj": '<Project Sdk="Microsoft.Build.Sql"><ItemGroup>'
        '<Build Remove="Retire.sql" /><None Include="Donnees.sql" />'
        "</ItemGroup></Project>",
        "db/Gardee.sql": "CREATE TABLE dbo.Gardee ([x] INT NOT NULL);",
        "db/Retire.sql": "CREATE TABLE dbo.Retiree ([x] INT NOT NULL);",
        "db/Donnees.sql": "CREATE TABLE dbo.Donnees ([x] INT NOT NULL);",
    }
    schemas = _schemas(_run(sdk))
    assert "dbo-gardee.schema.yaml" in schemas
    assert "dbo-retiree.schema.yaml" not in schemas and "dbo-donnees.schema.yaml" not in schemas

    old = {
        "db/db.sqlproj": '<Project><ItemGroup><Build Include="Incluse.sql" /></ItemGroup></Project>',
        "db/Incluse.sql": "CREATE TABLE dbo.Incluse ([x] INT NOT NULL);",
        "db/Ignoree.sql": "CREATE TABLE dbo.Ignoree ([x] INT NOT NULL);",
    }
    schemas = _schemas(_run(old))
    assert "dbo-incluse.schema.yaml" in schemas and "dbo-ignoree.schema.yaml" not in schemas


def test_sans_sqlproj_signale() -> None:
    result = _run({"db/T.sql": "CREATE TABLE dbo.T ([x] INT NOT NULL);"})
    assert any(e.cause == "no_sqlproj" for e in result.errors)
    assert "dbo-t.schema.yaml" in {w.path for w in result.writes}


def test_sans_projet_ne_revendique_rien() -> None:
    # Dépôt avec un *.schema.json mais aucun .sql/.sqlproj (cas du parseur de démo).
    result = _run({"a.schema.json": '{"type":"object"}'})
    assert result.writes == [] and result.statuses == {}


def test_incrementalite() -> None:
    files = {"db/db.sqlproj": _PROJ, "db/T.sql": "CREATE TABLE dbo.T ([x] INT NOT NULL);"}
    first = _run(files)
    raw = FakeRaw({w.path: w.content for w in first.writes})
    # 1. Rien n'a changé → aucune écriture.
    second = _run(files, raw=raw)
    assert second.writes == [] and second.unchanged > 0
    # 2. Une colonne ajoutée → la table est retransformée.
    changed = {**files, "db/T.sql": "CREATE TABLE dbo.T ([x] INT NOT NULL, [y] INT NULL);"}
    third = _run(changed, raw=raw)
    assert any(w.path == "dbo-t.schema.yaml" for w in third.writes)
    # 3. Une table supprimée (fichier retiré) → son schéma disparaît.
    gone = {"db/db.sqlproj": _PROJ, "db/U.sql": "CREATE TABLE dbo.U ([x] INT NOT NULL);"}
    fourth = _run(gone, raw=raw)
    assert "dbo-t.schema.yaml" in fourth.deletes


def test_sortie_deterministe() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/T.sql": "CREATE TABLE dbo.T ([x] INT NOT NULL, [y] NVARCHAR(10) NULL);",
    }
    a = {w.path: w.content for w in _run(files).writes}
    b = {w.path: w.content for w in _run(files).writes}
    assert a == b


def test_ordre_non_reconnu_signale() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/bad.sql": "CREATE TABLE dbo.Ok ([x] INT NOT NULL);\nGO\nTHIS IS NOT SQL;",
    }
    result = _run(files)
    assert any(e.source == "db/bad.sql" for e in result.errors)


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE [dbo].[Commande] WITH CHECK CHECK CONSTRAINT [FK_Commande_Client];",
        "ALTER TABLE [dbo].[Commande] CHECK CONSTRAINT [FK_Commande_Client];",
        "ALTER TABLE dbo.Commande WITH NOCHECK NOCHECK CONSTRAINT ALL;",
    ],
)
def test_reactivation_de_contrainte_ssdt_ignoree_sans_note(statement: str) -> None:
    """Bug aeaf6ab4 (1) : SSDT écrit `WITH CHECK CHECK CONSTRAINT` après chaque clef
    étrangère ; sqlglot le rend en `Command`, signalé `sql_unrecognized` à chaque collecte."""
    files = {
        "db/db.sqlproj": _PROJ,
        "db/cmd.sql": f"CREATE TABLE dbo.Commande ([x] INT NOT NULL);\nGO\n{statement}",
    }
    result = _run(files)
    assert [e for e in result.errors if e.cause == "sql_unrecognized"] == []
    assert "dbo-commande.schema.yaml" in _schemas(result)


@pytest.mark.parametrize(
    "statement",
    [
        "ALTER TABLE dbo.T SWITCH TO dbo.U;",
        # Sans point-virgule, sqlglot range le CREATE TABLE suivant dans le même `Command` :
        # la table perdue doit rester signalée.
        "ALTER TABLE dbo.T CHECK CONSTRAINT fk\nCREATE TABLE dbo.U ([x] INT NOT NULL)",
    ],
)
def test_autre_alter_non_reconnu_toujours_signale(statement: str) -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/cmd.sql": f"CREATE TABLE dbo.T ([x] INT NOT NULL);\nGO\n{statement}",
    }
    assert any(e.cause == "sql_unrecognized" for e in _run(files).errors)


def test_split_batches() -> None:
    batches = split_batches("a\nGO\nb\ngo\nc")
    assert [b for b, _ in batches] == ["a", "b", "c"]
    assert [line for _, line in batches] == [1, 3, 5]


def test_version_inclut_sqlglot() -> None:
    assert SqlServerProjectParser().version.startswith("1.3-sqlglot")


def test_index_ecrit_en_anglais_et_version_1_relue() -> None:
    files = {"db/db.sqlproj": _PROJ, "db/T.sql": "CREATE TABLE dbo.T ([x] INT NOT NULL);"}
    first = _run(files)
    index_name, index_text = next(
        (w.path, w.content)
        for w in first.writes
        if w.path.endswith(".yaml") and not w.path.endswith(".schema.yaml")
    )
    index = yaml.safe_load(index_text)
    assert index["version"] == 2
    assert set(index) == {"version", "parser", "files", "outputs"}
    # La table, et l'objet module du projet (cartographie applicative).
    assert index["outputs"] == ["dbo-t.schema.yaml", "module-db-db.schema.yaml"]
    # `x-source` de chaque schéma : clés anglaises.
    schema = _schemas(first)["dbo-t.schema.yaml"]
    assert all("file" in s and "fichier" not in s for s in schema["x-source"])
    # Un index version 1 (clés françaises) reste lisible : ses anciennes sorties
    # sont retirées quand elles ne sont plus produites.
    legacy = yaml.safe_dump(
        {"version": 1, "parseur": "0.9", "fichiers": {}, "sorties": ["dbo-ancienne.schema.yaml"]}
    )
    raw = FakeRaw({index_name: legacy, "dbo-ancienne.schema.yaml": "{}"})
    second = _run(files, raw=raw)
    assert "dbo-ancienne.schema.yaml" in second.deletes


def test_erreurs_portent_un_detail() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/T.sql": "CREATE TABLE dbo.T ([d] NVARCHAR(MAX) NULL);",
        "db/dbo.T.d.schema.json": "{pas du json",
        "db/bad.sql": "CREATE TABLE dbo.Ok ([x] INT NOT NULL);\nGO\nTHIS IS NOT SQL;",
    }
    result = _run(files)
    details = {e.source: e.detail for e in result.errors}
    assert "line 1" in details["db/dbo.T.d.schema.json"]  # message du décodeur JSON
    assert details["db/bad.sql"].startswith("line 3")  # lot après le GO


# Ticket f3b6c7e1 : SSDT et SSMS écrivent la clé primaire « PRIMARY KEY CLUSTERED
# ([Id] ASC) » ; sqlglot la rend en PrimaryKeyColumnConstraint + Clustered, que la
# contrainte de table ignorait.
def _pk_of(sql: str, key: str = "dbo-client.schema.yaml") -> list[str] | None:
    result = _run({"db/db.sqlproj": _PROJ, "db/T.sql": sql})
    assert result.errors == []
    return _schemas(result)[key].get("x-primary-key")


def test_cle_primaire_clustered_ssdt_lue() -> None:
    sql = """CREATE TABLE [dbo].[Client] (
  [Id] INT IDENTITY(1,1) NOT NULL,
  [Nom] NVARCHAR(100) NOT NULL,
  CONSTRAINT [PK_Client] PRIMARY KEY CLUSTERED ([Id] ASC)
);"""
    assert _pk_of(sql) == ["Id"]


def test_cle_primaire_nonclustered_et_sans_asc_lues() -> None:
    for clause in ("PRIMARY KEY NONCLUSTERED ([Id] ASC)", "PRIMARY KEY CLUSTERED ([Id])"):
        sql = f"CREATE TABLE [dbo].[Client] ([Id] INT NOT NULL, CONSTRAINT [PK] {clause});"
        assert _pk_of(sql) == ["Id"], clause


def test_cle_primaire_composee_sans_ordre_ni_option() -> None:
    sql = """CREATE TABLE [dbo].[L] (
  [A] INT NOT NULL, [B] INT NOT NULL,
  CONSTRAINT [PK_L] PRIMARY KEY CLUSTERED ([A] ASC, [B] DESC) WITH (FILLFACTOR = 90)
);"""
    assert _pk_of(sql, "dbo-l.schema.yaml") == ["A", "B"]


def test_cle_primaire_noms_avec_espace_ou_parenthese() -> None:
    for clause in ("PRIMARY KEY CLUSTERED", "PRIMARY KEY"):
        sql = (
            "CREATE TABLE [dbo].[Client] ([Order ID] INT NOT NULL, [Montant (HT)] INT NOT NULL, "
            f"CONSTRAINT [PK] {clause} ([Order ID] ASC, [Montant (HT)]));"
        )
        assert _pk_of(sql) == ["Order ID", "Montant (HT)"], clause


def test_cle_primaire_par_alter_dans_un_autre_fichier() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/T.sql": "CREATE TABLE [dbo].[Cmd] ([Id] INT NOT NULL);",
        "db/pk.sql": "ALTER TABLE [dbo].[Cmd] ADD CONSTRAINT [PK_Cmd] "
        "PRIMARY KEY CLUSTERED ([Id] ASC);",
    }
    result = _run(files)
    assert result.errors == []
    assert _schemas(result)["dbo-cmd.schema.yaml"]["x-primary-key"] == ["Id"]


def test_cle_primaire_ecritures_deja_lues_inchangees() -> None:
    simple = "CREATE TABLE [dbo].[Client] ([Id] INT NOT NULL, CONSTRAINT [PK] PRIMARY KEY ([Id]));"
    colonne = "CREATE TABLE [dbo].[Client] ([Id] INT NOT NULL PRIMARY KEY, [X] INT NULL);"
    assert _pk_of(simple) == ["Id"]
    assert _pk_of(colonne) == ["Id"]


def test_unique_nonclustered_noms_sans_ordre() -> None:
    sql = (
        "CREATE TABLE [dbo].[Client] ([Id] INT NOT NULL, [Order ID] INT NOT NULL, "
        "CONSTRAINT [UQ] UNIQUE NONCLUSTERED ([Order ID] ASC));"
    )
    result = _run({"db/db.sqlproj": _PROJ, "db/T.sql": sql})
    assert _schemas(result)["dbo-client.schema.yaml"]["x-unique-keys"] == [["Order ID"]]


# Ticket 5e7bcf8f : Visual Studio enregistre en « UTF-8 avec signature », SSMS en
# UTF-16 ; un décodage UTF-8 « replace » rendait le fichier illisible ou les noms faux.
_CLIENT = (
    "CREATE TABLE [dbo].[Client] (\n  [Id] INT NOT NULL,\n  [Nom] NVARCHAR(100) NOT NULL,\n"
    "  [Email] VARCHAR(255) NULL\n);\n"
)


def _client_props(data: bytes) -> list[str]:
    result = _run({"db/db.sqlproj": _PROJ, "db/Client.sql": data})
    assert result.errors == []
    return sorted(_schemas(result)["dbo-client.schema.yaml"]["properties"])


def test_encodage_bom_utf8_lu() -> None:
    assert _client_props(b"\xef\xbb\xbf" + _CLIENT.encode()) == ["Email", "Id", "Nom"]


def test_encodage_utf16_avec_marque_lu() -> None:
    for codec in ("utf-16", "utf-16-le", "utf-16-be"):
        bom = {"utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}.get(codec, b"")
        assert _client_props(bom + _CLIENT.encode(codec)) == ["Email", "Id", "Nom"], codec


def test_encodage_windows_1252_garde_les_accents() -> None:
    data = _CLIENT.replace("[Nom]", "[Prénom]").encode("cp1252")
    assert _client_props(data) == ["Email", "Id", "Prénom"]


def test_encodage_sqlproj_avec_bom_lu() -> None:
    proj = '<Project><ItemGroup><Build Include="Client.sql" /></ItemGroup></Project>'
    files: dict[str, str | bytes] = {
        "db/db.sqlproj": b"\xef\xbb\xbf" + proj.encode(),
        "db/Client.sql": _CLIENT,
        "db/Hors.sql": "CREATE TABLE dbo.Hors ([x] INT NOT NULL);",
    }
    result = _run(files)
    assert result.errors == []
    assert set(_schemas(result)) == {"dbo-client.schema.yaml", "module-db-db.schema.yaml"}


def test_encodage_fichier_vide_ou_marque_seule_sans_objet_ni_erreur() -> None:
    for data in (b"", b"\xef\xbb\xbf"):
        result = _run({"db/db.sqlproj": _PROJ, "db/Vide.sql": data})
        assert result.errors == []
        assert [p for p in _schemas(result) if not p.startswith("module-")] == []


def test_encodage_marque_hors_numeros_de_ligne() -> None:
    text = "CREATE TABLE dbo.Ok ([x] INT NOT NULL);\nGO\nTHIS IS NOT SQL;"
    result = _run({"db/db.sqlproj": _PROJ, "db/bad.sql": b"\xef\xbb\xbf" + text.encode()})
    detail = next(e.detail for e in result.errors if e.source == "db/bad.sql")
    assert detail.startswith("line 3")
    ok = _schemas(result)["dbo-ok.schema.yaml"]
    assert ok["x-source"][0]["line"] == 1


# Ticket 878222ee : élément <Sdk>, motifs et casse du .sqlproj ; une inclusion qui ne
# trouve rien était abandonnée sans message.
_T = "CREATE TABLE [dbo].[{}] ([Id] INT NOT NULL);"
_DB_FILES = {
    "Db/dbo/Tables/Client.sql": _T.format("Client"),
    "Db/dbo/Tables/Commande.sql": _T.format("Commande"),
    "Db/dbo/Procs/P.sql": _T.format("P"),
}


def _tables(proj: str, files: dict[str, str] | None = None) -> tuple[set[str], PluginResult]:
    result = _run({"Db/Db.sqlproj": proj, **(files if files is not None else _DB_FILES)})
    return {p for p in _schemas(result) if not p.startswith("module-")}, result


def _old_proj(*includes: str) -> str:
    items = "".join(f'<Build Include="{i}" />' for i in includes)
    return f"<Project><ItemGroup>{items}</ItemGroup></Project>"


def test_sqlproj_sdk_en_element_inclut_le_dossier() -> None:
    proj = (
        '<Project DefaultTargets="Build"><Sdk Name="Microsoft.Build.Sql" Version="1.0.0" />'
        '<ItemGroup><Build Remove="dbo\\Procs\\**" /></ItemGroup></Project>'
    )
    tables, result = _tables(proj)
    assert tables == {"dbo-client.schema.yaml", "dbo-commande.schema.yaml"}
    assert result.errors == []
    assert result.statuses["Db/dbo/Tables/Client.sql"] == "traité"


def test_sqlproj_import_sdk_inclut_le_dossier() -> None:
    proj = '<Project><Import Project="Sdk.props" Sdk="Microsoft.Build.Sql" /></Project>'
    tables, _ = _tables(proj)
    assert len(tables) == 3


def test_sqlproj_sdk_dossier_sans_sql_sans_erreur() -> None:
    proj = '<Project><Sdk Name="Microsoft.Build.Sql" Version="1.0.0" /></Project>'
    tables, result = _tables(proj, {"Autre/T.sql": _T.format("T")})
    assert tables == set() and result.errors == []
    assert "module-db-db.schema.yaml" in _schemas(result)


def test_sqlproj_motifs_developpes() -> None:
    tables, result = _tables(_old_proj("dbo\\**\\*.sql"))
    assert len(tables) == 3 and result.errors == []
    tables, _ = _tables(_old_proj("dbo\\Tables\\*.sql"))
    assert tables == {"dbo-client.schema.yaml", "dbo-commande.schema.yaml"}


def test_sqlproj_inclusion_sans_tenir_compte_de_la_casse() -> None:
    tables, result = _tables(_old_proj("DBO\\tables\\client.sql", "dbo\\Tables\\Commande.sql"))
    assert tables == {"dbo-client.schema.yaml", "dbo-commande.schema.yaml"}
    assert result.errors == []


def test_sqlproj_inclusion_introuvable_signalee() -> None:
    tables, result = _tables(_old_proj("dbo\\Tables\\Client.sql", "dbo\\Tables\\Absente.sql"))
    assert tables == {"dbo-client.schema.yaml"}
    assert [(e.source, e.cause, e.detail) for e in result.errors] == [
        ("Db/Db.sqlproj", "sqlproj_include_missing", "Db/dbo/Tables/Absente.sql")
    ]


def test_sqlproj_chemin_remontant_retrouve() -> None:
    files = {"Db/T.sql": _T.format("T"), "Commun/Partage.sql": _T.format("Partage")}
    tables, result = _tables(_old_proj("T.sql", "..\\Commun\\Partage.sql"), files)
    assert tables == {"dbo-t.schema.yaml", "dbo-partage.schema.yaml"}
    assert result.errors == []


def test_sqlproj_projets_imbriques_regles_de_chacun() -> None:
    files = {
        "Db/Db.sqlproj": _old_proj("A.sql"),
        "Db/A.sql": _T.format("A"),
        "Db/Sub/Sub.sqlproj": '<Project Sdk="Microsoft.Build.Sql/1.0.0"></Project>',
        "Db/Sub/B.sql": _T.format("B"),
        "Db/Sub/Hors.sql": _T.format("Hors"),
        "Db/Hors.sql": _T.format("Hors2"),
    }
    result = _run(files)
    tables = {p for p in _schemas(result) if not p.startswith("module-")}
    assert tables == {"dbo-a.schema.yaml", "dbo-b.schema.yaml", "dbo-hors.schema.yaml"}


# Ticket 2d149899 : quand le dernier .sql/.sqlproj sort de la source, la sortie
# anticipée rendait un résultat vide avant de lire l'index : les objets restaient.
def _apply(raw: FakeRaw, result: PluginResult) -> FakeRaw:
    files = dict(raw.list_outputs())
    files.update({w.path: w.content for w in result.writes})
    for path in result.deletes:
        files.pop(path, None)
    return FakeRaw(files)


_PROJET_COMPLET = {
    "Db/Db.sqlproj": _old_proj("T.sql", "P.sql"),
    "Db/T.sql": "CREATE TABLE dbo.T ([d] NVARCHAR(MAX) NULL);",
    "Db/P.sql": "CREATE PROCEDURE dbo.P @Id INT\nAS\nBEGIN\n  SELECT 1;\nEND\n",
    "Db/dbo.T.d.schema.json": '{"type": "object"}',
}


def test_tous_fichiers_disparus_sorties_retirees() -> None:
    raw = _apply(FakeRaw(), _run(_PROJET_COMPLET))
    produced = {p for p in raw.list_outputs() if p.endswith(".schema.yaml")}
    assert {"dbo-t.schema.yaml", "module-db-db.schema.yaml"} <= produced
    assert FUNCTIONS_INDEX in raw.list_outputs()

    # Il ne reste que le schéma JSON de colonne (critère 5) : tout part.
    second = _run({"Db/dbo.T.d.schema.json": '{"type": "object"}'}, raw=raw)
    assert set(second.deletes) >= produced
    assert second.deleted == len(produced)
    assert second.errors == [] and second.writes == []
    raw = _apply(raw, second)
    assert raw.list_outputs() == {}  # index et index des fonctions compris

    # Troisième collecte sans fichier SQL : plus rien à faire (critère 3).
    third = _run({}, raw=raw)
    assert third.writes == [] and third.deletes == []


def test_jamais_de_fichier_sql_ne_rend_rien() -> None:
    result = _run({}, raw=FakeRaw({"autre.schema.yaml": "{}"}))
    assert result.writes == [] and result.deletes == [] and result.statuses == {}


def test_un_fichier_disparu_seul_retire() -> None:
    raw = _apply(FakeRaw(), _run(_PROJET_COMPLET))
    reste = {k: v for k, v in _PROJET_COMPLET.items() if k != "Db/P.sql"}
    reste["Db/Db.sqlproj"] = _old_proj("T.sql")
    second = _run(reste, raw=raw)
    assert "dbo-t.schema.yaml" not in second.deletes


def test_extensions_en_majuscules_lues() -> None:
    """Ticket ae2183f4 : `Client.SQL` et `Db.SQLPROJ` (projet venu de Windows) ; le
    chemin garde sa casse dans `x-source`."""
    files = {"Db/Db.SQLPROJ": _old_proj("Client.sql"), "Db/Client.SQL": _T.format("Client")}
    result = _run(files)
    assert result.errors == []
    schemas = _schemas(result)
    assert schemas["dbo-client.schema.yaml"]["x-source"][0]["file"] == "Db/Client.SQL"
    assert "module-db-db.schema.yaml" in schemas
