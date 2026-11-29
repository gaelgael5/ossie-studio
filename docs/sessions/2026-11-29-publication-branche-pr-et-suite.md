# Session du 29 novembre 2026 — Publication par branche et PR, puis suite du backlog

Workspace docflow `ossie-studio`, bloc `backlog`. Note écrite avant une remise à zéro
de session, pour reprendre sans perte.

> **Règles de Gael, toujours valables**
> - C'est **toujours Gael** qui décide quand fusionner sur `dev`. Pas de PR sans sa
>   demande ; on ne surveille pas les PR (« 1. non »).
> - On pousse uniquement sur sa branche, jamais `--force`, jamais de rebase : on
>   fusionne `origin/dev`. Ne plus lui parler de branche.
> - On ne clôture rien sans Gael. L'agent ne publie jamais.
> - Les API sur les référentiels sont en lecture seule.
> - Pas de secret en clair ni dans les journaux. Ne pas contourner un refus de
>   permission.
> - Vérifier le dernier numéro de migration sur `origin/dev` avant d'en ajouter un
>   (dernier : **0062**).
> - Ne pas `ruff format` un fichier qui ne l'était pas avant
>   (`git show HEAD:<fichier> | ruff format --check -`).
> - Ne pas lancer deux suites pytest en même temps.
> - Ne pas modifier l'éditeur de Miles (`jsonjoy-builder`), pris tel quel.

## Déroulé d'un ticket

1. Statut au début : feature `en_dev` ; enabler, epic et bug `en_cours`.
2. Fusionner `origin/dev`.
3. Commit et push sur sa branche.
4. Section « Réalisation » dans le corps du ticket (`update_document`, version du
   document attendue, contenu complet renvoyé).
5. Statut `en_review`. Un bug n'a pas d'`en_review` : il reste « En cours » avec une
   note « Livré » en tête.

## Tickets livrés

| Ticket | Sujet | Commit |
|---|---|---|
| ee6b9813 | Publier sur sa branche personnelle | 6c8114f |
| e1825225 | Mettre de côté et rappeler ses modifications | 6c8114f |
| 64a91c1c | File des publications et traitement dans l'ordre | f2d8743 |
| 29e685a2 | Une seule façon de lire une source, écran et agent | 33457a0 |
| c3e24590 | Frontend en React 19, éditeur de Miles tel quel | e942b46 |
| cfb09a1b | Inspecteur d'un type allégé et aéré | 383acd4 |
| 41550d7b (bug) | Nom d'origine du fichier d'exemple d'un import | ffab480 |

PR #22 et #24 fusionnées sur `dev` par Gael. La branche est alignée sur `origin/dev`
(4994774).

## Décisions

- **Branche personnelle** `ossie/<id>/<branche>` ; trois issues : fusionné, PR, prêt.
  Une table `publications` garde la trace et un instantané des fichiers publiés.
- **État de la PR sur la forge** relu au plus toutes les 30 s
  (`RECONCILE_EVERY_SECONDS`) : fusionnée → on solde ; fermée → le contenu revient à
  l'auteur.
- **Mettre de côté / rappeler** : au rappel, **le plus récent gagne** ; un fichier
  changé entre-temps sur la base est signalé. Pas de mise de côté pendant un
  traitement.
- **Traitement d'une publication** : dans la vue du relecteur (son brouillon chargé
  avec les changements de la branche). Seule la première de la file se traite, par
  qui a le droit de fusion et un brouillon vide. Bail de **10 minutes**
  (`REVIEW_LEASE_SECONDS = 600`), renouvelé chaque minute tant que la page est
  ouverte.
- **React 19** : l'archive de Miles est copiée dans `frontend/vendor/` telle quelle.
- **Inspecteur** : il ne montre que ce que l'éditeur de gauche ne gère pas — titre,
  défaut, multiligne, contrôle — plus la catégorie (choix ou création en place). Le
  reste est listé « à modifier dans le YAML ».
- **Fichier d'exemple d'un import** : la déclaration garde son nom d'origine
  (`example_file`), affiché sur la page et dans le journal d'exécution.

## Epics clôturés le 29/11 (avec Gael)

Accès à l'application, Espaces Git, Socle technique, Sources de données, Parseurs et
extracteurs : tous les enfants faits, note de clôture, epic en Done.

## En attente

- **Clôture de l'epic Publication par branche personnelle et PR (f58d363b)** : après
  les essais de Gael sur le parcours de publication.
- Autres clôtures, toujours avec Gael : Curation, Profils agents, Modèle sémantique,
  Primitives MCP d'écriture, Référentiels, Property grid (94c10cc6), Index
  (b45c4962), etc.
- Features restantes hors clôtures :
  - Modèle sémantique : 68acadff, f4cf2f77 ;
  - Référentiels : e6fc0715, 4cbb5f50 (mises de côté) ;
  - Publication et fusion : 8b97e443, 108a4a81.

## Questions ouvertes à Gael

1. L'écran des sources lit-il aussi l'index ?
2. Corriger le proxy vite : le préfixe `/api` capte aussi `/api-keys` (404 en dev) ?
3. Un ticket pour la popup OpenAPI « Déclarer » restée en mode édition ?
4. Que faire des deux tickets Référentiels mis de côté ?
5. Cadrer le Modèle sémantique ?
6. Démarrer les deux contrôles de publication (8b97e443, 108a4a81) ?

## Environnement

- PostgreSQL s'arrête parfois : `sudo pg_ctlcluster 16 main start`.
- Erreurs `InsufficientPrivilegeError: permission denied to terminate process` à la
  mise en place d'un test : relancer le test seul, il passe.
- Tests backend : `.venv/bin/pytest -q -p no:cacheprovider`. Frontend : vitest, tsc,
  eslint (un avertissement connu sur `CurationPage`, hors de notre périmètre).
