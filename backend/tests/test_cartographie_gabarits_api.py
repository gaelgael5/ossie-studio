"""Enregistrer les gabarits d'un type depuis l'onglet « Producteurs de contenu » (epic
bc81f597, ticket 28c8d16b) : la liste entière part en une écriture du brouillon, le
serveur range dans `vus` l'arbre du type pour chaque gabarit réglé (créé ou modifié) et
garde celui des autres, refuse un nom invalide ou déjà pris, et refuse tout à qui n'a pas
le droit de modifier la cartographie."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.gabarits import Case, Gabarit, Seen, with_seen
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_kind_rights_cartographie import READ, _as, _profile, _team_member

FILES: dict[str, str | None] = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\n"
        "properties:\n  criticite:\n    type: string\n    title: Criticité\n"
    ),
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\n",
    # « contrat » coché (ticket 0318d40d) : l'arbre du flux garde la ligne des contrats.
    "cartographie/types/flux.extend.yaml": "liens_permis:\n- contrat\n",
    "cartographie/objets/application/portail.yaml": (
        "cle: PORTAIL\ntype: application\nnom: Portail\n"
    ),
}
FLUX_CASES = [
    {"relation": "flux", "sens": "sortantes"},
    {"relation": "flux", "sens": "entrantes"},
]


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    return space


def _url(space: ApiSpace, slug: str = "application") -> str:
    return f"{space.base}/cartographie/types/{slug}/gabarits"


async def _save(space: ApiSpace, gabarits: list[dict[str, Any]]) -> Any:
    return await space.client.put(_url(space), json={"gabarits": gabarits})


async def test_ajouter_un_gabarit_le_range_avec_l_arbre_vu(space: ApiSpace) -> None:
    """Critère 1 : le gabarit ajouté n'a rien de décoché ; le serveur range l'arbre du
    type, tel qu'il est, dans `vus`."""
    saved = await _save(space, [{"nom": "indexation"}])
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["revision"]
    assert body["gabarits"] == [
        {
            "nom": "indexation",
            "vus": {
                "proprietes": ["criticite"],
                "relations": FLUX_CASES,
                # Ticket 6991e1d8 : les propriétés de la relation de chaque case (un flux qui
                # permet les contrats a la ligne `contrats`, ticket 0318d40d).
                "proprietes_relation": [{**c, "proprietes": ["contrats"]} for c in FLUX_CASES],
            },
        }
    ]
    assert [(c["relation"], c["sens"]) for c in body["arbre"]["relations"]] == [
        ("flux", "sortantes"),
        ("flux", "entrantes"),
    ]
    listed = (await space.client.get(_url(space))).json()
    assert listed["gabarits"] == body["gabarits"]


async def test_case_decochee_reste_decochee_apres_rechargement(space: ApiSpace) -> None:
    """Critères 2 et 3 : une case décochée et un titre saisi sont relus tels quels ; un
    titre vidé redonne le titre calculé (il n'est pas enregistré)."""
    saved = await _save(
        space,
        [
            {
                "nom": "indexation",
                "relations_decochees": [{"relation": "flux", "sens": "entrantes"}],
                "titres": [{"relation": "flux", "sens": "sortantes", "titre": "  Envoie à  "}],
            }
        ],
    )
    assert saved.status_code == 200, saved.text
    gabarit = (await space.client.get(_url(space))).json()["gabarits"][0]
    assert gabarit["relations_decochees"] == [{"relation": "flux", "sens": "entrantes"}]
    assert gabarit["titres"] == [{"relation": "flux", "sens": "sortantes", "titre": "Envoie à"}]
    reset = await _save(
        space,
        [
            {
                "nom": "indexation",
                "relations_decochees": [{"relation": "flux", "sens": "entrantes"}],
                "titres": [{"relation": "flux", "sens": "sortantes", "titre": ""}],
            }
        ],
    )
    assert "titres" not in reset.json()["gabarits"][0]


async def test_deux_gabarits_se_reglent_independamment(space: ApiSpace) -> None:
    """Critère 4 ; et l'arbre vu d'un gabarit qu'on ne touche pas n'est pas remplacé :
    ce qui est apparu depuis son dernier réglage reste signalé."""
    await _save(space, [{"nom": "indexation"}])
    # Un type de relation apparaît après le réglage de « indexation ».
    forge_edit(
        space, {"cartographie/types/sert.schema.yaml": "title: Sert\nx-archimate: Serving\n"}
    )
    saved = await _save(
        space,
        [
            {"nom": "indexation"},
            {"nom": "resume", "proprietes_decochees": ["criticite"]},
        ],
    )
    assert saved.status_code == 200, saved.text
    first, second = saved.json()["gabarits"]
    # Critère 7 : « indexation », non retouché, n'a pas vu le type « sert ».
    assert first["vus"]["relations"] == FLUX_CASES
    assert {"relation": "sert", "sens": "sortantes"} in second["vus"]["relations"]
    assert second["proprietes_decochees"] == ["criticite"]
    assert "proprietes_decochees" not in first
    # Régler « indexation » lui fait voir l'arbre d'aujourd'hui.
    again = await _save(
        space,
        [
            {"nom": "indexation", "proprietes_decochees": ["criticite"]},
            {"nom": "resume", "proprietes_decochees": ["criticite"]},
        ],
    )
    first = again.json()["gabarits"][0]
    assert {"relation": "sert", "sens": "entrantes"} in first["vus"]["relations"]


async def test_supprimer_un_gabarit(space: ApiSpace) -> None:
    await _save(space, [{"nom": "indexation"}, {"nom": "resume"}])
    saved = await _save(space, [{"nom": "resume"}])
    assert [g["nom"] for g in saved.json()["gabarits"]] == ["resume"]
    emptied = await _save(space, [])
    assert emptied.json()["gabarits"] == []


@pytest.mark.parametrize(
    ("gabarits", "code", "args"),
    [
        ([{"nom": "index.v2"}], "carto_gabarit_name_dot", {"rank": 1, "name": "index.v2"}),
        (
            [{"nom": "indexation"}, {"nom": "indexation"}],
            "carto_gabarit_name_taken",
            {"rank": 2, "name": "indexation"},
        ),
        ([{"nom": "  "}], "carto_gabarit_name_empty", {"rank": 1}),
        ([{"nom": "Fiche Complète"}], "carto_gabarit_name_invalid", {"rank": 1}),
        (
            [
                {
                    "nom": "g",
                    "titres": [{"relation": "flux", "sens": "sortantes", "titre": "x" * 81}],
                }
            ],
            "carto_gabarit_title_too_long",
            {"rank": 1, "max": 80},
        ),
        (
            [{"nom": "g"}, {"nom": "h", "plafond_par_section": 0}],
            "carto_gabarit_cap_invalid",
            {"rank": 2, "name": "h", "min": 1},
        ),
    ],
)
async def test_nom_refuse_rien_n_est_ecrit(
    space: ApiSpace, gabarits: list[dict[str, Any]], code: str, args: dict[str, Any]
) -> None:
    """Critère 5 : refus nommé, avec le rang et le nom, rien n'est écrit."""
    refused = await _save(space, gabarits)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == code
    assert args.items() <= refused.json()["error_args"].items()
    assert (await space.client.get(_url(space))).json()["gabarits"] == []


async def test_plafond_de_lignes_regle_dans_le_gabarit(space: ApiSpace) -> None:
    """Décision de Gael du 11/12/2026 : le plafond se règle dans chaque gabarit (200 par
    défaut, écrit seulement s'il diffère) ; l'aperçu le suit, enregistré ou en saisie."""
    forge_edit(
        space,
        {
            "cartographie/objets/application/annuaire.yaml": (
                "cle: ANNUAIRE\ntype: application\nnom: Annuaire\n"
            ),
            "cartographie/objets/application/paie.yaml": (
                "cle: PAIE\ntype: application\nnom: Paie\n"
            ),
            "cartographie/objets/flux/f1.yaml": (
                "cle: F1\ntype: flux\nnom: F1\nsource: application/PORTAIL\n"
                "cible: application/ANNUAIRE\n"
            ),
            "cartographie/objets/flux/f2.yaml": (
                "cle: F2\ntype: flux\nnom: F2\nsource: application/PORTAIL\n"
                "cible: application/PAIE\n"
            ),
        },
    )
    saved = await _save(space, [{"nom": "indexation", "plafond_par_section": 1}, {"nom": "resume"}])
    assert saved.status_code == 200, saved.text
    first, second = saved.json()["gabarits"]
    assert first["plafond_par_section"] == 1
    assert "plafond_par_section" not in second
    preview = await space.client.post(
        f"{_url(space)}/apercu", json={"objet": "PORTAIL", "nom": "indexation"}
    )
    assert preview.status_code == 200, preview.text
    assert "… et 1 autre lien non affiché (au plus 1 par section)." in preview.json()["fiche"]
    typed = await space.client.post(
        f"{_url(space)}/apercu",
        json={"objet": "PORTAIL", "nom": "indexation", "reglage": {"plafond_par_section": 2}},
    )
    assert "non affiché" not in typed.json()["fiche"]
    refused = await space.client.post(
        f"{_url(space)}/apercu",
        json={"objet": "PORTAIL", "nom": "indexation", "reglage": {"plafond_par_section": 0}},
    )
    assert (refused.status_code, refused.json()["error"]) == (400, "carto_gabarit_cap_invalid")


async def test_type_inconnu_et_champ_inconnu(space: ApiSpace) -> None:
    missing = await space.client.put(_url(space, "inconnu"), json={"gabarits": []})
    assert (missing.status_code, missing.json()["error"]) == (404, "carto_type_not_found")
    # `vus` est rangé par le serveur, jamais reçu.
    forged = await _save(space, [{"nom": "g", "vus": {"proprietes": []}}])
    assert forged.status_code == 422


async def test_sans_droit_d_ecriture_l_onglet_se_lit(app: FastAPI, space: ApiSpace) -> None:
    """Critère 6 : sans « Cartographie : modifier », la liste et l'aperçu se lisent,
    l'enregistrement est refusé. Le gabarit est publié (sur la branche) : un brouillon
    n'est vu que de son auteur."""
    forge_edit(
        space, {"cartographie/types/application.extend.yaml": "gabarits:\n- nom: indexation\n"}
    )
    await _team_member(app, "lea@example.org", await _profile(app, READ, {}))
    async with _as(app, "lea@example.org") as lea:
        listed = await lea.get(_url(space))
        assert listed.status_code == 200, listed.text
        assert [g["nom"] for g in listed.json()["gabarits"]] == ["indexation"]
        preview = await lea.post(
            f"{_url(space)}/apercu", json={"objet": "PORTAIL", "nom": "indexation"}
        )
        assert preview.status_code == 200, preview.text
        refused = await lea.put(_url(space), json={"gabarits": []})
        assert refused.status_code == 403
    assert [g["nom"] for g in (await space.client.get(_url(space))).json()["gabarits"]] == [
        "indexation"
    ]


def test_with_seen_garde_l_arbre_vu_d_un_gabarit_inchange() -> None:
    """Un gabarit est « réglé » quand son nom est nouveau ou que ce qui est décoché ou
    retitré change ; l'ordre des listes n'y compte pas."""
    old_seen = Seen(("a",), (Case("flux", "sortantes"),))
    now = Seen(("a", "b"), (Case("flux", "sortantes"), Case("sert", "entrantes")))
    saved = [
        Gabarit(
            "g",
            ("a", "b"),
            (Case("flux", "sortantes"), Case("flux", "entrantes")),
            seen=old_seen,
        ),
        Gabarit("h", seen=old_seen),
        Gabarit("sans-vus"),
    ]
    items = [
        Gabarit("g", ("b", "a"), (Case("flux", "entrantes"), Case("flux", "sortantes"))),
        Gabarit("h", titles=((Case("flux", "sortantes"), "Envoie"),)),
        Gabarit("sans-vus"),
        Gabarit("nouveau"),
    ]
    assert [g.seen for g in with_seen(items, saved, now)] == [old_seen, now, None, now]
