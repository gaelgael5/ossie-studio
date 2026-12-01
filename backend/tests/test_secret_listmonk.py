"""Type de secret « Listmonk » (epic Inscription, ticket 5d38be0c) : utilisateur d'API et
jeton saisis séparément, rangés ensemble sous la forme `utilisateur:jeton`, celle de
l'en-tête `Authorization: token …` de Listmonk."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.conftest import bootstrap_admin, db_fetchrow, db_fetchval

JETON = "jeton-listmonk-discriminant"


@pytest.fixture
async def admin_client(client: AsyncClient) -> AsyncClient:
    await bootstrap_admin(client)
    return client


def _body(**extra: str) -> dict[str, str]:
    return {"slug": "listmonk", "label": "Listmonk", "category": "listmonk", **extra}


async def test_la_categorie_est_proposee_avec_sa_saisie_a_deux_champs(
    admin_client: AsyncClient,
) -> None:
    body = (await admin_client.get("/api/secrets")).json()
    assert body["categories"]["listmonk"] == "Listmonk"
    assert body["category_inputs"]["listmonk"] == "user_token"


async def test_utilisateur_et_jeton_ranges_ensemble_jamais_en_clair(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    response = await admin_client.post(
        "/api/secrets", json=_body(username="ossie-api", value=JETON)
    )
    assert response.status_code == 201, response.text
    assert JETON not in response.text
    row = await db_fetchrow(app, "SELECT category, value_encrypted FROM secrets")
    assert row is not None and row["category"] == "listmonk"
    assert JETON.encode() not in row["value_encrypted"]
    assert app.state.crypto.decrypt(row["value_encrypted"]).reveal() == f"ossie-api:{JETON}"
    listed = (await admin_client.get("/api/secrets")).text
    assert JETON not in listed and "ossie-api" not in listed


@pytest.mark.parametrize(
    ("extra", "field"),
    [
        ({"value": JETON}, "api_user_required"),
        ({"username": "  ", "value": JETON}, "api_user_required"),
        ({"username": "ossie:api", "value": JETON}, "api_user_invalid"),
        ({"username": "ossie-api"}, "secret_value_required"),
    ],
)
async def test_champs_manquants_ou_invalides_refuses(
    admin_client: AsyncClient, app: FastAPI, extra: dict[str, str], field: str
) -> None:
    response = await admin_client.post("/api/secrets", json=_body(**extra))
    assert response.status_code == 400
    assert field in response.json()["error_args"]["fields"]
    assert int(await db_fetchval(app, "SELECT count(*) FROM secrets") or 0) == 0


async def test_remplacer_la_valeur_redemande_les_deux_champs(
    admin_client: AsyncClient, app: FastAPI
) -> None:
    await admin_client.post("/api/secrets", json=_body(username="ossie-api", value=JETON))
    refused = await admin_client.put("/api/secrets/listmonk/value", json={"value": "autre"})
    assert refused.status_code == 400
    assert "api_user_required" in refused.json()["error_args"]["fields"]
    done = await admin_client.put(
        "/api/secrets/listmonk/value", json={"username": "ossie-2", "value": "autre"}
    )
    assert done.status_code == 200, done.text
    value = await db_fetchval(app, "SELECT value_encrypted FROM secrets")
    assert app.state.crypto.decrypt(value).reveal() == "ossie-2:autre"  # type: ignore[arg-type]


async def test_les_autres_categories_ignorent_l_utilisateur(admin_client: AsyncClient) -> None:
    """Une catégorie à un seul champ garde son comportement : la valeur telle quelle."""
    response = await admin_client.post(
        "/api/secrets",
        json={"slug": "gh", "label": "GH", "category": "github", "value": "ghp_x"},
    )
    assert response.status_code == 201
    replaced = await admin_client.put("/api/secrets/gh/value", json={"value": "ghp_y"})
    assert replaced.status_code == 200
