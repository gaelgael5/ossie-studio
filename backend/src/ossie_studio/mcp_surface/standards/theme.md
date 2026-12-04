# Themes (theme, theme_document)

A theme is a thematic folder: shortcuts (references) to elements of the map and of the Documentation space, and a few Markdown documents of its own.

A theme gathers what people look at together — for a workshop, a project, a subject. Its
**references** are shortcuts: each element keeps living at its usual place (the map, the
Documentation space) and can be referenced by several themes. Two document types:

- `theme` — the theme itself: label, description and references;
- `theme_document` — a Markdown document local to a theme.

Ossie computes the files from the identity (a `path` argument is refused): everything lives
under `themes/<slug>/`. Writing needs the capability `themes:write`, reading `themes:read`. As
for every document type, an agent writes in the person's **draft**, never in the published
version.

## theme — label, description, references

Identity: `slug`, the name of the folder of the theme (lowercase letters, digits, hyphens; 64
characters at most), e.g. `atelier-facturation`. It is chosen at creation and never changes:
renaming a theme changes its `label`.

Content: `{label, description, references}`.

- `label` — mandatory, one line, 200 characters at most (`theme_label_missing`,
  `theme_label_too_long`). Two themes may have the same label.
- `description` — free text, may be empty.
- `references` — the list of the elements of the theme. A reference is `{type, id}`: the
  **document type** of the element and its **identity** as `list_documents` gives it, the
  identity fields in their order, separated by `/`:

  | Element | `type` | `id` |
  |---|---|---|
  | Object or relationship of the map | `carto_objet` | `<type>/<KEY>`, e.g. `application/APP-CRM` |
  | Model | `carto_modele` | its slug, e.g. `vue-applicative` |
  | Sequence diagram | `sequence` | its key, e.g. `SEQ-COMMANDE` |
  | BPMN process | `processus` | its key, e.g. `PRC-COMMANDE` |
  | DMN decision | `decision` | its key, e.g. `DEC-REMISE` |
  | Document of the Documentation space | `documentation` | its path, e.g. `architecture/guide` |

  Another type is refused (`theme_reference_type_unknown`), as is an identity that does not have
  the form of its type (`theme_reference_id_invalid`).

Rules of the references:

- **A reference is added only to an element that exists** in the draft
  (`theme_reference_unknown`): find it first with `list_documents`, or write it in the same
  `write_documents` call.
- **Removing a reference removes the link, never the element.** Deleting a theme deletes its
  folder — its manifest and its local documents — and never a referenced element.
- A theme references an element once: a duplicate is dropped. The references are kept sorted
  (by type in the order of the table, then by identity) whatever the order given: read the
  theme again before designating a reference by its index.
- **Broken reference**: the element was deleted elsewhere, or its identity changed (a document
  of the Documentation space that is moved changes path, hence identity). The reference stays
  in the theme and `read_document` returns it with `broken: true`. Nothing is repaired
  automatically: remove the reference, or add the reference to the new identity. `broken` is
  computed at reading and never stored: a write accepts it as read and ignores it. A reference
  already in the theme is kept even when broken; `write_documents` and `patch_document` then
  return a warning for each broken reference still in the theme.

## Writing a theme

- **Create**: `write_documents` without `version`. A slug already used is refused.
- **Replace**: `write_documents` with the `version` returned by `read_document`: the content
  given becomes the theme — a reference absent from the list is removed (the link only).
- **Add or remove references**: `patch_document` with JSONPath (`describe_standard jsonpath`)
  on the content: `add` at `$.references[<n>]` (`n` = number of references: appends), `remove`
  at `$.references[<i>]`; `set` at `$.label` or `$.description`.
- **Delete**: `delete: true` with the version. The local documents go with the theme.

Example — a theme with three elements of the map and a local document, in one
`write_documents` call:

```yaml example
- document_type: theme
  identity: {slug: atelier-facturation}
  content:
    label: Atelier facturation
    description: Ce qu'on regarde pendant l'atelier facturation.
    references:
      - {type: carto_objet, id: application/APP-BOUTIQUE}
      - {type: carto_objet, id: application/APP-ERP}
      - {type: carto_objet, id: flux/FLX-COMMANDE}
- document_type: theme_document
  identity: {theme: atelier-facturation, document: compte-rendu}
  content:
    markdown: |
      # Compte rendu de l'atelier

      Les décisions prises pendant l'atelier.
```

Example — add a reference, remove another and rename the theme with `patch_document`:

```yaml example-patch
document_type: theme
document:
  label: Atelier facturation
  description: ""
  references:
    - {type: carto_objet, id: application/APP-BOUTIQUE}
    - {type: carto_objet, id: application/APP-ERP}
operations:
  - {op: add, path: "$.references[2]", value: {type: carto_objet, id: flux/FLX-COMMANDE}}
  - {op: remove, path: "$.references[0]"}
  - {op: set, path: $.label, value: Atelier facturation 2027}
```

## theme_document — a document local to a theme

Identity: `theme` (the slug of the theme, which must exist: `theme_not_found`) and `document`
(the slug of the document in the theme). The documents are flat in the folder of the theme: no
sub-directory. They are not shown in the Documentation space and they are deleted with the
theme.

Content: `{markdown: <text>}` — the Markdown as it is. `read_document` also returns `title`:
the first level-1 heading of the Markdown (`# Title`), or the slug when there is none. The
title is never written apart: change the heading in `markdown`. A `title` sent with a write is
accepted when it is that heading (or the title just read); another value is refused
(`write_content_invalid` at `$.title`).

- **Create**: `write_documents` without `version`; a slug already used in the theme is refused
  (`theme_document_exists`).
- **Replace**: `write_documents` with the `version`, or `patch_document` with `set` at
  `$.markdown` (the whole text).
- **Delete**: `delete: true` with the version.
- A theme keeps Markdown only. To put a document of the Documentation space, a raw copy or an
  external link in a theme, create it in the Documentation space (document type
  `documentation`) and **reference** it from the theme. A file of another nature written by
  another way in the folder of a theme is not touched by these primitives
  (`theme_document_unsupported`).

## Reading

- `list_documents(document_type: theme)`: each theme with its `identity.slug`, its `name` (the
  label), `description`, `reference_count`, `references_by_type` (number of references per
  type) and `documents` (the slugs of its local documents). Filter `contains`
  (`{type, id}`, a reference): the themes that reference this element. `search` looks in the
  label, the slug, the description, the identities of the referenced elements and the titles of
  the local documents. A folder whose manifest cannot be read is not listed.
- `read_document(document_type: theme, identity: {slug: ...})`: the content described above —
  the three fields are always present, a broken reference carries `broken: true` — and the
  `version` to give back to replace, patch or delete the theme. To read a referenced element,
  call `read_document` with the `type` of the reference as document type and its `id` split
  into the identity fields of that type (`application/APP-CRM` → `{type: application, key:
  APP-CRM}`).
- `list_documents(document_type: theme_document)`: each local document with `identity.theme`,
  `identity.document`, its `name` (the title) and `theme_label`. Give `identity: {theme: ...}`
  to list the documents of one theme.
- `read_document(document_type: theme_document, identity: {theme: ..., document: ...})`: its
  `title`, its `markdown` and its `version`.

## Validation before publication

The draft is checked before it is published. Reported **without blocking**: a broken reference
(its element no longer exists), a reference written by hand with an unknown type, a malformed
identity or twice, and what does not belong to a theme under `themes/` (a folder without
manifest or whose name is not a slug, a sub-directory, a raw copy, an external link, a file of
another kind, a document whose name is not a slug). **Blocking**: a manifest that cannot be
read or is not an object, a manifest without label, a `references` entry that is not a list of
`{type, id}`, a local document that is not UTF-8. The writes of these document types never
produce the blocking cases: they appear when files are changed by another way. A broken
reference appears when a referenced element is deleted: the publication warns, the person or
the agent removes the reference.
