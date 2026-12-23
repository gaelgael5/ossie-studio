# Map type (carto_type)

A type of the map: an ArchiMate type and the properties added to its objects.

Identity: `slug` (lowercase letters, digits, dashes): the file name, frozen.

Content — the type's schema file:

- `title`: the label shown on screen.
- `x-archimate`: the ArchiMate type (`ApplicationComponent`, `BusinessProcess`, `Access`...),
  frozen once objects exist. A relationship type uses an ArchiMate relationship (`Access`,
  `Assignment`, `Serving`...). Every ArchiMate 3.2 type (id, French label, layer, nature) is
  given with this standard by `describe_standard('carto-type')`, in `archimate_catalogue`.
- `x-trigram` (**required when creating a type**): the type's trigram, exactly three letters
  A-Z (`x-trigram: APP`; lowercase letters are put in uppercase). It is unique among the
  types of the map, relationship types included: a trigram already held by another type is
  refused (`carto_type_invalid`, problem `type_trigram_taken`, with that type named). Creating
  a type without it is refused (`type_trigram_required`). **Once saved, a type's trigram
  never changes**: writing another value is refused (`type_trigram_frozen`, with the saved
  trigram), and a type that has one cannot lose it. Writing the type without the key, or with
  the same value, keeps its current trigram. Only types have a trigram, objects do not.
  Types created before this rule may have none: they can still be written
  without one, and receive one once. A saved trigram that is malformed or also held by
  another type (hand-written files) can still be corrected.
- `x-details` (optional): the standards of the documents that detail the type's objects —
  one value (`x-details: dmn`) or a list when the type accepts several
  (`x-details: [bpmn, dmn]`). Absent: the type has no detail document. Each value is allowed
  on some ArchiMate types only: `bpmn` (a BPMN process) and `dmn` (a DMN decision) on a type
  based on `BusinessProcess`; `sequence` (a sequence diagram) on a type based on
  `BusinessInteraction` or `ApplicationInteraction`. A standard can be added or removed later;
  removing one while documents of that standard are attached to objects of the type is
  refused (`carto_type_details_in_use`, with the documents): detach or delete them first.
  Writing the type without the key keeps its current standards; an empty list removes them
  all.
- `type: object`.
- `properties` / `required`: only the **added** properties (JSON Schema 2020-12: string with
  `enum`, `format: date`, number, integer, boolean, object, array; names in lowercase, digits and
  `_`). The base (key, name, documentation, the ArchiMate attributes of the type) comes from the
  catalogue and is not rewritten; an added property cannot take an ArchiMate attribute's name.
  An added property may carry `x-indexed: true|false`: it is then searched as full text by the
  global search and by the list of objects (the documentation of an object always is).
  Without the keyword, a property entered on several lines (`x-multiline: true`) is indexed
  and the others are not; write the keyword only to depart from this rule. A boolean or an
  object has no text to search.
- `x-relations` (optional): relationships disabled or added for this type.
- `x-identifiant` (optional): the **generated key** rule of the type,
  `{actif: true|false, formule: "<JSLT expression>"}`. It is kept in the type's extension
  file, not in its schema file; read_document returns it with the schema when the type has
  one. `actif` says whether the rule applies; a disabled rule keeps its `formule`. The
  formula is a JSLT expression (urban-json functions) with three more functions:
  `sequence("<counter>")` draws the next number of the named counter, as text, at each call;
  `object(<key>, <type or null>)` is the map object with this key (null: any type);
  `type()` is the type of the object (`slug`, `title`, `archimate`, `trigram`). Read a
  property of a function's result with `get(...)`: `get(type(), "trigram")`, not
  `type().trigram`. The rule proposed on screen when it is first enabled, for a type of
  trigram `FLX`, gives `FLX-00001`, `FLX-00002`…:
  `upper(slugify(concat([get(type(), "trigram"), "-", padleft(sequence("flx"), 5, "0")])))`.
  A formula that does not parse, calls an unknown function, or is missing on an enabled
  rule is refused (`carto_type_invalid`, problem `key_rule_*`, at `x-identifiant.formule`).
  Writing the type without the key keeps the current rule. Changing or disabling the rule
  never changes the key of an existing object.
- `x-liens-permis` (read only): the kinds of link the objects of the type may carry
  (`carto_liens`), among `contrat`, `dataset` and `documentation`; always given, `[]` when
  none is allowed (nothing is allowed by default). It is kept in the type's extension file
  and set from the type's page on screen, not by this document: send it back as read, or
  leave it out; a changed value is refused (`write_content_invalid`). The list of types
  (list_documents) gives the same as `liens_permis`.

```yaml example
document_type: carto_type
identity: {slug: application}
content:
  title: Application
  x-archimate: ApplicationComponent
  x-trigram: APP
  type: object
  properties:
    criticite:
      type: string
      enum: [haute, moyenne, basse]
    utilisateurs:
      type: integer
      minimum: 0
```
