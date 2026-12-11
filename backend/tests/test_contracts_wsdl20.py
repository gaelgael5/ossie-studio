"""WSDL 2.0 : un contrat WSDL 2.0 se lit partout où un WSDL 1.1 se lit (ticket docflow
9ea15661, epic « Diffuser un contrat d'API — page publique et PDF »).

Le lecteur WSDL 2.0 remplit le même modèle `Wsdl` que le lecteur 1.1 : collecte et schémas
raw (opérations en `x-used-by`), « Rechercher les contrats », dépôt d'une version,
opérations du contrat, lecture facile de la fiche, page publique et PDF.

Exemple abstrait et inventé : le « Contrat SOAP de test » (`CTR-SOAP-TEST`) réécrit en
WSDL 2.0 : interface `InterfaceElements` (`LireElement`, `CreerElement`, `NotifierElement`),
service `ServiceElements` à `https://soap.exemple.test/elements` en SOAP 1.2."""

from __future__ import annotations

import io
import json
from html import unescape
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pypdf import PdfReader

from ossie_studio.contrats.format import Contract, ContractVersion, detect_format
from ossie_studio.contrats.operations import file_operations
from ossie_studio.contrats.pdf import PdfSource, render_pdf
from ossie_studio.contrats.pdf.wsdl import wsdl_render, wsdl_view
from ossie_studio.contrats.public_page import PublicPage, public_page_html
from ossie_studio.models import GitSpace
from ossie_studio.parsers import wsdl
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.sources.collect import SourceCollector
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_collect_service import _base_branch, _make_bare_with, _raw, setup

__all__ = ["setup"]  # fixture importée : pytest la trouve dans ce module

_HEAD = """<?xml version="1.0" encoding="UTF-8"?>
<description xmlns="http://www.w3.org/ns/wsdl"
    targetNamespace="urn:exemple:elements"
    xmlns:tns="urn:exemple:elements"
    xmlns:xs="http://www.w3.org/2001/XMLSchema"
    xmlns:wsoap="http://www.w3.org/ns/wsdl/soap">
  <documentation>Les éléments de test, en WSDL 2.0.</documentation>
  <types>
    <xs:schema targetNamespace="urn:exemple:elements" elementFormDefault="qualified">
      <xs:complexType name="Element">
        <xs:annotation><xs:documentation>Un élément de test.</xs:documentation></xs:annotation>
        <xs:sequence>
          <xs:element name="identifiant" type="xs:string"/>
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
      <xs:element name="NotifierElementMessage">
        <xs:complexType><xs:sequence>
          <xs:element name="identifiant" type="xs:string"/>
          <xs:element name="statut" type="tns:StatutElement"/>
        </xs:sequence></xs:complexType>
      </xs:element>
    </xs:schema>
  </types>
  <interface name="InterfaceElements">
    <documentation>Les opérations sur les éléments.</documentation>
    <fault name="ErreurElement" element="tns:ErreurElement"/>
    <operation name="LireElement" pattern="http://www.w3.org/ns/wsdl/in-out">
      <documentation>Lit un élément par son identifiant.</documentation>
      <input messageLabel="In" element="tns:LireElementRequete"/>
      <output messageLabel="Out" element="tns:LireElementReponse"/>
      <outfault ref="tns:ErreurElement" messageLabel="Out"/>
    </operation>
    <operation name="CreerElement" pattern="http://www.w3.org/ns/wsdl/in-out">
      <input messageLabel="In" element="tns:CreerElementRequete"/>
      <output messageLabel="Out" element="tns:CreerElementReponse"/>
    </operation>
    <operation name="NotifierElement" pattern="http://www.w3.org/ns/wsdl/in-only">
      <input messageLabel="In" element="tns:NotifierElementMessage"/>
    </operation>
"""
_TAIL = """  </interface>
  <binding name="ElementsBinding" interface="tns:InterfaceElements"
      type="http://www.w3.org/ns/wsdl/soap" wsoap:version="1.2"
      wsoap:protocol="http://www.w3.org/2003/05/soap/bindings/HTTP/">
    <fault ref="tns:ErreurElement"/>
    <operation ref="tns:LireElement" wsoap:action="urn:exemple:LireElement"/>
  </binding>
  <service name="ServiceElements" interface="tns:InterfaceElements">
    <documentation>Le service des éléments de test.</documentation>
    <endpoint name="ElementsEndpoint" binding="tns:ElementsBinding"
        address="https://soap.exemple.test/elements"/>
  </service>
</description>
"""

WSDL20 = _HEAD + _TAIL

# Critère 6 : contenus spéciaux `#any`, `#none`, `#other` ; une faute citée mais absente.
WSDL20_SPECIAL = (
    _HEAD
    + """    <operation name="Sonder" pattern="http://www.w3.org/ns/wsdl/in-out">
      <input messageLabel="In" element="#any"/>
      <output messageLabel="Out" element="#none"/>
      <infault ref="tns:FauteAbsente" messageLabel="In"/>
    </operation>
    <operation name="Deposer" pattern="http://www.w3.org/ns/wsdl/robust-in-only">
      <input messageLabel="In" element="#other"/>
    </operation>
"""
    + _TAIL
)

# Critère 5 : une interface qui en étend une autre ; deux interfaces qui s'étendent l'une
# l'autre.
WSDL20_EXTENDS = """<?xml version="1.0"?>
<description xmlns="http://www.w3.org/ns/wsdl" targetNamespace="urn:exemple:heritage"
    xmlns:tns="urn:exemple:heritage" xmlns:xs="http://www.w3.org/2001/XMLSchema">
  <types>
    <xs:schema targetNamespace="urn:exemple:heritage">
      <xs:element name="Demande" type="xs:string"/>
    </xs:schema>
  </types>
  <interface name="Base">
    <operation name="Lire" pattern="http://www.w3.org/ns/wsdl/in-only">
      <input element="tns:Demande"/>
    </operation>
  </interface>
  <interface name="Derivee" extends="tns:Base">
    <operation name="Ecrire" pattern="http://www.w3.org/ns/wsdl/in-only">
      <input element="tns:Demande"/>
    </operation>
  </interface>
  <interface name="Aller" extends="tns:Retour">
    <operation name="Partir">
      <input element="tns:Demande"/>
      <output element="tns:Demande"/>
    </operation>
  </interface>
  <interface name="Retour" extends="tns:Aller tns:Absente">
    <operation name="Revenir" pattern="http://www.w3.org/ns/wsdl/out-only">
      <output element="tns:Demande"/>
    </operation>
  </interface>
</description>
"""

PATH = "soap/elements-v2.wsdl"
PREFIX = "soap-elements-v2-wsdl"
KEY = "CTR-SOAP-TEST"


def _view(text: str = WSDL20) -> Any:
    return wsdl_view(wsdl.read_wsdl(text.encode()))


def _contract() -> Contract:
    return Contract(
        KEY, "Contrat SOAP de test", "wsdl",
        versions=(ContractVersion("1.0", file="versions/1.0.wsdl"),), domain="tests",
    )  # fmt: skip


def _render(text: str = WSDL20) -> tuple[str, str]:
    """La page publique et le texte du PDF de la version."""
    contract = _contract()
    content = wsdl_render(text.encode(), "v.wsdl", contract, "1.0")
    source = PdfSource(contract, contract.versions[0], content)
    page = unescape(public_page_html(PublicPage(source, "", contract.versions, "/public/x")))
    pdf = render_pdf(source)
    return page, "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)


# --- Critère 1 : la lecture facile de la version WSDL 2.0 ------------------------------------


def test_lecture_facile_wsdl20() -> None:
    view = _view()
    assert view["version"] == "2.0"
    assert view["name"] == "ServiceElements"
    assert view["description"] == "Les éléments de test, en WSDL 2.0."
    (service,) = view["services"]
    assert service["description"] == "Le service des éléments de test."
    assert service["ports"] == [
        {"name": "ElementsEndpoint", "address": "https://soap.exemple.test/elements",
         "protocol": "SOAP 1.2", "style": ""},
    ]  # fmt: skip
    (interface,) = view["interfaces"]
    assert interface["name"] == "InterfaceElements"
    assert interface["description"] == "Les opérations sur les éléments."
    lire, creer, notifier = interface["operations"]
    assert [o["name"] for o in (lire, creer, notifier)] == [
        "LireElement", "CreerElement", "NotifierElement",
    ]  # fmt: skip
    assert [o["pattern"] for o in (lire, creer, notifier)] == ["in-out", "in-out", "in-only"]
    assert lire["description"] == "Lit un élément par son identifiant."
    assert lire["action"] == "urn:exemple:LireElement" and creer["action"] == ""
    assert lire["input"] is not None and lire["output"] is not None
    (request,) = lire["input"]["parts"]
    assert request["type"]["name"] == "LireElementRequete"
    assert request["type"]["anchor"] == "wsdl-element-LireElementRequete"
    assert request["structure"] is not None
    assert [f["name"] for f in request["structure"]["fields"]] == ["identifiant"]
    (fault,) = lire["faults"]
    assert fault["name"] == "ErreurElement" and not fault["undescribed"]
    assert fault["parts"][0]["type"]["name"] == "ErreurElement"
    assert notifier["output"] is None and notifier["faults"] == []
    assert notifier["input"] is not None
    assert notifier["input"]["parts"][0]["type"]["name"] == "NotifierElementMessage"
    # Les types comme pour le 1.1.
    types = {(t["kind"], t["name"]): t for t in view["types"]}
    element = types[("complex", "Element")]
    assert [(f["name"], f["required"]) for f in element["fields"]] == [
        ("identifiant", True), ("libelle", False), ("statut", True),
    ]  # fmt: skip
    statut = types[("simple", "StatutElement")]
    assert statut["restriction"] is not None
    assert statut["restriction"]["values"] == ["ACTIF", "INACTIF"]
    assert view["imports"] == []


def test_mise_en_pages_wsdl20() -> None:
    contract = _contract()
    content = wsdl_render(WSDL20.encode(), "v.wsdl", contract, "1.0")
    html = unescape(content.title + content.body)
    for shown in ("WSDL 2.0", "Ce contrat propose 3 opérations.", "ServiceElements",
                  "https://soap.exemple.test/elements", "SOAP 1.2", "Interface InterfaceElements",
                  "Motif d'échange", "demande et réponse", "envoi sans réponse",
                  "On envoie un message, le service ne répond pas.", "Les erreurs possibles",
                  "urn:exemple:LireElement", "Valeurs permises :"):  # fmt: skip
        assert shown in html, shown
    assert '<a href="#wsdl-type-Element">Element</a>' in content.body


# --- Critère 2 : page publique et PDF, sans texte brut ni fichier d'origine ------------------


def test_page_publique_et_pdf_wsdl20() -> None:
    page, text = _render()
    for shown in ("WSDL 2.0", "ServiceElements", "https://soap.exemple.test/elements",
                  "SOAP 1.2", "LireElement", "CreerElement", "NotifierElement",
                  "envoi sans réponse", "ErreurElement", "StatutElement", "ACTIF"):  # fmt: skip
        assert shown in page, shown
        assert shown in text, shown
    for withheld in ("<description", "xs:complexType", "wsoap:", "/telecharger"):
        assert withheld not in page, withheld
        assert withheld not in text, withheld


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(
        sp,
        {
            "contrats/tests.ctr-soap-test.contrat.yaml": (
                f"cle: {KEY}\nnom: Contrat SOAP de test\nformat: wsdl\nversions:\n"
                "- version: '2.0'\n  fichier: versions/2.0.wsdl\n"
                "  mis_a_jour_le: '2026-12-09T08:30:00Z'\n"
            ),
            "contrats/tests.ctr-soap-test.2.0.version.wsdl": WSDL20,
        },
    )
    return sp


async def test_version_wsdl20_diffusable(app: FastAPI, space: ApiSpace) -> None:
    base = f"{space.base}/contrats/{KEY}"
    fiche = await space.client.get(f"{base}/versions/2.0")
    assert fiche.status_code == 200, fiche.text
    assert fiche.json()["readable_error"] is None
    assert fiche.json()["view"]["version"] == "2.0"
    detail = (await space.client.get(base)).json()
    assert detail["shareable"] is True
    shared = await space.client.post(f"{base}/diffusion")
    assert shared.status_code == 201, shared.text
    path = shared.json()["link"]["path"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as anonymous:
        page = await anonymous.get(path)
        assert page.status_code == 200
        html = unescape(page.text)
        for shown in ("Version 2.0", "ServiceElements", "SOAP 1.2", "NotifierElement",
                      "envoi sans réponse"):  # fmt: skip
            assert shown in html, shown
        assert "Cette version ne peut pas être affichée" not in html
        assert "<description" not in html
        pdf = await anonymous.get(f"{path}/pdf", params={"version": "2.0"})
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
        text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
        assert "NotifierElement" in text and "envoi sans réponse" in text


# --- Critère 3 : la collecte d'une source Git et « Rechercher les contrats » -----------------


def test_schemas_raw_wsdl20() -> None:
    objects, notes = wsdl.contract_schemas(PATH, WSDL20.encode())
    schemas = {o.key: load_schema(o.schema) for o in objects}
    assert set(schemas) == {
        f"{PREFIX}-{name}"
        for name in ("element", "lireelementrequete", "lireelementreponse", "erreurelement",
                     "creerelementrequete", "creerelementreponse", "notifierelementmessage")
    }  # fmt: skip
    element = schemas[f"{PREFIX}-element"]
    assert element["required"] == ["identifiant", "statut"]
    assert element["properties"]["statut"] == {"type": "string", "enum": ["ACTIF", "INACTIF"]}
    used = {k.removeprefix(f"{PREFIX}-"): s.get("x-used-by") for k, s in schemas.items()}
    assert used == {
        "element": None,
        "lireelementrequete": ["InterfaceElements.LireElement"],
        "lireelementreponse": ["InterfaceElements.LireElement"],
        "erreurelement": ["InterfaceElements.LireElement"],
        "creerelementrequete": ["InterfaceElements.CreerElement"],
        "creerelementreponse": ["InterfaceElements.CreerElement"],
        "notifierelementmessage": ["InterfaceElements.NotifierElement"],
    }
    assert notes == []


def test_inspection_et_format_wsdl20() -> None:
    assert wsdl.sniff_contract(PATH, WSDL20.encode()) == wsdl.CONTRACT_WSDL20
    found = wsdl.inspect_contract(PATH, WSDL20.encode())
    assert found is not None
    assert (found.status, found.format, found.title, found.error) == (
        "supported", "wsdl", "ServiceElements", "",
    )  # fmt: skip
    assert detect_format("service.wsdl", WSDL20.encode()) == "wsdl"


async def test_collecte_et_recherche_d_un_wsdl20(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, _ = _make_bare_with(tmp_path, "src", {PATH: WSDL20})
    found = await collector.find_contracts(
        space=space,
        source_slug="api",
        source_clone_url=url,
        source_branch="main",
        source_username="x",
        source_token=None,
    )
    assert [(c.path, c.format, c.status, c.title) for c in found] == [
        (PATH, "wsdl", "supported", "ServiceElements"),
    ]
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
    assert report.errors == [] and report.notes == []
    raw = _raw(tmp_path, space)
    element = load_schema((raw / f"{PREFIX}-element.schema.yaml").read_text("utf-8"))
    assert element["x-source"] == {"file": PATH, "pointer": "#/types/type/Element"}
    request = load_schema((raw / f"{PREFIX}-lireelementrequete.schema.yaml").read_text("utf-8"))
    assert request["x-used-by"] == ["InterfaceElements.LireElement"]
    # La copie intégrale du contrat, comme pour un WSDL 1.1.
    assert (raw / "contracts/soap/contrat.full.wsdl").read_text("utf-8") == WSDL20


# --- Critère 4 : dépôt d'une version WSDL 2.0, ses opérations dans la fiche -----------------


def test_operations_d_un_wsdl20() -> None:
    assert file_operations("wsdl", "c.wsdl", WSDL20.encode()) == {
        "LireElement", "CreerElement", "NotifierElement",
    }  # fmt: skip


async def test_depot_d_une_version_wsdl20(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    sp = await make_api_space(client, app, tmp_path)
    url = f"{sp.base}/contrats"
    created = await sp.client.post(
        url, json={"key": "CTR-B", "name": "B", "format": "wsdl", "domain": "ventes"}
    )
    assert created.status_code == 201, created.text
    analysis = await sp.client.post(
        f"{url}/CTR-B/versions/analyser", json={"filename": "service.wsdl", "content": WSDL20}
    )
    body = analysis.json()
    assert (body["valid"], body["detected_format"]) == (True, "wsdl"), body
    deposited = await sp.client.put(
        f"{url}/CTR-B/versions/v1", json={"filename": "service.wsdl", "content": WSDL20}
    )
    assert deposited.status_code == 200, deposited.text
    detail = (await sp.client.get(f"{url}/CTR-B")).json()
    assert set(detail["operations"]) == {"LireElement", "CreerElement", "NotifierElement"}
    shown = (await sp.client.get(f"{url}/CTR-B/versions/v1")).json()
    assert shown["readable_error"] is None and shown["view"]["version"] == "2.0"


# --- Critère 5 : interfaces qui en étendent d'autres -----------------------------------------


def test_interface_qui_en_etend_une_autre() -> None:
    view = _view(WSDL20_EXTENDS)
    interfaces = {i["name"]: i for i in view["interfaces"]}
    assert list(interfaces) == ["Base", "Derivee", "Aller", "Retour"]
    ops = {name: [(o["name"], o.get("inherited", "")) for o in i["operations"]]
           for name, i in interfaces.items()}  # fmt: skip
    assert ops == {
        "Base": [("Lire", "")],
        "Derivee": [("Ecrire", ""), ("Lire", "Base")],
        # Extension circulaire : chaque interface reçoit l'autre une fois, sans boucler ;
        # l'interface étendue absente du fichier est ignorée.
        "Aller": [("Partir", ""), ("Revenir", "Retour")],
        "Retour": [("Revenir", ""), ("Partir", "Aller")],
    }
    # Sans `pattern`, une opération WSDL 2.0 est « in-out ».
    assert interfaces["Aller"]["operations"][0]["pattern"] == "in-out"
    assert interfaces["Retour"]["operations"][0]["pattern"] == "out-only"
    # Les opérations du contrat : chacune une fois.
    assert file_operations("wsdl", "c.wsdl", WSDL20_EXTENDS.encode()) == {
        "Lire", "Ecrire", "Partir", "Revenir",
    }  # fmt: skip
    page, text = _render(WSDL20_EXTENDS)
    # Une opération héritée ne compte qu'une fois parmi les opérations du contrat.
    for shown in ("Ce contrat propose 4 opérations.", "Héritée de l'interface Base",
                  "envoi du service, sans réponse"):  # fmt: skip
        assert shown in page, shown
        assert shown in text, shown


# --- Critère 6 : `#any`, `#none`, `#other` en mots simples ------------------------------------


def test_contenus_speciaux() -> None:
    view = _view(WSDL20_SPECIAL)
    ops = {o["name"]: o for o in view["interfaces"][0]["operations"]}
    sonder, deposer = ops["Sonder"], ops["Deposer"]
    assert sonder["input"] is not None and sonder["input"]["content"] == "any"
    assert sonder["input"]["parts"] == []
    assert sonder["output"] is not None and sonder["output"]["content"] == "none"
    (fault,) = sonder["faults"]
    assert (fault["name"], fault["undescribed"]) == ("FauteAbsente", True)
    assert deposer["input"] is not None and deposer["input"]["content"] == "other"
    assert deposer["pattern"] == "robust-in-only"
    page, text = _render(WSDL20_SPECIAL)
    for shown in ("N'importe quel contenu.", "Rien.", "Un contenu décrit hors XSD.",
                  "envoi sans réponse, une erreur peut revenir"):  # fmt: skip
        assert shown in page, shown
        assert shown in text, shown
    assert "#any" not in page and "#none" not in page


# --- La fiche lit la même vue (`frontend/src/contrats/wsdl20.cases.json`) --------------------


def test_vue_partagee_avec_la_fiche() -> None:
    shared = Path(__file__).resolve().parents[2] / "frontend/src/contrats/wsdl20.cases.json"
    cases = json.loads(shared.read_text(encoding="utf-8"))
    assert cases == {
        "wsdl20": _view(),
        "speciaux": _view(WSDL20_SPECIAL),
        "heritage": _view(WSDL20_EXTENDS),
    }
