"""Nom de l'application réglable (Gael, 10/12/2026 : « dans les réglages je voudrais la
possibilité de changer le titre de l'application »)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.app_settings.app_title import MAX_LENGTH, normalized
from tests.conftest import bootstrap_admin, create_plain_user, login

URL = "/api/app-title"


@pytest.fixture
async def admin_client(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


def test_normalized_retire_les_blancs_et_les_resserre() -> None:
    assert normalized("  Carto   Acme  ") == "Carto Acme"
    assert normalized("") == ""
    assert normalized("   ") == ""


def test_normalized_refuse_trop_long_et_caracteres_de_controle() -> None:
    assert normalized("a" * MAX_LENGTH) == "a" * MAX_LENGTH
    assert normalized("a" * (MAX_LENGTH + 1)) is None
    assert normalized("Carto\nAcme") == "Carto Acme"  # un saut de ligne est un blanc
    assert normalized("Carto\x00Acme") is None
    assert normalized("Carto‮Acme") is None  # inversion de sens : trompe la lecture


async def test_par_defaut_vide_et_lisible_sans_session(client: AsyncClient) -> None:
    # Lu avant la connexion : la barre de l'écran de connexion porte aussi le nom.
    response = await client.get(URL)
    assert response.status_code == 200
    assert response.json() == {"title": ""}


async def test_l_administrateur_le_change_et_le_remet(admin_client: AsyncClient) -> None:
    saved = await admin_client.put(URL, json={"title": "  Carto   Acme "})
    assert saved.status_code == 200
    assert saved.json() == {"title": "Carto Acme"}
    assert (await admin_client.get(URL)).json() == {"title": "Carto Acme"}
    assert (await admin_client.put(URL, json={"title": ""})).json() == {"title": ""}


async def test_valeur_refusee(admin_client: AsyncClient) -> None:
    refused = await admin_client.put(URL, json={"title": "a" * (MAX_LENGTH + 1)})
    assert refused.status_code == 400
    assert "app_title_invalid" in refused.json()["error_args"]["fields"]
    refused = await admin_client.put(URL, json={"title": "Carto\x07Acme"})
    assert "app_title_invalid" in refused.json()["error_args"]["fields"]
    assert (await admin_client.get(URL)).json() == {"title": ""}


async def test_sans_droit_de_modifier(client: AsyncClient, app: FastAPI) -> None:
    await bootstrap_admin(client)
    await create_plain_user(app, "lecteur@ossie.test", "motdepasse-solide-1")
    await login(client, "lecteur@ossie.test", "motdepasse-solide-1")
    assert (await client.put(URL, json={"title": "Pirate"})).status_code == 403
    assert (await client.get(URL)).json() == {"title": ""}


async def test_chaque_changement_est_journalise(admin_client: AsyncClient, app: FastAPI) -> None:
    await admin_client.put(URL, json={"title": "Carto Acme"})
    await admin_client.put(URL, json={"title": "Carto Acme"})  # inchangé : pas de ligne
    await admin_client.put(URL, json={"title": ""})
    async with app.state.pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT action, object_id, detail FROM audit_log "
            "WHERE object_type = 'app_setting' AND object_id = 'app_title' ORDER BY at"
        )
    assert [r["detail"] for r in rows] == [
        {"title": "Carto Acme", "previous": ""},
        {"title": "", "previous": "Carto Acme"},
    ]
