"""Dataset manuel d'un domaine : créé et modifié à la main, sans lien avec raw
(ticket docflow 1c68a20a, epic « Modèle sémantique Ossie »).

Gael, 19/11/2026 : « Deux types de dataset. Les datasets qui dérivent d'un raw
[...] et ceux que l'on construit à la main. » Un dataset manuel est un `Dataset`
ordinaire, `derived: false` et sans asset : aucun format nouveau.

- **consultable** (décision du 24/11 : on garde oui / non) : `source` saisi (table,
  vue ou requête SQL), le dataset va dans `<domaine>.<nom>.dataset.yaml` ; sinon
  virtuel, dans `<domaine>.<nom>.vdataset.yaml`, avec
  `source: manuel:<domaine>/<dataset>` écrit ici.
- un champ d'un dataset virtuel a pour expression son nom (rien à saisir) ;
- le type d'un champ est facultatif et pris dans `DATATYPES` (Ossie 0.3), dans le
  `.extend.yaml` du dataset ;
- renommer un champ ou le dataset fait suivre relations, références et clés ;
  supprimer un champ retire les liens qui l'utilisent. Ces effets sont d'abord
  listés (`impacts`) : l'écran les montre avant de confirmer ;
- un dataset **dérivé** ne se modifie pas ici, sauf son nom (ticket a35376b9) :
  même suivi des liens, même confirmation (`_rename_derived`) ;
- le slug du nom nomme les fichiers du dataset (ticket 8962ed8d) : un nom dont le
  slug est déjà celui d'un autre dataset du domaine est refusé, en nommant cet
  autre dataset ;
- renommer le dataset est noté dans le domaine (`Domain.rename_dataset`) : à
  l'écriture, les mises en page des diagrammes le suivent (ticket 05744921).

Fonctions pures, appelées par l'API dans le brouillon de la personne.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from ossie_studio.domains.documents import (
    DATATYPES,
    Dataset,
    Domain,
    DomainError,
    DomainField,
    check_domain,
    dataset_slug,
)

MANUAL_SOURCE_PREFIX = "manuel:"


def manual_source(domain: str, dataset: str) -> str:
    """`source` d'un dataset manuel virtuel (Gael, 24/11), sur le modèle de
    `raw:<source>/<fichier>` des datasets virtuels tirés de raw."""
    return f"{MANUAL_SOURCE_PREFIX}{domain}/{dataset}"


@dataclass
class FieldInput:
    name: str
    expression: str = ""
    datatype: str = ""
    description: str = ""
    label: str = ""
    # Nom du champ avant modification : c'est ce qui distingue un renommage
    # (les liens suivent) d'une suppression suivie d'un ajout (les liens tombent).
    previous: str = ""


@dataclass
class DatasetInput:
    name: str
    consultable: bool = True
    source: str = ""
    description: str = ""
    fields: list[FieldInput] = field(default_factory=list)
    primary_key: list[str] = field(default_factory=list)
    unique_keys: list[list[str]] = field(default_factory=list)


@dataclass(frozen=True)
class Impact:
    """Un lien du domaine touché par la modification : `follows` (renommage
    suivi) ou `removed` (le champ ou le dataset qu'il utilise disparaît). Hors du
    domaine (`citation_rights`) : `forbidden` ou `locked`, bloquants, et `count` au
    lieu d'un nom quand la personne ne peut pas lire ce qui est cité."""

    kind: str  # relationship | reference | metric | definition | carto_object
    name: str
    effect: str  # follows | removed | forbidden | locked
    count: int | None = None


def _valid_name(raw: str) -> str:
    """Le nom d'un dataset, manuel ou dérivé (même règle pour les deux)."""
    name = raw.strip()
    if not name or "/" in name:
        # « / » sépare domaine et dataset dans `manuel:<domaine>/<dataset>`.
        raise DomainError("dataset_name_invalid", name)
    return name


def _build(domain: Domain, data: DatasetInput) -> Dataset:
    name = _valid_name(data.name)
    source = data.source.strip()
    if data.consultable and not source:
        raise DomainError("dataset_source_required", name)
    fields: list[DomainField] = []
    seen: set[str] = set()
    for f in data.fields:
        fname = f.name.strip()
        if not fname:
            raise DomainError("field_name_required", name)
        if fname in seen:
            raise DomainError("field_name_taken", fname)
        seen.add(fname)
        # Virtuel : l'expression est le nom du champ (ticket) ; consultable : nom
        # de colonne ou expression SQL, obligatoire dans la spécification Ossie.
        expression = f.expression.strip() if data.consultable else fname
        if not expression:
            raise DomainError("field_expression_required", fname)
        if f.datatype and f.datatype not in DATATYPES:
            raise DomainError("field_datatype_invalid", f"{fname} : {f.datatype}")
        fields.append(
            DomainField(
                name=fname,
                expression=expression,
                description=f.description.strip(),
                label=f.label.strip(),
                datatype=f.datatype,
            )
        )
    for key in [data.primary_key, *data.unique_keys]:
        missing = next((k for k in key if k not in seen), None)
        if missing is not None:
            raise DomainError("key_field_missing", missing)
    return Dataset(
        name=name,
        source=source if data.consultable else manual_source(domain.name, name),
        consultable=data.consultable,
        derived=False,
        description=data.description.strip(),
        fields=fields,
        primary_key=list(data.primary_key),
        unique_keys=[list(k) for k in data.unique_keys if k],
    )


def _renames(old: Dataset | None, data: DatasetInput) -> tuple[dict[str, str], set[str]]:
    """(ancien nom → nouveau nom) des champs renommés, et champs supprimés."""
    if old is None:
        return {}, set()
    before = {f.name for f in old.fields}
    renamed = {
        f.previous: f.name.strip()
        for f in data.fields
        if f.previous and f.previous in before and f.previous != f.name.strip()
    }
    # Un `previous` inconnu (écran resté sur un état ancien) retombe sur le nom :
    # un champ déjà renommé n'est pas pris pour une suppression.
    kept = {f.previous if f.previous in before else f.name.strip() for f in data.fields}
    return renamed, before - kept


def _apply(
    domain: Domain, old_name: str | None, new: Dataset, renamed: dict[str, str], removed: set[str]
) -> list[Impact]:
    """Fait suivre les liens du domaine ; rend ce qui a été touché."""
    impacts: list[Impact] = []
    ds_renamed = old_name is not None and old_name != new.name

    def column(ds: str, col: str) -> str:
        return renamed.get(col, col) if ds == old_name else col

    kept_relations = []
    for r in domain.relationships:
        from_mine, to_mine = r.from_dataset == old_name, r.to_dataset == old_name
        lost = (from_mine and set(r.from_columns) & removed) or (
            to_mine and set(r.to_columns) & removed
        )
        if lost:
            impacts.append(Impact("relationship", r.name, "removed"))
            continue
        touched = (from_mine or to_mine) and (
            ds_renamed
            or (from_mine and any(c in renamed for c in r.from_columns))
            or (to_mine and any(c in renamed for c in r.to_columns))
        )
        r.from_columns = [column(r.from_dataset, c) for c in r.from_columns]
        r.to_columns = [column(r.to_dataset, c) for c in r.to_columns]
        if from_mine:
            r.from_dataset = new.name
        if to_mine:
            r.to_dataset = new.name
        if touched:
            impacts.append(Impact("relationship", r.name, "follows"))
        kept_relations.append(r)
    domain.relationships = kept_relations

    kept_refs = []
    for ref in domain.references:
        if ref.from_dataset == old_name and ref.field in removed:
            impacts.append(Impact("reference", ref.name, "removed"))
            continue
        touched = (old_name in (ref.from_dataset, ref.to_dataset) and ds_renamed) or (
            ref.from_dataset == old_name and ref.field in renamed
        )
        if ref.from_dataset == old_name:
            ref.field = renamed.get(ref.field, ref.field)
            ref.from_dataset = new.name
        if ref.to_dataset == old_name:
            ref.to_dataset = new.name
        if touched:
            impacts.append(Impact("reference", ref.name, "follows"))
        kept_refs.append(ref)
    domain.references = kept_refs

    # Une métrique de modèle (ticket 68acadff) suit le renommage de ses datasets ; son
    # expression, saisie à la main, n'est pas réécrite.
    for m in domain.metrics:
        if ds_renamed and old_name in m.datasets:
            m.datasets = [new.name if d == old_name else d for d in m.datasets]
            impacts.append(Impact("metric", m.name, "follows"))
    return impacts


def _refuse_slug_taken(domain: Domain, old: Dataset | None, name: str) -> None:
    """Le slug du nom nomme les fichiers (ticket 8962ed8d) : « Client web » puis
    « client-web » se disputeraient les mêmes. Refusé en nommant le dataset déjà
    présent ; un nom identique reste le refus `dataset_name_taken`."""
    slug = dataset_slug(name)
    holder = next(
        (
            d
            for d in domain.datasets
            if d is not old and d.name != name and dataset_slug(d.name) == slug
        ),
        None,
    )
    if slug and holder is not None:
        raise DomainError("dataset_slug_taken", holder.name)


def _rename_derived(domain: Domain, old: Dataset, raw_name: str) -> tuple[Dataset, list[Impact]]:
    """Renomme un dataset dérivé (ticket a35376b9) : seul son nom change. L'asset, le
    lien `asset {source, path}`, la `source` Ossie et les champs restent ceux de
    l'asset ; le suivi de l'asset (`domains.follow`) retrouve le dataset par ce lien,
    jamais par son nom, et un ajout d'asset le reconnaît de même (`derive.plan_add`) :
    il n'est pas recréé sous l'ancien nom. Les liens suivent par `_apply`, le même
    mécanisme que pour un dataset manuel (le ticket interdit d'en écrire un second)."""
    new = replace(old, name=_valid_name(raw_name))
    if new.name == old.name:
        return old, []
    if domain.dataset(new.name) is not None:
        # Avant `_apply` : un refus ne laisse aucun lien déjà réécrit en mémoire.
        raise DomainError("dataset_name_taken", new.name)
    _refuse_slug_taken(domain, old, new.name)
    impacts = _apply(domain, old.name, new, {}, set())
    domain.datasets[domain.datasets.index(old)] = new
    check_domain(domain)
    # Comme un dataset manuel : ses mises en page de diagramme le suivent (05744921).
    domain.rename_dataset(old.name, new.name)
    return new, impacts


def save_manual_dataset(
    domain: Domain, data: DatasetInput, current: str | None = None, *, structure: bool = True
) -> tuple[Dataset, list[Impact]]:
    """Crée (`current` None) ou remplace le dataset manuel `current` dans
    `domain`, liens suivis ; rend le dataset et les liens touchés. Le domaine est
    vérifié en entier (`check_domain`) : un passage consultable ↔ virtuel qui
    laisserait une relation entre deux documents est refusé en la nommant.

    `structure` faux : l'appel ne porte que le nom. C'est la seule modification
    admise d'un dataset dérivé (renommage, ticket a35376b9) ; un appel qui porte
    une structure pour un dataset dérivé reste refusé, car elle vient de l'asset."""
    old: Dataset | None = None
    if current is not None:
        old = domain.dataset(current)
        if old is None:
            raise DomainError("dataset_not_found", current)
        if old.derived:
            if structure:
                # Refus plutôt qu'oubli silencieux des autres valeurs envoyées : la
                # structure d'un dataset dérivé ne se modifie que par son asset.
                raise DomainError("dataset_derived_readonly", current)
            return _rename_derived(domain, old, data.name)
    new = _build(domain, data)
    _refuse_slug_taken(domain, old, new.name)
    if old is not None:
        # Le lien de référentiel d'un champ le suit quand il est renommé ; un champ
        # supprimé l'emporte, et son groupe de clé composée devient partiel, signalé
        # à l'écran (ticket 80bb56af, critère 4).
        before = {f.name: f.referentiel for f in old.fields}
        for f_in, f_new in zip(data.fields, new.fields, strict=True):
            f_new.referentiel = before.get(f_in.previous if f_in.previous in before else f_new.name)
    # Les clés suivent les renommages de champs saisis dans la même modification :
    # l'écran les envoie avec les nouveaux noms, rien à traduire ici.
    renamed, removed = _renames(old, data)
    impacts = _apply(domain, current, new, renamed, removed)
    if old is None:
        domain.datasets.append(new)
    else:
        domain.datasets[domain.datasets.index(old)] = new
    check_domain(domain)
    if current is not None:
        # Les mises en page des diagrammes suivent le nouveau nom à l'écriture du
        # domaine (ticket 05744921).
        domain.rename_dataset(current, new.name)
    return new, impacts


def detach_dataset(domain: Domain, name: str) -> Dataset:
    """Le dataset dérivé `name` devient un dataset manuel, en place (ticket f131a8a5).

    Gael, 10/12/2026, à la suppression d'une source : « on demande si on veut
    transformer les asset en dataset ». Sans cela, le dataset d'un asset supprimé reste
    dérivé, en lecture seule, et pointe vers un asset absent. Il garde son nom, ses
    champs (types, textes, liens de référentiel), ses clés, et les relations,
    références et métriques du domaine qui le citent : rien d'autre ne bouge.

    Le résultat a la forme exacte que `_build` donne à un dataset manuel, pour que
    l'écran du domaine le modifie comme les siens : un virtuel prend
    `manuel:<domaine>/<dataset>` et l'expression de chaque champ est son nom ; un
    consultable garde sa table et ses colonnes. La propriété d'asset de chaque champ
    est oubliée : elle désignait l'asset qui disparaît."""
    old = domain.dataset(name)
    if old is None:
        raise DomainError("dataset_not_found", name)
    if not old.derived:
        raise DomainError("dataset_not_derived", name)
    new = replace(
        old,
        derived=False,
        asset=None,
        source=old.source if old.consultable else manual_source(domain.name, old.name),
        fields=[
            replace(f, property="", expression=f.expression if old.consultable else f.name)
            for f in old.fields
        ],
    )
    domain.datasets[domain.datasets.index(old)] = new
    check_domain(domain)
    return new
