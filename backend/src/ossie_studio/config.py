from __future__ import annotations

from pathlib import Path
from urllib.parse import SplitResult, quote, urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SecretsSettingsSource,
    SettingsConfigDict,
)

MIN_SESSION_SECRET_LENGTH = 32
MASTER_KEY_HEX_LENGTH = 64  # 32 octets

# Les secrets que la stack d'installation (deploy/compose.yaml) donne en fichiers, un par
# réglage et nommé comme lui (`session_secret`, `database_password`…), plutôt qu'en
# variables d'environnement : `docker compose config`, que Komodo écrit dans le journal de
# chaque déploiement, et `docker inspect` montrent les variables en clair (ticket b19c6d37).
# Une variable d'environnement du même nom l'emporte sur le fichier.
SECRETS_DIR = Path("/run/secrets")


class Settings(BaseSettings):
    """Configuration du service, lue dans l'environnement (et `.env` en dev), puis dans
    les fichiers de secrets (`SECRETS_DIR`).

    Stricte : une clef inconnue est refusée (`extra="forbid"`), et toute
    variable obligatoire absente fait échouer le démarrage — jamais de valeur
    par défaut sur une donnée critique.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
    )

    # Base — pas de défaut : le service ne démarre pas sans elle.
    database_url: str
    # Son mot de passe, s'il est donné à part (la stack d'installation : DATABASE_URL sans
    # mot de passe, et celui-ci dans le fichier `database_password`). Il ne peut pas être
    # donné aux deux endroits.
    database_password: SecretStr | None = None

    # Les deux volumes mappés (cf. enabler Socle). Chemins obligatoires :
    # sans eux, le backend refuse de démarrer.
    work_volume_path: Path
    sources_volume_path: Path
    # Espaces de travail temporaires (enabler 7111d6f7) : un `git worktree` par opération
    # (publier, traiter une pull request), dans un volume dédié. Absent : un dossier
    # `.worktrees` du volume de travail. Quota : espaces ouverts en même temps, taille.
    worktrees_volume_path: Path | None = None
    worktrees_max_open: int = 4
    worktrees_max_bytes: int = 2 * 1024 * 1024 * 1024
    # Clichés des diagrammes exposés sur un site tiers (ticket 713ea657) : les images et
    # leur index, hors Git, dans un volume dédié. Absent : un dossier `.cliches` du volume
    # de travail. À sauvegarder : un cliché perdu ne se reconstruit pas, son lien rend 404.
    snapshots_volume_path: Path | None = None

    session_secret: SecretStr
    session_cookie_secure: bool = False
    # Sans cette clef, le service refuse de démarrer — jamais de clef par défaut.
    secrets_master_key: SecretStr

    # Adresse publique de l'application (ex. https://studio.exemple.org), pour
    # calculer l'URL de retour OIDC à déclarer chez le fournisseur. Optionnelle :
    # si absente, on la déduit de la requête entrante.
    public_base_url: str = ""
    # Relais de confiance devant le serveur (bug 8cdbfa19) : l'adresse du visiteur est lue
    # dans `X-Forwarded-For` à cette distance de la fin (`client_address`). 1 : le nginx du
    # front seul ; 2 : un relais HTTPS de la machine devant lui ; 0 : aucun relais.
    trusted_proxy_hops: int = Field(default=1, ge=0, le=10)

    # Page « Licences » (ticket d66ecb98) : la liste des paquets Python embarqués, produite
    # au build de l'image (`python -m ossie_studio.licences`). Absente hors image : la page
    # le dit, rien n'échoue.
    licences_file: Path = Path("/app/licences.json")
    # Page « À propos » (Gael, 07/12/2026) : la branche, le commit et la date de
    # construction de l'image, posés au build (arguments BUILD_BRANCH, BUILD_COMMIT,
    # BUILD_DATE du Dockerfile, donnés par la CI et par dev-deploy.sh). Vides hors image.
    build_branch: str = ""
    build_commit: str = ""
    build_date: str = ""

    # Lectures de branche : réaligner la copie sur la forge à chaque lecture
    # (ticket 2daae568). Faux en service : seule l'application pousse, et la
    # publication réaligne la copie. Vrai pour les tests qui modifient la forge.
    git_read_follows_forge: bool = False
    # Descente du code d'une source Git (ticket 3abe7ca7) : durée maximale d'une commande
    # git vers la forge (secondes), et durée sans aucun octet reçu au-delà de laquelle git
    # abandonne le transfert. Variables SOURCE_GIT_TIMEOUT_SECONDS, SOURCE_GIT_STALL_SECONDS.
    source_git_timeout_seconds: float = 3600.0
    source_git_stall_seconds: int = 120
    # Lecture du catalogue d'une source base (ticket 098123c3, décision de Gael du
    # 11/12/2026) : durée maximale d'une requête (secondes), donnée au pilote. Au-delà,
    # la collecte échoue (`collect_catalog_timeout`). Variable
    # COLLECT_CATALOG_TIMEOUT_SECONDS.
    collect_catalog_timeout_seconds: float = 600.0

    # PDF de contrat déjà produits (ticket 8fd811ef) : taille maximale gardée en mémoire
    # (octets) ; au-delà, les moins récemment servis sont écartés. 0 : aucun PDF gardé.
    # Variable PDF_CACHE_MAX_BYTES.
    pdf_cache_max_bytes: int = 64 * 1024 * 1024

    # Taille maximale d'un document écrit par un agent (octets), tel qu'il est écrit :
    # chaque entrée de write_documents, le document obtenu par patch_document, une
    # valeur de référentiel seule (epic « Primitives MCP — écriture commune par type de document »).
    # Une seule limite pour tous les types de document, BPMN compris : 200 Ko (décision de Gael,
    # pour ne pas refuser les processus). Variable DOCUMENT_MAX_BYTES. C'est la valeur
    # par défaut : une valeur posée sur la page « Paramètres » prime (app_settings).
    document_max_bytes: int = 200 * 1024
    # File de validation (enabler 6b171b74) : une passe toutes les N minutes pour les
    # vues qui ont des fichiers à valider (modifiable sur la page « Paramètres »), et le
    # travailleur qui vide la file (coupé dans les tests, qui lancent les passes).
    validation_interval_minutes: int = 10
    # Fichiers joints à un message au compagnon : taille cumulée maximale (octets) de ceux
    # d'un même message. Variable COMPANION_ATTACHMENT_MAX_BYTES ; valeur par défaut, une
    # valeur posée sur la page « Paramètres » prime (demande de Gael du 07/12/2026).
    companion_attachment_max_bytes: int = 200 * 1024
    # Journal des échanges avec le compagnon : durée de conservation (jours). Variable
    # COMPANION_JOURNAL_DAYS ; une valeur posée sur la page « Paramètres » prime (Gael,
    # 08/12/2026 : « réglable », 90 jours par défaut).
    companion_journal_days: int = 90
    # Copie des journaux en base (08/12/2026) : coupée par défaut, l'administrateur
    # l'active sur la page « Paramètres » ; conservation en jours.
    logs_to_database: int = 0
    logs_retention_days: int = 14
    # Remarques résolues : supprimées après ce délai (jours) depuis leur dernière
    # résolution. Variable REMARKS_RESOLVED_DAYS ; une valeur posée sur la page
    # « Paramètres » prime.
    remarks_resolved_days: int = 30
    # Tâche de copie des journaux : coupée dans les tests, qui vident la file eux-mêmes.
    logsink_worker: bool = True
    validation_worker: bool = True
    # Minuteur de la surveillance des branches distantes (ticket ccb505f1) : coupé dans
    # les tests, qui lancent les passes eux-mêmes.
    branch_watch_worker: bool = True

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Le dossier des secrets n'est lu que s'il existe : hors conteneur (poste de
        # développement, tests), pydantic avertirait de son absence à chaque lecture.
        if SECRETS_DIR.is_dir():
            file_secret_settings = SecretsSettingsSource(settings_cls, secrets_dir=SECRETS_DIR)
        return init_settings, env_settings, dotenv_settings, file_secret_settings

    @field_validator("session_secret")
    @classmethod
    def _session_secret_long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_SESSION_SECRET_LENGTH:
            msg = f"SESSION_SECRET doit faire au moins {MIN_SESSION_SECRET_LENGTH} caractères"
            raise ValueError(msg)
        return value

    @field_validator("secrets_master_key")
    @classmethod
    def _master_key_is_32_hex_bytes(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        try:
            decoded = bytes.fromhex(raw)
        except ValueError as exc:
            msg = "SECRETS_MASTER_KEY doit être hexadécimale — générer avec openssl rand -hex 32"
            raise ValueError(msg) from exc
        if len(raw) != MASTER_KEY_HEX_LENGTH or len(decoded) != MASTER_KEY_HEX_LENGTH // 2:
            msg = "SECRETS_MASTER_KEY doit faire 64 caractères hexadécimaux (32 octets)"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _database_password_given_once(self) -> Settings:
        if self.database_password is None:
            return self
        if not self.database_password.get_secret_value():
            msg = "le mot de passe de la base (database_password) est vide"
            raise ValueError(msg)
        userinfo = _userinfo(urlsplit(self.database_url))
        if not userinfo:
            msg = (
                "DATABASE_URL doit nommer le compte de la base (postgresql://compte@serveur/base)"
                " quand son mot de passe est donné à part (database_password)"
            )
            raise ValueError(msg)
        if ":" in userinfo:
            msg = (
                "le mot de passe de la base est donné deux fois, dans DATABASE_URL et à part"
                " (database_password) : n'en garder qu'un"
            )
            raise ValueError(msg)
        return self

    def master_key_bytes(self) -> bytes:
        return bytes.fromhex(self.secrets_master_key.get_secret_value())

    def asyncpg_dsn(self) -> str:
        """DSN compris par asyncpg : sans le préfixe SQLAlchemy, qu'il n'accepte pas, et avec
        le mot de passe donné à part (`database_password`), s'il y en a un."""
        dsn = self.database_url
        for prefix in ("postgresql+asyncpg://", "postgres+asyncpg://"):
            if dsn.startswith(prefix):
                dsn = "postgresql://" + dsn[len(prefix) :]
                break
        if self.database_password is None:
            return dsn
        parts = urlsplit(dsn)
        password = quote(self.database_password.get_secret_value(), safe="")
        host = parts.netloc.rpartition("@")[2]
        return parts._replace(netloc=f"{_userinfo(parts)}:{password}@{host}").geturl()


def _userinfo(parts: SplitResult) -> str:
    """Le compte de l'adresse d'une base, et son mot de passe s'il y en a un : ce qui
    précède `@` (vide sans `@`)."""
    userinfo, at, _host = parts.netloc.rpartition("@")
    return userinfo if at else ""
