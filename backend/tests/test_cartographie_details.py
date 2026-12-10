"""`x-details` : le standard de détail d'un type (ticket docflow 2b16e67b, epic
« Cartographie — décisions DMN »). Décision de Gael du 30/11 pour les espaces existants :
migration explicite au brouillon, avec le repère `cartographie/format.yaml`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.api.cartographie import api_error
from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.format import FORMAT_PATH, effective_details, is_migrated
from ossie_studio.cartographie.model import check_type, details_allowed, dump_type, parse_type
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.drafts.migrations import apply_write
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

LEGACY = "title: Processus métier\nx-archimate: BusinessProcess\ntype: object\n"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    """Un espace d'avant le ticket : un type sur BusinessProcess sans `x-details`, un
    objet, et un processus BPMN qui le détaille."""
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            "cartographie/types/processus-metier.schema.yaml": LEGACY,
            "cartographie/types/role.schema.yaml": (
                "title: Rôle\nx-archimate: BusinessRole\ntype: object\n"
            ),
            "cartographie/objets/processus-metier/prc-vente.yaml": (
                "cle: PRC-VENTE\ntype: processus-metier\nnom: Vente\n"
            ),
        },
    )
    return space


def _url(space: ApiSpace, rest: str) -> str:
    return f"{space.base}/cartographie{rest}"


async def _get(space: ApiSpace, rest: str) -> dict[str, Any]:
    answer = await space.client.get(_url(space, rest))
    assert answer.status_code == 200, answer.text
    data: dict[str, Any] = answer.json()
    return data


def test_format_et_controles_du_type() -> None:
    """Critère 6 : valeur inconnue, ou portée par un type qui ne repose pas sur
    BusinessProcess, signalée ; `x-details` écrit sous `x-archimate`."""
    decision = parse_type(
        "decision", "title: Décision\nx-archimate: BusinessProcess\nx-details: dmn\ntype: object\n"
    )
    assert decision.details == ("dmn",)
    assert dump_type(decision).splitlines()[:3] == [
        "title: Décision",
        "x-archimate: BusinessProcess",
        "x-details: dmn",
    ]
    assert check_type(decision, catalog()) == []
    uml = parse_type("x", "title: X\nx-archimate: BusinessProcess\nx-details: uml\ntype: object\n")
    assert [p.code for p in check_type(uml, catalog())] == ["type_details_unknown"]
    actor = parse_type("a", "title: A\nx-archimate: BusinessActor\nx-details: bpmn\ntype: object\n")
    assert [p.code for p in check_type(actor, catalog())] == ["type_details_not_allowed"]
    # Le standard effectif : absent vaut bpmn tant que la vue n'est pas migrée.
    assert effective_details("BusinessProcess", None, migrated=False) == ("bpmn",)
    assert effective_details("BusinessProcess", None, migrated=True) == ()
    assert effective_details("BusinessProcess", ("dmn",), migrated=False) == ("dmn",)
    assert effective_details("BusinessActor", ("bpmn",), migrated=True) == ()


async def test_espace_existant_lu_comme_avant_puis_migre(space: ApiSpace) -> None:
    """Critère 5 : sans écriture, le type d'avant se détaille en BPMN ; la première
    écriture du brouillon écrit `x-details: bpmn` et pose le repère, et le processus
    rattaché le reste."""
    assert (await _get(space, "/types/processus-metier"))["details"] == ["bpmn"]
    obj = await _get(space, "/objets/processus-metier/PRC-VENTE")
    assert obj["details"] == ["bpmn"]
    # Une écriture quelconque (ici : un processus BPMN qui détaille l'objet).
    created = await space.client.post(
        _url(space, "/processus"),
        json={"key": "PRC-VENTE-DETAIL", "name": "Vente", "detail_of": "PRC-VENTE"},
    )
    assert created.status_code == 201, created.text
    detail = await _get(space, "/types/processus-metier")
    assert detail["document"]["x-details"] == "bpmn"
    assert "x-details: bpmn" in detail["yaml"]
    assert detail["details"] == ["bpmn"]
    assert (await _get(space, "/objets/processus-metier/PRC-VENTE"))["processes"] == [
        "PRC-VENTE-DETAIL"
    ]
    # Le type sans détail possible n'est pas touché.
    assert "x-details" not in (await _get(space, "/types/role"))["document"]


async def test_ajouter_un_type_avec_ou_sans_document_de_detail(space: ApiSpace) -> None:
    """Critères 1 et 2 ; `x-details` n'est plus figé à la création (ticket 2e089666)."""
    preview = await space.client.post(
        _url(space, "/types/apercu"),
        json={
            "label": "Décision",
            "slug": "decision",
            "archimate": "BusinessProcess",
            "details": "dmn",
            "trigram": "DEC",
        },
    )
    assert preview.status_code == 200, preview.text
    assert "x-details: dmn" in preview.json()["yaml"]
    created = await space.client.post(
        _url(space, "/types"),
        json={
            "label": "Décision",
            "slug": "decision",
            "archimate": "BusinessProcess",
            "details": "dmn",
            "trigram": "DEC",
        },
    )
    assert created.status_code == 201, created.text
    decision = await _get(space, "/types/decision")
    assert (decision["document"]["x-details"], decision["details"]) == ("dmn", ["dmn"])

    actor = await space.client.post(
        _url(space, "/types"),
        json={"label": "Client", "slug": "client", "archimate": "BusinessActor", "trigram": "CLI"},
    )
    assert actor.status_code == 201, actor.text
    assert "x-details" not in (await _get(space, "/types/client"))["document"]
    refused = await space.client.post(
        _url(space, "/types"),
        json={
            "label": "Acteur",
            "slug": "acteur",
            "archimate": "BusinessActor",
            "details": "bpmn",
            "trigram": "ACT",
        },
    )
    assert refused.status_code == 400
    assert {p["code"] for p in refused.json()["error_args"]["problems"]} == {
        "type_details_not_allowed"
    }

    # Plus figé depuis le ticket 2e089666 : sans document rattaché, le standard change.
    document = dict(decision["document"]) | {"x-details": "bpmn"}
    changed = await space.client.put(_url(space, "/types/decision"), json={"schema": document})
    assert changed.status_code == 200, changed.text
    assert changed.json()["details"] == ["bpmn"]


async def test_un_bpmn_ne_detaille_pas_une_decision(space: ApiSpace) -> None:
    """Critère 4 : un processus BPMN rattaché à un objet d'un type `x-details: dmn` est
    signalé ; une décision n'est pas proposée au rattachement d'un processus."""
    created = await space.client.post(
        _url(space, "/types"),
        json={
            "label": "Décision",
            "slug": "decision",
            "archimate": "BusinessProcess",
            "details": "dmn",
            "trigram": "DEC",
        },
    )
    assert created.status_code == 201, created.text
    obj = await space.client.post(
        _url(space, "/objets"), json={"key": "DEC-REMISE", "type": "decision", "name": "Remise"}
    )
    assert obj.status_code == 201, obj.text
    refused = await space.client.post(
        _url(space, "/processus"),
        json={"key": "PRC-REMISE", "name": "Remise", "detail_of": "DEC-REMISE"},
    )
    assert refused.status_code == 400
    assert {p["code"] for p in refused.json()["error_args"]["problems"]} == {
        "process_detail_not_bpmn"
    }


async def test_cartographie_neuve_pas_de_bpmn_implicite(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    """Une cartographie née après le ticket : le repère est posé à la première écriture,
    et un type sur BusinessProcess sans document de détail (« Aucun ») n'en a pas."""
    space = await make_api_space(client, app, tmp_path)
    created = await space.client.post(
        _url(space, "/types"),
        json={"label": "Étape", "slug": "etape", "archimate": "BusinessProcess", "trigram": "ETA"},
    )
    assert created.status_code == 201, created.text
    etape = await _get(space, "/types/etape")
    assert "x-details" not in etape["document"]
    assert etape["details"] == []
    listed = await _get(space, "/types")
    assert next(t for t in listed["types"] if t["slug"] == "etape")["details"] == []
    draft = (await space.client.get(f"{space.base}/draft")).json()
    assert FORMAT_PATH in {o["path"] for o in draft["objects"]}


async def test_repere_et_migration_dans_le_brouillon(space: ApiSpace) -> None:
    """Le repère et la ligne ajoutée au type sont des changements du brouillon."""
    obj = await space.client.post(
        _url(space, "/objets"), json={"key": "ROL-VENDEUR", "type": "role", "name": "Vendeur"}
    )
    assert obj.status_code == 201, obj.text
    draft = await space.client.get(f"{space.base}/draft")
    assert draft.status_code == 200, draft.text
    paths = {o["path"] for o in draft.json()["objects"]}
    assert {FORMAT_PATH, "cartographie/types/processus-metier.schema.yaml"} <= paths


# --- `x-details: sequence` (ticket 53812186, epic « Cartographie — diagrammes de séquence ») ---


def test_sequence_permise_sur_les_interactions_seulement() -> None:
    """Une séquence détaille une Interaction métier ou applicative ; BPMN et DMN restent
    réservés au Processus métier."""
    for archimate in ("BusinessInteraction", "ApplicationInteraction"):
        ctype = parse_type(
            "i", f"title: I\nx-archimate: {archimate}\nx-details: sequence\ntype: object\n"
        )
        assert ctype.details == ("sequence",)
        assert check_type(ctype, catalog()) == []
        assert effective_details(archimate, ("sequence",), migrated=False) == ("sequence",)
        # Sans la clé, une interaction n'a pas de document de détail, repère ou non.
        assert effective_details(archimate, None, migrated=False) == ()
        assert effective_details(archimate, None, migrated=True) == ()
        assert details_allowed(archimate) == ("sequence",)
        bpmn = parse_type(
            "i", f"title: I\nx-archimate: {archimate}\nx-details: bpmn\ntype: object\n"
        )
        assert [p.code for p in check_type(bpmn, catalog())] == ["type_details_not_allowed"]
        assert effective_details(archimate, ("bpmn",), migrated=True) == ()
    on_process = parse_type(
        "p", "title: P\nx-archimate: BusinessProcess\nx-details: sequence\ntype: object\n"
    )
    assert [p.code for p in check_type(on_process, catalog())] == ["type_details_not_allowed"]
    assert effective_details("BusinessProcess", ("sequence",), migrated=True) == ()
    assert details_allowed("BusinessProcess") == ("bpmn", "dmn")
    # L'interaction technologique n'est pas retenue (Gael, 2 décembre 2026).
    assert details_allowed("TechnologyInteraction") == ()
    assert details_allowed("BusinessActor") == ()


async def test_ajouter_une_interaction_detaillee_en_sequence(space: ApiSpace) -> None:
    """Ajouter « Interaction applicative » avec « Séquence » écrit `x-details: sequence`
    et le type se lit `details: sequence`, sans poser le repère de format ; un BPMN
    demandé sur une interaction est refusé."""
    created = await space.client.post(
        _url(space, "/types"),
        json={
            "label": "Interaction applicative",
            "slug": "interaction-applicative",
            "archimate": "ApplicationInteraction",
            "details": "sequence",
            "trigram": "INA",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["type"]["details"] == ["sequence"]
    interaction = await _get(space, "/types/interaction-applicative")
    assert (interaction["document"]["x-details"], interaction["details"]) == (
        "sequence",
        ["sequence"],
    )
    plain = await space.client.post(
        _url(space, "/types"),
        json={
            "label": "Échange",
            "slug": "echange",
            "archimate": "BusinessInteraction",
            "trigram": "ECH",
        },
    )
    assert plain.status_code == 201, plain.text
    assert (await _get(space, "/types/echange"))["details"] == []
    refused = await space.client.post(
        _url(space, "/types"),
        json={
            "label": "Interaction métier",
            "slug": "interaction-metier",
            "archimate": "BusinessInteraction",
            "details": "bpmn",
            "trigram": "INM",
        },
    )
    assert refused.status_code == 400
    assert {p["code"] for p in refused.json()["error_args"]["problems"]} == {
        "type_details_not_allowed"
    }
    # La clé omise garde la valeur actuelle (ticket 2e089666 : seule une liste vide retire).
    document = dict(interaction["document"]) | {"x-details": ""}
    document.pop("x-details")
    kept = await space.client.put(
        _url(space, "/types/interaction-applicative"), json={"schema": document}
    )
    assert kept.status_code == 200, kept.text  # omise : la valeur actuelle est gardée
    assert (await _get(space, "/types/interaction-applicative"))["details"] == ["sequence"]


# --- Un fichier de type illisible ne gêne que lui-même (bug 29dcd999) ----------------------

BROKEN = "cartographie/types/casse.schema.yaml"
MERGE_CONFLICT = "<<<<<<< HEAD\ntitle: A\n=======\ntitle: B\n>>>>>>> x\n"
# Les quatre contenus du ticket : tous donnent `type_unreadable` à la lecture.
UNREADABLE_TYPES = {
    "yaml_invalide": "title: [oups\n",
    "fichier_vide": "",
    "conflit_de_fusion": MERGE_CONFLICT,
    "x_relations_mal_forme": "title: A\nx-archimate: ApplicationComponent\nx-relations: 3\n",
}


def _view(tmp_path: Path, files: dict[str, str | bytes]) -> Path:
    for rel, content in files.items():
        file = tmp_path / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            file.write_bytes(content)
        else:
            file.write_text(content, encoding="utf-8")
    return tmp_path


def _unrelated_write(view: Path) -> None:
    (view / "referentiels").mkdir()


@pytest.mark.parametrize("content", UNREADABLE_TYPES.values(), ids=UNREADABLE_TYPES.keys())
def test_type_illisible_ecriture_sans_rapport_reussit_et_lecture_le_signale(
    tmp_path: Path, content: str
) -> None:
    """Critère 1 : dans une vue sans repère, le type illisible est sauté par la migration
    (l'écriture d'un autre domaine passe) et reste signalé par la lecture, tel quel."""
    root = _view(
        tmp_path,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\ntype: object\n"
            ),
            BROKEN: content,
        },
    )
    apply_write(root, _unrelated_write)
    assert (root / "referentiels").is_dir()
    assert (root / BROKEN).read_text(encoding="utf-8") == content
    assert not is_migrated(root)  # aucun type d'avant lisible : pas de repère
    assert [(p.path, p.code) for p in read_cartographie(root).problems] == [
        (BROKEN, "type_unreadable")
    ]


def test_type_illisible_migration_des_types_lisibles_faite(tmp_path: Path) -> None:
    """Critère 2 : à côté d'un type illisible et d'un type non UTF-8 (tous deux sautés),
    le type lisible d'avant reçoit `x-details: bpmn` et le repère est posé."""
    legacy = "cartographie/types/processus-metier.schema.yaml"
    latin = "cartographie/types/latin.schema.yaml"
    latin_bytes = "title: Procédé\nx-archimate: BusinessProcess\n".encode("latin-1")
    root = _view(tmp_path, {legacy: LEGACY, BROKEN: MERGE_CONFLICT, latin: latin_bytes})
    apply_write(root, _unrelated_write)
    # Écriture en aller-retour (14bb8eb8) : seule la ligne ajoutée bouge, en fin de fichier.
    assert (root / legacy).read_text(encoding="utf-8") == LEGACY + "x-details: bpmn\n"
    assert is_migrated(root)
    assert (root / BROKEN).read_text(encoding="utf-8") == MERGE_CONFLICT
    assert (root / latin).read_bytes() == latin_bytes


def test_type_illisible_repere_pose_apres_creation_d_un_type_sans_detail(tmp_path: Path) -> None:
    """Le second passage (après l'écriture) saute aussi le type illisible : un type sur
    BusinessProcess créé sans document de détail fait poser le repère."""
    root = _view(tmp_path, {BROKEN: UNREADABLE_TYPES["yaml_invalide"]})
    created = root / "cartographie/types/etape.schema.yaml"

    def create_type(view: Path) -> None:
        (view / "cartographie/types/etape.schema.yaml").write_text(
            "title: Étape\nx-archimate: BusinessProcess\ntype: object\n", encoding="utf-8"
        )

    apply_write(root, create_type)
    assert is_migrated(root)
    assert "x-details" not in created.read_text(encoding="utf-8")


async def test_type_illisible_les_ecritures_de_l_espace_passent(space: ApiSpace) -> None:
    """Critères 1 et 2 par les routes : avec un type illisible venu de Git, un objet de
    cartographie et un référentiel se créent, et la migration des types
    lisibles est rangée dans le brouillon."""
    forge_edit(space, {BROKEN: MERGE_CONFLICT})
    obj = await space.client.post(
        _url(space, "/objets"), json={"key": "ROL-VENDEUR", "type": "role", "name": "Vendeur"}
    )
    assert obj.status_code == 201, obj.text
    # Un autre domaine : hors des routes de cartographie, rien ne rattrapait l'erreur.
    referentiel = await space.client.post(
        f"{space.base}/referentiels", json={"label": "Pays", "slug": "pays"}
    )
    assert referentiel.status_code == 201, referentiel.text
    assert (await _get(space, "/types/processus-metier"))["document"]["x-details"] == "bpmn"
    draft = (await space.client.get(f"{space.base}/draft")).json()
    paths = {o["path"] for o in draft["objects"]}
    assert FORMAT_PATH in paths
    assert BROKEN not in paths  # travail humain dans Git : jamais réécrit
    listed = await _get(space, "/types")
    assert "casse" not in {t["slug"] for t in listed["types"]}


async def test_migration_en_echec_refus_nomme_sur_toutes_les_routes_d_ecriture(
    space: ApiSpace,
) -> None:
    """Décision de Gael (29dcd999) : une migration du brouillon qui échoue (ici, le repère
    `cartographie/format.yaml` est un dossier dans Git) refuse l'écriture par un refus nommé
    qui désigne le fichier, sur une route de cartographie comme sur une autre ; rien n'est
    rangé au brouillon. Avant : `IsADirectoryError`, réponse 500."""
    forge_edit(space, {f"{FORMAT_PATH}/note.txt": "un dossier à la place du repère\n"})
    obj = await space.client.post(
        _url(space, "/objets"), json={"key": "ROL-VENDEUR", "type": "role", "name": "Vendeur"}
    )
    referentiel = await space.client.post(
        f"{space.base}/referentiels", json={"label": "Pays", "slug": "pays"}
    )
    for refused in (obj, referentiel):
        assert refused.status_code == 409, refused.text
        body = refused.json()
        assert body["error"] == "draft_migration_failed"
        assert body["error_args"]["path"] == FORMAT_PATH
        assert body["error_args"]["detail"]
        assert str(space.tmp) not in body["error_args"]["detail"]
    draft = (await space.client.get(f"{space.base}/draft")).json()
    assert draft["objects"] == []


def test_type_illisible_refus_d_api_connu_de_l_ecran() -> None:
    """Critère 4 : un refus `type_unreadable` qui atteint une route de cartographie devient
    une erreur d'API nommée (avant : `ValueError`, code inconnu, donc 500)."""
    with pytest.raises(CartographieError) as refused:
        parse_type("casse", MERGE_CONFLICT)
    error = api_error(refused.value)
    assert (error.code, error.status_code) == ("carto_type_unreadable", 400)
    assert error.args_dict["detail"]


async def test_extension_de_type_illisible_refus_nomme_a_l_enregistrement(
    space: ApiSpace,
) -> None:
    """Critère 4 : enregistrer un type dont le fichier d'extension est illisible rend un
    refus nommé (code connu de l'écran, détail de lecture), jamais une réponse 500."""
    forge_edit(space, {"cartographie/types/role.extend.yaml": "referentiels: [oups\n"})
    role = await _get(space, "/types/role")
    refused = await space.client.put(_url(space, "/types/role"), json={"schema": role["document"]})
    assert refused.status_code == 400, refused.text
    body = refused.json()
    assert body["error"] == "carto_type_extend_unreadable"
    assert body["error_args"]["detail"]
