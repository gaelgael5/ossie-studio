"""Relier une définition à des objets de la cartographie (ticket docflow 8b25f7c6, epic
« Définitions d'entreprise » b4ec4298).

La définition cite des objets (relations comprises) par `type/CLÉ` dans la rubrique
`objets` de son fichier ; rien n'est écrit dans les objets. La fiche d'un objet retrouve
les définitions qui le citent (filtre `object` de la liste). Un objet disparu reste cité,
montré introuvable, et averti (sans bloquer) à la validation.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.definitions.format import (
    Definition,
    DefinitionError,
    dump_definition,
    parse_definition,
    read_definitions,
    save_definition,
)
from ossie_studio.definitions.links import find_object, is_object_ref
from ossie_studio.definitions.rules import DefinitionRule
from tests.space_fixture import (
    ApiSpace,
    admin_workdir,
    forge_edit,
    forge_read,
    make_api_space,
    set_credential,
)
from tests.test_definitions import _as

CRM = "application/APP-CRM"
FLUX = "flux/REL-ENVOIE"

CARTOGRAPHIE: dict[str, str | None] = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
    ),
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\ntype: object\n",
    "cartographie/objets/application/app-crm.yaml": "cle: APP-CRM\ntype: application\nnom: CRM\n",
    "cartographie/objets/application/app-erp.yaml": "cle: APP-ERP\ntype: application\nnom: ERP\n",
    "cartographie/objets/application/app-stock.yaml": (
        "cle: APP-STOCK\ntype: application\nnom: Stock\n"
    ),
    "cartographie/objets/flux/rel-envoie.yaml": (
        "cle: REL-ENVOIE\ntype: flux\nsource: application/APP-ERP\n"
        "cible: application/APP-STOCK\nnom: Envoie les commandes\n"
    ),
    "cartographie/domaines/ventes.yaml": "libelle: Ventes\n",
}

CLIENT_ACTIF: dict[str, Any] = {
    "key": "client-actif",
    "term": "Client actif",
    "text": "Client ayant commandé dans les 12 derniers mois.",
    "domain": "Ventes",
    "synonyms": ["client en activité"],
}


def _carto(root: Path) -> None:
    for path, text in CARTOGRAPHIE.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text or "", encoding="utf-8")


# --- Format et résolution --------------------------------------------------------------------


def test_objets_ecrits_dans_le_fichier_de_la_definition(tmp_path: Path) -> None:
    _carto(tmp_path)
    definition = Definition("client-actif", "Client actif", "x", objects=(CRM, FLUX))
    text = dump_definition(definition)
    assert text.endswith("objets:\n- application/APP-CRM\n- flux/REL-ENVOIE\n")
    assert parse_definition(text) == (definition, ())
    save_definition(tmp_path, definition, create=True)
    # Rien n'est écrit dans les fichiers des objets.
    assert (tmp_path / "cartographie/objets/application/app-crm.yaml").read_text() == (
        CARTOGRAPHIE["cartographie/objets/application/app-crm.yaml"]
    )


def test_reference_d_objet() -> None:
    assert is_object_ref(CRM) and is_object_ref(FLUX)
    assert not is_object_ref("APP-CRM")  # clé seule : le type est obligatoire
    assert not is_object_ref("application/app-crm")
    assert not is_object_ref("Application/APP-CRM")


def test_objet_retrouve_par_son_chemin(tmp_path: Path) -> None:
    _carto(tmp_path)
    found = find_object(tmp_path, CRM)
    assert found is not None and found.name == "CRM"
    relation = find_object(tmp_path, FLUX)
    assert relation is not None and relation.is_relation
    assert find_object(tmp_path, "application/APP-INCONNUE") is None
    # Un fichier rangé au bon chemin mais d'une autre clé ne désigne pas l'objet.
    (tmp_path / "cartographie/objets/application/app-crm.yaml").write_text(
        "cle: APP-CRM2\ntype: application\nnom: CRM\n"
    )
    assert find_object(tmp_path, CRM) is None


def test_refus_a_l_ecriture(tmp_path: Path) -> None:
    _carto(tmp_path)
    with pytest.raises(DefinitionError) as unknown:
        save_definition(
            tmp_path, Definition("a", "A", "x", objects=("application/APP-X",)), create=True
        )
    assert (unknown.value.code, unknown.value.args_dict["ref"]) == (
        "definition_object_unknown",
        "application/APP-X",
    )
    with pytest.raises(DefinitionError) as invalid:
        save_definition(tmp_path, Definition("a", "A", "x", objects=("APP-CRM",)), create=True)
    assert invalid.value.code == "definition_object_invalid"
    # Doublons écartés.
    saved = save_definition(
        tmp_path, Definition("a", "A", "x", objects=(CRM, CRM, " ")), create=True
    )
    assert saved.objects == (CRM,)


def test_objet_disparu_reste_cite_et_s_enregistre(tmp_path: Path) -> None:
    _carto(tmp_path)
    save_definition(tmp_path, Definition("a", "A", "x", objects=(CRM,)), create=True)
    (tmp_path / "cartographie/objets/application/app-crm.yaml").unlink()
    # La définition se modifie en gardant la référence disparue.
    saved = save_definition(tmp_path, Definition("a", "A", "y", objects=(CRM,)), create=False)
    assert saved.objects == (CRM,)
    findings = DefinitionRule().check(tmp_path)
    assert [(f.level, f.path, f.message_code, f.args) for f in findings] == [
        ("warning", "definitions/a.yaml", "definition_object_missing", {"key": "a", "ref": CRM})
    ]


def test_objets_mal_formes_a_la_main(tmp_path: Path) -> None:
    (tmp_path / "definitions").mkdir()
    (tmp_path / "definitions/a.yaml").write_text(
        "cle: a\nterme: A\ndefinition: x\nobjets:\n- APP-CRM\n"
    )
    (tmp_path / "definitions/b.yaml").write_text(
        "cle: b\nterme: B\ndefinition: x\nobjets: application/APP-CRM\n"
    )
    problems = [(p.path, p.code) for p in read_definitions(tmp_path).problems]
    assert problems == [
        ("definitions/a.yaml", "definition_objects_invalid"),
        ("definitions/b.yaml", "definition_objects_invalid"),
    ]


# --- API -------------------------------------------------------------------------------------


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(space, CARTOGRAPHIE)
    return space


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/definitions{rest}"


async def _citing(space: ApiSpace, ref: str) -> list[str]:
    answer = await space.client.get(_url(space), params={"object": ref})
    assert answer.status_code == 200, answer.text
    return [d["term"] for d in answer.json()["definitions"]]


async def test_relier_puis_retirer(app: FastAPI, space: ApiSpace) -> None:
    """Critères 1 et 2 : la fiche de la définition montre l'objet, la fiche de l'objet
    montre la définition ; retiré, il disparaît des deux."""
    created = await space.client.post(_url(space), json=CLIENT_ACTIF | {"objects": [CRM]})
    assert created.status_code == 201, created.text
    assert created.json()["objects"] == [
        {
            "ref": CRM,
            "type": "application",
            "key": "APP-CRM",
            "type_title": "Application",
            "name": "CRM",
            "relation": False,
            "found": True,
        }
    ]
    stored = yaml.safe_load((await _file(app, space, "definitions/client-actif.yaml")) or "")
    assert stored["objets"] == [CRM]
    assert await _citing(space, CRM) == ["Client actif"]
    assert await _citing(space, "application/APP-ERP") == []

    fields = {k: v for k, v in CLIENT_ACTIF.items() if k != "key"}
    removed = await space.client.put(_url(space, "/client-actif"), json=fields | {"objects": []})
    assert removed.status_code == 200, removed.text
    assert removed.json()["objects"] == []
    assert await _citing(space, CRM) == []


async def _file(app: FastAPI, space: ApiSpace, path: str) -> str | None:
    """Le fichier tel que le brouillon de l'administrateur le voit."""
    workdir = await admin_workdir(app, space)

    def read(root: Path) -> str | None:
        file = root / path
        return file.read_text(encoding="utf-8") if file.is_file() else None

    text: str | None = await workdir.read_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, read
    )
    return text


async def test_objet_inconnu_ou_mal_forme_refuse(space: ApiSpace) -> None:
    unknown = await space.client.post(
        _url(space), json=CLIENT_ACTIF | {"objects": ["application/APP-X"]}
    )
    assert unknown.status_code == 422
    assert unknown.json() == {
        "error": "definition_object_unknown",
        "error_args": {"key": "client-actif", "ref": "application/APP-X"},
    }
    invalid = await space.client.post(_url(space), json=CLIENT_ACTIF | {"objects": ["APP-CRM"]})
    assert (invalid.status_code, invalid.json()["error"]) == (422, "definition_object_invalid")


async def test_objet_supprime_avertissement_sans_blocage(app: FastAPI, space: ApiSpace) -> None:
    """Critère 3 : APP-CRM supprimé dans le brouillon : introuvable sur la fiche,
    avertissement à la validation, publication non bloquée."""
    created = await space.client.post(_url(space), json=CLIENT_ACTIF | {"objects": [CRM]})
    assert created.status_code == 201, created.text
    deleted = await space.client.delete(f"{space.base}/cartographie/objets/application/APP-CRM")
    assert deleted.status_code in (200, 204), deleted.text
    detail = (await space.client.get(_url(space, "/client-actif"))).json()
    assert [(o["ref"], o["found"], o["name"]) for o in detail["objects"]] == [(CRM, False, "")]
    log = (await space.client.get(f"{space.base}/draft/validation")).json()
    entries = [
        (e["path"], e["message_code"], e["args"], e["blocking"])
        for e in log["entries"]
        if e["rule"] == "definitions"
    ]
    assert entries == [
        (
            "definitions/client-actif.yaml",
            "definition_object_missing",
            {"key": "client-actif", "ref": CRM},
            False,
        )
    ]
    # La définition se modifie toujours en gardant la référence disparue.
    fields = {k: v for k, v in CLIENT_ACTIF.items() if k != "key"}
    kept = await space.client.put(_url(space, "/client-actif"), json=fields | {"objects": [CRM]})
    assert kept.status_code == 200, kept.text
    await set_credential(app, space)
    published = await space.client.post(f"{space.base}/draft/publish", json={"comment": "x"})
    assert published.status_code == 200, published.text
    assert "objets:\n- application/APP-CRM\n" in (
        forge_read(space, "definitions/client-actif.yaml") or ""
    )


async def test_relation_affichee_de_la_meme_facon(space: ApiSpace) -> None:
    """Critère 4 : une définition reliée à une relation (`flux/REL-…`)."""
    created = await space.client.post(_url(space), json=CLIENT_ACTIF | {"objects": [FLUX]})
    assert created.status_code == 201, created.text
    [entry] = created.json()["objects"]
    assert (entry["type_title"], entry["name"], entry["relation"], entry["found"]) == (
        "Flux",
        "Envoie les commandes",
        True,
        True,
    )
    assert await _citing(space, FLUX) == ["Client actif"]


async def test_sans_lire_la_cartographie_la_reference_seule(app: FastAPI, space: ApiSpace) -> None:
    """Le nom et l'existence d'un objet restent protégés par `cartographie:read`."""
    # Publiée (la lectrice n'a pas de brouillon : elle lit la branche).
    forge_edit(
        space,
        {
            "definitions/client-actif.yaml": (
                "cle: client-actif\nterme: Client actif\ndefinition: x\nobjets:\n- " + CRM + "\n"
            )
        },
    )
    reader = await _as(app, "ana@example.org", ["spaces:read", "definitions:read"])
    try:
        detail = (await reader.get(_url(space, "/client-actif"))).json()
        assert [(o["ref"], o["name"], o["found"]) for o in detail["objects"]] == [(CRM, "", None)]
    finally:
        await reader.aclose()


# --- On n'ajoute que ce qu'on peut lire (ticket 518727da) ------------------------------------


def test_sans_lire_la_cartographie_aucun_objet_ne_s_ajoute(tmp_path: Path) -> None:
    """Le refus est le même que l'objet existe ou non : il ne dit rien de la cartographie.
    Un lien déjà présent, renvoyé tel quel, n'est pas un ajout ; un lien se retire."""
    _carto(tmp_path)
    for ref in (CRM, "application/APP-X"):
        with pytest.raises(DefinitionError) as refused:
            save_definition(
                tmp_path,
                Definition("a", "A", "x", objects=(ref,)),
                create=True,
                reads_objects=False,
            )
        assert refused.value.code == "forbidden", ref
    assert not (tmp_path / "definitions/a.yaml").exists()

    save_definition(tmp_path, Definition("a", "A", "x", objects=(CRM,)), create=True)
    # L'objet déjà cité a même disparu : gardé sans regarder s'il existe.
    (tmp_path / "cartographie/objets/application/app-crm.yaml").unlink()
    kept = save_definition(
        tmp_path, Definition("a", "A", "y", objects=(CRM,)), create=False, reads_objects=False
    )
    assert (kept.text, kept.objects) == ("y", (CRM,))
    for ref in ("application/APP-ERP", "application/APP-X"):
        with pytest.raises(DefinitionError) as added:
            save_definition(
                tmp_path,
                Definition("a", "A", "y", objects=(CRM, ref)),
                create=False,
                reads_objects=False,
            )
        assert added.value.code == "forbidden", ref
    removed = save_definition(
        tmp_path, Definition("a", "A", "y"), create=False, reads_objects=False
    )
    assert removed.objects == ()


async def test_sans_lire_la_cartographie_ajouter_un_objet_repond_403(
    app: FastAPI, space: ApiSpace
) -> None:
    forge_edit(
        space,
        {
            "definitions/publiee.yaml": (
                "cle: publiee\nterme: Publiée\ndefinition: x\nobjets:\n- " + CRM + "\n"
            )
        },
    )
    writer = await _as(
        app, "ana@example.org", ["spaces:read", "definitions:read", "definitions:write"]
    )
    try:
        # Création : objet existant ou non, la même réponse.
        for ref in (CRM, "application/APP-X"):
            refused = await writer.post(_url(space), json=CLIENT_ACTIF | {"objects": [ref]})
            assert (refused.status_code, refused.json()) == (
                403,
                {"error": "forbidden", "error_args": {}},
            ), ref
        # Modification : le lien déjà là reste, le texte change.
        fields = {"term": "Publiée", "text": "Nouveau texte."}
        kept = await writer.put(_url(space, "/publiee"), json=fields | {"objects": [CRM]})
        assert kept.status_code == 200, kept.text
        assert [(o["ref"], o["found"]) for o in kept.json()["objects"]] == [(CRM, None)]
        for ref in ("application/APP-ERP", "application/APP-X"):
            added = await writer.put(_url(space, "/publiee"), json=fields | {"objects": [CRM, ref]})
            assert (added.status_code, added.json()["error"]) == (403, "forbidden"), ref
        # Rien d'autre que la modification permise n'est au brouillon.
        draft = (await writer.get(f"{space.base}/draft")).json()
        assert [o["path"] for o in draft["objects"]] == ["definitions/publiee.yaml"]
        removed = await writer.put(_url(space, "/publiee"), json=fields | {"objects": []})
        assert removed.status_code == 200 and removed.json()["objects"] == []
    finally:
        await writer.aclose()
