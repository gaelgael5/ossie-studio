# Conventions — thèmes

Epic docflow « Thèmes — des répertoires thématiques de raccourcis vers la cartographie et
la documentation ». Code : `backend/src/ossie_studio/themes/`.

## Format et rangement (enabler c652580c)

Un thème rassemble des **raccourcis** vers des éléments qui vivent à leur emplacement
habituel, et quelques documents qui lui sont propres. Il vit dans le dépôt de l'espace,
sous `themes/`, et passe par le brouillon puis la publication comme le reste du travail
(règle « Git source de vérité ») : rien en base.

```
themes/<slug>/
  manifest.yaml          ← label, description, références
  <slug>.md              ← document local au thème : du Markdown, rien d'autre
```

```yaml
label: Parcours client
description: Ce que traverse un client, de la commande à la facture.
references:
- type: carto_objet
  id: application/APP-CRM
- type: sequence
  id: SEQ-COMMANDE
- type: documentation
  id: architecture/guide
```

- **Slug** : le nom du répertoire (minuscules, chiffres, tirets, 64 caractères au plus). Il
  n'est pas écrit dans le manifeste. Il est proposé depuis le label à la création
  (`suggest_slug`, la règle de `frontend/src/slug.ts`) ; déjà pris, il est refusé, jamais
  suffixé. Renommer un thème change son label, jamais son slug.
- **Label** : une ligne, 200 caractères au plus. Deux thèmes peuvent porter le même label.
- **Description** : un texte libre, facultatif.
- Une rubrique vide n'est pas écrite : un thème neuf tient en une ligne (`label: …`).

### Références

Une référence porte **l'identifiant que l'application emploie déjà**, jamais un chemin :
`type` est le nom du type de document du registre (`mcp_surface/document_types.py`), `id`
l'identité du document telle que l'index des documents l'écrit (champs d'identité dans
l'ordre du registre, séparés par `/` — `docs/conventions-index-documents.md`).
`<type>:<id>` est la clé du document dans l'index (`Reference.key`).

| Élément | `type` | `id` | Il existe quand |
|---|---|---|---|
| Objet de la cartographie (relation comprise) | `carto_objet` | `<type>/<CLÉ>` | l'objet se lit à son chemin, avec ce type et cette clé |
| Modèle | `carto_modele` | `<slug>` | `cartographie/modeles/<slug>.modele.yaml` est là |
| Séquence | `sequence` | `<CLÉ>` | `cartographie/sequences/<clé>.mmd` est là |
| Processus BPMN | `processus` | `<CLÉ>` | `cartographie/processus/<clé>.bpmn` est là |
| Décision DMN | `decision` | `<CLÉ>` | `cartographie/decisions/<clé>.dmn` est là |
| Document de la Documentation | `documentation` | `<répertoire>/<slug>` | le document (local, copie de raw ou lien) est sous `documentation/` |

- L'existence se lit dans la copie de travail, au chemin que le service de l'élément
  déduit de son identité : une lecture de fichier par référence, sans index ni base.
- **Ordre** : par type, dans l'ordre du tableau (celui des répertoires de l'écran), puis
  par identité. Il ne dépend pas de l'ordre des ajouts : même thème, mêmes octets.
- Un même élément peut être référencé par plusieurs thèmes ; un thème ne le référence
  qu'une fois (l'ajouter de nouveau est sans effet).
- **Retirer** une référence efface le lien, jamais l'élément. **Supprimer** un thème
  supprime son répertoire — son manifeste et ses documents locaux —, jamais un élément
  référencé.
- **Référence cassée** : l'élément a été supprimé ailleurs, ou son identité a changé (un
  document de la Documentation déplacé change de chemin, donc d'identité). La référence
  reste dans le manifeste, le thème reste lisible ; `broken_references` les liste. Rien
  n'est retiré ni remplacé d'office : la validation avant publication les signale, sans
  bloquer (voir « Index, validation, primitives MCP »).
- On n'**ajoute** qu'une référence vers un élément qui existe.

### Documents locaux au thème

Des fichiers Markdown **à plat** dans le répertoire du thème, au format des documents
locaux de la Documentation (`docs/conventions-documentation.md`) : le `.md` ne contient
rien de propre à Ossie, son titre est son premier titre de niveau 1 (à défaut son slug),
son identité est son slug dans le thème. Ils sont lus et écrits par
`documentation/format.py`, avec `themes/<slug>` pour répertoire de base. Ils ne sont
pas rangés sous `documentation/` : l'espace Documentation les montre, en lecture, dans le
répertoire thématique de leur thème (`docs/conventions-documentation.md`, ticket
5c0bd047). Ils partent avec le thème.

Un thème ne range ni sous-répertoire, ni copie de raw, ni lien externe : ces natures
restent celles de l'espace Documentation, qu'un thème **référence**.

### Service commun (`themes/format.py`)

Lecture : `read_themes` (thèmes triés par label, problèmes), `read_theme`,
`reference_exists`, `broken_references`, `themes_referencing` (les thèmes qui contiennent
un élément), `local_documents`, `read_local_document`. Écriture, dans la copie de travail
du brouillon : `create_theme`, `update_theme` (label, description), `delete_theme`,
`add_references`, `remove_reference`, `save_theme` (le thème entier d'un seul geste, pour
les primitives communes), `save_local_document`, `delete_local_document`.

Refus à l'écriture (`ThemeError`, rien n'est écrit) : slug invalide (`theme_slug_invalid`)
ou déjà pris (`theme_slug_taken`), label vide ou trop long, thème introuvable
(`theme_not_found`), sans manifeste ou illisible (`theme_manifest_missing`,
`theme_unreadable` : on ne réécrit pas un manifeste qu'on n'a pas su lire), référence de
type inconnu, d'identité mal formée ou vers un élément qui n'existe pas
(`theme_reference_type_unknown`, `theme_reference_id_invalid`, `theme_reference_unknown`),
référence absente du thème (`theme_reference_not_in_theme`), document local de slug
invalide, déjà pris, introuvable, illisible ou d'une autre nature (`theme_document_*`).

**Signalé à la lecture** (`Themes.problems`), jamais supprimé : un manifeste absent ou
illisible (le thème n'est pas rendu, les autres restent lus ; il se supprime), un label
absent (le slug en tient lieu), une référence écrite à la main en double, de type inconnu
ou d'identité mal formée (gardée, elle se retire comme les autres et compte parmi les
cassées), un fichier ou un répertoire que rien ne reconnaît sous `themes/` ou dans le
répertoire d'un thème.

### Droits

Capacités `themes:read` et `themes:write`, déclinables par espace. Écrire un chemin sous
`themes/` demande `themes:write` (`authz/paths.py`, utilisé par la restauration d'une
sauvegarde du brouillon).

`themes/` est un dossier du travail versionné : un `manifest.yaml` illisible bloque la
publication par la règle commune « fichier lisible » (`drafts/validation.py`).

## API et écran (ticket eae7f3df)

Le menu **« Thèmes »** vient juste après « Documentation ». Il ouvre la liste des thèmes
(`/themes`) puis l'écran d'un thème (`/themes/<slug>`). Tout s'écrit dans le brouillon de
la personne et se publie avec le reste ; rien n'est écrit en base.

### API (`api/themes.py`)

Toutes les routes sont sous `/api/spaces/{space_id}/branches/{branch_id}/themes`. Lire
demande `themes:read`, écrire `themes:write`. Une écriture rend le thème relu et la
`revision` du brouillon. Les refus portent un code `theme_*` (`errors.py`) : 404 pour un
thème ou un document introuvable, 409 pour un slug déjà pris, 422 pour le reste.

| Méthode et chemin | Corps | Réponse |
|---|---|---|
| `GET ""` | — | `{themes: [{slug, label, description, path, references, documents, state}], problems: [{path, code, args}]}` — triés par label ; `references` et `documents` sont des nombres |
| `POST ""` | `{slug, label, description?}` | 201, le thème (voir `GET /{slug}`) |
| `GET /{slug}` | — | `{slug, label, description, path, state, elements, documents, problems}` |
| `PUT /{slug}` | `{label?, description?}` | le thème ; le slug ne change pas |
| `DELETE /{slug}` | — | 204 ; le répertoire du thème part, jamais un élément référencé |
| `GET /{slug}/candidats?q=&type=&limit=` | — | `{types, groups: [{type, total, elements: [{type, id, title, in_theme, …}]}]}` |
| `POST /{slug}/references` | `{references: [{type, id}, …]}` (1 à 500) | le thème ; tout ou rien |
| `POST /{slug}/retraits` | `{type, id}` | le thème ; l'élément n'est pas touché |
| `GET /{slug}/documents/{document}` | — | `{slug, title, path, state, text}` |
| `POST /{slug}/documents` | `{slug, title?, text?}` | 201, le document local (ticket 628de858) |
| `PUT /{slug}/documents/{document}` | `{text}` | le document local, relu |
| `DELETE /{slug}/documents/{document}` | — | 204 ; le document local est supprimé |

- **`elements`** : les références dans l'ordre du format, chacune `{type, id, title,
  exists}` plus ce que son type ajoute — `object_type`, `object_type_title`, `relation`
  pour un objet ; `nature` (et `url` pour un lien) pour un document. `exists` vaut `false`
  pour une **référence cassée** (élément disparu, référence mal écrite) et `null` quand la
  personne n'a pas le droit de lire l'espace de l'élément (voir « Droits sur les
  éléments ») ; le titre est alors vide.
- **`documents`** : les documents locaux au thème, `{slug, title, path, state}`.
- **`state`** : `created` si le manifeste est créé dans le brouillon, `modified` si un
  fichier du répertoire du thème y a changé, sinon `null`. Pour un document local : l'état
  de son fichier.
- Un thème au manifeste absent ou illisible n'est pas dans la liste (il est dans
  `problems`) ; `GET /{slug}` le refuse avec `theme_manifest_missing` ou
  `theme_unreadable`. Il se supprime (`DELETE /{slug}`), rien d'autre.
- L'identité d'une référence contient des `/` et peut être mal écrite : un retrait la
  reçoit dans le corps, pas dans le chemin.

**Recherche de la fenêtre « Ajouter »** (`/candidats`, `themes:write`) : elle lit
**l'index des documents** (`doc_index`, `docs/conventions-index-documents.md`), qui
connaît déjà les six types et leur nom — aucun index de plus, aucun parcours du dépôt.
`q` : tous ses mots doivent se lire dans le titre, l'identité ou le nom du type d'un
objet, sans casse ni accents ; `type` (répétable) restreint aux types cités ; `limit`
(50 par défaut, 200 au plus) borne les éléments rendus **par type**, `total` dit combien
correspondent. `in_theme` : l'élément est déjà dans le thème.

**Droits sur les éléments**, comme pour les objets cités d'une définition : le titre et
l'existence d'un élément de la cartographie se lisent avec `cartographie:read`, ceux d'un
document avec `documentation:read`. Sans ce droit, la référence est rendue seule
(`exists: null`), la recherche ne propose pas ce type (`types` liste ceux qu'on peut
chercher) et l'ajout d'un tel élément est refusé (403). Retirer une référence ne demande
que `themes:write`. La règle est écrite une fois, dans `themes/shown.py` (`Sight`,
`shown_element`, `theme_content`) : l'écran d'un thème et l'arborescence de la
Documentation, qui montre les thèmes en répertoires thématiques (ticket 5c0bd047), rendent
les mêmes éléments.

**Répertoire vide** : Git ne garde pas un répertoire vide, mais la copie de travail peut
en laisser un après la suppression d'un thème. Un répertoire sans aucun fichier sous
`themes/` n'est ni un thème ni un problème, et son slug reste libre (`format._is_trace`).

### Écran (`frontend/src/themes/`)

- **Liste** (`ThemesPage`) : une vignette par thème — label, slug, description, nombre
  d'éléments et de documents locaux, état dans le brouillon —, un filtre texte (label,
  description, slug) et « Nouveau thème ». La création demande le label, propose le slug
  (modifiable avant de valider) et une description ; valider ouvre le thème.
- **Écran d'un thème** (`ThemePage`) : les éléments dans **un répertoire par type**, dans
  l'ordre du format — Objets de cartographie, Modèles, Séquences, Processus, Décisions,
  Documents —, triés par titre. Seuls les répertoires qui contiennent quelque chose sont
  montrés ; un thème vide montre un état vide et le bouton « Ajouter ». Les documents
  locaux au thème sont rangés dans « Documents », avec les documents référencés. Une
  référence d'un type inconnu va dans « Autres références ».
- **« Ajouter »** (`AddElementsDialog`) : une recherche sur tous les types, les résultats
  par type, des cases à cocher. Ce qui est coché le reste d'une recherche à l'autre. Un
  élément déjà dans le thème est coché et grisé.
- **Un clic sur un élément** ouvre son écran propre. Un document local au thème n'a pas
  d'autre écran : il se lit dans l'écran du thème.
- **« Retirer du thème »** efface la référence, jamais l'élément, et la confirmation le
  dit. Pour un document local, elle dit que le document sera supprimé. Une **référence
  cassée** est montrée par son identité, sans lien, avec « Retirer du thème » pour seule
  action. Un élément qu'on n'a pas le droit de lire est montré de même, « non visible ».
- **Supprimer un thème** : la confirmation dit que les éléments référencés restent et que
  les documents locaux partent avec lui.

**La vue est dans l'URL** (`themes/view.ts`, sur le modèle de `documentation/view.ts`) ;
les paramètres qui ne sont pas les siens ne sont jamais touchés.

| Adresse | Paramètre | Ce qu'il porte |
|---|---|---|
| `/themes` | `q` | le filtre texte de la liste |
| `/themes/<slug>` | `q` | le filtre texte des éléments |
| `/themes/<slug>` | `replie` | les types dont le répertoire est replié, séparés par des virgules (`carto_objet`, `carto_modele`, `sequence`, `processus`, `decision`, `documentation`, `autre`) ; l'écran s'ouvre déplié |
| `/themes/<slug>` | `doc` | le document local ouvert (son slug dans le thème) |

**Un seul point pose les liens vers l'écran d'un élément** : `themeElementPath(reference)`
(`themes/paths.ts`) rend l'adresse de l'écran propre d'une référence `{type, id}`, ou
`null` pour un type inconnu ; le composant `ElementLink` est le seul à s'en servir pour
poser un lien. Ce lien retient d'où l'on vient (`OriginLink`,
`conventions-navigation.md`) : l'écran ouvert ramène au thème, avec son filtre et ses
répertoires repliés.

| `type` | Écran |
|---|---|
| `carto_objet` | `/cartographie/objets/<type>/<CLÉ>` |
| `carto_modele` | `/cartographie/modeles/<slug>` |
| `sequence` | `/cartographie/sequences/<CLÉ>` |
| `processus` | `/cartographie/processus/<CLÉ>` |
| `decision` | `/cartographie/decisions/<CLÉ>` |
| `documentation` | `/documentation?doc=<identité>` |

**Pictogrammes.** Un document reprend la signalétique de l'espace Documentation
(`documentation/NatureIcon.tsx`) : document local, copie d'un document de source, lien
externe. Le **document local au thème** y a sa propre entrée (`ThemeLocalIcon` : une page
qui porte un dossier), qui le distingue d'un document référencé. Les éléments de la
cartographie ont chacun le leur (`themes/ElementIcon.tsx`) : objet, relation, modèle,
séquence, processus, décision. Rien ne distingue un objet ajouté d'un objet créé depuis le
thème. Un répertoire de type porte le dossier de la Documentation.

**Accessibilité.** Chaque répertoire de type est une région nommée, avec un bouton qui
le replie (`aria-expanded`) et la liste de ses éléments ; chaque ligne porte un lien et
son bouton « Retirer « … » du thème », nommé d'après l'élément. Tout s'atteint au
clavier dans l'ordre de lecture. Les pictogrammes sont nommés (`role="img"`), sauf à côté
d'un libellé qui dit déjà la même chose.

## Index, validation, primitives MCP (ticket 12843b76)

Les thèmes sont des documents Ossie comme les autres : indexés, validés avant publication,
lus et écrits par les agents. Deux types de document : `theme` (identité `{slug}`) et
`theme_document` (identité `{theme, document}`). Le modèle est celui de l'espace
Documentation (`conventions-documentation.md`, ticket e00feca5).

### Index et validation

Le détail est dans `conventions-index-documents.md` (« Thèmes dans l'index »). En bref :

- le manifeste est indexé comme le document `theme` de son slug et **cite les éléments
  qu'il référence** ; un document local comme le document `theme_document` ; le label et
  le titre se cherchent ; les listes se lisent dans l'index ;
- la règle `themes` (`themes/rules.py`) reprend ce que signale le service.
  **Bloquent la publication** : un manifeste qui n'est pas un objet, un manifeste sans
  label, une rubrique des références mal formée, un document local qui n'est pas en UTF-8.
  **Signalés sans bloquer** : une référence écrite à la main de type inconnu, d'identité
  mal formée ou en double, et ce qui sous `themes/` n'est pas d'un thème (répertoire sans
  manifeste ou au nom invalide, sous-répertoire, copie de raw, lien externe, fichier d'un
  autre genre ou au nom invalide) ;
- **une référence cassée** — l'élément a été supprimé ailleurs, ou son identité a changé —
  est signalée sans bloquer (`theme_reference_broken`, sur le manifeste), comme une
  relation Flux vers un contrat disparu (ticket 38b57b11). Gael : « ça fait partie des
  vérifications avant la publication ». Le thème reste lisible ; la référence se retire à
  l'écran ou par un agent, rien n'est réparé d'office. Un document de la Documentation
  déplacé change d'identité : sa référence est cassée, et signalée comme telle.

### Primitives MCP (`mcp_surface/theme_documents.py`)

Décision de Gael : lecture et écriture, comme pour les autres genres ; un agent écrit dans
le brouillon de la personne, jamais en publication ; retirer une référence ne supprime
jamais l'original, pour un agent comme pour un humain. Le validateur est le service
(`format.py`) : mêmes contrôles, mêmes refus nommés. Capacités : `themes:read` pour lire,
`themes:write` pour écrire. Standard pour l'agent : `describe_standard theme`
(`mcp_surface/standards/theme.md`).

| Type | Contenu lu (`read_document`) | Écriture par un agent |
|---|---|---|
| `theme` | `{label, description, references: [{type, id}]}` | création, remplacement, `patch_document` (`$.label`, `$.description`, `$.references[i]`), suppression |
| `theme_document` | `{title, markdown}` | création, remplacement, `patch_document` (`$.markdown`), suppression |

- Une **référence** est `{type, id}` : le type de document de l'élément et son identité,
  telle que `list_documents` la donne — ce qu'écrit le manifeste.
- **Écrire un thème** passe par `save_theme` : le contenu donné devient le thème, tout ou
  rien. Une référence **nouvelle** doit désigner un élément qui existe
  (`theme_reference_unknown`, le refus vise la référence à son rang :
  `$.references[2]`) ; une référence déjà là est gardée même cassée ; une référence
  absente de la liste est retirée — **seul le manifeste est écrit, jamais l'élément**.
- **Référence cassée** : à la lecture, elle porte `broken: true`. C'est un état calculé,
  jamais écrit dans le manifeste : une écriture l'accepte tel que relu et n'en tient pas
  compte. Une écriture qui laisse des références cassées dans le thème rend un
  avertissement par référence.
- Les références restent **triées** (par type, puis par identité) quel que soit l'ordre
  donné : relire le thème avant de désigner une référence par son rang.
- Le **titre** d'un document local est le premier titre de niveau 1 de son Markdown : il
  ne s'écrit pas à part (un `title` différent est refusé plutôt qu'ignoré), comme pour un
  document local de l'espace Documentation.
- Un **document local** demande que son thème existe (`theme_not_found`). Une copie de raw
  ou un lien externe écrits à la main dans le répertoire d'un thème ne se lisent ni ne
  s'écrivent par ces primitives (`theme_document_unsupported`).
- Un manifeste **absent ou illisible** ne se lit pas (`theme_manifest_missing`,
  `theme_unreadable`) : il n'est pas réécrit ; le thème se supprime depuis l'écran.
- **Listes** (`list_documents`) : pour `theme`, le slug, le label, `description`,
  `reference_count`, `references_by_type` et `documents` (les slugs des documents
  locaux) ; filtre `contains` (`{type, id}` : les thèmes qui référencent un élément, le
  pendant de `themes_referencing`). Pour `theme_document`, le thème, le slug, le titre et
  `theme_label`. L'état des références (cassées ou non) n'est pas dans la liste : il se
  lit avec le thème.

## Créer depuis un thème, documents locaux (ticket 628de858)

Gael : « Je peux également ajouter d'autres objets de tout type. Vu du thème c'est moi qui
les crée, mais en réalité ils sont bien rangés dans les bons répertoires aux bons
endroits. »

### Créer un élément depuis un thème

Le bouton **« Créer »** de l'écran d'un thème (à côté de « Ajouter », et dans l'état vide)
ouvre un menu : une entrée par catégorie. Une catégorie n'est proposée que si la personne
peut l'écrire (`cartographie:write` pour la cartographie, `documentation:write` pour un
document ou un lien ; le document local au thème ne demande que `themes:write`).

- **Règle** : un élément créé depuis un thème est créé **par la création habituelle de sa
  catégorie** — même fenêtre, mêmes champs, mêmes règles, même emplacement
  (`cartographie/…`, `documentation/…`). Le thème ne reçoit ensuite que sa **référence**
  (`POST /{slug}/references`). Rien ne distingue un élément créé depuis un thème d'un
  élément ajouté par recherche.
- **Deux écritures, dans cet ordre** : l'élément, puis la référence. Si l'élément n'est pas
  enregistré, aucune référence n'est envoyée (le serveur la refuserait de toute façon :
  `theme_reference_unknown`). Si la référence est refusée alors que l'élément existe,
  l'écran le dit et propose **« Ajouter au thème »**, qui ne renvoie que la référence.
- **Abandonner** (Annuler, Échap) ne laisse ni élément ni référence : rien n'est écrit
  avant la validation.
- Les fenêtres de création (`NewModelDialog`, `NewSequenceDialog`, `NewProcessDialog`,
  `NewDecisionDialog`, `NewDocumentDialog`) acceptent `onCreated` : donné, l'élément créé
  est remis à l'appelant, l'écran reste où il est et le bouton dit « Créer » ; absent,
  l'élément s'ouvre (« Créer et ouvrir »), comme avant. `themes/CreateElement.tsx` leur fournit ce que leur onglet lit (clés déjà prises,
  objets détaillables), avec les **mêmes clés de lecture**.
- **Objet de la cartographie** : sa création n'est pas une fenêtre mais un écran (sa fiche,
  qui dépend du type). « Créer › Objet de la cartographie » ouvre donc cet écran avec
  `?theme=<slug>` (`THEME_PARAM`) et le retour à l'origine (`retour`,
  `docs/conventions-navigation.md`). L'écran annonce que l'objet sera ajouté au thème ;
  à l'enregistrement il ajoute la référence et **revient au thème** ; « Annuler » y
  revient sans rien créer. Si la référence est refusée, la fiche de l'objet créé s'ouvre
  et le dit.

### Documents locaux au thème

Un document **local au thème** est rangé dans le répertoire du thème
(`themes/<slug>/<document>.md`), pas dans `documentation/` : il n'existe que dans ce thème
et part avec lui. Il porte le pictogramme « local au thème », qui le distingue d'un
document référencé.

- **Créer** (`POST /{slug}/documents`) : `slug` (le nom du fichier, proposé d'après le
  titre et modifiable avant de valider — `LabelSlugFields`), `title`, `text` facultatif.
  Sans texte, le document commence par son titre (`# <titre>`). Refus : slug mal formé
  (`theme_document_slug_invalid`, 422), nom déjà pris dans ce thème
  (`theme_document_exists`, 409), thème introuvable (404). Une création refusée n'écrit
  rien.
- **Modifier** (`PUT /{slug}/documents/{document}`) : le texte entier. Le titre est le
  premier titre de niveau 1 du texte ; il ne s'écrit pas à part.
- Les deux demandent `themes:write` et écrivent dans le brouillon de la personne.
- **À l'écran** : un document local se lit et se rédige **dans l'écran du thème** — il n'a
  pas d'autre écran. Il s'ouvre en lecture ; « Modifier » passe à l'éditeur des documents
  de la Documentation (`MarkdownEditor`) ; un document tout juste créé s'ouvre directement
  dans l'éditeur. La garde des modifications non enregistrées et le raccourci
  d'enregistrement sont ceux des autres éditeurs (`useUnsaved`, `useSaveShortcut`,
  identifiant `themes.document`).

## Ajouter dans un thème (ticket c3b4d25d)

Gael : « Sur les documents qui sont dans les espaces, sur le bouton … avoir un nouveau menu
"Ajouter dans un thème". On peut ajouter un document dans plusieurs thèmes. »

L'écran d'un thème ajoute des éléments **au thème** (`AddElementsDialog`). Cette entrée
fait le chemin inverse : elle part **de l'élément** et le range dans des thèmes, plusieurs
à la fois.

### Où est l'entrée

| Élément | Où | Référence |
|---|---|---|
| Modèle, séquence, processus BPMN, décision DMN | menu « … » de sa vignette, dans la liste | `carto_modele` `<slug>` ; `sequence`, `processus`, `decision` `<CLÉ>` |
| Objet de la cartographie (relation comprise) | bouton dans l'en-tête de sa fiche, avant « Modifier l'objet » | `carto_objet` `<type>/<CLÉ>` |
| Document de la Documentation, de toute nature | bouton dans la barre d'actions du document ouvert | `documentation` `<répertoire>/<slug>` |

- L'entrée demande **`themes:write`**, et rien d'autre : elle est là même sans le droit de
  modifier la cartographie ou la Documentation, et absente sans `themes:write`. Le menu
  « … » d'une vignette apparaît dès qu'il a une entrée — « Ajouter dans un thème »,
  « Supprimer », ou les deux.
- Pas d'entrée pour un objet en cours de création ou d'édition, ni pour un document d'un
  répertoire virtuel de la Documentation (un contrat, identité en `@…` : ce n'est pas un
  document de la Documentation).
- Un objet et un document n'ont pas de menu « … » : leurs actions sont des boutons, et
  l'entrée en est un de plus.

### La fenêtre (`themes/AddToThemesDialog.tsx`)

- Tous les thèmes de l'espace, triés par label, avec une recherche (label, slug,
  description, sans casse ni accents) et **une case par thème**. Les thèmes qui
  contiennent déjà l'élément sont cochés.
- Cocher ajoute, **décocher retire** — le lien seulement, jamais l'original : la règle de
  « Retirer du thème ». Rien n'est écrit avant de valider. Le bouton de validation dit ce
  qui va changer (« Ajouter à 2 thèmes, retirer de 1 thème ») ; sans changement il est
  inactif, et l'autre bouton ferme.
- **« Nouveau thème »** : label, slug prérempli, description (`LabelSlugFields`, comme la
  création d'un thème). Le thème créé **reçoit directement l'élément** (création, puis
  ajout de la référence) et apparaît coché ; ce qui était coché par ailleurs attend
  toujours la validation.
- **Sans aucun thème**, la fenêtre s'ouvre sur la création.
- `useAddToThemes(spaceId, branchId)` rend de quoi ouvrir la fenêtre sur un élément
  (`open`, nul sans `themes:write`) et la fenêtre ; `AddToThemesEntry` est le bouton prêt
  à poser dans une barre d'actions. La fenêtre est rendue au bout du document
  (`createPortal`) : la barre ou la vignette qui porte l'entrée ne la contraint pas.

### API et service

Sous `/api/spaces/{space_id}/branches/{branch_id}/themes`. Le segment `-` ne peut pas être
le slug d'un thème : ces routes ne se confondent avec aucune route `/{slug}/…`, et un thème
« Appartenances » garde les siennes.

| Méthode et chemin | Droit | Corps | Réponse |
|---|---|---|---|
| `GET /-/appartenances?type=&id=` | `themes:read` | — | `{themes: [{slug, label, description, contains}]}` — tous les thèmes lisibles, par label ; `contains` : l'élément y est |
| `PUT /-/appartenances` | `themes:write` | `{type, id, themes: [slug, …]}` | la même liste, relue, et `revision` |

- `PUT` dit **où l'élément doit être** : il est ajouté aux thèmes cités qui ne l'ont pas,
  retiré de ceux qui l'ont et ne sont pas cités (une liste vide le retire de tous). **Une
  seule écriture dans le brouillon, tout ou rien** ; seuls les manifestes changent, jamais
  l'élément. Un thème déjà dans l'état voulu n'est pas réécrit ; sans aucun changement,
  `revision` est nul.
- Refus : thème cité introuvable (`theme_not_found`, 404), sans manifeste ou illisible ;
  pour un **ajout**, référence de type inconnu, d'identité mal formée ou vers un élément
  qui n'existe pas (`theme_reference_*`, 422). Une référence déjà là, même cassée ou mal
  écrite, reste où elle est citée et se retire ailleurs.
- On ne range que ce qu'on peut lire, comme pour `POST /{slug}/references` : un élément de
  la cartographie demande `cartographie:read`, un document `documentation:read` (403).
- Un thème au manifeste illisible n'est pas dans la liste, et n'est pas réécrit.
- Le service est `themes.format.set_memberships(root, reference, slugs)` ; il rend ce qui a
  changé (`MembershipChange` : les slugs des thèmes qui ont reçu l'élément, de ceux qui
  l'ont perdu).
