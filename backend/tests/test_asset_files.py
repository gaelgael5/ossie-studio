"""Travail humain d'un asset dans `<clé>.extend.yaml` (ticket docflow 7a284e55).

Gael, 23/11/2026 : « La priorité est bien de garder les standards non altérés. »
Le `<clé>.schema.yaml` d'un asset ne porte plus aucune clé humaine.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.domains.documents import AssetRef
from ossie_studio.domains.follow import read_asset
from ossie_studio.parsers.conventions import dump_schema, load_schema
from ossie_studio.sources.asset_files import (
    asset_name_of,
    extend_name,
    load_asset,
    read_asset_dir,
    remove_asset,
    split_asset,
    write_asset,
)
from ossie_studio.sources.curation import (
    enrich_asset_fn,
    read_enrichment,
    refresh_assets_fn,
    remove_asset_fn,
    retain_asset_fn,
)
from ossie_studio.sources.draft_changes import group_changes
from ossie_studio.sources.explorer_graph import ReferenceGraph
from tests.link_repo import linked_tree
from tests.linked_assets import (
    LEAK_MARK,
    LEAK_SOURCE,
    LEAK_TAG,
    LINK_FORMS,
    PLAIN_PATH,
    PLAIN_TEXT,
    linked_assets,
)

_HUMAN = ("x-businessName", "x-description", "x-concept", "x-tags")

_RAW = {
    "$id": "commande.schema.yaml",
    "title": "Commande",
    "type": "object",
    "x-kind": "class",
    "properties": {
        "montant": {"type": "number", "description": "doc du code"},
        "client": {"type": "string"},
    },
}


def _source(tmp_path: Path) -> Path:
    # Le brut est lu en base (ticket 8e38a05e) : aucun fichier sous `raw/`.
    (tmp_path / "sources" / "api").mkdir(parents=True)
    retain_asset_fn("api", "commande.schema.yaml", None, _RAW)(tmp_path)
    return tmp_path / "sources" / "api" / "assets"


def _no_human_key(node: object) -> bool:
    if isinstance(node, dict):
        return not (set(node) & set(_HUMAN)) and all(_no_human_key(v) for v in node.values())
    if isinstance(node, list):
        return all(_no_human_key(v) for v in node)
    return True


def test_noms_de_fichiers() -> None:
    assert extend_name("commande.schema.yaml") == "commande.extend.yaml"
    assert asset_name_of("commande.extend.yaml") == "commande.schema.yaml"


def test_enrichir_ecrit_dans_extend_et_laisse_le_schema_standard(tmp_path: Path) -> None:
    assets = _source(tmp_path)
    assert not (assets / "commande.extend.yaml").exists()  # rien d'humain encore
    enrich_asset_fn(
        "api",
        "commande.schema.yaml",
        {"business_name": "Commande client", "tags": ["rgpd"]},
        {"montant": {"description": "Montant TTC"}},
    )(tmp_path)
    schema = load_schema((assets / "commande.schema.yaml").read_text(encoding="utf-8"))
    assert _no_human_key(schema)
    assert schema["properties"]["montant"]["description"] == "doc du code"  # standard intact
    extend = load_schema((assets / "commande.extend.yaml").read_text(encoding="utf-8"))
    assert extend == {
        "object": {"businessName": "Commande client", "tags": ["rgpd"]},
        "fields": {"montant": {"description": "Montant TTC"}},
    }
    view = read_enrichment(tmp_path, "api", "commande.schema.yaml")
    assert view is not None
    assert view.object.business_name == "Commande client"
    assert next(f for f in view.fields if f.name == "montant").description == "Montant TTC"


def test_tout_effacer_supprime_extend(tmp_path: Path) -> None:
    assets = _source(tmp_path)
    fn = enrich_asset_fn("api", "commande.schema.yaml", {"description": "x"}, {})
    fn(tmp_path)
    assert (assets / "commande.extend.yaml").is_file()
    enrich_asset_fn("api", "commande.schema.yaml", {"description": ""}, {})(tmp_path)
    assert not (assets / "commande.extend.yaml").exists()


def test_asset_ancien_lu_puis_deplace_a_la_premiere_ecriture(tmp_path: Path) -> None:
    assets = _source(tmp_path)
    legacy = load_schema((assets / "commande.schema.yaml").read_text(encoding="utf-8"))
    legacy["x-description"] = "écrit avant 7a284e55"
    legacy["properties"]["client"]["x-businessName"] = "Client"
    (assets / "commande.schema.yaml").write_text(dump_schema(legacy), encoding="utf-8")

    view = read_enrichment(tmp_path, "api", "commande.schema.yaml")
    assert view is not None and view.object.description == "écrit avant 7a284e55"

    enrich_asset_fn("api", "commande.schema.yaml", {"concept": "Vente"}, {})(tmp_path)
    schema = load_schema((assets / "commande.schema.yaml").read_text(encoding="utf-8"))
    assert _no_human_key(schema)
    extend = load_schema((assets / "commande.extend.yaml").read_text(encoding="utf-8"))
    assert extend["object"] == {"concept": "Vente", "description": "écrit avant 7a284e55"}
    assert extend["fields"] == {"client": {"businessName": "Client"}}


def test_extend_l_emporte_sur_une_cle_heritee(tmp_path: Path) -> None:
    assets = _source(tmp_path)
    legacy = load_schema((assets / "commande.schema.yaml").read_text(encoding="utf-8"))
    legacy["x-description"] = "ancienne"
    (assets / "commande.schema.yaml").write_text(dump_schema(legacy), encoding="utf-8")
    (assets / "commande.extend.yaml").write_text(
        dump_schema({"object": {"description": "nouvelle"}}), encoding="utf-8"
    )
    assert load_asset(assets / "commande.schema.yaml")["x-description"] == "nouvelle"


def test_rafraichir_ne_touche_pas_extend(tmp_path: Path) -> None:
    assets = _source(tmp_path)
    enrich_asset_fn("api", "commande.schema.yaml", {"description": "humain"}, {})(tmp_path)
    before = (assets / "commande.extend.yaml").read_bytes()
    raw = dict(_RAW, properties={**_RAW["properties"], "montant": {"type": "integer"}})
    refresh_assets_fn("api", None, {"commande.schema.yaml": raw})(tmp_path)
    schema = load_schema((assets / "commande.schema.yaml").read_text(encoding="utf-8"))
    assert schema["properties"]["montant"]["type"] == "integer"
    assert (assets / "commande.extend.yaml").read_bytes() == before


def test_retenir_de_nouveau_garde_le_travail_humain(tmp_path: Path) -> None:
    assets = _source(tmp_path)
    enrich_asset_fn("api", "commande.schema.yaml", {}, {"client": {"tags": ["pii"]}})(tmp_path)
    retain_asset_fn("api", "commande.schema.yaml", ["client"], _RAW)(tmp_path)
    extend = load_schema((assets / "commande.extend.yaml").read_text(encoding="utf-8"))
    assert extend == {"fields": {"client": {"tags": ["pii"]}}}


def test_retirer_supprime_les_deux_fichiers(tmp_path: Path) -> None:
    assets = _source(tmp_path)
    enrich_asset_fn("api", "commande.schema.yaml", {"description": "x"}, {})(tmp_path)
    remove_asset_fn("api", "commande.schema.yaml")(tmp_path)
    assert list(assets.iterdir()) == []


def test_ecriture_deterministe(tmp_path: Path) -> None:
    file = tmp_path / "a.schema.yaml"
    asset = {"type": "object", "x-tags": ["b", "a"], "properties": {"p": {"x-description": "d"}}}
    write_asset(file, asset)
    first = (file.read_bytes(), file.with_name("a.extend.yaml").read_bytes())
    write_asset(file, load_asset(file))
    assert (file.read_bytes(), file.with_name("a.extend.yaml").read_bytes()) == first
    remove_asset(file)
    assert not file.exists() and not file.with_name("a.extend.yaml").exists()


def test_split_ignore_les_valeurs_vides() -> None:
    schema, extend = split_asset({"x-description": "", "x-tags": [], "type": "object"})
    assert schema == {"type": "object"} and extend == {}


def test_read_asset_dir_ignore_les_extend(tmp_path: Path) -> None:
    assets = _source(tmp_path)
    enrich_asset_fn("api", "commande.schema.yaml", {"description": "x"}, {})(tmp_path)
    assert list(read_asset_dir(assets)) == ["commande.schema.yaml"]


def test_read_asset_dir_asset_en_lien_symbolique_absent(tmp_path: Path) -> None:
    # Ticket e0083d39 : `is_file()` suivait le lien et rendait le fichier du serveur.
    tree = linked_assets(tmp_path, "fichier")
    found = read_asset_dir(tree.root / "sources" / LEAK_SOURCE / "assets")
    assert list(found) == ["autre.schema.yaml"]
    assert LEAK_MARK not in str(found)
    assert tree.intact()


@pytest.mark.parametrize("form", LINK_FORMS)
def test_impacts_de_gouvernance_asset_en_lien_symbolique_ignore(tmp_path: Path, form: str) -> None:
    from ossie_studio.governance.repo import TAGS_DIR
    from ossie_studio.governance.rules import GovernanceAssetsRule

    # Ticket e0083d39 : le glob de la règle traversait les liens (fichier ou dossier).
    tree = linked_assets(tmp_path, form)
    tag_file = f"{TAGS_DIR}/{LEAK_TAG}.yaml"
    assert GovernanceAssetsRule().dependents(tree.root, {tag_file}) == {}
    assert tree.intact()


def test_impacts_de_gouvernance_asset_ordinaire_compte(tmp_path: Path) -> None:
    from ossie_studio.governance.repo import TAGS_DIR
    from ossie_studio.governance.rules import GovernanceAssetsRule

    tree = linked_tree(tmp_path, {PLAIN_PATH: f"{PLAIN_TEXT}x-tags: [{LEAK_TAG}]\n"}, {})
    tag_file = f"{TAGS_DIR}/{LEAK_TAG}.yaml"
    assert GovernanceAssetsRule().dependents(tree.root, {tag_file}) == {PLAIN_PATH: {tag_file}}


def test_modifications_rattachent_extend_a_son_asset() -> None:
    sources, outside = group_changes(
        [
            ("sources/api/assets/commande.extend.yaml", "added"),
            ("sources/api/assets/client.schema.yaml", "modified"),
            ("sources/api/assets/client.extend.yaml", "modified"),
        ],
        ReferenceGraph([], "origin"),
        {},
        {},
    )
    assert outside == []
    [api] = sources
    assert sorted((o.file, o.state) for o in api.assets) == [
        ("client.schema.yaml", "modified"),
        ("commande.schema.yaml", "modified"),
    ]
    assert api.other == []
    # La fusion ouvre le schéma de l'asset s'il est au brouillon, sinon son extend.
    assert sorted((o.file, o.path) for o in api.assets) == [
        ("client.schema.yaml", "sources/api/assets/client.schema.yaml"),
        ("commande.schema.yaml", "sources/api/assets/commande.extend.yaml"),
    ]


def test_tags_du_extend_comptent_dans_les_impacts_de_gouvernance(tmp_path: Path) -> None:
    from ossie_studio.governance.repo import TAGS_DIR
    from ossie_studio.governance.rules import GovernanceAssetsRule

    _source(tmp_path)
    enrich_asset_fn("api", "commande.schema.yaml", {}, {"client": {"tags": ["pii"]}})(tmp_path)
    deps = GovernanceAssetsRule().dependents(tmp_path, {f"{TAGS_DIR}/pii.yaml"})
    assert deps == {"sources/api/assets/commande.schema.yaml": {f"{TAGS_DIR}/pii.yaml"}}


# --- Lien symbolique du dépôt (ticket docflow 062d6258, suite de 15e80eea et df6793fa) ----

_LEAK = "SECRET-DU-SERVEUR"
_LINKED_EXTEND = f"object:\n  description: {_LEAK}\nfields:\n  montant:\n    tags: [{_LEAK}]\n"
_ASSETS = "sources/api/assets"


def test_load_asset_extend_en_lien_symbolique_n_est_pas_lu(tmp_path: Path) -> None:
    """Un `.extend.yaml` poussé comme lien vers un fichier du serveur n'est jamais lu :
    il compte comme absent ; un `.extend.yaml` ordinaire voisin est lu comme avant."""
    tree = linked_tree(
        tmp_path,
        files={
            f"{_ASSETS}/commande.schema.yaml": dump_schema(_RAW),
            f"{_ASSETS}/client.schema.yaml": dump_schema({**_RAW, "title": "Client"}),
            f"{_ASSETS}/client.extend.yaml": "object:\n  description: Le client\n",
        },
        links={f"{_ASSETS}/commande.extend.yaml": "{outside}/fuite.yaml"},
        outside_files={"fuite.yaml": _LINKED_EXTEND},
    )
    assets = tree.root / _ASSETS

    asset = load_asset(assets / "commande.schema.yaml")

    assert _LEAK not in repr(asset)
    assert "x-description" not in asset
    assert _LEAK not in repr(read_asset_dir(assets))
    assert load_asset(assets / "client.schema.yaml")["x-description"] == "Le client"
    assert tree.intact()


def test_asset_d_un_dossier_lie_n_est_pas_lu_avec_son_extend(tmp_path: Path) -> None:
    """Dossier `assets/` lui-même en lien vers le serveur : ni l'asset ni son
    `.extend.yaml` ne sont lus (garde de `asset_file`, ticket df6793fa)."""
    tree = linked_tree(
        tmp_path,
        files={"sources/api/manifest.yaml": "slug: api\n"},
        links={_ASSETS: "{outside}"},
        outside_files={
            "commande.schema.yaml": dump_schema(_RAW),
            "commande.extend.yaml": _LINKED_EXTEND,
        },
    )

    assert read_asset(tree.root, AssetRef("api", "commande.schema.yaml")) is None
    assert tree.intact()
