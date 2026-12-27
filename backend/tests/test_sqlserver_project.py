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
    s = _schemas(schemas)["db.ventes.commande.schema.yaml"]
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
        "db/Commande.sql": "CREATE TABLE ventes.Commande "
        "([Id] INT NOT NULL, [ClientId] INT NOT NULL);",
        "db/fk.sql": "ALTER TABLE ventes.Commande ADD CONSTRAINT fk FOREIGN KEY ([ClientId]) "
        "REFERENCES ventes.Client([Id]);",
        "db/desc.sql": "EXEC sp_addextendedproperty @name=N'MS_Description', "
        "@value=N'Les commandes', @level0type=N'SCHEMA', @level0name=N'ventes', "
        "@level1type=N'TABLE', @level1name=N'Commande';",
    }
    s = _schemas(_run(files))["db.ventes.commande.schema.yaml"]
    assert s["description"] == "Les commandes"
    # La table visée porte le nom du projet (ticket 1986dd5d).
    assert s["properties"]["ClientId"]["x-references"] == {
        "table": "db.ventes.Client",
        "column": "Id",
    }


def test_vue_derivee_et_calculee() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/V.sql": "CREATE VIEW ventes.Vue AS SELECT c.[Id], c.[Ref] AS R, c.[Prix]*2 AS D "
        "FROM ventes.Commande c;",
    }
    s = _schemas(_run(files))["db.ventes.vue.schema.yaml"]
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
    props = _schemas(_run(files))["db.dbo.t.schema.yaml"]["properties"]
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
    assert "db.dbo.a.schema.yaml" in schemas and "db.dbo.b.schema.yaml" in schemas


def test_colonne_json_convention() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/Commande.sql": "CREATE TABLE ventes.Commande ([Details] NVARCHAR(MAX) NULL);",
        "db/ventes.Commande.Details.schema.json": '{"type":"object"}',
    }
    schemas = _schemas(_run(files))
    col = schemas["db.ventes.commande.schema.yaml"]["properties"]["Details"]
    assert col["type"] == "string"
    assert col["contentMediaType"] == "application/json"
    assert col["contentSchema"] == {"$ref": "db.ventes.commande.details.schema.yaml"}
    content = schemas["db.ventes.commande.details.schema.yaml"]
    assert content["x-kind"] == "json-content"
    assert content["x-json-column"] == "ventes.Commande.Details"


def test_colonne_json_dbo_et_insensible_casse() -> None:
    files = {
        "db/db.sqlproj": _PROJ,
        "db/Commande.sql": "CREATE TABLE Commande ([Details] NVARCHAR(MAX) NULL);",
        "db/commande.details.schema.json": '{"type":"object"}',  # casse différente, dbo
    }
    schemas = _schemas(_run(files))
    assert "contentSchema" in schemas["db.dbo.commande.schema.yaml"]["properties"]["Details"]
    assert "db.dbo.commande.details.schema.yaml" in schemas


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
    content = _schemas(_run(files))["db.dbo.t.d.schema.yaml"]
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
    assert "contentSchema" not in schemas["db.dbo.t.schema.yaml"]["properties"]["d"]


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
    assert "db.dbo.gardee.schema.yaml" in schemas
    assert "db.dbo.retiree.schema.yaml" not in schemas
    assert "db.dbo.donnees.schema.yaml" not in schemas

    old = {
        "db/db.sqlproj": '<Project><ItemGroup><Build Include="Incluse.sql" />'
        "</ItemGroup></Project>",
        "db/Incluse.sql": "CREATE TABLE dbo.Incluse ([x] INT NOT NULL);",
        "db/Ignoree.sql": "CREATE TABLE dbo.Ignoree ([x] INT NOT NULL);",
    }
    schemas = _schemas(_run(old))
    assert "db.dbo.incluse.schema.yaml" in schemas and "db.dbo.ignoree.schema.yaml" not in schemas


def test_sans_sqlproj_signale() -> None:
    result = _run({"db/T.sql": "CREATE TABLE dbo.T ([x] INT NOT NULL);"})
    assert any(e.cause == "no_sqlproj" for e in result.errors)
    # Sans projet, pas de nom pour préfixer : la clé reste `dbo.t` (ticket 1986dd5d).
    assert "dbo.t.schema.yaml" in {w.path for w in result.writes}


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
    assert any(w.path == "db.dbo.t.schema.yaml" for w in third.writes)
    # 3. Une table supprimée (fichier retiré) → son schéma disparaît.
    gone = {"db/db.sqlproj": _PROJ, "db/U.sql": "CREATE TABLE dbo.U ([x] INT NOT NULL);"}
    fourth = _run(gone, raw=raw)
    assert "db.dbo.t.schema.yaml" in fourth.deletes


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
    assert "db.dbo.commande.schema.yaml" in _schemas(result)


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
    # 1.7 : schéma SQL écrit dans le schéma raw (`x-db-schema`, ticket 2d89ce07) ; les
    # projets déjà collectés sont relus une fois pour que la règle « Schéma SQL » s'y
    # applique.
    assert SqlServerProjectParser().version.startswith("1.7-sqlglot")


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
    assert index["outputs"] == ["db.dbo.t.schema.yaml", "module-db-db.schema.yaml"]
    # `x-source` de chaque schéma : clés anglaises.
    schema = _schemas(first)["db.dbo.t.schema.yaml"]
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
def _pk_of(sql: str, key: str = "db.dbo.client.schema.yaml") -> list[str] | None:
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
    assert _pk_of(sql, "db.dbo.l.schema.yaml") == ["A", "B"]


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
    assert _schemas(result)["db.dbo.cmd.schema.yaml"]["x-primary-key"] == ["Id"]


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
    assert _schemas(result)["db.dbo.client.schema.yaml"]["x-unique-keys"] == [["Order ID"]]


# Ticket 5e7bcf8f : Visual Studio enregistre en « UTF-8 avec signature », SSMS en
# UTF-16 ; un décodage UTF-8 « replace » rendait le fichier illisible ou les noms faux.
_CLIENT = (
    "CREATE TABLE [dbo].[Client] (\n  [Id] INT NOT NULL,\n  [Nom] NVARCHAR(100) NOT NULL,\n"
    "  [Email] VARCHAR(255) NULL\n);\n"
)


def _client_props(data: bytes) -> list[str]:
    result = _run({"db/db.sqlproj": _PROJ, "db/Client.sql": data})
    assert result.errors == []
    return sorted(_schemas(result)["db.dbo.client.schema.yaml"]["properties"])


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
    assert set(_schemas(result)) == {"db.dbo.client.schema.yaml", "module-db-db.schema.yaml"}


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
    ok = _schemas(result)["db.dbo.ok.schema.yaml"]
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
    assert tables == {"db.dbo.client.schema.yaml", "db.dbo.commande.schema.yaml"}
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
    assert tables == {"db.dbo.client.schema.yaml", "db.dbo.commande.schema.yaml"}


def test_sqlproj_inclusion_sans_tenir_compte_de_la_casse() -> None:
    tables, result = _tables(_old_proj("DBO\\tables\\client.sql", "dbo\\Tables\\Commande.sql"))
    assert tables == {"db.dbo.client.schema.yaml", "db.dbo.commande.schema.yaml"}
    assert result.errors == []


def test_sqlproj_inclusion_introuvable_signalee() -> None:
    tables, result = _tables(_old_proj("dbo\\Tables\\Client.sql", "dbo\\Tables\\Absente.sql"))
    assert tables == {"db.dbo.client.schema.yaml"}
    assert [(e.source, e.cause, e.detail) for e in result.errors] == [
        ("Db/Db.sqlproj", "sqlproj_include_missing", "Db/dbo/Tables/Absente.sql")
    ]


# Ticket 28c3041c : MSBuild permet plusieurs éléments séparés par « ; » dans un même
# `Include` ou `Remove` ; la valeur entière était cherchée comme un seul fichier.
def test_sqlproj_inclusion_a_plusieurs_elements_les_retient_tous() -> None:
    tables, result = _tables(_old_proj("dbo\\Tables\\Client.sql;dbo\\Tables\\Commande.sql"))
    assert tables == {"db.dbo.client.schema.yaml", "db.dbo.commande.schema.yaml"}
    assert result.errors == []
    # Une inclusion exacte et un motif, espaces autour du « ; » ignorés.
    tables, result = _tables(_old_proj("dbo\\Procs\\P.sql ; dbo\\Tables\\*.sql"))
    assert len(tables) == 3 and result.errors == []


def test_sqlproj_retrait_a_plusieurs_elements_s_applique_a_chacun() -> None:
    sdk = '<Project Sdk="Microsoft.Build.Sql/1.0.0"><ItemGroup>{}</ItemGroup></Project>'
    build = '<Build Remove="dbo\\Procs\\P.sql;dbo\\Tables\\Commande.sql" />'
    tables, result = _tables(sdk.format(build))
    assert tables == {"db.dbo.client.schema.yaml"} and result.errors == []
    none = '<None Include="dbo\\Procs\\P.sql; dbo\\Tables\\Client.sql" />'
    tables, result = _tables(sdk.format(none))
    assert tables == {"db.dbo.commande.schema.yaml"} and result.errors == []


def test_sqlproj_element_introuvable_d_une_liste_signale_seul() -> None:
    proj = _old_proj("dbo\\Tables\\Client.sql;dbo\\Tables\\Absente.sql;")
    tables, result = _tables(proj)
    assert tables == {"db.dbo.client.schema.yaml"}
    assert [(e.source, e.cause, e.detail) for e in result.errors] == [
        ("Db/Db.sqlproj", "sqlproj_include_missing", "Db/dbo/Tables/Absente.sql")
    ]


def test_sqlproj_chemin_remontant_retrouve() -> None:
    files = {"Db/T.sql": _T.format("T"), "Commun/Partage.sql": _T.format("Partage")}
    tables, result = _tables(_old_proj("T.sql", "..\\Commun\\Partage.sql"), files)
    assert tables == {"db.dbo.t.schema.yaml", "db.dbo.partage.schema.yaml"}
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
    # Chaque table sous le préfixe du projet qui la retient (ticket 1986dd5d).
    assert tables == {"db.dbo.a.schema.yaml", "sub.dbo.b.schema.yaml", "sub.dbo.hors.schema.yaml"}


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
    assert {"db.dbo.t.schema.yaml", "module-db-db.schema.yaml"} <= produced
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
    assert "db.dbo.t.schema.yaml" not in second.deletes


def test_extensions_en_majuscules_lues() -> None:
    """Ticket ae2183f4 : `Client.SQL` et `Db.SQLPROJ` (projet venu de Windows) ; le
    chemin garde sa casse dans `x-source`."""
    files = {"Db/Db.SQLPROJ": _old_proj("Client.sql"), "Db/Client.SQL": _T.format("Client")}
    result = _run(files)
    assert result.errors == []
    schemas = _schemas(result)
    assert schemas["db.dbo.client.schema.yaml"]["x-source"][0]["file"] == "Db/Client.SQL"
    assert "module-db-db.schema.yaml" in schemas


# Décision de Gael du 9 décembre 2026 (ticket 1986dd5d) : la clé d'un objet de table ou
# de vue est **toujours** préfixée par le nom de son projet (`A/A.sqlproj` → `a-dbo-client`).
# Deux projets d'une source sont deux bases : leurs tables homonymes étaient fondues en
# un objet aux colonnes mélangées.
_CLIENT_A = (
    "CREATE TABLE [dbo].[Client] ([Id] INT NOT NULL, [Nom] NVARCHAR(100) NOT NULL, "
    "[Email] VARCHAR(255) NULL);"
)
_CLIENT_B = (
    "CREATE TABLE [dbo].[Client] ([Id] INT NOT NULL, [Nom] NVARCHAR(100) NOT NULL, "
    "[Tel] VARCHAR(20) NULL);"
)


def _two_projects(**extra: str) -> dict[str, str]:
    return {
        "A/A.sqlproj": _PROJ,
        "A/dbo/Tables/Client.sql": _CLIENT_A,
        "B/B.sqlproj": _PROJ,
        "B/dbo/Tables/Client.sql": _CLIENT_B,
        **extra,
    }


def test_deux_projets_table_homonyme_deux_objets_prefixes_par_le_projet() -> None:
    result = _run(_two_projects())
    schemas = _schemas(result)
    assert "dbo.client.schema.yaml" not in schemas
    a, b = schemas["a.dbo.client.schema.yaml"], schemas["b.dbo.client.schema.yaml"]
    assert sorted(a["properties"]) == ["Email", "Id", "Nom"]
    assert sorted(b["properties"]) == ["Id", "Nom", "Tel"]
    assert [s["file"] for s in a["x-source"]] == ["A/dbo/Tables/Client.sql"]
    assert [s["file"] for s in b["x-source"]] == ["B/dbo/Tables/Client.sql"]
    assert a["$id"] == "a.dbo.client.schema.yaml" and b["$id"] == "b.dbo.client.schema.yaml"
    assert a["title"] == "Client"
    assert result.errors == []


def test_source_a_un_seul_projet_cles_prefixees_aussi() -> None:
    """« Préfixe toujours » : une source à un seul projet change de clé elle aussi."""
    result = _run({"db/db.sqlproj": _PROJ, "db/T.sql": _T.format("T")})
    schemas = _schemas(result)
    assert set(schemas) == {"db.dbo.t.schema.yaml", "module-db-db.schema.yaml"}
    assert schemas["db.dbo.t.schema.yaml"]["$id"] == "db.dbo.t.schema.yaml"


def test_prefixe_nom_du_projet_slugifie_sans_son_dossier() -> None:
    files = {
        "src/Boutique.Db/Boutique.Db.sqlproj": _PROJ,
        "src/Boutique.Db/Client.sql": _T.format("Client"),
    }
    assert "boutique-db.dbo.client.schema.yaml" in _schemas(_run(files))


def test_alter_et_propriete_etendue_restent_dans_leur_projet() -> None:
    """Critère 2 : ce qu'un autre fichier du projet A ajoute à `dbo.Client` ne touche
    pas la table homonyme du projet B."""
    desc = (
        "EXEC sp_addextendedproperty @name=N'MS_Description', @value=N'Clients de A', "
        "@level0type=N'SCHEMA', @level0name=N'dbo', @level1type=N'TABLE', @level1name=N'Client';"
    )
    files = _two_projects(
        **{
            "A/pk.sql": "ALTER TABLE dbo.Client ADD CONSTRAINT pk PRIMARY KEY ([Id]);",
            "A/desc.sql": desc,
        }
    )
    schemas = _schemas(_run(files))
    a, b = schemas["a.dbo.client.schema.yaml"], schemas["b.dbo.client.schema.yaml"]
    assert a["description"] == "Clients de A" and a["x-primary-key"] == ["Id"]
    assert "description" not in b and "x-primary-key" not in b


def test_cle_etrangere_vise_la_table_de_son_projet() -> None:
    """Critère 3 : `REFERENCES dbo.Client` écrit dans A se résout, par l'explorateur, vers
    `a.dbo.client` et non vers la table homonyme de B."""
    from ossie_studio.sources.explorer import ExplorerObject, SourceEntries
    from ossie_studio.sources.explorer_detail import SpaceObjects

    commande = (
        "CREATE TABLE dbo.Commande ([Id] INT NOT NULL, "
        "[ClientId] INT NOT NULL REFERENCES dbo.Client([Id]));"
    )
    schemas = _schemas(_run(_two_projects(**{"A/Commande.sql": commande})))
    prop = schemas["a.dbo.commande.schema.yaml"]["properties"]["ClientId"]
    assert prop["x-references"] == {"table": "A.dbo.Client", "column": "Id"}
    objects = [
        ExplorerObject(file, str(s["title"]), "table", 0, "", "sqlserver-projet", (), "")
        for file, s in schemas.items()
    ]
    entries = SourceEntries("src", "Src", "git", "", True, objects, [])
    target = SpaceObjects([entries], "origin").by_table("A.dbo.Client", "src")
    assert target is not None and target.file == "a.dbo.client.schema.yaml"


def test_meme_create_table_deux_fois_dans_un_projet_erreur_qui_nomme_les_deux_fichiers() -> None:
    """Critère 5 : deux `CREATE TABLE dbo.T` dans un même projet ne sont plus fusionnés ;
    les deux fichiers sont en erreur et l'objet n'est pas écrit."""
    files = {"db/db.sqlproj": _PROJ, "db/T1.sql": _T.format("T"), "db/T2.sql": _T.format("T")}
    result = _run(files)
    assert "db.dbo.t.schema.yaml" not in _schemas(result)
    errors = sorted((e.source, e.cause) for e in result.errors)
    assert errors == [("db/T1.sql", "sql_object_duplicate"), ("db/T2.sql", "sql_object_duplicate")]
    assert all("db/T1.sql" in e.detail and "db/T2.sql" in e.detail for e in result.errors)
    assert result.statuses["db/T1.sql"] == "erreur" and result.statuses["db/T2.sql"] == "erreur"


def test_doublon_apparu_apres_coup_l_objet_garde_son_dernier_schema() -> None:
    """Comme `key_collision` des autres parseurs : rien n'est écrit, rien n'est retiré."""
    first = _run({"db/db.sqlproj": _PROJ, "db/T1.sql": _T.format("T")})
    raw = _apply(FakeRaw(), first)
    files = {"db/db.sqlproj": _PROJ, "db/T1.sql": _T.format("T"), "db/T2.sql": _T.format("T")}
    second = _run(files, raw=raw)
    assert "db.dbo.t.schema.yaml" not in second.deletes
    assert "db.dbo.t.schema.yaml" not in {w.path for w in second.writes}
    index = next(w for w in second.writes if w.path == "manifest-sqlserver-projet.yaml")
    assert "db.dbo.t.schema.yaml" in yaml.safe_load(index.content)["outputs"]


def test_fichier_partage_par_deux_projets_un_objet_par_projet_procedure_une_fois() -> None:
    """Écueil du ticket : un `.sql` inclus par deux projets leur appartient à tous deux ;
    ses procédures et ses erreurs ne sont pas comptées deux fois."""
    shared = (
        _T.format("Pays")
        + "\nGO\nCREATE PROCEDURE dbo.P @Id INT\nAS\nBEGIN\n  SELECT 1;\nEND\nGO\nFOO BAR;\n"
    )
    files = {
        "A/A.sqlproj": _old_proj("..\\Commun\\Pays.sql"),
        "B/B.sqlproj": _old_proj("..\\Commun\\Pays.sql"),
        "Commun/Pays.sql": shared,
    }
    result = _run(files)
    schemas = _schemas(result)
    assert {"a.dbo.pays.schema.yaml", "b.dbo.pays.schema.yaml"} <= set(schemas)
    index = yaml.safe_load(next(w for w in result.writes if w.path == FUNCTIONS_INDEX).content)
    assert len(index["files"]["Commun/Pays.sql"]["functions"]) == 1
    assert len(result.errors) == 1 and result.errors[0].source == "Commun/Pays.sql"


def test_colonne_json_rattachee_au_projet_dont_le_dossier_contient_le_fichier() -> None:
    """Critère 6 : `A/dbo.T.d.schema.json` décrit la colonne de la table de A seulement ;
    un fichier de même cible sous B décrit celle de B, sans doublon signalé."""
    table = "CREATE TABLE dbo.T ([d] NVARCHAR(MAX) NULL);"
    files = {
        "A/A.sqlproj": _PROJ,
        "A/T.sql": table,
        "A/dbo.T.d.schema.json": '{"type": "object", "title": "de A"}',
        "B/B.sqlproj": _PROJ,
        "B/T.sql": table,
    }
    result = _run(files)
    schemas = _schemas(result)
    col_a = schemas["a.dbo.t.schema.yaml"]["properties"]["d"]
    assert col_a["contentSchema"] == {"$ref": "a.dbo.t.d.schema.yaml"}
    assert schemas["a.dbo.t.d.schema.yaml"]["title"] == "de A"
    assert "contentSchema" not in schemas["b.dbo.t.schema.yaml"]["properties"]["d"]
    assert result.errors == []

    files["B/sub/dbo.T.d.schema.json"] = '{"type": "object", "title": "de B"}'
    result = _run(files)
    schemas = _schemas(result)
    assert schemas["b.dbo.t.d.schema.yaml"]["title"] == "de B"
    assert schemas["a.dbo.t.d.schema.yaml"]["title"] == "de A"
    assert result.errors == []


def test_deux_projets_de_meme_nom_collision_signalee_rien_de_fondu() -> None:
    """Le préfixe est le nom du projet : deux `Db.sqlproj` de dossiers différents qui
    portent la même table donnent la même clé. Jamais de fusion : `key_collision`."""
    files = {
        "v1/Db.sqlproj": _PROJ,
        "v1/Client.sql": _CLIENT_A,
        "v2/Db.sqlproj": _PROJ,
        "v2/Client.sql": _CLIENT_B,
    }
    result = _run(files)
    assert "db.dbo.client.schema.yaml" not in _schemas(result)
    assert sorted((e.source, e.cause) for e in result.errors) == [
        ("v1/Client.sql", "key_collision"),
        ("v2/Client.sql", "key_collision"),
    ]
    assert all("v1/Db.sqlproj" in e.detail and "v2/Db.sqlproj" in e.detail for e in result.errors)


def test_projet_collecte_en_1_3_relu_ancienne_cle_retiree_nouvelle_ecrite() -> None:
    """Ce qui sera annoncé : à la première collecte après la mise à jour, `dbo-t` part et
    `db.dbo.t` arrive (clé du ticket 37a9e957), sans que les fichiers aient changé."""
    files = {"db/db.sqlproj": _PROJ, "db/T.sql": _T.format("T")}
    first = _run(files)
    index = yaml.safe_load(
        next(w for w in first.writes if w.path == "manifest-sqlserver-projet.yaml").content
    )
    old = {**index, "parser": "1.3-sqlglot0", "outputs": ["dbo-t.schema.yaml"]}
    index_name = "manifest-sqlserver-projet.yaml"
    raw = FakeRaw({index_name: yaml.safe_dump(old), "dbo-t.schema.yaml": "{}"})
    second = _run(files, raw=raw)
    assert "dbo-t.schema.yaml" in second.deletes
    assert "db.dbo.t.schema.yaml" in {w.path for w in second.writes}


def test_projet_collecte_en_1_5_relu_cle_a_tirets_retiree_cle_a_points_ecrite() -> None:
    """Ticket 37a9e957 : à la première collecte après la mise à jour, `db-dbo-t` part et
    `db.dbo.t` arrive, avec son schéma de contenu (`db-dbo-t-d` → `db.dbo.t.d`)."""
    files = {
        "db/db.sqlproj": _PROJ,
        "db/T.sql": "CREATE TABLE dbo.T ([d] NVARCHAR(MAX) NULL);",
        "db/dbo.t.d.schema.json": '{"type":"object"}',
    }
    first = _run(files)
    index_name = "manifest-sqlserver-projet.yaml"
    index = yaml.safe_load(next(w for w in first.writes if w.path == index_name).content)
    old_outputs = ["db-dbo-t.schema.yaml", "db-dbo-t-d.schema.yaml", "module-db-db.schema.yaml"]
    old = {**index, "parser": "1.5-sqlglot0", "outputs": old_outputs}
    raw = FakeRaw({index_name: yaml.safe_dump(old), **{name: "{}" for name in old_outputs}})
    second = _run(files, raw=raw)
    assert {"db-dbo-t.schema.yaml", "db-dbo-t-d.schema.yaml"} <= set(second.deletes)
    assert {"db.dbo.t.schema.yaml", "db.dbo.t.d.schema.yaml"} <= {w.path for w in second.writes}
    assert _schemas(second)["db.dbo.t.schema.yaml"]["properties"]["d"]["contentSchema"] == {
        "$ref": "db.dbo.t.d.schema.yaml"
    }


def test_tables_que_seul_le_point_distinguait_deux_objets() -> None:
    """`dbo.a_b` et `dbo_a.b` ne se confondent plus (`db.dbo.a-b`, `db.dbo-a.b`) ; la casse
    reste une collision (test suivant : `dbo.a_b` et `dbo.[a-b]`)."""
    files = {
        "db/db.sqlproj": _PROJ,
        "db/A.sql": "CREATE TABLE dbo.a_b ([x] INT NOT NULL);",
        "db/B.sql": "CREATE TABLE dbo_a.b ([y] INT NOT NULL);",
    }
    result = _run(files)
    assert result.errors == []
    schemas = _schemas(result)
    assert sorted(schemas["db.dbo.a-b.schema.yaml"]["properties"]) == ["x"]
    assert sorted(schemas["db.dbo-a.b.schema.yaml"]["properties"]) == ["y"]


def test_deux_tables_d_un_projet_de_meme_cle_collision_signalee() -> None:
    """`dbo.a_b` et `dbo.[a-b]` donnent la même clé : l'une écrasait l'autre sans rien dire."""
    files = {
        "db/db.sqlproj": _PROJ,
        "db/A.sql": "CREATE TABLE dbo.a_b ([x] INT NOT NULL);",
        "db/B.sql": "CREATE TABLE dbo.[a-b] ([y] INT NOT NULL);",
    }
    result = _run(files)
    assert "db.dbo.a-b.schema.yaml" not in _schemas(result)
    assert sorted((e.source, e.cause) for e in result.errors) == [
        ("db/A.sql", "key_collision"),
        ("db/B.sql", "key_collision"),
    ]


def test_schema_sql_ecrit_dans_le_schema_raw_tel_que_le_projet_l_ecrit() -> None:
    """Ticket 2d89ce07 (décision de Gael du 11/12/2026) : le nom exact du schéma SQL
    d'une table ou d'une vue est écrit dans son schéma raw (`x-db-schema`), pour la
    règle de tri « Schéma SQL »."""
    files = {
        "db/db.sqlproj": _PROJ,
        "db/Commande.sql": "CREATE TABLE [STAGING].[Commande] ([Id] INT NOT NULL);",
        "db/Client.sql": "CREATE TABLE app.Client ([Id] INT NOT NULL);",
        "db/V.sql": "CREATE VIEW Ventes.Vue AS SELECT c.[Id] FROM app.Client c;",
    }
    result = _run(files)
    assert result.errors == []
    schemas = _schemas(result)
    assert schemas["db.staging.commande.schema.yaml"]["x-db-schema"] == "STAGING"
    assert schemas["db.app.client.schema.yaml"]["x-db-schema"] == "app"
    assert schemas["db.ventes.vue.schema.yaml"]["x-db-schema"] == "Ventes"


# --- Ticket 286b7d33 : le type tel qu'écrit est lu dans la définition de la colonne -------


def _props(sql: str) -> dict[str, dict]:
    """Colonnes de l'unique table d'un script, lues par le parseur complet."""
    schemas = _schemas(_run({"Boutique/Boutique.sqlproj": _PROJ, "Boutique/dbo/T.sql": sql}))
    tables = [s for path, s in schemas.items() if not path.startswith("module-")]
    assert len(tables) == 1, sorted(schemas)
    return tables[0]["properties"]


def test_type_lu_dans_la_definition_et_non_a_la_premiere_occurrence() -> None:
    props = _props(
        "CREATE TABLE [dbo].[RendezVous] (\n"
        "    [Id] INT NOT NULL,\n"
        "    [CreeLe] DATE NOT NULL,\n"
        "    [Date] DATE NOT NULL,\n"
        "    [Texte] NVARCHAR(200) NULL\n"
        ");"
    )
    assert props["Date"]["x-db-type"] == "DATE"
    assert props["Date"]["type"] == "string" and props["Date"]["format"] == "date"
    assert props["Texte"]["x-db-type"] == "NVARCHAR(200)"


@pytest.mark.parametrize(
    ("sql", "column", "expected"),
    [
        # Le nom de la colonne apparaît avant sa définition.
        (
            "CREATE TABLE dbo.Client (\n  -- Nom du client, Email de connexion\n"
            "  [Nom] NVARCHAR(50), [Email] VARCHAR(120));",
            "Email",
            "VARCHAR(120)",
        ),
        (
            "CREATE TABLE dbo.Client (/* Nom du client */ [Nom] NVARCHAR(50));",
            "Nom",
            "NVARCHAR(50)",
        ),
        (
            "CREATE TABLE dbo.R ([Libelle] NVARCHAR(20) DEFAULT 'Date inconnue', [Date] DATE);",
            "Date",
            "DATE",
        ),
        ("CREATE TABLE dbo.Date ([Id] INT, [Date] datetime2(3));", "Date", "datetime2(3)"),
        (
            "CREATE TABLE dbo.R ([Id] INT CONSTRAINT Prix CHECK ([Id] > 0), [Prix] money);",
            "Prix",
            "money",
        ),
        # Formes d'écriture.
        ('CREATE TABLE dbo.R ("Prix" decimal(10, 2));', "Prix", "decimal(10, 2)"),
        ("CREATE TABLE dbo.R (prix NVARCHAR(MAX));", "prix", "NVARCHAR(MAX)"),
        ("CREATE TABLE dbo.R ([ Prix (HT) ] real);", " Prix (HT) ", "real"),
        ("CREATE TABLE dbo.R ([Notes] ntext);", "Notes", "ntext"),
        ("CREATE TABLE dbo.R ([Prénom] nvarchar ( 40 ));", "Prénom", "nvarchar ( 40 )"),
        # Sans type d'un seul mot juste après le nom : le type lu par sqlglot (repli).
        ("CREATE TABLE dbo.R ([Nom] /* libellé */ int);", "Nom", "integer"),
        ("CREATE TABLE dbo.R ([Nom] [nvarchar](50));", "Nom", "nvarchar(50)"),
    ],
)
def test_type_ecrit_cas_limites(sql: str, column: str, expected: str) -> None:
    assert _props(sql)[column]["x-db-type"] == expected


def test_type_qualifie_par_un_schema_jamais_coupe() -> None:
    """`dbo.Telephone` donnait le type `dbo` : un mot qui n'est pas un type."""
    prop = _props("CREATE TABLE dbo.R ([Tel] dbo.Telephone NOT NULL);")["Tel"]
    assert prop["x-db-type"].lower() != "dbo"


def test_colonne_calculee_inchangee() -> None:
    props = _props("CREATE TABLE dbo.R ([Date] DATE, [Annee] AS (YEAR([Date])));")
    assert props["Annee"]["x-computed"] == "(YEAR([Date]))"
    assert "x-db-type" not in props["Annee"]
    assert props["Date"]["x-db-type"] == "DATE"
