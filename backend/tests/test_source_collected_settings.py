"""Déclarer une source comme celle collectée dans l'espace (décision de Gael, ticket
e59f8a26) : ce qui est comparé, ce qui ne l'est pas."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ossie_studio.sources.collected_settings import settings_differences
from ossie_studio.sources.manifest import SourceManifest
from ossie_studio.sources.raw_store import RawCollection

PARAMS: dict[str, Any] = {
    "repository": "org/api",
    "branch": "main",
    "exclusions": ["docs", "tests"],
    "parsers": {"profile": "csharp"},
}


def _collected(**over: Any) -> RawCollection:
    values: dict[str, Any] = {
        "source_slug": "api",
        "collected_at": datetime(2026, 12, 9, tzinfo=UTC),
        "source_head": "abc",
        "branch_slug": "work/principale",
        "collected_by": "a@a",
        "added": 0,
        "modified": 0,
        "deleted": 0,
        "unchanged": 0,
        "reevaluated": 0,
        "source_label": "API",
        "source_type": "git",
        "source_connection": "github",
        "source_parameters": PARAMS,
    }
    return RawCollection(**{**values, **over})


def _manifest(**over: Any) -> SourceManifest:
    values: dict[str, Any] = {
        "slug": "api",
        "label": "API",
        "type": "git",
        "connection": "github",
        "parameters": dict(PARAMS),
    }
    return SourceManifest(**{**values, **over})


def test_memes_reglages_autre_libelle_et_ordre_de_cles_declaration_conforme() -> None:
    reordered = dict(reversed(list(PARAMS.items())))
    manifest = _manifest(label="Autre libellé", parameters=reordered, triage=[{"rule": "x"}])
    assert settings_differences(_collected(), manifest) == []


def test_autre_depot_connexion_et_exclusions_sont_nommes() -> None:
    manifest = _manifest(
        connection="gitlab",
        parameters={**PARAMS, "repository": "org/autre", "exclusions": ["docs"]},
    )
    assert settings_differences(_collected(), manifest) == [
        "connection",
        "parameters.exclusions",
        "parameters.repository",
    ]


def test_parametre_ajoute_ou_retire_et_type_change_sont_des_differences() -> None:
    added = _manifest(parameters={**PARAMS, "directories": ["src"]})
    assert settings_differences(_collected(), added) == ["parameters.directories"]
    removed = {k: v for k, v in PARAMS.items() if k != "branch"}
    assert settings_differences(_collected(), _manifest(parameters=removed)) == [
        "parameters.branch"
    ]
    other_type = _manifest(type="postgres")
    assert settings_differences(_collected(), other_type) == ["type"]


def test_collecte_d_avant_la_migration_rien_a_comparer() -> None:
    """Paramètres non inscrits (collecte d'avant 0097) : la déclaration passe."""
    manifest = _manifest(connection="gitlab", parameters={"repository": "x"})
    assert settings_differences(_collected(source_parameters=None), manifest) == []
