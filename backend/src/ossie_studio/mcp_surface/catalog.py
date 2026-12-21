"""Catalogue des primitives MCP : la source de vérité, déclarée dans le code.

Pendant du catalogue des capacités (`authz/catalog.py`). Chaque primitive a un
identifiant stable (le nom de l'outil vu par l'agent, jamais renommé : il est
stocké dans les profils agents), un domaine, la mention lecture ou écriture, et
**la capacité humaine qu'elle suppose**. Cette dernière rend calculable la borne
d'un agent connecté pour une personne : il ne fait jamais plus qu'elle.

Règle de correspondance : une primitive suppose la même capacité que l'écran
équivalent de l'IHM.

Les libellés d'écran sont traduits côté interface (clés i18n `mcpPrim.<id>`) ;
la description ci-dessous est celle que lit l'agent. Les arguments et leur
exécution vivent dans `primitives.py` (un test vérifie que les deux concordent).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from ossie_studio.authz.kind_rights import ASSET, CREATE, DELETE, REVIEW, UPDATE

Access = Literal["read", "write"]


@dataclass(frozen=True)
class Primitive:
    id: str
    domain: str
    access: Access
    capability: str
    description: str
    # Propre au brouillon d'une personne : sans objet pour une clé d'API (aucune
    # personne derrière), donc jamais proposé à une clé. Toute écriture l'est.
    person_only: bool = False
    # Annoncés au client MCP (annotations) : un geste destructif lui fait demander
    # confirmation à la personne ; idempotent = le rejeu ne change rien.
    destructive: bool = False
    idempotent: bool = False
    # Publie (fait entrer un changement dans la version de référence). Jamais
    # donné à un compagnon, quel que soit son profil agent : garde-fou voulu au
    # cadrage de l'epic « Compagnons » (Gael, 02/12/2026). Aucune primitive ne
    # publie aujourd'hui ; le drapeau rend la règle vraie le jour où il en viendra une.
    publishes: bool = False
    # (clé de genre, action) des droits par genre (ticket 6aee9bd6, `authz/kind_rights.py`) :
    # sur un espace, `authorize` décide par `KindRights.allows`, dont le repli est
    # `capability` — sans réglage par genre, rien ne change ; avec, la primitive suit le
    # même droit que la route de l'écran équivalent.
    kind: tuple[str, str] | None = None
    # D'autres actions du même genre qui ouvrent aussi la primitive (ticket 7c2b2a5e) :
    # retenir un asset le crée s'il n'est pas retenu, le modifie sinon. La route de l'écran
    # entre avec « créer » ou « modifier » puis exige l'action exacte une fois l'état lu ;
    # la primitive fait de même (`writes.retain_asset`).
    kind_also: tuple[str, ...] = ()


# L'ordre fixe l'affichage. Une primitive ajoutée ici n'est donnée à aucun
# profil agent existant, sauf à ceux marqués « toutes les primitives de lecture »
# s'il s'agit d'une lecture.
_DRAFT_NOTE = (
    " With view='draft', items marked unpublished come from the user's draft: "
    "not validated, not yet published."
)

CATALOG: tuple[Primitive, ...] = (
    # --- Se repérer
    Primitive(
        id="list_spaces",
        domain="spaces",
        access="read",
        capability="spaces:read",
        description=(
            "List the Git spaces you can see, each with its slug and its branches (the base "
            "branch first). Name the space by its slug in 'space' with the other tools; omit "
            "'branch' for the base branch."
        ),
    ),
    Primitive(
        id="list_versions",
        domain="spaces",
        access="read",
        capability="spaces:read",
        description="List the published versions (numbered snapshots) of a branch.",
    ),
    # --- Pages de l'application (Gael, 08/12/2026)
    Primitive(
        id="get_current_page",
        domain="spaces",
        access="read",
        capability="spaces:read",
        description=(
            "Tell which page of Ossie-studio the user is looking at: its path and url, the "
            "space viewed, the document the page shows (document_type and identity, to read "
            "with read_document) and the object selected on it. Known from the user's last "
            "message to the companion. Only when acting for a user."
        ),
        person_only=True,
        idempotent=True,
    ),
    Primitive(
        id="get_document_url",
        domain="spaces",
        access="read",
        capability="spaces:read",
        description=(
            "Give the url of the Ossie-studio page that shows a document (document_type and its "
            "full identity, as read_document takes them), to hand it to the user as a link to "
            "click, e.g. at the end of a work: 'consult the theme here'. The url carries the "
            "space; the page opens on the branch the user views."
        ),
        idempotent=True,
    ),
    Primitive(
        id="snapshot_model",
        domain="cartographie",
        access="read",
        capability="cartographie:read",
        description=(
            "Render a carto_modele as the page draws it (Mermaid flowchart or PlantUML "
            "ArchiMate text), with its nodes, connections and what could not be drawn: use it "
            "after changing a model to check the result of your work. view='draft' shows the "
            "user's unpublished changes."
        ),
        idempotent=True,
    ),
    # --- Améliorer l'agent : journaux et journal des échanges (administrateurs, 08/12/2026)
    Primitive(
        id="query_logs",
        domain="admin",
        access="read",
        capability="settings:read",
        description=(
            "Search the copy of the server logs kept in the database (when an administrator "
            "turned it on): by period, level, event name and text, newest first. Administrators "
            "only. E.g. event='mcp_call' to see the tool calls and their outcome."
        ),
        person_only=True,
        idempotent=True,
    ),
    Primitive(
        id="list_companion_turns",
        domain="admin",
        access="read",
        capability="settings:read",
        description=(
            "List the turns of the companion journal (every exchange with the companion: "
            "message, tool calls, answer), newest first, filtered by user, text or failed tool "
            "calls. Administrators only. Read one with read_companion_turn."
        ),
        person_only=True,
        idempotent=True,
    ),
    Primitive(
        id="read_companion_turn",
        domain="admin",
        access="read",
        capability="settings:read",
        description=(
            "Read one turn of the companion journal: the message and its screen context, each "
            "tool call with its arguments, result, outcome and duration, and the answer. "
            "Administrators only. Useful to see why a call failed and how to avoid it."
        ),
        person_only=True,
        idempotent=True,
    ),
    # --- Le brouillon de la personne
    Primitive(
        id="get_my_draft",
        domain="drafts",
        access="read",
        capability="spaces:read",
        description=(
            "Show what the user changed on a branch and has not published yet (created, "
            "modified or deleted files), and which of them also changed on the published side "
            "since. Only when acting for a user."
        ),
        person_only=True,
    ),
    Primitive(
        id="get_publish_readiness",
        domain="drafts",
        access="read",
        capability="spaces:read",
        description=(
            "Tell whether the user's draft on a branch can be published now, and if not why "
            "(conflicts, impacts to check, validation errors or validation still running, "
            "missing credential, no right, a publication of the user still pending, or "
            "publications waiting on the branch for a user who can merge), with the validation "
            "counts, the place of the user's validation pass in the queue, the user's pending "
            "publication (pull request link), the number of pending publications, and the "
            "user's set-aside changes (whether setting aside is possible and how many objects it "
            "would take, the set-aside count, what prevents recalling them): the same answer as "
            "the publication page, at the same moment. Only when acting for a user."
        ),
        person_only=True,
    ),
    # --- Préparer la publication du brouillon (rien ne se publie ici)
    Primitive(
        id="get_merge_conflicts",
        domain="drafts",
        access="read",
        capability="spaces:read",
        description=(
            "List the objects of the user's draft that changed on the published side and need a "
            "decision: for each conflicting property, the base, published ('theirs') and draft "
            "('mine') values; also the objects auto_merge can merge alone. Give a path to get "
            "that object's three full versions and the proposed merge."
        ),
        person_only=True,
    ),
    Primitive(
        id="resolve_merge",
        domain="drafts",
        access="write",
        capability="spaces:read",
        description=(
            "Resolve one object in conflict: per conflicting JSON pointer keep 'theirs', 'mine' "
            "or a value; or, for an object deleted on one side, accept the deletion or not. "
            "Every conflict must be decided. Keeping the published version discards the user's "
            "change. Written to the user's draft (not published)."
        ),
        person_only=True,
        destructive=True,
    ),
    Primitive(
        id="auto_merge",
        domain="drafts",
        access="write",
        capability="spaces:read",
        description=(
            "Merge into the user's draft every object changed on the published side that merges "
            "without conflict; the others stay in conflict (see get_merge_conflicts)."
        ),
        person_only=True,
        idempotent=True,
    ),
    Primitive(
        id="list_impacts",
        domain="drafts",
        access="read",
        capability="spaces:read",
        description=(
            "List the impacts of the user's draft: objects that read what the draft changed, "
            "verified or not. Every impact must be verified before publishing."
        ),
        person_only=True,
    ),
    Primitive(
        id="verify_impact",
        domain="drafts",
        access="write",
        capability="spaces:read",
        description=(
            "Attest that an impact was checked and needs no change. Valid while the objects it "
            "reads do not change; recorded in the publication commit as made by you, the agent."
        ),
        person_only=True,
        idempotent=True,
    ),
    Primitive(
        id="get_validation_log",
        domain="drafts",
        access="read",
        capability="spaces:read",
        description=(
            "Validation state of the branch as the user sees it (with the draft), the same as "
            "the publication page: asks for a validation pass without waiting for it, then "
            "returns each file's status (valid, error, warning, to_validate, deleted), its "
            "problems (errors block wherever they are, even if already in the published "
            "version; warnings inform), the counts, the progress and the place of the pass in "
            "the queue. Call again while queue.state is set to follow the pass."
        ),
        person_only=True,
    ),
    Primitive(
        id="get_commit_message",
        domain="drafts",
        access="read",
        capability="spaces:read",
        description=(
            "Read the commit message of the user's next publication on a branch: the 'Commit "
            "comment' field of the publication page (empty if none yet; has_draft false when "
            "there is nothing to publish). Only set_commit_message fills that field: a text shown "
            "in the chat does not. If set_commit_message is not among your tools, tell the user "
            "to grant 'Write the commit comment' in the agent profile given to you. Only when "
            "acting for a user."
        ),
        person_only=True,
    ),
    Primitive(
        id="set_commit_message",
        domain="drafts",
        access="write",
        capability="spaces:read",
        description=(
            "Write the commit message of the user's next publication on a branch into the "
            "'Commit comment' field of the publication page: replaces the whole text (first "
            "line = title, blank line, details). When the user asks you to write, draft or "
            "propose the commit message, call this tool with your text instead of only showing "
            "it in the chat: the user confirms the write, then sees it in the field and can "
            "change it before publishing. You never publish. Needs a draft with changes. Kept "
            "with the draft; reset once published."
        ),
        person_only=True,
        idempotent=True,
    ),
    # --- Lire un schéma, quel que soit son domaine (ticket 06ef8679)
    Primitive(
        id="read_schema",
        domain="spaces",
        access="read",
        # Visible de qui lit un espace ; la capacité du domaine désigné par le
        # chemin (sources, curation, référentiels, cartographie) est vérifiée à
        # l'appel, sur l'espace visé.
        capability="spaces:read",
        description=(
            "Read a schema of the space. For the content of a document type, by document type "
            "and what types it, never a path: document_type='carto_objet' + type (schema of an "
            "object of that map type), document_type='referentiel_valeur' + referentiel (model "
            "of the reference list). A document type whose content depends on no type (models, "
            "processes, tags...) is described by describe_standard instead. A raw or asset "
            "schema: document_type='schema_raw' "
            "or 'schema_asset' + identity {source, name} (list_documents). Returns "
            "kind ('raw', 'asset', 'referentiel', 'carto_type'), "
            "version (content id in the branch read), unpublished, schema and extras. By "
            "default (resolved=true) the effective schema: a raw schema as collected "
            "(references resolved); an asset merged with its human work, extras carrying "
            "its business enrichment (business name, description, concept, tags per field) "
            "and status (orphan); a reference data set model with its key under 'x-key'; "
            "a cartography type as the schema of one object file (key, name, documentation, "
            "source and target for a relationship, then 'proprietes': ArchiMate attributes "
            "and added properties), extras carrying the ArchiMate type, layer and nature. "
            "resolved=false: the file as written. Needs the same right as the screen of "
            "that domain." + _DRAFT_NOTE
        ),
        idempotent=True,
    ),
    # --- Sources et schémas bruts
    Primitive(
        id="get_reference_graph",
        domain="sources",
        access="read",
        capability="sources:read",
        description=(
            "Neighbourhood of a raw object in the reference graph: what it references "
            "(direction='outgoing'), who references it across all sources of the space "
            "(direction='incoming'), or both, over 1 to 3 levels. Edges carry the field, the "
            "kind (field, list, map, inherits, foreign_key) and the cardinality. Use it to find "
            "the objects that reference an object instead of reading every schema. Limits: a "
            "reference left unresolved (external type) has no incoming side; across two "
            "sources only SQL foreign keys are linked. Truncated beyond 40 nodes. Not for the map: "
            "the relationships around a carto_objet are listed by list_documents "
            "(document_type='carto_objet', filter 'voisin_de', both directions, 1 to 3 levels "
            "with 'profondeur'; or 'source' / 'cible' for one direction)." + _DRAFT_NOTE
        ),
        idempotent=True,
    ),
    # --- Assets (curation)
    Primitive(
        id="get_review",
        domain="curation",
        access="read",
        capability="curation:review",
        description=(
            "Show what needs a decision on a source, the same review as the Curation screen: "
            "the raw of the source's last collection compared with its previous collection "
            "(raw is kept per space, whatever the branch that collected it), against the "
            "assets of the branch read. Retained objects whose raw changed or no longer "
            "matches the asset, retained objects that disappeared from raw, new objects of "
            "the last collection. head_sha is the published head: give it to apply_review, "
            "refused with review_stale if the published branch moved since."
        ),
        kind=(ASSET, REVIEW),
    ),
    # --- Écriture : curation (toujours dans le brouillon de la personne)
    Primitive(
        id="retain_asset",
        domain="curation",
        access="write",
        capability="curation:write",
        description=(
            "Retain a raw object as an asset of the semantic layer, whole or only some fields. "
            "Written to the user's draft (not published)."
        ),
        person_only=True,
        idempotent=True,
        kind=(ASSET, CREATE),
        kind_also=(UPDATE,),
    ),
    Primitive(
        id="remove_asset",
        domain="curation",
        access="write",
        capability="curation:write",
        description=(
            "Remove an asset (its raw object stays). Written to the user's draft (not published)."
        ),
        person_only=True,
        destructive=True,
        idempotent=True,
        kind=(ASSET, DELETE),
    ),
    Primitive(
        id="enrich_asset",
        domain="curation",
        access="write",
        capability="curation:write",
        description=(
            "Set the business enrichment of an asset and of its fields: business name, "
            "description, concept, tags. Only the given keys change; an empty value removes "
            "the key. Written to the user's draft (not published)."
        ),
        person_only=True,
        idempotent=True,
        kind=(ASSET, UPDATE),
    ),
    Primitive(
        id="refresh_assets",
        domain="curation",
        access="write",
        capability="curation:write",
        description=(
            "Refresh the retained assets of a source from their raw objects (all, or the given "
            "ones): structure from the raw, enrichment kept. Written to the user's draft."
        ),
        person_only=True,
        kind=(ASSET, UPDATE),
    ),
    Primitive(
        id="apply_review",
        domain="curation",
        access="write",
        capability="curation:review",
        description=(
            "Apply decisions to the review read with get_review on view='draft' (same "
            "head_sha; the review of the Curation screen, last collection compared with the "
            "previous one): refresh changed fields, add appeared fields, remove disappeared "
            "fields or objects, retain new objects, from the raw of the last collection. "
            "Undecided changes are left as they are. Every decision must match the review. "
            "Written to the user's draft."
        ),
        person_only=True,
        destructive=True,
        kind=(ASSET, REVIEW),
    ),
    # --- Remarques (epic « Remarques », ticket 6) : lire et répondre, jamais créer,
    # résoudre, rouvrir, taguer ni supprimer (décision de Gael).
    Primitive(
        id="list_remarks",
        domain="remarks",
        access="read",
        capability="remarks:use",
        description=(
            "List the remarks (comments people pin on published objects, as in a slide "
            "review) that the user can see, most recently active first: by space, by object "
            "path, by state ('open' by default, 'resolved', 'orphan', 'all'), or only those "
            "where the user is tagged. Not the Curation review: that is get_review. Read one "
            "with read_remark; the rules: describe_standard 'remarks'."
        ),
        idempotent=True,
    ),
    Primitive(
        id="read_remark",
        domain="remarks",
        access="read",
        capability="remarks:use",
        description=(
            "Read one remark and its whole conversation (each message with its author, date, "
            "and the agent that wrote it for its author, if any)."
        ),
        idempotent=True,
    ),
    Primitive(
        id="reply_remark",
        domain="remarks",
        access="write",
        capability="remarks:use",
        description=(
            "Add a reply to the conversation of a remark, on behalf of the user: it is shown "
            "as written by you for the user. Agents cannot create, resolve, reopen, tag or "
            "delete remarks. Only when acting for a user."
        ),
        person_only=True,
    ),
    # --- Sources (lectures, puis écritures dans le brouillon de la personne)
    Primitive(
        id="get_collect_status",
        domain="sources",
        access="read",
        capability="sources:collect",
        description=(
            "State of the last collection of a source launched by the user (running, done, "
            "failed, or stopped from the screen: nothing recorded), with its progress and "
            "report."
        ),
        person_only=True,
    ),
    Primitive(
        id="declare_source",
        domain="sources",
        access="write",
        capability="sources:declare",
        description=(
            "Declare a data source on a branch: Git repository or database (contracts are "
            "deposited in the Contracts space, deposit_contract). Same checks as the screen. "
            "The raw of a source is shared by the space: a source of the same name already "
            "collected with other settings is refused (source_collected_with_other_settings). "
            "Written to the user's draft."
        ),
        person_only=True,
    ),
    Primitive(
        id="update_source",
        domain="sources",
        access="write",
        capability="sources:declare",
        description=(
            "Change the label, connection or parameters of a source (its triage rules are "
            "kept), its contract naming rule (contract_naming; omitted: kept) or its owner "
            "(owner: 'type/KEY' of a cartography object of a type checked 'source owner'; "
            "omitted: kept; empty: removed) or its contract domain (contract_domain: slug of a "
            "domain of the Contracts space, the default domain of expose_contract; omitted: "
            "kept; empty: removed). update_contracts_owner: true also gives the new "
            "owner to the contracts exposed from the source that had the previous owner or "
            "none (contracts_owner in the response). Written to the user's draft."
        ),
        person_only=True,
        idempotent=True,
    ),
    # Ticket 369cfbd2 : « MCP : lecture des préréglages, et choix d'un préréglage par
    # l'outil d'écriture d'une source » (le choix passe par declare_source / update_source).
    Primitive(
        id="list_contract_naming_presets",
        domain="sources",
        access="read",
        capability="sources:read",
        description=(
            "Contract naming presets of the space: slug, label, template, remove_words, "
            "key_template (optional: gives the contract key, otherwise taken from the name), and "
            "the sources that use each one (used_by). A source uses a preset with "
            "contract_naming: {preset: <slug>} in declare_source or update_source; changing "
            "a preset renames the contracts of every source that uses it."
        ),
    ),
    Primitive(
        id="delete_source",
        domain="sources",
        access="write",
        capability="sources:declare",
        description=(
            "Delete a source from the branch, with its downloaded code and collection index. "
            "Written to the user's draft; its raw objects leave the space at once (undoing "
            "the deletion brings the source back without them: collect it again)."
        ),
        person_only=True,
        destructive=True,
    ),
    Primitive(
        id="collect_source",
        domain="sources",
        access="write",
        capability="sources:collect",
        description=(
            "Collect a source: read it and store its raw schemas for the space (the user's "
            "draft is not changed). Long task: "
            "returns the report if it finishes quickly, otherwise its state; then follow it "
            "with get_collect_status. A collection already running is not started again."
        ),
        person_only=True,
    ),
    # Déposer et retirer une version d'un contrat de l'espace Contrats (tickets e3ea0336,
    # 118300dc) : Gael, « les MCP restent, juste ça bouge l'endroit où ça les stocke ».
    Primitive(
        id="deposit_contract",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Deposit a file as a new version of a contract of the Contracts space, in the "
            "contract's format (OpenAPI 3.x, GraphQL, WSDL 1.1 or 2.0, or Avro; a Swagger 2.0 "
            "file is converted to OpenAPI 3 and kept alongside); a file of another "
            "format is refused. Never replaces an existing version: remove it first. Nothing "
            "is written to raw. Written to the user's draft."
        ),
        person_only=True,
    ),
    # Version par URL (ticket 61508122) : l'agent déclare l'URL et demande sa lecture
    # directe ; le parcours « Ouvrir » puis dépôt d'un portail SSO reste humain.
    Primitive(
        id="deposit_contract_from_url",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Add a version to a contract of the Contracts space (or, with 'schema_key', to one "
            "of its additional schemas) by URL: the server reads the URL directly, without "
            "authentication, and keeps a copy with the URL and the date. A protected URL "
            "(sign-in portal, 401/403, HTML page) is refused and nothing is written "
            "(contract_url_protected): only a person can open it and deposit the file. A file "
            "of another format is refused. Never replaces an existing version. Written to the "
            "user's draft."
        ),
        person_only=True,
    ),
    # Exposer un contrat collecté (ticket 1ffc4aab) : nom et clé de la règle de nommage de
    # la source, contrat existant reconnu par la clé calculée, comme la fenêtre de l'écran.
    Primitive(
        id="expose_contract",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Expose a contract collected by a Git source as a version of a contract of the "
            "Contracts space (nothing is copied: the version points to raw), like 'Expose this "
            "contract' on the screen. Without key and name, those of the source's contract "
            "naming rule: an existing contract of the same format carrying the computed key "
            "receives the version, otherwise a contract is created in 'domain' (empty: the "
            "source's contract_domain). Without a "
            "rule, the screen's former proposal. A created contract takes the source's owner "
            "unless 'owner' is given (empty: none); an existing contract without owner takes "
            "the source's, one with an owner keeps it. A file already exposed elsewhere is "
            "refused (contract_version_already_exposed). Written to the user's draft."
        ),
        person_only=True,
    ),
    Primitive(
        id="remove_contract",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Remove a version from a contract of the Contracts space: a deposited file is "
            "deleted, a version exposed from raw only leaves the contract (raw is untouched). "
            "Written to the user's draft."
        ),
        person_only=True,
        destructive=True,
    ),
    # Associer des contrats (ticket 551113b9) : comme « Associer » de l'écran, même calcul et
    # mêmes refus ; destructif (les absorbés sont supprimés).
    Primitive(
        id="associate_contracts",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Associate contracts of the same format: 'kept' stays, the others are absorbed. "
            "Every version of an absorbed contract is taken under the view chosen in 'views' "
            "(missing reference: added; same reference and content: skipped; same reference, "
            "different content: replaced only with confirm_replacements). Documents and "
            "additional schemas follow the same rule, tags are merged, the kept owner stays. "
            "Links of cartography objects are repointed to 'kept', the kept contract records "
            "the absorbed keys (public links keep working once published), then the absorbed "
            "contracts are deleted. One write to the user's draft, all or nothing. Call with "
            "plan_only first to read the plan."
        ),
        person_only=True,
        destructive=True,
    ),
    # Contrat de fichiers (ticket 5a6c232e) : Gael a choisi que le compagnon recopie dans
    # Ossie une spécification d'échange existante ; les mêmes outils la tiennent à jour.
    Primitive(
        id="create_files_contract_version",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Create a version of a files contract (format 'fichiers', created with "
            "write_documents, document type 'contrat'): the first one is empty, the next ones "
            "are a full copy of the latest version, which becomes frozen (only the latest "
            "version is written). Version name: lowercase, digits, dots, hyphens, e.g. '1.0'. "
            "Written to the user's draft."
        ),
        person_only=True,
    ),
    Primitive(
        id="write_files_contract",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Add or replace, in the latest version of a files contract, parties, value lists "
            "and whole files (shape, file name pattern, ordered columns, columns holding a "
            "list with their key catalog, controlling column and rules per value), in one "
            "call — a file may cite a party or a list of the same call. What is not given is "
            "kept: nothing is ever removed here (remove_files_contract_items). Same checks "
            "and refusal codes as the screen: the first blocking problem refuses the whole "
            "call and nothing is written; the message says what to fix. Replaying the same "
            "call changes nothing. Read back with read_document (document type "
            "'contrat_version'), whose content has the same shape. Written to the user's "
            "draft. See describe_standard('contrat')."
        ),
        person_only=True,
        idempotent=True,
    ),
    Primitive(
        id="remove_files_contract_items",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Remove files, then value lists, then parties from the latest version of a files "
            "contract, by key. A list or a party still cited by a column, a key or a rule is "
            "refused, unless what cites it is removed in the same call. Written to the user's "
            "draft."
        ),
        person_only=True,
        destructive=True,
    ),
    Primitive(
        id="set_files_contract_version_note",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Set the note of the latest version of a files contract (what changed, for the "
            "partners). The same note changes nothing. Written to the user's draft."
        ),
        person_only=True,
        idempotent=True,
    ),
    # Contrat de messages (MOM, ticket 49e90b62) : les outils qui écrivent les contrats de
    # fichiers acceptent aussi ce format, par des actions sœurs.
    Primitive(
        id="create_messages_contract_version",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Create a version of a messages contract (MOM; format 'messages', created with "
            "write_documents, document type 'contrat'): the first one is empty and needs its "
            "technology (kafka, rabbitmq, mqtt or other), the next ones are a full copy of the "
            "latest version, which becomes frozen (only the latest version is written). "
            "Version name: lowercase, digits, dots, hyphens, e.g. 'v1'. Written to the user's "
            "draft."
        ),
        person_only=True,
    ),
    Primitive(
        id="write_messages_contract",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Add or replace, in the latest version of a messages contract, whole channels "
            "(by name: description, envelope of the technology — topic, key, exchange, "
            "exchange_type, routing_key, queue, qos, retain, headers — and messages, each "
            "with its payload JSON Schema as text, YAML or JSON, kept as given), in one "
            "call; optionally change the technology first (envelope fields that no longer "
            "apply are removed) and set the version note. What is not given is kept "
            "(remove_messages_contract_channels removes). Same checks and refusal codes as "
            "the screen: a schema that does not read or is not an object refuses the whole "
            "call, nothing is written. Replaying the same call changes nothing. Read back "
            "with read_document (document type 'contrat_version'). Written to the user's "
            "draft. See describe_standard('contrat')."
        ),
        person_only=True,
        idempotent=True,
    ),
    Primitive(
        id="remove_messages_contract_channels",
        domain="contrats",
        access="write",
        capability="contrats:write",
        description=(
            "Remove channels (and their messages) from the latest version of a messages "
            "contract, by name. Written to the user's draft."
        ),
        person_only=True,
        destructive=True,
    ),
    # --- Écriture commune par type de document (epic « Primitives MCP — écriture commune par type
    # de document »)
    Primitive(
        id="write_documents",
        domain="documents",
        access="write",
        capability="spaces:read",
        description=(
            "Write a list of documents of any writable document type (map types, objects and "
            "relationships, models, BPMN processes, DMN decisions, sequence diagrams, "
            "reference-list models and "
            "values, "
            "governance, tag / classification / sorting rules, domains and their datasets, "
            "relationships and references, documents of the Documentation space, themes and "
            "their local documents) to the user's "
            "draft, all together or not at "
            "all (one draft change, never published). Each entry gives its document_type and "
            "identity "
            "(list_document_types): the system computes where the document goes, never give a "
            "path. Absent document = creation (no version); present = complete replacement, "
            "version required (read_document); delete: true = deletion, version required. "
            "Content is the whole document as stored (describe_standard). Order is free: a "
            "relationship may target an object created later in the list; an object may be "
            "deleted with the relationships that use it. Each document is checked like the "
            "screen before anything is written, and needs the screen's right for its document "
            "type. On "
            "any refusal nothing is written and every error is returned (write_refused): "
            "JSONPath in your request (e.g. $.documents[2].content.proprietes.volume_jour), "
            "code, French message with what was received and expected, and 'aide' pointing to "
            "describe_standard or list_document_types for a format error. Returns each "
            "document's path and new version, and warnings."
        ),
        person_only=True,
        destructive=True,
    ),
    Primitive(
        id="list_documents",
        domain="documents",
        access="read",
        # Visible de qui lit un espace ; la capacité de lecture du type de document (celle de
        # l'écran) est vérifiée à l'appel, sur l'espace visé.
        capability="spaces:read",
        description=(
            "List the documents of one document type (list_document_types): map types, objects and "
            "relationships, links of map objects (carto_liens: each with its contrats, datasets "
            "and documentation, and the ends of a relationship; filters source / cible / "
            "contrat, e.g. {cible: 'application/APP-CAISSE'}: the contracts of the flows "
            "entering it in one call; resume: 'true' for counts; a links file that cannot be "
            "read is left out and named in 'warnings'), models, BPMN processes, DMN decisions, "
            "sequence diagrams, reference lists, governance, "
            "rules, "
            "domains and datasets, raw and asset schemas, documents of the Documentation "
            "space, themes. Filters: identity fields as "
            "partial filters "
            "(e.g. identity={type: 'application'} for carto_objet, {referentiel: 'pays'} for "
            "referentiel_valeur), 'search' (part of the name or identity, case and accents "
            "ignored; any simple property of a reference-list value), and the document type's own "
            "'filters' declared by list_document_types (e.g. {source: 'APP-CAISSE'}: the "
            "relationships starting from that object; {voisin_de: 'type/KEY', profondeur: '2'}: "
            "the relationships around it, both directions, with their level and a "
            "'neighbourhood' count in the response; {contains: 'type/KEY'}: the models keeping "
            "it; {equals: {pays: 'FR'}}: reference-list values; {proprietaire: 'type/KEY'} or "
            "{sans_proprietaire: 'true'}: contracts by owner, the server side of the API). "
            "Paginated (limit, offset, "
            "has_more). Each document: document_type, identity, name, path, version (to give to "
            "write_documents / patch_document), unpublished when read from the draft, and a "
            "summary (ArchiMate type and nature of a map type or object, ends of a "
            "relationship, counts and views of a model, the value of a reference-list "
            "entry...). Read a whole document with read_document. Needs the screen's right "
            "to read that document type. When the person's profile closes some map object "
            "types, each carto_objet carries viewable (false: read_document refuses it) and a "
            "relationship with no visible end is left out, as on the screen." + _DRAFT_NOTE
        ),
        idempotent=True,
    ),
    Primitive(
        id="read_document",
        domain="documents",
        access="read",
        # Visible de qui lit un espace ; la capacité de lecture du type de document (celle de
        # l'écran) est vérifiée à l'appel, sur l'espace visé.
        capability="spaces:read",
        description=(
            "Read one document of any document type by its document_type and identity "
            "(list_document_types), never "
            "a path: its raw content (an object for YAML/JSON; the XML text for a BPMN "
            "process; for a reference-list value, that value alone), its real path and its "
            "version, to give as is to write_documents or patch_document. Read with "
            "view='draft' a document you are about to modify: writes go to the user's "
            "draft. Unknown identity: document_not_found. Needs the screen's right to read "
            "that document type." + _DRAFT_NOTE
        ),
        idempotent=True,
    ),
    Primitive(
        id="list_document_types",
        domain="documents",
        access="read",
        capability="spaces:read",
        description=(
            "List every document type (map types, objects and relationships, models, "
            "BPMN processes, DMN decisions, sequence diagrams, reference lists, governance, "
            "rules, domains and "
            "datasets, documents of the Documentation space, themes; raw "
            "and asset schemas, read-only): for each, whether it is writable (or the action "
            "that produces it), its identity fields and their "
            "format, the path rule (the system computes the path), the standard of its "
            "content (describe_standard), the syntax of patch_document paths (jsonpath or "
            "xpath), the frozen fields, the filters of list_documents, and the size limit per "
            "document. Start here before writing."
        ),
        idempotent=True,
    ),
    Primitive(
        id="describe_standard",
        domain="documents",
        access="read",
        capability="spaces:read",
        description=(
            "Explain a standard in full, in markdown, with valid examples: the format of each "
            "document type, the JSONPath and XPath syntaxes of patch_document, the common "
            "writing rules (an identity never changes, a batch is checked on its final state, "
            "size limit) and the shape of errors. Without argument, list the standards. Format "
            "errors of every tool point here through their 'aide' field."
        ),
        idempotent=True,
    ),
    Primitive(
        id="patch_document",
        domain="documents",
        access="write",
        capability="spaces:read",
        description=(
            "Modify one document of the user's draft, given its document_type, identity and "
            "version "
            "(read_document), by operations set / add / remove. Paths are JSONPath (RFC 9535 "
            "singular query, e.g. '$.proprietes.volume_jour') or, for a BPMN process or a DMN "
            "decision, XPath with the bpmn:, bpmndi:, dmn:, dmndi:, dc:, di: and urban: prefixes; "
            "each path designates "
            "exactly one node. Frozen identity fields cannot change. The modified document is "
            "checked whole like the screen before writing; on refusal nothing is written and "
            "every error is returned with its path ($.operations[i].path for a malformed "
            "operation, otherwise the path in the document) and 'aide'. Returns the new "
            "version and warnings."
        ),
        person_only=True,
    ),
)

BY_ID: Mapping[str, Primitive] = {p.id: p for p in CATALOG}
ALL_PRIMITIVES: frozenset[str] = frozenset(BY_ID)
READ_PRIMITIVES: frozenset[str] = frozenset(p.id for p in CATALOG if p.access == "read")
PERSON_ONLY: frozenset[str] = frozenset(p.id for p in CATALOG if p.person_only)
PUBLISHING: frozenset[str] = frozenset(p.id for p in CATALOG if p.publishes)


def is_known_primitive(primitive_id: str) -> bool:
    return primitive_id in BY_ID


def catalog_payload() -> list[dict[str, object]]:
    return [
        {
            "id": p.id,
            "domain": p.domain,
            "access": p.access,
            "capability": p.capability,
            "person_only": p.person_only,
        }
        for p in CATALOG
    ]
