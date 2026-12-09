"""La lecture facile d'un contrat GraphQL (ticket docflow 9a218c2b) : la vue commune à la
fiche, à la page publique et au PDF, et sa mise en pages. Un SDL et l'introspection
équivalente donnent la même vue ; un type non décrit ne fait rien planter ; une
description ne charge ni n'exécute rien ; un grand schéma.

Exemples abstraits et inventés (« Contrat GraphQL de test », `Element`)."""

from __future__ import annotations

import io
import json
import time

import pytest
from graphql import build_ast_schema, introspection_from_schema, parse
from pypdf import PdfReader

from ossie_studio.contrats.format import Contract, ContractError, ContractVersion
from ossie_studio.contrats.pdf import PdfSource, render_pdf
from ossie_studio.contrats.pdf.graphql import (
    graphql_content,
    graphql_render,
    graphql_view,
    lead_sentence,
)
from ossie_studio.contrats.public_page import PublicPage, public_page_html
from ossie_studio.contrats.schema_model import OperationSchema, SchemaVersion
from ossie_studio.parsers.graphql import read_introspection, read_sdl

SDL_10 = '''
"""Lire les éléments du catalogue de test."""
type Query {
  """Lister les éléments, filtrés si besoin."""
  elements(
    """Un mot du libellé."""
    filtre: String
  ): [Element!]!
}
type Mutation { creerElement(entree: ElementEntree!): Element }
"""Un élément du catalogue de test."""
type Element {
  identifiant: ID!
  libelle: String
  statut: Statut
  """Les éléments voisins."""
  voisins(premiers: Int): [Element]
}
enum Statut { ACTIF INACTIF }
input ElementEntree { libelle: String! }
'''
SDL_11 = SDL_10 + "type Subscription { elementCree: Element! }\n"


def _contract(*schemas: OperationSchema) -> Contract:
    return Contract(
        "CTR-GQL-TEST", "Contrat GraphQL de test", "graphql",
        versions=(ContractVersion("1.0", file="versions/1.0.graphql"),),
        schemas=schemas, domain="tests",
    )  # fmt: skip


def _body(sdl: str, contract: Contract | None = None) -> str:
    content = graphql_render(sdl.encode(), "v.graphql", contract or _contract(), "1.0")
    return content.title + content.body


# --- Critère 1 : opérations et types, chaque nom de type mène à sa description ---------------


def test_operations_et_types() -> None:
    view = graphql_view(read_sdl(SDL_10))
    query, mutation = view["roots"]
    assert (query["root"], mutation["root"]) == ("query", "mutation")
    elements = query["operations"][0]
    assert elements["label"] == "Query.elements"
    assert elements["description"] == "<p>Lister les éléments, filtrés si besoin.</p>\n"
    assert elements["type"] == {
        "before": "[", "name": "Element", "after": "!]!",
        "anchor": "gql-type-Element", "undescribed": False,
    }  # fmt: skip
    (filtre,) = elements["arguments"]
    assert (filtre["name"], filtre["required"]) == ("filtre", False)
    assert filtre["type"]["name"] == "String" and filtre["type"]["anchor"] == ""
    assert filtre["description"] == "<p>Un mot du libellé.</p>\n"
    (entree,) = mutation["operations"][0]["arguments"]
    assert entree["required"] is True and entree["type"]["anchor"] == "gql-type-ElementEntree"
    # Rangés par sorte, puis par nom ; ni les racines ni les scalaires natifs.
    kinds = [(t["name"], t["kind"]) for t in view["types"]]
    assert kinds == [("Element", "object"), ("ElementEntree", "input"), ("Statut", "enum")]
    element, entry, statut = view["types"]
    assert element["anchor"] == "gql-type-Element"
    assert [f["name"] for f in element["fields"]] == ["identifiant", "libelle", "statut", "voisins"]
    assert element["fields"][3]["arguments"][0]["name"] == "premiers"
    assert entry["fields"][0]["required"] is True
    assert statut["values"] == ["ACTIF", "INACTIF"]


def test_mise_en_pages() -> None:
    html = _body(SDL_10)
    assert "Ce schéma propose 2 opérations : 1 requête et 1 mutation." in html
    assert (
        "Requêtes — lire des informations" in html and "Mutations — changer quelque chose" in html
    )
    assert '<span class="mono">[<a href="#gql-type-Element">Element</a>!]!</span>' in html
    assert '<article class="object" id="gql-type-Element">' in html
    assert '<span class="mono">ACTIF</span>, <span class="mono">INACTIF</span>' in html
    assert "Lire les éléments du catalogue de test." in html  # la description de la racine
    assert "Nom technique :" in html and "Query.elements" in html
    # Chaque lien du document mène à une ancre du document.
    for anchor in ("gql-type-Element", "gql-type-ElementEntree", "gql-type-Statut"):
        assert f'id="{anchor}"' in html
    assert lead_sentence(graphql_view(read_sdl(SDL_11))) == (
        "Ce schéma propose 3 opérations : 1 requête, 1 mutation et 1 abonnement."
    )


def test_schemas_complementaires_sous_leur_operation() -> None:
    schemas = (
        OperationSchema("evenement", "Evenement", "Mutation.creerElement", "json-schema",
                        recognition="le champ type vaut EVENEMENT",
                        versions=(SchemaVersion("1.0", "schemas/evenement/1.0.json"),)),
        OperationSchema("journal", "Journal", "Query.absente", "avro"),
    )  # fmt: skip
    html = _body(SDL_10, _contract(*schemas))
    start = html.index("creerElement")
    assert start < html.index("Evenement") < html.index("Les types du schéma")
    assert "le champ type vaut EVENEMENT" in html and "Journal" not in html


# --- Critère 3 : l'introspection donne la même lecture facile que le SDL ---------------------


def test_introspection_donne_la_meme_lecture() -> None:
    intro = introspection_from_schema(build_ast_schema(parse(SDL_11)))
    from_sdl = graphql_view(read_sdl(SDL_11))
    assert graphql_view(read_introspection(json.dumps(intro))) == from_sdl
    assert graphql_view(read_introspection(json.dumps({"data": intro}))) == from_sdl
    assert from_sdl["roots"][2]["operations"][0]["label"] == "Subscription.elementCree"


# --- Critère 4 : un type cité mais non décrit ------------------------------------------------


def test_type_non_decrit() -> None:
    sdl = "type Query { lien: Inconnu, liste: [Autre!] }\nunion Choix = Inconnu | Element\n"
    view = graphql_view(read_sdl(sdl + "type Element { a: Int }\n"))
    lien, liste = view["roots"][0]["operations"]
    assert lien["type"]["undescribed"] is True and lien["type"]["anchor"] == ""
    assert liste["type"]["before"] == "[" and liste["type"]["undescribed"] is True
    choix = next(t for t in view["types"] if t["name"] == "Choix")
    assert [m["undescribed"] for m in choix["members"]] == [True, False]
    html = _body(sdl + "type Element { a: Int }\n")
    assert '<span class="mono">Inconnu</span> <span class="pill">non décrit</span>' in html
    assert 'href="#gql-type-Inconnu"' not in html


# --- Critère 5 : une description ne charge ni n'exécute rien ---------------------------------


def test_description_sans_html_ni_image() -> None:
    sdl = (
        '"""Texte <script>alert(1)</script> ![logo](https://exemple.test/logo.png) '
        '<img src="https://exemple.test/x.png">"""\n'
        "type Element { a: Int }\ntype Query { e: Element }\n"
    )
    html = _body(sdl)
    assert "<script" not in html and "&lt;script&gt;alert(1)" in html
    assert "<img" not in html and "&lt;img" in html
    assert "exemple.test/logo.png" not in html and "[image : logo]" in html


# --- Critère 7 : un fichier qui ne se lit pas -------------------------------------------------


@pytest.mark.parametrize(
    ("content", "rel"),
    [("type Query {", "v.graphql"), ('{"data": {}}', "v.json"), ("{", "v.json")],
)
def test_fichier_illisible(content: str, rel: str) -> None:
    with pytest.raises(ContractError) as raised:
        graphql_render(content.encode(), rel, _contract(), "1.2")
    assert raised.value.code == "contract_version_content_unreadable"
    assert raised.value.detail.startswith("1.2 · ")


def test_schema_sans_operation() -> None:
    html = _body("type Element { a: Int }\n")
    assert "Ce schéma ne décrit aucune opération : il ne contient que des types." in html
    assert "Les opérations" not in html


# --- Critère 6 : un schéma de 500 types ------------------------------------------------------
# Décision de Gael (9 décembre 2026, ticket 4fe25600) : un très gros contrat peut dépasser
# 10 secondes à sa première production (WeasyPrint met environ 0,1 s par page) ; la
# répétition sera traitée par le ticket « PDF d'un contrat : garder chaque PDF produit tant
# que son contenu ne change pas » (8fd811ef). La limite protège d'un rendu qui deviendrait
# beaucoup plus lent ; le temps mesuré est noté dans la revue du ticket.
_LIMIT_S = 30


def _big() -> str:
    types = [
        f'"""Type numéro {n}."""\n'
        f"type Type{n:03d} {{ identifiant: ID!  libelle: String  montant: Float  "
        f"suivant: Type{(n + 1) % 450:03d}  liste(premiers: Int): [Type{(n + 7) % 450:03d}!] }}"
        for n in range(450)
    ]
    types += [f"enum Etat{n:02d} {{ A B C }}" for n in range(30)]
    types += [f"input Entree{n:02d} {{ libelle: String!  etat: Etat{n:02d} }}" for n in range(20)]
    queries = " ".join(f"lire{n:03d}(id: ID!): Type{n:03d}" for n in range(60))
    mutations = " ".join(f"creer{n:02d}(entree: Entree{n:02d}!): Type{n:03d}" for n in range(20))
    return "\n".join([*types, f"type Query {{ {queries} }}", f"type Mutation {{ {mutations} }}"])


def test_cinq_cents_types() -> None:
    contract = _contract()
    started = time.monotonic()
    content = graphql_render(_big().encode(), "v.graphql", contract, "1.0")
    pdf = render_pdf(PdfSource(contract, contract.versions[0], content))
    elapsed = time.monotonic() - started
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    assert "Ce schéma propose 80 opérations : 60 requêtes et 20 mutations." in text
    assert "Type numéro 449." in text and "Entree19" in text
    assert elapsed < _LIMIT_S, f"{elapsed:.1f} s"
    view = graphql_view(read_sdl(_big()))
    assert len(view["types"]) == 500
    # La page publique : ses tableaux défilent dans leur largeur, la page ne déborde pas.
    page = public_page_html(PublicPage(PdfSource(contract, contract.versions[0], content),
                                       "", contract.versions, "/public/contrats/x"))  # fmt: skip
    assert page.count('<div class="scroll"><table') >= 450
    assert graphql_content(view, contract).body == content.body
