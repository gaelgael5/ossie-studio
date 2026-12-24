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
  - `description`: the description of the whole diagram, plain text (shown on the sequence
    screen and on the card of the objects it details or cites); keep it when rewriting the
    annex, leave it out only to remove it;
  - `detaille`: the **detailed object**, `<type>/<KEY>`, whose type declares
    `x-details: sequence` (or `sequence` in its list; an Interaction: `BusinessInteraction` or
    `ApplicationInteraction`); optional, a diagram may stay unattached;
  - `items.<participant alias>.reference`: the object of the map the participant represents,
    **any type**;
  - `items.<message id>.reference`: the **Flow relationship** the message carries (a
    relationship whose type is based on `Flow`);
  - a `reference` is the component's own key, `{cle, type, nom}`: `cle` = the key of the object,
    `type` = the slug of its type, `nom` = its readable name (the source of the name stays the
    object: the screen shows the current name). It is found by its type and key, or else by its
    key alone when only one type has it. The component draws a marker on the element;
  - `diagram.references`: objects linked to the whole diagram, a list of `{cle, type, nom}`
    without role (optional);
  - `items.<id>.description`: a Markdown description (the component's own key).
  - `items.<participant alias>.icon`: the name of the icon drawn above the participant, from the
    catalog (`icone_sequence`: Ossie's base set and the space's SVGs). The screen proposes the
    icon of the object's type when the participant is linked; an agent writes it explicitly.
    A name absent from the catalog is kept and reported before publishing
    (`sequence_participant_icon_unknown`, a warning): the participant is drawn without an icon.
  - `participant_gap` (at the root of the annex): the space between two participants of this
    diagram, a whole number of pixels from 0 to 400. It wins over the space's setting
    (`reglage_sequences`), which wins over 42. An invalid value is reported before publishing
    (`sequence_gap_invalid`, a warning) and ignored.
  Other keys are kept as they are. Like `description`, `icon` and `participant_gap` are written
  as sent: keep them when rewriting the annex, leave them out only to remove them;
  `patch_document` changes only what its operations name.
- **Former keys**: an annex written before `reference` carries `items.<alias>.objet` or
  `items.<id>.flux` (`<type>/<KEY>`). It is read as if it carried the equivalent `reference`
  (`read_document` returns the `reference`), and any write of the annex replaces them by
  `reference`: a write that still sends `objet` or `flux` is accepted and converted. Never send
  both for the same item.
- Refusals name the item in cause: `sequence_not_mermaid`, `sequence_unreadable` (the Mermaid
  does not parse; the detail gives the line), `sequence_annex_unreadable`,
  `sequence_annex_version_unknown`, `sequence_detail_unknown`, `sequence_detail_not_sequence`,
  `sequence_object_unknown`, `sequence_object_not_on_participant`, `sequence_flow_unknown`,
  `sequence_flow_not_flow` (the message's reference is not a Flow relationship),
  `sequence_flow_not_on_message`, `sequence_item_reference_invalid` (a `reference` without `cle`
  or `type`). A broken reference already in the stored annex (the object was deleted since) does
  not prevent the write; a new one is refused.
- Modify a diagram with `patch_document` and JSONPath (`describe_standard jsonpath`) on this
  content, e.g. `$.extend.items['m-7f3a'].reference` or `$.mermaid` (the whole text).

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
        reference: {cle: APP-BOUTIQUE, type: application, nom: Boutique}
        description: Le site de vente.
      A:
        reference: {cle: APP-ERP, type: application, nom: ERP}
      m-7f3a:
        reference: {cle: FLX-COMMANDE, type: flux, nom: Commande}
```
