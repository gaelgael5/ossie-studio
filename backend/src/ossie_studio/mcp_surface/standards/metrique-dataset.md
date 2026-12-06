# Model metric (metrique_dataset)

A **model metric** of a domain: a quantitative measure computed on one or more datasets of
the same nature (all consultable, or all virtual). A "dataset metric" is a model metric on a
single dataset. Metrics can be written on derived datasets too: they do not change the
dataset. Ossie keeps it in `<domain>.domain.yaml`.

Identity: `domain` and `name` (unique in the domain). Frozen.

Content — two parts, like a dataset:
- `ossie`: the Ossie 0.1.1 metric, official names: `name` (optional, must match the
  identity), `expression` (one `ANSI_SQL` dialect, required, not empty), `description`.
  Ossie-studio does not keep `ai_context` or `custom_extensions`.
- `extension` (outside the standard, kept beside the metric in `<domain>.domain.yaml`):
  `datasets` (at least one dataset of the domain, all of the same nature) and `datatype`
  (optional, one of the Ossie-studio field types: String, Integer, Decimal, Float, Boolean,
  Date, Time, DateTime, DateTimeTz, Opaque).

Refused (`write_content_invalid`): an empty expression (`$.ossie.expression`), a name already
taken (`$.ossie.name`), an unknown type (`$.extension.datatype`), no dataset, a dataset that
is not in the domain, or datasets mixing consultable and virtual (`$.extension.datasets`).

Removing a dataset from the domain removes the metrics computed on it.

```yaml example
- document_type: domaine
  identity: {name: ventes}
  content: {label: Ventes}
- document_type: dataset
  identity: {domain: ventes, name: commande}
  content:
    ossie:
      name: commande
      source: boutique.commande
      fields:
        - {name: montant, expression: {dialects: [{dialect: ANSI_SQL, expression: montant}]}}
    extension: {consultable: true, derived: false}
- document_type: metrique_dataset
  identity: {domain: ventes, name: chiffre_affaires}
  content:
    ossie:
      expression: {dialects: [{dialect: ANSI_SQL, expression: SUM(commande.montant)}]}
      description: Total des montants commandés.
    extension: {datasets: [commande], datatype: Decimal}
```
