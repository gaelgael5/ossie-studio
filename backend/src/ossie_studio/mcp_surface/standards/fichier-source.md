# File of the code of a source (fichier_source)

A file of the code of a Git source, as Ossie downloaded it for the collection. The collection
keeps the structure of the code (classes, signatures, routes, documentation comments); this
document type gives the file itself, with the body of the methods, so that an agent can
understand what a service does. **Read-only**: the code is downloaded by the collection
(`collect_source`). `write_documents` and `patch_document` refuse it
(`document_type_read_only`, naming `collect_source`). Needs the right to read the sources of
the space, as the raw Explorer.

Identity: `source` (slug of the source) and `path`, the path of the file from the root of the
repository — exactly `x-ossie-source.file` of an operation of a contract rebuilt from the code
(`info.x-ossie-origin: code`), or `source.file` of a method in an `extension_raw`.

## Reading a file

`read_document(document_type: fichier_source, identity: {source, path})` gives:

- `content.text`: the text of the file (or of the range read);
- `content.encoding`: `utf-8`, `utf-8-sig`, `cp1252` or `latin-1`;
- `content.line_count`: the number of lines of the whole file;
- `content.line_start`, `content.line_end`: the lines given (counted from 1, as
  `x-ossie-source.line`);
- `content.size_bytes`: the size of the whole file;
- `content.commit`, `content.commit_date`: the commit of the downloaded copy. The file is the
  one of the copy as it is now: compare with the date of the last collection to know whether the
  code may have changed since.

A file larger than one response (`document_max_bytes` of `list_document_types`) is refused
(`source_file_too_large`, with its `line_count`): read it by ranges with `line_start` and
`line_end` (arguments of `read_document`, for this document type only). To read the method of an
operation, start from `x-ossie-source.line` and read a few dozen lines.

A file of more than 5 MiB (5,242,880 bytes), which the collection does not analyse either, is
refused even with a range (`source_file_over_limit`, with its `size_bytes` and `max_bytes`).

## Listing files

`list_documents(document_type: fichier_source, identity: {source}, filters: {directory})`: the
files of a directory and of its sub-directories, paginated, each one with its `size_bytes`; the
response also gives the `commit` read. The directory is required: listing the whole repository
is refused (`source_file_directory_required`). A very large directory stops at 20,000 files
(`truncated: true`): narrow the directory.

## Searching the code

`list_documents(document_type: fichier_source, identity: {source}, filters: {text})`: the lines
of the files of the source that contain the text, as they are in the downloaded copy (the commit
of the last collection, the one `read_document` reads). No index: the search reads the files
when asked.

- `filters.text`: a literal text; or `filters.pattern`: a regular expression in RE2 syntax (no
  look-ahead or look-behind, no back-reference). Not both. One line at a time: a text with a
  line break is refused.
- `filters.case`: `sensitive` (default) or `insensitive`.
- `filters.directory` (optional): search only this directory and its sub-directories.
- Without `identity.source`: every Git source of the space is searched; the sources that cannot
  be read (not Git, code not downloaded yet) are listed in `sources_skipped` with their reason.
  A source that is named and cannot be read is refused.

Each document listed is one line found: `identity` `{source, path}`, `line` (counted from 1),
`text`, and up to 2 lines before (`before`) and after (`after`). Give `identity` and `line` to
`read_document` (`line_start`) to read the code around it. The response also gives `sources`
(each source searched, with its `commit`), `files_searched` and `truncated`.

Limits: at most 200 lines found (`truncated: true` beyond: narrow the text, the source or the
directory); a line shown is cut after 300 characters; files over 1 MB (`files_too_large`, a
count) and binary files are not searched; `.git` and the files excluded by the manifest are
never read. Nothing found gives an empty list, not a refusal.

Refusals of a search: `source_search_both`, `source_search_multiline`,
`source_search_pattern_invalid`, `list_filter_invalid` (an empty text), and those of a path
(`directory`) and of a source below.

## Refusals

Each refusal has its own code and never shows a path of the server:

- `source_file_path_absolute`, `source_file_path_outside` (`..`), `source_file_path_invalid`;
- `source_file_link`: the path goes through a symbolic link of the repository;
- `source_file_git_dir`: a file under `.git`;
- `source_file_excluded`: excluded by the manifest of the source (exclusions, or outside its
  directories) — what the collection does not read is not read here either;
- `source_file_binary`: not a text file;
- `source_file_not_found`, `source_file_not_a_file`;
- `source_not_found` (unknown source), `source_not_git` (a database source has no files),
  `source_not_downloaded` (no collection yet: run `collect_source`);
- `source_file_lines_invalid`, `source_file_too_large`.

## From a contract rebuilt from the code to its description

1. `list_documents(document_type: contrat)` then `read_document(document_type: contrat_version)`
   on the most recent version rebuilt from the code;
2. for each operation, `x-ossie-source: {file, line}` →
   `read_document(document_type: fichier_source, identity: {source, path: file}, line_start: line)`;
3. write the description of the contract: `patch_document` on `$.description` of the `contrat`
   (in the draft of the person; nothing is published).
