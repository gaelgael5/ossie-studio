# Sequence icon (icone_sequence)

An icon drawn above a participant of a sequence diagram: an SVG, written as text. The catalog is
**Ossie's base set** plus **the space's SVGs**.

Identity: `name` (lowercase letters, digits and dashes), frozen. Ossie computes where it is:
`cartographie/sequences/icones/<name>.svg`.

Ossie's base set exists without any file: `list_documents(document_type: icone_sequence)` lists
it (`origin: ossie`). Its names are stable: `application`, `base-de-donnees`, `fichier`,
`file-de-messages`, `mobile`, `navigateur`, `personne`, `serveur`, `service`, `systeme-externe`.
Writing under one of these names creates **the space's icon that replaces it** (`origin: espace`,
`overrides: true`); deleting that space icon brings Ossie's back. Ossie's icon itself is never
deleted (`write_delete_unsupported`).

Content: the SVG, as text, at most 50 KB. The root is `<svg>` with a `viewBox`; draw with
`stroke="currentColor"` or `fill="currentColor"` so the icon takes the color of the diagram. An
SVG is inserted in the pages of other people: it is **refused**, and nothing is written, when it
carries what the diagram would drop:

- `sequence_icon_script`: a `<script>` element;
- `sequence_icon_event_handler`: an `on…` attribute (`onload`, `onclick`…);
- `sequence_icon_external_link`: a link to another file or site (`href` other than `#…`, a
  `url(…)` that leaves the file, `image-set(…)` or another CSS function that loads a resource,
  `@import`, a `src` attribute, an `xml-stylesheet`), CSS escapes included;
- `sequence_icon_foreign_object`, `sequence_icon_image`: a `<foreignObject>` or an `<image>`;
- `sequence_icon_element_forbidden`: an element that is not an SVG drawing element (an HTML
  element, or an unknown SVG element);
- `sequence_icon_viewbox_missing`: no `viewBox` on the root;
- `sequence_icon_unreadable`: not UTF-8, not XML, a DTD or an entity, a root other than `<svg>`;
- `sequence_icon_too_large`: more than 50 KB.

`patch_document` designates what it changes with **XPath 1.0** (see the `xpath` standard); the
prefix `svg:` designates the SVG namespace: `/svg:svg/svg:path/@d`.

A participant cites an icon by its name, in the annex of its sequence (`items.<alias>.icon`, see
the `sequence` standard). A type of the map proposes one (`x-sequence-icon` in its schema): it is
set on a participant when the participant is linked to an object of that type. A name cited by a
sequence or a type and absent from the catalog is reported before publishing
(`sequence_participant_icon_unknown`, `type_sequence_icon_unknown`, warnings): the participant is
drawn without an icon.

```yaml example
document_type: icone_sequence
identity: {name: caisse}
content: |
  <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6">
    <rect x="3" y="9" width="18" height="11" rx="1.5"/>
    <path d="M7 9V5h10v4M8 14h8"/>
  </svg>
```

Reading:

- `list_documents(document_type: icone_sequence)`: each icon with `origin` (`ossie`, `espace`),
  `overrides` (a space icon that replaces Ossie's), `types` (the types that propose it), and
  `problem` for a space file the catalog refuses (its code; the file stays in place);
- `read_document(document_type: icone_sequence, identity: {name})`: the SVG (the space's file, or
  Ossie's icon).
