"""La lecture facile d'un contrat WSDL (ticket docflow 48c488ed) : la vue commune à la fiche,
à la page publique et au PDF, et sa mise en pages. Services et adresses, opérations avec
entrée, sortie et fautes, types XSD (champs, restrictions, types anonymes, récursion), imports
non suivis, types non décrits, documentation sans HTML, grand contrat.

Exemples abstraits et inventés (« Contrat SOAP de test », `ServiceElements`, `Element`)."""

from __future__ import annotations

import io
import json
import time
from pathlib import Path

import pytest
from pypdf import PdfReader

from ossie_studio.contrats.format import Contract, ContractError, ContractVersion
from ossie_studio.contrats.pdf import PdfSource, render_pdf
from ossie_studio.contrats.pdf.wsdl import lead_sentence, wsdl_content, wsdl_render, wsdl_view
from ossie_studio.contrats.public_page import PublicPage, public_page_html
from ossie_studio.contrats.schema_model import OperationSchema, SchemaVersion
from ossie_studio.parsers.wsdl import read_wsdl

_HEAD = """<?xml version="1.0" encoding="UTF-8"?>
<wsdl:definitions name="ServiceElements" targetNamespace="urn:exemple:elements"
    xmlns:wsdl="http://schemas.xmlsoap.org/wsdl/"
    xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/"
    xmlns:xs="http://www.w3.org/2001/XMLSchema"
    xmlns:tns="urn:exemple:elements">
  <wsdl:documentation>Les éléments de test. &lt;script&gt;alert(1)&lt;/script&gt;
    <img src="https://exemple.test/logo.png"/></wsdl:documentation>
  <wsdl:types>
    <xs:schema targetNamespace="urn:exemple:elements" elementFormDefault="qualified">
      <xs:complexType name="Element">
        <xs:annotation><xs:documentation>Un élément de test.</xs:documentation></xs:annotation>
        <xs:sequence>
          <xs:element name="identifiant" type="xs:string">
            <xs:annotation>
              <xs:documentation>Identifiant de l'élément.</xs:documentation>
            </xs:annotation>
          </xs:element>
          <xs:element name="libelle" type="xs:string" minOccurs="0"/>
          <xs:element name="statut" type="tns:StatutElement"/>
        </xs:sequence>
      </xs:complexType>
      <xs:simpleType name="StatutElement">
        <xs:restriction base="xs:string">
          <xs:enumeration value="ACTIF"/>
          <xs:enumeration value="INACTIF"/>
        </xs:restriction>
      </xs:simpleType>
      <xs:element name="LireElementRequete">
        <xs:complexType><xs:sequence>
          <xs:element name="identifiant" type="xs:string"/>
        </xs:sequence></xs:complexType>
      </xs:element>
      <xs:element name="LireElementReponse">
        <xs:complexType><xs:sequence>
          <xs:element name="element" type="tns:Element"/>
        </xs:sequence></xs:complexType>
      </xs:element>
      <xs:element name="ErreurElement">
        <xs:complexType><xs:sequence>
          <xs:element name="raison" type="xs:string"/>
        </xs:sequence></xs:complexType>
      </xs:element>
      <xs:element name="CreerElementRequete">
        <xs:complexType><xs:sequence>
          <xs:element name="element" type="tns:Element"/>
        </xs:sequence></xs:complexType>
      </xs:element>
      <xs:element name="CreerElementReponse" type="tns:Element"/>
    </xs:schema>
  </wsdl:types>
  <wsdl:message name="LireElementEntree">
    <wsdl:part name="parameters" element="tns:LireElementRequete"/></wsdl:message>
  <wsdl:message name="LireElementSortie">
    <wsdl:part name="parameters" element="tns:LireElementReponse"/></wsdl:message>
  <wsdl:message name="ErreurElementMessage">
    <wsdl:part name="detail" element="tns:ErreurElement"/></wsdl:message>
  <wsdl:message name="CreerElementEntree">
    <wsdl:part name="parameters" element="tns:CreerElementRequete"/></wsdl:message>
  <wsdl:message name="CreerElementSortie">
    <wsdl:part name="parameters" element="tns:CreerElementReponse"/></wsdl:message>
  <wsdl:message name="SupprimerElementEntree">
    <wsdl:part name="identifiant" type="xs:string"/></wsdl:message>
  <wsdl:portType name="ElementsPort">
    <wsdl:operation name="LireElement">
      <wsdl:documentation>Lit un élément par son identifiant.</wsdl:documentation>
      <wsdl:input message="tns:LireElementEntree"/>
      <wsdl:output message="tns:LireElementSortie"/>
      <wsdl:fault name="ErreurElement" message="tns:ErreurElementMessage"/>
    </wsdl:operation>
    <wsdl:operation name="CreerElement">
      <wsdl:input message="tns:CreerElementEntree"/>
      <wsdl:output message="tns:CreerElementSortie"/>
    </wsdl:operation>
"""
_DELETE = """    <wsdl:operation name="SupprimerElement">
      <wsdl:input message="tns:SupprimerElementEntree"/>
    </wsdl:operation>
"""
_TAIL = """  </wsdl:portType>
  <wsdl:binding name="ElementsBinding" type="tns:ElementsPort">
    <soap:binding style="document" transport="http://schemas.xmlsoap.org/soap/http"/>
    <wsdl:operation name="LireElement">
      <soap:operation soapAction="urn:exemple:LireElement"/>
    </wsdl:operation>
  </wsdl:binding>
  <wsdl:service name="ServiceElements">
    <wsdl:documentation>Le service des éléments de test.</wsdl:documentation>
    <wsdl:port name="ElementsPortSoap" binding="tns:ElementsBinding">
      <soap:address location="https://soap.exemple.test/elements"/>
    </wsdl:port>
  </wsdl:service>
</wsdl:definitions>
"""


def soap_contract(*, delete: bool) -> str:
    """Le WSDL de test : 1.0 (LireElement, CreerElement), 1.1 (`delete` : SupprimerElement)."""
    return _HEAD + (_DELETE if delete else "") + _TAIL


WSDL_10 = soap_contract(delete=False)
WSDL_11 = soap_contract(delete=True)

# Critères 3 et 4 : champ répété, type anonyme imbriqué, type qui se cite lui-même, import
# non suivi, type absent du fichier, choix, attribut, restrictions.
WSDL_RICHE = """<?xml version="1.0"?>
<definitions name="Riche" targetNamespace="urn:exemple:riche"
    xmlns="http://schemas.xmlsoap.org/wsdl/"
    xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:tns="urn:exemple:riche">
  <import namespace="urn:exemple:commun" location="https://exemple.test/commun.wsdl"/>
  <types>
    <xs:schema targetNamespace="urn:exemple:riche">
      <xs:import namespace="urn:exemple:riche"/>
      <xs:import namespace="urn:exemple:types" schemaLocation="types-communs.xsd"/>
      <xs:complexType name="Noeud">
        <xs:sequence>
          <xs:element name="nom" type="xs:string"/>
          <xs:element name="enfants" type="tns:Noeud" minOccurs="0" maxOccurs="unbounded"/>
          <xs:element name="adresse">
            <xs:complexType><xs:sequence>
              <xs:element name="rue" type="xs:string"/>
              <xs:element name="pays" type="tns:Inconnu" minOccurs="0"/>
            </xs:sequence></xs:complexType>
          </xs:element>
          <xs:choice>
            <xs:element name="courriel" type="xs:string"/>
            <xs:element name="telephone" type="tns:Telephone"/>
          </xs:choice>
        </xs:sequence>
        <xs:attribute name="version" type="xs:int" use="required"/>
      </xs:complexType>
      <xs:complexType name="NoeudDate">
        <xs:complexContent>
          <xs:extension base="tns:Noeud">
            <xs:sequence><xs:element name="date" type="xs:date"/></xs:sequence>
          </xs:extension>
        </xs:complexContent>
      </xs:complexType>
      <xs:simpleType name="Telephone">
        <xs:restriction base="xs:string">
          <xs:pattern value="[0-9]{10}"/>
          <xs:maxLength value="10"/>
        </xs:restriction>
      </xs:simpleType>
      <xs:simpleType name="Codes"><xs:list itemType="tns:Telephone"/></xs:simpleType>
      <xs:element name="Racine" type="tns:Noeud"/>
    </xs:schema>
  </types>
</definitions>
"""


def _contract(*schemas: OperationSchema) -> Contract:
    return Contract(
        "CTR-SOAP-TEST", "Contrat SOAP de test", "wsdl",
        versions=(ContractVersion("1.0", file="versions/1.0.wsdl"),),
        schemas=schemas, domain="tests",
    )  # fmt: skip


def _body(text: str, contract: Contract | None = None) -> str:
    content = wsdl_render(text.encode(), "v.wsdl", contract or _contract(), "1.0")
    return content.title + content.body


# --- Critère 1 : services, opérations, types ; chaque nom de type mène à sa description ------


def test_services_operations_et_types() -> None:
    view = wsdl_view(read_wsdl(WSDL_10.encode()))
    assert view["name"] == "ServiceElements"
    (service,) = view["services"]
    assert service["description"] == "Le service des éléments de test."
    assert service["ports"] == [
        {"name": "ElementsPortSoap", "address": "https://soap.exemple.test/elements",
         "protocol": "SOAP 1.1", "style": "document"},
    ]  # fmt: skip
    (interface,) = view["interfaces"]
    lire, creer = interface["operations"]
    assert (lire["name"], lire["label"], creer["name"]) == (
        "LireElement",
        "LireElement",
        "CreerElement",
    )
    assert lire["description"] == "Lit un élément par son identifiant."
    assert lire["action"] == "urn:exemple:LireElement" and creer["action"] == ""
    assert lire["input"] is not None and lire["output"] is not None
    (request,) = lire["input"]["parts"]
    assert request["type"]["name"] == "LireElementRequete"
    assert request["type"]["anchor"] == "wsdl-element-LireElementRequete"
    assert request["structure"] is not None
    assert [(f["name"], f["required"]) for f in request["structure"]["fields"]] == [
        ("identifiant", True)
    ]
    (answer,) = lire["output"]["parts"]
    assert answer["structure"] is not None
    (element,) = answer["structure"]["fields"]
    assert element["type"] == {
        "before": "", "name": "Element", "after": "", "anchor": "wsdl-type-Element",
        "undescribed": False,
    }  # fmt: skip
    (fault,) = lire["faults"]
    assert fault["name"] == "ErreurElement" and fault["parts"][0]["name"] == "detail"
    # Un élément d'un type nommé, sous l'opération : son type et les champs de ce type.
    (created,) = creer["output"]["parts"] if creer["output"] else []
    assert created["structure"] is not None
    assert created["structure"]["base"] is not None
    assert created["structure"]["base"]["name"] == "Element"
    assert [f["name"] for f in created["structure"]["fields"]] == [
        "identifiant",
        "libelle",
        "statut",
    ]

    types = {(t["kind"], t["name"]): t for t in view["types"]}
    assert [k for k in types if k[0] != "element"] == [
        ("complex", "Element"),
        ("simple", "StatutElement"),
    ]
    element_type = types[("complex", "Element")]
    assert element_type["description"] == "Un élément de test."
    fields = {f["name"]: f for f in element_type["fields"]}
    assert (fields["identifiant"]["required"], fields["libelle"]["required"]) == (True, False)
    assert fields["identifiant"]["description"] == "Identifiant de l'élément."
    assert fields["statut"]["type"]["anchor"] == "wsdl-type-StatutElement"
    statut = types[("simple", "StatutElement")]
    assert statut["restriction"] is not None
    assert statut["restriction"]["values"] == ["ACTIF", "INACTIF"]
    assert statut["base"] is not None and statut["base"]["name"] == "string"
    # Dans les éléments : l'élément d'un type nommé ne répète pas les champs du type.
    reponse = types[("element", "CreerElementReponse")]
    assert reponse["derivation"] == "type" and reponse["fields"] == []
    assert view["imports"] == []


def test_mise_en_pages() -> None:
    html = _body(WSDL_10)
    assert "Ce contrat propose 2 opérations." in html
    assert "https://soap.exemple.test/elements" in html and "SOAP 1.1" in html
    assert "Interface ElementsPort" in html
    assert '<span class="verb verb-soap">Opération</span>' in html
    for shown in ("Ce que tu envoies", "Ce que tu reçois", "Les erreurs possibles",
                  "Action SOAP :", "urn:exemple:LireElement", "Valeurs permises :",
                  "Types complexes — des structures avec des champs"):  # fmt: skip
        assert shown in html, shown
    assert '<a href="#wsdl-type-Element">Element</a>' in html
    assert '<article class="object" id="wsdl-type-Element">' in html
    assert '<article class="object" id="wsdl-element-LireElementRequete">' in html
    # L'adresse est du texte, pas un lien qui sortirait de la page.
    assert 'href="https://soap.exemple.test' not in html
    assert "Les fichiers importés" not in html


def test_operation_sans_reponse() -> None:
    view = wsdl_view(read_wsdl(WSDL_11.encode()))
    supprimer = view["interfaces"][0]["operations"][2]
    assert supprimer["name"] == "SupprimerElement" and supprimer["output"] is None
    assert supprimer["input"] is not None
    (part,) = supprimer["input"]["parts"]
    assert (part["name"], part["type"]["name"], part["type"]["anchor"]) == (
        "identifiant",
        "string",
        "",
    )
    html = _body(WSDL_11)
    assert "Ce contrat propose 3 opérations." in html
    assert "On envoie un message, le service ne répond pas." in html


def test_schemas_complementaires_sous_leur_operation() -> None:
    schemas = (
        OperationSchema("evenement", "Evenement", "CreerElement", "json-schema",
                        recognition="le champ type vaut EVENEMENT",
                        versions=(SchemaVersion("1.0", "schemas/evenement/1.0.json"),)),
        OperationSchema("journal", "Journal", "OperationAbsente", "avro"),
    )  # fmt: skip
    html = _body(WSDL_10, _contract(*schemas))
    assert html.index("CreerElement") < html.index("Evenement") < html.index("Les types du contrat")
    assert "le champ type vaut EVENEMENT" in html and "Journal" not in html


# --- Critères 3 et 4 : répété, anonyme, récursif ; imports et types non décrits ---------------


def test_types_riches() -> None:
    view = wsdl_view(read_wsdl(WSDL_RICHE.encode()))
    types = {(t["kind"], t["name"]): t for t in view["types"]}
    noeud = types[("complex", "Noeud")]
    fields = {f["name"]: f for f in noeud["fields"]}
    assert fields["enfants"]["repeated"] and not fields["enfants"]["required"]
    assert fields["enfants"]["type"]["anchor"] == "wsdl-type-Noeud"  # se cite : un lien
    adresse = fields["adresse"]
    assert adresse["type"]["name"] == "" and [f["name"] for f in adresse["fields"]] == [
        "rue",
        "pays",
    ]
    pays = adresse["fields"][1]
    assert pays["type"] == {
        "before": "", "name": "Inconnu", "after": "", "anchor": "", "undescribed": True,
    }  # fmt: skip
    assert fields["courriel"]["choice"] and fields["telephone"]["choice"]
    assert not fields["courriel"]["required"]
    assert fields["version"]["attribute"] and fields["version"]["required"]
    derived = types[("complex", "NoeudDate")]
    assert derived["derivation"] == "extension" and derived["base"] is not None
    assert derived["base"]["anchor"] == "wsdl-type-Noeud"
    assert [f["name"] for f in derived["fields"]] == ["date"]
    telephone = types[("simple", "Telephone")]
    assert telephone["restriction"] is not None
    assert telephone["restriction"]["facets"] == [
        {"facet": "maxLength", "value": "10"}, {"facet": "pattern", "value": "[0-9]{10}"},
    ]  # fmt: skip
    codes = types[("simple", "Codes")]
    assert codes["restriction"] is not None and codes["restriction"]["item"] is not None
    assert codes["restriction"]["item"]["anchor"] == "wsdl-type-Telephone"
    # L'import de l'espace de noms du schéma lui-même n'est pas une lacune.
    assert view["imports"] == ["types-communs.xsd", "https://exemple.test/commun.wsdl"]

    html = _body(WSDL_RICHE)
    for shown in ("adresse.rue", "adresse.pays", "répété", "au choix", "attribut",
                  "Reprend tout ce que contient :", "Motif :", "Longueur maximale :",
                  "Liste de :", "Les fichiers importés", "types-communs.xsd",
                  "https://exemple.test/commun.wsdl"):  # fmt: skip
        assert shown in html, shown
    assert '<span class="mono">Inconnu</span> <span class="pill">non décrit</span>' in html
    assert html.count('id="wsdl-type-Noeud"') == 1
    assert 'href="https://exemple.test' not in html and 'href="types-communs' not in html


def test_vue_partagee_avec_la_fiche() -> None:
    """Les tests de la fiche (`frontend/src/contrats/WsdlReadable.test.tsx`) lisent la vue
    telle que le serveur la rend : `wsdlReadable.cases.json` doit rester à jour."""
    shared = Path(__file__).resolve().parents[2] / "frontend/src/contrats/wsdlReadable.cases.json"
    cases = json.loads(shared.read_text(encoding="utf-8"))
    assert cases == {
        "soap_1_0": wsdl_view(read_wsdl(WSDL_10.encode())),
        "riche": wsdl_view(read_wsdl(WSDL_RICHE.encode())),
    }


# --- Critère 5 : la documentation est du texte -----------------------------------------------


def test_documentation_sans_html_ni_image() -> None:
    html = _body(WSDL_10)
    assert "Les éléments de test. &lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script" not in html and "<img" not in html and "logo.png" not in html


# --- Critère 7 : un fichier illisible ---------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "detail"),
    [
        ("<wsdl:definitions", "1.0 · "),
        # Un WSDL 2.0 se lit (ticket 9ea15661) : seul un WSDL 2.0 mal formé est illisible.
        ('<description xmlns="http://www.w3.org/ns/wsdl">', "1.0 · "),
        ("<autre/>", "1.0 · racine definitions (WSDL 1.1) ou description (WSDL 2.0) attendue"),
    ],
)
def test_fichier_illisible(text: str, detail: str) -> None:
    with pytest.raises(ContractError) as raised:
        wsdl_render(text.encode(), "v.wsdl", _contract(), "1.0")
    assert raised.value.code == "contract_version_content_unreadable"
    assert raised.value.detail.startswith(detail)


def test_contrat_sans_operation() -> None:
    text = WSDL_RICHE
    view = wsdl_view(read_wsdl(text.encode()))
    assert (
        lead_sentence(view)
        == "Ce contrat ne décrit aucune opération : il ne contient que des types."
    )
    html = _body(text)
    assert "Les opérations" not in html and "Le fichier ne donne aucun service." in html


# --- Critère 6 : 100 opérations et 400 types --------------------------------------------------

# Décision de Gael (9 décembre 2026) : un très gros contrat peut dépasser 10 secondes à sa
# première production, c'est accepté ; la répétition sera traitée par le ticket « PDF d'un
# contrat : garder chaque PDF produit tant que son contenu ne change pas » (8fd811ef). La
# limite protège d'un rendu qui deviendrait beaucoup plus lent ; le temps mesuré est noté
# dans la revue du ticket.
_LIMIT_S = 30


def _big() -> str:
    types = [
        f'<xs:complexType name="Type{n:03d}">'
        f"<xs:annotation><xs:documentation>Type numéro {n}.</xs:documentation></xs:annotation>"
        "<xs:sequence>"
        '<xs:element name="identifiant" type="xs:string"/>'
        '<xs:element name="libelle" type="xs:string" minOccurs="0"/>'
        f'<xs:element name="suivant" type="tns:Type{(n + 1) % 300:03d}" minOccurs="0"/>'
        f'<xs:element name="liste" type="tns:Type{(n + 7) % 300:03d}" maxOccurs="unbounded"/>'
        "</xs:sequence></xs:complexType>"
        for n in range(300)
    ]
    types += [
        f'<xs:simpleType name="Etat{n:02d}"><xs:restriction base="xs:string">'
        '<xs:enumeration value="A"/><xs:enumeration value="B"/></xs:restriction></xs:simpleType>'
        for n in range(50)
    ]
    types += [
        f'<xs:element name="Message{n:03d}"><xs:complexType><xs:sequence>'
        f'<xs:element name="objet" type="tns:Type{n * 3:03d}"/>'
        f'<xs:element name="etat" type="tns:Etat{n % 50:02d}"/>'
        "</xs:sequence></xs:complexType></xs:element>"
        for n in range(50)
    ]
    messages = "".join(
        f'<message name="M{n:03d}"><part name="p" element="tns:Message{n % 50:03d}"/></message>'
        for n in range(100)
    )
    operations = "".join(
        f'<operation name="Operation{n:03d}"><input message="tns:M{n:03d}"/>'
        f'<output message="tns:M{(n + 1) % 100:03d}"/></operation>'
        for n in range(100)
    )
    return (
        '<?xml version="1.0"?><definitions name="Gros" targetNamespace="urn:exemple:gros" '
        'xmlns="http://schemas.xmlsoap.org/wsdl/" xmlns:xs="http://www.w3.org/2001/XMLSchema" '
        'xmlns:tns="urn:exemple:gros"><types><xs:schema targetNamespace="urn:exemple:gros">'
        f"{''.join(types)}</xs:schema></types>{messages}"
        f'<portType name="GrosPort">{operations}</portType></definitions>'
    )


def test_cent_operations_quatre_cents_types() -> None:
    contract = _contract()
    started = time.monotonic()
    content = wsdl_render(_big().encode(), "v.wsdl", contract, "1.0")
    pdf = render_pdf(PdfSource(contract, contract.versions[0], content))
    elapsed = time.monotonic() - started
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages)
    assert "Ce contrat propose 100 opérations." in text
    assert "Type numéro 299." in text and "Message049" in text and "Operation099" in text
    assert elapsed < _LIMIT_S, f"{elapsed:.1f} s"
    view = wsdl_view(read_wsdl(_big().encode()))
    assert len(view["types"]) == 400
    # La page publique : ses tableaux défilent dans leur largeur, la page ne déborde pas.
    page = public_page_html(PublicPage(PdfSource(contract, contract.versions[0], content),
                                       "", contract.versions, "/public/contrats/x"))  # fmt: skip
    assert page.count('<div class="scroll"><table') >= 350
    assert wsdl_content(view, contract).body == content.body
