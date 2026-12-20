from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, bootstrap_admin, create_plain_user


async def test_login_identifiants_valides_connecte(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    await client.post("/api/logout")
    response = await client.post(
        "/api/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert response.status_code == 200
    assert response.json()["user"]["email"] == ADMIN_EMAIL
    assert (await client.get("/api/session")).json()["authenticated"] is True


async def test_login_mauvais_mot_de_passe_refuse(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    await client.post("/api/logout")
    response = await client.post(
        "/api/login", json={"email": ADMIN_EMAIL, "password": "faux-mot-de-passe"}
    )
    assert response.status_code == 401
    assert response.json()["error"] == "invalid_credentials"


async def test_login_email_inconnu_refuse(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    await client.post("/api/logout")
    response = await client.post(
        "/api/login", json={"email": "inconnu@example.org", "password": ADMIN_PASSWORD}
    )
    assert response.status_code == 401


async def test_logout_ferme_la_session(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    assert (await client.post("/api/logout")).status_code == 200
    assert (await client.get("/api/session")).json()["authenticated"] is False


async def test_connecteurs_publics_listes_sans_secret(client: AsyncClient) -> None:
    await bootstrap_admin(client)
    body = (await client.get("/api/auth/connectors")).json()
    assert body == []  # aucun connecteur déclaré


# --- Une adresse désigne le même compte quelle que soit la casse (ticket 75931cee) ---------


@pytest.mark.parametrize(
    "typed",
    [
        "jean.dupont@exemple.fr",
        "JEAN.DUPONT@EXEMPLE.FR",
        "Jean.Dupont@exemple.fr",
        "  jean.DUPONT@Exemple.fr\t",
    ],
)
async def test_login_adresse_saisie_dans_une_autre_casse_connecte_le_meme_compte(
    client: AsyncClient, app: FastAPI, typed: str
) -> None:
    await bootstrap_admin(client)
    await client.post("/api/logout")
    await create_plain_user(app, "Jean.Dupont@exemple.fr", "motdepasse-solide-1")
    response = await client.post(
        "/api/login", json={"email": typed, "password": "motdepasse-solide-1"}
    )
    assert response.status_code == 200, response.text
    # L'adresse rangée garde sa casse : c'est elle qui s'affiche et signe les publications.
    assert response.json()["user"]["email"] == "Jean.Dupont@exemple.fr"


async def test_login_autre_casse_mauvais_mot_de_passe_refuse(
    client: AsyncClient, app: FastAPI
) -> None:
    await bootstrap_admin(client)
    await client.post("/api/logout")
    await create_plain_user(app, "Jean.Dupont@exemple.fr", "motdepasse-solide-1")
    response = await client.post(
        "/api/login", json={"email": "jean.dupont@exemple.fr", "password": "faux-mot-de-passe"}
    )
    assert response.status_code == 401
    assert response.json()["error"] == "invalid_credentials"


# --- Le temps de réponse ne révèle pas les comptes OIDC (ticket B5) ------------------------


class _CountingHasher:
    """Enveloppe le hacheur argon2 et compte les vérifications menées jusqu'au calcul :
    c'est lui qui fait la durée de la réponse, compter ses passages mesure ce que la
    durée révèle, sans dépendre de la charge de la machine. Un hash illisible est rejeté
    avant tout calcul : il ne compte pas."""

    def __init__(self, real: object) -> None:
        self._real = real
        self.verifications = 0

    def verify(self, hash_: str, password: str) -> bool:
        from argon2.exceptions import InvalidHashError

        try:
            result: bool = self._real.verify(hash_, password)  # type: ignore[attr-defined]
        except InvalidHashError:
            raise
        except Exception:
            self.verifications += 1
            raise
        self.verifications += 1
        return result

    def hash(self, password: str) -> str:
        return self._real.hash(password)  # type: ignore[attr-defined,no-any-return]


@pytest.mark.parametrize("stored_hash", [None, "", "pas-un-hash-argon2"])
async def test_login_compte_sans_mot_de_passe_coute_un_calcul_argon2_comme_les_autres(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch, stored_hash: str | None
) -> None:
    from ossie_studio import security
    from ossie_studio.models import ROLE_USER

    await bootstrap_admin(client)
    await client.post("/api/logout")
    await create_plain_user(app, "lecteur@example.org", "motdepasse-solide-1")
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO users (email, password_hash, role) VALUES ($1, $2, $3)",
            "federe@example.org",
            stored_hash,
            ROLE_USER,
        )
    counting = _CountingHasher(security._hasher)
    monkeypatch.setattr(security, "_hasher", counting)

    costs: dict[str, int] = {}
    for email in ("lecteur@example.org", "federe@example.org", "inconnu@example.org"):
        before = counting.verifications
        response = await client.post(
            "/api/login", json={"email": email, "password": "faux-mot-de-passe"}
        )
        assert response.status_code == 401
        costs[email] = counting.verifications - before

    assert costs == {
        "lecteur@example.org": 1,
        "federe@example.org": 1,
        "inconnu@example.org": 1,
    }
