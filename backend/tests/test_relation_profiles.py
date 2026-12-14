"""Relations virtuelles des sources SQL par profils de nommage (ticket b5f333b4)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.governance.relation_profiles import (
    builtin_profiles,
    parse_profile,
    source_relation_profiles,
)
from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.sources.explorer import SourceEntries, clear_caches, collect_source_entries
from ossie_studio.sources.explorer_detail import SpaceObjects
from ossie_studio.sources.explorer_relations import apply_relation_profiles, resolve_source
from ossie_studio.sources.sql_extract import _slug
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_raw_explorer import _manifest, _tech


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


TABLES = {
    "VAULT.CUSTOMER_HUB": ["CUSTOMER_HK", "CUSTOMER_BK"],
    "VAULT.PRODUCT_HUB": ["PRODUCT_HK"],
    "VAULT.SAT_CUSTOMER": ["CUSTOMER_HK", "NAME"],
    "VAULT.LINK_CUSTOMER_PRODUCT": ["LINK_HK", "CUSTOMER_HK", "PRODUCT_HK"],
    "VAULT.SAT_FOO": ["FOO_HK"],
    "VAULT.DECLARED": ["CUSTOMER_HK"],
}


def _files(slug: str = "dwh", profiles: list[str] | None = None) -> dict[str, str]:
    raw = f"sources/{slug}/raw"
    params: dict[str, object] = {"database": "DB_SHOP_DEV"}
    if profiles is not None:
        params["relation_profiles"] = profiles
    files = {f"sources/{slug}/manifest.yaml": _manifest(slug, "snowflake", **params)}
    for key, cols in TABLES.items():
        props: dict[str, object] = {c: {"type": "string"} for c in cols}
        if key == "VAULT.DECLARED":  # clé étrangère déclarée : elle l'emporte
            props["CUSTOMER_HK"] = {
                "type": "string",
                "x-references": {"table": "VAULT.PRODUCT_HUB", "column": "PRODUCT_HK"},
            }
        files[f"{raw}/{_slug(key)}.schema.yaml"] = dump_schema(
            {
                "$id": f"{_slug(key)}.schema.yaml",
                "title": key.split(".")[1],
                "type": "object",
                "x-kind": "table",
                "properties": props,
            }
        )
    files[f"{raw}/manifest-snowflake.yaml"] = _tech(
        {key: ([f"{_slug(key)}.schema.yaml"], "snowflake") for key in TABLES}
    )
    return files


def _entries(tmp_path: Path, **kw: object) -> SourceEntries:
    for rel, text in _files(**kw).items():  # type: ignore[arg-type]
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return collect_source_entries(tmp_path, "dwh")


def _virtual(entries: SourceEntries) -> set[tuple[str, str, str]]:
    return {(o.title, r.field, r.target) for o in entries.objects for r in o.refs if r.virtual}


def test_data_vault_satellites_et_liens_vers_leurs_hubs(tmp_path: Path) -> None:
    (out,) = apply_relation_profiles([_entries(tmp_path)], {"dwh": builtin_profiles()})
    assert _virtual(out) == {
        ("SAT_CUSTOMER", "CUSTOMER_HK", "VAULT.CUSTOMER_HUB"),
        ("LINK_CUSTOMER_PRODUCT", "CUSTOMER_HK", "VAULT.CUSTOMER_HUB"),
        ("LINK_CUSTOMER_PRODUCT", "PRODUCT_HK", "VAULT.PRODUCT_HUB"),
    }
    ref = next(r for o in out.objects for r in o.refs if r.virtual)
    assert (
        ref.virtual == "Data Vault 2.0"
        and ref.column == "CUSTOMER_HK"
        and ref.kind == "foreign_key"
    )
    # Les flèches se résolvent vers la table visée (fichier SQL normalisé).
    space = SpaceObjects([out], "origin")
    target = space.by_table("VAULT.CUSTOMER_HUB", out.slug)
    assert target is not None and target.title == "CUSTOMER_HUB"


def test_hub_ne_se_reference_pas_et_cible_absente_signalee(tmp_path: Path) -> None:
    hits, unresolved = resolve_source(_entries(tmp_path), builtin_profiles())
    assert not any(h.title == "CUSTOMER_HUB" for h in hits)
    assert {(u.title, u.field, u.reason) for u in unresolved} >= {
        ("SAT_FOO", "FOO_HK", "not_found")
    }
    # LINK_HK : la table LINK_HUB n'existe pas → signalée, sans relation.
    assert not any(h.field == "LINK_HK" for h in hits)


def test_cle_etrangere_declaree_l_emporte(tmp_path: Path) -> None:
    (out,) = apply_relation_profiles([_entries(tmp_path)], {"dwh": builtin_profiles()})
    declared = next(o for o in out.objects if o.title == "DECLARED")
    assert [(r.target, r.virtual) for r in declared.refs] == [("VAULT.PRODUCT_HUB", "")]


def test_sans_profil_rien_ne_change_et_retrait_efface(tmp_path: Path) -> None:
    entries = _entries(tmp_path)
    (with_profile,) = apply_relation_profiles([entries], {"dwh": builtin_profiles()})
    (without,) = apply_relation_profiles([with_profile], {})
    assert _virtual(without) == set()
    assert [o.refs for o in without.objects] == [o.refs for o in entries.objects]


def test_profil_etoile_et_validation() -> None:
    profile, errors = parse_profile(
        "etoile",
        {
            "name": "Étoile",
            "rules": [{"column": "(?<nom>[A-Z]+)_ID", "table": "DIM_{nom}", "target_column": "ID"}],
        },
    )
    assert profile is not None, errors
    assert profile.rules[0].regex() is not None
    _p, errs = parse_profile(
        "x", {"rules": [{"column": "(a+)+", "table": "T", "target_column": "C"}]}
    )
    assert "relation_rule_pattern_invalid" in errs
    _p, errs = parse_profile(
        "x", {"rules": [{"column": "(?P<n>A)", "table": "{autre}", "target_column": "C"}]}
    )
    assert "relation_rule_template_invalid" in errs
    _p, errs = parse_profile(
        "ossie-x", {"rules": [{"column": "A", "table": "T", "target_column": "C"}]}
    )
    assert "relation_profile_id_reserved" in errs


def test_profils_choisis_dans_le_manifeste(tmp_path: Path) -> None:
    _entries(tmp_path, profiles=["ossie-datavault"])
    assert source_relation_profiles(tmp_path, "dwh") == ["ossie-datavault"]
    assert source_relation_profiles(tmp_path, "absente") == []


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_api_profil_apercu_et_index(sp: ApiSpace, app: FastAPI) -> None:
    await forge_collect(app, sp, _files(profiles=["ossie-datavault", "etoile"]))
    gov = f"{sp.base}/governance/relation-profiles"
    listing = (await sp.client.get(gov)).json()["profiles"]
    assert [p["id"] for p in listing] == ["ossie-datavault"] and listing[0]["builtin"] is True
    body = {
        "name": "Étoile",
        "rules": [
            {"column": "(?<nom>[A-Z]+)_HK", "table": "{nom}_HUB", "target_column": "{nom}_HK"}
        ],
    }
    r = await sp.client.post(
        f"{sp.base}/raw-explorer/relation-profiles/preview", params={"source": "dwh"}, json=body
    )
    assert r.status_code == 200, r.text
    assert r.json()["relations"] == 3 and r.json()["unresolved"] >= 1
    r = await sp.client.put(f"{gov}/etoile", json=body)
    assert r.status_code == 200, r.text
    bad = await sp.client.put(
        f"{gov}/x",
        json={"name": "X", "rules": [{"column": "(", "table": "T", "target_column": "C"}]},
    )
    assert bad.status_code == 400 and bad.json()["error"] == "relation_profile_invalid"
    assert (await sp.client.delete(f"{gov}/ossie-datavault")).status_code == 404
    # L'index de l'explorateur porte les références virtuelles (détail d'un objet).
    detail = await sp.client.get(
        f"{sp.base}/raw-explorer/dwh/object",
        params={"file": f"{_slug('VAULT.SAT_CUSTOMER')}.schema.yaml"},
    )
    assert detail.status_code == 200, detail.text
    virtual = [x for x in detail.json()["references"] if x.get("virtual")]
    assert virtual and virtual[0]["label"] == "VAULT.CUSTOMER_HUB.CUSTOMER_HK"
    assert virtual[0]["target"]["title"] == "CUSTOMER_HUB"
    assert (await sp.client.delete(f"{gov}/etoile")).status_code == 204


async def test_api_profil_fourni_modifie_puis_retabli(sp: ApiSpace, app: FastAPI) -> None:
    """Ticket 1bce7eb9 : le profil fourni se modifie sous son identifiant, les
    sources qui l'ont coché suivent ; le supprimer rétablit l'original."""
    await forge_collect(app, sp, _files(profiles=["ossie-datavault"]))
    gov = f"{sp.base}/governance/relation-profiles"
    sat = {"file": f"{_slug('VAULT.SAT_CUSTOMER')}.schema.yaml"}

    async def virtual() -> list[str]:
        r = await sp.client.get(f"{sp.base}/raw-explorer/dwh/object", params=sat)
        return [x["label"] for x in r.json()["references"] if x.get("virtual")]

    assert await virtual() == ["VAULT.CUSTOMER_HUB.CUSTOMER_HK"]
    # Une règle qui ne trouve plus rien : l'index suit la version de l'espace.
    body = {
        "name": "Data Vault maison",
        "rules": [{"column": "(?<nom>[A-Z]+)_HK", "table": "H_{nom}", "target_column": "{nom}_HK"}],
    }
    r = await sp.client.put(f"{gov}/ossie-datavault", json=body)
    assert r.status_code == 200, r.text
    listing = (await sp.client.get(gov)).json()["profiles"]
    assert [p["id"] for p in listing] == ["ossie-datavault"]
    assert listing[0]["builtin"] and listing[0]["customized"]
    assert listing[0]["profile"]["name"] == "Data Vault maison"
    assert await virtual() == []
    assert (await sp.client.delete(f"{gov}/ossie-datavault")).status_code == 204
    listing = (await sp.client.get(gov)).json()["profiles"]
    assert listing[0]["profile"]["name"] == "Data Vault 2.0" and not listing[0]["customized"]
    assert await virtual() == ["VAULT.CUSTOMER_HUB.CUSTOMER_HK"]
    # Rien à rétablir : 404 ; préfixe réservé pour un profil qui n'est pas fourni.
    assert (await sp.client.delete(f"{gov}/ossie-datavault")).status_code == 404
    bad = await sp.client.put(f"{gov}/ossie-autre", json=body)
    assert bad.status_code == 400


# --- Créer ne remplace jamais (ticket d86cb6ef) ------------------------------------


async def test_api_creation_sur_un_id_pris_refusee_sans_rien_ecrire(sp: ApiSpace) -> None:
    gov = f"{sp.base}/governance/relation-profiles"
    first = {
        "name": "Étoile",
        "rules": [{"column": "(?<nom>[A-Z]+)_ID", "table": "DIM_{nom}", "target_column": "ID"}],
    }
    # Identifiant libre : même corps qu'un enregistrement sans le drapeau.
    r = await sp.client.put(f"{gov}/etoile", params={"create": "true"}, json=first)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == "etoile" and r.json()["profile"]["name"] == "Étoile"
    assert r.json()["path"] == "governance/relation-profiles/etoile.yaml"

    other = {"name": "Autre", "rules": [{"column": "A", "table": "T", "target_column": "C"}]}
    r = await sp.client.put(f"{gov}/etoile", params={"create": "true"}, json=other)
    assert r.status_code == 409, r.text
    assert r.json() == {
        "error": "relation_profile_id_taken",
        "error_args": {"profile_id": "etoile"},
    }
    own = {p["id"]: p for p in (await sp.client.get(gov)).json()["profiles"]}
    assert own["etoile"]["profile"]["name"] == "Étoile"
    assert own["etoile"]["profile"]["rules"][0]["table"] == "DIM_{nom}"
    # Modifier un profil existant passe par la même route, sans le drapeau : inchangé.
    r = await sp.client.put(f"{gov}/etoile", json=other)
    assert r.status_code == 200, r.text
    own = {p["id"]: p for p in (await sp.client.get(gov)).json()["profiles"]}
    assert own["etoile"]["profile"]["name"] == "Autre"


async def test_api_creation_sous_l_id_du_profil_fourni_refusee_personnalisation_gardee(
    sp: ApiSpace,
) -> None:
    """« + Nouveau profil » sous le nom du profil fourni ne le personnalise pas sans
    le dire ; l'ouvrir depuis sa ligne et l'enregistrer (sans le drapeau) reste la
    façon de le personnaliser (ticket 1bce7eb9)."""
    gov = f"{sp.base}/governance/relation-profiles"
    body = {"name": "Maison", "rules": [{"column": "A", "table": "T", "target_column": "C"}]}
    r = await sp.client.put(f"{gov}/ossie-datavault", params={"create": "true"}, json=body)
    assert r.status_code == 409, r.text
    assert r.json() == {
        "error": "relation_profile_id_taken",
        "error_args": {"profile_id": "ossie-datavault"},
    }
    (provided,) = (await sp.client.get(gov)).json()["profiles"]
    assert provided["profile"]["name"] == "Data Vault 2.0" and not provided["customized"]

    r = await sp.client.put(f"{gov}/ossie-datavault", json=body)
    assert r.status_code == 200, r.text
    (provided,) = (await sp.client.get(gov)).json()["profiles"]
    assert provided["profile"]["name"] == "Maison" and provided["customized"]
    # Déjà personnalisé : une création sous son identifiant reste refusée.
    r = await sp.client.put(f"{gov}/ossie-datavault", params={"create": "true"}, json=body)
    assert r.status_code == 409, r.text
    # Préfixe réservé sans profil fourni de ce nom, majuscules : refusés pour ce
    # qu'ils sont, pas pour une collision.
    for bad in ("ossie-autre", "Maison"):
        r = await sp.client.put(f"{gov}/{bad}", params={"create": "true"}, json=body)
        assert r.status_code == 400 and r.json()["error"] == "relation_profile_invalid", r.text


def test_profil_colonne_que_re2_ne_compile_pas_refusee() -> None:
    """Décision de Gael (ticket a25d5ee4) : sous RE2, une construction sans équivalent
    linéaire (référence arrière, regards…) est `relation_rule_pattern_invalid` ; un motif
    qui figeait `re` est accepté et lu en temps linéaire ; le profil Data Vault fourni
    reste valide et garde ses groupes nommés."""
    from tests.test_tag_rules import UNSUPPORTED

    def errors_of(column: str) -> list[str]:
        rule = {"column": column, "table": "T", "target_column": "C"}
        return parse_profile("x", {"rules": [rule]})[1]

    for pattern in UNSUPPORTED:
        assert "relation_rule_pattern_invalid" in errors_of(pattern.strip("/")), pattern
    assert errors_of(r"(.|\w)+_dto") == []
    rules = builtin_profiles()[0].rules
    assert all(rule.regex() is not None for rule in rules)
    hub = next(rule.regex() for rule in rules if rule.regex().groupindex)
    match = hub.fullmatch("CLIENT_HK")
    assert match is not None and set(match.groupdict()) == set(hub.groupindex)
    # La syntaxe JavaScript / .NET des groupes nommés reste admise.
    assert errors_of(r"(?<nom>[A-Z]+)_HK") == []
