"""Le dataset dérivé suit son asset (ticket docflow f4cf2f77, epic « Modèle
sémantique Ossie »).

Un dataset dérivé est en lecture seule : sa structure vient de son asset. Gael,
29/11/2026 : la Curation couvre déjà le passage raw → asset (revue des
changements du brut, « Rafraîchir un asset ») ; ce module couvre le passage
asset → dataset dérivé, sans refaire de comparaison avec raw :

- un champ de l'asset change de type → le `datatype` du champ suit ;
- la description et le libellé d'un champ, et la description du dataset, suivent
  ceux de l'asset (Gael, 06/12/2026 : « je ne vois pas les descriptions dans
  l'objet dataset »). Un dataset dérivé ne s'édite pas : ses textes ne pouvaient
  venir que de l'asset, et une description rédigée dans la Curation après l'ajout
  au domaine n'y arrivait jamais. Comme le lien de référentiel, c'est une
  modification écrite, pas un effet signalé ;
- un champ retiré de l'asset → le champ disparaît du dataset, avec les relations,
  les références et les clés qui le citent ; chaque effet est rendu (`Change`)
  pour être signalé ;
- le lien de référentiel d'un champ suit celui de sa propriété (ticket 65235f64) ;
- un champ ajouté à l'asset n'est **jamais** ajouté seul : `asset_states` le
  propose (« champs disponibles »), `add_fields` le reprend sur demande ;
- un asset dont l'objet raw a disparu (orphelin : absent du raw de l'espace, en
  base, ticket 8e38a05e) ou qui a été retiré ne change rien au dataset :
  `asset_states` le dit, l'écran du domaine le signale. Rien n'est supprimé.

Moment : à chaque écriture d'un asset dans la Curation (`follow_source`), dans le
même enregistrement du brouillon : un domaine n'est jamais en retard sur ses
assets.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ossie_studio.domains.derive import asset_properties, datatype_of, field_from_property
from ossie_studio.domains.documents import (
    DOMAINS_DIR,
    AssetRef,
    Dataset,
    Domain,
    DomainError,
    domain_file_names,
    list_domains,
    write_domain,
)
from ossie_studio.governance.repo import read_certs
from ossie_studio.governance.tags import normalize_tag_id
from ossie_studio.parsers.conventions import SchemaReadError
from ossie_studio.parsers.enum_members import enum_members_of
from ossie_studio.sources.asset_files import load_asset
from ossie_studio.sources.paths import safe_assets_path
from ossie_studio.sources.referentiel_links import link_of

if TYPE_CHECKING:
    from ossie_studio.sources.raw_reads import RawState

# Natures d'un effet signalé (`Change.kind`).
DATATYPE = "datatype"
FIELD_REMOVED = "field_removed"
RELATIONSHIP_REMOVED = "relationship_removed"
REFERENCE_REMOVED = "reference_removed"
PRIMARY_KEY_REMOVED = "primary_key_removed"
UNIQUE_KEY_REMOVED = "unique_key_removed"

# État de l'asset d'un dataset dérivé (`AssetState.state`).
ASSET_OK = "ok"
ASSET_ORPHAN = "orphan"  # l'objet raw de l'asset a disparu
ASSET_MISSING = "missing"  # l'asset n'est plus retenu (ou effacé avec sa source)


@dataclass(frozen=True)
class Change:
    """Effet sur un domaine d'un changement d'asset, à signaler."""

    domain: str
    dataset: str
    kind: str
    # Champ, relation, référence, ou colonnes de la clé retirée (« a, b »).
    name: str
    before: str = ""  # datatype : type d'avant
    after: str = ""  # datatype : type d'après


@dataclass
class Followed:
    """Ce que le suivi a fait : effets signalés et fichiers de domaine touchés
    (chemins du dépôt, exacts : seuls ceux dont le contenu a changé)."""

    changes: list[Change] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)


def _key_of(f_property: str, f_name: str) -> str:
    return f_property or f_name


def _drop_links(domain: Domain, ds: Dataset, removed: set[str]) -> list[Change]:
    """Retire du domaine ce qui cite un champ retiré du dataset `ds`."""
    changes: list[Change] = []

    def change(kind: str, name: str) -> None:
        changes.append(Change(domain.name, ds.name, kind, name))

    kept_relations = []
    for r in domain.relationships:
        if (r.from_dataset == ds.name and set(r.from_columns) & removed) or (
            r.to_dataset == ds.name and set(r.to_columns) & removed
        ):
            change(RELATIONSHIP_REMOVED, r.name)
            continue
        kept_relations.append(r)
    domain.relationships = kept_relations

    kept_refs = []
    for ref in domain.references:
        if ref.from_dataset == ds.name and ref.field in removed:
            change(REFERENCE_REMOVED, ref.name)
            continue
        kept_refs.append(ref)
    domain.references = kept_refs

    # Une clé privée d'une colonne n'est plus la même clé : elle tombe en entier.
    if set(ds.primary_key) & removed:
        change(PRIMARY_KEY_REMOVED, ", ".join(ds.primary_key))
        ds.primary_key = []
    kept_keys = []
    for key in ds.unique_keys:
        if set(key) & removed:
            change(UNIQUE_KEY_REMOVED, ", ".join(key))
            continue
        kept_keys.append(key)
    ds.unique_keys = kept_keys
    return changes


def _text(node: dict[str, Any], *keys: str) -> str:
    """Le premier texte non vide de `node` parmi `keys`, comme à la dérivation
    (`derive.field_from_property`, `derive.dataset_from_asset`)."""
    return next((str(node[k]) for k in keys if node.get(k)), "")


def follow_asset(domain: Domain, key: AssetRef, asset: dict[str, Any]) -> tuple[bool, list[Change]]:
    """Fait suivre à chaque dataset dérivé de l'asset `key` la structure de
    l'asset. Rend (domaine modifié, effets à signaler) ; un lien de référentiel
    qui suit est une modification, pas un effet signalé (on vient de le poser)."""
    props = asset_properties(asset)
    changed = False
    changes: list[Change] = []
    for ds in domain.datasets:
        if not ds.derived or ds.asset != key:
            continue
        description = _text(asset, "x-description", "description")
        if description != ds.description:
            ds.description = description
            changed = True
        kept = []
        removed: set[str] = set()
        for f in ds.fields:
            prop = props.get(_key_of(f.property, f.name))
            if prop is None:
                removed.add(f.name)
                changes.append(Change(domain.name, ds.name, FIELD_REMOVED, f.name))
                continue
            datatype = datatype_of(prop)
            if datatype != f.datatype:
                changes.append(Change(domain.name, ds.name, DATATYPE, f.name, f.datatype, datatype))
                f.datatype = datatype
            texts = (_text(prop, "x-description", "description"), _text(prop, "x-businessName"))
            if texts != (f.description, f.label):
                f.description, f.label = texts
                changed = True
            link = link_of(prop)
            if link != f.referentiel:
                f.referentiel = link
                changed = True
            kept.append(f)
        if removed:
            ds.fields = kept
            changes.extend(_drop_links(domain, ds, removed))
    return changed or bool(changes), changes


def _domain_files(root: Path, name: str) -> dict[str, bytes]:
    """Le contenu de chaque fichier du domaine, par chemin du dépôt."""
    base = root / DOMAINS_DIR
    return {
        f"{DOMAINS_DIR}/{file}": (base / file).read_bytes()
        for file in domain_file_names(root, name)
    }


def _asset_loader(root: Path, source: str) -> Callable[[str], dict[str, Any] | None]:
    """Lit (une fois) les assets d'une source ; None : absent ou illisible."""
    cache: dict[str, dict[str, Any] | None] = {}
    try:
        assets_dir: Path | None = safe_assets_path(root, source)
    except ValueError:
        assets_dir = None

    def load(path: str) -> dict[str, Any] | None:
        if path not in cache:
            file = assets_dir / path if assets_dir is not None else None
            try:
                cache[path] = load_asset(file) if file is not None and file.is_file() else None
            except (SchemaReadError, OSError):
                cache[path] = None
        return cache[path]

    return load


def read_asset(root: Path, ref: AssetRef) -> dict[str, Any] | None:
    """L'asset d'un dataset dérivé ; None : absent ou illisible."""
    return _asset_loader(root, ref.source)(ref.path)


def follow_source(root: Path, source: str) -> Followed:
    """Fait suivre leurs assets aux datasets dérivés des assets de la source
    `source`, dans tous les domaines de la vue `root` ; écrit les domaines
    modifiés. Un asset absent (retiré, effacé avec sa source) ne change rien :
    il est signalé ailleurs (`asset_states`, règle de publication des
    domaines). Un domaine illisible ou que l'écriture refuse est laissé tel
    quel : la Curation n'a pas à échouer pour lui, il sera signalé à son
    ouverture."""
    load = _asset_loader(root, source)
    out = Followed()
    for domain in list_domains(root):
        mine = {d.asset for d in domain.datasets if d.derived and d.asset}
        refs = sorted((r for r in mine if r.source == source), key=lambda r: r.path)
        changed = False
        changes: list[Change] = []
        for ref in refs:
            asset = load(ref.path)
            if asset is None:
                continue
            touched, found = follow_asset(domain, ref, asset)
            changed = changed or touched
            changes.extend(found)
        if not changed:
            continue
        before = _domain_files(root, domain.name)
        try:
            write_domain(root, domain)
        except DomainError:
            continue
        after = _domain_files(root, domain.name)
        # Un jeu de fichiers par dataset (ticket 8962ed8d) : seuls ceux du dataset
        # qui suit changent ; un fichier apparu ou disparu compte aussi.
        out.paths.extend(
            p for p in sorted(before.keys() | after.keys()) if before.get(p) != after.get(p)
        )
        out.changes.extend(changes)
    return out


# --- Lecture : état de l'asset et champs disponibles ------------------------------


@dataclass(frozen=True)
class AvailableField:
    """Propriété de l'asset que le dataset dérivé ne reprend pas (encore)."""

    name: str
    datatype: str


@dataclass(frozen=True)
class AssetState:
    state: str  # ok | orphan | missing
    available: list[AvailableField] = field(default_factory=list)
    # Tags propres de l'asset (niveau objet, ticket c3439b15), sans celui de la
    # certification : comme dans la Curation, il n'est pas un tag ordinaire.
    tags: list[str] = field(default_factory=list)
    # Membres de l'enum de l'asset (ticket a972e813), lus à l'affichage : le
    # modèle Ossie du dataset n'a pas où les ranger, et les recopier dans le
    # domaine les ferait diverger de l'asset.
    enum_members: list[dict[str, Any]] = field(default_factory=list)


def _own_tags(asset: dict[str, Any], cert_tags: set[str]) -> list[str]:
    raw = asset.get("x-tags")
    if not isinstance(raw, list):
        return []
    return [str(t) for t in raw if normalize_tag_id(str(t)) not in cert_tags]


def _available(ds: Dataset, asset: dict[str, Any]) -> list[AvailableField]:
    taken = {_key_of(f.property, f.name) for f in ds.fields}
    return [
        AvailableField(name, datatype_of(prop))
        for name, prop in asset_properties(asset).items()
        if name not in taken
    ]


def asset_states(root: Path, domain: Domain, raw: RawState) -> dict[str, AssetState]:
    """État de l'asset de chaque dataset dérivé (nom du dataset → état), et les
    champs disponibles de ceux dont l'asset est présent. L'asset est lu dans la vue
    `root`, son objet raw cherché dans le raw de l'espace en base (`raw`). Lecture
    seule."""
    loaders: dict[str, Callable[[str], dict[str, Any] | None]] = {}
    out: dict[str, AssetState] = {}
    cert_tags = {normalize_tag_id(c.tag) for c in read_certs(root) if c.tag}
    for ds in domain.datasets:
        if not ds.derived or ds.asset is None:
            continue
        source, path = ds.asset.source, ds.asset.path
        load = loaders.setdefault(source, _asset_loader(root, source))
        asset = load(path)
        if asset is None:
            out[ds.name] = AssetState(ASSET_MISSING)
            continue
        state = ASSET_OK if raw.has(source, path) else ASSET_ORPHAN
        out[ds.name] = AssetState(
            state, _available(ds, asset), _own_tags(asset, cert_tags), enum_members_of(asset)
        )
    return out


def add_fields(domain: Domain, dataset: str, asset: dict[str, Any], names: list[str]) -> list[str]:
    """Reprend dans le dataset dérivé `dataset` des champs disponibles de son
    asset, à la demande (jamais seul). Ils s'ajoutent à la fin, dans l'ordre des
    propriétés de l'asset : les champs déjà là ne bougent pas. Rend les champs
    ajoutés ; lève DomainError."""
    ds = domain.dataset(dataset)
    if ds is None:
        raise DomainError("dataset_not_found", dataset)
    if not ds.derived or ds.asset is None:
        raise DomainError("dataset_not_derived", dataset)
    available = {a.name for a in _available(ds, asset)}
    wanted = set(names)
    if not wanted:
        raise DomainError("field_name_required", dataset)
    missing = next((n for n in names if n not in available), None)
    if missing is not None:
        raise DomainError("field_not_available", missing)
    taken = {f.name for f in ds.fields}
    clash = next((n for n in names if n in taken), None)
    if clash is not None:
        raise DomainError("field_name_taken", clash)
    added = [
        field_from_property(name, prop)
        for name, prop in asset_properties(asset).items()
        if name in wanted
    ]
    ds.fields.extend(added)
    return [f.name for f in added]
