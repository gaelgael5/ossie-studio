"""Extracteur d'org Salesforce (ticket 8ee7db0e) : transforme un objet normalisé
(lu dans l'org par `sources/salesforce_org.py`) en schéma, au format raw commun des
objets Salesforce (Conventions des schémas Salesforce, docflow ossie-studio,
Documentation).

Comme pour l'extracteur de catalogue SQL, il n'y a pas de fichier original :
l'« original » d'un objet est sa description **normalisée**, sérialisée de façon
déterministe (`salesforce_format.object_to_source`) — ordre stable des champs, des
valeurs et des record types, ni horodatage ni adresse. Le socle de collecte calcule
le checksum sur cette forme : un objet dont la structure n'a pas changé n'est pas
retransformé. `source`, dans le manifeste technique, vaut le nom d'API de l'objet.

L'extracteur ne fait aucun appel : il assemble. Le schéma sort du **même**
assembleur que celui du parseur de dépôt SFDX (`salesforce_format.build_schema`).
"""

from __future__ import annotations

from collections.abc import Collection

from ossie_studio.parsers.base import (
    CIBLE_RAW,
    ParsedObject,
    ParserError,
    PluginContext,
    PluginParam,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.parsers.salesforce_format import (
    FORMAT_VERSION,
    build_schema,
    object_from_source,
)

EXTRACTOR_ID = "salesforce"
# Version de l'extracteur lui-même (sa façon de lire et de traduire l'API).
EXTRACTOR_REVISION = "1.0"
_GLOBS = ["*"]


def extractor_version(api_version: str) -> str:
    """La version inscrite au manifeste technique : révision de l'extracteur, version
    du format raw commun et **version d'API** de la connexion. En changer une force
    la retransformation de tous les objets."""
    return f"{EXTRACTOR_REVISION}-format{FORMAT_VERSION}-api{api_version}"


class SalesforceExtractor:
    """Extracteur d'org pour une collecte. `keep` : les objets de l'org qui n'ont pas
    pu être lus cette fois (quota, description refusée) ; ils gardent leur dernier
    schéma."""

    cible = CIBLE_RAW
    id = EXTRACTOR_ID
    label = "Salesforce"

    def __init__(self, api_version: str, keep: Collection[str] = ()) -> None:
        self.version = extractor_version(api_version)
        self._keep = frozenset(keep)

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        from ossie_studio.sources.collect_core import schema_plugin_run

        return schema_plugin_run(context, self, keep=self._keep)

    def handles(self, path: str) -> bool:
        return matches_globs(_GLOBS, path)

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        objects: list[ParsedObject] = []
        for path, raw in sorted(files.items()):
            try:
                obj = object_from_source(raw)
            except (ValueError, TypeError, KeyError) as exc:
                raise ParserError("unreadable", str(exc)) from exc
            objects.append(
                ParsedObject(key=obj.name, sources=[path], schema=dump_schema(build_schema(obj)))
            )
        return objects
