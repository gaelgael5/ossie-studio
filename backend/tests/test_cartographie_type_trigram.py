"""Trigramme des types de la cartographie, `x-trigram` (ticket 68e9dbd1, epic 2908ef8e).

Décisions de Gael (10/12/2026) : clé `x-trigram` ; unique parmi les types (impératif) ;
obligatoire à la création ; les types existants sans trigramme se saisissent à la main dans
leur fiche (la publication n'est pas bloquée, les autres modifications non plus)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject, CartoType, type_path
from ossie_studio.cartographie.space import read_cartographie, save_object, save_type
from tests.space_fixture import ApiSpace, forge_edit, make_api_space


def _write(root: Path, rel: str, text: str) -> None:
    file = root / rel
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def _codes(exc: pytest.ExceptionInfo[CartographieError]) -> list[tuple[str, str, str]]:
    return [(p.code, p.field, p.detail) for p in exc.value.problems]


APP = CartoType("application", "Application", "ApplicationComponent")


# --- À l'écriture (écran, API, agent : `save_type`) ----------------------------------------


def test_creation_ecrit_le_trigramme_en_majuscules(tmp_path: Path) -> None:
    """Critère 2 : « app » s'écrit `x-trigram: APP`, juste après `x-archimate`."""
    created = save_type(tmp_path, replace(APP, trigram=" app "), create=True)
    assert created.trigram == "APP"
    text = (tmp_path / type_path("application")).read_text()
    assert text == "title: Application\nx-archimate: ApplicationComponent\nx-trigram: APP\n" + (
        "type: object\n"
    )
    assert read_cartographie(tmp_path).types["application"].trigram == "APP"


@pytest.mark.parametrize("trigram", [None, "", "  "])
def test_creation_sans_trigramme_refusee(tmp_path: Path, trigram: str | None) -> None:
    """Critère 3 : sans trigramme, l'ajout est refusé ; rien n'est écrit."""
    with pytest.raises(CartographieError) as refused:
        save_type(tmp_path, replace(APP, trigram=trigram), create=True)
    assert refused.value.code == "type_invalid"
    assert _codes(refused) == [("type_trigram_required", "x-trigram", "")]
    assert not (tmp_path / type_path("application")).exists()


@pytest.mark.parametrize("trigram", ["AP1", "APPL", "a-p", "mß"])
def test_creation_trigramme_mal_forme_refusee(tmp_path: Path, trigram: str) -> None:
    """Critère 3 : trois lettres A-Z exactement ; « mß » ne devient pas « MSS »."""
    with pytest.raises(CartographieError) as refused:
        save_type(tmp_path, replace(APP, trigram=trigram), create=True)
    assert _codes(refused) == [("type_trigram_invalid", "x-trigram", trigram)]


def test_trigramme_pris_par_un_autre_type_refuse(tmp_path: Path) -> None:
    """Critère 3 : un trigramme porté par un autre type est refusé en nommant ce type ;
    relations comprises (un type sur une relation ArchiMate)."""
    save_type(tmp_path, replace(APP, trigram="APP"), create=True)
    with pytest.raises(CartographieError) as refused:
        save_type(tmp_path, CartoType("acces", "Accès", "Access", trigram="app"), create=True)
    assert _codes(refused) == [("type_trigram_taken", "x-trigram", "Application (application)")]
    # Un type d'avant le ticket, sans trigramme, qui reçoit un trigramme pris : refusé de même.
    _write(tmp_path, type_path("acces"), "title: Accès\nx-archimate: Access\ntype: object\n")
    with pytest.raises(CartographieError) as given:
        save_type(tmp_path, CartoType("acces", "Accès", "Access", trigram="APP"), create=False)
    assert _codes(given) == [("type_trigram_taken", "x-trigram", "Application (application)")]
    save_type(tmp_path, CartoType("acces", "Accès", "Access", trigram="ACC"), create=False)
    # Remettre le sien (casse comprise) n'est ni un doublon ni un changement.
    save_type(tmp_path, CartoType("acces", "Accès bis", "Access", trigram="acc"), create=False)
    assert read_cartographie(tmp_path).types["acces"].title == "Accès bis"


def test_trigramme_de_type_distinct_de_celui_des_objets(tmp_path: Path) -> None:
    """Hors du ticket : un type `APP` n'empêche pas un objet `APP`, ni l'inverse."""
    save_type(tmp_path, replace(APP, trigram="APP"), create=True)
    save_object(
        tmp_path, CartoObject("APP-CAISSE", "application", "Caisse", trigram="APP"), create=True
    )
    assert read_cartographie(tmp_path).problems == []


def test_type_existant_sans_trigramme(tmp_path: Path) -> None:
    """Critère 5 (décision 3) : un type d'avant le ticket s'enregistre sans trigramme ; en
    donner un l'écrit ; il n'est pas signalé à la lecture (la publication n'est pas bloquée)."""
    _write(tmp_path, type_path("application"), "title: Application\nx-archimate: "
           "ApplicationComponent\ntype: object\n")  # fmt: skip
    assert read_cartographie(tmp_path).problems == []
    for trigram in (None, ""):
        renamed = CartoType("application", "Applications", "ApplicationComponent", trigram=trigram)
        assert save_type(tmp_path, renamed, create=False).trigram in (None, "")
    assert "x-trigram" not in (tmp_path / type_path("application")).read_text()
    given = CartoType("application", "Applications", "ApplicationComponent", trigram="apl")
    assert save_type(tmp_path, given, create=False).trigram == "APL"
    assert "x-trigram: APL\n" in (tmp_path / type_path("application")).read_text()


def test_vider_le_trigramme_refuse_l_omettre_le_garde(tmp_path: Path) -> None:
    """Critères 6 et 7 : un type qui a un trigramme ne le perd pas ; un écrivain qui ne
    l'envoie pas (agent, import) le garde."""
    save_type(tmp_path, replace(APP, trigram="APP"), create=True)
    with pytest.raises(CartographieError) as emptied:
        save_type(tmp_path, replace(APP, trigram=""), create=False)
    assert _codes(emptied) == [("type_trigram_required", "x-trigram", "")]
    kept = save_type(
        tmp_path, CartoType("application", "Applis", "ApplicationComponent"), create=False
    )
    assert kept.trigram == "APP"
    assert read_cartographie(tmp_path).types["application"].trigram == "APP"


# --- Phase 2 : un trigramme enregistré ne change plus (ticket 590b2342) -------------------


@pytest.mark.parametrize("trigram", ["APL", "apl", "AP1", "APPL"])
def test_trigramme_enregistre_fige(tmp_path: Path, trigram: str) -> None:
    """Critères 3 et 4 : un autre trigramme, bien formé ou non, est refusé en rappelant celui
    du type ; le fichier ne change pas. Le même (casse comprise) ou la clé omise passent."""
    save_type(tmp_path, replace(APP, trigram="APP"), create=True)
    before = (tmp_path / type_path("application")).read_text()
    with pytest.raises(CartographieError) as frozen:
        save_type(tmp_path, replace(APP, title="Applis", trigram=trigram), create=False)
    assert frozen.value.code == "type_invalid"
    assert _codes(frozen) == [("type_trigram_frozen", "x-trigram", "APP")]
    assert (tmp_path / type_path("application")).read_text() == before
    for same in ("APP", "app", None):
        saved = save_type(tmp_path, replace(APP, title="Applis", trigram=same), create=False)
        assert saved.trigram == "APP"


def test_type_sans_trigramme_le_recoit_une_fois_puis_fige(tmp_path: Path) -> None:
    """Critère 2 (décision 2) : un type encore sans trigramme le reçoit ; ensuite il est figé."""
    _write(tmp_path, type_path("application"), "title: Application\nx-archimate: "
           "ApplicationComponent\ntype: object\n")  # fmt: skip
    assert save_type(tmp_path, replace(APP, trigram="apl"), create=False).trigram == "APL"
    with pytest.raises(CartographieError) as frozen:
        save_type(tmp_path, replace(APP, trigram="APP"), create=False)
    assert _codes(frozen) == [("type_trigram_frozen", "x-trigram", "APL")]


def test_trigramme_enregistre_en_erreur_se_corrige(tmp_path: Path) -> None:
    """Un trigramme enregistré mal formé ou en doublon (fichiers écrits à la main) n'est pas
    figé : sinon le type resterait bloqué sur son erreur. Une fois corrigé, il l'est."""
    for slug, title, arch, trigram in (
        ("application", "Application", "ApplicationComponent", "APP"),
        ("applicatif", "Applicatif", "ApplicationService", "APP"),
        ("acteur", "Acteur", "BusinessActor", "ac"),
    ):
        _write(tmp_path, type_path(slug), f"title: {title}\nx-archimate: {arch}\n"
               f"x-trigram: {trigram}\ntype: object\n")  # fmt: skip
    fixed = CartoType("applicatif", "Applicatif", "ApplicationService", trigram="svc")
    assert save_type(tmp_path, fixed, create=False).trigram == "SVC"
    actor = CartoType("acteur", "Acteur", "BusinessActor", trigram="act")
    assert save_type(tmp_path, actor, create=False).trigram == "ACT"
    assert read_cartographie(tmp_path).problems == []
    with pytest.raises(CartographieError) as frozen:
        save_type(tmp_path, replace(fixed, trigram="SVA"), create=False)
    assert _codes(frozen) == [("type_trigram_frozen", "x-trigram", "SVC")]


# --- À la lecture ------------------------------------------------------------------------


def test_doublon_et_forme_invalide_signales_a_la_lecture(tmp_path: Path) -> None:
    """Critère 8 : deux fichiers écrits à la main qui portent le même trigramme sont
    signalés tous les deux ; une forme invalide aussi, jamais corrigée. Le type qui porte
    un doublon déjà là se modifie encore (seul un trigramme nouveau ou changé est refusé)."""
    for slug, title, arch, trigram in (
        ("application", "Application", "ApplicationComponent", "APP"),
        ("applicatif", "Applicatif", "ApplicationService", "APP"),
        ("acteur", "Acteur", "BusinessActor", "ac"),
    ):
        _write(tmp_path, type_path(slug), f"title: {title}\nx-archimate: {arch}\n"
               f"x-trigram: {trigram}\ntype: object\n")  # fmt: skip
    problems = {(p.path, p.code, p.detail) for p in read_cartographie(tmp_path).problems}
    assert problems == {
        (type_path("application"), "type_trigram_duplicate", "Applicatif (applicatif)"),
        (type_path("applicatif"), "type_trigram_duplicate", "Application (application)"),
        (type_path("acteur"), "type_trigram_invalid", "ac"),
    }
    assert read_cartographie(tmp_path).types["acteur"].trigram == "ac"
    renamed = CartoType("application", "Applications", "ApplicationComponent")
    assert save_type(tmp_path, renamed, create=False).trigram == "APP"


# --- API de l'écran ------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie{rest}"


BODY = {"label": "Application", "slug": "application", "archimate": "ApplicationComponent"}


async def test_api_ajout_liste_et_fiche(space: ApiSpace) -> None:
    """Critères 1 à 3 par l'API : l'aperçu se montre avant la saisie du trigramme ; l'ajout
    sans trigramme est refusé ; avec « app », la liste et la fiche donnent « APP »."""
    preview = await space.client.post(_url(space, "/types/apercu"), json=BODY)
    assert preview.status_code == 200, preview.text
    assert "x-trigram" not in preview.json()["yaml"]
    preview = await space.client.post(_url(space, "/types/apercu"), json={**BODY, "trigram": "ap"})
    assert [p["code"] for p in preview.json()["problems"]] == ["type_trigram_invalid"]

    missing = await space.client.post(_url(space, "/types"), json=BODY)
    assert missing.status_code == 400
    assert missing.json()["error"] == "carto_type_invalid"
    assert [(p["code"], p["field"]) for p in missing.json()["error_args"]["problems"]] == [
        ("type_trigram_required", "x-trigram")
    ]
    created = await space.client.post(_url(space, "/types"), json={**BODY, "trigram": "app"})
    assert created.status_code == 201, created.text
    assert created.json()["type"]["trigram"] == "APP"
    listed = (await space.client.get(_url(space, "/types"))).json()["types"]
    assert [(t["slug"], t["trigram"]) for t in listed] == [("application", "APP")]
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    assert (detail["trigram"], detail["document"]["x-trigram"]) == ("APP", "APP")

    taken = await space.client.post(
        _url(space, "/types"),
        json={"label": "Service", "slug": "service", "archimate": "ApplicationService",
              "trigram": "APP"},
    )  # fmt: skip
    assert taken.status_code == 400
    [problem] = taken.json()["error_args"]["problems"]
    assert (problem["code"], problem["detail"]) == (
        "type_trigram_taken",
        "Application (application)",
    )


async def test_api_fiche_du_type(space: ApiSpace) -> None:
    """Critères 4 à 7 par la fiche : un type existant sans trigramme s'enregistre sans, puis
    reçoit le sien ; le vider est refusé ; un schéma sans la clé le garde."""
    forge_edit(space, {type_path("application"): "title: Application\nx-archimate: "
                       "ApplicationComponent\ntype: object\n"})  # fmt: skip
    detail = (await space.client.get(_url(space, "/types/application"))).json()
    assert detail["trigram"] == "" and detail["problems"] == []
    put = _url(space, "/types/application")
    schema = {**detail["document"], "title": "Applications"}
    saved = await space.client.put(put, json={"schema": schema})
    assert saved.status_code == 200, saved.text
    saved = await space.client.put(put, json={"schema": {**schema, "x-trigram": "apl"}})
    assert saved.status_code == 200, saved.text
    assert (saved.json()["trigram"], saved.json()["document"]["x-trigram"]) == ("APL", "APL")
    emptied = await space.client.put(put, json={"schema": {**schema, "x-trigram": ""}})
    assert emptied.status_code == 400
    assert [p["code"] for p in emptied.json()["error_args"]["problems"]] == [
        "type_trigram_required"
    ]
    kept = await space.client.put(put, json={"schema": {**schema, "title": "Applis"}})
    assert kept.status_code == 200, kept.text
    assert (kept.json()["title"], kept.json()["trigram"]) == ("Applis", "APL")
    # Phase 2 (ticket 590b2342, critère 3) : un autre trigramme est refusé, fichier inchangé.
    changed = await space.client.put(put, json={"schema": {**schema, "x-trigram": "APP"}})
    assert changed.status_code == 400
    assert [(p["code"], p["detail"]) for p in changed.json()["error_args"]["problems"]] == [
        ("type_trigram_frozen", "APL")
    ]
    detail = (await space.client.get(put)).json()
    assert (detail["title"], detail["trigram"]) == ("Applis", "APL")
