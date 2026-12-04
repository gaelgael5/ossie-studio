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
`documentation/format.py`, avec `themes/<slug>` pour répertoire de base. Ils
n'apparaissent pas dans l'espace Documentation, et partent avec le thème.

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
