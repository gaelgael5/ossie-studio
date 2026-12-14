"""Diagrammes de classes et entité-relation collectés dans Git : genres `class` et `er`
(ticket docflow 9cd9eff0, epic dfd37035 « Diagrammes de classes et de datasets »).

Ce sont les deux genres que le composant `<urban-class>` dessine. Ces tests fixent ce que la
collecte en sait : le genre reconnu, les noms des classes et des entités (pour la
recherche), lus pour Mermaid par le parseur du paquet publié (`urban_class.parse`), l'erreur
d'un diagramme illisible. L'affichage par le composant se vérifie côté interface
(`RawDiagramPage.test.tsx`) et dans un navigateur.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.diagrams import (
    CAUSE_SYNTAX,
    KIND_CLASS,
    KIND_ER,
    KIND_OTHER,
    KIND_SEQUENCE,
    analyze_copy,
)
from ossie_studio.parsers.mermaid import MERMAID_PARSER_VERSION, read_mermaid
from ossie_studio.parsers.plantuml import read_plantuml
from ossie_studio.sources.explorer import clear_caches
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_raw_explorer import _manifest

_CLASSES = """---
title: Modèle de commande
---
classDiagram
  direction LR
  class Commande {
    +int numero
    +valider() bool
  }
  class LigneCommande
  class Panier~Article~
  Commande "1" *-- "1..*" LigneCommande : contient
  Commande --> Client
  Payable <|.. Commande
"""

_ENTITIES = """erDiagram
  CLIENT ||--o{ COMMANDE : passe
  COMMANDE {
    int numero PK
    string statut
  }
  "Ligne de commande" }o--|| COMMANDE : compose
  ENTREPOT
"""

_PUML_CLASSES = """@startuml
title Facturation
abstract class Piece
class Facture {
  numero : int
}
interface Payable
enum Statut
Piece <|-- Facture
Facture ..|> Payable
@enduml
"""

_PUML_ENTITIES = """@startuml
entity Client {
  * id : int
}
entity Commande {
  * numero : int
}
Client ||--o{ Commande
@enduml
"""


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


def test_genres_stables() -> None:
    """Les codes rangés dans les copies et servis à l'interface ne changent pas."""
    assert (KIND_CLASS, KIND_ER, KIND_SEQUENCE, KIND_OTHER) == ("class", "er", "sequence", "other")


def test_mermaid_classdiagram_genre_class_et_noms_des_classes() -> None:
    (diagram,) = read_mermaid("docs/modele.mmd", _CLASSES)
    assert diagram.error is None
    assert (diagram.kind, diagram.title) == (KIND_CLASS, "Modèle de commande")
    # Classes déclarées et extrémités des relations ; le paramètre générique est retiré.
    assert diagram.elements == (
        "Commande",
        "LigneCommande",
        "Panier",
        "Client",
        "Payable",
    )
    assert diagram.participants == ()
    (v2,) = read_mermaid("v2.mmd", "classDiagram-v2\n  class A\n")
    assert (v2.kind, v2.elements) == (KIND_CLASS, ("A",))


def test_mermaid_erdiagram_genre_er_et_noms_des_entites() -> None:
    (diagram,) = read_mermaid("docs/donnees.mmd", _ENTITIES)
    assert diagram.error is None and diagram.kind == KIND_ER
    # Une entité sans relation ni bloc (`ENTREPOT`) est relevée. Un nom entre guillemets
    # (`"Ligne de commande"`) ne l'est pas : le parseur du composant ne le lit pas, le
    # composant ne le dessine pas ; la recherche le trouve par le texte de la copie.
    assert diagram.elements == ("CLIENT", "COMMANDE", "ENTREPOT")


def test_les_elements_sont_ceux_que_lit_le_parseur_du_composant() -> None:
    """Les noms relevés sont ceux des boîtes que lit `urban_class.parse` : le libellé de
    chaque boîte, puis son identifiant quand il diffère."""
    text = (
        "%%{init: {'theme': 'dark'}}%%\n"
        "classDiagram\n"
        '  class Client["Client final"]\n'
        "  namespace Paiement {\n"
        "    class Facture\n"
        "  }\n"
        "  Client --> Facture : règle\n"
        '  click Client href "https://exemple.test"\n'
    )
    (diagram,) = read_mermaid("libelles.mmd", text)
    assert diagram.error is None
    assert diagram.elements == ("Client final", "Client", "Facture")
    (entities,) = read_mermaid("alias.mmd", "erDiagram\n  p[Personne] {\n    string nom\n  }\n")
    assert entities.elements == ("Personne", "p")


def test_version_du_parseur_incrementee() -> None:
    """La lecture des classes et des entités a changé : la version du parseur aussi, les
    copies déjà collectées sont retraitées. 1.2 : les blocs Mermaid des fichiers Markdown
    sont lus aussi (945275bd)."""
    assert MERMAID_PARSER_VERSION == "1.2"


def test_ce_que_le_parseur_du_composant_refuse_est_une_erreur_de_syntaxe() -> None:
    """Un en-tête que le composant ne lit pas (`classDiagram LR`) : erreur `syntax`, avec
    la ligne du fichier — bloc `---` compris — et le message du parseur."""
    text = "---\ntitle: Essai\n---\nclassDiagram LR\n  class A\n"
    (diagram,) = read_mermaid("entete.mmd", text)
    assert (diagram.kind, diagram.title, diagram.elements) == (KIND_CLASS, "Essai", ())
    assert diagram.error is not None
    cause, detail = diagram.error
    assert cause == CAUSE_SYNTAX
    assert detail.startswith("line 4: ")


def test_plantuml_diagramme_de_classes_genre_class() -> None:
    (diagram,) = read_plantuml("docs/facturation.puml", _PUML_CLASSES)
    assert diagram.error is None
    assert (diagram.kind, diagram.title) == (KIND_CLASS, "Facturation")
    assert diagram.elements == ("Piece", "Facture", "Payable", "Statut")


def test_plantuml_entites_genre_er() -> None:
    """Un PlantUML d'entités est de genre `er` ; le composant ne convertit que les
    diagrammes de classes PlantUML (son contrat) : celui-ci garde le rendu actuel."""
    (diagram,) = read_plantuml("docs/donnees.puml", _PUML_ENTITIES)
    assert (diagram.kind, diagram.elements) == (KIND_ER, ("Client", "Commande"))
    (chen,) = read_plantuml("c.puml", "@startchen\nentity Client {\n}\n@endchen\n")
    assert chen.kind == KIND_ER


@pytest.mark.parametrize(
    "text",
    [
        "classDiagram\n  class A {\n    +int x\n",
        "classDiagram\n  class A\n  }\n",
        "erDiagram\n  CLIENT {\n    int id\n",
    ],
)
def test_diagramme_illisible_garde_son_erreur_syntax(text: str) -> None:
    """Critère 4 : l'erreur actuelle (`syntax`), le genre et le texte intégral."""
    (diagram,) = read_mermaid("x.mmd", text)
    assert diagram.error is not None and diagram.error[0] == CAUSE_SYNTAX
    assert diagram.kind in (KIND_CLASS, KIND_ER)
    assert diagram.text == text and diagram.elements == ()


def test_copie_relue_genre_et_elements() -> None:
    facts = analyze_copy("docs/modele.mmd/1.mmd", _CLASSES)
    assert facts is not None
    assert (facts.format, facts.kind, facts.title) == ("mermaid", KIND_CLASS, "Modèle de commande")
    assert "LigneCommande" in facts.elements
    facts = analyze_copy("docs/facturation.puml/1.puml", _PUML_CLASSES)
    assert facts is not None and (facts.format, facts.kind) == ("plantuml", KIND_CLASS)
    facts = analyze_copy("docs/donnees.mmd/1.mmd", _ENTITIES)
    assert facts is not None and (facts.format, facts.kind) == ("mermaid", KIND_ER)


# --- API : la vue d'un diagramme collecté et la recherche ------------------------------------


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_api_genre_recherche_par_nom_de_classe_et_erreur(sp: ApiSpace, app: FastAPI) -> None:
    raw = "sources/app/raw/diagrams"
    broken = "classDiagram\n  class Cassee {\n    +int x\n"
    await forge_collect(
        app,
        sp,
        {
            "sources/app/manifest.yaml": _manifest("app"),
            f"{raw}/docs/modele.mmd/1.mmd": _CLASSES,
            f"{raw}/docs/donnees.mmd/1.mmd": _ENTITIES,
            f"{raw}/docs/facturation.puml/1.puml": _PUML_CLASSES,
            f"{raw}/docs/cassee.mmd/1.mmd": broken,
        },
    )
    base = f"{sp.base}/raw-explorer"

    # La vue : le texte intégral, le format et le genre — ce dont l'écran a besoin pour
    # choisir le composant.
    for path, fmt, kind, text in (
        ("docs/modele.mmd/1.mmd", "mermaid", KIND_CLASS, _CLASSES),
        ("docs/donnees.mmd/1.mmd", "mermaid", KIND_ER, _ENTITIES),
        ("docs/facturation.puml/1.puml", "plantuml", KIND_CLASS, _PUML_CLASSES),
    ):
        r = await sp.client.get(f"{base}/app/diagram", params={"path": path})
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["format"], body["kind"], body["text"], body["error"]) == (fmt, kind, text, "")

    # Critère 4 : un diagramme illisible reste lisible en texte, avec son erreur `syntax`.
    r = await sp.client.get(f"{base}/app/diagram", params={"path": "docs/cassee.mmd/1.mmd"})
    assert r.status_code == 200, r.text
    assert (r.json()["kind"], r.json()["error"], r.json()["text"]) == (
        KIND_CLASS,
        CAUSE_SYNTAX,
        broken,
    )

    # Critère 3 : la recherche sur un nom de classe ou d'entité trouve le diagramme.
    for needle, expected in (
        ("lignecommande", ["docs/modele.mmd/1.mmd"]),
        ("payable", ["docs/facturation.puml/1.puml", "docs/modele.mmd/1.mmd"]),
        ("entrepot", ["docs/donnees.mmd/1.mmd"]),
        ("ligne de commande", ["docs/donnees.mmd/1.mmd"]),  # par le texte de la copie
    ):
        r = await sp.client.get(f"{base}/diagrams", params={"q": needle})
        assert r.status_code == 200, r.text
        assert [d["path"] for d in r.json()["diagrams"]] == expected, needle

    # Le filtre par genre.
    r = await sp.client.get(f"{base}/diagrams", params={"kind": KIND_CLASS})
    assert {(d["path"], d["format"]) for d in r.json()["diagrams"]} == {
        ("docs/cassee.mmd/1.mmd", "mermaid"),
        ("docs/facturation.puml/1.puml", "plantuml"),
        ("docs/modele.mmd/1.mmd", "mermaid"),
    }
    r = await sp.client.get(f"{base}/diagrams", params={"kind": KIND_ER})
    found = r.json()["diagrams"]
    assert [d["path"] for d in found] == ["docs/donnees.mmd/1.mmd"]
    assert found[0]["elements"] == ["CLIENT", "COMMANDE", "ENTREPOT"]
