"""Le modèle des définitions : des propriétés ajoutées à tout le glossaire, éditées dans la
page Réglages (ticket docflow 9e8b6b9c, epic « Définitions d'entreprise » b4ec4298).

Exemples inventés : le glossaire d'une librairie en ligne.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.authz.paths import write_capabilities
from ossie_studio.definitions.format import (
    Definition,
    DefinitionError,
    definition_files,
    dump_definition,
    parse_definition,
    read_definitions,
    save_definition,
)
from ossie_studio.definitions.model import (
    BREAKS,
    IN_USE,
    RESERVED,
    ModelError,
    model_detail,
    read_settings,
    save_model,
)
from ossie_studio.definitions.rules import DefinitionRule
from ossie_studio.definitions.values import MODEL_PATH
from tests.conftest import create_plain_user, login
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

PASSWORD = "motdepasse-solide"

SOURCE = {"type": "string", "title": "Source réglementaire"}
STATUT = {"type": "string", "title": "Statut éditorial", "enum": ["brouillon", "valide"]}
MODEL: dict[str, Any] = {
    "type": "object",
    "properties": {"source_reglementaire": SOURCE, "statut": STATUT},
}
EBOOK = Definition("livre-numerique", "Livre numérique", "Ouvrage diffusé en fichier.\n")
POCHE = Definition("livre-de-poche", "Livre de poche", "Ouvrage au format réduit.\n")


def _with(definition: Definition, **values: Any) -> Definition:
    return Definition(**{**definition.__dict__, "properties": values})


# --- Format et modèle --------------------------------------------------------------------------


def test_sans_valeur_le_fichier_d_une_definition_reste_identique(tmp_path: Path) -> None:
    """Critère 1 : avec un modèle mais sans valeur, mêmes octets qu'avant le ticket."""
    before = dump_definition(EBOOK)
    save_model(tmp_path, MODEL)
    save_definition(tmp_path, EBOOK, create=True)
    assert (tmp_path / "definitions/livre-numerique.yaml").read_text(encoding="utf-8") == before
    assert "proprietes" not in before


def test_valeurs_rangees_a_part_et_relues(tmp_path: Path) -> None:
    save_model(tmp_path, MODEL)
    written = save_definition(
        tmp_path, _with(EBOOK, statut="valide", source_reglementaire="Code du livre"), create=True
    )
    text = (tmp_path / "definitions/livre-numerique.yaml").read_text(encoding="utf-8")
    assert text.endswith(
        "proprietes:\n  statut: valide\n  source_reglementaire: Code du livre\n"
    ), text
    assert text.startswith("cle: livre-numerique\nterme: Livre numérique\n")
    assert parse_definition(text) == (written, ())


def test_le_modele_n_est_jamais_lu_comme_une_definition(tmp_path: Path) -> None:
    save_model(tmp_path, MODEL)
    assert (tmp_path / MODEL_PATH).is_file()
    assert definition_files(tmp_path) == []
    assert read_definitions(tmp_path).problems == []


def test_nom_egal_a_un_champ_fixe_refuse(tmp_path: Path) -> None:
    with pytest.raises(ModelError) as refused:
        save_model(tmp_path, {"type": "object", "properties": {"terme": SOURCE}})
    assert (refused.value.code, refused.value.args_dict) == (RESERVED, {"property": "terme"})
    assert not (tmp_path / MODEL_PATH).exists()


def test_retirer_une_propriete_renseignee_refuse_en_nommant(tmp_path: Path) -> None:
    """Critère : refusé en nommant les deux définitions ; vidées, le retrait passe."""
    save_model(tmp_path, MODEL)
    save_definition(tmp_path, _with(EBOOK, statut="valide"), create=True)
    save_definition(tmp_path, _with(POCHE, statut="brouillon"), create=True)
    without = {"type": "object", "properties": {"source_reglementaire": SOURCE}}
    with pytest.raises(ModelError) as refused:
        save_model(tmp_path, without)
    assert refused.value.code == IN_USE
    assert refused.value.args_dict == {
        "property": "statut",
        "definitions": "Livre de poche, Livre numérique",
        "keys": ["livre-de-poche", "livre-numerique"],
    }
    save_definition(tmp_path, EBOOK, create=False)
    save_definition(tmp_path, POCHE, create=False)
    save_model(tmp_path, without)
    assert list(model_detail(tmp_path)["document"]["properties"]) == ["source_reglementaire"]


def test_retirer_aussi_les_valeurs_sur_demande(tmp_path: Path) -> None:
    """Ticket 193337c5 : confirmé (`drop_removed`), le retrait emporte les valeurs des deux
    définitions ; les autres valeurs et les définitions qui ne la renseignent pas restent."""
    save_model(tmp_path, MODEL)
    save_definition(
        tmp_path, _with(EBOOK, statut="valide", source_reglementaire="Code du livre"), create=True
    )
    save_definition(tmp_path, _with(POCHE, statut="brouillon"), create=True)
    autre = Definition("liseuse", "Liseuse", "Appareil de lecture.\n")
    save_definition(tmp_path, autre, create=True)
    untouched = (tmp_path / "definitions/liseuse.yaml").read_text(encoding="utf-8")
    without = {"type": "object", "properties": {"source_reglementaire": SOURCE}}
    save_model(tmp_path, without, drop_removed=True)
    glossary = read_definitions(tmp_path)
    assert glossary.get("livre-numerique").properties == {  # type: ignore[union-attr]
        "source_reglementaire": "Code du livre"
    }
    assert glossary.get("livre-de-poche").properties == {}  # type: ignore[union-attr]
    assert (tmp_path / "definitions/liseuse.yaml").read_text(encoding="utf-8") == untouched
    assert list(model_detail(tmp_path)["document"]["properties"]) == ["source_reglementaire"]


def test_retirer_aussi_les_valeurs_ne_touche_pas_un_renommage(tmp_path: Path) -> None:
    save_model(tmp_path, MODEL)
    save_definition(tmp_path, _with(EBOOK, statut="valide"), create=True)
    renamed = {"type": "object", "properties": {"source_reglementaire": SOURCE, "etat": STATUT}}
    save_model(tmp_path, renamed, drop_removed=True)
    assert read_definitions(tmp_path).get("livre-numerique").properties == {  # type: ignore[union-attr]
        "etat": "valide"
    }


def test_le_detail_nomme_les_definitions_qui_renseignent(tmp_path: Path) -> None:
    """La confirmation de l'écran nomme les définitions dont les valeurs partiront."""
    save_model(tmp_path, MODEL)
    save_definition(tmp_path, _with(EBOOK, statut="valide"), create=True)
    save_definition(tmp_path, _with(POCHE, statut="brouillon"), create=True)
    assert model_detail(tmp_path)["usage_terms"] == {
        "source_reglementaire": [],
        "statut": ["Livre de poche", "Livre numérique"],
    }


def test_renommer_fait_suivre_valeurs_et_reglages(tmp_path: Path) -> None:
    save_model(tmp_path, MODEL, {"statut": {"note": "réglage gardé"}})
    save_definition(tmp_path, _with(EBOOK, statut="valide"), create=True)
    renamed = {"type": "object", "properties": {"source_reglementaire": SOURCE, "etat": STATUT}}
    save_model(tmp_path, renamed)
    assert read_definitions(tmp_path).get("livre-numerique").properties == {  # type: ignore[union-attr]
        "etat": "valide"
    }
    assert read_settings(tmp_path) == {"etat": {"note": "réglage gardé"}}


def test_un_modele_qui_rend_une_definition_non_conforme_est_refuse(tmp_path: Path) -> None:
    save_model(tmp_path, MODEL)
    save_definition(tmp_path, EBOOK, create=True)
    with pytest.raises(ModelError) as refused:
        save_model(tmp_path, {**MODEL, "required": ["statut"]})
    assert refused.value.code == BREAKS
    assert refused.value.args_dict["definitions"] == "Livre numérique"


def test_valeur_hors_de_la_liste_refusee(tmp_path: Path) -> None:
    save_model(tmp_path, MODEL)
    with pytest.raises(DefinitionError) as refused:
        save_definition(tmp_path, _with(EBOOK, statut="epuise"), create=True)
    assert refused.value.code == "definition_property_invalid"
    assert refused.value.args_dict["property"] == "statut"
    with pytest.raises(DefinitionError) as unknown:
        save_definition(tmp_path, _with(EBOOK, prix=12), create=True)
    assert unknown.value.code == "definition_property_unknown"
    assert not (tmp_path / "definitions/livre-numerique.yaml").exists()


def test_ecrire_sans_les_valeurs_ne_les_efface_pas(tmp_path: Path) -> None:
    save_model(tmp_path, MODEL)
    save_definition(tmp_path, _with(EBOOK, statut="valide"), create=True)
    changed = Definition(EBOOK.key, EBOOK.term, "Nouveau texte.\n")
    kept = save_definition(tmp_path, changed, create=False, keep_properties=True)
    assert kept.properties == {"statut": "valide"}
    cleared = save_definition(tmp_path, changed, create=False)
    assert cleared.properties == {}


def test_valeur_modifiee_a_la_main_signalee_sans_bloquer_la_lecture(tmp_path: Path) -> None:
    save_model(tmp_path, MODEL)
    path = tmp_path / "definitions/livre-numerique.yaml"
    path.write_text(dump_definition(EBOOK) + "proprietes:\n  statut: epuise\n", encoding="utf-8")
    glossary = read_definitions(tmp_path)
    assert glossary.get("livre-numerique") is not None
    found = [(f.path, f.message_code, f.level) for f in DefinitionRule().check(tmp_path)]
    assert found == [("definitions/livre-numerique.yaml", "definition_property_invalid", "error")]


def test_modele_mal_forme_a_la_main_signale(tmp_path: Path) -> None:
    (tmp_path / MODEL_PATH).parent.mkdir(parents=True)
    (tmp_path / MODEL_PATH).write_text(
        "type: object\nproperties:\n  terme:\n    type: string\n", encoding="utf-8"
    )
    found = [(f.path, f.message_code, f.level) for f in DefinitionRule().check(tmp_path)]
    assert found == [(MODEL_PATH, RESERVED, "error")]


def test_ecrire_le_modele_demande_le_droit_de_la_cartographie() -> None:
    assert write_capabilities(MODEL_PATH) == ("cartographie:write",)
    assert write_capabilities("definitions/livre-numerique.yaml") == ("definitions:write",)


# --- API ---------------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _model_url(space: ApiSpace) -> str:
    return f"{space.base}/definitions/-/modele"


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/definitions{rest}"


async def _as(app: FastAPI, email: str, capabilities: list[str]) -> AsyncClient:
    await create_plain_user(app, email, PASSWORD)
    async with app.state.pool.acquire() as conn:
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
        profile = await conn.fetchval(
            "INSERT INTO profiles (name, capabilities) VALUES ($1, $2) RETURNING id",
            email,
            capabilities,
        )
        await conn.execute("UPDATE users SET profile_id = $2 WHERE id = $1", user_id, profile)
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    await login(client, email, PASSWORD)
    return client


EBOOK_FILE = "cle: livre-numerique\nterme: Livre numérique\ndefinition: x\n"
FIELDS = {"term": "Livre numérique", "text": "x"}


async def test_le_modele_puis_les_valeurs_par_deux_personnes(app: FastAPI, space: ApiSpace) -> None:
    """Critère 2 : `cartographie:write` ajoute les propriétés ; `definitions:write` seul les
    renseigne, enregistre et relit."""
    forge_edit(space, {"definitions/livre-numerique.yaml": EBOOK_FILE})
    designer = await _as(
        app, "ana@example.org", ["spaces:read", "definitions:read", "cartographie:write"]
    )
    editor = await _as(
        app, "bob@example.org", ["spaces:read", "definitions:read", "definitions:write"]
    )
    try:
        saved = await designer.put(_model_url(space), json={"schema": MODEL})
        assert saved.status_code == 200, saved.text
        assert (saved.json()["state"], saved.json()["usage"]) == (
            "created",
            {"source_reglementaire": 0, "statut": 0},
        )
        # Le modèle est dans le brouillon de ana : bob ne le voit qu'une fois publié.
        assert (await editor.get(_model_url(space))).json()["document"]["properties"] == {}
        forge_edit(space, {MODEL_PATH: (await designer.get(_model_url(space))).json()["yaml"]})
        assert list((await editor.get(_model_url(space))).json()["document"]["properties"]) == [
            "source_reglementaire",
            "statut",
        ]
        values = {"source_reglementaire": "Code du livre", "statut": "valide"}
        put = await editor.put(
            _url(space, "/livre-numerique"), json=FIELDS | {"added_properties": values}
        )
        assert put.status_code == 200, put.text
        assert (await editor.get(_url(space, "/livre-numerique"))).json()[
            "added_properties"
        ] == values
        # Une valeur hors de la liste est refusée, comme par l'écran.
        refused = await editor.put(
            _url(space, "/livre-numerique"), json=FIELDS | {"added_properties": {"statut": "x"}}
        )
        assert (refused.status_code, refused.json()["error"]) == (
            422,
            "definition_property_invalid",
        )
        # Sans `added_properties`, les valeurs restent.
        again = await editor.put(_url(space, "/livre-numerique"), json=FIELDS)
        assert again.json()["added_properties"] == values
    finally:
        await designer.aclose()
        await editor.aclose()


async def test_droits_du_modele(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : `definitions:read` sans `cartographie:write` lit, n'écrit pas ; sans
    `definitions:read`, l'API refuse."""
    reader = await _as(app, "ana@example.org", ["spaces:read", "definitions:read"])
    mapper = await _as(app, "bob@example.org", ["spaces:read", "cartographie:write"])
    try:
        assert (await reader.get(_model_url(space))).status_code == 200
        assert (await reader.put(_model_url(space), json={"schema": MODEL})).status_code == 403
        assert (await mapper.get(_model_url(space))).status_code == 403
        assert (await mapper.put(_model_url(space), json={"schema": MODEL})).status_code == 403
    finally:
        await reader.aclose()
        await mapper.aclose()


async def test_refus_du_modele_par_l_api(space: ApiSpace) -> None:
    reserved = await space.client.put(
        _model_url(space), json={"schema": {"type": "object", "properties": {"terme": SOURCE}}}
    )
    assert (reserved.status_code, reserved.json()) == (
        422,
        {"error": RESERVED, "error_args": {"property": "terme"}},
    )
    assert (await space.client.put(_model_url(space), json={"schema": MODEL})).status_code == 200
    created = await space.client.post(
        _url(space),
        json={"key": "livre-numerique", **FIELDS, "added_properties": {"statut": "valide"}},
    )
    assert created.status_code == 201, created.text
    removed = await space.client.put(
        _model_url(space),
        json={"schema": {"type": "object", "properties": {"source_reglementaire": SOURCE}}},
    )
    assert (removed.status_code, removed.json()["error"]) == (409, IN_USE)
    assert removed.json()["error_args"]["definitions"] == "Livre numérique"
    # Ticket 193337c5 : avec la demande, le modèle et la définition sont écrits ensemble.
    dropped = await space.client.put(
        _model_url(space),
        json={
            "schema": {"type": "object", "properties": {"source_reglementaire": SOURCE}},
            "drop_removed": True,
        },
    )
    assert dropped.status_code == 200, dropped.text
    assert dropped.json()["usage"] == {"source_reglementaire": 0}
    assert (await space.client.get(_url(space, "/livre-numerique"))).json().get(
        "added_properties"
    ) in (None, {})
