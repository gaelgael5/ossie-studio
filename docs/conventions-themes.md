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
  n'est retiré ni remplacé d'office : la validation avant publication les contrôlera.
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
`add_references`, `remove_reference`, `save_local_document`, `delete_local_document`.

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
