"""Le jeton GitHub de la personne pour le compagnon Copilot, renouvelé quand il expire
(ticket b0c3d25b).

Une application OAuth GitHub avec « Expire user access tokens » (case cochée par défaut)
rend un jeton d'accès de 8 heures et un jeton de renouvellement de 6 mois. Le jeton est
renouvelé **à l'usage**, au tour qui le trouve échu ou proche de l'échéance — pas par une
tâche de fond : le renouvellement n'a lieu que pour qui converse, et la décision se prend
là où l'on sait s'il faut rouvrir la session du moteur (`sessions.py`).

Comme les accès OAuth des MCP supplémentaires (`mcp_oauth.renew`, dont ce module reprend
les règles sans le réutiliser : un secret du coffre et la découverte OAuth là-bas, une
colonne de la liaison et le point d'échange fixe de GitHub ici) :
- un jeton de renouvellement refusé par GitHub est effacé — la personne doit relier son
  compte, et il n'est plus rejoué à chaque message ;
- une panne passagère ne touche à rien.

Le jeton de renouvellement est à usage unique : GitHub en rend un nouveau à chaque fois.
D'où un seul renouvellement à la fois par personne et compagnon, et des écritures
conditionnées au jeton dépensé (voir `db_store_renewed`).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial

import asyncpg
import httpx
import structlog

from ossie_studio.companions import errors
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.settings import app_secret_target, db_get_settings
from ossie_studio.crypto import CryptoService, DecryptionFailedError, SecretValue
from ossie_studio.forges.github_copilot import GitHubGrant, refresh_grant
from ossie_studio.secretstore.service import SecretNotFoundError, resolve_secret_value
from ossie_studio.secretstore.targets import SecretTargetRefusedError

log = structlog.get_logger(__name__)

# Renouvelé une heure avant l'échéance, et non à l'échéance : la session du moteur garde le
# jeton tout le temps d'un tour (sa durée n'est pas bornée), et le Copilot SDK demande
# lui-même qu'il reste plus d'une heure à un jeton qu'on lui donne (`GitHubTokenProvider`).
# Avec les 8 heures de GitHub, le jeton est donc renouvelé toutes les 7 heures environ.
RENEW_MARGIN = timedelta(hours=1)

Key = tuple[uuid.UUID, str]


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class StoredTokens:
    token: SecretValue | None = field(repr=False)
    expires_at: datetime | None
    refresh: SecretValue | None = field(repr=False)
    # Le jeton de renouvellement tel qu'il est en base : la condition des écritures.
    refresh_blob: bytes | None = field(repr=False)
    refresh_expires_at: datetime | None


async def db_read_tokens(
    conn: asyncpg.Connection, crypto: CryptoService, user_id: uuid.UUID, companion_id: str
) -> StoredTokens | None:
    row = await conn.fetchrow(
        "SELECT token_encrypted, token_expires_at, refresh_token_encrypted, "
        "refresh_token_expires_at FROM companion_links WHERE user_id = $1 AND companion_id = $2",
        user_id,
        companion_id,
    )
    if row is None:
        return None
    token, refresh = row["token_encrypted"], row["refresh_token_encrypted"]
    return StoredTokens(
        token=crypto.decrypt(token) if token is not None else None,
        expires_at=row["token_expires_at"],
        refresh=crypto.decrypt(refresh) if refresh is not None else None,
        refresh_blob=bytes(refresh) if refresh is not None else None,
        refresh_expires_at=row["refresh_token_expires_at"],
    )


async def db_store_renewed(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user_id: uuid.UUID,
    companion_id: str,
    spent: bytes,
    grant: GitHubGrant,
    now: datetime,
) -> bool:
    """Remplace les deux jetons, **si** la liaison porte encore le jeton de renouvellement
    dépensé. Sinon rien n'est écrit (rend False) : la personne a délié son compte — un
    upsert le recréerait —, ou l'a relié à nouveau — on écraserait la nouvelle liaison."""
    refresh = grant.refresh_token
    result: str = await conn.execute(
        "UPDATE companion_links SET token_encrypted = $3, token_expires_at = $4, "
        "refresh_token_encrypted = $5, refresh_token_expires_at = $6, updated_at = now() "
        "WHERE user_id = $1 AND companion_id = $2 AND refresh_token_encrypted = $7",
        user_id,
        companion_id,
        crypto.encrypt(grant.token),
        now + timedelta(seconds=grant.expires_in) if grant.expires_in else None,
        crypto.encrypt(refresh) if refresh is not None else None,
        now + timedelta(seconds=grant.refresh_expires_in)
        if refresh is not None and grant.refresh_expires_in
        else None,
        spent,
    )
    return result != "UPDATE 0"


async def db_drop_refresh(
    conn: asyncpg.Connection, user_id: uuid.UUID, companion_id: str, spent: bytes
) -> bool:
    """Efface un jeton de renouvellement refusé par GitHub, **si** c'est encore celui de la
    liaison. Un autre processus a pu le dépenser juste avant (GitHub refuse alors l'ancien)
    et écrire le nouveau : l'effacer sans condition casserait une liaison valide."""
    result: str = await conn.execute(
        "UPDATE companion_links SET refresh_token_encrypted = NULL, "
        "refresh_token_expires_at = NULL, updated_at = now() "
        "WHERE user_id = $1 AND companion_id = $2 AND refresh_token_encrypted = $3",
        user_id,
        companion_id,
        spent,
    )
    return result != "UPDATE 0"


def _due(stored: StoredTokens | None, now: datetime) -> bool:
    """À renouveler : un jeton qui expire bientôt, et de quoi le renouveler. Sans jeton de
    renouvellement (application sans expiration, liaison d'avant le ticket), jamais : le
    jeton sert jusqu'à son échéance exacte, comme avant."""
    return (
        stored is not None
        and stored.token is not None
        and stored.refresh is not None
        and stored.expires_at is not None
        and stored.expires_at - now <= RENEW_MARGIN
    )


def usable(stored: StoredTokens | None, now: datetime) -> SecretValue:
    """Le jeton de la personne chez le fournisseur, s'il est utilisable."""
    if stored is None or stored.token is None:
        raise CompanionError(errors.COMPANION_TOKEN_MISSING)
    if stored.expires_at is not None and stored.expires_at <= now:
        raise CompanionError(errors.COMPANION_TOKEN_EXPIRED)
    return stored.token


class CopilotTokens:
    def __init__(
        self,
        pool: asyncpg.Pool,
        crypto: CryptoService,
        http_factory: Callable[[], httpx.AsyncClient],
    ) -> None:
        self._pool = pool
        self._crypto = crypto
        self._http_factory = http_factory
        # Le renouvellement en cours, par personne et compagnon : qui arrive pendant ce
        # temps attend celui-là au lieu d'en lancer un second avec le même jeton de
        # renouvellement, que GitHub refuserait — et ce refus effacerait la liaison.
        self._running: dict[Key, asyncio.Task[SecretValue]] = {}

    async def resolve(self, user_id: uuid.UUID, companion_id: str) -> SecretValue:
        """Le jeton GitHub utilisable de la personne, renouvelé s'il le faut ; sinon le
        refus nommé (`companion_token_missing`, `_expired`, `companion_provider_unavailable`,
        `companion_not_accepted` si l'application OAuth n'est plus réglée)."""
        stored = await self._read(user_id, companion_id)
        if not _due(stored, _now()):
            return usable(stored, _now())
        key = (user_id, companion_id)
        task = self._running.get(key)
        if task is None:
            task = asyncio.create_task(self._renew(user_id, companion_id))
            self._running[key] = task
            task.add_done_callback(partial(self._forget, key))
        # Protégé de l'annulation : si le navigateur part pendant l'appel à GitHub, le
        # renouvellement va quand même au bout et le jeton rendu est enregistré. Annulé,
        # il serait perdu — et l'ancien jeton de renouvellement, déjà dépensé, avec lui.
        return await asyncio.shield(task)

    def _forget(self, key: Key, task: asyncio.Task[SecretValue]) -> None:
        if self._running.get(key) is task:
            del self._running[key]
        if not task.cancelled():
            # Lue ici pour qu'un renouvellement dont tous les demandeurs sont partis ne
            # laisse pas d'avertissement « exception jamais lue ».
            task.exception()

    async def _read(self, user_id: uuid.UUID, companion_id: str) -> StoredTokens | None:
        async with self._pool.acquire() as conn:
            return await db_read_tokens(conn, self._crypto, user_id, companion_id)

    async def _renew(self, user_id: uuid.UUID, companion_id: str) -> SecretValue:
        now = _now()
        # Relu : un autre processus a pu renouveler entre la lecture et ce point.
        stored = await self._read(user_id, companion_id)
        if (
            not _due(stored, now)
            or stored is None
            or stored.refresh is None
            or stored.refresh_blob is None
        ):
            return usable(stored, now)
        spent = stored.refresh_blob
        if stored.refresh_expires_at is not None and stored.refresh_expires_at <= now:
            # Échu après 6 mois : GitHub le refuserait, inutile de le lui présenter.
            return await self._refused(user_id, companion_id, stored, spent, "refresh_expired")
        try:
            client_id, secret = await self._application(companion_id)
        except CompanionError as exc:
            return _still_valid(stored, now, exc)
        try:
            grant = await refresh_grant(self._http_factory, client_id, secret, stored.refresh)
        except CompanionError as exc:
            if exc.code == errors.COMPANION_TOKEN_EXPIRED:
                return await self._refused(user_id, companion_id, stored, spent, "rejected")
            log.warning("companion_token_refresh_unreachable", companion_id=companion_id)
            # Repli volontaire : GitHub injoignable, mais le jeton actuel vaut encore (le
            # renouvellement est anticipé d'une heure) — il sert, la liaison est gardée.
            # Échu, l'erreur « fournisseur indisponible » remonte.
            return _still_valid(stored, now, exc)
        async with self._pool.acquire() as conn:
            stored_ok = await db_store_renewed(
                conn, self._crypto, user_id, companion_id, spent, grant, now
            )
        if not stored_ok:
            # Délié ou relié pendant l'appel : la liaison actuelle l'emporte.
            log.info("companion_token_refresh_discarded", companion_id=companion_id)
            return usable(await self._read(user_id, companion_id), now)
        log.info("companion_token_refreshed", companion_id=companion_id)
        return grant.token

    async def _refused(
        self,
        user_id: uuid.UUID,
        companion_id: str,
        stored: StoredTokens,
        spent: bytes,
        reason: str,
    ) -> SecretValue:
        async with self._pool.acquire() as conn:
            dropped = await db_drop_refresh(conn, user_id, companion_id, spent)
        log.warning("companion_token_refresh_refused", companion_id=companion_id, reason=reason)
        now = _now()
        if not dropped:
            # Renouvelé (ou relié) ailleurs entre-temps : c'est ce jeton-là qui vaut.
            return usable(await self._read(user_id, companion_id), now)
        return _still_valid(stored, now, CompanionError(errors.COMPANION_TOKEN_EXPIRED))

    async def _application(self, companion_id: str) -> tuple[str, SecretValue]:
        """L'identifiant et le secret de l'application OAuth réglés en back-office. Absents
        ou illisibles, ce n'est pas un verdict de GitHub : rien n'est effacé, et le refus
        est celui de la liaison quand le réglage manque (`companion_not_accepted`)."""
        async with self._pool.acquire() as conn:
            settings = await db_get_settings(conn, companion_id)
            try:
                if settings.secret_slug is None or not settings.client_id.strip():
                    raise SecretNotFoundError(companion_id)
                secret = await resolve_secret_value(
                    conn,
                    self._crypto,
                    settings.secret_slug,
                    target=app_secret_target(companion_id),
                )
            except SecretTargetRefusedError as exc:
                # Partagé, le secret ne part que vers ses cibles (faille H4) : l'admin a pu
                # retirer celle du compagnon depuis son réglage, qui le lui avait dit.
                log.warning(
                    "companion_token_refresh_target_refused",
                    companion_id=companion_id,
                    secret=exc.slug,
                    target=exc.target,
                )
                raise CompanionError(errors.COMPANION_NOT_ACCEPTED) from exc
            except (SecretNotFoundError, DecryptionFailedError) as exc:
                log.warning("companion_token_refresh_unconfigured", companion_id=companion_id)
                raise CompanionError(errors.COMPANION_NOT_ACCEPTED) from exc
        return settings.client_id, secret


def _still_valid(stored: StoredTokens, now: datetime, failure: CompanionError) -> SecretValue:
    """Le jeton actuel s'il n'est pas encore échu ; sinon l'échec du renouvellement."""
    if stored.token is None or (stored.expires_at is not None and stored.expires_at <= now):
        raise failure
    return stored.token
