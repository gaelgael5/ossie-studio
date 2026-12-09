"""La lecture facile d'un contrat Avro (ticket docflow c25b606e) : la vue commune à la fiche,
à la page publique et au PDF, et sa mise en pages. Protocole et espace de noms, messages
(paramètres, réponse, erreurs, sans réponse), types nommés (champs, facultatif, valeurs par
défaut, types logiques, récursion), schéma `.avsc` sans messages, types non décrits,
documentation sans HTML, grand contrat.

Exemples abstraits et inventés (« Contrat Avro de test », `ProtocoleElements`, `Element`)."""

from __future__ import annotations

import io
import json
import time
from html import unescape
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfReader

from ossie_studio.contrats.format import Contract, ContractError, ContractVersion
from ossie_studio.contrats.pdf import PdfSource, render_pdf
from ossie_studio.contrats.pdf.avro import avro_render, avro_view, lead_sentence
from ossie_studio.contrats.public_page import PublicPage, public_page_html
from ossie_studio.contrats.schema_model import OperationSchema, SchemaVersion
from ossie_studio.parsers.avro import read_contract

_ELEMENT: dict[str, Any] = {
    "type": "record",
    "name": "Element",
    "doc": "Un élément de test.",
    "fields": [
        {"name": "identifiant", "type": "string", "doc": "Identifiant de l'élément."},
        {"name": "libelle", "type": ["null", "string"], "default": None, "aliases": ["nom"]},
        {"name": "statut", "type": "Statut"},
        {"name": "creeLe", "type": {"type": "long", "logicalType": "timestamp-millis"}},
    ],
}
_STATUT: dict[str, Any] = {
    "type": "enum",
    "name": "Statut",
    "doc": "L'état d'un élément.",
    "symbols": ["ACTIF", "INACTIF"],
    "default": "ACTIF",
}
_ERREUR: dict[str, Any] = {
    "type": "error",
    "name": "ErreurElement",
    "fields": [{"name": "raison", "type": "string"}],
}
_CREER = {
    "doc": "Crée un élément.",
    "request": [{"name": "element", "type": "Element", "doc": "L'élément à créer."}],
    "response": "Element",
    "errors": ["ErreurElement"],
}
_SUPPRIMER = {
    "doc": "Supprime un élément.",
    "request": [{"name": "identifiant", "type": "string"}],
    "response": "null",
    "one-way": True,
}


def avro_protocol(*, delete: bool) -> str:
    """Le protocole `ProtocoleElements` en 1.0, ou en 1.1 (`supprimerElement` en plus)."""
    messages: dict[str, Any] = {"creerElement": _CREER}
    if delete:
        messages["supprimerElement"] = _SUPPRIMER
    protocol = {
        "protocol": "ProtocoleElements",
        "namespace": "exemple.test",
        "doc": (
            "Les échanges d'éléments de test. <script>alert(1)</script>\n"
            '<img src="https://exemple.test/logo.png">'
        ),
        "types": [_STATUT, _ELEMENT, _ERREUR],
        "messages": messages,
    }
    return json.dumps(protocol, ensure_ascii=False, indent=2) + "\n"


AVPR_10 = avro_protocol(delete=False)
AVPR_11 = avro_protocol(delete=True)
# Le seul enregistrement `Element`, son énumération définie sur place (critère 3).
AVSC = json.dumps(
    {
        **_ELEMENT,
        "namespace": "exemple.test",
        "fields": [
            *_ELEMENT["fields"][:2],
            {"name": "statut", "type": _STATUT},
            _ELEMENT["fields"][3],
        ],
    },
    ensure_ascii=False,
    indent=2,
)
# Critère 4 et types rares : une liste chaînée, un type absent, des types logiques, des
# tableaux, des tables, une union de plusieurs types, un enregistrement défini sur place,
# des types fixes, un nom court partagé par deux espaces de noms.
AVPR_RICHE = json.dumps(
    {
        "protocol": "ProtocoleRiche",
        "namespace": "exemple.riche",
        "types": [
            {
                "type": "record",
                "name": "Noeud",
                "doc": "Une liste chaînée.",
                "fields": [
                    {"name": "valeur", "type": "string"},
                    {"name": "suivant", "type": ["null", "Noeud"], "default": None},
                ],
            },
            {
                "type": "record",
                "name": "Riche",
                "aliases": ["AncienRiche"],
                "fields": [
                    {"name": "montant", "type": {"type": "bytes", "logicalType": "decimal",
                                                 "precision": 10, "scale": 2}},
                    {"name": "quantite", "type": {"type": "bytes", "logicalType": "decimal",
                                                  "precision": 6}},
                    {"name": "jour", "type": {"type": "int", "logicalType": "date"}},
                    {"name": "reference", "type": {"type": "string", "logicalType": "uuid"}},
                    {"name": "inconnu", "type": {"type": "string", "logicalType": "maison"}},
                    {"name": "etiquettes", "type": {"type": "array", "items": "string"},
                     "default": []},
                    {"name": "index", "type": {"type": "map", "values": "Noeud"}},
                    {"name": "valeur", "type": ["string", "long", "Inconnu"]},
                    {"name": "dates", "type": ["null", {"type": "array", "items": {
                        "type": "long", "logicalType": "timestamp-micros"}}]},
                    {"name": "adresse", "type": {"type": "record", "name": "Adresse",
                                                 "fields": [{"name": "rue", "type": "string"}]}},
                    {"name": "empreinte", "type": {"type": "fixed", "name": "Empreinte",
                                                   "size": 16}},
                    {"name": "copie", "type": "autre.Noeud"},
                ],
            },
            {"type": "fixed", "name": "Prix", "size": 8, "logicalType": "decimal",
             "precision": 12, "scale": 3},
            {"type": "record", "name": "autre.Noeud", "fields": []},
        ],
    },
    ensure_ascii=False,
    indent=2,
)  # fmt: skip


def _contract(*schemas: OperationSchema) -> Contract:
    return Contract(
        "CTR-AVRO-TEST", "Contrat Avro de test", "avro",
        versions=(ContractVersion("1.0", file="versions/1.0.avpr"),),
        schemas=schemas, domain="tests",
    )  # fmt: skip


def _body(text: str, rel: str = "v.avpr", contract: Contract | None = None) -> str:
    content = avro_render(text.encode(), rel, contract or _contract(), "1.0")
    return content.title + content.body


def _plain(name: str) -> dict[str, Any]:
    return {"before": "", "name": name, "after": "", "anchor": "", "undescribed": False}


def _link(name: str) -> dict[str, Any]:
    return {**_plain(name), "anchor": f"avro-type-{name}"}


# --- Critère 1 : protocole, message, enregistrement, énumération ; les liens -----------------


def test_protocole_messages_et_types() -> None:
    view = avro_view(read_contract("v.avpr", AVPR_10.encode()))
    assert (view["form"], view["name"], view["namespace"]) == (
        "protocol",
        "ProtocoleElements",
        "exemple.test",
    )
    (creer,) = view["messages"]
    assert (creer["name"], creer["label"], creer["description"]) == (
        "creerElement",
        "creerElement",
        "Crée un élément.",
    )
    (param,) = creer["request"]
    assert param["name"] == "element" and param["type"]["parts"] == [_link("Element")]
    assert param["required"] and param["description"] == "L'élément à créer."
    assert creer["response"] == {"parts": [_link("Element")], "logical": []}
    assert creer["errors"] == [{"parts": [_link("ErreurElement")], "logical": []}]
    assert creer["one_way"] is False

    types = {t["name"]: t for t in view["types"]}
    assert [t["name"] for t in view["types"]] == ["Element", "ErreurElement", "Statut"]
    element = types["Element"]
    assert (element["kind"], element["fullname"], element["anchor"]) == (
        "record",
        "exemple.test.Element",
        "avro-type-Element",
    )
    fields = {f["name"]: f for f in element["fields"]}
    assert fields["identifiant"]["required"] and fields["identifiant"]["default"] is None
    libelle = fields["libelle"]
    assert (libelle["required"], libelle["default"], libelle["aliases"]) == (False, "null", ["nom"])
    assert libelle["type"]["parts"] == [_plain("string")]
    assert fields["statut"]["type"]["parts"] == [_link("Statut")]
    assert fields["creeLe"]["type"] == {
        "parts": [_plain("timestamp-millis")],
        "logical": [{"name": "timestamp-millis", "precision": None, "scale": None}],
    }
    statut = types["Statut"]
    assert (statut["kind"], statut["symbols"], statut["default"]) == (
        "enum",
        ["ACTIF", "INACTIF"],
        "ACTIF",
    )
    assert types["ErreurElement"]["kind"] == "error"


def test_mise_en_pages() -> None:
    html = _body(AVPR_10)
    text = unescape(html)
    for shown in ("Le contrat Avro", "Protocole", "ProtocoleElements", "exemple.test",
                  "Ce protocole propose 1 message.", "Les messages", "Ce que tu envoies",
                  "Ce que tu reçois", "Les erreurs possibles", "Paramètre",
                  "Enregistrements — des structures avec des champs",
                  "Erreurs — ce qu'un message peut renvoyer en cas d'échec",
                  "Énumérations — des listes de valeurs", "Valeurs permises :",
                  "Par défaut :", "Aussi appelé :", "Nom complet :", "exemple.test.Element",
                  "Horodatage (date et heure UTC), en millisecondes",
                  "On envoie une demande, le service répond."):  # fmt: skip
        assert shown in text, shown
    assert '<span class="verb verb-avro">Message</span>' in html
    assert '<a href="#avro-type-Element">Element</a>' in html
    assert '<article class="object" id="avro-type-Element">' in html
    assert '<span class="pill">facultatif</span>' in html


# --- Critère 2 : un message sans réponse -----------------------------------------------------


def test_message_sans_reponse() -> None:
    view = avro_view(read_contract("v.avpr", AVPR_11.encode()))
    supprimer = view["messages"][1]
    assert supprimer["name"] == "supprimerElement" and supprimer["one_way"] is True
    assert supprimer["response"] is None and supprimer["errors"] == []
    html = _body(AVPR_11)
    assert "Ce protocole propose 2 messages." in html
    assert "On envoie un message, le service ne répond pas." in html


def test_reponse_vide_d_un_message_avec_reponse() -> None:
    text = AVPR_10.replace('"response": "Element"', '"response": "null"')
    html = _body(text)
    assert "On envoie une demande, le service répond sans rien renvoyer." in html


def test_schemas_complementaires_sous_leur_message() -> None:
    schemas = (
        OperationSchema("evenement", "Evenement", "creerElement", "json-schema",
                        recognition="le champ type vaut EVENEMENT",
                        versions=(SchemaVersion("1.0", "schemas/evenement/1.0.json"),)),
        OperationSchema("journal", "Journal", "messageAbsent", "avro"),
    )  # fmt: skip
    html = _body(AVPR_10, contract=_contract(*schemas))
    message = html.index('<span class="mono op-path">creerElement</span>')
    assert message < html.index("Evenement") < html.index("Les types du contrat")
    assert "le champ type vaut EVENEMENT" in html and "Journal" not in html


# --- Critère 3 : un schéma `.avsc` montre ses types, sans messages ----------------------------


def test_schema_avsc_sans_messages() -> None:
    view = avro_view(read_contract("v.avsc", AVSC.encode()))
    assert (view["form"], view["name"], view["messages"]) == (
        "schema",
        "exemple.test.Element",
        [],
    )
    assert [t["name"] for t in view["types"]] == ["Element", "Statut"]
    assert lead_sentence(view) == "Ce schéma décrit 2 types, sans messages."
    html = _body(AVSC, "v.avsc")
    assert "Type principal" in html and "Schéma" in html
    assert "Les messages" not in html and "Messages</th>" not in html


# --- Critère 4 : récursion, type non décrit ; types rares ------------------------------------


def test_types_riches() -> None:
    view = avro_view(read_contract("v.avpr", AVPR_RICHE.encode()))
    types = {t["fullname"]: t for t in view["types"]}
    # Deux `Noeud` : leur nom complet les distingue ; les autres gardent leur nom court.
    assert [t["name"] for t in view["types"]] == [
        "Adresse", "autre.Noeud", "exemple.riche.Noeud", "Riche", "Empreinte", "Prix",
    ]  # fmt: skip
    noeud = types["exemple.riche.Noeud"]
    assert noeud["anchor"] == "avro-type-exemple.riche.Noeud"
    suivant = noeud["fields"][1]
    assert suivant["required"] is False
    assert suivant["type"]["parts"] == [{**_plain("exemple.riche.Noeud"),
                                         "anchor": "avro-type-exemple.riche.Noeud"}]  # fmt: skip
    riche = {f["name"]: f for f in types["exemple.riche.Riche"]["fields"]}
    assert types["exemple.riche.Riche"]["aliases"] == ["AncienRiche"]
    assert riche["montant"]["type"] == {
        "parts": [_plain("decimal(10, 2)")],
        "logical": [{"name": "decimal", "precision": 10, "scale": 2}],
    }
    assert riche["quantite"]["type"]["parts"] == [_plain("decimal(6, 0)")]
    assert riche["jour"]["type"]["parts"] == [_plain("date")]
    assert riche["reference"]["type"]["parts"] == [_plain("uuid")]
    # Un type logique inconnu garde son type de base.
    assert riche["inconnu"]["type"] == {"parts": [_plain("string")], "logical": []}
    assert riche["etiquettes"]["type"]["parts"] == [
        {**_plain("string"), "before": "array<", "after": ">"}
    ]
    assert riche["etiquettes"]["default"] == "[]"
    assert riche["index"]["type"]["parts"] == [
        {**_plain("exemple.riche.Noeud"), "before": "map<", "after": ">",
         "anchor": "avro-type-exemple.riche.Noeud"},
    ]  # fmt: skip
    assert riche["valeur"]["type"]["parts"] == [
        _plain("string"),
        {**_plain("long"), "before": " | "},
        {**_plain("Inconnu"), "before": " | ", "undescribed": True},
    ]
    dates = riche["dates"]
    assert dates["required"] is False
    assert dates["type"]["parts"] == [
        {**_plain("timestamp-micros"), "before": "array<", "after": ">"}
    ]
    assert riche["adresse"]["type"]["parts"] == [_link("Adresse")]
    assert riche["empreinte"]["type"]["parts"] == [_link("Empreinte")]
    assert riche["copie"]["type"]["parts"] == [
        {**_plain("autre.Noeud"), "anchor": "avro-type-autre.Noeud"}
    ]
    assert types["exemple.riche.Empreinte"]["size"] == 16
    prix = types["exemple.riche.Prix"]
    assert prix["logical"] == [{"name": "decimal", "precision": 12, "scale": 3}]

    html = _body(AVPR_RICHE)
    text = unescape(html)
    for shown in ("Ce protocole ne décrit aucun message : il ne contient que des types.",
                  "Nombre décimal de 10 chiffres, dont 2 après la virgule",
                  "Nombre décimal de 6 chiffres, sans chiffre après la virgule",
                  "Date (un jour, sans heure)", "Identifiant unique (UUID)",
                  "Horodatage (date et heure UTC), en microsecondes", "Taille : 16 octets",
                  "Nombre décimal de 12 chiffres, dont 3 après la virgule",
                  "Types fixes — un nombre d'octets donné"):  # fmt: skip
        assert shown in text, shown
    assert "Les messages" not in html
    assert '<span class="mono">array&lt;string&gt;</span>' in html
    assert '<span class="mono"> | Inconnu</span> <span class="pill">non décrit</span>' in html
    assert html.count('id="avro-type-exemple.riche.Noeud"') == 1


@pytest.mark.parametrize(
    "decimal",
    [
        {},
        {"precision": 0},
        {"precision": True},
        {"precision": 2, "scale": 3},
        {"precision": 2, "scale": -1},
        {"precision": 2, "scale": "1"},
    ],
)
def test_decimal_invalide_garde_son_type_de_base(decimal: dict[str, Any]) -> None:
    """Spécification Avro : un type logique invalide est ignoré, le type de base reste."""
    logical = {"logicalType": "decimal", **decimal}
    schema = {
        "type": "record",
        "name": "Montants",
        "fields": [
            {"name": "montant", "type": {"type": "bytes", **logical}},
            {"name": "code", "type": {"type": "fixed", "name": "Code", "size": 4, **logical}},
        ],
    }
    view = avro_view(read_contract("v.avsc", json.dumps(schema).encode()))
    montants, code = view["types"]
    assert montants["fields"][0]["type"] == {"parts": [_plain("bytes")], "logical": []}
    assert code["name"] == "Code" and code["logical"] == []
    assert "Nombre décimal" not in _body(json.dumps(schema), "v.avsc")


def test_vue_partagee_avec_la_fiche() -> None:
    """Les tests de la fiche (`frontend/src/contrats/AvroReadable.test.tsx`) lisent la vue
    telle que le serveur la rend : `avroReadable.cases.json` doit rester à jour."""
    shared = Path(__file__).resolve().parents[2] / "frontend/src/contrats/avroReadable.cases.json"
    cases = json.loads(shared.read_text(encoding="utf-8"))
    assert cases == {
        "protocole_1_0": avro_view(read_contract("v.avpr", AVPR_10.encode())),
        "schema": avro_view(read_contract("v.avsc", AVSC.encode())),
        "riche": avro_view(read_contract("v.avpr", AVPR_RICHE.encode())),
    }


# --- Critère 5 : la documentation est du texte -----------------------------------------------


def test_documentation_sans_html_ni_image() -> None:
    html = _body(AVPR_10)
    assert "Les échanges d&#x27;éléments de test. &lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script" not in html and "<img" not in html


# --- Critère 7 : un fichier illisible ---------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "rel", "detail"),
    [
        ('{"protocol": "P",', "v.avpr", "1.0 · "),
        ('{"types": []}', "v.avpr", "1.0 · # : « protocol » attendu"),
        ('{"type": "record", "name": "R"}', "v.avsc", "1.0 · # : record R : « fields »"),
    ],
)
def test_fichier_illisible(text: str, rel: str, detail: str) -> None:
    with pytest.raises(ContractError) as raised:
        avro_render(text.encode(), rel, _contract(), "1.0")
    assert raised.value.code == "contract_version_content_unreadable"
    assert raised.value.detail.startswith(detail)


# --- Critère 6 : 100 messages et 300 types ----------------------------------------------------

# Décision de Gael (9 décembre 2026) : un très gros contrat peut dépasser 10 secondes à sa
# première production, c'est accepté ; la répétition sera traitée par le ticket « PDF d'un
# contrat : garder chaque PDF produit tant que son contenu ne change pas » (8fd811ef). La
# limite protège d'un rendu qui deviendrait beaucoup plus lent ; le temps mesuré est noté
# dans la revue du ticket.
_LIMIT_S = 30


def _big() -> str:
    types: list[dict[str, Any]] = [
        {
            "type": "record",
            "name": f"Type{n:03d}",
            "doc": f"Type numéro {n}.",
            "fields": [
                {"name": "identifiant", "type": "string"},
                {"name": "libelle", "type": ["null", "string"], "default": None},
                {"name": "suivant", "type": ["null", f"Type{(n + 1) % 250:03d}"]},
                {"name": "liste", "type": {"type": "array", "items": f"Type{(n + 7) % 250:03d}"}},
                {"name": "etat", "type": f"Etat{n % 50:02d}"},
            ],
        }
        for n in range(250)
    ]
    enums = [{"type": "enum", "name": f"Etat{n:02d}", "symbols": ["A", "B"]} for n in range(50)]
    messages = {
        f"message{n:03d}": {
            "request": [{"name": "objet", "type": f"Type{n * 2:03d}"}],
            "response": f"Type{(n * 2 + 1) % 250:03d}",
        }
        for n in range(100)
    }
    doc = {"protocol": "Gros", "namespace": "exemple.gros", "types": enums + types,
           "messages": messages}  # fmt: skip
    return json.dumps(doc)


def test_cent_messages_trois_cents_types() -> None:
    contract = _contract()
    started = time.monotonic()
    content = avro_render(_big().encode(), "v.avpr", contract, "1.0")
    pdf = render_pdf(PdfSource(contract, contract.versions[0], content))
    elapsed = time.monotonic() - started
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    assert "Ce protocole propose 100 messages." in text
    assert "Type numéro 249." in text and "message099" in text and "Etat49" in text
    assert elapsed < _LIMIT_S, f"{elapsed:.1f} s"
    view = avro_view(read_contract("v.avpr", _big().encode()))
    assert len(view["types"]) == 300
    # La page publique : ses tableaux défilent dans leur largeur, la page ne déborde pas.
    page = public_page_html(PublicPage(PdfSource(contract, contract.versions[0], content),
                                       "", contract.versions, "/public/contrats/x"))  # fmt: skip
    assert page.count('<div class="scroll"><table') >= 350
