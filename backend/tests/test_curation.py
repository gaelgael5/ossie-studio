from __future__ import annotations

import json
from pathlib import Path

import pytest

from ossie_studio.parsers.conventions import dump_schema, load_schema
from ossie_studio.sources.asset_files import load_asset
from ossie_studio.sources.curation import (
    AssetNotRetainedError,
    AssetOriginMissingError,
    CurationDetail,
    CurationObject,
    ReviewDecisions,
    apply_enrichment,
    apply_review_fn,
    build_asset,
    build_review,
    curation_objects,
    enrich_asset_fn,
    is_retained,
    read_enrichment,
    read_object_detail,
    read_source_assets,
    read_tri_rules_raw,
    refresh_asset,
    refresh_assets_fn,
    refresh_targets,
    remove_asset_fn,
    retain_asset_fn,
    review_raw_paths,
    set_tri_rules_fn,
)
from ossie_studio.sources.manifest import SourceManifest, dump_manifest
from ossie_studio.sources.tri import TriRule, compile_rules
from ossie_studio.tree_guard import LinkedPathError, writing_under
from tests.link_repo import LinkedTree, linked_tree
from tests.linked_assets import (
    LEAK_MARK,
    LEAK_NAME,
    LEAK_SOURCE,
    LEAK_TEXT,
    LINK_FORMS,
    PLAIN_NAME,
    PLAIN_PATH,
    PLAIN_SOURCE,
    PLAIN_TEXT,
    has_plain,
    linked_assets,
)

_RAW = {
    "$id": "app-user.schema.yaml",
    "title": "User",
    "type": "object",
    "x-language": "csharp",
    "x-kind": "class",
    "x-visibility": "public",
    "properties": {
        "a": {"type": "string", "x-visibility": "public"},
        "b": {"type": "integer", "x-visibility": "public"},
        "c": {"type": "boolean", "x-visibility": "public"},
    },
    "required": ["a", "b"],
}


def test_build_asset_entier() -> None:
    asset = build_asset(_RAW, None, None, "raw/app-user.schema.yaml")
    assert asset["x-origin"] == "raw/app-user.schema.yaml"
    assert asset["$id"] == _RAW["$id"]  # même $id que le brut
    assert set(asset["properties"]) == {"a", "b", "c"}
    assert asset["required"] == ["a", "b"]


def test_build_asset_champs_choisis() -> None:
    asset = build_asset(_RAW, ["a", "c"], None, "raw/app-user.schema.yaml")
    assert set(asset["properties"]) == {"a", "c"}
    # required réduit aux champs gardés (b est écarté).
    assert asset["required"] == ["a"]


def test_build_asset_preserve_enrichissement_x() -> None:
    existing = {
        "x-business-name": "Utilisateur",
        "x-origin": "raw/app-user.schema.yaml",
        "properties": {
            "a": {"type": "string", "x-visibility": "public", "x-description": "le nom"},
        },
    }
    asset = build_asset(_RAW, ["a", "b"], existing, "raw/app-user.schema.yaml")
    # Enrichissement d'objet conservé.
    assert asset["x-business-name"] == "Utilisateur"
    # Enrichissement de champ conservé, structure reprise du brut.
    assert asset["properties"]["a"]["x-description"] == "le nom"
    assert asset["properties"]["a"]["type"] == "string"


def test_build_asset_enum_sans_proprietes() -> None:
    raw = {"$id": "app-s.schema.yaml", "title": "S", "x-kind": "enum", "enum": ["A", "B"]}
    asset = build_asset(raw, None, None, "raw/app-s.schema.yaml")
    assert asset["enum"] == ["A", "B"]
    assert asset["x-origin"] == "raw/app-s.schema.yaml"


# Bug 4bda1580 : un `required` mal formé dans le brut (contrat tiers, raw déjà en base)
# ne fait plus planter la rétention, le rafraîchissement ni la revue ; seuls les noms
# (chaînes) d'une liste comptent.
_BAD_REQUIRED = pytest.mark.parametrize(
    ("required", "expected"),
    [(True, None), (3, None), ([{"x": 1}, "a"], ["a"])],
    ids=["bool", "nombre", "dicts"],
)


@_BAD_REQUIRED
def test_build_asset_required_mal_forme_ne_garde_que_les_noms(
    required: object, expected: list[str] | None
) -> None:
    asset = build_asset({**_RAW, "required": required}, None, None, "raw/app-user.schema.yaml")
    assert asset.get("required") == expected
    assert set(asset["properties"]) == {"a", "b", "c"}


@_BAD_REQUIRED
def test_refresh_asset_required_mal_forme_ne_garde_que_les_noms(
    required: object, expected: list[str] | None
) -> None:
    asset = build_asset(_RAW, None, None, "raw/app-user.schema.yaml")
    out = refresh_asset({**_RAW, "required": required}, asset)
    assert out.get("required") == expected


@_BAD_REQUIRED
def test_apply_review_required_mal_forme_ne_plante_pas(
    tmp_path: Path, required: object, expected: list[str] | None
) -> None:
    raws = {
        "u.schema.yaml": {**_RAW, "$id": "u.schema.yaml", "required": required},
        "new.schema.yaml": {**_RAW, "$id": "new.schema.yaml", "required": required},
    }
    _seed_asset(tmp_path, "u.schema.yaml", build_asset(_RAW, None, None, "raw/u.schema.yaml"))
    decisions = ReviewDecisions(
        apply_fields={"u.schema.yaml": ["a"]},
        take_fields={},
        remove_fields={},
        remove_objects=[],
        retain_objects=["new.schema.yaml"],
    )
    apply_review_fn("api", decisions, raws)(tmp_path)
    assets = tmp_path / "sources" / "api" / "assets"
    assert load_asset(assets / "u.schema.yaml").get("required") == expected
    assert load_asset(assets / "new.schema.yaml").get("required") == expected


# Bug 6d90adf8 : une propriété du brut qui n'est pas un schéma (`id: string`, contrat écrit
# à la main) est reprise telle quelle : l'asset reste une copie fidèle, sans rien deviner.
_ODD = pytest.mark.parametrize(
    "value", ["string", None, 3, ["a"], True], ids=["texte", "nul", "nombre", "liste", "bool"]
)


@_ODD
def test_build_asset_propriete_non_schema_reprise_telle_quelle(value: object) -> None:
    raw = {**_RAW, "properties": {"id": value, "total": {"type": "number"}}, "required": ["id"]}
    for fields in (None, ["id"]):
        asset = build_asset(raw, fields, None, "raw/o.schema.yaml")
        assert asset["properties"]["id"] == value
        assert asset["required"] == ["id"]
    assert build_asset(raw, ["total"], None, "raw/o.schema.yaml")["properties"] == {
        "total": {"type": "number"}
    }


def test_build_asset_proprietes_vides() -> None:
    asset = build_asset({**_RAW, "properties": {}}, None, None, "raw/o.schema.yaml")
    assert asset["properties"] == {} and "required" not in asset


@_ODD
def test_build_asset_propriete_non_schema_garde_le_travail_humain(value: object) -> None:
    """Le champ retenu avant porte un enrichissement (`x-`) : il ne se pose pas sur une
    valeur qui n'est pas un objet, le champ de l'asset est donc gardé tel quel."""
    existing = {"properties": {"id": {"type": "string", "x-businessName": "Identifiant"}}}
    raw = {**_RAW, "properties": {"id": value}}
    asset = build_asset(raw, None, existing, "raw/o.schema.yaml")
    assert asset["properties"]["id"] == existing["properties"]["id"]
    # Sans travail humain sur le champ, c'est la valeur du brut qui fait foi.
    plain = {"properties": {"id": {"type": "string"}}}
    assert build_asset(raw, None, plain, "raw/o.schema.yaml")["properties"]["id"] == value


def test_retain_writer_propriete_non_schema_ecrit_l_asset(tmp_path: Path) -> None:
    raw = {**_RAW, "$id": "o.schema.yaml", "properties": {"id": "string"}}
    retain_asset_fn("api", "o.schema.yaml", None, raw)(tmp_path)
    asset = load_asset(tmp_path / "sources" / "api" / "assets" / "o.schema.yaml")
    assert asset["properties"] == {"id": "string"}


def test_apply_review_retient_un_objet_a_propriete_non_schema(tmp_path: Path) -> None:
    raws = {"new.schema.yaml": {**_RAW, "$id": "new.schema.yaml", "properties": {"id": "string"}}}
    decisions = ReviewDecisions(
        apply_fields={},
        take_fields={},
        remove_fields={},
        remove_objects=[],
        retain_objects=["new.schema.yaml"],
    )
    apply_review_fn("api", decisions, raws)(tmp_path)
    asset = load_asset(tmp_path / "sources" / "api" / "assets" / "new.schema.yaml")
    assert asset["properties"] == {"id": "string"}


# Raw vit en base (ticket 1e5b3664) : les tests le sèment hors du dépôt, dans un
# dossier qui tient lieu de `raw_reads.db_raw_docs` ; le dépôt (tmp_path) ne porte que
# les assets.
def _raw_dir(tmp_path: Path) -> Path:
    return tmp_path.parent / f"{tmp_path.name}-raw-en-base"


def _seed_raw(tmp_path: Path, name: str, data: dict) -> None:
    raw = _raw_dir(tmp_path)
    raw.mkdir(parents=True, exist_ok=True)
    (raw / name).write_text(json.dumps(data), encoding="utf-8")


def _raws(tmp_path: Path) -> dict[str, dict]:
    raw = _raw_dir(tmp_path)
    if not raw.is_dir():
        return {}
    return {f.name: load_schema(f.read_text(encoding="utf-8")) for f in sorted(raw.iterdir())}


def _curation(
    tmp_path: Path, rules: list[TriRule] | None = None, show_excluded: bool = False
) -> list[CurationObject]:
    """La liste de curation de la source « api » : raw « en base », assets de la vue."""
    assets = read_source_assets(tmp_path, "api")
    return curation_objects(_raws(tmp_path), assets, rules or [], show_excluded)


def _detail(tmp_path: Path, name: str) -> CurationDetail | None:
    return read_object_detail(tmp_path, "api", name, _raws(tmp_path).get(name))


def _seed_asset(tmp_path: Path, name: str, data: dict) -> None:
    assets = tmp_path / "sources" / "api" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / name).write_text(json.dumps(data), encoding="utf-8")


def test_liste_curation_etats(tmp_path: Path) -> None:
    _seed_raw(
        tmp_path,
        "a.schema.yaml",
        {"title": "A", "x-kind": "table", "properties": {"x": {}, "y": {}}},
    )
    _seed_raw(tmp_path, "b.schema.yaml", {"title": "B", "properties": {"x": {}, "y": {}}})
    _seed_raw(tmp_path, "c.schema.yaml", {"title": "C", "properties": {"x": {}}})
    _seed_asset(tmp_path, "a.schema.yaml", {"title": "A", "properties": {"x": {}, "y": {}}})  # full
    _seed_asset(tmp_path, "b.schema.yaml", {"title": "B", "properties": {"x": {}}})  # partial
    states = {o.path: o.retained for o in _curation(tmp_path)}
    assert states == {"a.schema.yaml": "full", "b.schema.yaml": "partial", "c.schema.yaml": "none"}
    by_path = {o.path: o for o in _curation(tmp_path)}
    assert by_path["a.schema.yaml"].kind == "table" and by_path["a.schema.yaml"].fields == 2


def test_retain_writer_ecrit_asset(tmp_path: Path) -> None:
    # Le brut est lu en base (ticket 8e38a05e) : aucun fichier sous `raw/`.
    retain_asset_fn("api", "app-user.schema.yaml", ["a"], _RAW)(tmp_path)
    asset = load_schema(
        (tmp_path / "sources" / "api" / "assets" / "app-user.schema.yaml").read_text()
    )
    assert asset["x-origin"] == "raw/app-user.schema.yaml"
    assert set(asset["properties"]) == {"a"}
    assert not (tmp_path / "sources" / "api" / "raw").exists()


def test_retain_writer_refuse_origine_absente(tmp_path: Path) -> None:
    (tmp_path / "sources" / "api").mkdir(parents=True)
    with pytest.raises(AssetOriginMissingError):
        retain_asset_fn("api", "absent.schema.yaml", None, None)(tmp_path)


def test_object_detail_champs_et_ref(tmp_path: Path) -> None:
    _seed_raw(
        tmp_path,
        "app-order.schema.yaml",
        {
            "title": "Order",
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "ligne": {"$ref": "app-ligne.schema.yaml"},
                "tags": {"type": "array", "items": {"$ref": "app-tag.schema.yaml"}},
            },
        },
    )
    _seed_asset(tmp_path, "app-order.schema.yaml", {"title": "Order", "properties": {"id": {}}})
    detail = _detail(tmp_path, "app-order.schema.yaml")
    assert detail is not None
    fields = {f.name: f for f in detail.fields}
    assert fields["id"].retained is True and fields["id"].ref is False
    assert fields["ligne"].ref is True and fields["ligne"].retained is False
    assert fields["tags"].ref is True  # $ref sous items
    assert _detail(tmp_path, "absent.schema.yaml") is None


def test_remove_writer_supprime(tmp_path: Path) -> None:
    _seed_raw(tmp_path, "app-user.schema.yaml", _RAW)
    _seed_asset(tmp_path, "app-user.schema.yaml", _RAW)
    remove_asset_fn("api", "app-user.schema.yaml")(tmp_path)
    assert not (tmp_path / "sources" / "api" / "assets" / "app-user.schema.yaml").exists()


def test_apply_enrichment_pose_et_retire() -> None:
    node = {"type": "string", "x-visibility": "public", "x-source": [{"file": "a"}]}
    apply_enrichment(
        node, {"business_name": "Nom", "description": "d", "concept": "", "tags": ["t"]}
    )
    assert node["x-businessName"] == "Nom" and node["x-description"] == "d"
    assert node["x-tags"] == ["t"] and "x-concept" not in node  # vide → non stocké
    # Clés standard et clés parseur intactes.
    assert node["type"] == "string" and node["x-source"] == [{"file": "a"}]
    # Vider une clé la retire.
    apply_enrichment(node, {"business_name": "", "description": "", "concept": "", "tags": []})
    assert "x-businessName" not in node and "x-tags" not in node


def test_enrich_writer_objet_et_champ(tmp_path: Path) -> None:
    _seed_asset(
        tmp_path,
        "app-user.schema.yaml",
        {
            "$id": "app-user.schema.yaml",
            "title": "User",
            "type": "object",
            "x-origin": "raw/app-user.schema.yaml",
            "properties": {"a": {"type": "string", "x-visibility": "public"}},
        },
    )
    enrich_asset_fn(
        "api",
        "app-user.schema.yaml",
        {"business_name": "Utilisateur", "description": "", "concept": "", "tags": []},
        {"a": {"business_name": "", "description": "le nom", "concept": "", "tags": []}},
    )(tmp_path)
    assets = tmp_path / "sources" / "api" / "assets"
    # Ticket 7a284e55 : le travail humain est dans le `.extend.yaml`, le schéma
    # reste standard ; `load_asset` rend la vue réunie.
    asset = load_asset(assets / "app-user.schema.yaml")
    assert asset["x-businessName"] == "Utilisateur"
    assert asset["properties"]["a"]["x-description"] == "le nom"
    schema = load_schema((assets / "app-user.schema.yaml").read_text())
    assert "x-businessName" not in schema
    assert "x-description" not in schema["properties"]["a"]
    assert load_schema((assets / "app-user.extend.yaml").read_text()) == {
        "object": {"businessName": "Utilisateur"},
        "fields": {"a": {"description": "le nom"}},
    }


def test_enrich_writer_refuse_non_retenu(tmp_path: Path) -> None:
    (tmp_path / "sources" / "api" / "assets").mkdir(parents=True)
    with pytest.raises(AssetNotRetainedError):
        enrich_asset_fn("api", "absent.schema.yaml", {"business_name": "x"}, {})(tmp_path)


def test_read_enrichment(tmp_path: Path) -> None:
    _seed_asset(
        tmp_path,
        "app-user.schema.yaml",
        {
            "$id": "app-user.schema.yaml",
            "title": "User",
            "x-businessName": "Utilisateur",
            "x-source": [{"file": "a.cs"}],
            "description": "doc du code",
            "properties": {"a": {"type": "string", "x-description": "le nom"}},
        },
    )
    view = read_enrichment(tmp_path, "api", "app-user.schema.yaml")
    assert view is not None
    assert view.object.business_name == "Utilisateur"
    # Contexte lecture seule : description standard + x- du parseur.
    assert "x-source" in view.object.readonly
    assert view.object.readonly.get("description") == "doc du code"
    field = next(f for f in view.fields if f.name == "a")
    assert field.description == "le nom"
    assert read_enrichment(tmp_path, "api", "absent.schema.yaml") is None


# --- Rafraîchir depuis le brut -----------------------------------------------


def test_refresh_type_modifie_garde_enrichissement() -> None:
    raw = {
        "$id": "u.schema.yaml",
        "title": "U",
        "type": "object",
        "x-source": [{"line": 9}],
        "properties": {"a": {"type": "integer", "x-visibility": "public"}},
    }
    asset = {
        "$id": "u.schema.yaml",
        "title": "U",
        "type": "object",
        "x-origin": "raw/u.schema.yaml",
        "x-businessName": "Utilisateur",
        "x-source": [{"line": 3}],
        "properties": {
            "a": {"type": "string", "x-visibility": "public", "x-businessName": "identifiant"}
        },
    }
    out = refresh_asset(raw, asset)
    # Structure (standard) reprise du brut ; enrichissement x- conservé.
    assert out["properties"]["a"]["type"] == "integer"
    assert out["properties"]["a"]["x-businessName"] == "identifiant"
    assert out["x-businessName"] == "Utilisateur"
    assert out["x-origin"] == "raw/u.schema.yaml"
    # x- jamais touché : la métadonnée parseur de l'asset reste (pas celle du brut).
    assert out["x-source"] == [{"line": 3}]


def test_refresh_champ_disparu_garde() -> None:
    raw = {"$id": "u.schema.yaml", "type": "object", "properties": {"a": {"type": "string"}}}
    asset = {
        "$id": "u.schema.yaml",
        "x-origin": "raw/u.schema.yaml",
        "properties": {
            "a": {"type": "string"},
            "b": {"type": "integer", "x-businessName": "ancien"},  # disparu du brut
        },
    }
    out = refresh_asset(raw, asset)
    assert "b" in out["properties"]  # gardé, rien n'est perdu
    assert out["properties"]["b"]["x-businessName"] == "ancien"


def test_refresh_champ_apparu_ignore() -> None:
    raw = {
        "$id": "u.schema.yaml",
        "type": "object",
        "required": ["a", "c"],
        "properties": {"a": {"type": "string"}, "c": {"type": "boolean"}},
    }
    asset = {
        "$id": "u.schema.yaml",
        "x-origin": "raw/u.schema.yaml",
        "properties": {"a": {"type": "string"}},
    }
    out = refresh_asset(raw, asset)
    assert set(out["properties"]) == {"a"}  # c (apparu) n'est pas ajouté
    assert out.get("required") == ["a"]  # required réduit aux champs retenus


def test_refresh_idempotent() -> None:
    raw = {"$id": "u.schema.yaml", "type": "object", "properties": {"a": {"type": "integer"}}}
    asset = {
        "$id": "u.schema.yaml",
        "x-origin": "raw/u.schema.yaml",
        "properties": {"a": {"type": "string", "x-businessName": "id"}},
    }
    once = refresh_asset(raw, asset)
    twice = refresh_asset(raw, once)
    assert dump_schema(once) == dump_schema(twice)


def test_refresh_targets_deja_a_jour(tmp_path: Path) -> None:
    # Un asset construit depuis son brut est déjà à jour : rien à rafraîchir.
    raws = {"u.schema.yaml": _RAW}
    retain_asset_fn("api", "u.schema.yaml", None, _RAW)(tmp_path)
    assert refresh_targets(read_source_assets(tmp_path, "api"), raws, None) == []


def test_refresh_lot_un_commit_liste(tmp_path: Path) -> None:
    # Bruts lus en base (ticket 8e38a05e), assets dans la vue.
    raws = {
        "u.schema.yaml": {
            "$id": "u.schema.yaml",
            "type": "object",
            "properties": {"a": {"type": "integer"}},
        },
        "v.schema.yaml": {
            "$id": "v.schema.yaml",
            "type": "object",
            "properties": {"x": {"type": "string"}},
        },
    }
    _seed_asset(
        tmp_path,
        "u.schema.yaml",
        {
            "$id": "u.schema.yaml",
            "x-origin": "raw/u.schema.yaml",
            "properties": {"a": {"type": "string", "x-businessName": "id"}},
        },
    )
    _seed_asset(
        tmp_path,
        "v.schema.yaml",
        {
            "$id": "v.schema.yaml",
            "type": "object",
            "x-origin": "raw/v.schema.yaml",
            "properties": {"x": {"type": "string"}},
        },
    )  # déjà à jour
    assets = read_source_assets(tmp_path, "api")
    assert refresh_targets(assets, raws, None) == ["u.schema.yaml"]
    refresh_assets_fn("api", ["u.schema.yaml"], raws)(tmp_path)
    out = load_asset(tmp_path / "sources" / "api" / "assets" / "u.schema.yaml")
    assert out["properties"]["a"]["type"] == "integer"
    assert out["properties"]["a"]["x-businessName"] == "id"


def test_refresh_orphelin_non_touche(tmp_path: Path) -> None:
    # Asset sans brut : orphelin, jamais rafraîchi ni supprimé.
    _seed_asset(
        tmp_path,
        "gone.schema.yaml",
        {
            "$id": "gone.schema.yaml",
            "x-origin": "raw/gone.schema.yaml",
            "properties": {"a": {"type": "string"}},
        },
    )
    assert refresh_targets(read_source_assets(tmp_path, "api"), {}, None) == []
    refresh_assets_fn("api", None, {})(tmp_path)  # l'orphelin reste tel quel
    assert "gone.schema.yaml" in read_source_assets(tmp_path, "api")
    orphans = {o.path: o.orphan for o in _curation(tmp_path)}
    assert orphans == {"gone.schema.yaml": True}


def test_object_detail_champ_disparu(tmp_path: Path) -> None:
    _seed_raw(
        tmp_path,
        "u.schema.yaml",
        {"title": "U", "type": "object", "properties": {"a": {"type": "string"}}},
    )
    _seed_asset(
        tmp_path,
        "u.schema.yaml",
        {
            "title": "U",
            "x-origin": "raw/u.schema.yaml",
            "properties": {"a": {"type": "string"}, "b": {"type": "integer"}},
        },
    )  # b disparu du brut
    detail = _detail(tmp_path, "u.schema.yaml")
    assert detail is not None
    fields = {f.name: f for f in detail.fields}
    assert fields["b"].missing is True and fields["b"].retained is True
    assert fields["a"].missing is False


# --- Revue des changements ----------------------------------------------------


def test_review_tout_nouveau_par_rapport_au_publie() -> None:
    # Base = brut publié (ticket aad1d3c6) : vide → tout le brut de ma vue est nouveau.
    head = {
        "a.schema.yaml": {"title": "A", "type": "object", "properties": {"x": {"type": "string"}}},
        "b.schema.yaml": {"title": "B", "type": "object", "properties": {}},
    }
    result = build_review({}, head, {})
    assert {o.path: o.status for o in result.objects} == {
        "a.schema.yaml": "new",
        "b.schema.yaml": "new",
    }


def test_review_montre_retenu_pas_bruit() -> None:
    # Critère 2 : champ retenu changé + champ apparu montrés ; objet non retenu = bruit.
    base = {
        "u.schema.yaml": {"type": "object", "properties": {"a": {"type": "string"}}},
        "n.schema.yaml": {"type": "object", "properties": {"k": {"type": "string"}}},
    }
    head = {
        "u.schema.yaml": {
            "type": "object",
            "properties": {
                "a": {"type": "integer"},  # changé
                "b": {"type": "string"},  # apparu
            },
        },
        "n.schema.yaml": {"type": "object", "properties": {"k": {"type": "integer"}}},  # bruit
    }
    assets = {
        "u.schema.yaml": {
            "type": "object",
            "x-origin": "raw/u.schema.yaml",
            "properties": {"a": {"type": "string", "x-businessName": "id"}},
        }
    }
    result = build_review(base, head, assets)
    by_path = {o.path: o for o in result.objects}
    assert set(by_path) == {"u.schema.yaml"}
    assert {f.name: f.change for f in by_path["u.schema.yaml"].fields} == {
        "a": "changed",
        "b": "appeared",
    }


def test_review_champ_disparu_enrichissement_perdu() -> None:
    # Critère 5 (données) : champ disparu + enrichissements qui seraient perdus.
    base = {
        "u.schema.yaml": {
            "type": "object",
            "properties": {"a": {"type": "string"}, "b": {"type": "string"}},
        }
    }
    head = {"u.schema.yaml": {"type": "object", "properties": {"a": {"type": "string"}}}}
    assets = {
        "u.schema.yaml": {
            "type": "object",
            "x-origin": "raw/u.schema.yaml",
            "properties": {
                "a": {"type": "string"},
                "b": {"type": "string", "x-businessName": "ancien", "x-description": "doc"},
            },
        }
    }
    field = next(f for o in build_review(base, head, assets).objects for f in o.fields)
    assert field.name == "b" and field.change == "disappeared"
    assert field.lost_enrichment == ["x-businessName", "x-description"]


def test_review_ecart_publie_reste_signale() -> None:
    """Disparition déjà publiée (absente de la base comme de ma vue) : l'asset ne
    correspond plus au brut, le champ et l'objet restent signalés."""
    head = {"u.schema.yaml": {"type": "object", "properties": {"a": {"type": "string"}}}}
    assets = {
        "u.schema.yaml": {
            "type": "object",
            "x-origin": "raw/u.schema.yaml",
            "properties": {
                "a": {"type": "string"},
                "b": {"type": "string", "x-description": "doc"},
            },
        },
        "gone.schema.yaml": {"title": "G", "type": "object", "properties": {}},
    }
    result = build_review(head, head, assets)
    by_path = {o.path: o for o in result.objects}
    assert by_path["gone.schema.yaml"].status == "object-disappeared"
    assert [(f.name, f.change) for f in by_path["u.schema.yaml"].fields] == [("b", "disappeared")]


def test_review_objet_disparu() -> None:
    base = {"u.schema.yaml": {"type": "object", "properties": {"a": {"type": "string"}}}}
    assets = {
        "u.schema.yaml": {
            "title": "U",
            "type": "object",
            "x-origin": "raw/u.schema.yaml",
            "properties": {"a": {"type": "string"}},
        }
    }
    result = build_review(base, {}, assets)
    assert [(o.path, o.status) for o in result.objects] == [("u.schema.yaml", "object-disappeared")]


def test_review_deja_revu_rien() -> None:
    same = {"u.schema.yaml": {"type": "object", "properties": {"a": {"type": "string"}}}}
    assets = {
        "u.schema.yaml": {
            "type": "object",
            "x-origin": "raw/u.schema.yaml",
            "properties": {"a": {"type": "string"}},
        }
    }
    assert build_review(same, same, assets).objects == []


def test_apply_review_applique_les_decisions(tmp_path: Path) -> None:
    raws = {
        "u.schema.yaml": {
            "$id": "u.schema.yaml",
            "type": "object",
            "required": ["a"],
            "properties": {"a": {"type": "integer"}, "b": {"type": "string"}},
        }
    }
    _seed_asset(
        tmp_path,
        "u.schema.yaml",
        {
            "$id": "u.schema.yaml",
            "type": "object",
            "x-origin": "raw/u.schema.yaml",
            "properties": {"a": {"type": "string", "x-businessName": "id"}},
        },
    )
    decisions = ReviewDecisions(
        apply_fields={"u.schema.yaml": ["a"]},
        take_fields={"u.schema.yaml": ["b"]},
        remove_fields={},
        remove_objects=[],
        retain_objects=[],
    )
    assert review_raw_paths(decisions) == ["u.schema.yaml"]
    apply_review_fn("api", decisions, raws)(tmp_path)
    asset = load_asset(tmp_path / "sources" / "api" / "assets" / "u.schema.yaml")
    assert asset["properties"]["a"]["type"] == "integer"  # champ changé appliqué
    assert asset["properties"]["a"]["x-businessName"] == "id"  # enrichissement conservé
    assert asset["properties"]["b"]["type"] == "string"  # champ apparu repris
    assert asset["required"] == ["a"]
    assert not (tmp_path / "sources" / "api" / "review.yaml").exists()  # plus de point de reprise


def test_apply_review_supprime_champ_objet_et_retient_nouveau(tmp_path: Path) -> None:
    raws = {
        "u.schema.yaml": {
            "$id": "u.schema.yaml",
            "type": "object",
            "properties": {"a": {"type": "string"}},
        },
        "new.schema.yaml": {
            "$id": "new.schema.yaml",
            "type": "object",
            "properties": {"k": {"type": "string"}},
        },
    }
    _seed_asset(
        tmp_path,
        "u.schema.yaml",
        {
            "$id": "u.schema.yaml",
            "type": "object",
            "x-origin": "raw/u.schema.yaml",
            "properties": {"a": {"type": "string"}, "b": {"type": "string", "x-businessName": "x"}},
        },
    )
    _seed_asset(
        tmp_path,
        "gone.schema.yaml",
        {
            "$id": "gone.schema.yaml",
            "x-origin": "raw/gone.schema.yaml",
            "properties": {"a": {"type": "string"}},
        },
    )
    decisions = ReviewDecisions(
        apply_fields={},
        take_fields={},
        remove_fields={"u.schema.yaml": ["b"]},
        remove_objects=["gone.schema.yaml"],
        retain_objects=["new.schema.yaml"],
    )
    assert review_raw_paths(decisions) == ["new.schema.yaml", "u.schema.yaml"]
    apply_review_fn("api", decisions, raws)(tmp_path)
    u = load_schema((tmp_path / "sources" / "api" / "assets" / "u.schema.yaml").read_text())
    assert "b" not in u["properties"]  # champ disparu retiré
    assert not (
        tmp_path / "sources" / "api" / "assets" / "gone.schema.yaml"
    ).exists()  # objet retiré
    new_asset = load_schema(
        (tmp_path / "sources" / "api" / "assets" / "new.schema.yaml").read_text()
    )
    assert new_asset["x-origin"] == "raw/new.schema.yaml" and "k" in new_asset["properties"]


# --- Règles de tri -----------------------------------------------------------

_DTO_RULE = [{"target": "object-name", "pattern": "*Dto", "kind": "glob"}]


def test_liste_curation_regle_cache_non_retenu(tmp_path: Path) -> None:
    _seed_raw(tmp_path, "a.schema.yaml", {"title": "UserDto", "properties": {"x": {}}})
    _seed_raw(tmp_path, "b.schema.yaml", {"title": "User", "properties": {"x": {}}})
    rules = compile_rules(_DTO_RULE)
    # Caché par défaut.
    paths = {o.path for o in _curation(tmp_path, rules)}
    assert paths == {"b.schema.yaml"}
    # Filtre « afficher les écartés » : montré, avec la règle.
    shown = {o.path: o for o in _curation(tmp_path, rules, show_excluded=True)}
    assert set(shown) == {"a.schema.yaml", "b.schema.yaml"}
    assert shown["a.schema.yaml"].excluded is True and shown["a.schema.yaml"].excluded_by


def test_liste_curation_retenu_reste_visible_en_conflit(tmp_path: Path) -> None:
    _seed_raw(tmp_path, "a.schema.yaml", {"title": "UserDto", "properties": {"x": {}}})
    _seed_asset(tmp_path, "a.schema.yaml", {"title": "UserDto", "properties": {"x": {}}})  # retenu
    rules = compile_rules(_DTO_RULE)
    by_path = {o.path: o for o in _curation(tmp_path, rules)}
    assert "a.schema.yaml" in by_path  # jamais caché
    assert (
        by_path["a.schema.yaml"].excluded is False and by_path["a.schema.yaml"].excluded_by
    )  # conflit signalé


def test_build_review_regle_ecarte_nouvel_objet() -> None:
    head = {
        "a.schema.yaml": {"title": "UserDto", "type": "object", "properties": {}},
        "b.schema.yaml": {"title": "User", "type": "object", "properties": {}},
    }
    rules = compile_rules(_DTO_RULE)
    result = build_review({}, head, {}, rules)
    assert [o.path for o in result.objects] == ["b.schema.yaml"]  # a.schema.yaml écarté


def test_build_review_regle_ecarte_champ_apparu() -> None:
    base = {"u.schema.yaml": {"type": "object", "properties": {"a": {"type": "string"}}}}
    head = {
        "u.schema.yaml": {
            "type": "object",
            "properties": {"a": {"type": "string"}, "ETL_TS": {"type": "string"}},
        }
    }
    assets = {
        "u.schema.yaml": {
            "type": "object",
            "x-origin": "raw/u.schema.yaml",
            "properties": {"a": {"type": "string"}},
        }
    }
    rules = compile_rules([{"target": "field-name", "pattern": "ETL_*", "kind": "glob"}])
    result = build_review(base, head, assets, rules)
    assert result.objects == []  # le seul changement (ETL_TS apparu) est écarté


def _seed_manifest(tmp_path: Path) -> None:
    manifest = SourceManifest(
        slug="api",
        label="API",
        type="git",
        connection="forge",
        parameters={"repository": "o/r", "branch": "main", "parsers": ["csharp"]},
    )
    (tmp_path / "sources" / "api").mkdir(parents=True, exist_ok=True)
    (tmp_path / "sources" / "api" / "manifest.yaml").write_text(
        dump_manifest(manifest), encoding="utf-8"
    )


def test_tri_rules_roundtrip(tmp_path: Path) -> None:
    _seed_manifest(tmp_path)
    assert read_tri_rules_raw(tmp_path, "api") == []
    rules = [{"target": "object-name", "pattern": "*Dto", "kind": "glob", "label": "DTO"}]
    set_tri_rules_fn("api", rules)(tmp_path)
    assert read_tri_rules_raw(tmp_path, "api") == rules
    # Le reste du manifeste est préservé.
    text = (tmp_path / "sources" / "api" / "manifest.yaml").read_text()
    assert "repository: o/r" in text and "parsers:" in text and "triage:" in text


# --- Membres d'enum : suivent le brut (ticket a972e813) ------------------------

_ENUM_RAW = {
    "$id": "s.schema.yaml",
    "title": "S",
    "enum": ["A", "B"],
    "x-kind": "enum",
    "x-enum-members": [{"name": "A", "value": 1}, {"name": "B", "value": 5}],
}


def test_refresh_enum_membres_repris_du_brut_enrichissement_garde() -> None:
    # Asset retenu avant la collecte des membres, puis enrichi : le rafraîchissement
    # lui apporte les membres du brut sans toucher au travail humain.
    asset = {
        "$id": "s.schema.yaml",
        "title": "S",
        "enum": ["A", "B"],
        "x-kind": "enum",
        "x-origin": "raw/s.schema.yaml",
        "x-businessName": "Statut",
    }
    out = refresh_asset(_ENUM_RAW, asset)
    assert out["x-enum-members"] == _ENUM_RAW["x-enum-members"]
    assert out["x-businessName"] == "Statut"
    # Une valeur changée dans le code remplace l'ancienne, sans la garder figée.
    stale = {**asset, "x-enum-members": [{"name": "A", "value": 0}]}
    assert refresh_asset(_ENUM_RAW, stale)["x-enum-members"] == _ENUM_RAW["x-enum-members"]


def test_retenir_enum_membres_du_brut_pas_de_l_asset_existant() -> None:
    existing = {**_ENUM_RAW, "x-enum-members": [{"name": "A"}], "x-businessName": "Statut"}
    out = build_asset(_ENUM_RAW, None, existing, "raw/s.schema.yaml")
    assert out["x-enum-members"] == _ENUM_RAW["x-enum-members"]
    assert out["x-businessName"] == "Statut"


# --- Asset atteint à travers un lien symbolique (ticket e0083d39) -----------------

_LEAK_RAW = {"title": "Brut", "type": "object", "properties": {"id": {"type": "integer"}}}


@pytest.mark.parametrize("form", LINK_FORMS)
def test_curation_asset_en_lien_symbolique_absent(tmp_path: Path, form: str) -> None:
    # La liste, la fiche d'enrichissement et le détail de l'objet suivaient le lien et
    # rendaient le fichier du serveur (ou d'un autre dossier) comme un asset retenu.
    tree = linked_assets(tmp_path, form)
    assets = read_source_assets(tree.root, LEAK_SOURCE)
    assert LEAK_NAME not in assets and LEAK_MARK not in str(assets)
    assert read_enrichment(tree.root, LEAK_SOURCE, LEAK_NAME) is None
    detail = read_object_detail(tree.root, LEAK_SOURCE, LEAK_NAME, _LEAK_RAW)
    assert detail is not None
    assert [(f.name, f.retained) for f in detail.fields] == [("id", False)]
    assert tree.intact()


@pytest.mark.parametrize("form", [f for f in LINK_FORMS if has_plain(f)])
def test_curation_asset_ordinaire_voisin_d_un_lien_lu(tmp_path: Path, form: str) -> None:
    tree = linked_assets(tmp_path, form)
    assert list(read_source_assets(tree.root, PLAIN_SOURCE)) == [PLAIN_NAME]
    view = read_enrichment(tree.root, PLAIN_SOURCE, PLAIN_NAME)
    assert view is not None and view.title == "Commande"
    raw = {"type": "object", "properties": {"montant": {"type": "number"}}}
    detail = read_object_detail(tree.root, PLAIN_SOURCE, PLAIN_NAME, raw)
    assert detail is not None and [f.retained for f in detail.fields] == [True]


@pytest.mark.parametrize("form", LINK_FORMS)
def test_curation_objet_retenu_asset_en_lien_symbolique_absent(tmp_path: Path, form: str) -> None:
    # Ticket aa40657e : la route « retenir » lisait l'existence de l'asset à travers le lien
    # (droit « modifier » exigé au lieu de « créer ») ; un dossier lié levait même
    # `LinkedPathError` depuis 2d2b77d2.
    tree = linked_assets(tmp_path, form)
    assert is_retained(tree.root, LEAK_SOURCE, LEAK_NAME) is False
    assert is_retained(tree.root, PLAIN_SOURCE, PLAIN_NAME) is has_plain(form)
    assert is_retained(tree.root, PLAIN_SOURCE, "absent.schema.yaml") is False


def test_curation_racine_derriere_un_lien_asset_ordinaire_lu(tmp_path: Path) -> None:
    # La racine de la vue n'est pas examinée (`tree_guard`) : un volume monté derrière un
    # lien ne doit pas rendre tous les assets absents.
    tree = linked_assets(tmp_path, "fichier")
    alias = tmp_path / "alias"
    alias.symlink_to(tree.root)
    assert list(read_source_assets(alias, PLAIN_SOURCE)) == [PLAIN_NAME]
    assert read_enrichment(alias, PLAIN_SOURCE, PLAIN_NAME) is not None
    assert read_enrichment(alias, LEAK_SOURCE, LEAK_NAME) is None


# --- Écritures de curation à travers un dossier lié (ticket 2d2b77d2) ----------------
#
# `safe_source_path` résolvait le chemin, liens compris, avant de le contrôler : un
# `sources/`, `sources/<slug>/` ou `assets/` lié faisait écrire (ou supprimer) l'asset dans
# le dossier visé par le lien, hors de la vue. Les écrivains tournent ici sous
# `writing_under(vue)`, comme dans `commit_to_branch`.

# Forme → (lien, dossier de la cible où l'asset visé aboutirait, relatif à la cible).
_WRITE_LINK_FORMS: dict[str, tuple[dict[str, str], str]] = {
    "sources_lie": ({"sources": "{outside}"}, f"{LEAK_SOURCE}/assets"),
    "source_lie": ({f"sources/{LEAK_SOURCE}": "{outside}"}, "assets"),
    "assets_lie": ({f"sources/{LEAK_SOURCE}/assets": "{outside}"}, ""),
}
# Forme → dossier du manifeste de `crm` dans la cible du lien.
_MANIFEST_FORMS = {"sources_lie": LEAK_SOURCE, "source_lie": ""}


def _write_linked(tmp_path: Path, form: str) -> LinkedTree:
    """Un arbre où le dossier des assets de `crm` passe par un lien vers un dossier du
    serveur ; ce dossier contient déjà l'asset visé, et le manifeste quand la forme le
    permet (pour qu'enrichir, supprimer ou régler le tri y trouvent quelque chose)."""
    links, assets_rel = _WRITE_LINK_FORMS[form]
    files = {"LISEZMOI.md": "x"} if form == "sources_lie" else {PLAIN_PATH: PLAIN_TEXT}
    tree = linked_tree(tmp_path, files, links)
    target = tree.outside / assets_rel
    target.mkdir(parents=True, exist_ok=True)
    (target / LEAK_NAME).write_text(LEAK_TEXT, encoding="utf-8")
    if form in _MANIFEST_FORMS:
        manifest = SourceManifest(
            slug=LEAK_SOURCE,
            label="CRM",
            type="git",
            connection="forge",
            parameters={"repository": "o/r", "branch": "main", "parsers": ["csharp"]},
        )
        (tree.outside / _MANIFEST_FORMS[form] / "manifest.yaml").write_text(
            dump_manifest(manifest), encoding="utf-8"
        )
    return tree


def _snapshot(directory: Path) -> dict[str, bytes | None]:
    """Tout ce que contient le dossier, sous-dossiers compris (None pour un dossier)."""
    return {
        p.relative_to(directory).as_posix(): (p.read_bytes() if p.is_file() else None)
        for p in sorted(directory.rglob("*"))
    }


_WRITERS = {
    "retenir": lambda: retain_asset_fn(LEAK_SOURCE, "neuf.schema.yaml", None, _LEAK_RAW),
    "enrichir": lambda: enrich_asset_fn(LEAK_SOURCE, LEAK_NAME, {"description": "x"}, {}),
    "supprimer": lambda: remove_asset_fn(LEAK_SOURCE, LEAK_NAME),
    "rafraichir": lambda: refresh_assets_fn(LEAK_SOURCE, None, {LEAK_NAME: _LEAK_RAW}),
}


@pytest.mark.parametrize("writer", _WRITERS)
@pytest.mark.parametrize("form", _WRITE_LINK_FORMS)
def test_curation_ecriture_a_travers_un_dossier_lie_refusee(
    tmp_path: Path, form: str, writer: str
) -> None:
    tree = _write_linked(tmp_path, form)
    before = _snapshot(tree.outside)
    with writing_under(tree.root), pytest.raises(LinkedPathError):
        _WRITERS[writer]()(tree.root)
    assert _snapshot(tree.outside) == before


@pytest.mark.parametrize("form", _MANIFEST_FORMS)
def test_curation_regles_de_tri_a_travers_un_dossier_lie_refusees(
    tmp_path: Path, form: str
) -> None:
    tree = _write_linked(tmp_path, form)
    before = _snapshot(tree.outside)
    rules = [{"target": "object-name", "pattern": "*Dto", "kind": "glob", "label": "DTO"}]
    with writing_under(tree.root), pytest.raises(LinkedPathError):
        set_tri_rules_fn(LEAK_SOURCE, rules)(tree.root)
    assert _snapshot(tree.outside) == before


def test_curation_ecriture_lien_interne_au_depot_refusee(tmp_path: Path) -> None:
    # Un lien vers un autre dossier du dépôt est refusé lui aussi (Latitude du ticket,
    # règle de `tree_guard` depuis 280c9dc9) : la cible n'est pas le chemin nommé.
    tree = linked_assets(tmp_path, "dossier_source")
    before = _snapshot(tree.root / "stockage")
    with writing_under(tree.root), pytest.raises(LinkedPathError):
        retain_asset_fn(LEAK_SOURCE, "neuf.schema.yaml", None, _LEAK_RAW)(tree.root)
    assert _snapshot(tree.root / "stockage") == before


def test_curation_ecriture_lien_vers_une_autre_source_refusee(tmp_path: Path) -> None:
    # `sources/crm` lié vers `sources/api` : la cible résolue restait sous `sources/`, le
    # contrôle résolu l'acceptait et l'asset de `crm` s'écrivait dans les assets d'`api`.
    tree = linked_tree(tmp_path, {PLAIN_PATH: PLAIN_TEXT}, {f"sources/{LEAK_SOURCE}": "api"})
    api_dir = tree.root / "sources" / PLAIN_SOURCE
    before = _snapshot(api_dir)
    with writing_under(tree.root), pytest.raises(LinkedPathError):
        retain_asset_fn(LEAK_SOURCE, "neuf.schema.yaml", None, _LEAK_RAW)(tree.root)
    assert _snapshot(api_dir) == before


@pytest.mark.parametrize("writer", ["retenir", "enrichir"])
def test_curation_ecriture_racine_derriere_un_lien_et_assets_lie_refusee(
    tmp_path: Path, writer: str
) -> None:
    # Vue montée derrière un lien : le chemin résolu rendu par `safe_source_path` n'était
    # plus sous la racine non résolue, `check_write_target` ne contrôlait plus que le
    # fichier, et l'écriture passait par l'`assets/` lié.
    tree = _write_linked(tmp_path, "assets_lie")
    alias = tmp_path / "alias"
    alias.symlink_to(tree.root)
    before = _snapshot(tree.outside)
    with writing_under(alias), pytest.raises(LinkedPathError):
        _WRITERS[writer]()(alias)
    assert _snapshot(tree.outside) == before


def test_curation_ecriture_racine_derriere_un_lien_acceptee(tmp_path: Path) -> None:
    # La racine de la vue n'est pas examinée (volume monté derrière un lien) : l'écriture
    # ordinaire y passe toujours, et l'asset ordinaire s'enrichit.
    tree = linked_tree(tmp_path, {PLAIN_PATH: PLAIN_TEXT}, {"autre": "{outside}"})
    alias = tmp_path / "alias"
    alias.symlink_to(tree.root)
    with writing_under(alias):
        retain_asset_fn(PLAIN_SOURCE, "neuf.schema.yaml", None, _LEAK_RAW)(alias)
        enrich_asset_fn(PLAIN_SOURCE, PLAIN_NAME, {"description": "Bon"}, {})(alias)
    assert (tree.root / "sources" / PLAIN_SOURCE / "assets" / "neuf.schema.yaml").is_file()
    view = read_enrichment(alias, PLAIN_SOURCE, PLAIN_NAME)
    assert view is not None and view.object.description == "Bon"
