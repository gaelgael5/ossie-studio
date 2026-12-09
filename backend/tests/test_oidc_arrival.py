"""Configurations d'inscription à la première connexion OIDC (epic 0b93ce3a, tickets
161e83c7 et 572f1c2e) : équipe ou profil de la configuration ; refus seulement si des
configurations existent et qu'aucune ne couvre l'arrivant (sans aucune configuration, même
une adresse non vérifiée est acceptée, sans équipe — Gael, 05/12/2026) ; une adresse non
vérifiée ne matche jamais une configuration à domaine ; rien pour un compte existant ; la
synchro des groupes OIDC ne retire jamais le rattachement d'origine `domain`."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI

from ossie_studio.oidc import service as oidc_service
from ossie_studio.oidc.claims import VerifiedClaims
from ossie_studio.oidc.linking import LinkDecision, LinkOutcome
from ossie_studio.oidc.service import resolve_federated_login
from ossie_studio.teams.service import apply_team_mapping
from tests.conftest import db_fetch, db_fetchval
from tests.test_oidc_mapping import _connector
from tests.test_signup_configs import _config, _plain_profile, _team

ISSUER = "http://idp.test/realms/test"


async def _rule(app: FastAPI, domain: str, team: str) -> uuid.UUID:
    team_id = await _team(app, team)
    await _config(app, [domain], team=team_id)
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


async def _profile_of(app: FastAPI, email: str) -> object:
    return await db_fetchval(
        app,
        "SELECT p.name FROM users u JOIN profiles p ON p.id = u.profile_id WHERE email = $1",
        email,
    )


async def _users(app: FastAPI) -> object:
    return await db_fetchval(app, "SELECT count(*) FROM users")


async def test_premiere_connexion_adresse_verifiee_entre_dans_l_equipe(app: FastAPI) -> None:
    await _rule(app, "exemple.fr", "Équipe Lecteurs")
    claims = VerifiedClaims(subject="s1", email="a@exemple.fr", email_verified=True)
    decision = await _resolve(app, claims)
    assert decision.outcome is LinkOutcome.CREATED_NEW
    assert await _teams(app, "a@exemple.fr") == {("Équipe Lecteurs", "domain")}
    # Profil global : le profil par défaut, comme avant.
    default = await db_fetchval(app, "SELECT name FROM profiles WHERE is_default")
    assert await _profile_of(app, "a@exemple.fr") == default
    # Seconde connexion : rien ne change.
    again = await _resolve(app, claims)
    assert again.outcome is LinkOutcome.LINKED_EXISTING
    assert await _teams(app, "a@exemple.fr") == {("Équipe Lecteurs", "domain")}


async def test_domaine_non_couvert_refuse_sans_compte(app: FastAPI) -> None:
    await _rule(app, "exemple.fr", "Équipe Lecteurs")
    claims = VerifiedClaims(subject="s3", email="c@ailleurs.fr", email_verified=True)
    assert (await _resolve(app, claims)).outcome is LinkOutcome.REFUSED_ARRIVAL
    assert await _users(app) == 0


async def test_configuration_sans_domaine_donne_son_profil(app: FastAPI) -> None:
    await _rule(app, "exemple.fr", "Équipe Lecteurs")
    await _config(app, [], profile=await _plain_profile(app, "Invité"))
    claims = VerifiedClaims(subject="s6", email="c@ailleurs.fr", email_verified=True)
    assert (await _resolve(app, claims)).outcome is LinkOutcome.CREATED_NEW
    assert await _teams(app, "c@ailleurs.fr") == set()
    assert await _profile_of(app, "c@ailleurs.fr") == "Invité"


async def test_aucune_configuration_compte_cree_sans_equipe(app: FastAPI) -> None:
    claims = VerifiedClaims(subject="s7", email="g@nimporte.org", email_verified=True)
    assert (await _resolve(app, claims)).outcome is LinkOutcome.CREATED_NEW
    assert await _teams(app, "g@nimporte.org") == set()


async def test_adresse_non_verifiee_jamais_par_le_domaine(app: FastAPI) -> None:
    await _rule(app, "exemple.fr", "Équipe Lecteurs")
    claims = VerifiedClaims(subject="s2", email="b@exemple.fr", email_verified=False)
    # Seulement une configuration à domaine, même le sien : refus, aucun compte.
    assert (await _resolve(app, claims)).outcome is LinkOutcome.REFUSED_UNVERIFIED
    assert await _users(app) == 0
    # Une configuration sans domaine l'accueille, sans l'équipe du domaine.
    await _config(app, [], profile=await _plain_profile(app, "Invité"))
    assert (await _resolve(app, claims)).outcome is LinkOutcome.CREATED_NEW
    assert await _teams(app, "b@exemple.fr") == set()
    assert await _profile_of(app, "b@exemple.fr") == "Invité"


async def test_adresse_non_verifiee_sans_aucune_configuration_acceptee_sans_equipe(
    app: FastAPI,
) -> None:
    # Gael, 05/12/2026 : « oui on accepte s'il s'est connecté en oidc. […] s'il n'y en a
    # pas il ne voit rien. » Compte créé, sans équipe, au profil par défaut.
    claims = VerifiedClaims(subject="s8", email="h@nimporte.org", email_verified=False)
    assert (await _resolve(app, claims)).outcome is LinkOutcome.CREATED_NEW
    assert await _users(app) == 1
    assert await _teams(app, "h@nimporte.org") == set()
    default = await db_fetchval(app, "SELECT name FROM profiles WHERE is_default")
    assert await _profile_of(app, "h@nimporte.org") == default


async def test_adresse_non_verifiee_deja_prise_sans_configuration_refusee(app: FastAPI) -> None:
    await db_fetchval(
        app,
        "INSERT INTO users (email, password_hash, role) VALUES ($1, 'h', 'user') RETURNING id",
        "pris@nimporte.org",
    )
    claims = VerifiedClaims(subject="s10", email="pris@nimporte.org", email_verified=False)
    assert (await _resolve(app, claims)).outcome is LinkOutcome.REFUSED_UNVERIFIED
    assert await _users(app) == 1


async def test_configuration_a_domaine_sans_equipe_ni_profil(app: FastAPI) -> None:
    await _config(app, ["exemple.fr"])
    claims = VerifiedClaims(subject="s11", email="i@exemple.fr", email_verified=True)
    assert (await _resolve(app, claims)).outcome is LinkOutcome.CREATED_NEW
    assert await _teams(app, "i@exemple.fr") == set()
    # Non vérifiée : la configuration à domaine ne l'accueille pas, et elle existe → refus.
    claims = VerifiedClaims(subject="s12", email="j@exemple.fr", email_verified=False)
    assert (await _resolve(app, claims)).outcome is LinkOutcome.REFUSED_UNVERIFIED


async def test_adresse_non_verifiee_deja_prise_refusee_sans_pont(app: FastAPI) -> None:
    await _config(app, [], profile=await _plain_profile(app, "Invité"))
    owner = await db_fetchval(
        app,
        "INSERT INTO users (email, password_hash, role) VALUES ($1, 'h', 'user') RETURNING id",
        "Pris@exemple.fr",
    )
    claims = VerifiedClaims(subject="s9", email="pris@exemple.fr", email_verified=False)
    assert (await _resolve(app, claims)).outcome is LinkOutcome.REFUSED_UNVERIFIED
    assert await _users(app) == 1
    pinned = await db_fetchval(
        app, "SELECT count(*) FROM user_identities WHERE user_id = $1", owner
    )
    assert pinned == 0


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


# --- Une adresse désigne le même compte quelle que soit la casse (ticket 75931cee) ---------


async def _account(app: FastAPI, email: str) -> uuid.UUID:
    value = await db_fetchval(
        app,
        "INSERT INTO users (email, password_hash, role) VALUES ($1, 'h', 'user') RETURNING id",
        email,
    )
    assert isinstance(value, uuid.UUID)
    return value


async def test_adresse_verifiee_dans_une_autre_casse_se_rattache_au_compte_existant(
    app: FastAPI,
) -> None:
    # Une configuration couvre le domaine : sans rattachement, un second compte naîtrait.
    await _config(app, ["exemple.fr"])
    owner = await _account(app, "jean.dupont@exemple.fr")
    claims = VerifiedClaims(subject="s20", email="Jean.Dupont@exemple.fr", email_verified=True)
    assert await _resolve(app, claims) == LinkDecision(LinkOutcome.LINKED_EXISTING, owner)
    assert await _users(app) == 1
    pinned = await db_fetchval(app, "SELECT user_id FROM user_identities WHERE subject = 's20'")
    assert pinned == owner
    # L'adresse du compte ne prend pas la casse du fournisseur.
    assert await db_fetchval(app, "SELECT email FROM users") == "jean.dupont@exemple.fr"


async def test_premiere_connexion_range_l_adresse_du_fournisseur_en_minuscules(
    app: FastAPI,
) -> None:
    # Décision de Gael, ticket 75931cee : l'adresse est rangée en minuscules à la création.
    await _config(app, ["exemple.fr"])
    claims = VerifiedClaims(subject="s30", email="Nouveau.Venu@Exemple.FR", email_verified=True)
    decision = await _resolve(app, claims)
    assert decision.outcome is LinkOutcome.CREATED_NEW
    stored = await db_fetchval(app, "SELECT email FROM users WHERE id = $1", decision.user_id)
    assert stored == "nouveau.venu@exemple.fr"


async def test_compte_existant_garde_sa_casse_au_rattachement_oidc(app: FastAPI) -> None:
    # « Nouveaux comptes seulement » : un compte existant n'est jamais réécrit.
    await _config(app, ["exemple.fr"])
    owner = await _account(app, "Jean.Dupont@exemple.fr")
    claims = VerifiedClaims(subject="s31", email="jean.dupont@exemple.fr", email_verified=True)
    assert await _resolve(app, claims) == LinkDecision(LinkOutcome.LINKED_EXISTING, owner)
    stored = await db_fetchval(app, "SELECT email FROM users WHERE id = $1", owner)
    assert stored == "Jean.Dupont@exemple.fr"


async def test_creation_refusee_par_la_base_se_rattache_au_compte_sans_erreur(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Le compte naît entre la lecture et l'écriture : la lecture ne l'a pas vu, c'est
    # l'index unique insensible à la casse qui refuse le second compte.
    owner = await _account(app, "jean.dupont@exemple.fr")
    real = oidc_service.db_find_user_ids_by_email
    asked: list[str] = []

    async def blind_once(conn: Any, email: str) -> list[uuid.UUID]:
        asked.append(email)
        return [] if len(asked) == 1 else await real(conn, email)

    monkeypatch.setattr(oidc_service, "db_find_user_ids_by_email", blind_once)
    claims = VerifiedClaims(subject="s21", email="Jean.Dupont@exemple.fr", email_verified=True)
    assert await _resolve(app, claims) == LinkDecision(LinkOutcome.LINKED_EXISTING, owner)
    assert await _users(app) == 1
    assert len(asked) == 2
