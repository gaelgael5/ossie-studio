"""Liens de référentiel sur les champs des datasets d'un domaine (tickets
docflow 65235f64 et 80bb56af, epic « Référentiels »).

Gael, 24/11/2026 : « il faut que dans les assets & datasets on puisse faire en
sorte qu'une propriété soit connectée sur un champ d'un référentiel. » Même lien
que sur un asset (`{schema, property, group?}`, voir `sources/referentiel_links`),
rangé sur le champ du dataset dans `domaines/<domaine>.<nom>.extend.yaml` : la
spécification Ossie n'a pas cette notion, aucun document Ossie n'en porte trace.

- **dataset dérivé** : le lien est **hérité** de l'asset, en lecture seule ; il le
  suit à chaque écriture de l'asset dans la Curation, dans le même enregistrement
  du brouillon (`domains.follow`, ticket f4cf2f77) ;
- **dataset manuel** (ticket 80bb56af) : on lie un champ comme une propriété
  d'asset, avec les mêmes règles (un seul référentiel par champ, clé composée
  complète obligatoire) : `link_manual_field`, `unlink_manual_field` ;
- l'état d'un lien (complet, partiel « clé 1/2 », cassé) se calcule comme pour un
  asset, sur les champs du dataset : un groupe de clé composée dont le dataset ne
  reprend qu'une propriété est partiel, la propriété absente nommée.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ossie_studio.domains.documents import Dataset, Domain
from ossie_studio.sources.referentiel_links import (
    LINK_X,
    LinkRefusedError,
    LinkTarget,
    LinkView,
    link_group,
    link_of,
    link_views,
    unlink,
)


def _pseudo_asset(ds: Dataset) -> dict[str, Any]:
    """Les champs du dataset sous la forme d'un asset, pour réutiliser les règles
    des liens d'asset sans les réécrire."""
    return {
        "properties": {
            f.name: ({LINK_X: dict(f.referentiel)} if f.referentiel else {}) for f in ds.fields
        }
    }


def field_link_views(ds: Dataset, targets: Mapping[str, LinkTarget]) -> dict[str, LinkView]:
    """État du lien de chaque champ lié (nom du champ → vue)."""
    return link_views(_pseudo_asset(ds), targets)


def _manual(domain: Domain, dataset: str) -> Dataset:
    ds = domain.dataset(dataset)
    if ds is None:
        raise LinkRefusedError("domain_dataset_not_found", 404, name=dataset)
    if ds.derived:
        # Lien hérité de l'asset, en lecture seule (ticket 65235f64).
        raise LinkRefusedError("dataset_derived_readonly", 409, detail=dataset)
    return ds


def _write_back(ds: Dataset, pseudo: dict[str, Any]) -> None:
    props = pseudo["properties"]
    for f in ds.fields:
        f.referentiel = link_of(props.get(f.name))


def link_manual_field(
    domain: Domain,
    dataset: str,
    target: LinkTarget,
    links: Mapping[str, str],
    replacing: str | None = None,
) -> list[str]:
    """Lie en une fois des champs d'un dataset manuel (`{champ : propriété du
    référentiel}`, tout le groupe d'une clé composée) ; mêmes refus que sur un
    asset (`link_group`). Rend les champs touchés."""
    ds = _manual(domain, dataset)
    pseudo = _pseudo_asset(ds)
    touched = link_group(pseudo, target, links, replacing)
    _write_back(ds, pseudo)
    return touched


def unlink_manual_field(domain: Domain, dataset: str, field_name: str) -> list[str]:
    """Délie le champ et tout son groupe ; rend les champs déliés."""
    ds = _manual(domain, dataset)
    pseudo = _pseudo_asset(ds)
    touched = unlink(pseudo, field_name)
    _write_back(ds, pseudo)
    return touched
