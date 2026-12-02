"""Ce qui dépend d'une source, recensé avant de la supprimer (ticket 298a55a5).

Gael : « À la suppression d'une source il faut faire le tour de l'application pour
lister les impacts. J'en vois deux (les assets et la liaison des contrats). » Le
recensement couvre, dans la vue de la personne :

- les **assets** de la source, qui partent avec elle (ticket 74367161), en
  distinguant ceux qui portent du travail humain (un `.extend.yaml` non vide) ;
- les **versions et documents de contrat** marqués depuis cette source, qui seront
  signalés dans l'espace Contrats (`contract_version_source_missing`) ;
- les **datasets de domaine** tirés d'un asset de la source ou de son raw
  (`raw:<source>/…`), signalés en avertissement par la validation.

Décision : prévenir sans bloquer. Ni l'un ni l'autre ne bloque la publication
aujourd'hui (constat du ticket 4de5cdde, question posée à Gael).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ossie_studio.contrats.format import load_contracts
from ossie_studio.domains.documents import list_domains
from ossie_studio.parsers.conventions import SCHEMA_SUFFIX, SchemaReadError, load_schema
from ossie_studio.sources.asset_files import extend_name
from ossie_studio.sources.paths import ASSETS_DIR, safe_source_path


@dataclass(frozen=True)
class AssetImpact:
    path: str  # relatif à `assets/`
    enriched: bool  # le `.extend.yaml` porte du travail humain


@dataclass(frozen=True)
class ContractImpact:
    contract: str  # clé du contrat
    name: str
    kind: str  # version | document
    item: str  # nom de la version ou clé du document


@dataclass(frozen=True)
class DatasetImpact:
    domain: str
    label: str
    dataset: str


@dataclass
class SourceImpacts:
    assets: list[AssetImpact] = field(default_factory=list)
    contracts: list[ContractImpact] = field(default_factory=list)
    datasets: list[DatasetImpact] = field(default_factory=list)

    def payload(self) -> dict[str, object]:
        return {
            "assets": [{"path": a.path, "enriched": a.enriched} for a in self.assets],
            "contracts": [
                {"contract": c.contract, "name": c.name, "kind": c.kind, "item": c.item}
                for c in self.contracts
            ],
            "datasets": [
                {"domain": d.domain, "label": d.label, "dataset": d.dataset} for d in self.datasets
            ],
        }


def _enriched(extend: Path) -> bool:
    if not extend.is_file():
        return False
    try:
        data = load_schema(extend.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SchemaReadError):
        return True  # illisible mais présent : on le compte, dans le doute
    return bool(data)


def _assets(root: Path, slug: str) -> list[AssetImpact]:
    assets = safe_source_path(root, slug) / ASSETS_DIR
    if not assets.is_dir():
        return []
    out: list[AssetImpact] = []
    for schema in sorted(assets.rglob(f"*{SCHEMA_SUFFIX}")):
        rel = schema.relative_to(assets).as_posix()
        out.append(AssetImpact(rel, _enriched(schema.parent / extend_name(schema.name))))
    return out


def _contracts(root: Path, slug: str) -> list[ContractImpact]:
    out: list[ContractImpact] = []
    for key, contract in sorted(load_contracts(root).items()):
        for version in contract.versions:
            if version.source == slug:
                out.append(ContractImpact(key, contract.name, "version", version.name))
        for document in contract.documents:
            if document.source == slug:
                out.append(ContractImpact(key, contract.name, "document", document.key))
    return out


def _datasets(root: Path, slug: str) -> list[DatasetImpact]:
    out: list[DatasetImpact] = []
    for domain in list_domains(root):
        for ds in domain.datasets:
            from_asset = ds.asset is not None and ds.asset.source == slug
            if from_asset or ds.source.startswith(f"raw:{slug}/"):
                out.append(DatasetImpact(domain.name, domain.label or domain.name, ds.name))
    return out


def source_impacts(root: Path, slug: str) -> SourceImpacts:
    """Ce qui dépend de la source `slug` dans la vue `root`."""
    return SourceImpacts(_assets(root, slug), _contracts(root, slug), _datasets(root, slug))
