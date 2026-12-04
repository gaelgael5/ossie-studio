"""Avertissements de publication sur les assets (ticket docflow 108a4a81).

En une seule lecture partagée des assets, des schémas de classification et des
référentiels de la vue (`read_curation_view`), le journal de validation signale,
**sans bloquer** :

- une valeur de classification portée par un asset qui ne correspond à aucun schéma
  ou niveau, ou plusieurs valeurs pour un schéma à valeur unique
  (`asset_classification_invalid`, `asset_field_classification_invalid` pour un champ,
  ticket 5e8680d7) ;
- un lien vers un référentiel cassé ou partiel (`asset_referentiel_link_broken`,
  `asset_referentiel_link_partial`, ticket 8269c642) ;
- des valeurs déclarées dans raw pour une propriété liée, absentes du référentiel
  (`asset_referentiel_values_missing`, ticket 4cbb5f50). Les valeurs du référentiel
  jamais utilisées ne sont qu'une information, montrée dans la Curation.

Les constats sont rangés sur le schéma de l'asset (`sources/<source>/assets/…`),
comme l'asset orphelin. Les énumérations citées par raw sont lues dans le raw de
l'espace, en base (ticket 8e38a05e) : la passe donne à la règle l'état raw chargé
avant elle, avec le contenu des fichiers que citent les propriétés liées
(`AssetChecksRule.raw_wanted`).
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from ossie_studio.drafts.validation import Finding, _digest
from ossie_studio.governance.classification_resolve import classify
from ossie_studio.sources.curation_assets import read_assets, read_curation_view
from ossie_studio.sources.paths import ASSETS_DIR, SOURCES_DIR
from ossie_studio.sources.referentiel_links import OK, link_views, read_targets
from ossie_studio.sources.referentiel_values import ReferentielValues, cited_paths, value_checks

if TYPE_CHECKING:
    from ossie_studio.sources.raw_reads import RawState


class AssetChecksRule:
    name = "asset_checks"

    def __init__(self, raw: RawState | None = None) -> None:
        self.raw = raw

    def raw_wanted(self, view: Path) -> dict[str, set[str]]:
        """Par source, les fichiers raw que la règle lira (énumérations citées par les
        propriétés liées des assets de la vue) : à charger en base avant la passe."""
        targets = read_targets(view)
        out: dict[str, set[str]] = {}
        for (slug, _name), asset in read_assets(view).items():
            if cited := cited_paths(asset, targets):
                out.setdefault(slug, set()).update(cited)
        return out

    def bind(self, raw: RawState) -> AssetChecksRule:
        return AssetChecksRule(raw)

    def check(self, view: Path) -> list[Finding]:
        assets, schemes, targets = read_curation_view(view)
        values = ReferentielValues(view)  # chaque référentiel lu une fois pour la passe
        reader = self.raw.text if self.raw is not None else None
        out: list[Finding] = []
        for (slug, name), asset in sorted(assets.items()):
            rel = f"{SOURCES_DIR}/{slug}/{ASSETS_DIR}/{name}"
            digest = _digest(view / rel)

            def warn(code: str, **args: str) -> None:
                out.append(Finding("warning", rel, self.name, code, args, digest))  # noqa: B023

            for bad in classify(asset, schemes).invalid:
                # Sur l'objet ou sur un champ : deux messages, le champ nommé.
                code = (
                    "asset_field_classification_invalid"
                    if bad.field
                    else "asset_classification_invalid"
                )
                warn(code, field=bad.field, scheme=bad.scheme, value=bad.value, reason=bad.reason)
            for prop, link in sorted(link_views(asset, targets).items()):
                if link.status != OK:
                    warn(f"asset_referentiel_link_{link.status}", field=prop,
                         referentiel=link.referentiel, missing=", ".join(link.missing))  # fmt: skip
            for prop, check in value_checks(view, slug, asset, targets, values, reader).items():
                if check.missing:
                    warn("asset_referentiel_values_missing", field=prop,
                         referentiel=check.referentiel, count=str(len(check.missing)),
                         values=", ".join(check.missing))  # fmt: skip
        return out
