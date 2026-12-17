"""Les faits d'un fichier raw ou asset, gardés dans l'index des documents, et les sources
reconstruites depuis l'index (ticket 4618ee38, epic « Index des documents et validation
avant publication »).

Gael (28 novembre 2026) : tout mettre dans l'index des documents, pour qu'il n'y ait
qu'un seul index à terme. Les listes de l'agent (schémas raw, assets, extensions,
points d'entrée) se calculent alors sans relire `raw/` ni `assets/`.

**Faits** (`file_facts`) : fonctions pures du chemin et du contenu, calculées par les
fonctions de l'Explorateur et de la curation (`_summarize`, `function_counts`,
`anchors_of`, `read_tech_manifest`, `docs_of`, `contracts_of`, `source_meta`). Jamais
de contenu entier : pour un schéma, son résumé et ce que lisent la rétention et les
règles de tri ; pour une extension, ses compteurs et ses seuls points d'entrée.

**Sources reconstruites** (`IndexedSources`) : depuis les fichiers d'une vue de
l'index, la même `RawLayer` que les fichiers donnent à `build_source_entries`, les
mêmes entrées de curation pour `curation_objects` et les mêmes extensions pour
`module_detail`. Une seule règle, deux façons de la nourrir.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from ossie_studio.parsers.contract_copies import COPY_KINDS
from ossie_studio.parsers.conventions import (
    SCHEMA_SUFFIX,
    SchemaReadError,
    is_schema_name,
    load_schema,
)
from ossie_studio.parsers.diagrams import DIAGRAMS_DIR, DiagramFacts, analyze_copy
from ossie_studio.parsers.markdown import DOCS_INDEX
from ossie_studio.sources.collect_core import RAW_DIR, TechEntry, TechManifest
from ossie_studio.sources.curation import CurationObject, curation_objects
from ossie_studio.sources.explorer import (
    ExplorerContract,
    ExplorerDocument,
    FunctionCounts,
    ModuleFacts,
    RawLayer,
    SchemaRef,
    SchemaSummary,
    SourceEntries,
    SourceMeta,
    _summarize,
    anchors_of,
    build_source_entries,
    code_contracts,
    contracts_of,
    docs_of,
    function_counts,
    git_blob_id,
    is_tech_manifest_name,
    read_tech_manifest,
    sort_diagrams,
    source_meta,
    sql_schema_names,
    tech_origins,
)
from ossie_studio.sources.manifest import ManifestError, SourceManifest, parse_manifest
from ossie_studio.sources.naming_presets import file_facts as preset_facts
from ossie_studio.sources.paths import (
    ASSETS_DIR,
    MANIFEST_FILENAME,
    SOURCES_DIR,
    VIEWS_DIR,
)
from ossie_studio.sources.service import SourceEntry, entry_of
from ossie_studio.sources.tri import TriRule, compile_rules, with_sql_schema

EXTEND_SUFFIX = ".extend.yaml"
VIEW_SUFFIX = ".view.yaml"
# Ce que lisent l'état de rétention (noms des propriétés) et les règles de tri
# (`_object_values` : titre, `$id`, nature, fichiers d'origine, schéma SQL d'une table
# d'un projet SQL Server, `x-db-schema`, ticket 2d89ce07) d'un schéma. Le schéma SQL
# d'un objet d'une base n'est pas une clé du schéma raw : il est ajouté à la lecture
# (`IndexedSource.raw_docs`).
_REDUCED_KEYS = ("title", "$id", "x-kind", "x-source", "x-db-schema")


# --- Les faits d'un fichier --------------------------------------------------------------


def _text(data: bytes) -> str | None:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _load(data: bytes) -> Any:
    text = _text(data)
    if text is None:
        return None
    try:
        return load_schema(text)
    except SchemaReadError:
        return None


def reduced_schema(schema: Any) -> dict[str, Any] | None:
    """Ce que la curation et les règles de tri lisent d'un schéma ; None s'il est
    illisible (pas un objet)."""
    if not isinstance(schema, dict):
        return None
    out = {k: schema[k] for k in _REDUCED_KEYS if k in schema}
    props = schema.get("properties")
    if props is not None:
        out["properties"] = {k: True for k in props} if isinstance(props, dict) else props
    return out


def functions_summary(document: Any) -> dict[str, Any]:
    """Ce que la liste des extensions raw montre d'un `.extend.yaml` lu."""
    if not isinstance(document, dict):
        return {"readable": False}
    return {
        "methods": len(document.get("methods") or []),
        "functions": len(document.get("functions") or []),
        "entry_point": isinstance(document.get("entryPoint"), dict),
    }


def entry_document(document: Any) -> dict[str, Any]:
    """Ce que `module_detail` lit d'un `.extend.yaml` pour ses points d'entrée : le
    point de l'objet, les fonctions et les méthodes publiques qui en portent un."""
    if not isinstance(document, dict):
        return {}
    out: dict[str, Any] = {}
    if isinstance(document.get("entryPoint"), dict):
        out["entryPoint"] = document["entryPoint"]
    functions = [
        {"name": f.get("name"), "source": f.get("source"), "entryPoint": f["entryPoint"]}
        for f in document.get("functions") or []
        if isinstance(f, dict) and isinstance(f.get("entryPoint"), dict)
    ]
    methods = [
        {"name": m.get("name"), "visibility": "public", "entryPoint": m["entryPoint"]}
        for m in document.get("methods") or []
        if isinstance(m, dict)
        and m.get("visibility") == "public"
        and isinstance(m.get("entryPoint"), dict)
    ]
    if functions:
        out["functions"] = functions
    if methods:
        out["methods"] = methods
    return out


def _summary_json(summary: SchemaSummary) -> dict[str, Any]:
    return asdict(summary)


def _summary_from_json(data: Mapping[str, Any]) -> SchemaSummary:
    module = data.get("module")
    return SchemaSummary(
        title=str(data.get("title") or ""),
        kind=str(data.get("kind") or ""),
        fields=int(data.get("fields") or 0),
        origins=tuple(data.get("origins") or ()),
        blob=str(data.get("blob") or ""),
        error=bool(data.get("error")),
        schema_id=str(data.get("schema_id") or ""),
        visibility=str(data.get("visibility") or ""),
        visibility_source=str(data.get("visibility_source") or ""),
        refs=tuple(SchemaRef(**r) for r in data.get("refs") or ()),
        description=str(data.get("description") or ""),
        top_fields=tuple(data.get("top_fields") or ()),
        annotations=tuple(data.get("annotations") or ()),
        field_names=tuple(data.get("field_names") or ()),
        namespace=str(data.get("namespace") or ""),
        field_types=tuple(tuple(t) for t in data.get("field_types") or ()),
        module=ModuleFacts(
            project=module["project"],
            nature=module["nature"],
            language=module["language"],
            targets=tuple(module.get("targets") or ()),
            dependencies=tuple((d[0], d[1]) for d in module.get("dependencies") or ()),
            anchors=tuple((a[0], a[1], a[2]) for a in module.get("anchors") or ()),
        )
        if isinstance(module, dict)
        else None,
    )


def _counts_json(counts: FunctionCounts) -> list[Any]:
    return [
        counts.methods,
        counts.entry_points,
        counts.http,
        counts.functions,
        counts.linked,
        [list(o) for o in counts.operations],
    ]


def _tech_json(tech: TechManifest | None) -> list[list[Any]] | None:
    if tech is None:
        return None
    return [
        [source, e.checksum, list(e.destinations), e.branch, e.parser]
        for source, e in sorted(tech.entries.items())
    ]


def _tech_from_json(rows: list[list[Any]] | None) -> TechManifest | None:
    if rows is None:
        return None
    return TechManifest(
        entries={
            r[0]: TechEntry(checksum=r[1], destinations=list(r[2]), branch=r[3], parser=r[4])
            for r in rows
        }
    )


def _source_meta_json(text: str | None) -> dict[str, Any] | None:
    """Ce que l'explorateur lit du manifeste, indépendamment du slug (le libellé par
    défaut est le slug : on garde le libellé tel qu'écrit, ou None)."""
    if text is None:
        return None
    probe = "\x00slug\x00"
    meta = source_meta(text, probe)
    return {
        "label": None if meta.label == probe else meta.label,
        "type": meta.type,
        "database": meta.database,
        "rules": list(meta.rules),
    }


def _manifest_json(text: str | None) -> dict[str, Any]:
    """Le manifeste lu strictement (`parse_manifest`, comme la liste des sources), ou
    le motif du refus (le premier champ en cause)."""
    if text is None:
        return {"ok": False, "reason": "manifest_invalid"}
    try:
        manifest = parse_manifest(text)
    except ManifestError as exc:
        return {"ok": False, "reason": exc.fields[0] if exc.fields else "manifest_invalid"}
    return {
        "ok": True,
        "slug": manifest.slug,
        "label": manifest.label,
        "type": manifest.type,
        "connection": manifest.connection,
        "parameters": manifest.parameters,
        "triage": list(manifest.triage),
        "contract_naming": manifest.contract_naming,
    }


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Les faits d'un fichier de `sources/<source>/` que l'index garde ; None pour les
    autres fichiers. Plusieurs rôles possibles pour un même fichier (un schéma nommé
    `manifest-….schema.yaml` est aussi lu comme manifeste technique)."""
    parts = path.split("/")
    if len(parts) == 2:
        # Un préréglage de nommage des contrats, `sources/<slug>.naming.yaml` (ticket
        # 369cfbd2) : seul fichier de la racine de `sources/` que l'index garde.
        return preset_facts(path, data)
    if len(parts) < 3 or parts[0] != SOURCES_DIR:
        return None
    rel = "/".join(parts[2:])
    folder, _sep, name = rel.partition("/")
    out: dict[str, Any] = {}
    if folder == RAW_DIR and name.startswith(f"{DIAGRAMS_DIR}/"):
        # Une copie de diagramme (ticket ee2949c2) : ce que sa copie dit d'elle.
        text = _text(data)
        diagram = analyze_copy(name[len(DIAGRAMS_DIR) + 1 :], text) if text is not None else None
        return {"raw_diagram": diagram.to_json()} if diagram is not None else None
    if rel == MANIFEST_FILENAME:
        out["source_manifest"] = _source_meta_json(_text(data))
        out["manifest"] = _manifest_json(_text(data))
    elif folder == RAW_DIR and name and "/" not in name:
        if is_schema_name(name):
            out["raw_schema"] = {
                "summary": _summary_json(_summarize(data)),
                "doc": reduced_schema(_load(data)),
            }
        if name.endswith(EXTEND_SUFFIX):
            document = _load(data)
            out["raw_extend"] = {
                "counts": _counts_json(function_counts(document)),
                "summary": functions_summary(document),
                "doc": entry_document(document),
            }
        if is_tech_manifest_name(name):
            text = _text(data)
            out["tech_manifest"] = _tech_json(read_tech_manifest(text) if text else None)
        if name == DOCS_INDEX:
            text = _text(data)
            out["docs"] = (
                [[d.path, d.title, d.sections, list(d.mentions)] for d in docs_of(text)]
                if text is not None
                else []
            )
        kind = next((k for k in COPY_KINDS.values() if k.index == name), None)
        if kind is not None:
            text = _text(data)
            out["contracts"] = (
                [
                    [c.path, c.source, c.title, c.version, c.operations, c.format]
                    for c in contracts_of(text, kind.format)
                ]
                if text is not None
                else []
            )
    elif folder == ASSETS_DIR and name and "/" not in name and is_schema_name(name):
        out["asset_schema"] = reduced_schema(_load(data))
    elif folder == VIEWS_DIR and name and "/" not in name and name.endswith(VIEW_SUFFIX):
        # Les ancres choisies d'un module, travail humain hors de raw (ticket 1e5b3664).
        out["module_view"] = [list(a) for a in anchors_of(_text(data))]
    return out or None


FACTS_ERROR_KEY = "facts_error"


def failed_facts(path: str, data: bytes, detail: str) -> dict[str, Any]:
    """Les faits d'un fichier dont le calcul a levé (ticket 4bda1580) : le motif, et pour
    un schéma raw la forme d'un schéma illisible (résumé en erreur, pas de `doc`), que
    l'Explorateur montre déjà avec le badge « erreur ». Même forme que l'existant : ni
    nouvelle version d'extraction, ni migration. Les autres rôles manquent, comme pour
    un fichier illisible ; `facts_error` garde la trace en base."""
    out: dict[str, Any] = {FACTS_ERROR_KEY: detail}
    parts = path.split("/")
    rel = "/".join(parts[2:])
    folder, _sep, name = rel.partition("/")
    if folder == RAW_DIR and name and "/" not in name and is_schema_name(name):
        error = SchemaSummary("", "", 0, (), git_blob_id(data), True)
        out["raw_schema"] = {"summary": _summary_json(error), "doc": None}
    return out


# --- Les sources reconstruites depuis l'index ----------------------------------------------


Files = Mapping[str, tuple[str, dict[str, Any] | None]]


class IndexedSource:
    """Une source vue par l'index : ses fichiers (chemin relatif à `sources/<slug>/`
    → empreinte et faits)."""

    def __init__(self, slug: str, files: Files) -> None:
        self.slug = slug
        self.files = dict(files)

    def _facts(self, rel: str, role: str) -> Any:
        found = self.files.get(rel)
        if found is None or found[1] is None:
            return None
        return found[1].get(role)

    def _top(self, folder: str) -> list[str]:
        """Les noms des fichiers posés directement dans `folder/`, triés."""
        prefix = f"{folder}/"
        return sorted(
            rel[len(prefix) :]
            for rel in self.files
            if rel.startswith(prefix) and "/" not in rel[len(prefix) :]
        )

    def meta(self) -> SourceMeta:
        if MANIFEST_FILENAME not in self.files:
            return SourceMeta(self.slug, "", "", [])
        facts = self._facts(MANIFEST_FILENAME, "source_manifest")
        if facts is None:
            return SourceMeta(self.slug, "", "", [])
        return SourceMeta(
            label=str(facts["label"]) if facts.get("label") is not None else self.slug,
            type=str(facts.get("type") or ""),
            database=str(facts.get("database") or ""),
            rules=list(facts.get("rules") or []),
        )

    def _collected(self) -> bool:
        return any(rel.startswith(f"{RAW_DIR}/") for rel in self.files)

    def _tech_manifests(self) -> list[tuple[str, TechManifest | None]]:
        """Les manifestes techniques de `raw/`, par (nom de fichier, manifeste lu)."""
        return [
            (name, _tech_from_json(self._facts(f"{RAW_DIR}/{name}", "tech_manifest")))
            for name in self._top(RAW_DIR)
            if is_tech_manifest_name(name)
        ]

    def raw_docs(self) -> dict[str, dict[str, Any]]:
        """Les schémas lisibles posés à la racine de `raw/`, réduits à ce que lisent
        l'état de rétention et les règles de tri (`reduced_schema`), par nom de fichier.

        Chacun porte en plus le nom de son schéma SQL quand il vient d'une base
        (ticket ad8e0181) : ce nom n'est pas dans le schéma raw, donc pas dans ses
        faits ; il se lit dans le manifeste technique de la collecte. Les faits gardés
        ne changent pas : la règle « Schéma SQL » vaut pour les sources déjà
        collectées, sans nouvelle collecte ni nouvelle extraction de l'index."""
        docs = {
            name: doc
            for name in self._top(RAW_DIR)
            if is_schema_name(name)
            and isinstance(
                doc := (self._facts(f"{RAW_DIR}/{name}", "raw_schema") or {}).get("doc"), dict
            )
        }
        titles = {name: str(doc.get("title") or "") for name, doc in docs.items()}
        sql = sql_schema_names(self._tech_manifests(), titles)
        return {name: with_sql_schema(doc, sql.get(name, "")) for name, doc in docs.items()}

    def layer(self) -> RawLayer | None:
        if not self._collected():
            return None
        raw = self._top(RAW_DIR)

        def facts(name: str, role: str) -> Any:
            return self._facts(f"{RAW_DIR}/{name}", role)

        schemas = self._schemas(raw)
        docs = self.raw_docs()

        def stem(name: str) -> str:
            return name[: -len(SCHEMA_SUFFIX)]

        def anchors(name: str) -> tuple[tuple[str, str, str], ...]:
            # Les ancres choisies, hors de raw (ticket 1e5b3664) : fichier de la vue.
            found = self._facts(f"{VIEWS_DIR}/{stem(name)}{VIEW_SUFFIX}", "module_view") or []
            return tuple((a[0], a[1], a[2]) for a in found)

        def functions(name: str) -> FunctionCounts:
            found = facts(f"{stem(name)}{EXTEND_SUFFIX}", "raw_extend")
            return FunctionCounts.from_json(found["counts"]) if found else FunctionCounts()

        origins = tech_origins(self._tech_manifests())
        return RawLayer(
            schemas=schemas,
            origins=origins,
            retained=set(self._top(ASSETS_DIR)),
            full_schema=lambda name: docs.get(name, {}),
            anchors=anchors,
            functions=functions,
            documents=[
                ExplorerDocument(d[0], d[1], int(d[2]), tuple(d[3]))
                for d in facts(DOCS_INDEX, "docs") or []
            ],
            contracts=self._contracts(raw, schemas, origins),
            diagrams=self.diagrams(),
        )

    def contracts(self) -> list[ExplorerContract]:
        """Les contrats trouvés et reconstruits de la source, comme `layer().contracts`,
        sans calculer le reste de la couche raw (documents, ancres, schémas complets) :
        la page « Exploration des contrats » les lit pour toutes les sources à la fois
        (ticket 5f34499f)."""
        if not self._collected():
            return []
        raw = self._top(RAW_DIR)
        origins = tech_origins(self._tech_manifests())
        return self._contracts(raw, self._schemas(raw), origins)

    def _schemas(self, raw: list[str]) -> list[tuple[str, SchemaSummary]]:
        """Les résumés des schémas posés à la racine de `raw/`, dans l'ordre des noms."""
        schemas = []
        for name in raw:
            found = self._facts(f"{RAW_DIR}/{name}", "raw_schema")
            if is_schema_name(name) and found is not None:
                schemas.append((name, _summary_from_json(found["summary"])))
        return schemas

    def _contracts(
        self,
        raw: list[str],
        schemas: list[tuple[str, SchemaSummary]],
        origins: dict[str, tuple[str, str, str, str]],
    ) -> list[ExplorerContract]:
        return sorted(
            [
                *(
                    ExplorerContract(
                        c[0],
                        c[1],
                        c[2],
                        c[3],
                        int(c[4]),
                        str(c[5]) if len(c) > 5 else kind.format,
                    )
                    for kind in COPY_KINDS.values()
                    for c in self._facts(f"{RAW_DIR}/{kind.index}", "contracts") or []
                ),
                # Contrats reconstruits depuis le code (ticket 4896fcb6) : par leur
                # nom, sans fait propre (voir `code_contracts`) ; le fichier d'origine
                # de la classe (ticket 15b74980) vient du manifeste technique.
                *code_contracts(raw, schemas, origins),
            ],
            key=lambda c: c.path,
        )

    def diagrams(self) -> list[DiagramFacts]:
        """Les diagrammes collectés de la source (copies sous `raw/diagrams/`), comme
        les relit l'Explorateur : fichier d'origine, rang, format, genre, titre,
        éléments et participants, erreur éventuelle (ticket ee2949c2)."""
        prefix = f"{RAW_DIR}/{DIAGRAMS_DIR}/"
        found = [
            DiagramFacts.from_json(facts)
            for rel, (_blob, all_facts) in self.files.items()
            if rel.startswith(prefix)
            and all_facts is not None
            and isinstance(facts := all_facts.get("raw_diagram"), dict)
        ]
        return sort_diagrams(found)

    def entries(self, base_blobs: dict[str, str] | None = None) -> SourceEntries:
        """Comme `collect_source_entries(workdir, slug)` ; `base_blobs` : les schémas de
        la tête publiée (`raw_blobs`), base des badges « nouveau » / « modifié »."""
        return build_source_entries(self.slug, self.meta(), self.layer(), base_blobs)

    def raw_blobs(self) -> dict[str, str]:
        """Les schémas posés directement dans `raw/` (nom → empreinte) : pris dans la
        vue publiée, la base des badges « nouveau » / « modifié » (ticket ae14a99b)."""
        return {
            name: self.files[f"{RAW_DIR}/{name}"][0]
            for name in self._top(RAW_DIR)
            if name.endswith(SCHEMA_SUFFIX)
        }

    def relation_profiles(self) -> list[str]:
        """Comme `source_relation_profiles` : les profils choisis par son manifeste."""
        manifest = self.manifest()
        value = manifest.parameters.get("relation_profiles") if manifest else None
        return [str(v) for v in value] if isinstance(value, list) else []

    def manifest(self) -> SourceManifest | None:
        """Le manifeste lu strictement ; None s'il manque ou s'il est refusé."""
        facts = self._facts(MANIFEST_FILENAME, "manifest")
        if not facts or not facts.get("ok"):
            return None
        return SourceManifest(
            slug=facts["slug"],
            label=facts["label"],
            type=facts["type"],
            connection=facts["connection"],
            parameters=dict(facts["parameters"]),
            triage=list(facts["triage"]),
            # `.get` : des faits indexés avant la règle de nommage (ticket 02db8d37) n'ont
            # pas la clé ; la relecture du manifeste suivante la pose.
            contract_naming=facts.get("contract_naming"),
        )

    def entry(self) -> SourceEntry:
        """Comme une entrée de `read_sources_tree`, par la même règle (`entry_of`)."""
        if MANIFEST_FILENAME not in self.files:
            return entry_of(self.slug, None, "manifest_missing")
        facts = self._facts(MANIFEST_FILENAME, "manifest") or {}
        reason = None if facts.get("ok") else str(facts.get("reason") or "manifest_invalid")
        return entry_of(self.slug, self.manifest(), reason)

    def tri_rules_raw(self) -> list[dict[str, Any]]:
        """Comme `read_tri_rules_raw` : la section `triage` d'un manifeste conforme."""
        manifest = self.manifest()
        return list(manifest.triage) if manifest is not None else []

    def tri_rules(self) -> list[TriRule]:
        """Comme `read_tri_rules` : les règles d'un manifeste conforme (un manifeste
        absent, illisible ou non conforme n'en a aucune, comme pour `source_meta`)."""
        return compile_rules(self.meta().rules)

    def curation(self, rules: list[TriRule], show_excluded: bool) -> list[CurationObject]:
        """La liste de curation (`curation_objects`) d'après les faits : schémas raw
        (en base) et assets de la vue."""
        raws = self.raw_docs()
        assets = {
            name: doc
            for name in self._top(ASSETS_DIR)
            if is_schema_name(name)
            and (doc := self._facts(f"{ASSETS_DIR}/{name}", "asset_schema")) is not None
        }
        return curation_objects(raws, assets, rules, show_excluded)

    def extension(self, name: str) -> tuple[str, dict[str, Any]] | None:
        """(empreinte, faits) du `.extend.yaml` de `raw/` nommé `name` ; None s'il
        n'existe pas."""
        found = self.files.get(f"{RAW_DIR}/{name}")
        if found is None:
            return None
        return found[0], (found[1] or {}).get("raw_extend") or {}

    def extension_document(self, name: str) -> dict[str, Any]:
        """Ce que `module_detail` lit d'un `.extend.yaml` de `raw/` ({} s'il manque)."""
        found = self.extension(name)
        return dict(found[1].get("doc") or {}) if found else {}


class IndexedSources:
    """Les sources d'une vue de l'index (fichiers sous `sources/`)."""

    def __init__(self, files: Files) -> None:
        by_source: dict[str, dict[str, tuple[str, dict[str, Any] | None]]] = {}
        for path, found in files.items():
            parts = path.split("/")
            if len(parts) < 3 or parts[0] != SOURCES_DIR:
                continue
            by_source.setdefault(parts[1], {})["/".join(parts[2:])] = found
        self._sources = by_source

    def slugs(self) -> list[str]:
        """Comme `read_sources_tree` : chaque dossier de `sources/`, sauf celui d'une
        source supprimée qui ne garde que ses assets."""
        out = []
        for slug, files in sorted(self._sources.items()):
            assets_only = MANIFEST_FILENAME not in files and all(
                rel.startswith(f"{ASSETS_DIR}/") for rel in files
            )
            if not assets_only:
                out.append(slug)
        return out

    def source(self, slug: str) -> IndexedSource:
        return IndexedSource(slug, self._sources.get(slug, {}))

    def declared(self) -> list[str]:
        """Comme `list_source_slugs` : les sources qui ont un manifeste."""
        return sorted(slug for slug, files in self._sources.items() if MANIFEST_FILENAME in files)

    def tree(self) -> list[SourceEntry]:
        """Comme `read_sources_tree`."""
        return [self.source(slug).entry() for slug in self.slugs()]
