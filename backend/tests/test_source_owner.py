"""Propriétaire d'une source (objet de la cartographie) et préremplissage du propriétaire à
l'exposition d'un contrat (ticket docflow 83d5fc46, epic 672f74a7).

Exemples inventés : une boutique en ligne (`boutique`, une source Git qui a collecté
`api/paniers.yaml`), dont le composant applicatif `application/APP-01` « Boutique en ligne »
est le propriétaire ; `application/APP-02` « Caisse » en est un autre ; `donnee/LIV-01`
« Livre » est d'un type qui n'est pas associable aux sources.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.contrats.format import ContractError
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.sources.explorer import clear_caches
from ossie_studio.sources.manifest import ManifestError, dump_manifest, parse_manifest
from ossie_studio.sources.source_error import SourceError
from ossie_studio.sources.source_owner import (
    check_source_owner,
    owner_for_existing_contract,
    owner_for_new_contract,
    valid_source_owner,
)
from tests.mcp_helpers import call_tool, person_agent
from tests.raw_helpers import raw_copies, store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_definitions import _as

AGENT = "agent-proprietaire"
_PATH = "api/paniers.yaml"
_CARTS = "openapi: 3.0.3\ninfo:\n  title: Paniers\n  version: 1.0.0\npaths: {}\n"
_APP_TYPE = "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
_CARTO = {
    "cartographie/types/application.schema.yaml": _APP_TYPE + "x-source-owner: true\n",
    "cartographie/objets/application/app-01.yaml": (
        "cle: APP-01\ntype: application\nnom: Boutique en ligne\n"
    ),
    "cartographie/objets/application/app-02.yaml": (
        "cle: APP-02\ntype: application\nnom: Caisse\n"
    ),
    "cartographie/types/donnee.schema.yaml": (
        "title: Donnée\nx-archimate: DataObject\ntype: object\n"
    ),
    "cartographie/objets/donnee/liv-01.yaml": "cle: LIV-01\ntype: donnee\nnom: Livre\n",
}
_GIT = """version: 2
slug: boutique
label: Boutique
type: git
connection: github
parameters: {repository: o/r, branch: main, parsers: [markdown]}
"""
_OWNED = _GIT + "owner: application/APP-01\n"
GIT_SOURCE: dict[str, Any] = {
    "slug": "librairie",
    "label": "Librairie",
    "type": "git",
    "connection": "github",
    "parameters": {"repository": "o/r", "branch": "main", "parsers": ["markdown"]},
}


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


# --- Manifeste et règles, sans serveur -------------------------------------------------------


def _root(tmp_path: Path, manifest: str = _OWNED) -> Path:
    for rel, text in {**_CARTO, "sources/boutique/manifest.yaml": manifest}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


def test_manifeste_porte_la_cle_et_l_omet_sans_proprietaire() -> None:
    owned = parse_manifest(_OWNED)
    assert owned.owner == "application/APP-01"
    assert yaml.safe_load(dump_manifest(owned))["owner"] == "application/APP-01"
    assert "owner" not in yaml.safe_load(dump_manifest(parse_manifest(_GIT)))
    assert parse_manifest(_GIT + "owner: ''\n").owner == ""
    with pytest.raises(ManifestError) as refused:
        parse_manifest(_GIT + "owner: [1]\n")
    assert refused.value.fields == ["owner_invalid"]


@pytest.mark.parametrize(
    ("owner", "code"),
    [
        ("application/APP-99", "contract_owner_unknown"),
        ("donnee/LIV-01", "contract_owner_type_not_allowed"),
        ("APP-01", "contract_owner_invalid"),
    ],
)
def test_choix_refuse_avec_les_codes_du_contrat(tmp_path: Path, owner: str, code: str) -> None:
    root = _root(tmp_path, _GIT)
    manifest = parse_manifest(_GIT + f"owner: {owner}\n")
    with pytest.raises(SourceError) as refused:
        check_source_owner(root, manifest, reads_cartographie=True)
    assert (refused.value.code, refused.value.status) == (code, 400)
    assert refused.value.args_dict == {"detail": owner}


def test_proprietaire_en_place_disparu_garde_sans_controle(tmp_path: Path) -> None:
    root = _root(tmp_path, _GIT + "owner: application/APP-77\n")
    kept = parse_manifest(_GIT + "owner: application/APP-77\n")
    check_source_owner(root, kept, reads_cartographie=True)
    check_source_owner(root, kept, reads_cartographie=False)
    assert valid_source_owner(root, "boutique") == ""


def test_sans_lire_la_cartographie_seulement_garder_ou_retirer(tmp_path: Path) -> None:
    root = _root(tmp_path)
    check_source_owner(root, parse_manifest(_OWNED), reads_cartographie=False)
    check_source_owner(root, parse_manifest(_GIT), reads_cartographie=False)
    other = parse_manifest(_GIT + "owner: application/APP-02\n")
    with pytest.raises(SourceError) as refused:
        check_source_owner(root, other, reads_cartographie=False)
    assert (refused.value.code, refused.value.status) == ("forbidden", 403)


def test_regles_de_l_exposition(tmp_path: Path) -> None:
    root = _root(tmp_path)
    assert valid_source_owner(root, "boutique") == "application/APP-01"
    # Nouveau contrat : la source par défaut, la valeur de la fenêtre sinon.
    assert owner_for_new_contract(root, "boutique", None, reads_cartographie=True) == (
        "application/APP-01"
    )
    assert owner_for_new_contract(root, "boutique", "", reads_cartographie=True) == ""
    assert (
        owner_for_new_contract(root, "boutique", "application/APP-02", reads_cartographie=True)
        == "application/APP-02"
    )
    assert (
        owner_for_new_contract(root, "boutique", "application/APP-01", reads_cartographie=False)
        == "application/APP-01"
    )
    with pytest.raises(ContractError) as refused:
        owner_for_new_contract(root, "boutique", "application/APP-02", reads_cartographie=False)
    assert refused.value.code == "forbidden"
    # Contrat existant : seulement s'il n'a pas de propriétaire.
    assert owner_for_existing_contract(root, "boutique", "") == "application/APP-01"
    assert owner_for_existing_contract(root, "boutique", "application/APP-02") == ""
    # Source absente, sans propriétaire, ou slug hors règle : rien.
    for source in ("absente", "../x", ""):
        assert valid_source_owner(root, source) == ""
    # Type décoché depuis : signalé, ni prérempli ni posé.
    (root / "cartographie/types/application.schema.yaml").write_text(_APP_TYPE)
    assert valid_source_owner(root, "boutique") == ""
    assert owner_for_existing_contract(root, "boutique", "") == ""


# --- Écran : déclarer, modifier, lister --------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, {**_CARTO, "sources/boutique/manifest.yaml": _OWNED})
    await store_source_raw(
        app,
        api_space.space_id,
        "boutique",
        raw_copies({_PATH: ("openapi", _CARTS)}, versions={_PATH: "1.0.0"}),
    )
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('proprio', $1, true) "
            "RETURNING id",
            ["expose_contract", "declare_source", "update_source"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def _listed(space: ApiSpace, client: AsyncClient | None = None) -> dict[str, Any]:
    response = await (client or space.client).get(f"{space.base}/sources")
    assert response.status_code == 200, response.text
    return {s["slug"]: s for s in response.json()["sources"]}


async def test_declarer_modifier_retirer_le_proprietaire(space: ApiSpace) -> None:
    refused = await space.client.post(
        f"{space.base}/sources", json={**GIT_SOURCE, "owner": "donnee/LIV-01"}
    )
    assert (refused.status_code, refused.json()["error"]) == (
        400,
        "contract_owner_type_not_allowed",
    )
    declared = await space.client.post(
        f"{space.base}/sources", json={**GIT_SOURCE, "owner": "application/APP-02"}
    )
    assert declared.status_code == 201, declared.text
    assert declared.json()["owner"] == "application/APP-02"
    url = f"{space.base}/sources/librairie"
    update = {k: GIT_SOURCE[k] for k in ("label", "connection", "parameters")}
    # Absent du corps : gardé.
    kept = await space.client.put(url, json=update)
    assert kept.json()["owner"] == "application/APP-02"
    listed = await _listed(space)
    assert (listed["librairie"]["owner"], listed["librairie"]["owner_problem"]) == (
        "application/APP-02",
        None,
    )
    # Vide : retiré du manifeste.
    removed = await space.client.put(url, json={**update, "owner": ""})
    assert removed.status_code == 200, removed.text
    assert removed.json()["owner"] is None
    assert (await _listed(space))["librairie"]["owner"] is None


async def test_proprietaire_disparu_signale_jamais_efface(space: ApiSpace) -> None:
    forge_edit(space, {"cartographie/objets/application/app-01.yaml": None})
    listed = await _listed(space)
    assert (listed["boutique"]["owner"], listed["boutique"]["owner_problem"]) == (
        "application/APP-01",
        "unknown",
    )
    # Modifier autre chose garde la référence telle quelle.
    update = {"label": "Boutique en ligne", "connection": "github"}
    update["parameters"] = {"repository": "o/r", "branch": "main", "parsers": ["markdown"]}
    kept = await space.client.put(f"{space.base}/sources/boutique", json=update)
    assert kept.status_code == 200, kept.text
    assert kept.json()["owner"] == "application/APP-01"
    forge_edit(
        space,
        {
            "cartographie/objets/application/app-01.yaml": _CARTO[
                "cartographie/objets/application/app-01.yaml"
            ],
            "cartographie/types/application.schema.yaml": _APP_TYPE,
        },
    )
    assert (await _listed(space))["boutique"]["owner_problem"] == "type_not_allowed"


# --- Écran : exposer -----------------------------------------------------------------------------


async def _proposal(space: ApiSpace, client: AsyncClient | None = None) -> Any:
    response = await (client or space.client).get(
        f"{space.base}/contrats/exposer/proposition", params={"source": "boutique", "path": _PATH}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _create(**extra: Any) -> dict[str, Any]:
    return {
        "key": "PANIERS", "name": "Paniers", "create": True, "version": "v1",
        "source": "boutique", "path": _PATH, "domain": "ventes", **extra,
    }  # fmt: skip


async def _contract(space: ApiSpace, key: str = "PANIERS") -> Any:
    return (await space.client.get(f"{space.base}/contrats/{key}")).json()


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ({}, "application/APP-01"),
        ({"owner": "application/APP-01"}, "application/APP-01"),
        ({"owner": ""}, None),
        ({"owner": "application/APP-02"}, "application/APP-02"),
    ],
)
async def test_nouveau_contrat_prend_le_proprietaire_de_la_fenetre(
    space: ApiSpace, given: dict[str, Any], expected: str | None
) -> None:
    assert (await _proposal(space))["source_owner"] == "application/APP-01"
    created = await space.client.post(f"{space.base}/contrats/exposer", json=_create(**given))
    assert created.status_code == 201, created.text
    assert (await _contract(space))["owner"] == expected


async def test_nouveau_contrat_proprietaire_non_associable_refuse(space: ApiSpace) -> None:
    refused = await space.client.post(
        f"{space.base}/contrats/exposer", json=_create(owner="donnee/LIV-01")
    )
    assert refused.json()["error"] == "contract_owner_type_not_allowed"
    # Rien n'est resté : le contrat n'a pas été créé.
    assert (await space.client.get(f"{space.base}/contrats/PANIERS")).status_code == 404


async def test_contrat_existant_prend_le_proprietaire_seulement_s_il_n_en_a_pas(
    space: ApiSpace,
) -> None:
    forge_edit(
        space,
        {
            "contrats/ventes.paniers.contrat.yaml": "cle: PANIERS\nnom: Paniers\nformat: openapi\n",
            "contrats/ventes.caisse.contrat.yaml": (
                "cle: CAISSE\nnom: Caisse\nformat: openapi\nproprietaire: application/APP-02\n"
            ),
        },
    )
    body = {"version": "v1", "source": "boutique", "path": _PATH}
    exposed = await space.client.post(
        f"{space.base}/contrats/exposer", json={**body, "key": "PANIERS"}
    )
    assert exposed.status_code == 201, exposed.text
    assert (await _contract(space))["owner"] == "application/APP-01"
    # Un contrat qui a un propriétaire le garde (on retire d'abord la version exposée).
    await space.client.delete(f"{space.base}/contrats/PANIERS/versions/v1")
    again = await space.client.post(
        f"{space.base}/contrats/exposer", json={**body, "key": "CAISSE"}
    )
    assert again.status_code == 201, again.text
    assert (await _contract(space, "CAISSE"))["owner"] == "application/APP-02"


async def test_source_sans_proprietaire_comportement_inchange(space: ApiSpace) -> None:
    forge_edit(space, {"sources/boutique/manifest.yaml": _GIT})
    assert (await _proposal(space))["source_owner"] == ""
    created = await space.client.post(f"{space.base}/contrats/exposer", json=_create())
    assert created.status_code == 201, created.text
    assert (await _contract(space))["owner"] is None


async def test_sans_lire_la_cartographie_le_proprietaire_de_la_source_est_pose(
    app: FastAPI, space: ApiSpace
) -> None:
    writer = await _as(
        app, "ana@example.org", ["spaces:read", "contrats:read", "contrats:write", "sources:read"]
    )
    try:
        assert (await _proposal(space, writer))["source_owner"] == "application/APP-01"
        # Ni la liste des sources ne signale, ni l'exposition ne laisse choisir un autre objet.
        assert (await _listed(space, writer))["boutique"]["owner_problem"] is None
        other = await writer.post(
            f"{space.base}/contrats/exposer", json=_create(owner="application/APP-02")
        )
        assert (other.status_code, other.json()["error"]) == (403, "forbidden")
        created = await writer.post(
            f"{space.base}/contrats/exposer", json=_create(owner="application/APP-01")
        )
        assert created.status_code == 201, created.text
        assert created.json()["owner"] == "application/APP-01"
    finally:
        await writer.aclose()


# --- Agent ----------------------------------------------------------------------------------


async def _tool(app: FastAPI, name: str, args: dict[str, Any]) -> tuple[bool, Any]:
    result = await call_tool(app, AGENT, name, args)
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def test_agent_ecrit_le_proprietaire_d_une_source(app: FastAPI, space: ApiSpace) -> None:
    base = {"space": space.space_id}
    error, declared = await _tool(
        app, "declare_source", {**base, **GIT_SOURCE, "owner": "application/APP-02"}
    )
    assert not error, declared
    assert declared["source"]["owner"] == "application/APP-02"
    update = {**base, "source": "librairie", "label": "Librairie", "connection": "github"}
    update["parameters"] = GIT_SOURCE["parameters"]
    error, kept = await _tool(app, "update_source", update)
    assert not error and kept["source"]["owner"] == "application/APP-02"
    error, refused = await _tool(app, "update_source", {**update, "owner": "donnee/LIV-01"})
    assert error and refused["error"] == "contract_owner_type_not_allowed"
    error, removed = await _tool(app, "update_source", {**update, "owner": ""})
    assert not error and removed["source"]["owner"] is None


async def test_agent_expose_avec_le_proprietaire_de_la_source(
    app: FastAPI, space: ApiSpace
) -> None:
    args = {"space": space.space_id, "source": "boutique", "path": _PATH, "version": "v1"}
    error, created = await _tool(
        app,
        "expose_contract",
        {**args, "contrat": "PANIERS", "name": "Paniers", "domain": "ventes"},
    )
    assert not error, created
    assert (created["contract"]["owner"], created["contract"]["owner_from_source"]) == (
        "application/APP-01",
        False,
    )
    # Contrat existant sans propriétaire : il prend celui de la source, et le dit.
    forge_edit(
        space,
        {"contrats/ventes.caisse.contrat.yaml": "cle: CAISSE\nnom: Caisse\nformat: openapi\n"},
    )
    await space.client.delete(f"{space.base}/contrats/PANIERS/versions/v1")
    error, existing = await _tool(app, "expose_contract", {**args, "contrat": "CAISSE"})
    assert not error, existing
    assert (existing["contract"]["owner"], existing["contract"]["owner_from_source"]) == (
        "application/APP-01",
        True,
    )


async def test_agent_sans_lire_la_cartographie_seulement_garder_ou_retirer(
    app: FastAPI, space: ApiSpace
) -> None:
    """Ticket 518727da porté au MCP (Gael, 17/12/2026) : declare_source, update_source et
    expose_contract, pour une personne sans `cartographie:read`, refusent tout autre
    propriétaire par `forbidden`, le même que l'objet existe ou non ; garder celui en place,
    le retirer, ou (exposition) prendre celui de la source restent permis."""
    blind = "agent-sans-cartographie"
    await person_agent(
        app, blind, "ana@example.org",
        ["spaces:read", "sources:read", "sources:declare", "contrats:read", "contrats:write"],
        ["declare_source", "update_source", "expose_contract"],
    )  # fmt: skip
    # La connexion de l'administrateur, partagée : sinon declare_source la refuse avant de
    # regarder le propriétaire (`connection_invalid`).
    async with app.state.pool.acquire() as conn:
        await conn.execute("UPDATE connections SET shared = true WHERE slug = 'github'")

    async def as_blind(tool: str, args: dict[str, Any]) -> tuple[bool, Any]:
        result = await call_tool(app, blind, tool, {"space": space.space_id, **args})
        if result.is_error:
            return True, json.loads(result.content[0].text)
        return False, result.structured_content

    update = {"source": "boutique", "label": "Boutique", "connection": "github"}
    update["parameters"] = {"repository": "o/r", "branch": "main", "parsers": ["markdown"]}
    expose = {"source": "boutique", "path": _PATH, "version": "v1"}
    expose |= {"contrat": "PANIERS", "name": "Paniers", "domain": "ventes"}
    for owner in ("application/APP-02", "application/APP-99", "donnee/LIV-01", "APP-02"):
        error, body = await as_blind("declare_source", {**GIT_SOURCE, "owner": owner})
        assert error and body["error"] == "forbidden", (owner, body)
        error, body = await as_blind("update_source", {**update, "owner": owner})
        assert error and body["error"] == "forbidden", (owner, body)
        error, body = await as_blind("expose_contract", {**expose, "owner": owner})
        assert error and body["error"] == "forbidden", (owner, body)
        assert owner not in json.dumps(body), body
    assert (await space.client.get(f"{space.base}/contrats/PANIERS")).status_code == 404

    # Exposer avec le propriétaire de la source : ce n'est pas un choix de la personne.
    error, body = await as_blind("expose_contract", {**expose, "owner": "application/APP-01"})
    assert not error and body["contract"]["owner"] == "application/APP-01", body
    # Garder celui en place, puis le retirer.
    error, body = await as_blind("update_source", {**update, "owner": "application/APP-01"})
    assert not error and body["source"]["owner"] == "application/APP-01", body
    error, body = await as_blind("update_source", {**update, "owner": ""})
    assert not error and body["source"]["owner"] is None, body
    error, body = await as_blind("declare_source", {**GIT_SOURCE, "owner": ""})
    assert not error, body

    # Avec la lecture de la cartographie (agent de l'administrateur) : réponses d'avant.
    error, body = await _tool(
        app, "update_source", {"space": space.space_id, **update, "owner": "application/APP-99"}
    )
    assert error and body["error"] == "contract_owner_unknown", body
