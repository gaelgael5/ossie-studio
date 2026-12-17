"""« Copier le schéma » d'un objet raw : un schéma JSON autonome (ticket ef6b04ca).

Gael (17/12/2026) : « dans le schema généré quand on appuie sur le bouton copier le
schema, je voudrais que tu consolides le schema avec les fichiers references. »

Le schéma de l'objet est recopié tel quel, plus **tous les schémas raw qu'il
référence, transitivement**, sous `$defs` : chaque `$ref` vers un fichier raw devient
`#/$defs/<Nom>` (fragment conservé), et les `$ref` internes (`#/...`) d'un schéma
recopié sont réancrés sous son `$defs`. Le texte collé ailleurs (un contrat, un outil
de validation) se suffit : plus aucun `$ref` vers un `.schema.yaml` qu'il ne trouverait
pas.

- Chaque schéma n'est recopié qu'une fois, références circulaires comprises ; un
  retour vers l'objet copié lui-même vise `#`, sans le recopier.
- Une cible introuvable garde son nom en `x-unresolved-ref`, sans `$ref` cassé (même
  règle que les contrats reconstruits depuis le code, `code_contracts.py`).
- Un lien vers une autre source (`x-ref-source`) est suivi **dans la source qu'il
  nomme seulement** (`SpaceObjects.by_ref`) : la cible est connue sans deviner, donc
  recopiée comme les autres. Introuvable là : `x-unresolved-ref`, la source nommée
  restant écrite pour dire où le lien allait.
- Les extensions `x-` des schémas sont gardées (le bouton copiait le fichier entier,
  extensions comprises) ; seuls `$id` et `$schema` sont retirés des schémas recopiés :
  un `$id` sous `$defs` changerait la base de résolution de leurs `$ref` internes.
- Sans référence vers un fichier raw, le texte rendu est exactement celui du fichier.

Le calcul se fait au clic (route dédiée), pas à l'ouverture de la fiche : un espace
peut avoir des milliers de schémas, et la fermeture transitive en lit beaucoup.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from ossie_studio.parsers.application import key_of
from ossie_studio.parsers.conventions import SchemaReadError, dump_schema, load_schema
from ossie_studio.sources.schema_resolve import REF_SOURCE_KEY

UNRESOLVED_REF_KEY = "x-unresolved-ref"
_NAME_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
# Mots-clés dont les clés sont des noms (champs, définitions), pas des mots-clés : un
# champ nommé `$ref` n'est pas une référence.
_NAMED_SCHEMAS = frozenset(
    {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas"}
)
# Valeurs de données : un `$ref` écrit dedans n'est pas une référence de schéma.
_DATA_KEYS = frozenset({"enum", "const", "default", "examples", "example"})
_DROPPED_IN_DEFS = frozenset({"$id", "$schema"})

# Un objet raw : (source, fichier).
Target = tuple[str, str]
# Cible d'un `$ref` (sans fragment) porté par un schéma de la source donnée ; `source` :
# la source que nomme le lien (`x-ref-source`), "" sinon. None : introuvable.
Locate = Callable[[str, str, str], Target | None]
# Les textes de fichiers raw d'une source (un fichier absent n'est pas rendu).
Load = Callable[[str, list[str]], Awaitable[Mapping[str, str]]]


def unique_schema_name(title: object, key: str, taken: set[str]) -> str:
    """Nom d'un schéma recopié : son titre (caractères sûrs pour un pointeur), ou sa
    clé si le titre manque ou est déjà pris, suffixé `_2`, `_3`… jusqu'à être libre.
    Le nom rendu est ajouté à `taken`. Partagé avec les contrats reconstruits depuis
    le code : deux règles de nommage pour le même raw donneraient deux noms au même
    schéma selon l'endroit où on le copie."""
    name = _NAME_CHARS.sub("_", str(title)).strip("_") if title else ""
    if not name or name in taken:
        name = _NAME_CHARS.sub("_", key).strip("_") or "schema"
    base, n = name, 2
    while name in taken:
        name, n = f"{base}_{n}", n + 1
    taken.add(name)
    return name


def _load(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    try:
        data = load_schema(text)
    except SchemaReadError:
        return None
    return data if isinstance(data, dict) else None


def _ref_source(node: Mapping[str, Any]) -> str:
    value = node.get(REF_SOURCE_KEY)
    return value if isinstance(value, str) else ""


def _raw_refs(value: Any, slug: str, locate: Locate, out: set[Target]) -> None:
    """Les objets raw que vise un schéma (sans suivre leurs propres références)."""
    if isinstance(value, list):
        for item in value:
            _raw_refs(item, slug, locate, out)
        return
    if not isinstance(value, dict):
        return
    ref = value.get("$ref")
    if isinstance(ref, str) and not ref.startswith("#"):
        found = locate(ref.partition("#")[0], slug, _ref_source(value))
        if found is not None:
            out.add(found)
    for k, v in value.items():
        if k in _DATA_KEYS:
            continue
        if k in _NAMED_SCHEMAS and isinstance(v, dict):
            for sub in v.values():
                _raw_refs(sub, slug, locate, out)
        elif k != "$ref":
            _raw_refs(v, slug, locate, out)


class _Bundle:
    """Les schémas recopiés sous `$defs` de l'objet `root` : objet → nom."""

    def __init__(
        self,
        root: Target,
        schemas: Mapping[Target, dict[str, Any]],
        locate: Locate,
        taken: set[str],
    ) -> None:
        self.root = root
        self.schemas = schemas
        self.locate = locate
        self.names: dict[Target, str] = {}
        self.defs: dict[str, Any] = {}
        self.changed = False
        self._taken = taken
        self._pending: list[Target] = []

    def _name(self, target: Target) -> str:
        if target not in self.names:
            title = self.schemas[target].get("title")
            self.names[target] = unique_schema_name(title, key_of(target[1]), self._taken)
            self._pending.append(target)
        return self.names[target]

    def _ref(self, node: Mapping[str, Any], ref: str, slug: str) -> dict[str, Any]:
        file, _, fragment = ref.partition("#")
        target = self.locate(file, slug, _ref_source(node))
        if target is None or target not in self.schemas:
            return {UNRESOLVED_REF_KEY: ref}
        pointer = "#" if target == self.root else f"#/$defs/{self._name(target)}"
        if fragment.startswith("/"):
            pointer += fragment
        return {"$ref": pointer}

    def convert(self, value: Any, *, slug: str, local: str, top: bool = False) -> Any:
        """`slug` : la source du schéma converti ; `local` : son pointeur dans le
        document (vide pour l'objet copié, `#/$defs/<Nom>` pour un schéma recopié)."""
        if isinstance(value, list):
            return [self.convert(v, slug=slug, local=local) for v in value]
        if not isinstance(value, dict):
            return value
        out: dict[str, Any] = {}
        ref = value.get("$ref")
        external = isinstance(ref, str) and not ref.startswith("#")
        for k, v in value.items():
            if k == "$ref" and isinstance(v, str):
                if external:
                    self.changed = True
                    out.update(self._ref(value, v, slug))
                else:
                    out[k] = (local + v[1:]) if local else v
            elif k == REF_SOURCE_KEY and external:
                # Le lien vers l'autre source est devenu interne : la mention ne sert plus,
                # sauf pour dire où allait une référence restée introuvable.
                if self.locate(str(ref).partition("#")[0], slug, _ref_source(value)) is None:
                    out[k] = v
            elif top and local and k in _DROPPED_IN_DEFS:
                continue
            elif k in _DATA_KEYS:
                out[k] = v
            elif k in _NAMED_SCHEMAS and isinstance(v, dict):
                out[k] = {n: self.convert(s, slug=slug, local=local) for n, s in v.items()}
            else:
                out[k] = self.convert(v, slug=slug, local=local)
        return out

    def resolve(self) -> None:
        """Recopie les schémas nommés, et ceux qu'ils référencent à leur tour."""
        while self._pending:
            target = self._pending.pop(0)
            name = self.names[target]
            self.defs[name] = self.convert(
                self.schemas[target], slug=target[0], local=f"#/$defs/{name}", top=True
            )


async def standalone_schema(text: str, slug: str, file: str, locate: Locate, load: Load) -> str:
    """Le texte à copier pour l'objet `file` de la source `slug` (texte `text`)."""
    root = _load(text)
    if root is None:
        return text
    me: Target = (slug, file)
    schemas: dict[Target, dict[str, Any]] = {me: root}
    # Fermeture transitive, niveau par niveau : une lecture en base par source et par
    # niveau, pas une par fichier.
    frontier = {me}
    while frontier:
        found: set[Target] = set()
        for target in frontier:
            _raw_refs(schemas[target], target[0], locate, found)
        wanted = sorted(t for t in found if t not in schemas)
        frontier = set()
        by_source: dict[str, list[str]] = {}
        for source, name in wanted:
            by_source.setdefault(source, []).append(name)
        for source, names in sorted(by_source.items()):
            texts = await load(source, names)
            for name in names:
                data = _load(texts.get(name))
                if data is not None:
                    schemas[(source, name)] = data
                    frontier.add((source, name))
    own_defs = root.get("$defs")
    taken = set(own_defs) if isinstance(own_defs, dict) else set()
    bundle = _Bundle(me, schemas, locate, taken)
    out = bundle.convert(root, slug=slug, local="")
    if not bundle.changed:
        return text
    bundle.resolve()
    if bundle.defs:
        merged = dict(out["$defs"]) if isinstance(out.get("$defs"), dict) else {}
        out["$defs"] = {**merged, **bundle.defs}
    return dump_schema(out)
