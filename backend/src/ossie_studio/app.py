from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import structlog
import urban_archimate
import urban_bpmn
import urban_class
import urban_dmn
import urban_json_editor
import urban_sequence
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from ossie_studio import logsink
from ossie_studio.api.abandoned_branches import router as api_abandoned_branches_router
from ossie_studio.api.about import router as api_about_router
from ossie_studio.api.agent_connections import router as api_agent_connections_router
from ossie_studio.api.agent_profiles import router as api_agent_profiles_router
from ossie_studio.api.api_keys import router as api_api_keys_router
from ossie_studio.api.app_settings import router as api_settings_router
from ossie_studio.api.app_title import router as api_app_title_router
from ossie_studio.api.audit import router as api_audit_router
from ossie_studio.api.backup import router as api_backup_router
from ossie_studio.api.branch_watch import router as api_branch_watch_router
from ossie_studio.api.branches import router as api_branches_router
from ossie_studio.api.cartographie import (
    ARCHIMATE_EDITOR_PATH,
    BPMN_EDITOR_PATH,
    DMN_EDITOR_PATH,
    SEQUENCE_EDITOR_PATH,
)
from ossie_studio.api.cartographie import router as api_cartographie_router
from ossie_studio.api.cartographie_decisions import router as api_cartographie_decisions_router
from ossie_studio.api.cartographie_diagram_tags import (
    router as api_cartographie_diagram_tags_router,
)
from ossie_studio.api.cartographie_dmn_settings import (
    router as api_cartographie_dmn_settings_router,
)
from ossie_studio.api.cartographie_domains import router as api_cartographie_domains_router
from ossie_studio.api.cartographie_fiches import router as api_cartographie_fiches_router
from ossie_studio.api.cartographie_gabarits import router as api_cartographie_gabarits_router
from ossie_studio.api.cartographie_imports import router as api_cartographie_imports_router
from ossie_studio.api.cartographie_key_rules import router as api_cartographie_key_rules_router
from ossie_studio.api.cartographie_liaisons import router as api_cartographie_liaisons_router
from ossie_studio.api.cartographie_model_export import (
    router as api_cartographie_model_export_router,
)
from ossie_studio.api.cartographie_models import router as api_cartographie_models_router
from ossie_studio.api.cartographie_neighbourhood import (
    router as api_cartographie_neighbourhood_router,
)
from ossie_studio.api.cartographie_object_columns import (
    router as api_cartographie_object_columns_router,
)
from ossie_studio.api.cartographie_object_links import (
    router as api_cartographie_object_links_router,
)
from ossie_studio.api.cartographie_object_lock import router as api_cartographie_object_lock_router
from ossie_studio.api.cartographie_object_related import (
    router as api_cartographie_object_related_router,
)
from ossie_studio.api.cartographie_object_tags import router as api_cartographie_object_tags_router
from ossie_studio.api.cartographie_objects import router as api_cartographie_objects_router
from ossie_studio.api.cartographie_process_export import (
    router as api_cartographie_process_export_router,
)
from ossie_studio.api.cartographie_processes import router as api_cartographie_processes_router
from ossie_studio.api.cartographie_referentiels import (
    router as api_cartographie_referentiels_router,
)
from ossie_studio.api.cartographie_sequence_export import (
    router as api_cartographie_sequence_export_router,
)
from ossie_studio.api.cartographie_sequence_icons import (
    router as api_cartographie_sequence_icons_router,
)
from ossie_studio.api.cartographie_sequence_settings import (
    router as api_cartographie_sequence_settings_router,
)
from ossie_studio.api.cartographie_sequences import router as api_cartographie_sequences_router
from ossie_studio.api.classification_rules import (
    removals_router as api_classification_removals_router,
)
from ossie_studio.api.classification_rules import router as api_classification_rules_router
from ossie_studio.api.classifications import router as api_classifications_router
from ossie_studio.api.color_styles import router as api_color_styles_router
from ossie_studio.api.color_styles import space_router as api_space_color_style_router
from ossie_studio.api.companion_choice import router as api_companion_choice_router
from ossie_studio.api.companion_choice_rules import router as api_companion_choice_rules_router
from ossie_studio.api.companion_connections import router as api_companion_connections_router
from ossie_studio.api.companion_imports import router as api_companion_imports_router
from ossie_studio.api.companion_journal import router as api_companion_journal_router
from ossie_studio.api.companion_mcp import router as api_companion_mcp_router
from ossie_studio.api.companion_personal_keys import router as api_companion_personal_keys_router
from ossie_studio.api.companion_roles import router as api_companion_roles_router
from ossie_studio.api.companion_skills import router as api_companion_skills_router
from ossie_studio.api.companions import router as api_companions_router
from ossie_studio.api.companions_admin import router as api_companions_admin_router
from ossie_studio.api.companions_me import router as api_companions_me_router
from ossie_studio.api.connections import router as api_connections_router
from ossie_studio.api.contract_explorer import router as api_contract_explorer_router
from ossie_studio.api.contract_naming_presets import router as api_contract_naming_presets_router
from ossie_studio.api.contrats import router as api_contrats_router
from ossie_studio.api.contrats_associate import router as api_contrats_associate_router
from ossie_studio.api.contrats_files import router as api_contrats_files_router
from ossie_studio.api.contrats_messages import router as api_contrats_messages_router
from ossie_studio.api.contrats_migrate import router as api_contrats_migrate_router
from ossie_studio.api.contrats_pdf import router as api_contrats_pdf_router
from ossie_studio.api.contrats_public import public_router as contrats_public_page_router
from ossie_studio.api.contrats_public import router as api_contrats_public_router
from ossie_studio.api.contrats_schemas import router as api_contrats_schemas_router
from ossie_studio.api.contrats_url import router as api_contrats_url_router
from ossie_studio.api.contrats_views import router as api_contrats_views_router
from ossie_studio.api.contrats_views import version_router as api_contrats_view_version_router
from ossie_studio.api.credentials import router as api_credentials_router
from ossie_studio.api.curation import router as api_curation_router
from ossie_studio.api.curation_assets import router as api_curation_assets_router
from ossie_studio.api.curation_links import router as api_curation_links_router
from ossie_studio.api.db_connections import router as api_db_connections_router
from ossie_studio.api.definitions import router as api_definitions_router
from ossie_studio.api.definitions_cultures import router as api_definitions_cultures_router
from ossie_studio.api.definitions_model import router as api_definitions_model_router
from ossie_studio.api.documentation import router as api_documentation_router
from ossie_studio.api.domains import router as api_domains_router
from ossie_studio.api.draft_revert import router as api_draft_revert_router
from ossie_studio.api.drafts import router as api_drafts_router
from ossie_studio.api.export_theme import router as api_export_theme_router
from ossie_studio.api.global_search import router as api_global_search_router
from ossie_studio.api.governance import certifications_router as api_certifications_router
from ossie_studio.api.governance import router as api_governance_router
from ossie_studio.api.import_api_hosts import router as api_import_api_hosts_router
from ossie_studio.api.import_contracts import router as api_import_contracts_router
from ossie_studio.api.jslt_editor import JSLT_EDITOR_PATH
from ossie_studio.api.jslt_editor import router as api_jslt_editor_router
from ossie_studio.api.kind_rights import router as api_kind_rights_router
from ossie_studio.api.leftover_raw import router as api_leftover_raw_router
from ossie_studio.api.licences import router as api_licences_router
from ossie_studio.api.mail import router as api_mail_router
from ossie_studio.api.oauth import router as api_oauth_router
from ossie_studio.api.oidc import router as api_oidc_router
from ossie_studio.api.parsing import router as api_parsing_router
from ossie_studio.api.parsing_profiles import router as api_parsing_profiles_router
from ossie_studio.api.profiles import router as api_profiles_router
from ossie_studio.api.public_url import router as api_public_url_router
from ossie_studio.api.publish import router as api_publish_router
from ossie_studio.api.raw_explorer import router as api_raw_explorer_router
from ossie_studio.api.referentiel_imports import router as api_referentiel_imports_router
from ossie_studio.api.referentiels import router as api_referentiels_router
from ossie_studio.api.referentiels_read import router as api_referentiels_read_router
from ossie_studio.api.relation_profiles import router as api_relation_profiles_router
from ossie_studio.api.remark_admin import router as api_remark_admin_router
from ossie_studio.api.remark_inbox import router as api_remark_inbox_router
from ossie_studio.api.remarks import router as api_remarks_router
from ossie_studio.api.restore import router as api_restore_router
from ossie_studio.api.reviews import router as api_reviews_router
from ossie_studio.api.salesforce_connections import router as api_salesforce_connections_router
from ossie_studio.api.secrets import my_router as api_my_secrets_router
from ossie_studio.api.secrets import router as api_secrets_router
from ossie_studio.api.session import router as api_session_router
from ossie_studio.api.shelf import router as api_shelf_router
from ossie_studio.api.signup import router as api_signup_router
from ossie_studio.api.signup_configs import router as api_signup_configs_router
from ossie_studio.api.signup_settings import router as api_signup_settings_router
from ossie_studio.api.snapshots import draft_router as api_snapshots_draft_router
from ossie_studio.api.snapshots import public_router as snapshots_public_router
from ossie_studio.api.snapshots import router as api_snapshots_router
from ossie_studio.api.sources import router as api_sources_router
from ossie_studio.api.sources import source_error_handler
from ossie_studio.api.space_connections import router as api_space_connections_router
from ossie_studio.api.space_plugins import router as api_space_plugins_router
from ossie_studio.api.space_teams import router as api_space_teams_router
from ossie_studio.api.space_user_rights import router as api_space_user_rights_router
from ossie_studio.api.spaces import router as api_spaces_router
from ossie_studio.api.tag_rules import removals_router as api_tag_removals_router
from ossie_studio.api.tag_rules import router as api_tag_rules_router
from ossie_studio.api.teams import router as api_teams_router
from ossie_studio.api.themes import router as api_themes_router
from ossie_studio.api.users import router as api_users_router
from ossie_studio.api.welcome import router as api_welcome_router
from ossie_studio.api_keys.service import db_purge_revoked_keys, resolve_api_key
from ossie_studio.app_settings.service import REMARKS_RESOLVED_DAYS
from ossie_studio.app_settings.service import value_of as app_settings_value_of
from ossie_studio.auth.login_guard import LoginGuard
from ossie_studio.auth.sessions import SESSION_MAX_AGE, db_purge_revoked_sessions
from ossie_studio.backup.restore_job import RestoreGuard, RestoreState, Runtime, purge_stale
from ossie_studio.backup.restore_job import recover as recover_restore
from ossie_studio.body_limit import BodySizeLimit
from ossie_studio.branch_watch.scheduler import BranchWatcher
from ossie_studio.branch_watch.service import KnownCommits
from ossie_studio.caches import clear_process_caches
from ossie_studio.cartographie import (  # noqa: F401 — migration au brouillon
    contract_links_migration as _carto_contract_links,
)
from ossie_studio.cartographie import format as _carto_format  # noqa: F401 — migration au brouillon
from ossie_studio.cartographie import trigram_cleanup as _carto_trigram  # noqa: F401 — idem
from ossie_studio.companions import journal as companion_journal
from ossie_studio.companions.catalog import CLAUDE, GITHUB_COPILOT, OPENAI
from ossie_studio.companions.claude import ClaudeRuntime
from ossie_studio.companions.copilot import CopilotRuntime
from ossie_studio.companions.openai_engine import OpenAIRuntime
from ossie_studio.companions.service import db_purge_companion_tokens, resolve_companion_token
from ossie_studio.companions.sessions import CompanionSessions
from ossie_studio.companions.turns import TurnJobs
from ossie_studio.config import Settings
from ossie_studio.contrats import metadata_rules as _contract_metadata_rules  # noqa: F401 — métadonnées des colonnes (ticket f48544d8)
from ossie_studio.contrats import rules as _contract_rules  # noqa: F401 — règle de publication des contrats
from ossie_studio.contrats.pdf.cache import PdfCache
from ossie_studio.crypto import CryptoService
from ossie_studio.db import PoolBusyError, create_pool
from ossie_studio.db.migrate import run_migrations
from ossie_studio.definitions import rules as _definition_rules  # noqa: F401 — règle de publication des définitions
from ossie_studio.diagram_text import CLASS_EDITOR_PATH
from ossie_studio.doc_index.passes import Validation
from ossie_studio.doc_index.store import db_purge_unused_contents
from ossie_studio.domains import rules as _domain_rules  # noqa: F401 — règle de publication des domaines
from ossie_studio.drafts.publish_progress import PublishProgress
from ossie_studio.editor_assets import NoCacheAssets
from ossie_studio.errors import (
    ApiError,
    api_error_handler,
    pool_busy_handler,
    request_validation_handler,
)
from ossie_studio.governance import rules as _governance_rules  # noqa: F401 — enregistre les règles
from ossie_studio.health import resolve_health, resolve_viewer_is_admin
from ossie_studio.json_guard import NonFiniteJsonGuard
from ossie_studio.logging import setup_logging
from ossie_studio.mcp_surface.caller import CallerResolver
from ossie_studio.mcp_surface.guard import McpSurfaceMiddleware
from ossie_studio.mcp_surface.server import build_session_manager
from ossie_studio.oauth.routes import OAuthEndpoints
from ossie_studio.oauth.service import db_purge_oauth, resolve_oauth_token
from ossie_studio.oidc.login_routes import router as oidc_login_router
from ossie_studio.read_timing import ReadTimingLabelMiddleware
from ossie_studio.remarks.service import db_purge_resolved_remarks
from ossie_studio.signup import public_url
from ossie_studio.signup.configs import db_report_admin_signup_teams
from ossie_studio.signup.service import db_purge_account_tokens
from ossie_studio.snapshots.store import SnapshotStore
from ossie_studio.sources.collect import SourceCollector
from ossie_studio.sources.download import SourceDownloader
from ossie_studio.sources.jobs import CollectJobs
from ossie_studio.sources.source_error import SourceError
from ossie_studio.spaces.git_probe import prove_five_rights
from ossie_studio.spaces.views import DraftViewManager
from ossie_studio.spaces.workdir import WorkdirManager
from ossie_studio.spaces.worktrees import TempWorkspaces, pg_base_lock
from ossie_studio.users.emails import db_ensure_email_unique_index

log = structlog.get_logger(__name__)


def _default_http_client_factory() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10.0)


# Ménage périodique, toutes les 5 min. Un échec de purge ne doit jamais arrêter
# l'application, ni empêcher l'autre purge.
_PURGE_EVERY_SECONDS = 300


async def _purge_once(app: FastAPI) -> None:
    # Vues éphémères des brouillons : ramassées après 30 min d'inactivité.
    try:
        await app.state.draft_views.purge_idle()
    except Exception:
        log.warning("draft_views_purge_failed", exc_info=True)
    # Clés d'API révoquées depuis plus de 24 h : supprimées de la base.
    try:
        async with app.state.pool.acquire() as conn:
            purged = await db_purge_revoked_keys(conn)
        if purged:
            log.info("api_keys_purged", count=purged)
    except Exception:
        log.warning("api_keys_purge_failed", exc_info=True)
    # OAuth : connexions révoquées depuis plus de 24 h, demandes, codes et jetons périmés,
    # puis clients jamais connectés depuis 30 jours (décision de Gael, ticket 9685c84c) :
    # ils passent en dernier, un échec de leur ménage laisse les autres faits.
    try:
        async with app.state.pool.acquire() as conn:
            counts = await db_purge_oauth(conn)
        if any(counts.values()):
            log.info("oauth_purged", **counts)
    except Exception:
        log.warning("oauth_purge_failed", exc_info=True)
    # Index des documents : contenus qu'aucune vue ne contient plus (ticket c2c0cc82).
    try:
        async with app.state.pool.acquire() as conn:
            purged = await db_purge_unused_contents(conn)
        if purged:
            log.info("doc_index_contents_purged", count=purged)
    except Exception:
        log.warning("doc_index_purge_failed", exc_info=True)
    # Sessions fermées par « Se déconnecter » dont le cookie a de toute façon expiré (M2).
    try:
        async with app.state.pool.acquire() as conn:
            purged = await db_purge_revoked_sessions(conn)
        if purged:
            log.info("revoked_sessions_purged", count=purged)
    except Exception:
        log.warning("revoked_sessions_purge_failed", exc_info=True)
    # Liens d'inscription et de réinitialisation utilisés ou expirés (ticket 2cfe1aa6) :
    # seul le nombre est journalisé, jamais une adresse.
    try:
        async with app.state.pool.acquire() as conn:
            purged = await db_purge_account_tokens(conn)
        if purged:
            log.info("account_tokens_purged", count=purged)
    except Exception:
        log.warning("account_tokens_purge_failed", exc_info=True)
    # Compagnons : sessions inactives fermées (jeton MCP révoqué), jetons périmés supprimés,
    # fins de tours gardées au journal faute de connexion rangées (ticket bcdd77c6).
    try:
        await app.state.companion_sessions.close_idle()
        async with app.state.pool.acquire() as conn:
            purged = await db_purge_companion_tokens(conn)
            await companion_journal.catch_up(conn, app.state)
        if purged:
            log.info("companion_tokens_purged", count=purged)
    except Exception:
        log.warning("companion_purge_failed", exc_info=True)
    # Remarques résolues depuis plus longtemps que le délai réglé (epic « Remarques »,
    # ticket 3) : supprimées, conversation comprise. Le délai est relu à chaque passe.
    try:
        async with app.state.pool.acquire() as conn:
            days = await app_settings_value_of(conn, app.state.settings, REMARKS_RESOLVED_DAYS)
            purged = await db_purge_resolved_remarks(conn, days)
        if purged:
            log.info("resolved_remarks_purged", count=purged)
    except Exception:
        log.warning("resolved_remarks_purge_failed", exc_info=True)
    # Archive de restauration envoyée puis laissée sans suite (ticket 2f779193, piège 21).
    try:
        if purge_stale(app.state.restore):
            log.info("restore_upload_purged")
    except Exception:
        log.warning("restore_upload_purge_failed", exc_info=True)


async def _purge_forever(app: FastAPI) -> None:
    while True:
        await asyncio.sleep(_PURGE_EVERY_SECONDS)
        await _purge_once(app)


def _init_services(app: FastAPI) -> None:
    """Les services tenus en mémoire, avec leurs caches. Recréés après la restauration
    d'une sauvegarde (ticket 2f779193, piège 11) : ce qu'ils ont gardé de l'ancienne
    instance ne vaut plus."""
    settings: Settings = app.state.settings
    app.state.bootstrap_done = False
    # Garde de la connexion par mot de passe (ticket c47365dc) : vérifications argon2
    # simultanées bornées, essais limités par adresse.
    app.state.login_guard = LoginGuard()
    app.state.workdir_manager = WorkdirManager(
        settings.work_volume_path, read_follows_forge=settings.git_read_follows_forge
    )
    app.state.draft_views = DraftViewManager(app.state.workdir_manager)
    # PDF de contrat déjà produits, resservis tant que leur contenu ne change pas (8fd811ef).
    app.state.pdf_cache = PdfCache(settings.pdf_cache_max_bytes)
    # Clichés exposés sur un site tiers (ticket 713ea657) : images et index hors Git.
    app.state.snapshots = SnapshotStore(
        settings.snapshots_volume_path or settings.work_volume_path / ".cliches"
    )
    app.state.source_downloader = SourceDownloader(
        settings.sources_volume_path,
        git_timeout=settings.source_git_timeout_seconds,
        git_stall_seconds=settings.source_git_stall_seconds,
    )
    app.state.collect_jobs = CollectJobs()
    # Avancement du calcul des fiches pendant une publication (epic bc81f597, cae6084d).
    app.state.publish_progress = PublishProgress()
    # Commit que connaît Ossie-studio pour un flux surveillé (ticket ccb505f1).
    app.state.branch_known = KnownCommits(app.state.workdir_manager, app.state.source_downloader)


async def _start_runtime(app: FastAPI, *, fresh: bool) -> None:
    """Le démarrage : pool, reprise d'une restauration interrompue, migrations, réglages
    chargés en mémoire, tâches de fond. `fresh` : après une restauration, les services en
    mémoire sont recréés d'abord, et les caches de module vidés."""
    settings: Settings = app.state.settings
    if fresh:
        _init_services(app)
        clear_process_caches()
    pool = await create_pool(settings.asyncpg_dsn())
    app.state.pool = pool
    # Restauration interrompue par un arrêt brutal (ticket 2f779193, piège 9) : menée au
    # bout ou abandonnée AVANT tout le reste ; un échec arrête le démarrage.
    await recover_restore(settings, pool, app.state.restore)
    # Le collecteur tient le raw des sources en base (ticket 8f46251b).
    app.state.source_collector = SourceCollector(
        app.state.source_downloader,
        pool,
        catalog_timeout=settings.collect_catalog_timeout_seconds,
    )
    # Serveur d'autorisation de la surface MCP (a besoin du pool).
    app.state.oauth_endpoints = OAuthEndpoints(pool, app.state.crypto)
    await run_migrations(pool)
    # Adresse publique réglée sur la page Inscriptions (ticket 8d42cd94) : prioritaire
    # sur PUBLIC_BASE_URL.
    async with pool.acquire() as conn:
        await public_url.load(app, conn)
        # Index unique des adresses à la casse près (ticket 75931cee) : la migration
        # 0094 s'abstient devant des comptes en double ; le démarrage les nomme dans
        # le journal et crée l'index dès qu'ils sont résolus.
        await db_ensure_email_unique_index(conn)
        # Équipes d'inscription déjà administratrices (ticket ffdb14e7) : la route
        # refuse désormais ce cas ; ceux qui précèdent la règle sont signalés ici.
        await db_report_admin_signup_teams(conn)
    # Espaces de travail temporaires (enabler 7111d6f7) : verrou PostgreSQL par branche
    # de base ; ce qu'un arrêt brutal a laissé est supprimé au démarrage.
    app.state.worktrees = TempWorkspaces(
        app.state.workdir_manager,
        settings.worktrees_volume_path or settings.work_volume_path / ".worktrees",
        pg_base_lock(pool),
        max_open=settings.worktrees_max_open,
        max_bytes=settings.worktrees_max_bytes,
    )
    app.state.worktrees.clean()
    purge = asyncio.create_task(_purge_forever(app))
    # File de validation (enabler 6b171b74) : une passe à la fois, en fond.
    app.state.validation = Validation(
        pool, app.state.crypto, app.state.workdir_manager, app.state.draft_views, settings
    )
    worker = (
        asyncio.create_task(app.state.validation.forever()) if settings.validation_worker else None
    )
    # Sessions de compagnon (epic « Compagnons ») : une par personne, fermées à l'arrêt.
    # Tours du compagnon détachés de la connexion (08/12/2026).
    app.state.companion_turn_jobs = TurnJobs()
    # La fabrique HTTP (renouvellement du jeton GitHub, ticket b0c3d25b) est relue à
    # chaque appel, comme pour la surveillance des branches.
    app.state.companion_sessions = CompanionSessions(
        pool,
        app.state.crypto,
        app.state.companion_runtimes,
        lambda: app.state.http_client_factory(),
    )
    # Surveillance des branches distantes (ticket ccb505f1) : une passe par minute ;
    # le rythme de chaque flux vit en base. La fabrique HTTP est relue à chaque passe.
    app.state.branch_watcher = BranchWatcher(
        pool, app.state.crypto, lambda: app.state.http_client_factory(), app.state.branch_known
    )
    watcher = (
        asyncio.create_task(app.state.branch_watcher.forever())
        if settings.branch_watch_worker
        else None
    )
    # Copie des journaux en base, si l'administrateur l'a activée (08/12/2026).
    sink = asyncio.create_task(logsink.forever(pool, settings)) if settings.logsink_worker else None
    app.state.runtime_tasks = [t for t in (sink, purge, worker, watcher) if t is not None]


async def _stop_runtime(app: FastAPI, *, pool_seconds: float | None = None) -> None:
    """L'arrêt : tâches de fond arrêtées (et attendues : une passe annulée rend sa
    connexion), sessions des compagnons fermées, pool fermé. `pool_seconds` : au-delà, les
    connexions encore prises sont coupées (restauration : une requête en flux ne doit pas
    la bloquer)."""
    tasks: list[asyncio.Task[None]] = app.state.runtime_tasks
    if tasks:
        tasks[0].cancel()  # la copie des journaux d'abord, comme avant
    await app.state.companion_turn_jobs.close_all()
    await app.state.companion_sessions.close_all()
    pool = app.state.pool
    # Dernières fins de tours gardées au journal (ticket bcdd77c6), avant de fermer.
    try:
        async with pool.acquire() as conn:
            await companion_journal.catch_up(conn, app.state)
    except Exception:
        log.warning("companion_journal_catch_up_failed", exc_info=True)
    for task in tasks:
        task.cancel()
    await app.state.collect_jobs.cancel_all()
    if tasks:
        await asyncio.wait(tasks, timeout=10)
    app.state.runtime_tasks = []
    if pool_seconds is None:
        await pool.close()
        return
    try:
        await asyncio.wait_for(pool.close(), pool_seconds)
    except TimeoutError:
        log.warning("pool_close_timeout", seconds=pool_seconds)
        pool.terminate()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings()  # type: ignore[call-arg]
    setup_logging()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await _start_runtime(app, fresh=False)
        async with app.state.mcp_session_manager.run():
            yield
        await _stop_runtime(app)

    app = FastAPI(title="Ossie Studio", lifespan=lifespan)
    # L'API renvoie des codes d'erreur traduits par l'interface, jamais un
    # message rédigé côté backend.
    app.add_exception_handler(ApiError, api_error_handler)
    # Pool de connexions épuisé (ticket 924b77ee) : toute route, où que la prise échoue
    # (dépendance, corps de la route, seconde connexion), répond 503 `database_busy`.
    app.add_exception_handler(PoolBusyError, pool_busy_handler)
    # Refus de forme de FastAPI (corps, adresse, paramètres) au même format (ticket
    # c8d91e9d). `/mcp` et les points d'entrée OAuth sont aiguillés avant (garde MCP) et
    # gardent les formats de leurs protocoles.
    app.add_exception_handler(RequestValidationError, request_validation_handler)
    # Refus du service des sources, commun à l'écran et à l'agent (ticket 1920df67).
    app.add_exception_handler(SourceError, source_error_handler)
    app.state.settings = settings
    app.state.crypto = CryptoService(settings.master_key_bytes())
    # Fabrique de client HTTP sortant (découverte OIDC, JWKS, échange de jeton).
    # Injectable : les tests la remplacent par un client branché sur un faux IdP.
    app.state.http_client_factory = _default_http_client_factory
    app.state.git_probe = prove_five_rights
    _init_services(app)
    # Restauration d'une sauvegarde (ticket 2f779193) : son état, son garde, et l'arrêt et
    # la relance de ce que le démarrage lance.
    app.state.restore = RestoreState(settings)
    app.state.runtime = Runtime(
        stop=lambda: _stop_runtime(app, pool_seconds=30.0),
        start=lambda fresh: _start_runtime(app, fresh=fresh),
    )
    # Surface MCP : un résolveur par sorte de jeton (clés d'API, puis OAuth) ;
    # un jeton qu'aucun ne reconnaît est refusé (fermé par défaut).
    mcp_resolvers: list[CallerResolver] = [
        resolve_api_key,
        resolve_oauth_token,
        resolve_companion_token,
    ]
    app.state.mcp_resolvers = mcp_resolvers
    app.state.mcp_session_manager = build_session_manager(app)
    # Moteurs des compagnons du catalogue. La fabrique HTTP est relue à chaque
    # appel : les tests la remplacent après la création de l'application.
    app.state.companion_runtimes = {
        GITHUB_COPILOT: CopilotRuntime(lambda: app.state.http_client_factory()),
        # Moteur Claude sur les connexions au protocole Anthropic (ticket 9ab86ed6).
        CLAUDE: ClaudeRuntime(),
        # Moteur « OpenAI et compatibles » sur les connexions au protocole OpenAI (ticket
        # a9f3cfea). Sa création coupe le traçage du SDK pour tout le processus.
        OPENAI: OpenAIRuntime(),
    }

    @app.get("/api/health")
    async def health(request: Request) -> Response:
        pool = request.app.state.pool
        report = await resolve_health(pool, settings)
        status_code = 200 if report.ok else 503
        # Décision de Gael (ticket 412b059a) : route publique (sonde, `dev-deploy.sh`), donc
        # réponse sobre ; le détail complet seulement pour un administrateur connecté. Base
        # injoignable ou saturée : on ne tente pas de l'identifier (seconde attente sous le
        # délai de la sonde) ; la cause est alors au journal.
        detailed = report.database.reachable and await resolve_viewer_is_admin(pool, request)
        body = report.to_dict() if detailed else report.public_dict()
        return JSONResponse(body, status_code=status_code)

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret.get_secret_value(),
        same_site="lax",
        https_only=settings.session_cookie_secure,
        max_age=int(SESSION_MAX_AGE.total_seconds()),
    )
    # API JSON consommée par le frontend React.
    app.include_router(api_session_router)
    app.include_router(api_licences_router)
    app.include_router(api_about_router)
    app.include_router(api_app_title_router)
    app.include_router(api_secrets_router)
    app.include_router(api_my_secrets_router)
    app.include_router(api_mail_router)
    app.include_router(api_signup_settings_router)
    app.include_router(api_signup_configs_router)
    app.include_router(api_public_url_router)
    app.include_router(api_import_api_hosts_router)
    app.include_router(api_signup_router)
    app.include_router(api_oidc_router)
    app.include_router(api_connections_router)
    # Avant le routeur des connexions de base : ses chemins fixes (`/salesforce/...`)
    # ne doivent pas être pris pour un identifiant de connexion.
    app.include_router(api_salesforce_connections_router)
    app.include_router(api_db_connections_router)
    app.include_router(api_spaces_router)
    app.include_router(api_branches_router)
    app.include_router(api_referentiels_read_router)
    app.include_router(api_referentiels_router)
    app.include_router(api_cartographie_router)
    app.include_router(api_cartographie_domains_router)
    app.include_router(api_cartographie_objects_router)
    app.include_router(api_cartographie_key_rules_router)
    app.include_router(api_cartographie_object_tags_router)
    app.include_router(api_cartographie_diagram_tags_router)
    app.include_router(api_cartographie_object_related_router)
    app.include_router(api_cartographie_object_lock_router)
    app.include_router(api_cartographie_object_links_router)
    app.include_router(api_cartographie_sequence_export_router)
    app.include_router(api_cartographie_process_export_router)
    app.include_router(api_cartographie_object_columns_router)
    app.include_router(api_cartographie_referentiels_router)
    app.include_router(api_cartographie_model_export_router)
    app.include_router(api_cartographie_neighbourhood_router)
    app.include_router(api_cartographie_models_router)
    app.include_router(api_cartographie_processes_router)
    app.include_router(api_cartographie_decisions_router)
    app.include_router(api_cartographie_dmn_settings_router)
    app.include_router(api_cartographie_sequences_router)
    app.include_router(api_cartographie_sequence_icons_router)
    app.include_router(api_cartographie_sequence_settings_router)
    app.include_router(api_cartographie_liaisons_router)
    app.include_router(api_cartographie_gabarits_router)
    app.include_router(api_cartographie_fiches_router)
    app.include_router(api_contrats_router)
    app.include_router(api_contrats_files_router)
    # Contrat de messages (MOM, ticket 49e90b62).
    app.include_router(api_contrats_messages_router)
    app.include_router(api_contrats_migrate_router)
    app.include_router(api_contrats_associate_router)
    # PDF d'une version de contrat (ticket 93a2df79).
    app.include_router(api_contrats_pdf_router)
    # Lien public d'un contrat (ticket a5207031) : la diffusion sur la fiche, et la page
    # publique, lue sans compte (aucune session n'y est lue ni exigée).
    app.include_router(api_contrats_public_router)
    app.include_router(contrats_public_page_router)
    # Clichés de diagramme : liste et création, puis le lien public sans compte (713ea657).
    app.include_router(api_snapshots_router)
    # Resynchronisation à la publication du brouillon (417b9411).
    app.include_router(api_snapshots_draft_router)
    app.include_router(snapshots_public_router)
    # Version par URL (ticket 88b24cc4).
    app.include_router(api_contrats_url_router)
    # Vues des contrats (ticket 9cfc2116) : les Réglages, et la vue d'une version.
    app.include_router(api_contrats_views_router)
    app.include_router(api_contrats_view_version_router)
    # Schémas complémentaires d'une opération (tickets 937bfcea, 91d29a37).
    app.include_router(api_contrats_schemas_router)
    # Définitions d'entreprise, le glossaire métier (epic b4ec4298, ticket 2b3be079).
    app.include_router(api_definitions_router)
    app.include_router(api_definitions_model_router)
    app.include_router(api_definitions_cultures_router)
    app.include_router(api_documentation_router)
    # Menu « Thèmes » : la liste et l'écran d'un thème (epic « Thèmes », ticket eae7f3df).
    app.include_router(api_themes_router)
    # Remarques sur les objets publiés (epic « Remarques », ticket 1).
    app.include_router(api_remarks_router)
    # « Mes remarques » et l'enveloppe du menu utilisateur (epic « Remarques », ticket 4).
    app.include_router(api_remark_inbox_router)
    app.include_router(api_remark_admin_router)
    app.include_router(api_global_search_router)
    app.include_router(api_referentiel_imports_router)
    app.include_router(api_cartographie_imports_router)
    # Contrats d'import, « Connecteurs Imports » du menu Réglages (ticket 7b164d3f).
    app.include_router(api_import_contracts_router)
    # Éditeur de template JSLT (urban-json-editor) : ses assets sous /api,
    # seul préfixe relayé par le nginx du front ; jamais par un CDN.
    app.include_router(api_jslt_editor_router)
    urban_json_editor.mount(app, JSLT_EDITOR_PATH)
    # Éditeur de diagrammes ArchiMate (urban-archimate) : ses assets sous /api aussi.
    urban_archimate.mount(app, ARCHIMATE_EDITOR_PATH)
    # Et celui des processus BPMN (urban-bpmn), même principe.
    urban_bpmn.mount(app, BPMN_EDITOR_PATH)
    # Et celui des décisions DMN (urban-dmn, ticket 370d1409).
    urban_dmn.mount(app, DMN_EDITOR_PATH)
    # Et celui des diagrammes de séquence (urban-sequence, epic « Cartographie — diagrammes
    # de séquence »).
    urban_sequence.mount(app, SEQUENCE_EDITOR_PATH)
    # Et celui des diagrammes de classes et entité-relation (urban-class, epic dfd37035).
    urban_class.mount(app, CLASS_EDITOR_PATH)
    app.include_router(api_sources_router)
    app.include_router(api_contract_naming_presets_router)
    app.include_router(api_branch_watch_router)
    app.include_router(api_space_plugins_router)
    app.include_router(api_companion_journal_router)
    app.include_router(api_parsing_profiles_router)
    app.include_router(api_parsing_router)
    app.include_router(api_curation_router)
    app.include_router(api_curation_assets_router)
    app.include_router(api_curation_links_router)
    app.include_router(api_contract_explorer_router)
    app.include_router(api_raw_explorer_router)
    app.include_router(api_governance_router)
    app.include_router(api_tag_rules_router)
    app.include_router(api_relation_profiles_router)
    app.include_router(api_classification_rules_router)
    app.include_router(api_classification_removals_router)
    app.include_router(api_tag_removals_router)
    app.include_router(api_certifications_router)
    app.include_router(api_classifications_router)
    app.include_router(api_audit_router)
    # Sauvegarde de l'instance, page des Réglages (ticket 4bd30611).
    app.include_router(api_backup_router)
    app.include_router(api_restore_router)
    app.include_router(api_settings_router)
    app.include_router(api_export_theme_router)
    app.include_router(api_color_styles_router)
    app.include_router(api_space_color_style_router)
    app.include_router(api_domains_router)
    app.include_router(api_profiles_router)
    app.include_router(api_users_router)
    app.include_router(api_welcome_router)
    app.include_router(api_teams_router)
    app.include_router(api_space_teams_router)
    app.include_router(api_space_user_rights_router)
    app.include_router(api_abandoned_branches_router)
    app.include_router(api_space_connections_router)
    app.include_router(api_kind_rights_router)
    app.include_router(api_credentials_router)
    app.include_router(api_drafts_router)
    app.include_router(api_draft_revert_router)
    app.include_router(api_leftover_raw_router)
    app.include_router(api_publish_router)
    app.include_router(api_shelf_router)
    app.include_router(api_reviews_router)
    app.include_router(api_agent_profiles_router)
    app.include_router(api_api_keys_router)
    app.include_router(api_oauth_router)
    app.include_router(api_agent_connections_router)
    app.include_router(api_companions_router)
    app.include_router(api_companions_admin_router)
    app.include_router(api_companion_roles_router)
    app.include_router(api_companion_connections_router)
    app.include_router(api_companion_choice_router)
    app.include_router(api_companion_choice_rules_router)
    app.include_router(api_companion_skills_router)
    app.include_router(api_companion_imports_router)
    # MCP supplémentaires des compagnons : back-office et page de chacun (ticket e1c4c9ae).
    app.include_router(api_companion_mcp_router)
    # Clés personnelles des connexions de modèles (ticket cbcd24b2).
    app.include_router(api_companion_personal_keys_router)
    app.include_router(api_companions_me_router)
    # Flux OIDC : navigations du navigateur (redirections), pas de l'API JSON.
    app.include_router(oidc_login_router)
    # Bug 926b3dc1 : les composants d'édition sont revalidés à chaque chargement, pour
    # qu'une montée de version soit vue sans vider le cache du navigateur.
    app.add_middleware(
        NoCacheAssets,
        prefixes=[
            JSLT_EDITOR_PATH,
            ARCHIMATE_EDITOR_PATH,
            BPMN_EDITOR_PATH,
            DMN_EDITOR_PATH,
            SEQUENCE_EDITOR_PATH,
            CLASS_EDITOR_PATH,
        ],
    )
    # Ajouté en dernier, donc le plus à l'extérieur : `/mcp` est aiguillé avant
    # la session et le routeur de l'IHM (voir mcp_surface/guard.py).
    app.add_middleware(McpSurfaceMiddleware)
    # Plus à l'extérieur encore que la garde MCP, pour couvrir `/mcp` comme l'API :
    # `NaN` / `Infinity` refusés dès la lecture du corps JSON (décision de Gael, ticket
    # c2fd0ee1). Une requête MCP sans jeton refusée ici reçoit l'erreur d'analyse avant
    # le 401 : elle n'apprend rien de plus (aucune donnée n'est lue).
    app.add_middleware(NonFiniteJsonGuard)
    # Étiquette des mesures de lecture (ticket b1063fe5) : gabarit de la route HTTP.
    app.add_middleware(ReadTimingLabelMiddleware)
    # Taille maximale du corps (faille H7) : devant la garde JSON, qui lit tout le corps
    # en mémoire, et avant toute session ; refus 413 sans dépendre de nginx.
    app.add_middleware(BodySizeLimit)
    # Restauration d'une sauvegarde (ticket 2f779193) : le plus à l'extérieur, pour que
    # rien n'entre pendant qu'elle remplace la base et les volumes, ni la surface MCP ni
    # les pages publiques.
    app.add_middleware(RestoreGuard, state=app.state.restore)
    return app
