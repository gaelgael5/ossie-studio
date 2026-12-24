"""Contrat « moteur de base de données ».

Comme pour les forges, chaque moteur (PostgreSQL, SQL Server, Snowflake, et
d'autres demain) implémente un même contrat ; la page et le futur extracteur ne
parlent qu'à lui, jamais à un pilote en direct. Ajouter un moteur = une
implémentation de plus et sa description de formulaire, sans toucher aux écrans
ni aux consommateurs.

Lecture seule : un moteur ne lit que des métadonnées (schémas, tables), jamais
les données. Mots de passe et clés vivent dans la table des secrets, désignés
par un slug ; ils ne transitent dans aucun log ni aucune réponse d'API.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Protocol

from ossie_studio.secretstore.destinations import host_destination

# Moteurs enregistrés. La valeur sert aussi de catégorie de secret. Salesforce
# (ticket 8f6ce237) n'est pas une base SQL : il partage la page, le contrat et les
# secrets, mais sa structure se lit par l'extracteur d'org, pas par `read_catalog`.
# dbt Cloud (ticket 6bddc167) non plus : un compte joint par un service token, dont un
# environnement se lit par la Discovery API.
ENGINES = ("postgres", "sqlserver", "snowflake", "salesforce", "dbt-cloud")

# Délai maximal d'une vérification : une base qui ne répond pas ne bloque pas.
VERIFY_TIMEOUT_SECONDS = 10.0
# Délai maximal d'une requête de lecture du catalogue, donné au pilote (ticket 098123c3,
# décision de Gael du 11/12/2026 : 10 minutes, réglable). Par requête : une collecte
# longue faite de requêtes courtes n'est pas interrompue. Réglage
# COLLECT_CATALOG_TIMEOUT_SECONDS (`Settings.collect_catalog_timeout_seconds`).
CATALOG_QUERY_TIMEOUT_SECONDS = 600.0
# Code d'une lecture du catalogue arrêtée par ce délai.
CATALOG_TIMEOUT = "collect_catalog_timeout"


def timeout_seconds(value: float) -> int:
    """Le délai en secondes entières, au moins 1, pour les pilotes qui n'en prennent pas
    d'autres (0 y voudrait dire « sans délai »)."""
    return max(1, math.ceil(value))


class DbEngineError(Exception):
    """Échec de dialogue avec une base, porté par un code stable. Jamais de mot
    de passe, de clé ou de chaîne de connexion dans le message (anti-fuite).

    Codes : db_host_unreachable, db_auth_failed, db_not_found, db_role_not_found,
    db_warehouse_not_found, db_key_rejected, db_login_timeout, db_driver_unavailable ;
    `sf_*` pour Salesforce (`databases/salesforce.py`).
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


_PORT = re.compile(r"[0-9]{1,5}")


def checked_port(params: dict[str, str], default: int) -> int:
    """Le port saisi (vide : `default`), chiffres seuls et de 1 à 65535, sinon
    `validation_failed` : une erreur de saisie, refusée avant d'appeler le pilote. Règle
    commune aux moteurs (tickets 04966eef et c0f93a50) : un `int()` nu levait `ValueError`
    (500) et laissait passer 0 ou 70000 jusqu'au pilote."""
    raw = str(params.get("port") or "").strip() or str(default)
    if not _PORT.fullmatch(raw) or not 0 < int(raw) < 65536:
        raise DbEngineError("validation_failed")
    return int(raw)


def host_port_destination(params: dict[str, str], default_port: int) -> str | None:
    """`hôte:port` où part le secret d'un moteur qui se connecte à un hôte et un port
    (`secretstore/destinations.py`) ; None si la saisie ne se lit pas (l'erreur de
    saisie est dite par le moteur)."""
    try:
        port = checked_port(params, default_port)
    except DbEngineError:
        return None
    return host_destination(params.get("host") or "", port)


@dataclass(frozen=True)
class DbIdentity:
    """Résultat d'une vérification : utilisateur effectivement connecté et
    version du serveur. `details` : faits en clair que le moteur veut garder avec
    la connexion (org et version d'API pour Salesforce) ; jamais un secret."""

    username: str
    server_version: str
    details: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class DbTable:
    schema: str
    name: str


# --- Catalogue normalisé (lecture seule, structure uniquement) ----------------
# Forme commune produite par chaque moteur et transformée en JSON Schema par
# l'extracteur SQL (dialect-agnostique). Chaque moteur résout lui-même ses types
# en fragment JSON Schema (il connaît ses types) ; le reste est générique.


@dataclass(frozen=True)
class CatalogColumn:
    name: str
    schema: dict[str, object]  # fragment JSON Schema du type (type/format/enum/x-db-type…)
    required: bool
    position: int
    default: str | None = None
    description: str = ""


@dataclass(frozen=True)
class CatalogForeignKey:
    columns: tuple[str, ...]
    ref_schema: str
    ref_object: str
    ref_columns: tuple[str, ...]
    enforced: bool = True


@dataclass(frozen=True)
class CatalogObject:
    schema: str
    name: str
    kind: str  # table | view | materialized-view | dynamic-table…
    columns: tuple[CatalogColumn, ...]
    description: str = ""
    primary_key: tuple[str, ...] = ()
    unique_keys: tuple[tuple[str, ...], ...] = ()
    foreign_keys: tuple[CatalogForeignKey, ...] = ()
    depends_on: tuple[str, ...] = ()
    extra: dict[str, object] = field(default_factory=dict)  # clefs x-* au niveau objet


@dataclass
class CatalogRead:
    """Ce qu'un moteur rend : les objets lus, les schémas en échec (droits
    insuffisants…) et le nombre de requêtes émises (coût)."""

    objects: list[CatalogObject] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)  # (schéma, cause)
    queries: int = 0


@dataclass(frozen=True)
class DbFormField:
    """Un champ du formulaire d'un moteur. Les libellés et aides sont rendus par
    l'interface, indexés par le nom du champ ; ici on ne porte que la structure."""

    name: str  # host, port, database, username, tls, account…
    kind: str  # "text" | "number" | "select"
    default: str = ""
    required: bool = True
    options: tuple[str, ...] = ()  # valeurs d'une liste (modes TLS)


@dataclass(frozen=True)
class DbEngineFormSpec:
    engine: str
    secret_category: str
    secret_kind: str  # "masked" (mot de passe) | "keyfile" (clé privée)
    target_field: str  # champ qui sert de « cible » affichée (host ou account)
    fields: tuple[DbFormField, ...] = field(default_factory=tuple)


class DatabaseEngine(Protocol):
    async def verify(self, params: dict[str, str], secret_value: str) -> DbIdentity:
        """Ouvre une session en lecture seule et rend l'identité, ou lève
        DbEngineError. Doit respecter VERIFY_TIMEOUT_SECONDS."""
        ...

    async def list_structure(self, params: dict[str, str], secret_value: str) -> list[DbTable]:
        """Liste les tables visibles (schéma + nom), sans lire aucune donnée."""
        ...

    async def read_catalog(
        self,
        params: dict[str, str],
        secret_value: str,
        *,
        schemas: list[str] | None,
        exclusions: list[str] | None,
        query_timeout: float = CATALOG_QUERY_TIMEOUT_SECONDS,
    ) -> CatalogRead:
        """Lit le catalogue (structure seulement) des schémas retenus et rend des
        objets normalisés. Session en lecture seule ; aucune lecture de données.
        `schemas` : schémas inclus (vide/None = tous, hors schémas système) ;
        `exclusions` : schémas à écarter. Lève DbEngineError si la base est
        injoignable ; un schéma inaccessible va dans `errors`, les autres continuent.
        `query_timeout` : délai d'une requête, donné au pilote (une attente autour
        d'`asyncio.to_thread` laisserait le fil et sa connexion) ; au-delà,
        DbEngineError(`CATALOG_TIMEOUT`)."""
        ...

    def form_spec(self) -> DbEngineFormSpec:
        """Décrit le formulaire d'ajout de ce moteur."""
        ...

    def secret_destination(self, params: dict[str, str]) -> str | None:
        """Où ces paramètres envoient le secret (`secretstore/destinations.py`) :
        `hôte:port` d'une base, origine http(s) d'un service. None si on ne peut pas le
        dire."""
        ...
