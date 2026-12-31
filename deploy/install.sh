#!/usr/bin/env bash
# Installe Ossie-studio sur une machine qui a Docker, ou le met à jour. Fait partie du kit
# d'installation (README, « Kit d'installation ») : il travaille dans le dossier du kit et
# n'écrit nulle part ailleurs.
#
#   sudo ./install.sh
#
# Relancé, il garde le fichier .env (secrets et réponses déjà données), fige la version des
# images sur celle du kit, puis redémarre l'application. C'est aussi la mise à jour : on
# décompresse une archive plus récente au même endroit, puis on relance ce script.
#
# Sans terminal (cloud-init, automate), les réponses se donnent par l'environnement. Une
# variable donnée ainsi remplace la valeur déjà enregistrée dans .env :
#   PUBLIC_BASE_URL  adresse à laquelle les personnes ouvrent Ossie (https://…) ; vide permis
#   OSSIE_PORT       port de la machine où Ossie répond (8080 par défaut)
#   DATABASE_URL     base externe ; vide ou absente pour une nouvelle installation : base intégrée
#   OSSIE_VERSION    version des images, si elle doit différer de celle du kit
#   OSSIE_REGISTRY, POSTGRES_REGISTRY, LITELLM_REGISTRY
#                    registre interne où prendre les images (registre.example.org/ossie) ;
#                    vides ou absentes : les registres publics
set -euo pipefail

case "${1:-}" in
  -h|--help) sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
  "") ;;
  *) echo "Option inconnue : $1 (voir --help)" >&2; exit 2 ;;
esac

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${KIT_DIR}/.env"
# Version minimale de Compose : `!reset` (compose.base-externe.yaml) date de la 2.24.
COMPOSE_MIN="2.24"
WAIT_TIMEOUT="${OSSIE_WAIT_TIMEOUT:-300}"
# Les images publiées pèsent environ 1,7 Go une fois décompressées.
DISK_MIN_GB=5

step() { printf '\n== %s\n' "$*"; }
info() { printf '%s\n' "$*"; }
warn() { printf 'Attention : %s\n' "$*" >&2; }
die() { printf '\nErreur : %s\n' "$*" >&2; exit 1; }

cd "${KIT_DIR}"
[ -f compose.yaml ] && [ -f compose.base-externe.yaml ] \
  || die "compose.yaml ou compose.base-externe.yaml absent de ${KIT_DIR} : lancer le script depuis le kit décompressé."

# --- Le fichier .env ---------------------------------------------------------------------
# Les valeurs sont écrites entre apostrophes : Compose les lit alors telles quelles, sans
# remplacer un `$` (un mot de passe dans DATABASE_URL peut en contenir).

# Valeur d'une clé du .env (la dernière si elle est répétée), sans ses guillemets.
env_get() {
  [ -f "${ENV_FILE}" ] || return 0
  awk -v k="$1" 'BEGIN { q = sprintf("%c", 39) }
    index($0, k "=") == 1 { v = substr($0, length(k) + 2) }
    END {
      n = length(v); f = substr(v, 1, 1); l = substr(v, n, 1)
      if (n >= 2 && f == l && (f == q || f == "\"")) v = substr(v, 2, n - 2)
      printf "%s", v
    }' "${ENV_FILE}"
}

# Vrai si la clé figure dans le .env, même vide.
env_has() {
  [ -f "${ENV_FILE}" ] && grep -q "^$1=" "${ENV_FILE}"
}

# Écrit KEY='valeur' : remplace la ligne existante, ou l'ajoute à la fin.
env_set() {
  local key="$1" value="$2" tmp
  case "${value}" in
    *"'"*) die "${key} : une valeur ne peut pas contenir d'apostrophe (')." ;;
    *$'\n'*) die "${key} : une valeur tient sur une seule ligne." ;;
  esac
  tmp="$(mktemp "${ENV_FILE}.XXXXXX")"
  K="${key}" V="${value}" awk '
    BEGIN { k = ENVIRON["K"]; q = sprintf("%c", 39); line = k "=" q ENVIRON["V"] q }
    index($0, k "=") == 1 { if (!done) print line; done = 1; next }
    { print }
    END { if (!done) print line }' "${ENV_FILE}" > "${tmp}"
  chmod 600 "${tmp}"
  mv "${tmp}" "${ENV_FILE}"
}

random_hex() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex "$1"
  else
    od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'
  fi
}

# Crée un secret s'il n'existe pas encore ; ne le remplace jamais.
ensure_secret() {
  if [ -n "$(env_get "$1")" ]; then
    info "  $1 : déjà là, gardé"
  else
    env_set "$1" "$(random_hex "$2")"
    info "  $1 : créé"
  fi
}

# --- Les questions -----------------------------------------------------------------------
INTERACTIVE=0
if [ -t 0 ] && [ -t 1 ]; then INTERACTIVE=1; fi

# Pose une question ; sans terminal, rend la valeur par défaut. La question part sur la
# sortie d'erreur : seule la réponse sort sur la sortie standard.
ask() {
  local prompt="$1" default="$2" answer=""
  if [ "${INTERACTIVE}" -eq 0 ]; then printf '%s' "${default}"; return; fi
  read -r -p "${prompt} [${default:-vide}] : " answer || true
  printf '%s' "${answer:-${default}}"
}

ask_hidden() {
  local prompt="$1" answer=""
  if [ "${INTERACTIVE}" -eq 0 ]; then return; fi
  read -r -s -p "${prompt} (saisie masquée) : " answer || true
  printf '\n' >&2
  printf '%s' "${answer}"
}

# Valeur d'un réglage : l'environnement d'abord, puis le .env, puis la question.
setting() {
  local key="$1" prompt="$2" default="$3"
  if [ -n "${!key+x}" ]; then printf '%s' "${!key}"; return; fi
  if env_has "${key}"; then env_get "${key}"; return; fi
  ask "${prompt}" "${default}"
}

version_ge() {
  [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n 1)" = "$2" ]
}

# --- 1. Prérequis --------------------------------------------------------------------------
step "Prérequis"
command -v docker >/dev/null 2>&1 \
  || die "Docker n'est pas installé. Installer Docker Engine et son greffon Compose : https://docs.docker.com/engine/install/"
docker info >/dev/null 2>&1 \
  || die "Docker ne répond pas : le service est-il démarré ? Sinon, relancer avec sudo (ou depuis un compte du groupe docker)."
compose_version="$(docker compose version --short 2>/dev/null)" \
  || die "Le greffon Docker Compose manque (commande « docker compose »). Paquet docker-compose-plugin."
compose_version="${compose_version#v}"
version_ge "${compose_version}" "${COMPOSE_MIN}" \
  || die "Docker Compose ${compose_version} est trop ancien : ${COMPOSE_MIN} au moins."
info "Docker Compose ${compose_version}"

arch="$(uname -m)"
case "${arch}" in
  x86_64|amd64) ;;
  *) die "Machine ${arch} : les images d'Ossie ne sont publiées que pour x86_64 (amd64)." ;;
esac

docker_root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
if [ -n "${docker_root}" ] && [ -d "${docker_root}" ]; then
  free_gb=$(( $(df -Pk "${docker_root}" | awk 'NR == 2 { print $4 }') / 1024 / 1024 ))
  if [ "${free_gb}" -lt "${DISK_MIN_GB}" ]; then
    warn "${free_gb} Go libres pour Docker (${docker_root}) : ${DISK_MIN_GB} Go au moins sont conseillés."
  fi
fi

# --- 2. Secrets ----------------------------------------------------------------------------
FIRST_INSTALL=0
if [ ! -f "${ENV_FILE}" ]; then
  FIRST_INSTALL=1
  (umask 077 && printf '%s\n' \
    "# Réglages d'Ossie-studio, écrits par install.sh. Contient des secrets : ne jamais le" \
    "# partager ni le versionner, et le sauvegarder (sans SECRETS_MASTER_KEY, les secrets" \
    "# enregistrés dans Ossie ne se relisent plus). Liste commentée : stack.env.example." \
    > "${ENV_FILE}")
fi
chmod 600 "${ENV_FILE}"

step "Secrets (fichier ${ENV_FILE})"
# POSTGRES_PASSWORD et OSSIE_DB_PASSWORD ne servent qu'à la base intégrée ; ils sont créés
# dans tous les cas, prêts si une instance sur base externe revient un jour à la base intégrée.
ensure_secret POSTGRES_PASSWORD 24
# Le compte de l'application dans la base intégrée, sans droit de superutilisateur.
ensure_secret OSSIE_DB_PASSWORD 24
ensure_secret SESSION_SECRET 32
ensure_secret SECRETS_MASTER_KEY 32

# --- 3. Réglages ---------------------------------------------------------------------------
step "Réglages"

port="$(setting OSSIE_PORT "Port de cette machine où Ossie répondra" 8080)"
[[ "${port}" =~ ^([0-9.]+:)?[0-9]{1,5}$ ]] \
  || die "OSSIE_PORT « ${port} » : un numéro de port (8080), ou adresse:port (127.0.0.1:8080)."
env_set OSSIE_PORT "${port}"

public_url="$(setting PUBLIC_BASE_URL "Adresse à laquelle les personnes ouvriront Ossie, ex. https://ossie.example.org (vide : pas encore connue)" "")"
public_url="${public_url%/}"
case "${public_url}" in
  ""|http://?*|https://?*) ;;
  *) die "PUBLIC_BASE_URL « ${public_url} » : une adresse qui commence par https:// (ou http://)." ;;
esac
env_set PUBLIC_BASE_URL "${public_url}"

# Le cookie de session n'est renvoyé qu'en HTTPS s'il est « Secure » : il suit l'adresse.
case "${public_url}" in
  https://*) env_set SESSION_COOKIE_SECURE true ;;
  http://*) env_set SESSION_COOKIE_SECURE false ;;
  *) [ -n "$(env_get SESSION_COOKIE_SECURE)" ] || env_set SESSION_COOKIE_SECURE false ;;
esac
# L'adresse réelle d'un visiteur : en https, un relais de la machine est devant le frontend
# (deux relais de confiance) ; sinon le frontend seul. Une valeur déjà posée est gardée.
if [ -z "$(env_get TRUSTED_PROXY_HOPS)" ]; then
  case "${public_url}" in
    https://*) env_set TRUSTED_PROXY_HOPS 2 ;;
    *) env_set TRUSTED_PROXY_HOPS 1 ;;
  esac
fi

# La base. Une installation déjà faite garde la sienne, sauf DATABASE_URL donnée.
previous_files="$(env_get COMPOSE_FILE)"
if [ -n "${DATABASE_URL+x}" ]; then
  db_url="${DATABASE_URL}"
elif [ -n "$(env_get DATABASE_URL)" ]; then
  db_url="$(env_get DATABASE_URL)"
elif [ -n "${previous_files}" ]; then
  db_url=""
else
  choice="$(ask "Base de données : 1 = intégrée (un conteneur PostgreSQL sur cette machine), 2 = externe (un serveur PostgreSQL déjà en place)" 1)"
  case "${choice}" in
    1) db_url="" ;;
    2) db_url="$(ask_hidden "Adresse de la base, postgresql://utilisateur:motdepasse@serveur:5432/base?sslmode=require")"
       [ -n "${db_url}" ] || die "adresse de la base externe vide." ;;
    *) die "réponse attendue : 1 ou 2." ;;
  esac
fi

if [ -n "${db_url}" ]; then
  case "${db_url}" in
    postgresql://*|postgres://*) ;;
    *) die "DATABASE_URL doit commencer par postgresql:// (adresse PostgreSQL complète)." ;;
  esac
  case "${db_url}" in
    *sslmode=*) ;;
    *) warn "DATABASE_URL sans « sslmode=require » : la connexion n'exige pas le chiffrement. Un serveur managé l'impose en général." ;;
  esac
  env_set DATABASE_URL "${db_url}"
  files="compose.yaml:compose.base-externe.yaml"
  info "  Base : externe"
else
  if env_has DATABASE_URL; then env_set DATABASE_URL ""; fi
  files="compose.yaml"
  info "  Base : intégrée (conteneur db, volume dbdata)"
fi

case "${previous_files}" in
  "") ;;
  *compose.base-externe.yaml*)
    [ -n "${db_url}" ] || warn "passage de la base externe à la base intégrée : les données ne sont pas recopiées." ;;
  *)
    [ -z "${db_url}" ] || warn "passage de la base intégrée à une base externe : les données ne sont pas recopiées (le volume dbdata est gardé)." ;;
esac

# Réglages propres à cette machine (proxy, certificat d'entreprise…) : compose.override.yaml,
# qu'une mise à jour ne touche pas.
if [ -f compose.override.yaml ]; then
  files="${files}:compose.override.yaml"
  info "  compose.override.yaml : pris en compte"
fi
env_set COMPOSE_FILE "${files}"

# Nom de projet fixe : les volumes gardent leur nom quel que soit le dossier du kit.
[ -n "$(env_get COMPOSE_PROJECT_NAME)" ] || env_set COMPOSE_PROJECT_NAME ossie-studio

# La version des images : celle du kit (fichier VERSION).
if [ -n "${OSSIE_VERSION:-}" ]; then
  version="${OSSIE_VERSION}"
elif [ -f VERSION ]; then
  version="$(tr -d ' \n' < VERSION)"
elif [ -n "$(env_get OSSIE_VERSION)" ]; then
  version="$(env_get OSSIE_VERSION)"
else
  version="latest"
  warn "pas de fichier VERSION (script lancé hors d'un kit) : images « latest »."
fi
env_set OSSIE_VERSION "${version}"
info "  Version des images : ${version}"

# Où prendre les images : les registres publics, sauf adresse donnée. Pas de question : le
# cas est rare. Chaque variable est retirée de l'environnement une fois écrite dans le .env,
# qui fait foi : Compose lirait sinon la valeur d'origine, avec son « / » final.
for key in OSSIE_REGISTRY POSTGRES_REGISTRY LITELLM_REGISTRY; do
  [ -n "${!key+x}" ] || continue
  registry="${!key}"
  registry="${registry%/}"
  case "${registry}" in
    *://*) die "${key} « ${registry} » : une adresse sans https://, par exemple registre.example.org/ossie." ;;
  esac
  env_set "${key}" "${registry}"
  unset "${key}"
done
ossie_registry="$(env_get OSSIE_REGISTRY)"
postgres_registry="$(env_get POSTGRES_REGISTRY)"
[ -z "${ossie_registry}" ] || info "  Images d'Ossie : ${ossie_registry}"

# --- 4. Démarrage --------------------------------------------------------------------------
# Compose fait passer l'environnement avant le .env : un COMPOSE_FILE ou un
# COMPOSE_PROJECT_NAME hérité de la session remplacerait ceux qu'on vient d'écrire.
unset COMPOSE_FILE COMPOSE_PROJECT_NAME

step "Vérification de la configuration"
docker compose config -q

step "Téléchargement des images"
docker compose pull \
  || die "téléchargement impossible (message ci-dessus). Les images d'Ossie viennent de ${ossie_registry:-ghcr.io}, celle de la base intégrée (postgres) de ${postgres_registry:-Docker Hub (registry-1.docker.io)} : vérifier que la machine les joint, qu'elle y est connectée s'ils demandent un compte (docker login), et que la version « ${version} » existe."

step "Démarrage (jusqu'à ${WAIT_TIMEOUT} s)"
# --force-recreate : les secrets arrivent dans les conteneurs en fichiers, écrits quand
# Compose les crée. Changer la valeur d'un secret dans le .env ne change pas la
# configuration des services, et Compose garderait sinon les conteneurs avec l'ancienne.
if ! docker compose up -d --force-recreate --wait --wait-timeout "${WAIT_TIMEOUT}"; then
  docker compose ps >&2 || true
  printf '\n--- Dernières lignes du journal du backend ---\n' >&2
  docker compose logs --tail 40 backend >&2 || true
  die "l'application n'a pas démarré correctement. Journal complet : docker compose logs backend"
fi

# Vérification de bout en bout : par l'interface, qui relaie /api au backend.
case "${port}" in
  *:*) health_url="http://${port}/api/health" ;;
  *) health_url="http://127.0.0.1:${port}/api/health" ;;
esac
if command -v curl >/dev/null 2>&1; then
  curl -fsS --max-time 10 -o /dev/null "${health_url}" \
    || warn "${health_url} ne répond pas, alors que les conteneurs sont sains."
fi

step "Ossie-studio ${version} est démarré"
if [ -n "${public_url}" ]; then
  info "Adresse : ${public_url}"
else
  info "Adresse : http://<cette machine>:${port##*:} (PUBLIC_BASE_URL à renseigner pour la connexion OIDC)"
fi
info "Dossier : ${KIT_DIR}"
info ""
if [ "${FIRST_INSTALL}" -eq 1 ]; then
  info "Première ouverture : créer tout de suite le compte administrateur. Tant qu'il"
  info "n'existe pas, quiconque atteint l'adresse peut le créer."
  info ""
fi
info "Sauvegarder le fichier .env : il contient les secrets, dont SECRETS_MASTER_KEY."
info "Commandes utiles, dans ce dossier : docker compose ps | docker compose logs -f backend"
info "Mettre à jour : décompresser l'archive plus récente au même endroit, puis relancer ./install.sh"
