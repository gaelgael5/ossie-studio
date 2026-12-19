# Links of a map object (carto_liens)

The links of an object (or relationship) of the map to contracts, datasets and pages of the
Documentation space. They are stored **beside** the object, in
`cartographie/liens/<type>/<key in lowercase>.yaml`, never in the object's file.

Identity: `type` and `key` of an **existing** object (the same identity as its `carto_objet`).

Which kinds of link an object accepts is set **per type**, by a person on the type's page (tab
« Relations »), and stored in the type's `<slug>.extend.yaml`, section `liens_permis`: a list
among `contrat`, `dataset`, `documentation`. **No kind is allowed by default.** Rules on a write:

- an entry **added** of a kind the type does not allow is refused
  (`carto_object_link_not_allowed`); an entry already there stays readable and can be removed
  even after its kind is unticked;
- a **locked** object (imported and locked by its type, locked on its page, or a relationship
  with a locked end) accepts links: only this file is written, the object's file never;
- the right needed is the right to change the object's type (`cartographie:write`).

Content, every section optional (an empty or deleted document removes all the links):

- `version`: `1`.
- `contrats`: a list of `{contrat: CTR-KEY, operation: ..., schema: ..., version: ...}` or
  `{contrat: CTR-KEY, fichier: file-key}`, the shape the former `contrats` property of a Flow
  relationship had. `operation` optional — `METHOD /path` (OpenAPI), `Query.x`, `Mutation.x` or
  `Subscription.x` (GraphQL), the `operation` name (WSDL), the message name of a protocol
  (Avro), looked up in every version of the contract. `schema` only under an operation,
  `version` only under a schema. A files contract (format `fichiers`) cites a **file** instead
  of an operation, never both. An unknown contract, operation or schema is **not refused**: it is
  reported on the object (`flow_contract_unknown`, `flow_operation_unknown`,
  `flow_schema_unknown`…) and at publication. A **new** file key that no version of the files
  contract holds is refused (`flow_file_unknown`).
- `datasets`: a list of `{domaine: <domain>, dataset: <dataset name>}`. A missing dataset is
  reported (`object_link_dataset_unknown`), not refused. Renaming the dataset in its domain
  rewrites the link, locked object included.
- `documentation`: a list of `{document: <path of the page>}`, the identity of a page of the
  Documentation space (its path without extension, e.g. `architecture/guide`). A missing page is
  reported (`object_link_document_unknown`), not refused.

The order of each list is kept as written. Deleting the object deletes its links.

The pages of a contract, a dataset and a Documentation page list the objects that cite them.

## Listing the links (list_documents)

`list_documents(document_type: carto_liens)` lists the objects that carry links, in the published
view or with `view: draft` (a links file of the draft is marked `unpublished`). Identity fields
filter as usual (`identity: {type: flux}`). Each document gives the object's identity, its name,
the path of its links file and the content of the three sections (`contrats`, `datasets`,
`documentation`, empty lists when absent): no need to read each document. A relationship also
gives its `source` and `target`, as `list_documents(carto_objet)` does. An object without
links is not listed.

Filters (`filters`), combined with AND:

- `source` / `cible`: an object as `type/KEY` (or its key alone, when a single type has it),
  the same form as for `carto_objet`: the links of the relationships (flows, compositions...)
  that start from it / end on it. "Which contracts cover the flows entering this application"
  is one call: `filters: {cible: 'application/APP-CAISSE'}`. An unknown object gives an empty
  list.
- `contrat`: the key of a contract: the objects and relationships linked to it (reverse path).
- `resume: 'true'`: each document gives `counts` (`contrats`, `datasets`, `documentation`)
  instead of the lists, and objects **without** links are listed too, with zero counts — the
  number of contracts per flow without fetching everything.

Since the server side of an API owns its contract, the contracts owned by the target of a
flow are found with `list_documents(contrat, filters: {proprietaire: ...})`.

A links file that cannot be tied to an object (unreadable YAML, no such object, misplaced) is
left out of the list and named in `warnings` (`path`, `code`, `message`); an empty space gives
an empty list.

```yaml example
document_type: carto_liens
identity: {type: flux, key: FLX-COMMANDE}
content:
  version: 1
  contrats:
  - contrat: CTR-COMMANDES
    operation: POST /commandes
  documentation:
  - document: architecture/commandes
```
