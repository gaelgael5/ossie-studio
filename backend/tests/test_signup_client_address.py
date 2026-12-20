"""Adresse réelle du visiteur derrière les relais de confiance (bug 8cdbfa19, epic 9bc21f37).

Avant, la limite de demandes par adresse IP (inscription, mot de passe oublié) lisait le
premier élément de `X-Forwarded-For`, que l'appelant écrit lui-même : une valeur forgée
différente à chaque demande et la limite de 10 ne jouait jamais.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.client_address import forwarded_address
from tests.conftest import db_fetchval
from tests.fake_listmonk import FakeListmonk
from tests.test_signup_flow import PASSWORD, ready  # noqa: F401  (fixture)

REAL = "192.0.2.10"
OTHER = "192.0.2.11"
RELAY = "192.0.2.200"


@pytest.mark.parametrize(
    ("header", "hops", "expected"),
    [
        # Le nginx du front seul : il ajoute l'adresse réelle à la fin.
        (f"198.51.100.7, {REAL}", 1, REAL),
        (REAL, 1, REAL),
        # Relais HTTPS puis nginx : le visiteur est l'avant-dernier.
        (f"198.51.100.7, {REAL}, {RELAY}", 2, REAL),
        (f"{REAL}, {RELAY}", 2, REAL),
        ("2001:db8::1", 1, "2001:db8::1"),
        # Aucun relais : l'en-tête n'est jamais lu.
        (REAL, 0, None),
        # Absent, vide, trop court, pas une adresse, démesuré : repli.
        ("", 1, None),
        (" ", 1, None),
        (RELAY, 2, None),
        ("pas-une-adresse", 1, None),
        (f"{REAL}, ", 1, None),
        ("1" * 5000, 1, None),
    ],
)
def test_adresse_lue_a_la_bonne_distance_de_la_fin(
    header: str, hops: int, expected: str | None
) -> None:
    assert forwarded_address(header, hops) == expected


def _body(n: int) -> dict[str, str]:
    return {"email": f"visiteur{n}@exemple.fr", "display_name": "V", "password": PASSWORD}


async def test_en_tete_forge_la_limite_par_adresse_joue(
    client: AsyncClient,
    app: FastAPI,
    ready: FakeListmonk,  # noqa: F811
) -> None:
    """Critère 1 : un même visiteur, onze adresses forgées différentes devant celle que le
    nginx du front ajoute : la onzième demande est refusée."""
    for n in range(10):
        forged = {"X-Forwarded-For": f"198.51.100.{n}, {REAL}"}
        sent = await client.post("/api/auth/signup", json=_body(n), headers=forged)
        assert sent.status_code == 200, sent.text
    forged = {"X-Forwarded-For": f"198.51.100.99, {REAL}"}
    limited = await client.post("/api/auth/signup", json=_body(10), headers=forged)
    assert (limited.status_code, limited.json()["error"]) == (429, "signup_rate_limited")
    # Le mot de passe oublié (réponse toujours neutre) compte lui aussi l'adresse réelle.
    forgot = await client.post(
        "/api/auth/password/forgot", json={"email": "autre@exemple.fr"}, headers=forged
    )
    assert forgot.status_code == 200, forgot.text
    kept = await db_fetchval(app, "SELECT ip FROM account_requests WHERE kind = 'reset'")
    assert kept == REAL


async def test_deux_visiteurs_derriere_le_meme_relais_ne_partagent_pas_leur_compteur(
    client: AsyncClient,
    ready: FakeListmonk,  # noqa: F811
) -> None:
    """Critère 3."""
    for n in range(10):
        headers = {"X-Forwarded-For": REAL}
        assert (
            await client.post("/api/auth/signup", json=_body(n), headers=headers)
        ).status_code == 200
    other = await client.post(
        "/api/auth/signup", json=_body(10), headers={"X-Forwarded-For": OTHER}
    )
    assert other.status_code == 200, other.text


async def test_deux_relais_l_adresse_du_relais_n_est_pas_celle_du_visiteur(
    client: AsyncClient,
    app: FastAPI,
    ready: FakeListmonk,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Derrière un relais HTTPS (réglage 2), tous les visiteurs arrivent par la même adresse
    de relais : chacun garde pourtant son compteur, et l'élément forgé reste ignoré."""
    monkeypatch.setattr(app.state.settings, "trusted_proxy_hops", 2)
    for n in range(10):
        chain = {"X-Forwarded-For": f"198.51.100.{n}, {REAL}, {RELAY}"}
        assert (
            await client.post("/api/auth/signup", json=_body(n), headers=chain)
        ).status_code == 200
    again = {"X-Forwarded-For": f"198.51.100.50, {REAL}, {RELAY}"}
    limited = await client.post("/api/auth/signup", json=_body(10), headers=again)
    assert (limited.status_code, limited.json()["error"]) == (429, "signup_rate_limited")
    other = {"X-Forwarded-For": f"{OTHER}, {RELAY}"}
    assert (await client.post("/api/auth/signup", json=_body(11), headers=other)).status_code == 200


async def test_sans_relais_l_adresse_de_la_connexion(
    client: AsyncClient,
    app: FastAPI,
    ready: FakeListmonk,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Critères 2 et 4 : sans en-tête, ou avec le réglage 0 (aucun relais), c'est l'adresse
    de la connexion qui compte ; un en-tête forgé ne la change pas."""
    monkeypatch.setattr(app.state.settings, "trusted_proxy_hops", 0)
    for n in range(10):
        forged = {"X-Forwarded-For": f"198.51.100.{n}"}
        assert (
            await client.post("/api/auth/signup", json=_body(n), headers=forged)
        ).status_code == 200
    limited = await client.post("/api/auth/signup", json=_body(10))
    assert (limited.status_code, limited.json()["error"]) == (429, "signup_rate_limited")
