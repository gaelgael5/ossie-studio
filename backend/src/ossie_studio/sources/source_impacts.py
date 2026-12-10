"""Ce qui dépend d'une source, recensé avant de la supprimer (ticket 298a55a5).

Gael : « À la suppression d'une source il faut faire le tour de l'application pour
lister les impacts. J'en vois deux (les assets et la liaison des contrats). » Le
recensement couvre, dans la vue de la personne :

- les **assets** de la source, qui partent avec elle (ticket 74367161), en
  distinguant ceux qui portent du travail humain (un `.extend.yaml` non vide) ;
- les **versions et documents de contrat** marqués depuis cette source, qui seront
  signalés dans l'espace Contrats (`contract_version_source_missing`) ;
- les **datasets de domaine** tirés d'un asset de la source ou de son raw
  (`raw:<source>/…`), signalés en avertissement par la validation. Chacun dit de
  quel asset il vient et s'il peut devenir un dataset manuel (ticket f131a8a5, Gael :
  « on demande si on veut transformer les asset en dataset ») : la fenêtre propose une
  case par asset, et `sources/service.py delete_source` fait la conversion.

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
from ossie_studio.sources.paths import plain_assets_dir
from ossie_studio.tree_guard import is_plain_file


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
    asset: str = ""  # relatif à `assets/`, comme `AssetImpact.path` ; vide si inconnu
    convertible: bool = False  # dérivé : peut devenir un dataset manuel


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
                {
                    "domain": d.domain,
                    "label": d.label,
                    "dataset": d.dataset,
                    "asset": d.asset,
                    "convertible": d.convertible,
                }
                for d in self.datasets
            ],
        }


def _enriched(root: Path, extend: Path) -> bool:
    if not is_plain_file(root, extend):
        return False
    try:
        data = load_schema(extend.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, SchemaReadError):
        return True  # illisible mais présent : on le compte, dans le doute
    return bool(data)


def _assets(root: Path, slug: str) -> list[AssetImpact]:
    # Ticket aa40657e (règle de `tree_guard`) : un asset atteint à travers un lien
    # symbolique (fichier, `assets/`, dossier de la source, `sources/`) compte comme absent ;
    # la fenêtre de suppression ne l'annonce pas. `rglob` rend les fichiers liés.
    assets = plain_assets_dir(root, slug)
    if assets is None or not assets.is_dir():
        return []
    out: list[AssetImpact] = []
    for schema in sorted(assets.rglob(f"*{SCHEMA_SUFFIX}")):
        if not is_plain_file(root, schema):
            continue
        rel = schema.relative_to(assets).as_posix()
        out.append(AssetImpact(rel, _enriched(root, schema.parent / extend_name(schema.name))))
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


def source_datasets(root: Path, slug: str) -> list[DatasetImpact]:
    """Les datasets de domaine tirés de la source `slug`, avec l'asset dont chacun vient.
    Un dataset virtuel tiré de raw (`raw:<source>/<fichier>`, `domains/derive.py`) a
    toujours son asset ; le fichier de la source sert de repli pour un fichier écrit à
    la main sans lui. Seul un dataset dérivé qui nomme son asset est convertible : la
    case de la fenêtre désigne un asset, pas un dataset."""
    out: list[DatasetImpact] = []
    prefix = f"raw:{slug}/"
    for domain in list_domains(root):
        for ds in domain.datasets:
            from_asset = ds.asset is not None and ds.asset.source == slug
            if not from_asset and not ds.source.startswith(prefix):
                continue
            asset = ds.asset.path if from_asset and ds.asset else ds.source.removeprefix(prefix)
            out.append(
                DatasetImpact(
                    domain.name,
                    domain.label or domain.name,
                    ds.name,
                    asset,
                    ds.derived and from_asset,
                )
            )
    return out


def source_asset_paths(root: Path, slug: str) -> set[str]:
    """Les assets de la source (chemins relatifs à `assets/`), atteints sans lien."""
    return {a.path for a in _assets(root, slug)}


def source_impacts(root: Path, slug: str) -> SourceImpacts:
    """Ce qui dépend de la source `slug` dans la vue `root`."""
    return SourceImpacts(_assets(root, slug), _contracts(root, slug), source_datasets(root, slug))
