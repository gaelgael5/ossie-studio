"""Tags gouvernés sur les objets de la cartographie (epic 34d2d753, ticket 77a27410) :
posés depuis le vocabulaire de la Gouvernance, rangés dans le fichier de l'objet, signalés
s'ils quittent le vocabulaire, gardés par un import et par la fiche, jamais transmis au
composant `urban-archimate` (son contrat refuse les clés inconnues)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

from ossie_studio.api.cartographie import api_error
from ossie_studio.cartographie.diagram import contract_schema, hydrate, read_diagram
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject, dump_object, object_path, parse_object
from ossie_studio.cartographie.object_tags import (
    file_read_object,
    file_save_object_tags,
    resolve_tags,
)
from ossie_studio.cartographie.space import keep_tags, read_cartographie
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_cartographie_diagram import SLUG
from tests.test_cartographie_diagram import root as diagram_root  # noqa: F401
from tests.test_cartographie_imports import (  # noqa: F401 — même espace que les imports
    APP_TEMPLATE,
    _apps,
    _declare,
    _import,
    space,
)

_VOCABULARY = {
    "governance/tags/donnees/personnelles.yaml": "id: donnees/personnelles\n",
    "governance/tags/technique/api.yaml": "id: technique/api\n",
}


def _tags_url(target: ApiSpace, ref: str) -> str:
    return f"{target.base}/cartographie/objets/{ref}/tags"


async def _draft_text(target: ApiSpace) -> str | None:
    answer = await target.client.get(f"{target.base}/cartographie/objets/application/APP-01")
    return answer.json()["yaml"] if answer.status_code == 200 else None


async def test_poser_retirer_et_garder_par_l_import(space: ApiSpace) -> None:  # noqa: F811
    forge_edit(space, _VOCABULARY)
    await _declare(space, "application", APP_TEMPLATE)
    assert (await _import(space, "application", _apps(2))).status_code == 200
    first = await space.client.get(_tags_url(space, "application/APP-01"))
    assert first.json() == {
        "tags": [],
        "vocabulary": ["donnees/personnelles", "technique/api"],
    }
    saved = await space.client.put(
        _tags_url(space, "application/APP-01"),
        json={"tags": ["Donnees/Personnelles", "donnees/personnelles"]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["tags"] == [{"tag": "donnees/personnelles", "known": True}]
    text = await _draft_text(space)
    assert yaml.safe_load(text or "")["tags"] == ["donnees/personnelles"]
    listed = (await space.client.get(f"{space.base}/cartographie/objets")).json()["objects"]
    assert {o["ref"]: o["tags"] for o in listed}["application/APP-01"] == ["donnees/personnelles"]
    # Un import qui met à jour l'objet ne lui retire pas ses tags, et ne le compte pas
    # « modifié » pour eux.
    renamed = await _import(space, "application", _apps(2, rename={1: "Par l'import"}))
    assert (renamed.json()["modified"], renamed.json()["unchanged"]) == (1, 1)
    after = yaml.safe_load(await _draft_text(space) or "")
    assert (after["nom"], after["tags"]) == ("Par l'import", ["donnees/personnelles"])
    # La fiche (nom, documentation, propriétés) ne les retire pas non plus.
    change = {"name": "Fiche", "documentation": "", "properties": {"criticite": "basse"}}
    edited = await space.client.put(
        f"{space.base}/cartographie/objets/application/APP-01", json=change
    )
    assert edited.status_code == 200, edited.text
    assert yaml.safe_load(await _draft_text(space) or "")["tags"] == ["donnees/personnelles"]
    # Retirer le dernier : la clé disparaît du fichier (pas de liste vide).
    cleared = await space.client.put(_tags_url(space, "application/APP-01"), json={"tags": []})
    assert cleared.json()["tags"] == []
    assert "tags" not in yaml.safe_load(await _draft_text(space) or "")


@pytest.mark.parametrize(
    ("tag", "code", "detail"),
    [
        ("inconnu/tag", "carto_object_tag_unknown", "inconnu/tag"),
        ("pas un tag", "carto_object_tag_invalid", "pas un tag"),
    ],
)
async def test_tag_refuse_avec_la_valeur(
    space: ApiSpace,  # noqa: F811
    tag: str,
    code: str,
    detail: str,
) -> None:
    forge_edit(space, _VOCABULARY)
    refused = await space.client.put(_tags_url(space, "application/APP-OLD"), json={"tags": [tag]})
    assert refused.status_code == 400
    assert refused.json()["error"] == code
    assert refused.json()["error_args"]["tag"] == detail


async def test_tag_sorti_du_vocabulaire_signale_pas_supprime(space: ApiSpace) -> None:  # noqa: F811
    forge_edit(
        space,
        {
            **_VOCABULARY,
            "cartographie/objets/application/app-old.yaml": (
                "cle: APP-OLD\ntype: application\nnom: APP-OLD\ntags:\n- ancien/tag\n"
            ),
        },
    )
    answer = await space.client.get(_tags_url(space, "application/APP-OLD"))
    assert answer.json()["tags"] == [{"tag": "ancien/tag", "known": False}]


async def test_objet_introuvable(space: ApiSpace) -> None:  # noqa: F811
    missing = await space.client.put(_tags_url(space, "application/APP-NONE"), json={"tags": []})
    assert (missing.status_code, missing.json()["error"]) == (404, "carto_object_not_found")
    bad = await space.client.get(_tags_url(space, "application/..%2Fx"))
    assert bad.status_code == 404


def test_format_aller_retour_et_objet_sans_tags() -> None:
    obj = CartoObject("APP-1", "application", "A", tags=("technique/api",))
    assert yaml.safe_load(dump_object(obj))["tags"] == ["technique/api"]
    assert parse_object(dump_object(obj)) == obj
    plain = parse_object("cle: APP-1\ntype: application\nnom: A\n")
    assert plain.tags is None and "tags" not in yaml.safe_load(dump_object(plain))
    assert "tags" not in yaml.safe_load(dump_object(CartoObject("A", "t", "A", tags=())))
    # Une clé mal formée ne rend pas l'objet illisible.
    assert parse_object("cle: A\ntype: t\nnom: A\ntags: oui\n").tags is None


def test_keep_tags_seulement_quand_l_ecriture_ne_les_donne_pas() -> None:
    before = CartoObject("A", "t", "A", tags=("x/y",))
    assert keep_tags(CartoObject("A", "t", "B"), before).tags == ("x/y",)
    assert keep_tags(CartoObject("A", "t", "B", tags=()), before).tags == ()
    assert keep_tags(CartoObject("A", "t", "B"), None).tags is None


def test_resolve_tags_normalise_et_refuse() -> None:
    assert resolve_tags(["a/b"], [" A/B ", "a/b"]) == ("a/b",)
    with pytest.raises(CartographieError) as unknown:
        resolve_tags(["a/b"], ["c/d"])
    assert (unknown.value.code, unknown.value.detail) == ("object_tag_unknown", {"tag": "c/d"})


def test_modele_avec_objet_tague_s_ouvre_dans_le_composant(diagram_root: Path) -> None:  # noqa: F811
    root = diagram_root
    (root / "governance/tags").mkdir(parents=True)
    (root / "governance/tags/api.yaml").write_text("id: technique/api\n", encoding="utf-8")
    file_save_object_tags(root, "application", "APP-BOUTIQUE", ["technique/api"])
    stored = yaml.safe_load((root / object_path("application", "APP-BOUTIQUE")).read_text())
    assert stored["tags"] == ["technique/api"]
    hydrated = hydrate(read_diagram(root, SLUG), read_cartographie(root))
    validator = Draft202012Validator(contract_schema())
    assert [e.message for e in validator.iter_errors(hydrated)] == []
    assert all("tags" not in d["data"] for d in hydrated["documents"])


# Ticket fdcd642c : marqueurs de conflit Git restés dans le fichier d'un objet.
_CONFLICT = "<<<<<<< HEAD\nnom: A\n=======\nnom: B\n>>>>>>> autre\n"


def test_objet_illisible_refus_d_api_connu_de_l_ecran() -> None:
    """Ticket fdcd642c : `object_unreadable` qui atteint `api_error` devient une erreur
    d'API nommée, avec le détail de lecture (avant : `ValueError`, code inconnu, 500)."""
    with pytest.raises(CartographieError) as refused:
        parse_object(_CONFLICT)
    error = api_error(refused.value)
    assert (error.code, error.status_code) == ("carto_object_unreadable", 400)
    assert error.args_dict["detail"]


def test_objet_non_utf8_refus_nomme(tmp_path: Path) -> None:
    """Ticket fdcd642c : un fichier d'objet qui n'est pas de l'UTF-8 est illisible lui
    aussi ; refus nommé, jamais `UnicodeDecodeError` (500)."""
    file = tmp_path / object_path("processus", "PRC-X")
    file.parent.mkdir(parents=True)
    file.write_bytes(b"nom: caf\xe9\n")
    with pytest.raises(CartographieError) as refused:
        file_read_object(tmp_path, "processus", "PRC-X")
    assert refused.value.code == "object_unreadable"


async def test_tags_d_un_objet_illisible_refus_nomme(space: ApiSpace) -> None:  # noqa: F811
    """Ticket fdcd642c, critères 1 et 5 : lire ou poser les tags d'un objet dont le fichier
    est illisible rend un refus nommé ; un objet absent garde son 404."""
    forge_edit(space, {object_path("processus", "PRC-X"): _CONFLICT})
    for answer in (
        await space.client.get(_tags_url(space, "processus/PRC-X")),
        await space.client.put(_tags_url(space, "processus/PRC-X"), json={"tags": []}),
    ):
        assert answer.status_code == 400, answer.text
        assert answer.json()["error"] == "carto_object_unreadable"
        assert answer.json()["error_args"]["detail"]
    absent = await space.client.get(_tags_url(space, "processus/PRC-ABSENT"))
    assert (absent.status_code, absent.json()["error"]) == (404, "carto_object_not_found")
