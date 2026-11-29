"""Avertissements de publication sur les assets (ticket docflow 108a4a81).

En une seule lecture partagée des assets, des schémas de classification et des
référentiels de la vue (`read_curation_view`), le journal de validation signale,
**sans bloquer** :

- une valeur de classification portée par un asset qui ne correspond à aucun schéma
  ou niveau, ou plusieurs valeurs pour un schéma à valeur unique
  (`asset_classification_invalid`, `asset_field_classification_invalid` pour un champ,
  ticket 5e8680d7) ;
- un lien vers un référentiel cassé ou partiel (`asset_referentiel_link_broken`,
  `asset_referentiel_link_partial`, ticket 8269c642).

Les constats sont rangés sur le schéma de l'asset (`sources/<source>/assets/…`),
comme l'asset orphelin.
"""

from __future__ import annotations

from pathlib import Path

from ossie_studio.drafts.validation import Finding, _digest
from ossie_studio.governance.classification_resolve import classify
from ossie_studio.sources.curation_assets import read_curation_view
from ossie_studio.sources.paths import ASSETS_DIR, SOURCES_DIR
from ossie_studio.sources.referentiel_links import OK, link_views


class AssetChecksRule:
    name = "asset_checks"

    def check(self, view: Path) -> list[Finding]:
        assets, schemes, targets = read_curation_view(view)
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
        return out
