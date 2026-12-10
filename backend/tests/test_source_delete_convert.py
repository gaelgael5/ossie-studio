"""Supprimer une source en transformant en datasets manuels les datasets tirés de ses
assets (ticket docflow f131a8a5). Gael, 10/12/2026 : « on demande si on veut
transformer les asset en dataset » ; seuls les datasets déjà dans un domaine, une case
par asset, cochée d'avance."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.domains.documents import (
    AssetRef,
    Dataset,
    Domain,
    DomainError,
    DomainField,
    Reference,
    Relationship,
    read_domain,
    write_domain,
)
from ossie_studio.domains.manual import (
    DatasetInput,
    FieldInput,
    detach_dataset,
    save_manual_dataset,
)
from ossie_studio.sources.explorer import clear_caches
from ossie_studio.sources.service import (
    SourceAssetUnknownError,
    _convert_datasets_fn,
    _remove_source_fn,
)
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_curation_assets import _files
from tests.test_kind_rights_cartographie import _as, _profile, _team_member
from tests.test_source_delete import _source

LINK = {"schema": "pays", "property": "code"}


def _domain() -> Domain:
    """Un dataset dérivé virtuel (`commandes`, asset `order`) relié à un manuel, et un
    dérivé consultable (`clients`, asset `client`)."""
    commandes = Dataset(
        "commandes",
        "raw:app/order.schema.yaml",
        False,
        True,
        AssetRef("app", "order.schema.yaml"),
        description="Commandes passées.",
        fields=[
            DomainField("id", "id", "Identifiant.", "Id", "String", "id"),
            DomainField("pays", "country", "Pays.", "", "Opaque", "country", dict(LINK)),
        ],
        primary_key=["id"],
    )
    suivi = Dataset(
        "suivi",
        "manuel:ventes/suivi",
        False,
        False,
        fields=[DomainField("commande", "commande")],
    )
    clients = Dataset(
        "clients",
        "crm.client",
        True,
        True,
        AssetRef("app", "client.schema.yaml"),
        fields=[DomainField("code", "CODE_CLIENT", property="code")],
    )
    return Domain(
        name="ventes",
        datasets=[clients, commandes, suivi],
        relationships=[Relationship("suivi_commande", "suivi", "commandes", ["commande"], ["id"])],
        references=[Reference("pays_ref", "commandes", "pays", "suivi", "field")],
    )


# --- La conversion d'un dataset (fonction pure) ---------------------------------------


def test_detach_virtuel_devient_manuel_liens_et_textes_gardes() -> None:
    domain = _domain()
    ds = detach_dataset(domain, "commandes")
    assert (ds.derived, ds.asset, ds.source) == (False, None, "manuel:ventes/commandes")
    assert ds.description == "Commandes passées." and ds.primary_key == ["id"]
    # L'expression d'un virtuel manuel est le nom du champ (`_build`) ; la propriété
    # d'asset est oubliée ; type, textes et lien de référentiel restent.
    assert [(f.name, f.expression, f.property) for f in ds.fields] == [
        ("id", "id", ""),
        ("pays", "pays", ""),
    ]
    assert [(f.datatype, f.description, f.label) for f in ds.fields] == [
        ("String", "Identifiant.", "Id"),
        ("Opaque", "Pays.", ""),
    ]
    assert ds.fields[1].referentiel == LINK
    assert domain.dataset("commandes") is ds
    assert [r.name for r in domain.relationships] == ["suivi_commande"]
    assert [r.name for r in domain.references] == ["pays_ref"]


def test_detach_consultable_garde_table_et_colonnes() -> None:
    domain = _domain()
    ds = detach_dataset(domain, "clients")
    assert (ds.derived, ds.asset, ds.source, ds.consultable) == (False, None, "crm.client", True)
    assert [(f.name, f.expression, f.property) for f in ds.fields] == [("code", "CODE_CLIENT", "")]


def test_converti_puis_enregistre_tel_quel_rien_ne_bouge() -> None:
    """Critère : enregistré tel quel depuis l'écran du domaine, aucun impact annoncé et
    rien de perdu. C'est ce qui prouve que la forme est celle d'un dataset manuel."""
    domain = _domain()
    ds = detach_dataset(domain, "commandes")
    before = (list(ds.fields), list(domain.relationships), list(domain.references))
    data = DatasetInput(
        ds.name,
        consultable=False,
        description=ds.description,
        fields=[
            FieldInput(f.name, f.expression, f.datatype, f.description, f.label, f.name)
            for f in ds.fields
        ],
        primary_key=list(ds.primary_key),
    )
    saved, impacts = save_manual_dataset(domain, data, "commandes")
    assert impacts == []
    assert (saved.fields, domain.relationships, domain.references) == before


@pytest.mark.parametrize(
    ("name", "code"), [("suivi", "dataset_not_derived"), ("x", "dataset_not_found")]
)
def test_detach_refuse_un_manuel_ou_un_absent(name: str, code: str) -> None:
    domain = _domain()
    with pytest.raises(DomainError) as exc:
        detach_dataset(domain, name)
    assert exc.value.code == code


# --- La conversion dans l'écriture de la suppression -----------------------------------


def _root(root: Path) -> None:
    src = _source(root, with_asset=True)
    (src / "assets" / "client.schema.yaml").write_text("{}", encoding="utf-8")
    write_domain(root, _domain())


def test_assets_coches_seuls_convertis_puis_source_supprimee(tmp_path: Path) -> None:
    _root(tmp_path)
    _convert_datasets_fn("app", frozenset({"order.schema.yaml"}))(tmp_path)
    _remove_source_fn("app")(tmp_path)
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None
    by_name = {d.name: d for d in domain.datasets}
    assert not by_name["commandes"].derived and by_name["commandes"].asset is None
    # Case décochée : le dataset reste dérivé, comme aujourd'hui.
    assert by_name["clients"].derived
    assert by_name["clients"].asset == AssetRef("app", "client.schema.yaml")
    assert not (tmp_path / "sources" / "app").exists()


def test_aucune_case_cochee_ne_touche_aucun_domaine(tmp_path: Path) -> None:
    _root(tmp_path)
    files = {p: p.read_bytes() for p in (tmp_path / "domaines").rglob("*") if p.is_file()}
    _convert_datasets_fn("app", frozenset())(tmp_path)
    assert files == {p: p.read_bytes() for p in (tmp_path / "domaines").rglob("*") if p.is_file()}


def test_asset_deja_disparu_converti_quand_meme(tmp_path: Path) -> None:
    """Un asset retiré avant la suppression : son dataset est signalé « asset absent »,
    sa case est cochée d'avance ; la conversion doit passer, c'est elle qui le répare."""
    _root(tmp_path)
    (tmp_path / "sources" / "app" / "assets" / "client.schema.yaml").unlink()
    _convert_datasets_fn("app", frozenset({"client.schema.yaml"}))(tmp_path)
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None
    clients = domain.dataset("clients")
    assert clients is not None and not clients.derived and clients.asset is None


def test_asset_qui_n_est_pas_de_la_source_refuse(tmp_path: Path) -> None:
    _root(tmp_path)
    with pytest.raises(SourceAssetUnknownError) as exc:
        _convert_datasets_fn("app", frozenset({"order.schema.yaml", "autre.schema.yaml"}))(tmp_path)
    assert exc.value.path == "autre.schema.yaml"
    domain = read_domain(tmp_path, "ventes")
    assert domain is not None and all(d.derived for d in domain.datasets if d.asset)


# --- Bout en bout par l'API -------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    await forge_collect(sp.app, sp, _files())
    cur = f"{sp.base}/sources/app/curation"
    r = await sp.client.post(f"{cur}/retain", json={"path": "order.schema.yaml", "fields": None})
    assert r.status_code == 200, r.text
    for domain in ("ventes", "logistique"):
        r = await sp.client.post(f"{sp.base}/domains", json={"name": domain})
        assert r.status_code == 201, r.text
        r = await sp.client.post(
            f"{sp.base}/domains/{domain}/assets",
            json={"assets": [{"source": "app", "path": "order.schema.yaml"}]},
        )
        assert r.status_code == 200, r.text
    return sp


async def _datasets(sp: ApiSpace, domain: str, client: AsyncClient | None = None) -> list[dict]:
    r = await (client or sp.client).get(f"{sp.base}/domains/{domain}")
    assert r.status_code == 200, r.text
    datasets: list[dict] = r.json()["datasets"]
    return datasets


async def test_recensement_puis_conversion_dans_les_deux_domaines(sp: ApiSpace) -> None:
    impacts = (await sp.client.get(f"{sp.base}/sources/app/impacts")).json()
    rows = [(d["domain"], d["asset"], d["convertible"]) for d in impacts["datasets"]]
    assert sorted(rows) == [
        ("logistique", "order.schema.yaml", True),
        ("ventes", "order.schema.yaml", True),
    ]
    r = await sp.client.request(
        "DELETE", f"{sp.base}/sources/app", json={"convert_assets": ["order.schema.yaml"]}
    )
    assert r.status_code == 204, r.text
    assert (await sp.client.get(f"{sp.base}/sources")).json()["sources"] == []
    for domain in ("ventes", "logistique"):
        (ds,) = await _datasets(sp, domain)
        assert (ds["derived"], ds["asset"]) == (False, None)
        assert ds["source"] == f"manuel:{domain}/{ds['name']}"
        assert {f["name"] for f in ds["fields"]} >= {"id", "numero"}


async def test_sans_corps_le_dataset_reste_derive(sp: ApiSpace) -> None:
    r = await sp.client.delete(f"{sp.base}/sources/app")
    assert r.status_code == 204, r.text
    (ds,) = await _datasets(sp, "ventes")
    assert ds["derived"] and ds["asset"] == {"source": "app", "path": "order.schema.yaml"}


async def test_asset_inconnu_refuse_rien_n_est_supprime(sp: ApiSpace) -> None:
    r = await sp.client.request(
        "DELETE", f"{sp.base}/sources/app", json={"convert_assets": ["autre.schema.yaml"]}
    )
    assert (r.status_code, r.json()["error"]) == (404, "asset_not_retained")
    assert r.json()["error_args"] == {"path": "autre.schema.yaml"}
    assert [s["slug"] for s in (await sp.client.get(f"{sp.base}/sources")).json()["sources"]] == [
        "app"
    ]
    (ds,) = await _datasets(sp, "ventes")
    assert ds["derived"]


async def test_conversion_sans_droit_de_modifier_les_datasets_refusee(
    app: FastAPI, sp: ApiSpace
) -> None:
    """Supprimer une source ne demande que `sources:declare` ; convertir modifie des
    domaines et demande le droit de modifier les datasets, contrôlé au serveur."""
    caps = ["spaces:read", "sources:read", "sources:declare", "curation:read"]
    await _team_member(app, "ada@example.org", await _profile(app, caps, {}))
    async with _as(app, "ada@example.org") as ada:
        r = await ada.request(
            "DELETE",
            f"{sp.base}/sources/app",
            json={"convert_assets": ["order.schema.yaml"]},
        )
        # Aucun réglage par type dans son profil : le repli `curation:write` manque,
        # d'où le refus général (comme les autres écritures de dataset).
        assert (r.status_code, r.json()["error"]) == (403, "forbidden")
        # Le même geste sans conversion lui reste permis.
        r = await ada.delete(f"{sp.base}/sources/app")
        assert r.status_code == 204, r.text


async def test_annuler_la_source_seule_puis_tout_le_brouillon(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    """Critère « abandon du brouillon » : la conversion écrit les fichiers du domaine,
    entrées du brouillon distinctes de celles de la source. Annuler tout le brouillon
    rend la source et le dataset dérivé ; annuler la seule source (`sources/app/`) rend
    la source, mais le dataset reste manuel."""
    sp = await make_api_space(client, app, tmp_path)
    domain_root = tmp_path / "domaine-publie"
    write_domain(
        domain_root,
        Domain(
            name="ventes",
            datasets=[
                Dataset(
                    "Order",
                    "raw:app/order.schema.yaml",
                    False,
                    True,
                    AssetRef("app", "order.schema.yaml"),
                    fields=[DomainField("id", "id", property="id")],
                )
            ],
        ),
    )
    files: dict[str, str | None] = dict(_files())
    files["sources/app/assets/order.schema.yaml"] = files["sources/app/raw/order.schema.yaml"]
    for path in domain_root.rglob("*"):
        if path.is_file():
            files[str(path.relative_to(domain_root))] = path.read_text(encoding="utf-8")
    await forge_collect(sp.app, sp, files)

    r = await sp.client.request(
        "DELETE", f"{sp.base}/sources/app", json={"convert_assets": ["order.schema.yaml"]}
    )
    assert r.status_code == 204, r.text
    (ds,) = await _datasets(sp, "ventes")
    assert not ds["derived"]

    r = await sp.client.post(f"{sp.base}/draft/revert", json={"prefixes": ["sources/app/"]})
    assert r.status_code == 200, r.text
    assert [s["slug"] for s in (await sp.client.get(f"{sp.base}/sources")).json()["sources"]] == [
        "app"
    ]
    (ds,) = await _datasets(sp, "ventes")
    assert not ds["derived"]

    r = await sp.client.post(f"{sp.base}/draft/revert", json={"all": True})
    assert r.status_code == 200, r.text
    (ds,) = await _datasets(sp, "ventes")
    assert ds["derived"] and ds["asset"] == {"source": "app", "path": "order.schema.yaml"}
