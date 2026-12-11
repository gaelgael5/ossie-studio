# Sorting rules of a source (regles_tri)

The sorting rules of a source set noise aside in the curation (generated objects, technical
tables...). They live in the `triage` section of the source's manifest; Ossie rewrites that
section only, never the rest of the manifest.

Identity: `source` (slug of the source, `list_documents(document_type: source)`), frozen.

Content — the **whole list** of rules (an empty list: none). Each rule:

- `target`: what the pattern matches — `object-name`, `object-type`, `field-name`, `file-path`,
  `sql-schema`;
- `pattern`: the pattern;
- `kind`: `glob` or `regex` (a regex must compile);
- `label` (optional): why the rule exists, shown on screen.

`sql-schema` matches the SQL schema of an object, ignoring case (`staging` sets aside
`STAGING`, `Staging`...). It applies to the tables and views of a database source and to
those of a SQL Server project (`.sqlproj`, Git source), whose schema raw carries
`x-db-schema`. It sets nothing aside elsewhere, nor in a SQL Server project collected
before its parser wrote `x-db-schema` (the next collection rereads it).

`write_documents` replaces the list (version required: the rules always exist, empty or not);
`patch_document` changes one rule (`$[0].pattern`). The rules of a source are never deleted:
write an empty list.

```yaml example
document_type: regles_tri
identity: {source: ventes}
version: "<version from read_document>"
content:
  - {target: object-name, pattern: "*Migration*", kind: glob, label: Migrations EF}
  - {target: sql-schema, pattern: "^tmp_", kind: regex}
```

```yaml example-patch
document_type: regles_tri
document:
  - {target: object-name, pattern: "*Migration*", kind: glob}
operations:
  - {op: set, path: "$[0].pattern", value: "*Snapshot*"}
```
