"""La section « Définitions » : le glossaire métier dans le brouillon (ticket docflow
2b3be079, epic « Définitions d'entreprise » b4ec4298).

Un fichier par définition (`definitions/<clé>.yaml`), écrit dans le brouillon puis
publié ; unicité des termes et des synonymes sans casse ni accents ; validation avant
publication ; capacités `definitions:read` / `definitions:write`.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from ossie_studio.authz.catalog import ALL_CAPABILITIES, SPACE_SCOPED
from ossie_studio.authz.paths import write_capabilities
from ossie_studio.definitions.format import (
    Culture,
    Definition,
    DefinitionError,
    conflicts,
    culture_code,
    definition_files,
    delete_definition,
    dump_definition,
    fold,
    parse_definition,
    read_definition,
    read_definitions,
    save_definition,
)
from ossie_studio.definitions.rules import DefinitionRule
from tests.conftest import create_plain_user, login
from tests.link_repo import linked_tree
from tests.space_fixture import (
    ApiSpace,
    admin_workdir,
    forge_edit,
    forge_read,
    make_api_space,
    set_credential,
)

PASSWORD = "motdepasse-solide"

ACTIF_PATH = "definitions/client-actif.yaml"
ACTIF_FILE = "cle: client-actif\nterme: Client actif\ndefinition: x\n"

CLIENT_ACTIF = {
    "key": "client-actif",
    "term": "Client actif",
    "text": "Client ayant passé une commande dans les **12 derniers mois**.\n",
    "synonyms": ["client en activité"],
    "domain": "Ventes",
    "owner": "Direction commerciale",
}


# --- Format ----------------------------------------------------------------------------------


def test_fold_sans_casse_ni_accents() -> None:
    assert fold("  Client   ACTIF ") == fold("client actif") == "client actif"
    assert fold("Client en activité") == "client en activite"
    assert fold("chiffre d\u2019affaires") == fold("Chiffre d'affaires")


def test_ecriture_deterministe_et_relue(tmp_path: Path) -> None:
    definition = Definition(
        key="client-actif",
        term="Client actif",
        text="Ligne 1\n\nLigne 2\n",
        synonyms=("client en activité",),
        domain="Ventes",
    )
    text = dump_definition(definition)
    assert text == (
        "cle: client-actif\nterme: Client actif\ndefinition: |\n  Ligne 1\n\n  Ligne 2\n"
        "synonymes:\n- client en activité\ndomaine: Ventes\n"
    )
    assert parse_definition(text) == (definition, ())
    save_definition(tmp_path, definition, create=True)
    assert (tmp_path / "definitions/client-actif.yaml").read_text(encoding="utf-8") == text


def test_conflits_de_termes_et_de_synonymes() -> None:
    actif = Definition("client-actif", "Client actif", "x", ("client en activité",))
    assert [c.code for c in conflicts(Definition("b", "client ACTIF", "x"), [actif])] == [
        "definition_term_duplicate"
    ]
    assert [c.code for c in conflicts(Definition("b", "Client en activite", "x"), [actif])] == [
        "definition_term_is_synonym"
    ]
    assert [c.code for c in conflicts(Definition("b", "B", "x", ("Client Actif",)), [actif])] == [
        "definition_synonym_is_term"
    ]
    # Elle-même (même clé) ne compte pas.
    assert conflicts(actif, [actif]) == []


def test_refus_a_l_ecriture(tmp_path: Path) -> None:
    save_definition(tmp_path, Definition("client-actif", "Client actif", "x"), create=True)
    cases: list[tuple[Definition, bool, str]] = [
        (Definition("Mauvaise Clé", "T", "x"), True, "definition_key_invalid"),
        (Definition("client-actif", "Autre", "x"), True, "definition_key_duplicate"),
        (Definition("absente", "Autre", "x"), False, "definition_not_found"),
        (Definition("vide", "  ", "x"), True, "definition_term_missing"),
        (Definition("vide", "Vide", " \n"), True, "definition_text_missing"),
        (Definition("double", "CLIENT ACTIF", "x"), True, "definition_term_duplicate"),
    ]
    for definition, create, code in cases:
        with pytest.raises(DefinitionError) as refused:
            save_definition(tmp_path, definition, create=create)
        assert refused.value.code == code, definition
    with pytest.raises(DefinitionError) as named:
        save_definition(tmp_path, Definition("double", "client ACTIF", "x"), create=True)
    assert named.value.args_dict == {
        "key": "double",
        "name": "client ACTIF",
        "other": "Client actif",
        "other_key": "client-actif",
    }
    delete_definition(tmp_path, "client-actif")
    assert not (tmp_path / "definitions/client-actif.yaml").exists()


def test_synonymes_nettoyes(tmp_path: Path) -> None:
    written = save_definition(
        tmp_path,
        Definition(
            "ca",
            " CA ",
            "Chiffre d'affaires",
            (" ca ", "chiffre d'affaires", "", "Chiffre d\u2019affaires"),
        ),
        create=True,
    )
    assert (written.term, written.synonyms) == ("CA", ("chiffre d'affaires",))


def _files(root: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(content, encoding="utf-8")
    return root


def test_regle_de_validation_fichiers_modifies_a_la_main(tmp_path: Path) -> None:
    """Fichier illisible (déjà signalé par la règle « fichier lisible »), terme vide,
    clé ≠ nom du fichier, termes en double : erreurs sur le fichier en cause."""
    root = _files(
        tmp_path,
        {
            "definitions/casse.yaml": "cle: casse\nterme: [illisible\n",
            "definitions/vide.yaml": "cle: vide\nterme: ''\ndefinition: x\n",
            "definitions/ailleurs.yaml": "cle: autre\nterme: Ailleurs\ndefinition: x\n",
            "definitions/a.yaml": "cle: a\nterme: Client actif\ndefinition: x\n",
            "definitions/b.yaml": "cle: b\nterme: CLIENT ACTIF\ndefinition: x\n",
        },
    )
    found = sorted((f.path, f.message_code, f.level) for f in DefinitionRule().check(root))
    assert found == [
        ("definitions/a.yaml", "definition_term_duplicate", "error"),
        ("definitions/ailleurs.yaml", "definition_path_mismatch", "error"),
        ("definitions/b.yaml", "definition_term_duplicate", "error"),
        ("definitions/vide.yaml", "definition_term_missing", "error"),
    ]
    glossary = read_definitions(root)
    # Triées par terme (le terme vide d'abord).
    assert [d.key for d in glossary.definitions] == ["vide", "autre", "a", "b"]
    assert any(p.code == "definition_unreadable" for p in glossary.problems)


def test_capacites_et_droit_d_ecrire_un_chemin() -> None:
    assert {"definitions:read", "definitions:write"} <= ALL_CAPABILITIES
    assert {"definitions:read", "definitions:write"} <= SPACE_SCOPED
    assert write_capabilities("definitions/client-actif.yaml") == ("definitions:write",)


# --- API -------------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/definitions{rest}"


async def _draft(space: ApiSpace) -> dict[str, str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return {o["path"]: o["state"] for o in draft["objects"]}


async def _create(space: ApiSpace, body: dict[str, Any]) -> Any:
    return await space.client.post(_url(space), json=body)


async def test_creer_puis_publier(app: FastAPI, space: ApiSpace) -> None:
    """Critère 1 : la définition apparaît dans la liste, son fichier est dans le
    brouillon ; après publication, elle est dans la branche."""
    created = await _create(space, CLIENT_ACTIF)
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["term"], body["synonyms"], body["domain"], body["state"]) == (
        "Client actif",
        ["client en activité"],
        "Ventes",
        "created",
    )
    listed = (await space.client.get(_url(space))).json()
    assert [d["term"] for d in listed["definitions"]] == ["Client actif"]
    assert listed["domains"] == ["Ventes"]
    assert (await _draft(space)) == {"definitions/client-actif.yaml": "created"}
    assert forge_read(space, "definitions/client-actif.yaml") is None
    await set_credential(app, space)
    published = await space.client.post(
        f"{space.base}/draft/publish", json={"comment": "glossaire"}
    )
    assert published.status_code == 200, published.text
    content = yaml.safe_load(forge_read(space, "definitions/client-actif.yaml") or "")
    assert content["terme"] == "Client actif"
    assert content["synonymes"] == ["client en activité"]


async def test_recherche_et_filtre(space: ApiSpace) -> None:
    """Critère 2 : « activite » trouve « Client actif » par le synonyme, sans accent."""
    await _create(space, CLIENT_ACTIF)
    await _create(
        space, {"key": "salarie", "term": "Salarié", "text": "Personne employée.", "domain": "RH"}
    )
    found = (await space.client.get(_url(space), params={"q": "activite"})).json()
    assert [d["key"] for d in found["definitions"]] == ["client-actif"]
    by_text = (await space.client.get(_url(space), params={"q": "EMPLOYEE"})).json()
    assert [d["key"] for d in by_text["definitions"]] == ["salarie"]
    by_domain = (await space.client.get(_url(space), params={"domain": "rh"})).json()
    assert [d["key"] for d in by_domain["definitions"]] == ["salarie"]
    assert (by_domain["total"], by_domain["domains"]) == (2, ["RH", "Ventes"])


async def test_unicite_refus_nomme(space: ApiSpace) -> None:
    """Critères 3 et 4 : « client ACTIF » refusée en nommant la définition existante ;
    un synonyme « Client actif » refusé."""
    await _create(space, CLIENT_ACTIF)
    same = await _create(space, {"key": "client-actif-2", "term": "client ACTIF", "text": "x"})
    assert same.status_code == 409
    assert same.json() == {
        "error": "definition_term_duplicate",
        "error_args": {
            "key": "client-actif-2",
            "name": "client ACTIF",
            "other": "Client actif",
            "other_key": "client-actif",
        },
    }
    synonym = await _create(
        space, {"key": "acheteur", "term": "Acheteur", "text": "x", "synonyms": ["Client actif"]}
    )
    assert (synonym.status_code, synonym.json()["error"]) == (409, "definition_synonym_is_term")
    assert synonym.json()["error_args"]["other_key"] == "client-actif"
    assert set(await _draft(space)) == {"definitions/client-actif.yaml"}


async def test_modifier_et_supprimer(space: ApiSpace) -> None:
    """Critère 5 : supprimer une définition marque son fichier supprimé dans le
    brouillon (une fois publiée)."""
    forge_edit(
        space,
        {ACTIF_PATH: ACTIF_FILE},
    )
    updated = await space.client.put(
        _url(space, "/client-actif"),
        json={"term": "Client actif", "text": "Nouveau texte", "domain": "Ventes"},
    )
    assert updated.status_code == 200, updated.text
    assert (updated.json()["text"], updated.json()["state"]) == ("Nouveau texte", "modified")
    assert (await space.client.delete(_url(space, "/client-actif"))).status_code == 204
    assert (await _draft(space)) == {"definitions/client-actif.yaml": "deleted"}
    assert (await space.client.get(_url(space, "/client-actif"))).status_code == 404
    assert (await space.client.get(_url(space))).json()["definitions"] == []


async def test_fichier_illisible_bloque_la_publication(app: FastAPI, space: ApiSpace) -> None:
    """Critère 6 : un fichier rendu illisible à la main est en erreur à la validation ;
    la publication est refusée."""
    await _create(space, CLIENT_ACTIF)
    forge_edit(space, {"definitions/casse.yaml": "cle: casse\nterme: [illisible\n"})
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    entries = [e for e in log["entries"] if e["path"] == "definitions/casse.yaml"]
    assert [(e["message_code"], e["blocking"]) for e in entries] == [("file_unreadable", True)]
    listed = (await space.client.get(_url(space))).json()
    assert [p["path"] for p in listed["problems"]] == ["definitions/casse.yaml"]
    shown = await space.client.get(_url(space, "/casse"))
    assert (shown.status_code, shown.json()["error"]) == (422, "definition_unreadable")
    await set_credential(app, space)
    refused = await space.client.post(f"{space.base}/draft/publish", json={"comment": "x"})
    assert refused.status_code == 409, refused.text
    assert "validation_errors" in refused.json()["error_args"]["reasons"]


async def test_termes_en_double_a_la_main_erreur_de_validation(space: ApiSpace) -> None:
    forge_edit(
        space,
        {
            "definitions/a.yaml": "cle: a\nterme: Client actif\ndefinition: x\n",
            "definitions/b.yaml": (
                "cle: b\nterme: Autre\ndefinition: x\nsynonymes:\n- CLIENT ACTIF\n"
            ),
        },
    )
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    found = sorted(
        (e["path"], e["message_code"], e["blocking"])
        for e in log["entries"]
        if e["rule"] == "definitions"
    )
    assert found == [
        ("definitions/a.yaml", "definition_term_is_synonym", True),
        ("definitions/b.yaml", "definition_synonym_is_term", True),
    ]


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


async def test_droits(app: FastAPI, space: ApiSpace) -> None:
    """Critère 7 (côté serveur) : `definitions:read` seul lit ; sans lui, l'API répond 403."""
    forge_edit(
        space,
        {ACTIF_PATH: ACTIF_FILE},
    )
    reader = await _as(app, "ana@example.org", ["spaces:read", "definitions:read"])
    try:
        assert (await reader.get(_url(space))).status_code == 200
        assert (await reader.get(_url(space, "/client-actif"))).status_code == 200
        assert (
            await reader.post(_url(space), json=CLIENT_ACTIF | {"key": "x", "term": "X"})
        ).status_code == 403
        assert (
            await reader.put(_url(space, "/client-actif"), json={"term": "T", "text": "x"})
        ).status_code == 403
        assert (await reader.delete(_url(space, "/client-actif"))).status_code == 403
    finally:
        await reader.aclose()
    outsider = await _as(app, "bob@example.org", ["spaces:read", "cartographie:read"])
    try:
        assert (await outsider.get(_url(space))).status_code == 403
        assert (await outsider.get(_url(space, "/client-actif"))).status_code == 403
    finally:
        await outsider.aclose()


async def test_liste_vide(space: ApiSpace) -> None:
    listed = (await space.client.get(_url(space))).json()
    assert listed == {"definitions": [], "problems": [], "domains": [], "total": 0}


# --- Liens symboliques du dépôt (ticket 15e80eea) ---------------------------------------------


def test_definition_derriere_un_lien_jamais_lue_ni_ecrite(tmp_path: Path) -> None:
    tree = linked_tree(
        tmp_path,
        {ACTIF_PATH: ACTIF_FILE},
        {
            "definitions/secret.yaml": "{outside}/definition.yaml",
            "definitions/copie.yaml": "client-actif.yaml",
            "definitions/casse.yaml": "nulle-part.yaml",
        },
        outside_files={"definition.yaml": "cle: secret\nterme: TERME SECRET\ndefinition: x\n"},
    )
    root = tree.root
    assert definition_files(root) == [ACTIF_PATH]
    read = read_definitions(root)
    assert [d.key for d in read.definitions] == ["client-actif"]
    assert "SECRET" not in repr(read)
    for key in ("secret", "copie", "casse"):
        assert read_definition(root, key) is None
        with pytest.raises(DefinitionError) as exc:
            delete_definition(root, key)
        assert exc.value.code == "definition_not_found"
        with pytest.raises(DefinitionError) as exc:
            save_definition(root, Definition(key, "Terme " + key, "texte"), create=True)
        assert exc.value.code == "draft_path_invalid"
        assert (root / f"definitions/{key}.yaml").is_symlink()
    assert tree.intact()


def test_dossier_definitions_derriere_un_lien_vide_et_jamais_ecrit(tmp_path: Path) -> None:
    tree = linked_tree(
        tmp_path,
        {"README.txt": "x\n"},
        {"definitions": "{outside}"},
        outside_files={"client-actif.yaml": ACTIF_FILE},
    )
    root = tree.root
    assert (root / ACTIF_PATH).is_file()  # sans garde : lue
    assert definition_files(root) == []
    assert read_definitions(root).definitions == []
    assert read_definition(root, "client-actif") is None
    with pytest.raises(DefinitionError) as exc:
        save_definition(root, Definition("neuve", "Neuve", "texte"), create=True)
    assert exc.value.code == "draft_path_invalid"
    assert tree.intact()


# --- Langue et pluriels calculés (ticket 071aa423) --------------------------------------------


def test_langue_et_case_ecrites_seulement_hors_du_defaut(tmp_path: Path) -> None:
    """Une définition d'avant (sans `langue` ni `pluriels`) se relit à l'identique ; la
    langue choisie et la case coupée s'écrivent, les pluriels calculés jamais."""
    old, invalid = parse_definition(ACTIF_FILE)
    assert (old.language, old.plurals, invalid) == ("", True, ())
    assert dump_definition(old) == ACTIF_FILE
    chosen = Definition("journal", "Journal", "x", ("registre",), language="en", plurals=False)
    text = dump_definition(chosen)
    assert text == (
        "cle: journal\nterme: Journal\ndefinition: x\nsynonymes:\n- registre\n"
        "langue: en\npluriels: false\n"
    )
    assert parse_definition(text) == (chosen, ())
    save_definition(tmp_path, chosen, create=True)
    written = (tmp_path / "definitions/journal.yaml").read_text(encoding="utf-8")
    assert written == text
    assert "journals" not in written.lower() and "journaux" not in written.lower()


def test_langue_ou_case_invalides_signalees_et_refusees(tmp_path: Path) -> None:
    root = _files(
        tmp_path,
        {
            "definitions/de.yaml": "cle: de\nterme: Kunde\ndefinition: x\nlangue: de\n",
            "definitions/non.yaml": "cle: non\nterme: Non\ndefinition: x\npluriels: 0\n",
        },
    )
    found = sorted((f.path, f.message_code, f.level) for f in DefinitionRule().check(root))
    assert found == [
        ("definitions/de.yaml", "definition_language_invalid", "error"),
        ("definitions/non.yaml", "definition_plurals_invalid", "error"),
    ]
    # Lues comme absentes : langue détectée, pluriels calculés.
    read = read_definitions(root)
    assert [(d.key, d.language, d.plurals) for d in read.definitions] == [
        ("de", "", True),
        ("non", "", True),
    ]
    with pytest.raises(DefinitionError) as refused:
        save_definition(tmp_path, Definition("kunde", "Kunde", "x", language="de"), create=True)
    assert (refused.value.code, refused.value.args_dict) == (
        "definition_language_invalid",
        {"key": "kunde", "value": "de"},
    )
    assert not (tmp_path / "definitions/kunde.yaml").exists()


async def _workdir_file(app: FastAPI, space: ApiSpace, path: str) -> str | None:
    """Le fichier tel que le brouillon de l'administrateur le voit."""
    workdir = await admin_workdir(app, space)

    def read(root: Path) -> str | None:
        target = root / path
        return target.read_text(encoding="utf-8") if target.is_file() else None

    found: str | None = await workdir.read_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, read
    )
    return found


async def test_fiche_et_liste_rendent_langue_et_pluriels(app: FastAPI, space: ApiSpace) -> None:
    """Critère : « Client actif » (langue détectée : français) montre « clients actifs » ;
    le synonyme « client en activité » donne « clients en activité ». Rien d'écrit."""
    created = await _create(space, CLIENT_ACTIF)
    assert created.status_code == 201, created.text
    expected = {
        "language": "fr",
        "language_detected": "fr",
        "language_chosen": None,
        "plurals_enabled": True,
        "plurals": ["Clients actifs", "clients en activité"],
    }
    body = created.json()
    assert {k: body[k] for k in expected} == expected
    listed = (await space.client.get(_url(space))).json()["definitions"][0]
    assert {k: listed[k] for k in expected} == expected
    written = await _workdir_file(app, space, ACTIF_PATH)
    assert written is not None
    assert "langue" not in written and "pluriels" not in written and "Clients" not in written


async def test_changer_la_langue_puis_couper_les_pluriels(app: FastAPI, space: ApiSpace) -> None:
    """Critères : la langue passe de français à anglais, le pluriel suit et la langue
    s'écrit ; la case coupée, plus aucun pluriel."""
    journal = {"key": "journal", "term": "Journal", "text": "Registre des écritures."}
    assert (await _create(space, journal)).json()["plurals"] == ["Journaux"]
    fields = {k: v for k, v in journal.items() if k != "key"}
    english = await space.client.put(_url(space, "/journal"), json=fields | {"language": "en"})
    assert english.status_code == 200, english.text
    assert (english.json()["plurals"], english.json()["language_chosen"]) == (["Journals"], "en")
    written = await _workdir_file(app, space, "definitions/journal.yaml")
    assert "langue: en\n" in (written or "")
    off = await space.client.put(
        _url(space, "/journal"), json=fields | {"language": "en", "plurals_enabled": False}
    )
    assert (off.json()["plurals"], off.json()["plurals_enabled"]) == ([], False)
    written = await _workdir_file(app, space, "definitions/journal.yaml")
    assert "pluriels: false\n" in (written or "")
    listed = (await space.client.get(_url(space))).json()["definitions"][0]
    assert listed["plurals"] == []


async def test_modifier_sans_les_nouvelles_cles_fichier_identique(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère : une définition d'avant reste lue comme avant (langue détectée) et son
    fichier ne gagne aucune clé quand on l'enregistre sans rien choisir."""
    forge_edit(space, {ACTIF_PATH: ACTIF_FILE})
    shown = (await space.client.get(_url(space, "/client-actif"))).json()
    assert (shown["language"], shown["language_chosen"], shown["plurals"]) == (
        "fr",
        None,
        ["Clients actifs"],
    )
    saved = await space.client.put(
        _url(space, "/client-actif"), json={"term": "Client actif", "text": "x"}
    )
    assert saved.status_code == 200, saved.text
    assert await _workdir_file(app, space, ACTIF_PATH) == ACTIF_FILE


async def test_langue_ou_case_invalides_refusees_a_l_ecriture(space: ApiSpace) -> None:
    refused = await _create(space, CLIENT_ACTIF | {"language": "de"})
    assert refused.status_code == 422
    assert refused.json()["error"] == "definition_language_invalid"
    not_bool = await _create(space, CLIENT_ACTIF | {"plurals_enabled": "non"})
    assert not_bool.status_code == 422
    assert set(await _draft(space)) == set()


async def test_apercu_des_pluriels_pendant_la_saisie(space: ApiSpace) -> None:
    """La fiche en édition montre la langue proposée et les pluriels avant d'enregistrer,
    calculés par le serveur (aucune copie des règles à l'écran), rien d'écrit."""
    preview = _url(space, "/apercu")
    english = await space.client.post(preview, json={"term": "Purchase order"})
    assert english.status_code == 200, english.text
    assert english.json() == {
        "language": "en",
        "language_detected": "en",
        "plurals": ["Purchase orders"],
    }
    french = await space.client.post(preview, json={"term": "Purchase order", "language": "fr"})
    assert french.json()["language"] == "fr"
    off = await space.client.post(
        preview, json={"term": "Purchase order", "plurals_enabled": False}
    )
    assert off.json()["plurals"] == []
    # Un pluriel égal au terme d'une autre définition est ignoré, sans erreur.
    await _create(space, {"key": "commandes", "term": "Commandes", "text": "x"})
    other = await space.client.post(preview, json={"key": "commande", "term": "Commande"})
    assert other.json()["plurals"] == []
    invalid = await space.client.post(preview, json={"term": "Kunde", "language": "de"})
    assert (invalid.status_code, invalid.json()["error"]) == (422, "definition_language_invalid")
    assert set(await _draft(space)) == {"definitions/commandes.yaml"}


# --- Cultures (ticket 85b7abe2) ---------------------------------------------------------------

ACTIF_EN = Culture(
    "en-GB",
    "Active customer",
    "Customer who placed an order in the last **12 months**.\n",
    "Every active customer receives the newsletter.",
)


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("en-GB", "en-GB"),
        (" EN-gb ", "en-GB"),
        ("de", "de"),
        ("pt-br", "pt-BR"),
        ("zh-hant-tw", "zh-Hant-TW"),
        ("es-419", "es-419"),
        ("", None),
        ("english", None),
        ("en_GB", None),
        ("en-GB-x", None),
    ],
)
def test_code_de_culture(raw: str, code: str | None) -> None:
    assert culture_code(raw) == code


def test_cultures_ecrites_a_la_fin_et_relues(tmp_path: Path) -> None:
    """Une définition sans culture ne change pas d'un octet ; avec, la rubrique `cultures`
    vient à la fin, définition et exemple seulement s'ils sont saisis."""
    assert dump_definition(parse_definition(ACTIF_FILE)[0]) == ACTIF_FILE
    definition = Definition(
        "client-actif", "Client actif", "x", cultures=(ACTIF_EN, Culture("de", "Aktiver Kunde"))
    )
    text = dump_definition(definition)
    assert text == ACTIF_FILE + (
        "cultures:\n"
        "- culture: en-GB\n  terme: Active customer\n"
        "  definition: |\n    Customer who placed an order in the last **12 months**.\n"
        "  exemple: Every active customer receives the newsletter.\n"
        "- culture: de\n  terme: Aktiver Kunde\n"
    )
    assert parse_definition(text) == (definition, ())
    save_definition(tmp_path, definition, create=True)
    assert (tmp_path / ACTIF_PATH).read_text(encoding="utf-8") == text


def test_cultures_nettoyees_et_refusees(tmp_path: Path) -> None:
    """Le code prend sa forme usuelle, une culture vide est écartée ; un code invalide,
    un mot vide ou une culture en double sont refusés, sans rien écrire."""
    written = save_definition(
        tmp_path,
        Definition(
            "client-actif",
            "Client actif",
            "x",
            cultures=(Culture(" EN-gb ", " Active customer ", " \n", "  "), Culture("", "")),
        ),
        create=True,
    )
    assert written.cultures == (Culture("en-GB", "Active customer"),)
    cases = [
        ((Culture("anglais", "Customer"),), "definition_culture_invalid", "anglais"),
        ((Culture("en", "  ", "x"),), "definition_culture_term_missing", "en"),
        ((Culture("en-GB", "A"), Culture("en-gb", "B")), "definition_culture_duplicate", "en-GB"),
    ]
    for cultures, code, culture in cases:
        with pytest.raises(DefinitionError) as refused:
            save_definition(
                tmp_path, Definition("autre", "Autre", "x", cultures=cultures), create=True
            )
        assert (refused.value.code, refused.value.args_dict) == (
            code,
            {"key": "autre", "culture": culture},
        )
    assert not (tmp_path / "definitions/autre.yaml").exists()


def test_cultures_mal_formees_a_la_main_signalees(tmp_path: Path) -> None:
    """Écrites à la main : seules les cultures bien formées sont lues, la première d'un
    code en double ; la rubrique est signalée en erreur avant publication."""
    root = _files(
        tmp_path,
        {
            "definitions/a.yaml": "cle: a\nterme: A\ndefinition: x\ncultures: en\n",
            "definitions/b.yaml": (
                "cle: b\nterme: B\ndefinition: x\ncultures:\n"
                "- culture: en\n  terme: Bee\n"
                "- culture: EN\n  terme: Other\n"
                "- culture: anglais\n  terme: Bee\n"
                "- culture: de\n"
                "- culture: es\n  terme: [lista]\n"
                "- texte\n"
            ),
            "definitions/c.yaml": (
                "cle: c\nterme: C\ndefinition: x\ncultures:\n- culture: en\n  terme: Sea\n"
            ),
        },
    )
    found = sorted((f.path, f.message_code, f.level) for f in DefinitionRule().check(root))
    assert found == [
        ("definitions/a.yaml", "definition_cultures_invalid", "error"),
        ("definitions/b.yaml", "definition_cultures_invalid", "error"),
    ]
    read = read_definitions(root)
    assert [(d.key, d.cultures) for d in read.definitions] == [
        ("a", ()),
        ("b", (Culture("en", "Bee"),)),
        ("c", (Culture("en", "Sea"),)),
    ]


def test_le_mot_d_une_culture_ne_heurte_aucun_terme(tmp_path: Path) -> None:
    """Le mot d'une culture n'entre pas dans l'unicité : « Commande » traduit en
    « Order » et une définition anglaise « Order » coexistent."""
    commande = Definition("commande", "Commande", "x", cultures=(Culture("en", "Order"),))
    save_definition(tmp_path, commande, create=True)
    save_definition(tmp_path, Definition("order", "Order", "x"), create=True)
    assert DefinitionRule().check(tmp_path) == []


CULTURES_BODY = [
    {"culture": "en-GB", "term": "Active customer", "text": "Ordered this year.", "example": ""},
    {"culture": "de", "term": "Aktiver Kunde", "text": "", "example": "Ein aktiver Kunde."},
]


async def test_cultures_par_l_api(app: FastAPI, space: ApiSpace) -> None:
    """La fiche rend les cultures enregistrées, la recherche trouve la définition par le
    mot d'une culture ; enregistrer sans elles les retire ; une culture invalide est
    refusée sans rien écrire."""
    created = await _create(space, CLIENT_ACTIF | {"cultures": CULTURES_BODY})
    assert created.status_code == 201, created.text
    assert created.json()["cultures"] == CULTURES_BODY
    shown = (await space.client.get(_url(space, "/client-actif"))).json()
    assert shown["cultures"] == CULTURES_BODY
    written = await _workdir_file(app, space, ACTIF_PATH)
    assert written is not None and "- culture: en-GB\n  terme: Active customer\n" in written
    for needle in ("ACTIVE CUSTOMER", "kunde"):
        found = (await space.client.get(_url(space), params={"q": needle})).json()
        assert [d["key"] for d in found["definitions"]] == ["client-actif"], needle
    fields = {k: v for k, v in CLIENT_ACTIF.items() if k != "key"}
    refused = await space.client.put(
        _url(space, "/client-actif"),
        json=fields | {"cultures": [*CULTURES_BODY, {"culture": "DE", "term": "Kunde"}]},
    )
    assert refused.status_code == 422
    assert (refused.json()["error"], refused.json()["error_args"]["culture"]) == (
        "definition_culture_duplicate",
        "de",
    )
    assert (await space.client.get(_url(space, "/client-actif"))).json()[
        "cultures"
    ] == CULTURES_BODY
    removed = await space.client.put(_url(space, "/client-actif"), json=fields)
    assert removed.status_code == 200, removed.text
    assert removed.json()["cultures"] == []
    assert "cultures" not in (await _workdir_file(app, space, ACTIF_PATH) or "")
