"""Blocs de tests du serveur : l'unique endroit où est écrit « quoi lancer ».

Pourquoi : la suite complète met trois quarts d'heure ; un changement de quelques
lignes ne doit pas la rejouer. Chaque fichier ``test_*.py`` appartient à UN bloc
(un grand sujet de l'application), et chaque dossier de code est rattaché à un bloc.
Le fichier est volontairement sans dépendance (ni pytest ni l'application) :
``scripts/tests-serveur.py`` l'importe sans environnement.

Deux familles de tests, qui partitionnent la suite :
- les tests d'un bloc : ceux qui utilisent une base PostgreSQL (fixture
  ``test_database``, directement ou par une autre fixture) des fichiers du bloc ;
- les tests « sans base » : tous les autres, quel que soit leur fichier. Rapides,
  ils se lancent avec n'importe quel bloc (décision de Gael, 06/12/2026).
Un fichier peut mêler les deux : le bloc est celui du fichier, la famille est décidée
test par test (``blocks_plugin.py``). La somme des blocs et des tests sans base est
donc égale à la suite complète, sans test perdu ni compté deux fois.
"""

from __future__ import annotations

from fnmatch import fnmatch
from pathlib import Path

SANS_BASE = "sans-base"

# Nom du bloc -> motifs (fnmatch) sur le nom des fichiers de test. Un fichier doit
# correspondre à exactement un bloc : `tests/test_blocks.py` le vérifie, et la
# collecte refuse un fichier orphelin ou en double (un nouveau test ne peut pas être
# oublié). Pour un nouveau fichier, ajouter son motif dans le bloc de son sujet.
BLOCKS: dict[str, tuple[str, ...]] = {
    "cartographie": (
        "test_cartographie_*.py",
        "test_application_*.py",
        "test_diagrams_*.py",
        "test_module_anchors.py",
        "test_sequence_index.py",
        "test_railmap.py",
        "test_svg_path_format.py",
        "test_urban_class_mount.py",
        "test_relation_profiles.py",
        "test_validation_carto_models.py",
        "test_kind_rights_cartographie.py",
        # Import, exposition et fiches alignés sur les droits par type (ticket 7c2b2a5e).
        "test_kind_rights_imports.py",
        "test_kind_rights_exposition.py",
        # Clichés d'un diagramme exposés sur un site tiers (ticket 713ea657).
        "test_snapshots*.py",
    ),
    "domaines": (
        "test_domain_*.py",
        "test_domains*.py",
        "test_kind_rights_curation.py",
        "test_definitions*.py",
        "test_glossary_matching.py",
        "test_property_*.py",
        "test_schema_*.py",
        "test_jslt_sandbox.py",
    ),
    "referentiels": (
        "test_referentiel_*.py",
        "test_referentiels*.py",
    ),
    "contrats": (
        "test_contract_*.py",
        "test_contracts_*.py",
        "test_contrats_*.py",
        "test_openapi_*.py",
        "test_swagger2_convert.py",
        "test_jslt_engine.py",
        "test_jslt_paths.py",
    ),
    "imports": (
        "test_import_*.py",
        "test_imports_common.py",
        "test_imports_unreadable.py",
    ),
    "collecte-parseurs": (
        "test_collect_*.py",
        "test_parsing.py",
        "test_parsing_profiles.py",
        "test_apex_parser.py",
        "test_apex_grammar_build.py",
        "test_kotlin_java_parser.py",
        "test_python_parser.py",
        "test_sfdx_parser.py",
        "test_org_links.py",
        "test_typescript_parser.py",
        "test_*_cartography.py",
        "test_csharp_*.py",
        "test_treesitter.py",
        "test_sql_extract.py",
        "test_sqlserver_*.py",
        "test_snowflake_catalog.py",
        "test_postgres_catalog.py",
        "test_salesforce_*.py",
        "test_dbt_cloud_*.py",
        "test_markdown_parser.py",
        # Fichiers collectés piégés : temps linéaire, bombe YAML (ticket e4b892f0).
        "test_collecte_fichiers_pieges.py",
        "test_tri.py",
        "test_workdir.py",
        "test_worktrees.py",
        "test_source_*.py",
        "test_sources.py",
        "test_asset_files.py",
        "test_git_probe.py",
        # Seconde garde des commandes git du serveur (ticket b99d19b7).
        "test_git_guard.py",
        "test_connections.py",
        "test_db_connections.py",
        "test_connection_owners.py",
        "test_personal_connections.py",
        "test_connection_usage.py",
        "test_leftover_raw.py",
        "test_language.py",
    ),
    "raw-classification": (
        "test_raw_*.py",
        "test_explorer_*.py",
        "test_curation*.py",
        "test_classification_*.py",
        "test_tag_rules.py",
        "test_tag_rules_source_types.py",
        # Sources en attente de publication (ticket 15183a72).
        "test_pending_sources.py",
    ),
    "index-gouvernance": (
        "test_index_search*.py",
        "test_global_search*.py",
        "test_doc_index.py",
        "test_governance_*.py",
        "test_documentation_*.py",
        "test_themes_*.py",
        "test_read_timing*.py",
        "test_licences.py",
        "test_about.py",
        "test_editor_assets.py",
        "test_shelf.py",
    ),
    "mcp": ("test_mcp_*.py",),
    "compagnons": (
        "test_companion*.py",
        "test_agent_profiles.py",
    ),
    "comptes-droits": (
        "test_oidc_*.py",
        "test_oauth.py",
        "test_login*.py",
        "test_session_revocation.py",
        "test_users.py",
        "test_account_deletion.py",
        "test_teams.py",
        "test_space*.py",
        "test_signup_*.py",
        "test_mail_server.py",
        "test_welcome.py",
        "test_api_keys.py",
        "test_api_key_issuer_rights.py",
        "test_secret*.py",
        "test_personal_credentials.py",
        "test_bootstrap.py",
        "test_agent_account.py",
        "test_audit.py",
        "test_profiles.py",
        "test_grant_inclusion.py",
        "test_grant_write_paths.py",
        "test_kind_rights.py",
        "test_app_settings.py",
        "test_app_title.py",
        # Styles de couleur : réglage global, et style d'un espace.
        "test_color_styles.py",
        # Remarques sur les objets publiés (epic « Remarques », ticket 1).
        "test_remarks*.py",
    ),
    "publication-brouillon": (
        "test_draft_*.py",
        "test_publication_*.py",
        "test_branch*.py",
        "test_forges*.py",
        "test_roundtrip.py",
        "test_value_history.py",
        "test_validation_queue.py",
        "test_validation_rules.py",
    ),
    "socle": (
        "test_config.py",
        "test_crypto.py",
        "test_errors.py",
        "test_problem_codes.py",
        "test_json_guard.py",
        "test_body_limit.py",
        "test_conventions.py",
        "test_health.py",
        "test_migrate.py",
        "test_migration_slug_accents.py",
        "test_migration_space_repo.py",
        "test_migration_personal_connection_space.py",
        "test_migration_source_connection_prints.py",
        "test_migration_secret_no_sharing.py",
        "test_migration_companion_journal_kept.py",
        "test_migration_companion_conversation_space.py",
        "test_slugs*.py",
        "test_blocks.py",
        "test_db_passes.py",
        "test_db_pool.py",
        "test_db_like.py",
        # Ce que PostgreSQL refuse : filtre commun des textes, refus d'une valeur à
        # l'écriture (ticket bdc43b2a).
        "test_db_text.py",
        "test_tree_guard.py",
        "test_logsink.py",
        # Sauvegarde de l'instance (ticket 4bd30611).
        "test_backup*.py",
        # Restauration d'une sauvegarde (ticket 2f779193).
        "test_restore.py",
        # Scripts de déploiement (droits de `.env`, ticket a9c53845).
        "test_dev_deploy*.py",
        # Copie de `main` vers Azure Repos.
        "test_copier_vers_azure.py",
        # Stack d'installation : compte de la base (service db-roles), adresses des images.
        "test_deploy_*.py",
    ),
}

# Fichiers dont les tests créent leur propre base PostgreSQL sans passer par la
# fixture `test_database` (la détection par fixture ne les voit donc pas). Ils sont
# classés avec leur bloc, jamais dans « sans-base ». Un nouveau fichier de ce genre
# se repère en lançant « sans-base » sans PostgreSQL : il échoue (voir le runbook « Tests
# du serveur : quoi lancer, et quand », docflow ossie-studio, Documentation).
DB_WITHOUT_FIXTURE: tuple[str, ...] = (
    "test_postgres_catalog.py",
    "test_db_passes.py",
    "test_deploy_db_roles.py",
)

# Dossier ou fichier de code (relatif à la racine du dépôt) -> bloc(s) à lancer quand
# il change. Un chemin qui n'est PAS ici (app.py, db/, migrations, slugs.py, deps.py,
# errors.py, models.py, pyproject, conftest, helpers de tests...) est partagé par toute
# l'application : on lance tout. Dans le doute, plus, jamais moins.
_SRC = "backend/src/ossie_studio/"
CODE_BLOCKS: dict[str, tuple[str, ...]] = {
    _SRC + "cartographie/": ("cartographie",),
    _SRC + "diagram_text.py": ("cartographie",),
    _SRC + "snapshots/": ("cartographie",),
    _SRC + "api/snapshots.py": ("cartographie",),
    _SRC + "domains/": ("domaines",),
    _SRC + "definitions/": ("domaines",),
    _SRC + "condition_guards.py": ("domaines",),
    _SRC + "property_conditions.py": ("domaines",),
    # Lu par les conditions (domaines) et les calculs de la cartographie (ticket a8162553).
    _SRC + "jslt_paths.py": ("contrats", "domaines", "cartographie"),
    # Processus d'évaluation JSLT (ticket f285aac7) : conditions, champs calculés, imports.
    _SRC + "jslt_sandbox.py": ("domaines", "cartographie", "imports"),
    _SRC + "jslt_jobs.py": ("domaines", "cartographie", "imports"),
    _SRC + "property_controls.py": ("domaines",),
    _SRC + "property_display.py": ("domaines",),
    _SRC + "property_help.py": ("domaines",),
    _SRC + "schema_extend.py": ("domaines",),
    # Garde des JSON Schema écrits par les personnes (faille H5) : modèles des référentiels,
    # propriétés des types de la cartographie, modèle des définitions.
    _SRC + "schema_guard.py": ("referentiels", "cartographie", "domaines"),
    _SRC + "referentiels/": ("referentiels",),
    _SRC + "contrats/": ("contrats",),
    # Schéma officiel d'OpenAPI 3.1, lu par le test du contrat reconstruit (a3be8bb0).
    "backend/tests/fixtures/openapi/": ("contrats",),
    _SRC + "imports/": ("imports",),
    _SRC + "parsers/": ("collecte-parseurs",),
    # Grammaire Apex compilée seule pour l'image (ticket d1b32028).
    "backend/grammars/": ("collecte-parseurs",),
    _SRC + "sources/": ("collecte-parseurs",),
    _SRC + "connections/": ("collecte-parseurs",),
    _SRC + "databases/": ("collecte-parseurs",),
    _SRC + "volumes.py": ("collecte-parseurs",),
    _SRC + "doc_index/": ("index-gouvernance",),
    # La recherche globale (fenêtre Ctrl+K) lit l'index des documents.
    _SRC + "global_search/": ("index-gouvernance",),
    _SRC + "api/global_search.py": ("index-gouvernance",),
    _SRC + "governance/": ("index-gouvernance",),
    _SRC + "documentation/": ("index-gouvernance",),
    _SRC + "themes/": ("index-gouvernance",),
    _SRC + "read_timing.py": ("index-gouvernance",),
    _SRC + "licences.py": ("index-gouvernance",),
    _SRC + "api/about.py": ("index-gouvernance",),
    _SRC + "editor_assets.py": ("index-gouvernance",),
    _SRC + "mcp_surface/": ("mcp",),
    _SRC + "companions/": ("compagnons",),
    _SRC + "agent_profiles/": ("compagnons",),
    _SRC + "oidc/": ("comptes-droits",),
    _SRC + "oauth/": ("comptes-droits",),
    _SRC + "users/": ("comptes-droits",),
    _SRC + "teams/": ("comptes-droits",),
    _SRC + "spaces/": ("comptes-droits",),
    _SRC + "signup/": ("comptes-droits",),
    _SRC + "mail/": ("comptes-droits",),
    _SRC + "api_keys/": ("comptes-droits",),
    _SRC + "credentials/": ("comptes-droits",),
    _SRC + "secretstore/": ("comptes-droits",),
    _SRC + "audit/": ("comptes-droits",),
    _SRC + "profiles/": ("comptes-droits",),
    _SRC + "app_settings/": ("comptes-droits",),
    _SRC + "api/color_styles.py": ("comptes-droits",),
    _SRC + "remarks/": ("comptes-droits",),
    _SRC + "api/remarks.py": ("comptes-droits",),
    _SRC + "api/remark_inbox.py": ("comptes-droits",),
    _SRC + "api/remark_admin.py": ("comptes-droits",),
    _SRC + "drafts/": ("publication-brouillon",),
    _SRC + "forges/": ("publication-brouillon",),
    _SRC + "branch_watch/": ("publication-brouillon",),
    _SRC + "roundtrip.py": ("publication-brouillon",),
    _SRC + "backup/": ("socle",),
    _SRC + "api/backup.py": ("socle",),
    _SRC + "api/restore.py": ("socle",),
    _SRC + "caches.py": ("socle",),
}

# Racines sans test du serveur : l'écran. La documentation n'a plus de dossier dans le
# dépôt (elle vit dans docflow) ; un Markdown isolé est écarté par son suffixe.
NO_SERVER_TESTS = ("frontend/",)


def block_of_test_file(name: str) -> list[str]:
    """Blocs dont un motif retient ce nom de fichier (un seul attendu)."""
    return [b for b, patterns in BLOCKS.items() if any(fnmatch(name, p) for p in patterns)]


def list_test_files(tests_dir: Path) -> list[str]:
    return sorted(p.name for p in tests_dir.glob("test_*.py"))


def blocks_for_change(paths: list[str], root: Path) -> tuple[set[str] | None, list[str]]:
    """Blocs à lancer pour ces fichiers modifiés (chemins relatifs à la racine du dépôt).

    Rend (blocs, explications). ``None`` = toute la suite. Un ensemble vide = rien à
    lancer. Les tests sans base sont lancés par l'appelant dès qu'il y a au moins un
    bloc ou le « tout » ; seule la liste vide (ou écran/doc seuls) ne lance rien.
    """
    blocks: set[str] = set()
    why: list[str] = []
    for path in paths:
        if path.startswith(NO_SERVER_TESTS) or path.endswith(".md"):
            continue
        name = path.rsplit("/", 1)[-1]
        if path.startswith("backend/tests/") and path.count("/") == 2 and name.startswith("test_"):
            found = block_of_test_file(name)
            if found:
                blocks.update(found)
                continue
            if not (root / path).exists():  # fichier de test supprimé : rien à rejouer
                continue
            why.append(f"{path} : fichier de test sans bloc")
            return None, why
        match = next(
            (p for p in CODE_BLOCKS if path == p or (p.endswith("/") and path.startswith(p))), None
        )
        if match is None:
            why.append(f"{path} : partagé par toute l'application ou rattaché à aucun bloc")
            return None, why
        blocks.update(CODE_BLOCKS[match])
    return blocks, why
