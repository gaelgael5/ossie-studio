# Display settings of a module (vue_module)

How a module is drawn in the Explorer « Application » view: for now, the anchors of the
connectors between modules. Two things, kept apart:

- the **links** of a module are computed when it is read, from the module schema collected in
  raw (its dependencies towards another module of the same source): they follow the last
  collection (`collect_source`), nothing writes them;
- the **anchors chosen** in the Explorer are the user's work, kept in the space repository
  outside raw: one file per module, `sources/<source>/views/<module key>.view.yaml`, holding only
  the links whose anchors were moved (a link set back to `auto` at both ends loses its entry).

**Read-only** for an agent: the anchors are chosen in the Explorer (« Application » view), the
links come from the collection. `write_documents` and `patch_document` refuse it
(`document_type_read_only`, naming the Explorer and `collect_source`).

Identity: `source` and `module`, the key of the module (`module-…`; the name of its raw schema,
`module-….schema.yaml`, is accepted too). Ossie computes where it is:
`sources/<source>/views/<module key>.view.yaml`. Its `version` is the Git fingerprint of that file
in the branch read; empty when the module has no chosen anchor (no file).

Content — an object with:

- `links`: one entry per link from the module to another module of the same source, keyed by
  the `$id` of the target module (`module-….schema.yaml`). In the file, only the links with a
  chosen anchor; in what `read_document` returns, every link of the module. Each entry has `from` (the anchor on
  the module) and `to` (the anchor on the target module). An anchor is `auto` (computed by the
  view) or a side of the box with a position along it: `side` (`top`, `right`, `bottom`,
  `left`) and `at` (0 = start, 0.5 = middle, 1 = end).

Future display settings stored in the same file are read the same way, next to `links`.

```yaml content
links:
  module-boutique-infra.schema.yaml:
    from:
      side: bottom
      at: 0.25
    to: auto
```

Reading:

- `read_document(document_type: vue_module, identity: {source, module})`: the **effective**
  content, the one the Explorer draws — every link of the module, with the chosen anchors and
  `auto` for a link without an entry. A module without `.view.yaml` is not an error: all its
  links come back in `auto` (version empty, no file). A module that does not exist: `document_not_found`. A file that
  cannot be read or does not follow this format: `view_invalid` (fix it by hand; the Explorer
  draws the default anchors meanwhile).
- `list_documents(document_type: vue_module, identity: {source})`: the modules of the source
  whose view has at least one chosen anchor (not all `auto`), with `anchors` (their number) and
  `links` (the target modules concerned).
