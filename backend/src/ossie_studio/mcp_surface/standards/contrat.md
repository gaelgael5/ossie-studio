# Contracts space (contrat, contrat_version, contrat_document)

A contract is **an API and its versions**, in one format: `openapi` (OpenAPI 3.x), `graphql`
(SDL, or a JSON introspection result), `wsdl` (WSDL 1.1) or `avro` (an `.avsc` schema or an
`.avpr` protocol, JSON; the IDL `.avdl` is not read). It lives in the Contracts space,
under `contrats/<key in lowercase>/`; Ossie computes every path from the identity (a given
`path` is refused). Writing needs the capability `contrats:write`, reading `contrats:read`.

A version is either **a file deposited in the contract** (kept as it is under `versions/`), or
**a contract found by the collection in a Git source**, which **stays in raw**: the contract
points to it (`source` + `chemin`, its path in the repository) and follows each collection —
nothing is copied. A deposited file produces nothing in raw.

## contrat — the manifest

Identity: `key` (capitals, digits, hyphens, e.g. `CTR-COMMANDES`; unique, frozen — a Flow
relationship refers to it). Content — `contrat.yaml`:

```yaml
cle: CTR-COMMANDES
nom: API Commandes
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
- Deleting a `contrat` deletes its directory, never anything in raw.

Example — create a contract and deposit its v1, in one `write_documents` call:

```yaml example
- document_type: contrat
  identity: {key: CTR-COMMANDES}
  content:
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
