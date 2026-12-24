from __future__ import annotations

from collections.abc import Mapping

from ossie_studio.databases import dbt_cloud, salesforce
from ossie_studio.databases.base import ENGINES, DatabaseEngine, DbEngineFormSpec
from ossie_studio.databases.dbt_cloud import DbtCloudEngine
from ossie_studio.databases.postgres import PostgresEngine
from ossie_studio.databases.salesforce import SalesforceEngine
from ossie_studio.databases.snowflake import SnowflakeEngine
from ossie_studio.databases.sqlserver import SqlServerEngine

_ENGINES: dict[str, DatabaseEngine] = {
    "postgres": PostgresEngine(),
    "sqlserver": SqlServerEngine(),
    "snowflake": SnowflakeEngine(),
    "salesforce": SalesforceEngine(),
    "dbt-cloud": DbtCloudEngine(),
}

# Paramètres qu'une connexion de ce moteur reçoit de l'écran ; le reste vient de la
# vérification (org, compte…). Un moteur absent garde tout ce que l'écran envoie.
_ENTERED_PARAMS: dict[str, tuple[str, ...]] = {
    salesforce.ENGINE: ("domain", "client_id", "mode"),
    dbt_cloud.ENGINE: ("account_id", "access_url", "discovery_url"),
}
# Faits en clair d'une connexion que la liste affiche, appris à la vérification. Jamais
# un secret : ni secret client, ni jeton n'est dans les paramètres.
_DETAIL_KEYS: dict[str, tuple[str, ...]] = {
    salesforce.ENGINE: ("mode", "org_id", "org_name", "api_version"),
    dbt_cloud.ENGINE: ("account_id", "account_name", "plan", "discovery_url", "environments"),
}


def get_engine(engine: str) -> DatabaseEngine:
    """Rend le moteur d'une base. Ajouter un moteur = une entrée ici et une
    implémentation, sans toucher aux écrans ni aux consommateurs."""
    found = _ENGINES.get(engine)
    if found is None:
        msg = f"Moteur inconnu : {engine}"
        raise ValueError(msg)
    return found


def entered_params(engine: str, raw: Mapping[str, str]) -> dict[str, str]:
    """Les paramètres saisis que ce moteur accepte de l'écran."""
    keep = _ENTERED_PARAMS.get(engine)
    return {k: v for k, v in raw.items() if keep is None or k in keep}


def connection_details(engine: str, params: Mapping[str, object]) -> dict[str, str]:
    """Les faits en clair d'une connexion de ce moteur, pour la liste ({} : aucun)."""
    return {key: str(params.get(key) or "") for key in _DETAIL_KEYS.get(engine, ())}


def is_known_engine(engine: str) -> bool:
    return engine in ENGINES


def list_engine_specs() -> list[DbEngineFormSpec]:
    """Descriptions de formulaire des moteurs enregistrés, pour le menu
    « Ajouter une base » et les popups dédiées."""
    return [engine.form_spec() for engine in _ENGINES.values()]


def secret_destination(engine: str, params: Mapping[str, object]) -> str | None:
    """Où une connexion de ce moteur, avec ces paramètres, envoie son secret
    (`secretstore/destinations.py`) ; None pour un moteur inconnu."""
    if engine not in _ENGINES:
        return None
    return _ENGINES[engine].secret_destination(
        {k: str(v) for k, v in params.items() if v is not None}
    )
