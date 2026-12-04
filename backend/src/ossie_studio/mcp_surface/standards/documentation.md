# Documentation space (documentation)

A document of the Documentation space: the single place where people read and write the
documents of their workspace — a Markdown written here, an external link, or the copy of a
Markdown collected from a source.

Identity: `path`, the path of the document in the tree, **without extension**: slugs (lowercase
letters, digits, hyphens) separated by `/`, e.g. `architecture/guide` (directory `architecture`,
document `guide`) or `guide` (at the root). At most 8 levels of directories. Ossie computes the
files from the identity (a `path` argument is refused): everything lives under `documentation/`.
Writing needs the capability `documentation:write`, reading `documentation:read`. As for every
document type, an agent writes in the person's **draft**, never in the published version.

## The three natures

The content is an object; its field `nature` says what the document is.

- `local` — a Markdown written in the space. Content: `{nature: local, markdown: <text>}`.
  `read_document` also returns `title`: the first level-1 heading of the Markdown (`# Title`),
  or the slug when there is none. The title is never written apart: change the heading in
  `markdown`. A `title` sent with a write is accepted when it is that heading (or the title just
  read); another value is refused (`write_content_invalid` at `$.title`).
- `link` — an external link. Content: `{nature: link, title: <text>, url: <address>}`. The
  title is mandatory (200 characters at most) and the URL must be `http://` or `https://` with
  a host, otherwise the write is refused (`documentation_link_title_missing`,
  `documentation_title_too_long`, `documentation_link_url_invalid`).
- `raw_copy` — the copy of a Markdown that the collection of a source keeps in raw.
  **Read-only, for an agent as for a person.** Content returned by `read_document`:
  `{nature: raw_copy, title, markdown, origin, original}`, where `origin` is the link to the
  original (`source`: slug of the source, `chemin`: path of the Markdown in the repository of
  the source, `empreinte`: checksum of the copied version; `null` when the link cannot be read)
  and `original` its state: `current` (the original is the one copied), `changed` (the original
  changed since the copy: a person refreshes the copy from the screen), `missing` (the original
  no longer exists) or `unknown`.

## Writing

- **Create**: `write_documents` without `version`, with a `local` or a `link` content. The
  directories of the path are created with the document (their display name is then their
  slug). A path already used by a document of any nature is refused
  (`documentation_document_exists`).
- **Replace**: `write_documents` with the `version` returned by `read_document`, or
  `patch_document` with JSONPath (`describe_standard jsonpath`) on this content: `$.markdown`
  (the whole text) for a local document, `$.title` or `$.url` for a link.
- **The nature never changes** (`documentation_nature_mismatch`; `write_field_frozen` for a
  `patch_document` on `$.nature`): delete the document and create it again in the other nature.
- **A raw copy is never written.** Any write that would change one is refused with
  `documentation_readonly`, and a document cannot be created with `nature: raw_copy`
  (`write_content_invalid` at `$.nature`): a copy is created and refreshed by a person, from the
  raw explorer. A copy can be deleted (`delete: true` with its version); raw is not touched.
- **Move or rename**: create the new document and delete the old one in the same
  `write_documents` call (see `describe_standard writing-rules`).

Example — a local document and an external link, in one `write_documents` call:

```yaml example
- document_type: documentation
  identity: {path: architecture/guide}
  content:
    nature: local
    markdown: |
      # Guide d'architecture

      Les principes que suivent nos applications.
- document_type: documentation
  identity: {path: architecture/portail}
  content:
    nature: link
    title: Portail des développeurs
    url: https://developpeurs.example.org/portail
```

Example — change the address of a link with `patch_document`:

```yaml example-patch
document_type: documentation
document:
  nature: link
  title: Portail des développeurs
  url: https://developpeurs.example.org/portail
operations:
  - {op: set, path: $.url, value: "https://developpeurs.example.org/accueil"}
```

## Reading

- `list_documents(document_type: documentation)`: each document with its `identity.path`, its
  `name` (the title), `nature`, `readonly` (true for a raw copy), `directory` (the path of its
  directory, empty at the root) and `directory_titles` (the display name of each directory
  leading to it, from the root): this is how the tree is read. A link also gives its `url`, a
  raw copy its `origin` (`source` and `chemin`). Filters: `nature` (`local`, `raw_copy`,
  `link`) and `directory` (a directory: its documents, those of its sub-directories
  included). `search` looks in the title, the path, the directory names, the URL of a link and
  the origin of a copy — not in the text of the Markdown. A directory without document is not
  listed.
- `read_document(document_type: documentation, identity: {path: ...})`: the content described
  above and the `version` to give back to replace, patch or delete the document. The version
  of a raw copy covers its Markdown and its link to the original.

## Validation before publication

The draft is checked before it is published. Blocking: a link without title or without a valid
URL, a link file that cannot be read, a Markdown that is not UTF-8, the link of a raw copy that
cannot be read or is incomplete, a link of a raw copy left without its Markdown, two documents
with the same slug in a directory, a directory manifest that cannot be read. Reported without
blocking: a raw copy whose original no longer exists, a file of another kind, a file or a
directory whose name is not a slug, a directory too deep. The writes of this document type never
produce the blocking cases: they appear when files are changed by another way.
