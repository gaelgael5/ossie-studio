"""Explorateur raw : diagramme de classes d'un objet et de son voisinage, généré depuis
l'index (ticket docflow 3e4c5040, epic dfd37035).

Le texte `classDiagram` reprend le graphe de la vue graphe (`explorer_graph.py`) et les
schémas des objets. Les fichiers d'or (`tests/fixtures/urban_class/class/`) sont relus par la
bibliothèque `mermaid` du frontend (`frontend/src/diagramTextMermaid.test.ts`). Le composant
`<urban-class>` n'est pas encore publié : ces tests ne le chargent pas.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.sources.class_diagram import ClassDiagram, class_diagram, type_word
from ossie_studio.sources.explorer import ExplorerObject, SchemaRef, SourceEntries, clear_caches
from ossie_studio.sources.explorer_graph import MAX_NODES, ReferenceGraph
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_documentation_copies import _as
from tests.test_raw_explorer import _git_files

GOLDEN = Path(__file__).parent / "fixtures" / "urban_class" / "class"


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


def _obj(
    file: str, title: str, refs: tuple[SchemaRef, ...] = (), kind: str = "class"
) -> ExplorerObject:
    return ExplorerObject(
        file=file,
        title=title,
        kind=kind,
        fields=0,
        origin=f"src/{title}.cs",
        parser="csharp",
        badges=(),
        excluded_by="",
        schema_id=file,
        refs=refs,
    )


def _source(slug: str, objects: list[ExplorerObject], type_: str = "git") -> SourceEntries:
    return SourceEntries(slug, slug.upper(), type_, "", True, objects, [])


def _diagram(
    sources: list[SourceEntries],
    center: tuple[str, str],
    schemas: dict[str, dict[str, Any]],
    depth: int = 1,
) -> ClassDiagram:
    references = ReferenceGraph(sources, "origin")
    graph = references.build(center, depth)
    assert graph is not None

    def title_of(source: str, ref: str) -> str | None:
        target = references.space.by_ref(ref, source)
        return target.title if target is not None else None

    return class_diagram(graph, schemas, title_of)


# --- Critère 1 : une classe C# et deux références vers des classes collectées ---------------

_COMMANDE = {
    "$id": "commande.schema.yaml",
    "title": "Commande",
    "type": "object",
    "x-kind": "class",
    "x-language": "csharp",
    "required": ["client"],
    "properties": {
        "reference": {"type": "string", "x-visibility": "public"},
        "creeeLe": {"type": "string", "format": "date-time", "x-visibility": "public"},
        "total": {"type": "number", "format": "double", "x-visibility": "private"},
        "client": {"$ref": "client.schema.yaml", "x-visibility": "public"},
        "lignes": {
            "type": "array",
            "items": {"$ref": "ligne.schema.yaml"},
            "x-visibility": "protected",
        },
    },
}
_CLIENT = {
    "$id": "client.schema.yaml",
    "title": "Client",
    "properties": {"nom": {"type": "string"}, "actif": {"type": ["boolean", "null"]}},
}
_LIGNE = {
    "$id": "ligne.schema.yaml",
    "title": "LigneCommande",
    "properties": {"quantite": {"type": "integer", "format": "int32", "x-visibility": "internal"}},
}


def _commande() -> ClassDiagram:
    commande = _obj(
        "commande.schema.yaml",
        "Commande",
        (
            SchemaRef("client", "field", "client.schema.yaml", "1"),
            SchemaRef("lignes", "list", "ligne.schema.yaml", "0..N"),
        ),
    )
    sources = [
        _source(
            "app",
            [
                commande,
                _obj("client.schema.yaml", "Client"),
                _obj("ligne.schema.yaml", "LigneCommande"),
            ],
        )
    ]
    schemas = {
        "app/commande.schema.yaml": _COMMANDE,
        "app/client.schema.yaml": _CLIENT,
        "app/ligne.schema.yaml": _LIGNE,
    }
    return _diagram(sources, ("app", "commande.schema.yaml"), schemas)


# --- Critère 2 : une table SQL et ses clés étrangères, déclarée et virtuelle ----------------


def _tables() -> ClassDiagram:
    orders = _obj(
        "dbo.orders.schema.yaml",
        "orders",
        (
            SchemaRef("customer_id", "foreign_key", "dbo.customer", "1"),
            SchemaRef(
                "country", "foreign_key", "dbo.country", "0..1", False, "profil-pays", "code"
            ),
        ),
        kind="table",
    )
    customer = _obj("dbo.customer.schema.yaml", "customer", kind="table")
    country = _obj("dbo.country.schema.yaml", "country", kind="table")
    for table in (orders, customer, country):
        object.__setattr__(table, "origin", table.file.removesuffix(".schema.yaml"))
    sources = [_source("db", [orders, customer, country], "sqlserver")]
    schemas = {
        "db/dbo.orders.schema.yaml": {
            "properties": {
                "id": {"type": "integer"},
                "customer_id": {
                    "type": "integer",
                    "x-references": {"table": "dbo.customer", "column": "id"},
                },
                "country": {"type": "string", "x-db-type": "CHAR(2)"},
            }
        },
        "db/dbo.customer.schema.yaml": {"properties": {"id": {"type": "integer"}}},
        "db/dbo.country.schema.yaml": {"properties": {"code": {"type": "string"}}},
    }
    return _diagram(sources, ("db", "dbo.orders.schema.yaml"), schemas)


# --- Critère 3 : objet très référencé, plafond du graphe ------------------------------------


def _tronque() -> ClassDiagram:
    hub = _obj("hub.schema.yaml", "Hub")
    spokes = [
        _obj(f"s{i}.schema.yaml", f"S{i}", (SchemaRef("hub", "field", "hub.schema.yaml", "1"),))
        for i in range(MAX_NODES + 5)
    ]
    return _diagram([_source("app", [hub, *spokes])], ("app", "hub.schema.yaml"), {}, depth=2)


# --- Critère 4 : un objet sans propriété ni référence ---------------------------------------


def _seule() -> ClassDiagram:
    return _diagram(
        [_source("app", [_obj("solo.schema.yaml", "Solo")])],
        ("app", "solo.schema.yaml"),
        {"app/solo.schema.yaml": {"title": "Solo", "type": "object"}},
    )


# --- Héritage, type externe, noms et types que Mermaid ne lirait pas tels quels -------------


def _noms_et_types() -> ClassDiagram:
    centre = _obj(
        "facture.schema.yaml",
        "Facture client",
        (
            SchemaRef("", "inherits", "piece.schema.yaml", ""),
            SchemaRef("", "inherits", "Auditable", "", True),
            SchemaRef("montant", "field", "Money", "0..1", True),
            SchemaRef("notes par page", "map", "note.schema.yaml", "0..N"),
            SchemaRef("lignes", "list", "ligne.schema.yaml", "1..N"),
            SchemaRef("homonyme", "field", "autre/ligne.schema.yaml", "1"),
            SchemaRef("taux", "field", "taux.schema.yaml", "0..1"),
        ),
    )
    app = _source(
        "app",
        [
            centre,
            _obj("piece.schema.yaml", "Pièce"),
            _obj("note.schema.yaml", "note"),
            _obj("ligne.schema.yaml", "Ligne"),
            _obj("taux.schema.yaml", "Taux %"),
        ],
    )
    autre = _source("lib", [_obj("autre/ligne.schema.yaml", "Ligne")])
    schemas = {
        "app/facture.schema.yaml": {
            "properties": {
                "montant": {"x-unresolved-type": "Money"},
                "notes par page": {
                    "type": "object",
                    "additionalProperties": {"$ref": "note.schema.yaml"},
                },
                "lignes": {"type": "array", "minItems": 1, "items": {"$ref": "ligne.schema.yaml"}},
                "homonyme": {"$ref": "autre/ligne.schema.yaml"},
                "index": {"x-unresolved-type": "Dictionary<string, List<int>>"},
                "état": {"enum": ["ouverte", "payée"]},
                "tags": {"type": "array", "items": {"type": "string"}},
                "age": {"x-unresolved-type": "int?"},
                "prix$": {"type": "number"},
                "calcul (ttc)": {"type": "number", "format": "decimal(10,2)"},
                "libre": {},
                "pas un objet": "ignoré",
            }
        },
        "app/piece.schema.yaml": {"properties": {"numéro": {"type": "string"}}},
    }
    return _diagram([app, autre], ("app", "facture.schema.yaml"), schemas)


CASES = {
    "commande": _commande,
    "tables": _tables,
    "tronque": _tronque,
    "seule": _seule,
    "noms_et_types": _noms_et_types,
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_texte_genere_egal_au_fichier_d_or(name: str) -> None:
    """Le fichier d'or est ce que la bibliothèque Mermaid relit côté frontend."""
    assert CASES[name]().mermaid == (GOLDEN / f"{name}.mmd").read_text("utf-8")


def test_trois_boites_deux_relations_attributs_types() -> None:
    """Critère 1."""
    diagram = _commande()
    assert [(c.id, c.file, c.external) for c in diagram.classes] == [
        ("Commande", "commande.schema.yaml", False),
        ("Client", "client.schema.yaml", False),
        ("LigneCommande", "ligne.schema.yaml", False),
    ]
    assert (diagram.center, diagram.depth, diagram.truncated) == ("Commande", 1, False)
    lines = diagram.mermaid.splitlines()
    assert lines[0] == "classDiagram"
    # Attributs typés, visibilité lue dans le schéma.
    assert "    +string reference" in lines
    assert "    +date-time creeeLe" in lines
    assert "    -double total" in lines
    assert "    +Client client" in lines
    assert "    #LigneCommande[] lignes" in lines
    assert "    ~int32 quantite" in lines
    assert "    boolean actif" in lines  # sans visibilité dans le schéma : aucune marque
    # Deux relations, avec la cardinalité de l'index ; un tableau → "*".
    relations = [line for line in lines if "-->" in line]
    assert relations == [
        '  Commande --> "1" Client : client',
        '  Commande --> "*" LigneCommande : lignes',
    ]


def test_cle_etrangere_declaree_et_virtuelle() -> None:
    """Critère 2 : la relation apparaît dans les deux cas."""
    lines = _tables().mermaid.splitlines()
    assert '  orders --> "1" customer : customer_id' in lines
    assert '  orders --> "0..1" country : country' in lines
    assert "    integer customer_id" in lines


def test_troncature_annoncee_sans_erreur() -> None:
    """Critère 3 : même plafond que la vue graphe, annoncé, aucune erreur."""
    diagram = _tronque()
    assert diagram.truncated is True and diagram.depth == 2
    assert len(diagram.classes) == MAX_NODES
    assert diagram.mermaid.count("\n  class ") == MAX_NODES
    # Chaque relation dessinée relie deux classes présentes.
    assert diagram.mermaid.count(" --> ") == MAX_NODES - 1


def test_une_boite_seule() -> None:
    """Critère 4."""
    diagram = _seule()
    assert diagram.mermaid == "classDiagram\n  class Solo\n"
    assert [c.id for c in diagram.classes] == ["Solo"] and diagram.center == "Solo"


def test_heritage_externe_noms_et_types() -> None:
    diagram = _noms_et_types()
    by_title = {(c.slug, c.title): c for c in diagram.classes}
    assert by_title[("app", "Facture client")].id == "Facture_client"
    assert by_title[("app", "Pièce")].id == "Piece"
    assert by_title[("app", "note")].id == "note_"  # mot réservé de Mermaid
    # Deux objets de même titre, dans deux sources : deux classes, deux identifiants.
    assert {by_title[("app", "Ligne")].id, by_title[("lib", "Ligne")].id} == {"Ligne", "Ligne_2"}
    external = [c for c in diagram.classes if c.external]
    assert [(c.title, c.file, c.slug) for c in external] == [
        ("Auditable", "", ""),
        ("Money", "", ""),
    ]
    text = diagram.mermaid
    # L'héritage est distingué dans l'index : dessiné comme tel, base à gauche.
    assert "  Piece <|-- Facture_client\n" in text
    assert "  Auditable <|-- Facture_client\n" in text
    # Un type externe non collecté : classe vide marquée externe.
    assert "  class Money {\n    <<external>>\n  }\n" in text
    # Le titre reste le libellé quand l'identifiant en diffère.
    assert '  class Facture_client["Facture client"] {' in text
    assert '  class note_["note"]\n' in text
    # `%` dans un libellé : signe pleine chasse (U+FF05), comme pour une entité.
    assert '  class Taux["Taux \uff05"]\n' in text
    # Types en un seul mot ; noms en un seul mot ; ni parenthèse ni espace.
    assert "    Money montant\n" in text
    assert "    Map~note~ notes_par_page\n" in text
    assert "    Ligne[] lignes\n" in text
    assert "    Dictionary~string,List~int~~ index\n" in text
    assert "    enum état\n" in text
    assert "    string[] tags\n" in text
    assert "    int? age\n" in text
    assert "    number prix_\n" in text
    assert "    decimal_10,2_ calcul_ttc_\n" in text
    assert "    any libre\n" in text
    assert "pas un objet" not in text
    for line in text.splitlines():
        assert "(" not in line, line  # une parenthèse ferait de l'attribut une méthode
    # Cardinalités : 0..1, dictionnaire et tableau non vide.
    assert '  Facture_client --> "0..1" Money : montant\n' in text
    assert '  Facture_client --> "*" note_ : notes_par_page\n' in text
    assert '  Facture_client --> "1..*" Ligne : lignes\n' in text


def test_type_en_un_mot() -> None:
    def none(_ref: str) -> str | None:
        return None

    assert type_word({"$ref": "a/b/client.schema.yaml"}, none) == "client.schema.yaml"
    assert type_word({"$ref": "x"}, lambda ref: "Client web") == "Clientweb"
    assert type_word({"type": ["null", "integer"]}, none) == "integer"
    assert type_word({"type": "string", "format": "uuid"}, none) == "uuid"
    assert type_word({"type": "array", "items": {"type": "array", "items": {}}}, none) == "any[][]"
    assert type_word({"type": "object"}, none) == "object"
    assert type_word({"x-unresolved-type": "  "}, none) == "any"


# --- API ------------------------------------------------------------------------------------


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def _collected(sp: ApiSpace) -> str:
    files = _git_files()
    files["sources/app/raw/order.schema.yaml"] = dump_schema(
        {
            "$id": "order.schema.yaml",
            "title": "Order",
            "type": "object",
            "x-kind": "class",
            "required": ["customer"],
            "properties": {
                "number": {"type": "string", "x-visibility": "public"},
                "customer": {"$ref": "customer.schema.yaml", "x-visibility": "public"},
                "status": {"$ref": "status.schema.yaml"},
                "money": {"x-unresolved-type": "Money"},
            },
        }
    )
    await forge_collect(sp.app, sp, files)
    return f"{sp.base}/raw-explorer/app"


async def test_api_diagramme_de_classes(sp: ApiSpace) -> None:
    base = await _collected(sp)
    params: dict[str, str | int] = {"file": "order.schema.yaml", "depth": 2}
    r = await sp.client.get(f"{base}/class-diagram", params=params)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["center"], body["depth"], body["truncated"]) == ("Order", 2, False)
    # Les mêmes objets que la vue graphe, dans le même ordre : mêmes règles.
    graph = (await sp.client.get(f"{base}/graph", params=params)).json()
    assert [(c["slug"], c["file"], c["title"], c["external"]) for c in body["classes"]] == [
        (n["slug"], n["file"], n["title"], n["external"]) for n in graph["nodes"]
    ]
    assert {c["id"] for c in body["classes"]} == {"Order", "Customer", "Status", "Money"}
    # Les attributs sont lus dans les schémas rangés en base, dans l'ordre où le raw les
    # écrit (`dump_schema` : ordre alphabétique).
    assert body["mermaid"] == (
        "classDiagram\n"
        "  class Order {\n"
        "    +Customer customer\n"
        "    Money money\n"
        "    +string number\n"
        "    Status status\n"
        "  }\n"
        "  class Customer {\n"
        "    string f0\n"
        "    string f1\n"
        "  }\n"
        "  class Money {\n"
        "    <<external>>\n"
        "  }\n"
        "  class Status\n"
        '  Order --> "1" Customer : customer\n'
        '  Order --> "0..1" Money : money\n'
        '  Order --> "0..1" Status : status\n'
    )
    assert len(graph["edges"]) == 3


async def test_api_objet_inconnu_et_profondeur_bornee(sp: ApiSpace) -> None:
    base = await _collected(sp)
    for file in ("absent.schema.yaml", "pas-un-schema.txt"):
        r = await sp.client.get(f"{base}/class-diagram", params={"file": file})
        assert (r.status_code, r.json()["error"]) == (404, "raw_explorer_object_not_found")
    r = await sp.client.get(f"{sp.base}/raw-explorer/..%2Fx/class-diagram", params={"file": "a"})
    assert r.status_code == 404
    # Profondeur hors bornes : ramenée entre 1 et 3, comme la vue graphe.
    r = await sp.client.get(
        f"{base}/class-diagram", params={"file": "order.schema.yaml", "depth": 9}
    )
    assert r.status_code == 200 and r.json()["depth"] == 3
    r = await sp.client.get(
        f"{base}/class-diagram", params={"file": "order.schema.yaml", "mode": "inconnu"}
    )
    assert r.status_code == 400


async def test_api_memes_droits_que_la_vue_graphe(sp: ApiSpace, app: FastAPI) -> None:
    """Critère 5 : sans le droit de lire les sources, ni graphe ni diagramme."""
    base = await _collected(sp)
    params = {"file": "order.schema.yaml"}
    for email, capabilities, expected in (
        ("sans@example.org", ["spaces:read", "curation:read"], 403),
        ("avec@example.org", ["spaces:read", "sources:read"], 200),
    ):
        person = await _as(app, email, capabilities)
        try:
            for view in ("graph", "class-diagram"):
                r = await person.get(f"{base}/{view}", params=params)
                assert r.status_code == expected, (email, view, r.text)
        finally:
            await person.aclose()
