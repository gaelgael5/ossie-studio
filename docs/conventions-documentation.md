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

### Ce qui ne change pas

La documentation des contrats et les descriptions de propriétés restent où elles sont :
rien n'est déplacé ni recopié dans `documentation/`.
