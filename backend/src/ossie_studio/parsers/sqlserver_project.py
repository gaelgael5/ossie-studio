"""Parseur `sqlserver-projet` : lit les fichiers `.sql` d'un projet de base de
données SQL Server (ceux qui servent à construire le DACPAC), **pas** le `.dacpac`
compilé. Produit un schéma par table et par vue (même forme que l'extracteur de
catalogue SQL Server), et un schéma à part par colonne JSON décrite par un
fichier `*.schema.json` lié par convention de nommage.

Cartographie applicative (ticket 30c55418) : chaque `.sqlproj` donne aussi un
**objet module** (nature `sql`, langage `tsql`, dépendances par `ProjectReference`),
et les procédures stockées et fonctions T-SQL deviennent les **fonctions** du
module — notées par fichier d'origine dans l'index `functions-sqlserver-projet.yaml`,
rangées par le socle dans le `.extend.yaml` du module. Seul leur en-tête est lu
(`parsers.tsql_routines`) ; une procédure illisible est signalée, les autres sont
écrites.

Analyse T-SQL par **sqlglot** (dialecte tsql, épinglé — sa version entre dans la
version du parseur). Jamais de DacFx/ScriptDom ni de dépendance .NET ; jamais
d'exécution. Incrémentalité : le parseur tient son propre index et reconstruit
tout le projet dès qu'un de ses fichiers change (regroupement d'objets sur
plusieurs fichiers mal servi par le moteur générique).
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from dataclasses import dataclass, field
from importlib.metadata import version as _pkg_version
from typing import Any
from xml.etree.ElementTree import ParseError

import sqlglot
import structlog
import yaml
from defusedxml import ElementTree as DefusedET  # type: ignore[import-untyped]
from sqlglot import exp

from ossie_studio import linear_re
from ossie_studio.databases.sqlserver_types import type_fragment
from ossie_studio.parsers.application import module_key, module_schema
from ossie_studio.parsers.base import (
    CIBLE_RAW,
    STATUT_ERREUR,
    STATUT_IGNORE,
    STATUT_INCHANGE,
    STATUT_TRAITE,
    OutputAction,
    PluginContext,
    PluginError,
    PluginParam,
    PluginResult,
    matches_globs,
)
from ossie_studio.parsers.conventions import dump_schema, is_schema_name, schema_file
from ossie_studio.parsers.graphql import TOO_DEEP
from ossie_studio.parsers.tsql_routines import (
    FUNCTION,
    TABLE,
    Routine,
    RoutineError,
    is_routine,
    read_routine,
)

log = structlog.get_logger(__name__)

_PARSER_ID = "sqlserver-projet"
_GLOBS = ["**/*.sql", "**/*.sqlproj", "**/*.schema.json"]
_INDEX_NAME = f"manifest-{_PARSER_ID}.yaml"
# Procédures et fonctions par fichier d'origine, rangées par le socle dans le
# `.extend.yaml` du module (sources.module_functions).
FUNCTIONS_INDEX = f"functions-{_PARSER_ID}.yaml"
_FUNCTIONS_VERSION = 1
LANGUAGE = "tsql"
SQL_NATURE = "sql"
# Causes d'erreur (ticket 1986dd5d). `key_collision` est celle de `run_collection`
# (`sources.collect_core.KEY_COLLISION`), recopiée : ce module ne dépend pas du socle.
KEY_COLLISION = "key_collision"
DUPLICATE = "sql_object_duplicate"
_DSP = re.compile(r"\.(Sql\w*?)DatabaseSchemaProvider", re.IGNORECASE)
_SLUG = re.compile(r"[^a-zA-Z0-9]+")

# `[schéma.]table.colonne.schema.json` (insensible à la casse). Un simple
# `nom.schema.json` (parseur de démo) ne correspond pas : il faut table.colonne.
_SCHEMA_JSON_RE = re.compile(
    r"^(?:(?P<schema>[^.]+)\.)?(?P<table>[^.]+)\.(?P<col>[^.]+)\.schema\.json$", re.IGNORECASE
)
_GO_RE = re.compile(r"^\s*GO\s*(--.*)?$", re.IGNORECASE)
# Le type tel qu'écrit, lu juste après le nom d'une colonne (`_raw_type`) : un mot, et
# ses arguments entre parenthèses s'il en a (`decimal(10, 2)`, `nvarchar(max)`).
_RAW_TYPE_RE = re.compile(r"\s+(\w+(?:\s*\([^)]*\))?)")
# `ALTER TABLE t [WITH CHECK|NOCHECK] CHECK|NOCHECK CONSTRAINT c`, que SSDT écrit après
# chaque clef étrangère : sqlglot ne le connaît pas et le rend en `Command`. Il n'active
# ou ne suspend qu'une contrainte déjà lue : ignoré sans note (ticket aeaf6ab4). Ancré sur
# toute l'instruction : sans point-virgule, sqlglot range l'ordre suivant dans le même
# `Command`, et ce `CREATE TABLE` perdu doit rester signalé.
_SQL_NAME = r"""(?:\[[^\]]*\]|"[^"]*"|[\w@#$]+)"""
# RE2, en temps linéaire : ce motif revient en arrière sur un ordre piégé (ticket 4c75c5fa,
# voir `linear_re`).
_CONSTRAINT_TOGGLE_RE = linear_re.compile(
    rf"^\s*TABLE\s+{_SQL_NAME}(?:\s*\.\s*{_SQL_NAME})*\s+(?:WITH\s+(?:NO)?CHECK\s+)?"
    rf"(?:NO)?CHECK\s+CONSTRAINT\s+(?:ALL|{_SQL_NAME}(?:\s*,\s*{_SQL_NAME})*)\s*;?\s*$",
    ignore_case=True,
    text_classes=True,
)

# Ordres connus mais sans intérêt pour les schémas (ignorés sans signalement).
_IGNORABLE = tuple(
    t
    for t in (
        getattr(exp, name, None)
        for name in (
            "Grant",
            "Insert",
            "Delete",
            "Update",
            "Merge",
            "Drop",
            "Set",
            "Use",
            "Comment",
        )
    )
    if t is not None
)


def _slug(name: str) -> str:
    return _SLUG.sub("-", name).strip("-").lower() or "objet"


def _strip_ident(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] in '["' and value[-1] in ']"':
        return value[1:-1]
    return value


def _checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _decode_text(data: bytes) -> str:
    """Texte d'un `.sql` ou `.sqlproj` selon l'encodage qu'a choisi l'outil de
    Microsoft (ticket 5e7bcf8f) : marque UTF-8 (Visual Studio), marque UTF-16
    (SSMS), UTF-8 sans marque, puis Windows-1252.

    Jamais `decode("utf-8", "replace")` : la marque restait en tête du premier ordre
    (fichier déclaré illisible) et chaque lettre accentuée devenait `�` sans le
    dire. Windows-1252 en repli, comme `imports.engine.detect_encoding`, parce que
    c'est l'encodage des anciens fichiers SQL Server en Europe de l'Ouest."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass  # UTF-16 tronqué : le repli rend un texte que sqlglot signalera
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        # Cinq octets n'ont pas de caractère en Windows-1252 : latin-1, qui décode
        # tout, évite de rejeter le fichier pour un octet de contrôle isolé.
        try:
            return data.decode("cp1252")
        except UnicodeDecodeError:
            return data.decode("latin-1")


# --- Analyse T-SQL -----------------------------------------------------------


def split_batches(text: str) -> list[tuple[str, int]]:
    """Découpe un fichier `.sql` sur les séparateurs `GO` (sqlglot ne les lit pas).
    Rend (texte du lot, ligne de début 1-indexée)."""
    batches: list[tuple[str, int]] = []
    current: list[str] = []
    start = 1
    for i, line in enumerate(text.splitlines(), start=1):
        if _GO_RE.match(line):
            if current:
                batches.append(("\n".join(current), start))
            current = []
            start = i + 1
        else:
            if not current:
                start = i
            current.append(line)
    if current:
        batches.append(("\n".join(current), start))
    return batches


def parse_type(raw: str) -> tuple[str, int | None, int | None, int | None]:
    """(base, max_len, precision, scale) depuis un type tel qu'écrit."""
    match = re.match(r"\s*\[?(?P<base>\w+)\]?\s*(?:\((?P<args>[^)]*)\))?", raw)
    if match is None:
        return raw.strip().lower(), None, None, None
    base = match.group("base").lower()
    args = (match.group("args") or "").strip()
    if not args:
        return base, None, None, None
    parts = [p.strip() for p in args.split(",")]
    if base in ("decimal", "numeric"):
        precision = int(parts[0]) if parts[0].isdigit() else None
        scale = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        return base, None, precision, scale
    if parts[0].lower() == "max":
        return base, -1, None, None
    return base, (int(parts[0]) if parts[0].isdigit() else None), None, None


def _raw_type(batch: str, cd: exp.ColumnDef) -> str:
    """Type **tel qu'écrit** d'une colonne, lu dans sa définition (sqlglot réécrit
    certains types : decimal→numeric, real→float, ntext→varchar(max)).

    Le texte lu commence juste après le nom de la colonne, à la position que sqlglot
    donne pour ce nom dans le lot. Chercher le nom dans tout le lot prenait sa première
    occurrence, qui n'est pas forcément la définition : un commentaire, le type d'une
    autre colonne (`[CreeLe] DATE NOT NULL` lu pour la colonne `Date` donnait `NOT`,
    ticket 286b7d33). Et chaque colonne relisait le lot depuis le début : le temps
    croissait comme le carré du nombre de colonnes (ticket 7161fe54). La lecture est
    maintenant locale : sur un lot, le total reste proportionnel à sa taille.

    Rend "" (le type lu par sqlglot sert alors) quand la position manque, quand le
    texte à cette position n'est pas le nom de la colonne, ou quand ce qui suit n'est
    pas un type d'un seul mot : commentaire, type entre crochets, type qualifié par
    un schéma (`dbo.Telephone`)."""
    ident = cd.this
    meta = ident.meta if isinstance(ident, exp.Identifier) else {}
    start, end = meta.get("start"), meta.get("end")
    if not isinstance(start, int) or not isinstance(end, int):
        return ""
    if _strip_ident(batch[start : end + 1]) != ident.name:
        return ""
    match = _RAW_TYPE_RE.match(batch, end + 1)
    if match is None or batch.startswith(".", match.end()):
        return ""
    return match.group(1).strip()


def _is_constraint_toggle(expr: exp.Expression) -> bool:
    if not isinstance(expr, exp.Command) or str(expr.this).upper() != "ALTER":
        return False
    return bool(_CONSTRAINT_TOGGLE_RE.match(str(expr.expression or "")))


@dataclass
class _Obj:
    schema: str
    name: str
    kind: str  # table | view
    columns: dict[str, dict[str, Any]] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)
    required: set[str] = field(default_factory=set)
    primary_key: list[str] = field(default_factory=list)
    unique_keys: list[list[str]] = field(default_factory=list)
    foreign_keys: list[dict[str, Any]] = field(default_factory=list)
    description: str = ""
    col_desc: dict[str, str] = field(default_factory=dict)
    sources: list[dict[str, Any]] = field(default_factory=list)
    # Chaque `CREATE TABLE` / `CREATE VIEW` de l'objet (fichier, ligne) : plus d'un dans
    # un projet est une erreur, plus une fusion (ticket 1986dd5d, critère 5).
    created: list[tuple[str, int]] = field(default_factory=list)

    def add_col(self, name: str, fragment: dict[str, Any]) -> None:
        if name not in self.columns:
            self.order.append(name)
        self.columns[name] = fragment


def _obj_key(schema: str, name: str) -> tuple[str, str]:
    return (schema.lower(), name.lower())


def _table_ident(node: exp.Expression) -> tuple[str, str]:
    table = node.this if isinstance(node, exp.Schema) else node
    if isinstance(table, exp.Table):
        return (table.db or "dbo") or "dbo", table.name
    return "dbo", node.name


# RE2, en temps linéaire : ce motif revient en arrière sur un nom piégé (ticket 4c75c5fa,
# voir `linear_re`).
_COLUMN_LIST = linear_re.compile(r"\(([^)]*)\)")


def _column_names(node: exp.Expression) -> list[str]:
    text = node.sql(dialect="tsql")
    match = _COLUMN_LIST.search(text)
    if match is None:
        return []
    return [_strip_ident(p) for p in match.group(1).split(",") if p.strip()]


def _key_names(node: exp.Expression) -> list[str]:
    """Colonnes d'une clé lues dans l'arbre sqlglot (ticket f3b6c7e1).

    Le découpage du texte régénéré (`_column_names`) rendait `[Id] ASC` pour une
    colonne ordonnée et coupait `[Montant (HT)]` à la première parenthèse : l'arbre
    porte le nom exact, sans crochets, sans ASC/DESC ni option WITH. Repli sur le
    texte seulement quand l'arbre n'a pas la forme attendue."""
    items: Any = node.expressions if isinstance(node, exp.PrimaryKey) else node.this
    if isinstance(items, exp.Schema):
        items = items.expressions
    elif isinstance(items, (exp.ClusteredColumnConstraint, exp.NonClusteredColumnConstraint)):
        items = items.this
    names: list[str] = []
    for item in items if isinstance(items, list) else []:
        target = item.this if isinstance(item, exp.Ordered) else item
        if isinstance(target, (exp.Column, exp.Identifier)) and target.name:
            names.append(target.name)
    return names or _column_names(node)


def _handle_table(
    create: exp.Create, batch: str, file: str, line: int, objs: dict[tuple[str, str], _Obj]
) -> None:
    schema_node = create.this
    schema, name = _table_ident(schema_node)
    key = _obj_key(schema, name)
    obj = objs.setdefault(key, _Obj(schema=schema, name=name, kind="table"))
    obj.kind = "table"
    obj.sources.append({"file": file, "line": line})
    obj.created.append((file, line))
    definitions = schema_node.expressions if isinstance(schema_node, exp.Schema) else []
    for item in definitions:
        if isinstance(item, exp.ColumnDef):
            _handle_column(item, batch, obj)
        elif isinstance(item, exp.Constraint):
            _handle_table_constraint(item, obj)
        elif isinstance(item, exp.PrimaryKey):
            obj.primary_key = _key_names(item)
        elif isinstance(item, exp.ForeignKey):
            _add_fk(item, obj)


def _handle_column(cd: exp.ColumnDef, batch: str, obj: _Obj) -> None:
    name = cd.name
    nullable = True
    default = None
    identity = False
    computed = None
    for c in cd.constraints:
        kind = c.kind
        if isinstance(kind, exp.NotNullColumnConstraint):
            nullable = bool(kind.args.get("allow_null"))
        elif isinstance(kind, exp.GeneratedAsIdentityColumnConstraint):
            identity = True
        elif isinstance(kind, exp.ComputedColumnConstraint):
            computed = kind.this.sql(dialect="tsql") if kind.this else ""
        elif isinstance(kind, exp.DefaultColumnConstraint):
            default = kind.this.sql(dialect="tsql") if kind.this else None
        elif isinstance(kind, exp.PrimaryKeyColumnConstraint):
            obj.primary_key = [name]
        elif isinstance(kind, exp.UniqueColumnConstraint):
            obj.unique_keys.append([name])
        elif isinstance(kind, exp.Reference):
            _add_column_fk(name, kind, obj)
    if computed is not None:
        fragment: dict[str, Any] = {"x-computed": computed}
    else:
        raw = _raw_type(batch, cd) or (cd.kind.sql(dialect="tsql").lower() if cd.kind else "")
        base, max_len, precision, scale = parse_type(raw)
        fragment = type_fragment(base, max_len, precision, scale, raw=raw or None)
        if identity:
            fragment["x-identity"] = True
        if not nullable:
            obj.required.add(name)
    if default is not None:
        fragment["x-default"] = default
    obj.add_col(name, fragment)


def _handle_table_constraint(cons: exp.Constraint, obj: _Obj) -> None:
    parts = cons.expressions
    for part in parts:
        if isinstance(part, exp.PrimaryKey):
            obj.primary_key = _key_names(part)
        elif isinstance(part, exp.PrimaryKeyColumnConstraint):
            # Ticket f3b6c7e1 : « PRIMARY KEY [NON]CLUSTERED (…) », forme de SSDT et
            # SSMS, arrive en deux nœuds frères ; les colonnes sont dans le second.
            index = next(
                (
                    p
                    for p in parts
                    if isinstance(
                        p, (exp.ClusteredColumnConstraint, exp.NonClusteredColumnConstraint)
                    )
                ),
                None,
            )
            if index is not None:
                obj.primary_key = _key_names(index)
        elif isinstance(part, exp.ForeignKey):
            _add_fk(part, obj)
        elif isinstance(part, exp.UniqueColumnConstraint):
            obj.unique_keys.append(_key_names(part))


def _add_fk(fk: exp.ForeignKey, obj: _Obj) -> None:
    cols = _column_names(fk)
    ref = fk.args.get("reference")
    ref_schema, ref_object, ref_cols = _reference_target(ref)
    obj.foreign_keys.append(
        {
            "columns": cols,
            "ref_schema": ref_schema,
            "ref_object": ref_object,
            "ref_columns": ref_cols,
            "enforced": True,
        }
    )


def _add_column_fk(col: str, ref: exp.Reference, obj: _Obj) -> None:
    ref_schema, ref_object, ref_cols = _reference_target(ref)
    obj.foreign_keys.append(
        {
            "columns": [col],
            "ref_schema": ref_schema,
            "ref_object": ref_object,
            "ref_columns": ref_cols or [col],
            "enforced": True,
        }
    )


def _reference_target(ref: exp.Expression | None) -> tuple[str, str, list[str]]:
    if ref is None:
        return "dbo", "", []
    table = ref.find(exp.Table)
    ref_schema = (table.db or "dbo") if table else "dbo"
    ref_table = table.name if table else ""
    ref_cols = [_strip_ident(c) for c in _column_names(ref)]
    return ref_schema or "dbo", ref_table, ref_cols


def _handle_view(
    create: exp.Create, file: str, line: int, objs: dict[tuple[str, str], _Obj]
) -> None:
    schema, name = _table_ident(create.this)
    key = _obj_key(schema, name)
    obj = objs.setdefault(key, _Obj(schema=schema, name=name, kind="view"))
    obj.kind = "view"
    obj.sources.append({"file": file, "line": line})
    obj.created.append((file, line))
    select = create.expression
    if not isinstance(select, exp.Select):
        return
    aliases = _from_aliases(select)
    for proj in select.expressions:
        out_name = proj.alias_or_name
        inner = proj.this if isinstance(proj, exp.Alias) else proj
        if isinstance(inner, exp.Column):
            src_table = aliases.get((inner.table or "").lower())
            if src_table is None and len(aliases) == 1:
                src_table = next(iter(aliases.values()))
            if src_table is not None:
                derived = f"{src_table[0]}.{src_table[1]}.{inner.name}"
            else:
                derived = f"{inner.table}.{inner.name}" if inner.table else inner.name
            obj.add_col(out_name, {"x-derived-from": derived})
        else:
            obj.add_col(out_name, {"x-expression": inner.sql(dialect="tsql")})


def _from_aliases(select: exp.Select) -> dict[str, tuple[str, str]]:
    aliases: dict[str, tuple[str, str]] = {}
    sources: list[exp.Expression] = []
    from_ = select.args.get("from_") or select.find(exp.From)
    if isinstance(from_, exp.From):
        sources.append(from_.this)
    for join in select.args.get("joins") or []:
        sources.append(join.this)
    for src in sources:
        if isinstance(src, exp.Table):
            schema = (src.db or "dbo") or "dbo"
            alias = src.alias or src.name
            aliases[alias.lower()] = (schema, src.name)
    return aliases


def _handle_alter(
    alter: exp.Alter, file: str, line: int, objs: dict[tuple[str, str], _Obj]
) -> None:
    table = alter.this
    if not isinstance(table, exp.Table):
        return
    schema = (table.db or "dbo") or "dbo"
    key = _obj_key(schema, table.name)
    obj = objs.setdefault(key, _Obj(schema=schema, name=table.name, kind="table"))
    obj.sources.append({"file": file, "line": line})
    for action in alter.args.get("actions") or []:
        constraints = action.args.get("expressions") if hasattr(action, "args") else None
        for cons in constraints or []:
            if isinstance(cons, exp.Constraint):
                _handle_table_constraint(cons, obj)
            elif isinstance(cons, exp.PrimaryKey):
                obj.primary_key = _key_names(cons)
            elif isinstance(cons, exp.ForeignKey):
                _add_fk(cons, obj)


def _handle_extended_property(
    exe: exp.Execute, file: str, line: int, objs: dict[tuple[str, str], _Obj]
) -> None:
    proc = exe.this.sql(dialect="tsql").lower() if exe.this else ""
    if "sp_addextendedproperty" not in proc:
        return
    args: dict[str, str] = {}
    for a in exe.expressions:
        if isinstance(a, exp.EQ) and isinstance(a.this, exp.Parameter):
            args[a.this.name.lower()] = _literal(a.expression)
    if args.get("name", "").lower() != "ms_description":
        return
    value = args.get("value", "")
    level1type = args.get("level1type", "").lower()
    if level1type not in ("table", "view"):
        return
    schema = args.get("level0name") or "dbo"
    table = args.get("level1name", "")
    key = _obj_key(schema, table)
    obj = objs.get(key)
    if obj is None:
        return
    obj.sources.append({"file": file, "line": line})
    if args.get("level2type", "").lower() == "column" and args.get("level2name"):
        obj.col_desc[args["level2name"]] = value
    else:
        obj.description = value


def _literal(node: exp.Expression | None) -> str:
    if node is None:
        return ""
    return node.name if node.name else _strip_ident(node.sql(dialect="tsql"))


# --- .sqlproj ----------------------------------------------------------------


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _is_sdk_project(root: Any) -> bool:
    """Format SDK (ticket 878222ee) : attribut `Sdk` de `<Project>`, mais aussi
    élément `<Sdk Name="…"/>` (forme de la documentation Microsoft) ou
    `<Import Sdk="…"/>` ; seul l'attribut était reconnu, et le projet perdait
    alors tous ses fichiers, faute de `Build Include`."""
    if root.get("Sdk"):
        return True
    for item in root.iter():
        tag = _local_name(item.tag)
        if (tag == "Sdk" and item.get("Name")) or (tag == "Import" and item.get("Sdk")):
            return True
    return False


_GLOB_TOKEN = re.compile(r"(\*\*/|\*\*|\*|\?)")
# RE2 lit de l'UTF-8 : les octets d'un nom de fichier hors UTF-8, que Python garde sous
# U+DC80 à U+DCFF, sont lus à la place comme des caractères privés, un pour un, dans le
# motif comme dans le chemin.
_UNDECODABLE = {code: code - 0xDC80 + 0xF700 for code in range(0xDC80, 0xDD00)}


def _match_include(pattern: str, all_sql: set[str]) -> set[str]:
    """Les `.sql` du dépôt que désigne une valeur `Include` / `Remove` (ticket
    878222ee). Sans casse : ces projets sont écrits sous Windows, où `DBO\\tables`
    et `dbo/Tables` sont le même dossier. Motifs MSBuild : `**` = tout sous-dossier,
    `*` et `?` dans un seul nom. Le motif vient du fichier projet : il est lu par RE2, en
    temps linéaire (ticket 4c75c5fa, voir `linear_re`)."""
    if not _GLOB_TOKEN.search(pattern):
        if pattern in all_sql:
            return {pattern}
        low = pattern.lower()
        return {p for p in all_sql if p.lower() == low}
    parts = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    regex = "".join(
        parts.get(t) or linear_re.escape(t.translate(_UNDECODABLE))
        for t in _GLOB_TOKEN.split(pattern)
    )
    compiled = linear_re.compile(regex, ignore_case=True)
    return {p for p in all_sql if compiled.fullmatch(p.translate(_UNDECODABLE))}


def _items(value: str | None) -> list[str]:
    """Les éléments d'une valeur `Include` / `Remove` : MSBuild en permet plusieurs,
    séparés par `;` (ticket 28c3041c) ; les espaces autour et les vides sont ignorés."""
    return [part.strip() for part in (value or "").split(";") if part.strip()]


def sqlproj_includes(
    xml_text: str, proj_dir: str, all_sql: set[str], missing: list[str] | None = None
) -> set[str]:
    """Ensemble des `.sql` (chemins POSIX relatifs à la source) retenus par un
    `.sqlproj`. Format SDK : tous les `.sql` du projet sauf Build Remove / None ;
    ancien format : seuls les Build Include. `missing` reçoit les inclusions
    exactes qui ne désignent aucun fichier du dépôt."""
    root = DefusedET.fromstring(xml_text)
    sdk = _is_sdk_project(root)

    def rel(path: str) -> str:
        # `normpath` et non `lstrip("./")`, qui retirait aussi le `..` d'un fichier
        # partagé désigné par `..\Commun\T.sql` (ticket 878222ee).
        return posixpath.normpath(posixpath.join(proj_dir, path.replace("\\", "/")))

    build_include: set[str] = set()
    removed: set[str] = set()
    for item in root.iter():
        tag = _local_name(item.tag)
        inc = _items(item.get("Include"))
        rem = _items(item.get("Remove"))
        if tag == "Build" and inc:
            for one in inc:
                found = _match_include(rel(one), all_sql)
                build_include |= found
                # Une inclusion qui ne trouve rien était abandonnée sans message : la
                # personne doit distinguer « pas de table » de « tables non trouvées ».
                # Un motif sans résultat n'est pas une faute (dossier vide).
                if not found and missing is not None and not _GLOB_TOKEN.search(one):
                    if one.lower().endswith(".sql"):
                        missing.append(rel(one))
        elif tag == "Build" and rem:
            for one in rem:
                removed |= _match_include(rel(one), all_sql)
        elif tag == "None" and inc:
            for one in inc:
                removed |= _match_include(rel(one), all_sql)
    project_sql = {
        p for p in all_sql if not proj_dir or p == proj_dir or p.startswith(f"{proj_dir}/")
    }
    if sdk:
        return (project_sql | build_include) - removed
    return build_include


def sqlproj_module(proj_path: str, xml_text: str, known: set[str]) -> dict[str, Any]:
    """L'objet module d'un `.sqlproj` : nature `sql`, plateforme cible (`DSP`,
    ex. `Sql160`), dépendances = `ProjectReference` (chemins depuis la racine de
    la source ; reliées au module quand le projet est dans la source)."""
    root = DefusedET.fromstring(xml_text)
    folder = posixpath.dirname(proj_path)
    references: list[str] = []
    targets: list[str] = []
    for item in root.iter():
        tag = _local_name(item.tag)
        include = item.get("Include")
        if tag == "ProjectReference" and include:
            references.append(
                posixpath.normpath(posixpath.join(folder, include.replace("\\", "/")))
            )
        elif tag == "DSP" and item.text and (match := _DSP.search(item.text.strip())):
            targets.append(match.group(1))
    return module_schema(
        project=proj_path,
        name=posixpath.splitext(posixpath.basename(proj_path))[0],
        language=LANGUAGE,
        nature=SQL_NATURE,
        targets=targets,
        dependencies=references,
        known_projects=known,
    )


def routine_function(routine: Routine, path: str, batch_line: int) -> dict[str, Any]:
    """Une procédure ou une fonction T-SQL au format des fonctions de raw : nom
    qualifié, paramètres (type tel qu'écrit et sa forme JSON Schema), retour."""
    params: list[dict[str, Any]] = []
    for param in routine.parameters:
        entry: dict[str, Any] = {
            "name": param.name,
            "type": param.type,
            "schema": type_fragment(*parse_type(param.base), raw=param.base),
        }
        if param.optional:
            entry["optional"] = True
        params.append(entry)
    function: dict[str, Any] = {
        "name": routine.qualified,
        "visibility": "public",
        "annotations": [routine.kind.upper()],
        "source": {"file": path, "line": batch_line + routine.line - 1},
    }
    if params:
        function["parameters"] = params
    if routine.kind == FUNCTION and routine.returns:
        returns: dict[str, Any] = {"type": routine.returns}
        if routine.returns != TABLE:
            returns["schema"] = type_fragment(*parse_type(routine.returns), raw=routine.returns)
        function["returns"] = returns
    return function


# --- JSON Schema : conversion vers 2020-12 -----------------------------------


def convert_json_schema(data: Any) -> tuple[Any, list[str]]:
    """Convertit un JSON Schema (draft-07 / 2019-09) vers 2020-12 pour les
    mots-clefs courants. Rend (schéma converti, signaux). `$ref` interne conservée ;
    `$ref` externe → x-unresolved-type, signalée."""
    signals: list[str] = []

    def walk(node: Any) -> Any:
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "definitions":
                out["$defs"] = walk(value)
            elif key == "items" and isinstance(value, list):
                out["prefixItems"] = [walk(x) for x in value]
            elif key == "$ref" and isinstance(value, str):
                if value.startswith("#"):
                    # Référence interne conservée, repointée vers $defs.
                    out["$ref"] = value.replace("/definitions/", "/$defs/")
                else:
                    out["x-unresolved-type"] = value
                    signals.append("external_ref")
            else:
                out[key] = walk(value)
        return out

    return walk(data), signals


def _schema_json_target(filename: str) -> tuple[str, str, str] | None:
    match = _SCHEMA_JSON_RE.match(filename)
    if match is None:
        return None
    return (match.group("schema") or "dbo", match.group("table"), match.group("col"))


# --- Parseur -----------------------------------------------------------------


@dataclass
class _Plan:
    writes: dict[str, str] = field(default_factory=dict)
    statuses: dict[str, str] = field(default_factory=dict)
    errors: list[PluginError] = field(default_factory=list)
    # Procédures et fonctions par fichier d'origine (index des fonctions).
    routines: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    # Sorties non écrites cette fois pour cause d'erreur (doublon, clé en collision) :
    # celles de la collecte précédente restent, comme le fait `key_collision` dans
    # `run_collection` ; les retirer ferait disparaître l'objet le temps de corriger.
    kept: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class _Project:
    """Un `.sqlproj` et les `.sql` qu'il retient. `name` vide : source sans projet."""

    path: str
    name: str
    folder: str
    files: frozenset[str]

    def contains(self, path: str) -> bool:
        return not self.folder or path.startswith(f"{self.folder}/")

    def object_key(self, *parts: str) -> str:
        """Clé d'un objet du projet : **toujours** préfixée par le nom du projet
        (décision de Gael, ticket 1986dd5d) — `A/A.sqlproj`, `dbo.Client` →
        `a.dbo.client`. Deux projets d'une source sont deux bases : sans le préfixe,
        leurs tables homonymes étaient fondues en un objet aux colonnes mélangées.
        « Toujours », et non en cas d'homonymie seulement : la clé d'une table ne
        change pas le jour où un autre projet de la source en déclare une de même nom.
        Le nom du projet (celui du fichier, comme le module) et non son chemin : la
        clé reste lisible ; deux projets de même nom donnent `key_collision`.

        Chaque nom passe par `_slug` et les points qui les séparent sont gardés, comme
        pour les objets d'une base (décision de Gael du 11/12/2026, ticket 37a9e957) :
        `dbo.a_b` (`a.dbo.a-b`) et `dbo_a.b` (`a.dbo-a.b`) ne se confondent plus ; la
        casse (`dbo.Order`, `dbo.order`) reste une collision."""
        return ".".join(_slug(p) for p in (self.name, *parts) if p)


class SqlServerProjectParser:
    """Parseur de projet SQL Server (fichiers `.sql`). Tient son propre index et
    reconstruit tout le projet dès qu'un de ses fichiers change."""

    id = _PARSER_ID
    cible = CIBLE_RAW
    label = "Projet SQL Server"
    # 1.1 : `x-source` porte `file` / `line` (au lieu de `fichier` / `ligne`) ; le
    # changement de version force la régénération des schémas déjà collectés.
    # 1.2 : objet module par `.sqlproj`, procédures et fonctions (cartographie).
    # 1.3 : clé primaire « PRIMARY KEY CLUSTERED » lue (ticket f3b6c7e1), fichiers
    # UTF-8 avec marque, UTF-16 et Windows-1252 lus (ticket 5e7bcf8f), `.sqlproj` à
    # élément <Sdk>, motifs et casse différente (ticket 878222ee) ; les projets déjà
    # collectés sont relus pour retrouver ce qui manquait.
    # 1.4 : clés préfixées par le projet (ticket 1986dd5d, décision de Gael) : toutes
    # les tables et vues déjà collectées changent de clé, d'où la relecture.
    # 1.5 : `Include` / `Remove` à plusieurs éléments séparés par `;` (ticket
    # 28c3041c) ; les projets déjà collectés sont relus pour retrouver ces tables.
    # 1.6 : clés qui gardent les points entre projet, schéma et objet (ticket 37a9e957,
    # décision de Gael du 11/12/2026) : toutes les tables et vues changent de fichier.
    # 1.7 : le schéma SQL de chaque table et vue est écrit dans son schéma raw
    # (`x-db-schema`, ticket 2d89ce07, décision de Gael du 11/12/2026) : la règle de tri
    # « Schéma SQL » s'applique aux projets déjà collectés une fois relus.
    version = f"1.7-sqlglot{_pkg_version('sqlglot')}"

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return []

    def handles(self, path: str) -> bool:
        return matches_globs(_GLOBS, path)

    def run(self, context: PluginContext) -> PluginResult:
        contents = context.contents
        # Extension comparée sans casse (ticket ae2183f4) : `Client.SQL`, `Db.SQLPROJ`
        # viennent de Windows, où la casse des noms ne compte pas.
        sql_files = {p: c for p, c in contents.items() if p.lower().endswith(".sql")}
        proj_files = {p: c for p, c in contents.items() if p.lower().endswith(".sqlproj")}
        schema_jsons = {
            p: c
            for p, c in contents.items()
            if p.lower().endswith(".schema.json") and _schema_json_target(p.rsplit("/", 1)[-1])
        }
        previous = self._read_index(context)
        # Sans projet SQL, le parseur ne revendique rien (cf. parseur de démo)…
        if not sql_files and not proj_files:
            # … sauf ce qu'il a lui-même écrit à la collecte précédente (ticket
            # 2d149899) : sortir avant de lire l'index laissait pour toujours les
            # tables d'un projet exclu ou déplacé.
            return self._retire_all(context, previous)

        owned = {**sql_files, **proj_files, **schema_jsons}
        checks = {p: _checksum(c) for p, c in owned.items()}
        unchanged = (
            not context.force
            and previous.get("parser", previous.get("parseur")) == self.version
            and previous.get("files", previous.get("fichiers")) == checks
        )
        if unchanged:
            return PluginResult(
                statuses={p: STATUT_INCHANGE for p in owned},
                unchanged=len(owned),
                retained=len(owned),
            )

        plan = self._rebuild(sql_files, proj_files, schema_jsons, checks)
        existing = {p: c for p, c in context.raw.list_outputs().items() if _is_schema(p)}
        # Repli sur `sorties` (index version 1, clés françaises) : les anciennes
        # sorties sont bien retirées à la première collecte après la mise à jour.
        old_outputs = set(previous.get("outputs", previous.get("sorties")) or [])
        writes = [
            OutputAction(path=dest, content=content)
            for dest, content in plan.writes.items()
            if existing.get(dest) != content
        ]
        kept = plan.kept & old_outputs
        deletes = [d for d in old_outputs if d not in plan.writes and d not in kept]
        index = {
            "version": 2,  # 2 : clés en anglais (la version 1 était en français)
            "parser": self.version,
            "files": checks,
            # Les sorties gardées restent suivies : retirées le jour où l'erreur est
            # corrigée et que l'objet ne revient pas sous cette clé.
            "outputs": sorted(set(plan.writes) | kept),
        }
        writes.append(OutputAction(path=_INDEX_NAME, content=yaml.safe_dump(index, sort_keys=True)))
        functions = self._functions_index(context, plan, checks)
        if functions is not None:
            writes.append(OutputAction(path=FUNCTIONS_INDEX, content=functions))
        indexes = (_INDEX_NAME, FUNCTIONS_INDEX)
        added = sum(1 for w in writes if w.path not in indexes and w.path not in existing)
        modified = sum(1 for w in writes if w.path not in indexes and w.path in existing)
        return PluginResult(
            writes=writes,
            deletes=deletes,
            statuses=plan.statuses,
            errors=plan.errors,
            added=added,
            modified=modified,
            deleted=len(deletes),
            read=len(owned),
            retained=len(owned),
        )

    def _retire_all(self, context: PluginContext, previous: dict[str, Any]) -> PluginResult:
        """Plus aucun `.sql` ni `.sqlproj` : retire les sorties listées par l'index
        précédent (et seulement elles : d'autres parseurs écrivent dans le même raw),
        puis les deux index. Sans index, la source redevient « jamais vue » : la
        collecte suivante ne demande plus rien, et une source qui n'a jamais eu de
        SQL n'a jamais d'index."""
        outputs = sorted(set(previous.get("outputs", previous.get("sorties")) or []))
        indexes = [name for name in (_INDEX_NAME, FUNCTIONS_INDEX) if context.raw.read_index(name)]
        if not outputs and not indexes:
            return PluginResult()
        # L'index des fonctions supprimé, le socle retire l'extension du module
        # disparu (`sync_module_functions`) : rien à garder vide ici.
        return PluginResult(deletes=outputs + indexes, deleted=len(outputs))

    def _functions_index(
        self, context: PluginContext, plan: _Plan, checks: dict[str, str]
    ) -> str | None:
        """Le texte de `functions-sqlserver-projet.yaml` s'il change (None sinon).
        Gardé, vide, quand les procédures disparaissent : le socle retire alors
        les fonctions du module."""
        previous = context.raw.read_index(FUNCTIONS_INDEX)
        if not plan.routines and previous is None:
            return None
        files = {
            path: {"checksum": checks.get(path, ""), "functions": functions}
            for path, functions in sorted(plan.routines.items())
        }
        text = dump_schema({"language": LANGUAGE, "version": _FUNCTIONS_VERSION, "files": files})
        return None if text == previous else text

    def _read_index(self, context: PluginContext) -> dict[str, Any]:
        text = context.raw.read_index(_INDEX_NAME)
        if not text:
            return {}
        data = yaml.safe_load(text)
        return data if isinstance(data, dict) else {}

    def _rebuild(
        self,
        sql_files: dict[str, bytes],
        proj_files: dict[str, bytes],
        schema_jsons: dict[str, bytes],
        checks: dict[str, str],
    ) -> _Plan:
        plan = _Plan()
        all_sql = set(sql_files)
        projects = self._projects(proj_files, all_sql, plan)

        from ossie_studio.sources.sql_extract import build_object_schema

        # Un dictionnaire d'objets par projet (ticket 1986dd5d) : un `ALTER TABLE` ou une
        # propriété étendue complète la table de **son** projet, jamais l'homonyme d'un
        # autre. Un `.sql` inclus par deux projets est lu pour chacun (il leur appartient
        # à tous deux) ; ses procédures et ses erreurs ne sont comptées qu'à la première
        # lecture, dans un plan jetable ensuite.
        read: set[str] = set()
        units: list[tuple[_Project, dict[tuple[str, str], _Obj]]] = []
        for project in projects:
            objs: dict[tuple[str, str], _Obj] = {}
            for path in sorted(project.files):
                sink = plan if path not in read else _Plan()
                self._parse_file(path, _decode_text(sql_files[path]), objs, sink)
                read.add(path)
            units.append((project, objs))

        matches = self._match_json_columns(schema_jsons, units, plan)

        # Clé de sortie → objets qui la visent. Plus d'un : `key_collision`, aucun n'est
        # écrit (deux projets de même nom, `dbo.a_b` et `dbo.[a-b]`) ; écrire l'un
        # effacerait l'autre sans rien dire, comme le reste de la collecte l'interdit.
        pending: dict[str, list[tuple[_Project, _Obj]]] = {}
        # Tables non écrites (doublon, collision) : leurs schémas de contenu restent aussi.
        withheld: list[tuple[_Project, _Obj]] = []
        for project, objs in units:
            for _key, obj in sorted(objs.items()):
                if self._duplicate_create(project, obj, plan):
                    plan.kept.add(schema_file(project.object_key(obj.schema, obj.name)))
                    withheld.append((project, obj))
                    continue
                dest = schema_file(project.object_key(obj.schema, obj.name))
                pending.setdefault(dest, []).append((project, obj))

        def matched(project: _Project, obj: _Obj) -> dict[str, tuple[str, str]]:
            return matches.get((project.path, obj.schema.lower(), obj.name.lower()), {})

        for dest, same in sorted(pending.items()):
            if len(same) > 1:
                self._key_collision(dest, same, plan)
                withheld += same
                continue
            project, obj = same[0]
            cols = matched(project, obj)
            json_cols = {col: cid for col, (cid, _src) in cols.items()}
            schema = build_object_schema(_normalized(obj, json_cols, project.name))
            # `build_object_schema` (partagé avec l'extracteur des bases) tire `$id` du
            # seul schéma.nom : il doit nommer le fichier préfixé.
            schema["$id"] = dest
            plan.writes[dest] = dump_schema(schema)
            # Schémas de contenu JSON (un par colonne JSON reliée).
            for real_col, (content_id, src_path) in sorted(cols.items()):
                self._emit_content_schema(obj, real_col, content_id, src_path, schema_jsons, plan)
        for project, obj in withheld:
            plan.kept |= {content_id for content_id, _src in matched(project, obj).values()}

        # Un objet module par `.sqlproj` lisible (cartographie applicative).
        known = set(proj_files)
        for proj_path, raw in sorted(proj_files.items()):
            try:
                module = sqlproj_module(proj_path, _decode_text(raw), known)
            except (ParseError, ValueError):  # déjà signalé (`sqlproj_invalid`)
                continue
            plan.writes[schema_file(module_key(proj_path))] = dump_schema(module)
        return plan

    def _emit_content_schema(
        self,
        obj: _Obj,
        real_col: str,
        content_id: str,
        src_path: str,
        schema_jsons: dict[str, bytes],
        plan: _Plan,
    ) -> None:
        # Ticket D13 : un schéma enregistré dans un autre encodage (cp1252) ou trop
        # imbriqué levait une exception hors de cette garde, et tout le parseur tombait
        # sans nommer le fichier. `json.loads` lit déjà l'UTF-8 avec ou sans signature,
        # l'UTF-16 et l'UTF-32 ; le reste est une erreur nommée sur ce fichier.
        detail: str | None = None
        try:
            data = json.loads(schema_jsons[src_path])
        except json.JSONDecodeError as exc:
            detail = str(exc)
        except UnicodeDecodeError as exc:
            detail = f"encodage : pas de l'UTF-8 ({exc.reason}, octet {exc.start})"
        except RecursionError:
            detail = TOO_DEEP
        if detail is not None:
            plan.errors.append(
                PluginError(source=src_path, cause="json_schema_invalid", detail=detail)
            )
            return
        if not isinstance(data, dict):
            plan.errors.append(
                PluginError(
                    source=src_path, cause="json_schema_invalid", detail="root is not an object"
                )
            )
            return
        converted, _signals = convert_json_schema(data)
        converted["$id"] = content_id
        converted["x-kind"] = "json-content"
        converted["x-json-column"] = f"{obj.schema}.{obj.name}.{real_col}"
        converted["x-source"] = [{"file": src_path}]
        plan.statuses[src_path] = STATUT_TRAITE
        plan.writes[content_id] = dump_schema(converted)

    def _projects(
        self, proj_files: dict[str, bytes], all_sql: set[str], plan: _Plan
    ) -> list[_Project]:
        if not proj_files:
            plan.errors.append(PluginError(source="(projet)", cause="no_sqlproj"))
            # Sans `.sqlproj`, aucun nom de projet : les clés restent sans préfixe
            # (`dbo.t`). Repli voulu (ticket 1986dd5d) : un préfixe inventé (le dossier,
            # « projet ») changerait au premier `.sqlproj` ajouté, sans être plus juste.
            return [_Project("", "", "", frozenset(all_sql))]
        projects: list[_Project] = []
        for proj_path, raw in sorted(proj_files.items()):
            proj_dir = proj_path.rsplit("/", 1)[0] if "/" in proj_path else ""
            missing: list[str] = []
            included: set[str] = set()
            try:
                included = sqlproj_includes(_decode_text(raw), proj_dir, all_sql, missing)
            except Exception as exc:
                plan.errors.append(
                    PluginError(source=proj_path, cause="sqlproj_invalid", detail=str(exc)[:300])
                )
            plan.errors += [
                PluginError(source=proj_path, cause="sqlproj_include_missing", detail=path)
                for path in missing
            ]
            plan.statuses[proj_path] = STATUT_TRAITE
            name = posixpath.splitext(posixpath.basename(proj_path))[0]
            projects.append(_Project(proj_path, name, proj_dir, frozenset(included)))
        return projects

    def _duplicate_create(self, project: _Project, obj: _Obj, plan: _Plan) -> bool:
        """Le même objet créé deux fois dans un projet (critère 5 du ticket 1986dd5d) :
        chaque fichier est en erreur et l'objet n'est pas écrit. Les fusionner donnait
        une table aux colonnes des deux définitions, qui n'existe dans aucune."""
        created = sorted(set(obj.created))
        if len(created) < 2:
            return False
        where = ", ".join(f"{file}:{line}" for file, line in created)
        detail = f"{project.path or '(projet)'}: {obj.schema}.{obj.name} — {where}"
        for file in sorted({file for file, _line in created}):
            plan.errors.append(PluginError(source=file, cause=DUPLICATE, detail=detail))
            plan.statuses[file] = STATUT_ERREUR
        return True

    def _key_collision(self, dest: str, same: list[tuple[_Project, _Obj]], plan: _Plan) -> None:
        detail = f"{dest}: " + " ; ".join(
            f"{project.path or '(projet)'}: {obj.schema}.{obj.name}" for project, obj in same
        )
        files = sorted({s["file"] for _project, obj in same for s in obj.sources})
        for file in files:
            plan.errors.append(PluginError(source=file, cause=KEY_COLLISION, detail=detail))
            plan.statuses[file] = STATUT_ERREUR
        plan.kept.add(dest)

    def _parse_file(
        self, path: str, text: str, objs: dict[tuple[str, str], _Obj], plan: _Plan
    ) -> None:
        handled = False
        for batch, line in split_batches(text):
            # Procédure / fonction : seul l'en-tête compte, le corps n'est pas lu.
            if is_routine(batch):
                handled = self._routine(path, batch, line, plan) or handled
                continue
            try:
                expressions = sqlglot.parse(batch, dialect="tsql")
            except Exception as exc:
                plan.statuses[path] = STATUT_ERREUR
                # sqlglot numérote les lignes depuis le début du lot : on donne la
                # ligne du lot dans le fichier pour que l'utilisateur s'y retrouve.
                plan.errors.append(
                    PluginError(
                        source=path,
                        cause="sql_unparseable",
                        detail=f"batch at line {line}: {(str(exc).splitlines() or [''])[0][:300]}",
                    )
                )
                return
            for expr in expressions:
                if not isinstance(expr, exp.Expression):
                    continue
                handled = self._dispatch(expr, batch, path, line, objs, plan) or handled
        if path not in plan.statuses:
            plan.statuses[path] = STATUT_TRAITE if handled else STATUT_IGNORE

    def _routine(self, path: str, batch: str, line: int, plan: _Plan) -> bool:
        try:
            routine = read_routine(batch)
        except RoutineError as exc:
            plan.errors.append(
                PluginError(
                    source=path, cause="sql_routine_unreadable", detail=f"line {line}: {exc}"
                )
            )
            log.warning("sqlserver_routine_unreadable", file=path, line=line, reason=str(exc))
            return False
        plan.routines.setdefault(path, []).append(routine_function(routine, path, line))
        return True

    def _dispatch(
        self,
        expr: exp.Expression,
        batch: str,
        path: str,
        line: int,
        objs: dict[tuple[str, str], _Obj],
        plan: _Plan,
    ) -> bool:
        if isinstance(expr, exp.Create):
            kind = (expr.kind or "").upper()
            if kind == "TABLE":
                _handle_table(expr, batch, path, line, objs)
                return True
            if kind == "VIEW":
                _handle_view(expr, path, line, objs)
                return True
            return False  # schéma, procédure, fonction… : ignoré
        if isinstance(expr, exp.Alter):
            _handle_alter(expr, path, line, objs)
            return True
        if isinstance(expr, exp.Execute):
            _handle_extended_property(expr, path, line, objs)
            return True
        if isinstance(expr, _IGNORABLE) or _is_constraint_toggle(expr):
            return False  # grant, insert, set, use… : connu, ignoré
        # Ordre non reconnu (ni table/vue/contrainte/propriété, ni DDL connu).
        try:
            statement = expr.sql(dialect="tsql").splitlines()[0][:120]
        except Exception:  # régénération impossible : le type d'ordre suffit
            statement = type(expr).__name__
        plan.errors.append(
            PluginError(source=path, cause="sql_unrecognized", detail=f"line {line}: {statement}")
        )
        return False

    def _match_json_columns(
        self,
        schema_jsons: dict[str, bytes],
        units: list[tuple[_Project, dict[tuple[str, str], _Obj]]],
        plan: _Plan,
    ) -> dict[tuple[str, str, str], dict[str, tuple[str, str]]]:
        """Associe chaque `*.schema.json` valide à {(projet, schéma, table): {colonne:
        ($id, fichier)}}. Signale orphelins, doublons et colonnes non-chaîne (une seule
        fois).

        Un fichier décrit la table du projet dont le dossier le contient, le plus
        profond s'il y en a plusieurs (critère 6 du ticket 1986dd5d) : le même nom sous
        `A/` et sous `B/` décrit deux colonnes, pas un doublon. Hors de tout dossier de
        projet, il vaut pour chaque projet qui a la colonne, comme avant le découpage."""
        outcomes: dict[str, set[str]] = {}
        result: dict[tuple[str, str, str], dict[str, tuple[str, str]]] = {}
        for project, objs in units:
            by_target: dict[tuple[str, str, str], list[str]] = {}
            for path in _jsons_of(project, schema_jsons, [p for p, _ in units]):
                schema, table, col = _schema_json_target(path.rsplit("/", 1)[-1]) or ("", "", "")
                by_target.setdefault((schema.lower(), table.lower(), col.lower()), []).append(path)
            for (schema, table, col), paths in sorted(by_target.items()):
                if len(paths) > 1:
                    for p in paths:
                        outcomes.setdefault(p, set()).add("json_schema_duplicate")
                    continue
                path = paths[0]
                obj = objs.get((schema, table))
                real_col = _find_col(obj, col) if obj else None
                if obj is None or real_col is None:
                    outcomes.setdefault(path, set()).add("json_schema_orphan")
                    continue
                if obj.columns.get(real_col, {}).get("type") != "string":
                    outcomes.setdefault(path, set()).add("json_schema_not_string")
                    continue
                content_id = schema_file(project.object_key(obj.schema, obj.name, real_col))
                result.setdefault((project.path, schema, table), {})[real_col] = (content_id, path)
                outcomes.setdefault(path, set()).add("")
        for path, causes in sorted(outcomes.items()):
            if "" not in causes:  # relié dans au moins un projet : rien à signaler
                plan.errors += [PluginError(source=path, cause=c) for c in sorted(causes)]
        return result


def _jsons_of(
    project: _Project, schema_jsons: dict[str, bytes], projects: list[_Project]
) -> list[str]:
    """Les `*.schema.json` qui décrivent les tables de `project` : ceux dont il est le
    projet le plus profond à contenir le fichier (à égalité, chacun des projets d'un
    même dossier) ; ceux qu'aucun projet ne contient valent pour tous."""
    out: list[str] = []
    for path in sorted(schema_jsons):
        holders = [p for p in projects if p.path and p.contains(path)]
        if not holders:
            out.append(path)
            continue
        deepest = max(len(p.folder.split("/")) if p.folder else 0 for p in holders)
        depth = len(project.folder.split("/")) if project.folder else 0
        if project in holders and depth == deepest:
            out.append(path)
    return out


def _find_col(obj: _Obj | None, col_lower: str) -> str | None:
    if obj is None:
        return None
    for name in obj.order:
        if name.lower() == col_lower:
            return name
    return None


def _is_schema(path: str) -> bool:
    return is_schema_name(path)


def _normalized(obj: _Obj, json_cols: dict[str, str], project: str) -> dict[str, Any]:
    columns: list[dict[str, Any]] = []
    for i, name in enumerate(obj.order, start=1):
        fragment = dict(obj.columns[name])
        if name in json_cols:
            fragment["contentMediaType"] = "application/json"
            fragment["contentSchema"] = {"$ref": json_cols[name]}
        columns.append(
            {
                "name": name,
                "schema": fragment,
                "required": name in obj.required,
                "position": i,
                "default": None,
                "description": obj.col_desc.get(name, ""),
            }
        )
    seen: set[tuple[str, int]] = set()
    sources: list[dict[str, Any]] = []
    for s in sorted(obj.sources, key=lambda s: (s["file"], s.get("line", 0))):
        marker = (s["file"], s.get("line", 0))
        if marker not in seen:
            seen.add(marker)
            sources.append(s)
    # Le schéma SQL tel que le projet l'écrit (`[STAGING]`, `app`), sans le nom du
    # projet : la règle de tri « Schéma SQL » le lit (ticket 2d89ce07). La clé de
    # l'objet ne peut pas servir : chaque nom y est passé par `_slug`.
    extra: dict[str, Any] = {
        "x-engine": "sqlserver",
        "x-db-schema": obj.schema,
        "x-source": sources,
    }
    # Une clé étrangère vise une table de **sa** base, donc de son projet (critère 3 du
    # ticket 1986dd5d) : `x-references.table` porte le nom du projet (`A.dbo.Client`).
    # L'explorateur et les domaines retrouvent la cible par `sql_extract.table_keys`
    # (`a.dbo.client`) ; `dbo.Client` seul ne désignerait plus aucun fichier une fois les
    # clés préfixées.
    foreign_keys = [
        {**fk, "ref_schema": f"{project}.{fk['ref_schema']}"} if project else fk
        for fk in obj.foreign_keys
    ]
    return {
        "schema": obj.schema,
        "name": obj.name,
        "kind": obj.kind,
        "description": obj.description,
        "columns": columns,
        "primary_key": obj.primary_key,
        "unique_keys": obj.unique_keys,
        "foreign_keys": foreign_keys,
        "extra": extra,
    }
