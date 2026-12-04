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
| `GET ""` | arborescence : répertoires, documents (nature, titre, état du brouillon), problèmes de lecture |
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

Les thèmes reprendront ce mécanisme (une entrée de plus dans la réponse, un préfixe `@…`).

### Ce qui ne change pas

La documentation des contrats et les descriptions de propriétés restent où elles sont :
rien n'est déplacé ni recopié dans `documentation/`.
