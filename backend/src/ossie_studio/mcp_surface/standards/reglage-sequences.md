# Sequence settings (reglage_sequences)

The space's settings for sequence diagrams: the space between two participants. One document per
space, without identity: `identity: {}`. Ossie computes where it is:
`cartographie/personnalisation/sequence.yaml`.

Content:

- `participant_gap`: the minimal space between two neighbouring participants, in pixels, a whole
  number from 0 to 400. `null`, or no document, means the drawing's own value: 42.

A sequence may set its own `participant_gap` at the root of its annex (see the `sequence`
standard): the sequence's value wins over the space's, the space's over 42.

A value that is not a whole number from 0 to 400 (`-5`, `401`, `12.5`, `"60"`, `true`) is
refused: `sequence_gap_invalid`. A file written by hand with such a value is reported before
publishing (`sequence_gap_invalid`, a warning), and the drawing uses 42.

Deleting the document removes the setting: the sequences take 42 again, unless they set their own.

```yaml example
document_type: reglage_sequences
identity: {}
content:
  participant_gap: 60
```

```yaml example-patch
document_type: reglage_sequences
document:
  participant_gap: 60
operations:
  - {op: set, path: "$.participant_gap", value: 80}
```

Reading:

- `list_documents(document_type: reglage_sequences)`: the setting when it is written, with
  `participant_gap`, `default` (42) and `problems` for an unreadable value; nothing otherwise;
- `read_document(document_type: reglage_sequences, identity: {})`: the content of the file.
