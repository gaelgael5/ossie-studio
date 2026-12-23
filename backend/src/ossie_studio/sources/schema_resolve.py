"""Service de recherche de schéma commun (socle) et résolution des références.

Les parseurs émettent `x-unresolved-type: "<nom>"` pour toute référence qu'ils ne
savent pas résoudre dans leur propre groupe de fichiers. Après l'écriture des
plugins, le **socle** reconstruit l'index des schémas de `raw/` d'une source et
transforme ces marqueurs en `$ref` quand une cible **unique** existe (par nom
d'objet). C'est le socle — jamais un plugin — qui lit l'ensemble des sorties ;
un plugin ne lit donc jamais directement la sortie d'un autre.

Propriétés : **déterministe** (fonction pure des schémas émis), **monotone** (une
nouvelle cible résout une ancienne référence encore en attente ; on ne défait
jamais un `$ref` déjà posé), et **idempotent** (une collecte sans changement ne
réécrit rien).

Portée : **au sein d'une même source** (`raw/` de la source) ici. Le lien vers une
autre source — le code Apex d'un dépôt vers les objets d'une org Salesforce collectée
à part (ticket 590c6db9) — est posé ensuite par `sources/org_links.py` : un `$ref`
accompagné de `x-ref-source: <slug>`, qui garde le marqueur `x-unresolved-type` et se
recalcule à chaque fois (il n'est pas monotone). **La même source d'abord** : une
référence déjà reliée à une autre source se relie ici dès que la source porte la cible.
Les signatures d'objets de bibliothèque viendront plus tard.

**Homonymes** (epic « résolution des références C# entre projets », 22/11/2026) :
quand plusieurs objets portent le nom visé, on départage comme le compilateur et
on ne lie que s'il reste un seul candidat — sinon on ne devine pas :
1. projets atteignables — le `.csproj` le plus proche du fichier d'origine de
   l'objet qui référence, plus ses `<ProjectReference>` de proche en proche ;
2. namespaces — celui de l'objet (`x-namespace`), puis ses parents du plus
   proche au plus lointain, puis ceux importés par son fichier (`x-usings`).
La carte des projets se lit dans les fichiers du dépôt au moment de la collecte
(elle n'est pas persistée) ; sans `.csproj`, seuls les namespaces départagent.

**Langage insensible à la casse** (Apex, ticket a2f5afa8) : une référence portée par
un schéma de ce langage se relie **sans tenir compte de la casse** — `account` et
`ACCOUNT` visent le schéma `Account`. Un nom simple n'y vise qu'un objet sans espace
de noms (un type de premier niveau, un objet Salesforce) : une classe interne ne se
nomme, hors de son fichier, que qualifiée (`Externe.Interne`).

**Une seule lecture des `.csproj`** : la même carte décrit aussi chaque projet
(SDK, type de sortie, cibles, projet de test, références) pour les objets module
de la cartographie applicative (ticket e0fa8519, `sources/csharp_modules.py`).
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from ossie_studio import linear_re
from ossie_studio.parsers.application import MODULE_PREFIX, is_extend_name, key_of
from ossie_studio.parsers.base import OutputAction
from ossie_studio.parsers.conventions import (
    TYPE_ARITY_KEY,
    SchemaReadError,
    dump_schema,
    is_schema_name,
    load_schema,
    schema_file,
)
from ossie_studio.sources.module_functions import is_functions_index

UNRESOLVED_KEY = "x-unresolved-type"
REF_KEY = "$ref"
# Source (slug) du fichier visé par un `$ref` posé vers une autre source (ticket 590c6db9) ;
# absente, le `$ref` vise un fichier de la même source.
REF_SOURCE_KEY = "x-ref-source"
# Langages (`x-language`) dont les noms de types ne tiennent pas compte de la casse.
CASE_INSENSITIVE_LANGUAGES = frozenset({"apex"})
# Contexte d'un fichier de fonctions libres dans l'index `functions-<parseur>.yaml`
# (ticket b4c35929) : son espace de noms et les espaces de noms qu'il importe, quand le
# parseur les connaît. Ils jouent le rôle de `x-namespace` et `x-usings` d'une classe.
FILE_NAMESPACE_KEY = "namespace"
FILE_USINGS_KEY = "usings"
# Langages où un même nom désigne plusieurs types selon le nombre d'arguments de type
# (`Result`, `Result<T>`) ; leurs références portent `x-type-arity` (ticket 6cca030b).
ARITY_LANGUAGES = frozenset({"csharp"})


def is_schema_path(path: str) -> bool:
    """Un schéma de `raw/` : un `.schema.yaml` à la racine (les index sont des
    `.yaml` sans ce suffixe, les documents sont sous `docs/`)."""
    return is_schema_name(path)


# --- Carte des projets C# ---------------------------------------------------------

# Expressions plutôt qu'analyseur XML : on ne lit que quelques attributs et
# éléments, et un analyseur XML sur un fichier du dépôt ouvrirait la porte aux
# entités externes.
_PROJECT_REF = re.compile(r"<ProjectReference\s+Include\s*=\s*\"([^\"]+)\"", re.IGNORECASE)
_PROJECT_ROOT = re.compile(r"<Project\b", re.IGNORECASE)
# Ces deux motifs reviennent en arrière sur un `.csproj` piégé (`<Project` répété sans
# `>`, espaces entre deux mots d'un élément) : RE2, en temps linéaire (faille H6).
_PROJECT_SDK = linear_re.compile(r"<Project\b[^>]*?\bSdk\s*=\s*\"([^\"]+)\"", ignore_case=True)
_PACKAGE_REF = re.compile(r"<PackageReference\s+Include\s*=\s*\"([^\"]+)\"", re.IGNORECASE)


def _element(name: str) -> Any:
    return linear_re.compile(rf"<{name}>\s*([^<]*?)\s*</{name}>", ignore_case=True)


_OUTPUT_TYPE = _element("OutputType")
_TARGET = _element("TargetFramework")
_TARGETS = _element("TargetFrameworks")
_IS_TEST = _element("IsTestProject")
# Paquets qui font d'un projet un projet de test.
_TEST_PACKAGES = ("microsoft.net.test.sdk", "xunit", "nunit", "mstest")


@dataclass(frozen=True)
class CsProject:
    """Ce qu'on lit d'un `.csproj` : de quoi en faire un objet module.
    `references` : chemins des projets référencés, normalisés depuis la racine
    du dépôt (un chemin qui sort du dépôt commence par `..`). `error` : le
    projet est illisible (rien d'autre n'est alors renseigné)."""

    path: str
    sdk: str = ""
    output_type: str = ""
    targets: tuple[str, ...] = ()
    test: bool = False
    references: tuple[str, ...] = ()
    error: str = ""

    @property
    def name(self) -> str:
        base = posixpath.basename(self.path)
        return base[: -len(".csproj")] if base.lower().endswith(".csproj") else base


@dataclass
class ProjectMap:
    """Projets `.csproj` d'une source : dossier du projet → dossiers des projets
    qu'il référence (homonymes), et la description de chaque projet (modules).
    Vide si la source n'en a pas."""

    refs: dict[str, set[str]] = field(default_factory=dict)
    projects: dict[str, CsProject] = field(default_factory=dict)

    def project_of(self, file: str) -> str | None:
        """Le projet d'un fichier : le dossier de projet le plus profond qui le contient."""
        best: str | None = None
        for folder in self.refs:
            inside = not folder or file.startswith(f"{folder}/")
            if inside and (best is None or len(folder) > len(best)):
                best = folder
        return best

    def reachable(self, project: str) -> set[str]:
        seen = {project}
        stack = [project]
        while stack:
            for nxt in self.refs.get(stack.pop(), set()):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        return seen


def _read_project(path: str, data: bytes) -> CsProject:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return CsProject(path, error="csproj_unreadable")
    if not _PROJECT_ROOT.search(text):
        return CsProject(path, error="csproj_unreadable")
    folder = posixpath.dirname(path)
    references = sorted(
        {
            posixpath.normpath(posixpath.join(folder, include.replace("\\", "/")))
            for include in _PROJECT_REF.findall(text)
        }
    )
    sdk = _PROJECT_SDK.search(text)
    output = _OUTPUT_TYPE.search(text)
    single = _TARGET.search(text)
    several = _TARGETS.search(text)
    targets = [t.strip() for t in several.group(1).split(";")] if several else []
    if single:
        targets.append(single.group(1))
    is_test = _IS_TEST.search(text)
    packages = [p.lower() for p in _PACKAGE_REF.findall(text)]
    test = bool(is_test and is_test.group(1).lower() == "true") or any(
        p == name or p.startswith(f"{name}.") for p in packages for name in _TEST_PACKAGES
    )
    return CsProject(
        path,
        sdk=sdk.group(1).strip() if sdk else "",
        output_type=output.group(1) if output else "",
        targets=tuple(sorted({t for t in targets if t})),
        test=test,
        references=tuple(references),
    )


def read_project_map(source_files: dict[str, bytes]) -> ProjectMap:
    """Lit les `.csproj` des fichiers de la source ; un projet illisible compte
    pour un projet sans référence (jamais d'échec de collecte) et porte son
    erreur, que la collecte signale."""
    refs: dict[str, set[str]] = {}
    projects: dict[str, CsProject] = {}
    for path, data in source_files.items():
        if not path.lower().endswith(".csproj"):
            continue
        project = _read_project(path, data)
        projects[path] = project
        refs[posixpath.dirname(path)] = {
            posixpath.dirname(target)
            for target in project.references
            if not target.startswith("..")
        }
    return ProjectMap(refs, projects)


@dataclass(frozen=True)
class _Candidate:
    path: str
    title: str
    namespace: str
    project: str | None
    # Nombre de paramètres de type du schéma (`x-generic-parameters`), 0 sans.
    arity: int = 0


@dataclass(frozen=True)
class RefContext:
    """Ce que l'on sait de l'objet qui porte la référence."""

    namespace: str = ""
    usings: tuple[str, ...] = ()
    project: str | None = None
    # L'objet vient d'un langage insensible à la casse : ses références aussi.
    ignore_case: bool = False
    # L'objet vient d'un langage où l'arité départage les homonymes (C#) : une
    # référence sans `x-type-arity` y vise un type sans paramètre de type.
    arity_aware: bool = False


class SchemaIndex:
    """Index de recherche des schémas d'une source : nom d'objet → fichier(s).
    `resolve` ne rend une cible que si **une seule** porte ce nom (sinon ambigu) ;
    `resolve_in` départage aussi des homonymes d'après le contexte de la référence."""

    def __init__(
        self,
        schemas: dict[str, str],
        *,
        origins: dict[str, str] | None = None,
        projects: ProjectMap | None = None,
    ) -> None:
        self._by_name: dict[str, set[str]] = {}
        self._candidates: dict[str, list[_Candidate]] = {}
        # Les mêmes candidats, par nom sans la casse (références d'un schéma Apex).
        self._folded: dict[str, list[_Candidate]] = {}
        self._projects = projects or ProjectMap()
        self._origins = origins or {}
        self.contexts: dict[str, RefContext] = {}
        for path, content in schemas.items():
            try:
                data = load_schema(content)
            except (SchemaReadError, TypeError):
                continue
            if not isinstance(data, dict) or data.get("x-kind") == "module":
                # Un module n'est jamais la cible d'un type (un projet « Domain »
                # ne doit pas répondre à une référence vers une classe Domain).
                continue
            namespace = str(data.get("x-namespace") or "")
            project = self._project(path)
            usings = data.get("x-usings")
            self.contexts[path] = RefContext(
                namespace,
                tuple(str(u) for u in usings) if isinstance(usings, list) else (),
                project,
                data.get("x-language") in CASE_INSENSITIVE_LANGUAGES,
                data.get("x-language") in ARITY_LANGUAGES,
            )
            title = data.get("title")
            if isinstance(title, str) and title:
                generics = data.get("x-generic-parameters")
                arity = len(generics) if isinstance(generics, list) else 0
                candidate = _Candidate(path, title, namespace, project, arity)
                self._by_name.setdefault(title, set()).add(path)
                self._candidates.setdefault(title, []).append(candidate)
                self._folded.setdefault(title.casefold(), []).append(candidate)

    def _project(self, schema_path: str) -> str | None:
        origin = self._origins.get(schema_path)
        if not origin or not self._projects.refs:
            return None
        return self._projects.project_of(origin)

    def file_context(self, file: str, language: str, entry: dict[str, Any]) -> RefContext:
        """Le contexte des fonctions libres d'un fichier de la source, comme celui d'une
        classe : espace de noms et imports lus par le parseur, projet le plus proche."""
        usings = entry.get(FILE_USINGS_KEY)
        return RefContext(
            str(entry.get(FILE_NAMESPACE_KEY) or ""),
            tuple(str(u) for u in usings) if isinstance(usings, list) else (),
            self._projects.project_of(file) if self._projects.refs else None,
            language in CASE_INSENSITIVE_LANGUAGES,
            language in ARITY_LANGUAGES,
        )

    def resolve(self, name: str) -> str | None:
        """Le fichier du schéma nommé `name`, s'il est unique ; sinon None."""
        candidates = self._by_name.get(name)
        if candidates is not None and len(candidates) == 1:
            return next(iter(candidates))
        return None

    def resolve_in(self, name: str, context: RefContext, arity: int | None = None) -> str | None:
        """Cible de `name` vue depuis `context` : unique, ou départagée par arité
        (`arity`, nombre d'arguments de type écrits ; None : inconnu), projets
        atteignables puis namespaces ; None s'il reste un doute."""
        if "<" in name:
            return None
        short = name.rsplit(".", 1)[-1]
        if context.ignore_case:
            candidates = self._folded.get(short.casefold(), [])
            if "." in name:
                # Le nom qualifié entier, ou sa fin à partir d'un point : `ase.Lot` ne
                # vise pas `Database.Lot`.
                wanted = name.casefold()
                candidates = [
                    c
                    for c in candidates
                    if (full := f"{c.namespace}.{c.title}".casefold()) == wanted
                    or full.endswith(f".{wanted}")
                ]
            else:
                candidates = [c for c in candidates if not c.namespace]
        else:
            candidates = self._candidates.get(short, [])
            if "." in name:  # nom qualifié : la fin du nom complet doit correspondre
                candidates = [c for c in candidates if f"{c.namespace}.{c.title}".endswith(name)]
        if arity is not None and len(candidates) > 1:
            # Ticket 6cca030b : `Result<int>` vise `Result<T>`, `Result` vise `Result`.
            # Aucun homonyme de cette arité : la règle d'avant (comme dans un fichier,
            # `parsers/csharp._known_key`), qui ne lie que s'il reste un seul candidat.
            exact = [c for c in candidates if c.arity == arity]
            if exact:
                candidates = exact
        if len(candidates) <= 1:
            return candidates[0].path if candidates else None
        if context.project is not None:
            reach = self._projects.reachable(context.project)
            candidates = [c for c in candidates if c.project in reach]
            if len(candidates) <= 1:
                return candidates[0].path if candidates else None
        scope = context.namespace
        while scope:
            here = [c for c in candidates if c.namespace == scope]
            if here:
                return here[0].path if len(here) == 1 else None
            scope = scope.rsplit(".", 1)[0] if "." in scope else ""
        imported = [c for c in candidates if c.namespace and c.namespace in context.usings]
        return imported[0].path if len(imported) == 1 else None

    def names(self) -> set[str]:
        return set(self._by_name)


def _resolve_node(
    node: Any, index: SchemaIndex, counter: list[int], context: RefContext | None = None
) -> Any:
    """Parcourt récursivement un schéma et remplace les marqueurs
    `x-unresolved-type` par `$ref` quand la cible est connue."""
    ctx = context or RefContext()
    if isinstance(node, list):
        return [_resolve_node(item, index, counter, ctx) for item in node]
    if not isinstance(node, dict):
        return node
    name = node.get(UNRESOLVED_KEY)
    # Un lien vers une autre source garde son marqueur : la même source passe d'abord.
    if isinstance(name, str) and (REF_KEY not in node or REF_SOURCE_KEY in node):
        written = node.get(TYPE_ARITY_KEY)
        if isinstance(written, int) and not isinstance(written, bool):
            arity: int | None = written
        else:
            arity = 0 if ctx.arity_aware else None
        target = index.resolve_in(name, ctx, arity)
        if target is not None:
            # L'arité ne servait qu'à trouver la cible : elle part avec le marqueur.
            dropped = (UNRESOLVED_KEY, TYPE_ARITY_KEY, REF_SOURCE_KEY)
            resolved = {k: v for k, v in node.items() if k not in dropped}
            resolved[REF_KEY] = target
            counter[0] += 1
            return {k: _resolve_node(v, index, counter, ctx) for k, v in resolved.items()}
    return {k: _resolve_node(v, index, counter, ctx) for k, v in node.items()}


def _resolve_functions(
    data: dict[str, Any],
    index: SchemaIndex,
    counter: list[int],
    file_contexts: dict[str, RefContext],
    fallback: RefContext | None,
) -> dict[str, Any]:
    """Les fonctions libres du `.extend.yaml` d'un module, chacune dans le contexte du
    fichier d'où elle vient : les mêmes cibles que dans l'index de son parseur."""
    functions = data.get("functions")
    if not isinstance(functions, list):
        return dict(_resolve_node(data, index, counter, fallback))
    out: list[Any] = []
    for function in functions:
        source = function.get("source") if isinstance(function, dict) else None
        file = source.get("file") if isinstance(source, dict) else None
        context = file_contexts.get(str(file)) if file else None
        out.append(_resolve_node(function, index, counter, context or fallback))
    return {**data, "functions": out}


def _is_tech_manifest(path: str) -> bool:
    return path.startswith("manifest") and path.endswith(".yaml") and "/" not in path


def _schema_origins(current: dict[str, str], writes: dict[str, str]) -> dict[str, str]:
    """Schéma → fichier d'origine, d'après les manifestes techniques de `raw/`
    (ceux écrits par cette collecte l'emportent sur les précédents)."""
    from ossie_studio.sources.collect_core import parse_tech_manifest

    out: dict[str, str] = {}
    manifests = {p: c for p, c in current.items() if _is_tech_manifest(p)}
    manifests.update({p: c for p, c in writes.items() if _is_tech_manifest(p)})
    for content in manifests.values():
        try:
            tech = parse_tech_manifest(content)
        except (yaml.YAMLError, KeyError, TypeError, AttributeError, ValueError):
            # Un manifeste illisible n'empêche pas la résolution (critères restants).
            continue
        for source, entry in tech.entries.items():
            for dest in entry.destinations:
                out.setdefault(dest, source)
    return out


def resolve_source_schemas(
    existing: dict[str, str],
    writes: list[OutputAction],
    deletes: list[str],
    source_files: dict[str, bytes] | None = None,
    projects: ProjectMap | None = None,
) -> tuple[list[OutputAction], int]:
    """Rejoue la résolution sur l'ensemble final des schémas de `raw/`.

    `existing` : instantané de `raw/` avant cette collecte (chemin → contenu) ;
    `writes`/`deletes` : actions des plugins de cette collecte ; `source_files` :
    fichiers du dépôt (pour la carte des projets `.csproj`). Rend la **nouvelle
    liste d'actions** (les écritures de schémas résolues, plus les schémas déjà
    présents dont une référence vient d'être résolue) et le nombre de références
    résolues.
    """
    removed = set(deletes)
    current = {path: content for path, content in existing.items() if path not in removed}
    final: dict[str, str] = {
        path: content for path, content in current.items() if is_schema_path(path)
    }
    for action in writes:
        if is_schema_path(action.path):
            final[action.path] = action.content

    index = SchemaIndex(
        final,
        origins=_schema_origins(current, {a.path: a.content for a in writes}),
        projects=projects if projects is not None else read_project_map(source_files or {}),
    )
    counter = [0]
    rewritten: dict[str, str] = {}
    for path, content in final.items():
        try:
            data = load_schema(content)
        except SchemaReadError:
            continue
        before = counter[0]
        resolved = _resolve_node(data, index, counter, index.contexts.get(path))
        if counter[0] > before:
            new_content = dump_schema(resolved)
            if new_content != content:
                rewritten[path] = new_content

    # Les fonctions libres, dans l'index de leur parseur (ticket b4c35929) : chaque
    # fichier dans son propre contexte. Le contrat reconstruit les lit là, y compris
    # celles qui ne sont dans aucun module.
    indexes = {path: content for path, content in current.items() if is_functions_index(path)}
    indexes.update({a.path: a.content for a in writes if is_functions_index(a.path)})
    file_contexts: dict[str, RefContext] = {}
    for path, content in sorted(indexes.items()):
        try:
            data = load_schema(content)
        except SchemaReadError:
            continue
        if not isinstance(data, dict) or not isinstance(data.get("files"), dict):
            continue
        language = str(data.get("language", ""))
        before = counter[0]
        files: dict[str, Any] = {}
        for origin, entry in data["files"].items():
            if not isinstance(entry, dict):
                files[origin] = entry
                continue
            here = index.file_context(str(origin), language, entry)
            file_contexts[str(origin)] = here
            files[origin] = _resolve_node(entry, index, counter, here)
        if counter[0] > before:
            new_content = dump_schema({**data, "files": files})
            if new_content != content:
                rewritten[path] = new_content

    # Les fonctions (`<clé>.extend.yaml`, cartographie applicative) : les types
    # des paramètres et des retours se résolvent comme les champs, dans le
    # contexte de l'objet qui les porte (homonymes compris). Les fonctions libres
    # rangées dans un module gardent le contexte de leur fichier.
    extends = {path: content for path, content in current.items() if is_extend_name(path)}
    extends.update({a.path: a.content for a in writes if is_extend_name(a.path)})
    for path, content in extends.items():
        try:
            data = load_schema(content)
        except SchemaReadError:
            continue
        before = counter[0]
        context = index.contexts.get(schema_file(key_of(path)))
        if key_of(path).startswith(MODULE_PREFIX) and isinstance(data, dict):
            resolved = _resolve_functions(data, index, counter, file_contexts, context)
        else:
            resolved = _resolve_node(data, index, counter, context)
        if counter[0] > before:
            new_content = dump_schema(resolved)
            if new_content != content:
                rewritten[path] = new_content

    if not rewritten:
        return writes, 0

    result: list[OutputAction] = []
    seen: set[str] = set()
    for action in writes:
        if action.path in rewritten:
            result.append(OutputAction(path=action.path, content=rewritten[action.path]))
            seen.add(action.path)
        else:
            result.append(action)
    for path, content in rewritten.items():
        if path not in seen:
            result.append(OutputAction(path=path, content=content))
    return result, counter[0]
