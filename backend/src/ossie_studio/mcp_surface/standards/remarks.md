# Remarks

Remarks are comments people pin on published objects, with a conversation: read them and reply for the user, never more.

## Not the Curation review

`get_review` and `apply_review` are the **review of the Curation** (what changed in the raw of a
source since its previous collection). They have nothing to do with remarks. Remarks are read with
`list_remarks` and `read_remark`, and answered with `reply_remark`.

## What a remark is

- It targets one **published** object of a space, by its file path relative to the root of the
  space (`path`), and optionally one of its properties (`property_path`, e.g. `nom` or
  `proprietes.format`; `null` = the whole object). It is never in a draft and is never published.
- It is **public** (seen by everyone holding the "Remarks" right who can see the object) or
  **private** (seen by its author and its recipients only).
- Its **recipients** are the people tagged on it.
- Its first message is the text of the remark; the others are the replies.
- `state` is `open`, `resolved` (`resolved_at` is set) or `orphan` (`orphaned_at` is set: its
  object or property is no longer found in the published content of the base branch, for
  instance a file removed outside Ossie-studio; it stays readable).
- A remark belongs to the whole space. When a publication on the base branch moves or renames
  its object, the remark follows the new `path`; when it deletes the object (or the targeted
  property), the open remark is resolved with a system message (`kind` `object_deleted` or
  `property_deleted`, no author).

## The three primitives

- `list_remarks`: the remarks the user can see, most recently active first. Filters: `space`
  (omit it for every space where the user takes part), `path`, `state` (`open` by default,
  `resolved`, `orphan`, `all`), `tagged: true` for those where the user is a recipient, `limit`.
  `truncated: true` means more remarks match than `limit`.
- `read_remark`: one remark (`remark`, its id) and all its `messages`.
- `reply_remark`: adds a message (`text`, Markdown, not empty) to a remark, **on behalf of the
  user you act for**. The message carries `by_agent: true` and your name in `agent_label`; the
  screen shows it as written by an agent for that user. An API key acts for nobody and cannot
  reply.

Agents never create, resolve, reopen, tag or delete a remark: no primitive allows it. If a remark
calls for a change of the object, propose the change to the user (or make it in their draft with
`patch_document` / `write_documents`), then reply to say what was done.

## Rights and refusals

The user's rights apply, read again at every call: the "Remarks" right on the space, seeing the
space, and reading the domain of the object (the map for a map object...).

- `primitive_forbidden`: the user holds the "Remarks" right nowhere (or your agent profile lacks
  the primitive).
- `remarks_forbidden` (`space`): the user lacks the "Remarks" right on that space.
- `remark_not_found` (`remark`): unknown remark, or one the user cannot see (a private remark of
  others, an object of a domain the user does not read). Both cases look the same on purpose.
- `remark_purged` (`remark`, `space`): the remark was resolved, then deleted with its
  conversation after the retention delay; nothing of it can be read any more.
- `remark_reply_requires_person`: an API key tried to reply.
- `remark_text_empty`, `remark_path_invalid`, `remark_state_unknown` (`accepted`): fix the
  argument.
