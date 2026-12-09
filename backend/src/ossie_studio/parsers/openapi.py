"""Lecture des contrats OpenAPI et parseur `openapi`.

Un contrat OpenAPI est **subi** (imposé par un système tiers), **importé et jamais
édité** : plusieurs versions peuvent coexister. Ce module sait :

- analyser un fichier déposé (version OpenAPI, titre, version déclarée, comptes,
  références externes) pour l'afficher *avant* de l'enregistrer, et le refuser
  s'il est invalide (Swagger 2.0, ni YAML ni JSON, référence interne absente) ;
- tirer d'un contrat **un schéma par objet** de `components/schemas`, converti en
  JSON Schema 2020-12, chaque schéma portant son origine (`x-source`) et les
  opérations qui le reçoivent ou le renvoient (`x-used-by`).

La **version du contrat** entre dans l'identité des schémas : `Commande` en v1 et
en v2 donnent deux schémas distincts, parce que les deux versions coexistent.
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
import threading
from collections import OrderedDict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import Any

import yaml

from ossie_studio.parsers.base import (
    CIBLE_RAW,
    ParsedObject,
    ParserError,
    PluginContext,
    PluginParam,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.conventions import STANDARD_KEYWORDS, dump_schema, schema_file

OPENAPI_PARSER_ID = "openapi"
# 1.1 : `x-source` porte `file` / `pointer` (au lieu de `fichier` / `pointeur`).
# Le changement de version force la régénération des schémas déjà collectés.
OPENAPI_PARSER_VERSION = "1.1"
# Dans un dépôt Git, les contrats peuvent être n'importe où : mêmes extensions,
# à toute profondeur. L'extension ne suffit pas (configuration, CI, Kubernetes,
# package.json…) : le contenu tranche (`sniff_contract`).
_REPO_GLOBS = ["**/*.yaml", "**/*.yml", "**/*.json"]

_SCHEMA_REF_PREFIX = "#/components/schemas/"
_HTTP_METHODS = ("get", "put", "post", "delete", "patch", "options", "head", "trace")
_NAME_CLEAN = re.compile(r"[^a-zA-Z0-9]+")

# Lecteur YAML en C (libyaml) quand l'image l'a, comme `parsers/conventions.py` et la
# passe de validation : 0,2 s au lieu de 1,5 s pour un contrat de 530 Ko, calcul qui
# tenait la boucle du serveur (ticket cec00d29). Même constructeur, donc mêmes valeurs.
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def load_yaml(text: str) -> Any:
    """Le document YAML (ou JSON) d'un contrat. Lève yaml.YAMLError (texte illisible) ou
    OpenApiError (forme dépliée hors de proportion, voir `check_shape`)."""
    try:
        # Une fabrique plutôt qu'une classe : `yaml.load` appelle `Loader(texte)`.
        loader: Any = functools.partial(_CHECKED[_YAML_LOADER], size=len(text))
        return yaml.load(text, Loader=loader)  # noqa: S506 — chargeur sûr (Safe)
    except yaml.YAMLError:
        if _YAML_LOADER is yaml.SafeLoader:
            raise
        # Repli volontaire : libyaml refuse des textes que le lecteur Python accepte (des
        # paires de substitution échappées `"\ud83d\ude00"`, que produit un JSON écrit en
        # ASCII). Un contrat accepté hier l'est encore ; seul un texte invalide paie la
        # seconde lecture, comme avant.
        loader = functools.partial(_CHECKED[yaml.SafeLoader], size=len(text))
        return yaml.load(text, Loader=loader)  # noqa: S506 — chargeur sûr


def _checked_loader(base: type) -> type:
    """Le chargeur `base`, qui contrôle le graphe des nœuds YAML **avant** de construire
    les valeurs (ticket 6b54d76f) : une clé de fusion `<<: [*a, *a, …]` se déplie dès la
    construction, sur des milliers de paires, avant que la valeur existe."""

    class Checked(base):  # type: ignore[misc]
        def __init__(self, stream: str, size: int) -> None:
            super().__init__(stream)
            self.shape_size = size

        def construct_document(self, node: Any) -> Any:
            check_shape(node, self.shape_size)
            return super().construct_document(node)

    return Checked


# Forme dépliée d'un contrat (ticket 6b54d76f). Le chargement YAML partage le nœud d'une
# ancre entre toutes ses citations ; les parcours qui suivent (références, conversion,
# écriture du schéma) le déplient. Huit citations par ancre sur douze niveaux : moins de
# 800 octets, des milliards de nœuds, des heures de calcul. Sans ancres, un document a au
# plus un nœud par octet ; les ancres peuvent en ajouter `_ALIAS_ALLOWANCE` (une réponse
# d'erreur de vingt nœuds citée par cinquante opérations en ajoute mille) : le coût
# d'analyse suit alors la taille du fichier, quelle que soit la façon dont il se cite.
# Écarté : refuser les ancres (des contrats réels s'en servent) ; se contenter d'un fil
# d'exécution (il resterait occupé des heures).
_ALIAS_ALLOWANCE = 100_000
# Profondeur d'imbrication : les parcours sont récursifs, et libyaml lit sans broncher
# des milliers de niveaux. Un vrai contrat en compte quelques dizaines.
MAX_NESTING = 200


class OpenApiError(Exception):
    """Contrat refusé au dépôt, porté par un code stable :
    `not_openapi`, `yaml_invalid`, `swagger_unsupported`, `ref_missing`.
    `detail` porte la précision affichable (p. ex. le nom de l'objet absent)."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass
class Analysis:
    """Ce que l'analyse d'un contrat montre avant l'enregistrement."""

    openapi: str
    title: str
    declared_version: str
    schema_count: int
    operation_count: int
    external_refs: list[str] = field(default_factory=list)


def proposed_version_name(declared: str) -> str:
    """Nom de version proposé à partir de `info.version` : la majeure préfixée de
    `v` (`4.0.0` → `v4`). Vide ou illisible → `v1`."""
    head = (declared or "").strip().lstrip("vV")
    first = re.split(r"[.\-]", head, maxsplit=1)[0]
    major = re.sub(r"[^0-9]", "", first)
    return f"v{major}" if major else "v1"


# Clé `openapi` / `swagger` à la RACINE d'un YAML : en colonne 0, éventuellement
# entre guillemets. Une clé indentée appartient à un sous-objet et ne compte pas.
_YAML_OPENAPI = re.compile(r"""^["']?openapi["']?[ \t]*:[ \t]*["']?3\.""", re.MULTILINE)
_YAML_SWAGGER = re.compile(r"""^["']?swagger["']?[ \t]*:""", re.MULTILINE)
_JSON_OPENAPI = re.compile(r'"openapi"\s*:\s*"3\.')

CONTRACT_OPENAPI = "openapi"
CONTRACT_SWAGGER = "swagger"


def sniff_contract(path: str, raw: bytes) -> str | None:
    """Ce fichier est-il un contrat ? `openapi` (3.x, pris en charge), `swagger`
    (2.0, trouvé mais non pris en charge) ou None (autre YAML / JSON, ignoré).

    Ticket 56be38c6 : un fichier est un contrat si sa **racine** porte la clé
    `openapi` en version 3.x — l'extension seule ne suffit pas. Le YAML est lu par
    expression régulière (clé en colonne 0) plutôt que chargé : un dépôt contient
    beaucoup de YAML, souvent gros, et seuls les contrats méritent un chargement.
    Le JSON est chargé (rapide, en C) pour ne regarder que la racine ; s'il est
    illisible mais porte la clé, c'est un contrat **mal formé** : il est retenu
    pour que la collecte le signale avec sa cause au lieu de le taire."""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    if path.lower().endswith(".json"):
        try:
            doc = json.loads(text)
        except ValueError:
            return CONTRACT_OPENAPI if _JSON_OPENAPI.search(text) else None
        if not isinstance(doc, dict):
            return None
        if "swagger" in doc:
            return CONTRACT_SWAGGER
        version = doc.get("openapi")
        return CONTRACT_OPENAPI if isinstance(version, str) and version.startswith("3.") else None
    if _YAML_OPENAPI.search(text):
        return CONTRACT_OPENAPI
    if _YAML_SWAGGER.search(text):
        return CONTRACT_SWAGGER
    return None


@dataclass(frozen=True)
class FoundContract:
    """Un contrat trouvé dans un dépôt, pour « Rechercher les contrats »."""

    path: str
    status: str  # supported | unsupported (Swagger 2.0, WSDL 2.0) | invalid (mal formé)
    title: str = ""
    version: str = ""  # info.version
    openapi: str = ""  # version d'OpenAPI (ou de Swagger)
    error: str = ""  # code de refus pour un contrat mal formé
    # Le format du contrat (ticket e98c93a1) : openapi | graphql | wsdl | avro (a4aa2865).
    format: str = "openapi"


def inspect_contract(path: str, raw: bytes) -> FoundContract | None:
    """Décrit un fichier de dépôt s'il est un contrat (sans rien écrire), None
    sinon."""
    kind = sniff_contract(path, raw)
    if kind is None:
        return None
    if kind == CONTRACT_SWAGGER:
        try:
            doc = load_yaml(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, yaml.YAMLError, OpenApiError):
            # Illisible, ou ancres refusées (ticket 6b54d76f) : décrit sans ses infos.
            doc = None
        info = doc.get("info") if isinstance(doc, dict) else None
        info = info if isinstance(info, dict) else {}
        return FoundContract(
            path=path,
            status="unsupported",
            title=str(info.get("title", "")),
            version=str(info.get("version", "")),
            openapi=str(doc.get("swagger", "")) if isinstance(doc, dict) else "",
        )
    try:
        analysis = analyze(raw)
    except OpenApiError as exc:
        return FoundContract(path=path, status="invalid", error=exc.code)
    return FoundContract(
        path=path,
        status="supported",
        title=analysis.title,
        version=analysis.declared_version,
        openapi=analysis.openapi,
    )


def _slug(name: str) -> str:
    return _NAME_CLEAN.sub("-", name).strip("-").lower() or "objet"


def check_shape(root: Any, size: int) -> None:
    """Refuse un document YAML (le graphe de ses nœuds, avant construction) dont la forme
    dépliée est hors de proportion avec sa taille (`size`), qui se cite lui-même par une
    ancre, ou trop imbriqué. Chaque nœud distinct est visité une fois (sa taille dépliée
    est retenue par identité) : le contrôle coûte la taille du fichier, pas celle de sa
    forme dépliée. Lève OpenApiError : `yaml_alias_recursive`, `yaml_alias_expansion`,
    `yaml_too_deep`."""
    budget = size + _ALIAS_ALLOWANCE
    unfolded: dict[int, int] = {}
    # Pile explicite, jamais d'appel récursif : c'est la profondeur qu'on contrôle.
    # Une entrée : le nœud, ses enfants restant à voir, sa taille dépliée cumulée.
    stack: list[tuple[Any, Iterator[Any], list[int]]] = []
    on_path: set[int] = set()

    def enter(node: Any) -> None:
        if len(stack) >= MAX_NESTING:
            raise OpenApiError("yaml_too_deep", f"plus de {MAX_NESTING} niveaux")
        # Une paire de dictionnaire compte sa clé et sa valeur ; une clé de fusion compte
        # le dictionnaire fusionné (ou la liste de ceux-ci) : c'est ce que la
        # construction recopie.
        if isinstance(node, yaml.MappingNode):
            children: Iterable[Any] = (part for pair in node.value for part in pair)
        else:
            children = node.value
        stack.append((node, iter(children), [1]))
        on_path.add(id(node))

    if isinstance(root, yaml.CollectionNode):
        enter(root)
    while stack:
        node, items, total = stack[-1]
        child = next(items, _END)
        if child is _END:
            stack.pop()
            on_path.discard(id(node))
            unfolded[id(node)] = total[0]
            if stack:
                _add(stack[-1][2], total[0], budget)
            continue
        if not isinstance(child, yaml.CollectionNode):
            _add(total, 1, budget)
        elif id(child) in on_path:
            raise OpenApiError("yaml_alias_recursive", "une ancre YAML se cite elle-même")
        elif id(child) in unfolded:
            _add(total, unfolded[id(child)], budget)
        else:
            enter(child)


_END = object()

# Les deux chargeurs possibles, contrôlés (voir `load_yaml`).
_CHECKED = {base: _checked_loader(base) for base in {_YAML_LOADER, yaml.SafeLoader}}


def _add(total: list[int], count: int, budget: int) -> None:
    total[0] += count
    if total[0] > budget:
        raise OpenApiError(
            "yaml_alias_expansion", f"ancres YAML : plus de {budget} nœuds une fois dépliées"
        )


def load_document(raw: bytes) -> dict[str, Any]:
    """Charge un contrat (YAML ou JSON — YAML est un sur-ensemble de JSON) et
    s'assure que c'est un document OpenAPI 3.x. Lève OpenApiError sinon."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise OpenApiError("yaml_invalid") from exc
    try:
        doc = load_yaml(text)
    except yaml.YAMLError as exc:
        raise OpenApiError("yaml_invalid") from exc
    if not isinstance(doc, dict):
        raise OpenApiError("not_openapi")
    if "swagger" in doc:
        raise OpenApiError("swagger_unsupported", str(doc.get("swagger")))
    version = doc.get("openapi")
    if not isinstance(version, str) or not version.startswith("3."):
        raise OpenApiError("not_openapi")
    return doc


def _major(doc: dict[str, Any]) -> str:
    """`3.0` ou `3.1`, pour choisir la conversion."""
    version = str(doc.get("openapi", ""))
    parts = version.split(".")
    return f"{parts[0]}.{parts[1]}" if len(parts) >= 2 else version


def _schemas(doc: dict[str, Any]) -> dict[str, Any]:
    components = doc.get("components")
    schemas = components.get("schemas") if isinstance(components, dict) else None
    return schemas if isinstance(schemas, dict) else {}


def _iter_refs(node: Any) -> Iterable[str]:
    """Tous les `$ref` (chaînes) d'un sous-arbre."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            yield ref
        for key, value in node.items():
            if key != "$ref":
                yield from _iter_refs(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_refs(item)


def _operations(doc: dict[str, Any]) -> list[tuple[str, set[str]]]:
    """Pour chaque opération : son libellé (`POST /commandes`) et les objets de
    `components/schemas` qu'elle reçoit (corps) ou renvoie (réponses)."""
    out: list[tuple[str, set[str]]] = []
    paths = doc.get("paths")
    if not isinstance(paths, dict):
        return out
    for path, item in paths.items():
        if not isinstance(item, dict):
            continue
        for method in _HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            names: set[str] = set()
            for part in (op.get("requestBody"), op.get("responses")):
                for ref in _iter_refs(part):
                    if ref.startswith(_SCHEMA_REF_PREFIX):
                        names.add(ref[len(_SCHEMA_REF_PREFIX) :])
            out.append((f"{method.upper()} {path}", names))
    return out


def _external_refs(schemas: dict[str, Any]) -> list[str]:
    """Références qui sortent du contrat (autre fichier, URL) — non suivies."""
    externals: set[str] = set()
    for schema in schemas.values():
        for ref in _iter_refs(schema):
            if not ref.startswith("#"):
                externals.add(ref)
    return sorted(externals)


def _check_schema_names(schemas: dict[Any, Any]) -> None:
    """Refuse un contrat dont un nom de `components/schemas` n'est pas un texte
    (ticket 6fc642af) : YAML lit `No` comme False, `404` comme un entier, `Null` comme
    rien. Le tri et la clé de l'objet levaient TypeError. Refus nommé plutôt que
    `str(nom)`, qui écrirait dans le raw un nom (« False ») absent du contrat."""
    for name in schemas:
        if not isinstance(name, str):
            raise OpenApiError(
                "schema_name_not_text",
                f"components/schemas : un nom est lu comme {name!r} ({type(name).__name__}),"
                " pas comme un texte ; mettez-le entre guillemets",
            )
    # Appelé d'ici pour que les trois chemins (analyse, recherche, collecte) refusent
    # aussi les noms de propriétés sans en oublier un.
    for name, schema in schemas.items():
        _check_property_names(name, schema)


def _check_property_names(schema_name: str, node: Any) -> None:
    """Même refus pour un nom de propriété, à toute profondeur (ticket aeaf6ab4) :
    `on:` ou `200:` étaient écrits `true` ou `200` dans le raw. Un lecteur YAML aux
    clés toujours textuelles a été écarté : il changerait les noms déjà collectés."""
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            for prop in properties:
                if not isinstance(prop, str):
                    raise OpenApiError(
                        "property_name_not_text",
                        f"components/schemas/{schema_name} : un nom de propriété est lu"
                        f" comme {prop!r} ({type(prop).__name__}), pas comme un texte ;"
                        " mettez-le entre guillemets",
                    )
        for value in node.values():
            _check_property_names(schema_name, value)
    elif isinstance(node, list):
        for item in node:
            _check_property_names(schema_name, item)


def _check_internal_refs(schemas: dict[str, Any]) -> None:
    """Refuse un contrat dont un `$ref` interne vise un objet de
    `components/schemas` absent (critère : référence vers un objet absent)."""
    for schema in schemas.values():
        for ref in _iter_refs(schema):
            if ref.startswith(_SCHEMA_REF_PREFIX):
                target = ref[len(_SCHEMA_REF_PREFIX) :]
                if target not in schemas:
                    raise OpenApiError("ref_missing", ref)


# Analyses retenues par empreinte du contenu (ticket cec00d29) : l'analyse avant dépôt
# passait trois fois par `analyze` (contrôle du dépôt, nom proposé, résumé), chaque fois
# avec un chargement complet. Par contenu et jamais par nom : deux brouillons peuvent
# porter deux contenus sous le même nom de version. Bornée : quelques Ko par entrée.
_ANALYSES: OrderedDict[bytes, Analysis | OpenApiError] = OrderedDict()
_ANALYSES_MAX = 128
# Les routes appellent `analyze` depuis des fils (`asyncio.to_thread`).
_ANALYSES_LOCK = threading.Lock()


def analyze(raw: bytes) -> Analysis:
    """Analyse un contrat déposé. Lève OpenApiError si le contrat est à refuser."""
    key = hashlib.sha256(raw).digest()
    with _ANALYSES_LOCK:
        found = _ANALYSES.get(key)
        if found is not None:
            _ANALYSES.move_to_end(key)
    if found is None:
        try:
            found = _analyze(raw)
        except OpenApiError as exc:
            found = exc
        with _ANALYSES_LOCK:
            _ANALYSES[key] = found
            while len(_ANALYSES) > _ANALYSES_MAX:
                _ANALYSES.popitem(last=False)
    if isinstance(found, OpenApiError):
        raise OpenApiError(found.code, found.detail)
    # Copie de la liste : un appelant qui la modifierait changerait l'analyse retenue.
    return replace(found, external_refs=list(found.external_refs))


def _analyze(raw: bytes) -> Analysis:
    doc = load_document(raw)
    schemas = _schemas(doc)
    _check_schema_names(schemas)
    _check_internal_refs(schemas)
    raw_info = doc.get("info")
    info: dict[str, Any] = raw_info if isinstance(raw_info, dict) else {}
    return Analysis(
        openapi=str(doc.get("openapi", "")),
        title=str(info.get("title", "")),
        declared_version=str(info.get("version", "")),
        schema_count=len(schemas),
        operation_count=len(_operations(doc)),
        external_refs=_external_refs(schemas),
    )


_SWAGGER_REF_PREFIX = "#/definitions/"


def analyze_swagger(raw: bytes) -> Analysis:
    """Analyse un contrat Swagger 2.0. L'espace Contrats et la collecte ne le prennent
    pas en charge ; les contrats d'import l'acceptent (ticket 7b164d3f : « OpenAPI
    (3.x, Swagger 2.0) »). Lève OpenApiError : `yaml_invalid`, `not_openapi` (pas un
    Swagger 2.x), `ref_missing` (un `$ref` vise une définition absente)."""
    try:
        doc = load_yaml(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise OpenApiError("yaml_invalid") from exc
    if not isinstance(doc, dict) or not str(doc.get("swagger", "")).startswith("2."):
        raise OpenApiError("not_openapi")
    raw_definitions = doc.get("definitions")
    definitions: dict[str, Any] = raw_definitions if isinstance(raw_definitions, dict) else {}
    for schema in definitions.values():
        for ref in _iter_refs(schema):
            if (
                ref.startswith(_SWAGGER_REF_PREFIX)
                and ref[len(_SWAGGER_REF_PREFIX) :] not in definitions
            ):
                raise OpenApiError("ref_missing", ref)
    raw_info = doc.get("info")
    info: dict[str, Any] = raw_info if isinstance(raw_info, dict) else {}
    return Analysis(
        openapi=str(doc.get("swagger", "")),
        title=str(info.get("title", "")),
        declared_version=str(info.get("version", "")),
        schema_count=len(definitions),
        operation_count=len(_operations(doc)),
    )


def _dest_name(version: str, schema_name: str) -> str:
    """Nom du fichier schéma dans `raw/`, préfixé par la version du contrat."""
    return schema_file(f"{_slug(version)}-{_slug(schema_name)}")


def _convert(node: Any, *, major: str, version: str, names: set[str]) -> Any:
    """Convertit récursivement un nœud OpenAPI en JSON Schema 2020-12.

    - OpenAPI 3.1 est déjà du JSON Schema 2020-12 : on ne touche qu'aux `$ref`.
    - OpenAPI 3.0 : `nullable`, `example`, `exclusiveMinimum/Maximum` booléens.
    - `$ref` interne `#/components/schemas/X` → `$ref` vers le fichier généré de X.
    - `$ref` externe → non suivi, remplacé par `x-unresolved-type`.
    """
    if isinstance(node, list):
        return [_convert(item, major=major, version=version, names=names) for item in node]
    if not isinstance(node, dict):
        return node

    ref = node.get("$ref")
    if isinstance(ref, str):
        rest = {k: v for k, v in node.items() if k != "$ref"}
        ref_nullable = major == "3.0" and rest.pop("nullable", None) is True
        converted_rest = _convert(rest, major=major, version=version, names=names)
        if ref.startswith(_SCHEMA_REF_PREFIX) and ref[len(_SCHEMA_REF_PREFIX) :] in names:
            ref_node: dict[str, Any] = {"$ref": _dest_name(version, ref[len(_SCHEMA_REF_PREFIX) :])}
        else:
            # Objet absent, référence interne hors components/schemas, ou référence
            # externe (autre fichier / URL) : non suivie.
            ref_node = {"x-unresolved-type": ref}
        merged = {**ref_node, **converted_rest}
        return {"anyOf": [merged, {"type": "null"}]} if ref_nullable else merged

    skip: set[str] = set()
    override: dict[str, Any] = {}
    nullable = major == "3.0" and node.get("nullable") is True
    if major == "3.0":
        skip.add("nullable")
        for ex_key, bound in (("exclusiveMinimum", "minimum"), ("exclusiveMaximum", "maximum")):
            ex = node.get(ex_key)
            if isinstance(ex, bool):
                if ex and bound in node:
                    # Forme booléenne 3.0 → forme numérique 2020-12.
                    override[ex_key] = node[bound]
                    skip.add(bound)
                else:
                    skip.add(ex_key)
    # `example` (singulier, OpenAPI) → `examples` (standard 2020-12), quel que soit
    # le major, pour rester conforme aux conventions.
    if "example" in node:
        override["examples"] = [node["example"]]
        skip.add("example")

    out: dict[str, Any] = {}
    for key, value in node.items():
        if key in skip:
            continue
        source = override[key] if key in override else value
        out[_norm_key(key)] = _convert_value(key, source, major=major, version=version, names=names)
    for key, value in override.items():
        out.setdefault(_norm_key(key), value)

    if nullable:
        out = _apply_null(out)
    return out


# Positions de (sous-)schémas, pour descendre sans toucher aux noms de propriétés
# ni aux valeurs de données (enum, const, type, required…).
_SCHEMA_VALUE = (
    "items",
    "additionalProperties",
    "not",
    "if",
    "then",
    "else",
    "contains",
    "propertyNames",
    "unevaluatedItems",
    "unevaluatedProperties",
    "contentSchema",
)
_SCHEMA_LIST = ("allOf", "anyOf", "oneOf", "prefixItems")
_SCHEMA_MAP = ("properties", "patternProperties", "$defs", "dependentSchemas")


def _convert_value(key: str, value: Any, *, major: str, version: str, names: set[str]) -> Any:
    """Transforme la valeur d'une clef selon sa position : sous-schéma, liste de
    sous-schémas, carte nom→sous-schéma, ou donnée (laissée telle quelle)."""
    if key in _SCHEMA_MAP and isinstance(value, dict):
        return {
            name: _convert(sub, major=major, version=version, names=names)
            for name, sub in value.items()
        }
    if key in _SCHEMA_LIST and isinstance(value, list):
        return [_convert(item, major=major, version=version, names=names) for item in value]
    if key in _SCHEMA_VALUE:
        return _convert(value, major=major, version=version, names=names)
    # Donnée (type, enum, required, examples…) ou clef inconnue : valeur gardée.
    return value


def _norm_key(key: str) -> str:
    """Toute clef non standard (ni mot-clef 2020-12, ni `$`, ni `x-`) — p. ex.
    `discriminator`, `xml` — est préfixée `x-` pour respecter les conventions."""
    if key in STANDARD_KEYWORDS or key.startswith(("$", "x-")):
        return key
    return f"x-{key}"


def _apply_null(schema: dict[str, Any]) -> dict[str, Any]:
    """Rend un schéma 3.0 `nullable` admettant `null` en 2020-12."""
    node_type = schema.get("type")
    if isinstance(node_type, str):
        return {**schema, "type": [node_type, "null"]}
    if isinstance(node_type, list):
        if "null" not in node_type:
            return {**schema, "type": [*node_type, "null"]}
        return schema
    # Pas de `type` explicite (p. ex. un `$ref` déjà transformé, un `allOf`) :
    # on autorise `null` par une alternative.
    return {"anyOf": [schema, {"type": "null"}]}


def repo_prefix(path: str, declared_version: str) -> str:
    """Préfixe des schémas d'un contrat trouvé dans un dépôt : son chemin (sans
    extension) et sa version déclarée. Ticket 56be38c6 : deux contrats qui
    définissent chacun `Commande` doivent donner deux schémas distincts — dans un
    dépôt, deux `openapi.yaml` de dossiers différents sont courants, le nom de
    fichier seul (identité des contrats déposés) ne suffit donc pas."""
    stem = str(PurePosixPath(path).with_suffix(""))
    version = _slug(declared_version) if declared_version.strip() else ""
    return f"{_slug(stem)}-{version}" if version else _slug(stem)


def path_prefix(path: str) -> str:
    """Préfixe des schémas d'un contrat sans version déclarée (GraphQL, WSDL — ticket
    e98c93a1) : son chemin complet, extension comprise. Un `schema.graphql` et son
    introspection `schema.json` voisins, ou un `commandes.graphql` et un
    `commandes.wsdl`, donnent ainsi des schémas distincts."""
    return _slug(path)


def _schema_version(filename: str, doc: dict[str, Any]) -> str:
    """Préfixe d'identité des schémas d'un contrat (voir `_contract_schemas`)."""
    raw_info = doc.get("info")
    declared = str(raw_info.get("version", "")) if isinstance(raw_info, dict) else ""
    return repo_prefix(filename, declared)


def schema_files_of(filename: str, doc: dict[str, Any]) -> dict[str, str]:
    """Nom d'objet de `components/schemas` → fichier schéma découpé dans `raw/`
    (ticket e79d008f : la vue du contrat complet ouvre ses objets)."""
    version = _schema_version(filename, doc)
    return {name: _dest_name(version, name) for name in _schemas(doc)}


def _valid_contract(filename: str, raw: bytes) -> dict[str, Any] | None:
    """Document chargé si le contrat est collectable (mêmes refus que
    `_contract_schemas`), None sinon."""
    try:
        doc = load_document(raw)
        _check_schema_names(_schemas(doc))
        _check_internal_refs(_schemas(doc))
    except OpenApiError:
        return None
    return doc


def _contract_schemas(filename: str, raw: bytes) -> list[ParsedObject]:
    """Les schémas tirés d'un contrat d'un dépôt, identifiés par son chemin et son
    `info.version` (`repo_prefix`)."""
    try:
        doc = load_document(raw)
    except OpenApiError as exc:
        raise ParserError("syntax", exc.detail or exc.code) from exc
    # Une référence interne vers un objet absent rend le contrat mal formé, comme
    # dans « Rechercher les contrats » : il est signalé, pas collecté à moitié.
    try:
        _check_schema_names(_schemas(doc))
        _check_internal_refs(_schemas(doc))
    except OpenApiError as exc:
        raise ParserError("syntax", f"{exc.code}: {exc.detail}") from exc
    version = _schema_version(filename, doc)
    major = _major(doc)
    schemas = _schemas(doc)
    names = set(schemas)

    used_by: dict[str, list[str]] = {}
    for label, referenced in _operations(doc):
        for name in referenced:
            used_by.setdefault(name, []).append(label)

    objects: list[ParsedObject] = []
    for name in sorted(schemas):
        body = _convert(schemas[name], major=major, version=version, names=names)
        if not isinstance(body, dict):
            body = {"allOf": [body]}
        body["$id"] = _dest_name(version, name)
        body["x-source"] = {"file": filename, "pointer": f"{_SCHEMA_REF_PREFIX}{name}"}
        if name in used_by:
            body["x-used-by"] = sorted(used_by[name])
        objects.append(
            ParsedObject(
                key=f"{_slug(version)}-{_slug(name)}",
                sources=[filename],
                schema=dump_schema(body),
            )
        )
    return objects


class OpenApiParser:
    """Parseur `openapi` d'une source Git (ticket 56be38c6) : choisi dans le manifeste à
    côté des parseurs de code, il cherche les contrats parmi les YAML / JSON du dépôt,
    les reconnaît par leur contenu (`claims`), les identifie par leur chemin et leur
    version, et tire un schéma par objet de `components/schemas`, converti en JSON
    Schema 2020-12 et marqué de son origine. Le dépôt de contrats se fait dans
    l'espace Contrats et ne produit rien dans raw (ticket e3ea0336)."""

    id = OPENAPI_PARSER_ID
    version = OPENAPI_PARSER_VERSION
    label = "Contrats OpenAPI"
    cible = CIBLE_RAW

    def globs(self) -> list[str]:
        return list(_REPO_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def run(self, context: PluginContext) -> PluginResult:
        # Import tardif : évite un cycle base ← collect_core ← openapi.
        from ossie_studio.parsers.openapi_full import CONTRACTS_INDEX, full_contract_actions
        from ossie_studio.sources.collect_core import schema_plugin_run

        result = schema_plugin_run(context, self)
        # Ticket e79d008f : à côté du découpage, la copie intégrale de chaque
        # contrat valide (`contrat.full.openapi.yaml`). Hors du moteur
        # incrémental : le nom d'une copie dépend des autres contrats du dossier.
        contracts: dict[str, tuple[bytes, dict[str, Any]]] = {}
        for path, raw in context.contents.items():
            if not (self.handles(path) and self.claims(path, raw)):
                continue
            doc = _valid_contract(path, raw)
            if doc is not None:
                contracts[path] = (raw, doc)
        writes, deletes = full_contract_actions(contracts, context.raw.read_index(CONTRACTS_INDEX))
        result.writes.extend(writes)
        result.deletes.extend(deletes)
        return result

    def handles(self, path: str) -> bool:
        return matches_globs(self.globs(), path.lower())

    def claims(self, path: str, content: bytes) -> bool:
        """Reconnaissance par contenu (voir `claims` du socle) : seuls les contrats
        OpenAPI 3.x sont pris ; les autres YAML / JSON et les Swagger 2.0 restent
        « ignorés », sans erreur."""
        return sniff_contract(path, content) == CONTRACT_OPENAPI

    def parse(self, files: dict[str, bytes]) -> list[ParsedObject]:
        objects: list[ParsedObject] = []
        for filename, raw in sorted(files.items()):
            objects.extend(_contract_schemas(filename, raw))
        return objects
