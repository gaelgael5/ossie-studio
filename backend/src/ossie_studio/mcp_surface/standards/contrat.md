# Contracts space (contrat, contrat_version, contrat_document)

A contract is **an API and its versions**, in one format: `openapi` (OpenAPI 3.x), `graphql`
(SDL, or a JSON introspection result), `wsdl` (WSDL 1.1) or `avro` (an `.avsc` schema or an
`.avpr` protocol, JSON; the IDL `.avdl` is not read) — or **a files contract** (`fichiers`)
or **a messages contract** (`messages`), written in Ossie (see « Files contracts » and
« Messages contracts » below). It lives in the Contracts space and is
filed in a **domain** (required): its files are named flat under `contrats/`, prefixed with
the domain and the key in lowercase (`contrats/<domain>.<key>.contrat.yaml`,
`<domain>.<key>.<version>.version.<ext>`, `<domain>.<key>.<document>.document.md`…);
Ossie computes every path from the identity and the domain (a given `path` is refused). Writing needs the capability `contrats:write`, reading `contrats:read`.

A version is either **a file deposited in the contract** (kept as it is under `versions/`), or
**a contract found by the collection in a Git source**, which **stays in raw**: the contract
points to it (`source` + `chemin`, its path in the repository) and follows each collection —
nothing is copied. A deposited file produces nothing in raw.

A **Swagger 2.0** file (deposited or read by URL) in an `openapi` contract is converted to
OpenAPI 3.0: the conversion is the version's file (`fichier`), and the received file is kept
as it is (`<domain>.<key>.<version>.swagger2.<ext>`; `versions/swagger2/<version>.<ext>` as
`original` in the manifest). A Swagger 2.0 that cannot be converted is refused (`contract_version_malformed`).

## contrat — the manifest

Identity: `key` (capitals, digits, hyphens, e.g. `CTR-COMMANDES`; unique among all contracts,
whatever their domain; frozen — a Flow relationship refers to it). Content — the manifest,
plus its domain:

```yaml
domaine: ventes                 # required when creating: a free label, slugified (« Ventes
                                # en ligne » → ventes-en-ligne); not stored in the manifest
cle: CTR-COMMANDES
nom: API Commandes
description: |                  # optional, Markdown: what the API is for, who uses it
  Les commandes passées en ligne, pour la logistique et la facturation.
format: openapi                 # openapi | graphql | wsdl | avro | fichiers | messages, frozen
versions:
  - version: v1
    fichier: versions/v1.yaml   # deposited (written by contrat_version / deposit_contract)
  - version: v2
    source: depot-commandes     # exposed from raw: a contract collected in a Git source
    chemin: api/v2/openapi.yaml
documents:
  - cle: fonctionnel
    sujet: Ce que fait l'API et pour qui      # written (text: contrat_document)
  - cle: migration-v2
    sujet: Passer de la v1 à la v2
    version: v2                               # optional: a version of the contract
  - cle: readme-depot
    sujet: README du dépôt
    source: depot-commandes                   # marked from raw: a collected markdown
    chemin: docs/README.md
  - cle: catalogue
    sujet: Catalogue imprimable
    fichier: Catalogue 2027.pdf               # attached file: uploaded on the screen, kept as is
```

- Version name: lowercase, digits, dots, hyphens; unique. A version exposed from raw must
  exist in raw (`contract_version_raw_missing`, `contract_version_source_missing`) and be of the
  contract's format (`contract_version_format_mismatch`); find collected contracts with
  `list_documents(document_type: schema_raw)` or the raw explorer. A deposited version is
  added with `contrat_version` (or `deposit_contract`), not by writing `fichier` here.
- Document key: lowercase, digits, hyphens; unique, frozen. Adding a written document to the
  list creates its (empty) file; its text is then written with `contrat_document`.
- Attached file (`fichier`: its original name): any type, 10 MB at most, uploaded on the
  contract's page and stored as is (`<domain>.<key>.<document>.piece-jointe.<ext>`). It cannot be
  uploaded here: a `fichier` whose file does not exist is refused
  (`contract_document_file_missing`). Keep its entry unchanged when you rewrite the manifest;
  removing it from the list deletes its file, as « Retirer » does on the screen. The PDF of a
  version lists attached files by name; the public page offers them for download.
- Domain: read gives it (`domaine`, from the file name). Omitted on update, the contract
  stays where it is; another domain moves it (all its files are renamed, the content does not
  change). An empty domain is refused (`contract_domain_invalid`).
- Deleting a `contrat` deletes all its files, never anything in raw.

Example — create a contract and deposit its v1, in one `write_documents` call:

```yaml example
- document_type: contrat
  identity: {key: CTR-COMMANDES}
  content:
    domaine: ventes
    cle: CTR-COMMANDES
    nom: API Commandes
    format: openapi
    documents:
      - cle: fonctionnel
        sujet: Ce que fait l'API et pour qui
- document_type: contrat_version
  identity: {key: CTR-COMMANDES, version: v1}
  content: |
    openapi: 3.0.3
    info: {title: Commandes, version: 1.0.0}
    paths:
      /commandes:
        get:
          responses:
            "200": {description: Les commandes}
```

The document `fonctionnel` now exists, empty: read it (`read_document`, type
`contrat_document`) and write its text with the version it gives.

## contrat_version — a version's file

Identity: `key` and `version`. Reading gives the file as it is (deposited, or the copy the
collection keeps in raw). Writing **deposits** a file (text) in the contract's format — same
analysis and refusals as the screen: another format is refused
(`contract_version_format_mismatch`), a malformed file too (`contract_version_malformed`); a new
version is created, an existing deposited version is replaced; a version exposed from raw is not
replaced (`contract_version_not_deposited`). Deleting removes the version (a deposited file is
deleted; an exposed version only leaves the contract, raw is untouched).

The actions `deposit_contract` (never replaces: remove first) and `remove_contract` do the same.

`expose_contract` adds a version exposed from raw (`source`, `path`), like the screen: without
`contrat` nor `name`, the source's naming rule gives them and an existing contract of the same
format carrying the computed key receives the version; otherwise a contract is created in
`domain`.

`associate_contracts` associates contracts of the same format, like « Associer » on the screen:
`kept` stays, the other contracts are absorbed and deleted. Call it with `plan_only` first: the
plan lists each version, document and schema taken (`added`, `same`: skipped, `replaces`: a
different content under the same reference, written only with `confirm_replacements`) and the
cartography objects whose links are repointed. The kept manifest records the absorbed keys in
`remplace` (a public link of an absorbed contract then serves the kept one, once published); do
not edit this list by hand.

## contrat_document — a document's text

Identity: `key` and `document`. Content: the markdown text. The document must be in the
manifest's `documents` (`contract_document_not_found`); a document marked from raw is read here
but not written (`contract_document_not_written`). An attached file is never returned as text:
the read gives its name and size, and it is not written here either.

## Versions by URL

A deposited version may keep the URL its copy was read from:

```yaml
versions:
  - version: "1.2.0"
    fichier: versions/1.2.0.json
    url: https://api.example.com/v3/api-docs
    recupere_le: "2026-12-04T10:00:00Z"   # date of the last retrieval
```

The copy is always kept in the contract (publishing never depends on the remote server) and is
never updated automatically. The action `deposit_contract_from_url` (contract, version, url;
`schema_key` for a schema version) has the server read the URL directly, without
authentication: a Swagger UI page that loads one contract is followed. A protected URL
(sign-in portal, 401/403, an HTML page that is not a contract) is refused and nothing is
written (`contract_url_protected`): only a person can open it in a browser and deposit the
file. Addresses of internal networks are not read (`contract_url_forbidden`).

## Additional schemas of an operation

A generic operation (e.g. `POST /messages` with a free-form body) can carry the schemas of the
messages that really go through it, declared in the manifest:

```yaml
schemas:
  - cle: commande-creee                 # lowercase, digits, hyphens; unique, frozen
    nom: Commande créée
    operation: POST /messages           # an operation of the contract (same notation as Flows)
    format: json-schema                 # json-schema | avro | xsd | protobuf
    reconnaissance: "typeEvenement = COMMANDE_CREEE"   # optional free text, never interpreted
    versions:                           # their own versions, independent of the contract's
      - version: "1.0"
        fichier: schemas/commande-creee/1.0.json
```

- Adding a schema to the list needs an operation of the contract
  (`contract_schema_operation_unknown`); a schema whose operation later disappears is only
  signalled, it stays. Removing a schema from the list deletes its files.
- A schema version's file is written with the document type `contrat_schema_version`
  (identity `key`, `schema`, `version`; content: the file as text), not by writing `fichier`
  here. JSON Schema is checked against its meta-schema (`contract_schema_content_invalid`);
  other formats are not analysed.
- A schema used by several contracts is duplicated in each: there is no shared catalogue.

## Files contracts (format `fichiers`)

A **files contract** describes files exchanged between parties (CSV-like files with a
separator): several files, their columns, value lists, and optionally a **controlling column**
whose value decides, line by line, which party emits it and what the other columns may hold. It
is **written in Ossie**: nothing is deposited (`contract_version_not_depositable`), and only the
**latest** version is written; the older ones are frozen (`contract_version_frozen`).

1. Create the contract with `write_documents` (document type `contrat`, `format: fichiers`, no
   `versions`).
2. `create_files_contract_version` (e.g. `1.0`): the first version is empty; a next version is a
   full copy of the latest one, which becomes frozen.
3. `write_files_contract`: add or replace, **in one call**, `parties`, `listes` and whole
   `fichiers` (a file with all its columns and rules). What is not given is kept; nothing is ever
   removed by it. Remove with `remove_files_contract_items` (files, lists, parties, by key).
4. `set_files_contract_version_note`: what changed in the version, for the partners.

Read with `read_document`: document type `contrat` for the versions (`note`, `mis_a_jour_le`), and
`contrat_version` for a version's content, in **the same shape** as `write_files_contract`
writes. Same checks and refusal codes as the screen (`contract_files_…`); the first blocking
problem refuses the whole call and nothing is written; the message says what to fix. A file
without columns is only reported (`contract_files_file_no_column`). Replaying a write changes
nothing.

The content of a version — `parties`, `listes`, `fichiers` (an invented example):

```yaml
parties:
  - cle: partie-a                 # lowercase, digits, hyphens; frozen
    nom: Partie A
  - cle: partie-b
    nom: Partie B
listes:
  - cle: type-ligne
    nom: Type de ligne
    valeurs:
      - valeur: TYPE_1
        description: Ligne d'ouverture
      - valeur: TYPE_2
  - cle: codes
    nom: Codes
    valeurs: [{valeur: C1}, {valeur: C2}, {valeur: C3}]
fichiers:
  - cle: fichier-b                # frozen: Flows of the map point to it
    nom: FICHIER_B
    emetteurs: [partie-a, partie-b]
    modele_nom: FICHIER_B_<AAAAMMJJ>_<NNN>.csv
    forme:
      type: separateur            # the only shape today
      separateur: ","             # "\t" for a tab
      encodage: utf-8
      bom: true
      entete: true                # first line = column names
      guillemet: '"'
      echappement: '"'            # one character each
    colonnes:                     # in order: the column number follows the order
      - nom: TypeLigne
        type: texte               # texte | entier | decimal | date | date-heure | booleen
        longueur: 20
        obligation: obligatoire   # default obligation: obligatoire | facultative | vide
        liste: type-ligne
      - nom: Code
        type: texte
        obligation: facultative
        liste: codes
      - nom: Attributs            # a column holding a list of key-value pairs
        type: texte
        obligation: facultative
        plusieurs:
          separateur: "|"
          paire: "="              # omit for plain values (V1|V2)
          cles:
            - {cle: CLE_A, type: texte, liste: codes}
            - {cle: CLE_B, type: decimal}
            - {cle: CLE_C, type: texte, format: "[A-Z]{2}[0-9]{4}"}
    commande: TypeLigne           # optional: the controlling column (it needs a list)
    regles:                       # one per value of its list
      - valeur: TYPE_2
        emetteur: partie-b
        colonnes:                 # only what changes for this value
          - colonne: Code
            obligation: obligatoire
            valeurs: [C1, C2]     # allowed values, from the column's list
          - colonne: Attributs
            cles: [CLE_A]         # allowed keys, from the column's catalog
```

- A rule cites a column of the file (`contract_files_rule_column_unknown`) and a value of the
  controlling column's list (`contract_files_rule_value_unknown`); its allowed values belong to
  the column's list (`contract_files_value_not_allowed`), its keys to the catalog
  (`contract_files_key_not_allowed`). A party, a list must be declared (same call or before).
- Replacing a value list removes, from the rules, the values it no longer has.
- Point Flows of the map to the contract and one of its files (`fichier`, see `carto-objet`),
  never to values of a column.

## Messages contracts (format `messages`)

A **messages contract** describes the messages exchanged through a message broker (MOM): the
**technology** (`kafka`, `rabbitmq`, `mqtt` or `other`), several **channels**, each with an
**envelope** specific to the technology and one or more **messages** whose payload obeys a
**JSON Schema**. Like a files contract it is **written in Ossie**: nothing is deposited
(`contract_messages_not_depositable`), and only the **latest** version is written; the older
ones are frozen (`contract_version_frozen`).

1. Create the contract with `write_documents` (document type `contrat`, `format: messages`, no
   `versions`).
2. `create_messages_contract_version` (e.g. `v1`, with `technology` for the first one): a next
   version is a full copy of the latest one, which becomes frozen.
3. `write_messages_contract`: add or replace **whole channels** (by `name`), and optionally
   change the `technology` or set the version `note`. What is not given is kept. Remove channels
   with `remove_messages_contract_channels`.

Read a version with `read_document` (document type `contrat_version`), in the same shape. Same
checks and refusal codes as the screen (`contract_messages_…`); the first blocking problem
refuses the whole call and nothing is written. Only reported, never blocking: a version without
channel, a channel without message, a message without schema, a Kafka or MQTT channel without
topic, an envelope field of another technology (written by hand).

The content of a version (an invented example):

```yaml
technology: kafka                 # kafka | rabbitmq | mqtt | other
channels:
  - name: commandes-passees       # unique in the version
    description: Les commandes validées par la boutique.
    envelope:                     # only the fields of the technology are kept
      topic: boutique.commandes   # kafka, mqtt (wildcards + and # allowed in mqtt)
      key: Numéro de la commande  # kafka: what the message key holds
      headers:                    # kafka, rabbitmq, other
        - name: correlation-id
          description: Identifiant de suivi
          required: true
    messages:
      - name: CommandePassee      # unique in the channel
        description: Une commande vient d'être payée.
        payload:
          format: json-schema     # the only payload format today
          schema: |               # the schema text, YAML or JSON, kept as given
            {"type": "object", "properties": {"numero": {"type": "string"}}}
```

- RabbitMQ envelope: `exchange`, `exchange_type` (`direct`, `topic`, `fanout`, `headers`),
  `routing_key`, `queue`, `headers`. MQTT: `topic` (`+` takes a whole level, `#` alone on the
  last level), `qos` (0, 1, 2), `retain`. Other: `headers` only.
- A schema that does not read (invalid YAML or JSON: `contract_messages_schema_unreadable`) or
  that is not an object (`contract_messages_schema_not_object`) is refused, with the reason.
- Changing the technology removes, from every channel, the envelope fields that no longer apply.

## Searching

`list_documents` lists contracts and their documents from the index, without reading the files.
`search` on `contrat` matches the name, the documents' subjects and the text of the written
documents; on `contrat_document`, the subject and the text of a written document. A document
marked from raw is listed once, under the contract that exposes it (`source`, `chemin`), found by
its subject; its text stays the raw document's and is not indexed again. A deposited contract is
not collected in raw: this is the only way to find it by search.

A files contract (format `fichiers`) is also found by what its **latest version** describes: the
key, name, name pattern and description of a file; the name, example and description of a column;
the keys of a column's catalog; the key, name and description of a list, and each of its values
with its description; a rule's value, description and notes. Older versions are not searched: a
value removed since no longer finds the contract, and a contract is listed once, whatever its
number of versions.

Each listed contract shows its owner (`proprietaire`, `null` when it has none). The **server side
of an API is the owner of its contract**: to find the contracts of an application, filter on
it rather than reading every contract.

- `filters: {proprietaire: 'application/APP-CAISSE'}`: the contracts whose owner is that object,
  given as `type/KEY` (the type is required; a key alone is refused with
  `list_filter_invalid`). The reference is compared as written, like the `source` / `cible`
  filters of `carto_objet`: same case. An object that does not exist gives an empty list.
- `filters: {sans_proprietaire: 'true'}`: the contracts without owner. Not with `proprietaire`.
- Both combine (AND) with `format`. In `view: draft`, an owner set in the draft counts.

## Flows

A Flow relationship of the map lists the contracts it uses (`contrats`, document type
`carto_objet`); see the standard `carto-objet`.
