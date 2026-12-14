"""Domaines (tickets docflow bfae2d97, a7baaaa3, 36d35a88).

Gael, 23/11/2026 : un domaine = un modèle sémantique Ossie 0.1.1 ; « un asset
donne un dataset » ; `source` virtuel = `raw:<source>/<fichier>` ; tout ce qui
sort de la norme hors des documents Ossie.

Depuis le ticket 8962ed8d, un jeu de fichiers par dataset et un
`<domaine>.domain.yaml` : les critères de ce rangement sont dans
`tests/test_domain_files.py`.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from jsonschema import Draft202012Validator

from ossie_studio.domains.derive import (
    apply_plan,
    dataset_from_asset,
    datatype_of,
    plan_add,
    remove_dataset,
)
from ossie_studio.domains.documents import (
    AssetRef,
    Dataset,
    Domain,
    DomainError,
    DomainField,
    Reference,
    Relationship,
    read_domain,
    render_domain,
    write_domain,
)
from ossie_studio.domains.indexed import file_facts as domain_file_facts
from ossie_studio.parsers.conventions import dump_schema, load_schema
from ossie_studio.sources.explorer import SchemaRef, clear_caches
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_curation_assets import _files

_SCHEMA = json.loads(
    (
        Path(__file__).resolve().parents[1]
        / "src/ossie_studio/domains/schemas/osi-schema-0.1.1.json"
    ).read_text(encoding="utf-8")
)


def _valid_ossie(text: str) -> None:
    errors = list(Draft202012Validator(_SCHEMA).iter_errors(load_schema(text)))
    assert errors == [], [e.message for e in errors]


def _table(name: str, fields: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "title": name,
        "type": "object",
        "x-kind": "table",
        "properties": {f: {"type": "integer"} for f in fields},
        **extra,
    }


# --- documents ------------------------------------------------------------------


def test_domaine_consultable_valide_et_sans_donnee_studio(tmp_path: Path) -> None:
    orders = dataset_from_asset(
        ("db", "dbo.orders.schema.yaml"),
        _table("orders", ["id", "customer_id"], **{"x-primary-key": ["id"]}),
        "orders",
    )
    customers = dataset_from_asset(
        ("db", "dbo.customers.schema.yaml"),
        _table("customers", ["id"], **{"x-primary-key": ["id"]}),
        "customers",
    )
    domain = Domain(
        name="ventes",
        description="Ventes",
        datasets=[orders, customers],
        relationships=[
            Relationship("orders_customer_id", "orders", "customers", ["customer_id"], ["id"])
        ],
    )
    texts = render_domain(domain)
    assert sorted(texts) == [
        "ventes.customers.dataset.yaml",
        "ventes.customers.extend.yaml",
        "ventes.domain.yaml",
        "ventes.orders.dataset.yaml",
        "ventes.orders.extend.yaml",
    ]
    ossie = texts["ventes.orders.dataset.yaml"]
    _valid_ossie(ossie)
    doc = load_schema(ossie)
    model = doc["semantic_model"][0]
    assert doc["version"] == "0.1.1" and model["name"] == "ventes"
    assert model["datasets"][0]["source"] == "dbo.orders"
    assert model["datasets"][0]["primary_key"] == ["id"]
    # Aucune donnée propre à Ossie-studio dans le document Ossie.
    for word in ("asset", "datatype", "consultable", "derived", "custom_extensions"):
        assert word not in ossie
    extend = load_schema(texts["ventes.orders.extend.yaml"])
    assert extend["asset"] == {"source": "db", "path": "dbo.orders.schema.yaml"}
    assert extend["fields"]["id"] == {"datatype": "Integer", "property": "id"}
    # La relation est au niveau du domaine, sous les noms de la norme.
    assert load_schema(texts["ventes.domain.yaml"])["relationships"] == [
        {
            "name": "orders_customer_id",
            "from": "orders",
            "to": "customers",
            "from_columns": ["customer_id"],
            "to_columns": ["id"],
        }
    ]


def test_domaine_virtuel_source_raw_et_references(tmp_path: Path) -> None:
    article = dataset_from_asset(
        ("shop-backend", "article.schema.yaml"),
        {
            "title": "Article",
            "type": "object",
            "x-kind": "class",
            "properties": {
                "Numero": {"type": "string"},
                "Adresse": {"$ref": "adresse.schema.yaml"},
            },
        },
        "Article",
    )
    adresse = dataset_from_asset(
        ("shop-backend", "adresse.schema.yaml"),
        {"title": "Adresse", "type": "object", "properties": {"Ville": {"type": "string"}}},
        "Adresse",
    )
    domain = Domain(
        name="expedition",
        datasets=[article, adresse],
        references=[Reference("Article_Adresse", "Article", "Adresse", "Adresse", "field", "n:1")],
    )
    write_domain(tmp_path, domain)
    base = tmp_path / "domaines"
    assert sorted(p.name for p in base.iterdir()) == [
        "expedition.adresse.extend.yaml",
        "expedition.adresse.vdataset.yaml",
        "expedition.article.extend.yaml",
        "expedition.article.vdataset.yaml",
        "expedition.domain.yaml",
    ]
    virtual = (base / "expedition.article.vdataset.yaml").read_text(encoding="utf-8")
    _valid_ossie(virtual)
    assert "raw:shop-backend/article.schema.yaml" in virtual
    again = read_domain(tmp_path, "expedition")
    assert again is not None and again.warnings == []
    assert [d.name for d in again.datasets] == ["Article", "Adresse"]
    assert again.datasets[0].asset == AssetRef("shop-backend", "article.schema.yaml")
    assert again.references[0].to_dataset == "Adresse"
    # Écriture déterministe.
    before = {p.name: p.read_bytes() for p in base.iterdir()}
    write_domain(tmp_path, again)
    assert {p.name: p.read_bytes() for p in base.iterdir()} == before


def test_libelle_dans_domain_yaml_jamais_dans_ossie(tmp_path: Path) -> None:
    # Bug 668d0c75 : libellé libre + slug ; le libellé est hors norme Ossie.
    domain = Domain(
        name="retrait-magasin",
        label="Retrait en magasin DRIVE",
        datasets=[Dataset("A", "raw:s/a", False, True)],
    )
    texts = render_domain(domain)
    assert "Retrait en magasin DRIVE" not in texts["retrait-magasin.a.vdataset.yaml"]
    assert load_schema(texts["retrait-magasin.domain.yaml"])["label"] == "Retrait en magasin DRIVE"
    write_domain(tmp_path, domain)
    again = read_domain(tmp_path, "retrait-magasin")
    assert again is not None and again.label == "Retrait en magasin DRIVE"


def test_domaine_vide_seul_domain_yaml(tmp_path: Path) -> None:
    write_domain(tmp_path, Domain(name="vide"))
    assert [p.name for p in (tmp_path / "domaines").iterdir()] == ["vide.domain.yaml"]
    assert read_domain(tmp_path, "vide") == Domain(name="vide")


_NON_JSON_YAML = {
    "binary": "x-logo: !!binary aGVsbG8=\n",
    "set": "x-tags: !!set {a: null, b: null}\n",
    "alias_recursif": "x-boucle: &a\n  soi: *a\n",
}


@pytest.mark.parametrize("extra", _NON_JSON_YAML.values(), ids=_NON_JSON_YAML.keys())
def test_domaine_aux_formes_yaml_hors_json_illisible(tmp_path: Path, extra: str) -> None:
    """Ticket f19d34e8 : `!!binary`, `!!set` ou un alias récursif donnaient des faits que
    l'enregistrement en base refusait (`json.dumps`). Le fichier est illisible, avec son
    nom, par l'index comme par la lecture des fichiers."""
    write_domain(tmp_path, Domain(name="vide"))
    file = tmp_path / "domaines" / "vide.domain.yaml"
    text = file.read_text(encoding="utf-8") + extra
    file.write_text(text, encoding="utf-8")

    facts = domain_file_facts("domaines/vide.domain.yaml", text.encode())
    assert facts is not None and facts["domain_file"]["ok"] is False
    json.dumps(facts)
    with pytest.raises(DomainError) as exc:
        read_domain(tmp_path, "vide")
    assert exc.value.code == "document_unreadable"
    assert "vide.domain.yaml" in exc.value.detail


def test_domaine_aux_ancres_ordinaires_lu_comme_avant(tmp_path: Path) -> None:
    write_domain(tmp_path, Domain(name="vide"))
    file = tmp_path / "domaines" / "vide.domain.yaml"
    text = file.read_text(encoding="utf-8") + "label: &d Ventes\ndescription: *d\n"
    file.write_text(text, encoding="utf-8")
    facts = domain_file_facts("domaines/vide.domain.yaml", text.encode())
    assert facts is not None and facts["domain_file"]["doc"]["description"] == "Ventes"
    json.dumps(facts)
    read = read_domain(tmp_path, "vide")
    assert read is not None and (read.label, read.description) == ("Ventes", "Ventes")


def test_retirer_un_dataset_retire_ses_liens(tmp_path: Path) -> None:
    domain = Domain(
        name="d",
        datasets=[
            Dataset("A", "raw:s/a", False, True, fields=[DomainField("b", "b")]),
            Dataset("B", "raw:s/b", False, True),
        ],
        references=[Reference("A_b", "A", "b", "B", "field")],
    )
    assert remove_dataset(domain, "B")
    assert domain.references == [] and [d.name for d in domain.datasets] == ["A"]
    assert not remove_dataset(domain, "absent")


def test_refus_nom_invalide_doublon_et_relation_entre_documents() -> None:
    with pytest.raises(DomainError) as exc:
        render_domain(Domain(name="Pas Bon"))
    assert exc.value.code == "domain_name_invalid"
    a = Dataset("A", "t.a", True, True, fields=[DomainField("x", "x")])
    with pytest.raises(DomainError) as exc:
        render_domain(Domain(name="d", datasets=[a, a]))
    assert exc.value.code == "dataset_name_taken"
    v = Dataset("V", "raw:s/v", False, True, fields=[DomainField("y", "y")])
    with pytest.raises(DomainError) as exc:
        render_domain(
            Domain(
                name="d", datasets=[a, v], relationships=[Relationship("r", "A", "V", ["x"], ["y"])]
            )
        )
    assert exc.value.code == "relationship_cross_document"


def test_document_ossie_invalide_refuse_a_la_lecture(tmp_path: Path) -> None:
    write_domain(tmp_path, Domain(name="d", datasets=[Dataset("A", "raw:s/a", False, True)]))
    bad = tmp_path / "domaines" / "d.a.vdataset.yaml"
    doc = load_schema(bad.read_text(encoding="utf-8"))
    del doc["semantic_model"][0]["datasets"][0]["source"]
    bad.write_text(dump_schema(doc), encoding="utf-8")
    with pytest.raises(DomainError) as exc:
        read_domain(tmp_path, "d")
    assert exc.value.code == "ossie_invalid" and "source" in exc.value.detail


def test_entree_extend_orpheline_signalee(tmp_path: Path) -> None:
    write_domain(tmp_path, Domain(name="d", datasets=[Dataset("A", "raw:s/a", False, True)]))
    ext = tmp_path / "domaines" / "d.fantome.extend.yaml"
    ext.write_text(dump_schema({"version": 1, "derived": True}), encoding="utf-8")
    domain = read_domain(tmp_path, "d")
    assert domain is not None
    assert domain.warnings == ["extend_orphan_dataset:d.fantome.extend.yaml"]


def test_type_hors_liste_dans_extend_signale_a_la_lecture(tmp_path: Path) -> None:
    """Ticket 9bfa21d7 : un `.extend.yaml` écrit à la main avec un type hors de la
    liste d'Ossie 0.3 est refusé à la lecture, le type en cause nommé ; DateTimeTz
    passe, et aucun `datatype` n'entre dans le document Ossie."""
    field = DomainField("cree_le", "cree_le", datatype="DateTimeTz")
    write_domain(
        tmp_path, Domain(name="d", datasets=[Dataset("A", "t.a", True, True, fields=[field])])
    )
    base = tmp_path / "domaines"
    assert "datatype" not in (base / "d.a.dataset.yaml").read_text(encoding="utf-8")
    ext = base / "d.a.extend.yaml"
    assert "DateTimeTz" in ext.read_text(encoding="utf-8")
    doc = load_schema(ext.read_text(encoding="utf-8"))
    doc["fields"]["cree_le"]["datatype"] = "Timestamp"
    ext.write_text(dump_schema(doc), encoding="utf-8")
    with pytest.raises(DomainError) as exc:
        read_domain(tmp_path, "d")
    assert exc.value.code == "extend_invalid" and "Timestamp" in exc.value.detail


# --- déduction ------------------------------------------------------------------


def test_types_deduits() -> None:
    assert datatype_of({"type": "string", "format": "date-time"}) == "DateTime"
    assert datatype_of({"type": ["integer", "null"]}) == "Integer"
    assert datatype_of({"type": "number", "format": "double"}) == "Float"
    assert datatype_of({"type": "number"}) == "Decimal"
    assert datatype_of({"$ref": "x.schema.yaml"}) == "Opaque"


@pytest.mark.parametrize(
    ("native", "expected"),
    [
        ({"x-db-type": "timestamp with time zone"}, "DateTimeTz"),  # PostgreSQL timestamptz
        ({"x-db-type": "timestamp(3) with time zone"}, "DateTimeTz"),
        ({"x-db-type": "timestamp without time zone"}, "DateTime"),
        ({"x-db-type": "TIMESTAMP_TZ(9)"}, "DateTimeTz"),  # Snowflake
        ({"x-db-type": "TIMESTAMP_LTZ(9)"}, "DateTimeTz"),
        ({"x-db-type": "TIMESTAMP_NTZ(9)"}, "DateTime"),
        ({"x-db-type": "datetimeoffset(7)"}, "DateTimeTz"),  # SQL Server
        ({"x-db-type": "datetime2(7)"}, "DateTime"),
        ({"x-code-type": "DateTimeOffset"}, "DateTimeTz"),  # C#
        ({"x-code-type": "OffsetDateTime"}, "DateTimeTz"),  # Kotlin / Java
        ({"x-code-type": "ZonedDateTime"}, "DateTimeTz"),
        ({}, "DateTime"),
    ],
)
def test_datatype_horodatage_avec_fuseau(native: dict[str, str], expected: str) -> None:
    """Ticket 9bfa21d7 : DateTimeTz quand le type natif porte un fuseau ou décalage."""
    assert datatype_of({"type": "string", "format": "date-time", **native}) == expected


def test_liste_des_types_est_celle_d_ossie_0_3() -> None:
    from ossie_studio.domains.documents import DATATYPES

    assert DATATYPES == (
        "String", "Integer", "Decimal", "Float", "Boolean",
        "Date", "Time", "DateTime", "DateTimeTz", "Opaque",
    )  # fmt: skip


class _Graph:
    """Doublure du graphe de références : refs par asset, résolution par cible."""

    def __init__(
        self, refs: dict[tuple[str, str], list[SchemaRef]], targets: dict[str, tuple[str, str]]
    ):
        self._refs, self._targets = refs, targets

    def located(self, key: tuple[str, str]) -> Any:
        return (None, SimpleNamespace(refs=self._refs.get(key, []))) if key in self._refs else None

    def resolve(self, ref: SchemaRef, slug: str) -> tuple[str, str] | None:
        return self._targets.get(ref.target)

    def descendants(self, key: tuple[str, str]) -> list[dict[str, Any]]:
        return []


def test_cle_etrangere_donne_une_relation_ossie() -> None:
    orders_key, customers_key = (
        ("db", "dbo.orders.schema.yaml"),
        ("db", "dbo.customers.schema.yaml"),
    )
    orders = _table("orders", ["id", "customer_id"])
    orders["properties"]["customer_id"]["x-references"] = {"table": "dbo.customers", "column": "id"}
    assets = {orders_key: orders, customers_key: _table("customers", ["id"])}
    graph = _Graph(
        {
            orders_key: [SchemaRef("customer_id", "foreign_key", "dbo.customers", "1")],
            customers_key: [],
        },
        {"dbo.customers": customers_key},
    )
    plan = plan_add(Domain(name="ventes"), [orders_key, customers_key], assets, graph, False)  # type: ignore[arg-type]
    [link] = plan.links
    assert (link.kind, link.from_dataset, link.to_dataset, link.to_column) == (
        "relationship",
        "orders",
        "customers",
        "id",
    )
    domain = Domain(name="ventes")
    apply_plan(domain, plan, None)
    assert domain.relationships == [
        Relationship("orders_customer_id", "orders", "customers", ["customer_id"], ["id"])
    ]
    for name, text in render_domain(domain).items():
        if name.endswith(".dataset.yaml"):
            _valid_ossie(text)


def test_cle_etrangere_vers_deux_tables_colonne_de_la_cible_sous_la_nouvelle_cle() -> None:
    """Ticket 37a9e957 : la clé d'un objet d'une base garde le point entre schéma et objet
    (`raw.orders-2024`). Une colonne qui vise deux tables prend la colonne de l'entrée
    qui nomme la cible, quelle que soit la ponctuation du nom au catalogue."""
    lines_key = ("db", "raw.lines.schema.yaml")
    old_key, new_key = ("db", "raw.orders-2023.schema.yaml"), ("db", "raw.orders-2024.schema.yaml")
    lines = _table("lines", ["id", "order_id"])
    lines["properties"]["order_id"]["x-references"] = [
        {"table": "RAW.ORDERS 2023", "column": "id"},
        {"table": "RAW.ORDERS$2024", "column": "order_no"},
    ]
    assets = {
        lines_key: lines,
        old_key: _table("ORDERS 2023", ["id"]),
        new_key: _table("ORDERS$2024", ["order_no"]),
    }
    graph = _Graph(
        {lines_key: [SchemaRef("order_id", "foreign_key", "RAW.ORDERS$2024", "1")], new_key: []},
        {"RAW.ORDERS$2024": new_key},
    )
    plan = plan_add(Domain(name="ventes"), [lines_key, new_key], assets, graph, False)  # type: ignore[arg-type]
    [link] = plan.links
    assert (link.kind, link.to_column) == ("relationship", "order_no")


def test_lien_decoche_non_ecrit_et_asset_deja_present_non_duplique() -> None:
    a_key, b_key = ("s", "a.schema.yaml"), ("s", "b.schema.yaml")
    assets = {
        a_key: {"title": "A", "type": "object", "properties": {"b": {"$ref": "b.schema.yaml"}}},
        b_key: {"title": "B", "type": "object", "properties": {"x": {"type": "string"}}},
    }
    graph = _Graph(
        {a_key: [SchemaRef("b", "field", "b.schema.yaml", "1")], b_key: []},
        {"b.schema.yaml": b_key},
    )
    domain = Domain(name="d")
    plan = plan_add(domain, [a_key, b_key], assets, graph, False)  # type: ignore[arg-type]
    assert [lk.id for lk in plan.links] == ["ref:A.b->B"]
    apply_plan(domain, plan, accepted=set())  # tout décoché
    assert domain.references == [] and len(domain.datasets) == 2
    again = plan_add(domain, [a_key], assets, graph, False)  # type: ignore[arg-type]
    assert again.added == [] and again.already == ["A"]


def test_noms_distincts_pour_deux_assets_de_meme_titre() -> None:
    assets = {
        ("s1", "c.schema.yaml"): {"title": "Commande", "type": "object"},
        ("s2", "c.schema.yaml"): {"title": "Commande", "type": "object"},
    }
    graph = _Graph({}, {})
    plan = plan_add(Domain(name="d"), list(assets), assets, graph, False)  # type: ignore[arg-type]
    assert [d.name for d in plan.added] == ["Commande", "Commande_s2"]


# --- API ------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_creer_regrouper_ouvrir_retirer_supprimer(sp: ApiSpace) -> None:
    await forge_collect(sp.app, sp, _files())
    cur = f"{sp.base}/sources/app/curation"
    r = await sp.client.post(
        f"{cur}/retain-many", json={"paths": ["order.schema.yaml", "customer.schema.yaml"]}
    )
    assert r.status_code == 200, r.text
    api = f"{sp.base}/domains"
    assert (await sp.client.get(api)).json() == {"domains": []}
    r = await sp.client.post(
        api,
        json={"name": "expedition", "label": "Expédition des articles", "description": "Article"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["label"] == "Expédition des articles"
    assert (await sp.client.post(api, json={"name": "expedition"})).status_code == 409
    assert (await sp.client.post(api, json={"name": "Pas Bon"})).status_code == 400

    # « Ajouter avec ses références » sur Order : Customer (retenu) vient avec.
    body = {"assets": [{"source": "app", "path": "order.schema.yaml"}], "with_references": True}
    preview = await sp.client.post(f"{api}/expedition/preview", json=body)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert sorted(d["name"] for d in data["added"]) == ["Customer", "Order"]
    assert [(lk["kind"], lk["from_dataset"], lk["to_dataset"]) for lk in data["links"]] == [
        ("reference", "Order", "Customer")
    ]
    added = await sp.client.post(f"{api}/expedition/assets", json=body)
    assert added.status_code == 200, added.text

    detail = (await sp.client.get(f"{api}/expedition")).json()
    assert detail["virtual"] == 2 and detail["consultable"] == 0
    order = next(d for d in detail["datasets"] if d["name"] == "Order")
    assert order["source"] == "raw:app/order.schema.yaml" and order["derived"] is True
    assert detail["references"][0]["field"] == "customer"
    listing = (await sp.client.get(api)).json()["domains"]
    order_ref = {"source": "app", "path": "order.schema.yaml", "dataset": "Order"}
    assert order_ref in listing[0]["assets"]

    # Le même ajout ne duplique rien.
    again = (await sp.client.post(f"{api}/expedition/preview", json=body)).json()
    assert again["added"] == [] and sorted(again["already"]) == ["Customer", "Order"]

    # Un asset non retenu est refusé.
    r = await sp.client.post(
        f"{api}/expedition/preview",
        json={"assets": [{"source": "app", "path": "status.schema.yaml"}]},
    )
    assert r.status_code == 404

    r = await sp.client.delete(f"{api}/expedition/datasets/Customer")
    assert r.status_code == 204
    detail = (await sp.client.get(f"{api}/expedition")).json()
    assert [d["name"] for d in detail["datasets"]] == ["Order"] and detail["references"] == []

    assert (await sp.client.delete(f"{api}/expedition")).status_code == 204
    assert (await sp.client.get(f"{api}/expedition")).status_code == 404


async def test_regrouper_dans_un_domaine_neuf_en_un_commit(sp: ApiSpace) -> None:
    await forge_collect(sp.app, sp, _files())
    cur = f"{sp.base}/sources/app/curation"
    r = await sp.client.post(f"{cur}/retain-many", json={"paths": ["order.schema.yaml"]})
    assert r.status_code == 200, r.text
    api = f"{sp.base}/domains"
    body = {
        "assets": [{"source": "app", "path": "order.schema.yaml"}],
        "create": True,
        "description": "Expédition",
    }
    # L'aperçu ne crée rien.
    preview = await sp.client.post(f"{api}/expedition/preview", json=body)
    assert preview.status_code == 200, preview.text
    assert (await sp.client.get(api)).json() == {"domains": []}
    # Ticket 8f1b381c : un saut de ligne final (`%0A`) n'est pas un nom de domaine.
    for action in ("preview", "assets"):
        r = await sp.client.post(f"{api}/expedition%0A/{action}", json=body)
        assert (r.status_code, r.json()["error"]) == (400, "domain_name_invalid")
    assert (await sp.client.get(api)).json() == {"domains": []}
    # Sans `create`, un domaine absent est introuvable.
    r = await sp.client.post(f"{api}/expedition/assets", json={**body, "create": False})
    assert r.status_code == 404
    r = await sp.client.post(f"{api}/expedition/assets", json=body)
    assert r.status_code == 200, r.text
    [domain] = (await sp.client.get(api)).json()["domains"]
    assert (domain["name"], domain["description"], domain["virtual"]) == (
        "expedition",
        "Expédition",
        1,
    )


async def test_editer_libelle_et_description_sans_toucher_au_slug(sp: ApiSpace) -> None:
    """Ticket 82fc14f6 : le bouton « Éditer » change libellé et description ; le
    slug (fichiers, modèle Ossie) reste."""
    api = f"{sp.base}/domains"
    r = await sp.client.post(api, json={"name": "shop", "label": "shop", "description": "x"})
    assert r.status_code == 201, r.text
    r = await sp.client.patch(
        f"{api}/shop", json={"label": " Vente à l'article ", "description": "Vue par l'article"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["label"] == "Vente à l'article"
    assert r.json()["name"] == "shop"
    detail = (await sp.client.get(f"{api}/shop")).json()
    assert detail["label"] == "Vente à l'article"
    assert detail["description"] == "Vue par l'article"
    # Libellé vidé : l'affichage retombe sur le slug.
    r = await sp.client.patch(f"{api}/shop", json={"label": "", "description": ""})
    assert r.json()["label"] == "shop"
    missing = await sp.client.patch(f"{api}/inconnu", json={"label": "x"})
    assert missing.status_code == 404
    assert missing.json()["error"] == "domain_not_found"
