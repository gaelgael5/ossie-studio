# Session du 27 novembre 2026 — Epic « Primitives MCP — lectures communes » (développement)

Epic docflow **8579c565** (workspace `ossie-studio`, bloc `backlog`) : finir d'aligner
les lectures des agents sur `list_documents` / `read_document`, comme l'epic
« écriture et lecture communes par genre » (40783497) l'a fait pour la cartographie,
les référentiels, la gouvernance, les règles, les domaines et les schémas.

> **Règle (Gael)** : on pousse **uniquement sur sa branche**. C'est **toujours Gael** qui
> décide quand fusionner sur `dev`.

## Décisions de Gael

- Après la revue des 21 primitives de lecture restantes : « On passe sur les api de
  lecture », puis « 1. toutes 2. oui 3. nouvel epic » — toutes les lectures qui lisent
  des fichiers de l'espace deviennent des genres ; un genre pour les profils de
  relations ; un nouvel epic.
- Choix validés (« 1. oui ») : les modules passent par le genre `schema_raw` (un module
  est déjà un schéma raw) ; `get_module` est remplacé par quatre lectures communes ;
  `profil_relation` est lisible **et** écrivable, comme à l'écran.
- Le service commun des sources (1920df67) attend la fin des tests de Gael : l'autre
  agent corrige `api/sources.py` pendant ces tests.

## Tickets

| Ticket | Sujet | Statut |
|---|---|---|
| 88fd2cc5 | Genre `source` en lecture seule, retrait de `list_sources` | en revue |
| e806a6b4 | Genre `contrat` en lecture seule, retrait de `list_contracts` | en revue |
| dcc52af7 | Modules par `schema_raw`, retrait de `list_modules` | en revue |
| 2c069134 | Genre `extension_raw`, retrait de `get_functions` | en revue |
| 15c43ed1 | Genre `point_entree`, retrait de `list_entry_points` et `get_module` | en revue |
| 970c90ae | Genre `profil_relation` | en revue |
| 2459ff40 | Vérification d'intention (avec Gael) | à faire |

Catalogue : 38 primitives sur `dev`, **32 visées**.

## Notes techniques

- `kind_stores.ReadOnlyStore` (ex-`ReadOnlySchemaStore`) sert tous les genres en lecture
  seule ; un fichier illisible est rendu en texte.
- `Item.changes_under` : un répertoire dont `list_documents` compte les fichiers non
  publiés (`unpublished_changes`), comme le faisait `list_sources`.
- Migration `0047` : un profil agent qui avait `list_sources` reçoit `list_documents` et
  `read_document`.
- Genre `contrat` : l'emplacement vient de l'index `contrats.yaml` de la source ;
  la version déposée est dans l'identité, `version` reste celle du document. Migration
  `0048` (`list_contracts`).
- Modules par `schema_raw` : la cartographie applicative d'une source est calculée par la
  lecture de raw de l'Explorateur (`collect_source_entries` → `application_view`), sans
  l'index en base (un lister du registre n'a pas de connexion). Filtres `kind` et
  `module` (avec `identity.source`). Migration `0049` (`list_modules`).
- Genre `extension_raw` : même identité que `schema_raw` ; le système calcule le
  `<clé>.extend.yaml`. Plus de troncature (la lecture rend tout). Migration `0050`.
- Genre `point_entree` : identité `{source, owner, method, endpoint}` — `owner` le
  schéma qui le porte, `method` `*` quand la classe elle-même est le point d'entrée,
  `endpoint` « VERBE /route » pour HTTP, sinon la nature (`task`, `message`) ; jamais
  de chemin, et le registre refuse les valeurs vides. `get_module` = quatre lectures
  communes (expliquées dans le standard `point-entree`). `mcp_surface/application.py`
  supprimé. Migration `0051`. Catalogue : **32 primitives**.
- Genre `profil_relation` : écrivable, validé par `parse_profile` (la méthode de l'écran) ;
  le refus pointe la règle fautive, retrouvée par le même service. Le profil fourni
  `ossie-datavault` existe sans fichier (version de son contenu) ; l'écrire le
  personnalise, supprimer la personnalisation le rétablit, le supprimer lui est refusé.

## 28 novembre — « genre » devient « type de document » (ticket b90fcc85)

Gael : « document_type ». Le mot **type** seul reste aux types de la cartographie.
Renommage sans changement de comportement ; ce qui précède garde le mot « genre » tel
qu'il était employé au moment de l'écrire.

- Paramètre et champ `genre` → **`document_type`** dans toutes les primitives communes
  (`write_documents`, `patch_document`, `read_document`, `read_schema`, `list_documents`),
  sans alias : `genre` est refusé comme argument inconnu, avec `aide`.
- `list_write_kinds` → **`list_document_types`** (clé `document_types`) ; migration `0052`
  pour les profils agents. Toujours 32 primitives.
- Code : `mcp_surface/document_types.py` (registre, `DocumentType`, `get_document_type`),
  `document_type_base.py`, `document_type_lists.py`, `document_type_stores.py`,
  `document_type_domains.py`, `document_type_imports.py` ; `schema_document_type`
  (ex-`schema_kind`). Codes d'erreur `document_type_unknown`, `document_type_read_only`,
  `schema_document_type_untyped`.
- Gardent leur nom (autre sens) : le filtre `kind` de `schema_raw` et de `point_entree`
  (nature de l'objet), la catégorie `kind` rendue par `read_schema` (`raw`, `asset`,
  `referentiel`, `carto_type`, `document`).

## 29 novembre — type de document `vue_module`, en lecture seule (ticket 34bfd05b)

Gael (28 novembre) : la vue d'un module se lit, un agent ne l'écrit pas.

- Identité `{source, module}` : la clé du module (`module-…`), ou le nom de son schéma raw ;
  le système calcule `sources/<source>/raw/<clé>.view.yaml`.
- `read_document` rend le contenu **effectif**, celui que dessine l'Explorateur : les liens
  du module (ses dépendances vers un module de la même source, la règle de la collecte),
  avec les ancres enregistrées et `auto` pour un lien sans entrée. Un module sans
  `.view.yaml` n'est pas une erreur (tout en `auto`, version vide) ; un module inconnu :
  `document_not_found` ; un fichier illisible ou mal formé : `view_invalid`, avec `aide`
  vers `describe_standard` (`vue-module`).
- `list_documents` : les modules dont la vue a au moins une ancre choisie (`anchors`,
  `links`). Pas de liste par l'index : elle lit les fichiers de la source.
- Écriture refusée (`document_type_read_only`) avec un message propre au type de document
  (`read_only_reason`) : les ancres se choisissent dans l'Explorateur (vue Application),
  les liens viennent de la collecte (`collect_source`).
- Code : `ModuleViewStore` (`document_type_stores.py`), `module_views`
  (`document_type_lists.py`), `view_document` (`parsers/application.py`), standard
  `standards/vue-module.md`, reconnaissance dans l'index (`doc_index/extract.py`).
  Tests : `tests/test_mcp_vue_module.py`.

