"""Propriétaire d'une source changé : proposer la mise à jour des contrats exposés depuis elle
(ticket docflow a7e882d1, epic 672f74a7).

Exemples inventés : la source `boutique` d'une boutique en ligne, dont le propriétaire passe
du composant « Boutique en ligne » (`application/APP-01`) à « Caisse » (`application/APP-02`) ;
« Entrepôt » (`application/APP-03`) est un autre propriétaire posé à la main. Les contrats
PANIERS (propriétaire APP-01), COMMANDES (aucun) et AVIS (APP-03) ont une version exposée
depuis `boutique` ; LIVRES vient d'une autre source (`librairie`).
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

from ossie_studio.contrats.source_owner_sync import (
    apply_source_owner,
    owner_resolver,
    source_contracts,
    updated_by_default,
)
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.sources.explorer import clear_caches
from tests.mcp_helpers import call_tool, person_agent
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_definitions import _as

AGENT = "agent-proprietaire-contrats"
X, Y, Z = "application/APP-01", "application/APP-02", "application/APP-03"
_APP_TYPE = "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
_CARTO = {
    "cartographie/types/application.schema.yaml": _APP_TYPE + "x-source-owner: true\n",
    "cartographie/objets/application/app-01.yaml": (
        "cle: APP-01\ntype: application\nnom: Boutique en ligne\n"
    ),
    "cartographie/objets/application/app-02.yaml": "cle: APP-02\ntype: application\nnom: Caisse\n",
    "cartographie/objets/application/app-03.yaml": (
        "cle: APP-03\ntype: application\nnom: Entrepôt\n"
    ),
    "cartographie/types/donnee.schema.yaml": (
        "title: Donnée\nx-archimate: DataObject\ntype: object\n"
    ),
    "cartographie/objets/donnee/liv-01.yaml": "cle: LIV-01\ntype: donnee\nnom: Livre\n",
}
_GIT = """version: 2
slug: {slug}
label: {slug}
type: git
connection: github
parameters: {{repository: o/r, branch: main, parsers: [markdown]}}
"""


def _contract(key: str, name: str, source: str, owner: str = "", *, deposited: bool = False) -> str:
    version = (
        "  fichier: ventes.x.v1.version.yaml\n"
        if deposited
        else f"  source: {source}\n  chemin: api/{key.lower()}.yaml\n"
    )
    head = f"cle: {key}\nnom: {name}\nformat: openapi\n"
    return (
        head
        + (f"proprietaire: {owner}\n" if owner else "")
        + "versions:\n- version: v1\n"
        + version
    )


_FILES = {
    **_CARTO,
    "sources/boutique/manifest.yaml": _GIT.format(slug="boutique") + f"owner: {X}\n",
    "sources/librairie/manifest.yaml": _GIT.format(slug="librairie"),
    "contrats/ventes.paniers.contrat.yaml": _contract("PANIERS", "Paniers", "boutique", X),
    "contrats/ventes.commandes.contrat.yaml": _contract("COMMANDES", "Commandes", "boutique"),
    "contrats/ventes.avis.contrat.yaml": _contract("AVIS", "Avis", "boutique", Z),
    "contrats/ventes.livres.contrat.yaml": _contract("LIVRES", "Livres", "librairie", X),
}


@pytest.fixture(autouse=True)
def _fresh() -> None:
    clear_caches()


def _owners(root: Path) -> dict[str, str]:
    out = {}
    for path in sorted((root / "contrats").glob("*.contrat.yaml")):
        data = yaml.safe_load(path.read_text())
        out[data["cle"]] = data.get("proprietaire", "")
    return out


# --- Règles, sans serveur -----------------------------------------------------------------------


def _root(tmp_path: Path) -> Path:
    for rel, text in _FILES.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    return tmp_path


def test_case_cochee_ancien_proprietaire_ou_aucun() -> None:
    assert updated_by_default(X, X)
    assert updated_by_default("", X)
    assert updated_by_default("", "")
    assert not updated_by_default(Z, X)
    # La source n'avait pas de propriétaire : un contrat qui en a un le garde par défaut.
    assert not updated_by_default(X, "")


def test_liste_des_contrats_exposes_depuis_la_source(tmp_path: Path) -> None:
    root = _root(tmp_path)
    # Un contrat dont la version est déposée (pas marquée depuis raw) n'est pas de la source.
    (root / "contrats/ventes.depot.contrat.yaml").write_text(
        _contract("DEPOT", "Dépôt", "boutique", deposited=True)
    )
    assert source_contracts(root, "boutique", X) == [
        {"key": "AVIS", "name": "Avis", "owner": Z, "checked": False},
        {"key": "COMMANDES", "name": "Commandes", "owner": None, "checked": True},
        {"key": "PANIERS", "name": "Paniers", "owner": X, "checked": True},
    ]
    assert source_contracts(root, "absente", X) == []


def test_ecriture_contrat_par_contrat(tmp_path: Path) -> None:
    root = _root(tmp_path)
    resolve = owner_resolver(root, "boutique", Y, reads_cartographie=True)
    results = apply_source_owner(root, "boutique", ["PANIERS", "COMMANDES", "LIVRES"], resolve)
    assert results == [
        {"key": "PANIERS", "owner": Y, "updated": True},
        {"key": "COMMANDES", "owner": Y, "updated": True},
        # Pas exposé depuis la source : refusé pour lui seul, les autres sont écrits.
        {"key": "LIVRES", "error": "contract_not_exposed_from_source", "detail": "LIVRES"},
    ]
    assert _owners(root) == {"AVIS": Z, "COMMANDES": Y, "LIVRES": X, "PANIERS": Y}


def test_proprietaire_refuse_rapporte_pour_chaque_contrat(tmp_path: Path) -> None:
    root = _root(tmp_path)
    resolve = owner_resolver(root, "boutique", "donnee/LIV-01", reads_cartographie=True)
    results = apply_source_owner(root, "boutique", ["PANIERS", "COMMANDES"], resolve)
    assert [r["error"] for r in results] == ["contract_owner_type_not_allowed"] * 2
    assert _owners(root)["PANIERS"] == X


def test_regle_sans_lire_la_cartographie_seulement_retirer(tmp_path: Path) -> None:
    root = _root(tmp_path)
    chosen = owner_resolver(root, "boutique", Y, reads_cartographie=False)
    results = apply_source_owner(root, "boutique", ["PANIERS"], chosen)
    assert results == [{"key": "PANIERS", "error": "forbidden", "detail": ""}]
    removed = owner_resolver(root, "boutique", "", reads_cartographie=False)
    assert apply_source_owner(root, "boutique", ["PANIERS"], removed) == [
        {"key": "PANIERS", "owner": None, "updated": True}
    ]
    assert _owners(root)["PANIERS"] == ""


def test_sans_lire_la_cartographie_le_proprietaire_de_la_source_est_accepte(
    tmp_path: Path,
) -> None:
    """Gael, 17/12/2026 : comme l'exposition, le propriétaire actuel de la source (X, posé
    par quelqu'un d'autre) est accepté sans lecture de la cartographie ; un autre non."""
    root = _root(tmp_path)
    of_source = owner_resolver(root, "boutique", X, reads_cartographie=False)
    assert apply_source_owner(root, "boutique", ["AVIS", "COMMANDES"], of_source) == [
        {"key": "AVIS", "owner": X, "updated": True},
        {"key": "COMMANDES", "owner": X, "updated": True},
    ]
    other = owner_resolver(root, "boutique", Z, reads_cartographie=False)
    assert apply_source_owner(root, "boutique", ["COMMANDES"], other) == [
        {"key": "COMMANDES", "error": "forbidden", "detail": ""}
    ]
    assert _owners(root)["COMMANDES"] == X


# --- Écran ---------------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, _FILES)
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ('proprio', $1, true) "
            "RETURNING id",
            ["update_source"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)
    return api_space


async def _listed(space: ApiSpace, previous: str, client: AsyncClient | None = None) -> Any:
    response = await (client or space.client).get(
        f"{space.base}/contrats/source-proprietaire",
        params={"source": "boutique", "previous": previous},
    )
    assert response.status_code == 200, response.text
    return response.json()["contracts"]


async def _owner_of(space: ApiSpace, key: str, client: AsyncClient | None = None) -> Any:
    response = await (client or space.client).get(f"{space.base}/contrats/{key}")
    assert response.status_code == 200, response.text
    return response.json()["owner"]


_UPDATE = {
    "label": "boutique",
    "connection": "github",
    "parameters": {"repository": "o/r", "branch": "main", "parsers": ["markdown"]},
}


async def _apply(
    space: ApiSpace, owner: str, keys: list[str], client: AsyncClient | None = None
) -> Any:
    return await (client or space.client).put(
        f"{space.base}/contrats/source-proprietaire",
        json={"source": "boutique", "owner": owner, "keys": keys},
    )


async def test_changer_le_proprietaire_puis_les_contrats_coches(space: ApiSpace) -> None:
    listed = await _listed(space, X)
    assert [(c["key"], c["owner"], c["checked"]) for c in listed] == [
        ("AVIS", Z, False),
        ("COMMANDES", None, True),
        ("PANIERS", X, True),
    ]
    saved = await space.client.put(f"{space.base}/sources/boutique", json={**_UPDATE, "owner": Y})
    assert saved.status_code == 200, saved.text
    applied = await _apply(space, Y, [c["key"] for c in listed if c["checked"]])
    assert applied.status_code == 200, applied.text
    assert [c.get("error") for c in applied.json()["contracts"]] == [None, None]
    assert applied.json()["revision"]
    assert [await _owner_of(space, k) for k in ("PANIERS", "COMMANDES", "AVIS", "LIVRES")] == [
        Y,
        Y,
        Z,
        X,
    ]


async def test_retirer_le_proprietaire_des_contrats_coches(space: ApiSpace) -> None:
    saved = await space.client.put(f"{space.base}/sources/boutique", json={**_UPDATE, "owner": ""})
    assert saved.status_code == 200, saved.text
    applied = await _apply(space, "", ["PANIERS", "COMMANDES"])
    assert applied.status_code == 200, applied.text
    assert [await _owner_of(space, k) for k in ("PANIERS", "COMMANDES", "AVIS")] == [None, None, Z]


async def test_echec_rapporte_contrat_par_contrat(space: ApiSpace) -> None:
    applied = await _apply(space, Y, ["PANIERS", "LIVRES", "INCONNU"])
    assert applied.status_code == 200, applied.text
    assert [(c["key"], c.get("error")) for c in applied.json()["contracts"]] == [
        ("PANIERS", None),
        ("LIVRES", "contract_not_exposed_from_source"),
        ("INCONNU", "contract_not_exposed_from_source"),
    ]
    assert await _owner_of(space, "PANIERS") == Y
    assert await _owner_of(space, "LIVRES") == X


async def test_sans_droit_d_ecrire_les_contrats_rien_ne_change(
    app: FastAPI, space: ApiSpace
) -> None:
    reader = await _as(
        app, "lecteur@example.org", ["spaces:read", "contrats:read", "cartographie:read"]
    )
    try:
        assert len(await _listed(space, X, reader)) == 3
        refused = await _apply(space, Y, ["PANIERS"], reader)
        assert refused.status_code == 403, refused.text
        assert await _owner_of(space, "PANIERS", reader) == X
    finally:
        await reader.aclose()


async def test_ecran_sans_lire_la_cartographie_seulement_retirer(
    app: FastAPI, space: ApiSpace
) -> None:
    writer = await _as(app, "ana@example.org", ["spaces:read", "contrats:read", "contrats:write"])
    try:
        chosen = await _apply(space, Y, ["PANIERS"], writer)
        assert [c.get("error") for c in chosen.json()["contracts"]] == ["forbidden"]
        removed = await _apply(space, "", ["PANIERS"], writer)
        assert [c.get("error") for c in removed.json()["contracts"]] == [None]
        assert await _owner_of(space, "PANIERS", writer) is None
    finally:
        await writer.aclose()


# --- Agent -----------------------------------------------------------------------------------


async def _tool(app: FastAPI, args: dict[str, Any]) -> tuple[bool, Any]:
    result = await call_tool(app, AGENT, "update_source", args)
    if result.is_error:
        return True, json.loads(result.content[0].text)
    return False, result.structured_content


async def test_agent_contrats_gardent_leur_proprietaire_par_defaut(
    app: FastAPI, space: ApiSpace
) -> None:
    args = {"space": space.space_id, "source": "boutique", **_UPDATE, "owner": Y}
    error, done = await _tool(app, args)
    assert not error, done
    assert "contracts_owner" not in done
    assert await _owner_of(space, "PANIERS") == X


async def test_agent_demande_la_mise_a_jour_des_contrats(app: FastAPI, space: ApiSpace) -> None:
    args = {"space": space.space_id, "source": "boutique", **_UPDATE, "owner": Y}
    error, done = await _tool(app, {**args, "update_contracts_owner": True})
    assert not error, done
    assert done["contracts_owner"] == {"updated": ["COMMANDES", "PANIERS"], "failed": []}
    assert [await _owner_of(space, k) for k in ("PANIERS", "COMMANDES", "AVIS")] == [Y, Y, Z]
    # Rejeu sans changer le propriétaire : rien n'est proposé ni écrit.
    error, again = await _tool(app, {**args, "update_contracts_owner": True})
    assert not error and "contracts_owner" not in again


async def test_agent_sans_lire_la_cartographie_contrats_seulement_retires(
    app: FastAPI, space: ApiSpace
) -> None:
    """Ticket 518727da porté au MCP (Gael, 17/12/2026) : sans `cartographie:read`, le
    nouveau propriétaire de la source est refusé (`forbidden`, le même que l'objet existe ou
    non) avant d'atteindre les contrats ; retirer celui de la source le retire des contrats
    cochés."""
    blind = "agent-sans-cartographie"
    await person_agent(
        app, blind, "ana@example.org",
        ["spaces:read", "sources:read", "sources:declare", "contrats:read", "contrats:write"],
        ["update_source", "read_document"],
    )  # fmt: skip

    async def as_blind(args: dict[str, Any], tool: str = "update_source") -> tuple[bool, Any]:
        result = await call_tool(app, blind, tool, args)
        if result.is_error:
            return True, json.loads(result.content[0].text)
        return False, result.structured_content

    async def owners() -> list[str | None]:
        """Lus dans le brouillon de la personne, où l'agent écrit (pas celui de l'admin)."""
        out = []
        for key in ("PANIERS", "COMMANDES", "AVIS"):
            read = {"space": space.space_id, "document_type": "contrat", "view": "draft"}
            error, body = await as_blind({**read, "identity": {"key": key}}, "read_document")
            assert not error, body
            out.append(body["content"].get("proprietaire"))
        return out

    args = {"space": space.space_id, "source": "boutique", **_UPDATE}
    args["update_contracts_owner"] = True
    for owner in (Y, "application/APP-99"):
        error, body = await as_blind({**args, "owner": owner})
        assert error and body["error"] == "forbidden", (owner, body)
        assert owner not in json.dumps(body), body
    assert await owners() == [X, None, Z]
    error, done = await as_blind({**args, "owner": ""})
    assert not error, done
    assert "PANIERS" in done["contracts_owner"]["updated"], done
    assert done["contracts_owner"]["failed"] == [], done
    assert await owners() == [None, None, Z]
