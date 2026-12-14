"""Règles de tags : format dans le dépôt, correspondance, transmission par
héritage, API (création automatique des tags manquants) et explorateur raw."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.governance.rules import GovernanceRule
from ossie_studio.governance.tag_rules import (
    TagRule,
    is_valid_pattern,
    parse_rule,
    path_matches,
    pattern_matches,
    read_tag_rules,
    short_name,
)
from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.sources.explorer import (
    ExplorerObject,
    SchemaRef,
    SourceEntries,
    clear_caches,
    collect_source_entries,
)
from ossie_studio.sources.explorer_tags import apply_tag_rules
from tests.conftest import create_plain_user, login
from tests.raw_helpers import forge_collect, store_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_raw_explorer import _manifest, _tech


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


def _schema(title: str, *, bases: list[dict] | None = None, **extra: object) -> str:
    data: dict[str, object] = {
        "$id": f"{title.lower()}.schema.yaml",
        "title": title,
        "type": "object",
        "x-kind": "class",
        "x-language": "csharp",
        "properties": {"Id": {"type": "string"}},
    }
    if bases:
        data["allOf"] = bases
    data.update(extra)
    return dump_schema(data)


def _files() -> dict[str, str]:
    """Deux sources : `app` (C# et un fichier Java) et `lib` (une base commune)."""
    raw = "sources/app/raw"
    lib = "sources/lib/raw"
    return {
        "sources/app/manifest.yaml": _manifest("app"),
        f"{raw}/orderscontroller.schema.yaml": _schema(
            "OrdersController",
            bases=[{"x-unresolved-type": "Microsoft.AspNetCore.Mvc.ControllerBase"}],
        ),
        f"{raw}/admincontroller.schema.yaml": _schema(
            "AdminController", bases=[{"$ref": "orderscontroller.schema.yaml"}]
        ),
        f"{raw}/superadmincontroller.schema.yaml": _schema(
            "SuperAdminController", bases=[{"$ref": "admincontroller.schema.yaml"}]
        ),
        f"{raw}/healthcontroller.schema.yaml": _schema(
            "HealthController", **{"x-annotations": [{"nom": "ApiController", "arguments": []}]}
        ),
        f"{raw}/order.schema.yaml": _schema(
            "Order", properties={"Id": {"type": "string"}, "Email": {"type": "string"}}
        ),
        f"{raw}/orderdto.schema.yaml": _schema("OrderDto"),
        f"{raw}/customer.schema.yaml": _schema(
            "Customer", bases=[{"$ref": "baseentity.schema.yaml"}]
        ),
        f"{raw}/javacontroller.schema.yaml": _schema(
            "JavaController", bases=[{"x-unresolved-type": "ControllerBase"}]
        ),
        f"{raw}/cyclea.schema.yaml": _schema("CycleA", bases=[{"$ref": "cycleb.schema.yaml"}]),
        f"{raw}/cycleb.schema.yaml": _schema("CycleB", bases=[{"$ref": "cyclea.schema.yaml"}]),
        f"{raw}/manifest-csharp.yaml": _tech(
            {
                "src/Api/OrdersController.cs": (["orderscontroller.schema.yaml"], "csharp"),
                "src/Api/AdminController.cs": (["admincontroller.schema.yaml"], "csharp"),
                "src/Api/SuperAdminController.cs": (["superadmincontroller.schema.yaml"], "csharp"),
                "src/Api/HealthController.cs": (["healthcontroller.schema.yaml"], "csharp"),
                "src/Domain/Order.cs": (["order.schema.yaml"], "csharp"),
                "src/Dto/OrderDto.cs": (["orderdto.schema.yaml"], "csharp"),
                "src/Domain/Customer.cs": (["customer.schema.yaml"], "csharp"),
                "src/Cycle.cs": (["cyclea.schema.yaml", "cycleb.schema.yaml"], "csharp"),
                "java/JavaController.java": (["javacontroller.schema.yaml"], "java"),
            }
        ),
        "sources/lib/manifest.yaml": _manifest("lib"),
        f"{lib}/baseentity.schema.yaml": _schema("BaseEntity"),
        f"{lib}/manifest-csharp.yaml": _tech(
            {"Common/BaseEntity.cs": (["baseentity.schema.yaml"], "csharp")}
        ),
    }


def _sources(tmp_path: Path) -> list[SourceEntries]:
    for rel, text in _files().items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return [collect_source_entries(tmp_path, slug) for slug in ("app", "lib")]


def _rule(rule_id: str = "r", **data: object) -> TagRule:
    rule, errors = parse_rule(rule_id, {"files": ["*.cs"], "tags": ["service"], **data})
    assert rule is not None, errors
    return rule


def _tags(sources: list[SourceEntries]) -> dict[str, dict[str, tuple[str, str, str]]]:
    """Titre → tag → (condition, valeur, titre de la classe d'origine si hérité)."""
    return {
        o.title: {t.tag: (t.reason, t.value, t.via_title) for t in o.tags}
        for s in sources
        for o in s.objects
        if o.tags
    }


CONTROLLERS = {"inherits": ["ControllerBase"]}


def test_herite_de_controllerbase_et_transmis_aux_derivees(tmp_path: Path) -> None:
    got = _tags(apply_tag_rules(_sources(tmp_path), [_rule(when=CONTROLLERS, inherit_tags=True)]))
    assert got["OrdersController"] == {
        "service": ("inherits", "Microsoft.AspNetCore.Mvc.ControllerBase", "")
    }
    assert got["AdminController"] == {"service": ("", "", "OrdersController")}
    # La provenance retenue est la classe la plus proche.
    assert got["SuperAdminController"] == {"service": ("", "", "AdminController")}
    assert "Order" not in got
    # Une règle sur `*.cs` ne regarde pas un objet issu d'un fichier `.java`.
    assert "JavaController" not in got


def test_sans_transmission_seule_la_base_directe_compte(tmp_path: Path) -> None:
    got = _tags(apply_tag_rules(_sources(tmp_path), [_rule(when=CONTROLLERS)]))
    assert set(got) == {"OrdersController"}


def test_attribut_nom_champ_et_chemin(tmp_path: Path) -> None:
    rules = [
        _rule("a", when={"annotation": ["ApiController"]}),
        _rule("b", when={"name": ["*Dto"]}, tags=["technique/dto"]),
        _rule("c", when={"field": ["Email", "Phone*"]}, tags=["donnees/personnelles"]),
        _rule("d", when={"path": ["src/Domain/*"]}, tags=["technique/domaine"]),
    ]
    got = _tags(apply_tag_rules(_sources(tmp_path), rules))
    assert got["HealthController"] == {"service": ("annotation", "ApiController", "")}
    assert got["OrderDto"] == {"technique/dto": ("name", "OrderDto", "")}
    assert got["Order"] == {
        "donnees/personnelles": ("field", "Email", ""),
        "technique/domaine": ("path", "src/Domain/Order.cs", ""),
    }
    assert got["Customer"] == {"technique/domaine": ("path", "src/Domain/Customer.cs", "")}


def test_match_all_exige_toutes_les_conditions(tmp_path: Path) -> None:
    rule = _rule(match="all", when={"name": ["*Controller"], "annotation": ["ApiController"]})
    assert set(_tags(apply_tag_rules(_sources(tmp_path), [rule]))) == {"HealthController"}
    rule = _rule(when={"name": ["*Controller"], "annotation": ["ApiController"]})
    assert "OrdersController" in _tags(apply_tag_rules(_sources(tmp_path), [rule]))


def test_regle_desactivee_ne_pose_rien(tmp_path: Path) -> None:
    sources = _sources(tmp_path)
    assert _tags(apply_tag_rules(sources, [_rule(when=CONTROLLERS, enabled=False)])) == {}
    assert _tags(apply_tag_rules(sources, [])) == {}


def test_chaine_qui_traverse_deux_sources(tmp_path: Path) -> None:
    rule = _rule(when={"name": ["BaseEntity"]}, tags=["technique/entite"], inherit_tags=True)
    got = _tags(apply_tag_rules(_sources(tmp_path), [rule]))
    assert got["BaseEntity"] == {"technique/entite": ("name", "BaseEntity", "")}
    assert got["Customer"] == {"technique/entite": ("", "", "BaseEntity")}


def test_tag_transmis_par_la_mere_de_la_meme_source_quand_deux_sources_ont_le_meme_id() -> None:
    # Ticket d12754d7 : le même dépôt sur deux branches donne deux `base.schema.yaml`.
    # La fille de `b` hérite du tag par la mère de `b`, pas par celle de `a` (retirée).
    def repo(slug: str) -> SourceEntries:
        def obj(name: str, refs: tuple[SchemaRef, ...] = ()) -> ExplorerObject:
            return ExplorerObject(
                file=f"{name.lower()}.schema.yaml", title=name, kind="class", fields=0,
                origin=f"src/{name}.cs", parser="csharp", badges=(), excluded_by="",
                schema_id=f"{name.lower()}.schema.yaml", refs=refs,
            )  # fmt: skip

        child = obj("Child", (SchemaRef("", "inherits", "base.schema.yaml", ""),))
        return SourceEntries(slug, slug, "git", "", True, [obj("Base"), child], [])

    rule = _rule(when={"name": ["Base"]}, inherit_tags=True)
    tagged = apply_tag_rules([repo("a"), repo("b")], [rule], {("a/base.schema.yaml", "service")})
    got = {(s.slug, o.title): [t.via_title for t in o.tags] for s in tagged for o in s.objects}
    assert got == {
        ("a", "Base"): [],
        ("a", "Child"): [],
        ("b", "Base"): [""],
        ("b", "Child"): ["Base"],
    }


def test_correspondance_directe_prime_sur_l_heritage(tmp_path: Path) -> None:
    rules = [
        _rule("a", when=CONTROLLERS, inherit_tags=True),
        _rule("b", when={"name": ["AdminController"]}),
    ]
    got = _tags(apply_tag_rules(_sources(tmp_path), rules))
    assert got["AdminController"] == {"service": ("name", "AdminController", "")}


def test_cycle_d_heritage_ne_boucle_pas(tmp_path: Path) -> None:
    rule = _rule(when={"name": ["CycleA"]}, inherit_tags=True)
    got = _tags(apply_tag_rules(_sources(tmp_path), [rule]))
    assert got["CycleA"] == {"service": ("name", "CycleA", "")}
    assert got["CycleB"] == {"service": ("", "", "CycleA")}


def test_noms_courts_et_motifs_de_chemin() -> None:
    assert short_name("Microsoft.AspNetCore.Mvc.ControllerBase") == "ControllerBase"
    assert short_name("Repository<Order>") == "Repository"
    assert path_matches("src/Api/X.cs", ("*.cs",)) == "*.cs"
    assert path_matches("src/Api/X.cs", ("src/Api/*",)) == "src/Api/*"
    assert path_matches("src/Api/X.cs", ("*.java",)) is None
    assert path_matches("", ("*",)) is None


@pytest.mark.parametrize(
    ("data", "code"),
    [
        ([], "tag_rule_not_mapping"),
        ({"tags": ["s"], "when": {"name": ["X"]}}, "tag_rule_files_invalid"),
        ({"files": ["*.cs"], "tags": ["s"]}, "tag_rule_conditions_missing"),
        (
            {"files": ["*.cs"], "tags": ["s"], "when": {"color": ["X"]}},
            "tag_rule_condition_unknown",
        ),
        ({"files": ["*.cs"], "tags": ["s"], "when": {"name": []}}, "tag_rule_condition_invalid"),
        ({"files": ["*.cs"], "tags": ["../x"], "when": {"name": ["X"]}}, "tag_rule_tags_invalid"),
        (
            {"files": ["*.cs"], "tags": ["s"], "when": {"name": ["X"]}, "match": "x"},
            "tag_rule_match_invalid",
        ),
        (
            {"files": ["*.cs"], "tags": ["s"], "when": {"name": ["X"]}, "enabled": "oui"},
            "tag_rule_flag_invalid",
        ),
        (
            {"files": ["*.cs"], "tags": ["s"], "when": {"name": ["X"]}, "colour": 1},
            "tag_rule_unknown_key",
        ),
        (
            {"sources": ["oracle"], "tags": ["s"], "when": {"name": ["X"]}},
            "tag_rule_sources_invalid",
        ),
        (
            {"sources": ["snowflake"], "tags": ["s"], "when": {"name": ["/FACT_[/"]}},
            "tag_rule_pattern_invalid",
        ),
        (
            {"sources": ["snowflake"], "tags": ["s"], "when": {"name": ["/(a+)+$/"]}},
            "tag_rule_pattern_invalid",
        ),
    ],
)
def test_regle_invalide(data: object, code: str) -> None:
    rule, errors = parse_rule("r", data)
    assert rule is None and code in errors


def test_regle_invalide_signalee_par_la_validation_sans_casser_l_index(tmp_path: Path) -> None:
    sources = _sources(tmp_path)
    rules_dir = tmp_path / "governance/tag-rules"
    rules_dir.mkdir(parents=True)
    (rules_dir / "ok.yaml").write_text(
        "files: ['*.cs']\nwhen: {inherits: [ControllerBase]}\ntags: [service]\n", encoding="utf-8"
    )
    (rules_dir / "bad.yaml").write_text("files: []\ntags: [service]\n", encoding="utf-8")
    (rules_dir / "broken.yaml").write_text("files: [\n", encoding="utf-8")
    files = {f.rel: f for f in read_tag_rules(tmp_path)}
    assert files["governance/tag-rules/ok.yaml"].rule is not None
    assert files["governance/tag-rules/broken.yaml"].errors == ("tag_rule_unreadable",)
    findings = {(f.path, f.message_code) for f in GovernanceRule().check(tmp_path)}
    assert ("governance/tag-rules/bad.yaml", "tag_rule_files_invalid") in findings
    assert ("governance/tag-rules/broken.yaml", "tag_rule_unreadable") in findings
    active = [f.rule for f in files.values() if f.rule]
    assert set(_tags(apply_tag_rules(sources, active))) == {"OrdersController"}


# --- API ---------------------------------------------------------------------------


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


@pytest.fixture
def no_builtin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutralise les règles fournies par Ossie : les tests d'API ci-dessous
    vérifient le mécanisme des règles de l'espace, isolément."""
    import ossie_studio.api.tag_rules as api_rules
    import ossie_studio.governance.builtin_tag_rules as builtin

    monkeypatch.setattr(builtin, "builtin_rules", lambda: ())
    monkeypatch.setattr(api_rules, "builtin_rules", lambda: ())


async def test_api_regle_cree_les_tags_et_l_explorateur_les_montre(
    sp: ApiSpace, app: FastAPI, no_builtin: None
) -> None:
    await forge_collect(app, sp, _files())
    explorer = f"{sp.base}/raw-explorer/app/folder"
    r = await sp.client.get(explorer, params={"path": "src/Api"})
    assert r.status_code == 200, r.text
    assert all(o["tags"] == [] for o in r.json()["objects"])

    body = {
        "name": "Contrôleurs",
        "files": ["*.cs"],
        "when": {"inherits": ["ControllerBase"]},
        "tags": ["Technique/Service"],
        "inherit_tags": True,
    }
    r = await sp.client.put(f"{sp.base}/governance/tag-rules/controllers", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["created_tags"] == ["technique/service"]
    tags = await sp.client.get(f"{sp.base}/governance/tags")
    assert "technique/service" in {t["id"] for t in tags.json()["tags"]}

    # Sans recollecter : la règle est dans le brouillon, l'index se reconstruit.
    r = await sp.client.get(explorer, params={"path": "src/Api"})
    by_title = {o["title"]: o["tags"] for o in r.json()["objects"]}
    assert [t["tag"] for t in by_title["OrdersController"]] == ["technique/service"]
    assert by_title["AdminController"][0]["via_title"] == "OrdersController"
    assert by_title["AdminController"][0]["rule_name"] == "Contrôleurs"
    assert by_title["HealthController"] == []

    detail = await sp.client.get(
        f"{sp.base}/raw-explorer/app/object", params={"file": "orderscontroller.schema.yaml"}
    )
    assert detail.json()["tags"][0]["value"] == "Microsoft.AspNetCore.Mvc.ControllerBase"

    # Réenregistrer ne recrée pas le tag ; désactiver retire les tags affichés.
    r = await sp.client.put(
        f"{sp.base}/governance/tag-rules/controllers", json={**body, "enabled": False}
    )
    assert r.json()["created_tags"] == []
    r = await sp.client.get(explorer, params={"path": "src/Api"})
    assert all(o["tags"] == [] for o in r.json()["objects"])

    listing = await sp.client.get(f"{sp.base}/governance/tag-rules")
    rule = listing.json()["rules"][0]
    assert rule["id"] == "controllers" and rule["rule"]["enabled"] is False
    assert yaml.safe_dump(rule["rule"])  # sérialisable tel quel


async def test_api_regle_invalide_et_suppression(sp: ApiSpace, no_builtin: None) -> None:
    url = f"{sp.base}/governance/tag-rules"
    r = await sp.client.put(f"{url}/x", json={"files": [], "tags": ["s"], "when": {"name": ["X"]}})
    assert r.status_code == 400
    assert r.json()["error"] == "tag_rule_invalid"
    assert "tag_rule_files_invalid" in r.json()["error_args"]["fields"]
    r = await sp.client.put(
        f"{url}/Bad..Id", json={"files": ["*"], "tags": ["s"], "when": {"name": ["X"]}}
    )
    assert r.status_code == 400
    assert (await sp.client.delete(f"{url}/absent")).status_code == 404
    ok = {"files": ["*.cs"], "tags": ["s"], "when": {"name": ["X"]}}
    assert (await sp.client.put(f"{url}/x", json=ok)).status_code == 200
    assert (await sp.client.delete(f"{url}/x")).status_code == 204
    assert (await sp.client.get(url)).json()["rules"] == []


# --- Créer ne remplace jamais (ticket d86cb6ef) ------------------------------------


async def test_api_creation_sur_un_id_pris_refusee_sans_rien_ecrire(
    sp: ApiSpace, no_builtin: None
) -> None:
    url = f"{sp.base}/governance/tag-rules"
    first = {"name": "Essai", "files": ["*.cs"], "tags": ["a"], "when": {"name": ["A"]}}
    # Identifiant libre : même corps qu'un enregistrement sans le drapeau.
    r = await sp.client.put(f"{url}/essai", params={"create": "true"}, json=first)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == "essai" and r.json()["created_tags"] == ["a"]
    assert r.json()["path"] == "governance/tag-rules/essai.yaml"

    other = {"name": "Autre", "files": ["*.java"], "tags": ["b"], "when": {"name": ["B"]}}
    r = await sp.client.put(f"{url}/essai", params={"create": "true"}, json=other)
    assert r.status_code == 409, r.text
    assert r.json() == {"error": "tag_rule_id_taken", "error_args": {"rule_id": "essai"}}
    # Rien n'est écrit : ni la règle, ni le tag que la règle refusée citait.
    (kept,) = (await sp.client.get(url)).json()["rules"]
    assert kept["rule"]["name"] == "Essai" and kept["rule"]["tags"] == ["a"]
    tags = {t["id"] for t in (await sp.client.get(f"{sp.base}/governance/tags")).json()["tags"]}
    assert "a" in tags and "b" not in tags


async def test_api_modification_sans_drapeau_remplace_toujours(
    sp: ApiSpace, no_builtin: None
) -> None:
    """Le crayon et « Activer / Désactiver » renvoient la règle entière par la même
    route, sans le drapeau : inchangés."""
    url = f"{sp.base}/governance/tag-rules"
    body = {"name": "Essai", "files": ["*.cs"], "tags": ["a"], "when": {"name": ["A"]}}
    assert (await sp.client.put(f"{url}/essai", json=body)).status_code == 200
    r = await sp.client.put(f"{url}/essai", json={**body, "enabled": False})
    assert r.status_code == 200, r.text
    r = await sp.client.put(
        f"{url}/essai", params={"create": "false"}, json={**body, "name": "Renommée"}
    )
    assert r.status_code == 200, r.text
    (kept,) = (await sp.client.get(url)).json()["rules"]
    assert kept["rule"]["name"] == "Renommée" and kept["rule"]["enabled"] is True


async def test_api_creation_refusee_sur_une_regle_publiee_ou_un_fichier_illisible(
    sp: ApiSpace, no_builtin: None
) -> None:
    """L'identifiant est pris dès que le fichier existe dans la branche vue, même
    hors du brouillon (posé par quelqu'un d'autre) et même s'il ne se lit pas."""
    forge_edit(
        sp,
        {
            "governance/tag-rules/publiee.yaml": yaml.safe_dump(
                {"id": "publiee", "files": ["*.cs"], "tags": ["a"], "when": {"name": ["A"]}}
            ),
            "governance/tag-rules/cassee.yaml": "ceci: [n'est pas: une règle",
        },
    )
    url = f"{sp.base}/governance/tag-rules"
    body = {"files": ["*.java"], "tags": ["b"], "when": {"name": ["B"]}}
    for rule_id in ("publiee", "cassee"):
        r = await sp.client.put(f"{url}/{rule_id}", params={"create": "true"}, json=body)
        assert r.status_code == 409, r.text
        assert r.json()["error_args"] == {"rule_id": rule_id}
    by_id = {x["id"]: x for x in (await sp.client.get(url)).json()["rules"]}
    assert by_id["publiee"]["rule"]["files"] == ["*.cs"]
    assert by_id["cassee"]["rule"] is None


async def test_api_creation_sur_l_id_d_une_regle_fournie_ou_invalide(sp: ApiSpace) -> None:
    url = f"{sp.base}/governance/tag-rules"
    body = {"files": ["*.cs"], "tags": ["s"], "when": {"name": ["X"]}}
    r = await sp.client.put(
        f"{url}/ossie-csharp-aspnet-controllers", params={"create": "true"}, json=body
    )
    assert r.status_code == 409, r.text
    assert r.json() == {
        "error": "tag_rule_id_taken",
        "error_args": {"rule_id": "ossie-csharp-aspnet-controllers"},
    }
    # Préfixe réservé sans règle fournie de ce nom, majuscules, espaces : l'identifiant
    # reste refusé pour ce qu'il est, pas pour une collision.
    for bad in ("ossie-perso", "Essai", "mon essai"):
        r = await sp.client.put(f"{url}/{bad}", params={"create": "true"}, json=body)
        assert r.status_code == 400 and r.json()["error"] == "tag_rule_invalid", r.text
    assert all(x["builtin"] for x in (await sp.client.get(url)).json()["rules"])


async def test_api_decompte_et_apercu_sur_l_index(
    sp: ApiSpace, app: FastAPI, no_builtin: None
) -> None:
    await forge_collect(app, sp, _files())
    explorer = f"{sp.base}/raw-explorer/tag-rules"
    body = {
        "name": "Contrôleurs",
        "files": ["*.cs"],
        "when": {"inherits": ["ControllerBase"]},
        "tags": ["service"],
        "inherit_tags": True,
    }
    # Aperçu avant enregistrement : rien n'est écrit, la règle s'applique seule.
    r = await sp.client.post(f"{explorer}/preview", json=body)
    assert r.status_code == 200, r.text
    preview = r.json()
    assert preview["objects"] == 3 and preview["inherited"] == 2
    first = {e["title"]: e for e in preview["examples"]}["OrdersController"]
    assert first["folder"] == "src/Api" and first["inherited"] is False
    assert (await sp.client.get(f"{explorer}/usage")).json()["rules"] == {}
    # Aucun objet reconnu : zéro, sans erreur.
    r = await sp.client.post(f"{explorer}/preview", json={**body, "when": {"name": ["Nope*"]}})
    assert r.json() == {"objects": 0, "inherited": 0, "examples": []}
    r = await sp.client.post(f"{explorer}/preview", json={**body, "files": []})
    assert r.status_code == 400 and r.json()["error"] == "tag_rule_invalid"

    await sp.client.put(f"{sp.base}/governance/tag-rules/ctrl", json=body)
    usage = (await sp.client.get(f"{explorer}/usage")).json()["rules"]
    assert usage["ctrl"]["objects"] == 3 and usage["ctrl"]["inherited"] == 2
    # Aperçu d'une modification de la règle enregistrée : les anciens tags ne
    # survivent pas (seuls ceux de la règle modifiée comptent).
    r = await sp.client.post(f"{explorer}/preview", json={**body, "inherit_tags": False})
    assert r.json()["objects"] == 1


# --- Retraits ------------------------------------------------------------------------


def _removal(title: str, tag: str = "service") -> tuple[str, str]:
    return (f"app/{title.lower()}.schema.yaml", tag)


def _removed(sources: list[SourceEntries]) -> dict[str, set[str]]:
    return {
        o.title: {t.tag for t in o.removed_tags}
        for s in sources
        for o in s.objects
        if o.removed_tags
    }


def test_retrait_sur_la_mere_retire_aux_derivees(tmp_path: Path) -> None:
    rule = _rule(when=CONTROLLERS, inherit_tags=True)
    tagged = apply_tag_rules(_sources(tmp_path), [rule], {_removal("OrdersController")})
    assert not {"OrdersController", "AdminController", "SuperAdminController"} & set(_tags(tagged))
    # Seule la classe d'où le tag a été retiré le montre comme « retiré ».
    assert _removed(tagged) == {"OrdersController": {"service"}}


def test_retrait_sur_la_mere_une_derivee_qui_correspond_elle_meme_garde_le_tag(
    tmp_path: Path,
) -> None:
    rules = [
        _rule("a", when=CONTROLLERS, inherit_tags=True),
        _rule("b", when={"name": ["SuperAdminController"]}),
    ]
    got = _tags(apply_tag_rules(_sources(tmp_path), rules, {_removal("OrdersController")}))
    assert got == {"SuperAdminController": {"service": ("name", "SuperAdminController", "")}}


def test_retrait_sur_une_fille_vaut_pour_elle_et_ses_descendantes(tmp_path: Path) -> None:
    rule = _rule(when=CONTROLLERS, inherit_tags=True)
    tagged = apply_tag_rules(_sources(tmp_path), [rule], {_removal("AdminController")})
    assert set(_tags(tagged)) == {"OrdersController"}
    assert _removed(tagged) == {"AdminController": {"service"}}


def test_decompte_des_derivees_qui_perdront_le_tag(tmp_path: Path) -> None:
    from ossie_studio.sources.explorer_tags import dependents_losing, index_removals

    tagged = apply_tag_rules(_sources(tmp_path), [_rule(when=CONTROLLERS, inherit_tags=True)])
    assert dependents_losing(tagged, "app/orderscontroller.schema.yaml", "service") == 2
    assert dependents_losing(tagged, "app/admincontroller.schema.yaml", "service") == 1
    assert dependents_losing(tagged, "app/superadmincontroller.schema.yaml", "service") == 0
    removed = apply_tag_rules(tagged, [_rule(when=CONTROLLERS)], {_removal("OrdersController")})
    assert index_removals(removed) == {_removal("OrdersController")}


def test_fichier_des_retraits(tmp_path: Path) -> None:
    from ossie_studio.governance.tag_rules import (
        TagRemoval,
        read_tag_removals,
        removal_errors,
        write_tag_removals,
    )

    write_tag_removals(tmp_path, [TagRemoval("app/a.schema.yaml", "service", "A")] * 2)
    assert read_tag_removals(tmp_path) == [TagRemoval("app/a.schema.yaml", "service", "A")]
    assert removal_errors(tmp_path) == []
    write_tag_removals(tmp_path, [])
    assert not (tmp_path / "governance/tag-removals.yaml").exists()
    (tmp_path / "governance").mkdir(exist_ok=True)
    (tmp_path / "governance/tag-removals.yaml").write_text("removals: [{tag: x}]\n")
    assert read_tag_removals(tmp_path) == []
    assert removal_errors(tmp_path) == ["tag_removals_invalid"]


async def test_api_retrait_memorise_transmis_et_annulable(
    sp: ApiSpace, app: FastAPI, no_builtin: None
) -> None:
    await forge_collect(app, sp, _files())
    rule = {
        "name": "Contrôleurs",
        "files": ["*.cs"],
        "when": {"inherits": ["ControllerBase"]},
        "tags": ["service"],
        "inherit_tags": True,
    }
    await sp.client.put(f"{sp.base}/governance/tag-rules/ctrl", json=rule)
    detail_url = f"{sp.base}/raw-explorer/app/object"
    detail = (
        await sp.client.get(detail_url, params={"file": "orderscontroller.schema.yaml"})
    ).json()
    assert detail["tag_dependents"] == {"service": 2}

    removal = {
        "object": "app/orderscontroller.schema.yaml",
        "tag": "service",
        "title": "OrdersController",
    }
    url = f"{sp.base}/governance/tag-removals"
    assert (await sp.client.post(url, json=removal)).status_code == 200
    assert (await sp.client.post(url, json=removal)).status_code == 200  # idempotent
    assert len((await sp.client.get(url)).json()["removals"]) == 1

    folder = await sp.client.get(f"{sp.base}/raw-explorer/app/folder", params={"path": "src/Api"})
    assert all(o["tags"] == [] for o in folder.json()["objects"])
    detail = (
        await sp.client.get(detail_url, params={"file": "orderscontroller.schema.yaml"})
    ).json()
    assert [t["tag"] for t in detail["removed_tags"]] == ["service"]
    # Une nouvelle collecte (nouveau commit de la source) ne remet pas le tag.
    changed = {"sources/app/raw/order.schema.yaml": _schema("Order", description="modifié")}
    await store_raw(app, sp.space_id, changed)
    folder = await sp.client.get(f"{sp.base}/raw-explorer/app/folder", params={"path": "src/Api"})
    assert all(o["tags"] == [] for o in folder.json()["objects"])
    usage = (await sp.client.get(f"{sp.base}/raw-explorer/tag-rules/usage")).json()["rules"]
    assert "ctrl" not in usage

    assert (await sp.client.post(f"{url}/restore", json=removal)).status_code == 200
    assert (await sp.client.post(f"{url}/restore", json=removal)).status_code == 200
    folder = await sp.client.get(f"{sp.base}/raw-explorer/app/folder", params={"path": "src/Api"})
    tagged = {o["title"] for o in folder.json()["objects"] if o["tags"]}
    assert tagged == {"OrdersController", "AdminController", "SuperAdminController"}
    bad = {"object": "pas-de-source", "tag": "service"}
    assert (await sp.client.post(url, json=bad)).status_code == 400


async def test_sans_droit_de_gouvernance_refus_explicite(sp: ApiSpace, app: FastAPI) -> None:
    await create_plain_user(app, "simple@example.org", "mot-de-passe-simple")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as other:
        await login(other, "simple@example.org", "mot-de-passe-simple")
        removal = {"object": "app/a.schema.yaml", "tag": "service"}
        r = await other.post(f"{sp.base}/governance/tag-removals", json=removal)
        assert r.status_code == 403
        rule = {"files": ["*.cs"], "tags": ["s"], "when": {"name": ["X"]}}
        r = await other.put(f"{sp.base}/governance/tag-rules/x", json=rule)
        assert r.status_code == 403


# --- Règles fournies par Ossie --------------------------------------------------------


def test_regles_fournies_toutes_valides_et_prefixees() -> None:
    from ossie_studio.governance.builtin_tag_rules import builtin_rules

    rules = builtin_rules()
    assert len(rules) > 20
    assert all(r.id.startswith("ossie-") and r.enabled for r in rules)
    assert len({r.id for r in rules}) == len(rules)


def test_regles_fournies_sur_le_jeu_de_test(tmp_path: Path) -> None:
    from ossie_studio.governance.builtin_tag_rules import builtin_rules

    got = _tags(apply_tag_rules(_sources(tmp_path), builtin_rules()))
    assert "technique/service" in got["OrdersController"]
    assert got["AdminController"]["technique/service"][2] == "OrdersController"
    assert "technique/service" in got["HealthController"]  # [ApiController]
    assert "technique/dto" in got["OrderDto"]
    assert got["Order"]["donnees/personnelles/contact"] == ("field", "Email", "")


def test_champs_sans_casse_et_condition_de_nature(tmp_path: Path) -> None:
    rules = [
        _rule("a", when={"field": ["EMAIL"]}, tags=["contact"]),
        _rule("b", files=["*"], when={"kind": ["class"]}, tags=["classe"]),
    ]
    got = _tags(apply_tag_rules(_sources(tmp_path), rules))
    assert got["Order"]["contact"] == ("field", "Email", "")
    assert got["BaseEntity"]["classe"] == ("kind", "class", "")


def test_id_reserve_aux_regles_fournies() -> None:
    rule, errors = parse_rule(
        "ossie-maison", {"files": ["*.cs"], "tags": ["s"], "when": {"name": ["X"]}}
    )
    assert rule is None and "tag_rule_id_reserved" in errors


async def test_api_regles_fournies_listees_et_desactivables(sp: ApiSpace, app: FastAPI) -> None:
    await forge_collect(app, sp, _files())
    rules = (await sp.client.get(f"{sp.base}/governance/tag-rules")).json()["rules"]
    provided = {r["id"]: r for r in rules if r["builtin"]}
    ctrl = provided["ossie-csharp-aspnet-controllers"]
    assert ctrl["rule"]["enabled"] is True and ctrl["path"] == ""

    folder_url = f"{sp.base}/raw-explorer/app/folder"
    folder = await sp.client.get(folder_url, params={"path": "src/Api"})
    tags = {o["title"]: [t["rule"] for t in o["tags"]] for o in folder.json()["objects"]}
    assert "ossie-csharp-aspnet-controllers" in tags["OrdersController"]

    state = f"{sp.base}/governance/tag-rules/ossie-csharp-aspnet-controllers/state"
    r = await sp.client.put(state, json={"enabled": False})
    assert r.status_code == 200, r.text
    assert "technique/service" in r.json()["created_tags"]  # tags des règles actives
    folder = await sp.client.get(folder_url, params={"path": "src/Api"})
    tags = {o["title"]: [t["rule"] for t in o["tags"]] for o in folder.json()["objects"]}
    assert "ossie-csharp-aspnet-controllers" not in tags["OrdersController"]
    rules = (await sp.client.get(f"{sp.base}/governance/tag-rules")).json()["rules"]
    ctrl = next(r for r in rules if r["id"] == "ossie-csharp-aspnet-controllers")
    assert ctrl["rule"]["enabled"] is False

    assert (await sp.client.put(state, json={"enabled": True})).status_code == 200
    absent = f"{sp.base}/governance/tag-rules/ossie-inconnue/state"
    assert (await sp.client.put(absent, json={"enabled": False})).status_code == 404
    rule = {"files": ["*.cs"], "tags": ["s"], "when": {"name": ["X"]}}
    r = await sp.client.put(f"{sp.base}/governance/tag-rules/ossie-perso", json=rule)
    assert r.status_code == 400


# --- Sources de base de données et expressions régulières (39e009e0) ----------


def _sql_file(name: str) -> str:
    # Nom de fichier distinct pour FACT_parcel et FACT_PARCEL (casse).
    return f"carrier-{name.lower()}{'-min' if name != name.upper() else ''}.schema.yaml"


def _sql_schema(name: str, kind: str = "table") -> str:
    return dump_schema(
        {
            "$id": _sql_file(name),
            "title": name,
            "type": "object",
            "x-kind": kind,
            "properties": {"ID": {"type": "string"}},
        }
    )


def _with_snowflake(tmp_path: Path) -> list[SourceEntries]:
    files = _files()
    files["sources/app/raw/fact_parcel.schema.yaml"] = _schema("FACT_PARCEL")  # classe C# homonyme
    raw = "sources/dwh/raw"
    files["sources/dwh/manifest.yaml"] = _manifest("dwh", "snowflake", database="DB")
    names = {
        "FACT_PARCEL": "table",
        "FACT_X": "table",
        "FACT_parcel": "table",
        "XFACT_PARCEL": "table",
        "FACT_V": "view",
        "DIM_ACCOUNT": "table",
    }
    for name, kind in names.items():
        files[f"{raw}/{_sql_file(name)}"] = _sql_schema(name, kind)
    files[f"{raw}/manifest-snowflake.yaml"] = _tech(
        {f"CARRIER.{n}": ([_sql_file(n)], "snowflake") for n in names}
    )
    for rel, text in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return [collect_source_entries(tmp_path, slug) for slug in ("app", "lib", "dwh")]


def test_regle_sur_les_tables_snowflake_par_expression_reguliere(tmp_path: Path) -> None:
    rule, errors = parse_rule(
        "datamart-faits",
        {
            "sources": ["snowflake"],
            "when": {"name": ["/FACT_[A-Z]+/"], "kind": ["table"]},
            "match": "all",
            "tags": ["datamart/fait"],
        },
    )
    assert rule is not None, errors
    tagged = {
        o.title
        for s in apply_tag_rules(_with_snowflake(tmp_path), [rule])
        for o in s.objects
        if o.tags
    }
    # Ni FACT_parcel (casse), ni XFACT_ (nom entier), ni la vue, ni la classe C#.
    assert tagged == {"FACT_PARCEL", "FACT_X"}


def test_sources_et_fichiers_se_combinent_en_et(tmp_path: Path) -> None:
    rule, _ = parse_rule(
        "r",
        {"sources": ["snowflake"], "files": ["*.cs"], "when": {"name": ["FACT_*"]}, "tags": ["t"]},
    )
    assert rule is not None
    sources = apply_tag_rules(_with_snowflake(tmp_path), [rule])
    assert not any(o.tags for s in sources for o in s.objects)


def test_regle_existante_sans_sources_inchangee(tmp_path: Path) -> None:
    rule = _rule(when={"name": ["*Controller"]})
    assert rule.sources == ()
    tagged = {
        o.title
        for s in apply_tag_rules(_with_snowflake(tmp_path), [rule])
        for o in s.objects
        if o.tags
    }
    assert "FACT_PARCEL" not in tagged and "OrdersController" in tagged


def test_motifs_glob_et_regex() -> None:
    assert pattern_matches("FACT_PARCEL", "/FACT_[A-Z]+/")
    assert not pattern_matches("FACT_", "/FACT_[A-Z]+/")
    assert not pattern_matches("XFACT_A", "/FACT_[A-Z]+/")
    assert pattern_matches("customer_email", "/.*EMAIL/", fold=True)
    assert pattern_matches("FACT_A", "FACT_*") and not pattern_matches("fact_a", "FACT_*")
    assert path_matches("src/Api/X.cs", ("/src/.*\\.cs/",)) == "/src/.*\\.cs/"
    assert is_valid_pattern("*.cs") and is_valid_pattern("/(FACT|FCT)_[A-Z]{2,}/")
    assert not is_valid_pattern("/(a+)+$/") and not is_valid_pattern("/" + "a" * 201 + "/")


# --- Expressions à retour arrière explosif (ticket a25d5ee4) ------------------------

# Les trois motifs du ticket, et les autres familles qui font exploser le moteur `re`
# sur un texte de 512 caractères qui ne correspond pas : alternatives qui se recouvrent
# sous une répétition, répétitions imbriquées à travers deux groupes, répétition d'un
# élément facultatif, plus de deux répétitions larges qui lisent les mêmes caractères.
CATASTROPHIC = [
    r"/(.|\w)+_dto/",
    r"/(a|aa)+b/",
    r"/(_|__)+x/",
    r"/((a+))+b/",
    r"/(?:a?){30}a{30}/",
    r"/.*_.*_.*_.*x/",
    r"/\w*\w*\w*x/",
    # Ambigu seulement sans la casse (critère 6).
    r"/(ab|AB)+c/",
    # La forme déroulée de `(?:a?){30}` : trente façons de plus, en chaîne.
    "/" + "a?" * 30 + "a{30}/",
    # Un intervalle de lettres grecques, que `\w` lit aussi.
    "/([\u03b1-\u03b4]|\\w\\w)+z/",
    r"/\w+_\w+_\w+x/",
    # Trois `\w+` séparés par des `\s*` facultatifs : une seule chaîne.
    r"/\w+\s*\w+\s*\w+x/",
]
# Textes qui ne correspondent pas : c'est l'échec qui déclenche le retour arrière.
_HOSTILE = ["a" * 511 + "-", "_" * 511 + "-", "ab" * 255 + "--", "\u03b1" * 511 + "-"]


@pytest.mark.parametrize("pattern", CATASTROPHIC)
def test_motif_a_retour_arriere_explosif_evalue_en_temps_lineaire(pattern: str) -> None:
    """Décision de Gael (ticket a25d5ee4) : moteur RE2, sans retour arrière. Un motif qui
    figeait `re` s'évalue en moins de 50 ms sur un texte hostile de 512 caractères, avec
    ou sans la casse — qu'il soit accepté ou refusé par la garde des quantificateurs
    imbriqués, gardée (`(a+)+`)."""
    from tests.test_import_contracts import deadline

    with deadline(5):
        started = time.perf_counter()
        for text in _HOSTILE:
            assert not pattern_matches(text, pattern)
            assert not pattern_matches(text, pattern, fold=True)
            assert path_matches(text, (pattern,)) is None
        assert time.perf_counter() - started < 0.05 * len(_HOSTILE)


def test_motifs_du_ticket_acceptes_avec_leur_sens() -> None:
    """Les trois motifs du ticket, refusés par l'ancienne analyse heuristique, sont
    acceptés sous RE2 (ils n'y explosent plus) et gardent leur sens."""
    cases = {r"/(.|\w)+_dto/": "user_dto", r"/(a|aa)+b/": "aaab", r"/(_|__)+x/": "___x"}
    for pattern, text in cases.items():
        assert is_valid_pattern(pattern), pattern
        data = {"files": ["*.cs"], "tags": ["t"], "when": {"name": [pattern]}}
        _rule, errors = parse_rule("r", data)
        assert errors == [], pattern
        assert pattern_matches(text, pattern) and not pattern_matches(text + "-", pattern)


# Constructions que `re` accepte et que RE2 ne sait pas compiler (pas de retour arrière) :
# référence arrière, regards avant et arrière, groupe atomique, quantificateur possessif,
# `\Z`, répétition au-delà de 1 000.
UNSUPPORTED = [
    r"/(\w)\1/",
    r"/(?P<x>a)(?P=x)/",
    r"/(?<=a)b/",
    r"/(?<!a)b/",
    r"/a(?=b)\w/",
    r"/a(?!b)\w/",
    r"/(?>a+)b/",
    r"/a++b/",
    r"/a\Z/",
    r"/a{1,1001}/",
]


@pytest.mark.parametrize("pattern", UNSUPPORTED)
def test_motif_que_re2_ne_compile_pas_refuse(pattern: str) -> None:
    """Décision de Gael (ticket a25d5ee4) : refusé à l'enregistrement par le code de la
    règle (`tag_rule_pattern_invalid`, en condition comme en motif de fichiers), et une
    règle déjà écrite avec lui ne correspond jamais."""
    import re

    re.compile(pattern[1:-1])  # lisible par `re` : c'est bien RE2 qui le refuse
    assert not is_valid_pattern(pattern)
    for data in ({"when": {"name": [pattern]}}, {"files": [pattern], "when": {"kind": ["*"]}}):
        _rule, errors = parse_rule("r", {"files": ["*.cs"], "tags": ["t"], **data})
        assert "tag_rule_pattern_invalid" in errors
    assert not pattern_matches("aab", pattern) and path_matches("aab", (pattern,)) is None


def test_motif_sans_la_casse_et_classes_de_caracteres_sous_re2() -> None:
    """`fold=True` passe par RE2 sans la casse. Sous RE2, `\\w`, `\\d`, `\\s` ne lisent que
    l'ASCII (changement assumé, annoncé) ; une lettre accentuée s'écrit `\\pL`."""
    assert pattern_matches("FACT_PARCEL", "/fact_[a-z]+/", fold=True)
    assert not pattern_matches("FACT_PARCEL", "/fact_[a-z]+/")
    assert pattern_matches("aBabC", "/(ab|AB)+c/", fold=True)
    assert not pattern_matches("café", r"/\w+/")
    assert pattern_matches("café", r"/\pL+/")
    assert pattern_matches("CAFÉ_X", r"/\pL+_x/", fold=True)


LEGITIMATE = [
    r"/FACT_[A-Z]+/",
    r"/(?P<nom>[A-Za-z0-9_]+?)_HK/",
    r"/(Get|Set)Handler/",
    r"/(FACT|FCT)_[A-Z]{2,}/",
    r"/.*EMAIL/",
    r"/src/.*\.cs/",
    r"/.*Service.*/",
    r"/[A-Z][a-z]+(Dto|DTO)/",
    r"/(\w|-)+_v[0-9]+/",
    r"/[a-z]+_[a-z]+_id/",
    # Trois répétitions, séparées par un caractère qu'elles ne lisent pas : linéaire.
    r"/[A-Z]+_[A-Z]+_[A-Z]+/",
    "/" + "a?" * 8 + "a{8}/",
    r"/\w+\s+\w+/",
    r"/\d+\s*[a-z]+/",
    r"/.*Generated.*/",
]


@pytest.mark.parametrize("pattern", LEGITIMATE)
def test_motif_legitime_toujours_accepte(pattern: str) -> None:
    """Critère 4 : accepté, avec son sens, et évalué vite sur un texte hostile."""
    from tests.test_import_contracts import deadline

    assert is_valid_pattern(pattern)
    with deadline(5):
        started = time.perf_counter()
        for text in _HOSTILE:
            pattern_matches(text, pattern, fold=True)
        assert time.perf_counter() - started < 0.05 * len(_HOSTILE)
    assert pattern_matches("FACT_PARCEL", r"/FACT_[A-Z]+/")
    assert pattern_matches("GetHandler", r"/(Get|Set)Handler/")
    assert not pattern_matches("PutHandler", r"/(Get|Set)Handler/")
    assert pattern_matches("customer_email", r"/.*EMAIL/", fold=True)


# --- Sources de type salesforce (ticket bfd576fb) ---------------------------------------


def _sobject(name: str) -> str:
    return dump_schema(
        {
            "$id": f"{name.lower()}.schema.yaml",
            "title": name,
            "type": "object",
            "x-kind": "sobject",
            "properties": {"Id": {"type": "string"}},
        }
    )


def _with_salesforce(tmp_path: Path) -> list[SourceEntries]:
    """`app` : un dépôt SFDX (source git) qui décrit `Facture__c` ; `org` : une org
    collectée (source salesforce) avec `Facture__c`, `Account` et `AccountHistory`."""
    files = _files()
    files["sources/app/raw/facture__c.schema.yaml"] = _sobject("Facture__c")
    files["sources/app/raw/manifest-sfdx.yaml"] = _tech(
        {
            "force-app/main/default/objects/Facture__c/Facture__c.object-meta.xml": (
                ["facture__c.schema.yaml"],
                "sfdx",
            )
        }
    )
    files["sources/org/manifest.yaml"] = _manifest("org", "salesforce")
    names = ("Facture__c", "Account", "AccountHistory")
    for name in names:
        files[f"sources/org/raw/{name.lower()}.schema.yaml"] = _sobject(name)
    files["sources/org/raw/manifest-salesforce.yaml"] = _tech(
        {name: ([f"{name.lower()}.schema.yaml"], "salesforce") for name in names}
    )
    for rel, text in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return [collect_source_entries(tmp_path, slug) for slug in ("app", "lib", "org")]


def _tagged(sources: list[SourceEntries]) -> set[tuple[str, str]]:
    return {(s.slug, o.title) for s in sources for o in s.objects if o.tags}


def test_regle_sur_les_objets_d_une_org_salesforce(tmp_path: Path) -> None:
    rule, errors = parse_rule(
        "objets-personnalises",
        {"sources": ["salesforce"], "when": {"name": ["/.*__c$/"]}, "tags": ["sf/perso"]},
    )
    assert rule is not None, errors
    # L'objet de même nom décrit dans le dépôt SFDX (source git) n'est pas visé.
    assert _tagged(apply_tag_rules(_with_salesforce(tmp_path), [rule])) == {("org", "Facture__c")}


def test_objets_salesforce_des_deux_origines(tmp_path: Path) -> None:
    rule, errors = parse_rule(
        "objets-salesforce",
        {"sources": ["git", "salesforce"], "when": {"kind": ["sobject"]}, "tags": ["sf/objet"]},
    )
    assert rule is not None, errors
    assert _tagged(apply_tag_rules(_with_salesforce(tmp_path), [rule])) == {
        ("app", "Facture__c"),
        ("org", "Facture__c"),
        ("org", "Account"),
        ("org", "AccountHistory"),
    }


def test_type_de_source_inconnu_toujours_refuse() -> None:
    rule, errors = parse_rule("r", {"sources": ["mongodb"], "tags": ["s"], "when": {"name": ["X"]}})
    assert rule is None and "tag_rule_sources_invalid" in errors
