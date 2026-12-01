"""Référentiels à usage interne de l'application (ticket docflow 46a4c5cb) : `x-interne`
dans le modèle ; le voir demande `referentiels:internal_read`, le modifier (et poser ou
retirer le réglage) `referentiels:internal_write`. Sans le premier, le référentiel
n'existe pas pour la personne (404) ; l'application, elle, le lit toujours."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.referentiels.errors import ReferentielError
from ossie_studio.referentiels.model import check_model, dump_model
from ossie_studio.referentiels.repo import is_internal, model_path, values_path
from ossie_studio.referentiels.values import dump_values
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PASSWORD = "motdepasse-solide"
MODEL: dict[str, Any] = {
    "title": "Icônes",
    "type": "object",
    "x-key": ["code"],
    "x-interne": True,
    "required": ["code"],
    "properties": {"code": {"type": "string"}, "svg": {"type": "string"}},
}
VALUES = [{"code": "app", "svg": "<svg/>"}]
ORDINARY = {**{k: v for k, v in MODEL.items() if k != "x-interne"}, "title": "Pays"}


def test_le_reglage_est_un_booleen(tmp_path: Path) -> None:
    assert check_model({**MODEL, "x-interne": "oui"})[0].code == "internal_invalid"
    assert check_model(MODEL) == []
    (tmp_path / model_path("icones")).parent.mkdir(parents=True)
    (tmp_path / model_path("icones")).write_text(dump_model(MODEL), encoding="utf-8")
    assert is_internal(tmp_path, "icones") is True
    assert is_internal(tmp_path, "absent") is False
    assert is_internal(tmp_path, "Nom Invalide") is False
    assert not isinstance(is_internal(tmp_path, "icones"), ReferentielError)


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            model_path("icones"): dump_model(MODEL),
            values_path("icones"): dump_values(MODEL, VALUES),
            model_path("pays"): dump_model(ORDINARY),
            values_path("pays"): dump_values(ORDINARY, [{"code": "FR"}]),
        },
    )
    return space


async def _ana(app: FastAPI, caps: str) -> uuid.UUID:
    await create_plain_user(app, "ana@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
        profile: uuid.UUID = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ('ana', $1) RETURNING id",
            caps.split(","),
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, profile)
    return profile


async def _caps(app: FastAPI, profile: uuid.UUID, caps: str) -> None:
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = $2 WHERE id = $1", profile, caps.split(",")
        )


BASE = "spaces:read,referentiels:read,referentiels:write"


async def test_droits_par_palier(app: FastAPI, space: ApiSpace) -> None:
    profile = await _ana(app, BASE)
    url = f"{space.base}/referentiels"
    published = f"/api/spaces/{space.space_id}/referentiels"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ana:
        await login(ana, "ana@example.org", PASSWORD)
        # Sans internal_read : absent de la liste, introuvable partout, imports compris.
        names = [r["name"] for r in (await ana.get(url)).json()["referentiels"]]
        assert names == ["pays"]
        for path in ("/icones", "/icones/valeurs", "/icones/imports", "/icones/historique"):
            answer = await ana.get(f"{url}{path}")
            assert answer.status_code == 404, (path, answer.text)
        assert (await ana.put(f"{url}/icones/valeurs", json={"values": VALUES})).status_code == 404
        assert [r["name"] for r in (await ana.get(published)).json()["referentiels"]] == ["pays"]
        assert (await ana.get(f"{published}/icones/modele")).status_code == 404
        assert (await ana.get(f"{published}/icones/valeurs")).status_code == 404
        # Poser le réglage sur un référentiel ordinaire demande internal_write.
        refused = await ana.put(
            f"{url}/pays/modele", json={"model": {**ORDINARY, "x-interne": True}}
        )
        assert refused.status_code == 403
        assert refused.json()["error"] == "referentiel_internal_forbidden"

        # Avec internal_read : visible, en lecture seule.
        await _caps(app, profile, f"{BASE},referentiels:internal_read")
        detail = (await ana.get(f"{url}/icones")).json()
        assert detail["internal"] is True
        assert (await ana.get(f"{url}/icones/valeurs")).json()["count"] == 1
        assert (await ana.get(f"{published}/icones/modele")).status_code == 200
        denied = await ana.put(f"{url}/icones/valeurs", json={"values": VALUES})
        assert denied.status_code == 403
        assert denied.json()["error"] == "referentiel_internal_forbidden"
        assert (await ana.delete(f"{url}/icones")).status_code == 403

        # Avec internal_write : tout se modifie, le réglage se retire.
        await _caps(app, profile, f"{BASE},referentiels:internal_read,referentiels:internal_write")
        saved = await ana.put(f"{url}/icones/valeurs", json={"values": VALUES})
        assert saved.status_code == 200, saved.text
        lifted = await ana.put(f"{url}/icones/modele", json={"model": ORDINARY})
        assert lifted.status_code == 200, lifted.text
        assert lifted.json()["internal"] is False


async def test_l_administrateur_voit_tout(space: ApiSpace) -> None:
    answer = await space.client.get(f"{space.base}/referentiels")
    items = {r["name"]: r for r in answer.json()["referentiels"]}
    assert items["icones"]["internal"] is True
    assert items["pays"]["internal"] is False
