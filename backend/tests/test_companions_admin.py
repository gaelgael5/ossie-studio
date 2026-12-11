"""Back-office des compagnons (ticket b4ebfb45) : réglage au niveau de l'application,
acceptation (jamais par défaut, jamais réglage incomplet), droits, retrait qui coupe
les conversations en cours sans toucher aux liaisons, secret jamais rendu."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.companions import errors
from ossie_studio.companions.catalog import CLAUDE, GITHUB_COPILOT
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


# --- Réglages de conversation (ticket b44dd67c, retours de Gael du 11/12/2026) ----------
#
# « paramétrages dans le compagnon » : le délai sans activité d'un tour (défaut 10 minutes,
# de 1 à 60) et le nombre de messages en attente (défaut 3, de 1 à 10), réglés au même
# endroit et avec le même droit que le reste du compagnon.


def _of(body: dict[str, object], companion_id: str) -> dict[str, object]:
    companions = body["companions"]
    assert isinstance(companions, list)
    found: dict[str, object] = next(c for c in companions if c["id"] == companion_id)
    return found


async def test_reglages_de_conversation_par_defaut_sans_action_de_quiconque(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    # Un compagnon déjà réglé avant ces réglages : sa ligne prend les valeurs par défaut.
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO companion_settings (companion_id, client_id) VALUES ($1, 'Iv1.abc')",
            GITHUB_COPILOT,
        )
    body = (await client.get(ADMIN)).json()
    for companion_id in (GITHUB_COPILOT, CLAUDE):  # réglé, et jamais réglé
        companion = _of(body, companion_id)
        assert (companion["turn_idle_minutes"], companion["queue_max"]) == (10, 3)
    assert body["turn_bounds"] == {
        "turn_idle_minutes": {"min": 1, "max": 60, "default": 10},
        "queue_max": {"min": 1, "max": 10, "default": 3},
    }


async def test_reglages_de_conversation_modifies_et_relus(client: AsyncClient) -> None:
    await _admin(client)
    response = await client.put(
        f"{ADMIN}/{CLAUDE}/settings", json={"turn_idle_minutes": 25, "queue_max": 5}
    )
    assert response.status_code == 200, response.text
    claude = _of(response.json(), CLAUDE)
    assert (claude["turn_idle_minutes"], claude["queue_max"]) == (25, 5)
    # Un autre compagnon garde les siens.
    copilot = _of(response.json(), GITHUB_COPILOT)
    assert (copilot["turn_idle_minutes"], copilot["queue_max"]) == (10, 3)
    # Un enregistrement qui ne les porte pas (appelant d'avant) ne les change pas.
    response = await client.put(f"{ADMIN}/{CLAUDE}/settings", json={"client_id": ""})
    claude = _of(response.json(), CLAUDE)
    assert (claude["turn_idle_minutes"], claude["queue_max"]) == (25, 5)
    # Les bornes elles-mêmes sont permises.
    response = await client.put(
        f"{ADMIN}/{CLAUDE}/settings", json={"turn_idle_minutes": 60, "queue_max": 1}
    )
    assert response.status_code == 200, response.text
    response = await client.put(
        f"{ADMIN}/{CLAUDE}/settings", json={"turn_idle_minutes": 1, "queue_max": 10}
    )
    claude = _of(response.json(), CLAUDE)
    assert (claude["turn_idle_minutes"], claude["queue_max"]) == (1, 10)
    # Chaque changement est une ligne du journal d'audit, avec les deux valeurs.
    history = (await client.get("/api/audit")).text
    assert '"turn_idle_minutes": 25' in history or '"turn_idle_minutes":25' in history


@pytest.mark.parametrize(
    ("body", "fields"),
    [
        ({"turn_idle_minutes": 0}, ["companion_turn_idle_minutes_invalid"]),
        ({"turn_idle_minutes": 61}, ["companion_turn_idle_minutes_invalid"]),
        ({"queue_max": 0}, ["companion_queue_max_invalid"]),
        ({"queue_max": 11}, ["companion_queue_max_invalid"]),
        (
            {"turn_idle_minutes": -5, "queue_max": 50},
            ["companion_turn_idle_minutes_invalid", "companion_queue_max_invalid"],
        ),
    ],
)
async def test_reglage_de_conversation_hors_bornes_refuse_clairement_sans_rien_enregistrer(
    client: AsyncClient, body: dict[str, int], fields: list[str]
) -> None:
    await _admin(client)
    response = await client.put(f"{ADMIN}/{CLAUDE}/settings", json=body)
    assert response.status_code == 400
    assert response.json() == {
        "error": "invalid_request",
        "error_args": {
            "fields": fields,
            "min_minutes": 1,
            "max_minutes": 60,
            "min_messages": 1,
            "max_messages": 10,
        },
    }
    claude = _of((await client.get(ADMIN)).json(), CLAUDE)
    assert (claude["turn_idle_minutes"], claude["queue_max"]) == (10, 3)


async def test_reglages_de_conversation_meme_droit_que_le_reste(
    app: FastAPI, client: AsyncClient
) -> None:
    await _admin(client)
    await _ready(app, "ana@example.org", ["companions:read"])
    ana = await _browser(app, "ana@example.org")
    claude = _of((await ana.get(ADMIN)).json(), CLAUDE)
    assert claude["turn_idle_minutes"] == 10
    response = await ana.put(f"{ADMIN}/{CLAUDE}/settings", json={"turn_idle_minutes": 30})
    assert response.status_code == 403
    claude = _of((await client.get(ADMIN)).json(), CLAUDE)
    assert claude["turn_idle_minutes"] == 10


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
