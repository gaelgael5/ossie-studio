# Règle — le travail vit dans Git, l'application est jetable

Décidé avec Gael le 21 novembre 2026 : « l'objectif c'est bien que si demain on
casse l'application, on reconnecte le git et rien n'est perdu sur le travail. »

## La règle

Tout ce qui constitue **le travail d'un espace** est versionné dans le dépôt de
l'espace et passe par brouillon puis publication :

- sources (manifestes), assets curés, revues, curation ;
- gouvernance (tags gouvernés, certifications, classifications) ;
- l'usage des plugins par les sources ;
- plus tard, l'ontologie ;
- les **décisions** prises à la publication (impacts marqués « vérifié »,
  avertissements acceptés), portées par le message du commit.

La base de données ne garde que :

| Catégorie | Exemples |
|---|---|
| Identité et droits | utilisateurs, profils, équipes, connecteurs OIDC |
| Configuration technique | secrets, connexions de forge et de base, identifiants personnels, plugins natifs et leurs paramètres |
| Brouillons | modifications non publiées — **perdues si l'application est perdue** (accepté) |
| Ce qui se recalcule | index (`scan_files`), caches, journal de validation |
| Ce qu'une collecte refait | le raw des sources (`raw_objects`, par espace) |

## Exception : raw vit en base

Epic « Raw hors du dépôt de travail » (bascule : ticket 1e5b3664). Le raw d'une source
(schémas collectés, extensions, manifestes techniques, copies de documents et de
contrats) n'est **pas du travail** : c'est ce que la collecte descend de la source, et une
nouvelle collecte le refait. Il vit donc en base, par espace (`raw_objects`), et plus
dans le dépôt :

- la collecte n'écrit plus rien sous `sources/<source>/raw/` du brouillon ; ce qu'elle
  rapporte se voit aussitôt, sans publication ;
- raw n'est plus publié ; l'index des documents, la validation, les impacts et la page
  Publier l'ignorent ;
- le travail fait **sur** le raw reste dans Git : assets retenus et leurs enrichissements
  (`assets/*.extend.yaml`), règles de tri du manifeste, revues, ancres choisies des vues
  de module (`sources/<source>/views/`), et l'historique de ces fichiers.

Un dépôt d'avant l'epic peut garder des `sources/*/raw/` : rien ne les lit plus. La page
Publier le signale et propose « Retirer sources/*/raw/ du dépôt » : la suppression va
dans le brouillon, en un seul enregistrement, puis se publie comme le reste. La base
n'est pas touchée.

Si l'application est perdue, le raw se retrouve en recollectant chaque source.

## Comment l'appliquer

- **Avant d'ajouter une table**, se demander si son contenu est du travail. Si
  la réponse est oui, il va dans le dépôt de l'espace, pas en base.
- Une contrainte qu'on aurait posée en base (unicité, référence) devient une
  **règle de validation** exécutée sur le brouillon. Ses erreurs bloquent la
  publication.
- Une information qu'on voudrait historiser (qui a fait quoi, quand) est déjà
  dans l'historique Git. Ne pas la dupliquer en base.

Mise en œuvre : epic docflow « Brouillon personnel et publication sous son
identité — le travail vit dans Git » (workspace `ossie-studio`).
