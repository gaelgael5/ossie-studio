"""Explorateur raw : diagramme de classes d'un objet et de son voisinage, généré depuis
l'index (ticket docflow 3e4c5040, epic dfd37035).

Le texte `classDiagram` reprend le graphe de la vue graphe (`explorer_graph.py`). Chaque
classe collectée est une boîte par référence (décision de Gael du 5 décembre 2026) : le texte
ne porte aucun attribut, l'annexe désigne l'objet, et le délégué du composant demande son
schéma à `…/class-diagram/schema`. Les fichiers d'or (`tests/fixtures/urban_class/class/`)
sont relus par la bibliothèque `mermaid` du frontend (`frontend/src/diagramTextMermaid.test.ts`)
et par le vrai `urban_class.parse` (`tests/test_urban_class_mount.py`).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.sources.class_diagram import ClassDiagram, class_diagram, resolver_schema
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


def _diagram(sources: list[SourceEntries], center: tuple[str, str], depth: int = 1) -> ClassDiagram:
    graph = ReferenceGraph(sources, "origin").build(center, depth)
    assert graph is not None
    return class_diagram(graph)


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
    return _diagram(sources, ("app", "commande.schema.yaml"))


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
    return _diagram(sources, ("db", "dbo.orders.schema.yaml"))


_ORDERS = {
    "properties": {
        "id": {"type": "integer"},
        "customer_id": {
            "type": "integer",
            "x-references": {"table": "dbo.customer", "column": "id"},
        },
        "country": {"type": "string", "x-db-type": "CHAR(2)"},
    }
}


# --- Critère 3 : objet très référencé, plafond du graphe ------------------------------------


def _tronque() -> ClassDiagram:
    hub = _obj("hub.schema.yaml", "Hub")
    spokes = [
        _obj(f"s{i}.schema.yaml", f"S{i}", (SchemaRef("hub", "field", "hub.schema.yaml", "1"),))
        for i in range(MAX_NODES + 5)
    ]
    return _diagram([_source("app", [hub, *spokes])], ("app", "hub.schema.yaml"), depth=2)


# --- Critère 4 : un objet sans propriété ni référence ---------------------------------------


def _seule() -> ClassDiagram:
    return _diagram(
        [_source("app", [_obj("solo.schema.yaml", "Solo")])], ("app", "solo.schema.yaml")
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
    return _diagram([app, autre], ("app", "facture.schema.yaml"))


_FACTURE = {
    "properties": {
        "montant": {"x-unresolved-type": "Money"},
        "notes par page": {
            "type": "object",
            "additionalProperties": {"$ref": "note.schema.yaml"},
        },
        "lignes": {"type": "array", "minItems": 1, "items": {"$ref": "ligne.schema.yaml"}},
        "homonyme": {"$ref": "autre/ligne.schema.yaml"},
        "état": {"enum": ["ouverte", "payée"]},
        "age": {"type": ["null", "integer"], "format": "int32"},
        "libre": {},
        "pas un objet": "ignoré",
    }
}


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
    """Critère 1 : trois boîtes par référence, deux relations ; les attributs typés sont
    ceux que le composant tire du schéma rendu à son délégué."""
    diagram = _commande()
    assert [(c.id, c.file, c.external) for c in diagram.classes] == [
        ("Commande", "commande.schema.yaml", False),
        ("Client", "client.schema.yaml", False),
        ("LigneCommande", "ligne.schema.yaml", False),
    ]
    assert (diagram.center, diagram.depth, diagram.truncated) == ("Commande", 1, False)
    lines = diagram.mermaid.splitlines()
    assert lines[:4] == [
        "classDiagram",
        "  class Commande",
        "  class Client",
        "  class LigneCommande",
    ]
    # Aucun attribut dans le texte : chaque boîte désigne son objet dans l'annexe.
    assert diagram.extend() == {
        "version": 1,
        "items": {
            "Commande": {
                "contenu": "reference",
                "reference": {"cle": "app/commande.schema.yaml", "type": "raw", "nom": "Commande"},
            },
            "Client": {
                "contenu": "reference",
                "reference": {"cle": "app/client.schema.yaml", "type": "raw", "nom": "Client"},
            },
            "LigneCommande": {
                "contenu": "reference",
                "reference": {
                    "cle": "app/ligne.schema.yaml",
                    "type": "raw",
                    "nom": "LigneCommande",
                },
            },
        },
    }
    # Le schéma rendu au délégué : le titre, les propriétés dans l'ordre, leur type et leur
    # format JSON Schema ; une propriété qui pointe vers un objet est un objet.
    assert resolver_schema(_COMMANDE, "Commande") == {
        "title": "Commande",
        "type": "object",
        "properties": {
            "reference": {"type": "string"},
            "creeeLe": {"type": "string", "format": "date-time"},
            "total": {"type": "number", "format": "double"},
            "client": {"type": "object"},
            "lignes": {"type": "array"},
        },
    }
    assert resolver_schema(_CLIENT, "Client")["properties"] == {
        "nom": {"type": "string"},
        "actif": {"type": "boolean"},  # `["boolean", "null"]` : un booléen
    }
    assert resolver_schema(_LIGNE, "LigneCommande")["properties"] == {
        "quantite": {"type": "integer", "format": "int32"}
    }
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
    assert resolver_schema(_ORDERS, "orders")["properties"] == {
        "id": {"type": "integer"},
        "customer_id": {"type": "integer"},
        "country": {"type": "string"},
    }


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
    assert list(diagram.extend()["items"]) == ["Solo"]
    # Sans propriété, ou schéma illisible : une boîte sans attribut, sans erreur.
    assert resolver_schema({"title": "Solo", "type": "object"}, "Solo") == {
        "title": "Solo",
        "type": "object",
        "properties": {},
    }
    assert resolver_schema(None, "Solo")["properties"] == {}
    assert resolver_schema({"properties": ["pas", "un", "objet"]}, "Solo")["properties"] == {}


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
    # Un type externe non collecté : classe vide marquée externe, sans référence (aucun
    # objet à lire).
    assert "  class Money {\n    <<external>>\n  }\n" in text
    items = diagram.extend()["items"]
    assert "Money" not in items and "Auditable" not in items
    assert items["Ligne_2"]["reference"] == {
        "cle": "lib/autre/ligne.schema.yaml",
        "type": "raw",
        "nom": "Ligne",
    }
    # Le titre reste le libellé quand l'identifiant en diffère.
    assert '  class Facture_client["Facture client"]\n' in text
    assert '  class note_["note"]\n' in text
    # `%` dans un libellé : signe pleine chasse (U+FF05), comme pour une entité.
    assert '  class Taux["Taux \uff05"]\n' in text
    # Aucun attribut dans le texte, donc rien que Mermaid prendrait pour une méthode.
    for line in text.splitlines():
        assert "(" not in line, line
    # Cardinalités : 0..1, dictionnaire et tableau non vide.
    assert '  Facture_client --> "0..1" Money : montant\n' in text
    assert '  Facture_client --> "*" note_ : notes_par_page\n' in text
    assert '  Facture_client --> "1..*" Ligne : lignes\n' in text


def test_schema_du_delegue_types_que_le_composant_lit() -> None:
    """Le composant affiche le type d'après `type` et `format` : une référence vers un
    objet est un objet ; un type non résolu, une énumération ou une propriété sans type
    n'en ont pas (le composant affiche le sien) ; ce qui n'est pas une propriété est
    ignoré."""
    assert resolver_schema(_FACTURE, "Facture client") == {
        "title": "Facture client",
        "type": "object",
        "properties": {
            "montant": {},
            "notes par page": {"type": "object"},
            "lignes": {"type": "array"},
            "homonyme": {"type": "object"},
            "état": {},
            "age": {"type": "integer", "format": "int32"},
            "libre": {},
        },
    }


# --- Mise en page rejouée sur le diagramme recalculé (ticket d3011223) ----------------------
# Décision de Gael du 11 décembre 2026 (ticket 27b4eb50) : « les boîtes connues gardent leur
# place, les nouvelles se placent seules, les disparues s'effacent ». Ici, le rejeu seul : le
# rangement de la mise en page attend la réponse de Gael (question du ticket d3011223).


def test_rejeu_des_positions_par_cle_d_objet() -> None:
    """Critère 1 : une position rangée sous la clé d'un objet présent va dans l'annexe de sa
    boîte ; une clé inconnue, une boîte sans position, une valeur qui n'est pas `{x, y}` :
    rien ; sans positions, l'annexe d'avant."""
    diagram = _commande()
    assert [c.place for c in diagram.classes] == [
        "app/commande.schema.yaml",
        "app/client.schema.yaml",
        "app/ligne.schema.yaml",
    ]
    positions = {
        "app/client.schema.yaml": {"x": 10, "y": 20.5},
        "app/disparu.schema.yaml": {"x": 1, "y": 1},  # objet disparu de raw
        "app/ligne.schema.yaml": {"x": "a", "y": 2},  # pas une position
    }
    items = diagram.extend(positions)["items"]
    assert items["Client"]["position"] == {"x": 10, "y": 20.5}
    assert items["Client"]["reference"]["cle"] == "app/client.schema.yaml"
    assert "position" not in items["Commande"]  # boîte nouvelle : placée par le composant
    assert "position" not in items["LigneCommande"]
    assert set(items) == {"Commande", "Client", "LigneCommande"}
    # Sans positions : exactement l'annexe d'aujourd'hui.
    assert diagram.extend({}) == diagram.extend(None) == diagram.extend()
    assert "position" not in str(diagram.extend())
    body = diagram.payload(positions)
    assert body["extend"] == diagram.extend(positions)
    assert [c["place"] for c in body["classes"]] == [c.place for c in diagram.classes]
    assert diagram.payload()["extend"] == diagram.extend()


def test_positions_relues_dans_l_annexe_du_composant() -> None:
    """Critère 1 : les positions de l'annexe rendue par le composant se rangent sous la clé
    de chaque boîte ; le reste de l'annexe est ignoré."""
    diagram = _commande()
    rendered = {
        "version": 1,
        "items": {
            "Client": {"contenu": "reference", "position": {"x": 5, "y": 6}},
            "Commande": {"contenu": "reference"},
            "LigneCommande": {"position": {"x": None, "y": 3}},
            "Inconnue": {"position": {"x": 1, "y": 1}},
        },
    }
    assert diagram.positions(rendered) == {"app/client.schema.yaml": {"x": 5, "y": 6}}
    for broken in (None, [], {"items": []}, {"items": {"Client": "x"}}):
        assert diagram.positions(broken) == {}


def test_titre_change_a_la_collecte_place_gardee() -> None:
    """Critère 2 : le titre d'un objet change, son fichier non : le nom Mermaid de sa boîte
    change, sa clé non, et il garde sa place ; un objet nouveau n'a pas de position."""
    before = _commande()
    kept = before.positions({"items": {"Client": {"position": {"x": 300, "y": 40}}}})
    commande = _obj(
        "commande.schema.yaml",
        "Commande",
        (
            SchemaRef("client", "field", "client.schema.yaml", "1"),
            SchemaRef("adresse", "field", "adresse.schema.yaml", "1"),
        ),
    )
    after = _diagram(
        [
            _source(
                "app",
                [
                    commande,
                    _obj("client.schema.yaml", "Acheteur"),  # renommé à la collecte
                    _obj("adresse.schema.yaml", "Adresse"),  # nouveau
                ],
            )
        ],
        ("app", "commande.schema.yaml"),
    )
    items = after.extend(kept)["items"]
    assert items["Acheteur"]["position"] == {"x": 300, "y": 40}
    assert "position" not in items["Adresse"]
    assert "Client" not in items and "LigneCommande" not in items  # disparus : effacés


def test_type_externe_garde_sa_place() -> None:
    """Un type externe non collecté a une clé (celle de son nœud dans le graphe) : sa
    position se rejoue, sans référence à un objet."""
    diagram = _noms_et_types()
    money = next(c for c in diagram.classes if c.title == "Money")
    assert money.external and money.place.endswith("ext:Money")
    rendered = {"items": {money.id: {"position": {"x": 7, "y": 8}}}}
    kept = diagram.positions(rendered)
    assert kept == {money.place: {"x": 7, "y": 8}}
    assert diagram.extend(kept)["items"][money.id] == {"position": {"x": 7, "y": 8}}
    # Sans position, un type externe reste hors de l'annexe, comme avant.
    assert money.id not in diagram.extend()["items"]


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
    assert [
        (c["slug"], c["file"], c["title"], c["external"], c["folder"]) for c in body["classes"]
    ] == [(n["slug"], n["file"], n["title"], n["external"], n["folder"]) for n in graph["nodes"]]
    assert {c["id"] for c in body["classes"]} == {"Order", "Customer", "Status", "Money"}
    # Aucun attribut dans le texte : les classes collectées sont des boîtes par référence.
    assert body["mermaid"] == (
        "classDiagram\n"
        "  class Order\n"
        "  class Customer\n"
        "  class Money {\n"
        "    <<external>>\n"
        "  }\n"
        "  class Status\n"
        '  Order --> "1" Customer : customer\n'
        '  Order --> "0..1" Money : money\n'
        '  Order --> "0..1" Status : status\n'
    )
    references = {
        box: entry["reference"]["cle"]
        for box, entry in body["extend"]["items"].items()
        if entry["contenu"] == "reference"
    }
    assert references == {
        "Order": "app/order.schema.yaml",
        "Customer": "app/customer.schema.yaml",
        "Status": "app/status.schema.yaml",
    }
    # Le contenu d'une boîte : le schéma rangé en base, propriétés dans l'ordre où le raw
    # les écrit (`dump_schema` : ordre alphabétique).
    r = await sp.client.get(f"{base}/class-diagram/schema", params={"file": "order.schema.yaml"})
    assert r.status_code == 200, r.text
    assert r.json() == {
        "title": "Order",
        "type": "object",
        "properties": {
            "customer": {"type": "object"},
            "money": {},
            "number": {"type": "string"},
            "status": {"type": "object"},
        },
    }
    assert len(graph["edges"]) == 3


async def test_api_objet_inconnu_et_profondeur_bornee(sp: ApiSpace) -> None:
    base = await _collected(sp)
    for file in ("absent.schema.yaml", "pas-un-schema.txt"):
        for view in ("class-diagram", "class-diagram/schema"):
            r = await sp.client.get(f"{base}/{view}", params={"file": file})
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
            for view in ("graph", "class-diagram", "class-diagram/schema"):
                r = await person.get(f"{base}/{view}", params=params)
                assert r.status_code == expected, (email, view, r.text)
        finally:
            await person.aclose()
