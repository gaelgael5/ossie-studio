"""Gestes de curation qui écrivent : retenir, retirer, enrichir, rafraîchir.

Service commun à l'écran (routes `api/curation.py`) et à l'agent (primitives MCP
d'écriture) : une seule règle métier. Chaque geste écrit dans le brouillon de
la personne (`DraftWorkdir.commit_to_branch`), jamais dans un commit, et rend la
révision du brouillon (None si rien n'a changé) et les chemins touchés.

Mode strict (agent) : un champ inconnu est refusé (`UnknownFieldsError`) au
lieu d'être ignoré, comme l'écran le fait. Un agent qui se trompe de nom de
champ doit le savoir.

Chaque geste qui écrit un asset fait suivre leurs assets aux datasets dérivés des
domaines, dans le même enregistrement (`domains.follow`, ticket f4cf2f77) : les
effets à signaler et les fichiers de domaine touchés sont rendus à part des
chemins d'assets.

Raw vit en base, par espace (ticket 8e38a05e) : retenir, rafraîchir, revoir et
appliquer une revue lisent les objets bruts en base (`CurationTarget.raw_schemas`)
avant d'écrire les assets dans le brouillon.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.domains.follow import Change, Followed, follow_source
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.governance.classification_resolve import check_declaration
from ossie_studio.governance.repo import Scheme, read_certs, read_schemes
from ossie_studio.governance.tags import normalize_tag_id
from ossie_studio.models import GitSpace
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.read_timing import measured_read
from ossie_studio.sources.asset_files import extend_name, load_asset, write_asset
from ossie_studio.sources.curation import (
    AssetNotRetainedError,
    ReviewDecisions,
    ReviewResult,
    apply_review_fn,
    build_review,
    classify_asset_fn,
    enrich_asset_fn,
    read_source_assets,
    read_tri_rules,
    refresh_assets_fn,
    refresh_targets,
    remove_asset_fn,
    retain_asset_fn,
    review_raw_paths,
    set_tri_rules_fn,
)
from ossie_studio.sources.paths import (
    ASSETS_DIR,
    MANIFEST_FILENAME,
    asset_to_rewrite,
    plain_asset_file,
    safe_assets_path,
    source_rel_dir,
)
from ossie_studio.sources.raw_reads import Schemas, db_raw_schemas, db_review_raw
from ossie_studio.sources.tri import validate_tri_rules


class RulesInvalidError(Exception):
    """Règles de tri invalides : chaque erreur nomme la règle (`triage[i]:…`)."""

    def __init__(self, fields: list[str]) -> None:
        super().__init__(", ".join(fields))
        self.fields = fields


class SourceMissingError(Exception):
    def __init__(self, slug: str) -> None:
        super().__init__(slug)
        self.slug = slug


class UnknownFieldsError(Exception):
    """Champs demandés absents de l'objet (mode strict)."""

    def __init__(self, fields: list[str]) -> None:
        super().__init__(", ".join(fields))
        self.fields = fields


@dataclass(frozen=True)
class CurationTarget:
    """Où et pour qui écrire : la branche d'un espace, dans le brouillon de la
    personne (`workdir`), sous son identité (`author`)."""

    workdir: DraftWorkdir
    space: GitSpace
    branch_ref: str
    username: str
    token: str | None
    author: str
    # Précision de l'intention journalisée (« via l'agent … ») ; None à l'écran.
    via: str | None = None
    strict: bool = False

    async def raw_schemas(self, slug: str, paths: Iterable[str]) -> Schemas:
        """Les objets bruts nommés de la source, lus en base (raw de l'espace, ticket
        8e38a05e) ; un objet absent ou illisible n'y est pas. À lire avant d'écrire :
        la connexion n'est pas tenue pendant l'écriture."""
        async with self.workdir.db() as conn:
            return await db_raw_schemas(conn, self.space.id, slug, paths)

    async def write(
        self, intent: str, fn: Callable[[Path], None], *, expect_head: str | None = None
    ) -> str | None:
        message = f"{intent} ({self.via})" if self.via else intent
        return await self.workdir.commit_to_branch(
            self.space.id,
            self.branch_ref,
            self.space.repo_url,
            self.username,
            self.token,
            self.author,
            self.author,
            message,
            fn,
            expect_head=expect_head,
        )


@dataclass(frozen=True)
class WriteResult:
    # Repère de révision du brouillon (`draft:<n>`), None si rien n'a changé.
    revision: str | None
    # Chemins d'assets touchés dans le brouillon (vide si rien n'a changé).
    paths: list[str] = field(default_factory=list)
    # Effets sur les datasets dérivés des domaines, à signaler (ticket f4cf2f77).
    domain_changes: list[Change] = field(default_factory=list)
    # Fichiers de domaine touchés par ce suivi (chemins du dépôt).
    domain_paths: list[str] = field(default_factory=list)


def domain_changes(result: WriteResult) -> dict[str, Any]:
    """Les effets sur les domaines, pour une réponse (écran ou agent)."""
    return {"domain_changes": [asdict(c) for c in result.domain_changes]}


def asset_repo_path(slug: str, path: str) -> str:
    return f"{source_rel_dir(slug)}/{ASSETS_DIR}/{path}"


def _following(
    slug: str, inner: Callable[[Path], None], followed: Followed
) -> Callable[[Path], None]:
    """`inner`, puis le suivi des datasets dérivés des assets de la source."""

    def write(root: Path) -> None:
        inner(root)
        result = follow_source(root, slug)
        followed.changes[:] = result.changes
        followed.paths[:] = result.paths

    return write


def _result(
    revision: str | None, slug: str, paths: list[str], followed: Followed | None = None
) -> WriteResult:
    if not revision:
        return WriteResult(revision)
    return WriteResult(
        revision,
        [asset_repo_path(slug, p) for p in paths],
        list(followed.changes) if followed else [],
        list(followed.paths) if followed else [],
    )


def _touched_files(root: Path, slug: str, path: str, inner: Callable[[Path], None]) -> list[str]:
    """Applique `inner` et rend, parmi l'asset et son `.extend.yaml` (ticket
    7a284e55), les fichiers dont le contenu a changé : un enrichissement ne
    touche d'ordinaire que le `.extend.yaml`, et les chemins annoncés (journal,
    réponse MCP) doivent être exacts. Un fichier atteint par un lien n'est jamais
    lu : il compte comme absent (ticket 2850728e)."""
    names = [path, extend_name(path)]

    def snapshot() -> list[bytes | None]:
        files = [plain_asset_file(root, slug, n) for n in names]
        return [f.read_bytes() if f is not None else None for f in files]

    before = snapshot()
    inner(root)
    after = snapshot()
    return [n for n, b, a in zip(names, before, after, strict=True) if b != a]


def _schema_properties(data: Any) -> set[str]:
    props = data.get("properties") if isinstance(data, dict) else None
    return set(props) if isinstance(props, dict) else set()


def _properties(root: Path, slug: str, path: str) -> set[str] | None:
    # Ticket aa40657e (règle de `tree_guard`) : un asset atteint à travers un lien
    # symbolique compte comme absent ; lu, ses champs auraient fait répondre « champ
    # inconnu » d'après le fichier visé par le lien.
    file = plain_asset_file(root, slug, path)
    if file is None:
        return None
    return _schema_properties(load_schema(file.read_text(encoding="utf-8")))


def _check_fields(known: set[str] | None, fields: list[str] | None) -> None:
    """Mode strict : refuse les champs absents de l'objet (`known` : ses champs, None
    s'il manque)."""
    if not fields:
        return
    if known is None:
        return  # l'objet manque : le geste lui-même le signale
    unknown = sorted(set(fields) - known)
    if unknown:
        raise UnknownFieldsError(unknown)


async def retain(
    target: CurationTarget, slug: str, path: str, fields: list[str] | None
) -> WriteResult:
    """Retenir un objet brut (en entier si `fields` est None) : l'asset reprend
    l'objet tel qu'il est en base. Lève AssetOriginMissingError si le brut n'existe
    pas."""
    raw = (await target.raw_schemas(slug, [path])).get(path)
    inner = retain_asset_fn(slug, path, fields, raw)

    def write(root: Path) -> None:
        if target.strict:
            _check_fields(_schema_properties(raw) if raw is not None else None, fields)
        inner(root)

    followed = Followed()
    revision = await target.write(
        f"curation {slug} : retenir {path}", _following(slug, write, followed)
    )
    return _result(revision, slug, [path], followed)


async def retain_many(target: CurationTarget, slug: str, paths: list[str]) -> WriteResult:
    """Retenir plusieurs objets bruts en entier, en un seul commit (« créer un
    asset avec ses enfants ») ; un objet déjà retenu est laissé tel quel.
    Lève AssetOriginMissingError si l'un des bruts n'existe pas."""
    unique = list(dict.fromkeys(paths))
    raws = await target.raw_schemas(slug, unique)
    written: list[str] = []

    def write(root: Path) -> None:
        # Garde de traversée et refus d'un `assets/` lié, avant toute écriture du lot.
        safe_assets_path(root, slug)
        for path in unique:
            # Ticket 2850728e : `is_file()` suit un lien ; un asset en lien passait pour
            # « déjà retenu » et était sauté en silence. Il compte comme absent : son
            # écriture est tentée, et refusée par la garde des liens.
            if plain_asset_file(root, slug, path) is not None:
                continue
            retain_asset_fn(slug, path, None, raws.get(path))(root)
            written.append(path)

    followed = Followed()
    revision = await target.write(
        f"curation {slug} : retenir {len(unique)} objet(s)", _following(slug, write, followed)
    )
    return _result(revision, slug, written, followed)


async def remove(target: CurationTarget, slug: str, path: str) -> WriteResult:
    """Retirer un asset (sans effet s'il n'existe pas)."""
    inner = remove_asset_fn(slug, path)
    touched: list[str] = []

    def write(root: Path) -> None:
        touched[:] = _touched_files(root, slug, path, inner)

    followed = Followed()
    revision = await target.write(
        f"curation {slug} : retirer {path}", _following(slug, write, followed)
    )
    return _result(revision, slug, touched, followed)


async def enrich(
    target: CurationTarget,
    slug: str,
    path: str,
    object_values: dict[str, Any] | None,
    field_values: dict[str, dict[str, Any]],
) -> WriteResult:
    """Poser ou retirer l'enrichissement de l'objet et de ses champs. Seules les
    clés données changent (une valeur vide retire la clé). Lève
    AssetNotRetainedError si l'asset n'existe pas."""
    touched: list[str] = []

    def write(root: Path) -> None:
        if target.strict:
            _check_fields(_properties(root, slug, path), list(field_values))
        values = _keep_certification(root, slug, path, object_values)
        inner = enrich_asset_fn(slug, path, values, field_values)
        touched[:] = _touched_files(root, slug, path, inner)

    followed = Followed()
    revision = await target.write(
        f"curation {slug} : enrichir {path}", _following(slug, write, followed)
    )
    return _result(revision, slug, touched, followed)


def _cert_tags(root: Path) -> set[str]:
    return {normalize_tag_id(c.tag) for c in read_certs(root) if c.tag}


def _keep_certification(
    root: Path, slug: str, path: str, object_values: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Les tags d'un asset donnés à l'enrichissement sont ses tags **ordinaires** : le
    tag de sa certification ne s'y montre pas (ticket bee7bfb1), il est donc repris de
    l'asset tel quel, jamais perdu."""
    if object_values is None or "tags" not in object_values:
        return object_values
    asset_file = plain_asset_file(root, slug, path)
    if asset_file is None:
        return object_values
    cert_tags = _cert_tags(root)
    current = load_asset(asset_file).get("x-tags")
    kept = (
        [t for t in current if normalize_tag_id(str(t)) in cert_tags]
        if isinstance(current, list)
        else []
    )
    given = [t for t in object_values["tags"] or [] if normalize_tag_id(str(t)) not in cert_tags]
    return {**object_values, "tags": given + kept}


class CertificationRefusedError(Exception):
    """Niveau introuvable, ou restreint sans la capacité « Gouvernance : certifier »."""

    def __init__(self, code: str, status: int, certification: str) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.certification = certification


async def certify(
    target: CurationTarget, slug: str, path: str, certification: str, *, can_certify: bool
) -> WriteResult:
    """Assigner un niveau de certification à un asset (ticket bee7bfb1) : son tag est
    écrit dans `x-tags`, à la place de tout autre tag de certification (un seul niveau
    par asset). `certification` vide retire le niveau. Un niveau restreint demande la
    capacité « Gouvernance : certifier » (`can_certify`). Lève AssetNotRetainedError
    ou CertificationRefusedError."""
    touched: list[str] = []

    def change(root: Path) -> None:
        asset_file = asset_to_rewrite(root, slug, path)
        if asset_file is None:
            raise AssetNotRetainedError(path)
        certs = read_certs(root)
        chosen = None
        if certification:
            chosen = next((c for c in certs if c.id == certification), None)
            if chosen is None or not chosen.tag:
                raise CertificationRefusedError("certification_not_found", 404, certification)
            if chosen.restricted and not can_certify:
                raise CertificationRefusedError("certification_restricted", 403, certification)
        cert_tags = {normalize_tag_id(c.tag) for c in certs if c.tag}
        asset = load_asset(asset_file)
        current = asset.get("x-tags")
        tags = [
            t
            for t in (current if isinstance(current, list) else [])
            if normalize_tag_id(str(t)) not in cert_tags
        ]
        if chosen is not None:
            tags.append(normalize_tag_id(chosen.tag))
        if tags:
            asset["x-tags"] = tags
        else:
            asset.pop("x-tags", None)
        write_asset(asset_file, asset)

    def write(root: Path) -> None:
        touched[:] = _touched_files(root, slug, path, change)

    followed = Followed()
    intent = f"curation {slug} : certifier {path} ({certification or 'aucun niveau'})"
    revision = await target.write(intent, _following(slug, write, followed))
    return _result(revision, slug, touched, followed)


class ClassificationRefusedError(Exception):
    """Déclaration refusée : schéma inconnu, niveau inconnu, ou plusieurs valeurs
    pour un schéma à valeur unique."""

    def __init__(self, scheme: str, reason: str, field: str = "") -> None:
        super().__init__(reason)
        self.scheme = scheme
        self.reason = reason
        self.field = field


def _stored_values(
    schemes: dict[str, Scheme], values: dict[str, list[str]], field: str
) -> dict[str, Any]:
    """Valide une déclaration et la met sous la forme stockée : un nom pour un
    schéma à valeur unique, une liste pour un multi-valeurs, [] pour un retrait."""
    out: dict[str, Any] = {}
    for scheme_id, raw in values.items():
        names = [n for n in dict.fromkeys(raw) if n.strip()]
        scheme = schemes.get(scheme_id)
        reason = check_declaration(scheme, names)
        if reason is not None:
            raise ClassificationRefusedError(scheme_id, reason, field)
        if not names or scheme is None:
            out[scheme_id] = []
        else:
            out[scheme_id] = names if scheme.multi_value else names[0]
    return out


async def classify(
    target: CurationTarget,
    slug: str,
    path: str,
    object_values: dict[str, list[str]] | None,
    field_values: dict[str, dict[str, list[str]]],
) -> WriteResult:
    """Déclarer ou retirer la classification de l'asset et de ses champs (ticket
    5e8680d7), dans son `.extend.yaml`. Les valeurs sont validées contre les
    schémas de classification **de la vue écrite** (ceux que l'écran montre).
    Lève AssetNotRetainedError, UnknownFieldsError (mode strict) ou
    ClassificationRefusedError."""
    touched: list[str] = []

    def write(root: Path) -> None:
        schemes = {s.id: s for s in read_schemes(root)}
        obj = _stored_values(schemes, object_values, "") if object_values is not None else None
        per_field = {
            name: _stored_values(schemes, values, name) for name, values in field_values.items()
        }
        if target.strict:
            _check_fields(_properties(root, slug, path), list(field_values))
        inner = classify_asset_fn(slug, path, obj, per_field)
        touched[:] = _touched_files(root, slug, path, inner)

    followed = Followed()
    revision = await target.write(
        f"curation {slug} : classer {path}", _following(slug, write, followed)
    )
    return _result(revision, slug, touched, followed)


async def refresh(target: CurationTarget, slug: str, paths: list[str] | None) -> WriteResult:
    """Rafraîchir depuis le brut en base les assets retenus (tous si `paths` est
    None). Ne touche que ceux qui changeraient ; sans changement, rien n'est écrit."""
    assets = await target.workdir.read_branch(
        target.space.id,
        target.branch_ref,
        target.space.repo_url,
        target.username,
        target.token,
        lambda root: read_source_assets(root, slug),
    )
    wanted = sorted(assets) if paths is None else [p for p in paths if p in assets]
    raws = await target.raw_schemas(slug, wanted)
    changed = refresh_targets(assets, raws, paths)
    if not changed:
        return WriteResult(None)
    intent = f"curation {slug} : rafraîchir {len(changed)} asset(s) : {', '.join(changed)}"
    followed = Followed()
    revision = await target.write(
        intent, _following(slug, refresh_assets_fn(slug, changed, raws), followed)
    )
    return _result(revision, slug, changed, followed)


# --- Règles de tri ------------------------------------------------------------------------


def clean_tri_rules(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Forme enregistrée d'une règle : cible, motif, genre, et libellé s'il est
    renseigné."""
    cleaned: list[dict[str, Any]] = []
    for rule in rules:
        item: dict[str, Any] = {
            "target": rule.get("target"),
            "pattern": rule.get("pattern"),
            "kind": rule.get("kind"),
        }
        label = str(rule.get("label") or "").strip()
        if label:
            item["label"] = label
        cleaned.append(item)
    return cleaned


async def set_tri_rules(
    target: CurationTarget, slug: str, rules: list[dict[str, Any]]
) -> tuple[WriteResult, list[dict[str, Any]]]:
    """Remplacer les règles de tri d'une source (liste vide = aucune règle).
    Lève RulesInvalidError, SourceMissingError, ManifestError (manifeste illisible)."""
    cleaned = clean_tri_rules(rules)
    errors = validate_tri_rules(cleaned)
    if errors:
        raise RulesInvalidError(errors)
    try:
        revision = await target.write(
            f"curation {slug} : règles de tri", set_tri_rules_fn(slug, cleaned)
        )
    except FileNotFoundError:
        raise SourceMissingError(slug) from None
    paths = [f"{source_rel_dir(slug)}/{MANIFEST_FILENAME}"] if revision else []
    return WriteResult(revision, paths), cleaned


# --- Revue des changements -------------------------------------------------------------------


async def read_review(target: CurationTarget, slug: str) -> tuple[str, ReviewResult]:
    """La revue des changements du brut d'une source, limitée aux assets retenus :
    (tête publiée, revue). Le brut vient de la base, la collecte d'avant comparée à la
    dernière (ticket 8e38a05e) ; les assets et les règles de tri, de la vue de la
    personne. La tête publiée garde l'application des décisions (`apply_review`). Une
    lecture mesurée : la vue et le raw en base (ticket 558ea09f)."""
    async with measured_read(
        "curation_review", space_id=str(target.space.id), branch=target.branch_ref
    ):
        head_sha, (assets, rules) = await target.workdir.review_inputs(
            target.space.id,
            target.branch_ref,
            target.space.repo_url,
            target.username,
            target.token,
            lambda root: (read_source_assets(root, slug), read_tri_rules(root, slug)),
        )
        async with target.workdir.db() as conn:
            base, head = await db_review_raw(conn, target.space.id, slug, assets)
    return head_sha, build_review(base, head, assets, rules)


def invalid_review_decisions(review: ReviewResult, decisions: ReviewDecisions) -> list[str]:
    """Mode strict : décisions qui ne visent pas un élément de la revue, ou pas
    un élément de la bonne nature. Vide = toutes les décisions sont valides.

    rafraîchir ↔ champ « changed », reprendre ↔ champ « appeared », retirer un
    champ ↔ champ « disappeared », retirer un objet ↔ objet « object-disappeared »,
    retenir un objet ↔ objet « new »."""
    objects = {o.path: o for o in review.objects}

    def field_change(path: str, name: str) -> str | None:
        obj = objects.get(path)
        found = next((f for f in obj.fields if f.name == name), None) if obj else None
        return found.change if found else None

    bad: list[str] = []
    for kind, grouped, expected in (
        ("apply_fields", decisions.apply_fields, "changed"),
        ("take_fields", decisions.take_fields, "appeared"),
        ("remove_fields", decisions.remove_fields, "disappeared"),
    ):
        for path, names in sorted(grouped.items()):
            bad.extend(
                f"{kind}:{path}#{name}" for name in names if field_change(path, name) != expected
            )
    for kind, paths, expected in (
        ("remove_objects", decisions.remove_objects, "object-disappeared"),
        ("retain_objects", decisions.retain_objects, "new"),
    ):
        for path in paths:
            obj = objects.get(path)
            if obj is None or obj.status != expected:
                bad.append(f"{kind}:{path}")
    return bad


def review_paths(slug: str, decisions: ReviewDecisions) -> list[str]:
    """Chemins qu'une revue appliquée peut toucher : les assets visés."""
    names = (
        set(decisions.apply_fields)
        | set(decisions.take_fields)
        | set(decisions.remove_fields)
        | set(decisions.remove_objects)
        | set(decisions.retain_objects)
    )
    return [asset_repo_path(slug, n) for n in sorted(names)]


async def apply_review(
    target: CurationTarget,
    slug: str,
    head_sha: str,
    decisions: ReviewDecisions,
) -> WriteResult:
    """Appliquer des décisions de revue, en une écriture dans le brouillon. Si la
    branche publiée a bougé depuis la lecture de la revue (tête ≠ `head_sha`),
    WorkdirError « review_stale » avant toute écriture : les décisions visaient
    une comparaison qui n'est plus la bonne. Un changement non décidé est laissé
    tel quel. Plus de point de reprise (ticket docflow aad1d3c6)."""
    raws = await target.raw_schemas(slug, review_raw_paths(decisions))
    followed = Followed()
    revision = await target.write(
        f"curation {slug} : décisions de revue appliquées",
        _following(slug, apply_review_fn(slug, decisions, raws), followed),
        expect_head=head_sha,
    )
    if not revision:
        return WriteResult(revision)
    return WriteResult(
        revision, review_paths(slug, decisions), list(followed.changes), list(followed.paths)
    )
