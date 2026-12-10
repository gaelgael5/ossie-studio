"""Back-office des compagnons (ticket b4ebfb45) : réglage au niveau de l'application,
acceptation (jamais par défaut, jamais réglage incomplet), droits, retrait qui coupe
les conversations en cours sans toucher aux liaisons, secret jamais rendu."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import GITHUB_COPILOT
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bootstrap_admin, login
from tests.test_companions import FakeRuntime, _browser, _events, _ready, _say

ADMIN = "/api/admin/companions"


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


SECRET_VALUE = "valeur-du-secret-oauth-0123456789"


async def _admin(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    await login(client, ADMIN_EMAIL, ADMIN_PASSWORD)


async def _oauth_secret(client: AsyncClient, slug: str = "gh-app") -> str:
    response = await client.post(
        "/api/secrets",
        json={
            "slug": slug,
            "label": "App GitHub",
            "category": "github_oauth",
            "value": SECRET_VALUE,
        },
    )
    assert response.status_code == 201, response.text
    return slug


def _copilot(body: dict[str, object]) -> dict[str, object]:
    companions = body["companions"]
    assert isinstance(companions, list)
    return next(c for c in companions if c["id"] == GITHUB_COPILOT)


async def _configure(client: AsyncClient) -> None:
    slug = await _oauth_secret(client)
    response = await client.put(
        f"{ADMIN}/{GITHUB_COPILOT}/settings", json={"client_id": "Iv1.abc", "secret_slug": slug}
    )
    assert response.status_code == 200, response.text


async def _accept(client: AsyncClient, accepted: bool = True) -> dict[str, object]:
    response = await client.put(f"{ADMIN}/{GITHUB_COPILOT}/acceptance", json={"accepted": accepted})
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


# --- Liste et réglage ------------------------------------------------------------------


async def test_par_defaut_aucun_compagnon_accepte(client: AsyncClient) -> None:
    await _admin(client)
    body = (await client.get(ADMIN)).json()
    copilot = _copilot(body)
    assert copilot["accepted"] is False
    assert copilot["missing"] == [
        "companion_client_id_required",
        "companion_client_secret_required",
    ]
    assert copilot["callback_url"] == "http://test/api/companions/github-copilot/oauth/callback"
    assert (await client.get("/api/companions")).json() == []


async def test_accepter_sans_reglage_refuse_avec_les_champs_manquants(client: AsyncClient) -> None:
    await _admin(client)
    response = await client.put(f"{ADMIN}/{GITHUB_COPILOT}/acceptance", json={"accepted": True})
    assert response.status_code == 400
    assert response.json()["error_args"]["fields"] == [
        "companion_client_id_required",
        "companion_client_secret_required",
    ]
    # Identifiant seul : le secret manque encore, nommé.
    await client.put(f"{ADMIN}/{GITHUB_COPILOT}/settings", json={"client_id": "Iv1.abc"})
    response = await client.put(f"{ADMIN}/{GITHUB_COPILOT}/acceptance", json={"accepted": True})
    assert response.json()["error_args"]["fields"] == ["companion_client_secret_required"]


async def test_secret_d_une_autre_categorie_compte_comme_absent(client: AsyncClient) -> None:
    await _admin(client)
    await client.post(
        "/api/secrets",
        json={"slug": "jeton-forge", "label": "x", "category": "github", "value": "ghp_x"},
    )
    await client.put(
        f"{ADMIN}/{GITHUB_COPILOT}/settings",
        json={"client_id": "Iv1.abc", "secret_slug": "jeton-forge"},
    )
    response = await client.put(f"{ADMIN}/{GITHUB_COPILOT}/acceptance", json={"accepted": True})
    assert response.json()["error_args"]["fields"] == ["companion_client_secret_required"]


async def test_reglage_complet_accepte_et_visible_pour_les_utilisateurs(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    await _configure(client)
    copilot = _copilot(await _accept(client))
    assert copilot["accepted"] is True and copilot["missing"] == []

    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    assert (await ana.get("/api/companions")).json() == [
        {
            "id": GITHUB_COPILOT,
            "label": "GitHub Copilot",
            "linked": True,
            # Ajouté par le ticket 9ab86ed6 : Copilot se relie par un compte.
            "connection_engine": False,
            "max_chars": 20_000,
            "max_attachment_bytes": 200 * 1024,
            "max_attachments": 10,
            "journal_days": 90,
        }
    ]


async def test_accepte_son_reglage_ne_peut_pas_redevenir_incomplet(client: AsyncClient) -> None:
    await _admin(client)
    await _configure(client)
    await _accept(client)
    response = await client.put(f"{ADMIN}/{GITHUB_COPILOT}/settings", json={"client_id": ""})
    assert response.status_code == 400
    assert response.json()["error_args"]["fields"] == [
        "companion_client_id_required",
        "companion_client_secret_required",
    ]


async def test_compagnon_inconnu_404(client: AsyncClient) -> None:
    await _admin(client)
    response = await client.put(f"{ADMIN}/inconnu/acceptance", json={"accepted": True})
    assert response.status_code == 404
    assert response.json()["error"] == errors.COMPANION_UNKNOWN


# --- Secret ------------------------------------------------------------------------------


async def test_le_secret_n_apparait_dans_aucune_reponse_ni_journal(
    client: AsyncClient, capsys: pytest.CaptureFixture[str]
) -> None:
    await _admin(client)
    capsys.readouterr()
    await _configure(client)
    accepted = await client.put(f"{ADMIN}/{GITHUB_COPILOT}/acceptance", json={"accepted": True})
    listed = await client.get(ADMIN)
    for response in (accepted, listed):
        assert SECRET_VALUE not in response.text
    assert SECRET_VALUE not in capsys.readouterr().out
    history = await client.get("/api/audit")
    assert SECRET_VALUE not in history.text


async def test_secret_utilise_par_un_compagnon_ne_se_supprime_pas(client: AsyncClient) -> None:
    await _admin(client)
    await _configure(client)
    response = await client.delete("/api/secrets/gh-app")
    assert response.status_code == 409


# --- Droits ------------------------------------------------------------------------------


async def test_sans_la_capacite_ni_page_ni_api(app: FastAPI, client: AsyncClient) -> None:
    await _admin(client)
    await _ready(app, "ana@example.org", ["settings:write", "secrets:write"])
    ana = await _browser(app, "ana@example.org")
    assert (await ana.get(ADMIN)).status_code == 403
    for path, body in (
        (f"{ADMIN}/{GITHUB_COPILOT}/settings", {"client_id": "x"}),
        (f"{ADMIN}/{GITHUB_COPILOT}/acceptance", {"accepted": True}),
    ):
        assert (await ana.put(path, json=body)).status_code == 403


async def test_lecture_seule_voit_mais_ne_modifie_pas(app: FastAPI, client: AsyncClient) -> None:
    await _admin(client)
    await _ready(app, "ana@example.org", ["companions:read"])
    ana = await _browser(app, "ana@example.org")
    assert (await ana.get(ADMIN)).status_code == 200
    response = await ana.put(f"{ADMIN}/{GITHUB_COPILOT}/acceptance", json={"accepted": True})
    assert response.status_code == 403


# --- Retrait -----------------------------------------------------------------------------


async def test_retrait_coupe_les_conversations_en_cours_et_garde_les_liaisons(
    app: FastAPI, client: AsyncClient, fake_runtime: FakeRuntime
) -> None:
    await _admin(client)
    await _configure(client)
    await _accept(client)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    _events(await _say(ana, "bonjour"))

    await _accept(client, accepted=False)
    assert fake_runtime.sessions[0].closed
    response = await _say(ana, "encore")
    assert response.status_code == 403
    assert response.json()["error"] == errors.COMPANION_NOT_ACCEPTED
    assert (await ana.get("/api/companions")).json() == []

    # Liaison gardée : une nouvelle acceptation la retrouve, la personne reconverse.
    await _accept(client)
    _events(await _say(ana, "de retour"))
    assert len(fake_runtime.sessions) == 2
