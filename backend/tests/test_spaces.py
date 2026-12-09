from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.spaces.git_probe import ProbeResult
from tests.conftest import (
    bootstrap_admin,
    create_plain_user,
    db_fetchval,
    login,
    wire_fake_idp,
    wire_git_probe,
)
from tests.fake_forge import GOOD_TOKEN, fake_github_app

REPO = "https://github.com/acme/app"


def _ok_probe() -> ProbeResult:
    return ProbeResult(ok=True, verify_branch="ossie-verify/ab", verify_tag="ossie-verify-ab")


def _ko_probe() -> ProbeResult:
    return ProbeResult(
        ok=False,
        verify_branch="ossie-verify/ab",
        verify_tag="ossie-verify-ab",
        failed_right="push_commit",
        cause="write_denied",
    )


async def _make_connection(client: AsyncClient) -> str:
    await client.post(
        "/api/secrets",
        json={"slug": "gh", "label": "Jeton", "category": "github", "value": GOOD_TOKEN},
    )
    response = await client.post(
        "/api/connections",
        json={
            "label": "GitHub",
            "forge": "github",
            "url": "https://github.com",
            "secret_slug": "gh",
        },
    )
    assert response.status_code == 201, response.text
    body = (await client.get("/api/connections")).json()
    return body["connections"][0]["id"]


@pytest.fixture
async def admin_client(client: AsyncClient, app: FastAPI) -> AsyncClient:
    wire_fake_idp(app, fake_github_app())
    await bootstrap_admin(client)
    return client


async def test_creation_apres_cinq_droits_enregistre_l_espace(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client)
    wire_git_probe(app, _ok_probe())
    response = await admin_client.post(
        "/api/spaces", json={"name": "modele", "connection_id": connection_id, "repo_url": REPO}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "modele"
    assert body["probe"]["ok"] is True
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 1


async def test_un_droit_en_echec_refuse_et_nomme_le_droit(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client)
    wire_git_probe(app, _ko_probe())
    response = await admin_client.post(
        "/api/spaces", json={"name": "modele", "connection_id": connection_id, "repo_url": REPO}
    )
    assert response.status_code == 400
    body = response.json()
    assert body["error"] == "space_probe_failed"
    assert body["error_args"]["right"] == "push_commit"
    assert body["error_args"]["cause"] == "write_denied"
    # Rien n'est enregistré.
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 0


async def test_nom_deja_pris_refuse(admin_client: AsyncClient, app: FastAPI) -> None:
    connection_id = await _make_connection(admin_client)
    wire_git_probe(app, _ok_probe())
    await admin_client.post(
        "/api/spaces", json={"name": "modele", "connection_id": connection_id, "repo_url": REPO}
    )
    response = await admin_client.post(
        "/api/spaces",
        json={"name": "modele", "connection_id": connection_id, "repo_url": REPO + "-2"},
    )
    assert response.status_code == 409
    assert response.json()["error"] == "space_name_taken"


async def test_meme_depot_refuse_en_nommant_l_espace(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client)
    wire_git_probe(app, _ok_probe())
    await admin_client.post(
        "/api/spaces", json={"name": "premier", "connection_id": connection_id, "repo_url": REPO}
    )
    response = await admin_client.post(
        "/api/spaces", json={"name": "second", "connection_id": connection_id, "repo_url": REPO}
    )
    assert response.status_code == 409
    body = response.json()
    assert body["error"] == "space_repo_taken"
    assert body["error_args"]["space"] == "premier"


async def test_reprouver_met_a_jour_l_etat(admin_client: AsyncClient, app: FastAPI) -> None:
    connection_id = await _make_connection(admin_client)
    wire_git_probe(app, _ok_probe())
    await admin_client.post(
        "/api/spaces", json={"name": "modele", "connection_id": connection_id, "repo_url": REPO}
    )
    space_id = await db_fetchval(app, "SELECT id FROM git_spaces")
    wire_git_probe(app, _ko_probe())
    response = await admin_client.post(f"/api/spaces/{space_id}/probe")
    assert response.status_code == 200
    assert response.json()["ok"] is False
    status = await db_fetchval(app, "SELECT last_probe_status FROM git_spaces")
    assert status == "error"


async def test_suppression_espace_ne_touche_pas_au_depot(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client)
    wire_git_probe(app, _ok_probe())
    await admin_client.post(
        "/api/spaces", json={"name": "modele", "connection_id": connection_id, "repo_url": REPO}
    )
    space_id = await db_fetchval(app, "SELECT id FROM git_spaces")
    response = await admin_client.delete(f"/api/spaces/{space_id}")
    assert response.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 0


async def test_supprimer_connexion_utilisee_refuse_avec_les_espaces(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client)
    wire_git_probe(app, _ok_probe())
    await admin_client.post(
        "/api/spaces", json={"name": "modele", "connection_id": connection_id, "repo_url": REPO}
    )
    response = await admin_client.delete(f"/api/connections/{connection_id}")
    assert response.status_code == 409
    body = response.json()
    assert body["error"] == "connection_in_use"
    assert body["error_args"]["spaces"] == ["modele"]


async def test_champ_invalide_refuse(admin_client: AsyncClient) -> None:
    response = await admin_client.post(
        "/api/spaces", json={"name": "", "connection_id": "pas-un-uuid", "repo_url": "x"}
    )
    assert response.status_code == 400
    fields = response.json()["error_args"]["fields"]
    assert "space_name_required" in fields
    assert "connection_required" in fields
    assert "repo_url_invalid" in fields


@pytest.fixture
async def user_client(admin_client: AsyncClient, app: FastAPI) -> AsyncIterator[AsyncClient]:
    await create_plain_user(app, "simple@example.org", "mot-de-passe-simple")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as second:
        await login(second, "simple@example.org", "mot-de-passe-simple")
        yield second


async def test_non_admin_refus_403(user_client: AsyncClient) -> None:
    # Droits par espace : la liste est filtrée (vide sans aucun droit), plus refusée.
    listing = await user_client.get("/api/spaces")
    assert listing.status_code == 200
    assert listing.json()["spaces"] == []
    creation = await user_client.post(
        "/api/spaces",
        json={"name": "x", "connection_id": str(uuid.uuid4()), "repo_url": REPO},
    )
    assert creation.status_code == 403


# --- Slug de l'espace : saisi (déduit du libellé côté écran), validé, unique ----


async def test_slug_fourni_enregistre(admin_client: AsyncClient, app: FastAPI) -> None:
    wire_git_probe(app, _ok_probe())
    connection_id = await _make_connection(admin_client)
    created = await admin_client.post(
        "/api/spaces",
        json={
            "name": "Colis 21",
            "slug": "colis",
            "connection_id": connection_id,
            "repo_url": REPO,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["slug"] == "colis"
    listing = (await admin_client.get("/api/spaces")).json()["spaces"]
    assert listing[0]["slug"] == "colis"


async def test_slug_absent_deduit_du_nom(admin_client: AsyncClient, app: FastAPI) -> None:
    wire_git_probe(app, _ok_probe())
    connection_id = await _make_connection(admin_client)
    created = await admin_client.post(
        "/api/spaces", json={"name": "Colis 21", "connection_id": connection_id, "repo_url": REPO}
    )
    assert created.json()["slug"] == "colis-21"


async def test_slug_invalide_refuse_avant_l_epreuve(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    wire_git_probe(app, _ko_probe())  # ne doit pas être atteinte
    connection_id = await _make_connection(admin_client)
    response = await admin_client.post(
        "/api/spaces",
        json={"name": "X", "slug": "Pas Valide", "connection_id": connection_id, "repo_url": REPO},
    )
    assert response.status_code == 400
    assert "space_slug_invalid" in response.json()["error_args"]["fields"]


async def test_slug_deja_pris_refuse(admin_client: AsyncClient, app: FastAPI) -> None:
    wire_git_probe(app, _ok_probe())
    connection_id = await _make_connection(admin_client)
    await admin_client.post(
        "/api/spaces",
        json={"name": "Premier", "slug": "colis", "connection_id": connection_id, "repo_url": REPO},
    )
    second = await admin_client.post(
        "/api/spaces",
        json={
            "name": "Second",
            "slug": "colis",
            "connection_id": connection_id,
            "repo_url": REPO + "-2",
        },
    )
    assert second.status_code == 409
    assert second.json()["error"] == "space_slug_taken"


def test_url_de_depot_sans_identifiant_integre() -> None:
    from ossie_studio.spaces.forms import normalize_repo_url

    assert (
        normalize_repo_url(" https://pickupsa@dev.azure.com/pickupsa/Pickup/_git/Colis21/ ")
        == "https://dev.azure.com/pickupsa/Pickup/_git/Colis21"
    )
    assert normalize_repo_url("https://github.com/o/r.git") == "https://github.com/o/r.git"


@pytest.mark.parametrize(
    ("connection", "repo"),
    [
        ("https://github.com", "https://github.com/org/depot"),
        ("https://github.com", "https://github.com/org/depot.git"),
        ("https://github.com/", "https://GitHub.com/org/depot/"),
        ("https://ghe.exemple.fr", "https://ghe.exemple.fr/org/depot"),
        ("https://gitlab.exemple.fr", "https://gitlab.exemple.fr/groupe/sous/projet.git"),
        ("https://dev.azure.com/org", "https://dev.azure.com/org/Projet/_git/depot"),
        ("https://dev.azure.com/org", "https://dev.azure.com/Org/Projet/_git/depot"),
        ("https://github.com:443", "https://github.com/org/depot"),
    ],
)
def test_depot_sous_la_connexion_accepte(connection: str, repo: str) -> None:
    from ossie_studio.spaces.forms import is_repo_under_connection, normalize_repo_url

    assert is_repo_under_connection(normalize_repo_url(repo), connection)


@pytest.mark.parametrize(
    ("connection", "repo"),
    [
        ("https://github.com", "https://hote-de-bob.example/x.git"),
        ("https://github.com", "https://github.com.exemple.fr/org/depot"),
        ("https://github.com", "http://github.com/org/depot"),
        ("https://github.com", "https://github.com:8443/org/depot"),
        ("https://github.com", "http://127.0.0.1:8080/x.git"),
        ("https://github.com", "https://github.com"),
        ("https://dev.azure.com/org", "https://dev.azure.com/autre-org/P/_git/d"),
        ("https://dev.azure.com/org", "https://dev.azure.com/organisation/P/_git/d"),
        ("https://dev.azure.com/org", "https://dev.azure.com/org/../autre/P/_git/d"),
    ],
)
def test_depot_hors_de_la_connexion_refuse(connection: str, repo: str) -> None:
    """Ticket d1a2c1c4 : le jeton de la connexion ne part que vers sa forge."""
    from ossie_studio.spaces.forms import is_repo_under_connection, normalize_repo_url

    assert not is_repo_under_connection(normalize_repo_url(repo), connection)


def _probe_spy(app: FastAPI) -> list[str]:
    """Sonde factice qui retient les adresses vers lesquelles elle serait partie."""
    called: list[str] = []

    async def _probe(repo_url: str, *, username: str, token: str | None) -> ProbeResult:
        called.append(repo_url)
        return _ok_probe()

    app.state.git_probe = _probe
    return called


async def test_creation_sur_un_hote_hors_de_la_connexion_refusee_sans_sonde(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Ticket d1a2c1c4 : une adresse de dépôt hors de l'adresse de la connexion est
    refusée (400) avant tout appel sortant — le jeton ne part pas — et rien n'est
    enregistré."""
    connection_id = await _make_connection(admin_client)
    called = _probe_spy(app)
    for repo in ("https://hote-de-bob.example/x.git", "https://github.com.exemple.fr/a/b"):
        response = await admin_client.post(
            "/api/spaces", json={"name": "x", "connection_id": connection_id, "repo_url": repo}
        )
        assert response.status_code == 400, response.text
        assert response.json()["error"] == "invalid_request"
        assert response.json()["error_args"]["fields"] == ["repo_url_invalid"]
    assert called == []
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 0
    # L'adresse de la forge de la connexion passe toujours.
    ok = await admin_client.post(
        "/api/spaces", json={"name": "x", "connection_id": connection_id, "repo_url": REPO}
    )
    assert ok.status_code == 201, ok.text
    assert called == [REPO]


async def test_reprouver_un_espace_hors_de_sa_connexion_refuse_sans_sonde(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Ticket d1a2c1c4 : un espace déjà enregistré dont l'adresse n'est pas sous celle
    de sa connexion ne fait pas partir le jeton à la nouvelle épreuve (refus nommé)."""
    connection_id = await _make_connection(admin_client)
    called = _probe_spy(app)
    created = await admin_client.post(
        "/api/spaces", json={"name": "x", "connection_id": connection_id, "repo_url": REPO}
    )
    assert created.status_code == 201, created.text
    space_id = await db_fetchval(app, "SELECT id FROM git_spaces")
    # Un espace enregistré avant la correction, avec une adresse libre.
    await db_fetchval(
        app,
        "UPDATE git_spaces SET repo_url = 'https://hote-de-bob.example/x.git' RETURNING 1",
    )
    called.clear()
    response = await admin_client.post(f"/api/spaces/{space_id}/probe")
    assert response.status_code == 400, response.text
    assert response.json()["error_args"]["fields"] == ["repo_url_invalid"]
    assert called == []


# --- Un dépôt, un espace, quelle que soit la forme de son adresse (ticket 2636e3cf) --------


_GH = ("github", "https://github.com")
_GL = ("gitlab", "https://gitlab.exemple.fr")
_AZ = ("azure_devops", "https://dev.azure.com/org")


@pytest.mark.parametrize(
    ("forge", "connection", "first", "second"),
    [
        (*_GH, "https://github.com/org/modele", "https://github.com/org/modele.git"),
        (*_GH, "https://GitHub.com/Org/Modele", "https://github.com/org/modele"),
        (*_GL, "https://gitlab.exemple.fr/g/s/p.git", "https://GITLAB.exemple.fr/G/S/P"),
        (*_AZ, "https://dev.azure.com/org/depot/_git/depot", "https://dev.azure.com/org/_git/depot"),
        (
            *_AZ,
            "https://dev.azure.com/org/Mon%20Projet/_git/d",
            "https://dev.azure.com/Org/mon projet/_git/D",
        ),
    ],
)
def test_meme_depot_sous_deux_formes_meme_identite(
    forge: str, connection: str, first: str, second: str
) -> None:
    """Critères 1 à 3 : `.git`, casse de l'hôte et du chemin, forme courte Azure."""
    from ossie_studio.spaces.forms import normalize_repo_url, repo_identity

    one = repo_identity(normalize_repo_url(first), connection, forge)
    assert one is not None
    assert one == repo_identity(normalize_repo_url(second), connection, forge)


@pytest.mark.parametrize(
    ("forge", "connection", "first", "second"),
    [
        (*_GH, "https://github.com/org/modele", "https://github.com/org/autre"),
        (*_GH, "https://github.com/org/modele", "https://github.com/autre-org/modele"),
        (*_AZ, "https://dev.azure.com/org/P1/_git/d", "https://dev.azure.com/org/P2/_git/d"),
        (*_AZ, "https://dev.azure.com/org/P/_git/d", "https://dev.azure.com/org/_git/d"),
    ],
)
def test_depots_differents_identites_differentes(
    forge: str, connection: str, first: str, second: str
) -> None:
    """Critère 4 : deux dépôts différents de la même forge restent distincts (le projet
    Azure compte ; la forme courte vaut le projet du même nom que le dépôt)."""
    from ossie_studio.spaces.forms import repo_identity

    assert repo_identity(first, connection, forge) != repo_identity(second, connection, forge)


@pytest.mark.parametrize(
    "second", [REPO + ".git", "https://GitHub.com/Acme/App", "https://github.com/acme/app/"]
)
async def test_meme_depot_autre_forme_refuse_en_nommant_l_espace(
    admin_client: AsyncClient, app: FastAPI, second: str
) -> None:
    """Critères 1 et 2 : le même dépôt saisi sous une autre forme → 409
    `space_repo_taken` avec le nom du premier espace ; rien n'est enregistré."""
    connection_id = await _make_connection(admin_client)
    wire_git_probe(app, _ok_probe())
    first = await admin_client.post(
        "/api/spaces", json={"name": "premier", "connection_id": connection_id, "repo_url": REPO}
    )
    assert first.status_code == 201, first.text
    response = await admin_client.post(
        "/api/spaces", json={"name": "second", "connection_id": connection_id, "repo_url": second}
    )
    assert response.status_code == 409, response.text
    assert response.json() == {"error": "space_repo_taken", "error_args": {"space": "premier"}}
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 1


async def test_depot_deja_pris_refuse_avant_la_sonde(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Ticket 921333b4 : la sonde des droits écrit sur la forge (branche et commit
    d'essai) ; un dépôt déjà rattaché est refusé avant elle. Dépôt libre : sondé."""
    connection_id = await _make_connection(admin_client)
    called = _probe_spy(app)
    first = await admin_client.post(
        "/api/spaces", json={"name": "premier", "connection_id": connection_id, "repo_url": REPO}
    )
    assert first.status_code == 201, first.text
    for name, url in (("second", REPO), ("troisieme", REPO + ".git")):
        response = await admin_client.post(
            "/api/spaces", json={"name": name, "connection_id": connection_id, "repo_url": url}
        )
        assert response.status_code == 409, response.text
        assert response.json() == {"error": "space_repo_taken", "error_args": {"space": "premier"}}
    assert len(called) == 1  # la seule sonde : celle du premier espace
    free = {"name": "libre", "connection_id": connection_id, "repo_url": REPO + "-2"}
    created = await admin_client.post("/api/spaces", json=free)
    assert created.status_code == 201, created.text
    assert len(called) == 2


async def test_autre_depot_de_la_meme_forge_accepte(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Critère 4 : un autre dépôt de la même forge se rattache."""
    connection_id = await _make_connection(admin_client)
    wire_git_probe(app, _ok_probe())
    for name, url in (("premier", REPO), ("second", REPO + "-bis.git")):
        response = await admin_client.post(
            "/api/spaces", json={"name": name, "connection_id": connection_id, "repo_url": url}
        )
        assert response.status_code == 201, response.text


async def test_deux_creations_simultanees_du_meme_depot_une_seule_reussit(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Critère 5 : deux créations simultanées du même dépôt sous deux formes."""
    connection_id = await _make_connection(admin_client)

    async def slow_probe(repo_url: str, *, username: str, token: str | None) -> ProbeResult:
        await asyncio.sleep(0.2)  # les deux demandes passent la sonde avant d'enregistrer
        return _ok_probe()

    app.state.git_probe = slow_probe
    responses = await asyncio.gather(
        *(
            admin_client.post(
                "/api/spaces", json={"name": name, "connection_id": connection_id, "repo_url": url}
            )
            for name, url in (("premier", REPO), ("second", REPO + ".git"))
        )
    )
    assert sorted(r.status_code for r in responses) == [201, 409]
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 1
