"""Explorateur raw : vue graphe (cardinalités, entrantes, profondeur, cycles)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.sources.explorer import (
    ExplorerObject,
    SchemaRef,
    SourceEntries,
    clear_caches,
    schema_refs,
)
from ossie_studio.sources.explorer_detail import SpaceObjects
from ossie_studio.sources.explorer_graph import MAX_NODES, ReferenceGraph
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_raw_explorer import _git_files


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


def test_regles_de_cardinalite() -> None:
    refs = schema_refs(
        {
            "required": ["client", "lignes", "fk"],
            "allOf": [{"$ref": "base.schema.yaml"}],
            "properties": {
                "client": {"$ref": "client.schema.yaml"},
                "adresse": {"$ref": "adresse.schema.yaml"},
                "lignes": {"type": "array", "minItems": 1, "items": {"$ref": "ligne.schema.yaml"}},
                "tags": {"type": "array", "items": {"$ref": "tag.schema.yaml"}},
                "attributs": {
                    "type": "object",
                    "additionalProperties": {"$ref": "attr.schema.yaml"},
                },
                "money": {"x-unresolved-type": "Money"},
                "fk": {"type": "integer", "x-references": {"table": "dbo.client", "column": "id"}},
                "fk_opt": {"type": "integer", "x-references": [{"table": "dbo.pays"}]},
            },
        }
    )
    got = {(r.field, r.kind): (r.target, r.cardinality, r.external) for r in refs}
    assert got == {
        ("", "inherits"): ("base.schema.yaml", "", False),
        ("client", "field"): ("client.schema.yaml", "1", False),
        ("adresse", "field"): ("adresse.schema.yaml", "0..1", False),
        ("lignes", "list"): ("ligne.schema.yaml", "1..N", False),
        ("tags", "list"): ("tag.schema.yaml", "0..N", False),
        ("attributs", "map"): ("attr.schema.yaml", "0..N", False),
        ("money", "field"): ("Money", "0..1", True),
        ("fk", "foreign_key"): ("dbo.client", "1", False),
        ("fk_opt", "foreign_key"): ("dbo.pays", "0..1", False),
    }


# Bug 4bda1580 : un contrat tiers mal formé ne fait plus lever le calcul des faits.


@pytest.mark.parametrize(
    "required", [True, 3, [{"a": 1}], None], ids=["bool", "nombre", "dicts", "nul"]
)
def test_schema_refs_required_mal_forme_rend_le_champ_optionnel(required: object) -> None:
    refs = schema_refs({"required": required, "properties": {"client": {"$ref": "c.schema.yaml"}}})
    assert [(r.field, r.cardinality) for r in refs] == [("client", "0..1")]


@pytest.mark.parametrize(
    "min_items", ["plusieurs", True, [1], None], ids=["texte", "bool", "liste", "nul"]
)
def test_schema_refs_min_items_non_numerique_rend_0_n(min_items: object) -> None:
    prop = {"type": "array", "minItems": min_items, "items": {"$ref": "x.schema.yaml"}}
    refs = schema_refs({"properties": {"lignes": prop}})
    assert [(r.field, r.cardinality) for r in refs] == [("lignes", "0..N")]


def _obj(
    file: str, title: str, refs: tuple[SchemaRef, ...] = (), kind: str = "class", origin: str = ""
) -> ExplorerObject:
    return ExplorerObject(
        file=file,
        title=title,
        kind=kind,
        fields=0,
        origin=origin or f"src/{title}.cs",
        parser="csharp",
        badges=(),
        excluded_by="",
        schema_id=file,
        refs=refs,
    )


def _space() -> list[SourceEntries]:
    order = _obj(
        "order.schema.yaml",
        "Order",
        (
            SchemaRef("customer", "field", "customer.schema.yaml", "1"),
            SchemaRef("lines", "list", "line.schema.yaml", "1..N"),
            SchemaRef("money", "field", "Money", "0..1", True),
        ),
    )
    line = _obj(
        "line.schema.yaml", "Line", (SchemaRef("order", "field", "order.schema.yaml", "1"),)
    )
    customer = _obj(
        "customer.schema.yaml",
        "Customer",
        (SchemaRef("addr", "field", "addr.schema.yaml", "0..1"),),
    )
    addr = _obj("addr.schema.yaml", "Addr")
    invoice = _obj(
        "invoice.schema.yaml",
        "Invoice",
        (SchemaRef("order", "field", "order.schema.yaml", "0..1"),),
    )
    app = SourceEntries("app", "App", "git", "", True, [order, line, customer, addr, invoice], [])
    table = _obj(
        "dbo.orders.schema.yaml",
        "orders",
        (SchemaRef("ref", "foreign_key", "dbo.customer", "1"),),
        kind="table",
        origin="dbo.orders",
    )
    cust_table = _obj("dbo.customer.schema.yaml", "customer", kind="table", origin="dbo.customer")
    db = SourceEntries("db", "Db", "sqlserver", "ventes", True, [table, cust_table], [])
    return [app, db]


def test_graphe_profondeur_1_sortantes_entrantes_externe_cycle() -> None:
    graph = ReferenceGraph(_space(), "origin").build(("app", "order.schema.yaml"), 1)
    assert graph is not None
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert nodes["app/order.schema.yaml"]["level"] == 0
    assert nodes["app/customer.schema.yaml"]["level"] == 1
    assert nodes["app/invoice.schema.yaml"]["level"] == -1  # entrante
    assert nodes["/ext:Money"]["external"] is True
    assert "app/addr.schema.yaml" not in nodes  # profondeur 1
    edges = {(e["from"], e["to"], e["field"]): e for e in graph["edges"]}
    assert (
        edges[("app/order.schema.yaml", "app/line.schema.yaml", "lines")]["cardinality"] == "1..N"
    )
    # Cycle Order ⇄ Line : les deux liens existent, chacun une seule fois, Line placé une fois.
    assert ("app/line.schema.yaml", "app/order.schema.yaml", "order") in edges
    assert len(graph["edges"]) == len(edges)
    assert list(nodes).count("app/line.schema.yaml") == 1


def test_graphe_profondeur_2_et_entrante_sql_d_une_autre_source() -> None:
    graph = ReferenceGraph(_space(), "origin").build(("app", "order.schema.yaml"), 2)
    assert graph is not None
    ids = {n["id"] for n in graph["nodes"]}
    assert "app/addr.schema.yaml" in ids  # voisin du voisin
    sql = ReferenceGraph(_space(), "origin").build(("db", "dbo.customer.schema.yaml"), 1)
    assert sql is not None
    edge = sql["edges"][0]
    assert (edge["from"], edge["kind"], edge["cardinality"]) == (
        "db/dbo.orders.schema.yaml",
        "foreign_key",
        "1",
    )


def test_objet_sans_reference_et_inconnu() -> None:
    alone = SourceEntries("app", "App", "git", "", True, [_obj("solo.schema.yaml", "Solo")], [])
    graph = ReferenceGraph([alone], "origin").build(("app", "solo.schema.yaml"), 1)
    assert graph is not None
    assert [n["id"] for n in graph["nodes"]] == ["app/solo.schema.yaml"] and graph["edges"] == []
    assert ReferenceGraph(_space(), "origin").build(("app", "absent.schema.yaml"), 1) is None


def test_troncature_au_dela_du_seuil() -> None:
    hub = _obj("hub.schema.yaml", "Hub")
    spokes = [
        _obj(f"s{i}.schema.yaml", f"S{i}", (SchemaRef("hub", "field", "hub.schema.yaml", "1"),))
        for i in range(MAX_NODES + 5)
    ]
    entries = SourceEntries("app", "App", "git", "", True, [hub, *spokes], [])
    graph = ReferenceGraph([entries], "origin").build(("app", "hub.schema.yaml"), 1)
    assert graph is not None
    assert graph["truncated"] is True and len(graph["nodes"]) == MAX_NODES


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_api_graphe(sp: ApiSpace, app: FastAPI) -> None:
    files = _git_files()
    files["sources/app/raw/order.schema.yaml"] = dump_schema(
        {
            "$id": "order.schema.yaml",
            "title": "Order",
            "type": "object",
            "x-kind": "class",
            "required": ["customer"],
            "properties": {"customer": {"$ref": "customer.schema.yaml"}},
        }
    )
    await forge_collect(sp.app, sp, files)
    base = f"{sp.base}/raw-explorer/app"
    r = await sp.client.get(f"{base}/graph", params={"file": "order.schema.yaml", "depth": 2})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["center"] == "app/order.schema.yaml"
    assert body["edges"][0]["cardinality"] == "1"
    r = await sp.client.get(f"{base}/graph", params={"file": "absent.schema.yaml"})
    assert r.status_code == 404


def test_entrantes_avec_cardinalite_d_origine() -> None:
    graph = ReferenceGraph(_space(), "origin")
    incoming = graph.incoming(("app", "order.schema.yaml"))
    assert [(r["target"]["title"], r["field"], r["cardinality"]) for r in incoming] == [
        ("Invoice", "order", "0..1"),
        ("Line", "order", "1"),
    ]


async def test_api_compteur_et_liste_des_references_entrantes(sp: ApiSpace, app: FastAPI) -> None:
    files = _git_files()
    files["sources/app/raw/order.schema.yaml"] = dump_schema(
        {
            "$id": "order.schema.yaml",
            "title": "Order",
            "type": "object",
            "x-kind": "class",
            "required": ["customer"],
            "properties": {"customer": {"$ref": "customer.schema.yaml"}},
        }
    )
    await forge_collect(sp.app, sp, files)
    base = f"{sp.base}/raw-explorer/app"
    folder = await sp.client.get(f"{base}/folder", params={"path": "src/Domain/Sub"})
    assert folder.status_code == 200, folder.text
    counts = {o["title"]: o["referenced_by"] for o in folder.json()["objects"]}
    assert counts["Customer"] == 1
    found = await sp.client.get(f"{sp.base}/raw-explorer/search", params={"q": "ord"})
    assert found.json()["results"][0]["referenced_by"] == 0
    r = await sp.client.get(f"{base}/incoming", params={"file": "customer.schema.yaml"})
    assert r.status_code == 200, r.text
    incoming = r.json()["incoming"]
    assert [(i["target"]["title"], i["field"], i["cardinality"]) for i in incoming] == [
        ("Order", "customer", "1")
    ]
    assert incoming[0]["target"]["folder"] == "src/Domain"
    r = await sp.client.get(f"{base}/incoming", params={"file": "absent.schema.yaml"})
    assert r.json() == {"incoming": []}


def test_descendants_recursifs_sans_boucle() -> None:
    def obj(file: str, refs: list[tuple[str, str]]) -> ExplorerObject:
        return ExplorerObject(
            file=file,
            title=file.removesuffix(".schema.yaml").upper(),
            kind="class",
            fields=len(refs),
            origin=f"src/{file}",
            parser="csharp",
            badges=("retained",) if file == "c.schema.yaml" else (),
            excluded_by="",
            schema_id=file,
            refs=tuple(SchemaRef(f, k, t, "0..1") for k, t, f in [(k, t, t[:1]) for k, t in refs]),
        )

    entries = SourceEntries(
        "app",
        "APP",
        "git",
        "",
        True,
        [
            obj("a.schema.yaml", [("field", "b.schema.yaml"), ("inherits", "base.schema.yaml")]),
            obj(
                "b.schema.yaml", [("list", "c.schema.yaml"), ("field", "a.schema.yaml")]
            ),  # boucle B → A
            obj("c.schema.yaml", [("map", "c.schema.yaml")]),  # auto-référence
            obj("base.schema.yaml", []),
        ],
        [],
    )
    graph = ReferenceGraph([entries], "origin")
    got = {d["file"]: d["retained"] for d in graph.descendants(("app", "a.schema.yaml"))}
    # L'héritage n'est pas suivi ; la boucle et l'auto-référence se terminent.
    assert got == {"b.schema.yaml": False, "c.schema.yaml": True}
    assert graph.descendants(("app", "base.schema.yaml")) == []


def test_dependances_d_une_vue_sql_lues_et_suivies() -> None:
    # Gael, 08/12/2026 : sur une source Snowflake, « ajouter avec ses enfants » ne trouvait
    # pas les dépendances. Une vue dépend de tables (`x-depends-on`), une table en vise une
    # autre par clé étrangère : tout est suivi, la boucle se termine.
    refs = schema_refs({"x-depends-on": ["SALES.ORDERS", "SALES.CUSTOMERS"], "properties": {}})
    assert [(r.field, r.kind, r.target) for r in refs] == [
        ("", "depends_on", "SALES.ORDERS"),
        ("", "depends_on", "SALES.CUSTOMERS"),
    ]

    def table(file: str, refs: tuple[SchemaRef, ...]) -> ExplorerObject:
        return ExplorerObject(
            file=file,
            title=file.removesuffix(".schema.yaml").upper(),
            kind="view" if file.startswith("sales-v") else "table",
            fields=1,
            origin="",
            parser="",
            badges=(),
            excluded_by="",
            schema_id=file,
            refs=refs,
        )

    entries = SourceEntries(
        "snow",
        "SNOW",
        "database",
        "",
        True,
        [
            table("sales-v-revenue.schema.yaml", refs),
            table(
                "sales-orders.schema.yaml",
                (SchemaRef("CUSTOMER_ID", "foreign_key", "SALES.CUSTOMERS", "1"),),
            ),
            table(
                "sales-customers.schema.yaml",
                (SchemaRef("LAST_ORDER", "foreign_key", "SALES.ORDERS", "0..1"),),
            ),
        ],
        [],
    )
    graph = ReferenceGraph([entries], "origin")
    got = [d["file"] for d in graph.descendants(("snow", "sales-v-revenue.schema.yaml"))]
    assert got == ["sales-orders.schema.yaml", "sales-customers.schema.yaml"]
    # Une table : la table visée par sa clé étrangère.
    assert [d["file"] for d in graph.descendants(("snow", "sales-orders.schema.yaml"))] == [
        "sales-customers.schema.yaml"
    ]


async def test_api_ajouter_avec_ses_enfants(sp: ApiSpace, app: FastAPI) -> None:
    files = _git_files()
    files["sources/app/raw/order.schema.yaml"] = dump_schema(
        {
            "$id": "order.schema.yaml",
            "title": "Order",
            "type": "object",
            "x-kind": "class",
            "properties": {"customer": {"$ref": "customer.schema.yaml"}},
        }
    )
    await forge_collect(sp.app, sp, files)
    r = await sp.client.get(
        f"{sp.base}/raw-explorer/app/descendants", params={"file": "order.schema.yaml"}
    )
    assert r.status_code == 200, r.text
    assert [(d["file"], d["retained"]) for d in r.json()["descendants"]] == [
        ("customer.schema.yaml", False)
    ]
    url = f"{sp.base}/sources/app/curation/retain-many"
    r = await sp.client.post(url, json={"paths": ["order.schema.yaml", "customer.schema.yaml"]})
    assert r.status_code == 200, r.text
    assert len(r.json()["retained"]) == 2
    # Déjà retenus : laissés tels quels, rien de réécrit.
    r = await sp.client.post(url, json={"paths": ["order.schema.yaml"]})
    assert r.json()["retained"] == []
    r = await sp.client.get(
        f"{sp.base}/raw-explorer/app/descendants", params={"file": "order.schema.yaml"}
    )
    assert r.json()["descendants"][0]["retained"] is True
    assert (await sp.client.post(url, json={"paths": []})).status_code == 400
    assert (await sp.client.post(url, json={"paths": ["absent.schema.yaml"]})).status_code == 404


# --- Ticket d12754d7 : deux sources aux objets homonymes ---------------------------------


def _db_object(
    file: str, title: str, refs: tuple[SchemaRef, ...] = (), kind: str = "table"
) -> ExplorerObject:
    return ExplorerObject(
        file=file,
        title=title,
        kind=kind,
        fields=0,
        origin=f"PUBLIC.{title}",
        parser="snowflake",
        badges=(),
        excluded_by="",
        schema_id=file,
        refs=refs,
    )


def _base(slug: str, with_customers: bool = True) -> SourceEntries:
    """La même base en deux environnements (cas du ticket : a-prod et b-staging)."""
    orders = _db_object(
        "public-orders.schema.yaml",
        "ORDERS",
        (SchemaRef("CUSTOMER_ID", "foreign_key", "PUBLIC.CUSTOMERS", "0..1"),),
    )
    view = _db_object(
        "public-v-orders.schema.yaml",
        "V_ORDERS",
        (SchemaRef("", "depends_on", "PUBLIC.ORDERS", ""),),
        kind="view",
    )
    objects = [orders, view]
    if with_customers:
        objects.insert(0, _db_object("public-customers.schema.yaml", "CUSTOMERS"))
    return SourceEntries(slug, slug, "snowflake", "DB", True, objects, [])


def _incoming_of(graph: ReferenceGraph, key: tuple[str, str]) -> list[tuple[str, str]]:
    return [(r["target"]["slug"], r["target"]["file"]) for r in graph.incoming(key)]


def test_homonymes_deux_bases_dependances_et_entrantes_restent_dans_leur_source() -> None:
    graph = ReferenceGraph([_base("a-prod"), _base("b-staging")], "origin")
    descendants = graph.descendants(("b-staging", "public-v-orders.schema.yaml"))
    assert [(d["slug"], d["file"]) for d in descendants] == [
        ("b-staging", "public-orders.schema.yaml"),
        ("b-staging", "public-customers.schema.yaml"),
    ]
    assert _incoming_of(graph, ("b-staging", "public-customers.schema.yaml")) == [
        ("b-staging", "public-orders.schema.yaml")
    ]
    assert _incoming_of(graph, ("a-prod", "public-customers.schema.yaml")) == [
        ("a-prod", "public-orders.schema.yaml")
    ]
    built = graph.build(("b-staging", "public-orders.schema.yaml"), 1, "outgoing")
    assert built is not None
    assert [e["to"] for e in built["edges"]] == ["b-staging/public-customers.schema.yaml"]


def test_cle_etrangere_absente_de_sa_source_reste_externe_meme_si_une_autre_source_l_a() -> None:
    # Une clé étrangère ne sort pas de sa base : une flèche vers la table homonyme
    # d'une autre source serait fausse (critère 2).
    graph = ReferenceGraph([_base("a-prod"), _base("b-staging", with_customers=False)], "origin")
    assert [d["file"] for d in graph.descendants(("b-staging", "public-v-orders.schema.yaml"))] == [
        "public-orders.schema.yaml"
    ]
    built = graph.build(("b-staging", "public-orders.schema.yaml"), 1, "outgoing")
    assert built is not None
    (edge,) = built["edges"]
    assert edge["to"] == "/ext:PUBLIC.CUSTOMERS"
    assert _incoming_of(graph, ("a-prod", "public-customers.schema.yaml")) == [
        ("a-prod", "public-orders.schema.yaml")
    ]


# --- Ticket 37a9e957 : la clé d'un objet d'une base garde le point schéma/objet ----------


def _warehouse() -> SourceEntries:
    """`RAW.SALES_ORDERS` et `RAW_SALES.ORDERS` sont deux objets ; `RAW.ORDERS$2024`
    a une clé (`raw.orders-2024`) que l'ancienne résolution ne retrouvait pas."""
    lines = _db_object(
        "raw.lines.schema.yaml",
        "LINES",
        (
            SchemaRef("SO_ID", "foreign_key", "RAW.SALES_ORDERS", "1"),
            SchemaRef("O_ID", "foreign_key", "RAW_SALES.ORDERS", "0..1"),
            SchemaRef("Y_ID", "foreign_key", "RAW.ORDERS$2024", "0..1"),
        ),
    )
    view = _db_object(
        "raw.v-orders.schema.yaml",
        "V_ORDERS",
        (
            SchemaRef("", "depends_on", "RAW_SALES.ORDERS", ""),
            SchemaRef("", "depends_on", "RAW.ORDERS$2024", ""),
        ),
        kind="view",
    )
    objects = [
        _db_object("raw.sales-orders.schema.yaml", "SALES_ORDERS"),
        _db_object("raw-sales.orders.schema.yaml", "ORDERS"),
        _db_object("raw.orders-2024.schema.yaml", "ORDERS$2024"),
        lines,
        view,
    ]
    return SourceEntries("snow", "snow", "snowflake", "DB", True, objects, [])


def test_cles_etrangeres_et_dependances_visent_le_bon_objet_sous_la_nouvelle_cle() -> None:
    """Critère 3 du ticket 37a9e957 : chaque pointeur vise son objet, jamais l'autre."""
    space = SpaceObjects([_warehouse()], "origin")
    for table, file in (
        ("RAW.SALES_ORDERS", "raw.sales-orders.schema.yaml"),
        ("RAW_SALES.ORDERS", "raw-sales.orders.schema.yaml"),
        ("RAW.ORDERS$2024", "raw.orders-2024.schema.yaml"),
    ):
        found = space.by_table(table, "snow")
        assert found is not None and found.file == file, table
    graph = ReferenceGraph([_warehouse()], "origin")
    built = graph.build(("snow", "raw.lines.schema.yaml"), 1, "outgoing")
    assert built is not None
    assert sorted(e["to"] for e in built["edges"]) == [
        "snow/raw-sales.orders.schema.yaml",
        "snow/raw.orders-2024.schema.yaml",
        "snow/raw.sales-orders.schema.yaml",
    ]
    assert [d["file"] for d in graph.descendants(("snow", "raw.v-orders.schema.yaml"))] == [
        "raw-sales.orders.schema.yaml",
        "raw.orders-2024.schema.yaml",
    ]


def test_pointeur_que_deux_decoupes_attribuent_a_deux_objets_reste_sans_cible() -> None:
    """`A.B.C` désigne aussi bien le schéma `A` et la table `B.C` que le schéma `A.B` et
    la table `C` : quand les deux existent, aucune flèche plutôt qu'une fausse."""
    objects = [
        _db_object("a.b-c.schema.yaml", "B.C"),
        _db_object("a-b.c.schema.yaml", "C"),
        _db_object("a.d.schema.yaml", "D"),
    ]
    space = SpaceObjects([SourceEntries("db", "db", "postgres", "DB", True, objects, [])], "x")
    assert space.by_table("A.B.C", "db") is None
    found = space.by_table("A.D", "db")
    assert found is not None and found.file == "a.d.schema.yaml"


def _code(slug: str, *objects: ExplorerObject) -> SourceEntries:
    return SourceEntries(slug, slug, "git", "", True, list(objects), [])


def test_ref_de_code_meme_id_dans_deux_sources_resolu_dans_la_sienne() -> None:
    # Le même dépôt suivi sur deux branches : mêmes `$id` dans les deux sources (critère 3).
    def repo(slug: str) -> SourceEntries:
        return _code(
            slug,
            _obj("base.schema.yaml", "Base"),
            _obj(
                "child.schema.yaml", "Child", (SchemaRef("", "inherits", "base.schema.yaml", ""),)
            ),
            _obj(
                "order.schema.yaml",
                "Order",
                (SchemaRef("child", "field", "child.schema.yaml", "1"),),
            ),
        )

    graph = ReferenceGraph([repo("main"), repo("next")], "origin")
    assert _incoming_of(graph, ("next", "base.schema.yaml")) == [("next", "child.schema.yaml")]
    assert _incoming_of(graph, ("main", "base.schema.yaml")) == [("main", "child.schema.yaml")]
    assert [(d["slug"], d["file"]) for d in graph.descendants(("next", "order.schema.yaml"))] == [
        ("next", "child.schema.yaml")
    ]


def test_ref_de_code_absent_de_sa_source_repli_provisoire_vers_une_seule_autre_source() -> None:
    # Critère 4, en attente de la décision de Gael : le repli vers une autre source est
    # gardé quand une seule la porte ; plusieurs candidates ne se départagent pas.
    child = _obj("child.schema.yaml", "Child", (SchemaRef("", "inherits", "base.schema.yaml", ""),))
    alone = ReferenceGraph(
        [_code("app", child), _code("lib", _obj("base.schema.yaml", "Base"))], "origin"
    )
    assert alone.resolve(child.refs[0], "app") == ("lib", "base.schema.yaml")
    twice = ReferenceGraph(
        [
            _code("app", child),
            _code("lib-a", _obj("base.schema.yaml", "Base")),
            _code("lib-b", _obj("base.schema.yaml", "Base")),
        ],
        "origin",
    )
    assert twice.resolve(child.refs[0], "app") is None
    assert twice.incoming(("lib-a", "base.schema.yaml")) == []
