"""WSDL : les groupes réutilisables `xs:group` et `xs:attributeGroup` sont dépliés (ticket
docflow dd80c797, epic « Diffuser un contrat d'API — page publique et PDF »).

Deux lecteurs lisent les champs d'un type complexe : la lecture facile (fiche, page publique,
PDF, `contrats/pdf/wsdl.py`) et la conversion vers JSON Schema (schémas raw de la collecte,
`parsers/wsdl.py`). Les deux déplient les groupes à l'endroit où ils sont cités, avec les
mêmes règles d'occurrence, et donnent les mêmes champs.

Exemple abstrait et inventé : « Contrat SOAP de test » (`CTR-SOAP-TEST`), groupes
`ChampsCommuns` et `AttributsSuivi`, types `Element` et `Variante`."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from ossie_studio.contrats.format import Contract, ContractVersion
from ossie_studio.contrats.pdf import PdfSource, render_pdf
from ossie_studio.contrats.pdf.wsdl import wsdl_render, wsdl_view
from ossie_studio.contrats.public_page import PublicPage, public_page_html
from ossie_studio.models import GitSpace
from ossie_studio.parsers import wsdl
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.sources.collect import SourceCollector
from tests.test_collect_service import _base_branch, _make_bare_with, _raw, setup

__all__ = ["setup"]  # fixture importée : pytest la trouve dans ce module

WSDL_GROUPES = """<?xml version="1.0" encoding="UTF-8"?>
<wsdl:definitions name="ServiceElements" targetNamespace="urn:exemple:elements"
    xmlns:wsdl="http://schemas.xmlsoap.org/wsdl/"
    xmlns:soap="http://schemas.xmlsoap.org/wsdl/soap/"
    xmlns:xs="http://www.w3.org/2001/XMLSchema"
    xmlns:tns="urn:exemple:elements">
  <wsdl:types>
    <xs:schema targetNamespace="urn:exemple:elements" elementFormDefault="qualified">
      <xs:group name="ChampsCommuns">
        <xs:sequence>
          <xs:element name="identifiant" type="xs:string"/>
          <xs:element name="libelle" type="xs:string" minOccurs="0"/>
        </xs:sequence>
      </xs:group>
      <xs:attributeGroup name="AttributsSuivi">
        <xs:attribute name="creePar" type="xs:string" use="required"/>
        <xs:attribute name="version" type="xs:int"/>
      </xs:attributeGroup>
      <xs:attributeGroup name="AttributsComplets">
        <xs:attributeGroup ref="tns:AttributsSuivi"/>
        <xs:attribute name="horodatage" type="xs:dateTime" use="required"/>
      </xs:attributeGroup>
      <xs:group name="ChoixContact">
        <xs:choice>
          <xs:element name="courriel" type="xs:string"/>
          <xs:element name="telephone" type="xs:string"/>
        </xs:choice>
      </xs:group>
      <xs:complexType name="Element">
        <xs:sequence>
          <xs:group ref="tns:ChampsCommuns"/>
          <xs:element name="statut" type="xs:string"/>
        </xs:sequence>
        <xs:attributeGroup ref="tns:AttributsSuivi"/>
      </xs:complexType>
      <xs:complexType name="Variante">
        <xs:choice>
          <xs:group ref="tns:ChampsCommuns"/>
          <xs:element name="code" type="xs:string"/>
        </xs:choice>
      </xs:complexType>
      <xs:complexType name="Liste">
        <xs:sequence>
          <xs:group ref="tns:ChampsCommuns" minOccurs="0" maxOccurs="unbounded"/>
        </xs:sequence>
      </xs:complexType>
      <xs:complexType name="Contact">
        <xs:sequence>
          <xs:element name="nom" type="xs:string"/>
          <xs:group ref="tns:ChoixContact"/>
        </xs:sequence>
        <xs:attributeGroup ref="tns:AttributsComplets"/>
      </xs:complexType>
      <xs:complexType name="ElementDate">
        <xs:complexContent>
          <xs:extension base="tns:Element">
            <xs:sequence><xs:group ref="tns:ChoixContact"/></xs:sequence>
            <xs:attributeGroup ref="tns:AttributsComplets"/>
          </xs:extension>
        </xs:complexContent>
      </xs:complexType>
      <xs:complexType name="Lacune">
        <xs:sequence>
          <xs:element name="nom" type="xs:string"/>
          <xs:group ref="tns:GroupeAbsent"/>
        </xs:sequence>
        <xs:attributeGroup ref="tns:AttributsAbsents"/>
      </xs:complexType>
      <xs:group name="GroupeA">
        <xs:sequence>
          <xs:element name="a" type="xs:string"/>
          <xs:group ref="tns:GroupeB"/>
        </xs:sequence>
      </xs:group>
      <xs:group name="GroupeB">
        <xs:sequence>
          <xs:element name="b" type="xs:string"/>
          <xs:group ref="tns:GroupeA"/>
        </xs:sequence>
      </xs:group>
      <xs:attributeGroup name="AttributsA">
        <xs:attribute name="x" type="xs:string"/>
        <xs:attributeGroup ref="tns:AttributsB"/>
      </xs:attributeGroup>
      <xs:attributeGroup name="AttributsB">
        <xs:attribute name="y" type="xs:string"/>
        <xs:attributeGroup ref="tns:AttributsA"/>
      </xs:attributeGroup>
      <xs:complexType name="Boucle">
        <xs:sequence><xs:group ref="tns:GroupeA"/></xs:sequence>
        <xs:attributeGroup ref="tns:AttributsA"/>
      </xs:complexType>
      <xs:element name="LireElementReponse">
        <xs:complexType>
          <xs:sequence><xs:group ref="tns:ChampsCommuns"/></xs:sequence>
          <xs:attributeGroup ref="tns:AttributsSuivi"/>
        </xs:complexType>
      </xs:element>
    </xs:schema>
  </wsdl:types>
  <wsdl:message name="LireElementSortie">
    <wsdl:part name="parameters" element="tns:LireElementReponse"/></wsdl:message>
  <wsdl:portType name="ElementsPort">
    <wsdl:operation name="LireElement">
      <wsdl:output message="tns:LireElementSortie"/>
    </wsdl:operation>
  </wsdl:portType>
  <wsdl:service name="ServiceElements">
    <wsdl:port name="ElementsPortSoap" binding="tns:ElementsBinding">
      <soap:address location="https://soap.exemple.test/elements"/>
    </wsdl:port>
  </wsdl:service>
</wsdl:definitions>
"""

PATH = "soap/elements.wsdl"
PREFIX = "soap-elements-wsdl"


def _contract() -> Contract:
    return Contract(
        "CTR-SOAP-TEST", "Contrat SOAP de test", "wsdl",
        versions=(ContractVersion("1.0", file="versions/1.0.wsdl"),), domain="tests",
    )  # fmt: skip


def _types() -> dict[str, Any]:
    view = wsdl_view(wsdl.read_wsdl(WSDL_GROUPES.encode()))
    return {(t["kind"], t["name"]): t for t in view["types"]}


def _fields(name: str) -> list[tuple[str, bool, bool, bool, bool]]:
    """(nom, obligatoire, répété, au choix, attribut) des champs du type complexe `name`."""
    return [
        (f["name"], f["required"], f["repeated"], f["choice"], f["attribute"])
        for f in _types()[("complex", name)]["fields"]
    ]


def _schemas() -> dict[str, Any]:
    objects, _notes = wsdl.contract_schemas(PATH, WSDL_GROUPES.encode())
    return {o.key: load_schema(o.schema) for o in objects}


def _props(schema: dict[str, Any]) -> set[str]:
    """Les propriétés d'un schéma raw. Un schéma raw est écrit clés triées
    (`dump_schema`) : l'ordre du fichier vaut pour la lecture facile, pas ici."""
    return set(schema["properties"])


def _own(schema: dict[str, Any]) -> dict[str, Any]:
    """La partie objet d'un schéma (seule, ou le dernier membre de son `allOf`)."""
    return schema["allOf"][-1] if "allOf" in schema else schema


# --- Critère 1 : la lecture facile d'Element -------------------------------------------------


def test_lecture_facile_element_deplie_groupe_et_groupe_d_attributs() -> None:
    assert _fields("Element") == [
        ("identifiant", True, False, False, False),
        ("libelle", False, False, False, False),
        ("statut", True, False, False, False),
        ("creePar", True, False, False, True),
        ("version", False, False, False, True),
    ]
    element = {f["name"]: f for f in _types()[("complex", "Element")]["fields"]}
    assert element["identifiant"]["type"]["name"] == "string"


def test_groupe_d_attributs_qui_en_cite_un_autre() -> None:
    assert _fields("Contact") == [
        ("nom", True, False, False, False),
        ("courriel", False, False, True, False),
        ("telephone", False, False, True, False),
        ("creePar", True, False, False, True),
        ("version", False, False, False, True),
        ("horodatage", True, False, False, True),
    ]


def test_groupes_cites_dans_une_extension() -> None:
    derived = _types()[("complex", "ElementDate")]
    assert derived["derivation"] == "extension" and derived["base"] is not None
    assert [f["name"] for f in derived["fields"]] == [
        "courriel", "telephone", "creePar", "version", "horodatage",
    ]  # fmt: skip


# --- Critère 3 : un groupe cité dans un choix ------------------------------------------------


def test_lecture_facile_groupe_dans_un_choix() -> None:
    assert _fields("Variante") == [
        ("identifiant", False, False, True, False),
        ("libelle", False, False, True, False),
        ("code", False, False, True, False),
    ]


# --- Critère 4 : minOccurs et maxOccurs portés par la référence ------------------------------


def test_lecture_facile_occurrences_de_la_reference() -> None:
    assert _fields("Liste") == [
        ("identifiant", False, True, False, False),
        ("libelle", False, True, False, False),
    ]


# --- Critère 5 : un groupe absent du fichier -------------------------------------------------


def test_lecture_facile_groupe_absent_signale() -> None:
    lacune = _types()[("complex", "Lacune")]
    nom, groupe, attributs = lacune["fields"]
    assert nom["name"] == "nom" and "group" not in nom
    assert (groupe["name"], groupe["group"], groupe["attribute"]) == ("GroupeAbsent", True, False)
    assert groupe["type"] == {
        "before": "", "name": "GroupeAbsent", "after": "", "anchor": "", "undescribed": True,
    }  # fmt: skip
    assert (attributs["name"], attributs["group"], attributs["attribute"]) == (
        "AttributsAbsents",
        True,
        True,
    )
    html = _body()
    assert "champs du groupe" in html
    assert '<span class="mono">GroupeAbsent</span> <span class="pill">non décrit</span>' in html


# --- Critère 6 : un groupe qui se cite lui-même ne fait pas boucler --------------------------


def test_lecture_facile_groupes_recursifs() -> None:
    assert _fields("Boucle") == [
        ("a", True, False, False, False),
        ("b", True, False, False, False),
        ("x", False, False, False, True),
        ("y", False, False, False, True),
    ]


# --- Sous une opération : le message montre les champs des groupes ---------------------------


def test_message_d_une_operation() -> None:
    view = wsdl_view(wsdl.read_wsdl(WSDL_GROUPES.encode()))
    (lire,) = view["interfaces"][0]["operations"]
    assert lire["output"] is not None
    (part,) = lire["output"]["parts"]
    assert part["structure"] is not None
    assert [f["name"] for f in part["structure"]["fields"]] == [
        "identifiant", "libelle", "creePar", "version",
    ]  # fmt: skip


# --- Critère 2 : le schéma raw a les mêmes champs --------------------------------------------


def test_schema_raw_element() -> None:
    schemas = _schemas()
    element = schemas[f"{PREFIX}-element"]
    assert _props(element) == {"identifiant", "libelle", "statut", "creePar", "version"}
    assert element["required"] == ["identifiant", "statut", "creePar"]
    props = element["properties"]
    assert props["identifiant"] == {"type": "string"}
    assert props["creePar"] == {"type": "string", "x-xml-attribute": True}
    assert props["version"] == {"type": "integer", "x-xml-attribute": True}
    contact = schemas[f"{PREFIX}-contact"]
    assert _props(contact) == {"nom", "courriel", "telephone", "creePar", "version", "horodatage"}
    assert contact["required"] == ["nom", "creePar", "horodatage"]
    derived = schemas[f"{PREFIX}-elementdate"]
    assert derived["allOf"][0] == {"$ref": f"{PREFIX}-element.schema.yaml"}
    assert _props(_own(derived)) == {"courriel", "telephone", "creePar", "version", "horodatage"}
    reponse = schemas[f"{PREFIX}-lireelementreponse"]
    assert _props(reponse) == {"identifiant", "libelle", "creePar", "version"}
    assert reponse["required"] == ["identifiant", "creePar"]


def test_lecture_facile_et_schema_raw_donnent_les_memes_champs() -> None:
    schemas = _schemas()
    for name in ("Element", "Variante", "Liste", "Contact", "Boucle"):
        schema = _own(schemas[f"{PREFIX}-{name.lower()}"])
        fields = _fields(name)
        assert {f[0] for f in fields} == _props(schema), name
        assert [f[0] for f in fields if f[1]] == schema.get("required", []), name
        repeated = {n for n, p in schema["properties"].items() if p.get("type") == "array"}
        assert {f[0] for f in fields if f[2]} == repeated, name
        attributes = {n for n, p in schema["properties"].items() if p.get("x-xml-attribute")}
        assert {f[0] for f in fields if f[4]} == attributes, name


def test_un_groupe_n_a_pas_de_schema_raw() -> None:
    assert set(_schemas()) == {
        f"{PREFIX}-{name}"
        for name in ("element", "variante", "liste", "contact", "elementdate", "lacune",
                     "boucle", "lireelementreponse")
    }  # fmt: skip


def test_schema_raw_groupe_dans_un_choix_et_occurrences() -> None:
    schemas = _schemas()
    variante = schemas[f"{PREFIX}-variante"]
    assert _props(variante) == {"identifiant", "libelle", "code"}
    assert "required" not in variante
    liste = schemas[f"{PREFIX}-liste"]
    assert liste["properties"] == {
        "identifiant": {"type": "array", "items": {"type": "string"}},
        "libelle": {"type": "array", "items": {"type": "string"}},
    }
    assert "required" not in liste


def test_schema_raw_groupe_absent_et_note_de_collecte() -> None:
    objects, notes = wsdl.contract_schemas(PATH, WSDL_GROUPES.encode())
    lacune = {o.key: load_schema(o.schema) for o in objects}[f"{PREFIX}-lacune"]
    assert lacune["allOf"][:2] == [
        {"x-unresolved-type": "tns:GroupeAbsent"},
        {"x-unresolved-type": "tns:AttributsAbsents"},
    ]
    assert _own(lacune)["properties"] == {"nom": {"type": "string"}}
    assert _own(lacune)["required"] == ["nom"]
    assert [(n.cause, n.detail) for n in notes] == [
        ("unresolved_type", "tns:AttributsAbsents"),
        ("unresolved_type", "tns:GroupeAbsent"),
    ]


def test_schema_raw_groupes_recursifs() -> None:
    boucle = _schemas()[f"{PREFIX}-boucle"]
    assert _props(boucle) == {"a", "b", "x", "y"}
    assert boucle["required"] == ["a", "b"]


# --- Critère 8 (et 6) : la page publique et le PDF montrent les champs des groupes -----------


def _body() -> str:
    content = wsdl_render(WSDL_GROUPES.encode(), "v.wsdl", _contract(), "1.0")
    return content.title + content.body


def test_page_publique_et_pdf() -> None:
    contract = _contract()
    content = wsdl_render(WSDL_GROUPES.encode(), "v.wsdl", contract, "1.0")
    source = PdfSource(contract, contract.versions[0], content)
    page = public_page_html(PublicPage(source, "", contract.versions, "/public/contrats/x"))
    pdf = render_pdf(source)
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)
    for shown in ("identifiant", "libelle", "creePar", "horodatage", "telephone", "GroupeAbsent"):
        assert shown in page, shown
        assert shown in text, shown
    assert "champs du groupe" in page and "champs du groupe" in text


# --- La fiche lit la même vue (`frontend/src/contrats/wsdlGroups.cases.json`) ----------------


def test_vue_partagee_avec_la_fiche() -> None:
    shared = Path(__file__).resolve().parents[2] / "frontend/src/contrats/wsdlGroups.cases.json"
    cases = json.loads(shared.read_text(encoding="utf-8"))
    assert cases == {"groupes": wsdl_view(wsdl.read_wsdl(WSDL_GROUPES.encode()))}


# --- Critères 2, 5 et 6 : la collecte d'une source Git ---------------------------------------


async def test_collecte_groupes_dans_les_schemas_raw_et_le_compte_rendu(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", {PATH: WSDL_GROUPES})
    report = await collector.collect(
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
        parsers=["wsdl"],
    )
    assert report.errors == []
    raw = _raw(tmp_path, space)
    element = load_schema((raw / f"{PREFIX}-element.schema.yaml").read_text("utf-8"))
    assert _props(element) == {"identifiant", "libelle", "statut", "creePar", "version"}
    assert element["required"] == ["identifiant", "statut", "creePar"]
    assert not any("groupe" in p.name for p in raw.glob("*.schema.yaml"))
    assert {(n.source, n.cause, n.detail) for n in report.notes} == {
        (PATH, "unresolved_type", "tns:GroupeAbsent"),
        (PATH, "unresolved_type", "tns:AttributsAbsents"),
    }
