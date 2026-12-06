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

Depuis le ticket ee6b9813, la publication passe par ce service (voir plus bas).

## Pull requests dans le contrat des forges (enabler 9200614c)

Le contrat `ForgeStrategy` (`forges/base.py`) porte les pull requests ; GitHub (et
GitHub Enterprise), GitLab (merge requests) et Azure DevOps l'implémentent. Aucun écran
ni service n'appelle l'API d'une forge en direct (un test le vérifie).

- `open_pull_request(…, repo, source=, target=, title=, description=)`,
  `get_pull_request(…, repo, pr_id)`, `list_pull_requests(…, repo, target=)` (les PR
  ouvertes vers la branche, dans l'ordre d'ouverture), `close_pull_request(…, pr_id,
  comment=)` (sans fusion, commentaire facultatif), `merge_pull_request(…, pr_id,
  message=)`, `delete_branch(…, repo, branch)`. Toujours avec le jeton de la personne.
- `PullRequest` : `id` (à repasser au contrat : numéro GitHub, iid GitLab, identifiant
  Azure), `number`, `url` (la page sur la forge), `state` (`open`, `merged`, `closed`),
  `source`, `target`, `author`, `title`.
- La fusion passe par l'API de la forge : ses protections de branche s'appliquent. Chez
  Azure DevOps, elle se termine en tâche de fond : le contrat suit l'état de la PR
  jusqu'à la fin ou au refus (`mergeStatus`).
- Erreurs (`ForgeError`, avec `reason`, la raison courte de la forge, sans jeton) :
  `connection_token_invalid` (jeton refusé), `forge_permission_denied` (droit manquant),
  `forge_pr_not_found`, `forge_branch_not_found`, `forge_refused` (ouverture refusée :
  PR existante, aucune différence…), `forge_merge_refused` (protection, conflit,
  vérifications en échec, politique Azure), `connection_url_unreachable`.



## Publier sur sa branche personnelle (ticket ee6b9813)

`POST …/draft/publish` (`api/publish.py`) :

1. Mêmes vérifications qu'avant (droit de publier, conflits, impacts, règle d'or, jeton,
   publication en cours), plus : **publication en attente** de la personne
   (`publication_pending`) et, pour qui a le droit de fusion, **file non vide** sur la
   branche (`publication_queue`). Le serveur revérifie tout au clic.
2. Espace de travail temporaire sur la branche personnelle
   **`ossie/<identifiant>/<branche>`** (`drafts/publications.personal_branch` : début du
   courriel et début de l'identifiant du compte, puis la branche de l'espace visée),
   **recréée depuis la base du moment** (`from_base`). Un objet qui a changé sur la base
   depuis celle qu'a vue le brouillon → `branch_changed_conflict`, rien n'est poussé.
3. Tout le brouillon est appliqué, commité avec le commentaire sous l'identité de la
   personne, poussé avec son jeton en **remplaçant** la version précédente de la branche
   (poussée forcée sur cette seule branche).
4. Selon les droits (capacités `spaces:pr_open`, `spaces:pr_merge`, déclinables par
   espace) :
   - **relire et fusionner** : PR ouverte puis fusionnée tout de suite par la forge, branche
     personnelle supprimée ; le brouillon se vide (objets publiés tels quels) ;
     si la forge refuse la fusion (protection, conflit), la PR reste ouverte et la
     publication entre dans la file (`merge_refused` dit pourquoi) ;
   - **ouvrir une PR** : PR ouverte vers la base, en file ;
   - **ni l'un ni l'autre** : branche « prête pour la fusion », en file.
5. La publication est enregistrée (table `publications` : branche, issue, état, PR, lien,
   commentaire, commit). En attente, **le brouillon est figé tel quel** : la vue de la
   personne reste « base + brouillon », c'est-à-dire sa branche publiée et ce qu'elle
   modifie ensuite.

Réponse : `commit`, `published`, `outcome` (`merged`, `pr`, `ready`), `branch`,
`pull_request` (`id`, `number`, `url`, `state`), `publication`, `merge_refused`.
`…/draft/readiness` et `get_publish_readiness` rendent aussi `pending_publication` et
`queue` (nombre de publications en attente sur la branche).

La page de publication montre la publication en attente (et son lien vers la PR), dit
pourquoi « Publier » est désactivé, et donne le résultat d'une publication.

## Mettre de côté et rappeler (ticket e1825225)

Tant qu'une publication est en attente, le brouillon de la personne est figé : il contient
ce qui a été publié (avec la base de départ de chaque objet), plus ce qu'elle a modifié
depuis. Ce qui a été publié est aussi gardé à part (`publication_objects`) jusqu'à ce que
la publication soit réglée.

- **Mettre de côté (N)** : actif quand « Publier » est bloqué par une publication en
  attente (la sienne, ou la file pour qui a le droit de fusion). Ce qui diffère de
  « base + publication en attente » part dans la mise de côté (`shelves`,
  `shelf_objects`) : un objet publié modifié depuis y part et le contenu publié revient au
  brouillon ; un objet hors publication y part et sort du brouillon. La vue repart ainsi
  de la base, ou de la base + la branche publiée. Deux mises de côté s'ajoutent : pour un
  même chemin, le plus récent l'emporte.
- **Rappeler mes modifications** : actif sans publication en attente et sans file à
  traiter. Chaque objet est recomparé à la base du moment : identique, il sort ; sinon il
  revient au brouillon. Sa base est le contenu publié si la publication a été fusionnée,
  sa base Git de départ sinon : un objet dont la base a changé entre-temps est signalé
  « changé côté publié » et se règle dans la fenêtre de fusion, qui s'ouvre. Un objet
  modifié après la mise de côté est plus récent : il l'emporte, et le rappel le dit.
- **Publication fusionnée** : ce qui a été publié tel quel sort du brouillon de l'auteur
  (même règle pour une fusion immédiate) ; un objet modifié depuis reste, avec pour base
  le contenu publié.
- **Refusée, fermée ou retirée** : le contenu publié revient au brouillon là où il n'y est
  plus ; la branche personnelle est supprimée sur la forge.
- **Retirer ma publication** : ferme la PR (ou retire le « prête »), avec le jeton de la
  personne. Une PR déjà fusionnée ne se retire plus (`publication_already_merged`).
- **État de la forge** : une PR fusionnée ou fermée hors d'Ossie est relue (au plus toutes
  les 30 s) avant d'afficher la page ou `get_publish_readiness`, et avant d'agir ; la
  publication est alors réglée comme dans Ossie.

Ces changements du brouillon passent par `DraftWorkdir.replace_objects` : l'index des
documents suit, comme pour toute écriture du brouillon.

## File des publications et traitement dans l'ordre (ticket 64a91c1c)

- **La file** : sur la page de publication, « Publications en attente sur <base> », PR
  ouvertes et branches « prêtes pour la fusion », dans l'ordre d'arrivée, visibles par
  tous (titre, auteur, branche, date, nombre de fichiers, nature). L'état des PR est relu
  sur la forge à l'affichage. Seule la première est traitable, par une personne qui a
  « Relire et fusionner », n'a pas de publication à elle en attente, et a mis ses
  modifications de côté (son brouillon est vide).
- **Traiter** : la branche est descendue dans un espace de travail temporaire (fermé
  aussitôt) et ses changements depuis son départ de la base sont chargés dans le
  brouillon du relecteur. Sa vue est alors « base + branche » :
  - la **règle d'or** est la validation ordinaire de cette vue, affichée sur la même page ;
  - **Voir** montre la différence ligne à ligne avec la base ;
  - **Éditer** ouvre l'éditeur du type de document sur cette vue ;
  - un fichier que la base a changé entre-temps passe par la fenêtre de fusion.
- **Enregistrer les corrections** : elles sont commitées sur la branche de la
  publication, sous l'identité du relecteur et avec son jeton (sans forcer).
- **Accepter et fusionner** : actif seulement si la règle d'or est satisfaite (le serveur
  la revérifie, avec une passe à jour). Les corrections restantes sont enregistrées ; pour
  une branche « prête », la PR est d'abord ouverte par le relecteur ; la fusion passe par
  la forge et respecte ses protections (une fusion refusée affiche sa raison, le
  traitement continue). Ensuite : ce qui a été publié tel quel sort du brouillon de
  l'auteur, la branche personnelle est supprimée, le brouillon du relecteur se vide.
- **Refuser** : la PR est fermée avec un commentaire facultatif (ou le « prête »
  retiré), la branche supprimée, et le contenu revient au brouillon de l'auteur.
- **Verrou** : une seule personne traite à la fois (`publication_reviews`, migration
  `0062`). C'est un bail renouvelé par la page ; il se relâche par « Arrêter le
  traitement », ou après 10 minutes sans activité (page fermée, backend tombé). Un autre
  relecteur peut alors reprendre : le brouillon de traitement du premier est vidé (ses
  corrections non enregistrées sur la branche sont perdues).

## Sauvegarder et restaurer mon brouillon en archive

Deux boutons dans l'en-tête de la page de publication ; logique dans `drafts/archive.py`,
routes dans `api/drafts.py`.

**« Sauvegarder mon brouillon (.zip) »** (affiché dès que le brouillon n'est pas vide)
télécharge `GET …/draft/archive`. L'archive ne contient **que le brouillon de la
personne** sur la branche, jamais le reste de la branche ; rien n'est publié ni effacé.

- `fichiers/<chemin>` : le contenu de chaque objet créé ou modifié, tel qu'il est stocké.
- `brouillon.json` : `format` (1), date de sauvegarde, espace, branche (`git_ref`), commit
  de base, révision, et la liste des objets (`path`, `state` : `created`, `modified` ou
  `deleted`, `base_blob`). Un objet supprimé n'a pas de fichier : il n'est que dans le
  manifeste.
- Nom : `brouillon-<espace>-<branche>-<AAAAMMJJ-HHMMSS>.zip` (heure UTC).
- Brouillon vide ou absent : `draft_empty` (404). Les objets sont lus un à un et l'archive
  passe sur disque au-delà de 16 Mo.

**« Restaurer une sauvegarde (.zip) »** (toujours affiché, brouillon vide compris) envoie
l'archive à `POST …/draft/archive`, après confirmation.

- **La sauvegarde est simplement redéposée dans le brouillon de la personne qui
  restaure** (Gael, 2 décembre 2026) ; le reste suit le circuit ordinaire du brouillon
  (fusion, validation, impacts, règle d'or avant de publier). L'espace et la branche du
  manifeste ne sont qu'une information ; une archive retouchée est redéposée telle quelle.
- **Droits** : si l'archive touche un domaine où la personne n'a pas le droit d'écrire,
  la restauration est refusée en entier (`draft_restore_forbidden`, avec le premier
  chemin et le nombre de chemins en cause), avant toute écriture. Le droit d'un chemin
  est celui de l'écran qui l'écrit (`authz/paths.py`, capacités lues sur l'espace) :

  | Chemin | Capacité |
  |---|---|
  | `cartographie/…` | `cartographie:write` |
  | `referentiels/…` | `referentiels:write`, plus `referentiels:internal_write` pour un référentiel interne (dans la vue de la personne ou par le modèle de l'archive) |
  | `governance/…` | `governance:write` |
  | `contrats/…` | `contrats:write` |
  | `domaines/…` (`<domaine>.domain.yaml` et, par dataset, `<domaine>.<nom>.dataset.yaml` ou `.vdataset.yaml`, `<domaine>.<nom>.extend.yaml` ; mises en page `.class.yaml`) | `curation:write` |
  | `sources/<s>/manifest.yaml` | `sources:declare` |
  | `sources/<s>/assets/…`, `sources/<s>/…/*.extend.yaml` | `curation:write` |
  | autre `sources/<s>/…` (ce que la collecte descend) | `sources:collect` |
  | tout autre chemin | aucun écran ne l'écrit : refusé |
- Calcul (`plan_restore`) : un objet identique à la tête du moment n'a rien à faire au
  brouillon (il en sort s'il y était) ; sinon il y entre avec sa base d'origine, et une
  base qui a changé depuis le signale « changé côté publié » (la fenêtre de fusion
  s'ouvre). Pour un même fichier, la version de l'archive **remplace** celle du
  brouillon ; le reste du brouillon est gardé. Un objet déjà au brouillon avec le même
  contenu garde sa base (peut-être plus récente).
- Autres refus : `draft_archive_invalid` (zip illisible, `brouillon.json` absent ou incomplet,
  fichier annoncé manquant ou fichier non annoncé), `draft_archive_too_large` (100 Mo
  envoyés, 256 Mo décompressés, 50 000 entrées), `draft_path_invalid`,
  `draft_object_too_large`.
- Réponse : `restored`, `identical`, `replaced`, `changed_upstream` (chemins). L'écriture
  passe par `DraftWorkdir.replace_objects` (l'index suit) et une passe de validation est
  demandée.
- Le relais nginx accepte 100 Mo sur `/api` (`client_max_body_size`) ; chaque route garde
  sa propre limite.

## Raw hors du dépôt de travail (ticket 1e5b3664)

Raw vit en base, par espace (`raw_objects`, voir `regle-git-source-de-verite.md`). La
collecte n'écrit plus dans le brouillon, et raw n'est plus publié :

- **Index et validation** : un fichier sous `sources/<source>/raw/` n'entre pas dans
  l'index des documents (`doc_index.service.indexable`), donc n'a ni ligne sur la page
  Publier, ni entrée au journal, ni niveau ; un `$ref` d'asset vers `../raw/…` est cassé
  (`broken_ref`). Les ancres choisies des vues de module, travail humain, vivent hors
  de raw (`sources/<source>/views/`) et se publient comme le reste.
- **Impacts** : plus de règle raw → asset ; un `$ref` vers `raw/` n'impacte rien. Les
  changements de raw d'une collecte se décident à la revue de curation, en base.
- **Bloc Sources** : plus d'objets raw. Le brouillon qui retire un `raw/` resté dans le
  dépôt se résume par source en un nombre de fichiers (`raw_removed`), avec « annuler ».
- **Avis « Retirer sources/*/raw/ du dépôt »** (page Publier, `LeftoverRawNotice`) :
  affiché quand la vue de la personne garde des fichiers sous `sources/*/raw/`
  (`GET …/draft/leftover-raw` : total et nombre par source, droit `sources:read`). Le
  bouton (droit `sources:declare`, celui qui ajoute ou supprime des dossiers de sources,
  comme pour les assets orphelins) écrit la suppression de tous ces dossiers dans le
  brouillon en **un seul** enregistrement (`DELETE …/draft/leftover-raw`, réponse
  `removed`, `revision`), publiée ensuite comme le reste. La base n'est pas touchée.
- **Publication** : le brouillon est publié tel quel. Après la bascule, seules les
  suppressions de l'avis touchent `raw/` ; un brouillon d'avant qui y écrivait encore
  publie ces écritures, que rien ne lit.
