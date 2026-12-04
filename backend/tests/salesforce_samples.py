"""Jeu d'essai Salesforce commun aux tests de l'epic : **la même org** décrite par
ses deux voies — réponses d'API simulées (`describe`, Tooling) et dépôt SFDX au
format source. Aucune org réelle n'a servi : les réponses sont construites à la
main d'après la documentation de l'API.

- `Facture__c` : objet personnalisé complet (numéro automatique, master-detail,
  lookup, picklist dépendante, formule, deux record types) ;
- `Account` : objet standard étendu de deux champs (dont une picklist sur un jeu
  de valeurs global) ; le dépôt n'en porte que ces deux champs.
"""

from __future__ import annotations

import base64
from typing import Any

from ossie_studio.parsers.salesforce_describe import DescribeExtras

# ── Voie org : réponses d'API simulées ─────────────────────────────────────────

_FIELD_DEFAULTS: dict[str, Any] = {
    "aggregatable": True,
    "autoNumber": False,
    "byteLength": 0,
    "calculated": False,
    "calculatedFormula": None,
    "cascadeDelete": False,
    "caseSensitive": False,
    "compoundFieldName": None,
    "controllerName": None,
    "createable": True,
    "custom": False,
    "defaultValue": None,
    "defaultValueFormula": None,
    "defaultedOnCreate": False,
    "dependentPicklist": False,
    "deprecatedAndHidden": False,
    "digits": 0,
    "encrypted": False,
    "externalId": False,
    "extraTypeInfo": None,
    "filterable": True,
    "htmlFormatted": False,
    "idLookup": False,
    "inlineHelpText": None,
    "length": 0,
    "nameField": False,
    "namePointing": False,
    "nillable": True,
    "picklistValues": [],
    "polymorphicForeignKey": False,
    "precision": 0,
    "referenceTo": [],
    "relationshipName": None,
    "relationshipOrder": None,
    "restrictedDelete": False,
    "restrictedPicklist": False,
    "scale": 0,
    "unique": False,
    "updateable": True,
}


def api_field(name: str, kind: str, label: str = "", **over: Any) -> dict[str, Any]:
    """Un champ tel que `describe` le rend (propriétés utiles, valeurs par défaut
    de l'API pour le reste)."""
    return {
        **_FIELD_DEFAULTS,
        "name": name,
        "type": kind,
        "label": label or name,
        "custom": name.endswith("__c"),
        **over,
    }


def valid_for(*indexes: int) -> str:
    """Champ de bits `validFor` : un bit par valeur du champ de contrôle."""
    size = (max(indexes) >> 3) + 1 if indexes else 1
    bits = bytearray(size)
    for index in indexes:
        bits[index >> 3] |= 0x80 >> (index & 7)
    return base64.b64encode(bytes(bits)).decode("ascii")


def api_value(
    value: str, label: str = "", *, active: bool = True, default: bool = False, valid: str = ""
) -> dict[str, Any]:
    return {
        "active": active,
        "defaultValue": default,
        "label": label or value,
        "validFor": valid or None,
        "value": value,
    }


def _system_fields(*, name: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        api_field(
            "Id",
            "id",
            "ID",
            length=18,
            nillable=False,
            defaultedOnCreate=True,
            createable=False,
            updateable=False,
            idLookup=True,
        ),
        api_field(
            "IsDeleted",
            "boolean",
            "Supprimé",
            nillable=False,
            defaultedOnCreate=True,
            defaultValue=False,
            createable=False,
            updateable=False,
        ),
        name,
        api_field(
            "CreatedDate",
            "datetime",
            "Date de création",
            nillable=False,
            defaultedOnCreate=True,
            createable=False,
            updateable=False,
        ),
        api_field(
            "CreatedById",
            "reference",
            "Créé par",
            length=18,
            nillable=False,
            defaultedOnCreate=True,
            createable=False,
            updateable=False,
            referenceTo=["User"],
            relationshipName="CreatedBy",
        ),
    ]


FACTURE_DESCRIBE: dict[str, Any] = {
    "name": "Facture__c",
    "label": "Facture",
    "labelPlural": "Factures",
    "custom": True,
    "keyPrefix": "a00",
    "queryable": True,
    "urls": {"sobject": "/services/data/v68.0/sobjects/Facture__c"},
    "childRelationships": [],
    "recordTypeInfos": [
        {
            "active": True,
            "available": True,
            "defaultRecordTypeMapping": False,
            "developerName": "Avoir",
            "master": False,
            "name": "Avoir",
            "recordTypeId": "012000000000001AAA",
            "urls": {"layout": "/services/data/v68.0/sobjects/Facture__c/describe/layouts/012"},
        },
        {
            "active": True,
            "available": True,
            "defaultRecordTypeMapping": True,
            "developerName": "Standard",
            "master": False,
            "name": "Facture standard",
            "recordTypeId": "012000000000002AAA",
            "urls": {},
        },
        {
            "active": True,
            "available": False,
            "defaultRecordTypeMapping": False,
            "developerName": "Master",
            "master": True,
            "name": "Principal",
            "recordTypeId": "012000000000000AAA",
            "urls": {},
        },
    ],
    "fields": [
        *_system_fields(
            name=api_field(
                "Name",
                "string",
                "Numéro",
                length=80,
                autoNumber=True,
                nameField=True,
                nillable=False,
                defaultedOnCreate=True,
                createable=False,
                updateable=False,
                idLookup=True,
            )
        ),
        api_field(
            "Compte__c",
            "reference",
            "Compte",
            length=18,
            nillable=False,
            referenceTo=["Account"],
            relationshipName="Compte__r",
            relationshipOrder=0,
            cascadeDelete=True,
            updateable=False,
        ),
        api_field(
            "Contact__c",
            "reference",
            "Contact de facturation",
            length=18,
            referenceTo=["Contact"],
            relationshipName="Contact__r",
        ),
        api_field(
            "Montant__c",
            "currency",
            "Montant HT",
            precision=16,
            scale=2,
            nillable=False,
            inlineHelpText="Montant hors taxes, dans la devise de la facture.",
        ),
        api_field(
            "Total_TTC__c",
            "currency",
            "Total TTC",
            precision=16,
            scale=2,
            calculated=True,
            calculatedFormula="Montant__c * 1.2",
            createable=False,
            updateable=False,
        ),
        api_field(
            "Reference__c",
            "string",
            "Référence externe",
            length=30,
            unique=True,
            externalId=True,
            idLookup=True,
        ),
        api_field(
            "Commentaire__c",
            "textarea",
            "Commentaire",
            length=32768,
            extraTypeInfo="plaintextarea",
        ),
        api_field(
            "Envoyee__c",
            "boolean",
            "Envoyée",
            nillable=False,
            defaultedOnCreate=True,
            defaultValue=False,
        ),
        api_field(
            "Statut__c",
            "picklist",
            "Statut",
            length=255,
            restrictedPicklist=True,
            picklistValues=[
                api_value("Brouillon", default=True),
                api_value("Emise", "Émise"),
                api_value("Payee", "Payée"),
                api_value("Annulee", "Annulée"),
            ],
        ),
        api_field(
            "Motif__c",
            "picklist",
            "Motif d'annulation",
            length=255,
            controllerName="Statut__c",
            dependentPicklist=True,
            restrictedPicklist=True,
            picklistValues=[
                api_value("Erreur de saisie", valid=valid_for(0, 3)),
                api_value("Doublon", valid=valid_for(3)),
                api_value("Geste commercial", valid=valid_for(2, 3)),
            ],
        ),
    ],
}

ACCOUNT_DESCRIBE: dict[str, Any] = {
    "name": "Account",
    "label": "Compte",
    "labelPlural": "Comptes",
    "custom": False,
    "keyPrefix": "001",
    "queryable": True,
    "urls": {"sobject": "/services/data/v68.0/sobjects/Account"},
    "childRelationships": [
        {
            "cascadeDelete": True,
            "childSObject": "Facture__c",
            "field": "Compte__c",
            "relationshipName": "Factures__r",
            "restrictedDelete": False,
        },
        {
            "cascadeDelete": False,
            "childSObject": "Account",
            "field": "ParentId",
            "relationshipName": "ChildAccounts",
            "restrictedDelete": False,
        },
    ],
    "recordTypeInfos": [
        {
            "active": True,
            "available": True,
            "defaultRecordTypeMapping": True,
            "developerName": "Master",
            "master": True,
            "name": "Principal",
            "recordTypeId": "012000000000000AAA",
            "urls": {},
        }
    ],
    "fields": [
        *_system_fields(
            name=api_field(
                "Name", "string", "Nom du compte", length=255, nameField=True, nillable=False
            )
        ),
        api_field(
            "ParentId",
            "reference",
            "Compte parent",
            length=18,
            referenceTo=["Account"],
            relationshipName="Parent",
        ),
        api_field(
            "OwnerId",
            "reference",
            "Propriétaire",
            length=18,
            nillable=False,
            defaultedOnCreate=True,
            referenceTo=["User"],
            relationshipName="Owner",
        ),
        api_field(
            "Industry",
            "picklist",
            "Secteur d'activité",
            length=255,
            picklistValues=[api_value("Banking", "Banque"), api_value("Energy", "Énergie")],
        ),
        api_field("AnnualRevenue", "currency", "Chiffre d'affaires", precision=18, scale=0),
        api_field(
            "BillingStreet",
            "textarea",
            "Rue",
            length=255,
            extraTypeInfo="plaintextarea",
            compoundFieldName="BillingAddress",
        ),
        api_field("BillingCity", "string", "Ville", length=40, compoundFieldName="BillingAddress"),
        api_field(
            "BillingAddress",
            "address",
            "Adresse de facturation",
            createable=False,
            updateable=False,
        ),
        api_field(
            "Code_client__c",
            "string",
            "Code client",
            length=20,
            unique=True,
            externalId=True,
            idLookup=True,
        ),
        api_field(
            "Segment__c",
            "picklist",
            "Segment",
            length=255,
            restrictedPicklist=True,
            picklistValues=[
                api_value("PME"),
                api_value("ETI"),
                api_value("Grand compte"),
            ],
        ),
    ],
}

CONTACT_DESCRIBE: dict[str, Any] = {
    "name": "Contact",
    "label": "Contact",
    "labelPlural": "Contacts",
    "custom": False,
    "keyPrefix": "003",
    "queryable": True,
    "urls": {"sobject": "/services/data/v68.0/sobjects/Contact"},
    "childRelationships": [
        {
            "cascadeDelete": False,
            "childSObject": "Facture__c",
            "field": "Contact__c",
            "relationshipName": "Factures__r",
            "restrictedDelete": False,
        }
    ],
    "recordTypeInfos": [],
    "fields": [
        *_system_fields(
            name=api_field(
                "Name",
                "string",
                "Nom complet",
                length=121,
                nameField=True,
                nillable=False,
                createable=False,
                updateable=False,
            )
        ),
        api_field("LastName", "string", "Nom", length=80, nillable=False, compoundFieldName="Name"),
        api_field(
            "AccountId",
            "reference",
            "Compte",
            length=18,
            referenceTo=["Account"],
            relationshipName="Account",
        ),
    ],
}

# Tooling API : métadonnée de chaque record type (`RecordType.Metadata`).
FACTURE_RECORD_TYPES: dict[str, dict[str, Any]] = {
    "Avoir": {
        "active": True,
        "label": "Avoir",
        "picklistValues": [
            {
                "picklist": "Motif__c",
                "values": [
                    {"default": False, "valueName": "Erreur de saisie"},
                    {"default": False, "valueName": "Geste commercial"},
                ],
            },
            {
                "picklist": "Statut__c",
                "values": [
                    {"default": True, "valueName": "Brouillon"},
                    {"default": False, "valueName": "Emise"},
                ],
            },
        ],
    },
    "Standard": {
        "active": True,
        "label": "Facture standard",
        "picklistValues": [
            {
                "picklist": "Motif__c",
                "values": [
                    {"default": False, "valueName": "Doublon"},
                    {"default": False, "valueName": "Erreur de saisie"},
                ],
            },
            {
                "picklist": "Statut__c",
                "values": [
                    {"default": False, "valueName": "Annulee"},
                    {"default": True, "valueName": "Brouillon"},
                    {"default": False, "valueName": "Emise"},
                    {"default": False, "valueName": "Payee"},
                ],
            },
        ],
    },
}

FACTURE_EXTRAS = DescribeExtras(
    description="Facture émise à un client.",
    field_descriptions={
        "Montant__c": "Montant de la facture avant taxes.",
        "Compte__c": "Client facturé.",
    },
    child_names={"Compte__c": "Factures__r", "Contact__c": "Factures__r"},
    record_types=FACTURE_RECORD_TYPES,
)

ACCOUNT_EXTRAS = DescribeExtras(
    field_descriptions={"Code_client__c": "Code du client dans la comptabilité."},
)

# ── L'org entière, pour l'extracteur d'org (ticket 8ee7db0e) ───────────────────
# Aux trois objets ci-dessus s'ajoutent un objet standard à relation polymorphe
# (`Task`), l'utilisateur (`User`) et deux objets techniques (`AccountHistory`,
# `Facture__Share`). `Secret__c` est listé par l'org mais l'utilisateur de la
# connexion ne peut pas le décrire.


def _plain_fields() -> list[dict[str, Any]]:
    """Champs système d'un objet sans champ nom (objet technique)."""
    return [f for f in _system_fields(name={}) if f]


def _child(child: str, column: str, name: str | None) -> dict[str, Any]:
    return {
        "cascadeDelete": False,
        "childSObject": child,
        "field": column,
        "relationshipName": name,
        "restrictedDelete": False,
    }


TASK_DESCRIBE: dict[str, Any] = {
    "name": "Task",
    "label": "Tâche",
    "labelPlural": "Tâches",
    "custom": False,
    "keyPrefix": "00T",
    "queryable": True,
    "urls": {"sobject": "/services/data/v68.0/sobjects/Task"},
    "childRelationships": [],
    "recordTypeInfos": [],
    "fields": [
        *_plain_fields(),
        api_field(
            "Subject",
            "combobox",
            "Objet",
            length=255,
            picklistValues=[api_value("Call", "Appel"), api_value("Email", "E-mail")],
        ),
        # Relation polymorphe : la tâche porte sur un compte ou sur une facture.
        api_field(
            "WhatId",
            "reference",
            "Associé à",
            length=18,
            referenceTo=["Account", "Facture__c"],
            relationshipName="What",
            polymorphicForeignKey=True,
            namePointing=True,
        ),
        api_field(
            "WhoId",
            "reference",
            "Nom",
            length=18,
            referenceTo=["Contact"],
            relationshipName="Who",
        ),
        api_field(
            "OwnerId",
            "reference",
            "Attribué à",
            length=18,
            nillable=False,
            defaultedOnCreate=True,
            referenceTo=["User"],
            relationshipName="Owner",
        ),
        api_field("ActivityDate", "date", "Échéance"),
        api_field(
            "Status",
            "picklist",
            "Statut",
            length=255,
            nillable=False,
            defaultedOnCreate=True,
            picklistValues=[
                api_value("Not Started", "Non démarrée", default=True),
                api_value("Completed", "Terminée"),
            ],
        ),
    ],
}

USER_DESCRIBE: dict[str, Any] = {
    "name": "User",
    "label": "Utilisateur",
    "labelPlural": "Utilisateurs",
    "custom": False,
    "keyPrefix": "005",
    "queryable": True,
    "urls": {"sobject": "/services/data/v68.0/sobjects/User"},
    "childRelationships": [
        _child("Account", "OwnerId", None),
        _child("Task", "OwnerId", "Tasks"),
        _child("User", "ManagerId", "ManagedUsers"),
    ],
    "recordTypeInfos": [],
    "fields": [
        *_system_fields(
            name=api_field(
                "Name",
                "string",
                "Nom complet",
                length=121,
                nameField=True,
                nillable=False,
                createable=False,
                updateable=False,
            )
        ),
        api_field("Username", "string", "Nom d'utilisateur", length=80, nillable=False),
        api_field(
            "IsActive",
            "boolean",
            "Actif",
            nillable=False,
            defaultedOnCreate=True,
            defaultValue=False,
        ),
        api_field(
            "ManagerId",
            "reference",
            "Responsable",
            length=18,
            referenceTo=["User"],
            relationshipName="Manager",
        ),
    ],
}

ACCOUNT_HISTORY_DESCRIBE: dict[str, Any] = {
    "name": "AccountHistory",
    "label": "Historique de compte",
    "labelPlural": "Historique de compte",
    "custom": False,
    "keyPrefix": "017",
    "queryable": True,
    "urls": {"sobject": "/services/data/v68.0/sobjects/AccountHistory"},
    "childRelationships": [],
    "recordTypeInfos": [],
    "fields": [
        *_plain_fields(),
        api_field(
            "AccountId",
            "reference",
            "Compte",
            length=18,
            nillable=False,
            referenceTo=["Account"],
            relationshipName="Account",
            createable=False,
            updateable=False,
        ),
        api_field(
            "Field",
            "picklist",
            "Champ modifié",
            length=255,
            nillable=False,
            picklistValues=[api_value("created", "Créé."), api_value("Name", "Nom du compte")],
        ),
        api_field("OldValue", "anyType", "Ancienne valeur"),
        api_field("NewValue", "anyType", "Nouvelle valeur"),
    ],
}

FACTURE_SHARE_DESCRIBE: dict[str, Any] = {
    "name": "Facture__Share",
    "label": "Partage : Facture",
    "labelPlural": "Partage : Facture",
    "custom": True,
    "keyPrefix": None,
    "queryable": True,
    "urls": {"sobject": "/services/data/v68.0/sobjects/Facture__Share"},
    "childRelationships": [],
    "recordTypeInfos": [],
    "fields": [
        *[f for f in _plain_fields() if f["name"] in ("Id", "IsDeleted")],
        api_field(
            "ParentId",
            "reference",
            "ID parent",
            length=18,
            nillable=False,
            referenceTo=["Facture__c"],
            relationshipName="Parent",
            updateable=False,
        ),
        api_field(
            "UserOrGroupId",
            "reference",
            "ID utilisateur/groupe",
            length=18,
            nillable=False,
            referenceTo=["Group", "User"],
            relationshipName="UserOrGroup",
            polymorphicForeignKey=True,
            updateable=False,
        ),
        api_field(
            "AccessLevel",
            "picklist",
            "Niveau d'accès",
            length=40,
            nillable=False,
            picklistValues=[
                api_value("Read", "Lecture seule"),
                api_value("Edit", "Lecture/écriture"),
                api_value("All", "Propriétaire"),
            ],
        ),
    ],
}

# La description de chaque objet de l'org. Les parents y nomment leurs relations
# enfants, y compris vers les objets ajoutés ici.
ORG_DESCRIBES: dict[str, dict[str, Any]] = {
    "Account": {
        **ACCOUNT_DESCRIBE,
        "childRelationships": [
            *ACCOUNT_DESCRIBE["childRelationships"],
            _child("AccountHistory", "AccountId", "Histories"),
            _child("Contact", "AccountId", "Contacts"),
            _child("Task", "WhatId", "Tasks"),
        ],
    },
    "AccountHistory": ACCOUNT_HISTORY_DESCRIBE,
    "Contact": {
        **CONTACT_DESCRIBE,
        "childRelationships": [
            *CONTACT_DESCRIBE["childRelationships"],
            _child("Task", "WhoId", "Tasks"),
        ],
    },
    "Facture__c": {
        **FACTURE_DESCRIBE,
        "childRelationships": [
            _child("Facture__Share", "ParentId", "Shares"),
            _child("Task", "WhatId", "Tasks"),
        ],
    },
    "Facture__Share": FACTURE_SHARE_DESCRIBE,
    "Task": TASK_DESCRIBE,
    "User": USER_DESCRIBE,
}

# Ce que rend `GET /sobjects` : tous les objets de l'org, dont un non descriptible.
ORG_SOBJECTS: list[dict[str, Any]] = [
    *(
        {"name": name, "label": d["label"], "custom": d["custom"], "queryable": True}
        for name, d in ORG_DESCRIBES.items()
    ),
    {"name": "Secret__c", "label": "Secret", "custom": True, "queryable": False},
]

FACTURE_OBJECT_ID = "01I5g000000AbCdEAK"

# Tooling API : `CustomObject` et `CustomField` (descriptions), `RecordType` (valeurs
# de picklist par record type). `TableEnumOrId` : nom de l'objet standard, ou
# identifiant à 15 caractères de l'objet personnalisé.
TOOLING_CUSTOM_OBJECTS: list[dict[str, Any]] = [
    {
        "Id": FACTURE_OBJECT_ID,
        "DeveloperName": "Facture",
        "NamespacePrefix": None,
        "Description": "Facture émise à un client.",
    },
    {
        "Id": "01I5g000000ZzZzEAK",
        "DeveloperName": "Secret",
        "NamespacePrefix": None,
        "Description": None,
    },
]


def _tooling_field(name: str, table: str, description: str | None = None) -> dict[str, Any]:
    return {
        "DeveloperName": name,
        "NamespacePrefix": None,
        "TableEnumOrId": table,
        "Description": description,
    }


TOOLING_CUSTOM_FIELDS: list[dict[str, Any]] = [
    _tooling_field("Montant", FACTURE_OBJECT_ID[:15], "Montant de la facture avant taxes."),
    _tooling_field("Compte", FACTURE_OBJECT_ID[:15], "Client facturé."),
    _tooling_field("Statut", FACTURE_OBJECT_ID[:15]),
    _tooling_field("Motif", FACTURE_OBJECT_ID[:15]),
    _tooling_field("Code_client", "Account", "Code du client dans la comptabilité."),
    _tooling_field("Segment", "Account"),
]

TOOLING_RECORD_TYPES: dict[str, dict[str, Any]] = {
    info["recordTypeId"]: {
        "Id": info["recordTypeId"],
        "Name": info["name"],
        "SobjectType": "Facture__c",
        "IsActive": info["active"],
        "FullName": f"Facture__c.{info['developerName']}",
        "Metadata": FACTURE_RECORD_TYPES[info["developerName"]],
    }
    for info in FACTURE_DESCRIBE["recordTypeInfos"]
    if not info["master"]
}

# ── Voie dépôt : la même org au format source SFDX ─────────────────────────────

_NS = 'xmlns="http://soap.sforce.com/2006/04/metadata"'
_HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n'


def _xml(root: str, body: str) -> bytes:
    return f"{_HEAD}<{root} {_NS}>\n{body.strip()}\n</{root}>\n".encode()


OBJECTS = "force-app/main/default/objects"

# Second dossier de paquets du dépôt d'essai (ticket ebc1ff75) : un objet personnalisé
# de plus, un champ ajouté à un autre objet standard, un second jeu de valeurs global.
LOGISTICS = "packages/logistique/main/default"

SFDX_REPO: dict[str, bytes] = {
    "sfdx-project.json": (
        b'{"packageDirectories": [{"path": "force-app", "default": true},'
        b' {"path": "packages/logistique"}], "sourceApiVersion": "68.0"}\n'
    ),
    f"{OBJECTS}/Facture__c/Facture__c.object-meta.xml": _xml(
        "CustomObject",
        """
    <deploymentStatus>Deployed</deploymentStatus>
    <description>Facture émise à un client.</description>
    <label>Facture</label>
    <nameField>
        <displayFormat>FAC-{00000}</displayFormat>
        <label>Numéro</label>
        <type>AutoNumber</type>
    </nameField>
    <pluralLabel>Factures</pluralLabel>
    <sharingModel>ControlledByParent</sharingModel>
""",
    ),
    f"{OBJECTS}/Facture__c/fields/Compte__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Compte__c</fullName>
    <description>Client facturé.</description>
    <label>Compte</label>
    <referenceTo>Account</referenceTo>
    <relationshipLabel>Factures</relationshipLabel>
    <relationshipName>Factures</relationshipName>
    <relationshipOrder>0</relationshipOrder>
    <reparentableMasterDetail>false</reparentableMasterDetail>
    <type>MasterDetail</type>
    <writeRequiresMasterRead>false</writeRequiresMasterRead>
""",
    ),
    f"{OBJECTS}/Facture__c/fields/Contact__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Contact__c</fullName>
    <deleteConstraint>SetNull</deleteConstraint>
    <label>Contact de facturation</label>
    <referenceTo>Contact</referenceTo>
    <relationshipLabel>Factures</relationshipLabel>
    <relationshipName>Factures</relationshipName>
    <required>false</required>
    <type>Lookup</type>
""",
    ),
    f"{OBJECTS}/Facture__c/fields/Montant__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Montant__c</fullName>
    <description>Montant de la facture avant taxes.</description>
    <inlineHelpText>Montant hors taxes, dans la devise de la facture.</inlineHelpText>
    <label>Montant HT</label>
    <precision>16</precision>
    <required>true</required>
    <scale>2</scale>
    <type>Currency</type>
""",
    ),
    f"{OBJECTS}/Facture__c/fields/Total_TTC__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Total_TTC__c</fullName>
    <formula>Montant__c * 1.2</formula>
    <formulaTreatBlanksAs>BlankAsZero</formulaTreatBlanksAs>
    <label>Total TTC</label>
    <precision>16</precision>
    <required>false</required>
    <scale>2</scale>
    <type>Currency</type>
""",
    ),
    f"{OBJECTS}/Facture__c/fields/Reference__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Reference__c</fullName>
    <caseSensitive>false</caseSensitive>
    <externalId>true</externalId>
    <label>Référence externe</label>
    <length>30</length>
    <required>false</required>
    <type>Text</type>
    <unique>true</unique>
""",
    ),
    f"{OBJECTS}/Facture__c/fields/Commentaire__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Commentaire__c</fullName>
    <label>Commentaire</label>
    <length>32768</length>
    <type>LongTextArea</type>
    <visibleLines>3</visibleLines>
""",
    ),
    f"{OBJECTS}/Facture__c/fields/Envoyee__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Envoyee__c</fullName>
    <defaultValue>false</defaultValue>
    <label>Envoyée</label>
    <type>Checkbox</type>
""",
    ),
    f"{OBJECTS}/Facture__c/fields/Statut__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Statut__c</fullName>
    <label>Statut</label>
    <required>false</required>
    <type>Picklist</type>
    <valueSet>
        <restricted>true</restricted>
        <valueSetDefinition>
            <sorted>false</sorted>
            <value>
                <fullName>Brouillon</fullName>
                <default>true</default>
                <label>Brouillon</label>
            </value>
            <value>
                <fullName>Emise</fullName>
                <default>false</default>
                <label>Émise</label>
            </value>
            <value>
                <fullName>Payee</fullName>
                <default>false</default>
                <label>Payée</label>
            </value>
            <value>
                <fullName>Annulee</fullName>
                <default>false</default>
                <label>Annulée</label>
            </value>
        </valueSetDefinition>
    </valueSet>
""",
    ),
    f"{OBJECTS}/Facture__c/fields/Motif__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Motif__c</fullName>
    <label>Motif d&apos;annulation</label>
    <required>false</required>
    <type>Picklist</type>
    <valueSet>
        <controllingField>Statut__c</controllingField>
        <restricted>true</restricted>
        <valueSetDefinition>
            <sorted>false</sorted>
            <value>
                <fullName>Erreur de saisie</fullName>
                <default>false</default>
                <label>Erreur de saisie</label>
            </value>
            <value>
                <fullName>Doublon</fullName>
                <default>false</default>
                <label>Doublon</label>
            </value>
            <value>
                <fullName>Geste commercial</fullName>
                <default>false</default>
                <label>Geste commercial</label>
            </value>
        </valueSetDefinition>
        <valueSettings>
            <controllingFieldValue>Brouillon</controllingFieldValue>
            <controllingFieldValue>Annulee</controllingFieldValue>
            <valueName>Erreur de saisie</valueName>
        </valueSettings>
        <valueSettings>
            <controllingFieldValue>Annulee</controllingFieldValue>
            <valueName>Doublon</valueName>
        </valueSettings>
        <valueSettings>
            <controllingFieldValue>Payee</controllingFieldValue>
            <controllingFieldValue>Annulee</controllingFieldValue>
            <valueName>Geste commercial</valueName>
        </valueSettings>
    </valueSet>
""",
    ),
    f"{OBJECTS}/Facture__c/recordTypes/Avoir.recordType-meta.xml": _xml(
        "RecordType",
        """
    <fullName>Avoir</fullName>
    <active>true</active>
    <label>Avoir</label>
    <picklistValues>
        <picklist>Motif__c</picklist>
        <values>
            <fullName>Erreur de saisie</fullName>
            <default>false</default>
        </values>
        <values>
            <fullName>Geste commercial</fullName>
            <default>false</default>
        </values>
    </picklistValues>
    <picklistValues>
        <picklist>Statut__c</picklist>
        <values>
            <fullName>Brouillon</fullName>
            <default>true</default>
        </values>
        <values>
            <fullName>Emise</fullName>
            <default>false</default>
        </values>
    </picklistValues>
""",
    ),
    f"{OBJECTS}/Facture__c/recordTypes/Standard.recordType-meta.xml": _xml(
        "RecordType",
        """
    <fullName>Standard</fullName>
    <active>true</active>
    <label>Facture standard</label>
    <picklistValues>
        <picklist>Motif__c</picklist>
        <values>
            <fullName>Doublon</fullName>
            <default>false</default>
        </values>
        <values>
            <fullName>Erreur de saisie</fullName>
            <default>false</default>
        </values>
    </picklistValues>
    <picklistValues>
        <picklist>Statut__c</picklist>
        <values>
            <fullName>Annulee</fullName>
            <default>false</default>
        </values>
        <values>
            <fullName>Brouillon</fullName>
            <default>true</default>
        </values>
        <values>
            <fullName>Emise</fullName>
            <default>false</default>
        </values>
        <values>
            <fullName>Payee</fullName>
            <default>false</default>
        </values>
    </picklistValues>
""",
    ),
    f"{OBJECTS}/Account/fields/Code_client__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Code_client__c</fullName>
    <caseSensitive>false</caseSensitive>
    <description>Code du client dans la comptabilité.</description>
    <externalId>true</externalId>
    <label>Code client</label>
    <length>20</length>
    <required>false</required>
    <type>Text</type>
    <unique>true</unique>
""",
    ),
    f"{OBJECTS}/Account/fields/Segment__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Segment__c</fullName>
    <label>Segment</label>
    <required>false</required>
    <type>Picklist</type>
    <valueSet>
        <restricted>true</restricted>
        <valueSetName>Segments</valueSetName>
    </valueSet>
""",
    ),
    "force-app/main/default/globalValueSets/Segments.globalValueSet-meta.xml": _xml(
        "GlobalValueSet",
        """
    <customValue>
        <fullName>PME</fullName>
        <default>false</default>
        <label>PME</label>
    </customValue>
    <customValue>
        <fullName>ETI</fullName>
        <default>false</default>
        <label>ETI</label>
    </customValue>
    <customValue>
        <fullName>Grand compte</fullName>
        <default>false</default>
        <label>Grand compte</label>
    </customValue>
    <masterLabel>Segments</masterLabel>
    <sorted>false</sorted>
""",
    ),
    f"{LOGISTICS}/objects/Livraison__c/Livraison__c.object-meta.xml": _xml(
        "CustomObject",
        """
    <deploymentStatus>Deployed</deploymentStatus>
    <description>Livraison d'une facture à son client.</description>
    <label>Livraison</label>
    <nameField>
        <label>Référence de livraison</label>
        <type>Text</type>
    </nameField>
    <pluralLabel>Livraisons</pluralLabel>
    <sharingModel>ReadWrite</sharingModel>
""",
    ),
    f"{LOGISTICS}/objects/Livraison__c/fields/Facture__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Facture__c</fullName>
    <deleteConstraint>SetNull</deleteConstraint>
    <description>Facture livrée.</description>
    <label>Facture</label>
    <referenceTo>Facture__c</referenceTo>
    <relationshipLabel>Livraisons</relationshipLabel>
    <relationshipName>Livraisons</relationshipName>
    <required>false</required>
    <type>Lookup</type>
""",
    ),
    f"{LOGISTICS}/objects/Livraison__c/fields/Date_prevue__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Date_prevue__c</fullName>
    <inlineHelpText>Date annoncée au client.</inlineHelpText>
    <label>Date prévue</label>
    <required>true</required>
    <type>Date</type>
""",
    ),
    f"{LOGISTICS}/objects/Livraison__c/fields/Zone__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Zone__c</fullName>
    <label>Zone</label>
    <required>false</required>
    <type>Picklist</type>
    <valueSet>
        <restricted>true</restricted>
        <valueSetName>Zones</valueSetName>
    </valueSet>
""",
    ),
    f"{LOGISTICS}/objects/Contact/fields/Livreur__c.field-meta.xml": _xml(
        "CustomField",
        """
    <fullName>Livreur__c</fullName>
    <defaultValue>false</defaultValue>
    <description>Ce contact reçoit les livraisons.</description>
    <label>Livreur</label>
    <type>Checkbox</type>
""",
    ),
    f"{LOGISTICS}/globalValueSets/Zones.globalValueSet-meta.xml": _xml(
        "GlobalValueSet",
        """
    <customValue>
        <fullName>Nord</fullName>
        <default>true</default>
        <label>Nord</label>
    </customValue>
    <customValue>
        <fullName>Sud</fullName>
        <default>false</default>
        <label>Sud</label>
    </customValue>
    <customValue>
        <fullName>Export</fullName>
        <default>false</default>
        <isActive>false</isActive>
        <label>Export (fermée)</label>
    </customValue>
    <masterLabel>Zones</masterLabel>
    <sorted>false</sorted>
""",
    ),
}


def sfdx_object(name: str, repo: dict[str, bytes] | None = None) -> Any:
    """L'objet `name` du dépôt d'essai, normalisé par la voie dépôt (sans passer
    par le parseur SFDX : lecture directe des fichiers de l'objet)."""
    from ossie_studio.parsers.salesforce_format import classify_family
    from ossie_studio.parsers.salesforce_metadata import object_from_metadata, parse_metadata_xml

    files = SFDX_REPO if repo is None else repo
    base = f"{OBJECTS}/{name}/"
    object_meta = None
    fields: dict[str, Any] = {}
    record_types: dict[str, Any] = {}
    for path, content in files.items():
        if not path.startswith(base):
            continue
        leaf = path.rsplit("/", 1)[-1]
        if leaf.endswith(".object-meta.xml"):
            object_meta = parse_metadata_xml(content)[1]
        elif leaf.endswith(".field-meta.xml"):
            fields[leaf.removesuffix(".field-meta.xml")] = parse_metadata_xml(content)[1]
        elif leaf.endswith(".recordType-meta.xml"):
            record_types[leaf.removesuffix(".recordType-meta.xml")] = parse_metadata_xml(content)[1]
    value_sets = {
        path.rsplit("/", 1)[-1].removesuffix(".globalValueSet-meta.xml"): parse_metadata_xml(
            content
        )[1]
        for path, content in files.items()
        if path.endswith(".globalValueSet-meta.xml")
    }
    return object_from_metadata(
        name,
        object_meta=object_meta,
        fields=fields,
        record_types=record_types,
        global_value_sets=value_sets,
        partial=classify_family(name) != "custom" or object_meta is None,
    )
