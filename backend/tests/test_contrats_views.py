"""Vues d'une version de contrat (ticket docflow 9cfc2116, epic e2ce2a30).

Gael, 15/12/2026 : deux fichiers OpenAPI décrivent la même API, l'un exposé en direct,
l'autre vu derrière une passerelle ; « on va ajouter la notion de vue dans les versions du
contrat ». Exemples inventés : une librairie en ligne, la vue « Passerelle ».
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.contrats.format import (
    Contract,
    ContractDocument,
    ContractError,
    contract_path,
    deposit_version,
    dump_contract,
    expose_version,
    parse_contract,
    read_contract,
    save_contract,
    set_version_view,
    suggest_exposed_name,
)
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.contrats.rules import ContractSourceRule
from ossie_studio.contrats.views import VIEWS_PATH, add_view, read_views, remove_view, rename_view
from ossie_studio.mcp_surface.contrat_documents import _kept_views
from ossie_studio.sources.explorer import clear_caches
from tests.conftest import create_plain_user, login
from tests.raw_helpers import raw_copies, source_manifest, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

_PASSWORD = "mot-de-passe-de-test-assez-long"
_DIRECT = "api/commandes.yaml"
_GATEWAY = "passerelle/commandes.yaml"
_SPEC = "openapi: 3.0.3\ninfo:\n  title: Commandes\n  version: '1.0'\npaths: {}\n"
_OTHER = "openapi: 3.0.3\ninfo:\n  title: Commandes bis\n  version: '1.0'\npaths: {}\n"


def _raw_files() -> dict[str, str]:
    return raw_copies(
        {
            _DIRECT: ("openapi", _SPEC),
            _GATEWAY: ("openapi", _SPEC),
            "bis/c.yaml": ("openapi", _OTHER),
        },
        versions={_DIRECT: "1.0", _GATEWAY: "1.0", "bis/c.yaml": "1.0"},
    )


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "espace"
    for rel, content in source_manifest("librairie").items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")
    return root


def _contract() -> Contract:
    return Contract("CTR-COMMANDES", "Commandes", "openapi", domain="ventes")


def _raw() -> RawContracts:
    return RawContracts.from_files({"librairie": _raw_files()})


# --- Catalogue ---------------------------------------------------------------------------


def test_catalogue_ajouter_renommer_retirer(tmp_path: Path) -> None:
    root = _root(tmp_path)
    created = add_view(root, "openapi", "  Passerelle ")
    assert (created.key, created.label) == ("passerelle", "Passerelle")
    # Même nom pour un autre format : une autre vue.
    add_view(root, "graphql", "Passerelle")
    with pytest.raises(ContractError) as taken:
        add_view(root, "openapi", "passerelle")
    assert taken.value.code == "contract_view_duplicate"
    with pytest.raises(ContractError) as unknown:
        add_view(root, "soap", "Passerelle")
    assert unknown.value.code == "contract_format_unknown"
    # Renommer garde la clé, que portent les versions.
    assert rename_view(root, "openapi", "passerelle", "Passerelle publique").key == "passerelle"
    remove_view(root, "graphql", "passerelle")
    assert [(v.format, v.key, v.label) for v in read_views(root)] == [
        ("openapi", "passerelle", "Passerelle publique")
    ]
    assert (root / VIEWS_PATH).is_file()


# --- Versions ----------------------------------------------------------------------------


def test_sans_vue_le_manifeste_ne_change_pas() -> None:
    text = (
        "cle: CTR-COMMANDES\nnom: Commandes\nformat: openapi\nversions:\n"
        "- version: '1.0'\n  source: librairie\n  chemin: api/commandes.yaml\n"
    )
    contract = parse_contract(text)
    assert dump_contract(contract) == text
    assert "vue" not in contract.versions[0].mapping()


def test_meme_nom_deux_vues_coexistent(tmp_path: Path) -> None:
    root = _root(tmp_path)
    raw = _raw()
    add_view(root, "openapi", "Passerelle")
    first = expose_version(root, raw, _contract(), "1.0", "librairie", _DIRECT)
    # « 1.0 » est pris sans vue, libre avec la vue choisie.
    assert suggest_exposed_name(root, raw, first, "librairie", _GATEWAY) != "1.0"
    assert suggest_exposed_name(root, raw, first, "librairie", _GATEWAY, "passerelle") == "1.0"
    both = expose_version(root, raw, first, "1.0", "librairie", _GATEWAY, "passerelle")
    assert [(v.name, v.view, v.ref) for v in both.versions] == [
        ("1.0", "", "1.0"),
        ("1.0", "passerelle", "1.0@passerelle"),
    ]
    assert both.version("1.0@passerelle") is not None
    # Une troisième fois « 1.0 » avec la même vue : refusé, en nommant la version.
    with pytest.raises(ContractError) as taken:
        expose_version(root, raw, both, "1.0", "librairie", "bis/c.yaml", "passerelle")
    assert (taken.value.code, taken.value.detail) == ("contract_version_taken", "1.0 (passerelle)")


def test_vue_inconnue_ou_d_un_autre_format_refusee(tmp_path: Path) -> None:
    root = _root(tmp_path)
    add_view(root, "graphql", "Passerelle")
    with pytest.raises(ContractError) as refused:
        expose_version(root, _raw(), _contract(), "1.0", "librairie", _DIRECT, "passerelle")
    assert refused.value.code == "contract_version_view_unknown"
    assert read_contract(root, "CTR-COMMANDES") is None


def test_fichiers_deposes_sans_ambiguite(tmp_path: Path) -> None:
    root = _root(tmp_path)
    add_view(root, "openapi", "Passerelle")
    assert save_contract(root, _contract(), create=True) == []
    deposit_version(root, "CTR-COMMANDES", "1.0", "a.yaml", _SPEC.encode())
    deposit_version(root, "CTR-COMMANDES", "1.0@passerelle", "b.yaml", _OTHER.encode())
    contract = read_contract(root, "CTR-COMMANDES")
    assert contract is not None
    direct, gateway = contract.versions
    assert contract_path(contract, direct.file) == "contrats/ventes.ctr-commandes.1.0.version.yaml"
    assert (
        contract_path(contract, gateway.file)
        == "contrats/ventes.ctr-commandes.1.0@passerelle.version.yaml"
    )
    assert (root / contract_path(contract, gateway.file)).read_text() == _OTHER
    assert (root / contract_path(contract, direct.file)).read_text() == _SPEC


def test_corriger_la_vue_renomme_et_suit(tmp_path: Path) -> None:
    root = _root(tmp_path)
    add_view(root, "openapi", "Passerelle")
    assert save_contract(root, _contract(), create=True) == []
    deposit_version(root, "CTR-COMMANDES", "1.0", "a.yaml", _SPEC.encode())
    contract = read_contract(root, "CTR-COMMANDES")
    assert contract is not None
    (root / "contrats/ventes.ctr-commandes.notes.document.md").write_text("", encoding="utf-8")
    documented = ContractDocument("notes", "Notes", version="1.0")
    assert save_contract(root, replace(contract, documents=(documented,)), create=False) == []
    moved = set_version_view(root, "CTR-COMMANDES", "1.0", "passerelle")
    [version] = moved.versions
    assert (version.ref, moved.documents[0].version) == ("1.0@passerelle", "1.0@passerelle")
    assert (root / contract_path(moved, version.file)).read_text() == _SPEC
    assert not (root / "contrats/ventes.ctr-commandes.1.0.version.yaml").exists()
    # Retirer la vue la ramène au nom seul.
    back = set_version_view(root, "CTR-COMMANDES", "1.0@passerelle", "")
    assert [v.ref for v in back.versions] == ["1.0"]
    with pytest.raises(ContractError) as unknown:
        set_version_view(root, "CTR-COMMANDES", "1.0", "inconnue")
    assert unknown.value.code == "contract_version_view_unknown"


def test_vue_retiree_bloque_la_publication(tmp_path: Path) -> None:
    root = _root(tmp_path)
    add_view(root, "openapi", "Passerelle")
    expose_version(root, _raw(), _contract(), "1.0", "librairie", _GATEWAY, "passerelle")
    assert ContractSourceRule().check(root) == []
    remove_view(root, "openapi", "passerelle")
    [finding] = ContractSourceRule().check(root)
    assert (finding.level, finding.message_code) == ("error", "contract_version_view_unknown")
    assert finding.args == {"contract": "CTR-COMMANDES", "version": "1.0", "view": "passerelle"}


def test_mcp_garde_la_vue_non_transmise() -> None:
    before = parse_contract(
        "cle: CTR-COMMANDES\nnom: Commandes\nformat: openapi\nversions:\n"
        "- version: '1.0'\n  source: librairie\n  chemin: api/commandes.yaml\n"
        "- version: '2.0'\n  vue: passerelle\n  source: librairie\n  chemin: passerelle/c.yaml\n"
    )
    rewritten = parse_contract(
        "cle: CTR-COMMANDES\nnom: Commandes bis\nformat: openapi\nversions:\n"
        "- version: '1.0'\n  source: librairie\n  chemin: api/commandes.yaml\n"
        "- version: '2.0'\n  source: librairie\n  chemin: passerelle/c.yaml\n"
    )
    kept = _kept_views(rewritten, before)
    assert [v.ref for v in kept.versions] == ["1.0", "2.0@passerelle"]


# --- API ---------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, dict(source_manifest("librairie")))
    await store_source_raw(app, space.space_id, "librairie", _raw_files())
    return space


@asynccontextmanager
async def _person(app: FastAPI, email: str, caps: list[str]) -> AsyncIterator[AsyncClient]:
    await create_plain_user(app, email, _PASSWORD)
    async with app.state.pool.acquire() as conn:
        profile_id = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"profil-{email}",
            caps,
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE email = $1", email, profile_id)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await login(client, email, _PASSWORD)
        yield client


async def _blocking(space: ApiSpace) -> list[tuple[str, dict[str, object]]]:
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    return [
        (e["message_code"], e["args"])
        for e in log["entries"]
        if e["rule"] == "contract_sources" and e["blocking"]
    ]


async def test_reglages_reserves_aux_administrateurs(app: FastAPI, space: ApiSpace) -> None:
    url = f"{space.base}/contrats-vues"
    created = await space.client.post(url, json={"format": "openapi", "label": "Passerelle"})
    assert created.status_code == 201, created.text
    assert created.json()["views"] == [
        {"key": "passerelle", "label": "Passerelle", "format": "openapi", "uses": []}
    ]
    caps = ["spaces:read", "contrats:read", "contrats:write", "settings:read", "settings:write"]
    async with _person(app, "redacteur@example.org", caps) as writer:
        assert (await writer.get(url)).status_code == 403
        refused = await writer.post(url, json={"format": "openapi", "label": "Autre"})
        assert refused.status_code == 403
        assert (await writer.delete(f"{url}/openapi/passerelle")).status_code == 403


async def test_exposer_corriger_retirer(space: ApiSpace) -> None:
    views = f"{space.base}/contrats-vues"
    base = f"{space.base}/contrats"
    await space.client.post(views, json={"format": "openapi", "label": "Passerelle"})
    direct = await space.client.post(
        f"{base}/exposer",
        json={"key": "CTR-COMMANDES", "name": "Commandes", "create": True, "domain": "ventes",
              "version": "1.0", "source": "librairie", "path": _DIRECT},
    )  # fmt: skip
    assert direct.status_code == 201, direct.text
    proposed = await space.client.get(
        f"{base}/exposer/nom-propose",
        params={"source": "librairie", "path": _GATEWAY, "key": "CTR-COMMANDES",
                "view": "passerelle"},
    )  # fmt: skip
    assert proposed.json()["name"] == "1.0"
    assert [v["key"] for v in proposed.json()["views"]] == ["passerelle"]
    gateway = await space.client.post(
        f"{base}/exposer",
        json={"key": "CTR-COMMANDES", "version": "1.0", "source": "librairie",
              "path": _GATEWAY, "view": "passerelle"},
    )  # fmt: skip
    assert gateway.status_code == 201, gateway.text
    shown = [
        (v["name"], v["version"], v["view"], v["view_label"]) for v in gateway.json()["versions"]
    ]
    assert shown == [
        ("1.0", "1.0", "", ""),
        ("1.0@passerelle", "1.0", "passerelle", "Passerelle"),
    ]
    # La vignette : la dernière version lisible, et ce qui l'ouvre (vue comprise).
    [item] = (await space.client.get(base)).json()["contracts"]
    assert (item["latest_version"], item["latest_version_ref"]) == (
        "1.0 (passerelle)",
        "1.0@passerelle",
    )
    third = await space.client.post(
        f"{base}/exposer",
        json={"key": "CTR-COMMANDES", "version": "1.0", "source": "librairie",
              "path": "bis/c.yaml", "view": "passerelle"},
    )  # fmt: skip
    assert third.status_code == 409
    assert third.json()["error"] == "contract_version_taken"

    # Corriger la vue dans l'édition, puis relire.
    changed = await space.client.put(
        f"{base}/CTR-COMMANDES/versions/1.0@passerelle/vue", json={"view": ""}
    )
    assert changed.status_code == 409  # « 1.0 » sans vue existe déjà
    await space.client.post(views, json={"format": "openapi", "label": "Interne"})
    changed = await space.client.put(
        f"{base}/CTR-COMMANDES/versions/1.0/vue", json={"view": "interne"}
    )
    assert changed.status_code == 200, changed.text
    reread = (await space.client.get(f"{base}/CTR-COMMANDES")).json()
    assert [v["name"] for v in reread["versions"]] == ["1.0@interne", "1.0@passerelle"]
    listed = (await space.client.get(views)).json()["views"]
    assert {v["key"]: [u["version"] for u in v["uses"]] for v in listed} == {
        "interne": ["1.0"],
        "passerelle": ["1.0"],
    }

    # Retirer la vue « Passerelle » : la publication est bloquée, contrat et version nommés.
    assert await _blocking(space) == []
    assert (await space.client.delete(f"{views}/openapi/passerelle")).status_code == 200
    [(code, args)] = await _blocking(space)
    assert code == "contract_version_view_unknown"
    assert args == {"contract": "CTR-COMMANDES", "version": "1.0", "view": "passerelle"}
