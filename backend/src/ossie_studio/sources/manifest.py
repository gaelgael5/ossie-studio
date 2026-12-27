from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

from ossie_studio.db.text import is_storable, is_storable_json
from ossie_studio.forges.repository_name import repository_name_valid
from ossie_studio.slugs import slugify
from ossie_studio.sources.contract_naming import normalized_naming, validate_naming
from ossie_studio.sources.paths import is_valid_source_slug
from ossie_studio.sources.tri import validate_tri_rules
from ossie_studio.spaces.branch_service import is_valid_git_ref

# Version du format de manifeste. Une évolution incompatible l'incrémente ;
# chaque version sait se relire. Le champ `version` du fichier fait foi.
# Version 2 : clés en anglais (la version 1 avait des clés françaises). On écrit
# toujours la version courante ; une version 1 est convertie à la lecture pour
# qu'un dépôt existant reste lisible sans migration.
MANIFEST_VERSION = 2
LEGACY_MANIFEST_VERSION = 1

GIT_TYPE = "git"
# Les types « base » partagent la même forme de paramètres ; le type vaut le
# moteur de la connexion choisie.
DB_TYPES = ("postgres", "sqlserver", "snowflake")
# Une org Salesforce, lue par une connexion Salesforce (ticket 8ee7db0e) : tous ses
# objets, sans filtre — le tri se fait en curation.
SALESFORCE_TYPE = "salesforce"
# Un environnement de déploiement dbt Cloud, lu par une connexion dbt Cloud (ticket
# 8871061f) : tous ses nœuds, sans filtre — le tri se fait en curation.
DBT_CLOUD_TYPE = "dbt-cloud"
# Le dépôt de contrats a quitté les Sources pour l'espace Contrats (ticket e3ea0336) :
# une source `openapi` encore présente est signalée « type inconnu », sans plantage.
SOURCE_TYPES = (GIT_TYPE, *DB_TYPES, SALESFORCE_TYPE, DBT_CLOUD_TYPE)

# Clés autorisées, par type. Toute autre clé est refusée (manifeste strict).
# `parsing_profile` : le profil de parsing suivi (Gael, 08/12/2026) ; il remplace la
# liste `parsers`, gardée pour les manifestes d'avant les profils.
# `salesforce_org` : la source `salesforce` dont le code Apex vise les objets (ticket 590c6db9) ;
# absente, la seule org de l'espace.
_GIT_KEYS = {
    "repository",
    "branch",
    "directories",
    "parsers",
    "parsing_profile",
    "exclusions",
    "salesforce_org",
}
# `relation_profiles` : profils de relations virtuelles choisis (ticket b5f333b4).
_DB_KEYS = {"database", "schemas", "exclusions", "relation_profiles"}
# `quota_reserve_percent` : part du quota quotidien d'appels d'API à laisser à l'org
# (la collecte s'arrête quand il en reste moins) ; `record_type_values` : lire, par
# record type, les valeurs de picklist autorisées. Aucune clé ne filtre les objets.
_SALESFORCE_KEYS = {"quota_reserve_percent", "record_type_values"}
# `environment_id` : l'environnement de déploiement lu, choisi dans la liste de la connexion.
_DBT_CLOUD_KEYS = {"environment_id"}
# `contract_naming` : la règle de nommage des contrats exposés (ticket 02db8d37), hors de
# `parameters` : elle ne change rien à la collecte (`collected_settings` ne la compare pas).
_TOP_KEYS = {
    "version",
    "slug",
    "label",
    "type",
    "connection",
    "parameters",
    "contract_naming",
    "owner",
    "contract_domain",
    "triage",
}

# Correspondance version 1 (française) → version 2 (anglaise). Seules les clés
# renommées y figurent ; une clé absente de la table est reprise telle quelle,
# et la validation stricte de la version 2 refuse ensuite toute clé inconnue.
_LEGACY_TOP_KEYS = {"connexion": "connection", "parametres": "parameters", "tri": "triage"}
_LEGACY_PARAM_KEYS = {
    "depot": "repository",
    "branche": "branch",
    "repertoires": "directories",
    "parseurs": "parsers",
    "base": "database",
}


class ManifestError(Exception):
    """Manifeste invalide. Porte la liste des champs fautifs, pour le contrat
    d'erreur de l'API."""

    def __init__(self, fields: list[str]) -> None:
        super().__init__(", ".join(fields))
        self.fields = fields


@dataclass(frozen=True)
class SourceManifest:
    slug: str
    label: str
    type: str
    connection: str
    parameters: dict[str, Any]
    # Règles de tri (écarter le bruit) ; section dédiée versionnée avec la source.
    triage: list[dict[str, Any]] = field(default_factory=list)
    # Règle de nommage des contrats (`contract_naming.NamingRule.to_mapping`), ou la
    # référence d'un préréglage `{preset: <slug>}` (ticket 369cfbd2) ; None : pas de
    # règle, l'exposition propose ce qu'elle proposait avant (ticket 02db8d37). La règle
    # appliquée se lit par `contract_naming.effective_rule`.
    contract_naming: dict[str, Any] | None = None
    # Propriétaire de la source (ticket 83d5fc46, epic 672f74a7) : un objet de la
    # cartographie désigné « type/CLÉ », comme `proprietaire` d'un `contrat.yaml` ; vide :
    # aucun. Hors de `parameters` comme `contract_naming` : il ne change rien à la collecte.
    # Contrôlé à l'écriture (`sources/source_owner.py`) ; un objet disparu ou devenu non
    # associable ensuite est signalé par la liste des sources, jamais effacé d'ici.
    owner: str = ""
    # Domaine des contrats exposés depuis la source (Gael, 19/12/2026 : « s'il est renseigné
    # dans l'exposition tu le remplis par défaut ») : le slug d'un domaine de l'espace
    # Contrats ; vide : aucun, la fenêtre d'exposition fait choisir. Un défaut seulement :
    # un contrat existant reste dans son domaine, et la personne peut en choisir un autre.
    contract_domain: str = ""

    def to_mapping(self) -> dict[str, Any]:
        mapping: dict[str, Any] = {
            "version": MANIFEST_VERSION,
            "slug": self.slug,
            "label": self.label,
            "type": self.type,
            "connection": self.connection,
            "parameters": self.parameters,
        }
        if self.contract_naming:  # omise sans règle, comme `triage`
            mapping["contract_naming"] = self.contract_naming
        if self.owner:  # omise sans propriétaire : un manifeste sans lui reste inchangé
            mapping["owner"] = self.owner
        if self.contract_domain:  # omis sans domaine, comme le propriétaire
            mapping["contract_domain"] = self.contract_domain
        if self.triage:  # omise quand vide : un manifeste sans règle reste inchangé
            mapping["triage"] = self.triage
        return mapping


def _str_list(value: Any) -> list[str] | None:
    if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
        return None
    return list(value)


def _validate(data: dict[str, Any]) -> list[str]:
    """Rend la liste des champs fautifs d'un manifeste (vide = valide)."""
    errors: list[str] = []
    unknown = set(data) - _TOP_KEYS
    # `key=str` (ticket 68c4c00a) : YAML lit `on`, `null`, `1` comme booléen, nul ou
    # entier ; trier des clés de types différents levait TypeError au lieu du refus
    # nommé. Même ordre qu'avant quand toutes les clés sont du texte. Idem plus bas
    # pour les clés de `parameters`.
    errors += [f"unknown_key:{k}" for k in sorted(unknown, key=str)]

    if data.get("version") != MANIFEST_VERSION:
        errors.append("version_unsupported")

    slug = data.get("slug")
    if not isinstance(slug, str) or not is_valid_source_slug(slug):
        errors.append("slug_invalid")

    # Ticket aba7b174 (décision de Gael, 27/12/2026 : « refuser à la saisie ») : le libellé,
    # la connexion et les paramètres partent tels quels en base avec chaque collecte
    # (`raw_collections`) ; un texte que PostgreSQL refuse y ferait échouer toute collecte
    # de la source, sans cause. Refusé ici, avec la règle de `db/text.py` : à la
    # déclaration comme à la lecture d'un manifeste poussé hors d'Ossie (la source est
    # alors en erreur, et la liste des sources nomme le champ).
    label = data.get("label")
    if not isinstance(label, str) or not label.strip():
        errors.append("label_required")
    elif not is_storable(label):
        errors.append("label_unstorable")

    source_type = data.get("type")
    if source_type not in SOURCE_TYPES:
        errors.append("type_unknown")

    connection = data.get("connection")
    if not isinstance(connection, str) or not connection.strip():
        errors.append("connection_required")
    elif not is_storable(connection):
        errors.append("connection_unstorable")

    params = data.get("parameters")
    if not isinstance(params, dict):
        errors.append("parameters_invalid")
    else:
        if not is_storable_json(params):
            # Clés comprises, et les textes que les contrôles par type ne lisent pas
            # (répertoires, exclusions, schémas, profils de relations, base).
            errors.append("parameters_unstorable")
        if source_type == GIT_TYPE:
            errors += _validate_git_params(params)
        elif source_type in DB_TYPES:
            errors += _validate_db_params(params)
        elif source_type == SALESFORCE_TYPE:
            errors += _validate_salesforce_params(params)
        elif source_type == DBT_CLOUD_TYPE:
            errors += _validate_dbt_cloud_params(params)

    errors += validate_naming(data.get("contract_naming"))
    # La forme « type/CLÉ », l'existence et le type de l'objet se contrôlent à l'écriture,
    # avec la cartographie de la vue (`source_owner.check_source_owner`) : le manifeste
    # seul ne les connaît pas, et un objet disparu ne doit pas rendre la source illisible.
    if "owner" in data and not isinstance(data["owner"], str):
        errors.append("owner_invalid")
    domain = data.get("contract_domain")
    if domain is not None and (
        not isinstance(domain, str) or domain != slugify(domain, fallback="")
    ):
        errors.append("contract_domain_invalid")
    errors += validate_tri_rules(data.get("triage"))
    return errors


def _validate_git_params(params: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    errors += [f"unknown_key:parameters.{k}" for k in sorted(set(params) - _GIT_KEYS, key=str)]
    repository = params.get("repository")
    if not isinstance(repository, str) or not repository.strip():
        errors.append("repository_required")
    elif not repository_name_valid(repository):
        # Un nom qui sortirait du chemin du dépôt (ticket ad34d808) : la source est en
        # erreur, ni collectée ni surveillée, sans aucun appel à la forge.
        errors.append("repository_invalid")
    branch = params.get("branch")
    if not isinstance(branch, str) or not branch.strip():
        errors.append("branch_required")
    elif not is_valid_git_ref(branch):
        # Ticket 65931471 : le nom est passé à git ; un nom qui commence par `-` y serait
        # lu comme une option. Refusé à la déclaration comme à la lecture d'un manifeste
        # poussé hors d'Ossie : la source est en erreur, ni collectée ni surveillée.
        errors.append("branch_invalid")
    if "directories" in params and _str_list(params["directories"]) is None:
        errors.append("directories_invalid")
    # Une source Git doit choisir au moins un parseur (socle des parseurs) : par son
    # profil de parsing, ou par sa liste propre (manifestes d'avant les profils).
    parsers = params.get("parsers")
    profile = params.get("parsing_profile")
    if "parsing_profile" in params:
        if not isinstance(profile, str) or not profile.strip():
            errors.append("parsing_profile_invalid")
        if "parsers" in params and _str_list(parsers) is None:
            errors.append("parsers_invalid")
    elif "parsers" not in params:
        errors.append("parsers_required")
    elif _str_list(parsers) is None:
        errors.append("parsers_invalid")
    elif not parsers:
        errors.append("parsers_required")
    if "exclusions" in params and _str_list(params["exclusions"]) is None:
        errors.append("exclusions_invalid")
    org = params.get("salesforce_org")
    if "salesforce_org" in params and not (isinstance(org, str) and is_valid_source_slug(org)):
        errors.append("salesforce_org_invalid")
    return errors


def _validate_db_params(params: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    errors += [f"unknown_key:parameters.{k}" for k in sorted(set(params) - _DB_KEYS, key=str)]
    if not isinstance(params.get("database"), str) or not str(params.get("database")).strip():
        errors.append("database_required")
    for key in ("schemas", "exclusions", "relation_profiles"):
        if key in params and _str_list(params[key]) is None:
            errors.append(f"{key}_invalid")
    return errors


def _validate_dbt_cloud_params(params: dict[str, Any]) -> list[str]:
    errors = [f"unknown_key:parameters.{k}" for k in sorted(set(params) - _DBT_CLOUD_KEYS, key=str)]
    environment = params.get("environment_id")
    if "environment_id" not in params:
        errors.append("environment_id_required")
    elif not dbt_environment_id(environment):
        errors.append("environment_id_invalid")
    return errors


def dbt_environment_id(value: Any) -> str:
    """L'identifiant d'environnement dbt d'un manifeste (entier, ou chaîne de chiffres), en
    chaîne ; vide s'il est mal formé."""
    if isinstance(value, bool):
        return ""
    text = str(value).strip() if isinstance(value, (int, str)) else ""
    return text if text.isascii() and text.isdigit() and len(text) <= 18 else ""


def _validate_salesforce_params(params: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    unknown = sorted(set(params) - _SALESFORCE_KEYS, key=str)
    errors += [f"unknown_key:parameters.{k}" for k in unknown]
    reserve = params.get("quota_reserve_percent")
    if "quota_reserve_percent" in params and (
        isinstance(reserve, bool) or not isinstance(reserve, int) or not 0 <= reserve <= 100
    ):
        errors.append("quota_reserve_percent_invalid")
    if "record_type_values" in params and not isinstance(params["record_type_values"], bool):
        errors.append("record_type_values_invalid")
    return errors


def _upgrade_legacy(data: dict[str, Any]) -> dict[str, Any]:
    """Convertit un manifeste version 1 (clés françaises) en version 2. Une clé
    déjà anglaise dans une version 1 n'est pas devinée : elle reste et sera
    refusée par la validation, comme toute clé inconnue."""
    upgraded = {_LEGACY_TOP_KEYS.get(k, k): v for k, v in data.items()}
    upgraded["version"] = MANIFEST_VERSION
    params = upgraded.get("parameters")
    if isinstance(params, dict):
        upgraded["parameters"] = {_LEGACY_PARAM_KEYS.get(k, k): v for k, v in params.items()}
    return upgraded


def manifest_from_mapping(data: dict[str, Any]) -> SourceManifest:
    """Valide puis construit un manifeste depuis un mapping (lu d'un fichier ou
    reçu de l'API). Lève ManifestError avec les champs fautifs."""
    if data.get("version") == LEGACY_MANIFEST_VERSION:
        data = _upgrade_legacy(data)
    errors = _validate(data)
    if errors:
        raise ManifestError(errors)
    return SourceManifest(
        slug=str(data["slug"]),
        label=str(data["label"]).strip(),
        type=str(data["type"]),
        connection=str(data.get("connection") or ""),
        parameters=dict(data["parameters"]),
        triage=list(data.get("triage") or []),
        contract_naming=normalized_naming(data.get("contract_naming")),
        owner=str(data.get("owner") or "").strip(),
        contract_domain=str(data.get("contract_domain") or ""),
    )


def parse_manifest(text: str) -> SourceManifest:
    """Parse le YAML d'un manifeste et le valide. YAML illisible → ManifestError."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        raise ManifestError(["yaml_invalid"]) from None
    if not isinstance(data, dict):
        raise ManifestError(["yaml_invalid"])
    return manifest_from_mapping(data)


def dump_manifest(manifest: SourceManifest) -> str:
    """Sérialise un manifeste en YAML déterministe (clés dans l'ordre du format,
    lisible dans une revue de diff)."""
    return yaml.safe_dump(
        manifest.to_mapping(), sort_keys=False, allow_unicode=True, default_flow_style=False
    )
