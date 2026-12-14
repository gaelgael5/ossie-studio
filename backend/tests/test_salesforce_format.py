"""Format raw commun des objets Salesforce (enabler f8d52291).

- la règle des familles ;
- pour chaque type, la forme normalisée issue de l'API et celle issue du XML
  SFDX sont **les mêmes** (une paire par type) ;
- le validateur accepte les deux exemples de la documentation et refuse un type
  sans `x-sf-type`, une famille absente ou hors liste, un record type qui cite
  une valeur de picklist inexistante ;
- les schémas restent lisibles par l'Explorateur raw et la Curation.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from ossie_studio.parsers.conventions import (
    ConventionError,
    dump_schema,
    load_schema,
    validate_schema,
)
from ossie_studio.parsers.salesforce_describe import (
    child_relationship_names,
    decode_valid_for,
    field_from_describe,
    object_from_describe,
)
from ossie_studio.parsers.salesforce_format import (
    SF_TYPES,
    SfObject,
    build_schema,
    classify_family,
    common_part,
    object_from_source,
    object_to_source,
)
from ossie_studio.parsers.salesforce_metadata import (
    METADATA_TYPES,
    MetadataError,
    field_from_metadata,
    parse_metadata_xml,
)
from tests.salesforce_samples import (
    ACCOUNT_DESCRIBE,
    ACCOUNT_EXTRAS,
    CONTACT_DESCRIBE,
    FACTURE_DESCRIBE,
    FACTURE_EXTRAS,
    api_field,
    api_value,
    sfdx_object,
    valid_for,
)

# Exemples de référence : le document « Conventions des schémas Salesforce » (docflow
# ossie-studio, Documentation, 09a64bb7-7fc3-4b71-bdad-caa86f934e2b) les reprend mot pour
# mot. La documentation vit hors du dépôt : ces fichiers en sont la copie que le code
# vérifie. Qui change le format change les deux, sinon la doc décrit un format que le
# code n'écrit plus.
EXAMPLES = (
    Path(__file__).resolve().parent / "fixtures" / "exemples_reference" / "schemas_salesforce"
)

# ── Familles ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("name", "family"),
    [
        ("Account", "standard"),
        ("Contact", "standard"),
        ("User", "standard"),
        ("Facture__c", "custom"),
        ("ns__Facture__c", "custom"),
        ("Parametre__mdt", "custom"),
        ("Commande_recue__e", "custom"),
        ("Archive__b", "custom"),
        ("Commande__x", "custom"),
        ("Article__kav", "custom"),
        ("Market_Share__c", "custom"),
        ("Sales_History__c", "custom"),
        ("AccountHistory", "technical"),
        ("AccountShare", "technical"),
        ("AccountFeed", "technical"),
        ("AccountChangeEvent", "technical"),
        ("Facture__History", "technical"),
        ("Facture__Share", "technical"),
        ("Facture__Feed", "technical"),
        ("Facture__ChangeEvent", "technical"),
        ("LoginHistory", "technical"),
        ("Share", "standard"),
        ("History", "standard"),
    ],
)
def test_family_follows_the_api_name(name: str, family: str) -> None:
    assert classify_family(name) == family
    assert build_schema(SfObject(name=name))["x-sf-family"] == family


# ── Une paire par type : API et XML donnent la même forme ──────────────────────

_NS = 'xmlns="http://soap.sforce.com/2006/04/metadata"'


def _xml_field(body: str) -> dict[str, Any]:
    root, meta = parse_metadata_xml(f"<CustomField {_NS}>{body}</CustomField>".encode())
    assert root == "CustomField"
    return meta


_PICK_XML = """
<valueSet><restricted>true</restricted><valueSetDefinition><sorted>false</sorted>
<value><fullName>A</fullName><default>true</default><label>Alpha</label></value>
<value><fullName>B</fullName><default>false</default><label>Bêta</label></value>
<value><fullName>C</fullName><default>false</default><isActive>false</isActive>
<label>Gamma</label></value>
</valueSetDefinition></valueSet>
"""
_PICK_API = [
    api_value("A", "Alpha", default=True),
    api_value("B", "Bêta"),
    api_value("C", "Gamma", active=False),
]

# (type attendu, champ décrit par l'API, corps du XML SFDX)
PAIRS: list[tuple[str, dict[str, Any], str]] = [
    (
        "text",
        api_field("T__c", "string", "Texte", length=40, nillable=False),
        "<fullName>T__c</fullName><label>Texte</label><length>40</length>"
        "<required>true</required><type>Text</type>",
    ),
    (
        "textarea",
        api_field("T__c", "textarea", "Zone", length=255, extraTypeInfo="plaintextarea"),
        "<fullName>T__c</fullName><label>Zone</label><type>TextArea</type>",
    ),
    (
        "long-textarea",
        api_field("T__c", "textarea", "Long", length=5000, extraTypeInfo="plaintextarea"),
        "<fullName>T__c</fullName><label>Long</label><length>5000</length>"
        "<type>LongTextArea</type><visibleLines>3</visibleLines>",
    ),
    (
        "rich-textarea",
        api_field(
            "T__c",
            "textarea",
            "Riche",
            length=32768,
            extraTypeInfo="richtextarea",
            htmlFormatted=True,
        ),
        "<fullName>T__c</fullName><label>Riche</label><length>32768</length>"
        "<type>Html</type><visibleLines>25</visibleLines>",
    ),
    (
        "encrypted-text",
        api_field("T__c", "encryptedstring", "Secret", length=175, encrypted=True),
        "<fullName>T__c</fullName><label>Secret</label><length>175</length>"
        "<maskChar>asterisk</maskChar><maskType>all</maskType><type>EncryptedText</type>",
    ),
    (
        "email",
        api_field("T__c", "email", "Courriel", length=80, unique=True),
        "<fullName>T__c</fullName><label>Courriel</label><type>Email</type><unique>true</unique>",
    ),
    (
        "phone",
        api_field("T__c", "phone", "Téléphone", length=40),
        "<fullName>T__c</fullName><label>Téléphone</label><type>Phone</type>",
    ),
    (
        "url",
        api_field("T__c", "url", "Site", length=255),
        "<fullName>T__c</fullName><label>Site</label><type>Url</type>",
    ),
    (
        "autonumber",
        api_field(
            "T__c",
            "string",
            "Numéro",
            length=30,
            autoNumber=True,
            nillable=False,
            defaultedOnCreate=True,
            createable=False,
            updateable=False,
        ),
        "<fullName>T__c</fullName><displayFormat>A-{0000}</displayFormat>"
        "<label>Numéro</label><type>AutoNumber</type>",
    ),
    (
        "picklist",
        api_field(
            "T__c",
            "picklist",
            "Choix",
            length=255,
            restrictedPicklist=True,
            picklistValues=_PICK_API,
        ),
        f"<fullName>T__c</fullName><label>Choix</label><type>Picklist</type>{_PICK_XML}",
    ),
    (
        "multipicklist",
        api_field(
            "T__c",
            "multipicklist",
            "Choix",
            length=4099,
            precision=4,
            restrictedPicklist=True,
            picklistValues=_PICK_API,
        ),
        "<fullName>T__c</fullName><label>Choix</label><type>MultiselectPicklist</type>"
        f"<visibleLines>4</visibleLines>{_PICK_XML}",
    ),
    (
        "checkbox",
        api_field(
            "T__c", "boolean", "Coché", nillable=False, defaultedOnCreate=True, defaultValue=True
        ),
        "<fullName>T__c</fullName><defaultValue>true</defaultValue><label>Coché</label>"
        "<type>Checkbox</type>",
    ),
    (
        "number",
        api_field(
            "T__c",
            "double",
            "Nombre",
            precision=18,
            scale=0,
            externalId=True,
            defaultValue=0,
            defaultValueFormula="0",
        ),
        "<fullName>T__c</fullName><defaultValue>0</defaultValue><externalId>true</externalId>"
        "<label>Nombre</label><precision>18</precision><scale>0</scale><type>Number</type>",
    ),
    (
        "currency",
        api_field("T__c", "currency", "Montant", precision=16, scale=2),
        "<fullName>T__c</fullName><label>Montant</label><precision>16</precision>"
        "<scale>2</scale><type>Currency</type>",
    ),
    (
        "percent",
        api_field("T__c", "percent", "Taux", precision=5, scale=2),
        "<fullName>T__c</fullName><label>Taux</label><precision>5</precision>"
        "<scale>2</scale><type>Percent</type>",
    ),
    (
        "date",
        api_field("T__c", "date", "Jour", defaultValueFormula="TODAY()"),
        "<fullName>T__c</fullName><defaultValue>TODAY()</defaultValue><label>Jour</label>"
        "<type>Date</type>",
    ),
    (
        "datetime",
        api_field("T__c", "datetime", "Instant"),
        "<fullName>T__c</fullName><label>Instant</label><type>DateTime</type>",
    ),
    (
        "time",
        api_field("T__c", "time", "Heure"),
        "<fullName>T__c</fullName><label>Heure</label><type>Time</type>",
    ),
    (
        "lookup",
        api_field(
            "T__c",
            "reference",
            "Parent",
            length=18,
            referenceTo=["Account"],
            relationshipName="T__r",
            restrictedDelete=True,
            nillable=False,
        ),
        "<fullName>T__c</fullName><deleteConstraint>Restrict</deleteConstraint>"
        "<label>Parent</label><referenceTo>Account</referenceTo>"
        "<relationshipName>Enfants</relationshipName><required>true</required>"
        "<type>Lookup</type>",
    ),
    (
        "master-detail",
        api_field(
            "T__c",
            "reference",
            "Maître",
            length=18,
            referenceTo=["Account"],
            relationshipName="T__r",
            relationshipOrder=1,
            cascadeDelete=True,
            nillable=False,
        ),
        "<fullName>T__c</fullName><label>Maître</label><referenceTo>Account</referenceTo>"
        "<relationshipName>Enfants</relationshipName><relationshipOrder>1</relationshipOrder>"
        "<type>MasterDetail</type>",
    ),
    (
        "external-lookup",
        api_field(
            "T__c",
            "reference",
            "Externe",
            length=18,
            referenceTo=["Commande__x"],
            extraTypeInfo="externallookup",
        ),
        "<fullName>T__c</fullName><label>Externe</label><referenceTo>Commande__x</referenceTo>"
        "<relationshipName>Enfants</relationshipName><type>ExternalLookup</type>",
    ),
    (
        "indirect-lookup",
        api_field(
            "T__c",
            "reference",
            "Indirect",
            length=18,
            referenceTo=["Account"],
            extraTypeInfo="indirectlookup",
        ),
        "<fullName>T__c</fullName><label>Indirect</label><referenceTo>Account</referenceTo>"
        "<referenceTargetField>Code_client__c</referenceTargetField>"
        "<relationshipName>Enfants</relationshipName><type>IndirectLookup</type>",
    ),
    (
        "geolocation",
        api_field("T__c", "location", "Position"),
        "<fullName>T__c</fullName><displayLocationInDecimal>true</displayLocationInDecimal>"
        "<label>Position</label><scale>6</scale><type>Location</type>",
    ),
    (
        "summary",
        api_field(
            "T__c",
            "currency",
            "Cumul",
            precision=18,
            scale=2,
            calculated=True,
            createable=False,
            updateable=False,
        ),
        "<fullName>T__c</fullName><label>Cumul</label>"
        "<summarizedField>Ligne__c.Montant__c</summarizedField>"
        "<summaryForeignKey>Ligne__c.Facture__c</summaryForeignKey>"
        "<summaryOperation>sum</summaryOperation><type>Summary</type>",
    ),
]

# Formules : le champ porte le type de son résultat.
FORMULA_PAIRS: list[tuple[str, dict[str, Any], str]] = [
    (
        "text",
        api_field(
            "T__c",
            "string",
            "Formule",
            length=1300,
            calculated=True,
            calculatedFormula='Name & " (client)"',
            createable=False,
        ),
        "<fullName>T__c</fullName><formula>Name &amp; &quot; (client)&quot;</formula>"
        "<label>Formule</label><required>false</required><type>Text</type>",
    ),
    (
        "checkbox",
        api_field(
            "T__c",
            "boolean",
            "Formule",
            calculated=True,
            nillable=False,
            defaultedOnCreate=True,
            defaultValue=False,
            calculatedFormula="Montant__c > 0",
            createable=False,
        ),
        "<fullName>T__c</fullName><formula>Montant__c &gt; 0</formula>"
        "<label>Formule</label><type>Checkbox</type>",
    ),
    (
        "number",
        api_field(
            "T__c",
            "double",
            "Formule",
            precision=18,
            scale=2,
            calculated=True,
            calculatedFormula="Montant__c *\r\n 2",
            createable=False,
        ),
        "<fullName>T__c</fullName><formula>Montant__c *\n 2</formula>"
        "<label>Formule</label><precision>18</precision><scale>2</scale><type>Number</type>",
    ),
    (
        "date",
        api_field(
            "T__c",
            "date",
            "Formule",
            calculated=True,
            calculatedFormula="TODAY() + 30",
            createable=False,
        ),
        "<fullName>T__c</fullName><formula>TODAY() + 30</formula>"
        "<label>Formule</label><type>Date</type>",
    ),
]


def _fragment_of(item: Any) -> str:
    assert item is not None
    schema = build_schema(SfObject(name="Objet__c", fields=[item]))
    validate_schema(schema)
    return dump_schema(schema)


def _api_fragment(described: dict[str, Any]) -> str:
    child = "Enfants__r" if described["type"] == "reference" else ""
    return _fragment_of(field_from_describe(described, child_name=child))


def _xml_fragment(body: str) -> str:
    return _fragment_of(field_from_metadata(_xml_field(body), object_name="Objet__c"))


@pytest.mark.parametrize(("kind", "described", "body"), PAIRS, ids=[p[0] for p in PAIRS])
def test_each_type_gives_the_same_form_from_the_api_and_from_sfdx(
    kind: str, described: dict[str, Any], body: str
) -> None:
    from_api, from_xml = _api_fragment(described), _xml_fragment(body)
    assert from_api == from_xml
    prop = load_schema(from_api)["properties"]["T__c"]
    assert prop["x-sf-type"] == kind
    for key, value in SF_TYPES[kind].items():
        assert prop[key] == value


@pytest.mark.parametrize(
    ("kind", "described", "body"), FORMULA_PAIRS, ids=[f"formula-{p[0]}" for p in FORMULA_PAIRS]
)
def test_a_formula_field_gives_the_same_form_from_the_api_and_from_sfdx(
    kind: str, described: dict[str, Any], body: str
) -> None:
    from_api, from_xml = _api_fragment(described), _xml_fragment(body)
    assert from_api == from_xml
    prop = load_schema(from_api)["properties"]["T__c"]
    assert prop["x-sf-type"] == kind
    assert prop["readOnly"] is True
    assert prop["x-sf-formula"]
    assert "x-default" not in prop
    assert "maxLength" not in prop


def test_every_type_of_both_vocabularies_has_a_pair() -> None:
    """Tout type que les **deux** vocabulaires savent écrire a sa paire : un type
    ajouté à l'une des tables sans paire fait échouer ce test."""
    from ossie_studio.parsers.salesforce_describe import _DIRECT_TYPES

    from_api = set(_DIRECT_TYPES.values()) | {
        "text",
        "autonumber",
        "textarea",
        "long-textarea",
        "rich-textarea",
        "lookup",
        "master-detail",
        "external-lookup",
        "indirect-lookup",
        "summary",
    }
    from_xml = set(METADATA_TYPES.values())
    paired = {kind for kind, _, _ in PAIRS}
    # `address` : l'API le rend pour les adresses standard ; un champ adresse
    # personnalisé du dépôt n'a pas pu être rapproché d'une réponse d'API.
    assert (from_api & from_xml) - {"address"} == paired
    assert (from_api | from_xml) <= set(SF_TYPES)


def test_types_known_to_one_vocabulary_only() -> None:
    cases = {
        "id": api_field("Id", "id", length=18),
        "integer": api_field("NumberOfEmployees", "int", digits=8),
        "long": api_field("Taille", "long"),
        "combobox": api_field("Subject", "combobox", picklistValues=[api_value("Appel")]),
        "address": api_field("BillingAddress", "address"),
        "base64": api_field("Body", "base64"),
        "anytype": api_field("OldValue", "anyType"),
        "complex": api_field("Metadata", "complexvalue"),
    }
    for kind, described in cases.items():
        assert field_from_describe(described).type == kind
    relation = field_from_metadata(
        _xml_field(
            "<fullName>Objet__c</fullName><label>Objet</label>"
            "<referenceTo>EntityDefinition</referenceTo>"
            "<relationshipName>Parametres</relationshipName><type>MetadataRelationship</type>"
        ),
        object_name="Parametre__mdt",
    )
    assert relation is not None and relation.type == "metadata-relationship"
    hierarchy = field_from_metadata(
        _xml_field(
            "<fullName>Responsable__c</fullName><label>Responsable</label>"
            "<relationshipName>Equipe</relationshipName><type>Hierarchy</type>"
        ),
        object_name="User",
    )
    assert hierarchy is not None
    assert (hierarchy.type, hierarchy.targets) == ("lookup", ["User"])


def test_an_unknown_type_stays_readable() -> None:
    """Un type que les tables ne connaissent pas ne fait rien refuser : `other`,
    avec le type d'origine."""
    from_api = _fragment_of(field_from_describe(api_field("T__c", "hologram", "Nouveau")))
    from_xml = _xml_fragment("<fullName>T__c</fullName><label>Nouveau</label><type>hologram</type>")
    assert from_api == from_xml
    prop = load_schema(from_api)["properties"]["T__c"]
    assert prop["x-sf-type"] == "other"
    assert prop["x-sf-raw-type"] == "hologram"
    assert "type" not in prop


def test_a_field_file_without_type_is_not_a_field() -> None:
    """Réglage d'un champ standard (suivi d'historique) : pas une définition."""
    meta = _xml_field("<fullName>Industry</fullName><trackFeedHistory>true</trackFeedHistory>")
    assert field_from_metadata(meta, object_name="Account") is None


# ── Relations, picklists dépendantes ───────────────────────────────────────────


def test_a_polymorphic_relation_lists_its_targets() -> None:
    described = api_field(
        "WhatId",
        "reference",
        "Associé à",
        referenceTo=["Opportunity", "Account", "Facture__c"],
        polymorphicForeignKey=True,
        namePointing=True,
    )
    schema = build_schema(
        SfObject(name="Task", fields=[field_from_describe(described, child_name="Tasks")])
    )
    validate_schema(schema)
    assert schema["properties"]["WhatId"]["x-references"] == [
        {"table": "Account", "column": "Id"},
        {"table": "Facture__c", "column": "Id"},
        {"table": "Opportunity", "column": "Id"},
    ]
    assert schema["properties"]["WhatId"]["x-sf-relationship-name"] == "Tasks"
    # Champ standard : pas de comportement à la suppression sans indication de l'API.
    assert "x-sf-on-delete" not in schema["properties"]["WhatId"]


def test_child_relationship_names_come_from_the_parents() -> None:
    names = child_relationship_names([FACTURE_DESCRIBE, CONTACT_DESCRIBE, ACCOUNT_DESCRIBE])
    assert names[("Facture__c", "Compte__c")] == "Factures__r"
    assert names[("Facture__c", "Contact__c")] == "Factures__r"
    assert names[("Account", "ParentId")] == "ChildAccounts"


def test_valid_for_is_decoded_against_the_controlling_values() -> None:
    controlling = ["a", "b", "c", "d", "e", "f", "g", "h", "i", "j"]
    assert decode_valid_for(valid_for(0, 3), controlling) == ["a", "d"]
    assert decode_valid_for(valid_for(8, 9), controlling) == ["i", "j"]
    assert decode_valid_for(None, controlling) == []
    assert decode_valid_for("%%%", controlling) == []


def test_a_picklist_controlled_by_a_checkbox() -> None:
    """Case à cocher de contrôle : `false` puis `true` par l'API, `unchecked` /
    `checked` dans le XML — même forme à l'arrivée."""
    controller = api_field("Actif__c", "boolean", "Actif", nillable=False, defaultedOnCreate=True)
    dependent = api_field(
        "Niveau__c",
        "picklist",
        "Niveau",
        controllerName="Actif__c",
        dependentPicklist=True,
        picklistValues=[
            api_value("Or", valid=valid_for(1)),
            api_value("Aucun", valid=valid_for(0)),
        ],
    )
    from_api = _fragment_of(field_from_describe(dependent, controller=controller))
    meta = _xml_field(
        "<fullName>Niveau__c</fullName><label>Niveau</label><type>Picklist</type>"
        "<valueSet><controllingField>Actif__c</controllingField>"
        "<restricted>false</restricted><valueSetDefinition><sorted>false</sorted>"
        "<value><fullName>Or</fullName><default>false</default><label>Or</label></value>"
        "<value><fullName>Aucun</fullName><default>false</default><label>Aucun</label></value>"
        "</valueSetDefinition>"
        "<valueSettings><controllingFieldValue>checked</controllingFieldValue>"
        "<valueName>Or</valueName></valueSettings>"
        "<valueSettings><controllingFieldValue>unchecked</controllingFieldValue>"
        "<valueName>Aucun</valueName></valueSettings></valueSet>"
    )
    from_xml = _fragment_of(
        field_from_metadata(meta, object_name="Objet__c", controller_type="checkbox")
    )
    assert from_api == from_xml
    values = load_schema(from_api)["properties"]["Niveau__c"]["x-sf-values"]
    assert values == [
        {"controllingValues": ["true"], "label": "Or", "value": "Or"},
        {"controllingValues": ["false"], "label": "Aucun", "value": "Aucun"},
    ]


def test_a_missing_global_value_set_is_reported() -> None:
    meta = _xml_field(
        "<fullName>Segment__c</fullName><label>Segment</label><type>Picklist</type>"
        "<valueSet><restricted>true</restricted><valueSetName>Absent</valueSetName></valueSet>"
    )
    with pytest.raises(MetadataError) as caught:
        field_from_metadata(meta, object_name="Account", global_value_sets={})
    assert (caught.value.code, caught.value.detail) == ("global_value_set_missing", "Absent")


def test_malformed_or_unsafe_xml_is_refused() -> None:
    with pytest.raises(MetadataError) as caught:
        parse_metadata_xml(b"<CustomField><label>oups</CustomField>")
    assert caught.value.code == "xml_invalid"
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>'
        b"<CustomField><label>&a;</label></CustomField>"
    )
    with pytest.raises(MetadataError) as caught:
        parse_metadata_xml(bomb)
    assert caught.value.code == "xml_invalid"


# ── Les deux exemples de la documentation ──────────────────────────────────────


def _doc_example(name: str) -> str:
    return (EXAMPLES / f"{name}.schema.yaml").read_text(encoding="utf-8")


def _routes(name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    describes = {
        "Facture__c": (FACTURE_DESCRIBE, FACTURE_EXTRAS),
        "Account": (ACCOUNT_DESCRIBE, ACCOUNT_EXTRAS),
    }
    describe, extras = describes[name]
    return build_schema(object_from_describe(describe, extras)), build_schema(sfdx_object(name))


@pytest.mark.parametrize("name", ["Facture__c", "Account"])
def test_the_documented_examples_are_what_the_code_writes(name: str) -> None:
    """L'exemple écrit dans la documentation est, octet pour octet, ce que produit
    la voie dépôt sur le jeu d'essai — et le validateur l'accepte."""
    documented = _doc_example(name)
    schema = load_schema(documented)
    validate_schema(schema)
    assert documented == dump_schema(build_schema(sfdx_object(name)))


def test_the_complete_example_covers_what_the_ticket_asks() -> None:
    schema = load_schema(_doc_example("Facture__c"))
    props = schema["properties"]
    assert schema["x-sf-family"] == "custom"
    assert "x-sf-partial" not in schema
    assert props["Contact__c"]["x-sf-type"] == "lookup"
    assert props["Compte__c"]["x-sf-type"] == "master-detail"
    assert props["Motif__c"]["x-sf-controlling-field"] == "Statut__c"
    assert [rt["name"] for rt in schema["x-sf-record-types"]] == ["Avoir", "Standard"]
    assert schema["required"] == ["Compte__c", "Montant__c"]
    assert schema["x-unique-keys"] == [["Reference__c"]]


def test_the_partial_example_is_a_partial_standard_object() -> None:
    schema = load_schema(_doc_example("Account"))
    assert schema["x-sf-family"] == "standard"
    assert schema["x-sf-partial"] is True
    assert sorted(schema["properties"]) == ["Code_client__c", "Segment__c"]
    # Picklist sur un jeu de valeurs global : elle porte les valeurs du jeu.
    assert schema["properties"]["Segment__c"]["enum"] == ["PME", "ETI", "Grand compte"]


@pytest.mark.parametrize("name", ["Facture__c", "Account"])
def test_both_routes_write_the_same_common_part(name: str) -> None:
    from_api, from_sfdx = _routes(name)
    validate_schema(from_api)
    validate_schema(from_sfdx)
    assert dump_schema(common_part(from_api)) == dump_schema(common_part(from_sfdx))
    # La voie org en sait plus : champs système, clé primaire.
    assert "Id" in from_api["properties"] and "Id" not in from_sfdx.get("properties", {})
    assert from_api["x-primary-key"] == ["Id"]
    assert "x-sf-partial" not in from_api


def test_the_common_part_leaves_out_what_one_route_cannot_say() -> None:
    from_api, _ = _routes("Account")
    common = common_part(from_api)
    assert sorted(common["properties"]) == ["Code_client__c", "Segment__c"]
    assert "x-sf-label" not in common and "x-primary-key" not in common
    assert "required" not in common  # `Name`, seul champ obligatoire, est standard
    # Valeur inactive : hors partie commune.
    described = api_field("T__c", "picklist", picklistValues=_PICK_API)
    schema = build_schema(SfObject(name="Objet__c", fields=[field_from_describe(described)]))
    values = common_part(schema)["properties"]["T__c"]["x-sf-values"]
    assert [v["value"] for v in values] == ["A", "B"]
    assert [v["value"] for v in schema["properties"]["T__c"]["x-sf-values"]] == ["A", "B", "C"]


def test_the_normalized_original_is_stable_and_round_trips() -> None:
    """L'original de la voie org : mêmes octets quel que soit l'ordre des champs
    rendu par l'API, sans URL ni identifiant, et relisible sans perte."""
    obj = object_from_describe(FACTURE_DESCRIBE, FACTURE_EXTRAS)
    source = object_to_source(obj)
    shuffled = copy.deepcopy(FACTURE_DESCRIBE)
    shuffled["fields"].reverse()
    shuffled["recordTypeInfos"].reverse()
    shuffled["urls"] = {"sobject": "/services/data/v99.0/sobjects/Facture__c"}
    assert object_to_source(object_from_describe(shuffled, FACTURE_EXTRAS)) == source
    assert b"/services/" not in source and b"012000000000001AAA" not in source
    assert dump_schema(build_schema(object_from_source(source))) == dump_schema(build_schema(obj))


# ── Ce que le validateur refuse ────────────────────────────────────────────────


def _valid() -> dict[str, Any]:
    schema: dict[str, Any] = copy.deepcopy(build_schema(sfdx_object("Facture__c")))
    validate_schema(schema)
    return schema


def _refused(schema: dict[str, Any]) -> ConventionError:
    with pytest.raises(ConventionError) as caught:
        validate_schema(schema)
    return caught.value


def test_a_field_without_sf_type_is_refused() -> None:
    schema = _valid()
    del schema["properties"]["Montant__c"]["x-sf-type"]
    error = _refused(schema)
    assert (error.rule, error.detail) == ("sf_type_missing", "Montant__c")


def test_a_type_outside_the_vocabulary_is_refused() -> None:
    schema = _valid()
    schema["properties"]["Montant__c"]["x-sf-type"] = "Currency"
    assert _refused(schema).rule == "sf_type_invalid"


def test_a_missing_family_is_refused() -> None:
    schema = _valid()
    del schema["x-sf-family"]
    assert _refused(schema).rule == "sf_family_missing"


def test_a_family_outside_the_list_is_refused() -> None:
    schema = _valid()
    schema["x-sf-family"] = "managed"
    error = _refused(schema)
    assert (error.rule, error.detail) == ("sf_family_invalid", "managed")


def test_a_record_type_citing_an_unknown_picklist_value_is_refused() -> None:
    schema = _valid()
    schema["x-sf-record-types"][0]["picklists"]["Statut__c"]["values"].append("Inconnue")
    error = _refused(schema)
    assert error.rule == "sf_record_type_unknown_value"
    assert error.detail == "Avoir.Statut__c: Inconnue"


def test_a_record_type_default_must_be_a_known_value() -> None:
    schema = _valid()
    schema["x-sf-record-types"][0]["picklists"]["Statut__c"]["default"] = "Inconnue"
    assert _refused(schema).rule == "sf_record_type_unknown_value"


def test_a_record_type_may_cite_an_inactive_value_and_an_undeclared_picklist() -> None:
    """Une valeur inactive reste une valeur déclarée ; une picklist que le schéma
    ne porte pas (objet partiel, picklist standard) ne se vérifie pas."""
    schema = _valid()
    schema["properties"]["Statut__c"]["x-sf-values"].append({"value": "Ancienne", "active": False})
    record_type = schema["x-sf-record-types"][0]
    record_type["picklists"]["Statut__c"]["values"].append("Ancienne")
    record_type["picklists"]["Industry"] = {"values": ["Banking"]}
    validate_schema(schema)


def test_malformed_record_types_and_identity_are_refused() -> None:
    schema = _valid()
    schema["x-sf-record-types"].append({"name": "Avoir", "active": True})
    assert _refused(schema).rule == "sf_record_type_invalid"
    schema = _valid()
    schema["x-sf-record-types"][0]["picklists"]["Montant__c"] = {"values": ["1"]}
    assert _refused(schema).rule == "sf_record_type_invalid"
    schema = _valid()
    schema["$id"] = "facture.schema.yaml"
    assert _refused(schema).rule == "sf_identity"
    schema = _valid()
    schema["properties"]["Statut__c"]["x-sf-values"].append({"value": "Brouillon"})
    assert _refused(schema).rule == "sf_values_invalid"


def test_other_schemas_are_not_concerned() -> None:
    """Sans `x-engine: salesforce`, les règles de cette extension ne jouent pas."""
    validate_schema(
        {
            "$id": "t.schema.yaml",
            "title": "t",
            "x-engine": "postgres",
            "properties": {"id": {"type": "integer"}},
        }
    )


# ── Lisible par l'Explorateur raw et la Curation, sans y toucher ───────────────


def test_the_explorer_reads_a_salesforce_object() -> None:
    from ossie_studio.sources.explorer import _summarize

    schema, _ = _routes("Facture__c")
    summary = _summarize(dump_schema(schema).encode("utf-8"))
    assert summary.error is False
    assert (summary.title, summary.kind) == ("Facture__c", "sobject")
    assert summary.schema_id == "Facture__c.schema.yaml"
    assert summary.description == "Facture émise à un client."
    assert summary.fields == len(schema["properties"])
    refs = {(ref.field, ref.kind, ref.target, ref.cardinality) for ref in summary.refs}
    assert ("Compte__c", "foreign_key", "Account", "1") in refs
    assert ("Contact__c", "foreign_key", "Contact", "0..1") in refs
    assert ("CreatedById", "foreign_key", "User", "0..1") in refs


def test_the_explorer_detail_resolves_a_relation_to_its_object() -> None:
    from ossie_studio.sources.explorer import ExplorerObject, SourceEntries
    from ossie_studio.sources.explorer_detail import SpaceObjects

    # `by_table` retrouve le fichier de l'objet visé par son nom d'API, dans la source
    # de l'objet qui porte la relation (ticket d12754d7).
    def obj(file: str, title: str) -> ExplorerObject:
        return ExplorerObject(
            file=file,
            title=title,
            kind="object",
            fields=0,
            origin="",
            parser="salesforce",
            badges=(),
            excluded_by="",
            schema_id=file,
        )

    objects = [obj("Account.schema.yaml", "Account"), obj("Facture__c.schema.yaml", "Facture__c")]
    org = SourceEntries("org", "Org", "salesforce", "", True, objects, [])
    space = SpaceObjects([org], "origin")
    assert (found := space.by_table("Account", "org")) and found.file == "Account.schema.yaml"
    assert (found := space.by_table("Facture__c", "org")) and found.file == "Facture__c.schema.yaml"


def test_curation_reads_and_retains_a_salesforce_object() -> None:
    from ossie_studio.sources.curation import _field_type, build_asset, refresh_asset

    raw, _ = _routes("Facture__c")
    assert _field_type(raw["properties"]["Montant__c"]) == ("number", False)
    assert _field_type(raw["properties"]["Statut__c"]) == ("string", False)
    asset = build_asset(raw, ["Montant__c", "Statut__c"], None, "raw/Facture__c.schema.yaml")
    assert sorted(asset["properties"]) == ["Montant__c", "Statut__c"]
    assert asset["required"] == ["Montant__c"]
    assert asset["x-sf-family"] == "custom"
    # Le brut change (une valeur de plus) : les clefs standard de l'asset suivent.
    changed = copy.deepcopy(raw)
    changed["properties"]["Statut__c"]["enum"].append("Relancee")
    refreshed = refresh_asset(changed, asset)
    assert refreshed["properties"]["Statut__c"]["enum"][-1] == "Relancee"
