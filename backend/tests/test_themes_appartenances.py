"""« Ajouter dans un thème » depuis un élément (ticket docflow c3b4d25d, epic « Thèmes »).

Gael : « Sur les documents qui sont dans les espaces, sur le bouton … avoir un nouveau menu
"Ajouter dans un thème". On peut ajouter un document dans plusieurs thèmes. »

La fenêtre part de l'élément : elle liste tous les thèmes, coche ceux qui le contiennent
déjà, et range l'élément dans les thèmes cochés — ajouté ici, retiré là, d'une seule
écriture dans le brouillon. Retirer efface le lien, jamais l'original. D'abord le service
(`themes.format.set_memberships`), puis l'API (`/themes/-/appartenances`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from ossie_studio.themes.format import (
    CARTO_OBJECT,
    MembershipChange,
    Reference,
    ThemeError,
    add_references,
    create_theme,
    read_theme,
    set_memberships,
    themes_referencing,
)
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_themes_api import CRM as API_CRM
from tests.test_themes_api import CRM_FILE, ELEMENTS, GUIDE, SHOWN, VUE, _as, _create, _draft, _url
from tests.test_themes_api import space as space  # fixture réutilisée
from tests.test_themes_format import COMMANDE, CRM, _elements, _put

THEMES = (("ventes", "Ventes"), ("parcours-client", "Parcours client"), ("finance", "Finance"))


def _manifest(slug: str) -> str:
    return f"themes/{slug}/manifest.yaml"


def _three(root: Path) -> None:
    _elements(root)
    for slug, label in THEMES:
        create_theme(root, slug, label)


def _where(root: Path, reference: Reference) -> list[str]:
    return [theme.slug for theme in themes_referencing(root, reference)]


# --- Le service ----------------------------------------------------------------------------


def test_service_un_element_ajoute_a_trois_themes_est_dans_chacun(tmp_path: Path) -> None:
    """Critère 1 : un élément ajouté à trois thèmes apparaît dans chacun des trois."""
    _three(tmp_path)
    change = set_memberships(tmp_path, CRM, ["ventes", "finance", "parcours-client", "ventes"])
    # Ce qui a changé, par label.
    assert change == MembershipChange(added=("finance", "parcours-client", "ventes"))
    for slug, _label in THEMES:
        theme = read_theme(tmp_path, slug)
        assert theme is not None and theme.references == (CRM,)
    # Critère 2 : les relire donne les trois.
    assert _where(tmp_path, CRM) == ["finance", "parcours-client", "ventes"]


def test_service_decocher_retire_le_lien_jamais_l_original(tmp_path: Path) -> None:
    _three(tmp_path)
    add_references(tmp_path, "ventes", [CRM, COMMANDE])
    add_references(tmp_path, "finance", [CRM])
    before = (tmp_path / _manifest("finance")).stat().st_mtime_ns
    # « Ventes » décoché, « Parcours client » coché, « Finance » laissé coché.
    change = set_memberships(tmp_path, CRM, ["finance", "parcours-client"])
    assert change == MembershipChange(added=("parcours-client",), removed=("ventes",))
    assert _where(tmp_path, CRM) == ["finance", "parcours-client"]
    # Le reste du thème décoché ne bouge pas, l'original non plus.
    ventes = read_theme(tmp_path, "ventes")
    assert ventes is not None and ventes.references == (COMMANDE,)
    assert (tmp_path / "cartographie/objets/application/app-crm.yaml").is_file()
    # Un thème déjà dans l'état voulu n'est pas réécrit.
    assert (tmp_path / _manifest("finance")).stat().st_mtime_ns == before
    # Deux fois la même demande : plus rien à changer.
    assert set_memberships(tmp_path, CRM, ["finance", "parcours-client"]) == MembershipChange()
    # Tout décocher retire l'élément de tous les thèmes.
    assert set_memberships(tmp_path, CRM, []) == MembershipChange(
        removed=("finance", "parcours-client")
    )
    assert _where(tmp_path, CRM) == []


def test_service_refus_rien_n_est_ecrit(tmp_path: Path) -> None:
    _three(tmp_path)
    add_references(tmp_path, "ventes", [CRM])
    _put(tmp_path, "themes/casse/manifest.yaml", "label: [")
    before = {slug: (tmp_path / _manifest(slug)).read_bytes() for slug, _label in THEMES}
    absent = Reference(CARTO_OBJECT, "application/APP-ABSENTE")
    cases: list[tuple[Reference, list[str], str]] = [
        # Un thème cité introuvable, ou qu'on n'a pas su lire : le reste n'est pas écrit.
        (CRM, ["finance", "absent"], "theme_not_found"),
        (CRM, ["finance", "Pas Un Slug"], "theme_not_found"),
        (CRM, ["finance", "casse"], "theme_unreadable"),
        # Pour un ajout, l'élément existe et sa référence est bien écrite.
        (absent, ["finance"], "theme_reference_unknown"),
        (Reference("contrat", "CTR-1"), ["finance"], "theme_reference_type_unknown"),
        (Reference(CARTO_OBJECT, "APP-CRM"), ["finance"], "theme_reference_id_invalid"),
    ]
    for reference, slugs, code in cases:
        with pytest.raises(ThemeError) as refused:
            set_memberships(tmp_path, reference, slugs)
        assert refused.value.code == code, (reference, slugs)
        for slug, _label in THEMES:
            assert (tmp_path / _manifest(slug)).read_bytes() == before[slug]
    # Le thème illisible qui n'est pas cité est laissé tel quel.
    assert set_memberships(tmp_path, CRM, ["finance"]) == MembershipChange(
        added=("finance",), removed=("ventes",)
    )
    assert (tmp_path / "themes/casse/manifest.yaml").read_text(encoding="utf-8") == "label: ["


def test_service_reference_cassee_reste_ou_elle_est_citee_et_se_retire(tmp_path: Path) -> None:
    """Une référence déjà là, même cassée, se retire ; elle ne s'ajoute pas ailleurs."""
    _three(tmp_path)
    add_references(tmp_path, "ventes", [CRM])
    add_references(tmp_path, "finance", [CRM])
    (tmp_path / "cartographie/objets/application/app-crm.yaml").unlink()
    # Garder « Ventes », retirer de « Finance » : aucun ajout, donc aucun refus.
    assert set_memberships(tmp_path, CRM, ["ventes"]) == MembershipChange(removed=("finance",))
    assert _where(tmp_path, CRM) == ["ventes"]
    with pytest.raises(ThemeError) as refused:
        set_memberships(tmp_path, CRM, ["ventes", "parcours-client"])
    assert refused.value.code == "theme_reference_unknown"
    assert _where(tmp_path, CRM) == ["ventes"]
    # Une référence mal écrite à la main se retire de la même façon.
    _put(
        tmp_path,
        _manifest("finance"),
        "label: Finance\nreferences:\n- type: contrat\n  id: CTR-1\n",
    )
    written = Reference("contrat", "CTR-1")
    assert set_memberships(tmp_path, written, []) == MembershipChange(removed=("finance",))
    assert (tmp_path / _manifest("finance")).read_text(encoding="utf-8") == "label: Finance\n"


# --- L'API ---------------------------------------------------------------------------------


async def _memberships(space: ApiSpace, reference: dict[str, str]) -> list[dict[str, Any]]:
    response = await space.client.get(_url(space, "/-/appartenances"), params=reference)
    assert response.status_code == 200, response.text
    themes: list[dict[str, Any]] = response.json()["themes"]
    return themes


async def _set(space: ApiSpace, reference: dict[str, str], themes: list[str]) -> Any:
    return await space.client.put(
        _url(space, "/-/appartenances"), json={**reference, "themes": themes}
    )


def _checked(themes: list[dict[str, Any]]) -> list[str]:
    return [theme["slug"] for theme in themes if theme["contains"]]


async def _keys(space: ApiSpace, slug: str) -> list[str]:
    theme = (await space.client.get(_url(space, f"/{slug}"))).json()
    return [f"{e['type']}:{e['id']}" for e in theme["elements"]]


async def _three_themes(space: ApiSpace) -> None:
    forge_edit(space, ELEMENTS)
    for slug, label in THEMES:
        assert (await _create(space, slug=slug, label=label)).status_code == 201


async def test_critere_1_un_element_ajoute_a_trois_themes_apparait_dans_chacun(
    space: ApiSpace,
) -> None:
    """Critère 1 : un élément ajouté à trois thèmes apparaît dans chacun des trois — d'une
    seule écriture dans le brouillon, qui ne touche que les manifestes."""
    await _three_themes(space)
    before = (await space.client.get(f"{space.base}/draft")).json()["revision"]
    done = await _set(space, API_CRM, ["ventes", "parcours-client", "finance"])
    assert done.status_code == 200, done.text
    body = done.json()
    # La liste relue, triée par label, et la révision du brouillon.
    assert body["themes"] == [
        {"slug": "finance", "label": "Finance", "description": "", "contains": True},
        {
            "slug": "parcours-client",
            "label": "Parcours client",
            "description": "",
            "contains": True,
        },
        {"slug": "ventes", "label": "Ventes", "description": "", "contains": True},
    ]
    # Une seule écriture : le brouillon n'avance que d'une révision pour les trois thèmes.
    assert body["revision"] == f"draft:{before + 1}"
    for slug, _label in THEMES:
        theme = (await space.client.get(_url(space, f"/{slug}"))).json()
        assert theme["elements"] == [{**SHOWN["carto_objet:application/APP-CRM"], "exists": True}]
    # Seuls les manifestes changent : l'objet reste à sa place.
    assert await _draft(space) == {_manifest(slug): "created" for slug, _label in THEMES}


async def test_critere_2_rouvrir_la_fenetre_montre_les_trois_themes_coches(
    space: ApiSpace,
) -> None:
    """Critère 2 : rouvrir la fenêtre sur le même élément montre les trois thèmes cochés —
    et eux seuls ; un autre élément n'y est pas."""
    await _three_themes(space)
    assert (await _create(space, slug="archives", label="Archives")).status_code == 201
    assert _checked(await _memberships(space, API_CRM)) == []
    assert (await _set(space, API_CRM, ["ventes", "parcours-client", "finance"])).status_code == 200
    themes = await _memberships(space, API_CRM)
    assert [t["slug"] for t in themes] == ["archives", "finance", "parcours-client", "ventes"]
    assert _checked(themes) == ["finance", "parcours-client", "ventes"]
    assert _checked(await _memberships(space, GUIDE)) == []
    # Valider sans rien changer n'écrit rien.
    same = await _set(space, API_CRM, ["ventes", "parcours-client", "finance"])
    assert (same.status_code, same.json()["revision"]) == (200, None)


async def test_decocher_retire_l_element_du_theme_sans_le_supprimer(space: ApiSpace) -> None:
    """Décocher un thème en retire l'élément — même règle que « Retirer du thème » :
    l'original n'est jamais supprimé, les autres éléments du thème ne bougent pas."""
    await _three_themes(space)
    assert (await _set(space, API_CRM, ["ventes", "finance"])).status_code == 200
    assert (await _set(space, GUIDE, ["ventes"])).status_code == 200
    # « Ventes » décoché, « Parcours client » coché : ajouté ici, retiré là, d'un coup.
    moved = await _set(space, API_CRM, ["finance", "parcours-client"])
    assert moved.status_code == 200, moved.text
    assert _checked(moved.json()["themes"]) == ["finance", "parcours-client"]
    assert await _keys(space, "ventes") == ["documentation:architecture/guide"]
    assert await _keys(space, "parcours-client") == ["carto_objet:application/APP-CRM"]
    # Tout décocher : l'objet n'est plus dans aucun thème, et il est toujours là.
    emptied = await _set(space, API_CRM, [])
    assert _checked(emptied.json()["themes"]) == []
    kept = await space.client.get(f"{space.base}/cartographie/objets/application/APP-CRM")
    assert (kept.status_code, kept.json()["name"]) == (200, "CRM")
    assert CRM_FILE not in await _draft(space)


async def test_critere_3_sans_aucun_theme_la_fenetre_propose_d_en_creer_un(
    space: ApiSpace,
) -> None:
    """Critère 3 : sans aucun thème dans l'espace, la liste est vide (la fenêtre propose
    alors d'en créer un) ; le thème créé reçoit l'élément."""
    forge_edit(space, ELEMENTS)
    assert await _memberships(space, API_CRM) == []
    assert (
        await _create(space, slug="ventes", label="Ventes", description="Vendre.")
    ).status_code == 201
    assert (await _set(space, API_CRM, ["ventes"])).status_code == 200
    assert await _memberships(space, API_CRM) == [
        {"slug": "ventes", "label": "Ventes", "description": "Vendre.", "contains": True}
    ]


async def test_critere_4_sans_droit_d_ecriture_sur_les_themes(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 4 : sans `themes:write`, on ne range rien dans un thème (l'écran ne montre
    pas l'entrée) ; `themes:read` suffit pour lire où est un élément."""
    forge_edit(
        space,
        {
            **ELEMENTS,
            _manifest("ventes"): "label: Ventes\n",
            _manifest("finance"): "label: Finance\n",
        },
    )
    reader = await _as(
        app,
        "ana@example.org",
        ["spaces:read", "themes:read", "cartographie:read", "documentation:read"],
    )
    try:
        url = _url(space, "/-/appartenances")
        read = await reader.get(url, params=API_CRM)
        assert (read.status_code, _checked(read.json()["themes"])) == (200, [])
        refused = await reader.put(url, json={**API_CRM, "themes": ["ventes"]})
        assert (refused.status_code, refused.json()["error"]) == (403, "forbidden")
    finally:
        await reader.aclose()
    outsider = await _as(app, "bob@example.org", ["spaces:read", "cartographie:read"])
    try:
        url = _url(space, "/-/appartenances")
        assert (await outsider.get(url, params=API_CRM)).status_code == 403
        assert (await outsider.put(url, json={**API_CRM, "themes": []})).status_code == 403
    finally:
        await outsider.aclose()
    assert _checked(await _memberships(space, API_CRM)) == []


async def test_on_ne_range_que_ce_qu_on_peut_lire(app: FastAPI, space: ApiSpace) -> None:
    """Même règle que l'ajout depuis un thème : un élément de la cartographie demande
    `cartographie:read`, un document `documentation:read`."""
    forge_edit(space, {**ELEMENTS, _manifest("ventes"): "label: Ventes\n"})
    writer = await _as(
        app, "eve@example.org", ["spaces:read", "themes:read", "themes:write", "documentation:read"]
    )
    try:
        url = _url(space, "/-/appartenances")
        refused = await writer.put(url, json={**VUE, "themes": ["ventes"]})
        assert (refused.status_code, refused.json()["error"]) == (403, "forbidden")
        added = await writer.put(url, json={**GUIDE, "themes": ["ventes"]})
        assert (added.status_code, _checked(added.json()["themes"])) == (200, ["ventes"])
    finally:
        await writer.aclose()


async def test_refus_nommes_rien_n_est_ecrit(space: ApiSpace) -> None:
    await _three_themes(space)
    assert (await _set(space, API_CRM, ["ventes"])).status_code == 200
    absent = {"type": "carto_objet", "id": "application/APP-ABSENTE"}
    for reference, themes, status, code in (
        (API_CRM, ["finance", "absent"], 404, "theme_not_found"),
        (absent, ["finance"], 422, "theme_reference_unknown"),
        ({"type": "contrat", "id": "CRM"}, ["finance"], 422, "theme_reference_type_unknown"),
        ({"type": "sequence", "id": "pas une clé"}, ["finance"], 422, "theme_reference_id_invalid"),
    ):
        refused = await _set(space, reference, themes)
        assert (refused.status_code, refused.json()["error"]) == (status, code), reference
    # Tout ou rien : le thème valide cité avec un thème introuvable n'a rien reçu.
    assert _checked(await _memberships(space, API_CRM)) == ["ventes"]
    assert await _keys(space, "finance") == []
    # Le corps dit l'élément et les thèmes ; rien d'autre.
    url = _url(space, "/-/appartenances")
    assert (await space.client.put(url, json=API_CRM)).status_code == 422
    assert (await space.client.put(url, json={**API_CRM, "themes": [], "x": 1})).status_code == 422
    assert (await space.client.get(url, params={"type": "carto_objet"})).status_code == 422
    # Une référence cassée, déjà là, se retire : l'objet a été supprimé ailleurs.
    forge_edit(space, {CRM_FILE: None})
    removed = await _set(space, API_CRM, [])
    assert (removed.status_code, _checked(removed.json()["themes"])) == (200, [])


async def test_un_theme_nomme_appartenances_garde_ses_routes(space: ApiSpace) -> None:
    """`/-/appartenances` ne se confond pas avec `/{slug}` : le segment `-` n'est pas un
    slug, et un thème « Appartenances » se lit, se modifie et se coche comme les autres."""
    forge_edit(space, ELEMENTS)
    assert (await _create(space, slug="appartenances", label="Appartenances")).status_code == 201
    assert (await _set(space, API_CRM, ["appartenances"])).status_code == 200
    assert await _keys(space, "appartenances") == ["carto_objet:application/APP-CRM"]
    renamed = await space.client.put(_url(space, "/appartenances"), json={"label": "Liens"})
    assert (renamed.status_code, renamed.json()["label"]) == (200, "Liens")
    assert (await space.client.get(_url(space, "/-"))).status_code == 404
