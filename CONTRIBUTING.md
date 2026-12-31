# Contribuer à Ossie Studio

Ce document est pour qui développe, teste ou livre Ossie Studio. Pour savoir ce que fait
l'application : [README.md](README.md). Pour s'en servir : le
[manuel utilisateur](https://github.com/gaelgael5/ossie-studio/wiki). Pour l'installer :
[deploy/README.md](deploy/README.md).

Le backlog du projet vit dans docflow, workspace `ossie-studio`.

**Règle du dépôt** : aucune donnée réelle d'un utilisateur ou d'un client, ni dans le code, ni
dans les tests, ni dans les messages de commit. Détail dans [CLAUDE.md](CLAUDE.md).

- Développer : [Pile](#pile) · [Architecture](#architecture) ·
  [Développement local](#développement-local-sans-docker) · [Tests et qualité](#tests-et-qualité) ·
  [Internationalisation](#internationalisation-i18n)
- Déployer en dev/test : [Déploiement](#déploiement-devtest) · [Volumes](#volumes) ·
  [Contrôle de santé](#contrôle-de-santé)
- Livrer : [Images publiées](#images-publiées-ci) ·
  [Copier le code vers Azure Repos](#copier-le-code-vers-azure-repos)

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

## Architecture

Le backend est une **API JSON** (`/api/*`) sans rendu de pages ; toute
l'interface est une **SPA React** (sous `frontend/`) qui la consomme, plus
les redirections du flux OIDC (`/auth/oidc/*`). Le navigateur ne voit
qu'une origine : nginx (ou le proxy Vite en dev) relaie `/api` et `/auth`
vers le backend.

**Le serveur fait foi** : chaque route vérifie le droit qu'elle demande, relu à chaque requête.
L'écran masque ce qu'on ne peut pas faire, mais ce masquage n'est jamais la protection.

La cartographie est dans `backend/src/ossie_studio/cartographie/` (format des fichiers, règles
ArchiMate, imports, exports) et `frontend/src/cartographie/` (écrans). Ses diagrammes sont
dessinés par des composants à part : `urban-archimate`, `urban-bpmn`, `urban-dmn` et
`urban-sequence`.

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

## Tests et qualité

```bash
cd backend && uv run pytest -v        # nécessite un PostgreSQL (base jetable par test)
cd backend && uv run ruff check src/ tests/ && uv run mypy
cd frontend && npm run typecheck && npm run lint && npm test
```

Les tests backend créent une base jetable par test ; régler
`OSSIE_TEST_ADMIN_DSN` pour pointer un PostgreSQL d'admin (défaut :
`postgresql://ossie:ossie@127.0.0.1:5432/postgres`).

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

## Volumes

| Volume | Contenu | Si perdu |
|---|---|---|
| **travail** (`WORK_VOLUME_PATH`) | copies de travail des espaces Git, versionnées | seuls les commits non publiés sont perdus |
| **sources** (`SOURCES_VOLUME_PATH`) | code descendu des sources, jamais versionné | rien de définitif : tout se re-descend |
| **espaces temporaires** (`WORKTREES_VOLUME_PATH`) | `git worktree` d'une publication ou d'une pull request, le temps de l'opération (facultatif) | rien : vidé au démarrage |
| **clichés** (`SNAPSHOTS_VOLUME_PATH`) | images des diagrammes exposés sur un site tiers et leur index (facultatif : sinon `.cliches` du volume de travail) | les liens des clichés perdus rendent 404 ; rien ne les reconstruit |

Les deux premiers sont obligatoires : sans eux, le backend refuse de démarrer.
Tous vivent hors de l'image et de la couche conteneur.

## Contrôle de santé

`GET /api/health` interroge réellement la base (et la version de schéma) et
les deux volumes : **200** quand tout répond et que les volumes sont
inscriptibles, **503** sinon, en nommant ce qui manque. Jamais de 200 de
complaisance.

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
