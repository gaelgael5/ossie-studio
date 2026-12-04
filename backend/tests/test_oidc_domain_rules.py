"""Règles d'arrivée par domaine à la première connexion OIDC (epic 0b93ce3a, ticket
161e83c7) : le compte créé entre dans l'équipe de son domaine (origine `domain`) si
l'adresse est vérifiée ; rien pour un compte existant ; la synchro des groupes OIDC ne
retire jamais ce rattachement."""

from __future__ import annotations

import uuid

from fastapi import FastAPI

from ossie_studio.oidc.claims import VerifiedClaims
from ossie_studio.oidc.linking import LinkDecision, LinkOutcome
from ossie_studio.oidc.service import resolve_federated_login
from ossie_studio.teams.service import apply_team_mapping
from tests.conftest import db_fetch, db_fetchval
from tests.test_oidc_mapping import _connector

ISSUER = "http://idp.test/realms/test"


async def _rule(app: FastAPI, domain: str, team: str) -> uuid.UUID:
    team_id = await db_fetchval(
        app, "INSERT INTO teams (name, slug, origin) VALUES ($1, $1, 'manual') RETURNING id", team
    )
    await db_fetchval(
        app,
        "INSERT INTO domain_team_rules (domain, team_id) VALUES ($1, $2) RETURNING domain",
        domain,
        team_id,
    )
    assert isinstance(team_id, uuid.UUID)
    return team_id


async def _resolve(app: FastAPI, claims: VerifiedClaims) -> LinkDecision:
    async with app.state.pool.acquire() as conn:
        return await resolve_federated_login(conn, ISSUER, claims)


async def _teams(app: FastAPI, email: str) -> set[tuple[str, str]]:
    rows = await db_fetch(
        app,
        "SELECT t.name, ut.origin FROM user_teams ut JOIN teams t ON t.id = ut.team_id "
        "JOIN users u ON u.id = ut.user_id WHERE u.email = $1",
        email,
    )
    return {(r["name"], r["origin"]) for r in rows}


async def test_premiere_connexion_adresse_verifiee_entre_dans_l_equipe(app: FastAPI) -> None:
    await _rule(app, "exemple.fr", "Équipe Lecteurs")
    claims = VerifiedClaims(subject="s1", email="a@exemple.fr", email_verified=True)
    decision = await _resolve(app, claims)
    assert decision.outcome is LinkOutcome.CREATED_NEW
    assert await _teams(app, "a@exemple.fr") == {("Équipe Lecteurs", "domain")}
    # Seconde connexion : rien ne change.
    again = await _resolve(app, claims)
    assert again.outcome is LinkOutcome.LINKED_EXISTING
    assert await _teams(app, "a@exemple.fr") == {("Équipe Lecteurs", "domain")}


async def test_adresse_non_verifiee_aucune_equipe_de_domaine(app: FastAPI) -> None:
    await _rule(app, "exemple.fr", "Équipe Lecteurs")
    claims = VerifiedClaims(subject="s2", email="b@exemple.fr", email_verified=False)
    decision = await _resolve(app, claims)
    # La première connexion non vérifiée est refusée (règle d'avant ce ticket) : aucun
    # compte, donc aucune équipe du domaine.
    assert decision.outcome is LinkOutcome.REFUSED_UNVERIFIED
    assert await db_fetchval(app, "SELECT count(*) FROM user_teams") == 0


async def test_domaine_sans_regle_compte_sans_equipe(app: FastAPI) -> None:
    await _rule(app, "exemple.fr", "Équipe Lecteurs")
    claims = VerifiedClaims(subject="s3", email="c@ailleurs.fr", email_verified=True)
    assert (await _resolve(app, claims)).outcome is LinkOutcome.CREATED_NEW
    assert await _teams(app, "c@ailleurs.fr") == set()


async def test_compte_existant_rapproche_ne_recoit_rien(app: FastAPI) -> None:
    await _rule(app, "exemple.fr", "Équipe Lecteurs")
    await db_fetchval(
        app,
        "INSERT INTO users (email, password_hash, role) VALUES ($1, 'h', 'user') RETURNING id",
        "d@exemple.fr",
    )
    claims = VerifiedClaims(subject="s4", email="d@exemple.fr", email_verified=True)
    assert (await _resolve(app, claims)).outcome is LinkOutcome.LINKED_EXISTING
    assert await _teams(app, "d@exemple.fr") == set()


async def test_groupe_oidc_s_ajoute_et_se_retire_sans_toucher_au_domaine(app: FastAPI) -> None:
    await _rule(app, "exemple.fr", "Équipe Lecteurs")
    connector = await _connector(app)
    claims = VerifiedClaims(subject="s5", email="e@exemple.fr", email_verified=True)
    decision = await _resolve(app, claims)
    assert decision.user_id is not None
    async with app.state.pool.acquire() as conn:
        await apply_team_mapping(conn, connector, "groups", {"groups": ["data"]}, decision.user_id)
    assert await _teams(app, "e@exemple.fr") == {("data", "oidc"), ("Équipe Lecteurs", "domain")}
    # Connexion suivante sans ce groupe : l'équipe OIDC part, celle du domaine reste.
    async with app.state.pool.acquire() as conn:
        await apply_team_mapping(conn, connector, "groups", {"groups": ["autre"]}, decision.user_id)
    assert await _teams(app, "e@exemple.fr") == {("autre", "oidc"), ("Équipe Lecteurs", "domain")}
