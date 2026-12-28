from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.spaces.git_probe import ProbeResult
from tests.conftest import (
    ADMIN_EMAIL,
    bootstrap_admin,
    create_plain_user,
    db_fetch,
    db_fetchrow,
    db_fetchval,
    login,
    wire_fake_idp,
    wire_git_probe,
)
from tests.fake_forge import GITHUB_LOGIN, GOOD_TOKEN, fake_github_app
from tests.space_connection_helpers import insert_connection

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


async def _make_connection(client: AsyncClient, app: FastAPI) -> str:
    """La connexion personnelle de l'administrateur, à copier dans les espaces qu'il crée.
    Rangée directement, sans espace, comme celles d'avant le ticket 88bc0595 : l'API exige
    désormais un espace, et ces tests créent justement le premier."""
    await client.post(
        "/api/secrets",
        json={"slug": "gh", "label": "Jeton", "category": "github", "value": GOOD_TOKEN},
    )
    async with app.state.pool.acquire() as conn:
        created = await insert_connection(
            conn, secret_slug="gh", owner_email=ADMIN_EMAIL, identity=GITHUB_LOGIN
        )
    return str(created)


@pytest.fixture
async def admin_client(client: AsyncClient, app: FastAPI) -> AsyncClient:
    wire_fake_idp(app, fake_github_app())
    await bootstrap_admin(client)
    return client


async def test_creation_apres_cinq_droits_enregistre_l_espace(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client, app)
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
    connection_id = await _make_connection(admin_client, app)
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
    connection_id = await _make_connection(admin_client, app)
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
    connection_id = await _make_connection(admin_client, app)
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
    connection_id = await _make_connection(admin_client, app)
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
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    await admin_client.post(
        "/api/spaces", json={"name": "modele", "connection_id": connection_id, "repo_url": REPO}
    )
    space_id = await db_fetchval(app, "SELECT id FROM git_spaces")
    response = await admin_client.delete(f"/api/spaces/{space_id}")
    assert response.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 0


async def test_supprimer_la_connexion_copiee_ne_coupe_pas_l_espace(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Ticket fd8c350e : la création copie la connexion choisie dans l'espace. La connexion
    d'origine se supprime librement ; celle de l'espace, qui sert son dépôt, ne se supprime
    pas (refus nommé)."""
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    created = await admin_client.post(
        "/api/spaces", json={"name": "modele", "connection_id": connection_id, "repo_url": REPO}
    )
    assert created.status_code == 201, created.text
    space_id = created.json()["id"]
    assert (await admin_client.delete(f"/api/connections/{connection_id}")).status_code == 204
    listed = await admin_client.get(f"/api/spaces/{space_id}/connections")
    (repo,) = listed.json()["forges"]
    assert (repo["is_repo"], repo["slug"], repo["url"]) == (True, "github", "https://github.com")
    response = await admin_client.delete(f"/api/spaces/{space_id}/connections/forges/{repo['id']}")
    assert response.status_code == 409
    assert response.json() == {
        "error": "connection_in_use",
        "error_args": {"count": 1, "spaces": "modele"},
    }
    reprobed = await admin_client.post(f"/api/spaces/{space_id}/probe")
    assert (reprobed.status_code, reprobed.json()["ok"]) == (200, True)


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
    connection_id = await _make_connection(admin_client, app)
    created = await admin_client.post(
        "/api/spaces",
        json={
            "name": "Shop Backend",
            "slug": "stock",
            "connection_id": connection_id,
            "repo_url": REPO,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["slug"] == "stock"
    listing = (await admin_client.get("/api/spaces")).json()["spaces"]
    assert listing[0]["slug"] == "stock"


async def test_slug_absent_deduit_du_nom(admin_client: AsyncClient, app: FastAPI) -> None:
    wire_git_probe(app, _ok_probe())
    connection_id = await _make_connection(admin_client, app)
    created = await admin_client.post(
        "/api/spaces",
        json={"name": "Shop Backend", "connection_id": connection_id, "repo_url": REPO},
    )
    assert created.json()["slug"] == "shop-backend"


async def test_slug_invalide_refuse_avant_l_epreuve(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    wire_git_probe(app, _ko_probe())  # ne doit pas être atteinte
    connection_id = await _make_connection(admin_client, app)
    response = await admin_client.post(
        "/api/spaces",
        json={"name": "X", "slug": "Pas Valide", "connection_id": connection_id, "repo_url": REPO},
    )
    assert response.status_code == 400
    assert "space_slug_invalid" in response.json()["error_args"]["fields"]


async def test_slug_deja_pris_refuse(admin_client: AsyncClient, app: FastAPI) -> None:
    wire_git_probe(app, _ok_probe())
    connection_id = await _make_connection(admin_client, app)
    await admin_client.post(
        "/api/spaces",
        json={"name": "Premier", "slug": "stock", "connection_id": connection_id, "repo_url": REPO},
    )
    second = await admin_client.post(
        "/api/spaces",
        json={
            "name": "Second",
            "slug": "stock",
            "connection_id": connection_id,
            "repo_url": REPO + "-2",
        },
    )
    assert second.status_code == 409
    assert second.json()["error"] == "space_slug_taken"


def test_url_de_depot_sans_identifiant_integre() -> None:
    from ossie_studio.spaces.forms import normalize_repo_url

    assert (
        normalize_repo_url(" https://acmecorp@dev.azure.com/acmecorp/Acme/_git/ShopBackend/ ")
        == "https://dev.azure.com/acmecorp/Acme/_git/ShopBackend"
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
        # Décision de Gael du 11/12/2026 (ticket e096c6c5) : ces formes restent refusées,
        # le jeton ne part jamais vers un autre hôte que celui de la connexion.
        ("https://github.com", "https://www.github.com/org/depot"),
        ("https://dev.azure.com/org", "https://org.visualstudio.com/P/_git/d"),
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
    enregistré. Décision de Gael du 11/12/2026 (ticket e096c6c5) : le refus a son propre
    champ, `repo_url_outside_connection`, avec l'adresse de la connexion pour le message ;
    une adresse qui n'est pas en http(s) garde `repo_url_invalid`."""
    connection_id = await _make_connection(admin_client, app)
    called = _probe_spy(app)
    for repo in (
        "https://hote-de-bob.example/x.git",
        "https://github.com.exemple.fr/a/b",
        "https://www.github.com/org/depot",
    ):
        response = await admin_client.post(
            "/api/spaces", json={"name": "x", "connection_id": connection_id, "repo_url": repo}
        )
        assert response.status_code == 400, response.text
        assert response.json()["error"] == "invalid_request"
        assert response.json()["error_args"] == {
            "fields": ["repo_url_outside_connection"],
            "connection_url": "https://github.com",
        }
    not_http = await admin_client.post(
        "/api/spaces",
        json={"name": "x", "connection_id": connection_id, "repo_url": "ftp://github.com/a/b"},
    )
    assert not_http.status_code == 400, not_http.text
    assert not_http.json()["error_args"]["fields"] == ["repo_url_invalid"]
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
    connection_id = await _make_connection(admin_client, app)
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
    assert response.json()["error_args"]["fields"] == ["repo_url_outside_connection"]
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
        (
            *_AZ,
            "https://dev.azure.com/org/depot/_git/depot",
            "https://dev.azure.com/org/_git/depot",
        ),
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
    connection_id = await _make_connection(admin_client, app)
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
    connection_id = await _make_connection(admin_client, app)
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
    connection_id = await _make_connection(admin_client, app)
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
    connection_id = await _make_connection(admin_client, app)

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


# --- Suppression : `spaces:delete` par espace, et audit (décision de Gael, ticket 19a24032)


async def _person(app: FastAPI, email: str, caps: list[str]) -> uuid.UUID:
    """Une personne dont le profil personnel porte `caps` (aucune équipe)."""
    await create_plain_user(app, email, "mot-de-passe-simple")
    async with app.state.pool.acquire() as conn:
        profile_id = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            f"profil {email}",
            caps,
        )
        user_id = await conn.fetchval(
            "UPDATE users SET profile_id = $2 WHERE email = $1 RETURNING id", email, profile_id
        )
    assert isinstance(user_id, uuid.UUID)
    return user_id


async def _own_connection(app: FastAPI, model_id: str, owner_id: uuid.UUID) -> str:
    """La connexion personnelle de `owner_id`, copiée de celle de l'administrateur : une
    connexion personnelle ne se partage plus (ticket d6c0e8f2), chacun crée un espace avec
    la sienne."""
    async with app.state.pool.acquire() as conn:
        created = await conn.fetchval(
            "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
            "last_status, owner_id) SELECT label, slug || '-perso', forge, url, secret_slug, "
            "identity, last_status, $2 FROM connections WHERE id = $1 RETURNING id",
            uuid.UUID(model_id),
            owner_id,
        )
    return str(created)


async def _space_by(client: AsyncClient, connection_id: str, name: str) -> str:
    response = await client.post(
        "/api/spaces",
        json={"name": name, "connection_id": connection_id, "repo_url": f"{REPO}-{name}"},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


@asynccontextmanager
async def _as(app: FastAPI, email: str) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        await login(other, email, "mot-de-passe-simple")
        yield other


async def _space_audit_count(app: FastAPI, action: str) -> object:
    return await db_fetchval(
        app,
        "SELECT count(*) FROM audit_log WHERE object_type = 'space' AND action = $1",
        action,
    )


async def test_suppression_avec_spaces_create_et_lecture_refusee_403(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Le défaut du ticket : `spaces:create`, même avec la lecture, ne supprime plus."""
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    space_id = await _space_by(admin_client, connection_id, "modele")
    await _person(app, "createur@example.org", ["spaces:read", "spaces:create"])
    async with _as(app, "createur@example.org") as other:
        response = await other.delete(f"/api/spaces/{space_id}")
    assert response.status_code == 403
    assert response.json()["error"] == "forbidden"
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 1
    assert await _space_audit_count(app, "deleted") == 0


async def test_suppression_ecrit_une_ligne_d_audit_sans_identifiant_dans_l_adresse(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    space_id = await _space_by(admin_client, connection_id, "modele")
    # Un espace ancien a pu garder un identifiant dans son adresse : la ligne ne le recopie pas.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE git_spaces SET repo_url = 'https://moi@github.com/acme/app-modele' "
            "WHERE id = $1",
            uuid.UUID(space_id),
        )
    response = await admin_client.delete(f"/api/spaces/{space_id}")
    assert response.status_code == 204
    row = await db_fetchrow(
        app,
        "SELECT actor_label, object_id, object_label, detail FROM audit_log "
        "WHERE object_type = 'space' AND action = 'deleted'",
    )
    assert row is not None
    assert row["object_id"] == space_id
    assert row["object_label"] == "modele"
    assert row["actor_label"].endswith("gael@example.org")
    assert row["detail"]["repo_url"] == "https://github.com/acme/app-modele"


async def test_suppression_espace_inconnu_404_sans_audit(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    response = await admin_client.delete(f"/api/spaces/{uuid.uuid4()}")
    assert response.status_code == 404
    assert response.json()["error"] == "space_not_found"
    assert await _space_audit_count(app, "deleted") == 0


def _plant_copies(app: FastAPI, space_id: str) -> tuple[Path, Path]:
    """Les copies locales d'un espace : clone d'une branche, vue d'une personne, code
    descendu d'une source. Rend les dossiers de l'espace sur les deux volumes."""
    space = uuid.UUID(space_id)
    copy = app.state.workdir_manager.copy_dir(space, "main")
    view = copy.parent / "main.views" / str(uuid.uuid4())
    source = app.state.source_downloader.source_path(space, "api")
    for folder in (copy, view, source):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "fichier.txt").write_text("x", encoding="utf-8")
    return copy.parent, source.parent


async def test_suppression_retire_les_copies_locales_sans_suivre_de_lien(
    admin_client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    """Ticket d26bd25a : après la suppression validée, les copies de l'espace quittent les
    volumes (clones, vues, code descendu) ; un lien qu'elles contiennent est retiré comme
    lien, sa cible reste ; les copies d'un autre espace et une suppression refusée ne
    retirent rien."""
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    space_id = await _space_by(admin_client, connection_id, "modele")
    other_id = await _space_by(admin_client, connection_id, "autre")
    work, sources = _plant_copies(app, space_id)
    other_work, other_sources = _plant_copies(app, other_id)
    outside = tmp_path / "hors-volume"
    outside.mkdir()
    (outside / "garde.txt").write_text("garde", encoding="utf-8")
    (work / "main" / "lien").symlink_to(outside / "garde.txt")
    (work / "dossier-lie").symlink_to(outside)

    await _person(app, "createur@example.org", ["spaces:read", "spaces:create"])
    async with _as(app, "createur@example.org") as other:
        assert (await other.delete(f"/api/spaces/{space_id}")).status_code == 403
    assert (await admin_client.delete(f"/api/spaces/{uuid.uuid4()}")).status_code == 404
    assert work.is_dir() and sources.is_dir()

    response = await admin_client.delete(f"/api/spaces/{space_id}")
    assert response.status_code == 204
    assert not work.exists() and not sources.exists()
    assert (outside / "garde.txt").read_text(encoding="utf-8") == "garde"
    assert other_work.is_dir() and other_sources.is_dir()


async def test_suppression_reussie_meme_si_une_copie_ne_part_pas(
    admin_client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 3 : un retrait du disque qui échoue (fichier verrouillé) est journalisé sans
    faire échouer la suppression de l'espace."""
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    space_id = await _space_by(admin_client, connection_id, "modele")
    work, _sources = _plant_copies(app, space_id)
    locked = str(work / "main" / "fichier.txt")
    monkeypatch.setattr("ossie_studio.spaces.workdir.remove_tree", lambda _path: [locked])
    warnings: list[tuple[str, dict[str, object]]] = []

    class _Spy:
        def warning(self, event: str, **kw: object) -> None:
            warnings.append((event, kw))

    # Les journaux du module sont mis en cache à la première utilisation : espion direct.
    monkeypatch.setattr("ossie_studio.api.spaces.log", _Spy())
    response = await admin_client.delete(f"/api/spaces/{space_id}")
    assert response.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 0
    assert [(event, kw["volume"], kw["paths"]) for event, kw in warnings] == [
        ("space_copies_left", "work", [locked])
    ]


async def test_creation_ecrit_une_ligne_d_audit_et_fait_du_createur_l_administrateur(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    space_id = await _space_by(admin_client, connection_id, "modele")
    row = await db_fetchrow(
        app,
        "SELECT object_id, object_label, detail FROM audit_log "
        "WHERE object_type = 'space' AND action = 'created'",
    )
    assert row is not None
    assert (row["object_id"], row["object_label"]) == (space_id, "modele")
    assert row["detail"]["repo_url"] == f"{REPO}-modele"
    rights = await db_fetch(
        app,
        "SELECT u.email, r.right_key FROM space_user_rights r JOIN users u ON u.id = r.user_id "
        "WHERE r.space_id = $1 ORDER BY r.right_key",
        uuid.UUID(space_id),
    )
    assert [(r["email"], r["right_key"]) for r in rights] == [
        ("gael@example.org", "spaces:admin"),
        ("gael@example.org", "spaces:delete"),
    ]


async def test_creation_sonde_en_echec_ni_audit_ni_droits(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ko_probe())
    response = await admin_client.post(
        "/api/spaces", json={"name": "modele", "connection_id": connection_id, "repo_url": REPO}
    )
    assert response.status_code == 400
    assert await _space_audit_count(app, "created") == 0
    assert await db_fetchval(app, "SELECT count(*) FROM space_user_rights") == 0


async def test_createur_supprime_son_espace_mais_pas_celui_d_un_autre(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    other_space = await _space_by(admin_client, connection_id, "autre")
    creator_id = await _person(app, "createur@example.org", ["spaces:read", "spaces:create"])
    own = await _own_connection(app, connection_id, creator_id)
    async with _as(app, "createur@example.org") as creator:
        mine = await _space_by(creator, own, "mien")
        spaces = (await creator.get("/api/spaces")).json()["spaces"]
        me = (await creator.get(f"/api/spaces/{mine}/me")).json()["capabilities"]
        refused = await creator.delete(f"/api/spaces/{other_space}")
        allowed = await creator.delete(f"/api/spaces/{mine}")
    assert {s["id"]: s["my_rights"] for s in spaces} == {
        mine: ["spaces:admin", "spaces:delete"],
        other_space: [],
    }
    assert {"spaces:admin", "spaces:delete"} <= set(me)
    assert refused.status_code == 403
    assert allowed.status_code == 204
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 1


async def test_createur_sans_lecture_ne_supprime_pas_son_espace(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Supprimer exige aussi de voir l'espace : le créateur sans `spaces:read` garde son
    droit de suppression sans pouvoir s'en servir."""
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    creator_id = await _person(app, "aveugle@example.org", ["spaces:create"])
    own = await _own_connection(app, connection_id, creator_id)
    async with _as(app, "aveugle@example.org") as creator:
        mine = await _space_by(creator, own, "mien")
        response = await creator.delete(f"/api/spaces/{mine}")
    assert response.status_code == 403
    assert await db_fetchval(app, "SELECT count(*) FROM git_spaces") == 1


async def test_admin_global_supprime_un_espace_sans_createur_connu(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    """Espace d'avant le ticket 19a24032 : aucune ligne de droits ; l'administrateur
    global le supprime, et la liste le lui dit."""
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    space_id = await _space_by(admin_client, connection_id, "ancien")
    async with app.state.pool.acquire() as conn:
        await conn.execute("DELETE FROM space_user_rights")
    spaces = (await admin_client.get("/api/spaces")).json()["spaces"]
    assert spaces[0]["my_rights"] == ["spaces:admin", "spaces:delete"]
    assert (await admin_client.delete(f"/api/spaces/{space_id}")).status_code == 204


# --- Relancer la sonde (décision de Gael du 11/12/2026, ticket ff8b024b) ----------------
# « spaces:read + spaces:admin sur l'espace » : la relance écrit une branche et un tag sur
# la forge avec le jeton de l'espace, c'est un geste d'administration de cet espace.


async def test_relance_de_la_sonde_avec_spaces_create_seul_refusee_403(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    space_id = await _space_by(admin_client, connection_id, "modele")
    called = _probe_spy(app)
    await _person(app, "createur@example.org", ["spaces:read", "spaces:create"])
    async with _as(app, "createur@example.org") as other:
        response = await other.post(f"/api/spaces/{space_id}/probe")
    assert response.status_code == 403
    assert called == []


async def test_relance_de_la_sonde_par_l_administrateur_de_cet_espace_seulement(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    # Le créateur administre l'espace qu'il crée (ticket 19a24032), pas les autres.
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    theirs = await _space_by(admin_client, connection_id, "autre")
    creator_id = await _person(app, "createur@example.org", ["spaces:read", "spaces:create"])
    own = await _own_connection(app, connection_id, creator_id)
    async with _as(app, "createur@example.org") as creator:
        mine = await _space_by(creator, own, "mien")
        called = _probe_spy(app)
        allowed = await creator.post(f"/api/spaces/{mine}/probe")
        refused = await creator.post(f"/api/spaces/{theirs}/probe")
    assert allowed.status_code == 200, allowed.text
    assert refused.status_code == 403
    assert called == [f"{REPO}-mien"]


async def test_relance_de_la_sonde_sans_lecture_refusee_meme_sur_son_espace(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    connection_id = await _make_connection(admin_client, app)
    wire_git_probe(app, _ok_probe())
    creator_id = await _person(app, "aveugle@example.org", ["spaces:create"])
    own = await _own_connection(app, connection_id, creator_id)
    async with _as(app, "aveugle@example.org") as creator:
        mine = await _space_by(creator, own, "mien")
        called = _probe_spy(app)
        response = await creator.post(f"/api/spaces/{mine}/probe")
    assert response.status_code == 403
    assert called == []
