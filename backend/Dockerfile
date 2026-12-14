# Grammaire Apex (ticket d1b32028) : compilée seule, dans cette étape, plutôt que
# d'embarquer les 172 grammaires de `tree-sitter-language-pack` (184 Mo) pour une seule.
# Sa source est celle du poste de développement : la source publiée de ce paquet, à la
# version et à l'empreinte de uv.lock (`grammars/apex/README.md`). L'image `python`
# complète a déjà le compilateur C, qui ne sort pas de cette étape.
FROM python:3.12 AS grammaire-apex
COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv
WORKDIR /build
COPY uv.lock ./
COPY grammars/apex ./apex
RUN python apex/prepare.py uv.lock apex \
    && uv build --wheel --out-dir /wheels apex

FROM python:3.12-slim

# git est requis dans l'image du backend : il descend et versionne les sources
# et les espaces de travail (volumes mappés).
# Pango, HarfBuzz et les polices DejaVu : WeasyPrint met en pages le PDF d'une version de
# contrat (ticket docflow 93a2df79). libharfbuzz-subset0 allège les polices embarquées et
# rend le PDF d'une version figée identique d'un téléchargement à l'autre.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.11.32 /uv /usr/local/bin/uv

# Utilisateur non privilégié : le backend ne tourne jamais en root (il ne doit
# pas contourner un problème de droits sur un volume en passant root).
RUN useradd --create-home --uid 1000 app
# Les volumes de données existent dans l'image, à l'utilisateur `app` : un volume nommé
# neuf monté dessus en reprend le propriétaire. Sans eux, Docker crée le point de montage
# à root et le backend ne peut pas y écrire (stack d'installation, deploy/compose.yaml).
RUN mkdir -p /volumes/work /volumes/sources /volumes/worktrees /volumes/snapshots \
    && chown -R app:app /volumes
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev
# Grammaire Apex de l'étape « grammaire-apex » : hors de uv.lock, elle se pose après le
# dernier `uv sync`, qui l'enlèverait. Puis on la contrôle : une grammaire absente ou
# illisible fait échouer la construction, pas la première collecte.
COPY --from=grammaire-apex /wheels /tmp/grammaires
RUN uv pip install --python /app/.venv/bin/python --no-deps --no-index /tmp/grammaires/*.whl \
    && rm -rf /tmp/grammaires \
    && /app/.venv/bin/python -c "from ossie_studio.parsers.treesitter import grammar_module, parse; \
assert grammar_module('apex') == 'tree_sitter_apex', grammar_module('apex'); \
assert not parse('apex', b'public class A { public String b; }').root_node.has_error"
# Page « Licences » (ticket d66ecb98) : la licence de chaque paquet Python réellement
# installé, lue dans leurs métadonnées. Générée ici pour qu'une dépendance ajoutée
# apparaisse sans autre geste ; une licence introuvable est écrite dans le journal du
# build, sans le faire échouer.
RUN /app/.venv/bin/python -m ossie_studio.licences /app/licences.json

# Moteur du compagnon GitHub Copilot (epic « Compagnons ») : la CLI Copilot n'est pas
# dans le paquet Python, le SDK la télécharge (sommes SHA-256 vérifiées). Téléchargée
# ici, au build, pour l'architecture de l'image, et jamais à l'exécution : le premier
# message d'une personne n'attend pas 200 Mo, et un conteneur sans accès à GitHub
# Releases démarre quand même.
ENV COPILOT_CLI_EXTRACT_DIR=/opt/copilot-runtime \
    COPILOT_SKIP_CLI_DOWNLOAD=1
# Le SDK extrait la CLI en droits réservés à root : l'utilisateur `app` doit pouvoir
# la lire et l'exécuter (X : exécutable seulement ce qui l'était déjà).
RUN COPILOT_SKIP_CLI_DOWNLOAD=0 /app/.venv/bin/python -m copilot download-runtime \
    && chmod -R a+rX /opt/copilot-runtime

# Moteur du compagnon Claude (ticket 9ab86ed6) : le programme Claude Code arrive dans la
# roue du SDK `claude-agent-sdk`, installée par `uv sync` ci-dessus (~430 Mo sur disque).
# Binaire natif lié à la seule glibc : ni Node ni bibliothèque à ajouter. Contrairement à
# la CLI Copilot, rien à télécharger ni à extraire. Lancé ici une fois, en utilisateur
# `app` qui le lancera pour chaque session : un droit d'exécution manquant casse le build
# plutôt que le premier message d'une personne.
RUN runuser -u app -- /app/.venv/bin/python -c "import pathlib, subprocess, claude_agent_sdk as s; subprocess.run([str(pathlib.Path(s.__file__).parent / '_bundled' / 'claude'), '--version'], check=True)"

# Page « À propos » : d'où vient l'image (branche, commit, date de construction). En
# dernier : ces valeurs changent à chaque build, les couches au-dessus restent en cache.
ARG BUILD_BRANCH=""
ARG BUILD_COMMIT=""
ARG BUILD_DATE=""
ENV BUILD_BRANCH=${BUILD_BRANCH} \
    BUILD_COMMIT=${BUILD_COMMIT} \
    BUILD_DATE=${BUILD_DATE}

USER app
EXPOSE 8000
# uvicorn lancé directement depuis le venv figé au build, et non par `uv run` :
# `uv run` re-synchronise le projet au démarrage et réécrit le .venv (propriété
# de root), ce qui échoue en utilisateur non privilégié (Permission denied).
ENV PATH="/app/.venv/bin:${PATH}"
CMD ["uvicorn", "ossie_studio.app:create_app", \
     "--factory", "--host", "0.0.0.0", "--port", "8000"]
