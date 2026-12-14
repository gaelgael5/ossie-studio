"""Identifiants générés (epic d7de066e, ticket b2dbad17) : dans un import, la formule de la clé
se place dans le template JSLT de l'import.

Gael : « on place la formule dans le template. le reste c est la procedure d'import qui gère.
si la formule plante ca remonte une erreur dans la trace d'import. » Jeu de test : celui du
ticket bf0709ed (type Flux, trigramme FLX, règle active ; applications PORTAIL, avec le
trigramme PCL, et VITRINE, sans trigramme). Formules dans la grammaire d'urban-json 0.9.0.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie import import_target
from ossie_studio.cartographie.import_target import target_of
from ossie_studio.cartographie.key_counters import MemoryCounters, counters_scope
from ossie_studio.cartographie.key_rules import (
    TakenKeys,
    evaluate_lines,
    find_object,
    run_lines,
    type_record,
    uses_functions,
)
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.imports.engine import BUDGET, check_template
from ossie_studio.imports.rules import ImportRule
from tests.space_fixture import ApiSpace
from tests.test_cartographie_imports import _declare, _import, _url
from tests.test_cartographie_key_generation import (
    FLUX_DIR,
    TYPES,
    _counters,
    _create,
    _draft_files,
    _flux_file,
    _root,
    _space,
)

# La clé calculée dans le template, comme la règle du type (`sequence("flx")`).
SEQUENCE_TEMPLATE = (
    '{"cle": upper(slugify(concat([get(type(), "trigram"), "-", '
    'padleft(sequence("flx"), 5, "0")]))), "nom": $.nom}'
)
# La clé lit le trigramme de l'application source (critère 3).
SOURCE_TEMPLATE = (
    '{"cle": upper(slugify(concat([get(object($.source, null), "trigram"), "-", '
    'padleft(sequence("flx"), 5, "0")]))), "nom": $.nom, "proprietes": {"source": $.source}}'
)
# Le template donne la clé et lit le type (critère 4).
KEYED_TEMPLATE = '{"cle": $.cle, "nom": concat([get(type(), "title"), " ", $.nom])}'
# La clé vient de la ligne ; `sequence` ne sert qu'à une propriété (décision 2 de de668dcc).
NUMBERED_TEMPLATE = (
    '{"cle": $.cle, "nom": $.nom, "proprietes": {"source": padleft(sequence("flx"), 5, "0")}}'
)
PLAIN_TEMPLATE = '{"cle": $.cle, "nom": $.nom}'


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await _space(client, app, tmp_path)


def _names(n: int) -> bytes:
    return ("nom\n" + "".join(f"Flux {i}\n" for i in range(1, n + 1))).encode()


async def _example(space: ApiSpace, content: bytes) -> None:
    put = await space.client.put(
        _url(space, "flux", "/fichier/exemple"), files={"file": ("e.csv", content, "text/csv")}
    )
    assert put.status_code == 200, put.text


async def _trial(space: ApiSpace, template: str) -> dict[str, Any]:
    answer = await space.client.post(
        _url(space, "flux", "/fichier/essai"), json={"template": template}
    )
    assert answer.status_code == 200, answer.text
    report: dict[str, Any] = answer.json()
    return report


def _keys(report: dict[str, Any]) -> list[str]:
    return [d["key"] for d in report["differences"] if d["kind"] == "new"]


async def test_import_qui_numerote_a_la_suite_du_compteur(app: FastAPI, space: ApiSpace) -> None:
    """Critère 1 : les objets importés sont numérotés FLX-0000n à la suite du compteur (un
    flux créé avant à l'écran a tiré le numéro 1)."""
    created = await _create(space)
    assert created.json()["key"] == "FLX-00001"
    await _declare(space, "flux", SEQUENCE_TEMPLATE)
    answer = await _import(space, "flux", _names(3))
    assert answer.status_code == 200, answer.text
    assert (answer.json()["new"], answer.json()["errors"]) == (3, 0)
    assert sorted(await _draft_files(app, space)) == [
        f"{FLUX_DIR}/flx-0000{i}.yaml" for i in range(1, 5)
    ]
    assert "nom: Flux 3" in (await _draft_files(app, space))[f"{FLUX_DIR}/flx-00004.yaml"]
    assert await _counters(app, space) == {"flx": 4}
    again = await _import(space, "flux", _names(2))
    assert again.json()["new"] == 2
    assert await _counters(app, space) == {"flx": 6}


async def test_tester_dix_fois_ne_fait_pas_bouger_le_compteur(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 2 : l'essai ne tire aucun numéro. Il montre les clés qui suivraient le
    compteur, distinctes (un même numéro fictif sur chaque ligne en ferait des doublons)."""
    await _create(space)
    await _declare(space, "flux", SEQUENCE_TEMPLATE)
    await _example(space, _names(3))
    for _ in range(10):
        report = await _trial(space, SEQUENCE_TEMPLATE)
        assert (report["new"], report["errors"]) == (3, 0)
        assert _keys(report) == ["FLX-00002", "FLX-00003", "FLX-00004"]
    errors = await space.client.post(
        _url(space, "flux", "/fichier/erreurs.csv"), data={"template": SEQUENCE_TEMPLATE}
    )
    assert errors.status_code == 200, errors.text
    assert await _counters(app, space) == {"flx": 1}
    assert sorted(await _draft_files(app, space)) == [f"{FLUX_DIR}/flx-00001.yaml"]


async def test_source_introuvable_erreur_de_sa_ligne(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : la ligne dont la source est introuvable est en erreur dans la trace, en
    nommant la clé cherchée ; la ligne dont la source n'a pas de trigramme aussi ; les
    autres sont importées, comme pour toute ligne en erreur (import partiel)."""
    await _declare(space, "flux", SOURCE_TEMPLATE)
    content = (
        b"nom;source\nPremier;PORTAIL\nPerdu;APP-ABSENTE\nSans trigramme;VITRINE\nSecond;PORTAIL\n"
    )
    answer = await _import(space, "flux", content)
    assert answer.status_code == 200, answer.text
    report = answer.json()
    assert (report["new"], report["errors"], report["partial"]) == (2, 2, True)
    details = {e["where"]: e for e in report["error_details"]}
    assert sorted(details) == ["ligne 3", "ligne 4"]
    assert details["ligne 3"]["code"] == "template_evaluation"
    assert details["ligne 3"]["message"] == "aucun objet de clé APP-ABSENTE dans la cartographie"
    assert details["ligne 4"]["message"] == (
        "propriété absente ou vide : trigram (application/VITRINE)"
    )
    assert sorted(await _draft_files(app, space)) == [
        f"{FLUX_DIR}/pcl-00001.yaml",
        f"{FLUX_DIR}/pcl-00002.yaml",
    ]
    # Les lignes en erreur avant `sequence` ne tirent aucun numéro.
    assert await _counters(app, space) == {"flx": 2}
    # Le compte rendu des erreurs en CSV les reprend (l'essai ne tire rien).
    await _example(space, content)
    exported = await space.client.post(
        _url(space, "flux", "/fichier/erreurs.csv"), data={"template": SOURCE_TEMPLATE}
    )
    rows = list(
        csv.reader(io.StringIO(exported.content.decode("utf-8").removeprefix("﻿")), delimiter=";")
    )
    assert [r[0] for r in rows[1:]] == ["3", "4"]
    assert "APP-ABSENTE" in rows[1][1]
    assert await _counters(app, space) == {"flx": 2}


async def test_le_template_qui_donne_la_cle_l_emporte(app: FastAPI, space: ApiSpace) -> None:
    """Critère 4 : vers un type à règle active, un template qui donne la clé (et lit le type)
    garde sa clé ; la règle du type ne s'applique pas, aucun numéro n'est tiré."""
    await _declare(space, "flux", KEYED_TEMPLATE)
    answer = await _import(space, "flux", b"cle;nom\nFLX-A;premier\nFLX-B;second\n")
    assert answer.status_code == 200, answer.text
    files = await _draft_files(app, space)
    assert sorted(files) == [f"{FLUX_DIR}/flx-a.yaml", f"{FLUX_DIR}/flx-b.yaml"]
    assert "nom: Flux premier" in files[f"{FLUX_DIR}/flx-a.yaml"]
    assert await _counters(app, space) == {}


async def test_un_template_sans_ces_fonctions_comme_avant(
    app: FastAPI, space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 5 : un template qui n'appelle aucune des trois fonctions passe par
    l'évaluation de toujours (jamais par les tours), essai comme import."""

    def refuse(args: tuple[Any, ...]) -> list[Any]:
        raise AssertionError("le template n'appelle aucune des trois fonctions")

    monkeypatch.setattr(import_target, "lines_runner", refuse, raising=False)
    await _declare(space, "flux", PLAIN_TEMPLATE)
    await _example(space, b"cle;nom\nFLX-A;Flux A\n;Sans cle\n")
    report = await _trial(space, PLAIN_TEMPLATE)
    assert (report["new"], report["errors"]) == (1, 1)
    answer = await _import(space, "flux", b"cle;nom\nFLX-A;Flux A\n;Sans cle\n")
    assert (answer.json()["new"], answer.json()["errors"]) == (1, 1)
    assert await _counters(app, space) == {}


async def test_une_cle_tiree_deja_prise_passe_au_numero_libre_suivant(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """Décision de Gael (`de668dcc` point 2) : `FLX-00003` a été saisi à la main ; à
    l'import, le compteur saute au numéro libre suivant, comme à la création depuis
    l'écran. Les numéros restent dans l'ordre des lignes ; l'objet existant n'est pas
    modifié. L'essai montre les mêmes clés et ne tire rien."""
    path, text = _flux_file("FLX-00003", "Saisi à la main")
    space = await _space(client, app, tmp_path, {path: text})
    await _declare(space, "flux", SEQUENCE_TEMPLATE)
    await _example(space, _names(4))
    report = await _trial(space, SEQUENCE_TEMPLATE)
    assert (report["new"], report["modified"], report["errors"]) == (4, 0, 0)
    assert _keys(report) == ["FLX-00001", "FLX-00002", "FLX-00004", "FLX-00005"]
    assert await _counters(app, space) == {}
    answer = await _import(space, "flux", _names(4))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert (body["new"], body["modified"], body["errors"]) == (4, 0, 0)
    files = await _draft_files(app, space)
    assert sorted(files) == [f"{FLUX_DIR}/flx-0000{i}.yaml" for i in range(1, 6)]
    assert files[path] == text
    assert "nom: Flux 3" in files[f"{FLUX_DIR}/flx-00004.yaml"]
    assert "nom: Flux 4" in files[f"{FLUX_DIR}/flx-00005.yaml"]
    assert await _counters(app, space) == {"flx": 5}


async def test_une_cle_donnee_par_la_ligne_met_l_objet_a_jour(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """La clé vient de la ligne, `sequence` ne sert qu'à une propriété : la ligne qui donne
    une clé existante met l'objet à jour, comme avant (le saut ne vaut que pour une clé
    tirée)."""
    path, text = _flux_file("FLX-00003", "Saisi à la main")
    space = await _space(client, app, tmp_path, {path: text})
    await _declare(space, "flux", NUMBERED_TEMPLATE)
    answer = await _import(space, "flux", b"cle;nom\nFLX-00003;Renomme\nFLX-NEUF;Neuf\n")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert (body["new"], body["modified"], body["errors"]) == (1, 1, 0)
    files = await _draft_files(app, space)
    assert "nom: Renomme" in files[path]
    assert "source: '00001'" in files[path] or 'source: "00001"' in files[path]
    assert f"{FLUX_DIR}/flx-neuf.yaml" in files


async def test_le_template_s_enregistre_et_se_verifie(space: ApiSpace) -> None:
    """Le template d'un import de la cartographie admet les trois fonctions à
    l'enregistrement ; une fonction inconnue reste refusée."""
    saved = await space.client.post(
        _url(space, "flux"), json={"label": "Autre", "slug": "autre", "format": "csv"}
    )
    assert saved.status_code == 201, saved.text
    ok = await space.client.put(
        _url(space, "flux", "/autre/template"), json={"template": SOURCE_TEMPLATE}
    )
    assert ok.json()["template_problems"] == []
    unknown = await space.client.put(
        _url(space, "flux", "/autre/template"), json={"template": '{"cle": inconnue()}'}
    )
    [problem] = unknown.json()["template_problems"]
    assert problem["code"] == "template_unknown_function"


# --- Hors API ------------------------------------------------------------------------------


def test_les_fonctions_sont_reperees_dans_le_template() -> None:
    assert uses_functions(SEQUENCE_TEMPLATE)
    assert uses_functions(KEYED_TEMPLATE)
    assert not uses_functions(PLAIN_TEMPLATE)
    assert not uses_functions('{"cle": ')  # illisible : son refus vient de l'analyse


def test_un_referentiel_n_admet_pas_ces_fonctions(tmp_path: Path) -> None:
    """Hors de ce ticket : les imports des référentiels gardent leur catalogue. La règle de
    publication suit : admis dans un import de la cartographie, refusé dans un référentiel."""
    problems = {(p.code, p.message) for p in check_template(SEQUENCE_TEMPLATE)}
    assert problems == {
        ("template_unknown_function", "sequence"),
        ("template_unknown_function", "type"),
    }
    decl = "label: Fichier\nformat: csv\n"
    root = _root(
        tmp_path,
        {
            **TYPES,
            "cartographie/imports/flux/fichier.yaml": decl,
            "cartographie/imports/flux/fichier.jslt": SEQUENCE_TEMPLATE,
            "referentiels/pays/modele.schema.yaml": "title: Pays\ntype: object\n",
            "referentiels/pays/imports/fichier.yaml": decl,
            "referentiels/pays/imports/fichier.jslt": SEQUENCE_TEMPLATE,
        },
    )
    findings = ImportRule().check(root)
    templates = {(f.path, f.message_code) for f in findings if f.path.endswith(".jslt")}
    assert templates == {("referentiels/pays/imports/fichier.jslt", "template_unknown_function")}


def _in_process(args: tuple[Any, ...]) -> list[Any]:
    return evaluate_lines(*args)


def test_les_tours_tirent_dans_l_ordre_des_lignes(tmp_path: Path) -> None:
    """Un lot : les numéros sont tirés dans l'ordre des lignes ; un objet cherché par
    plusieurs lignes ne l'est qu'une fois ; sans compteurs, la ligne est en erreur."""
    space = read_cartographie(_root(tmp_path, TYPES))
    found: list[tuple[str, str | None]] = []

    def find(key: str, type_slug: str | None) -> Any:
        found.append((key, type_slug))
        return find_object(space, key, type_slug)

    documents = [{"nom": "a", "source": "PORTAIL"}, {"nom": "b", "source": "PORTAIL"}]
    counters = MemoryCounters({"flx": 7})
    outcomes = run_lines(
        SOURCE_TEMPLATE,
        documents,
        type_record(space.types["flux"]),
        find=find,
        counters=counters,
        budget=BUDGET,
        runner=_in_process,
    )
    assert [o[1]["cle"] for o in outcomes] == ["PCL-00008", "PCL-00009"]
    assert found == [("PORTAIL", None)]
    [missing] = run_lines(
        SEQUENCE_TEMPLATE,
        [{"nom": "c"}],
        type_record(space.types["flux"]),
        find=find,
        counters=None,
        budget=BUDGET,
        runner=_in_process,
    )
    assert missing[:3] == (
        "error",
        "evaluation",
        "compteurs indisponibles : aucun numéro ne peut être tiré",
    )


def test_la_cible_n_evalue_a_sa_facon_que_ces_templates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`evaluator` : None pour un template ordinaire ; sinon les compteurs de la portée."""
    space = read_cartographie(_root(tmp_path, TYPES))
    target = target_of(space, "flux")
    assert target.evaluator(PLAIN_TEMPLATE) is None
    with counters_scope(MemoryCounters({"flx": 41})):
        lines = target.evaluator(SEQUENCE_TEMPLATE)
    assert lines is not None
    monkeypatch.setattr(import_target, "lines_runner", _in_process)
    [outcome] = lines([{"nom": "x"}])
    assert outcome == ("ok", {"cle": "FLX-00042", "nom": "x"})


def _run_taken(counters: MemoryCounters, documents: list[Any], taken: set[str], limit: int) -> Any:
    return run_lines(
        SEQUENCE_TEMPLATE,
        documents,
        {"trigram": "FLX"},
        find=lambda key, type_slug: None,
        counters=counters,
        budget=BUDGET,
        runner=_in_process,
        taken=TakenKeys(
            key_of=lambda item: item.get("cle") if isinstance(item, dict) else None,
            is_taken=taken.__contains__,
            limit=limit,
        ),
    )


def test_les_cles_prises_sont_sautees_dans_l_ordre_des_lignes() -> None:
    """Deux clés prises au milieu du lot : chaque ligne qui tombe dessus prend le numéro
    suivant, les lignes d'après se décalent ; les numéros restent dans l'ordre."""
    counters = MemoryCounters({"flx": 10})
    documents = [{"nom": n} for n in "abcd"]
    outcomes = _run_taken(counters, documents, {"FLX-00012", "FLX-00013"}, limit=5)
    assert [o[1]["cle"] for o in outcomes] == ["FLX-00011", "FLX-00014", "FLX-00015", "FLX-00016"]
    assert [o[1]["nom"] for o in outcomes] == list("abcd")
    assert counters.values == {"flx": 16}


def test_au_dela_de_la_limite_la_ligne_est_en_erreur() -> None:
    """Toutes les clés que la ligne pourrait prendre sont prises : au-delà de `limit` sauts,
    la ligne est en erreur plutôt que de modifier l'objet existant ; les autres passent."""
    counters = MemoryCounters()
    taken = {"FLX-00001", "FLX-00002", "FLX-00003"}
    first, second = _run_taken(counters, [{"nom": "a"}, {"nom": "b"}], taken, limit=2)
    assert first[:3] == (
        "error",
        "evaluation",
        "la clé FLX-00003 est déjà prise dans le type, et les numéros suivants aussi : "
        "l'objet existant n'est pas modifié",
    )
    assert second == ("ok", {"cle": "FLX-00004", "nom": "b"})
