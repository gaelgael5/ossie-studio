"""Le dataset dérivé suit son asset (ticket docflow f4cf2f77, recentré par Gael le
29/11/2026) : le type d'un champ suit, un champ retiré de l'asset disparaît du
dataset avec ce qui le cite (signalé), un champ ajouté à l'asset est proposé et
jamais ajouté seul, un asset orphelin est signalé sans rien supprimer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from ossie_studio.domains.derive import dataset_from_asset
from ossie_studio.domains.documents import (
    DOMAINS_DIR,
    AssetRef,
    Domain,
    DomainError,
    Reference,
    Relationship,
    asset_file,
    read_domain,
    write_domain,
)
from ossie_studio.domains.follow import (
    ASSET_MISSING,
    ASSET_OK,
    ASSET_ORPHAN,
    Change,
    add_fields,
    asset_states,
    follow_asset,
    follow_source,
    read_asset,
)
from ossie_studio.sources.asset_files import load_asset, write_asset
from ossie_studio.sources.raw_reads import RawState
from tests.space_fixture import ApiSpace
from tests.test_curation_referentiel_links import ASSET, _fresh_caches, sp  # noqa: F401


def _order() -> dict[str, Any]:
    return {
        "$id": "order.schema.yaml",
        "title": "Order",
        "type": "object",
        "x-kind": "table",
        "x-primary-key": ["id"],
        "properties": {
            "id": {"type": "integer"},
            "client": {"type": "integer", "x-references": {"table": "client", "column": "id"}},
            "montant": {"type": "integer", "x-description": "Montant TTC"},
        },
    }


def _client() -> dict[str, Any]:
    return {
        "$id": "client.schema.yaml",
        "title": "Client",
        "type": "object",
        "x-kind": "table",
        "properties": {"id": {"type": "integer"}, "nom": {"type": "string"}},
    }


# Le raw de l'espace, en base (ticket 8e38a05e) : aucun fichier sous `raw/` dans la vue.
_RAW = RawState(files={"app": {"order.schema.yaml": "o", "client.schema.yaml": "c"}})


def _space(root: Path) -> Domain:
    """Deux assets consultables de la source `app` (leurs objets raw sont dans `_RAW`)
    et un domaine qui en dérive, avec une relation, une référence et une clé primaire."""
    for name, schema in (("order.schema.yaml", _order()), ("client.schema.yaml", _client())):
        assets = root / "sources" / "app" / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        write_asset(assets / name, schema)
    order = dataset_from_asset(("app", "order.schema.yaml"), _order(), "Order")
    client = dataset_from_asset(("app", "client.schema.yaml"), _client(), "Client")
    domain = Domain(
        name="ventes",
        datasets=[order, client],
        relationships=[Relationship("Order_client", "Order", "Client", ["client"], ["id"])],
        references=[Reference("Order_montant", "Order", "montant", "Client", "field", "n:1")],
    )
    write_domain(root, domain)
    return domain


def _edit_asset(root: Path, name: str, change: Any) -> None:
    file = root / "sources" / "app" / "assets" / name
    asset = load_asset(file)
    change(asset)
    write_asset(file, asset)


def _domain_bytes(root: Path) -> dict[str, bytes]:
    return {f.name: f.read_bytes() for f in sorted((root / DOMAINS_DIR).iterdir())}


def test_le_type_suit_la_description_reste(tmp_path: Path) -> None:
    _space(tmp_path)
    _edit_asset(
        tmp_path,
        "order.schema.yaml",
        lambda a: a["properties"]["montant"].update(type="number", format="double"),
    )
    followed = follow_source(tmp_path, "app")
    assert followed.changes == [
        Change("ventes", "Order", "datatype", "montant", "Integer", "Float")
    ]
    # Seul le fichier du dataset touché change (ticket 8962ed8d) : le type est dans
    # son extension.
    assert followed.paths == ["domaines/ventes.order.extend.yaml"]
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None
    montant = next(f for f in domain.datasets[0].fields if f.name == "montant")
    assert (montant.datatype, montant.description) == ("Float", "Montant TTC")


def test_champ_retire_emporte_relations_references_et_cles(tmp_path: Path) -> None:
    _space(tmp_path)

    def drop(asset: dict[str, Any]) -> None:
        for name in ("id", "client", "montant"):
            asset["properties"].pop(name)
        asset["properties"]["total"] = {"type": "integer"}

    _edit_asset(tmp_path, "order.schema.yaml", drop)
    followed = follow_source(tmp_path, "app")
    kinds = {(c.kind, c.name) for c in followed.changes}
    assert kinds == {
        ("field_removed", "id"),
        ("field_removed", "client"),
        ("field_removed", "montant"),
        ("relationship_removed", "Order_client"),
        ("reference_removed", "Order_montant"),
        ("primary_key_removed", "id"),
    }
    # Les fichiers du dataset, et celui du domaine (relation et référence retirées) ;
    # ceux de l'autre dataset ne bougent pas.
    assert followed.paths == [
        "domaines/ventes.domain.yaml",
        "domaines/ventes.order.dataset.yaml",
        "domaines/ventes.order.extend.yaml",
    ]
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None
    order = domain.datasets[0]
    # Le champ apparu (« total ») n'est jamais ajouté seul.
    assert order.fields == [] and order.primary_key == []
    assert domain.relationships == [] and domain.references == []
    states = asset_states(tmp_path, domain, _RAW)
    assert [a.name for a in states["Order"].available] == ["total"]


def test_suivi_sans_changement_n_ecrit_rien(tmp_path: Path) -> None:
    _space(tmp_path)
    before = _domain_bytes(tmp_path)
    # Une écriture de l'asset qui ne touche rien de ce que le dataset reprend (la
    # description, elle, suit depuis le 06/12/2026 : test suivant).
    _edit_asset(tmp_path, "order.schema.yaml", lambda a: a.update({"x-owner": "ventes"}))
    followed = follow_source(tmp_path, "app")
    assert followed.changes == [] and followed.paths == []
    assert _domain_bytes(tmp_path) == before


def test_descriptions_et_libelle_suivent_l_asset(tmp_path: Path) -> None:
    # Gael, 06/12/2026 : « je ne vois pas les descriptions dans l'objet dataset ».
    _space(tmp_path)

    def describe(asset: dict[str, Any]) -> None:
        asset["x-description"] = "Commandes du site"
        asset["properties"]["montant"]["x-description"] = "Montant toutes taxes"
        asset["properties"]["montant"]["x-businessName"] = "Montant"
        asset["properties"]["id"]["description"] = "Identifiant"

    _edit_asset(tmp_path, "order.schema.yaml", describe)
    followed = follow_source(tmp_path, "app")
    # Une modification écrite, pas un effet signalé.
    assert followed.changes == [] and followed.paths
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None
    order = domain.datasets[0]
    fields = {f.name: (f.description, f.label) for f in order.fields}
    assert order.description == "Commandes du site"
    assert fields["montant"] == ("Montant toutes taxes", "Montant")
    assert fields["id"][0] == "Identifiant"
    # Rejouer ne réécrit rien.
    assert follow_source(tmp_path, "app").paths == []


def test_asset_orphelin_ou_retire_signale_rien_supprime(tmp_path: Path) -> None:
    _space(tmp_path)
    # L'objet raw de `order` a disparu de la base (recollecte) : son asset est orphelin.
    raw = RawState(files={"app": {"client.schema.yaml": "c"}})
    (tmp_path / "sources/app/assets/client.schema.yaml").unlink()
    before = _domain_bytes(tmp_path)
    assert follow_source(tmp_path, "app").changes == []
    assert _domain_bytes(tmp_path) == before
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None
    states = asset_states(tmp_path, domain, raw)
    assert states["Order"].state == ASSET_ORPHAN
    assert states["Client"].state == ASSET_MISSING
    assert len(domain.datasets[0].fields) == 3


def test_champ_disponible_repris_a_la_demande_a_la_fin(tmp_path: Path) -> None:
    _space(tmp_path)

    def grow(asset: dict[str, Any]) -> None:
        props = asset["properties"]
        asset["properties"] = {"id": props["id"], "date": {"type": "string", "format": "date"}}
        asset["properties"].update({k: v for k, v in props.items() if k != "id"})

    _edit_asset(tmp_path, "order.schema.yaml", grow)
    follow_source(tmp_path, "app")
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None
    states = asset_states(tmp_path, domain, _RAW)
    assert states["Order"].state == ASSET_OK
    assert [(a.name, a.datatype) for a in states["Order"].available] == [("date", "Date")]
    asset = load_asset(tmp_path / "sources/app/assets/order.schema.yaml")
    assert add_fields(domain, "Order", asset, ["date"]) == ["date"]
    # Ajouté à la fin : les champs déjà là ne bougent pas.
    assert [f.name for f in domain.datasets[0].fields] == ["id", "client", "montant", "date"]
    with pytest.raises(DomainError) as exc:
        add_fields(domain, "Order", asset, ["date"])
    assert exc.value.code == "field_not_available"


def test_suivre_un_asset_d_une_autre_source_ne_touche_rien() -> None:
    order = dataset_from_asset(("app", "order.schema.yaml"), _order(), "Order")
    domain = Domain(name="ventes", datasets=[order])
    changed, changes = follow_asset(domain, AssetRef("autre", "order.schema.yaml"), {})
    assert (changed, changes) == (False, [])


async def test_curation_retirer_un_champ_le_retire_du_dataset_et_le_signale(
    sp: ApiSpace,  # noqa: F811
    app: FastAPI,
) -> None:
    api = f"{sp.base}/domains"
    assert (await sp.client.post(api, json={"name": "ventes"})).status_code == 201
    body = {"assets": [{"source": "app", "path": ASSET}]}
    assert (await sp.client.post(f"{api}/ventes/assets", json=body)).status_code == 200

    retain = f"{sp.base}/sources/app/curation/retain"
    r = await sp.client.post(retain, json={"path": ASSET, "fields": ["statut", "pays", "canal"]})
    assert r.status_code == 200, r.text
    assert r.json()["domain_changes"] == [
        {
            "domain": "ventes",
            "dataset": "Order",
            "kind": "field_removed",
            "name": "montant",
            "before": "",
            "after": "",
        }
    ]
    ds = (await sp.client.get(f"{api}/ventes")).json()["datasets"][0]
    assert [f["name"] for f in ds["fields"]] == ["canal", "pays", "statut"]
    assert ds["asset_state"] == "ok" and ds["available_fields"] == []

    # L'asset reprend le champ : le dataset ne l'ajoute pas seul, il le propose.
    r = await sp.client.post(retain, json={"path": ASSET, "fields": None})
    assert r.status_code == 200, r.text
    assert r.json()["domain_changes"] == []
    ds = (await sp.client.get(f"{api}/ventes")).json()["datasets"][0]
    assert [f["name"] for f in ds["fields"]] == ["canal", "pays", "statut"]
    assert ds["available_fields"] == [{"name": "montant", "datatype": "Decimal"}]

    fields = f"{api}/ventes/datasets/Order/fields"
    r = await sp.client.post(fields, json={"fields": ["montant"]})
    assert r.status_code == 200, r.text
    ds = (await sp.client.get(f"{api}/ventes")).json()["datasets"][0]
    assert [f["name"] for f in ds["fields"]] == ["canal", "pays", "statut", "montant"]
    assert ds["available_fields"] == []

    r = await sp.client.post(fields, json={"fields": ["montant"]})
    assert r.status_code == 409 and r.json()["error"] == "field_not_available"


def test_dataset_d_une_enum_porte_les_membres_de_son_asset(tmp_path: Path) -> None:
    # Ticket a972e813 : un dataset dérivé d'une enum n'a pas de champ ; l'état de son
    # asset lui donne les membres à afficher, sans rien écrire dans le domaine.
    statut = {
        "$id": "statut.schema.yaml",
        "title": "Statut",
        "x-kind": "enum",
        "enum": ["OUVERT", "FERME"],
        "x-enum-members": [
            {"name": "OUVERT", "value": 1, "description": "Ouvert"},
            {"name": "FERME"},
        ],
    }
    assets = tmp_path / "sources" / "app" / "assets"
    assets.mkdir(parents=True)
    write_asset(assets / "statut.schema.yaml", statut)
    dataset = dataset_from_asset(("app", "statut.schema.yaml"), statut, "Statut")
    assert dataset.fields == []
    domain = Domain(name="ventes", datasets=[dataset])
    write_domain(tmp_path, domain)
    before = _domain_bytes(tmp_path)
    raw = RawState(files={"app": {"statut.schema.yaml": "s"}})
    states = asset_states(tmp_path, domain, raw)
    assert states["Statut"].enum_members == statut["x-enum-members"]
    assert _domain_bytes(tmp_path) == before


# --- Chemin d'asset hors de la vue (ticket df6793fa) ----------------------------

_SECRET = (
    "title: Client\ntype: object\nproperties:\n  iban:\n    type: string\n"
    "    description: IBAN du client (secret)\n  salaire:\n    type: number\n"
)
_ESCAPE = "../../../../../../autre-espace/main/sources/crm/assets/client.schema.yaml"


def _foreign_space(base: Path, source: str, path: str) -> Path:
    """La disposition du serveur (`<racine>/<espace>/<branche>.views/<personne>/`) : un
    asset d'un autre espace, et la vue de la personne dont un dataset dérivé pointe
    `sources/<source>/assets/<path>`. Rend la racine de la vue."""
    other = base / "autre-espace" / "main" / "sources" / "crm" / "assets"
    other.mkdir(parents=True)
    (other / "client.schema.yaml").write_text(_SECRET)
    root = base / "mon-espace" / "main.views" / "user"
    assets = root / "sources" / "s" / "assets"
    (assets / "sub").mkdir(parents=True)
    # Des fichiers lisibles là où mènent les chemins refusés : seul le contrôle du
    # chemin peut les écarter.
    (assets / "sub" / "client.schema.yaml").write_text(_SECRET)
    (assets / "client.yaml").write_text(_SECRET)
    (assets / "vrai.schema.yaml").write_text(_SECRET)
    (assets / "lien.schema.yaml").symlink_to(other / "client.schema.yaml")
    domains = root / DOMAINS_DIR
    domains.mkdir(parents=True)
    (domains / "d.domain.yaml").write_text("version: 1\ndatasets: [x]\n")
    (domains / "d.x.vdataset.yaml").write_text(
        "version: 0.1.1\nsemantic_model:\n- name: d\n  datasets:\n  - name: x\n"
        "    source: raw:s/x\n"
    )
    (domains / "d.x.extend.yaml").write_text(
        f"version: 1\nderived: true\nasset:\n  source: '{source}'\n  path: '{path}'\n"
    )
    return root


@pytest.mark.parametrize(
    "path",
    [
        _ESCAPE,
        "../assets/vrai.schema.yaml",
        "sub/../vrai.schema.yaml",
        "ABSOLU",
        "sub/client.schema.yaml",
        "client.yaml",
        "",
        "lien.schema.yaml",
    ],
)
def test_asset_path_hors_du_dossier_des_assets_rien_n_est_lu(tmp_path: Path, path: str) -> None:
    if path == "ABSOLU":
        path = str(tmp_path / "autre-espace/main/sources/crm/assets/client.schema.yaml")
    root = _foreign_space(tmp_path, "s", path)
    domain = read_domain(root, "d")
    assert domain is not None
    ref = domain.datasets[0].asset
    assert ref == AssetRef("s", path)
    raw = RawState(files={"s": {path: "x"}})
    state = asset_states(root, domain, raw)["x"]
    assert (state.state, state.available, state.tags, state.enum_members) == (
        ASSET_MISSING, [], [], []
    )  # fmt: skip
    # La route d'ajout de champs répond `asset_not_retained` quand l'asset est None.
    assert read_asset(root, ref) is None
    assert asset_file(root, ref) is None
    before = _domain_bytes(root)
    assert follow_source(root, "s").paths == []
    assert _domain_bytes(root) == before


def test_asset_source_invalide_rien_n_est_lu(tmp_path: Path) -> None:
    source = "../../../../autre-espace/main/sources/crm"
    root = _foreign_space(tmp_path, source, "client.schema.yaml")
    domain = read_domain(root, "d")
    assert domain is not None
    ref = domain.datasets[0].asset
    assert ref == AssetRef(source, "client.schema.yaml")
    assert read_asset(root, ref) is None
    assert asset_file(root, ref) is None
    assert asset_states(root, domain, _RAW)["x"].state == ASSET_MISSING


def test_asset_file_un_nom_direct_sous_assets_est_rendu(tmp_path: Path) -> None:
    _space(tmp_path)
    file = asset_file(tmp_path, AssetRef("app", "order.schema.yaml"))
    assert file == tmp_path / "sources/app/assets/order.schema.yaml"
    assert asset_file(tmp_path, AssetRef("app", "absent.schema.yaml")) is None
