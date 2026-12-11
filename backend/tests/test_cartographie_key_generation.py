"""Identifiants générés (epic d7de066e, ticket bf0709ed) : créer un objet d'un type à règle
active — clé calculée, contrôle d'unicité et nouvel essai.

Jeu de test du ticket : type Flux à règle active (`TYPE_RULE`, `FLX-00001`…), type
Application sans règle. La formule du ticket s'écrit dans la grammaire d'urban-json 0.9.0
(question posée à Gael au ticket 1) : `upper(slugify(concat([get(type(), "trigram"), …])))`.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie import key_generation
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.key_counters import (
    MemoryCounters,
    counters_scope,
    db_counter_values,
)
from ossie_studio.cartographie.key_generation import (
    MAX_ATTEMPTS,
    attempts_for,
    generate_key,
    generation_scope,
)
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.space import read_cartographie, save_object, save_objects
from tests.space_fixture import ApiSpace, admin_workdir, forge_edit, make_api_space
from tests.test_cartographie_imports import _declare, _import
from tests.test_cartographie_key_rules import SOURCE_RULE, TYPE_RULE
from tests.test_kind_rights_cartographie import WRITE, _as, _profile, _team_member

FLUX_DIR = "cartographie/objets/flux"
EXTEND = "cartographie/types/flux.extend.yaml"
# Règle sans `sequence` : la clé ne dépend que du nom (critère 5).
NAME_RULE = 'upper(slugify(concat([get(type(), "trigram"), "-", $.nom])))'
TYPES = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\nx-archimate: ApplicationComponent\nx-trigram: APP\n"
        "type: object\nproperties:\n  trigram:\n    type: string\n"
    ),
    "cartographie/types/flux.schema.yaml": (
        "title: Flux\nx-archimate: ApplicationComponent\nx-trigram: FLX\n"
        "type: object\nproperties:\n  source:\n    type: string\n"
    ),
    "cartographie/objets/application/portail.yaml": (
        "cle: PORTAIL\ntype: application\nnom: Portail client\nproprietes:\n  trigram: PCL\n"
    ),
    "cartographie/objets/application/vitrine.yaml": (
        "cle: VITRINE\ntype: application\nnom: Vitrine\n"
    ),
}


def _rule(formula: str, active: bool = True) -> str:
    return f"identifiant:\n  actif: {'true' if active else 'false'}\n  formule: '{formula}'\n"


def _flux_file(key: str, name: str | None = None) -> tuple[str, str]:
    return (f"{FLUX_DIR}/{key.lower()}.yaml", f"cle: {key}\ntype: flux\nnom: {name or key}\n")


async def _space(
    client: AsyncClient, app: FastAPI, tmp: Path, extra: dict[str, str] | None = None
) -> ApiSpace:
    space = await make_api_space(client, app, tmp)
    forge_edit(space, {**TYPES, EXTEND: _rule(TYPE_RULE), **(extra or {})})
    return space


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    return await _space(client, app, tmp_path)


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/cartographie/objets{rest}"


async def _create(
    space: ApiSpace,
    type_slug: str = "flux",
    key: str = "",
    client: AsyncClient | None = None,
    **body: Any,
) -> Any:
    payload = {"key": key, "type": type_slug, "name": body.pop("name", "Un flux"), **body}
    return await (client or space.client).post(_url(space), json=payload)


async def _draft_files(app: FastAPI, space: ApiSpace, folder: str = FLUX_DIR) -> dict[str, str]:
    """Les fichiers d'un dossier tels que la vue de la personne (l'admin) les contient."""
    workdir = await admin_workdir(app, space)

    def read(root: Path) -> dict[str, str]:
        base = root / folder
        if not base.is_dir():
            return {}
        return {f"{folder}/{f.name}": f.read_text(encoding="utf-8") for f in base.glob("*.yaml")}

    return await workdir.read_branch(
        uuid.UUID(space.space_id), "work/principale", space.url, "x", None, read
    )


async def _counters(app: FastAPI, space: ApiSpace) -> dict[str, int]:
    async with app.state.pool.acquire() as conn:
        return await db_counter_values(conn, uuid.UUID(space.space_id))


async def test_application_sans_regle_la_cle_se_saisit(app: FastAPI, space: ApiSpace) -> None:
    """Critère 1 : un type sans règle active garde la clé saisie à la main ; sans clé, la
    création est refusée comme avant. Aucun compteur ne bouge."""
    created = await _create(space, "application", "APP-COMPTA", name="Compta")
    assert created.status_code == 201, created.text
    assert created.json()["key"] == "APP-COMPTA"
    missing = await _create(space, "application", "", name="Sans clé")
    assert missing.status_code == 400, missing.text
    assert missing.json()["error"] == "carto_object_invalid"
    assert await _counters(app, space) == {}


async def test_creer_des_flux_cle_calculee_et_suivante(app: FastAPI, space: ApiSpace) -> None:
    """Critères 2 et 3 : sans clé, la clé d'un flux est calculée par la formule du type à
    l'enregistrement (`FLX-00001`, fichier `flx-00001.yaml`), puis `FLX-00002`."""
    first = await _create(space, name="Commandes")
    assert first.status_code == 201, first.text
    assert (first.json()["key"], first.json()["ref"]) == ("FLX-00001", "flux/FLX-00001")
    second = await _create(space, name="Factures")
    assert second.status_code == 201, second.text
    assert second.json()["key"] == "FLX-00002"
    files = await _draft_files(app, space)
    assert sorted(files) == [f"{FLUX_DIR}/flx-00001.yaml", f"{FLUX_DIR}/flx-00002.yaml"]
    assert "cle: FLX-00001" in files[f"{FLUX_DIR}/flx-00001.yaml"]
    assert "nom: Commandes" in files[f"{FLUX_DIR}/flx-00001.yaml"]
    assert await _counters(app, space) == {"flx": 2}


async def test_une_cle_deja_saisie_est_sautee(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """Critère 4 : `FLX-00003` existe déjà (saisi à la main avant l'activation) : la création
    suivante donne `FLX-00004`, sans erreur."""
    path, text = _flux_file("FLX-00003", "Saisi à la main")
    space = await _space(client, app, tmp_path, {path: text})
    keys = []
    for name in ("Un", "Deux", "Trois"):
        created = await _create(space, name=name)
        assert created.status_code == 201, created.text
        keys.append(created.json()["key"])
    assert keys == ["FLX-00001", "FLX-00002", "FLX-00004"]
    assert (await _draft_files(app, space))[path] == text
    assert await _counters(app, space) == {"flx": 4}


async def test_regle_sans_sequence_identifiant_deja_pris(
    app: FastAPI, client: AsyncClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Critère 5 : règle sans `sequence` et un objet de même nom existe : la création est
    refusée, « identifiant déjà pris », après un seul nouvel essai ; rien n'est écrit."""
    path, text = _flux_file("FLX-COMMANDES", "Commandes")
    space = await _space(client, app, tmp_path, {path: text, EXTEND: _rule(NAME_RULE)})
    calls: list[tuple[Any, ...]] = []
    real = key_generation.sandbox_runner

    def counting(args: tuple[Any, ...]) -> Any:
        calls.append(args)
        return real(args)

    monkeypatch.setattr(key_generation, "sandbox_runner", counting)
    refused = await _create(space, name="Commandes")
    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["error"] == "carto_key_rule_key_taken"
    assert body["error_args"]["key"] == "FLX-COMMANDES"
    assert body["error_args"]["attempts"] == 2
    # Une évaluation par essai (la règle ne cherche ni objet ni numéro) : l'essai, puis un seul
    # nouvel essai.
    assert len(calls) == 2
    assert sorted(await _draft_files(app, space)) == [path]
    # Un autre nom donne une clé libre.
    other = await _create(space, name="Factures")
    assert other.status_code == 201, other.text
    assert other.json()["key"] == "FLX-FACTURES"


async def test_deux_creations_simultanees_deux_cles(app: FastAPI, space: ApiSpace) -> None:
    """Critère 6 : deux créations simultanées de flux donnent deux clés différentes — par la
    même personne (même brouillon) comme par deux personnes (deux brouillons, qui ne se
    voient pas : seul le compteur les sépare)."""
    await _team_member(app, "bea@example.org", await _profile(app, WRITE, {}))
    same = await asyncio.gather(_create(space, name="Un"), _create(space, name="Deux"))
    assert [r.status_code for r in same] == [201, 201], [r.text for r in same]
    async with _as(app, "bea@example.org") as bea:
        apart = await asyncio.gather(
            _create(space, name="Trois"), _create(space, client=bea, name="Quatre")
        )
    assert [r.status_code for r in apart] == [201, 201], [r.text for r in apart]
    keys = [r.json()["key"] for r in [*same, *apart]]
    assert sorted(keys) == ["FLX-00001", "FLX-00002", "FLX-00003", "FLX-00004"]
    assert await _counters(app, space) == {"flx": 4}


async def test_source_sans_trigram_refus_qui_nomme_la_propriete(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """Critère 7 : formule des flux entre applications, source sans `trigram` : la création
    est refusée avec le message du ticket 1 (la propriété manquante) ; aucun fichier écrit.
    Avec une source qui en a un, la clé commence par son trigramme."""
    space = await _space(client, app, tmp_path, {EXTEND: _rule(SOURCE_RULE)})
    refused = await _create(space, name="Catalogue", properties={"source": "VITRINE"})
    assert refused.status_code == 400, refused.text
    body = refused.json()
    assert body["error"] == "carto_key_rule_failed"
    args = body["error_args"]
    assert (args["rule_code"], args["detail"]) == (
        "key_rule_property_missing",
        "trigram (application/VITRINE)",
    )
    assert args["message"] == "propriété absente ou vide : trigram (application/VITRINE)"
    assert await _draft_files(app, space) == {}
    created = await _create(space, name="Commandes", properties={"source": "PORTAIL"})
    assert created.status_code == 201, created.text
    assert created.json()["key"].startswith("PCL-")


async def test_une_cle_qui_n_a_pas_la_forme_est_montree(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """Refus : la clé obtenue n'a pas la forme d'une clé d'objet (ici en minuscules) ; le refus
    la montre et rien n'est écrit."""
    lower = 'slugify(concat([get(type(), "trigram"), "-", padleft(sequence("flx"), 5, "0")]))'
    space = await _space(client, app, tmp_path, {EXTEND: _rule(lower)})
    refused = await _create(space)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"] == "carto_key_rule_key_invalid"
    assert refused.json()["error_args"]["key"] == "flx-00001"
    assert await _draft_files(app, space) == {}


async def test_compteur_remis_a_zero_sur_150_flux(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """Critère 8 : le compteur `flx` repart de zéro alors que 150 flux numérotés existent :
    la création suivante aboutit (`FLX-00151`), en rattrapant les clés prises."""
    files = dict(_flux_file(f"FLX-{n:05d}") for n in range(1, 151))
    space = await _space(client, app, tmp_path, files)
    started = time.monotonic()
    created = await _create(space, name="Le suivant")
    elapsed = time.monotonic() - started
    assert created.status_code == 201, created.text
    assert created.json()["key"] == "FLX-00151"
    assert await _counters(app, space) == {"flx": 151}
    # Un essai : deux allers-retours au processus d'évaluation et un tirage.
    assert elapsed < 60, elapsed


async def test_un_flux_existant_garde_sa_cle(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    """Critères 9 et 11 : un flux existant garde sa clé, même après un changement de la règle
    du type, et sa modification ne la recalcule pas ; les objets existants ne sont pas
    touchés par les créations."""
    path, text = _flux_file("FLX-MAIN", "Saisi à la main")
    space = await _space(client, app, tmp_path, {path: text})
    created = await _create(space, name="Calculé")
    assert created.json()["key"] == "FLX-00001"
    forge_edit(space, {EXTEND: _rule(SOURCE_RULE)})
    for ref in ("flux/FLX-MAIN", "flux/FLX-00001"):
        opened = await space.client.get(_url(space, f"/{ref}"))
        assert opened.status_code == 200, opened.text
        assert opened.json()["ref"] == ref
        changed = await space.client.put(_url(space, f"/{ref}"), json={"name": "Renommé"})
        assert changed.status_code == 200, changed.text
        assert changed.json()["ref"] == ref
    files = await _draft_files(app, space)
    assert sorted(files) == [f"{FLUX_DIR}/flx-00001.yaml", path]
    assert await _counters(app, space) == {"flx": 1}


async def test_un_import_vers_les_flux_se_comporte_comme_avant(
    app: FastAPI, space: ApiSpace
) -> None:
    """Critère 12 : un import vers le type Flux (règle active) garde les clés de son fichier ;
    une ligne sans clé est écartée comme avant ; aucun numéro n'est tiré."""
    await _declare(space, "flux", '{"cle": $.cle, "nom": $.nom}')
    answer = await _import(space, "flux", b"cle;nom\nFLX-A;Flux A\n;Sans cle\nFLX-B;Flux B\n")
    assert answer.status_code == 200, answer.text
    report = answer.json()
    assert (report["new"], report["errors"], report["partial"]) == (2, 1, True)
    assert sorted(await _draft_files(app, space)) == [
        f"{FLUX_DIR}/flx-a.yaml",
        f"{FLUX_DIR}/flx-b.yaml",
    ]
    assert await _counters(app, space) == {}


# --- Le calcul, hors API -----------------------------------------------------------------


def _root(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return tmp_path


def _new_flux(name: str = "Un flux", **properties: Any) -> CartoObject:
    return CartoObject("", "flux", name, properties=properties)


def test_le_nombre_d_essais_suit_les_cles_du_type() -> None:
    """Assez d'essais pour rattraper chaque clé déjà prise du type, jamais sans fin."""
    assert attempts_for(0) == 1
    assert attempts_for(150) == 151
    assert attempts_for(10 * MAX_ATTEMPTS) == MAX_ATTEMPTS


def test_hors_portee_aucun_numero_n_est_tire(tmp_path: Path) -> None:
    """Sans compteurs (écrivain qui ne pose pas de portée), aucune clé n'est inventée : le refus
    nommé `key_rule_counters_unavailable`, rien d'écrit."""
    root = _root(tmp_path, {**TYPES, EXTEND: _rule(TYPE_RULE)})
    with pytest.raises(CartographieError) as refused:
        save_object(root, _new_flux(), create=True)
    assert refused.value.code == "key_rule_failed"
    assert refused.value.detail["rule_code"] == "key_rule_counters_unavailable"
    assert not (root / FLUX_DIR).exists()


def test_save_object_calcule_la_cle_dans_la_portee(tmp_path: Path) -> None:
    """Le chemin d'écriture de l'écran et des agents : une création sans clé reçoit la clé de
    la formule ; une clé donnée est gardée telle quelle (question ouverte de l'epic : statu
    quo) ; une modification ne recalcule rien."""
    root = _root(tmp_path, {**TYPES, EXTEND: _rule(TYPE_RULE)})
    counters = MemoryCounters()
    with generation_scope(counters, None):
        saved = save_object(root, _new_flux("Commandes"), create=True)
        given = save_object(root, CartoObject("FLX-DONNEE", "flux", "Donnée"), create=True)
        changed = save_object(root, CartoObject("FLX-00001", "flux", "Renommé"), create=False)
    assert (saved.key, given.key, changed.key) == ("FLX-00001", "FLX-DONNEE", "FLX-00001")
    assert counters.values == {"flx": 1}
    assert (root / FLUX_DIR / "flx-00001.yaml").is_file()


def test_les_imports_ne_calculent_pas_de_cle(tmp_path: Path) -> None:
    """Critère 12 (le chemin des imports, `save_objects`) : même dans une portée de
    compteurs, un lot sans clé est refusé comme avant et rien n'est tiré."""
    root = _root(tmp_path, {**TYPES, EXTEND: _rule(TYPE_RULE)})
    counters = MemoryCounters()
    with counters_scope(counters), pytest.raises(CartographieError) as refused:
        save_objects(root, [(_new_flux(), True)])
    assert refused.value.code == "object_invalid"
    assert counters.values == {}


def test_object_accepte_une_designation_type_cle(tmp_path: Path) -> None:
    """La source d'une relation telle que l'écran l'écrit (`type/CLÉ`) : `object()` la lit
    sans préciser le type."""
    root = _root(tmp_path, {**TYPES, EXTEND: _rule(SOURCE_RULE)})
    space = read_cartographie(root)
    with counters_scope(MemoryCounters()):
        key = generate_key(root, space, _new_flux(source="application/PORTAIL"))
    assert key == "PCL-00001"
