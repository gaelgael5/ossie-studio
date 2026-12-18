"""Associer des contrats (ticket docflow 551113b9, epic 041b09e0) : le contrat gardé reprend
les versions manquantes des absorbés, avec leur vue, tout ce qui les désignait est repointé,
puis ils sont supprimés. Exemples inventés : l'API d'une librairie en ligne, publiée en
direct et derrière une passerelle.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api.contrats_associate import compared_text
from ossie_studio.api.contrats_public import _shown
from ossie_studio.cartographie.object_links import read_links_file
from ossie_studio.contrats import associate as associate_module
from ossie_studio.contrats.associate import (
    ADDED,
    REPLACES,
    SAME,
    associate,
    plan_association,
)
from ossie_studio.contrats.column_metadata import Metadata, file_read_metadata
from ossie_studio.contrats.files import create_files_version, update_spec
from ossie_studio.contrats.files_model import Column, DataFile, FilesSpec, Party, Shape
from ossie_studio.contrats.format import (
    FORMAT_FILES,
    Contract,
    ContractError,
    read_contract,
    replacing_contract,
    save_contract,
)
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.sources.explorer import clear_caches
from tests.mcp_helpers import call_tool, person_agent
from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as
from tests.test_contrats_exposure_naming import _CARTS, _FIRST, _SECOND, _SHOP_MANIFEST

_V1 = """openapi: 3.0.3
info: {title: Librairie, version: '1.0'}
paths:
  /livres:
    get: {responses: {'200': {description: ok}}}
"""
_V1_AUTRE = _V1.replace("/livres:", "/auteurs:")
NOW = "2026-12-18T09:00:00Z"
_GATEWAY_FILE = "versions/v1@passerelle.yaml"

_CARTO = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
    "cartographie/objets/application/app-boutique.yaml": (
        "cle: APP-BOUTIQUE\ntype: application\nnom: Boutique\n"
    ),
    "cartographie/objets/application/app-stock.yaml": (
        "cle: APP-STOCK\ntype: application\nnom: Stock\n"
    ),
    "contrats/_reglages/vues.yaml": (
        "vues:\n- cle: passerelle\n  libelle: Passerelle\n  format: openapi\n"
    ),
}


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")


def _contract(key: str, versions: list[dict[str, str]], **extra: object) -> str:
    data: dict[str, object] = {"cle": key, "nom": key, "format": "openapi", **extra}
    if versions:
        data["versions"] = versions
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def _flow(key: str, links: list[dict[str, str]]) -> dict[str, str]:
    """Un flux et son annexe de liens (`cartographie/liens/flux/<clé>.yaml`)."""
    obj = (
        f"cle: {key}\ntype: flux\nnom: Flux {key}\n"
        "source: application/APP-BOUTIQUE\ncible: application/APP-STOCK\n"
    )
    annex = yaml.safe_dump({"version": 1, "contrats": links}, sort_keys=False)
    return {
        f"cartographie/objets/flux/{key.lower()}.yaml": obj,
        f"cartographie/liens/flux/{key.lower()}.yaml": annex,
    }


def _two(root: Path, b_content: str = _V1) -> None:
    """A (gardé, v1) et B (v1), dans le domaine « ventes »."""
    _write(
        root,
        {
            **_CARTO,
            "contrats/ventes.ctr-a.contrat.yaml": _contract(
                "CTR-A", [{"version": "v1", "fichier": "versions/v1.yaml"}], tags=["public"]
            ),
            "contrats/ventes.ctr-a.v1.version.yaml": _V1,
            "contrats/ventes.ctr-b.contrat.yaml": _contract(
                "CTR-B", [{"version": "v1", "fichier": "versions/v1.yaml"}], tags=["interne"]
            ),
            "contrats/ventes.ctr-b.v1.version.yaml": b_content,
        },
    )


# --- Les versions ----------------------------------------------------------------------------


def test_version_reprise_sous_une_vue_flux_repointe(tmp_path: Path) -> None:
    """Critère 1 : A (v1) + B (v1, vue passerelle) → A a v1 et v1@passerelle, B n'existe
    plus, le flux relié à B est relié à A, A déclare remplacer B (lien public)."""
    _two(tmp_path)
    _write(tmp_path, _flow("REL-STOCK", [{"contrat": "CTR-B", "operation": "GET /livres"}]))
    views = {("CTR-B", "v1"): "passerelle"}
    plan = plan_association(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"], views)
    assert [(s.kind, s.item, s.target, s.action) for s in plan.steps] == [
        ("version", "v1", "v1@passerelle", ADDED)
    ]
    assert [(o.ref, o.contracts) for o in plan.objects] == [("flux/REL-STOCK", ("CTR-B",))]

    done = associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"], views)
    kept = read_contract(tmp_path, "CTR-A")
    assert kept is not None
    assert [v.ref for v in kept.versions] == ["v1", "v1@passerelle"]
    copied = tmp_path / "contrats/ventes.ctr-a.v1@passerelle.version.yaml"
    assert copied.read_text(encoding="utf-8") == _V1
    assert read_contract(tmp_path, "CTR-B") is None
    assert not list((tmp_path / "contrats").glob("ventes.ctr-b.*"))
    assert read_links_file(tmp_path, "flux", "REL-STOCK").contracts == (
        {"contrat": "CTR-A", "operation": "GET /livres"},
    )
    assert done.links == ["cartographie/liens/flux/rel-stock.yaml"]
    # Tags réunis (Gael, 18/12), clé absorbée notée pour les liens publics.
    assert kept.tags == ("public", "interne")
    assert kept.replaces == ("CTR-B",)
    assert replacing_contract(tmp_path, "ctr-b") == kept


def test_meme_version_meme_contenu_rien_a_confirmer(tmp_path: Path) -> None:
    """Critère 2 : v1 des deux côtés, contenus identiques : ignorée, B supprimé."""
    _two(tmp_path)
    plan = plan_association(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    assert [(s.action, s.against) for s in plan.steps] == [(SAME, "CTR-A")]
    assert plan.replaced == 0
    associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    kept = read_contract(tmp_path, "CTR-A")
    assert kept is not None and [v.ref for v in kept.versions] == ["v1"]
    assert read_contract(tmp_path, "CTR-B") is None


def test_meme_version_contenu_different_demande_la_case(tmp_path: Path) -> None:
    """Critère 3 : contenus différents → ⚠, refus sans la case ; après, v1 de A = celle de B."""
    _two(tmp_path, _V1_AUTRE)
    plan = plan_association(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    assert [s.action for s in plan.steps] == [REPLACES]
    with pytest.raises(ContractError) as refused:
        associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    assert (refused.value.code, refused.value.detail) == ("contract_associate_unconfirmed", "1")
    assert read_contract(tmp_path, "CTR-B") is not None
    associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"], confirmed=True)
    kept_file = tmp_path / "contrats/ventes.ctr-a.v1.version.yaml"
    assert kept_file.read_text(encoding="utf-8") == _V1_AUTRE


def test_version_marquee_depuis_raw_reprise_comme_pointeur(tmp_path: Path) -> None:
    """Critère 4 : une version de B marquée depuis raw reste un pointeur, pas une copie ; deux
    pointeurs vers la même copie sont identiques sans lire leur contenu."""
    _write(
        tmp_path,
        {
            **_CARTO,
            **source_manifest("depot-librairie"),
            "contrats/ventes.ctr-a.contrat.yaml": _contract("CTR-A", []),
            "contrats/ventes.ctr-b.contrat.yaml": _contract(
                "CTR-B", [{"version": "v2", "source": "depot-librairie", "chemin": "api.yaml"}]
            ),
        },
    )
    raw = RawContracts.from_files({"depot-librairie": raw_copies({"api.yaml": ("openapi", _V1)})})
    associate(tmp_path, raw, "CTR-A", ["CTR-A", "CTR-B"])
    kept = read_contract(tmp_path, "CTR-A")
    assert kept is not None
    [version] = kept.versions
    assert (version.source, version.path, version.file) == ("depot-librairie", "api.yaml", "")
    assert not list((tmp_path / "contrats").glob("ventes.ctr-a.*.version.*"))


def test_chaque_version_rangee_par_ordre(tmp_path: Path) -> None:
    """Toutes les versions de l'absorbé, pas seulement la plus haute ; rangées entre celles
    du gardé sans déplacer les siennes."""
    _write(
        tmp_path,
        {
            **_CARTO,
            "contrats/ventes.ctr-a.contrat.yaml": _contract(
                "CTR-A", [{"version": "v2", "fichier": "versions/v2.yaml"}]
            ),
            "contrats/ventes.ctr-a.v2.version.yaml": _V1,
            "contrats/ventes.ctr-b.contrat.yaml": _contract(
                "CTR-B",
                [
                    {"version": "v1", "fichier": "versions/v1.yaml"},
                    {"version": "v3", "fichier": "versions/v3.yaml"},
                ],
            ),
            "contrats/ventes.ctr-b.v1.version.yaml": _V1,
            "contrats/ventes.ctr-b.v3.version.yaml": _V1_AUTRE,
        },
    )
    associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    kept = read_contract(tmp_path, "CTR-A")
    assert kept is not None and [v.ref for v in kept.versions] == ["v1", "v2", "v3"]


def test_deux_versions_sous_la_meme_reference_refusees(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            **_CARTO,
            "contrats/ventes.ctr-a.contrat.yaml": _contract("CTR-A", []),
            "contrats/ventes.ctr-b.contrat.yaml": _contract(
                "CTR-B",
                [
                    {"version": "v1", "fichier": "versions/v1.yaml"},
                    {
                        "version": "v1",
                        "vue": "passerelle",
                        "fichier": "versions/v1@passerelle.yaml",
                    },
                ],
            ),
            "contrats/ventes.ctr-b.v1.version.yaml": _V1,
            "contrats/ventes.ctr-b.v1@passerelle.version.yaml": _V1,
        },
    )
    with pytest.raises(ContractError) as refused:
        plan_association(
            tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"], {("CTR-B", "v1"): "passerelle"}
        )
    assert refused.value.code == "contract_associate_view_collision"
    with pytest.raises(ContractError) as unknown:
        plan_association(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"], {("CTR-B", "v1"): "nulle"})
    assert unknown.value.code == "contract_version_view_unknown"


def test_formats_differents_refuses(tmp_path: Path) -> None:
    _two(tmp_path)
    _write(tmp_path, {"contrats/ventes.ctr-c.contrat.yaml": "cle: CTR-C\nnom: C\nformat: wsdl\n"})
    with pytest.raises(ContractError) as refused:
        plan_association(tmp_path, None, "CTR-A", ["CTR-A", "CTR-C"])
    assert refused.value.code == "contract_associate_formats"


# --- Documents, schémas, métadonnées ---------------------------------------------------------


def test_documents_et_schemas_repris_collision_meme_regle(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            **_CARTO,
            "contrats/ventes.ctr-a.contrat.yaml": _contract(
                "CTR-A",
                [{"version": "v1", "fichier": "versions/v1.yaml"}],
                documents=[{"cle": "guide", "sujet": "Guide"}],
            ),
            "contrats/ventes.ctr-a.v1.version.yaml": _V1,
            "contrats/ventes.ctr-a.guide.document.md": "# Guide A\n",
            "contrats/ventes.ctr-b.contrat.yaml": _contract(
                "CTR-B",
                [{"version": "v1", "vue": "passerelle", "fichier": "versions/v1@passerelle.yaml"}],
                documents=[
                    {"cle": "guide", "sujet": "Guide"},
                    {"cle": "migration", "sujet": "Migration", "version": "v1@passerelle"},
                ],
                schemas=[
                    {
                        "cle": "livre-cree",
                        "nom": "Livre créé",
                        "operation": "GET /livres",
                        "format": "json-schema",
                        "versions": [{"version": "1.0", "fichier": "schemas/livre-cree/1.0.json"}],
                    }
                ],
            ),
            "contrats/ventes.ctr-b.v1@passerelle.version.yaml": _V1,
            "contrats/ventes.ctr-b.guide.document.md": "# Guide B\n",
            "contrats/ventes.ctr-b.migration.document.md": "# Migration\n",
            "contrats/ventes.ctr-b.livre-cree.1.0.schema.json": '{"type": "object"}',
        },
    )
    # La version de B change de vue : le document qui la désignait suit.
    views = {("CTR-B", "v1@passerelle"): ""}
    plan = plan_association(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"], views)
    assert [(s.kind, s.item, s.action) for s in plan.steps] == [
        ("version", "v1@passerelle", SAME),
        ("document", "guide", REPLACES),
        ("document", "migration", ADDED),
        ("schema", "livre-cree", ADDED),
    ]
    associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"], views, confirmed=True)
    kept = read_contract(tmp_path, "CTR-A")
    assert kept is not None
    assert [(d.key, d.version) for d in kept.documents] == [("guide", ""), ("migration", "v1")]
    root = tmp_path / "contrats"
    assert (root / "ventes.ctr-a.guide.document.md").read_text(encoding="utf-8") == "# Guide B\n"
    assert (root / "ventes.ctr-a.migration.document.md").is_file()
    assert [s.key for s in kept.schemas] == ["livre-cree"]
    assert (root / "ventes.ctr-a.livre-cree.1.0.schema.json").read_text() == '{"type": "object"}'


def test_metadonnees_des_colonnes_suivent_les_versions(tmp_path: Path) -> None:
    _write(tmp_path, _CARTO)
    books = DataFile(
        key="livres",
        name="LIVRES",
        emitters=("editeur",),
        shape=Shape(separator=";", encoding="utf-8"),
        columns=(Column("Isbn"), Column("Titre")),
    )
    spec = FilesSpec(parties=(Party("editeur", "Éditeur"),), files=(books,))
    stock = Metadata("reference", "objet", "application/APP-STOCK")
    for key in ("CTR-A", "CTR-B"):
        contract = Contract(key=key, name=key, format=FORMAT_FILES, domain="ventes")
        assert save_contract(tmp_path, contract, create=True) == []
    create_files_version(tmp_path, "CTR-B", "v1", now=NOW)
    update_spec(
        tmp_path, "CTR-B", "v1", lambda _spec: spec, now=NOW,
        metadata=lambda m: m.put("v1", "livres", "Titre", (stock,)),
    )  # fmt: skip
    written = (tmp_path / "contrats/ventes.ctr-b.v1.fichiers.yaml").read_text()

    associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    kept = read_contract(tmp_path, "CTR-A")
    assert kept is not None and [v.content for v in kept.versions] == ["fichiers/v1.yaml"]
    assert (tmp_path / "contrats/ventes.ctr-a.v1.fichiers.yaml").read_text() == written
    entries = file_read_metadata(tmp_path, kept).of_version("v1")
    assert [(e.file, e.column, e.items) for e in entries] == [("livres", "Titre", (stock,))]
    assert not (tmp_path / "contrats/ventes.ctr-b.metadonnees.yaml").exists()


# --- Les liens -------------------------------------------------------------------------------


def test_flux_qui_citait_les_deux_un_seul_lien(tmp_path: Path) -> None:
    """Point 5 : un flux qui désignait le gardé et un absorbé n'a plus qu'un lien par
    opération (opérations réunies)."""
    _two(tmp_path)
    links = [
        {"contrat": "CTR-A", "operation": "GET /livres"},
        {"contrat": "CTR-B", "operation": "GET /livres"},
        {"contrat": "CTR-B", "operation": "POST /livres"},
    ]
    _write(tmp_path, _flow("REL-STOCK", links))
    plan = plan_association(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    assert plan.objects[0].cites_kept is True
    associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    assert read_links_file(tmp_path, "flux", "REL-STOCK").contracts == (
        {"contrat": "CTR-A", "operation": "GET /livres"},
        {"contrat": "CTR-A", "operation": "POST /livres"},
    )


def test_ancienne_place_des_contrats_migree_puis_repointee(tmp_path: Path) -> None:
    """Point 2 : `proprietes.contrats` d'un flux pas encore migré."""
    _two(tmp_path)
    _write(
        tmp_path,
        {
            "cartographie/objets/flux/rel-ancien.yaml": (
                "cle: REL-ANCIEN\ntype: flux\nnom: Ancien\n"
                "source: application/APP-BOUTIQUE\ncible: application/APP-STOCK\n"
                "proprietes:\n  contrats:\n  - contrat: CTR-B\n"
            )
        },
    )
    plan = plan_association(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    assert [o.ref for o in plan.objects] == ["flux/REL-ANCIEN"]
    associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    assert read_links_file(tmp_path, "flux", "REL-ANCIEN").contracts == ({"contrat": "CTR-A"},)
    text = (tmp_path / "cartographie/objets/flux/rel-ancien.yaml").read_text()
    assert "CTR-B" not in text


def test_annexe_illisible_qui_cite_un_absorbe_refuse(tmp_path: Path) -> None:
    _two(tmp_path)
    _write(tmp_path, {"cartographie/liens/flux/rel-casse.yaml": "contrats: CTR-B\n"})
    with pytest.raises(ContractError) as refused:
        associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    assert refused.value.code == "contract_associate_link_unreadable"


def test_remplacements_repris_en_chaine(tmp_path: Path) -> None:
    _two(tmp_path)
    b = tmp_path / "contrats/ventes.ctr-b.contrat.yaml"
    b.write_text(b.read_text() + "remplace:\n- CTR-ANCIEN\n", encoding="utf-8")
    associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    kept = read_contract(tmp_path, "CTR-A")
    assert kept is not None and kept.replaces == ("CTR-B", "CTR-ANCIEN")
    assert replacing_contract(tmp_path, "CTR-ANCIEN") == kept
    assert replacing_contract(tmp_path, "CTR-INCONNU") is None


# --- Par l'API -------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def _create(space: ApiSpace, key: str, fmt: str = "openapi", content: str = "") -> None:
    url = f"{space.base}/contrats"
    created = await space.client.post(
        url, json={"key": key, "name": key, "format": fmt, "domain": "ventes"}
    )
    assert created.status_code == 201, created.text
    if content:
        deposited = await space.client.put(
            f"{url}/{key}/versions/v1", json={"filename": "c.yaml", "content": content}
        )
        assert deposited.status_code == 200, deposited.text


async def test_route_plan_puis_association(app: FastAPI, space: ApiSpace) -> None:
    await _create(space, "CTR-A", content=_V1)
    await _create(space, "CTR-B", content=_V1_AUTRE)
    # Un lien public actif de B, rangé en base : le plan le montre, rien n'y est modifié.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO contract_public_links (space_id, contract_key, secret_hash,"
            " secret_encrypted) VALUES ($1, 'CTR-B', $2, $2)",
            uuid.UUID(space.space_id),
            b"empreinte-de-test",
        )
    body = {"kept": "CTR-A", "keys": ["CTR-A", "CTR-B"]}
    plan = await space.client.post(f"{space.base}/contrats/associer/plan", json=body)
    assert plan.status_code == 200, plan.text
    data = plan.json()
    assert data["replaced"] == 1
    assert [s["action"] for s in data["steps"]] == ["replaces"]
    assert (data["public_links"], data["naming"], data["replaces"]) == (["CTR-B"], [], ["CTR-B"])

    diff = await space.client.get(
        f"{space.base}/contrats/associer/difference",
        params={
            "genre": "version",
            "contrat": "CTR-B",
            "element": "v1",
            "contre": "CTR-A",
            "cible": "v1",
        },
    )
    assert diff.status_code == 200, diff.text
    assert (diff.json()["current"], diff.json()["incoming"]) == (_V1, _V1_AUTRE)

    refused = await space.client.post(f"{space.base}/contrats/associer", json=body)
    assert (refused.status_code, refused.json()["error"]) == (422, "contract_associate_unconfirmed")
    done = await space.client.post(
        f"{space.base}/contrats/associer", json={**body, "confirmed": True}
    )
    assert done.status_code == 200, done.text
    assert done.json()["deleted"] == ["CTR-B"]
    assert (await space.client.get(f"{space.base}/contrats/CTR-B")).status_code == 404


async def test_route_echec_au_milieu_rien_ecrit(
    space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 5 : une erreur après les premières écritures (simulée au repointage des
    liens) abandonne tout ; le brouillon reste tel qu'avant."""
    await _create(space, "CTR-A", content=_V1)
    await _create(space, "CTR-B", content=_V1_AUTRE)
    before = (await space.client.get(f"{space.base}/draft")).json()["objects"]

    def broken(*_args: object) -> list[str]:
        raise ContractError("contract_associate_link_unreadable", "cartographie/liens/x.yaml")

    monkeypatch.setattr(associate_module, "repoint_object_links", broken)
    body = {"kept": "CTR-A", "keys": ["CTR-A", "CTR-B"], "confirmed": True}
    failed = await space.client.post(f"{space.base}/contrats/associer", json=body)
    assert failed.json()["error"] == "contract_associate_link_unreadable"
    assert failed.json()["error_args"]["detail"] == "cartographie/liens/x.yaml"
    assert (await space.client.get(f"{space.base}/draft")).json()["objects"] == before
    assert (await space.client.get(f"{space.base}/contrats/CTR-B")).status_code == 200


async def test_route_refus_formats_et_droits(app: FastAPI, space: ApiSpace) -> None:
    await _create(space, "CTR-A", content=_V1)
    await _create(space, "CTR-SOAP", "wsdl")
    url = f"{space.base}/contrats/associer"
    mixed = await space.client.post(url, json={"kept": "CTR-A", "keys": ["CTR-A", "CTR-SOAP"]})
    assert (mixed.status_code, mixed.json()["error"]) == (422, "contract_associate_formats")
    reader = await _as(app, "lecteur@example.org", ["spaces:read", "contrats:read"])
    try:
        body = {"kept": "CTR-A", "keys": ["CTR-A", "CTR-SOAP"]}
        assert (await reader.post(url, json=body)).status_code == 403
        assert (await reader.post(f"{url}/plan", json=body)).status_code == 403
    finally:
        await reader.aclose()


async def test_outil_mcp_meme_calcul(app: FastAPI, space: ApiSpace) -> None:
    """Point 6 : les contrats s'écrivent par MCP, l'association aussi (même calcul, même
    refus) ; sans `contrats:write`, l'outil refuse. Les contrats sont publiés : l'agent agit
    pour une autre personne, dans son brouillon à elle."""
    versions = [{"version": "v1", "fichier": "versions/v1.yaml"}]
    forge_edit(
        space,
        {
            "contrats/ventes.ctr-a.contrat.yaml": _contract("CTR-A", versions),
            "contrats/ventes.ctr-a.v1.version.yaml": _V1,
            "contrats/ventes.ctr-b.contrat.yaml": _contract("CTR-B", versions),
            "contrats/ventes.ctr-b.v1.version.yaml": _V1_AUTRE,
        },
    )
    writer = ["spaces:read", "contrats:read", "contrats:write"]
    await person_agent(
        app, "agent-assoc", "redactrice@example.org", writer, ["associate_contracts"]
    )
    args = {"space": space.space_id, "kept": "CTR-A", "contrats": ["CTR-A", "CTR-B"]}
    plan = await call_tool(app, "agent-assoc", "associate_contracts", {**args, "plan_only": True})
    assert not plan.is_error, plan.content[0].text
    assert plan.structured_content["plan"]["replaced"] == 1
    refused = await call_tool(app, "agent-assoc", "associate_contracts", args)
    assert refused.is_error
    assert json.loads(refused.content[0].text)["error"] == "contract_associate_unconfirmed"
    done = await call_tool(
        app, "agent-assoc", "associate_contracts", {**args, "confirm_replacements": True}
    )
    assert not done.is_error, done.content[0].text
    assert done.structured_content["association"]["deleted"] == ["CTR-B"]

    reader = ["spaces:read", "contrats:read"]
    await person_agent(app, "agent-lecteur", "lecteur@example.org", reader, ["associate_contracts"])
    blind = await call_tool(
        app, "agent-lecteur", "associate_contracts", {**args, "plan_only": True}
    )
    assert blind.is_error


def test_page_publique_d_un_absorbe_sert_le_garde(tmp_path: Path) -> None:
    """Décision de Gael (18/12) : le lien public d'un absorbé, rangé en base sous sa clé, sert
    le contrat publié qui déclare la remplacer."""
    _two(tmp_path)
    associate(tmp_path, None, "CTR-A", ["CTR-A", "CTR-B"])
    shown = _shown(tmp_path, RawContracts(), "CTR-B", "")
    assert shown is not None and shown.contract.key == "CTR-A"
    assert _shown(tmp_path, RawContracts(), "CTR-INCONNU", "") is None


async def test_plan_avertit_d_une_regle_de_nommage_qui_calcule_un_absorbe(
    app: FastAPI, space: ApiSpace
) -> None:
    """Gael (18/12) : une règle de nommage qui calcule encore la clé d'un absorbé recréerait
    ce contrat à la prochaine exposition ; le fichier déjà repris ne compte pas."""
    clear_caches()
    forge_edit(space, {"sources/boutique/manifest.yaml": _SHOP_MANIFEST})
    files = {_FIRST: ("openapi", _CARTS), _SECOND: ("openapi", _CARTS)}
    await store_source_raw(app, space.space_id, "boutique", raw_copies(files))
    exposed = await space.client.post(
        f"{space.base}/contrats/exposer",
        json={
            "key": "PANIERS", "name": "Paniers", "create": True, "version": "v1",
            "source": "boutique", "path": _FIRST, "domain": "ventes",
        },
    )  # fmt: skip
    assert exposed.status_code == 201, exposed.text
    await _create(space, "CTR-A")
    body = {"kept": "CTR-A", "keys": ["CTR-A", "PANIERS"]}
    plan = await space.client.post(f"{space.base}/contrats/associer/plan", json=body)
    assert plan.status_code == 200, plan.text
    assert [(n["source"], n["path"], n["key"]) for n in plan.json()["naming"]] == [
        ("boutique", _SECOND, "PANIERS")
    ]


def test_la_difference_montre_le_json_en_yaml() -> None:
    """Un fichier JSON se compare en YAML, ordre des clés gardé (Gael, 18/12/2026) ; un
    YAML, ou un JSON illisible, reste tel quel."""
    json_text = '{"openapi": "3.0.0", "info": {"title": "Librairie", "version": "1"}}'
    assert compared_text("raw/librairie/api.json", json_text) == (
        "openapi: 3.0.0\ninfo:\n  title: Librairie\n  version: '1'\n"
    )
    assert compared_text("contrats/ventes.v1.yaml", "a: 1\n") == "a: 1\n"
    assert compared_text("raw/librairie/api.json", "{pas du json") == "{pas du json"
    assert compared_text("", None) is None
