"""Les liens d'une définition vers le reste de l'espace (epic « Définitions d'entreprise »
b4ec4298).

**Objets de la cartographie** (ticket docflow 8b25f7c6) : la définition désigne des objets
(relations comprises) par leur identifiant `type/CLÉ` (règle d'identité de la cartographie,
ticket 421832ee), dans la rubrique `objets` de son fichier. Rien n'est écrit dans les
fichiers des objets : la fiche d'un objet retrouve les définitions qui le citent en lisant
les définitions.

Un objet disparu (supprimé, ou dont la clé a changé) reste cité : la définition l'affiche
comme introuvable, et la validation avant publication le signale en **avertissement** sur le
fichier de la définition (`definitions.rules`). Jamais de remplacement automatique d'une
référence par une autre.

L'objet se lit à son chemin, déduit de son type et de sa clé (`cartographie.model.object_path`) :
une lecture de fichier par référence, sans relire toute la cartographie.

**Données** (ticket docflow 68678a0d) : des datasets de domaine (rubrique `datasets` :
domaine et nom du dataset) et des champs d'assets (rubrique `champs` : source, fichier de
l'asset dans `sources/<source>/assets/`, nom de la propriété). Rien n'est écrit dans les
domaines ni dans les assets. Un champ d'asset est une propriété de premier niveau du schéma
de l'asset (les objets imbriqués sont des assets à part, reliés par `$ref`) : son nom est son
identifiant stable. Cible disparue (dataset retiré, asset ou champ supprimé) : même règle
que pour un objet, introuvable et averti.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import (
    CartoObject,
    object_path,
    parse_object,
    parse_type,
    split_ref,
    type_path,
)
from ossie_studio.domains.documents import DomainError, is_valid_domain_name, read_domain
from ossie_studio.parsers.conventions import SchemaReadError, is_schema_name
from ossie_studio.sources.asset_files import load_asset
from ossie_studio.sources.paths import ASSETS_DIR, SOURCES_DIR, is_valid_source_slug
from ossie_studio.tree_guard import is_plain_file

# `<slug du type>/<CLÉ>` : le type est obligatoire (une clé seule n'est unique que dans son
# type depuis le ticket 421832ee).
_OBJECT_REF = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*/[A-Z0-9]+(?:-[A-Z0-9]+)*$")


def is_object_ref(value: str) -> bool:
    return bool(_OBJECT_REF.fullmatch(value))


def find_object(root: Path, ref: str) -> CartoObject | None:
    """L'objet que désigne `ref` dans la vue, ou None s'il n'existe pas (ou plus)."""
    if not is_object_ref(ref):
        return None
    type_slug, key = split_ref(ref)
    file = root / object_path(type_slug or "", key)
    if not file.is_file():
        return None
    try:
        obj = parse_object(file.read_text(encoding="utf-8"))
    except (CartographieError, OSError, UnicodeDecodeError):
        return None
    return obj if obj.key == key and obj.type == type_slug else None


@dataclass
class ObjectReader:
    """Résout des références d'objets dans une vue, en gardant les titres des types lus."""

    root: Path
    _titles: dict[str, str] = field(default_factory=dict)

    def type_title(self, slug: str) -> str:
        if slug not in self._titles:
            title = slug
            file = self.root / type_path(slug)
            try:
                title = parse_type(slug, file.read_text(encoding="utf-8")).title or slug
            except (CartographieError, OSError, UnicodeDecodeError):
                pass
            self._titles[slug] = title
        return self._titles[slug]

    def entry(self, ref: str) -> dict[str, Any]:
        """Un objet cité, pour la fiche de la définition : son type (et son titre), sa clé,
        son nom, s'il est une relation, et s'il existe encore (`found`)."""
        type_slug, key = split_ref(ref)
        obj = find_object(self.root, ref)
        return {
            "ref": ref,
            "type": type_slug or "",
            "key": key,
            "type_title": self.type_title(type_slug) if type_slug else "",
            "name": obj.name if obj is not None else "",
            "relation": obj.is_relation if obj is not None else False,
            "found": obj is not None,
        }


def hidden_entry(ref: str) -> dict[str, Any]:
    """Un objet cité, montré à qui ne lit pas la cartographie : sa référence seule (ni son
    nom ni son existence, que le droit `cartographie:read` protège)."""
    type_slug, key = split_ref(ref)
    return {
        "ref": ref,
        "type": type_slug or "",
        "key": key,
        "type_title": "",
        "name": "",
        "relation": False,
        "found": None,
    }


def missing_objects(root: Path, refs: tuple[str, ...]) -> list[str]:
    """Les références (bien formées) qui ne désignent plus aucun objet de la vue."""
    return [r for r in refs if is_object_ref(r) and find_object(root, r) is None]


# --- Données : datasets de domaine et champs d'assets (ticket 68678a0d) ---------------------


@dataclass(frozen=True)
class DatasetRef:
    """Un dataset de domaine : le dataset nommé `dataset` du domaine `domaine` (ses
    fichiers : `domaines/<domaine>.<slug du nom>.*.yaml`)."""

    domain: str
    dataset: str

    def mapping(self) -> dict[str, str]:
        return {"domaine": self.domain, "dataset": self.dataset}

    @property
    def label(self) -> str:
        return f"{self.domain}/{self.dataset}"

    def is_valid(self) -> bool:
        return is_valid_domain_name(self.domain) and bool(self.dataset.strip())


@dataclass(frozen=True)
class FieldRef:
    """Un champ d'asset : la propriété `field` de `sources/<source>/assets/<asset>`."""

    source: str
    asset: str
    field: str

    def mapping(self) -> dict[str, str]:
        return {"source": self.source, "asset": self.asset, "champ": self.field}

    @property
    def label(self) -> str:
        return f"{self.source}/{self.asset}#{self.field}"

    def is_valid(self) -> bool:
        return (
            is_valid_source_slug(self.source)
            and is_schema_name(self.asset)
            and bool(self.field.strip())
        )


def _entries(raw: Any, keys: tuple[str, ...]) -> tuple[list[tuple[str, ...]], bool]:
    """Les entrées d'une rubrique (liste d'objets aux clés `keys`, valeurs textes), et vrai
    si la rubrique est bien formée (absente comprise)."""
    if raw is None:
        return [], True
    if not isinstance(raw, list):
        return [], False
    out: list[tuple[str, ...]] = []
    ok = True
    for item in raw:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in keys):
            ok = False
            continue
        out.append(tuple(str(item[k]).strip() for k in keys))
    return out, ok


def parse_datasets(raw: Any) -> tuple[tuple[DatasetRef, ...], bool]:
    entries, ok = _entries(raw, ("domaine", "dataset"))
    refs = tuple(DatasetRef(*e) for e in entries)
    return refs, ok and all(r.is_valid() for r in refs)


def parse_fields(raw: Any) -> tuple[tuple[FieldRef, ...], bool]:
    entries, ok = _entries(raw, ("source", "asset", "champ"))
    refs = tuple(FieldRef(*e) for e in entries)
    return refs, ok and all(r.is_valid() for r in refs)


@dataclass
class DataReader:
    """Résout des datasets et des champs dans une vue, en gardant les domaines et les
    assets déjà lus (une lecture par domaine, par asset)."""

    root: Path
    _domains: dict[str, Any] = field(default_factory=dict)
    _assets: dict[tuple[str, str], dict[str, Any] | None] = field(default_factory=dict)

    def domain(self, name: str) -> Any:
        if name not in self._domains:
            try:
                self._domains[name] = read_domain(self.root, name)
            except (DomainError, OSError, UnicodeDecodeError):
                self._domains[name] = None
        return self._domains[name]

    def asset(self, source: str, name: str) -> dict[str, Any] | None:
        key = (source, name)
        if key not in self._assets:
            data: dict[str, Any] | None = None
            if is_valid_source_slug(source) and is_schema_name(name):
                file = self.root / SOURCES_DIR / source / ASSETS_DIR / name
                # Ticket e0083d39 : un asset atteint par un lien symbolique (lui-même ou
                # un dossier parent) est introuvable, jamais lu (`tree_guard`).
                if is_plain_file(self.root, file):
                    try:
                        data = load_asset(file)
                    except (SchemaReadError, OSError, UnicodeDecodeError):
                        data = None
            self._assets[key] = data
        return self._assets[key]

    def has_dataset(self, ref: DatasetRef) -> bool:
        domain = self.domain(ref.domain) if ref.is_valid() else None
        return domain is not None and domain.dataset(ref.dataset) is not None

    def _property(self, ref: FieldRef) -> dict[str, Any] | None:
        asset = self.asset(ref.source, ref.asset) if ref.is_valid() else None
        props = asset.get("properties") if asset is not None else None
        prop = props.get(ref.field) if isinstance(props, dict) else None
        return prop if isinstance(prop, dict) else None

    def has_field(self, ref: FieldRef) -> bool:
        return self._property(ref) is not None

    def dataset_entry(self, ref: DatasetRef) -> dict[str, Any]:
        """Un dataset cité, pour la fiche de la définition : le libellé de son domaine, et
        s'il existe encore (`found`)."""
        domain = self.domain(ref.domain) if ref.is_valid() else None
        found = domain is not None and domain.dataset(ref.dataset) is not None
        return {
            "domain": ref.domain,
            "dataset": ref.dataset,
            "domain_label": (domain.label or domain.name) if domain is not None else "",
            "found": found,
        }

    def field_entry(self, ref: FieldRef) -> dict[str, Any]:
        """Un champ cité : le titre de l'asset, le nom métier du champ, et s'il existe
        encore (`found`)."""
        asset = self.asset(ref.source, ref.asset) if ref.is_valid() else None
        prop = self._property(ref)
        title = str(asset.get("title") or asset.get("$id") or ref.asset) if asset else ""
        return {
            "source": ref.source,
            "asset": ref.asset,
            "field": ref.field,
            "asset_title": title,
            "field_label": str(prop.get("x-businessName") or "") if prop is not None else "",
            "found": prop is not None,
        }


def hidden_dataset(ref: DatasetRef) -> dict[str, Any]:
    """Un dataset cité, montré à qui ne lit pas les données (`curation:read`)."""
    return {"domain": ref.domain, "dataset": ref.dataset, "domain_label": "", "found": None}


def hidden_field(ref: FieldRef) -> dict[str, Any]:
    """Un champ cité, montré à qui ne lit pas les données (`curation:read`)."""
    return {
        "source": ref.source,
        "asset": ref.asset,
        "field": ref.field,
        "asset_title": "",
        "field_label": "",
        "found": None,
    }
