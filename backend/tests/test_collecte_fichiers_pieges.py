"""Faille H6 (ticket e4b892f0) : un fichier poussé dans un dépôt suivi gelait tout le
serveur, sans aucun droit Ossie. Expressions régulières qui reviennent en arrière sur une
entrée piégée (temps quadratique, verrou global de Python gardé), et « bombe » YAML par
fusion `<<`. Chaque fichier piégé est maintenant lu en moins d'une seconde, ou mis en
erreur nommée."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

import pytest
import urban_sequence

from ossie_studio.parsers import yaml_shape
from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.parsers.csharp import CSharpParser
from ossie_studio.parsers.diagrams import CAUSE_SYNTAX
from ossie_studio.parsers.markdown import analyze_markdown
from ossie_studio.parsers.mermaid import read_markdown, read_mermaid
from ossie_studio.parsers.plantuml import local_includes, read_plantuml
from ossie_studio.sources.jvm_modules import read_jvm_projects
from ossie_studio.sources.python_modules import read_python_projects
from ossie_studio.sources.schema_resolve import read_project_map

# Une ligne longue avec des espaces au milieu : `(.+?)\s*$` essayait chaque coupure.
SPACES = " " * 120_000


def _fast(read: Callable[[], Any]) -> Any:
    started = time.monotonic()
    result = read()
    assert time.monotonic() - started < 1
    return result


# --- Expressions régulières -----------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "<Project" * 30_000,
        f"<Project><PropertyGroup><OutputType>a{SPACES}b</PropertyGroup></Project>",
    ],
    ids=["project-sans-chevron", "element-espaces"],
)
def test_csproj_piege(text: str) -> None:
    _fast(lambda: read_project_map({"src/Acme/Acme.csproj": text.encode()}))


@pytest.mark.parametrize(
    "text",
    [
        f"# a{SPACES}b\n",
        f"## a{SPACES}b\n",
        "```\n" + "a\n" * 100_000,
        "![" * 100_000,
        "[" * 200_000,
        "[a](b" * 40_000,
    ],
    ids=["titre", "intertitre", "bloc-non-ferme", "images", "crochets", "liens-non-fermes"],
)
def test_markdown_piege(text: str) -> None:
    _fast(lambda: analyze_markdown("docs/README.md", text, "0"))


@pytest.mark.parametrize(
    "line",
    [
        f"title a{SPACES}b",
        f"!include a{SPACES}b",
        f"participant a{SPACES}b",
        f"class a{SPACES}b",
        "a" + "-" * 60_000,
        f"a -.{SPACES}-- b",
        f"[*] -{'-' * 60_000}",
    ],
    ids=["titre", "include", "participant", "classe", "message-tirets", "message-espaces", "etat"],
)
def test_plantuml_piege(line: str) -> None:
    text = f"@startuml\n{line}\n@enduml\n"
    _fast(lambda: read_plantuml("docs/a.puml", text))
    _fast(lambda: local_includes(text))


@pytest.mark.parametrize(
    "text",
    [
        f"flowchart LR\ntitle a{SPACES}b\n",
        f"flowchart LR title a{SPACES}b\n",
        f"flowchart LR\nA -- a{SPACES}b\n",
        f"flowchart LR\nA{SPACES}B\n",
    ],
    ids=["titre", "titre-d-en-tete", "texte-de-lien", "espaces-sans-fleche"],
)
def test_mermaid_piege(text: str) -> None:
    _fast(lambda: read_mermaid("docs/a.mmd", text))


# Séquences : lues par `urban_sequence.parse`, en temps linéaire depuis urban-sequence
# 2.2.2. Avec une version plus ancienne, une seule de ces lignes bloque la suite de tests :
# le test attend la montée de version (garde à retirer avec la montée, dans `pyproject.toml`).
def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


@pytest.mark.skipif(
    _version(urban_sequence.__version__) < (2, 2, 2),
    reason="urban-sequence 2.2.2 pas encore publié ni monté",
)
@pytest.mark.parametrize(
    "text",
    [
        f"sequenceDiagram\n  A -> {SPACES}B\n",
        f"sequenceDiagram\n  participant A{SPACES}B\n",
        f"sequenceDiagram\n  note over {SPACES}A\n",
    ],
    ids=["sequence-message", "sequence-participant", "sequence-note"],
)
def test_mermaid_sequence_piege(text: str) -> None:
    _fast(lambda: read_mermaid("docs/a.mmd", text))


# Classes et entités : lues par `urban_class.parse`, en temps linéaire depuis urban-class
# 1.1.2 (version épinglée).
@pytest.mark.parametrize(
    "text",
    [
        f"classDiagram\n  A{'.' * 120_000}!\n",
        f"classDiagram\n  class A{SPACES}x\n",
        f"classDiagram\n  <<{SPACES}\n",
        f"erDiagram\n  A[{SPACES}\n",
        f"erDiagram\n  A {{\n    string id{' PK' * 40_000}!\n  }}\n",
    ],
    ids=[
        "classes-relation-en-points",
        "classes-declaration",
        "classes-annotation",
        "entites-crochet-ouvert",
        "entites-attribut-a-cles",
    ],
)
def test_mermaid_classes_piege(text: str) -> None:
    _fast(lambda: read_mermaid("docs/a.mmd", text))


@pytest.mark.parametrize(
    "comment",
    ["<summary>" * 20_000, "<a" * 80_000, '<see href="x">' * 12_000, '<param name="x">' * 10_000],
    ids=["summary", "balise-non-fermee", "see", "param"],
)
def test_csharp_commentaire_piege(comment: str) -> None:
    code = f"namespace Acme;\n/// {comment}\npublic record Livre(string Titre);\n"
    _fast(lambda: CSharpParser().parse({"src/Livre.cs": code.encode()}))


def test_gradle_piege() -> None:
    files = {"settings.gradle": b"", "build.gradle": b"/*(" * 80_000}
    _fast(lambda: read_jvm_projects(files))


def test_setup_py_piege() -> None:
    files = {"setup.py": b"install_requires=[" * 15_000}
    _fast(lambda: read_python_projects(files))


async def test_la_boucle_repond_pendant_l_analyse_d_un_fichier_piege() -> None:
    """Critère 3 : pendant l'analyse (dans un fil, comme à la collecte), la boucle
    d'événements continue de battre : une autre requête serait servie."""
    files = {"src/Acme/Acme.csproj": ("<Project" * 30_000).encode()}
    gaps: list[float] = []
    done = asyncio.Event()

    async def heartbeat() -> None:
        last = time.monotonic()
        while not done.is_set():
            await asyncio.sleep(0.01)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    beating = asyncio.create_task(heartbeat())
    await asyncio.sleep(0.02)
    await asyncio.to_thread(read_project_map, files)
    done.set()
    await beating
    assert max(gaps) < 0.5


# --- Bombe YAML ----------------------------------------------------------------------


def _merge_bomb(levels: int = 12, width: int = 9) -> str:
    """Chaque niveau fusionne `width` fois le précédent : quelques centaines d'octets,
    des milliards de paires une fois dépliées."""
    lines = ["a0: &a0 {k: v}"]
    for level in range(1, levels):
        refs = ", ".join(f"*a{level - 1}" for _ in range(width))
        lines.append(f"a{level}: &a{level}\n  <<: [{refs}]\n  k{level}: v")
    return "\n".join(lines)


def _alias_bomb(levels: int = 10, width: int = 9) -> str:
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x]"]
    for level in range(1, levels):
        lines.append(f"a{level}: &a{level} [{', '.join([f'*a{level - 1}'] * width)}]")
    return "\n".join(lines)


def test_bombe_yaml_quelques_centaines_d_octets() -> None:
    assert len(_merge_bomb().encode()) < 800


@pytest.mark.parametrize("bomb", [_merge_bomb(), _alias_bomb()], ids=["fusion", "alias"])
def test_bombe_yaml_refusee_par_le_schema(bomb: str) -> None:
    with pytest.raises(SchemaReadError) as refused:
        _fast(lambda: load_schema(bomb))
    assert "ancres YAML" in str(refused.value)


def test_bombe_yaml_dans_l_en_tete_mermaid_met_le_fichier_en_erreur() -> None:
    text = f"---\n{_merge_bomb()}\n---\nflowchart LR\n  A --> B\n"
    [diagram] = _fast(lambda: read_mermaid("docs/a.mmd", text))
    assert diagram.error is not None
    cause, detail = diagram.error
    assert cause == CAUSE_SYNTAX
    assert "front matter" in detail and "ancres YAML" in detail


def test_bombe_yaml_dans_un_bloc_mermaid_d_un_markdown() -> None:
    text = f"# Doc\n\n```mermaid\n---\n{_merge_bomb()}\n---\nflowchart LR\n  A --> B\n```\n"
    diagrams = _fast(lambda: read_markdown("docs/a.md", text))
    assert [d.error[0] for d in diagrams if d.error] == [CAUSE_SYNTAX]


def test_yaml_ordinaire_avec_ancres_lu_comme_avant() -> None:
    """Les ancres et fusions d'un fichier ordinaire restent lues."""
    text = "base: &base {a: 1}\nfille:\n  <<: *base\n  b: 2\nliste: [*base, *base]\n"
    assert yaml_shape.safe_load(text) == {
        "base": {"a": 1},
        "fille": {"a": 1, "b": 2},
        "liste": [{"a": 1}, {"a": 1}],
    }
    assert load_schema(text)["fille"] == {"a": 1, "b": 2}
    front = "---\ntitle: Commandes\nbase: &b {x: 1}\nautre: *b\n---\nflowchart LR\n  A --> B\n"
    [diagram] = read_mermaid("docs/a.mmd", front)
    assert diagram.error is None and diagram.title == "Commandes"
