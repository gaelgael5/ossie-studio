# Data source (source)

A data source declared in the space: its manifest. **Read-only**: a source is declared,
changed and deleted by actions, because they also fetch the code, check the connection and
start the collection — `declare_source`, `update_source`, `delete_source`. `write_documents`
and `patch_document` refuse it (`document_type_read_only`, naming these three actions). The
sorting rules of the manifest (`triage`) are written through their own document type, `regles_tri`.

Identity: `source` (the slug of the source, e.g. `crm`). Ossie computes where it is:
`sources/<source>/manifest.yaml`.

Content — the manifest as stored:

- `slug`, `label`, `type` (`git`, a database engine such as `snowflake`, `salesforce` for
  a Salesforce org, or `dbt-cloud` for a dbt Cloud deployment environment); contracts are deposited in the Contracts space (standard `contrat`), not
  on a source;
- `connection`: the **name** of a connection of the space (never a secret: credentials stay
  in the encrypted store and are never returned);
- `parameters`: what the type needs (repository branch and parsers, schemas of a database…).
  A Git source names its parsers through `parsing_profile` (the slug of a parsing profile of
  the application settings, which the source follows: changing the profile changes the
  parsers at the next collection); an older manifest lists them in `parsers` instead.
  A Salesforce org needs none: all its objects are collected (structure only, never a
  record); optional `quota_reserve_percent` (share of the org's API quota left untouched,
  default 10) and `record_type_values` (read picklist values per record type, default true);
  A dbt Cloud source needs `environment_id`, the deployment environment read through the
  Discovery API: all its nodes are collected (structure only, no job is run);
- `relation_profiles` (optional): the relation profiles a SQL source applies;
- `contract_naming` (optional): how the contracts of the source are named when exposed —
  `template` (fixed text and variables `{titre}`, `{fichier}`, `{dossier:n}` counted from the
  end of the origin path with `dossier:1` the folder holding the file, `{source}`) and
  `remove_words` (whole words removed from the variables, case ignored; `ApiController`
  removes the words `Api Controller`), and optionally `key_template` (same variables and same
  words removed; it gives the contract key, slug in capitals cut at 64 characters with a
  fingerprint; absent or empty, the key is taken from the name). Each field is optional: the
  rule exists as soon as one of the three is filled. Without `template` (absent or empty), the
  name is the proposal made without a rule, with `remove_words` dropped from it (words only, or
  a key template only, is a valid rule); all three empty means no rule. Or, alone, `preset: <slug>`: the source uses a naming
  preset of the space (`list_contract_naming_presets`; file `sources/<slug>.naming.yaml`),
  and follows its changes. Set through `declare_source` / `update_source`.
  `expose_contract` without key nor name takes the name and key of the rule, and exposes into
  the existing contract of the same format carrying that key. Changing the rule renames no
  existing contract: only the next exposures change;
- `owner` (optional): the owner of the source, `type/KEY` of a cartography object of a type
  checked "source owner" (`x-source-owner`), same form as `proprietaire` in a `contrat.yaml`.
  Checked when chosen (`declare_source` / `update_source`, codes `contract_owner_*`); an object
  deleted or whose type is unchecked later is reported, never removed. Exposing a contract of
  the source gives it this owner: a new contract by default, an existing one only if it has none;
  changing it later leaves the exposed contracts as they are, unless `update_source` is called
  with `update_contracts_owner: true` (contracts that had the previous owner or none follow);
- `contract_domain` (optional): the slug of a domain of the Contracts space. Exposing a
  contract of the source creates a new contract in this domain by default (the screen
  preselects it, `expose_contract` takes it when no `domain` is given); an existing contract
  stays in its domain;
- `triage` (optional): the sorting rules (document type `regles_tri`).

A manifest that Ossie cannot read is still listed, with `ok: false` and the reason in `error`
(`manifest_missing`, `slug_mismatch`, an invalid field…); `read_document` then gives the file
as it is (its text if it is not even YAML).

Reading:

- `list_documents(document_type: source)`: each source with `label`, `type`, `connection`,
  `parameters`, `ok` (and `error`), and `unpublished_changes` (files of the user's draft not
  yet published under the source, with `view: draft`). Filter: `filters: {type: snowflake}`.
  A readable source also has `connection_problem`, the same signal as the Sources screen:
  `source_connection_not_in_space` when `connection` is not a connection of this space for the
  type of the source (a personal connection, another space's, a database of another engine,
  or a name no connection has), `null` otherwise. The manifest stays readable (`ok: true`), but
  the source cannot be collected nor searched until `update_source` gives it a connection of
  the space (`collect_source` refuses it with the same code);
- `read_document(document_type: source, identity: {source})`: the manifest, its path and its version.
