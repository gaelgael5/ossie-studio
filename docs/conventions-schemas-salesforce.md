# Conventions des schémas Salesforce

Extension des [conventions des schémas générés](conventions-schemas-generes.md) pour
les objets Salesforce (enabler docflow f8d52291). Elle dit comment un objet Salesforce
s'écrit dans `sources/<slug>/raw`, **de la même façon** qu'il vienne :

- d'une **org**, lue par l'API (extracteur d'org) ;
- d'un **dépôt SFDX** au format source, lu dans ses fichiers XML (parseur SFDX).

Il n'y a **pas un format par voie**. Les deux voies traduisent leur vocabulaire vers une
représentation commune, et un **seul** assembleur écrit le schéma :

| Rôle | Module (`ossie_studio.parsers`) |
|---|---|
| Représentation commune, assembleur, familles, validateur, partie commune | `salesforce_format` |
| Vocabulaire de l'API (`describe`) → représentation commune | `salesforce_describe` |
| Vocabulaire du XML de métadonnées → représentation commune | `salesforce_metadata` |

Tout ce que disent les conventions générales reste vrai (JSON Schema 2020-12, YAML
déterministe, clefs non standard en `x-`). Les clefs propres à Salesforce commencent par
`x-sf-` ; une notion qui existe déjà garde sa clef (`description`, `required`,
`maxLength`, `enum`, `readOnly`, `x-references`, `x-default`, `x-unique-keys`,
`x-primary-key`).

Version du format : `FORMAT_VERSION = "1"`. Elle entre dans la version de l'extracteur et
du parseur : la changer force la retransformation des objets des deux voies.

## L'objet

Un schéma par objet, nommé par son **nom d'API tel quel** : `Account.schema.yaml`,
`Facture__c.schema.yaml`.

| Clef | Sens |
|---|---|
| `$id` | `<nom d'API>.schema.yaml` |
| `title` | nom d'API de l'objet |
| `type` | `object` |
| `x-engine` | `salesforce` (c'est ce qui déclenche les règles de cette page) |
| `x-kind` | `sobject` |
| `x-sf-family` | `custom`, `standard` ou `technical` (règle ci-dessous) |
| `x-sf-label` | libellé de l'objet |
| `description` | description de l'objet, telle qu'écrite |
| `x-sf-partial` | `true` quand le dépôt ne porte qu'une partie de l'objet (voir « Objet partiel ») |
| `x-primary-key` | `[Id]` quand le schéma porte le champ `Id` (voie org) |
| `x-unique-keys` | un champ unique par entrée : `[[Reference__c]]` |
| `x-sf-record-types` | les record types (voir plus bas) |

`x-kind: sobject` et non `table` : un objet Salesforce ne se consulte pas en SQL par une
connexion de base, il n'entre donc pas dans les objets « consultables ».

### Famille (`x-sf-family`)

La famille se déduit du **nom d'API seul**, seule information que les deux voies ont en
commun (`salesforce_format.classify_family`) :

1. `technical` — objet satellite que la plateforme génère pour un autre objet, reconnu
   à son suffixe : `History`, `Share`, `Feed`, `ChangeEvent` (`AccountHistory`,
   `Facture__Share`, `CaseFeed`, `Facture__ChangeEvent`). Le suffixe seul ne suffit
   pas (`Share` n'est pas technique).
2. `custom` — objet créé dans l'org, reconnu au suffixe `__` suivi de minuscules :
   `__c`, mais aussi `__mdt` (type de métadonnées personnalisées), `__e` (événement de
   plateforme), `__b` (big object), `__x` (objet externe), `__kav`.
3. `standard` — tout le reste (`Account`, `Contact`, `User`…).

La règle 1 passe avant la règle 2. Un objet personnalisé dont le nom contient un de ces
mots reste `custom` (`Market_Share__c`).

## Les champs

Chaque champ est une propriété, nommée par son nom d'API.

| Clef | Sens | API (`describe`) | XML (`CustomField`) |
|---|---|---|---|
| `x-sf-type` | type normalisé, **obligatoire** (table ci-dessous) | `type`, `extraTypeInfo`… | `<type>` |
| `type`, `format` | type JSON Schema déduit de `x-sf-type` | | |
| `x-sf-label` | libellé | `label` | `<label>` |
| `description` | description, telle qu'écrite | Tooling API (`describe` ne la porte pas) | `<description>` |
| `x-sf-help-text` | texte d'aide, tel qu'écrit | `inlineHelpText` | `<inlineHelpText>` |
| `maxLength` | longueur (types texte seulement, hors formule) | `length` | `<length>` |
| `x-sf-precision`, `x-sf-scale` | nombre de chiffres, dont décimales (`number`, `currency`, `percent`) | `precision`, `scale` | `<precision>`, `<scale>` |
| `required` (liste de l'objet) | une valeur doit être fournie à la création | `nillable: false` et `defaultedOnCreate: false` | `<required>true`, ou master-detail |
| `x-unique-keys` (objet) | valeur unique | `unique` | `<unique>` |
| `x-sf-external-id` | identifiant externe | `externalId` | `<externalId>` |
| `x-sf-formula` | formule, telle qu'écrite ; le champ est `readOnly` | `calculatedFormula` | `<formula>` |
| `x-default` | valeur par défaut, sous forme de formule (hors picklist et formule) | `defaultValueFormula`, sinon `defaultValue` | `<defaultValue>` |
| `x-sf-name-field` | `true` sur le champ nom de l'objet | `nameField` | `<nameField>` de l'objet (champ `Name`) |
| `x-sf-compound-field` | champ composé dont celui-ci est un composant | `compoundFieldName` | — |
| `readOnly` | champ calculé par l'org (formule, numéro automatique, récapitulatif de cumul) | | |

Les textes libres (description, texte d'aide, formule) sont repris tels quels, aux fins
de ligne près (`\r\n` devient `\n`) et sans blancs de bord.

### Table des types

`x-sf-type` est le même quel que soit le vocabulaire d'origine.

| `x-sf-type` | JSON Schema | API (`type` de `describe`) | XML (`<type>`) |
|---|---|---|---|
| `id` | `string` | `id` | — |
| `text` | `string` | `string` | `Text` |
| `textarea` | `string`, `maxLength: 255` | `textarea`, longueur ≤ 255 | `TextArea` |
| `long-textarea` | `string` | `textarea`, longueur > 255 | `LongTextArea` |
| `rich-textarea` | `string`, `contentMediaType: text/html` | `textarea` + `extraTypeInfo: richtextarea` | `Html` |
| `encrypted-text` | `string` | `encryptedstring` | `EncryptedText` |
| `email` | `string`, `format: email` | `email` | `Email` |
| `phone` | `string` | `phone` | `Phone` |
| `url` | `string`, `format: uri` | `url` | `Url` |
| `autonumber` | `string` | `string` + `autoNumber: true` | `AutoNumber` |
| `picklist` | `string`, `enum` | `picklist` | `Picklist` |
| `multipicklist` | `string` (valeurs séparées par `;`) | `multipicklist` | `MultiselectPicklist` |
| `combobox` | `string` | `combobox` | — |
| `checkbox` | `boolean` | `boolean` | `Checkbox` |
| `number` | `number` | `double` | `Number` |
| `integer` | `integer` | `int` | — |
| `long` | `integer` | `long` | — |
| `currency` | `number` | `currency` | `Currency` |
| `percent` | `number` | `percent` | `Percent` |
| `date` | `string`, `format: date` | `date` | `Date` |
| `datetime` | `string`, `format: date-time` | `datetime` | `DateTime` |
| `time` | `string`, `format: time` | `time` | `Time` |
| `lookup` | `string` | `reference` | `Lookup`, `Hierarchy` |
| `master-detail` | `string` | `reference` + `relationshipOrder` renseigné | `MasterDetail` |
| `external-lookup` | `string` | `reference` + `extraTypeInfo: externallookup` | `ExternalLookup` |
| `indirect-lookup` | `string` | `reference` + `extraTypeInfo: indirectlookup` | `IndirectLookup` |
| `metadata-relationship` | `string` | — | `MetadataRelationship` |
| `geolocation` | `object` | `location` | `Location` |
| `address` | `object` | `address` | `Address` |
| `summary` | (pas de `type`) | champ personnalisé `calculated` sans formule | `Summary` |
| `base64` | `string`, `contentEncoding: base64` | `base64` | — |
| `anytype` | (pas de `type`) | `anyType` | — |
| `complex` | (pas de `type`) | `complexvalue`, `json` | — |
| `other` | (pas de `type`) | type inconnu | type inconnu |

- Un champ **formule** porte le type de son résultat (`Currency` → `currency`) et
  `x-sf-formula`.
- Un **récapitulatif de cumul** (`summary`) n'a pas de `type` : le dépôt ne connaît pas
  le type du résultat, qui dépend d'un champ d'un autre objet.
- Un type que ni l'une ni l'autre table ne connaît donne `other`, avec le type d'origine
  dans `x-sf-raw-type` : l'objet reste lisible, rien n'est refusé.

### Relations

Une relation s'écrit avec `x-references`, comme une clé étrangère SQL :

```yaml
Compte__c:
  type: string
  x-references:
    column: Id
    table: Account
  x-sf-on-delete: cascade
  x-sf-relationship-name: Factures__r
  x-sf-type: master-detail
```

- `table` : nom d'API de l'objet visé ; `column` : `Id`. Une relation **polymorphe**
  (plusieurs objets visés, `WhatId`) donne une **liste** triée par nom d'objet.
- `x-sf-type` dit la nature : `lookup`, `master-detail`, `external-lookup`,
  `indirect-lookup`.
- `x-sf-relationship-name` : nom de la relation **enfant**, celui qu'on écrit dans une
  sous-requête depuis le parent (`Factures__r`). Dans le XML c'est `<relationshipName>`
  (complété de `__r` pour un champ personnalisé) ; par l'API il se lit dans
  `childRelationships` de l'objet parent.
- `x-sf-on-delete` : `cascade` (master-detail, ou lookup qui supprime), `restrict`
  (suppression du parent refusée), `set-null` (lookup vidé). API : `cascadeDelete`,
  `restrictedDelete` ; XML : `<deleteConstraint>`, `cascade` pour un master-detail. Sur
  un champ standard, la clef n'apparaît que si l'API signale `cascade` ou `restrict`.

### Picklists

```yaml
Motif__c:
  enum: [Erreur de saisie, Doublon, Geste commercial]
  type: string
  x-sf-controlling-field: Statut__c
  x-sf-restricted: true
  x-sf-type: picklist
  x-sf-values:
  - controllingValues: [Annulee, Brouillon]
    label: Erreur de saisie
    value: Erreur de saisie
```

- `x-sf-values` : les valeurs dans l'ordre déclaré. Pour chacune : `value` (nom d'API),
  `label`, `active: false` si elle est inactive, `default: true` si c'est la valeur par
  défaut.
- `enum` : les valeurs **actives** d'une picklist à choix unique. Une picklist non
  restreinte accepte d'autres valeurs par l'API : seule `x-sf-restricted: true` dit que
  la liste est fermée.
- Picklist **dépendante** : `x-sf-controlling-field` nomme le champ de contrôle, et
  chaque valeur porte `controllingValues`, les valeurs du champ de contrôle pour
  lesquelles elle est proposée (triées ; `true` / `false` quand le champ de contrôle
  est une case à cocher). Par l'API, c'est le champ de bits `validFor` décodé.
- Une picklist sur un **jeu de valeurs global** porte les valeurs du jeu, comme si elles
  étaient les siennes : par l'API on ne sait pas qu'elles viennent d'un jeu global.
- Une picklist **standard** lue dans un dépôt n'a pas de valeurs (elles sont dans un jeu
  de valeurs standard, que le parseur ne lit pas) : ni `enum` ni `x-sf-values`.

### Record types

```yaml
x-sf-record-types:
- active: true
  label: Avoir
  name: Avoir
  picklists:
    Statut__c:
      default: Brouillon
      values: [Brouillon, Emise]
```

Liste triée par nom d'API. Pour chaque record type : `name` (nom d'API), `label`,
`active`, et `picklists` : par champ picklist, les `values` autorisées (triées) et la
valeur par `default`. Le record type « Principal » de l'API n'est pas écrit (c'est
l'absence de record type).

## Objet partiel (`x-sf-partial`)

Un dépôt SFDX ne porte d'un objet standard que ce que l'équipe y a ajouté : ses champs
personnalisés, ses record types. Le schéma le dit par `x-sf-partial: true` : l'absence
d'un champ n'y signifie pas que le champ n'existe pas. Un objet personnalisé dont le
dépôt n'a pas le fichier `<Objet>.object-meta.xml` est partiel lui aussi.

La voie org n'écrit jamais `x-sf-partial` : elle décrit l'objet entier, tel que
l'utilisateur de la collecte le voit.

## Voie dépôt : le parseur `sfdx`

Le parseur `sfdx` (`parsers/sfdx.py`) se choisit dans le manifeste d'une source Git,
comme les parseurs de code. Il ne fait que lire des fichiers : il n'exécute aucun outil
Salesforce et n'appelle aucune org.

Ce qu'il lit, au **format source SFDX** :

| Fichier | Ce qu'il apporte |
|---|---|
| `objects/<Objet>/<Objet>.object-meta.xml` | l'objet : libellé, description, champ nom |
| `objects/<Objet>/fields/<Champ>.field-meta.xml` | un champ |
| `objects/<Objet>/recordTypes/<Nom>.recordType-meta.xml` | un record type et ses valeurs de picklist |
| `globalValueSets/<Jeu>.globalValueSet-meta.xml` | les valeurs d'une picklist qui nomme ce jeu |

Les autres métadonnées d'un objet (vues de liste, règles de validation, mises en
page…) ne sont pas lues.

**Dossiers de paquets.** Ils viennent de `sfdx-project.json` (`packageDirectories`) ;
un fichier hors de ces dossiers n'est pas lu. Sans `sfdx-project.json`, tout dossier
`objects/` du dépôt est lu. Un objet réparti sur plusieurs dossiers de paquets donne
**un** schéma ; un même champ défini dans deux dossiers est un doublon, signalé.

**Un objet = plusieurs fichiers.** Le manifeste technique (`manifest-sfdx.yaml`) garde
un checksum par fichier ; chaque fichier d'un objet a le schéma de l'objet pour
destination. Un fichier modifié, ajouté ou retiré retransforme l'objet entier, et lui
seul. Un jeu de valeurs global n'a pas de destination : quand il change, les objets qui
le nomment sont retransformés. Le dossier d'un objet supprimé, son schéma part.

**Ce qui est signalé** dans le compte rendu, une ligne par objet, sur le fichier en
cause ; les autres objets sont produits, et l'objet en cause garde son dernier schéma :

| Cause | Cas |
|---|---|
| `xml_invalid` | fichier XML mal formé, ou porteur d'une entité ou d'une DTD |
| `global_value_set_missing` | une picklist nomme un jeu de valeurs absent du dépôt |
| `global_value_set_unreadable` | une picklist nomme un jeu de valeurs illisible |
| `sfdx_duplicate` | un composant défini deux fois (deux dossiers de paquets) |
| `sfdx_project_invalid` | `sfdx-project.json` illisible (tous les dossiers `objects/` sont alors lus) |

Le **format métadonnées historique** (`objects/<Objet>.object`, `package.xml`) n'est
pas lu : il est reconnu et signalé par un avertissement (`sfdx_metadata_format`), sans
erreur.

### Classes Apex du même dépôt

Les classes Apex (`.cls`) du dépôt sont lues par un autre parseur, `apex`, décrit
dans [Conventions des schémas générés](conventions-schemas-generes.md) : ce sont
des objets de code (`x-language: apex`), pas des objets Salesforce. Collectées dans
la **même source** que les objets, leurs références pointent vers eux quelle que
soit la casse du code : un champ `account` ou `ACCOUNT` d'une classe donne
`$ref: Account.schema.yaml`. Un objet que le dépôt ne définit pas se relie à
celui d'une **org collectée à part** (extracteur `salesforce`, ticket 590c6db9) :
`$ref` + `x-ref-source: <slug de l'org>`, en gardant `x-unresolved-type`. L'org est
celle déclarée sur la source Git (`salesforce_org`), sinon la seule de l'espace.
Détail dans [Conventions des schémas générés](conventions-schemas-generes.md),
« Références et héritage ».

## Voie org : l'extracteur `salesforce`

L'extracteur `salesforce` (`sources/salesforce_org.py` pour la lecture,
`sources/salesforce_extract.py` pour la transformation) collecte une **source de type
`salesforce`**, branchée sur une connexion Salesforce (compte technique ou connexion
utilisateur). Il lit la structure de **tous** les objets que l'utilisateur de la
connexion voit — personnalisés, standard, techniques — et **jamais un enregistrement**.
Aucun filtre à la collecte : le tri se fait en curation.

**Manifeste de la source.** Pas de base ni de schéma ; deux réglages facultatifs :

| Clé | Rôle | Défaut |
|---|---|---|
| `quota_reserve_percent` | part du quota d'API de l'org que la collecte laisse libre (entier, 0 à 100) | `10` |
| `record_type_values` | lire, par record type, les valeurs de picklist autorisées | `true` |

**Ce qui est appelé**, et rien d'autre (version d'API : celle de la connexion) :

| Appel | Ce qu'il apporte | Coût |
|---|---|---|
| `GET /sobjects` | la liste des objets | 1 appel |
| `GET /tooling/query` sur `CustomObject` et `CustomField` | les descriptions (`describe` ne les porte pas) | 1 appel par page de 2 000 lignes |
| `POST /composite` groupant des `GET /sobjects/<Objet>/describe` | la description de chaque objet | 1 appel pour 25 objets |
| `POST /tooling/composite` groupant des `GET /tooling/sobjects/RecordType/<id>` | les valeurs de picklist par record type | 1 appel pour 25 record types |

Le `POST` de la ressource *composite* ne fait que grouper des lectures. Pour une org de
800 objets et 100 record types : 1 + 2 + 32 + 4, soit une quarantaine d'appels au lieu
de 900. Les appels sont émis un par un, jamais en parallèle.

**Quota.** Chaque réponse porte l'usage du quota de l'org sur 24 heures
(`Sforce-Limit-Info`). Avant chaque appel, si ce qu'il reste est passé sous la réserve,
la collecte s'arrête ; elle s'arrête de la même façon si Salesforce refuse un appel pour
limite atteinte (`REQUEST_LIMIT_EXCEEDED`). Ce qui a été lu **en entier** est écrit ;
les autres objets sont « en attente » dans la table de travail et **gardent leur dernier
schéma**. La collecte suivante lit d'abord les objets jamais collectés : elle reprend
sans tout refaire. Le compte rendu dit les appels consommés, le quota restant, l'arrêt
et le nombre d'objets en attente.

**Manifeste technique** (`manifest-salesforce.yaml`). `source` vaut le nom d'API de
l'objet. Le checksum est calculé sur la description **normalisée** de l'objet — ordre
stable des champs, des valeurs et des record types, ni horodatage ni adresse : un objet
dont la structure n'a pas changé n'est pas retransformé. La version inscrite réunit
celle de l'extracteur, celle du format et la **version d'API** de la connexion
(`1.0-format1-api68.0`) : en changer une retransforme tous les objets. Un objet qui
n'est plus dans l'org perd son schéma.

**Jeton.** Un jeton d'accès échu en cours de collecte est redemandé **une fois**. S'il
est refusé encore (accès révoqué), la collecte s'arrête sans rien écrire, la connexion
passe en erreur et l'écran demande de la reconnecter (`sf_reconnect_required`).

**Ce qui est signalé** dans le compte rendu :

| Cause | Cas | Effet |
|---|---|---|
| `sf_describe_refused` | l'utilisateur de la connexion ne peut pas décrire l'objet | erreur sur l'objet ; il garde son dernier schéma, les autres continuent |
| `sf_quota_reserved` | objet non lu : la réserve de quota est atteinte | « en attente » ; il garde son dernier schéma |
| `sf_quota_exhausted` | objet non lu : Salesforce a refusé un appel (limite atteinte) | « en attente » ; il garde son dernier schéma |
| `sf_record_type_values_unread` | les valeurs d'un record type n'ont pas pu être lues | avertissement ; l'objet est écrit sans elles |
| `sf_descriptions_unread` | la Tooling API refuse les descriptions | avertissement ; les objets sont écrits sans elles |
| `sf_composite_unavailable` | l'org refuse la ressource *composite* | avertissement ; une description par appel |
| `sf_quota_unknown` | l'org ne communique pas l'usage de son quota | avertissement ; la réserve n'est pas surveillée |

**Limites connues.**

- Une relation n'a son `x-sf-relationship-name` que si l'objet **parent** a été lu
  dans la même collecte (c'est lui qui nomme la relation). Après un arrêt sur quota, il
  arrive à la collecte qui lit le parent.
- Deux objets personnalisés de même nom et de suffixes différents (`Facture__c` et
  `Facture__mdt`) ne se départagent pas dans la Tooling API : aucun des deux ne reçoit
  de description.
- La réutilisation « si non modifié depuis » (`If-Modified-Since`) n'est pas employée :
  groupée par 25, elle n'économiserait aucun appel, et elle ne couvre ni les
  descriptions ni les valeurs par record type.

## Ce que le validateur refuse

`validate_schema` applique ces règles à tout schéma qui porte `x-engine: salesforce`.
La collecte signale alors l'objet et la règle, et n'écrit pas le schéma.

| Règle | Cas |
|---|---|
| `sf_identity` | pas de `title`, ou `$id` différent de `<title>.schema.yaml` |
| `sf_family_missing` | pas de `x-sf-family` |
| `sf_family_invalid` | `x-sf-family` hors de `custom`, `standard`, `technical` |
| `sf_type_missing` | un champ sans `x-sf-type` |
| `sf_type_invalid` | `x-sf-type` hors de la table des types |
| `sf_values_invalid` | `x-sf-values` mal formé, ou valeur en double |
| `sf_record_type_invalid` | `x-sf-record-types` mal formé, nom en double, picklist citée qui n'en est pas une |
| `sf_record_type_unknown_value` | un record type cite une valeur que la picklist ne déclare pas |

La valeur citée par un record type n'est vérifiée que si le schéma déclare les valeurs
du champ : un objet partiel ne porte pas ses picklists standard.

## Partie commune aux deux voies

Pour un même objet, les deux voies ne savent pas tout dire. `common_part(schema)` rend
ce qu'elles écrivent **à l'identique, octet pour octet** ; c'est la base des tests
croisés et de la future comparaison org ↔ dépôt :

- les champs personnalisés (`*__c`) et, pour un objet personnalisé, son champ nom ;
- les record types ;
- le libellé et la description d'un objet personnalisé.

Hors partie commune :

| Écart | Raison |
|---|---|
| Champs standard et système (`Id`, `CreatedDate`, `Industry`…), `x-primary-key` | le dépôt ne les porte pas |
| Composants d'un champ composé (`BillingStreet`, `Position__Latitude__s`) | propres à l'API |
| `x-sf-partial` | propre au dépôt |
| Libellé et description d'un objet standard | le dépôt ne les porte pas |
| Valeurs **inactives** d'une picklist | l'API peut ne pas les rendre toutes |

Limites connues, à l'intérieur de la partie commune (non vérifiées sur une org réelle) :

- l'API rend les **libellés** dans la langue de l'utilisateur de la collecte ; si l'org
  a des traductions, ils peuvent différer de ceux du dépôt ;
- l'API ne rend que ce que l'**utilisateur de la collecte** a le droit de voir : un
  champ masqué par la sécurité au niveau du champ manque à la voie org ;
- un champ `metadata-relationship` (types de métadonnées personnalisées) n'est reconnu
  comme tel que dans le dépôt ;
- une picklist triée par ordre alphabétique dans le dépôt (`<sorted>true`) est triée par
  libellé ; l'ordre exact de l'API n'a pas été comparé.

## Lecture par l'Explorateur et la Curation

Rien n'a changé dans ces écrans : un objet Salesforce s'y lit avec les clefs qu'ils
connaissent déjà (`title`, `x-kind`, `description`, `properties`, `type`, `enum`,
`required`, `x-references`). Les clefs `x-sf-*` se lisent dans le YAML de l'objet.

À savoir : en Curation, un asset retenu garde ses clefs `x-` quand le brut change
(règle générale des assets) ; ses clefs standard (`type`, `enum`, `maxLength`,
`description`) suivent le brut.

## Exemple complet : objet personnalisé

`Facture__c` : numéro automatique, master-detail vers `Account`, lookup vers `Contact`,
picklist dépendante (`Motif__c` dépend de `Statut__c`), formule, deux record types. Tel
que le produit la voie dépôt ; la voie org ajoute les champs système (`Id`,
`CreatedDate`…) et `x-primary-key`.

<!-- exemple: Facture__c -->
```yaml
$id: Facture__c.schema.yaml
description: Facture émise à un client.
properties:
  Commentaire__c:
    maxLength: 32768
    type: string
    x-sf-label: Commentaire
    x-sf-type: long-textarea
  Compte__c:
    description: Client facturé.
    type: string
    x-references:
      column: Id
      table: Account
    x-sf-label: Compte
    x-sf-on-delete: cascade
    x-sf-relationship-name: Factures__r
    x-sf-type: master-detail
  Contact__c:
    type: string
    x-references:
      column: Id
      table: Contact
    x-sf-label: Contact de facturation
    x-sf-on-delete: set-null
    x-sf-relationship-name: Factures__r
    x-sf-type: lookup
  Envoyee__c:
    type: boolean
    x-default: 'false'
    x-sf-label: Envoyée
    x-sf-type: checkbox
  Montant__c:
    description: Montant de la facture avant taxes.
    type: number
    x-sf-help-text: Montant hors taxes, dans la devise de la facture.
    x-sf-label: Montant HT
    x-sf-precision: 16
    x-sf-scale: 2
    x-sf-type: currency
  Motif__c:
    enum:
    - Erreur de saisie
    - Doublon
    - Geste commercial
    type: string
    x-sf-controlling-field: Statut__c
    x-sf-label: Motif d'annulation
    x-sf-restricted: true
    x-sf-type: picklist
    x-sf-values:
    - controllingValues:
      - Annulee
      - Brouillon
      label: Erreur de saisie
      value: Erreur de saisie
    - controllingValues:
      - Annulee
      label: Doublon
      value: Doublon
    - controllingValues:
      - Annulee
      - Payee
      label: Geste commercial
      value: Geste commercial
  Name:
    readOnly: true
    type: string
    x-sf-label: Numéro
    x-sf-name-field: true
    x-sf-type: autonumber
  Reference__c:
    maxLength: 30
    type: string
    x-sf-external-id: true
    x-sf-label: Référence externe
    x-sf-type: text
  Statut__c:
    enum:
    - Brouillon
    - Emise
    - Payee
    - Annulee
    type: string
    x-sf-label: Statut
    x-sf-restricted: true
    x-sf-type: picklist
    x-sf-values:
    - default: true
      label: Brouillon
      value: Brouillon
    - label: Émise
      value: Emise
    - label: Payée
      value: Payee
    - label: Annulée
      value: Annulee
  Total_TTC__c:
    readOnly: true
    type: number
    x-sf-formula: Montant__c * 1.2
    x-sf-label: Total TTC
    x-sf-precision: 16
    x-sf-scale: 2
    x-sf-type: currency
required:
- Compte__c
- Montant__c
title: Facture__c
type: object
x-engine: salesforce
x-kind: sobject
x-sf-family: custom
x-sf-label: Facture
x-sf-record-types:
- active: true
  label: Avoir
  name: Avoir
  picklists:
    Motif__c:
      values:
      - Erreur de saisie
      - Geste commercial
    Statut__c:
      default: Brouillon
      values:
      - Brouillon
      - Emise
- active: true
  label: Facture standard
  name: Standard
  picklists:
    Motif__c:
      values:
      - Doublon
      - Erreur de saisie
    Statut__c:
      default: Brouillon
      values:
      - Annulee
      - Brouillon
      - Emise
      - Payee
x-unique-keys:
- - Reference__c
```

## Exemple : objet standard partiel

`Account` tel qu'un dépôt SFDX le porte : deux champs personnalisés, dont une picklist
sur le jeu de valeurs global `Segments`.

<!-- exemple: Account -->
```yaml
$id: Account.schema.yaml
properties:
  Code_client__c:
    description: Code du client dans la comptabilité.
    maxLength: 20
    type: string
    x-sf-external-id: true
    x-sf-label: Code client
    x-sf-type: text
  Segment__c:
    enum:
    - PME
    - ETI
    - Grand compte
    type: string
    x-sf-label: Segment
    x-sf-restricted: true
    x-sf-type: picklist
    x-sf-values:
    - label: PME
      value: PME
    - label: ETI
      value: ETI
    - label: Grand compte
      value: Grand compte
title: Account
type: object
x-engine: salesforce
x-kind: sobject
x-sf-family: standard
x-sf-partial: true
x-unique-keys:
- - Code_client__c
```
