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
  the same value, keeps its current trigram. It is distinct from the trigram of the map's
  objects (`_key`). Types created before this rule may have none: they can still be written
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
- `x-relations` (optional): relationships disabled or added for this type.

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
