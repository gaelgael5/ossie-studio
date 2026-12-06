# Dataset (dataset)

A dataset of a domain. Its content has **two parts, kept apart**:

- `ossie`: the dataset **exactly as the Ossie 0.1.1 document writes it** (official JSON Schema,
  `read_schema(document_type: dataset)`): `name` (optional, must match the identity), `source`,
  `description`, `primary_key`, `unique_keys`, `fields`. A field: `name`, `expression` with
  **one** dialect `ANSI_SQL` whose expression is the column name (or the property, for a
  non-consultable dataset), `label`, `description`. Ossie-studio does not keep `ai_context`,
  `custom_extensions` or `dimension`: they are refused rather than lost.
- `extension`: what Ossie 0.1.1 does not carry: `consultable` (a table or view: true; a code
  class, a contract: false), `derived` (derived from an asset), `asset` (`{source, path}` of the
  asset it comes from), `fields` (per field name: `datatype`, `property`, `referentiel`). All
  but `consultable` are kept in `<domain>.<dataset>.extend.yaml`.

Identity: `domain` and `name` (unique in the domain). Frozen. The slug of the name (lowercase,
accents removed, `œ`/`æ`/`ß` written `oe`/`ae`/`ss`, any other run of characters becomes one
dash, 64 characters at most)
names the dataset's files: the name needs at least one Latin letter or digit (`???` or a name
in another alphabet is refused), and two datasets of a domain cannot have the same slug
(`Client web` and `client-web` are refused together, the error names the dataset already
there).

Ossie stores the dataset in `<domain>.<dataset>.dataset.yaml` when `extension.consultable` is
true, in `<domain>.<dataset>.vdataset.yaml` otherwise; changing it moves the dataset (patch
`$.extension.consultable`). A dataset cited by a relationship or a reference cannot be deleted
alone: delete them in the same batch.

```yaml example
- document_type: domaine
  identity: {name: ventes}
  content: {label: Ventes}
- document_type: dataset
  identity: {domain: ventes, name: commande}
  content:
    ossie:
      name: commande
      source: boutique.commande
      description: Une commande d'un client.
      primary_key: [id]
      fields:
        - {name: id, expression: {dialects: [{dialect: ANSI_SQL, expression: id}]}}
        - name: total
          label: Total TTC
          expression: {dialects: [{dialect: ANSI_SQL, expression: total_ttc}]}
    extension:
      consultable: true
      derived: false
      fields:
        total: {datatype: Decimal}
```
