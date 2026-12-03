#!/usr/bin/env sh
# Prépare la démonstration de l'étude 9b17aa42 (à lancer une fois) :
#  - installe le moteur officiel @plantuml/core, version fixée par package-lock.json,
#    dans node_modules/ de ce dossier (sans script d'installation) ;
#  - relie dans liens/ deux dépendances déjà présentes dans le dépôt : mermaid
#    (frontend/node_modules) et le composant d'urban-sequence embarqué par le paquet
#    Python du backend (backend/.venv). Lancer d'abord `uv sync` dans backend/ et
#    `npm ci` dans frontend/ si ce n'est pas fait.
# Ni node_modules/ ni liens/ ne sont versionnés.
set -eu
ici=$(cd "$(dirname "$0")" && pwd)
racine=$(cd "$ici/../../.." && pwd)
cd "$ici"

npm ci --ignore-scripts --no-audit --no-fund

mkdir -p liens
if [ ! -d "$racine/frontend/node_modules/mermaid/dist" ]; then
  echo "mermaid introuvable : lancer « npm ci » dans frontend/" >&2
  exit 1
fi
ln -sfn "$racine/frontend/node_modules/mermaid/dist" liens/mermaid

if [ ! -x "$racine/backend/.venv/bin/python" ]; then
  echo "backend/.venv introuvable : lancer « uv sync » dans backend/" >&2
  exit 1
fi
statique=$("$racine/backend/.venv/bin/python" -c 'import urban_sequence; print(urban_sequence.STATIC_DIR)')
ln -sfn "$statique" liens/urban-sequence

echo "Prêt. Vérifier et capturer : node capture.cjs   ·   Ouvrir à la main : node capture.cjs --servir"
