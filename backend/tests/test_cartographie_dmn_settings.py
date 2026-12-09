"""Personnalisation des diagrammes DMN (ticket docflow 78636c31) : types ArchiMate admis par
élément DMN (boîte à outils, « Rattacher », contrôle d'enregistrement) et style des formes,
rangés dans `cartographie/personnalisation/dmn.yaml` ; écran réservé à
`cartographie:write`."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.cartographie.decision import (
    check_decision,
    decision_path,
    new_decision_xml,
    parse_decision,
    read_decision,
    save_decision,
)
from ossie_studio.cartographie.decision_tools import (
    decision_attach_choices,
    decision_attach_types,
    decision_toolbox,
    dmn_type_styles,
)
from ossie_studio.cartographie.dmn_settings import (
    DMN_SETTINGS_PATH,
    parse_dmn_settings,
    write_dmn_settings,
)
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_cartographie_decision_editor import ALL_NAMES, FILES, SAVED

PASSWORD = "motdepasse-solide"


def _root(tmp_path: Path, settings: str | None = None) -> Path:
    for path, text in FILES.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    if settings is not None:
        (tmp_path / DMN_SETTINGS_PATH).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / DMN_SETTINGS_PATH).write_text(settings, encoding="utf-8")
    return tmp_path


def _space(tmp_path: Path, settings: str | None = None) -> Cartographie:
    return read_cartographie(_root(tmp_path, settings))


def _keys(groups: list[dict[str, object]]) -> dict[str, str]:
    return {t["cle"]: t["element"] for g in groups for t in g["outils"]}  # type: ignore[attr-defined,index]


def test_sans_parametrage_tous_les_objets(tmp_path: Path) -> None:
    """Critère 1 : aucun réglage, tous les objets pour les quatre éléments."""
    space = _space(tmp_path)
    for element in ("inputData", "knowledgeSource", "decision", "bkm"):
        names = [c["nom"] for c in decision_attach_choices(space, "decision/DEC-REMISE", element)]
        assert names == ALL_NAMES, element
    assert len(_keys(decision_toolbox(space, "decision/DEC-REMISE"))) == 7


def test_input_data_restreinte_aux_objets_metier(tmp_path: Path) -> None:
    """Critère 2 : boîte à outils et « Rattacher » d'une Input Data ne proposent plus que des
    BusinessObject ; une décision existante qui en désigne un autre est signalée à la
    lecture, sans rien perdre."""
    space = _space(tmp_path, "admis:\n  input_data: [BusinessObject]\n")
    names = [c["nom"] for c in decision_attach_choices(space, "decision/DEC-REMISE", "inputData")]
    assert names == ["Client", "Panier"]
    assert [a["name"] for a in decision_attach_types(space, "inputData")["archimate"]] == [
        "BusinessObject"
    ]
    tools = _keys(decision_toolbox(space, "decision/DEC-REMISE"))
    assert tools["OBJ-CLIENT"] == "inputData"
    # La grille tarifaire (DataObject) n'est plus admise en Input Data : posée selon la règle
    # du critère 5, sur le premier élément qui l'admet (Knowledge Source, sans réglage).
    assert tools["DAT-TARIF"] == "knowledgeSource"
    # Le XML enregistré par le composant désigne OBJ-CLIENT et PRI-REGLE : relu sans
    # problème ; une Input Data vers la grille tarifaire, elle, est signalée.
    decision = parse_decision(SAVED.replace('cle="OBJ-CLIENT" type="document-metier"',
                                            'cle="DAT-TARIF" type="objet-donnees"'))  # fmt: skip
    codes = {p.code for p in check_decision(decision, "d.dmn", decision.id, space)}
    # Avertissement, pas refus (Gael, 06/12/2026) : l'enregistrement passe.
    assert "decision_input_data_not_admitted" in codes
    assert "decision_input_data_not_allowed" not in codes


def test_type_plus_admis_enregistre_avec_avertissement(tmp_path: Path) -> None:
    """Gael, 06/12/2026 (« oui » à « enregistrer quand même, avec un avertissement ») : une
    décision qui désigne un type que le réglage n'admet plus s'enregistre ; l'avertissement
    reste signalé à la relecture."""
    root = _root(tmp_path, "admis:\n  input_data: [BusinessObject]\n")
    text = SAVED.replace('cle="OBJ-CLIENT" type="document-metier"',
                         'cle="DAT-TARIF" type="objet-donnees"')  # fmt: skip
    key = parse_decision(text).id
    save_decision(root, key, text, create=not (root / decision_path(key)).is_file())
    codes = {p.code for p in read_decision(root, key).problems}
    assert "decision_input_data_not_admitted" in codes


@pytest.mark.parametrize(
    ("element", "kind"), [("decision", "decision"), ("bkm", "business_knowledge_model")]
)
def test_decision_et_bkm_restreints_aux_principes(tmp_path: Path, element: str, kind: str) -> None:
    """Critères 3 et 4 : une décision (un BKM) ne se rattache plus qu'à un principe."""
    space = _space(tmp_path, f"admis:\n  {kind}: [Principle]\n")
    names = [c["nom"] for c in decision_attach_choices(space, "decision/DEC-REMISE", element)]
    assert names == ["Règle de fidélité", "Règle tarifaire"]
    # Les autres éléments ne sont pas touchés.
    other = "inputData"
    assert [
        c["nom"] for c in decision_attach_choices(space, "decision/DEC-REMISE", other)
    ] == ALL_NAMES


def test_type_admis_nulle_part_n_est_pas_propose(tmp_path: Path) -> None:
    """Critère 5 : un objet qu'aucun élément n'admet sort de la boîte à outils."""
    restricted = "\n".join(
        f"  {k}: [BusinessObject]"
        for k in ("input_data", "knowledge_source", "decision", "business_knowledge_model")
    )
    space = _space(tmp_path, f"admis:\n{restricted}\n")
    assert set(_keys(decision_toolbox(space, "decision/DEC-REMISE"))) == {
        "OBJ-CLIENT",
        "OBJ-PANIER",
    }


def test_styles_par_type_de_l_espace(tmp_path: Path) -> None:
    """Critères 6 et 7 : le style réglé pour BusinessObject vaut pour les types de l'espace
    bâtis dessus ; les autres gardent l'apparence standard."""
    space = _space(
        tmp_path,
        "styles:\n  BusinessObject: {fond: '#FFF4CC', trait: '#C9A400', motif: dashed}\n",
    )
    assert dmn_type_styles(space) == {
        "document-metier": {"fond": "#fff4cc", "trait": "#c9a400", "motif": "dashed"}
    }


def test_reglage_illisible_signale_sans_fermer_l_editeur(tmp_path: Path) -> None:
    """Une entrée abîmée est écartée et signalée ; le reste du réglage s'applique."""
    space = _space(
        tmp_path,
        "admis:\n  input_data: [BusinessObject]\n  inconnu: [X]\n"
        "styles:\n  BusinessObject: {fond: rouge}\n",
    )
    assert space.dmn.admitted == {"input_data": frozenset({"BusinessObject"})}
    assert space.dmn.styles == {}
    assert {p.detail for p in space.problems if p.code == "dmn_settings_invalid"} == {
        "unknown_element:inconnu",
        "fond:rouge",
    }


def test_ecriture_refuse_une_couleur_invalide(tmp_path: Path) -> None:
    """Critère 8 : couleur hors `#rrggbb` ou motif inconnu refusés, rien d'écrit ; un
    réglage vide fait disparaître le fichier."""
    root = _root(tmp_path)
    for bad in ({"styles": {"BusinessObject": {"fond": "#12"}}},
                {"styles": {"BusinessObject": {"motif": "vague"}}},
                {"admis": {"service": ["BusinessObject"]}}):  # fmt: skip
        with pytest.raises(CartographieError) as refused:
            write_dmn_settings(root, bad)
        assert refused.value.code == "dmn_settings_invalid"
        assert not (root / DMN_SETTINGS_PATH).exists()
    write_dmn_settings(root, {"admis": {"decision": ["Principle"]}, "styles": {}})
    saved = yaml.safe_load((root / DMN_SETTINGS_PATH).read_text(encoding="utf-8"))
    assert saved == {"admis": {"decision": ["Principle"]}}
    write_dmn_settings(root, {"admis": {}, "styles": {}})
    assert not (root / DMN_SETTINGS_PATH).exists()
    # Une liste vide se lit comme « pas de réglage ».
    assert parse_dmn_settings({"admis": {"decision": []}}).admitted == {}


def test_couleur_suivie_d_un_saut_de_ligne_refusee(tmp_path: Path) -> None:
    """Ticket 3535728a : `$` admettait un saut de ligne final, recopié ensuite tel quel."""
    root = _root(tmp_path)
    with pytest.raises(CartographieError) as refused:
        write_dmn_settings(root, {"styles": {"BusinessObject": {"fond": "#fff4cc\n"}}})
    assert refused.value.code == "dmn_settings_invalid"
    assert not (root / DMN_SETTINGS_PATH).exists()


# --- API ------------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, FILES)
    return space


def _url(space: ApiSpace) -> str:
    return f"{space.base}/cartographie/personnalisation/dmn"


async def test_api_lire_ecrire_et_relire(space: ApiSpace) -> None:
    """Critère 11 : le réglage s'écrit dans le brouillon (fichier du dépôt) et se relit ;
    les lignes de l'écran sont les types ArchiMate d'objet de l'espace."""
    empty = (await space.client.get(_url(space))).json()
    assert empty["reglages"] == {"admis": {}, "styles": {}}
    rows = {r["archimate"]: [t["slug"] for t in r["types"]] for r in empty["types"]}
    assert rows["BusinessObject"] == ["document-metier"]
    assert "Access" not in rows  # pas de relation
    style = {"fond": "#FFF4CC", "trait": "#C9A400", "motif": "dashed"}
    body = {"admis": {"input_data": ["BusinessObject"]}, "styles": {"BusinessObject": style}}
    saved = await space.client.put(_url(space), json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["reglages"]["admis"] == {"input_data": ["BusinessObject"]}
    again = (await space.client.get(_url(space))).json()
    assert again["reglages"]["styles"]["BusinessObject"]["fond"] == "#fff4cc"
    refused = await space.client.put(_url(space), json={"styles": {"X": {"fond": "rouge"}}})
    assert (refused.status_code, refused.json()["error"]) == (400, "carto_dmn_settings_invalid")
    # L'éditeur reçoit le style par type de l'espace, avec le contenu de la décision.
    create = {"key": "DMN-REMISE", "name": "Remise", "detail_of": "decision/DEC-REMISE"}
    assert (
        await space.client.post(f"{space.base}/cartographie/decisions", json=create)
    ).status_code == 201
    content = (
        await space.client.get(f"{space.base}/cartographie/decisions/DMN-REMISE/contenu")
    ).json()
    assert content["styles"] == {
        "document-metier": {"fond": "#fff4cc", "trait": "#c9a400", "motif": "dashed"}
    }


async def test_api_type_regle_sans_type_de_l_espace(space: ApiSpace) -> None:
    """Critère 9 : un type réglé dont plus aucun type de l'espace ne dépend est signalé
    (pour être retiré), sans gêner le reste."""
    forge_edit(space, {DMN_SETTINGS_PATH: "admis:\n  decision: [Principle, Goal]\n"})
    answer = (await space.client.get(_url(space))).json()
    assert answer["absents"] == ["Goal"]


async def test_api_reserve_a_qui_modifie_la_cartographie(app: FastAPI, space: ApiSpace) -> None:
    """Critère 10 : sans « Cartographie : modifier », l'écran est refusé (lecture comme
    écriture) ; l'éditeur, lui, garde ses styles par la route du contenu."""
    forge_edit(space, {"cartographie/decisions/dmn-lu.dmn": new_decision_xml("DMN-LU", "Lu")})
    await create_plain_user(app, "ana@example.org", PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = 'ana@example.org'")
        reader = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) "
            "VALUES ('lecteur-carto', '{spaces:read,cartographie:read}') RETURNING id"
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, reader)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ana:
        await login(ana, "ana@example.org", PASSWORD)
        assert (await ana.get(_url(space))).status_code == 403
        assert (await ana.put(_url(space), json={})).status_code == 403
        content = await ana.get(f"{space.base}/cartographie/decisions/DMN-LU/contenu")
        assert content.status_code == 200 and content.json()["styles"] == {}
