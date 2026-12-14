# Reference-list model (referentiel_modele)

The model of a reference list: a JSON Schema of its values, with the key that makes each value unique.

Identity: `referentiel` (slug: lowercase letters, digits, dashes). A reference list cannot be
deleted by an agent.

Content — a JSON Schema 2020-12 of one value:

- `title`, `description`.
- `type: object`, `properties`, `required`.
- `x-key`: the property (or properties, for a composite key) whose values make a value unique.
- `x-label` (optional): the name of **one** top-level, simple property (preferably a string)
  that gives the display label of a value. Screens show the label instead of the key (for
  instance in the choice list of a map object property linked to this reference list), but
  the **key** is always what gets stored. A value whose label is empty shows its key. A
  label that names a missing, nested or non-simple property is refused. Renaming or removing
  that property follows the key's rule: rewrite `x-label` in the same model.
- `x-referentiel` (optional, on a **field**): the slug of another reference list whose keys are
  the only allowed values of that field — instead of copying them into an `enum`. Allowed on a
  simple field (string, number, integer, boolean) at any depth: top level, inside an object, or
  in the items of an array of objects. Rules: the targeted reference list must exist and have a
  **single-property key** of the field's type (an integer key fits a number field); a field
  cannot carry both `enum` and `x-referentiel`; a reference list may target itself (hierarchy,
  e.g. `parent`: the value must be a key of the same list). Screens offer the target's values
  with their label (`x-label`); the **key** is what gets stored. Writing a value
  (`referentiel_valeur`) that is missing from the target is refused; a value already stored that
  has since gone missing is kept (and reported). Publication checks consistency across reference
  lists in the same view (draft included): every value missing from its target, and every model
  whose target is missing or has a composite key, **blocks publication** until fixed. Removing a
  value from the target is allowed (what uses it is then reported); deleting a reference list
  that another one targets is refused while the constraint exists.
- Objects are **closed**: a value cannot carry an undeclared property. Types: string (with `enum`,
  `format: date` / `date-time`), number, integer, boolean, object, array.
- Replacing the model re-checks every existing value: a value that no longer fits refuses the
  write.

```yaml example
document_type: referentiel_modele
identity: {referentiel: pays}
content:
  title: Pays
  type: object
  x-key: [code]
  x-label: nom
  required: [code, nom]
  properties:
    code: {type: string, description: Code ISO 3166-1 alpha-2}
    nom: {type: string}
    zone: {type: string, enum: [UE, hors-UE]}
```

A field constrained by another reference list, in the items of an array of objects (the
targeted list is written first, in the same batch):

```yaml example
- document_type: referentiel_modele
  identity: {referentiel: prestations}
  content:
    title: Prestations
    type: object
    x-key: [code]
    x-label: label
    required: [code]
    properties:
      code: {type: string}
      label: {type: string}
- document_type: referentiel_modele
  identity: {referentiel: clients}
  content:
    title: Clients
    type: object
    x-key: [code]
    required: [code]
    properties:
      code: {type: string}
      Subscriptions:
        type: array
        items:
          type: object
          properties:
            Plan: {type: string, x-referentiel: prestations}
```
