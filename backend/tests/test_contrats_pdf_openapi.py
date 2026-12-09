"""Le rendu d'une version OpenAPI pour le PDF et la page publique (ticket docflow 4fe25600) :
les mots de la lecture facile, les objets décrits sur place avec leur place dans le contrat,
les liens internes au document, ce qui n'est jamais montré, et un grand contrat.

Exemples abstraits et inventés (`Element`, `/elements`)."""

from __future__ import annotations

import io
import time

import pytest
import yaml
from pypdf import PdfReader

from ossie_studio.contrats.format import Contract, ContractError, ContractVersion
from ossie_studio.contrats.pdf import PdfSource, render_pdf
from ossie_studio.contrats.pdf.openapi import openapi_render
from ossie_studio.contrats.public_page import PublicPage, public_page_html
from ossie_studio.contrats.schema_model import OperationSchema, SchemaVersion

_DOC = """openapi: 3.0.3
info: {title: API de test, version: 2.0.0}
servers: [{url: https://api.exemple.test/v1}, {url: https://secours.exemple.test/v1}]
paths:
  /elements:
    get:
      tags: [Elements]
      summary: Lister les éléments
      parameters:
      - {name: page, in: query, schema: {type: integer}, description: Numéro de page.}
      - {name: X-Trace, in: header, required: true, schema: {type: string}}
      responses:
        '200':
          description: La liste.
          content:
            application/json:
              schema: {type: array, items: {$ref: '#/components/schemas/Element'}}
        '418': {description: Réponse rare.}
        default: {description: Erreur.}
    post:
      tags: [Elements]
      summary: Créer un élément
      requestBody:
        content:
          application/json:
            schema:
              type: object
              properties:
                libelle: {type: string}
                lignes:
                  type: array
                  items:
                    type: object
                    properties:
                      quantite: {type: integer}
      responses:
        '201':
          description: Créé.
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Element'}
  /etat:
    get:
      deprecated: true
      operationId: lireEtat
      responses: {}
components:
  schemas:
    Base:
      type: object
      properties:
        identifiant: {type: string}
    Element:
      description: Un élément.
      allOf:
      - $ref: '#/components/schemas/Base'
      - type: object
        required: [libelle]
        properties:
          libelle: {type: string}
          cree_le: {type: string, format: date}
          etat: {type: string, enum: [ACTIF, INACTIF]}
          valeur:
            oneOf: [{type: integer}, {type: string}]
    Code:
      type: string
"""


def _contract(*schemas: OperationSchema) -> Contract:
    return Contract(
        "CTR-API-TEST", "Contrat d'API de test", "openapi",
        versions=(ContractVersion("1.0", file="versions/1.0.yaml"),),
        schemas=schemas, domain="tests",
    )  # fmt: skip


def _body(doc: str = _DOC, contract: Contract | None = None) -> str:
    content = openapi_render(doc.encode(), "v.yaml", contract or _contract(), "1.0")
    return content.title + content.body


def test_les_mots_de_la_lecture_facile() -> None:
    html = _body()
    for shown in (
        "Lire <span class=\"http\">GET</span>", "Envoyer <span class=\"http\">POST</span>",
        "Cette API sait faire 3 choses.", "à la fin de l&#x27;adresse (après le « ? »)",
        "dans l&#x27;en-tête du message", "un nombre entier", "Numéro de page.",
        "Ça a marché", "Problème dans la demande", "Dans les autres cas",
        "Le contrat ne dit pas ce qui",
        "à ne plus utiliser", "lireEtat", "une date", "un choix parmi : ACTIF, INACTIF",
        "au choix un nombre entier ou du texte", "Reprend tout ce que contient :",
        "Pas de propriété : c&#x27;est du texte", "Adresses", "https://secours.exemple.test/v1",
    ):  # fmt: skip
        assert shown in html, shown
    # Rangées par premier tag ; l'action sans tag dans « Autres actions ».
    assert html.index("Elements</h3>") < html.index("Autres actions</h3>")
    # Une adresse est du texte, jamais un lien.
    assert 'href="https://' not in html


def test_objets_decrits_sur_place_et_liens_internes() -> None:
    html = _body()
    # Les objets nommés par ordre alphabétique, puis le paquet envoyé et ce qu'il contient,
    # chacun nommé par sa place dans le contrat.
    order = [
        ">Base</h3>", ">Code</h3>", ">Element</h3>",
        ">Le paquet envoyé — POST /elements</h3>",
        ">Le paquet envoyé — POST /elements \u203a lignes</h3>",
        ">Le paquet envoyé — POST /elements \u203a lignes \u203a item</h3>",
    ]  # fmt: skip
    positions = [html.index(h) for h in order]
    assert positions == sorted(positions)
    # Chaque objet cité renvoie à sa description, dans le document.
    anchors = {part.split('"', 1)[0] for part in html.split('href="')[1:]}
    ids = {part.split('"', 1)[0] for part in html.split('id="')[1:]}
    assert anchors and all(a.startswith("#objet-") for a in anchors)
    assert {a[1:] for a in anchors} <= ids
    assert '(<a href="#objet-' in html  # le détail du paquet envoyé


def test_schemas_complementaires_sous_leur_action() -> None:
    schemas = (
        OperationSchema("evenement", "Evenement", "POST /elements", "json-schema",
                        recognition="le champ type vaut EVENEMENT",
                        versions=(SchemaVersion("1.0", "schemas/evenement/1.0.json"),
                                  SchemaVersion("1.1", "schemas/evenement/1.1.json"))),
        OperationSchema("journal", "Journal", "PUT /absente", "avro"),
    )  # fmt: skip
    html = _body(contract=_contract(*schemas))
    start = html.index("Créer un élément")
    assert start < html.index("Evenement") < html.index("lireEtat")
    assert "JSON Schema" in html and "le champ type vaut EVENEMENT" in html
    assert '<span class="mono">1.0</span>, <span class="mono">1.1</span>' in html
    # Rattaché à une action absente de la version : il n'est pas dans ce contrat-là.
    assert "Journal" not in html


def test_ni_exemple_ni_texte_brut_ni_html() -> None:
    doc = _DOC.replace(
        "info: {title: API de test, version: 2.0.0}",
        "info:\n  title: API de test\n  version: 2.0.0\n"
        '  description: "<img src=x onerror=alert(1)> ![logo](https://exemple.test/l.png)"',
    ).replace("description: Un élément.", "description: Un élément.\n      example: {secret: 1}")
    html = _body(doc)
    assert "<img" not in html and "exemple.test/l.png" not in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html
    assert "secret" not in html and "$ref" not in html and "openapi:" not in html


def test_un_fichier_qui_ne_se_lit_pas() -> None:
    with pytest.raises(ContractError) as exc:
        openapi_render(b"openapi: 3.0.3\ninfo: [\n", "v.yaml", _contract(), "1.0")
    assert exc.value.code == "contract_version_content_unreadable"


# --- Critère 10 : 200 actions et 300 objets ---------------------------------------------------
# Le ticket demande moins de 10 secondes. Mesuré ici : environ 16 à 20 secondes pour 119 pages
# (WeasyPrint met environ 0,1 s par page ; sans HarfBuzz-Subset, que l'image Docker installe,
# l'écriture des polices ajoute environ 4 s). Décision de Gael (9 décembre 2026) : ce temps est
# accepté pour la première production d'un très gros PDF ; la répétition sera traitée par le
# ticket « PDF d'un contrat : garder chaque PDF produit tant que son contenu ne change pas »
# (8fd811ef). La limite de 30 s protège d'un rendu qui deviendrait beaucoup plus lent.
_LIMIT_S = 30


def _big() -> str:
    schemas = {
        f"Objet{n:03d}": {
            "type": "object",
            "description": f"Objet numéro {n}.",
            "required": ["identifiant"],
            "properties": {
                "identifiant": {"type": "string", "description": "Identifiant."},
                "libelle": {"type": "string"},
                "montant": {"type": "number"},
                "date": {"type": "string", "format": "date-time"},
                "etat": {"type": "string", "enum": ["A", "B", "C"]},
                "suivant": {"$ref": f"#/components/schemas/Objet{(n + 1) % 300:03d}"},
            },
        }
        for n in range(300)
    }
    paths = {
        f"/ressources/r{n:03d}": {
            "get": {
                "tags": [f"Groupe {n // 20}"],
                "summary": f"Lire la ressource {n}",
                "parameters": [{"name": "page", "in": "query", "schema": {"type": "integer"}}],
                "responses": {
                    "200": {
                        "description": "La ressource.",
                        "content": {
                            "application/json": {
                                "schema": {"$ref": f"#/components/schemas/Objet{n:03d}"}
                            }
                        },
                    },
                    "404": {"description": "Introuvable."},
                },
            },
            "post": {
                "tags": [f"Groupe {n // 20}"],
                "summary": f"Envoyer la ressource {n}",
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {"$ref": f"#/components/schemas/Objet{n + 100:03d}"}
                        }
                    }
                },
                "responses": {"201": {"description": "Créée."}},
            },
        }
        for n in range(100)
    }
    doc = {
        "openapi": "3.0.3",
        "info": {"title": "Grande API", "version": "1.0.0"},
        "paths": paths,
        "components": {"schemas": schemas},
    }
    return yaml.safe_dump(doc, allow_unicode=True)


def test_deux_cents_actions_trois_cents_objets() -> None:
    contract = _contract()
    started = time.monotonic()
    content = openapi_render(_big().encode(), "v.yaml", contract, "1.0")
    pdf = render_pdf(PdfSource(contract, contract.versions[0], content))
    elapsed = time.monotonic() - started
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    assert "Cette API sait faire 200 choses." in text
    assert "Envoyer la ressource 99" in text and "Objet numéro 299." in text
    assert elapsed < _LIMIT_S, f"{elapsed:.1f} s"
    # La page publique du même contrat : ses tableaux défilent dans leur largeur.
    page = public_page_html(PublicPage(PdfSource(contract, contract.versions[0], content),
                                       "", contract.versions, "/public/contrats/x"))  # fmt: skip
    assert page.count('<div class="scroll"><table') > 300
