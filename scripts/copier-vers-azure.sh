#!/usr/bin/env bash
# Copie la branche `main` de GitHub vers la branche `main` d'un dépôt Azure Repos, pour une
# installation qui doit construire les images depuis un code hébergé sur Azure.
#
#   scripts/copier-vers-azure.sh [--remplacer]
#
# À régler une fois, dans le clone d'où le script est lancé (le dépôt Azure doit être créé
# vide, sans README) :
#   git remote add azure https://dev.azure.com/<organisation>/<projet>/_git/<dépôt>
#
# Connexion à Azure : celle de git (Git Credential Manager, clé SSH). Sur une machine sans
# écran, mettre un jeton d'accès personnel (droit « Code : lecture et écriture ») dans la
# variable AZURE_DEVOPS_EXT_PAT, le nom que lit déjà la CLI Azure DevOps.
#
# Ce qui est copié : les fichiers de `main` tels qu'ils sont sur GitHub, jamais ceux du poste
# (ni modifications en cours, ni commits non poussés). Chaque copie est un seul commit sur
# Azure : l'historique de GitHub n'est pas envoyé. Le message garde le commit d'origine
# (`Source-Commit: <sha>`).
#
# GitHub reste la source : si la branche d'Azure porte un commit que ce script n'a pas créé,
# il s'arrête au lieu de l'effacer. `--remplacer` pose quand même la copie par-dessus ; le
# commit fait sur Azure reste dans l'historique d'Azure. Jamais de push forcé.
set -euo pipefail

die() { echo "ERREUR : $*" >&2; exit 1; }

replace=false
case "${1:-}" in
  "") ;;
  --remplacer) replace=true ;;
  *) echo "Usage : $0 [--remplacer]" >&2; exit 2 ;;
esac

cd "$(dirname "${BASH_SOURCE[0]}")/.."

git remote get-url azure >/dev/null 2>&1 || die "le dépôt Azure n'est pas déclaré. Une fois pour toutes :
  git remote add azure https://dev.azure.com/<organisation>/<projet>/_git/<dépôt>"

# git, avec le jeton Azure s'il est donné. Le jeton passe par l'environnement, jamais en
# argument (lisible par `ps`), et seulement aux commandes qui parlent à Azure.
azure_git() {
  if [[ -z "${AZURE_DEVOPS_EXT_PAT:-}" ]]; then
    git "$@"
    return
  fi
  local basic index="${GIT_CONFIG_COUNT:-0}"
  basic="$(printf ':%s' "${AZURE_DEVOPS_EXT_PAT}" | base64 | tr -d '\n')"
  (
    export GIT_CONFIG_COUNT="$((index + 1))"
    export "GIT_CONFIG_KEY_${index}=http.extraHeader"
    export "GIT_CONFIG_VALUE_${index}=Authorization: Basic ${basic}"
    git "$@"
  )
}

echo "Lecture de main sur GitHub…"
git fetch --quiet --no-tags origin "+refs/heads/main:refs/remotes/origin/main" \
  || die "lecture de GitHub impossible (message ci-dessus)."
source_commit="$(git rev-parse refs/remotes/origin/main)"

echo "Lecture de main sur Azure…"
# Code 2 : Azure a répondu, mais la branche n'existe pas encore (première copie).
status=0
azure_git ls-remote --exit-code azure refs/heads/main >/dev/null || status=$?
azure_head=""
case "${status}" in
  0)
    azure_git fetch --quiet --no-tags azure "+refs/heads/main:refs/remotes/azure/main" \
      || die "lecture d'Azure impossible (message ci-dessus)."
    azure_head="$(git rev-parse refs/remotes/azure/main)"
    ;;
  2) ;;
  *) die "Azure ne répond pas ou refuse la connexion (message ci-dessus)." ;;
esac

if [[ -n "${azure_head}" ]]; then
  copied="$(git log -1 --format='%(trailers:key=Source-Commit,valueonly)' "${azure_head}")"
  if [[ "${copied}" == "${source_commit}" ]]; then
    echo "Déjà à jour : Azure a le commit ${source_commit:0:7} de GitHub."
    exit 0
  fi
  if [[ -z "${copied}" && "${replace}" == false ]]; then
    die "la branche main d'Azure porte un commit qui ne vient pas de ce script :
  $(git log -1 --format='%h %an, %as : %s' "${azure_head}")
Le reporter d'abord sur GitHub s'il faut le garder, puis relancer avec --remplacer."
  fi
fi

commit="$(git commit-tree "${source_commit}^{tree}" ${azure_head:+-p "${azure_head}"} \
  -m "Copie de main du $(git log -1 --format=%cs "${source_commit}") (${source_commit:0:7})" \
  -m "Source-Commit: ${source_commit}")"

azure_git push --quiet azure "${commit}:refs/heads/main" \
  || die "Azure a refusé la copie (message ci-dessus). Si la branche main est protégée, le compte a besoin du droit « Contourner les stratégies lors du push »."

echo "Copié : main de GitHub (${source_commit:0:7}) → main d'Azure (${commit:0:7})."
