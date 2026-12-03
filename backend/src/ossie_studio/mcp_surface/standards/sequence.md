# Sequence diagram (sequence)

A sequence diagram detailing an object of the map, as Ossie expects it: who exchanges with whom,
in which order, to obtain a result.

Identity: `key` (uppercase letters, digits, dashes), the diagram's own key, e.g. `SEQ-COMMANDE`.
It is distinct from the key of the detailed object. The diagram is stored as two files (a path
given by the agent is refused): `cartographie/sequences/<key in lowercase>.mmd` (the Mermaid) and
`cartographie/sequences/<key in lowercase>.extend.yaml` (its annex).

Content — an object with two fields:

- `mermaid`: the diagram in **pure Mermaid**, a `sequenceDiagram` readable by any Mermaid tool
  (the format of the `urban-sequence` component). Nothing specific to Ossie goes in it. Ossie
  stores it **as is** and only checks its header (`sequenceDiagram`, after blank lines, `%%`
  comments and a `---` front matter). Identifiers: a participant is identified by its Mermaid
  alias (`participant A as API`); a message, a note or a block by a comment `%% @<id>` on the
  line just before it, `<id>` being `m-` (message), `n-` (note) or `b-` (block) followed by 4 to
  8 base36 characters, e.g. `%% @m-7f3a`.
- `extend`: the **annex** (or `null` to keep the current one): what Mermaid cannot carry.
  - `version: 1`;
  - `nom`: the name of the diagram;
  - `detaille`: the **detailed object**, `<type>/<KEY>`, whose type declares
    `x-details: sequence` (or `sequence` in its list; an Interaction: `BusinessInteraction` or
    `ApplicationInteraction`); optional, a diagram may stay unattached;
  - `items.<participant alias>.objet`: the object of the map the participant represents
    (`<type>/<KEY>`, **any type**);
  - `items.<message id>.flux`: the **Flow relationship** the message carries (`<type>/<KEY>` of a
    relationship whose type is based on `Flow`);
  - `items.<id>.description`: a Markdown description (the component's own key).
  Other keys are kept as they are.
- Refusals name the item in cause: `sequence_not_mermaid`, `sequence_annex_unreadable`,
  `sequence_annex_version_unknown`, `sequence_detail_unknown`, `sequence_detail_not_sequence`,
  `sequence_object_unknown`, `sequence_object_not_on_participant`, `sequence_flow_unknown`,
  `sequence_flow_not_flow`, `sequence_flow_not_on_message`.
- Modify a diagram with `patch_document` and JSONPath (`describe_standard jsonpath`) on this
  content, e.g. `$.extend.items['m-7f3a'].flux` or `$.mermaid` (the whole text).

```yaml example
document_type: sequence
identity: {key: SEQ-COMMANDE}
content:
  mermaid: |
    sequenceDiagram
      participant C as Client
      participant A as ERP
      %% @m-7f3a
      C->>A: Créer la commande
      %% @m-91c2
      A-->>C: Commande enregistrée
  extend:
    version: 1
    nom: Passage de commande
    detaille: interaction-applicative/INT-COMMANDE
    items:
      C:
        objet: application/APP-BOUTIQUE
        description: Le site de vente.
      A:
        objet: application/APP-ERP
      m-7f3a:
        flux: flux/FLX-COMMANDE
```
