"""Diagrammes PlantUML et Mermaid collectés depuis une source Git (ticket docflow
ee2949c2, epic « Parseurs et extracteurs »).

Les parseurs `plantuml` et `mermaid` suivent le motif des parseurs GraphQL et WSDL :
reconnus par leur contenu, manifeste technique, checksum et version du parseur, collecte
incrémentale, compte rendu. raw garde une copie intégrale par diagramme
(`raw/diagrams/<fichier>/<n>.<puml|mmd>`) ; l'Explorateur et l'index des documents
relisent le genre, le titre et les éléments nommés dans ces copies. Aucun rendu côté
serveur, aucun appel réseau.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.doc_index.extract import index_file
from ossie_studio.models import GitSpace
from ossie_studio.parsers import mermaid, plantuml
from ossie_studio.parsers.diagrams import (
    CAUSE_SYNTAX,
    CAUSE_UNCLOSED,
    analyze_copy,
    copy_path,
    parse_copy_path,
)
from ossie_studio.parsers.mermaid import read_mermaid
from ossie_studio.parsers.plantuml import CAUSE_INCLUDE_MISSING, read_plantuml
from ossie_studio.parsers.registry import (
    code_plugins,
    conflicting_glob,
    diagram_plugins,
    select_code_plugins,
)
from ossie_studio.sources.collect import SourceCollector
from ossie_studio.sources.diagrams import diagram_file
from ossie_studio.sources.explorer import (
    FAMILIES,
    FAMILY_MERMAID,
    FAMILY_PLANTUML,
    collect_source_entries,
    index_from_entries,
    subtree_file_counts,
)
from ossie_studio.sources.raw_facts import file_facts
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_collect_service import (
    _base_branch,
    _make_bare_with,
    _nothing_written,
    _push,
    _raw,
    setup,
)
from tests.test_raw_explorer import _manifest

__all__ = ["setup"]  # fixture importée : pytest la trouve dans ce module

_PUML = """@startuml
title Passage de commande
actor "Client web" as C
participant Vendeur
!include commun.iuml
C -> Vendeur : commande
Vendeur -> API : enregistre
@enduml

' Le modèle
@startuml
class Commande {
  numero : int
}
interface Payable
Commande ..|> Payable
@enduml
"""

_FLOWCHART = """flowchart TD
  A[Début] --> B{Valide ?}
  B -- oui --> C[Enregistrer]
  B -- non --> D[Fin]
"""

_SEQUENCE = """---
title: Commande
---
sequenceDiagram
  participant C as Client
  participant API as API Commandes
  C->>API: POST /commandes
  API-->>C: 201
"""

_NOTES = """Compte rendu de réunion
@startuml n'est pas en tête : ce n'est pas un diagramme
"""


def _repo_files() -> dict[str, str]:
    return {
        "docs/archi/flux.puml": _PUML,
        "docs/flux.mmd": _FLOWCHART,
        "docs/commande.mmd": _SEQUENCE,
        "docs/notes.txt": _NOTES,
        "README.md": "# Dépôt\n",
    }


# --- reconnaissance -----------------------------------------------------------------


def test_sniff_plantuml() -> None:
    assert plantuml.sniff("a/flux.puml", _PUML.encode())
    for suffix in (".plantuml", ".pu", ".iuml"):
        assert plantuml.sniff(f"a/x{suffix}", b"@startuml\nA -> B\n@enduml\n")
    # Un `.txt` n'est un diagramme que s'il commence par un bloc `@start…`.
    assert plantuml.sniff("a/carte.txt", b"\n@startmindmap\n* Racine\n@endmindmap\n")
    assert plantuml.sniff("a/plan.txt", b"@startgantt\n[Lot] lasts 5 days\n@endgantt\n")
    assert not plantuml.sniff("a/notes.txt", _NOTES.encode())
    # Une bibliothèque `.iuml` sans bloc (des macros à inclure) n'est pas un diagramme.
    assert not plantuml.sniff("a/commun.iuml", b"!define BLEU #0000FF\n")
    assert not plantuml.sniff("a/x.md", _PUML.encode())


def test_sniff_mermaid() -> None:
    assert mermaid.sniff("a/flux.mmd", _FLOWCHART.encode())
    assert mermaid.sniff("a/flux.mermaid", _FLOWCHART.encode())
    assert not mermaid.sniff("a/vide.mmd", b"  \n")
    assert not mermaid.sniff("a/flux.md", _FLOWCHART.encode())


def test_les_parseurs_se_choisissent_sur_une_source_git() -> None:
    assert {"plantuml", "mermaid"} <= {p.id for p in code_plugins()}
    assert [p.id for p in diagram_plugins()] == ["plantuml", "mermaid"]
    plugins = select_code_plugins(["csharp", "openapi", "plantuml", "mermaid"])
    assert [p.id for p in plugins] == ["csharp", "openapi", "plantuml", "mermaid"]
    assert conflicting_glob(["csharp", "openapi", "graphql", "wsdl", "plantuml", "mermaid"]) is None


def test_familles_de_l_explorateur() -> None:
    assert {FAMILY_PLANTUML, FAMILY_MERMAID} <= set(FAMILIES)


def test_chemin_d_une_copie() -> None:
    assert copy_path("docs/archi/flux.puml", 2, "plantuml") == "docs/archi/flux.puml/2.puml"
    assert parse_copy_path("docs/archi/flux.puml/2.puml") == ("docs/archi/flux.puml", 2, "plantuml")
    assert parse_copy_path("docs/flux.mmd/1.mmd") == ("docs/flux.mmd", 1, "mermaid")
    assert parse_copy_path("docs/flux.mmd/0.mmd") is None
    assert parse_copy_path("1.mmd") is None
    assert (
        diagram_file("app", "docs/flux.mmd/1.mmd") == "sources/app/raw/diagrams/docs/flux.mmd/1.mmd"
    )
    for bad in ("../x/1.mmd", "/docs/flux.mmd/1.mmd", "docs//1.mmd", "docs/flux.mmd"):
        with pytest.raises(ValueError):
            diagram_file("app", bad)


# --- lecture PlantUML -----------------------------------------------------------------


def test_plantuml_un_diagramme_par_bloc() -> None:
    first, second = read_plantuml("docs/archi/flux.puml", _PUML)
    assert first.kind == "sequence"
    assert first.title == "Passage de commande"
    assert [p.label for p in first.participants] == ["Client web", "Vendeur", "API"]
    assert first.imports == ("commun.iuml",)
    assert first.error is None
    assert first.text.startswith("@startuml") and first.text.rstrip().endswith("@enduml")
    assert second.kind == "class"
    assert set(second.elements) >= {"Commande", "Payable"}
    assert second.line == 11
    assert "Passage" not in second.text


def test_plantuml_genres_et_titre_en_bloc() -> None:
    (mindmap,) = read_plantuml("m.puml", "@startmindmap\n* Racine\n** Branche\n@endmindmap\n")
    assert mindmap.kind == "mindmap"
    text = (
        "@startuml\ntitle\n Architecture\n cible\nend title\n"
        "[Front] --> [API]\nnode Serveur\n@enduml\n"
    )
    (component,) = read_plantuml("c.puml", text)
    assert component.kind == "component"
    assert component.title == "Architecture cible"
    assert {"Front", "API"} <= set(component.elements)


def test_plantuml_sequence_avec_blocs_n_est_pas_une_activite() -> None:
    """Un `end` qui ferme un bloc `alt` / `loop` ne fait pas une activité (Gael, 13/12/2026)."""
    cases = {
        "acteurs et alt": "@startuml\nactor A\nactor B\nA -> B : x\nalt ok\nB -> A : y\n"
        "else ko\nB -> A : z\nend\n@enduml\n",
        "entité et loop": "@startuml\nentity A\ndatabase B\nloop 3\nA -> B : x\nend\n@enduml\n",
        "section puis loop": "@startuml\nA -> B : x\n== Init ==\nloop 3\nA -> B : y\nend\n"
        "@enduml\n",
    }
    for name, text in cases.items():
        (diagram,) = read_plantuml("s.puml", text)
        assert diagram.kind == "sequence", name
    # Une vraie activité reste une activité, même terminée par `end`.
    activity = "@startuml\nstart\n:étape;\nif (ok) then (oui)\n:suite;\nendif\nend\n@enduml\n"
    assert read_plantuml("a.puml", activity)[0].kind == "activity"
    assert read_plantuml("b.puml", "@startuml\n:étape;\nend\n@enduml\n")[0].kind == "activity"


def test_plantuml_bloc_sans_fin() -> None:
    text = "@startuml\nA -> B\n@startuml\nclass X\n@enduml\n"
    first, second = read_plantuml("c.puml", text)
    assert first.error is not None and first.error[0] == CAUSE_UNCLOSED
    assert "line 1" in first.error[1]
    assert second.error is None and second.kind == "class"


# --- lecture Mermaid -----------------------------------------------------------------


def test_mermaid_sequence_participants_par_urban_sequence() -> None:
    (diagram,) = read_mermaid("docs/commande.mmd", _SEQUENCE)
    assert diagram.kind == "sequence"
    assert diagram.title == "Commande"
    assert [(p.id, p.label) for p in diagram.participants] == [
        ("C", "Client"),
        ("API", "API Commandes"),
    ]
    assert diagram.text == _SEQUENCE


def test_mermaid_flowchart_noeuds() -> None:
    (diagram,) = read_mermaid("docs/flux.mmd", _FLOWCHART)
    assert diagram.kind == "flowchart"
    assert set(diagram.elements) >= {"Début", "Valide ?", "Enregistrer", "Fin"}
    assert diagram.participants == ()


def test_mermaid_autres_genres() -> None:
    (pie,) = read_mermaid("p.mmd", 'pie title Parts\n  "A" : 40\n  "B" : 60\n')
    assert (pie.kind, pie.title) == ("pie", "Parts")
    er = "erDiagram\n  CLIENT ||--o{ COMMANDE : passe\n  COMMANDE ||--|{ LIGNE : contient\n"
    (diagram,) = read_mermaid("e.mmd", er)
    assert diagram.error is None
    assert set(diagram.elements) >= {"CLIENT", "COMMANDE", "LIGNE"}


def test_mermaid_mal_forme_garde_le_texte() -> None:
    (unknown,) = read_mermaid("x.mmd", "diagrammeInconnu\n  A --> B\n")
    assert unknown.error is not None and unknown.error[0] == CAUSE_SYNTAX
    assert unknown.text == "diagrammeInconnu\n  A --> B\n"
    loop = "sequenceDiagram\n  A->>B: x\n  loop toujours\n  B->>A: y\n"
    (seq,) = read_mermaid("s.mmd", loop)
    assert seq.error is not None and seq.error[0] == CAUSE_SYNTAX
    (cls,) = read_mermaid("c.mmd", "classDiagram\n  class A {\n    +int x\n")
    assert cls.error is not None and cls.error[0] == CAUSE_SYNTAX


# --- copies relues : Explorateur et index ---------------------------------------------


def test_copie_relue_pour_l_explorateur() -> None:
    """Les faits d'une copie, gardés en base avec le raw de sa source (ticket e9016242).
    Raw n'entre plus dans l'index des documents (ticket 1e5b3664) : plus de document
    `diagramme_raw`."""
    facts = analyze_copy("docs/commande.mmd/1.mmd", _SEQUENCE)
    assert facts is not None
    assert (facts.origin, facts.block, facts.format, facts.kind) == (
        "docs/commande.mmd",
        1,
        "mermaid",
        "sequence",
    )
    assert analyze_copy("docs/commande.mmd", _SEQUENCE) is None
    path = "sources/app/raw/diagrams/docs/commande.mmd/1.mmd"
    found = file_facts(path, _SEQUENCE.encode())
    assert found is not None and found["raw_diagram"]["title"] == "Commande"
    labels = [p["label"] for p in found["raw_diagram"]["participants"]]
    assert labels == ["Client", "API Commandes"]
    assert index_file(path, _SEQUENCE.encode()).documents == []


# --- collecte ------------------------------------------------------------------------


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
        parsers=["plantuml", "mermaid"],
    )


async def test_collecte_quatre_diagrammes_ignore_le_txt(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critère 1 : 2 blocs PlantUML + un flowchart + une séquence = 4 diagrammes raw ;
    le `.txt` quelconque est ignoré sans bruit. Un `!include` local est suivi depuis le
    ticket eb301079 : `commun.iuml`, absent de la source, est une erreur non bloquante."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", _repo_files())
    report = await _collect(collector, space, url)
    raw = _raw(tmp_path, space)
    copies = sorted(
        str(p.relative_to(raw / "diagrams")) for p in (raw / "diagrams").rglob("*") if p.is_file()
    )
    assert copies == [
        "docs/archi/flux.puml/1.puml",
        "docs/archi/flux.puml/2.puml",
        "docs/commande.mmd/1.mmd",
        "docs/flux.mmd/1.mmd",
    ]
    assert (raw / "diagrams/docs/commande.mmd/1.mmd").read_text("utf-8") == _SEQUENCE
    statuts = {f.path: f.statut for f in report.files}
    assert statuts["docs/notes.txt"] == "ignoré"
    assert statuts["docs/archi/flux.puml"] == "erreur"
    assert [(e.source, e.cause, e.detail) for e in report.errors] == [
        ("docs/archi/flux.puml", CAUSE_INCLUDE_MISSING, "docs/archi/commun.iuml"),
    ]
    assert report.notes == []
    # Manifestes techniques : un par parseur, checksum et version.
    tech = yaml.safe_load((raw / "manifest-plantuml.yaml").read_text("utf-8"))
    assert "docs/archi/flux.puml" in str(tech)
    assert (raw / "manifest-mermaid.yaml").exists()

    entries = collect_source_entries(raw.parents[2], "api")
    assert [(d.origin, d.block, d.format, d.kind) for d in entries.diagrams] == [
        ("docs/archi/flux.puml", 1, "plantuml", "sequence"),
        ("docs/archi/flux.puml", 2, "plantuml", "class"),
        ("docs/commande.mmd", 1, "mermaid", "sequence"),
        ("docs/flux.mmd", 1, "mermaid", "flowchart"),
    ]
    index = index_from_entries(entries, "origin")
    assert [d.block for d in index.folders["docs/archi"].diagrams] == [1, 2]
    assert len(index.folders["docs"].diagrams) == 2
    counts = subtree_file_counts(index, FAMILY_MERMAID)
    assert counts["docs"] == 2 and counts.get("docs/archi", 0) == 0
    assert subtree_file_counts(index, FAMILY_PLANTUML)["docs"] == 2
    by_kind = index_from_entries(entries, "kind")
    assert {d.origin for d in by_kind.folders["plantuml"].diagrams} == {"docs/archi/flux.puml"}


async def test_diagramme_mal_forme_signale_la_collecte_continue(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critère « mal formé » : signalé avec sa cause, la collecte continue, la copie
    reste lisible ; tant qu'il ne change pas, chaque collecte le signale encore."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    files = {
        **_repo_files(),
        "docs/casse.puml": "@startuml\nA -> B\n",
        "docs/casse.mmd": "sequenceDiagram\n  A->>B: x\n  loop toujours\n",
    }
    url, _ = _make_bare_with(tmp_path, "src", files)
    report = await _collect(collector, space, url)
    causes = {e.source: e.cause for e in report.errors}
    # `commun.iuml`, inclus par `flux.puml`, manque à la source (ticket eb301079).
    assert causes == {
        "docs/casse.puml": CAUSE_UNCLOSED,
        "docs/casse.mmd": CAUSE_SYNTAX,
        "docs/archi/flux.puml": CAUSE_INCLUDE_MISSING,
    }
    statuts = {f.path: f.statut for f in report.files}
    assert statuts["docs/casse.puml"] == "erreur"
    raw = _raw(tmp_path, space)
    assert (raw / "diagrams/docs/casse.puml/1.puml").read_text("utf-8") == "@startuml\nA -> B\n"
    assert (raw / "diagrams/docs/flux.mmd/1.mmd").exists()
    entries = collect_source_entries(raw.parents[2], "api")
    broken = {d.origin: d.error for d in entries.diagrams if d.error}
    assert broken == {"docs/casse.puml": CAUSE_UNCLOSED, "docs/casse.mmd": CAUSE_SYNTAX}

    again = await _collect(collector, space, url)
    assert again.read == 0
    assert {e.source for e in again.errors} == {
        "docs/casse.puml",
        "docs/casse.mmd",
        "docs/archi/flux.puml",
    }


async def test_diagramme_modifie_seul_retransforme(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """Critère incrémental : seul le fichier modifié est relu ; un bloc retiré perd
    sa copie."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "src", _repo_files())
    await _collect(collector, space, url)
    (work / "docs/flux.mmd").write_text(_FLOWCHART + "  D --> E[Archiver]\n", encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, url)
    assert report.read == 1
    assert report.modified == 1
    raw = _raw(tmp_path, space)
    assert "Archiver" in (raw / "diagrams/docs/flux.mmd/1.mmd").read_text("utf-8")

    single = _PUML.split("' Le modèle")[0]
    (work / "docs/archi/flux.puml").write_text(single, encoding="utf-8")
    _push(work)
    report = await _collect(collector, space, url)
    assert report.read == 1
    assert report.deleted == 1
    assert not (raw / "diagrams/docs/archi/flux.puml/2.puml").exists()
    assert (raw / "diagrams/docs/archi/flux.puml/1.puml").exists()


async def test_rechercher_les_diagrammes(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    """« Rechercher » avant collecte : un par diagramme, rien n'est écrit."""
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    files = {**_repo_files(), "docs/casse.puml": "@startuml\nA -> B\n"}
    url, _ = _make_bare_with(tmp_path, "src", files)
    found = await collector.find_diagrams(
        space=space,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
    )
    assert [(d.path, d.block, d.format, d.kind, d.status) for d in found] == [
        ("docs/archi/flux.puml", 1, "plantuml", "sequence", "supported"),
        ("docs/archi/flux.puml", 2, "plantuml", "class", "supported"),
        ("docs/casse.puml", 1, "plantuml", "sequence", "invalid"),
        ("docs/commande.mmd", 1, "mermaid", "sequence", "supported"),
        ("docs/flux.mmd", 1, "mermaid", "flowchart", "supported"),
    ]
    assert found[0].title == "Passage de commande"
    assert found[2].error == CAUSE_UNCLOSED
    await _nothing_written(collector, tmp_path, space)


# --- API -----------------------------------------------------------------------------


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_api_dossier_vue_et_recherche_dans_l_index(sp: ApiSpace, app: FastAPI) -> None:
    """Critères : la vue lit le texte intégral (même mal formé, avec son erreur), un
    diagramme de séquence porte ses participants, une recherche sur un nom de
    participant trouve le diagramme. Raw en base (ticket e9016242) : le dépôt n'a aucun
    fichier sous raw/."""
    raw = "sources/app/raw/diagrams"
    await forge_collect(
        app,
        sp,
        {
            "sources/app/manifest.yaml": _manifest("app"),
            f"{raw}/docs/commande.mmd/1.mmd": _SEQUENCE,
            f"{raw}/docs/flux.mmd/1.mmd": _FLOWCHART,
            f"{raw}/docs/archi/flux.puml/1.puml": _PUML.split("' Le modèle")[0],
            f"{raw}/docs/casse.puml/1.puml": "@startuml\nA -> B\n",
        },
    )
    base = f"{sp.base}/raw-explorer"
    r = await sp.client.get(f"{base}/app/folder", params={"path": "docs"})
    assert r.status_code == 200, r.text
    listed = {d["path"]: d for d in r.json()["diagrams"]}
    assert set(listed) == {
        "docs/casse.puml/1.puml",
        "docs/commande.mmd/1.mmd",
        "docs/flux.mmd/1.mmd",
    }
    assert listed["docs/casse.puml/1.puml"]["error"] == CAUSE_UNCLOSED
    r = await sp.client.get(f"{base}/app/tree", params={"family": "mermaid"})
    assert r.status_code == 200, r.text
    folders = {f["path"]: f["files"] for f in r.json()["folders"]}
    assert folders["docs"] == 2

    r = await sp.client.get(f"{base}/app/diagram", params={"path": "docs/commande.mmd/1.mmd"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["text"] == _SEQUENCE
    assert (body["format"], body["kind"], body["title"]) == ("mermaid", "sequence", "Commande")
    assert [p["label"] for p in body["participants"]] == ["Client", "API Commandes"]
    r = await sp.client.get(f"{base}/app/diagram", params={"path": "docs/casse.puml/1.puml"})
    assert r.status_code == 200, r.text
    assert r.json()["text"] == "@startuml\nA -> B\n"
    assert r.json()["error"] == CAUSE_UNCLOSED
    for bad in ("../x/1.mmd", "docs/absent.mmd/1.mmd", "docs/flux.mmd"):
        r = await sp.client.get(f"{base}/app/diagram", params={"path": bad})
        assert r.status_code == 404, bad

    # L'index des documents : un participant, un nœud, le genre.
    r = await sp.client.get(f"{base}/diagrams", params={"q": "api commandes"})
    assert r.status_code == 200, r.text
    assert [(d["source"], d["path"]) for d in r.json()["diagrams"]] == [
        ("app", "docs/commande.mmd/1.mmd")
    ]
    r = await sp.client.get(f"{base}/diagrams", params={"q": "vendeur"})
    assert [d["path"] for d in r.json()["diagrams"]] == ["docs/archi/flux.puml/1.puml"]
    r = await sp.client.get(f"{base}/diagrams", params={"q": "debut"})  # sans accents
    assert [d["path"] for d in r.json()["diagrams"]] == ["docs/flux.mmd/1.mmd"]
    r = await sp.client.get(f"{base}/diagrams", params={"kind": "sequence"})
    sequences = r.json()["diagrams"]
    assert {d["path"] for d in sequences} == {
        "docs/archi/flux.puml/1.puml",
        "docs/casse.puml/1.puml",
        "docs/commande.mmd/1.mmd",
    }
    mmd = next(d for d in sequences if d["format"] == "mermaid")
    assert mmd["participants"] == ["Client", "API Commandes"]
    assert mmd["title"] == "Commande"
    r = await sp.client.get(f"{base}/diagrams", params={"kind": "sequence", "format": "mermaid"})
    assert r.json()["total"] == 1


async def test_rechercher_les_diagrammes_refuse_une_source_inconnue(sp: ApiSpace) -> None:
    r = await sp.client.post(f"{sp.base}/sources/inconnue/diagrams-search")
    assert r.status_code == 404, r.text
