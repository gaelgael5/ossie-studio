"""MCP supplémentaires des compagnons (ticket e1c4c9ae) : proposition par URL, validation
par l'administrateur, outils autorisés, activation et accès personnel — par l'API.

Aucun appel réseau réel : faux serveurs MCP en mémoire (`tests/fake_mcp.py`). Le
branchement sur une session est dans `test_companion_mcp_session.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.companions.mcp_catalog import LABEL_MAX, PENDING_MAX, REASON_MAX
from tests.conftest import (
    ADMIN_EMAIL,
    ADMIN_PASSWORD,
    bootstrap_admin,
    create_plain_user,
    db_fetch,
    db_fetchval,
    login,
)
from tests.fake_mcp import GOOD_TOKEN, FakeMcp, FakeNet, fake_net, tool

ADMIN = "/api/admin/companion-mcp"
MINE = "/api/me/companion-mcp"
PASSWORD = "motdepasse-solide"
URL = "https://mcp.test/mcp"

Join = Callable[..., Awaitable[AsyncClient]]


@pytest.fixture
async def net(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeNet]:
    async with fake_net(monkeypatch) as installed:
        yield installed


@pytest.fixture
async def mcp(net: FakeNet) -> FakeMcp:
    return await net.add_mcp("mcp.test")


@pytest.fixture
async def admin(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)
    return client


@pytest.fixture
async def join(app: FastAPI) -> AsyncIterator[Join]:
    """Ouvre la session d'une personne : sans aucune capacité, ou avec celles de `caps`."""
    opened: list[AsyncClient] = []

    async def _join(email: str, caps: Sequence[str] = ()) -> AsyncClient:
        await create_plain_user(app, email, PASSWORD)
        if caps:
            async with app.state.pool.acquire() as conn:
                profile = await conn.fetchval(
                    "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
                    email,
                    list(caps),
                )
                await conn.execute(
                    "UPDATE users SET profile_id = $2 WHERE email = $1", email, profile
                )
        http = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        opened.append(http)
        await login(http, email, PASSWORD)
        return http

    yield _join
    for http in opened:
        await http.aclose()


async def _propose(http: AsyncClient, label: str = "Notion", url: str = URL) -> dict[str, Any]:
    response = await http.post(f"{MINE}/proposals", json={"label": label, "url": url})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _mine(http: AsyncClient) -> dict[str, Any]:
    response = await http.get(MINE)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _servers(http: AsyncClient) -> list[dict[str, Any]]:
    response = await http.get(ADMIN)
    assert response.status_code == 200, response.text
    servers: list[dict[str, Any]] = response.json()["servers"]
    return servers


async def _add(http: AsyncClient, label: str = "Notion", url: str = URL) -> dict[str, Any]:
    response = await http.post(ADMIN, json={"label": label, "url": url})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def _decide(http: AsyncClient, server_id: str, decision: str, reason: str = "") -> Any:
    return await http.put(
        f"{ADMIN}/{server_id}/decision", json={"decision": decision, "reason": reason}
    )


async def _allow(http: AsyncClient, server_id: str, *tools: tuple[str, bool]) -> dict[str, Any]:
    response = await http.put(
        f"{ADMIN}/{server_id}/tools",
        json={"tools": [{"name": name, "read_only": read_only} for name, read_only in tools]},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _entry(body: dict[str, Any], server_id: str) -> dict[str, Any]:
    entry: dict[str, Any] = next(e for e in body["catalog"] if e["id"] == server_id)
    return entry


def _error(response: Any) -> str:
    code: str = response.json()["error"]
    return code


# --- Proposer ------------------------------------------------------------------------------


async def test_une_proposition_attend_la_validation_et_n_est_pas_au_catalogue(
    admin: AsyncClient, join: Join, mcp: FakeMcp
) -> None:
    ana = await join("ana@example.org")
    body = await _propose(ana, "  Notion   de l'équipe ", URL)
    assert body["catalog"] == []
    (proposal,) = body["proposals"]
    assert (proposal["label"], proposal["url"]) == ("Notion de l'équipe", URL)
    assert (proposal["status"], proposal["refusal_reason"]) == ("pending", "")
    # La sonde est partie sans aucun accès, et n'a appelé aucun outil.
    assert mcp.tokens_seen == {None}
    assert mcp.calls == []
    # L'administrateur la voit, avec son auteur ; personne d'autre.
    (listed,) = await _servers(admin)
    assert (listed["status"], listed["proposed_by"]) == ("pending", "ana@example.org")
    assert listed["tools"] == []
    bob = await join("bob@example.org")
    assert await _mine(bob) == {**body, "proposals": []}


@pytest.mark.parametrize(
    ("label", "url", "code"),
    [
        ("Notion", "http://mcp.test/mcp", "companion_mcp_url_not_https"),
        ("Notion", "ws://mcp.test/mcp", "companion_mcp_url_not_https"),
        ("Notion", "", "companion_mcp_url_required"),
        ("Notion", "npx -y @notion/mcp", "companion_mcp_url_invalid"),
        ("Notion", "https://jean:secret@mcp.test/mcp", "companion_mcp_url_invalid"),
        ("Notion", "https://" + "a" * 600 + ".test/", "companion_mcp_url_too_long"),
        ("Notion", "https://absent.test/mcp", "companion_mcp_unreachable"),
        ("Notion", "https://127.0.0.1/mcp", "companion_mcp_url_private"),
        ("Notion", "https://localhost/mcp", "companion_mcp_url_private"),
        ("Notion", "https://169.254.169.254/latest/meta-data/", "companion_mcp_url_private"),
        ("Notion", "https://[::1]/mcp", "companion_mcp_url_private"),
        ("Notion", "https://10.0.0.8/mcp", "companion_mcp_url_private"),
        ("Notion", "https://mcp.test/pas-un-mcp", "companion_mcp_not_mcp"),
        ("", URL, "companion_mcp_label_required"),
        ("   ", URL, "companion_mcp_label_required"),
        ("x" * (LABEL_MAX + 1), URL, "companion_mcp_label_too_long"),
    ],
)
async def test_url_ou_libelle_refuses_a_la_proposition_avec_un_message(
    admin: AsyncClient, join: Join, mcp: FakeMcp, app: FastAPI, label: str, url: str, code: str
) -> None:
    ana = await join("ana@example.org")
    refused = await ana.post(f"{MINE}/proposals", json={"label": label, "url": url})
    assert refused.status_code == 400, refused.text
    assert _error(refused) == code
    # Même refus pour l'ajout direct par l'administrateur.
    direct = await admin.post(ADMIN, json={"label": label, "url": url})
    assert (direct.status_code, _error(direct)) == (400, code)
    assert await db_fetchval(app, "SELECT count(*) FROM companion_mcp_servers") == 0


async def test_une_redirection_ou_une_page_ordinaire_est_refusee(
    admin: AsyncClient, join: Join, mcp: FakeMcp, net: FakeNet, app: FastAPI
) -> None:
    ana = await join("ana@example.org")
    mcp.redirect_to = "https://169.254.169.254/latest/meta-data/"
    redirected = await ana.post(f"{MINE}/proposals", json={"label": "Notion", "url": URL})
    assert (redirected.status_code, _error(redirected)) == (400, "companion_mcp_redirect")
    assert all("mcp.test" in request for request in net.requests)
    mcp.redirect_to = None
    mcp.html = True
    page = await ana.post(f"{MINE}/proposals", json={"label": "Notion", "url": URL})
    assert (page.status_code, _error(page)) == (400, "companion_mcp_not_mcp")
    mcp.html = False
    mcp.forced_status = 500
    broken = await ana.post(f"{MINE}/proposals", json={"label": "Notion", "url": URL})
    assert (broken.status_code, _error(broken)) == (400, "companion_mcp_not_mcp")
    assert await db_fetchval(app, "SELECT count(*) FROM companion_mcp_servers") == 0


@pytest.mark.parametrize(
    "extra",
    [
        {"command": "npx"},
        {"args": ["-y", "@notion/mcp"]},
        {"type": "stdio"},
        {"transport": "sse"},
        {"env": {"TOKEN": "x"}},
        {"user_id": "00000000-0000-0000-0000-000000000000"},
        {"status": "validated"},
        {"tools": ["*"]},
    ],
)
async def test_aucune_forme_de_mcp_local_ni_champ_en_trop(
    admin: AsyncClient, join: Join, mcp: FakeMcp, app: FastAPI, extra: dict[str, Any]
) -> None:
    """Distant et HTTPS seulement : l'API ne connaît qu'un libellé et une URL."""
    ana = await join("ana@example.org")
    body = {"label": "Notion", "url": URL, **extra}
    assert (await ana.post(f"{MINE}/proposals", json=body)).status_code == 422
    assert (await admin.post(ADMIN, json=body)).status_code == 422
    assert await db_fetchval(app, "SELECT count(*) FROM companion_mcp_servers") == 0


async def test_la_base_n_a_ni_commande_ni_type_de_transport(app: FastAPI) -> None:
    rows = await db_fetch(
        app,
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_name LIKE 'companion_mcp%'",
    )
    columns = {row["column_name"] for row in rows}
    assert {"url", "session_name", "status"} <= columns
    assert not columns & {"command", "args", "env", "type", "transport", "kind", "stdio", "cwd"}
    # Et la base refuse d'elle-même une adresse qui n'est pas en HTTPS.
    async with app.state.pool.acquire() as conn:
        for url in ("http://mcp.test/mcp", "stdio://npx", "/usr/bin/mcp", "https://"):
            with pytest.raises(Exception, match="ck_companion_mcp_https"):
                await conn.execute(
                    "INSERT INTO companion_mcp_servers (session_name, label, url, url_key) "
                    "VALUES ('x00000001', 'X', $1, $1)",
                    url,
                )
        with pytest.raises(Exception, match="ck_companion_mcp_session_name"):
            await conn.execute(
                "INSERT INTO companion_mcp_servers (session_name, label, url, url_key) "
                "VALUES ('ossie', 'X', 'https://a.test/', 'https://a.test')"
            )


async def test_deux_propositions_de_la_meme_url(
    admin: AsyncClient, join: Join, mcp: FakeMcp
) -> None:
    ana, bob = await join("ana@example.org"), await join("bob@example.org")
    await _propose(ana, "Notion")
    # La même personne, la même adresse (à la barre finale et à la casse près) : refusé.
    for same in (URL, URL + "/", "https://MCP.test/mcp"):
        again = await ana.post(f"{MINE}/proposals", json={"label": "Encore", "url": same})
        assert (again.status_code, _error(again)) == (409, "companion_mcp_already_proposed")
    # Une autre personne : sa propre demande, sa propre vignette.
    theirs = await _propose(bob, "Notion (Bob)")
    assert [p["label"] for p in theirs["proposals"]] == ["Notion (Bob)"]
    assert [s["proposed_by"] for s in await _servers(admin)] == [
        "ana@example.org",
        "bob@example.org",
    ]


async def test_url_deja_au_catalogue_refusee_en_nommant_l_entree(
    admin: AsyncClient, join: Join, mcp: FakeMcp
) -> None:
    await _add(admin, "Notion officiel")
    ana = await join("ana@example.org")
    refused = await ana.post(f"{MINE}/proposals", json={"label": "Mon Notion", "url": URL + "/"})
    assert (refused.status_code, _error(refused)) == (409, "companion_mcp_already_in_catalog")
    assert refused.json()["error_args"] == {"label": "Notion officiel"}
    twice = await admin.post(ADMIN, json={"label": "Doublon", "url": URL})
    assert (twice.status_code, _error(twice)) == (409, "companion_mcp_already_in_catalog")


async def test_nombre_de_propositions_en_attente_borne(
    admin: AsyncClient, join: Join, net: FakeNet
) -> None:
    ana = await join("ana@example.org")
    for index in range(PENDING_MAX):
        await net.add_mcp(f"m{index}.test")
        await _propose(ana, f"MCP {index}", f"https://m{index}.test/mcp")
    await net.add_mcp("trop.test")
    refused = await ana.post(
        f"{MINE}/proposals", json={"label": "Trop", "url": "https://trop.test/mcp"}
    )
    assert (refused.status_code, _error(refused)) == (409, "companion_mcp_too_many_proposals")
    assert refused.json()["error_args"] == {"max": PENDING_MAX}


async def test_retirer_sa_proposition_et_seulement_la_sienne(
    admin: AsyncClient, join: Join, mcp: FakeMcp, net: FakeNet
) -> None:
    ana, bob = await join("ana@example.org"), await join("bob@example.org")
    mine = (await _propose(ana))["proposals"][0]["id"]
    # Celle d'un autre : introuvable.
    assert (await bob.delete(f"{MINE}/proposals/{mine}")).status_code == 404
    assert (await ana.delete(f"{MINE}/proposals/{mine}")).json()["proposals"] == []
    assert await _servers(admin) == []
    # Une entrée du catalogue ne se retire pas par là, même proposée par soi.
    again = (await _propose(ana))["proposals"][0]["id"]
    assert (await _decide(admin, again, "validate")).status_code == 200
    assert (await ana.delete(f"{MINE}/proposals/{again}")).status_code == 404
    assert [s["status"] for s in await _servers(admin)] == ["validated"]


# --- Valider, refuser, ajouter, retirer ----------------------------------------------------


async def test_valider_met_au_catalogue_pour_tout_le_monde_sans_outil(
    admin: AsyncClient, join: Join, mcp: FakeMcp, app: FastAPI
) -> None:
    ana, bob = await join("ana@example.org"), await join("bob@example.org")
    first = (await _propose(ana, "Notion"))["proposals"][0]["id"]
    await _propose(bob, "Notion (Bob)")
    validated = await _decide(admin, first, "validate")
    assert validated.status_code == 200, validated.text
    assert validated.json()["status"] == "validated"
    # L'autre demande de la même URL n'a plus lieu d'être : il reste une seule ligne.
    assert [s["id"] for s in await _servers(admin)] == [first]
    for person in (ana, bob):
        body = await _mine(person)
        assert body["proposals"] == []
        (entry,) = body["catalog"]
        assert (entry["id"], entry["label"], entry["enabled"]) == (first, "Notion", False)
        # Validé ne veut pas dire utilisable : aucun outil n'est autorisé par défaut.
        assert entry["tools"] == []
        assert entry["access"]["state"] == "none"
    detail = await db_fetchval(
        app,
        "SELECT detail FROM audit_log WHERE object_type = 'companion_mcp' "
        "AND action = 'updated' ORDER BY id DESC LIMIT 1",
    )
    assert detail == {"decision": "validated", "url": URL, "others": 1}


async def test_refuser_demande_un_motif_que_l_auteur_lit(
    admin: AsyncClient, join: Join, mcp: FakeMcp
) -> None:
    ana, bob = await join("ana@example.org"), await join("bob@example.org")
    first = (await _propose(ana))["proposals"][0]["id"]
    await _propose(bob, "Notion (Bob)")
    without = await _decide(admin, first, "refuse", "   ")
    assert (without.status_code, _error(without)) == (400, "companion_mcp_reason_required")
    long = await _decide(admin, first, "refuse", "x" * (REASON_MAX + 1))
    assert (long.status_code, _error(long)) == (400, "companion_mcp_reason_too_long")
    refused = await _decide(admin, first, "refuse", "  Éditeur non référencé par la DSI.  ")
    assert refused.status_code == 200, refused.text
    # Le refus vaut pour toutes les demandes de cette URL, avec le même motif.
    for person in (ana, bob):
        body = await _mine(person)
        assert body["catalog"] == []
        (proposal,) = body["proposals"]
        assert proposal["status"] == "refused"
        assert proposal["refusal_reason"] == "Éditeur non référencé par la DSI."
    # Une décision ne se rejoue pas.
    for decision in ("validate", "refuse"):
        again = await _decide(admin, first, decision, "motif")
        assert (again.status_code, _error(again)) == (409, "companion_mcp_not_pending")
    # L'auteur peut effacer la vignette du refus, et proposer de nouveau.
    assert (await ana.delete(f"{MINE}/proposals/{first}")).status_code == 200
    assert (await _propose(ana))["proposals"][0]["status"] == "pending"


async def test_decision_sur_une_ligne_inconnue_ou_mal_formee(admin: AsyncClient) -> None:
    unknown = "00000000-0000-0000-0000-000000000000"
    assert (await _decide(admin, unknown, "validate")).status_code == 404
    assert (await _decide(admin, unknown, "refuse", "motif")).status_code == 404
    assert (await _decide(admin, unknown, "peut-etre")).status_code == 422
    assert (await admin.delete(f"{ADMIN}/{unknown}")).status_code == 404
    assert (await admin.put(f"{ADMIN}/{unknown}", json={"label": "X"})).status_code == 404
    assert (await admin.put(f"{ADMIN}/{unknown}/tools", json={"tools": []})).status_code == 404
    assert (await admin.post(f"{ADMIN}/{unknown}/tools/read")).status_code == 404


async def test_ajout_direct_valide_d_emblee_et_absorbe_les_demandes(
    admin: AsyncClient, join: Join, mcp: FakeMcp
) -> None:
    ana = await join("ana@example.org")
    await _propose(ana, "Notion de Ana")
    added = await _add(admin, "Notion")
    assert (added["status"], added["tools"], added["users"]) == ("validated", [], 0)
    assert added["session_name"] != "ossie"
    assert [s["label"] for s in await _servers(admin)] == ["Notion"]
    body = await _mine(ana)
    assert body["proposals"] == []
    assert [e["label"] for e in body["catalog"]] == ["Notion"]


async def test_modifier_le_libelle_et_l_ouverture(admin: AsyncClient, mcp: FakeMcp) -> None:
    server = await _add(admin)
    renamed = await admin.put(
        f"{ADMIN}/{server['id']}", json={"label": " Notion  (prod) ", "open_access": True}
    )
    assert renamed.status_code == 200, renamed.text
    assert (renamed.json()["label"], renamed.json()["open_access"]) == ("Notion (prod)", True)
    # L'adresse, elle, ne se modifie pas : un autre serveur se valide pour lui-même.
    moved = await admin.put(
        f"{ADMIN}/{server['id']}", json={"label": "Notion", "url": "https://autre.test/mcp"}
    )
    assert moved.status_code == 422
    empty = await admin.put(f"{ADMIN}/{server['id']}", json={"label": " "})
    assert (empty.status_code, _error(empty)) == (400, "companion_mcp_label_required")
    assert (await _servers(admin))[0]["url"] == URL


async def test_droits_du_back_office(admin: AsyncClient, join: Join, mcp: FakeMcp) -> None:
    server = await _add(admin)
    sid = server["id"]
    writes: list[tuple[str, str, dict[str, Any] | None]] = [
        ("POST", ADMIN, {"label": "X", "url": "https://autre.test/mcp"}),
        ("PUT", f"{ADMIN}/{sid}", {"label": "X"}),
        ("PUT", f"{ADMIN}/{sid}/decision", {"decision": "validate"}),
        ("POST", f"{ADMIN}/{sid}/tools/read", None),
        ("PUT", f"{ADMIN}/{sid}/tools", {"tools": [{"name": "search"}]}),
        ("DELETE", f"{ADMIN}/{sid}", None),
    ]
    nobody = await join("nobody@example.org")
    reader = await join("reader@example.org", ["companions:read"])
    assert (await nobody.get(ADMIN)).status_code == 403
    assert (await reader.get(ADMIN)).status_code == 200
    for person in (nobody, reader):
        for method, path, body in writes:
            response = await person.request(method, path, json=body)
            assert response.status_code == 403, (method, path)
    # Rien n'a bougé.
    assert await _servers(admin) == [server]
    writer = await join("writer@example.org", ["companions:write"])
    assert (await _allow(writer, sid, ("search", True)))["tools"] == [
        {"name": "search", "read_only": True, "suspended": False}
    ]


async def test_sans_session_rien_ne_repond(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    unknown = "00000000-0000-0000-0000-000000000000"
    anonymous = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    async with anonymous:
        for method, path in [
            ("GET", ADMIN),
            ("POST", ADMIN),
            ("DELETE", f"{ADMIN}/{unknown}"),
            ("GET", MINE),
            ("POST", f"{MINE}/proposals"),
            ("PUT", f"{MINE}/servers/{unknown}/activation"),
            ("PUT", f"{MINE}/servers/{unknown}/access"),
            ("POST", f"{MINE}/servers/{unknown}/access/token"),
            ("DELETE", f"{MINE}/servers/{unknown}/access"),
            ("POST", f"{MINE}/servers/{unknown}/check"),
        ]:
            response = await anonymous.request(method, path, json={})
            assert response.status_code == 401, (method, path)


async def test_retirer_du_catalogue_dit_combien_l_avaient_active(
    admin: AsyncClient, join: Join, mcp: FakeMcp, app: FastAPI
) -> None:
    server = await _add(admin)
    sid = server["id"]
    ana, bob = await join("ana@example.org"), await join("bob@example.org")
    for person in (ana, bob):
        enabled = await person.put(f"{MINE}/servers/{sid}/activation", json={"enabled": True})
        assert enabled.status_code == 200, enabled.text
    assert (await _servers(admin))[0]["users"] == 2
    removed = await admin.delete(f"{ADMIN}/{sid}")
    assert removed.json() == {"ok": True, "users": 2}
    # Disparu pour tout le monde, activations comprises.
    assert await _servers(admin) == []
    assert (await _mine(ana))["catalog"] == []
    assert await db_fetchval(app, "SELECT count(*) FROM companion_mcp_activations") == 0
    assert (
        await ana.put(f"{MINE}/servers/{sid}/activation", json={"enabled": True})
    ).status_code == 404


# --- Outils autorisés ----------------------------------------------------------------------


async def test_lire_les_outils_puis_cocher(admin: AsyncClient, mcp: FakeMcp) -> None:
    server = await _add(admin)
    sid = server["id"]
    # Le serveur demande un accès : l'administrateur doit brancher le sien.
    locked = await admin.post(f"{ADMIN}/{sid}/tools/read")
    assert (locked.status_code, _error(locked)) == (409, "companion_mcp_access_required")
    bad = await admin.post(f"{MINE}/servers/{sid}/access/token", json={"token": "mauvais"})
    assert _entry(bad.json(), sid)["access"]["state"] == "refused"
    refused = await admin.post(f"{ADMIN}/{sid}/tools/read")
    assert (refused.status_code, _error(refused)) == (409, "companion_mcp_access_refused")
    ok = await admin.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN})
    assert _entry(ok.json(), sid)["access"]["state"] == "ok"

    read = await admin.post(f"{ADMIN}/{sid}/tools/read")
    assert read.status_code == 200, read.text
    assert read.json() == {
        "tools": [
            {
                "name": "create_page",
                "description": "Crée une page",
                "read_only_hint": False,
                "allowed": False,
                "read_only": False,
                "changed": False,
            },
            {
                "name": "delete_page",
                "description": "Supprime une page",
                "read_only_hint": False,
                "allowed": False,
                "read_only": False,
                "changed": False,
            },
            {
                "name": "search",
                "description": "Cherche des pages",
                "read_only_hint": True,
                "allowed": False,
                "read_only": False,
                "changed": False,
            },
        ],
        "missing": [],
        "ignored": 0,
        "truncated": False,
    }
    # Lire ne coche rien, et n'appelle aucun outil.
    assert (await _servers(admin))[0]["tools"] == []
    assert mcp.calls == []

    allowed = await _allow(admin, sid, ("search", True), ("create_page", False))
    assert allowed["tools"] == [
        {"name": "create_page", "read_only": False, "suspended": False},
        {"name": "search", "read_only": True, "suspended": False},
    ]
    # Un outil coché que le serveur n'expose plus : signalé, sans rien casser.
    mcp.tools = [t for t in mcp.tools if t.name != "create_page"]
    again = (await admin.post(f"{ADMIN}/{sid}/tools/read")).json()
    assert again["missing"] == ["create_page"]
    assert [(t["name"], t["allowed"], t["read_only"]) for t in again["tools"]] == [
        ("delete_page", False, False),
        ("search", True, True),
    ]
    # La liste donnée remplace l'ancienne ; vide : plus aucun outil.
    assert (await _allow(admin, sid))["tools"] == []
    # Aucun jeton dans ce que l'écran reçoit.
    for response in (read, ok, bad):
        assert GOOD_TOKEN not in response.text and "mauvais" not in response.text


async def test_les_outils_d_un_serveur_ouvert_se_lisent_sans_acces(
    admin: AsyncClient, net: FakeNet
) -> None:
    await net.add_mcp("ouvert.test", token=None, tools=[tool("ping", read_only=True), tool("a.b")])
    server = await _add(admin, "Ouvert", "https://ouvert.test/mcp")
    read = (await admin.post(f"{ADMIN}/{server['id']}/tools/read")).json()
    assert [t["name"] for t in read["tools"]] == ["ping"]
    # Un outil au nom inutilisable par le moteur n'est pas proposé : il est compté.
    assert read["ignored"] == 1


async def test_cocher_refuse_un_nom_mal_forme_ou_une_ligne_hors_catalogue(
    admin: AsyncClient, join: Join, mcp: FakeMcp
) -> None:
    server = await _add(admin)
    for name in ("", "avec espace", "a.b", "*", "x" * 129, "../etc"):
        bad = await admin.put(f"{ADMIN}/{server['id']}/tools", json={"tools": [{"name": name}]})
        assert (bad.status_code, _error(bad)) == (400, "companion_mcp_tool_invalid"), name
    assert (await _servers(admin))[0]["tools"] == []
    # Une proposition n'a pas d'outils : on la valide d'abord.
    await admin.delete(f"{ADMIN}/{server['id']}")
    ana = await join("ana@example.org")
    pending = (await _propose(ana))["proposals"][0]["id"]
    early = await admin.put(f"{ADMIN}/{pending}/tools", json={"tools": [{"name": "search"}]})
    assert (early.status_code, _error(early)) == (409, "companion_mcp_not_in_catalog")


# --- Activer et brancher son accès ---------------------------------------------------------


async def test_une_proposition_ne_s_active_pas_meme_par_son_auteur_ni_par_l_admin(
    admin: AsyncClient, join: Join, mcp: FakeMcp, app: FastAPI
) -> None:
    ana = await join("ana@example.org")
    pending = (await _propose(ana))["proposals"][0]["id"]
    for person in (ana, admin):
        for method, path, body in [
            ("PUT", f"{MINE}/servers/{pending}/activation", {"enabled": True}),
            ("PUT", f"{MINE}/servers/{pending}/access", {"secret_slug": "x"}),
            ("POST", f"{MINE}/servers/{pending}/access/token", {"token": GOOD_TOKEN}),
            ("DELETE", f"{MINE}/servers/{pending}/access", None),
            ("POST", f"{MINE}/servers/{pending}/check", None),
        ]:
            response = await person.request(method, path, json=body)
            assert (response.status_code, _error(response)) == (404, "companion_mcp_not_found")
    assert await db_fetchval(app, "SELECT count(*) FROM companion_mcp_activations") == 0
    assert await db_fetchval(app, "SELECT count(*) FROM secrets") == 0
    # Refusée : pas davantage.
    await _decide(admin, pending, "refuse", "non")
    late = await ana.put(f"{MINE}/servers/{pending}/activation", json={"enabled": True})
    assert late.status_code == 404


async def test_activer_et_desactiver_ne_vaut_que_pour_soi(
    admin: AsyncClient, join: Join, mcp: FakeMcp
) -> None:
    sid = (await _add(admin))["id"]
    ana, bob = await join("ana@example.org"), await join("bob@example.org")
    on = await ana.put(f"{MINE}/servers/{sid}/activation", json={"enabled": True})
    assert _entry(on.json(), sid)["enabled"] is True
    assert _entry(await _mine(bob), sid)["enabled"] is False
    off = await ana.put(f"{MINE}/servers/{sid}/activation", json={"enabled": False})
    assert _entry(off.json(), sid)["enabled"] is False
    # Aucune route ne prend l'identifiant d'un autre.
    forged = await ana.put(
        f"{MINE}/servers/{sid}/activation",
        json={"enabled": True, "user_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert forged.status_code == 422


async def test_saisir_un_jeton_en_fait_un_secret_de_la_personne_jamais_rendu(
    admin: AsyncClient, join: Join, mcp: FakeMcp, app: FastAPI
) -> None:
    sid = (await _add(admin))["id"]
    ana, bob = await join("ana@example.org"), await join("bob@example.org")
    entered = await ana.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN})
    assert entered.status_code == 200, entered.text
    access = _entry(entered.json(), sid)["access"]
    assert (access["state"], access["kind"], access["secret"]["mine"]) == ("ok", "token", True)
    slug = access["secret"]["slug"]
    # C'est un secret à elle, de la catégorie des jetons de MCP, visible dans « Mes secrets ».
    row = (await db_fetch(app, "SELECT * FROM secrets"))[0]
    ana_id = await db_fetchval(app, "SELECT id FROM users WHERE email = 'ana@example.org'")
    assert (row["slug"], row["category"], row["owner_id"]) == (slug, "mcp_token", ana_id)
    assert GOOD_TOKEN.encode() not in bytes(row["value_encrypted"])
    assert [s["slug"] for s in (await ana.get("/api/me/secrets")).json()["secrets"]] == [slug]
    # Le jeton n'est rendu nulle part : ni à elle, ni à un autre, ni à l'administrateur.
    for response in (
        entered,
        await ana.get(MINE),
        await bob.get(MINE),
        await admin.get(ADMIN),
        await ana.get("/api/me/secrets"),
        await admin.get("/api/audit"),
    ):
        assert GOOD_TOKEN not in response.text
    audit = await db_fetch(app, "SELECT detail::text AS d, object_label FROM audit_log")
    assert all(GOOD_TOKEN not in f"{line['d']} {line['object_label']}" for line in audit)
    # Bob ne voit ni l'accès ni le secret de Ana, et ne peut pas le brancher.
    assert _entry(await _mine(bob), sid)["access"] == {
        "state": "none",
        "kind": "",
        "secret": None,
        "checked_at": None,
    }
    assert (await _mine(bob))["secrets"] == []
    stolen = await bob.put(f"{MINE}/servers/{sid}/access", json={"secret_slug": slug})
    assert (stolen.status_code, _error(stolen)) == (400, "companion_mcp_secret_unavailable")
    # Le serveur n'a vu que le jeton de Ana (et la sonde sans accès de l'ajout).
    assert mcp.tokens_seen == {None, f"Bearer {GOOD_TOKEN}"}


@pytest.mark.parametrize(
    "token", ["", "   ", "avec espace", "ligne\nX-Injecte: 1", "é" * 8, "x" * 5000]
)
async def test_jeton_mal_forme_refuse(
    admin: AsyncClient, mcp: FakeMcp, app: FastAPI, token: str
) -> None:
    sid = (await _add(admin))["id"]
    refused = await admin.post(f"{MINE}/servers/{sid}/access/token", json={"token": token})
    expected = (
        "companion_mcp_token_required" if not token.strip() else "companion_mcp_token_invalid"
    )
    assert (refused.status_code, _error(refused)) == (400, expected)
    assert await db_fetchval(app, "SELECT count(*) FROM secrets") == 0


async def test_jeton_refuse_puis_remplace_sans_multiplier_les_secrets(
    admin: AsyncClient, join: Join, mcp: FakeMcp, app: FastAPI
) -> None:
    sid = (await _add(admin))["id"]
    ana = await join("ana@example.org")
    wrong = await ana.post(f"{MINE}/servers/{sid}/access/token", json={"token": "jeton-perime"})
    assert _entry(wrong.json(), sid)["access"]["state"] == "refused"
    slug = _entry(wrong.json(), sid)["access"]["secret"]["slug"]
    right = await ana.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN})
    access = _entry(right.json(), sid)["access"]
    assert (access["state"], access["secret"]["slug"]) == ("ok", slug)
    assert await db_fetchval(app, "SELECT count(*) FROM secrets") == 1
    # Le serveur change d'avis : la vérification à la demande le dit.
    mcp.token = "autre-jeton"
    assert (
        _entry((await ana.post(f"{MINE}/servers/{sid}/check")).json(), sid)["access"]["state"]
        == "refused"
    )
    mcp.token = GOOD_TOKEN
    mcp.forced_status = 503
    assert (
        _entry((await ana.post(f"{MINE}/servers/{sid}/check")).json(), sid)["access"]["state"]
        == "unreachable"
    )
    mcp.forced_status = None
    assert (
        _entry((await ana.post(f"{MINE}/servers/{sid}/check")).json(), sid)["access"]["state"]
        == "ok"
    )


async def _app_secret(admin: AsyncClient, slug: str, category: str, value: str) -> None:
    created = await admin.post(
        "/api/secrets",
        json={"slug": slug, "label": f"Appli {slug}", "category": category, "value": value},
    )
    assert created.status_code == 201, created.text


async def test_un_secret_de_l_application_ne_sert_d_acces_qu_a_l_administrateur(
    admin: AsyncClient, app: FastAPI, join: Join, mcp: FakeMcp
) -> None:
    """Plus de partage (ticket b8e6820c) : un jeton MCP de l'application n'est proposé
    qu'à l'administrateur de l'instance. Une personne qui l'avait choisi quand il était
    partagé (avant la migration 0145) voit son accès « absent »."""
    sid = (await _add(admin))["id"]
    await _app_secret(admin, "mcp-commun", "mcp_token", GOOD_TOKEN)
    await _app_secret(admin, "api-commun", "api_token", "jeton-d-import")
    ana = await join("ana@example.org")
    assert (await _mine(ana))["secrets"] == []
    for slug in ("mcp-commun", "api-commun", "inconnu"):
        refused = await ana.put(f"{MINE}/servers/{sid}/access", json={"secret_slug": slug})
        assert (refused.status_code, _error(refused)) == (400, "companion_mcp_secret_unavailable")

    assert (await _mine(admin))["secrets"] == [
        {"slug": "mcp-commun", "label": "Appli mcp-commun", "mine": False}
    ]
    chosen = await admin.put(f"{MINE}/servers/{sid}/access", json={"secret_slug": "mcp-commun"})
    assert chosen.status_code == 200, chosen.text
    access = _entry(chosen.json(), sid)["access"]
    assert (access["state"], access["secret"]) == (
        "ok",
        {"slug": "mcp-commun", "label": "Appli mcp-commun", "mine": False},
    )
    assert GOOD_TOKEN not in chosen.text
    # Un secret d'une autre catégorie ne part jamais vers un MCP ; un slug inconnu répond
    # pareil.
    for slug in ("api-commun", "inconnu"):
        refused = await admin.put(f"{MINE}/servers/{sid}/access", json={"secret_slug": slug})
        assert (refused.status_code, _error(refused)) == (400, "companion_mcp_secret_unavailable")
    assert "jeton-d-import" not in " ".join(str(seen) for seen in mcp.seen)

    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO companion_mcp_activations (user_id, server_id, enabled, secret_slug) "
            "SELECT id, $1, false, 'mcp-commun' FROM users WHERE email = 'ana@example.org'",
            uuid.UUID(sid),
        )
    assert _entry(await _mine(ana), sid)["access"]["state"] == "missing"
    assert _entry(await _mine(ana), sid)["access"]["secret"] is None


async def test_secret_supprime_ou_acces_debranche_acces_absent(
    admin: AsyncClient, join: Join, mcp: FakeMcp
) -> None:
    sid = (await _add(admin))["id"]
    ana = await join("ana@example.org")
    entered = await ana.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN})
    await ana.put(f"{MINE}/servers/{sid}/activation", json={"enabled": True})
    slug = _entry(entered.json(), sid)["access"]["secret"]["slug"]
    # Supprimer le secret ne bloque pas, et ne défait pas l'activation.
    assert (await ana.delete(f"/api/me/secrets/{slug}")).status_code == 204
    entry = _entry(await _mine(ana), sid)
    assert (entry["enabled"], entry["access"]["state"]) == (True, "none")
    # Débrancher : pareil, et le secret reste dans « Mes secrets ».
    again = await ana.post(f"{MINE}/servers/{sid}/access/token", json={"token": GOOD_TOKEN})
    kept = _entry(again.json(), sid)["access"]["secret"]["slug"]
    removed = await ana.delete(f"{MINE}/servers/{sid}/access")
    assert _entry(removed.json(), sid)["access"]["state"] == "none"
    assert [s["slug"] for s in (await ana.get("/api/me/secrets")).json()["secrets"]] == [kept]


async def test_serveur_ouvert_aucun_acces_a_brancher(
    admin: AsyncClient, join: Join, net: FakeNet
) -> None:
    await net.add_mcp("ouvert.test", token=None)
    server = await _add(admin, "Ouvert", "https://ouvert.test/mcp")
    sid = server["id"]
    ana = await join("ana@example.org")
    assert _entry(await _mine(ana), sid)["access"]["state"] == "none"
    await admin.put(f"{ADMIN}/{sid}", json={"label": "Ouvert", "open_access": True})
    entry = _entry(await _mine(ana), sid)
    assert (entry["open"], entry["access"]["state"]) == (True, "open")
    checked = await ana.post(f"{MINE}/servers/{sid}/check")
    assert _entry(checked.json(), sid)["access"]["state"] == "open"


async def test_le_journal_garde_les_gestes_du_catalogue(
    admin: AsyncClient, join: Join, mcp: FakeMcp, app: FastAPI
) -> None:
    ana = await join("ana@example.org")
    pending = (await _propose(ana))["proposals"][0]["id"]
    await _decide(admin, pending, "validate")
    await _allow(admin, pending, ("search", True), ("create_page", False))
    await admin.delete(f"{ADMIN}/{pending}")
    lines = await db_fetch(
        app,
        "SELECT action, actor_label, detail FROM audit_log "
        "WHERE object_type = 'companion_mcp' ORDER BY id",
    )
    assert [(line["action"], line["actor_label"]) for line in lines] == [
        ("created", "ana@example.org"),
        ("updated", ADMIN_EMAIL),
        ("updated", ADMIN_EMAIL),
        ("deleted", ADMIN_EMAIL),
    ]
    assert lines[2]["detail"] == {
        "change": "tools",
        "tools": ["create_page", "search"],
        "read_only": ["search"],
    }
    assert lines[3]["detail"] == {
        "url": URL,
        "status": "validated",
        "users": 0,
        "connections": 0,
    }
