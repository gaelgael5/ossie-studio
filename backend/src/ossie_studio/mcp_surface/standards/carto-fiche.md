# Produced sheet of a map object (carto_fiche)

A Markdown sheet written by Ossie for one object of the map and one template (`gabarit`) of its
type: the name, documentation and properties of the object, then the objects related to it, each
cited by its name with a link to its page, followed by the filled properties of the relationship
that the template keeps. Sheets exist for the types where a template was added
(tab « Producteurs de contenu » of the type page); they are made to be indexed by a document
search engine, so that an agent reads one short sheet instead of opening the files one by one.

**Read-only**: a sheet is produced by the `publication` of the space, from the templates of the
type. `write_documents` and `patch_document` refuse it (`document_type_read_only`, naming the
publication). To change a sheet, change the object, its relationships or the template, then
publish. A sheet edited by hand in the repository is not protected: it is rewritten by the next
production.

When: sheets are computed by the publication only, never while a draft is edited. Each
publication recomputes the sheets that what it publishes can change (the sheet of a changed
object and those of its direct neighbours, every sheet of a type whose templates or schema
changed), writes only those whose content differs, removes those of a deleted object, template
or type, and joins them to the same commit as the published changes. A sheet that cannot be
computed stops the publication. While a publication waits in the queue, the corrections a
reviewer saves on its branch recompute the sheets they touch the same way, and « Accepter et
fusionner » first merges the base into the branch and recomputes its sheets, so that two
queued publications touching the same sheet never conflict on the forge. A sheet can still
drift from the published state (a pull request merged by hand on the forge, a sheet edited by
hand): the check of the screen (tab
« Producteurs de contenu » of a type, tab « Fiches produites » of the space) recomputes the
sheets on the published branch and counts those up to date, different, missing or extra, and
« Tout régénérer » fixes them in the draft of the person, who publishes them.

Identity: `type` (slug of the type of the object), `key` (functional key of the object) and
`gabarit` (name of the template: a slug, no dot). Ossie computes where it is:
`cartographie/generated/<type>/<object>.<gabarit>.gab.md`, where `<object>` is the name of the
object file without its extension (its key in lowercase). Example: the object
`cartographie/objets/application/portail-client.yaml` and the template `indexation` give
`cartographie/generated/application/portail-client.indexation.gab.md`.

The file starts with a YAML header (`type`, `cle`, `gabarit`), so that a sheet read alone stays
identifiable, then the Markdown body. Each line of a relationship section cites the object at the
other end, then the properties of the relationship itself that have a value, label then readable
value (label of an enumerated value, label of a referential value when the referential has one),
separated by « ; »: `- [CRM](/cartographie/objets/application/CRM) — Protocole : REST ;
Fréquence : quotidienne`. A relationship with no filled property gives the link alone. Two
relationships to the same object whose written properties differ give two lines.

The template chooses those properties direction by direction: in the section `gabarits` of the
extension file of the type, `proprietes_relation_decochees` lists, per box
`{relation, sens, proprietes}` (`sens`: `sortantes` when the object is the source, `entrantes`
when it is the target), the properties of the relationship **not** written. Every property is
written by default, including one added later to the relationship type; a listed property that
no longer exists is ignored and removed at the next save of the template. `vus.proprietes_relation`
records, per box, the relationship properties as they were at the last setting (the screen marks
the others as new).

Each relationship section of the body cites at most the
cap of its template (`plafond_par_section`, 200 lines by default), the first ones by name; beyond
that, a last line says how many links are not shown (« … et 37 autres liens non affichés »).

Content returned by `read_document` — an object with:

- `type`, `cle`, `gabarit`: the header of the sheet;
- `markdown`: the body of the sheet.

A file without a readable header (edited by hand) comes back as `markdown` alone, holding the
whole text.

Reading:

- `list_documents(document_type: carto_fiche, identity: {type})`: the sheets of a type, by
  object key then template; `identity: {gabarit}` gives the sheets of a template; without
  identity, every sheet of the space;
- `read_document(document_type: carto_fiche, identity: {type, key, gabarit})`: one sheet. A
  partial identity (`{key}`, `{key, gabarit}`) is completed when a single sheet carries it.
- Reading a sheet follows the right to see the object: a sheet is refused to whoever cannot
  open the object page.

Rights in the search index: a sheet is a file of the space's Git repository, and the document
search engine indexes it with the rights of that repository. Anyone who can read the repository
can read every sheet there; nothing is filtered by type in the index. Only the read primitives
of Ossie above follow the right to see the object.
