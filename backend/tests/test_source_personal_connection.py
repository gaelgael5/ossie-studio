"""Une source peut citer une connexion personnelle de son espace (epic deaa6d1c, ticket
7ed258bb).

Décisions de Gael (24 et 25/12/2026) :

- seul son propriétaire choisit sa connexion personnelle, dans une source de l'espace où il
  l'a déclarée ; les autres personnes ne la voient pas dans le formulaire ;
- tout le monde collecte une source qui la cite, avec le jeton du propriétaire ;
- modifier ou supprimer cette source : le propriétaire, un administrateur global ou un
  administrateur de l'espace ; les autres reçoivent 403, à l'écran comme par l'agent ;
- **empreinte** : Ossie garde une empreinte de ce que lit la source quand une personne
  autorisée l'enregistre. Un manifeste écrit hors d'Ossie (commit poussé, sauvegarde
  restaurée) qui change ce qui est lu — dépôt, branche, répertoires, connexion ; base,
  schémas, tables — est refusé à l'usage, avant que le jeton ne soit lu.

Alice est la propriétaire, Bob une autre personne de l'espace, Carole une administratrice de
l'espace (pas administratrice globale), Dave une troisième personne ; `admin` est
l'administrateur global. Forges et bases sont couvertes.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import asyncpg
import pytest
from httpx import AsyncClient, Response

from ossie_studio.forges.source_links import source_forge_linker
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.sources import connection_use
from ossie_studio.sources.connection_prints import access_digest, db_record_print
from ossie_studio.sources.manifest import dump_manifest, manifest_from_mapping, parse_manifest
from ossie_studio.sources.source_error import SourceError
from tests.conftest import db_fetchval
from tests.mcp_helpers import call_tool
from tests.space_connection_helpers import add_space_database
from tests.test_db_connections import PG_PARAMS, PG_PASSWORD
from tests.test_secret_owner import Join, join  # noqa: F401 — fixture partagée
from tests.test_source_connection_use import (  # noqa: F401 — fixture partagée
    ALICE,
    CAPS,
    PG_SOURCE_PARAMS,
    SEARCHES,
    Stage,
    _archive,
    _body,
    _git,
    _not_in_space,
    _personal_forge,
    _personal_pg,
    stage,
)

CAROLE = "carole@example.org"
DAVE = "dave@example.org"
PRINT = "source_connection_print_mismatch"
LOCKED = "source_personal_connection_locked"
OWNER_LOST = "source_connection_owner_lost_rights"


def _answer(response: Response) -> tuple[int, dict[str, Any]]:
    body: dict[str, Any] = response.json()
    return response.status_code, body


def _print_mismatch(connection: str = "alice-gh") -> tuple[int, dict[str, Any]]:
    return 409, {"error": PRINT, "error_args": {"connection": connection, "owner": ALICE}}


def _locked(connection: str = "alice-gh") -> tuple[int, dict[str, Any]]:
    return 403, {"error": LOCKED, "error_args": {"connection": connection, "owner": ALICE}}


async def _declare(scene: Stage, slug: str = "depot", **params: object) -> None:
    """Alice déclare la source avec sa connexion personnelle, puis elle est publiée telle
    quelle (le manifeste écrit par Ossie arrive sur la branche)."""
    declared = await scene.alice.post(
        scene.sources, json={"slug": slug, "type": "git", **_body("alice-gh", **params)}
    )
    assert declared.status_code == 201, declared.text
    scene.publish(slug, _git(slug, "alice-gh", **params))
    scene.secrets_read.clear()


async def _collect(scene: Stage, http: AsyncClient, slug: str = "depot") -> Response:
    return await http.post(f"{scene.sources}/{slug}/collect", params={"force": True})


async def _prints(scene: Stage) -> int:
    return int(await db_fetchval(scene.app, "SELECT count(*) FROM source_connection_prints"))


@pytest.fixture
async def scene(stage: Stage) -> Stage:  # noqa: F811
    """La scène des tests du ticket d6c0e8f2 : l'espace et sa forge, l'autre espace, Alice
    et sa connexion personnelle « alice-gh », Bob, l'administrateur global."""
    return stage


@pytest.fixture
async def carole(scene: Stage, join: Join) -> AsyncClient:  # noqa: F811
    """Administratrice de l'espace (droit `spaces:admin` sur lui), sans profil
    administrateur."""
    http = await join(CAROLE, CAPS)
    async with scene.app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO space_user_rights (user_id, space_id, right_key) "
            "SELECT id, $2, 'spaces:admin' FROM users WHERE email = $1",
            CAROLE,
            uuid.UUID(scene.space.space_id),
        )
    return http


# --- Choisir sa connexion, collecter pour tout le monde ------------------------------------


async def test_le_proprietaire_la_choisit_et_tout_le_monde_collecte(scene: Stage) -> None:
    declared = await scene.alice.post(
        scene.sources, json={"slug": "depot", "type": "git", **_body("alice-gh")}
    )
    assert declared.status_code == 201, declared.text
    shown = declared.json()["connection"]
    assert (shown["slug"], shown["kind"], shown["personal"]) == ("alice-gh", "forge", True)
    assert declared.json()["connection_problem"] is None
    assert await _prints(scene) == 1
    scene.publish("depot", _git("depot", "alice-gh"))
    scene.secrets_read.clear()
    for person in (scene.bob, scene.admin, scene.alice):
        collected = await _collect(scene, person)
        assert collected.status_code == 200, collected.text
    # Le jeton d'Alice a servi, et lui seul.
    assert set(scene.secrets_read) == {"alice-gh"}
    assert scene.forge.cloned == ["octocat/r0"] * 3
    for search in SEARCHES:
        assert (await scene.bob.post(f"{scene.sources}/depot/{search}")).status_code == 200
    bob_sees = (await scene.listed(scene.bob))["depot"]
    assert bob_sees["connection_problem"] is None
    assert bob_sees["connection"]["owner_label"] == ALICE
    assert bob_sees["edit_locked"] is True
    assert (await scene.listed(scene.alice))["depot"]["edit_locked"] is False
    assert (await scene.listed(scene.admin))["depot"]["edit_locked"] is False


async def test_bob_ne_voit_pas_la_connexion_d_alice_dans_le_formulaire(scene: Stage) -> None:
    base = f"/api/spaces/{scene.space.space_id}/connections"
    alice_gh = await db_fetchval(scene.app, "SELECT id FROM connections WHERE slug = 'alice-gh'")
    mine = (await scene.alice.get(base)).json()
    assert [(c["slug"], c["personal"]) for c in mine["personal"]["forges"]] == [("alice-gh", True)]
    # Les connexions de l'espace restent sans elle, pour tout le monde.
    for person in (scene.alice, scene.bob, scene.admin):
        listed = (await person.get(base)).json()
        assert all(c["slug"] != "alice-gh" for c in listed["forges"])
    assert (await scene.bob.get(base)).json()["personal"] == {"forges": [], "databases": []}
    assert (await scene.admin.get(base)).json()["personal"] == {"forges": [], "databases": []}
    # Explorer ses dépôts : Alice seule ; Bob et l'administrateur global la trouvent inconnue.
    repos = f"{base}/forges/{alice_gh}/repositories"
    assert (await scene.alice.get(repos)).status_code == 200
    for person in (scene.bob, scene.admin):
        assert (await person.get(repos)).status_code == 404
        branches = await person.get(f"{base}/forges/{alice_gh}/branches", params={"repo": "x"})
        assert branches.status_code == 404
    assert scene.secrets_read == []


async def test_bob_ne_choisit_pas_la_connexion_d_alice(scene: Stage) -> None:
    refused = await scene.bob.post(
        scene.sources, json={"slug": "vol", "type": "git", **_body("alice-gh")}
    )
    assert _answer(refused) == _not_in_space("alice-gh")
    assert scene.secrets_read == [] and await _prints(scene) == 0


# --- Modifier : le propriétaire et les administrateurs seulement ---------------------------


async def test_bob_ne_modifie_ni_ne_supprime_la_source_d_alice(scene: Stage) -> None:
    await _declare(scene)
    before = await _prints(scene)
    for body in (_body("alice-gh", label="Renommé"), _body("forge-a")):
        assert _answer(await scene.bob.put(f"{scene.sources}/depot", json=body)) == _locked()
    assert _answer(await scene.bob.delete(f"{scene.sources}/depot")) == _locked()
    # Rien n'a été lu ni écrit ; la source est intacte et se collecte encore.
    assert scene.secrets_read == [] and await _prints(scene) == before
    assert (await scene.listed(scene.bob))["depot"]["label"] == "Dépôt"
    assert (await _collect(scene, scene.bob)).status_code == 200


async def _agent(scene: Stage, email: str) -> str:
    async with scene.app.state.pool.acquire() as conn:
        profile = await conn.fetchval(
            "INSERT INTO agent_profiles (name, primitives, all_read) VALUES ($1, $2, true) "
            "RETURNING id",
            f"Sources {email}",
            ["declare_source", "update_source", "delete_source", "collect_source"],
        )
        user_id = await conn.fetchval("SELECT id FROM users WHERE email = $1", email)
    token = f"agent-{email}"
    caller = McpCaller(kind="oauth", ref=email, agent_profile_id=profile, user_id=user_id)

    async def resolver(_conn: asyncpg.Connection, given: str, _res: str) -> McpCaller | None:
        return caller if given == token else None

    scene.app.state.mcp_resolvers.append(resolver)
    return token


async def _tool(scene: Stage, token: str, name: str, **args: Any) -> tuple[bool, dict[str, Any]]:
    result = await call_tool(scene.app, token, name, {"space": scene.space.space_id, **args})
    if result.is_error:
        refused: dict[str, Any] = json.loads(result.content[0].text)
        return False, refused
    done: dict[str, Any] = result.structured_content
    return True, done


async def test_l_agent_de_bob_ne_modifie_pas_la_source_d_alice(scene: Stage) -> None:
    await _declare(scene)
    token = await _agent(scene, "bob@example.org")
    refusal = {"error": LOCKED, "connection": "alice-gh", "owner": ALICE}
    moved = await _tool(scene, token, "update_source", source="depot", **_body("forge-a"))
    assert moved == (False, refusal)
    assert await _tool(scene, token, "delete_source", source="depot") == (False, refusal)
    collected = await _tool(scene, token, "collect_source", source="depot", force=True)
    assert collected[0], collected
    # L'agent d'Alice, lui, modifie sa source et pose l'empreinte.
    alice = await _agent(scene, ALICE)
    ok, done = await _tool(
        scene, alice, "update_source", source="depot", **_body("alice-gh", directories=["doc"])
    )
    assert ok, done
    assert done["source"]["connection"]["personal"] is True


async def test_un_administrateur_de_l_espace_remplace_la_connexion(
    scene: Stage, carole: AsyncClient
) -> None:
    await _declare(scene)
    replaced = await carole.put(f"{scene.sources}/depot", json=_body("forge-a"))
    assert replaced.status_code == 200, replaced.text
    assert "personal" not in replaced.json()["connection"]
    scene.publish("depot", _git("depot", "forge-a"))
    scene.secrets_read.clear()
    assert (await _collect(scene, scene.bob)).status_code == 200
    # La source n'utilise plus le jeton d'Alice.
    assert set(scene.secrets_read) == {"forge-a"}
    assert (await scene.listed(scene.bob))["depot"]["edit_locked"] is False


async def test_un_administrateur_garde_la_connexion_citee_ou_prend_la_sienne(
    scene: Stage,
    carole: AsyncClient,
    join: Join,  # noqa: F811
) -> None:
    await _declare(scene)
    # Garder la connexion d'Alice et changer les répertoires : l'empreinte suit.
    kept = await carole.put(f"{scene.sources}/depot", json=_body("alice-gh", directories=["doc"]))
    assert kept.status_code == 200, kept.text
    scene.publish("depot", _git("depot", "alice-gh", directories=["doc"]))
    assert (await _collect(scene, scene.bob)).status_code == 200
    # La connexion personnelle d'une troisième personne : refusée, comme une inconnue.
    dave = await join(DAVE, CAPS)
    await _personal_forge(dave, "dave-gh", scene.space.space_id)
    third = await carole.put(f"{scene.sources}/depot", json=_body("dave-gh"))
    assert _answer(third) == _not_in_space("dave-gh")
    third = await scene.admin.put(f"{scene.sources}/depot", json=_body("dave-gh"))
    assert _answer(third) == _not_in_space("dave-gh")
    # Sa propre connexion personnelle : acceptée.
    await _personal_forge(carole, "carole-gh", scene.space.space_id)
    own = await carole.put(f"{scene.sources}/depot", json=_body("carole-gh"))
    assert own.status_code == 200, own.text
    assert own.json()["connection"]["owner_label"] == CAROLE


async def test_l_administrateur_global_modifie_et_supprime(scene: Stage) -> None:
    await _declare(scene)
    kept = await scene.admin.put(f"{scene.sources}/depot", json=_body("alice-gh", label="Admin"))
    assert kept.status_code == 200, kept.text
    deleted = await scene.admin.delete(f"{scene.sources}/depot")
    assert deleted.status_code == 204, deleted.text


# --- Empreinte : un manifeste écrit hors d'Ossie ------------------------------------------

_OUTSIDE_GIT = {
    "autre dépôt": {"repository": "octocat/prive"},
    "autre branche": {"branch": "secrete"},
    "autres répertoires": {"directories": ["secrets"]},
    "exclusions retirées": {"exclusions": []},
}


@pytest.mark.parametrize("change", list(_OUTSIDE_GIT), ids=list(_OUTSIDE_GIT))
async def test_un_commit_hors_d_ossie_qui_change_ce_qui_est_lu_est_refuse(
    scene: Stage, change: str
) -> None:
    await _declare(scene, exclusions=["vendor"])
    scene.publish(
        "depot", _git("depot", "alice-gh", **{"exclusions": ["vendor"], **_OUTSIDE_GIT[change]})
    )
    # Alice, elle, lit encore dans son brouillon ce qu'elle a enregistré.
    for person in (scene.bob, scene.admin):
        assert _answer(await _collect(scene, person)) == _print_mismatch()
        for search in SEARCHES:
            searched = await person.post(f"{scene.sources}/depot/{search}")
            assert _answer(searched) == _print_mismatch()
    # Le jeton d'Alice n'a pas été lu, la forge n'a rien reçu.
    assert scene.secrets_read == [] and scene.forge.cloned == []
    listed = (await scene.listed(scene.bob))["depot"]
    assert listed["connection_problem"] == PRINT
    assert listed["connection"]["personal"] is True


async def test_un_commit_qui_change_la_connexion_citee_est_refuse(
    scene: Stage,
    join: Join,  # noqa: F811
) -> None:
    """Le manifeste cite désormais la connexion personnelle d'une autre personne de l'espace,
    avec les mêmes paramètres : aucune empreinte ne la couvre."""
    await _declare(scene)
    dave = await join(DAVE, CAPS)
    await _personal_forge(dave, "dave-gh", scene.space.space_id)
    scene.publish("depot", _git("depot", "dave-gh"))
    refused = await _collect(scene, scene.bob)
    assert _answer(refused) == (
        409,
        {"error": PRINT, "error_args": {"connection": "dave-gh", "owner": DAVE}},
    )
    assert scene.secrets_read == []


async def test_le_proprietaire_valide_en_enregistrant_puis_la_collecte_repasse(
    scene: Stage,
) -> None:
    await _declare(scene)
    scene.publish("depot", _git("depot", "alice-gh", directories=["doc"]))
    assert _answer(await _collect(scene, scene.bob)) == _print_mismatch()
    # Alice ouvre la source (elle voit les répertoires poussés) et l'enregistre.
    validated = await scene.alice.put(
        f"{scene.sources}/depot", json=_body("alice-gh", directories=["doc"])
    )
    assert validated.status_code == 200, validated.text
    assert (await _collect(scene, scene.bob)).status_code == 200
    assert (await scene.listed(scene.bob))["depot"]["connection_problem"] is None


async def test_une_source_creee_hors_d_ossie_n_a_pas_d_empreinte(scene: Stage) -> None:
    scene.publish("nouvelle", _git("nouvelle", "alice-gh"))
    for person in scene.everyone:
        assert _answer(await _collect(scene, person, "nouvelle")) == _print_mismatch()
    assert scene.secrets_read == [] and scene.forge.cloned == []


async def test_le_libelle_change_hors_d_ossie_ne_bloque_rien(scene: Stage) -> None:
    await _declare(scene)
    scene.publish(
        "depot", _git("depot", "alice-gh", label="Autre libellé", parsers=["jsonschema-demo"])
    )
    collected = await _collect(scene, scene.bob)
    assert collected.status_code == 200, collected.text
    assert (await scene.listed(scene.bob))["depot"]["connection_problem"] is None


async def test_une_sauvegarde_restauree_qui_change_ce_qui_est_lu_est_refusee(
    scene: Stage,
) -> None:
    await _declare(scene)
    files = {"sources/depot/manifest.yaml": _git("depot", "alice-gh", repository="alice/prive")}
    upload = {"file": ("sauvegarde.zip", _archive(files), "application/zip")}
    restored = await scene.bob.post(f"{scene.space.base}/draft/archive", files=upload)
    assert restored.status_code == 200, restored.text
    assert _answer(await _collect(scene, scene.bob)) == _print_mismatch()
    assert scene.secrets_read == [] and scene.forge.cloned == []


async def test_une_autre_branche_ou_un_autre_espace_n_a_pas_l_empreinte(
    scene: Stage,
) -> None:
    """L'empreinte est liée à l'espace, à la branche et à la source : le même manifeste copié
    dans un autre espace où Alice a une connexion du même slug est refusé. (Une branche de
    travail du même espace hérite de l'empreinte de la base : voir plus bas.)"""
    await _declare(scene)
    manifest = parse_manifest(_git("depot", "alice-gh"))
    space_id = uuid.UUID(scene.space.space_id)
    branch_id = uuid.UUID(scene.space.branch_id)
    # Alice a aussi une connexion « alice-gh » dans l'autre espace (même jeton).
    created = await scene.alice.post(
        "/api/connections",
        json={"label": "B", "slug": "alice-gh", "forge": "github", "url": "https://github.com",
              "secret_slug": "alice-gh-jeton", "space_id": str(scene.other_space)},
    )  # fmt: skip
    assert created.status_code == 201, created.text
    async with scene.app.state.pool.acquire() as conn:
        found = await connection_use.forge_for_source(conn, space_id, branch_id, manifest)
        assert found.slug == "alice-gh"
        with pytest.raises(SourceError) as refused:
            await connection_use.forge_for_source(conn, scene.other_space, branch_id, manifest)
        assert refused.value.code == PRINT
        # Une autre source du même espace, mêmes paramètres : pas d'empreinte non plus.
        copied = parse_manifest(_git("copie", "alice-gh"))
        with pytest.raises(SourceError) as refused:
            await connection_use.forge_for_source(conn, space_id, branch_id, copied)
        assert refused.value.code == PRINT
    assert scene.secrets_read == []


async def test_la_connexion_personnelle_d_un_autre_espace_ou_sans_espace_reste_en_erreur(
    scene: Stage,
) -> None:
    await _personal_forge(scene.alice, "alice-b", scene.other_space)
    async with scene.app.state.pool.acquire() as conn:
        # Une connexion d'avant le ticket 88bc0595 : personnelle, sans espace.
        await conn.execute(
            "INSERT INTO connections (label, slug, forge, url, secret_slug, identity, "
            "last_status, owner_id) SELECT 'Ancienne', 'alice-ancienne', forge, url, "
            "secret_slug, 'ancienne', 'valid', owner_id FROM connections WHERE slug = 'alice-b'"
        )
    for slug in ("alice-b", "alice-ancienne"):
        scene.publish(slug, _git(slug, slug))
        for person in (scene.alice, scene.admin):
            assert _answer(await _collect(scene, person, slug)) == _not_in_space(slug)
        assert (await scene.listed(scene.alice))[slug]["connection_problem"] == (
            "source_connection_not_in_space"
        )
        declared = await scene.alice.post(
            scene.sources, json={"slug": f"{slug}-x", "type": "git", **_body(slug)}
        )
        assert _answer(declared) == _not_in_space(slug)
    assert scene.secrets_read == []


# --- Le propriétaire a perdu ses droits sur l'espace ---------------------------------------


async def test_le_proprietaire_sans_droits_ne_prete_plus_son_jeton(
    scene: Stage, carole: AsyncClient
) -> None:
    await _declare(scene)
    async with scene.app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = $2 WHERE name = $1",
            ALICE,
            ["spaces:read", "sources:read", "sources:collect"],
        )
    refusal = (409, {"error": OWNER_LOST, "error_args": {"connection": "alice-gh"}})
    for person in (scene.bob, scene.alice, scene.admin):
        assert _answer(await _collect(scene, person)) == refusal
    assert (await scene.listed(scene.bob))["depot"]["connection_problem"] == OWNER_LOST
    # Un administrateur qui garderait la connexion est refusé de même, sans lire le jeton.
    kept = await carole.put(f"{scene.sources}/depot", json=_body("alice-gh", label="Gardée"))
    assert _answer(kept) == refusal
    assert scene.secrets_read == []
    # Il choisit une autre connexion : la source repart.
    assert (await carole.put(f"{scene.sources}/depot", json=_body("forge-a"))).status_code == 200


# --- Une source de base -------------------------------------------------------------------

_OUTSIDE_DB = {
    "autre base": {"database": "comptes"},
    "autres schémas": {"schemas": ["prive"]},
    "tables exclues retirées": {"exclusions": []},
}


def _pg(slug: str, connection: str, **params: object) -> str:
    return dump_manifest(
        manifest_from_mapping(
            {
                "version": 2,
                "slug": slug,
                "label": "Base",
                "type": "postgres",
                "connection": connection,
                "parameters": {**PG_SOURCE_PARAMS, "exclusions": ["public.audit"], **params},
            }
        )
    )


async def _declare_pg(scene: Stage) -> None:
    await _personal_pg(scene.alice, "pg-alice", scene.space.space_id)
    body = {
        "slug": "erp", "type": "postgres", "label": "Base", "connection": "pg-alice",
        "parameters": {**PG_SOURCE_PARAMS, "exclusions": ["public.audit"]},
    }  # fmt: skip
    declared = await scene.alice.post(scene.sources, json=body)
    assert declared.status_code == 201, declared.text
    assert declared.json()["connection"]["personal"] is True
    scene.publish("erp", _pg("erp", "pg-alice"))
    scene.secrets_read.clear()


async def test_une_source_de_base_avec_l_empreinte_sert_a_tout_le_monde(scene: Stage) -> None:
    await _declare_pg(scene)
    assert (await scene.listed(scene.bob))["erp"]["connection_problem"] is None
    manifest = parse_manifest(_pg("erp", "pg-alice"))
    async with scene.app.state.pool.acquire() as conn:
        found = await connection_use.database_for_source(
            conn, uuid.UUID(scene.space.space_id), uuid.UUID(scene.space.branch_id), manifest
        )
    assert found.slug == "pg-alice"
    # Bob ne la modifie pas, ni ne la supprime.
    refused = await scene.bob.put(
        f"{scene.sources}/erp",
        json={"label": "B", "connection": "pg-alice", "parameters": PG_SOURCE_PARAMS},
    )
    assert _answer(refused) == _locked("pg-alice")
    assert _answer(await scene.bob.delete(f"{scene.sources}/erp")) == _locked("pg-alice")


@pytest.mark.parametrize("change", list(_OUTSIDE_DB), ids=list(_OUTSIDE_DB))
async def test_une_source_de_base_changee_hors_d_ossie_est_refusee(
    scene: Stage, change: str
) -> None:
    await _declare_pg(scene)
    scene.publish("erp", _pg("erp", "pg-alice", **_OUTSIDE_DB[change]))
    for person in (scene.bob, scene.admin):
        assert _answer(await _collect(scene, person, "erp")) == _print_mismatch("pg-alice")
    assert scene.secrets_read == []
    assert (await scene.listed(scene.bob))["erp"]["connection_problem"] == PRINT


async def test_une_source_de_base_qui_passe_a_une_autre_base_personnelle_est_refusee(
    scene: Stage,
    join: Join,  # noqa: F811
) -> None:
    await _declare_pg(scene)
    dave = await join(DAVE, CAPS)
    await _personal_pg(dave, "pg-dave", scene.space.space_id)
    scene.publish("erp", _pg("erp", "pg-dave"))
    refused = await _collect(scene, scene.bob, "erp")
    assert _answer(refused) == (
        409,
        {"error": PRINT, "error_args": {"connection": "pg-dave", "owner": DAVE}},
    )
    assert scene.secrets_read == []


async def test_une_base_de_l_espace_n_a_pas_besoin_d_empreinte(scene: Stage) -> None:
    """Une source qui cite une connexion d'espace garde sa règle : un manifeste poussé hors
    d'Ossie est utilisable tel quel."""
    await add_space_database(
        scene.app, scene.space.space_id, slug="pg-a", engine="postgres", params=PG_PARAMS,
        secret=PG_PASSWORD,
    )  # fmt: skip
    scene.publish("erp", _pg("erp", "pg-a", schemas=["ventes"]))
    assert (await scene.listed(scene.bob))["erp"]["connection_problem"] is None
    manifest = parse_manifest(_pg("erp", "pg-a", schemas=["ventes"]))
    async with scene.app.state.pool.acquire() as conn:
        found = await connection_use.database_for_source(
            conn, uuid.UUID(scene.space.space_id), uuid.UUID(scene.space.branch_id), manifest
        )
    assert found.slug == "pg-a" and await _prints(scene) == 0


async def test_les_parametres_de_la_source_git_ne_changent_pas_l_empreinte(scene: Stage) -> None:
    """L'ordre des répertoires n'y change rien ; le profil de parsing non plus."""
    await _declare(scene, directories=["src", "doc"])
    scene.publish("depot", _git("depot", "alice-gh", directories=["doc", "src"]))
    assert (await _collect(scene, scene.bob)).status_code == 200


# --- Empreinte de la branche de base, valable sur ses branches de travail ------------------
# Décision de Gael (28/12/2026) : une empreinte enregistrée sur la branche de base d'un espace
# vaut aussi pour ses branches de travail. Une empreinte d'une branche de travail ne vaut ni
# pour la base ni pour une autre branche ; une empreinte d'un autre espace ne vaut jamais.


async def _work_branch(conn: asyncpg.Connection, space_id: uuid.UUID, slug: str) -> uuid.UUID:
    branch: uuid.UUID = await conn.fetchval(
        "INSERT INTO space_branches (space_id, git_ref, slug, kind, label) "
        "VALUES ($1, $2, $3, 'work', $3) RETURNING id",
        space_id,
        f"work/{slug}",
        slug,
    )
    return branch


async def _base_branch(conn: asyncpg.Connection, space_id: uuid.UUID) -> uuid.UUID:
    branch: uuid.UUID = await conn.fetchval(
        "SELECT id FROM space_branches WHERE space_id = $1 AND kind = 'base'", space_id
    )
    return branch


async def test_la_scene_declare_sur_la_branche_de_base(scene: Stage) -> None:
    async with scene.app.state.pool.acquire() as conn:
        base = await _base_branch(conn, uuid.UUID(scene.space.space_id))
    assert str(base) == scene.space.branch_id


async def test_l_empreinte_de_la_base_vaut_sur_une_branche_de_travail(scene: Stage) -> None:
    await _declare(scene, exclusions=["vendor"])
    await _declare_pg(scene)
    space_id = uuid.UUID(scene.space.space_id)
    git = parse_manifest(_git("depot", "alice-gh", exclusions=["vendor"]))
    pg = parse_manifest(_pg("erp", "pg-alice"))
    async with scene.app.state.pool.acquire() as conn:
        work = await _work_branch(conn, space_id, "travail")
        assert (await connection_use.forge_for_source(conn, space_id, work, git)).slug == (
            "alice-gh"
        )
        assert (await connection_use.database_for_source(conn, space_id, work, pg)).slug == (
            "pg-alice"
        )
        index = await connection_use.db_space_connection_index(conn, space_id, work)
    assert index.problem("git", "alice-gh", "depot", git.parameters) is None
    assert index.problem("postgres", "pg-alice", "erp", pg.parameters) is None


@pytest.mark.parametrize("change", list(_OUTSIDE_GIT), ids=list(_OUTSIDE_GIT))
async def test_un_ecart_sur_la_branche_de_travail_reste_refuse_forge(
    scene: Stage, change: str
) -> None:
    await _declare(scene, exclusions=["vendor"])
    space_id = uuid.UUID(scene.space.space_id)
    changed = parse_manifest(
        _git("depot", "alice-gh", **{"exclusions": ["vendor"], **_OUTSIDE_GIT[change]})
    )
    async with scene.app.state.pool.acquire() as conn:
        work = await _work_branch(conn, space_id, "travail")
        with pytest.raises(SourceError) as refused:
            await connection_use.forge_for_source(conn, space_id, work, changed)
        assert refused.value.code == PRINT
        index = await connection_use.db_space_connection_index(conn, space_id, work)
    assert index.problem("git", "alice-gh", "depot", changed.parameters) == PRINT
    assert scene.secrets_read == []


@pytest.mark.parametrize("change", list(_OUTSIDE_DB), ids=list(_OUTSIDE_DB))
async def test_un_ecart_sur_la_branche_de_travail_reste_refuse_base(
    scene: Stage, change: str
) -> None:
    await _declare_pg(scene)
    space_id = uuid.UUID(scene.space.space_id)
    changed = parse_manifest(_pg("erp", "pg-alice", **_OUTSIDE_DB[change]))
    async with scene.app.state.pool.acquire() as conn:
        work = await _work_branch(conn, space_id, "travail")
        with pytest.raises(SourceError) as refused:
            await connection_use.database_for_source(conn, space_id, work, changed)
        assert refused.value.code == PRINT
    assert scene.secrets_read == []


async def test_une_autre_connexion_sur_la_branche_de_travail_reste_refusee(
    scene: Stage,
    join: Join,  # noqa: F811
) -> None:
    await _declare(scene)
    dave = await join(DAVE, CAPS)
    await _personal_forge(dave, "dave-gh", scene.space.space_id)
    space_id = uuid.UUID(scene.space.space_id)
    async with scene.app.state.pool.acquire() as conn:
        work = await _work_branch(conn, space_id, "travail")
        with pytest.raises(SourceError) as refused:
            await connection_use.forge_for_source(
                conn, space_id, work, parse_manifest(_git("depot", "dave-gh"))
            )
    assert refused.value.code == PRINT


async def test_l_empreinte_d_une_branche_de_travail_ne_vaut_ni_pour_la_base_ni_ailleurs(
    scene: Stage,
) -> None:
    """Une empreinte posée sur une branche de travail seulement : la base et une autre
    branche de travail la refusent ; la branche elle-même l'accepte."""
    space_id = uuid.UUID(scene.space.space_id)
    alice_id = uuid.UUID(
        str(await db_fetchval(scene.app, "SELECT id FROM users WHERE email = $1", ALICE))
    )
    await _personal_pg(scene.alice, "pg-alice", scene.space.space_id)
    git = parse_manifest(_git("depot", "alice-gh"))
    pg = parse_manifest(_pg("erp", "pg-alice"))
    async with scene.app.state.pool.acquire() as conn:
        first = await _work_branch(conn, space_id, "premiere")
        second = await _work_branch(conn, space_id, "seconde")
        base = await _base_branch(conn, space_id)
        for manifest in (git, pg):
            found = await connection_use.db_cited_connection(
                conn, space_id, manifest.type, manifest.connection
            )
            assert found is not None
            digest = access_digest(manifest.type, manifest.connection, manifest.parameters, found)
            await db_record_print(
                conn, space_id=space_id, branch_id=first, source_slug=manifest.slug,
                digest=digest, recorded_by=alice_id,
            )  # fmt: skip
        assert (await connection_use.forge_for_source(conn, space_id, first, git)).slug
        assert (await connection_use.database_for_source(conn, space_id, first, pg)).slug
        for branch in (base, second):
            with pytest.raises(SourceError) as refused:
                await connection_use.forge_for_source(conn, space_id, branch, git)
            assert refused.value.code == PRINT
            with pytest.raises(SourceError) as refused:
                await connection_use.database_for_source(conn, space_id, branch, pg)
            assert refused.value.code == PRINT
            index = await connection_use.db_space_connection_index(conn, space_id, branch)
            assert index.problem("git", "alice-gh", "depot", git.parameters) == PRINT
    assert scene.secrets_read == []


async def test_l_empreinte_de_la_base_ne_vaut_pas_dans_un_autre_espace(scene: Stage) -> None:
    """Alice a une connexion « alice-gh » dans l'autre espace aussi : la base du premier
    espace ne couvre ni la base ni une branche de travail du second."""
    await _declare(scene)
    created = await scene.alice.post(
        "/api/connections",
        json={"label": "B", "slug": "alice-gh", "forge": "github", "url": "https://github.com",
              "secret_slug": "alice-gh-jeton", "space_id": str(scene.other_space)},
    )  # fmt: skip
    assert created.status_code == 201, created.text
    git = parse_manifest(_git("depot", "alice-gh"))
    async with scene.app.state.pool.acquire() as conn:
        other_base = await _base_branch(conn, scene.other_space)
        other_work = await _work_branch(conn, scene.other_space, "travail")
        for branch in (other_base, other_work):
            with pytest.raises(SourceError) as refused:
                await connection_use.forge_for_source(conn, scene.other_space, branch, git)
            assert refused.value.code == PRINT
    assert scene.secrets_read == []


# --- Liens « Ouvrir dans la forge » (ticket 65734e5d) --------------------------------------
#
# Une source qui cite une connexion personnelle valide a ses liens vers la forge, comme avec
# une connexion d'espace ; montrés à toute personne qui explore la source (décision de Gael,
# 28/12/2026). Sans empreinte valide, pas de lien : il montrerait un dépôt que personne n'a
# validé. Un lien ne lit aucun jeton.

_FILE_LINK = "https://github.com/octocat/r0/blob/main/src/a.py#L3"


async def _link(scene: Stage, manifest: str, branch: uuid.UUID | None = None) -> str | None:
    space_id = uuid.UUID(scene.space.space_id)
    async with scene.app.state.pool.acquire() as conn:
        linker = await source_forge_linker(
            conn, space_id, branch or uuid.UUID(scene.space.branch_id), manifest
        )
    return linker("src/a.py", 3) if linker is not None else None


async def test_lien_forge_d_une_connexion_personnelle_avec_l_empreinte(scene: Stage) -> None:
    await _declare(scene)
    assert await _link(scene, _git("depot", "alice-gh")) == _FILE_LINK
    # Le même lien qu'avec une connexion d'espace de la même forge.
    assert await _link(scene, _git("depot", "forge-a")) == _FILE_LINK
    # Sur une branche de travail, l'empreinte de la base vaut aussi.
    async with scene.app.state.pool.acquire() as conn:
        work = await _work_branch(conn, uuid.UUID(scene.space.space_id), "liens")
    assert await _link(scene, _git("depot", "alice-gh"), work) == _FILE_LINK
    assert scene.secrets_read == []


@pytest.mark.parametrize("change", list(_OUTSIDE_GIT), ids=list(_OUTSIDE_GIT))
async def test_pas_de_lien_forge_si_le_manifeste_a_change_hors_d_ossie(
    scene: Stage, change: str
) -> None:
    await _declare(scene, exclusions=["vendor"])
    changed = _git("depot", "alice-gh", **{"exclusions": ["vendor"], **_OUTSIDE_GIT[change]})
    assert await _link(scene, changed) is None
    assert scene.secrets_read == []


async def test_pas_de_lien_forge_sans_empreinte_ni_hors_de_l_espace(scene: Stage) -> None:
    # Créée hors d'Ossie : aucune empreinte.
    assert await _link(scene, _git("depot", "alice-gh")) is None
    # Personnelle, mais déclarée dans un autre espace.
    await _personal_forge(scene.alice, "alice-b", scene.other_space)
    assert await _link(scene, _git("depot", "alice-b")) is None
    # Slug inconnu.
    assert await _link(scene, _git("depot", "inconnue")) is None
    assert scene.secrets_read == []


async def test_pas_de_lien_forge_quand_le_proprietaire_a_perdu_ses_droits(scene: Stage) -> None:
    await _declare(scene)
    async with scene.app.state.pool.acquire() as conn:
        await conn.execute(
            "UPDATE profiles SET capabilities = $2 WHERE name = $1",
            ALICE,
            ["spaces:read", "sources:read", "sources:collect"],
        )
    assert await _link(scene, _git("depot", "alice-gh")) is None
