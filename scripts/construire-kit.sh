#!/usr/bin/env bash
# Construit le kit d'installation d'Ossie-studio (deploy/README.md, « Kit d'installation ») :
# une archive qui installe l'application sur une machine avec Docker, la version des images
# figée dedans. Lancé par la CI (workflow « Images Docker », job « Kit d'installation »),
# utilisable à la main.
#
#   scripts/construire-kit.sh <version> [dossier de sortie, dist/ par défaut]
#
# <version> : un tag publié des images (1.2.3, sha-<commit court>, latest).
# Produit ossie-studio-<version>.tar.gz et son empreinte .sha256. L'archive contient un seul
# dossier, `ossie-studio/` : décompressée au même endroit, une version plus récente remplace
# les fichiers du kit et garde le .env de l'installation.
set -euo pipefail

version="${1:-}"
out_dir="${2:-dist}"
[[ "${version}" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] \
  || { echo "Usage : $0 <version> [dossier de sortie]  (version : 1.2.3, sha-abc1234, latest)" >&2; exit 2; }

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
staging="$(mktemp -d)"
trap 'rm -rf "${staging}"' EXIT
kit="${staging}/ossie-studio"
mkdir -p "${kit}" "${out_dir}"

# Le contenu du kit : rien d'autre que ce qui sert à installer.
install -m 644 "${repo}/deploy/compose.yaml" "${kit}/compose.yaml"
install -m 644 "${repo}/deploy/compose.base-externe.yaml" "${kit}/compose.base-externe.yaml"
install -m 755 "${repo}/deploy/install.sh" "${kit}/install.sh"
install -m 644 "${repo}/deploy/stack.env.example" "${kit}/stack.env.example"
install -m 644 "${repo}/deploy/README.md" "${kit}/README.md"
install -m 644 "${repo}/LICENSE" "${kit}/LICENSE"
printf '%s\n' "${version}" > "${kit}/VERSION"
chmod 644 "${kit}/VERSION"

archive="ossie-studio-${version}.tar.gz"
# Archive reproductible : ordre, dates et propriétaires fixes.
tar --sort=name --mtime='2000-01-01 00:00:00Z' --owner=0 --group=0 --numeric-owner \
  -C "${staging}" -czf "${out_dir}/${archive}" ossie-studio
(cd "${out_dir}" && sha256sum "${archive}" > "${archive}.sha256")

echo "Kit construit : ${out_dir}/${archive}"
tar -tzvf "${out_dir}/${archive}"
