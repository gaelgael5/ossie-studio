# Contracts space (contrat, contrat_version, contrat_document)

A contract is **an API and its versions**, in one format: `openapi` (OpenAPI 3.x), `graphql`
(SDL, or a JSON introspection result), `wsdl` (WSDL 1.1) or `avro` (an `.avsc` schema or an
`.avpr` protocol, JSON; the IDL `.avdl` is not read). It lives in the Contracts space and is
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
format: openapi                 # openapi | graphql | wsdl | avro, frozen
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
```

- Version name: lowercase, digits, dots, hyphens; unique. A version exposed from raw must
  exist in raw (`contract_version_raw_missing`, `contract_version_source_missing`) and be of the
  contract's format (`contract_version_format_mismatch`); find collected contracts with
  `list_documents(document_type: schema_raw)` or the raw explorer. A deposited version is
  added with `contrat_version` (or `deposit_contract`), not by writing `fichier` here.
- Document key: lowercase, digits, hyphens; unique, frozen. Adding a written document to the
  list creates its (empty) file; its text is then written with `contrat_document`.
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

## contrat_document — a document's text

Identity: `key` and `document`. Content: the markdown text. The document must be in the
manifest's `documents` (`contract_document_not_found`); a document marked from raw is read here
but not written (`contract_document_not_written`).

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

## Searching

`list_documents` lists contracts and their documents from the index, without reading the files.
`search` on `contrat` matches the name, the documents' subjects and the text of the written
documents; on `contrat_document`, the subject and the text of a written document. A document
marked from raw is listed once, under the contract that exposes it (`source`, `chemin`), found by
its subject; its text stays the raw document's and is not indexed again. A deposited contract is
not collected in raw: this is the only way to find it by search.

## Flows

A Flow relationship of the map lists the contracts it uses (`contrats`, document type
`carto_objet`); see the standard `carto-objet`.
