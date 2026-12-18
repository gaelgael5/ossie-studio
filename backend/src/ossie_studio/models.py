from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime

import asyncpg


def _kind_rights(value: object) -> dict[str, list[str]]:
    # jsonb sans codec : asyncpg le rend en texte.
    data = json.loads(value) if isinstance(value, str) else value
    return {str(k): list(v) for k, v in data.items()} if isinstance(data, dict) else {}


ROLE_ADMIN = "admin"
ROLE_USER = "user"


@dataclass(frozen=True)
class User:
    id: uuid.UUID
    email: str
    password_hash: str | None
    role: str
    is_bootstrap: bool
    created_at: datetime
    profile_id: uuid.UUID | None = None
    display_name: str = ""
    last_login_at: datetime | None = None
    language: str = ""
    # Révocation des sessions (ticket cdd479c6) : une session ouverte avant n'est plus
    # reconnue.
    sessions_valid_after: datetime | None = None

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> User:
        return cls(
            id=row["id"],
            email=row["email"],
            password_hash=row["password_hash"],
            role=row["role"],
            is_bootstrap=row["is_bootstrap"],
            created_at=row["created_at"],
            profile_id=row["profile_id"] if "profile_id" in row else None,
            display_name=row["display_name"] if "display_name" in row else "",
            last_login_at=row["last_login_at"] if "last_login_at" in row else None,
            language=(row["language"] or "") if "language" in row else "",
            sessions_valid_after=(
                row["sessions_valid_after"] if "sessions_valid_after" in row else None
            ),
        )


@dataclass(frozen=True)
class Profile:
    id: uuid.UUID
    name: str
    description: str
    capabilities: list[str]
    is_admin: bool
    is_default: bool
    created_at: datetime
    updated_at: datetime
    slug: str = ""
    # Droits par genre (ticket e33f145d, migration 0082) : `authz/kind_rights.py`.
    kind_rights: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> Profile:
        return cls(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            capabilities=list(row["capabilities"] or []),
            is_admin=row["is_admin"],
            is_default=row["is_default"] if "is_default" in row else False,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            slug=row["slug"] if "slug" in row else "",
            kind_rights=_kind_rights(row["kind_rights"]) if "kind_rights" in row else {},
        )


@dataclass(frozen=True)
class Secret:
    id: uuid.UUID
    slug: str
    label: str
    category: str
    value_encrypted: bytes
    created_at: datetime
    updated_at: datetime
    # Ticket 8b109524. `owner_id` : la personne à qui appartient le secret ; None : secret
    # sans propriétaire, réservé à l'administrateur. `shared` : partagé avec tout le monde
    # (True), réservé à l'administrateur (False), ou jamais réglé (None : secret d'avant
    # le ticket ; voir `secretstore/access.py`).
    owner_id: uuid.UUID | None = None
    shared: bool | None = False
    # Migration 0140 : les seules cibles vers lesquelles le secret, partagé, peut partir
    # (`secretstore/targets.py`). Jamais posées (NULL, avant le calcul du démarrage) :
    # aucune.
    allowed_targets: tuple[str, ...] = ()
    # Secret d'une connexion d'espace (ticket bafcd5de) : l'espace de sa connexion. Il
    # n'est qu'à elle : jamais choisi, absent du coffre, supprimé avec elle.
    space_id: uuid.UUID | None = None

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> Secret:
        return cls(
            id=row["id"],
            slug=row["slug"],
            label=row["label"],
            category=row["category"],
            value_encrypted=row["value_encrypted"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            owner_id=row["owner_id"],
            shared=row["shared"],
            allowed_targets=tuple(row["allowed_targets"] or ()),
            space_id=row.get("space_id"),
        )


@dataclass(frozen=True)
class OidcConnector:
    id: uuid.UUID
    label: str
    issuer: str
    client_id: str
    client_secret_slug: str
    scopes: str
    created_at: datetime
    roles_claim: str = ""
    team_claim: str = ""
    slug: str = ""
    # Domaines d'email orientés vers ce connecteur, sans « @ », en minuscules.
    email_domains: tuple[str, ...] = ()
    login_prompt: str = ""

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> OidcConnector:
        return cls(
            id=row["id"],
            label=row["label"],
            issuer=row["issuer"],
            client_id=row["client_id"],
            client_secret_slug=row["client_secret_slug"],
            scopes=row["scopes"],
            created_at=row["created_at"],
            roles_claim=row["roles_claim"] if "roles_claim" in row else "",
            team_claim=row["team_claim"] if "team_claim" in row else "",
            slug=row["slug"] if "slug" in row else "",
            email_domains=tuple(row["email_domains"] or ()) if "email_domains" in row else (),
            login_prompt=row["login_prompt"] if "login_prompt" in row else "",
        )


@dataclass(frozen=True)
class OidcRoleMapping:
    id: uuid.UUID
    connector_id: uuid.UUID
    position: int
    role_value: str
    profile_id: uuid.UUID

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> OidcRoleMapping:
        return cls(
            id=row["id"],
            connector_id=row["connector_id"],
            position=row["position"],
            role_value=row["role_value"],
            profile_id=row["profile_id"],
        )


@dataclass(frozen=True)
class Team:
    """Équipe du référentiel local. Elle **porte un profil** (ou aucun) : appartenir
    à l'équipe donne les capacités de ce profil (union avec le profil personnel)."""

    id: uuid.UUID
    name: str
    slug: str
    origin: str  # 'oidc' (venue de l'annuaire) | 'manual' (créée à la main)
    source_connector_id: uuid.UUID | None
    created_at: datetime
    profile_id: uuid.UUID | None = None
    # Libellé affiché (décision de Gael, ticket 9b3c392d) : modifiable, alors que `name`
    # reste la valeur du claim. Vide (ligne écrite sans lui) : on affiche le nom.
    label: str = ""

    @property
    def shown(self) -> str:
        return self.label or self.name

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> Team:
        return cls(
            id=row["id"],
            name=row["name"],
            slug=row["slug"],
            origin=row["origin"],
            source_connector_id=row["source_connector_id"],
            created_at=row["created_at"],
            profile_id=row["profile_id"] if "profile_id" in row else None,
            label=row["label"] if "label" in row else "",
        )


@dataclass(frozen=True)
class Connection:
    id: uuid.UUID
    label: str
    slug: str
    forge: str
    url: str
    secret_slug: str
    identity: str
    last_status: str
    last_error_code: str | None
    last_checked_at: datetime | None
    created_at: datetime
    # Propriétaire (connexions par personne, 08/12/2026) ; None : l'application. Une
    # connexion personnelle ne se partage pas (ticket d6c0e8f2).
    owner_id: uuid.UUID | None = None
    # Connexion d'espace (ticket bafcd5de) : l'espace à qui elle appartient ; None pour une
    # connexion personnelle ou de l'application. Elle ne sert que dans cet espace
    # (`connections/space_connections.py`).
    space_id: uuid.UUID | None = None
    # Jeton de flux GitLab d'une connexion d'espace (ticket fd8c350e) : second secret de la
    # connexion, posé par un administrateur de l'espace, lu par la surveillance des branches.
    feed_secret_slug: str | None = None

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> Connection:
        return cls(
            id=row["id"],
            label=row["label"],
            slug=row["slug"],
            forge=row["forge"],
            url=row["url"],
            secret_slug=row["secret_slug"],
            identity=row["identity"],
            last_status=row["last_status"],
            last_error_code=row["last_error_code"],
            last_checked_at=row["last_checked_at"],
            created_at=row["created_at"],
            owner_id=row.get("owner_id"),
            space_id=row.get("space_id"),
            feed_secret_slug=row.get("feed_secret_slug"),
        )


@dataclass(frozen=True)
class DbConnection:
    id: uuid.UUID
    label: str
    slug: str
    engine: str
    target: str
    params: dict[str, object]
    secret_slug: str
    identity: str
    server_version: str
    last_status: str
    last_error_code: str | None
    last_checked_at: datetime | None
    created_at: datetime
    # Salesforce, connexion utilisateur (ticket 8f6ce237) : le secret, rangé par le
    # serveur, qui porte le jeton de rafraîchissement. None pour tout autre cas.
    token_secret_slug: str | None = None
    # Propriétaire (connexions par personne, 08/12/2026) ; None : l'application. Une
    # connexion personnelle ne se partage pas (ticket d6c0e8f2).
    owner_id: uuid.UUID | None = None
    # Connexion d'espace (ticket bafcd5de), comme `Connection.space_id`.
    space_id: uuid.UUID | None = None

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> DbConnection:
        return cls(
            id=row["id"],
            label=row["label"],
            slug=row["slug"],
            engine=row["engine"],
            target=row["target"],
            params=dict(row["params"] or {}),
            secret_slug=row["secret_slug"],
            identity=row["identity"],
            server_version=row["server_version"],
            last_status=row["last_status"],
            last_error_code=row["last_error_code"],
            last_checked_at=row["last_checked_at"],
            created_at=row["created_at"],
            token_secret_slug=row.get("token_secret_slug"),
            owner_id=row.get("owner_id"),
            space_id=row.get("space_id"),
        )


@dataclass(frozen=True)
class ApiConnection:
    """Connexion d'API d'un espace (ticket 06e4a2f2) : l'adresse de base que les imports
    par API de l'espace complètent d'un chemin, la façon de s'authentifier et son secret.
    Toujours d'un espace (`connections/api_connections.py`)."""

    id: uuid.UUID
    space_id: uuid.UUID
    label: str
    slug: str
    base_url: str
    # none | bearer | basic | apikey | oauth2.
    auth_mode: str
    # Réglages non secrets (`imports/api_auth.py`, forme de `auth_document`).
    auth: dict[str, object]
    # None si et seulement si `auth_mode` vaut « none ».
    secret_slug: str | None
    last_status: str
    last_error_code: str | None
    last_checked_at: datetime | None
    created_at: datetime

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> ApiConnection:
        return cls(
            id=row["id"],
            space_id=row["space_id"],
            label=row["label"],
            slug=row["slug"],
            base_url=row["base_url"],
            auth_mode=row["auth_mode"],
            auth=dict(row["auth"] or {}),
            secret_slug=row["secret_slug"],
            last_status=row["last_status"],
            last_error_code=row["last_error_code"],
            last_checked_at=row["last_checked_at"],
            created_at=row["created_at"],
        )


@dataclass(frozen=True)
class GitSpace:
    id: uuid.UUID
    name: str
    connection_id: uuid.UUID
    repo_url: str
    last_probe_status: str | None
    last_probe_at: datetime | None
    created_at: datetime
    slug: str = ""

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> GitSpace:
        return cls(
            id=row["id"],
            name=row["name"],
            connection_id=row["connection_id"],
            repo_url=row["repo_url"],
            last_probe_status=row["last_probe_status"],
            last_probe_at=row["last_probe_at"],
            created_at=row["created_at"],
            slug=row["slug"] if "slug" in row else "",
        )


@dataclass(frozen=True)
class SpaceBranch:
    id: uuid.UUID
    space_id: uuid.UUID
    label: str
    slug: str
    kind: str
    git_ref: str
    created_at: datetime

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> SpaceBranch:
        return cls(
            id=row["id"],
            space_id=row["space_id"],
            label=row["label"],
            slug=row["slug"],
            kind=row["kind"],
            git_ref=row["git_ref"],
            created_at=row["created_at"],
        )
