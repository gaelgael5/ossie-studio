"""Contrôles de publication des imports, de la gouvernance, des assets et des domaines
(ticket docflow 108a4a81). Gael (28/11) : « assure-toi que dans la page de
publication on fasse bien tous les tests pour que ce que l'on pousse soit
cohérent. »"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ossie_studio.domains.documents import AssetRef, Dataset, Domain, DomainField, write_domain
from ossie_studio.domains.rules import DomainRule
from ossie_studio.drafts.validation import Finding
from ossie_studio.governance.rules import GovernanceRule
from ossie_studio.imports.rules import ImportRule
from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.referentiels.model import dump_model
from ossie_studio.referentiels.repo import imports_dir, model_path
from ossie_studio.sources.asset_files import write_asset
from ossie_studio.sources.asset_rules import AssetChecksRule
from ossie_studio.sources.raw_reads import RawState
from tests.test_raw_explorer import _manifest

PAYS: dict[str, Any] = {
    "title": "Pays",
    "type": "object",
    "x-key": ["code"],
    "required": ["code"],
    "properties": {"code": {"type": "string"}},
}


def _put(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def _codes(findings: list[Finding]) -> set[tuple[str, str, str]]:
    return {(f.path, f.message_code, f.level) for f in findings}


# --- Imports ---------------------------------------------------------------------------------


def test_imports_declaration_template_et_trio(tmp_path: Path) -> None:
    _put(tmp_path, model_path("pays"), dump_model(PAYS))
    ref = imports_dir("pays")
    # Correct : ni ligne, ni fichier d'exemple exigé.
    _put(tmp_path, f"{ref}/ok.yaml", "label: OK\nformat: json\n")
    _put(tmp_path, f"{ref}/ok.jslt", '{"code": $.code}\n')
    # Séparateur faux et template absent.
    _put(tmp_path, f"{ref}/csv.yaml", "label: CSV\nformat: csv\nseparator: ';;'\n")
    # Déclaration illisible (pas de format).
    _put(tmp_path, f"{ref}/vide.yaml", "label: Vide\n")
    # Un import de la cartographie dont le template ne se compile pas.
    carto = "cartographie/imports/application"
    _put(tmp_path, f"{carto}/apps.yaml", "label: Apps\nformat: json\n")
    _put(tmp_path, f"{carto}/apps.jslt", '{"cle": $.id \n')
    # Le fichier de provenance tenu par l'import n'est pas une déclaration.
    _put(tmp_path, f"{ref}/ok.provenance.yaml", "keys: []\n")
    found = ImportRule().check(tmp_path)
    assert _codes(found) == {
        (f"{ref}/csv.yaml", "import_separator_invalid", "error"),
        (f"{ref}/csv.yaml", "import_template_missing", "error"),
        (f"{ref}/vide.yaml", "import_unreadable", "error"),
        (f"{carto}/apps.jslt", "template_syntax", "error"),
    }
    syntax = next(f for f in found if f.message_code == "template_syntax")
    assert syntax.args["import"] == "apps" and syntax.args["line"]


# --- Gouvernance -----------------------------------------------------------------------------


def test_gouvernance_regles_de_classification_et_profils(tmp_path: Path) -> None:
    rules = "governance/classification-rules"
    _put(
        tmp_path,
        f"{rules}/pii.yaml",
        "id: pii\nname: PII\nwhen:\n  field: ['*email*']\nscheme: sensibilite\nvalues: [haute]\n",
    )
    _put(tmp_path, f"{rules}/cassee.yaml", "id: autre\nscheme: x\n")
    _put(tmp_path, "governance/relation-profiles/maison.yaml", "- pas un objet\n")
    _put(
        tmp_path,
        "sources/dwh/manifest.yaml",
        _manifest(
            "dwh", "snowflake", database="DB", relation_profiles=["ossie-datavault", "absent"]
        ),
    )
    found = _codes(GovernanceRule().check(tmp_path))
    # Le schéma visé par la règle n'existe pas (supprimé) : erreur.
    assert (f"{rules}/pii.yaml", "classification_rule_scheme_unknown", "error") in found
    assert (f"{rules}/cassee.yaml", "classification_rule_id_invalid", "error") in found
    assert (
        "governance/relation-profiles/maison.yaml",
        "relation_profile_not_mapping",
        "error",
    ) in found
    # Le profil fourni existe ; l'autre non.
    assert ("sources/dwh/manifest.yaml", "relation_profile_unknown", "error") in found
    unknown = [
        f for f in GovernanceRule().check(tmp_path) if f.message_code == "relation_profile_unknown"
    ]
    assert [f.args["profile"] for f in unknown] == ["absent"]


# --- Assets ----------------------------------------------------------------------------------


def _asset(tmp_path: Path) -> str:
    _put(tmp_path, model_path("pays"), dump_model(PAYS))
    rel = "sources/app/assets/order.schema.yaml"
    (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
    _put(tmp_path, "sources/app/raw/order.schema.yaml", dump_schema({"$id": "order.schema.yaml"}))
    write_asset(
        tmp_path / rel,
        {
            "$id": "order.schema.yaml",
            "title": "Order",
            "type": "object",
            "x-classification": {"inexistant": "haute"},
            "properties": {
                "pays": {
                    "type": "string",
                    "x-referentiel": {"schema": model_path("pays"), "property": "code"},
                },
                "canal": {
                    "type": "string",
                    "x-classification": {"inexistant": "basse"},
                    "x-referentiel": {"schema": model_path("disparu"), "property": "code"},
                },
            },
        },
    )
    return rel


def test_assets_classifications_invalides_et_liens_casses_en_avertissement(tmp_path: Path) -> None:
    rel = _asset(tmp_path)
    found = AssetChecksRule().check(tmp_path)
    assert _codes(found) == {
        (rel, "asset_classification_invalid", "warning"),
        (rel, "asset_field_classification_invalid", "warning"),
        (rel, "asset_referentiel_link_broken", "warning"),
    }
    broken = next(f for f in found if f.message_code == "asset_referentiel_link_broken")
    assert broken.args["field"] == "canal"


# --- Domaines --------------------------------------------------------------------------------


def test_domaine_asset_orphelin_et_lien_de_dataset_manuel(tmp_path: Path) -> None:
    _asset(tmp_path)
    # Son objet n'est plus dans le raw de l'espace, en base (ticket 8e38a05e) ; le
    # fichier qui reste sous `raw/` dans la vue n'y change rien.
    raw = RawState(files={"app": {}})
    derived = Dataset(
        "Order", "raw:app/order.schema.yaml", False, True,
        asset=AssetRef("app", "order.schema.yaml"), description="Commandes",
        fields=[DomainField("pays", "pays", property="pays")],
    )  # fmt: skip
    manual = Dataset(
        "Tarif", "manuel:ventes/Tarif", False, False, description="Tarifs",
        fields=[DomainField("zone", "zone",
                            referentiel={"schema": model_path("disparu"), "property": "code"})],
    )  # fmt: skip
    write_domain(tmp_path, Domain(name="ventes", datasets=[derived, manual]))
    # État raw inconnu (règle non liée par la passe) : pas d'orphelin affirmé.
    assert "domain_assets_orphan" not in {f.message_code for f in DomainRule().check(tmp_path)}
    found = DomainRule().bind(raw).check(tmp_path)
    by_code = {f.message_code: f for f in found}
    assert by_code["domain_assets_orphan"].level == "warning"
    assert by_code["domain_assets_orphan"].args["datasets"] == "Order"
    assert by_code["domain_referentiel_links"].level == "warning"
    assert by_code["domain_referentiel_links"].args["fields"] == "Tarif.zone"
    assert "domain_assets_missing" not in by_code
