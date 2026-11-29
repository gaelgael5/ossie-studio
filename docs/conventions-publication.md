# Conventions — publication par branche personnelle et pull requests

Epic « Publication par branche personnelle et pull requests » (Gael, 28 novembre 2026).
Ce document décrit les briques au fur et à mesure qu'elles arrivent.

## Espaces de travail temporaires (enabler 7111d6f7)

Publier sur une branche personnelle et traiter une pull request demandent de descendre
une branche, d'y appliquer des fichiers, de commiter et de pousser. Jamais de nouveau
clone : un **`git worktree` temporaire** créé à partir du dépôt local que l'application
garde déjà pour la branche de base de l'espace (`WorkdirManager`).

Service : `spaces/worktrees.py` (`TempWorkspaces`, sur `app.state.worktrees`).

- **Volume dédié** : `WORKTREES_VOLUME_PATH` (monté par `docker-compose.yml` sur
  `/volumes/worktrees`). Absent : `<WORK_VOLUME_PATH>/.worktrees`. Un répertoire par
  espace ouvert, `<espace>-<aléa>`.
- **Ouvrir** (`open(space_id, base, repo_url, username, token, branch=…, from_base=…)`) :
  le dépôt local de la base est mis à jour (`fetch`) ; l'espace part de la tête distante
  de `branch`, ou de celle de la base si la branche n'existe pas sur la forge ou si
  `from_base` (branche recréée depuis la base). L'espace est **détaché** : la branche
  n'existe que sur la forge, la poussée la crée ou la remplace (`created` le dit).
- **Appliquer, commiter, pousser** : `write(objects)` ; `commit(message, nom, courriel)`
  sous l'identité de la personne, `None` si rien n'a changé (jamais de commit vide) ;
  `push(env, force=…)` avec le jeton de la personne (`env_for(git_username, jeton)`),
  `force` pour remplacer la version précédente d'une branche personnelle.
- **Fermer** : en sortie du bloc, quoi qu'il arrive, le worktree est supprimé et
  `git worktree prune` appelé.
- **Quota** : `WORKTREES_MAX_OPEN` espaces ouverts en même temps (4 par défaut) et
  `WORKTREES_MAX_BYTES` pour le volume (2 Go par défaut). Au-delà : `worktree_quota_open`
  ou `worktree_quota_disk`.
- **Nettoyage au démarrage** (`clean`, appelé au démarrage du backend) : ce qu'un arrêt
  brutal a laissé est supprimé ; le dépôt local l'oublie au prochain `git worktree prune`.
- **Sérialisation** : verrou consultatif PostgreSQL par branche de base
  (`worktree:<espace>:<base>`), attendu au plus 120 s, puis `worktree_busy`. Deux espaces
  différents travaillent en parallèle. Le verrou de la copie locale (`copy_lock`) n'est
  tenu que le temps du `fetch` et de la création ou suppression du worktree.
- **Refus de la forge** : jeton refusé → `publish_credential_rejected` ; branche protégée
  (poussée forcée comprise) → `worktree_push_refused`.

La publication actuelle (`push_objects`, commit direct sur la branche de l'espace) reste
en place jusqu'au ticket « Publier sur sa branche personnelle ».
