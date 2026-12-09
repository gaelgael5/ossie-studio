"""Une source déclarée comme celle qui a été collectée dans l'espace (décision de Gael,
ticket e59f8a26).

Le raw d'une source est commun à tout l'espace : une seconde branche qui déclarerait le
même nom avec un autre dépôt, une autre connexion ou d'autres exclusions écraserait, à sa
collecte, le raw que les autres branches explorent (« les sources ne sont pas disponibles
pour chacun mais l'exploration des raws est accessible pour tout le monde »). La
déclaration est donc refusée tant que ses réglages diffèrent de ceux de la dernière
collecte de l'espace.

Comparés : le type, la connexion et tous les paramètres (dépôt, branche, répertoires,
exclusions, profil de parsing, base, schémas…), qui décident de ce que la collecte écrit.
Écartés : le libellé (affichage) et les règles de tri (curation, sans effet sur le raw).
"""

from __future__ import annotations

import json
from typing import Any

from ossie_studio.sources.manifest import SourceManifest
from ossie_studio.sources.raw_store import RawCollection


def _canonical(value: Any) -> str:
    # Comparaison par JSON trié : les paramètres collectés reviennent de `jsonb`, ceux de la
    # déclaration du YAML du manifeste ; l'ordre des clés ne compte pas.
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def settings_differences(collected: RawCollection, manifest: SourceManifest) -> list[str]:
    """Les réglages de `manifest` qui diffèrent de la collecte de l'espace, nommés comme
    dans le manifeste (`type`, `connection`, `parameters.<clé>`). Vide : la déclaration
    est conforme, ou la collecte n'a pas inscrit ses réglages (avant la migration 0098),
    auquel cas rien ne permet de comparer et la déclaration passe."""
    if collected.source_parameters is None:
        return []
    differ: list[str] = []
    if collected.source_type and collected.source_type != manifest.type:
        differ.append("type")
    if collected.source_connection != manifest.connection:
        differ.append("connection")
    before, after = collected.source_parameters, manifest.parameters
    for key in sorted(set(before) | set(after)):
        if _canonical(before.get(key)) != _canonical(after.get(key)):
            differ.append(f"parameters.{key}")
    return differ
