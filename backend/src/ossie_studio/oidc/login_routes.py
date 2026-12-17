from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable
from typing import Annotated

import httpx
import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse, Response

from ossie_studio.auth.sessions import open_session
from ossie_studio.crypto import CryptoService, DecryptionFailedError
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.oidc.linking import LinkOutcome
from ossie_studio.oidc.mapping import apply_role_mapping
from ossie_studio.oidc.provider import (
    DiscoveryError,
    IdTokenInvalidError,
    JwksInvalidError,
    TokenExchangeError,
    build_authorization_url,
    discover,
    exchange_code,
    generate_pkce_pair,
    validate_id_token,
)
from ossie_studio.oidc.redirect import public_callback_url, safe_next
from ossie_studio.oidc.roles import roles_from_claims
from ossie_studio.oidc.service import db_get_connector, resolve_federated_login
from ossie_studio.secretstore.service import SecretNotFoundError, resolve_secret_value
from ossie_studio.secretstore.targets import SecretTargetRefusedError, http_target
from ossie_studio.teams.service import apply_team_mapping

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/auth/oidc")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
HttpFactoryDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]

_SESSION_FLOW_KEY = "oidc_flow"


def _login_redirect(error: str | None = None, next_path: str | None = None) -> RedirectResponse:
    """Le flux OIDC est une navigation : on revient au SPA avec, en cas
    d'échec, un code d'erreur que l'interface traduit ; en cas de succès, là où
    la personne allait (par exemple l'écran de consentement d'un client MCP)."""
    target = f"/login?error={error}" if error else (next_path or "/")
    return RedirectResponse(target, status_code=303)


@router.get("/{connector_id}/login", name="oidc_login")
async def oidc_login(
    request: Request,
    conn: ConnDep,
    http_client_factory: HttpFactoryDep,
    connector_id: uuid.UUID,
    next: str = "",
    login_hint: str = "",
) -> Response:
    connector = await db_get_connector(conn, connector_id)
    if connector is None:
        return _login_redirect("not_found")
    async with http_client_factory() as client:
        try:
            metadata = await discover(client, connector.issuer)
        except DiscoveryError:
            return _login_redirect("oidc_issuer_unreachable")

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier, challenge = generate_pkce_pair()
    # État transitoire du flux, gardé dans le cookie de session signé.
    request.session[_SESSION_FLOW_KEY] = {
        "connector_id": str(connector_id),
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "next": safe_next(next),
    }
    url = build_authorization_url(
        metadata,
        client_id=connector.client_id,
        redirect_uri=public_callback_url(request),
        scopes=connector.scopes,
        state=state,
        nonce=nonce,
        code_challenge=challenge,
        # L'email déjà saisi sur notre écran (connexion en deux temps) : le
        # fournisseur le pré-remplit au lieu de le redemander. Paramètre standard
        # OIDC, ignoré par un fournisseur qui ne le gère pas.
        login_hint=login_hint.strip()[:254],
    )
    return RedirectResponse(url, status_code=303)


@router.get("/callback", name="oidc_callback")
async def oidc_callback(
    request: Request,
    conn: ConnDep,
    crypto: CryptoDep,
    http_client_factory: HttpFactoryDep,
    code: str = "",
    state: str = "",
) -> Response:
    # URL de retour UNIQUE : le connecteur se retrouve dans l'état de session,
    # pas dans l'URL. L'état (state) protège contre les requêtes forgées.
    flow = request.session.pop(_SESSION_FLOW_KEY, None)
    if not _flow_matches(flow, state) or not code:
        return _login_redirect("oidc_flow_invalid")
    assert isinstance(flow, dict)
    connector = await db_get_connector(conn, uuid.UUID(str(flow["connector_id"])))
    if connector is None:
        return _login_redirect("not_found")

    # Valeur ACTUELLE du secret (par son slug) : une rotation faite dans
    # l'ecran Secrets est prise en compte sans recreer le connecteur.
    try:
        client_secret = (
            await resolve_secret_value(
                conn, crypto, connector.client_secret_slug, target=http_target(connector.issuer)
            )
        ).reveal()
    except SecretTargetRefusedError as exc:
        # Partagé, il ne part que vers ses cibles (faille H4). La personne qui se connecte
        # n'a pas à connaître le secret ni sa cible : le refus nommé est dans le journal.
        log.warning(
            "oidc_client_secret_target_refused",
            connector_id=str(connector.id),
            secret=exc.slug,
            target=exc.target,
        )
        return _login_redirect("oidc_client_secret_unreadable")
    except (DecryptionFailedError, SecretNotFoundError):
        # Ticket 35e6323c : clé de chiffrement changée, secret illisible. Retour à l'écran
        # de connexion (le `state` est déjà retiré de la session : pas de rejeu), plutôt
        # qu'une page 500 ; ni le secret ni l'exception ne sortent.
        # `SecretNotFoundError` : rattrapage défensif (décision de Gael, ticket 2b73e7cb).
        # La clé étrangère interdit de supprimer le secret d'un connecteur, mais une course
        # (connecteur repointé, ancien secret supprimé pendant ce retour) reste possible.
        log.warning("oidc_client_secret_unreadable", connector_id=str(connector.id))
        return _login_redirect("oidc_client_secret_unreadable")
    async with http_client_factory() as client:
        try:
            metadata = await discover(client, connector.issuer)
        except DiscoveryError:
            # Ticket 626fd6aa : une panne du fournisseur au retour ramène à l'écran de
            # connexion, comme au départ ; non rattrapée, elle donnait une page 500.
            log.warning("oidc_discovery_failed", issuer=connector.issuer, step="callback")
            return _login_redirect("oidc_issuer_unreachable")
        try:
            token_response = await exchange_code(
                client,
                metadata,
                code=code,
                redirect_uri=public_callback_url(request),
                client_id=connector.client_id,
                client_secret=client_secret,
                code_verifier=flow["verifier"],
            )
            claims = await validate_id_token(
                client,
                metadata,
                token_response,
                client_id=connector.client_id,
                nonce=flow["nonce"],
            )
        except JwksInvalidError:
            # Ticket 35e6323c : JWKS mal formé, une panne de l'émetteur et non un refus du
            # jeton ; même code que la découverte en panne (626fd6aa).
            log.warning("oidc_jwks_invalid", issuer=connector.issuer)
            return _login_redirect("oidc_issuer_unreachable")
        except (TokenExchangeError, IdTokenInvalidError):
            return _login_redirect("oidc_token_rejected")

    decision = await resolve_federated_login(
        conn, connector.issuer, claims, email_domains=connector.email_domains
    )
    if decision.outcome is LinkOutcome.AMBIGUOUS_EMAIL:
        return _login_redirect("oidc_email_ambiguous")
    if decision.outcome is LinkOutcome.REFUSED_ADMIN_BRIDGE:
        return _login_redirect("oidc_admin_link_refused")
    if decision.outcome is LinkOutcome.REFUSED_UNVERIFIED:
        return _login_redirect("oidc_email_unverified")
    if decision.outcome is LinkOutcome.REFUSED_ARRIVAL:
        return _login_redirect("oidc_signup_refused")
    assert decision.user_id is not None
    # Le profil suit les rôles du jeton (sauf profil fixé à la main) à chaque
    # connexion, y compris la première ; sans rôle correspondant, le profil par défaut
    # (ticket 577667cd). Les capacités restent celles du profil en base.
    roles = roles_from_claims(claims.raw, connector.roles_claim)
    await apply_role_mapping(conn, connector.id, roles, decision.user_id)
    # L'équipe suit le claim d'appartenance (sauf équipe fixée à la main). Elle
    # sert à l'affichage seulement : elle ne change aucun droit.
    await apply_team_mapping(conn, connector.id, connector.team_claim, claims.raw, decision.user_id)
    open_session(request, decision.user_id)
    log.info("oidc_login_succeeded", outcome=decision.outcome.value, issuer=connector.issuer)
    next_path = flow.get("next")
    return _login_redirect(next_path=safe_next(next_path) if isinstance(next_path, str) else None)


def _flow_matches(flow: object, state: str) -> bool:
    return (
        isinstance(flow, dict)
        and bool(flow.get("connector_id"))
        and bool(state)
        and secrets.compare_digest(str(flow.get("state", "")), state)
    )
