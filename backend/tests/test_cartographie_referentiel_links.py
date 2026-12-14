"""Lier des propriétés d'un type de cartographie à un référentiel (ticket 43478978).

Décisions de Gael (28/11) : le lien se déclare dans `<slug>.extend.yaml` à côté du
type ; un référentiel porte des tags libres ; une valeur absente du référentiel est
refusée à l'écran et par l'agent, signalée sur un objet déjà enregistré, et, à
l'import, la ligne est taguée et la personne peut la refuser."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.display import (
    DisplayRule,
    check_rules,
    display_section,
    kept_display,
    parse_display,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.import_target import target_of
from ossie_studio.cartographie.model import CartoObject, CartoType
from ossie_studio.cartographie.referentiel_links import (
    ReferentielLink,
    dump_extend,
    parse_extend,
)
from ossie_studio.cartographie.space import (
    delete_type,
    read_cartographie,
    save_links,
    save_object,
    save_type,
)
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.referentiels.model import check_model
from ossie_studio.referentiels.published import summaries
from tests.mcp_helpers import call_tool
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PAYS_MODEL = (
    "title: Pays\ntype: object\nx-key: [code]\nx-tags: [entreprise]\n"
    "required: [code]\nproperties:\n  code:\n    type: string\n  libelle:\n    type: string\n"
)
PAYS_VALUES = [{"code": "DE", "libelle": "Allemagne"}, {"code": "FR", "libelle": "France"}]
SUCCURSALES_MODEL = (
    "title: Succursales\ntype: object\nx-key: [pays, succursale]\nx-tags: [contrainte]\n"
    "required: [pays, succursale]\nproperties:\n  pays:\n    type: string\n"
    "  succursale:\n    type: string\n  niveau:\n    type: integer\n"
)
SUCCURSALES_VALUES = [{"pays": "FR", "succursale": "LILLE"}, {"pays": "FR", "succursale": "PARIS"}]
APP_TYPE = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    "properties:\n  pays:\n    type: string\n  succursale_pays:\n    type: string\n"
    "  succursale:\n    type: string\n  niveau:\n    type: integer\n"
)
LINKS = "referentiels:\n- referentiel: pays\n  proprietes:\n    pays: code\n"


def _files(**extra: str | None) -> dict[str, str | None]:
    files: dict[str, str | None] = {
        "referentiels/pays/modele.schema.yaml": PAYS_MODEL,
        "referentiels/pays/valeurs.json": json.dumps(PAYS_VALUES),
        "referentiels/succursales/modele.schema.yaml": SUCCURSALES_MODEL,
        "referentiels/succursales/valeurs.json": json.dumps(SUCCURSALES_VALUES),
        "cartographie/types/application.schema.yaml": APP_TYPE,
        "cartographie/types/processus.schema.yaml": (
            "title: Processus\nx-archimate: BusinessProcess\ntype: object\n"
        ),
        "cartographie/types/application.extend.yaml": LINKS,
        "cartographie/objets/application/app-01.yaml": (
            "cle: APP-01\ntype: application\nnom: Caisse\nproprietes:\n  pays: FR\n"
        ),
        "cartographie/objets/application/app-02.yaml": (
            "cle: APP-02\ntype: application\nnom: Ancienne\nproprietes:\n  pays: IT\n"
        ),
    }
    files.update(extra)
    return files


def _root(tmp_path: Path, **extra: str | None) -> Path:
    for rel, text in _files(**extra).items():
        target = tmp_path / rel
        if text is None:
            target.unlink(missing_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return tmp_path


def _codes(problems: list[Any]) -> list[tuple[str, str, str]]:
    return sorted((p.path, p.code, p.field) for p in problems)


# --- Tags des référentiels ----------------------------------------------------------------


def test_tags_libres_dans_le_modele(tmp_path: Path) -> None:
    base: dict[str, Any] = {"type": "object", "x-key": ["code"], "required": ["code"]}
    base["properties"] = {"code": {"type": "string"}}
    assert check_model({**base, "x-tags": ["entreprise", "contrainte"]}) == []
    assert [p.code for p in check_model({**base, "x-tags": ["a", "A"]})] == ["tags_duplicate"]
    for bad in ("entreprise", [""], [" x"], ["x" * 41], [1]):
        assert [p.code for p in check_model({**base, "x-tags": bad})] == ["tags_invalid"]
    root = _root(tmp_path)
    tags = {s["name"]: s["tags"] for s in summaries(root)}
    assert tags == {"pays": ["entreprise"], "succursales": ["contrainte"]}


# --- Fichier d'extension --------------------------------------------------------------------


def test_extension_lue_et_ecrite() -> None:
    links = [
        ReferentielLink("succursales", {"succursale_pays": "pays", "succursale": "succursale"})
    ]
    links.append(ReferentielLink("pays", {"pays": "code"}))
    text = dump_extend(links)
    assert text.startswith("referentiels:\n- referentiel: pays\n")
    assert parse_extend(text) == sorted(links, key=lambda link: link.referentiel)
    assert parse_extend("") == []
    for bad in ("- a\n", "referentiels: x\n", "referentiels:\n- referentiel: pays\n"):
        with pytest.raises(CartographieError) as caught:
            parse_extend(bad)
        assert caught.value.code == "type_extend_unreadable"


def test_lecture_signale_liens_casses_et_valeurs_absentes(tmp_path: Path) -> None:
    root = _root(
        tmp_path,
        **{
            "cartographie/types/application.extend.yaml": (
                LINKS + "- referentiel: inconnu\n  proprietes:\n    succursale: code\n"
                "- referentiel: succursales\n  proprietes:\n    niveau: succursale\n"
            ),
            "cartographie/types/fantome.extend.yaml": LINKS,
        },
    )
    space = read_cartographie(root)
    assert set(space.links) == {"application"}
    assert space.referentiels["pays"].tags == ["entreprise"]
    found = [p for p in space.problems if "referentiel" in p.code or "extend" in p.code]
    assert _codes(found) == [
        ("cartographie/objets/application/app-02.yaml", "property_referentiel_unknown", "pays"),
        ("cartographie/types/application.extend.yaml", "referentiel_link_incomplete", "niveau"),
        ("cartographie/types/application.extend.yaml", "referentiel_link_unknown", "succursale"),
        ("cartographie/types/fantome.extend.yaml", "type_extend_orphan", ""),
    ]
    absent = next(p for p in found if p.code == "property_referentiel_unknown")
    assert absent.detail == "pays : IT"


def test_lien_valide_ou_refuse(tmp_path: Path) -> None:
    root = _root(tmp_path)
    composite = ReferentielLink(
        "succursales", {"succursale_pays": "pays", "succursale": "succursale"}
    )
    save_links(root, "application", [ReferentielLink("pays", {"pays": "code"}), composite])
    assert len(read_cartographie(root).links["application"]) == 2
    refusals = {
        "referentiel_link_incomplete": [
            ReferentielLink("succursales", {"succursale": "succursale"})
        ],
        "referentiel_link_type_mismatch": [ReferentielLink("pays", {"niveau": "code"})],
        "referentiel_link_field": [ReferentielLink("pays", {"absente": "code"})],
        "referentiel_link_unknown": [ReferentielLink("inconnu", {"pays": "code"})],
        "referentiel_link_taken": [
            ReferentielLink("pays", {"pays": "code"}),
            ReferentielLink("succursales", {"pays": "pays", "succursale": "succursale"}),
        ],
    }
    for code, links in refusals.items():
        with pytest.raises(CartographieError) as caught:
            save_links(root, "application", links)
        assert caught.value.code == "type_links_invalid"
        assert code in [p.code for p in caught.value.problems], code
    save_links(root, "application", [])
    assert not (root / "cartographie/types/application.extend.yaml").exists()


# --- Écran : valeurs refusées ou signalées --------------------------------------------------


def _app(key: str, name: str = "App", **props: Any) -> CartoObject:
    return CartoObject(key=key, type="application", name=name, properties=props)


def test_valeur_absente_refusee_a_l_ecriture(tmp_path: Path) -> None:
    root = _root(tmp_path)
    save_object(root, _app("APP-03", pays="DE"), create=True)
    save_object(root, _app("APP-04"), create=True)  # propriété vide : rien à vérifier
    with pytest.raises(CartographieError) as caught:
        save_object(root, _app("APP-05", pays="ES"), create=True)
    [problem] = caught.value.problems
    assert (problem.code, problem.field, problem.detail) == (
        "property_referentiel_unknown",
        "pays",
        "pays : ES",
    )
    # Valeur déjà absente, inchangée : l'objet s'enregistre (signalé, pas refusé).
    save_object(root, _app("APP-02", "Renommée", pays="IT"), create=False)
    with pytest.raises(CartographieError):
        save_object(root, _app("APP-02", "Renommée", pays="ES"), create=False)


def test_cle_composee(tmp_path: Path) -> None:
    root = _root(tmp_path)
    save_links(
        root,
        "application",
        [ReferentielLink("succursales", {"succursale_pays": "pays", "succursale": "succursale"})],
    )
    save_object(root, _app("APP-03", succursale_pays="FR", succursale="LILLE"), create=True)
    with pytest.raises(CartographieError) as caught:
        save_object(root, _app("APP-04", succursale_pays="FR", succursale="NICE"), create=True)
    assert caught.value.problems[0].detail == "succursales : FR+NICE"
    with pytest.raises(CartographieError):  # une partie seulement : absente
        save_object(root, _app("APP-05", succursale="LILLE"), create=True)


# --- Valeur non simple (ticket 3fdce9f3) ------------------------------------------------------


def _only_codes(caught: pytest.ExceptionInfo[CartographieError]) -> list[tuple[str, str]]:
    return sorted((p.code, p.field) for p in caught.value.problems)


def test_valeur_non_simple_a_la_lecture_signalee_par_le_schema(tmp_path: Path) -> None:
    root = _root(
        tmp_path,
        **{
            "cartographie/objets/application/app-02.yaml": (
                "cle: APP-02\ntype: application\nnom: Liste\nproprietes:\n  pays: [FR, DE]\n"
            ),
            "cartographie/objets/application/app-03.yaml": (
                "cle: APP-03\ntype: application\nnom: Dico\nproprietes:\n  pays: {code: FR}\n"
            ),
        },
    )
    space = read_cartographie(root)
    mine = [p for p in space.problems if p.path.startswith("cartographie/objets/")]
    assert _codes(mine) == [
        ("cartographie/objets/application/app-02.yaml", "property_invalid", "pays"),
        ("cartographie/objets/application/app-03.yaml", "property_invalid", "pays"),
    ]
    assert {o.key for _, o in space.objects.values()} >= {"APP-01", "APP-02", "APP-03"}


@pytest.mark.parametrize("value", [["FR"], {"code": "FR"}])
def test_valeur_non_simple_a_l_ecriture_refusee_par_le_schema(tmp_path: Path, value: Any) -> None:
    root = _root(tmp_path)
    before = (root / "cartographie/objets/application/app-01.yaml").read_text("utf-8")
    with pytest.raises(CartographieError) as caught:
        save_object(root, _app("APP-01", "Caisse", pays=value), create=False)
    assert caught.value.code == "object_invalid"
    assert _only_codes(caught) == [("property_invalid", "pays")]
    assert (root / "cartographie/objets/application/app-01.yaml").read_text("utf-8") == before
    # Liste vide : une valeur absente, comme avant (rien à vérifier, l'objet s'enregistre).
    save_object(root, _app("APP-06", pays=[]), create=True)


def test_valeur_non_simple_dans_une_cle_composee(tmp_path: Path) -> None:
    root = _root(tmp_path)
    save_links(
        root,
        "application",
        [ReferentielLink("succursales", {"succursale_pays": "pays", "succursale": "succursale"})],
    )
    with pytest.raises(CartographieError) as caught:
        save_object(root, _app("APP-07", succursale_pays=["FR"], succursale="LILLE"), create=True)
    # Le schéma nomme le défaut ; le référentiel se tait (pas de second message).
    assert _only_codes(caught) == [("property_invalid", "succursale_pays")]


def test_valeur_non_simple_a_l_essai_d_import_sans_plantage(tmp_path: Path) -> None:
    root = _root(tmp_path)
    target = target_of(read_cartographie(root), "application", root)
    produced = [
        {"cle": "APP-10", "nom": "Liste", "proprietes": {"pays": ["FR", "DE"]}},
        {"cle": "APP-11", "nom": "Dico", "proprietes": {"pays": {"code": "FR"}}},
        {"cle": "APP-12", "nom": "Absente", "proprietes": {"pays": "IT"}},
    ]
    assert list(target.tags(produced)) == [2]  # seule la valeur simple absente est taguée
    # Refusées par le contrôle du schéma (`property_invalid`, traduit pour l'import).
    refused = sorted((p.index, p.code, p.field) for p in target.check(produced))
    assert refused == [
        (0, "carto_object_invalid", "$.proprietes.pays"),
        (1, "carto_object_invalid", "$.proprietes.pays"),
    ]


def test_type_renomme_retire_ou_supprime(tmp_path: Path) -> None:
    root = _root(tmp_path)
    space = read_cartographie(root)
    current = space.types["application"]
    props = dict(current.properties)
    renamed = CartoType(
        "application",
        current.title,
        current.archimate,
        {("pays_code" if k == "pays" else k): v for k, v in props.items()},
    )
    save_type(root, renamed, create=False)
    assert read_cartographie(root).links["application"][0].properties == {"pays_code": "code"}
    removed = CartoType(
        "application", current.title, current.archimate, {"succursale": props["succursale"]}
    )
    with pytest.raises(CartographieError) as caught:
        save_type(root, removed, create=False)
    assert caught.value.code in ("property_linked", "property_in_use")
    save_links(root, "processus", [])
    (root / "cartographie/types/processus.extend.yaml").write_text(LINKS, encoding="utf-8")
    delete_type(root, "processus")
    assert not (root / "cartographie/types/processus.extend.yaml").exists()


def test_retirer_une_propriete_liee_sans_objet(tmp_path: Path) -> None:
    root = _root(
        tmp_path,
        **{
            "cartographie/objets/application/app-01.yaml": None,
            "cartographie/objets/application/app-02.yaml": None,
        },
    )
    current = read_cartographie(root).types["application"]
    props = {k: v for k, v in current.properties.items() if k != "pays"}
    with pytest.raises(CartographieError) as caught:
        save_type(root, CartoType("application", "A", current.archimate, props), create=False)
    assert caught.value.code == "property_linked"
    assert caught.value.detail["properties"] == {"pays": "pays"}
    retyped = dict(current.properties, pays={"type": "integer"})
    with pytest.raises(CartographieError) as caught:
        save_type(root, CartoType("application", "A", current.archimate, retyped), create=False)
    assert caught.value.code == "type_invalid"
    assert [p.code for p in caught.value.problems] == ["referentiel_link_type_mismatch"]


# --- Écran (API) ----------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, _files())
    return api_space


def _carto(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie{rest}"


async def test_bloc_liens_du_type(space: ApiSpace) -> None:
    answer = await space.client.get(_carto(space, "/types/application/referentiels"))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    [link] = body["links"]
    assert (link["referentiel"], link["proprietes"], link["absent"]) == (
        "pays",
        {"pays": "code"},
        1,
    )
    assert link["target"]["tags"] == ["entreprise"]
    assert [r["name"] for r in body["referentiels"]] == ["pays", "succursales"]
    assert {"name": "niveau", "title": "niveau", "type": "integer"} in body["properties"]
    composite = {
        "referentiel": "succursales",
        "proprietes": {"succursale_pays": "pays", "succursale": "succursale"},
    }
    saved = await space.client.put(
        _carto(space, "/types/application/referentiels"),
        json={"links": [{"referentiel": "pays", "proprietes": {"pays": "code"}}, composite]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["revision"] and len(saved.json()["links"]) == 2
    assert saved.json()["state"] == "modified"
    refused = await space.client.put(
        _carto(space, "/types/application/referentiels"),
        json={
            "links": [{"referentiel": "succursales", "proprietes": {"succursale": "succursale"}}]
        },
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "carto_type_links_invalid"
    choices = await space.client.get(_carto(space, "/types/application/referentiels/valeurs"))
    by_name = {c["referentiel"]: c for c in choices.json()["links"]}
    assert by_name["pays"]["choices"][1] == {
        "value": {"pays": "FR"},
        "label": "FR",
        "hint": "France",
    }
    assert by_name["succursales"]["properties"] == ["succursale_pays", "succursale"]
    assert by_name["succursales"]["choices"][0]["value"] == {
        "succursale_pays": "FR",
        "succursale": "LILLE",
    }


async def test_fiche_et_ecriture_a_l_ecran(space: ApiSpace) -> None:
    fiche = (await space.client.get(_carto(space, "/objets/application/APP-02"))).json()
    [link] = fiche["referentiel_links"]
    assert (link["title"], link["value"], link["status"]) == ("Pays", "IT", "absent")
    assert any(p["code"] == "property_referentiel_unknown" for p in fiche["problems"])
    ok = (await space.client.get(_carto(space, "/objets/application/APP-01"))).json()
    assert ok["referentiel_links"][0]["status"] == "found"
    created = await space.client.post(
        _carto(space, "/objets"),
        json={"type": "application", "key": "APP-09", "name": "N", "properties": {"pays": "XX"}},
    )
    assert created.status_code == 400, created.text
    assert created.json()["error_args"]["problems"][0]["code"] == "property_referentiel_unknown"


# --- Import : lignes taguées --------------------------------------------------------------


TEMPLATE = '{"cle": $.cle, "nom": $.nom, "proprietes": {"pays": $.pays}}'


def _imports(space: ApiSpace, rest: str = "") -> str:
    return _carto(space, f"/types/application/imports{rest}")


async def _declare(space: ApiSpace, deletion: str = "keep") -> None:
    created = await space.client.post(
        _imports(space), json={"label": "Fichier", "slug": "fichier", "format": "csv"}
    )
    assert created.status_code == 201, created.text
    await space.client.put(
        _imports(space, "/fichier/lecture"),
        json={"separator": ";", "encoding": "utf-8", "header": True},
    )
    await space.client.put(_imports(space, "/fichier/template"), json={"template": TEMPLATE})
    await space.client.put(_imports(space, "/fichier/suppression"), json={"deletion": deletion})


CSV = b"cle;nom;pays\nAPP-01;Caisse;FR\nAPP-02;Ancienne;ES\nAPP-03;Nouvelle;XX\nAPP-04;Ok;DE\n"


async def test_import_tague_puis_la_personne_refuse(space: ApiSpace) -> None:
    await _declare(space, deletion="all")
    url = _imports(space, "/fichier/import")
    upload = {"file": ("f.csv", CSV, "text/csv")}
    first = await space.client.post(url, files=upload)
    assert first.status_code == 409, first.text
    assert first.json()["error"] == "import_review_required"
    report = first.json()["error_args"]["report"]
    assert report["tagged"] == 2
    lines = {line["where"]: line for line in report["tagged_lines"]}
    assert set(lines) == {"ligne 3", "ligne 4"}
    assert lines["ligne 4"]["kind"] == "new"
    assert lines["ligne 4"]["tags"][0] == {
        "code": "property_referentiel_unknown",
        "property": "pays",
        "properties": ["pays"],
        "referentiel": "pays",
        "title": "Pays",
        "value": "XX",
    }
    assert (await space.client.get(_carto(space, "/objets/application/APP-04"))).status_code == 404
    # La personne refuse la ligne 3 (APP-02) et garde la ligne 4.
    done = await space.client.post(
        url, data={"reviewed": "true", "refuse": ["ligne 3"]}, files=upload
    )
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["tagged"], body["refused"], body["new"], body["deleted"]) == (2, 1, 2, 0)
    app_02 = (await space.client.get(_carto(space, "/objets/application/APP-02"))).json()
    assert app_02["properties"] == {"pays": "IT"}  # refusée : ni écrite ni supprimée
    app_03 = (await space.client.get(_carto(space, "/objets/application/APP-03"))).json()
    assert app_03["referentiel_links"][0]["status"] == "absent"  # gardée : signalée


async def test_essai_montre_les_lignes_taguees(space: ApiSpace) -> None:
    await _declare(space)
    await space.client.put(
        _imports(space, "/fichier/exemple"), files={"file": ("e.csv", CSV, "text/csv")}
    )
    trial = await space.client.post(_imports(space, "/fichier/essai"), json={"template": TEMPLATE})
    assert trial.status_code == 200, trial.text
    assert trial.json()["tagged"] == 2 and trial.json()["refused"] == 0


# --- Agent ------------------------------------------------------------------------------------


AGENT = "links-agent"


async def _agent(app: FastAPI) -> None:
    async with app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) "
            "VALUES ('links', $1, true) RETURNING id",
            ["write_documents"],
        )
        admin_id = await conn.fetchval("SELECT id FROM users WHERE is_bootstrap")
    caller = McpCaller(
        kind="oauth", ref="c", agent_profile_id=profile, user_id=admin_id, client_id="claude"
    )

    async def resolver(_conn: asyncpg.Connection, token: str, _res: str) -> McpCaller | None:
        return caller if token == AGENT else None

    app.state.mcp_resolvers.append(resolver)


async def _tool(app: FastAPI, space: ApiSpace, tool: str, **args: Any) -> tuple[bool, Any]:
    result = await call_tool(app, AGENT, tool, {"space": space.space_id, **args})
    body = result.structured_content if not result.is_error else json.loads(result.content[0].text)
    return result.is_error, body


async def test_agent_refuse_une_valeur_absente(app: FastAPI, space: ApiSpace) -> None:
    await _agent(app)
    content = {"cle": "APP-08", "type": "application", "nom": "N", "proprietes": {"pays": "ES"}}
    entry = {
        "document_type": "carto_objet",
        "identity": {"type": "application", "key": "APP-08"},
        "content": content,
    }
    error, body = await _tool(app, space, "write_documents", message="m", documents=[entry])
    assert error, body
    [problem] = body["errors"]
    assert problem["code"] == "property_referentiel_unknown"
    assert problem["path"] == "$.documents[0].content.proprietes.pays"
    assert "référentiel pays" in problem["message"]
    content["proprietes"] = {"pays": "FR"}
    error, body = await _tool(app, space, "write_documents", message="m", documents=[entry])
    assert not error, body
    error, schema = await _tool(
        app, space, "read_schema", document_type="carto_objet", type="application", view="draft"
    )
    assert not error, schema
    pays = schema["schema"]["properties"]["proprietes"]["properties"]["pays"]
    assert pays["x-referentiel"] == {"referentiel": "pays", "propriete": "code"}


# --- Exhaustivité d'une propriété (ticket f16cdab5) ---------------------------------------


async def test_exhaustivite_d_une_propriete(space: ApiSpace) -> None:
    forge_edit(
        space,
        {
            "cartographie/objets/application/app-03.yaml": (
                "cle: APP-03\ntype: application\nnom: Sans pays\n"
            ),
            "cartographie/objets/application/app-04.yaml": (
                "cle: APP-04\ntype: application\nnom: Encore\nproprietes:\n  pays: FR\n"
            ),
        },
    )
    answer = await space.client.get(_carto(space, "/types/application/proprietes/pays/valeurs"))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert (body["objects"], body["empty"], body["other"]) == (4, 1, 0)
    assert body["values"] == [{"value": "FR", "count": 2}, {"value": "IT", "count": 1}]
    missing = await space.client.get(_carto(space, "/types/inconnu/proprietes/pays/valeurs"))
    assert missing.status_code == 404


# --- Supprimer un référentiel (ticket e2518639) --------------------------------------------


async def test_supprimer_un_referentiel(space: ApiSpace) -> None:
    refused = await space.client.delete(f"{space.base}/referentiels/pays")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == "referentiel_in_use"
    assert refused.json()["error_args"]["types"] == "Application"
    assert (await space.client.get(f"{space.base}/referentiels/pays")).status_code == 200
    deleted = await space.client.delete(f"{space.base}/referentiels/succursales")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] == "succursales"
    assert (await space.client.get(f"{space.base}/referentiels/succursales")).status_code == 404
    listed = (await space.client.get(f"{space.base}/referentiels")).json()["referentiels"]
    names = [r["name"] for r in listed]
    assert names == ["pays"]
    assert (await space.client.delete(f"{space.base}/referentiels/inconnu")).status_code == 404


# --- Affichage par valeur et référentiel d'icônes (ticket 65cacaec) -----------------------


async def test_affichage_par_valeur_et_referentiel_d_icones(space: ApiSpace) -> None:
    display = _carto(space, "/types/application/affichage")
    body = (await space.client.get(display)).json()
    assert body["icons"] is None
    assert body["rules"] == []
    assert body["properties"] == [
        {
            "property": "pays",
            "referentiel": "pays",
            "values": [
                {"value": "DE", "hint": "Allemagne"},
                {"value": "FR", "hint": "France"},
            ],
        }
    ]
    rule = {"value": "FR", "icon": "valide", "color": "#2E7D32"}
    no_icons = await space.client.put(f"{display}/pays", json={"rules": [rule]})
    assert no_icons.status_code == 400
    assert no_icons.json()["error"] == "carto_display_icon_unknown"

    created = await space.client.post(_carto(space, "/icones"))
    assert created.status_code == 200, created.text
    assert created.json()["created"] is True
    again = await space.client.post(_carto(space, "/icones"))
    assert again.json()["created"] is False

    bad = await space.client.put(f"{display}/pays", json={"rules": [{**rule, "color": "vert"}]})
    assert bad.status_code == 400
    assert bad.json()["error"] == "carto_display_color_invalid"
    twice = await space.client.put(f"{display}/pays", json={"rules": [rule, rule]})
    assert twice.json()["error"] == "carto_display_value_invalid"
    unlinked = await space.client.put(f"{display}/nom", json={"rules": [rule]})
    assert unlinked.json()["error"] == "carto_display_not_referentiel"

    saved = await space.client.put(f"{display}/pays", json={"rules": [rule]})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["rules"] == [
        {"property": "pays", "value": "FR", "icon": "valide", "color": "#2e7d32"}
    ]
    codes = [i["code"] for i in body["icons"]]
    assert {"valide", "medaille"} <= set(codes) and codes == sorted(codes)
    cleared = await space.client.put(f"{display}/pays", json={"rules": []})
    assert cleared.json()["rules"] == []


def test_affichage_suit_le_renommage_et_disparait_avec_le_lien() -> None:
    rules = parse_display(
        {"affichage": {"pays": {"FR": {"icone": "valide", "couleur": "#00aa00"}}}}
    )
    assert display_section(rules) == {"pays": {"FR": {"icone": "valide", "couleur": "#00aa00"}}}
    renamed = kept_display(rules, {"pays": "pays_livraison"}, {"pays_livraison"})
    assert [r.property for r in renamed] == ["pays_livraison"]
    assert kept_display(rules, {}, set()) == []
    with pytest.raises(CartographieError):
        parse_display({"affichage": {"pays": {"FR": "valide"}}})


@pytest.mark.parametrize("color", ["#2E7D32\n", "#2E7D32\r\n", "vert"])
def test_regle_d_affichage_couleur_hors_forme_refusee(color: str) -> None:
    """Ticket 04660086 (1), comme 3535728a : `COLOR.match` sur un motif terminé par `$`
    acceptait `#2E7D32\\n`."""
    icons = {"valide": {"svg": "<svg/>"}}
    check_rules("pays", [DisplayRule("pays", "FR", "valide", "#2E7D32")], icons)
    with pytest.raises(CartographieError) as refused:
        check_rules("pays", [DisplayRule("pays", "FR", "valide", color)], icons)
    assert refused.value.code == "display_color_invalid"
