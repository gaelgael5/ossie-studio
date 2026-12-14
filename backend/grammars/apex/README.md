# Grammaire Apex, compilée seule pour l'image du serveur

Ticket d1b32028. Le parseur Apex lit le code avec la grammaire communautaire
**tree-sitter-sfapex** (licence MIT, d'Anthony Heber). Elle n'a pas de paquet à elle
sur PyPI. Elle vient du paquet `tree-sitter-language-pack`, qui en livre 172 déjà
compilées (184 Mo). Ossie n'en utilise qu'une (1,65 Mo).

- **Sur un poste et en intégration continue**, la grammaire est prise dans le paquet
  entier, déclaré dans le groupe `dev` de `backend/pyproject.toml`. `uv sync` suffit,
  sans compilateur.
- **Dans l'image du serveur**, seule la grammaire Apex est compilée, à l'étape
  « grammaire-apex » du `backend/Dockerfile` :
  1. `prepare.py` prend la source publiée de `tree-sitter-language-pack`, à la version
     et à l'empreinte de `uv.lock`. Il n'en garde que `parsers/apex/src`, qu'il pose
     dans `src/`, et écrit la version dans `VERSION`.
  2. `uv build` en fait la roue `ossie-tree-sitter-apex`, avec le module
     `tree_sitter_apex`.
  3. La roue est installée dans l'image après le dernier `uv sync`, puis contrôlée :
     une grammaire absente ou illisible fait échouer la construction.

  Le compilateur ne sort pas de cette étape.

Même source, même version des deux côtés. Le parseur lit donc pareil, et sa version
(`1.1-ts<version>`) ne change que si la grammaire change.

**Changer de grammaire** : changer la version de `tree-sitter-language-pack` dans
`backend/pyproject.toml`, puis lancer `uv lock`. L'image suit seule.

Le chargement côté serveur est dans `ossie_studio/parsers/treesitter.py` : il prend
d'abord `tree_sitter_apex`, sinon le paquet entier.
