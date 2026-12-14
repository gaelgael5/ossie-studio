"""Fichiers inclus par un diagramme PlantUML, collectés dans raw (ticket docflow
eb301079, epic « Explorateur raw — afficher tous les diagrammes PlantUML »).

Décision de Gael, 14/12/2026 : les `.iuml` et les fichiers sans `@start` cités par un
`!include` d'une même source sont copiés dans raw et fournis au moteur du navigateur.
Les diagrammes et les macros sont inventés (une boutique en ligne).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.models import GitSpace
from ossie_studio.parsers.diagrams import CAUSE_EXTERNAL_IMPORT
from ossie_studio.parsers.plantuml import (
    CAUSE_INCLUDE_MISSING,
    CAUSE_INCLUDE_OUTSIDE,
    INCLUDES_DIR,
    PLANTUML_PARSER_VERSION,
    include_closure,
    include_target,
    resolve_include,
)
from ossie_studio.sources.collect import SourceCollector
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_collect_service import _base_branch, _make_bare_with, _push, _raw, setup
from tests.test_raw_explorer import _manifest

__all__ = ["setup"]  # fixture importée : pytest la trouve dans ce module

_FLUX = """@startuml
title Passage de commande
!include macros.iuml
!include ../commun/styles.puml
BOUTIQUE(panier, "Panier")
@enduml
"""

# Inclus par le diagramme, sans bloc @start, et qui inclut à son tour (chaîne).
_MACROS = """!include chaine.iuml
!procedure BOUTIQUE($id, $libelle)
rectangle "$libelle" as $id
!endprocedure
"""
_CHAINE = '!$couleur = "#eeeeee"\n'
_STYLES = "skinparam monochrome true\n"

_DISTANTS = """@startuml
!include https://example.org/gabarits/commun.puml
!include <C4/C4_Container>
Person(client, "Client")
@enduml
"""

_ABSENT = """@startuml
!include introuvable.iuml
Alice -> Bob : bonjour
@enduml
"""

_HORS_SOURCE = """@startuml
!include ../../../hors-source.iuml
Alice -> Bob : bonjour
@enduml
"""


def _repo() -> dict[str, str]:
    return {
        "docs/archi/flux.puml": _FLUX,
        "docs/archi/macros.iuml": _MACROS,
        "docs/archi/chaine.iuml": _CHAINE,
        "docs/commun/styles.puml": _STYLES,
        # Personne ne l'inclut : il n'est pas copié.
        "docs/archi/inutile.iuml": "skinparam shadowing false\n",
        "docs/distants.puml": _DISTANTS,
        "docs/absent.puml": _ABSENT,
        "docs/hors.puml": _HORS_SOURCE,
    }


# --- lecture des cibles ----------------------------------------------------------------


def test_cible_locale_d_un_include() -> None:
    assert include_target("macros.iuml") == "macros.iuml"
    assert include_target('"dossier commun/styles.puml"') == "dossier commun/styles.puml"
    # Le sélecteur choisit un bloc ou une partie du fichier : le fichier est copié entier.
    assert include_target("modeles.puml!2") == "modeles.puml"
    assert include_target("modeles.puml!PARTIE") == "modeles.puml"
    assert include_target("https://example.org/x.puml") is None
    assert include_target("<C4/C4_Container>") is None
    assert include_target("$DOSSIER/x.iuml") is None
    assert include_target("%dirpath()/x.iuml") is None


def test_chemin_relatif_au_fichier_qui_inclut() -> None:
    assert resolve_include("docs/archi/flux.puml", "macros.iuml") == "docs/archi/macros.iuml"
    assert resolve_include("docs/archi/flux.puml", "../commun/s.puml") == "docs/commun/s.puml"
    assert resolve_include("flux.puml", "./commun/s.puml") == "commun/s.puml"
    assert resolve_include("docs/flux.puml", "commun\\s.puml") == "docs/commun/s.puml"


def test_traversee_hors_de_la_source_refusee() -> None:
    """Sécurité : un diagramme ne fait jamais lire un fichier hors de la source."""
    assert resolve_include("docs/flux.puml", "../../secret.iuml") is None
    assert resolve_include("docs/flux.puml", "../docs/../../secret.iuml") is None
    assert resolve_include("docs/flux.puml", "/etc/passwd") is None
    assert resolve_include("docs/flux.puml", "C:\\secret.iuml") is None
    asked: list[str] = []

    def read(path: str) -> str | None:
        asked.append(path)
        return "x"

    closure = include_closure("docs/hors.puml", _HORS_SOURCE, read)
    assert asked == []
    assert closure.files == {}
    assert closure.outside == [("../../../hors-source.iuml", "docs/hors.puml")]


def test_inclusions_en_chaine_et_cycle() -> None:
    files = {
        "a/b.iuml": "!include c.iuml\n",
        "a/c.iuml": "!include b.iuml\n!include ../d.iuml\n",  # cycle b ↔ c
        "d.iuml": "' fin\n",
    }
    asked: list[str] = []

    def read(path: str) -> str | None:
        asked.append(path)
        return files.get(path)

    closure = include_closure("a/a.puml", "@startuml\n!include b.iuml\n@enduml\n", read)
    assert closure.files == files
    assert closure.missing == []
    # Chaque fichier est lu une fois : le cycle ne relance pas la lecture.
    assert sorted(asked) == ["a/b.iuml", "a/c.iuml", "d.iuml"]
    # Le diagramme inclus par un de ses fichiers inclus : copié entier, sans boucler.
    origin = {"a/a.puml": "@startuml\n!include b.iuml\n@enduml\n", "a/b.iuml": "!include a.puml\n"}
    closure = include_closure("a/a.puml", origin["a/a.puml"], origin.get)
    assert closure.files == origin


def test_include_absent_dans_une_chaine() -> None:
    closure = include_closure(
        "x.puml", "@startuml\n!include b.iuml\n@enduml\n", {"b.iuml": "!include c.iuml\n"}.get
    )
    assert closure.files == {"b.iuml": "!include c.iuml\n"}
    assert closure.missing == [("c.iuml", "b.iuml")]


# --- collecte --------------------------------------------------------------------------


async def _collect(collector: SourceCollector, space: GitSpace, url: str):  # type: ignore[no-untyped-def]
    return await collector.collect(
        space=space,
        branch_slug="work/principale",
        branch_label="principale",
        space_username="x",
        space_token=None,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
        author_email="a@a",
        force=False,
        parsers=["plantuml"],
    )


def _copies(raw: Path) -> dict[str, str]:
    base = raw / INCLUDES_DIR
    if not base.is_dir():
        return {}
    return {
        p.relative_to(base).as_posix(): p.read_text("utf-8") for p in base.rglob("*") if p.is_file()
    }


async def test_collecte_copie_les_fichiers_inclus(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critères : le fichier du même dossier, celui de `../commun` et la chaîne sont
    copiés ; un `.iuml` que rien n'inclut ne l'est pas ; URL et bibliothèque standard :
    rien de copié, aucune erreur ; absent et hors source : erreurs non bloquantes."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", _repo())
    report = await _collect(collector, space, url)
    raw = _raw(tmp_path, space)
    assert _copies(raw) == {
        "docs/archi/macros.iuml": _MACROS,
        "docs/archi/chaine.iuml": _CHAINE,
        "docs/commun/styles.puml": _STYLES,
    }
    errors = {(e.source, e.cause, e.detail) for e in report.errors}
    assert errors == {
        ("docs/absent.puml", CAUSE_INCLUDE_MISSING, "docs/introuvable.iuml"),
        ("docs/hors.puml", CAUSE_INCLUDE_OUTSIDE, "../../../hors-source.iuml"),
    }
    # Non bloquant : les diagrammes en erreur sont copiés quand même.
    assert (raw / "diagrams/docs/absent.puml/1.puml").read_text("utf-8") == _ABSENT
    statuts = {f.path: f.statut for f in report.files}
    assert statuts["docs/archi/flux.puml"] == "traité"
    assert statuts["docs/archi/macros.iuml"] == "traité"
    assert statuts["docs/archi/inutile.iuml"] == "ignoré"
    assert statuts["docs/absent.puml"] == "erreur"
    # Seuls les includes qui ne sont pas des fichiers de la source restent signalés.
    assert {(n.source, n.detail) for n in report.notes if n.cause == CAUSE_EXTERNAL_IMPORT} == {
        ("docs/distants.puml", "https://example.org/gabarits/commun.puml"),
        ("docs/distants.puml", "<C4/C4_Container>"),
    }
    tech = (raw / "manifest-plantuml.yaml").read_text("utf-8")
    assert PLANTUML_PARSER_VERSION in tech


async def test_fichier_inclus_suivi_d_une_collecte_a_l_autre(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Un fichier inclus n'est le fichier d'aucun diagramme : modifié seul, sa copie
    change quand même ; un absent reste signalé tant qu'il manque ; un fichier qui n'est
    plus cité perd sa copie."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "src", _repo())
    await _collect(collector, space, url)
    (work / "docs/archi/chaine.iuml").write_text('!$couleur = "#dddddd"\n', encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, url)
    assert report.read == 0  # aucun diagramme n'a changé
    raw = _raw(tmp_path, space)
    assert _copies(raw)["docs/archi/chaine.iuml"] == '!$couleur = "#dddddd"\n'
    assert ("docs/absent.puml", CAUSE_INCLUDE_MISSING) in {
        (e.source, e.cause) for e in report.errors
    }

    (work / "docs/archi/flux.puml").write_text(
        _FLUX.replace("!include macros.iuml\n", ""), encoding="utf-8"
    )
    (work / "docs/introuvable.iuml").write_text("skinparam monochrome true\n", encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, url)
    raw = _raw(tmp_path, space)
    assert set(_copies(raw)) == {"docs/commun/styles.puml", "docs/introuvable.iuml"}
    assert {e.cause for e in report.errors} == {CAUSE_INCLUDE_OUTSIDE}


# --- lecture -------------------------------------------------------------------------


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_api_le_diagramme_rend_ses_fichiers_inclus(sp: ApiSpace, app: FastAPI) -> None:
    """La lecture que consomme le lecteur du navigateur : les fichiers inclus présents
    dans raw (chemin dans la source → texte), de proche en proche, et ceux qui manquent."""
    raw = "sources/app/raw"
    flux = _FLUX.replace("BOUTIQUE", "!include perdu.iuml\nBOUTIQUE")
    await forge_collect(
        app,
        sp,
        {
            "sources/app/manifest.yaml": _manifest("app"),
            f"{raw}/diagrams/docs/archi/flux.puml/1.puml": flux,
            f"{raw}/diagrams/docs/flux.mmd/1.mmd": "flowchart TD\n  A --> B\n",
            f"{raw}/{INCLUDES_DIR}/docs/archi/macros.iuml": _MACROS,
            f"{raw}/{INCLUDES_DIR}/docs/archi/chaine.iuml": _CHAINE,
            f"{raw}/{INCLUDES_DIR}/docs/commun/styles.puml": _STYLES,
            f"{raw}/{INCLUDES_DIR}/docs/archi/inutile.iuml": "skinparam shadowing false\n",
        },
    )
    base = f"{sp.base}/raw-explorer"
    r = await sp.client.get(f"{base}/app/diagram", params={"path": "docs/archi/flux.puml/1.puml"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["text"] == flux
    assert body["includes"] == [
        {"path": "docs/archi/chaine.iuml", "text": _CHAINE},
        {"path": "docs/archi/macros.iuml", "text": _MACROS},
        {"path": "docs/commun/styles.puml", "text": _STYLES},
    ]
    assert body["missing_includes"] == ["docs/archi/perdu.iuml"]
    # Les fichiers inclus ne sont pas des diagrammes de l'explorateur.
    r = await sp.client.get(f"{base}/app/folder", params={"path": "docs/archi"})
    assert [d["path"] for d in r.json()["diagrams"]] == ["docs/archi/flux.puml/1.puml"]
    # Un diagramme Mermaid n'inclut rien.
    r = await sp.client.get(f"{base}/app/diagram", params={"path": "docs/flux.mmd/1.mmd"})
    assert "includes" not in r.json()
