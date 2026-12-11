"""Contrats GraphQL et WSDL trouvés dans une source Git (ticket docflow e98c93a1, epic
« Contrats — espace Contrats et formats GraphQL / WSDL »).

Les parseurs `graphql` et `wsdl` s'alignent sur `openapi` : reconnus par leur contenu,
identifiés par le chemin du fichier, un schéma raw par type, les opérations en
`x-used-by` ; un import externe ou un type absent n'est pas suivi mais signalé.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ossie_studio.models import GitSpace
from ossie_studio.parsers import graphql, wsdl
from ossie_studio.parsers.base import (
    STATUT_ERREUR,
    STATUT_TRAITE,
    FileRow,
    ParserError,
    PluginContext,
    PluginResult,
)
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.parsers.registry import (
    code_plugins,
    conflicting_glob,
    contract_plugins,
    select_code_plugins,
)
from ossie_studio.sources.collect import SourceCollector
from ossie_studio.sources.collect_core import KEY_COLLISION, checksum
from ossie_studio.sources.explorer import (
    FAMILIES,
    FAMILY_GRAPHQL,
    FAMILY_WSDL,
    collect_source_entries,
)
from tests.test_collect_service import (
    _base_branch,
    _make_bare_with,
    _nothing_written,
    _push,
    _raw,
    setup,
)

__all__ = ["setup"]  # fixture importée : pytest la trouve dans ce module

_SDL = '''"""Une commande passée par un client."""
type Commande implements Node {
  id: ID!
  numero: Int!
  passeeLe: DateTime
  lignes: [Ligne!]!
  statut: Statut
  montant: Money
}

type Ligne {
  quantite: Int!
  libelle: String
}

interface Node { id: ID! }

enum Statut { OUVERTE CLOSE }

input NouvelleCommande { numero: Int! }

union Resultat = Commande | Ligne

scalar DateTime

type Query {
  commande(id: ID!): Commande
}

type Mutation {
  passer(entree: NouvelleCommande!): Commande!
}
'''

_INTROSPECTION = {
    "data": {
        "__schema": {
            "queryType": {"name": "Query"},
            "mutationType": None,
            "subscriptionType": None,
            "types": [
                {
                    "kind": "OBJECT",
                    "name": "Query",
                    "fields": [
                        {
                            "name": "client",
                            "args": [],
                            "type": {"kind": "OBJECT", "name": "Client", "ofType": None},
                        }
                    ],
                },
                {
                    "kind": "OBJECT",
                    "name": "Client",
                    "description": "Un client.",
                    "fields": [
                        {
                            "name": "nom",
                            "args": [],
                            "type": {
                                "kind": "NON_NULL",
                                "name": None,
                                "ofType": {"kind": "SCALAR", "name": "String", "ofType": None},
                            },
                        }
                    ],
                },
                {"kind": "SCALAR", "name": "String"},
                {"kind": "OBJECT", "name": "__Type", "fields": []},
            ],
        }
    }
}

_WSDL11 = """<?xml version="1.0" encoding="UTF-8"?>
<definitions name="Commandes"
    xmlns="http://schemas.xmlsoap.org/wsdl/"
    xmlns:xs="http://www.w3.org/2001/XMLSchema"
    xmlns:tns="urn:commandes"
    targetNamespace="urn:commandes">
  <types>
    <xs:schema targetNamespace="urn:commandes">
      <xs:import namespace="urn:commun" schemaLocation="types/commun.xsd"/>
      <xs:complexType name="Commande">
        <xs:annotation><xs:documentation>Une commande.</xs:documentation></xs:annotation>
        <xs:sequence>
          <xs:element name="numero" type="xs:int"/>
          <xs:element name="passeeLe" type="xs:dateTime"/>
          <xs:element name="note" type="xs:string" minOccurs="0"/>
          <xs:element name="lignes" type="tns:Ligne" maxOccurs="unbounded"/>
          <xs:element name="adresse" type="c:Adresse" xmlns:c="urn:commun"/>
        </xs:sequence>
        <xs:attribute name="devise" type="xs:string" use="required"/>
      </xs:complexType>
      <xs:complexType name="Ligne">
        <xs:sequence><xs:element name="quantite" type="xs:int"/></xs:sequence>
      </xs:complexType>
      <xs:element name="Commande" type="tns:Commande"/>
      <xs:element name="Accuse">
        <xs:complexType><xs:sequence>
          <xs:element name="ok" type="xs:boolean"/>
        </xs:sequence></xs:complexType>
      </xs:element>
    </xs:schema>
  </types>
  <message name="PasserRequete"><part name="corps" element="tns:Commande"/></message>
  <message name="PasserReponse"><part name="corps" element="tns:Accuse"/></message>
  <portType name="CommandesPort">
    <operation name="passer">
      <input message="tns:PasserRequete"/>
      <output message="tns:PasserReponse"/>
    </operation>
  </portType>
</definitions>
"""

_WSDL20 = """<?xml version="1.0"?>
<description xmlns="http://www.w3.org/ns/wsdl" targetNamespace="urn:x">
  <types/>
</description>
"""

_POM = """<?xml version="1.0"?>
<project><modelVersion>4.0.0</modelVersion></project>
"""

_PACKAGE_JSON = '{"name": "front", "version": "1.0.0", "dependencies": {}}'

_PREFIX_SDL = "api-schema-graphql"
_PREFIX_INTRO = "api-introspection-json"
_PREFIX_WSDL = "soap-commandes-wsdl"


def _repo_files() -> dict[str, str]:
    return {
        "api/schema.graphql": _SDL,
        "api/introspection.json": json.dumps(_INTROSPECTION),
        "soap/commandes.wsdl": _WSDL11,
        "soap/v2.wsdl": _WSDL20,
        "build/pom.xml": _POM,
        "front/package.json": _PACKAGE_JSON,
    }


def _by_key(objects: list) -> dict[str, dict]:  # type: ignore[type-arg]
    return {o.key: load_schema(o.schema) for o in objects}


# --- reconnaissance par contenu -------------------------------------------------


def test_sniff_graphql_sdl_et_introspection() -> None:
    assert graphql.sniff_contract("a/schema.graphqls", b"type A { x: Int }") == "graphql"
    raw = json.dumps(_INTROSPECTION).encode()
    assert graphql.sniff_contract("a/intro.json", raw) == "graphql"
    assert graphql.sniff_contract("a/intro.json", b'{"__schema": {"types": []}}') == "graphql"
    assert graphql.sniff_contract("front/package.json", _PACKAGE_JSON.encode()) is None
    # Un JSON illisible qui porte `__schema` est retenu, pour être signalé.
    assert graphql.sniff_contract("a/cassé.json", b'{"__schema": ') == "graphql"


# Ticket e7b390cc : un `.graphql` de requêtes clientes (aucun type déclaré) était pris
# pour un contrat, copié dans raw et listé dans « Rechercher les contrats ».
_CLIENT_QUERIES = (
    b"query GetUser($id: ID!) { user(id: $id) { id name } }\nfragment F on User { id }\n"
)


def test_sniff_graphql_requetes_clientes_vide_ou_commentaires_ignores() -> None:
    for raw in (_CLIENT_QUERIES, b"", b"  \n", b"# rien ici\n  # ni la\n"):
        assert graphql.sniff_contract("g/q.graphql", raw) is None, raw
        assert graphql.inspect_contract("g/q.graphql", raw) is None, raw
    # Écueil : déposé comme contrat d'import, un fichier de requêtes est refusé.
    from ossie_studio.contrats.format import ContractError
    from ossie_studio.imports.contracts import analyze_file

    with pytest.raises(ContractError) as refused:
        analyze_file("q.graphql", _CLIENT_QUERIES)
    assert refused.value.code == "import_contract_unrecognized"


def test_sniff_graphql_definitions_du_systeme_de_types_retenues() -> None:
    for raw in (
        _SDL.encode(),
        b"type T { a: Int }\nquery Q { t { a } }\n",  # types et requêtes mêlés
        b"extend type Query { extra: Int }\n",
        b"schema { query: Query }\n",
        b"directive @key(fields: String) on OBJECT\n",
        b"type Casse { a: Int \n",  # commence comme un schéma, mal formé : signalé
    ):
        assert graphql.sniff_contract("g/s.graphqls", raw) == "graphql", raw


def test_requetes_clientes_ni_copie_ni_erreur_et_faux_contrat_retire() -> None:
    files = {"g/q.graphql": _CLIENT_QUERIES, "g/v.graphql": b"", "g/s.graphql": _SDL.encode()}
    result = _run_graphql(files)
    assert result.errors == []
    assert "g/q.graphql" not in result.statuses and "g/v.graphql" not in result.statuses
    index = next(w.content for w in result.writes if w.path == "contracts-index-graphql.yaml")
    assert "g/q.graphql" not in index and "g/s.graphql" in index
    broken = _run_graphql({"g/b.graphql": b"type Casse { a: Int \n"})
    assert [(e.source, e.cause) for e in broken.errors] == [("g/b.graphql", "syntax")]
    # Une source collectée avant la correction : la copie du faux contrat est retirée.
    old_index = "contracts:\n- path: g/contrat.full.graphql\n  source: g/q.graphql\n"
    raw = _Raw()
    raw.files = {"contracts-index-graphql.yaml": old_index,
                 "contracts/g/contrat.full.graphql": _CLIENT_QUERIES.decode()}  # fmt: skip
    context = PluginContext(
        files=[FileRow(path="g/q.graphql", crc=checksum(_CLIENT_QUERIES))],
        contents={"g/q.graphql": _CLIENT_QUERIES},
        raw=raw,
        params={},
        force=False,
        branch="main",
    )
    again = graphql.GraphQLParser().run(context)
    assert "contracts/g/contrat.full.graphql" in again.deletes


def test_sniff_wsdl_11_et_20() -> None:
    assert wsdl.sniff_contract("s/c.wsdl", _WSDL11.encode()) == "wsdl"
    assert wsdl.sniff_contract("s/v2.xml", _WSDL20.encode()) == "wsdl20"
    assert wsdl.sniff_contract("build/pom.xml", _POM.encode()) is None
    assert wsdl.sniff_contract("s/c.yaml", _WSDL11.encode()) is None


def test_les_parseurs_se_choisissent_sur_une_source_git() -> None:
    assert {"graphql", "wsdl"} <= {p.id for p in code_plugins()}
    assert {"openapi", "graphql", "wsdl"} <= {p.id for p in contract_plugins()}
    plugins = select_code_plugins(["csharp", "openapi", "graphql", "wsdl"])
    assert [p.id for p in plugins] == ["csharp", "openapi", "graphql", "wsdl"]
    # `openapi` et `graphql` partagent `**/*.json` : le contenu départage.
    assert conflicting_glob(["csharp", "openapi", "graphql", "wsdl", "markdown"]) is None


def test_familles_de_l_explorateur() -> None:
    assert {FAMILY_GRAPHQL, FAMILY_WSDL} <= set(FAMILIES)


# --- conversion GraphQL ----------------------------------------------------------


def test_graphql_sdl_un_schema_par_type_non_null_requis() -> None:
    objects, notes = graphql.contract_schemas("api/schema.graphql", _SDL.encode())
    schemas = _by_key(objects)
    # Un schéma par type, input, enum, interface et union ; ni racines, ni scalaires.
    assert set(schemas) == {
        f"{_PREFIX_SDL}-{name}"
        for name in ("commande", "ligne", "node", "statut", "nouvellecommande", "resultat")
    }
    commande = schemas[f"{_PREFIX_SDL}-commande"]
    assert commande["$id"] == f"{_PREFIX_SDL}-commande.schema.yaml"
    assert commande["description"] == "Une commande passée par un client."
    assert commande["required"] == ["id", "numero", "lignes"]  # critère 3
    props = commande["properties"]
    assert props["numero"] == {"type": "integer"}
    assert props["id"] == {"type": "string", "x-graphql-scalar": "ID"}
    assert props["passeeLe"] == {"type": "string", "format": "date-time"}
    ligne = {"$ref": f"{_PREFIX_SDL}-ligne.schema.yaml"}
    assert props["lignes"] == {"type": "array", "items": ligne}
    assert props["statut"] == {"$ref": f"{_PREFIX_SDL}-statut.schema.yaml"}
    assert commande["x-graphql-implements"] == ["Node"]
    assert commande["x-source"] == {"file": "api/schema.graphql", "pointer": "#/types/Commande"}
    assert commande["x-used-by"] == ["Mutation.passer", "Query.commande"]
    assert schemas[f"{_PREFIX_SDL}-statut"]["enum"] == ["OUVERTE", "CLOSE"]
    assert schemas[f"{_PREFIX_SDL}-nouvellecommande"]["x-used-by"] == ["Mutation.passer"]
    assert len(schemas[f"{_PREFIX_SDL}-resultat"]["anyOf"]) == 2
    # Critère 5 : type absent → x-unresolved-type, signalé, non suivi.
    assert props["montant"] == {"x-unresolved-type": "Money"}
    assert [(n.source, n.cause, n.detail) for n in notes] == [
        ("api/schema.graphql", "unresolved_type", "Money")
    ]


def test_graphql_introspection() -> None:
    raw = json.dumps(_INTROSPECTION).encode()
    objects, notes = graphql.contract_schemas("api/introspection.json", raw)
    schemas = _by_key(objects)
    assert set(schemas) == {f"{_PREFIX_INTRO}-client"}
    client = schemas[f"{_PREFIX_INTRO}-client"]
    assert client["required"] == ["nom"]
    assert client["properties"]["nom"] == {"type": "string"}
    assert client["x-used-by"] == ["Query.client"]
    assert notes == []


def test_graphql_mal_forme() -> None:
    with pytest.raises(ParserError) as exc:
        graphql.contract_schemas("api/cassé.graphql", b"type A { x: ")
    assert exc.value.code == "syntax"


# Ticket aeaf6ab4 (3) : un SDL très imbriqué faisait lever RecursionError à graphql-core,
# rattrapé en `parser_crashed` sans rien dire d'utile.
_DEEP_SDL = ("type Query { a: " + "[" * 5000 + "String" + "]" * 5000 + " }").encode()


def test_graphql_sdl_trop_imbrique_refuse_en_syntaxe() -> None:
    with pytest.raises(ParserError) as exc:
        graphql.contract_schemas("api/profond.graphql", _DEEP_SDL)
    assert (exc.value.code, exc.value.detail) == ("syntax", "imbrication trop profonde")
    found = graphql.inspect_contract("api/profond.graphql", _DEEP_SDL)
    assert found is not None and (found.status, found.error) == (
        "invalid",
        "imbrication trop profonde",
    )


def test_graphql_sdl_trop_imbrique_schema_executable_refuse_en_syntaxe() -> None:
    with pytest.raises(ParserError) as exc:
        graphql.executable_schema("api/profond.graphql", _DEEP_SDL)
    assert (exc.value.code, exc.value.detail) == ("syntax", "imbrication trop profonde")


def test_graphql_sdl_imbrique_raisonnablement_lu() -> None:
    sdl = ("type Commande { a: " + "[" * 50 + "String" + "]" * 50 + " }").encode()
    objects, _notes = graphql.contract_schemas("api/listes.graphql", sdl)
    assert len(objects) == 1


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


def _run_graphql(files: dict[str, bytes]) -> PluginResult:
    context = PluginContext(
        files=[FileRow(path=p, crc=checksum(d)) for p, d in sorted(files.items())],
        contents=files,
        raw=_Raw(),
        params={},
        force=False,
        branch="main",
    )
    return graphql.GraphQLParser().run(context)


def test_graphql_types_de_meme_cle_a_la_casse_pres_en_erreur_sans_objet_ecrit() -> None:
    """Ticket 9b0ebec0 : `URL` et `Url` (noms GraphQL distincts, sensibles à la casse)
    donnent la même clé. Le fichier est en erreur, le détail cite les deux types, et
    aucun objet de ce fichier n'est écrit ; l'autre contrat est collecté."""
    collision = b"type URL { a: Int }\ntype Url { b: Int }\ntype Query { u: URL v: Url }\n"
    result = _run_graphql({"g/y.graphql": collision, "g/ok.graphql": b"type Ok { a: Int }\n"})
    assert [(e.source, e.cause, e.detail) for e in result.errors] == [
        (
            "g/y.graphql",
            KEY_COLLISION,
            "g-y-graphql-url.schema.yaml: URL (g/y.graphql), Url (g/y.graphql)",
        )
    ]
    assert result.statuses == {"g/y.graphql": STATUT_ERREUR, "g/ok.graphql": STATUT_TRAITE}
    schemas = sorted(w.path for w in result.writes if w.path.endswith(".schema.yaml"))
    assert schemas == ["g-ok-graphql-ok.schema.yaml"]


# --- conversion WSDL -------------------------------------------------------------


def test_wsdl_types_elements_et_operations() -> None:
    objects, notes = wsdl.contract_schemas("soap/commandes.wsdl", _WSDL11.encode())
    schemas = _by_key(objects)
    assert set(schemas) == {
        f"{_PREFIX_WSDL}-commande",
        f"{_PREFIX_WSDL}-ligne",
        f"{_PREFIX_WSDL}-commande-element",  # même nom que le type : suffixé
        f"{_PREFIX_WSDL}-accuse",
    }
    commande = schemas[f"{_PREFIX_WSDL}-commande"]
    assert commande["description"] == "Une commande."
    assert commande["x-xsd-kind"] == "complexType"
    props = commande["properties"]
    assert props["passeeLe"] == {"type": "string", "format": "date-time"}  # critère 3
    assert props["numero"] == {"type": "integer"}
    ligne = {"$ref": f"{_PREFIX_WSDL}-ligne.schema.yaml"}
    assert props["lignes"] == {"type": "array", "items": ligne}
    assert props["devise"] == {"type": "string", "x-xml-attribute": True}
    # minOccurs="0" : facultatif ; l'attribut `use="required"` est requis.
    assert commande["required"] == ["numero", "passeeLe", "lignes", "adresse", "devise"]
    # Critère 5 : type d'un import externe → x-unresolved-type, signalé.
    assert props["adresse"] == {"x-unresolved-type": "c:Adresse"}
    element = schemas[f"{_PREFIX_WSDL}-commande-element"]
    assert element["$ref"] == f"{_PREFIX_WSDL}-commande.schema.yaml"
    assert element["x-used-by"] == ["CommandesPort.passer"]
    assert element["x-source"] == {
        "file": "soap/commandes.wsdl",
        "pointer": "#/types/element/Commande",
    }
    assert schemas[f"{_PREFIX_WSDL}-accuse"]["properties"]["ok"] == {"type": "boolean"}
    assert [(n.cause, n.detail) for n in notes] == [
        ("external_import", "types/commun.xsd"),
        ("unresolved_type", "c:Adresse"),
    ]


def test_wsdl_20_pris_en_charge() -> None:
    # Ticket 9ea15661 : un WSDL 2.0 se lit (`test_contracts_wsdl20.py`) ; celui-ci est vide.
    assert wsdl.contract_schemas("soap/v2.wsdl", _WSDL20.encode()) == ([], [])
    found = wsdl.inspect_contract("soap/v2.wsdl", _WSDL20.encode())
    assert found is not None and (found.status, found.format) == ("supported", "wsdl")


def test_wsdl_lecture_sure_refuse_les_entites() -> None:
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        '<definitions xmlns="http://schemas.xmlsoap.org/wsdl/">&x;</definitions>'
    )
    with pytest.raises(ParserError) as exc:
        wsdl.contract_schemas("soap/x.wsdl", bomb.encode())
    assert exc.value.code == "syntax"


# --- collecte ------------------------------------------------------------------


async def _collect(collector: SourceCollector, space: GitSpace, url: str):  # type: ignore[no-untyped-def]
    return await collector.collect(
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
        author_email="a@a",
        force=False,
        parsers=["graphql", "wsdl"],
    )


async def test_collecte_les_trois_contrats_ignore_le_reste(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critères 1, 4 et 5."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", _repo_files())
    report = await _collect(collector, space, url)
    raw = _raw(tmp_path, space)
    names = {p.name for p in raw.glob("*.schema.yaml")}
    assert {
        f"{_PREFIX_SDL}-commande.schema.yaml",
        f"{_PREFIX_INTRO}-client.schema.yaml",
        f"{_PREFIX_WSDL}-commande.schema.yaml",
    } <= names
    schema = load_schema((raw / f"{_PREFIX_WSDL}-commande.schema.yaml").read_text("utf-8"))
    assert schema["x-source"]["file"] == "soap/commandes.wsdl"
    statuts = {f.path: f.statut for f in report.files}
    for path in ("build/pom.xml", "front/package.json"):
        assert statuts[path] == "ignoré", path
    # WSDL 2.0 : lu lui aussi (ticket 9ea15661) ; vide, il n'apporte aucun schéma.
    assert report.errors == []
    assert {(n.source, n.cause, n.detail) for n in report.notes} == {
        ("api/schema.graphql", "unresolved_type", "Money"),
        ("soap/commandes.wsdl", "external_import", "types/commun.xsd"),
        ("soap/commandes.wsdl", "unresolved_type", "c:Adresse"),
    }


async def test_fichier_mal_forme_signale_les_autres_continuent(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critère 6."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    files = {
        **_repo_files(),
        "api/casse.graphql": "type A { x: ",
        "soap/casse.wsdl": '<definitions xmlns="http://schemas.xmlsoap.org/wsdl/"><types>',
    }
    url, _ = _make_bare_with(tmp_path, "src", files)
    report = await _collect(collector, space, url)
    causes = {e.source: e.cause for e in report.errors}
    assert causes["api/casse.graphql"] == "syntax"
    assert causes["soap/casse.wsdl"] == "syntax"
    raw = _raw(tmp_path, space)
    assert (raw / f"{_PREFIX_SDL}-commande.schema.yaml").exists()
    assert (raw / f"{_PREFIX_WSDL}-ligne.schema.yaml").exists()


async def test_contrat_modifie_seul_retransforme(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critère 7. Sans le WSDL 2.0 : un fichier en erreur n'entre pas au manifeste
    technique, il est relu à chaque collecte (comme pour OpenAPI)."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    files = {k: v for k, v in _repo_files().items() if k != "soap/v2.wsdl"}
    url, work = _make_bare_with(tmp_path, "src", files)
    await _collect(collector, space, url)
    changed = _WSDL11.replace('name="quantite" type="xs:int"', 'name="quantite" type="xs:decimal"')
    (work / "soap/commandes.wsdl").write_text(changed, encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, url)
    assert report.read == 1  # seul le contrat modifié est relu
    assert report.modified == 1
    raw = _raw(tmp_path, space)
    ligne = load_schema((raw / f"{_PREFIX_WSDL}-ligne.schema.yaml").read_text("utf-8"))
    assert ligne["properties"]["quantite"] == {"type": "number"}


async def test_rechercher_les_contrats_graphql_et_wsdl(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critère 2 : listés sans rien écrire."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", _repo_files())
    found = await collector.find_contracts(
        space=space,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
    )
    assert [(c.path, c.format, c.status) for c in found] == [
        ("api/introspection.json", "graphql", "supported"),
        ("api/schema.graphql", "graphql", "supported"),
        ("soap/commandes.wsdl", "wsdl", "supported"),
        ("soap/v2.wsdl", "wsdl", "supported"),  # WSDL 2.0 (ticket 9ea15661)
    ]
    assert found[2].title == "Commandes"
    await _nothing_written(collector, tmp_path, space)


async def test_copies_integrales_vues_par_l_explorateur(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Ticket 072448de : la collecte tient la copie intégrale des contrats GraphQL et
    WSDL (comme OpenAPI) ; l'explorateur raw les liste avec leur format."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", _repo_files())
    await _collect(collector, space, url)
    raw = _raw(tmp_path, space)
    # Le WSDL 2.0 voisin se lit aussi (ticket 9ea15661) : deux contrats WSDL dans `soap/`,
    # chacun sa copie, préfixée de son radical.
    assert (raw / "contracts/soap/commandes.contrat.full.wsdl").read_text("utf-8") == _WSDL11
    assert (raw / "contracts/soap/v2.contrat.full.wsdl").read_text("utf-8") == _WSDL20
    entries = collect_source_entries(raw.parents[2], "api")
    assert sorted((c.path, c.format, c.source) for c in entries.contracts) == [
        ("api/introspection.contrat.full.graphql.json", "graphql", "api/introspection.json"),
        ("api/schema.contrat.full.graphql", "graphql", "api/schema.graphql"),
        ("soap/commandes.contrat.full.wsdl", "wsdl", "soap/commandes.wsdl"),
        ("soap/v2.contrat.full.wsdl", "wsdl", "soap/v2.wsdl"),
    ]


# Ticket 9c8a4ede : une introspection dont une liste n'a pas la forme attendue levait
# AttributeError (toute la collecte, ou 500 à l'analyse d'un contrat d'import).
def _broken(mutate) -> bytes:  # type: ignore[no-untyped-def]
    data = json.loads(json.dumps(_INTROSPECTION))
    mutate(data["data"]["__schema"]["types"])
    return json.dumps(data).encode()


_MALFORMED = {
    "fields: chaines": (lambda t: t[1].update(fields=["id", "nom"]), ("Client", "fields")),
    "field null": (lambda t: t[1].update(fields=[None]), ("Client", "fields")),
    "args: chaine": (lambda t: t[0]["fields"][0].update(args="x"), ("Query", "args")),
    "enumValues: chaines": (lambda t: t[1].update(enumValues=["A"]), ("Client", "enumValues")),
    "interfaces: chaines": (lambda t: t[1].update(interfaces=["Node"]), ("Client", "interfaces")),
    "possibleTypes: chaines": (
        lambda t: t[1].update(kind="UNION", possibleTypes=["A"]),
        ("Client", "possibleTypes"),
    ),
    "inputFields: chaine": (
        lambda t: t[1].update(kind="INPUT_OBJECT", inputFields="x"),
        ("Client", "inputFields"),
    ),
    "ofType manquant": (
        lambda t: t[1]["fields"][0].update(type={"kind": "NON_NULL"}),
        ("Client", "nom"),
    ),
}


@pytest.mark.parametrize("case", sorted(_MALFORMED))
def test_introspection_mal_formee_signalee_sans_objet(case: str) -> None:
    mutate, cited = _MALFORMED[case]
    result = _run_graphql({"g/bad.json": _broken(mutate), "g/ok.graphql": b"type Ok { a: Int }\n"})
    errors = {e.source: (e.cause, e.detail) for e in result.errors}
    assert errors["g/bad.json"][0] == "syntax", errors
    assert all(word in errors["g/bad.json"][1] for word in cited), errors
    written = [w.path for w in result.writes]
    assert not any(p.startswith(("g-bad", "contracts/g/bad")) for p in written)
    assert "g-ok-graphql-ok.schema.yaml" in written and "g/ok.graphql" not in errors


def test_introspection_types_en_dictionnaire_signalee() -> None:
    data = json.loads(json.dumps(_INTROSPECTION))
    data["data"]["__schema"]["types"] = {"Client": {}}
    with pytest.raises(ParserError) as refused:
        graphql.read_introspection(json.dumps(data))
    assert refused.value.code == "syntax" and "types" in refused.value.detail


def test_introspection_mal_formee_analyse_d_import_refusee() -> None:
    from ossie_studio.contrats.format import ContractError
    from ossie_studio.imports.contracts import analyze_file

    with pytest.raises(ContractError) as refused:
        analyze_file("schema.json", _broken(_MALFORMED["fields: chaines"][0]))
    assert refused.value.code == "contract_version_malformed"
