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

Le frontend sert l'interface et relaie `/api`, `/auth` et `/mcp` au backend : c'est la
seule porte d'entrée. Il répond en HTTP ; le HTTPS se fait devant lui, par le relais de
la machine (reverse proxy).

## Variables

La liste commentée est dans [`stack.env.example`](stack.env.example). Quatre sont
obligatoires, la stack refuse de démarrer sans elles :

| Variable | Valeur |
|---|---|
| `POSTGRES_PASSWORD` | `openssl rand -hex 24` |
| `SESSION_SECRET` | `openssl rand -hex 32` |
| `SECRETS_MASTER_KEY` | `openssl rand -hex 32` — à conserver : sans elle, les secrets enregistrés dans l'application ne se relisent plus |
| `SESSION_COOKIE_SECURE` | `true` si l'application est ouverte en HTTPS, `false` en HTTP simple |

Facultatives : `PUBLIC_BASE_URL` (l'adresse à laquelle les personnes ouvrent
l'application ; nécessaire à la connexion OIDC), `OSSIE_PORT`, `OSSIE_VERSION`
(`latest` par défaut ; `sha-<commit>` ou `1.2.3` pour figer une version).

## Stack Komodo

Créer une stack et renseigner :

| Champ | Valeur |
|---|---|
| Server | le serveur Komodo de la machine |
| Source | dépôt Git : `gaelgael5/ossie-studio`, branche `main` (dépôt public : aucun compte) |
| Run Directory | `deploy` |
| File Paths | `compose.yaml` |
| Environment | les variables ci-dessus |

Puis déployer. Les trois secrets gagnent à être des variables secrètes de Komodo,
appelées par `[[NOM]]` : leur valeur n'apparaît alors ni dans la stack ni dans les
journaux. La même stack, en définition TOML (synchronisation de
ressources) :

```toml
[[stack]]
name = "ossie-studio"

[stack.config]
server = "<serveur Komodo>"
repo = "gaelgael5/ossie-studio"
branch = "main"
run_directory = "deploy"
file_paths = ["compose.yaml"]
poll_for_updates = true
environment = """
POSTGRES_PASSWORD = [[OSSIE_POSTGRES_PASSWORD]]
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

Un push sur `main` publie de nouvelles images `latest`. Dans Komodo : tirer les images
puis redéployer la stack (`poll_for_updates` prévient qu'une image plus récente existe,
`auto_update` redéploie seul). Le backend applique les migrations de la base à son démarrage, et n'est déclaré
sain (`/api/health`) que si le schéma est à jour et les volumes inscriptibles.

## Sauvegarder

| Volume | Contenu | À sauvegarder |
|---|---|---|
| `dbdata` | la base : identité, droits, configuration | oui |
| `work` | copies de travail des espaces Git | oui : les commits non publiés n'existent que là |
| `sources` | code descendu des sources | non : tout se re-descend |
| `worktrees` | espaces temporaires | non : vidé à chaque démarrage |

Avec `SECRETS_MASTER_KEY`, sans laquelle la sauvegarde de la base ne suffit pas.

## Sans Komodo

```bash
cp stack.env.example .env   # puis renseigner les valeurs
docker compose up -d
docker compose ps           # backend « healthy » : l'application répond sur OSSIE_PORT
```
