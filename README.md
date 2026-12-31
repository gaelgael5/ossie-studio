# ossie-studio

Construction d'une couche sémantique (Apache Ossie) à partir de sources
extraites (Snowflake, dépôts Git) : collecte brute, curation des assets,
relations, ontologie.

Le backlog du projet vit dans docflow, workspace `ossie-studio`.

## Pile

- **Backend** : Python 3.12+, FastAPI, asyncpg (SQL brut, requêtes
  paramétrées), pydantic v2 (`extra="forbid"`), structlog, géré avec uv sous
  `backend/`. Migrations en **fichiers SQL numérotés immuables** joués par un
  runner maison (table de suivi, empreintes). Pas d'ORM.
- **Frontend** : React + Vite, TypeScript strict, TanStack Query, i18n
  (fr/en), Vitest, sous `frontend/`. Identité visuelle et règles d'écriture
  d'une page : Identité visuelle — « Cartographe » (docflow ossie-studio,
  Documentation).
- **Données** : le travail vit dans le Git de l'espace, la base ne garde que
  l'identité, les droits, la configuration et ce qui se recalcule :
  Règle — le travail vit dans Git, l'application est jetable (docflow ossie-studio,
  Documentation).
- **Livraison** : `docker compose` (PostgreSQL, backend, frontend) et
  `dev-deploy.sh` idempotent en dev/test ; les images publiées et la stack
  d'installation [deploy/](deploy/README.md) ailleurs.

## Deux volumes mappés

| Volume | Contenu | Si perdu |
|---|---|---|
| **travail** (`WORK_VOLUME_PATH`) | copies de travail des espaces Git, versionnées | seuls les commits non publiés sont perdus |
| **sources** (`SOURCES_VOLUME_PATH`) | code descendu des sources, jamais versionné | rien de définitif : tout se re-descend |
| **espaces temporaires** (`WORKTREES_VOLUME_PATH`) | `git worktree` d'une publication ou d'une pull request, le temps de l'opération | rien : vidé au démarrage |
| **clichés** (`SNAPSHOTS_VOLUME_PATH`) | images des diagrammes exposés sur un site tiers et leur index (facultatif : sinon `.cliches` du volume de travail) | les liens des clichés perdus rendent 404 ; rien ne les reconstruit |

Les deux chemins sont obligatoires : sans eux, le backend refuse de démarrer.
Ils vivent hors de l'image et de la couche conteneur.

## Déploiement (dev/test)

Première fois sur la machine : `git clone -b dev https://github.com/gaelgael5/ossie-studio.git`.
Ensuite, toujours et uniquement :

```bash
./dev-deploy.sh            # branche dev
./dev-deploy.sh --reset-db # SUPPRIME la base puis redéploie (confirmation)
./dev-deploy.sh --foreground  # sans filet anti-raccrochage ni journal (CI)
PORTAL_TOKEN=<login>:<code> ./dev-deploy.sh --exposer-seulement
                              # déclare le frontend à l'annuaire du portail
```

La déclaration à l'annuaire (`scripts/declarer-exposition.sh`, copie du script
de référence du portail) s'authentifie par un code TOTP de 30 s (outil MCP
`totp_code`) : on déploie d'abord, puis on déclare avec un code frais.

Le script est idempotent et se relance sans danger après un échec partiel :
mise à jour du dépôt puis ré-exécution dans sa version fraîche, secrets
manquants générés dans `.env` (jamais ceux déjà présents), construction des
images, arrêt avec retrait des orphelins, choix de ports libres (sondés après
l'arrêt, persistés dans `.env`), attente d'un backend stable, puis
`GET /api/health` — qui n'est vert que si le schéma est à la dernière
migration et les volumes inscriptibles — et relais `/api` du frontend. Purge
disque (cache de build, images détaggées) au plus une fois par semaine.
Journal de chaque passage : `logs/dev-deploy-*.log` ; le déploiement va au
bout même si la session SSH tombe.

### Mesures de lecture sur une machine de test

Chaque lecture du backend émet un événement `read_timing` (durée totale et durée
de chaque étape). `scripts/read_timing_report.py` (Python, bibliothèque standard)
les résume par écran ou primitive, depuis le poste de développement et en
lecture seule (`docker logs` du conteneur backend, par SSH). Depuis la bascule raw,
la lecture du raw des sources en base est l'étape `raw_db` (une campagne d'avant la
bascule n'en a pas : le raw s'y lisait dans Git) :

```bash
python3 scripts/read_timing_report.py --host <alias> --since 30m        # tableau
python3 scripts/read_timing_report.py --host <alias> --since 30m --json > avant.json
python3 scripts/read_timing_report.py --file avant.log                  # rejouer un journal
```

Déroulé d'une campagne (avant / après), format JSON et codes de sortie :
`python3 scripts/read_timing_report.py --help`. Le journal du conteneur disparaît
au déploiement suivant : recueillir la campagne avant de redéployer.

## Images publiées (CI)

Le workflow `.github/workflows/images.yml` construit les deux images (`backend`,
`frontend`) :

| Événement | Registre | Tags |
|---|---|---|
| push sur `main` | GHCR `ghcr.io/<propriétaire>/ossie-studio-<image>` | `latest`, `main`, `sha-<commit>` |
| release publiée, tag `v1.2.3` | Docker Hub `<namespace>/ossie-studio-<image>` | `1.2.3`, `1.2`, `latest` |
| release publiée, tag `v1.2.3` | GHCR | `1.2.3`, `1.2` |
| pull request vers `main` | aucun (construction seule) | — |

GHCR utilise le jeton du dépôt. Docker Hub demande les secrets `DOCKERHUB_USERNAME`
et `DOCKERHUB_TOKEN` (jeton d'accès Docker Hub en lecture/écriture), et en option la
variable `DOCKERHUB_NAMESPACE` (organisation ; par défaut l'utilisateur). Le tag de
release doit suivre la forme `vMAJEUR.MINEUR.CORRECTIF`.

## Copier le code vers Azure Repos

Quand une installation doit construire les images depuis un code hébergé sur Azure,
`scripts/copier-vers-azure.sh` copie la branche `main` de GitHub vers la branche `main`
d'un dépôt Azure Repos. Le développement reste sur GitHub.

```bash
# Une seule fois, vers un dépôt Azure créé vide (sans README) :
git remote add azure https://dev.azure.com/<organisation>/<projet>/_git/<dépôt>
# À chaque version à livrer :
scripts/copier-vers-azure.sh
```

- **Connexion** : celle de git sur le poste. Sur une machine sans écran, un jeton d'accès
  personnel Azure (droit « Code : lecture et écriture ») dans `AZURE_DEVOPS_EXT_PAT`.
- **Contenu** : les fichiers de `main`, sans l'historique de GitHub. Une copie est un
  commit sur Azure, dont le message donne le commit d'origine (`Source-Commit`).
- **Sens unique** : un commit fait directement sur la branche `main` d'Azure arrête la
  copie, pour ne pas l'effacer. Un fichier propre à Azure (`azure-pipelines.yml`…) se met
  sur GitHub, ou sur une autre branche ou un autre dépôt d'Azure.

Lancer la copie depuis Azure, par un bouton : le pipeline
`.azure-pipelines/copier-depuis-github.yml` lance ce même script, sans jeton à créer.

1. Faire la première copie depuis un poste (ci-dessus) : elle apporte le fichier du pipeline.
2. Azure DevOps › Pipelines › New pipeline › Azure Repos Git › le dépôt › Existing Azure
   Pipelines YAML file › `/.azure-pipelines/copier-depuis-github.yml` › Save.
3. Project settings › Repositories › le dépôt › Security : donner « Contribute » à
   l'identité « `<projet>` Build Service (`<organisation>`) ».
4. Ensuite, à chaque version à livrer : Run pipeline.

Construire les images après chaque copie : le pipeline
`.azure-pipelines/construire-images.yml` les envoie dans un registre interne, taguées
`sha-<commit>` (le commit de GitHub) et `latest`.

1. Project settings › Service connections › New service connection › Docker Registry ›
   Azure Container Registry : choisir le registre, et nommer la connexion `registre-ossie`.
   L'adresse du registre et son compte ne sont écrits que là.
2. Créer le pipeline comme le précédent, avec `/.azure-pipelines/construire-images.yml`, et
   le lancer une fois à la main : Azure demande d'autoriser l'accès à la connexion (Permit).
3. Ensuite il part tout seul à chaque copie.

Pour installer Ossie avec ces images : `OSSIE_REGISTRY=<registre>.azurecr.io/ossie` et
`OSSIE_VERSION=sha-<commit>` ([deploy/README.md](deploy/README.md#images-dun-registre-interne)).

La machine qui construit doit joindre Docker Hub, `ghcr.io`, PyPI, npm, les dépôts Debian et
GitHub (CLI Copilot), en direct ou par des miroirs internes.

## Installation (images publiées)

Hors dev/test, l'application s'installe à partir des images publiées, sans rien
construire sur la machine : `deploy/compose.yaml`, fait pour une stack Komodo et
utilisable avec `docker compose`. Variables, stack Komodo, première ouverture, mise à
jour et sauvegarde : [deploy/README.md](deploy/README.md).

## Développement local (sans Docker)

Prérequis : [uv](https://docs.astral.sh/uv/), Node 22, un PostgreSQL joignable.

```bash
cd backend && cp .env.example .env
# renseigner SESSION_SECRET et SECRETS_MASTER_KEY : openssl rand -hex 32
```

```bash
cd backend && uv run uvicorn ossie_studio.app:create_app --factory --reload
```

```bash
cd frontend && npm install && npm run dev
```

## Internationalisation (i18n)

L'interface s'affiche en **français** ou en **anglais** (i18next +
react-i18next, traductions embarquées). La langue se résout dans l'ordre :
choix mémorisé (localStorage) → langue du navigateur → anglais. Un sélecteur
de langue est présent sur la page, change la langue sans recharger. Les
dates suivent la langue courante (`Intl`).

Le **backend ne rédige aucun message affiché** : il renvoie des codes
d'erreur stables (`{"error": "<code>", "error_args": {...}}`) que l'interface
traduit. La liste des codes est partagée (`frontend/src/errorCodes.json`),
et des tests garantissent que chaque code a une traduction FR et EN.

Deux garde-fous CI : une chaîne visible écrite en dur dans un composant fait
échouer `eslint` (`i18next/no-literal-string`), et une clé présente dans une
langue mais absente de l'autre fait échouer les tests.

## Contrôle de santé

`GET /api/health` interroge réellement la base (et la version de schéma) et
les deux volumes : **200** quand tout répond et que les volumes sont
inscriptibles, **503** sinon, en nommant ce qui manque. Jamais de 200 de
complaisance.

## Architecture

Le backend est une **API JSON** (`/api/*`) sans rendu de pages ; toute
l'interface est une **SPA React** (sous `frontend/`) qui la consomme, plus
les redirections du flux OIDC (`/auth/oidc/*`). Le navigateur ne voit
qu'une origine : nginx (ou le proxy Vite en dev) relaie `/api` et `/auth`
vers le backend.

## Accès et administration

Le SPA route selon `GET /api/session` (`bootstrap_required`,
`authenticated`, `user`). Au premier démarrage sur une base vide, il mène à
l'écran de création du **premier administrateur**. Dès que ce compte existe,
cet écran n'est plus accessible. L'administrateur gère ensuite les
**secrets** (chiffrés AES-256-GCM), les **connecteurs OIDC** et les
**forges et connexions** (GitHub, Azure DevOps, GitLab) depuis l'interface.
Tous les écrans passent par i18n ; les erreurs viennent de l'API sous forme
de codes traduits côté interface.

### Profils et capacités

L'accès aux fonctions passe par des **profils**. Un profil est un **jeu de
capacités** (cases indépendantes, **jamais une échelle** : on peut publier sans
pouvoir modifier). Le **catalogue des capacités** est déclaré dans le code,
groupé par domaine (Secrets, Forges, OIDC, Espaces Git, Gouvernance, Sources,
Curation, Profils, Utilisateurs), chaque capacité avec un identifiant stable et
un libellé traduit. Chaque utilisateur a **un seul profil**. Le profil
**Administrateur** est livré d'office, a **toutes** les capacités (y compris
celles ajoutées plus tard), et ne se supprime ni ne se modifie ; le premier
administrateur le reçoit. Un profil est **marqué par défaut** (un seul à la
fois) : tout compte créé à la première connexion OIDC le reçoit. À
l'installation, c'est un profil **« Sans accès »** (aucune capacité, jamais
l'Administrateur) — un annuaire ouvert ne donne ainsi aucun droit d'office ;
l'administrateur choisit ensuite. Changer le profil par défaut ne touche pas
les comptes existants, et le profil marqué ne se supprime pas.

La page **Utilisateurs** (capacité « Utilisateurs : consulter ») liste les
comptes **déjà connus** (ceux qui se sont connectés, plus le premier
administrateur ; l'application n'interroge jamais l'annuaire de l'IdP). On
**cherche par nom ou email** (insensible à la casse et aux accents, via une clé
de recherche normalisée, sans extension Postgres), on **filtre par profil**
(lien depuis la page Profils), et on **assigne un profil** (capacité
« Utilisateurs : modifier ») — effectif dès la requête suivante de la personne.
Le nom d'affichage et la date de dernière connexion viennent des connexions
(nom capté des claims OIDC). **Anti-verrouillage** : retirer le profil
Administrateur au dernier administrateur actif, désactiver son compte ou le
supprimer est refusé. Chaque assignation est journalisée (auteur, utilisateur,
ancien et nouveau profil).

**Rôles OIDC → profil.** Chaque connecteur OIDC peut déclarer le **chemin du
claim** portant les rôles (`groups`, `realm_access.roles`) et une liste
**ordonnée** de correspondances *valeur de rôle → profil*. À chaque connexion,
la **première correspondance qui s'applique** choisit le profil (comparaison
**exacte** ; les rôles du jeton **choisissent** un profil, ils n'accordent jamais
une capacité). La lecture du claim est un point d'adaptation isolé qui accepte
deux formes — **tableau de chaînes** (Keycloak) et **objet à clés** (Zitadel) ;
toute autre forme ne donne aucun rôle (avertissement journalisé, jamais de
plantage). Un profil **fixé à la main** depuis la page Utilisateurs n'est plus
remplacé par les correspondances (la page permet de retirer la marque), et une
correspondance ne peut jamais retirer l'Administrateur au dernier administrateur
actif. Retirer la marque suit les mêmes refus que changer le profil : seul un
administrateur la retire à un administrateur, ou quand un profil que les rôles
peuvent donner dépasse les droits de la personne qui la retire. Supprimer un
profil visé par une correspondance est refusé.

**Le serveur fait foi** : chaque route vérifie la capacité qu'elle demande
(403 sinon), les droits **relus à chaque requête** (un changement de profil vaut
dès la requête suivante, sans reconnexion). L'écran masque ce qu'on ne peut pas
faire (nav et routes selon les capacités de la session), mais ce masquage n'est
jamais la protection. La page **Profils** (capacité « Profils : modifier »)
liste, crée, duplique, modifie et supprime les profils via une grille de cases
par domaine ; supprimer un profil assigné est refusé (avec le nombre
d'utilisateurs). Dans les autres écrans, « réservé à l'administrateur » se lit
désormais « réservé aux profils qui ont la capacité correspondante ».

### Forges et connexions

Une connexion à une forge Git (par jeton d'accès) est vérifiée **avant**
d'être enregistrée (appel réel à la forge) ; le jeton est stocké comme
secret chiffré (catégorie = forge), la connexion n'en garde que la
référence. Chaque forge est une **stratégie** derrière un même contrat
(`ForgeStrategy`) : vérifier l'identité, lister les dépôts lisibles (avec
pagination). Ajouter une forge ou un mode OAuth plus tard ne touche ni la
page ni les consommateurs.

### Espaces Git

Un **espace Git** rattache un dépôt (sous une connexion) où Ossie Studio
pourra écrire, pousser et taguer. La création **éprouve réellement les cinq
droits** par un essai git — lire/récupérer, créer une branche, pousser un
commit, poser un tag, supprimer la branche — avec une branche et un tag de
vérification `ossie-verify-<aléatoire>`, puis nettoie. Sur un dépôt vide,
`main` est posée (seul effet durable, annoncé). Un droit en échec nomme le
droit et sa cause ; un nettoyage raté affiche le nom exact à supprimer à la
main. Le jeton est remis à git par l'environnement (`GIT_ASKPASS`), jamais
dans l'URL, un argument ou un fichier. Supprimer une connexion utilisée par
un espace est refusé. La sonde est injectable, testée contre des dépôts bare
locaux ; l'épreuve contre les vraies forges (ou une Gitea jetable) est une
dépendance humaine (dépôts et jetons fournis hors conversation).

**Branches de travail** : chaque espace a un écran qui gère ses branches. La
**racine du dépôt reste en lecture seule** ; Ossie Studio n'écrit que dans
des branches `work/<slug>`. La **base** se tire de la racine (avec une
arborescence initiale `sources/` + description si absente) ; une **fille** se
tire de la tête de la base (pointeur, sans commit). Les copies de travail
sont persistantes, un répertoire par (espace, branche) sur le volume de
travail, réalignées sur la tête distante à chaque geste, avec un verrou par
répertoire. La **branche regardée est retenue par compte**.

**Commits et publication** : écrire dans une branche de travail produit un
**commit local** (auteur = le compte déclencheur, message préfixé `ossie: `) —
jamais de commit vide, sans pousser. La copie **ne se réaligne sur la forge que
s'il n'y a aucun commit en attente** : les commits non publiés ne sont jamais
écrasés. L'écran liste les **commits non publiés** de la branche regardée et
propose de les **publier** (push sans force). Si la branche a avancé sur la
forge entre-temps, la publication est **refusée (« la branche a changé »)** et
rien n'est perdu localement : on actualise puis on republie.

**Versions** : une version fige l'état **publié** d'une branche en un **tag
annoté `version/<n>`** posé sur sa tête (libellé, auteur, date ; aucun commit
ajouté). Les **numéros sont uniques pour tout le dépôt** ; chaque branche liste
et restaure les versions de **sa lignée**. L'action est **explicite**, jamais
automatique : refus s'il reste des commits non publiés (« publication
requise »), si rien n'a changé depuis la dernière version (« rien à figer »),
ou si le numéro a été pris entre-temps (**tag poussé sans force**, pose
atomique). Les tags `version/*` posés à la main sont lus s'ils respectent le
format, ignorés sinon ; le numéro suivant suit le plus grand du dépôt.
**Revenir** à une version crée un **nouveau commit** (« Retour à la version N »)
qui remet son arbre, à publier : l'historique et les versions suivantes
restent, rien n'est réécrit.

**Diagramme « réseau ferroviaire »** : une vue plan-de-métro de l'histoire du
dépôt — chaque branche est une **ligne** (couleur **et** forme, lisible en
daltonisme), les commits des **arrêts**, les versions des **gares** (numéro +
libellé), la création d'une branche un **aiguillage**, une fusion une
**jonction**. Le **placement des voies est calculé côté serveur** (module pur,
déterministe, testé sans navigateur) à partir des données git ; le navigateur
ne fait que dessiner un SVG. Seules les branches de travail de l'espace et la
racine sont tracées ; une branche supprimée sur la forge n'est plus une ligne,
mais ses commits restés accessibles demeurent visibles. Survol pour le détail,
clic sur une gare pour sélectionner la version, filtre « versions seulement »,
arrêts non publiés en pointillé, et chargement « plus ancien » (≈ 200 commits à
la fois). La liste des versions sert d'équivalent accessible (clavier, lecteur
d'écran).

## Gouvernance des données

Le principe est repris d'Entropy Data (tags, certifications, classifications).

### Tags — vocabulaire gouverné

La page **Gouvernance › Tags** tient un **vocabulaire de tags gérés** :
chaque tag a un **id** hiérarchique (séparateur `/`, les niveaux parents n'ont
pas besoin d'exister), une description, des liens nommés, des propriétés et une
**équipe propriétaire informative** (elle ne donne aucun droit). L'id est
**insensible à la casse**, normalisé en minuscules (`Gouvernance/PII` et
`gouvernance/pii` sont le même tag). Le vocabulaire **s'exporte et s'importe en
YAML**. Chaque création, modification et suppression est journalisée avec son
auteur. Les définitions vivent en base de l'installation.

**Pour l'instant**, seule la gestion du **vocabulaire** est livrée, réservée à
l'administrateur. La **pose des tags sur les assets** (écriture de `x-tags`,
vue « tags non gérés », usages, refus de suppression d'un tag utilisé) arrivera
avec les **assets** (epic « Curation »), qui n'existent pas encore ; de même,
les **capacités** fines (« Gouvernance : modifier ») remplaceront la garde
administrateur quand l'epic « Profils » sera là.

### Certifications — niveaux de qualité

La page **Gouvernance › Certifications** définit des **niveaux** (Or, Argent,
Bronze…). Chaque niveau a un **rang** (le plus bas en premier, Or = 1), une
description, des **critères** en Markdown, une **icône**, une option
**restreinte**, et un **tag** (ex. `certification/or`) qui le reliera aux
assets. Un bouton crée les **trois niveaux par défaut** (idempotent),
modifiables ensuite.

**Pour l'instant**, seule la **gestion des niveaux** est livrée (admin).
L'**assignation d'un niveau à un asset** (écriture du tag de certification dans
`x-tags`, remplacement du niveau précédent, badge, filtre, refus de suppression
d'un niveau assigné, détection d'incohérence) arrivera avec les **assets** ;
l'assignation d'un niveau **restreint** demandera la capacité « Gouvernance :
certifier » (epic « Profils »).

### Classifications — schémas de sensibilité

La page **Gouvernance › Classifications** gère des **schémas** de niveaux de
sensibilité. Un schéma a un **id dérivé de son nom et immuable** (clé dans les
assets), un préfixe de badge, l'option **multi-valeurs** (un ensemble de
valeurs, jamais principal) et peut être le **schéma principal** (un seul, garanti
par un index unique partiel). Un **niveau** porte un **nom canonique** (valeur
stable stockée dans les assets, unique, sans virgule), un **libellé d'affichage**
traduisible, un nom court (≤ 12), un rang (le plus élevé l'emporte à la
dérivation), des critères Markdown, une couleur et une icône. On crée un schéma
vide, **depuis un preset** (Classification, RGPD, RGPD art. 9 multi-valeurs,
TLP 2.0 — libellés résolus selon la langue à l'import) ou **par import YAML**, et
on **exporte** un schéma en YAML. Sur une **installation neuve**, le schéma
« Classification » existe déjà, principal, avec ses quatre niveaux.

**Pour l'instant**, seule la **gestion des schémas et niveaux** est livrée
(admin). La **pose des classifications sur les champs/assets** et la
**dérivation** (réécriture des assets au renommage d'un niveau, invalidation à
la suppression d'un niveau utilisé, compteurs d'usage) arriveront avec les
**assets** (epic « Curation »).

## Tests et qualité

```bash
cd backend && uv run pytest -v        # nécessite un PostgreSQL (base jetable par test)
cd backend && uv run ruff check src/ tests/ && uv run mypy
cd frontend && npm run typecheck && npm run lint && npm test
```

Les tests backend créent une base jetable par test ; régler
`OSSIE_TEST_ADMIN_DSN` pour pointer un PostgreSQL d'admin (défaut :
`postgresql://ossie:ossie@127.0.0.1:5432/postgres`).
