# Map object (carto_objet)

An object of the map, or a relationship (an object of a relationship type, with source and target).

Identity: `type` (slug of an existing type of the map) and `key` (uppercase letters, digits,
dashes: `APP-CAISSE`). The key is unique **within its type** (two types may have the same key),
and frozen; the type is frozen. An object is designated elsewhere as `type/KEY`
(`application/APP-CAISSE`). The exact schema of `proprietes` for a type:
`read_schema(document_type: carto_objet, type: ...)`.

Generated key: when the type's generated key is active (`x-identifiant` of `carto-type`), a
creation may omit `key` from the identity (and `cle` from the content). The type's formula
computes it on the object as written, once; if the key already exists in the type, the formula
is evaluated again (new numbers). The written key is returned in the `identity` of the
answer. Refusals, nothing written, at `content.cle`: the formula does not evaluate
(`carto_key_rule_failed`, with the reason), the key is not a valid key
(`carto_key_rule_key_invalid`), the same key twice in a row (`carto_key_rule_key_taken`: the
formula draws no number), no free key after the maximum of attempts
(`carto_key_rule_attempts`). A key given for such a type is kept as given. Replacing or
deleting an object always needs its key.

Content — the object's file, keys in this order:

- `cle`: the key (same as the identity).
- `type`: the type's slug (same as the identity).
- `source`, `cible`: for a relationship only, its two ends (objects or relationships) as
  `type/KEY`, frozen. A key alone is still read when it exists in one type only, and is rewritten
  as `type/KEY` on the next write. The relationship must be allowed by ArchiMate (and the type's
  rules) between them.
- `nom`: the name (required).
- `documentation`: markdown, optional.
- `proprietes`: the ArchiMate attributes of the type, **as ArchiMate values** (`acces: Write`,
  absent = not specified), and the added properties of the type. Nothing else is accepted.
  A property **linked to a reference list** (`x-referentiel` in `read_schema`, the type's
  `<slug>.extend.yaml`) must hold a key of that list (composite key: one property per part):
  a value absent from the list is refused (`property_referentiel_unknown`); list the values with
  `list_documents(document_type: referentiel_valeur, referentiel: ...)`. An unchanged value that
  has since left the list is not refused, only reported on the object.
- A relationship whose type is based on ArchiMate `Flow` also has the base property
  **`contrats`**: a list of `{contrat: CTR-KEY, operation: ...}` pointing to contracts of the
  Contracts space, `operation` optional — `METHOD /path` (OpenAPI), `Query.x`, `Mutation.x` or
  `Subscription.x` (GraphQL), the `operation` name (WSDL), the message name of a protocol
  (Avro), looked up in every version of the contract. A reference to an unknown contract or a missing operation is **not refused**: it is
  reported on the relationship (`flow_contract_unknown`, `flow_operation_unknown`) and at
  publication.
  For a files contract (format `fichiers`), an entry cites a **file** instead of an operation:
  `{contrat: CTR-KEY, fichier: file-key}`, `fichier` optional and never together with
  `operation`. The file is looked up in every version of the contract. Citing a file key that no
  version holds is **refused** when the reference is new (`flow_file_unknown`); a file removed
  from the contract later only makes the existing reference reported, never removed. Point to the
  contract and the file only, never to values of a column.

An object used by a relationship or kept by a model cannot be deleted: delete the relationships in
the same batch, or remove it from the models first.

The file may also hold `tags` (governed tags) and `locked: true` (the lock a person sets on the
object's page). Both are set on the object's page only: they are not accepted in `content`, and a
write keeps them as they are. Like an import, a write is **not** refused on a locked object, and
leaves it locked.

An object has no trigram: the trigram belongs to its **type** (`x-trigram`, standard
`carto-type`). Content that still gives `_key` is refused (`write_content_invalid` at `$._key`).

```yaml example
- document_type: carto_objet
  identity: {type: role, key: ROL-PREPARATEUR}
  content:
    cle: ROL-PREPARATEUR
    type: role
    nom: Préparateur de commandes
    documentation: |
      Prépare les commandes en entrepôt.
- document_type: carto_objet
  identity: {type: affectation, key: REL-PREPARATEUR-PRISE-COMMANDE}
  content:
    cle: REL-PREPARATEUR-PRISE-COMMANDE
    type: affectation
    source: role/ROL-PREPARATEUR
    cible: processus-metier/PRC-PRISE-COMMANDE
    nom: Prépare
- document_type: carto_objet
  identity: {type: acces, key: REL-PRISE-COMMANDE-ECRIT-COMMANDE}
  content:
    cle: REL-PRISE-COMMANDE-ECRIT-COMMANDE
    type: acces
    source: processus-metier/PRC-PRISE-COMMANDE
    cible: document-metier/OBJ-COMMANDE
    nom: Écrit la commande
    proprietes:
      acces: Write
```
