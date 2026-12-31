# Installer Ossie-studio (images publiées)

`compose.yaml` installe l'application à partir des images publiées par la CI. Rien ne se
construit sur la machine, et rien ne dépend d'un chemin du disque : les données vivent
dans des volumes nommés. C'est ce qui permet de l'utiliser comme stack Komodo, y compris
quand l'agent Komodo (Periphery) tourne lui-même dans un conteneur.

| Service | Image | Joignable |
|---|---|---|
| `frontend` | `ghcr.io/gaelgael5/ossie-studio-frontend` | port `OSSIE_PORT` de la machine (8080 par défaut) |
| `backend` | `ghcr.io/gaelgael5/ossie-studio-backend` | depuis la stack seulement |
| `db` | `postgres:16` | depuis la stack seulement |
| `db-roles` | `postgres:16` | service ponctuel : prépare le compte de l'application, puis s'arrête |

Facultatifs : `litellm` et `litellm-db`, la passerelle LiteLLM, qui ne démarrent que si on
l'active ([Passerelle LiteLLM](#passerelle-litellm-facultative)). Le service `db` peut
être remplacé par un serveur PostgreSQL déjà en place ([Base externe](#base-externe-facultative)).

Deux façons d'installer : le [kit d'installation](#kit-dinstallation) sur une machine qui a
Docker, ou une [stack Komodo](#stack-komodo).

Le frontend sert l'interface et relaie `/api`, `/auth` et `/mcp` au backend : c'est la
seule porte d'entrée. Il répond en HTTP ; le HTTPS se fait devant lui, par le relais de
la machine (reverse proxy).

## Variables

La liste commentée est dans [`stack.env.example`](stack.env.example). Cinq sont
obligatoires, la stack refuse de démarrer sans elles :

| Variable | Valeur |
|---|---|
| `POSTGRES_PASSWORD` | `openssl rand -hex 24` — le superutilisateur de la base |
| `OSSIE_DB_PASSWORD` | `openssl rand -hex 24`, une autre valeur — le compte de l'application ([Compte de la base](#compte-de-la-base)) |
| `SESSION_SECRET` | `openssl rand -hex 32` |
| `SECRETS_MASTER_KEY` | `openssl rand -hex 32` — à conserver : sans elle, les secrets enregistrés dans l'application ne se relisent plus |
| `SESSION_COOKIE_SECURE` | `true` si l'application est ouverte en HTTPS, `false` en HTTP simple |

Facultatives : `PUBLIC_BASE_URL` (l'adresse à laquelle les personnes ouvrent
l'application ; nécessaire à la connexion OIDC et aux liens des mails d'inscription et de
mot de passe oublié, sauf si un administrateur la règle dans Réglages › Paramètres),
`OSSIE_PORT`, `OSSIE_VERSION`, `OSSIE_DB_USER` (`ossie_app` par défaut ; le nom du
compte de l'application, différent de `POSTGRES_USER`),
(`latest` par défaut ; `sha-<commit>` ou `1.2.3` pour figer une version),
`TRUSTED_PROXY_HOPS` (le nombre de relais de confiance devant le backend : `1` si les
personnes ouvrent directement le frontend, `2` si le relais HTTPS de la machine est devant
lui ; sert à lire l'adresse réelle d'un visiteur pour limiter les demandes d'inscription et
de mot de passe oublié. Trop petit, l'adresse peut être forgée ; trop grand, tous les
visiteurs partagent la même limite).

La passerelle LiteLLM a ses propres variables, obligatoires seulement quand on l'active :
voir [Activer la passerelle](#activer-la-passerelle).

### Images d'un registre interne

Par défaut, les images viennent des registres publics. Quand la machine ne peut pas les
joindre, ou que les images sont construites en interne (`CONTRIBUTING.md` du dépôt,
« Copier le code vers Azure Repos »), trois variables disent où les prendre :

| Variable | Images | Sans elle |
|---|---|---|
| `OSSIE_REGISTRY` | `ossie-studio-backend`, `ossie-studio-frontend` | `ghcr.io/gaelgael5` |
| `POSTGRES_REGISTRY` | `postgres:16` (inutile avec une base externe et sans LiteLLM) | Docker Hub |
| `LITELLM_REGISTRY` | `litellm` (seulement avec la passerelle LiteLLM) | `ghcr.io/berriai` |

La valeur est l'adresse du registre et son dossier, sans `https://` ni `/` final :
`OSSIE_REGISTRY=registre.example.org/ossie` donne
`registre.example.org/ossie/ossie-studio-backend:<OSSIE_VERSION>`. Les trois peuvent avoir
la même valeur.

- **La version ne change pas d'endroit** : `OSSIE_VERSION` pour Ossie, `compose.yaml` pour
  les deux autres. LiteLLM est figé avec son empreinte : le recopier avec un outil qui la
  garde (`az acr import`, `docker buildx imagetools create`), pas par `docker pull` puis
  `docker push`. Une image différente est refusée au téléchargement.
- **Registre avec un compte** : `docker login registre.example.org` sur la machine, ou un
  compte de registre déclaré dans Komodo.

### Comment les secrets arrivent dans les conteneurs

Les quatre secrets, et ceux de la passerelle, ne sont jamais des variables d'environnement
des conteneurs : chacun y arrive en fichier, dans `/run/secrets` (les `secrets` de
`compose.yaml`), lu par le service qui en a besoin. La configuration résolue (`docker
compose config`, que Komodo écrit dans le journal de chaque déploiement à l'étape
« Compose Config ») et `docker inspect` ne montrent donc que leur nom, jamais leur valeur.

Une variable absente arrête le déploiement et la nomme : `environment variable
"SESSION_SECRET" required by secret "…" is not set`.

**Changer la valeur d'un secret** : redéployer en recréant les conteneurs. Compose écrit
le fichier d'un secret quand il crée le conteneur, et la valeur d'un secret ne compte pas
parmi ce qui le fait recréer : sans recréation, les conteneurs gardent l'ancienne valeur.
Pour `OSSIE_DB_PASSWORD`, le backend perdrait alors la base à son redémarrage suivant,
puisque `db-roles` aura donné la nouvelle au compte.

| Installation | Comment |
|---|---|
| `docker compose` | `docker compose up -d --force-recreate` |
| Kit d'installation | le relancer : il recrée les conteneurs à chaque lancement |
| Komodo, avec le réglage « Force Recreate » (versions récentes) | le cocher, déployer, le décocher |
| Komodo, sans ce réglage | cocher « Destroy Before Deploy », déployer, le décocher |

« Destroy Before Deploy » arrête et supprime les conteneurs (`docker compose down`) avant
de les recréer : l'application est coupée le temps du redémarrage. Les volumes de la stack
sont nommés et restent, donc les données aussi. Laissé coché, il le ferait à chaque
déploiement.

Ces fichiers ne sont lus que par les images publiées depuis ce changement. Avec
`OSSIE_VERSION` figée sur une image plus ancienne, prendre le `compose.yaml` de la même
version (celui de son kit d'installation).

## Kit d'installation

Chaque release publie une archive `ossie-studio-<version>.tar.gz`, avec son empreinte
`.sha256`. Elle contient ce dossier, prêt à installer, la version des images figée dedans
(fichier `VERSION`). Un push sur `main` produit la même archive, en artefact du workflow
« Images Docker » (`ossie-studio-sha-<commit>`).

Ce qu'il faut sur la machine :

- Linux x86_64 : les images ne sont publiées que pour cette architecture ;
- Docker, avec Compose 2.24 ou plus récent ;
- 5 Go libres ;
- l'accès sortant à `ghcr.io` et `pkg-containers.githubusercontent.com` (les images
  d'Ossie), et à `registry-1.docker.io` pour la base intégrée (image `postgres:16`), ou à
  un [registre interne](#images-dun-registre-interne).

```bash
sha256sum -c ossie-studio-1.2.3.tar.gz.sha256
sudo tar -xzf ossie-studio-1.2.3.tar.gz -C /opt
sudo /opt/ossie-studio/install.sh
```

Le script travaille dans le dossier du kit et n'écrit nulle part ailleurs. Il :

1. vérifie Docker, Compose, l'architecture et la place libre ;
2. crée le fichier `.env` (lisible par root seulement) et y tire au hasard les trois
   secrets ;
3. demande le port, l'adresse publique, puis la base : intégrée ou externe ;
4. télécharge les images, démarre, et attend que `/api/health` réponde.

`sudo` n'est pas nécessaire si l'on est membre du groupe `docker`. Le fichier `.env`
contient `SECRETS_MASTER_KEY` : il se sauvegarde avec les volumes ([Sauvegarder](#sauvegarder)).

**Sans terminal** (cloud-init, automate), les réponses se donnent par l'environnement :
`PUBLIC_BASE_URL`, `OSSIE_PORT`, `DATABASE_URL`, `OSSIE_VERSION`, `OSSIE_REGISTRY` (détail :
`./install.sh --help`). Par exemple :

```bash
sudo env PUBLIC_BASE_URL=https://ossie.example.org /opt/ossie-studio/install.sh
```

**Relancé**, le script garde `.env` : les secrets ne changent pas, et aucune question déjà
répondue n'est reposée. C'est aussi la **mise à jour** : décompresser l'archive plus récente
au même endroit (elle remplace les fichiers du kit, pas `.env`), puis relancer
`install.sh`. Le backend applique les migrations à son démarrage.

Ensuite, depuis le dossier du kit, `docker compose` s'emploie sans option (`ps`, `logs`,
`down`) : `.env` lui donne les fichiers et le nom du projet.

**Réglages propres à la machine** (proxy d'entreprise, autorité de certification
interne…) : les écrire dans un `compose.override.yaml` à côté de `compose.yaml`. Le script
le prend en compte, et une mise à jour ne le touche pas. Par exemple :

```yaml
services:
  backend:
    environment:
      HTTPS_PROXY: http://proxy.example.org:3128
      NO_PROXY: localhost,127.0.0.1,db,backend,frontend,litellm
```

Toutes les sorties d'Ossie ne suivent pas ce proxy : les appels aux modèles le suivent,
mais pas les serveurs MCP ajoutés, les contrats lus par adresse, ni les imports d'API, qui
refusent aussi les adresses privées. Le téléchargement des images, lui, passe par le
réglage proxy du démon Docker.

## Stack Komodo

Créer une stack et renseigner :

| Champ | Valeur |
|---|---|
| Server | le serveur Komodo de la machine |
| Source | dépôt Git : `gaelgael5/ossie-studio`, branche `main` (dépôt public : aucun compte) |
| Run Directory | `deploy` |
| File Paths | `compose.yaml` |
| Environment | les variables ci-dessus |
| Ignore Services | `db-roles` |

`db-roles` s'arrête une fois son travail fait (état « exited », [Compte de la
base](#compte-de-la-base)). Sans « Ignore Services », Komodo compte cet arrêt comme une
panne et affiche la stack « Unhealthy », alors que l'application tourne.

Puis déployer. Les quatre secrets gagnent à être des variables secrètes de Komodo,
appelées par `[[NOM]]` : écrite telle quelle dans le champ Environment, leur valeur se lit
dans la stack par quiconque peut l'ouvrir. Le journal de déploiement, lui, ne la montre
dans aucun des deux cas ([Comment les secrets arrivent dans les
conteneurs](#comment-les-secrets-arrivent-dans-les-conteneurs)). La même stack, en
définition TOML (synchronisation de ressources) :

```toml
[[stack]]
name = "ossie-studio"

[stack.config]
server = "<serveur Komodo>"
repo = "gaelgael5/ossie-studio"
branch = "main"
run_directory = "deploy"
file_paths = ["compose.yaml"]
ignore_services = ["db-roles"]
poll_for_updates = true
environment = """
POSTGRES_PASSWORD = [[OSSIE_POSTGRES_PASSWORD]]
OSSIE_DB_PASSWORD = [[OSSIE_DB_PASSWORD]]
SESSION_SECRET = [[OSSIE_SESSION_SECRET]]
SECRETS_MASTER_KEY = [[OSSIE_SECRETS_MASTER_KEY]]
SESSION_COOKIE_SECURE = true
PUBLIC_BASE_URL = https://ossie.exemple.org
"""
```

Si les paquets GHCR ne sont pas publics, le serveur doit pouvoir les lire : déclarer un
compte `ghcr.io` dans Komodo (jeton GitHub avec le droit `read:packages`).

## Première ouverture

Tant qu'aucun compte n'existe, l'application ouvre l'écran de création du compte
administrateur — à quiconque atteint l'adresse. Le créer aussitôt après le premier
déploiement ; l'écran disparaît ensuite.

## Mettre à jour

Un push sur `main` publie de nouvelles images `latest`. Le workflow « Images Docker »
redéploie alors la stack tout seul, une fois les deux images publiées, s'il connaît son
webhook :

1. Dans Komodo, stack › Config › Webhooks : saisir un **Webhook Secret** (une valeur
   longue et aléatoire, par exemple `openssl rand -hex 32`) et copier la **Webhook URL -
   Deploy**.
2. Dans GitHub, Settings › Secrets and variables › Actions :
   - onglet *Variables* : `KOMODO_DEPLOY_WEBHOOK_URL` = l'URL copiée ;
   - onglet *Secrets* : `KOMODO_WEBHOOK_SECRET` = le même secret.

Ne pas déclarer ce webhook dans les réglages du dépôt GitHub : il partirait au push, avant
que les images existent, et Komodo redéploierait l'ancienne `latest`. Sans la variable ni
le secret, le workflow ne redéploie rien ; dans Komodo, tirer alors les images puis
redéployer à la main (`poll_for_updates` prévient qu'une image plus récente existe).

Le backend applique les migrations de la base à son démarrage, et n'est déclaré
sain (`/api/health`) que si le schéma est à jour et les volumes inscriptibles.

## Compte de la base

L'application ne se connecte pas avec le superutilisateur de la base (`POSTGRES_USER`,
`ossie` par défaut). À chaque déploiement, le service ponctuel `db-roles` :

1. crée le compte `OSSIE_DB_USER` (`ossie_app` par défaut) s'il n'existe pas, et lui donne
   le mot de passe `OSSIE_DB_PASSWORD` ;
2. lui retire tout droit particulier (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
   NOBYPASSRLS`) ;
3. lui donne la base, et la propriété des schémas, tables, vues, séquences, fonctions et
   types déjà créés.

Puis il s'arrête (état « exited », code 0) ; le backend ne démarre qu'après lui. Le
rejouer ne change rien. Le compte est propriétaire de la base : il crée et met à jour le
schéma (migrations), mais ne peut ni lire les autres bases du serveur, ni créer de compte,
ni exécuter de programme sur la machine. `POSTGRES_PASSWORD` ne sert plus qu'à
`db-roles` et à l'administration (`pg_dump`, restauration).

**Instance déjà installée** : ajouter `OSSIE_DB_PASSWORD` aux variables de la stack
(Komodo : une nouvelle variable secrète, `openssl rand -hex 24`), et `db-roles` à son
réglage « Ignore Services » ([Stack Komodo](#stack-komodo)), puis redéployer. Le kit
d'installation ajoute tout seul `OSSIE_DB_PASSWORD` au `.env` quand on le relance. Au
redéploiement, `db-roles` transfère les objets existants au nouveau compte ; les données ne
bougent pas.

Avec une [base externe](#base-externe-facultative), `db-roles` ne démarre pas : le compte
de `DATABASE_URL` est celui que fournit le serveur, et il n'a pas à être superutilisateur.

### Changer un mot de passe de la base

- **Celui du compte de l'application** (`OSSIE_DB_PASSWORD`) : changer la variable, puis
  redéployer en recréant les conteneurs ([Changer la valeur d'un
  secret](#comment-les-secrets-arrivent-dans-les-conteneurs)). `db-roles` donne le nouveau
  mot de passe au compte, et le backend le lit.
- **Celui du superutilisateur** (`POSTGRES_PASSWORD`) : changer la variable ne suffit pas,
  la base ne le lit qu'à la création de son volume. Le changer d'abord dans la base, en
  saisissant le nouveau à l'invite (il ne passe ni par la ligne de commande ni par un
  journal) :

  ```bash
  docker compose exec db psql -U ossie -d ossie_studio -c '\password ossie'
  ```

  (dans Komodo : le terminal du conteneur `db`, sans `docker compose exec db`). Puis mettre
  la même valeur dans `POSTGRES_PASSWORD`, et redéployer en recréant les conteneurs.

## Sauvegarder

| Volume | Contenu | À sauvegarder |
|---|---|---|
| `dbdata` | la base : identité, droits, configuration | oui |
| `work` | copies de travail des espaces Git | oui : les commits non publiés n'existent que là |
| `sources` | code descendu des sources | non : tout se re-descend |
| `worktrees` | espaces temporaires | non : vidé à chaque démarrage |
| `snapshots` | clichés des diagrammes exposés sur un site tiers, et leur index | oui : un cliché perdu ne se reconstruit pas, son lien rend 404 |
| `litellm-dbdata` | la base de la passerelle LiteLLM, si elle est activée | oui ([voir plus bas](#sauvegarder-la-passerelle)) |

Avec `SECRETS_MASTER_KEY`, sans laquelle la sauvegarde de la base ne suffit pas.

Avec une [base externe](#base-externe-facultative), le volume `dbdata` n'existe pas : la
sauvegarde de la base relève de son serveur.

### Depuis l'écran

**Réglages › Sauvegarde** (capacité « Sauvegarder et restaurer l'instance ») télécharge une
archive zip : la base, les volumes `work` et `snapshots`. Ni `sources` (il se re-descend),
ni `worktrees`, ni `SECRETS_MASTER_KEY` : la clé se garde à part.

L'archive est signée avec `SECRETS_MASTER_KEY` : elle se restaure telle qu'elle a été
téléchargée. Modifiée après coup, ou faite par une version d'Ossie qui ne signait pas encore
ses sauvegardes, elle est refusée.

### Passer sur une nouvelle machine

1. Installer Ossie sur la nouvelle machine ([kit d'installation](#kit-dinstallation)) avec
   **la même `SECRETS_MASTER_KEY`** que l'ancienne : la reporter dans `.env` avant le
   premier démarrage. Une archive faite avec une autre clé est refusée (ses secrets ne se
   déchiffreraient pas).
2. Ouvrir l'instance, créer le compte administrateur demandé à la première ouverture.
3. **Réglages › Sauvegarde › Restaurer une sauvegarde** : envoyer l'archive. Elle est
   contrôlée d'abord (clé maîtresse, signature, intégrité, version) ; l'écran montre ce qu'elle
   contient. Rien ne change avant d'avoir tapé `RESTAURER`.
4. La restauration remplace toute l'instance et ferme toutes les sessions. L'instance ne
   répond à personne pendant ce temps, puis repart d'elle-même : pas de redémarrage du
   conteneur à faire. Se reconnecter avec un compte de l'ancienne instance.
5. Revoir ce que l'écran signale :
   - **l'adresse publique** (Réglages › Inscription), restaurée telle qu'elle était : la
     corriger si la machine a une autre adresse (`PUBLIC_BASE_URL` aussi) ;
   - **les connexions d'entreprise (OIDC)** : déclarer chez le fournisseur l'adresse de
     retour de la nouvelle machine ;
   - **les sources** : relancer leurs collectes, leur code n'est pas dans l'archive.

L'archive signée d'une version plus ancienne d'Ossie est acceptée : la base est mise à jour
après la restauration. Celle d'une version plus récente est refusée : mettre d'abord
l'instance à jour.

Place sur le disque : le volume `work` doit pouvoir tenir l'archive envoyée et son contenu
décompressé, en plus de son contenu actuel (l'écran le vérifie). Avec une base externe, la
place de la base n'est pas vérifiée.

Si l'instance s'arrête au milieu d'une restauration, son prochain démarrage la termine
(la base avait déjà été remplacée) ou l'oublie (rien n'avait changé).

## Sans Komodo

Le plus simple est le [kit d'installation](#kit-dinstallation). À la main, depuis ce
dossier :

```bash
cp stack.env.example .env   # puis renseigner les valeurs
docker compose up -d
docker compose ps           # backend « healthy » : l'application répond sur OSSIE_PORT
```

## Base externe (facultative)

Par défaut, la base vit dans la stack : service `db`, volume `dbdata`. Elle peut être
remplacée par un serveur PostgreSQL déjà en place, par exemple un service managé d'un
fournisseur de cloud. Il faut une base vide et un utilisateur qui peut y créer des
tables : le backend crée et met à jour son schéma à son démarrage. Aucune extension n'est
requise ; la base intégrée est en version 16.

L'adresse de la base se donne dans `DATABASE_URL` :

```
postgresql://utilisateur:motdepasse@serveur:5432/base?sslmode=require
```

`sslmode=require` impose le chiffrement de la connexion ; un service managé l'exige en
général. Dans le mot de passe, les caractères `@ : / ? # % '` s'écrivent encodés (`%40`,
`%3A`, `%2F`, `%3F`, `%23`, `%25`, `%27`).

Le fichier `compose.base-externe.yaml`, ajouté à `compose.yaml`, retire le service `db` et
donne `DATABASE_URL` au backend, en fichier comme les autres secrets. `compose.yaml` ne
change pas : les installations existantes gardent leur base intégrée.

| Installation | Comment |
|---|---|
| Kit | répondre `2` à la question de la base, ou donner `DATABASE_URL` à `install.sh` |
| Komodo | File Paths : `compose.yaml` puis `compose.base-externe.yaml` ; `DATABASE_URL` dans Environment, en variable secrète |
| À la main | dans `.env` : `COMPOSE_FILE=compose.yaml:compose.base-externe.yaml` et `DATABASE_URL=…` |

Dans la définition TOML de la stack : `file_paths = ["compose.yaml",
"compose.base-externe.yaml"]`.

`POSTGRES_PASSWORD` et `OSSIE_DB_PASSWORD` ne servent pas avec une base externe et ne sont
pas exigés (le kit en tire quand même, prêts pour un retour à la base intégrée).

Changer de base ne recopie pas les données. Pour passer de la base intégrée à une base
externe : `pg_dump` de l'ancienne, restauration dans la nouvelle, puis changement de mode.
Le volume `dbdata` est gardé.

## Passerelle LiteLLM (facultative)

LiteLLM est une passerelle vers les plateformes de modèles : Amazon Bedrock, Google
Vertex AI, Azure AI Foundry et d'autres. Les accès à ces plateformes se règlent dans la
console de LiteLLM, jamais dans Ossie : Ossie ne connaît que l'adresse de la passerelle et
une clé. Une installation qui n'en a pas besoin ne l'active pas, et rien ne change pour
elle.

| Service | Image | Joignable |
|---|---|---|
| `litellm` | `ghcr.io/berriai/litellm`, version figée | par le backend d'Ossie à `http://litellm:4000` ; console et API sur le port `LITELLM_PORT` de la machine (`127.0.0.1:4000` par défaut : la machine seule) |
| `litellm-db` | `postgres:16` | par `litellm` seulement |

La base de la passerelle est sur un réseau à part, où il n'y a qu'elle et LiteLLM : le
backend d'Ossie ne la joint pas, et LiteLLM ne joint ni la base ni le frontend d'Ossie.

La console (`/ui`) et l'API de la passerelle sont servies par le même serveur : publier la
console publie aussi l'API. Chaque requête à l'API exige une clé. Par défaut, le port
n'est ouvert qu'à la machine (`127.0.0.1:4000`) : on atteint la console par un tunnel SSH
(`ssh -L 4000:127.0.0.1:4000 machine`) ou par le relais HTTPS de la machine (nécessaire de
toute façon pour le SSO). Pour l'ouvrir au réseau, par exemple chez un hébergeur du nuage
dont le pare-feu filtre les adresses : `LITELLM_PORT=4000` (ou `0.0.0.0:4000`).

Le backend d'Ossie n'est pas concerné : il joint la passerelle par le réseau interne de la
stack, à `http://litellm:4000`, quel que soit `LITELLM_PORT`.

### Activer la passerelle

Ajouter aux variables de la stack :

| Variable | Valeur |
|---|---|
| `COMPOSE_PROFILES` | `litellm` : c'est ce qui active la passerelle |
| `LITELLM_MASTER_KEY` | `echo "sk-$(openssl rand -hex 32)"` — la clé d'administration de la passerelle (API et console) |
| `LITELLM_SALT_KEY` | `echo "sk-$(openssl rand -hex 32)"`, une autre valeur — chiffre les identifiants des plateformes rangés dans sa base. **Ne jamais la changer après le premier démarrage** : les identifiants déjà enregistrés deviendraient illisibles |
| `LITELLM_POSTGRES_PASSWORD` | `openssl rand -hex 24` |

Facultative : `LITELLM_PORT` (`127.0.0.1:4000` par défaut ; `4000` pour ouvrir la console
au réseau).

Ces trois secrets ne sont obligatoires que si la passerelle démarre ; s'il en manque un,
la stack refuse de démarrer et le nomme. Comme ceux d'Ossie, ils arrivent dans les
conteneurs en fichiers, jamais en variables d'environnement ([Comment les secrets arrivent
dans les conteneurs](#comment-les-secrets-arrivent-dans-les-conteneurs)).

Dans Komodo, ajouter au champ Environment de la stack (les secrets en variables secrètes,
comme ceux d'Ossie) :

```
COMPOSE_PROFILES = litellm
LITELLM_MASTER_KEY = [[OSSIE_LITELLM_MASTER_KEY]]
LITELLM_SALT_KEY = [[OSSIE_LITELLM_SALT_KEY]]
LITELLM_POSTGRES_PASSWORD = [[OSSIE_LITELLM_POSTGRES_PASSWORD]]
```

Komodo écrit ce champ dans le fichier `.env` de la stack et le passe par `--env-file` aux
commandes `docker compose config`, `pull` et `up` : `COMPOSE_PROFILES` y est lu comme dans
un `.env` ordinaire. Le champ Extra Args ne convient pas : Komodo le place après `up -d`, où
`--profile` n'est pas accepté.

Sans Komodo, les mêmes variables dans le `.env` (section « Passerelle LiteLLM » de
`stack.env.example`), puis :

```bash
docker compose up -d
docker compose ps           # litellm « healthy » : la console répond sur LITELLM_PORT
```

Au premier démarrage, LiteLLM crée ses tables. Il n'est déclaré sain
(`/health/readiness`) que s'il répond et joint sa base.

Pour arrêter la passerelle plus tard, retirer la ligne `COMPOSE_PROFILES` ne suffit pas :
les conteneurs déjà lancés continuent. Dans Komodo, Destroy puis Deploy ; sans Komodo,
`docker compose rm -sf litellm litellm-db` avant de retirer la ligne. Le volume
`litellm-dbdata` reste.

### Première connexion à la console

Ouvrir `http://127.0.0.1:4000/ui` depuis la machine (ou par le tunnel SSH), ou
`http://<machine>:<LITELLM_PORT>/ui` si le port est ouvert au réseau. Identifiant `admin`, mot de passe : la valeur
de `LITELLM_MASTER_KEY`.

Cet identifiant est partagé : tous ceux qui le connaissent sont administrateurs, sous le
même nom, et rien ne dit qui a fait quoi. Il sert à démarrer ; ensuite, brancher le SSO.

### Brancher la console sur le fournisseur d'identité (SSO OIDC)

1. Chez le fournisseur d'identité, créer un client OIDC (application web) avec l'adresse
   de retour `https://<adresse de la console>/sso/callback`. La console doit être
   joignable en HTTPS, par le relais de la machine.
2. Dans la console : Admin Settings › SSO Settings › Configure SSO. SSO Provider :
   « Generic SSO » (ou « Okta / Auth0 SSO », « Microsoft SSO », « Google SSO »).
   Renseigner Generic Client ID, Generic Client Secret, Authorization Endpoint, Token
   Endpoint et Userinfo Endpoint (ils figurent dans le document de découverte du
   fournisseur, `/.well-known/openid-configuration`), Scopes `openid profile email`, et
   Proxy Base URL : l'adresse publique de la console, sans `/ui`. Ces réglages sont rangés
   dans la base, chiffrés avec `LITELLM_SALT_KEY` : aucune variable à ajouter.
3. Vérifier que chaque administrateur se connecte par le SSO.

Le SSO de LiteLLM est gratuit jusqu'à 5 utilisateurs ; au-delà, il faut une licence
payante de LiteLLM. Sans SSO, tout le monde partage l'identifiant `admin`, sans trace de
qui fait quoi. Une fois chaque administrateur entré par le SSO, LiteLLM permet de couper
cet identifiant partagé (réglage `disable_env_credential_login`, voir sa documentation) ;
l'API garde la clé maîtresse.

### Déclarer un modèle

Dans la console : Model Management › Add Model. Choisir la plateforme (Provider),
l'identifiant du modèle chez elle, et le nom sous lequel la passerelle le présente (Public
Model Name) : c'est ce nom qu'Ossie verra. Les modèles sont rangés dans la base de la
passerelle (`STORE_MODEL_IN_DB`) : aucun fichier à modifier, et ils restent après un
redémarrage.

Les identifiants de la plateforme, au choix :

- saisis dans la console, dans le formulaire, ou une fois pour toutes dans l'onglet LLM
  Credentials puis choisis dans Existing Credentials. Ils sont rangés dans la base,
  chiffrés avec `LITELLM_SALT_KEY` ;
- lus dans une variable de la stack : écrire dans le champ `os.environ/NOM_DE_LA_VARIABLE`.
  La stack transmet à LiteLLM, quand elles sont renseignées, `AWS_ACCESS_KEY_ID`,
  `AWS_SECRET_ACCESS_KEY`, `VERTEXAI_CREDENTIALS` et `AZURE_AI_API_KEY`. Ce sont des
  secrets : variables secrètes de Komodo. Facultatives, elles restent des variables
  d'environnement : leur valeur apparaît dans la configuration résolue, donc dans le
  journal de déploiement, sauf en variables secrètes, que Komodo y masque. La saisie dans
  la console les en garde.

Jamais dans un fichier versionné.

| Plateforme | Modèle (exemple) | Autres champs |
|---|---|---|
| Amazon Bedrock | `bedrock/eu.anthropic.claude-sonnet-5` | région AWS (ex. `eu-west-3`) ; clé d'accès et secret, ou `os.environ/AWS_ACCESS_KEY_ID` et `os.environ/AWS_SECRET_ACCESS_KEY` |
| Google Vertex AI | `vertex_ai/gemini-…` | Vertex Project, Vertex Location (ex. `europe-west1`) ; Vertex Credentials : le JSON du compte de service, téléversé dans la console, ou `os.environ/VERTEXAI_CREDENTIALS` (la variable contient le JSON sur une ligne : `jq -c . compte.json`) |
| Azure AI Foundry (Claude) | `azure_ai/claude-…` (le nom du déploiement) | API Base `https://<ressource>.services.ai.azure.com/anthropic` ; la clé, ou `os.environ/AZURE_AI_API_KEY` |

Sur Bedrock, le préfixe de l'identifiant fixe où la requête est traitée : `eu.` la garde
dans les régions européennes d'AWS, `global.` peut l'envoyer dans n'importe quelle région.
Les identifiants exacts, et les préfixes proposés pour chaque modèle, sont sur sa fiche
dans la console AWS.

### Créer la clé d'Ossie

Dans la console : Virtual Keys › Create New Key.

- Un nom : `ossie`.
- Models : seulement les modèles qu'Ossie doit proposer. La passerelle ne présente alors
  que ceux-là sur `/v1/models`, et refuse les autres.
- Default Customer Budget : le budget par personne (section suivante).

La clé (`sk-…`) ne s'affiche qu'une fois : la copier dans les connexions d'Ossie. Ne jamais
donner la clé maîtresse à Ossie. Pour vérifier, depuis le conteneur du backend (remplacer
`CLE_OSSIE`) :

```bash
docker compose exec backend python -c "import urllib.request as u; print(u.urlopen(u.Request('http://litellm:4000/v1/models', headers={'Authorization': 'Bearer CLE_OSSIE'})).read().decode())"
```

### Plafonner la dépense par personne

Ossie enverra, avec chaque requête, l'en-tête `x-litellm-customer-id` portant
l'identifiant de la personne. LiteLLM en fait un « customer » et compte la dépense de
chacun à part.

1. Access Control › Budgets › Create Budget : un Budget ID (ex. `par-personne`), un
   plafond (Max Budget, en dollars) et sa période (Reset period, ex. 30 jours).
2. Sur la clé d'Ossie : Default Customer Budget = `par-personne`. Chaque personne qui n'a
   pas de budget à elle reçoit celui-ci dès sa première requête, et sa dépense est
   comptée séparément.
3. Pour une personne qui doit avoir un autre plafond : lui donner son propre budget, par
   l'API de LiteLLM (`/customer/new` ou `/customer/update` avec `budget_id`, clé
   maîtresse). Son budget passe avant celui de la clé.

Plafond atteint : LiteLLM refuse les requêtes de cette personne jusqu'à la fin de la
période.

### Brancher Ossie (Réglages › Compagnons)

Dans Réglages › Compagnons, section « Connexions de modèles », créer deux connexions vers
la passerelle, une par protocole (une connexion ne parle qu'un protocole) :

| | Modèles Claude | Gemini, GPT… |
|---|---|---|
| Libellé | ex. « LiteLLM – Claude » | ex. « LiteLLM – Gemini, GPT » |
| Protocole | Anthropic | OpenAI et compatibles |
| Adresse | `http://litellm:4000` | `http://litellm:4000/v1` |
| Clé commune | la clé d'Ossie | la même |
| Modèles autorisés | cochés après « Tester » : les modèles Claude déclarés dans la passerelle | les autres |
| En-tête d'identité | `x-litellm-customer-id` | `x-litellm-customer-id` |

`http://litellm:4000` est l'adresse de la passerelle à l'intérieur de la stack, pas le
port publié. Côté Anthropic, l'adresse s'écrit sans « /v1 » (Ossie l'ajoute) ; côté
OpenAI, avec.

### Sauvegarder la passerelle

Le volume `litellm-dbdata` contient les modèles, les clés, les budgets, les identifiants
chiffrés et les dépenses. À sauvegarder avec `LITELLM_SALT_KEY`, sans laquelle les
identifiants de la sauvegarde ne se relisent plus, et `LITELLM_MASTER_KEY`. Une copie à
chaud :

```bash
docker compose exec -T litellm-db pg_dump -U litellm litellm > litellm-$(date +%F).sql
```

### Monter de version

La version est figée dans `compose.yaml`, avec son empreinte
(`ghcr.io/berriai/litellm:v<version>@sha256:<empreinte>`). LiteLLM a été compromis deux fois
en 2026, avec vol d'identifiants : `1.82.7` et `1.82.8` sur PyPI le 24 mars, puis `1.107.0`
le 21 octobre, sur PyPI et en images Docker publiées sous `v1.107.0`, `latest`,
`main-latest` et `main-stable`. D'où : jamais `latest` ni `main-…`, et une montée de
version se lit avant de se faire.

1. Lire les notes de chaque version entre l'actuelle et la cible :
   <https://github.com/BerriAI/litellm/releases>. Seulement une version publiée, pas une
   `-rc`, `-dev` ou `-nightly`.
2. Lire les avis de sécurité : <https://github.com/BerriAI/litellm/security/advisories>.
   La version cible doit figurer parmi les versions corrigées (Patched versions) de chaque
   avis qui la concerne ; si un avis la touche sans correction, attendre.
3. Relever l'empreinte : `docker buildx imagetools inspect ghcr.io/berriai/litellm:v<version>`
   (ligne `Digest`).
4. Vérifier la signature de l'image :

   ```bash
   cosign verify \
     --certificate-identity https://github.com/BerriAI/project-releaser/.github/workflows/release.yml@refs/heads/main \
     --certificate-oidc-issuer https://token.actions.githubusercontent.com \
     ghcr.io/berriai/litellm@sha256:<empreinte>
   ```

5. Sauvegarder la base de la passerelle : LiteLLM applique ses migrations à son démarrage.
6. Changer la ligne `image:` du service `litellm` (version et empreinte), par une pull
   request comme tout changement du dépôt, puis redéployer la stack.

`LITELLM_SALT_KEY` ne change pas à la montée de version.
