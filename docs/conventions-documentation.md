# Conventions — espace Documentation

Epic docflow « Documentation — un espace unique pour les documents » (7609b4d5).
Code : `backend/src/ossie_studio/documentation/`.

## Format et rangement (enabler e51e0eab)

Les documents de l'espace Documentation vivent dans le dépôt de l'espace, sous
`documentation/`, et passent par le brouillon puis la publication comme le reste du
travail (règle « Git source de vérité »). Les utilisateurs y créent leurs répertoires.

```
documentation/<chemin>/
  repertoire.yaml        ← facultatif : nom affiché du répertoire (`titre`)
  <slug>.md              ← document local : du Markdown, rien d'autre
  <slug>.md              ← copie de raw : le Markdown copié…
  <slug>.extend.yaml     ← … et son annexe : la liaison avec l'original
  <slug>.link.yaml       ← lien externe : `titre` et `url`
```

| Nature | Fichiers | Se modifie |
|---|---|---|
| Local (`local`) | `<slug>.md` | oui |
| Copie de raw (`raw_copy`) | `<slug>.md` + `<slug>.extend.yaml` | non : elle se rafraîchit depuis l'original |
| Lien externe (`link`) | `<slug>.link.yaml` | titre et URL |

- **La nature se lit dans les noms de fichiers**, sans ouvrir le contenu.
- **Identité** d'un document : son chemin depuis `documentation/`, sans extension
  (`architecture/guide`). Chaque segment est un slug (minuscules, chiffres, tirets), huit
  répertoires imbriqués au plus. Dans un répertoire, un slug ne désigne qu'un document,
  quelle que soit sa nature.
- **Titre** : celui d'un lien est dans son fichier ; celui d'un document Markdown est son
  premier titre de niveau 1 (`# …`), à défaut son slug. Le `.md` ne contient rien de
  propre à Ossie.
- **Répertoire** : son slug est son nom sur le disque ; `repertoire.yaml` porte son nom
  affiché et le fait exister dans Git tant qu'il est vide. Renommer un répertoire change
  le nom affiché, jamais le slug : le chemin de ses documents ne bouge pas. Un répertoire
  vidé garde son manifeste, il ne disparaît pas de l'arborescence.

### Liaison d'une copie de raw

```yaml
version: 1
origine:
  source: crm                 # slug de la source
  chemin: docs/guide.md       # chemin du Markdown dans le dépôt de la source
  empreinte: 3a7bd3e2…        # sha256 de la version copiée
```

`source` et `chemin` désignent l'original comme pour un document de contrat marqué depuis
raw. Raw vit en base, par espace : l'état de l'original se lit dans le catalogue
`RawContracts` (`origin_state`).

| État | Quand |
|---|---|
| `current` | l'empreinte de l'original en base est celle de la copie |
| `changed` | l'original a changé depuis la copie (une collecte l'a modifié) |
| `missing` | l'original n'est plus dans raw, la source n'est plus dans la vue, ou l'annexe ne se lit pas |
| `unknown` | raw n'est pas connu là où on lit : on ne dit rien, jamais « disparu » |

Une copie reste lisible dans tous les cas. Un même original peut être copié plusieurs
fois : chaque copie a sa liaison.

### Service commun (`documentation/format.py`)

Lecture : `read_tree` (répertoires, documents, problèmes), `find_document`,
`read_document`, `origin_state`. Écriture, dans la copie de travail du brouillon :
`save_local`, `save_link`, `save_raw_copy` (création, ou rafraîchissement avec
`create=False`), `delete_document`, `move_document`, `create_directory`,
`rename_directory`, `delete_directory` (non vide : seulement avec `recursive`).

Refus à l'écriture (`DocumentationError`, rien n'est écrit) : identité invalide, slug déjà
pris, document introuvable, copie de raw modifiée (`documentation_readonly`), lien sans
titre ou sans URL `http(s)://` valide, liaison incomplète, répertoire absent ou déjà là.

Un fichier écrit à la main que rien ne reconnaît (nom qui n'est pas un slug, annexe sans
Markdown, lien et Markdown de même slug, fichier d'un autre genre) est **signalé à la
lecture** (`Tree.problems`), jamais supprimé.

Les fonctions prennent le répertoire de base : les documents locaux à un thème (epic
« Thèmes ») reprennent ce format sous `themes/<slug>/` (`docs/conventions-themes.md`).

### Droits

Capacités `documentation:read` et `documentation:write`, déclinables par espace. Écrire
un chemin sous `documentation/` demande `documentation:write` (`authz/paths.py`, utilisé
par la restauration d'une sauvegarde du brouillon).

## Écran et API (ticket ecd59686)

Menu principal « Documentation » (`/documentation`), ouvert par `documentation:read` ;
écrire demande `documentation:write`. Code : `frontend/src/documentation/`,
`backend/src/ossie_studio/api/documentation.py`.

API, sous `/api/spaces/{space}/branches/{branch}/documentation` — chaque écriture va dans
le brouillon de la personne :

| Route | Rôle |
|---|---|
| `GET ""` | arborescence : répertoires, documents (nature, titre, état du brouillon), problèmes de lecture ; en plus, ce que l'écran montre en répertoires virtuels : `contracts`, `themes` |
| `POST /documents` | crée un document local ou un lien externe |
| `GET` / `PUT` / `DELETE /documents/{id}` | lit, modifie (texte d'un local, titre et URL d'un lien), supprime |
| `POST /deplacements` | range un document dans un autre répertoire |
| `POST /repertoires`, `PUT` / `DELETE /repertoires/{id}` | crée, renomme, supprime (`?recursive=true` s'il n'est pas vide) |

La **vue de l'écran est portée par l'URL** (`documentation/view.ts`), pour qu'un lien
partagé ou un retour arrière la retrouve :

| Paramètre | Sens |
|---|---|
| `doc` | document ouvert (son identité) |
| `dir` | répertoire sélectionné (absent : la racine) |
| `q` | texte cherché (titre, emplacement, adresse d'un lien ; sans casse ni accents) |
| `nature` | natures retenues, séparées par des virgules (`local`, `raw_copy`, `link`) |
| `replie` | répertoires repliés (l'arborescence s'ouvre dépliée) |

Pictogrammes : `documentation/NatureIcon.tsx`, un par nature, à reprendre dans toute liste
de documents. Un lien externe s'ouvre dans un nouvel onglet ; Ossie n'en lit pas le contenu.

### Copier un document de raw (ticket b390e4c0)

La copie se crée **à la main**, depuis la page d'un document de l'Explorateur raw :
« Copier dans la documentation » demande le répertoire de destination et le nom (slug).
Un même original se copie autant de fois qu'on veut ; chaque copie a son emplacement.

| Route | Rôle | Droits |
|---|---|---|
| `POST /copies` `{source, path, directory, slug}` | copie le Markdown de raw et pose sa liaison (`.extend.yaml`) | `documentation:write` **et** `sources:read` |
| `POST /rafraichissements` `{id}` | reprend le contenu actuel de l'original | `documentation:write` |

- `path` est le chemin du document dans la source (celui que renvoie l'Explorateur raw).
- Rien ne se rafraîchit seul : quand l'original a changé, l'écran affiche « original
  modifié » et le bouton « Rafraîchir » ; c'est la personne qui décide.
- Original disparu (document ou source retirés) : la copie reste lisible, l'écran dit
  « original disparu », il n'y a plus de « Rafraîchir ».
- Refus : `404 documentation_original_missing` à la copie si l'original n'existe pas ;
  `409` au rafraîchissement si l'original a disparu ; `422 documentation_not_raw_copy`
  si le document n'est pas une copie de raw ; `409 documentation_document_exists` si
  l'emplacement est pris.

### Répertoires virtuels : les contrats documentés (ticket cdebc9cc)

La documentation d'un contrat **reste où elle est** (`contrats/<clé>/documents/`, ou raw
pour un document marqué). L'arborescence la montre en plus, sans rien écrire sous
`documentation/` :

- `GET ""` rend aussi `contracts` : les contrats qui ont **au moins un document**, avec
  leurs documents (`documentation/virtual.py`). Vide pour qui n'a pas `contrats:read`.
- L'écran en fait un répertoire virtuel « Contrats » (`documentation/virtual.ts`), un
  sous-répertoire par contrat, placé après les vrais répertoires. Pictogramme : le dossier
  en pointillé.
- Identités, dans l'URL comme ailleurs : `@contrats`, `@contrats/<clé>`,
  `@contrats/<clé>/<document>` — un vrai répertoire ne peut pas commencer par `@`.
- Nature d'un document de contrat : rédigé → `local` ; marqué depuis raw → `raw_copy`.
  Les filtres et les pictogrammes s'appliquent tels quels.
- On n'y crée, ne déplace ni ne supprime rien. Un document s'ouvre avec le composant de
  l'espace Contrats (`contrats/ContratDocumentView.tsx`) et ses routes : il se rédige là
  où il se rédige dans l'espace Contrats (`contrats:write`, document rédigé).

Les thèmes reprennent ce mécanisme (une entrée de plus dans la réponse, un préfixe `@…`) :
section suivante.

### Répertoires thématiques (ticket 5c0bd047)

Un thème **ne déplace rien** (`docs/conventions-themes.md`). L'arborescence montre les
thèmes en plus, « comme si c'était dans la documentation », sans rien écrire sous
`documentation/` : un répertoire virtuel « Thèmes », dedans un répertoire par thème,
organisé **comme l'écran du thème** — un sous-répertoire par type, dans le même ordre —,
avec **tous** ses éléments : objets de la cartographie, modèles, séquences, processus,
décisions, documents référencés, documents locaux au thème.

**Serveur.** `GET ""` rend aussi `themes` (`documentation/virtual.py::theme_directories`),
triés par label ; `[]` pour qui n'a pas `themes:read` ; un thème vide y est, un thème dont
le manifeste ne se lit pas n'y est pas :

```json
"themes": [{
  "slug": "parcours-client", "label": "Parcours client",
  "elements": [{"type": "carto_objet", "id": "application/APP-CRM", "title": "CRM", "exists": true,
                "object_type": "application", "object_type_title": "Application", "relation": false}],
  "documents": [{"slug": "notes", "title": "Notes de cadrage",
                 "path": "themes/parcours-client/notes.md", "state": "created"}]
}]
```

- `elements` et `documents` sont **exactement** ceux de `GET /themes/{slug}` : la règle
  est écrite une fois, dans `themes/shown.py` (`Sight`, `shown_element`, `theme_content`),
  et les deux API l'appellent. `exists` : `true` trouvé, `false` référence cassée, `null`
  élément qu'on n'a pas le droit de lire (rien d'autre n'en est dit). Un document porte
  en plus `nature` (et `url` pour un lien), un objet `object_type`, `object_type_title`,
  `relation`.
- `state` d'un document local : son état dans le brouillon (`created`, `modified`, `null`).
- Rien n'est copié ni mis en cache : un élément ajouté à un thème est dans la réponse
  suivante.

**Écran** (`documentation/virtual.ts::themeEntries`) — les répertoires et les lignes ont
la forme de ceux de l'arborescence ; le tri, le texte cherché et la sélection s'y
appliquent sans cas à part :

| Identité | Ce que c'est |
|---|---|
| `@themes` | le répertoire « Thèmes » (absent s'il n'y a aucun thème) |
| `@themes/<slug>` | un thème |
| `@themes/<slug>/<type>` | ses éléments d'un type (`carto_objet`, `carto_modele`, `sequence`, `processus`, `decision`, `documentation`) ; `autre` pour les références de type inconnu |
| `@themes/<slug>/<type>/<identité>` | une référence — l'identité est celle de l'élément, elle peut porter des `/` (`application/APP-CRM`) |
| `@themes/<slug>/documentation/@local/<document>` | un document local au thème |
| `@themes/<slug>/autre/<type>/<identité>` | une référence de type inconnu |

- Le répertoire d'une ligne se lit dans `document.directory`, **jamais** d'après son
  identité (`parentOf(id)`), qui porte des `/` de plus.
- Ordre : après les vrais répertoires, avec « Contrats » ; les répertoires par type dans
  l'ordre de l'écran du thème (`themes/groups.ts::themeGroups`, retenu par `order`).
- Signalétique : `documentation/EntryIcon.tsx` — le pictogramme de la nature pour un
  document, celui de l'élément (`themes/ElementIcon.tsx`) pour le reste, celui du
  document local au thème ; les badges d'état sont ceux de l'arborescence. Un document
  référencé reprend ce que l'arborescence sait de l'original (nature, état dans le
  brouillon, original d'une copie).
- **Ce qui s'ouvre où.** Un document de la Documentation référencé s'affiche ici, avec
  `DocumentPane` et ses actions (c'est le vrai document) ; son fil d'emplacement est celui
  de la ligne du thème. Un document local au thème se lit ici (`ThemeEntryPane`), et mène
  à l'écran du thème pour le reste. Tout autre élément **ne s'affiche pas ici** : le
  choisir montre ce qu'il est et un lien « Ouvrir l'objet / le modèle / … » vers son
  propre écran (`themes/paths.ts::themeElementPath`), posé avec `OriginLink` — le retour
  de cet écran ramène à la Documentation, sur ce thème, dépliage et filtres retrouvés
  (`docs/conventions-navigation.md`). Le répertoire d'un thème mène à l'écran du thème,
  de la même façon.
- **Référence cassée ou non visible** : la ligne porte l'identité écrite dans le thème
  et le badge « référence cassée » ou « non visible » ; aucun lien vers l'élément, aucune
  lecture, aucune erreur. Elle se retire depuis le thème.
- **Filtres.** Une nature ne retient que des documents : un objet, un modèle, une
  séquence, un processus, une décision, une référence cassée n'ont pas de nature
  (`natureOf`) et s'effacent dès qu'un filtre de nature est posé. Le texte cherché
  s'applique à toutes les lignes (titre, identité de l'élément, nom du type d'un objet,
  label du thème).
- **Comptes.** Le compteur de l'arborescence compte les documents de l'espace : une
  référence d'un thème n'en est pas un de plus (`countsAsDocument`) ; un document local au
  thème en est un. Un répertoire thématique se compte en éléments.
- On n'y crée, ne renomme, ne déplace ni ne supprime rien : ce qu'on crée depuis un
  répertoire thématique se range à la racine. Les éléments s'ajoutent et se retirent
  depuis le thème.
- Toute écriture sur un thème passe par `themes/dialogs.tsx::useThemesRefresh`, qui fait
  relire l'arborescence de la Documentation : l'élément ajouté y est sans autre action.

### Ce qui ne change pas

La documentation des contrats et les descriptions de propriétés restent où elles sont :
rien n'est déplacé ni recopié dans `documentation/`.

## Index, validation, primitives MCP (ticket e00feca5)

Les documents de `documentation/` sont des documents Ossie comme les autres : indexés,
validés avant publication, lus et écrits par les agents. Type de document `documentation`,
identité `{path}` (le chemin sans extension, celui de l'écran : `architecture/guide`).

### Index et validation

Le détail est dans `conventions-index-documents.md` (« Espace Documentation dans
l'index »). En bref :

- chaque fichier d'un document est indexé comme le document `documentation` de son
  identité ; le titre se cherche ; la liste se lit dans l'index ;
- la règle `documentation` (`documentation/rules.py`) reprend les problèmes de lecture du
  service. **Bloquent la publication** : un lien externe sans titre ou sans URL valide, une
  annexe illisible ou incomplète, une annexe sans son Markdown, deux documents de même
  slug, un Markdown qui n'est pas en UTF-8, un manifeste de répertoire illisible.
  **Signalés sans bloquer** : un fichier d'un autre genre, un nom qui n'est pas un slug, un
  répertoire au nom invalide ou trop profond ;
- **une copie dont l'original a disparu** est signalée sans bloquer
  (`documentation_original_missing`), comme une relation Flux vers un contrat disparu ; la
  copie reste lisible.

### Primitives MCP (`mcp_surface/documentation_documents.py`)

Décision de Gael : les trois natures sont exposées ; une copie de raw reste en lecture
seule, pour un agent comme pour un humain ; un agent écrit dans le brouillon de la
personne, jamais en publication. Le validateur est le service de l'écran (`format.py`) :
mêmes contrôles, mêmes refus nommés. Capacités : `documentation:read` pour lire,
`documentation:write` pour écrire. Standard pour l'agent : `describe_standard
documentation` (`mcp_surface/standards/documentation.md`).

| Nature | Contenu lu (`read_document`) | Écriture par un agent |
|---|---|---|
| `local` | `{nature, title, markdown}` | création, remplacement, `patch_document` (`$.markdown`), suppression |
| `link` | `{nature, title, url}` | création, remplacement, `patch_document` (`$.title`, `$.url`), suppression |
| `raw_copy` | `{nature, title, markdown, origin, original}` | suppression seulement |

- Le **titre** d'un document local est le premier titre de niveau 1 de son Markdown : il
  ne s'écrit pas à part (un `title` différent est refusé plutôt qu'ignoré).
- `origin` : la liaison (`source`, `chemin`, `empreinte` ; null si l'annexe ne se lit
  pas) ; `original` : l'état de l'original (`current`, `changed`, `missing`, `unknown`), lu
  en base dans la portée raw des primitives.
- **Copie de raw** : toute écriture qui la changerait est refusée
  (`documentation_readonly`) ; créer un document de nature `raw_copy` aussi
  (`write_content_invalid`). Créer et rafraîchir une copie restent des gestes de l'écran.
  La supprimer est permis, comme à l'écran.
- La **nature ne change pas** (`documentation_nature_mismatch` ; champ figé `$.nature` pour
  `patch_document`) : supprimer et recréer.
- **Liste** (`list_documents`) : chemin, titre, `nature`, `readonly`, `directory` et
  `directory_titles` (le nom affiché de chaque répertoire qui mène au document : un agent
  y lit l'arborescence), `url` d'un lien, `origin` d'une copie. Filtres : `nature`,
  `directory` (sous-répertoires compris).
- Les **répertoires** ne sont pas des documents : un répertoire naît avec le premier
  document qu'un agent y crée (son nom affiché est alors son slug) ; le nommer, le
  renommer ou le supprimer se fait à l'écran. Un répertoire sans document n'apparaît pas
  dans la liste.
