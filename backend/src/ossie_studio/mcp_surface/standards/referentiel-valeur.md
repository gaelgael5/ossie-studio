# Reference-list value (referentiel_valeur)

One value of a reference list, designated by its key: never the whole values file.

Identity: `referentiel` (slug) and `key`: the value of the key property, or for a composite key an
object `{property: value}` with every key property. The exact schema of a value:
`read_schema(document_type: referentiel_valeur, referentiel: ...)`.

Content — the value, conforming to the model (closed objects). The key properties may be omitted:
they come from the identity; given, they must match it (a key never changes: create the new value
and delete the old one in the same batch). The values file stays sorted by key; a value's version
only changes when the value changes.

```yaml example
- document_type: referentiel_modele
  identity: {referentiel: degressifs}
  content:
    title: Remises dégressives
    type: object
    x-key: [pays, canal]
    required: [pays, canal, remise]
    properties:
      pays: {type: string}
      canal: {type: string, enum: [web, magasin]}
      remise: {type: integer, minimum: 0}
- document_type: referentiel_valeur
  identity: {referentiel: degressifs, key: {pays: FR, canal: web}}
  content: {pays: FR, canal: web, remise: 2}
- document_type: referentiel_valeur
  identity: {referentiel: degressifs, key: {pays: BE, canal: magasin}}
  content: {remise: 4}
```
