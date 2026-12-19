"""Le nom de dépôt d'une source Git ne sort pas du chemin du dépôt (ticket ad34d808, epic
sécurité 2008f734).

Rejeu qui a ouvert le ticket : une personne qui déclare des sources saisit le dépôt
`../../autre.example.org/o/r` sur la forge de son espace ; le serveur appelait l'API de la
forge hors du chemin `/repos/`, avec le jeton de la connexion. Une seule règle
(`forges/repository_name.py`) refuse désormais ces noms partout où un nom de dépôt vient
d'une personne ou d'un manifeste, **sans aucun appel à la forge** : le journal des appels
sortants de chaque test le montre. Décision de Gael (19/12/2026, « Encoder le nom ») : les
espaces à l'intérieur d'un nom et le `%` restent permis (Azure DevOps les accepte), chaque
segment est encodé quand l'adresse est construite.
"""

from __future__ import annotations

import uuid

import httpx
import pytest

from ossie_studio.branch_watch.service import TargetError, resolve_target
from ossie_studio.branch_watch.store import KIND_SOURCE, db_save_settings
from ossie_studio.forges.base import ForgeError
from ossie_studio.forges.registry import get_strategy
from ossie_studio.forges.repository_name import (
    REPOSITORY_INVALID,
    repository_name_valid,
    repository_path,
)
from tests.conftest import db_fetchval
from tests.test_secret_owner import Join, join  # noqa: F401 — fixture partagée
from tests.test_source_connection_use import (  # noqa: F401 — fixture partagée
    GIT_PARAMS,
    Stage,
    _agent,
    _body,
    _tool,
    stage,
)

# Critères 1 et 2 : refusés.
REFUSED = (
    "../../autre.example.org/o/r",
    "o/../r",
    "o/./r",
    "o//r",
    "/o/r",
    "o/r/",
    "o/r?x=1",
    "o/r#x",
    "https://forge.example.org/o/r",
    "o\\r",
    " o/r",
    "o/r ",
    "o/\tr",
)
# Critère 3 : acceptés comme aujourd'hui ; et les noms Azure DevOps (espaces, « % »).
ACCEPTED = (
    "o/r",
    "o/r.data",
    "o-1/r_2",
    "groupe/sous-groupe/projet",
    "Mon Projet/Mon Dépôt",
    "projet/r%1",
    "o%2F..%2Fr",
)


class _Journal:
    """Les adresses que le serveur appelle, branché sur la fabrique HTTP de l'app."""

    def __init__(self, scene: Stage) -> None:
        self.urls: list[str] = []
        real = scene.app.state.http_client_factory

        async def record(request: httpx.Request) -> None:
            self.urls.append(str(request.url))

        def factory() -> httpx.AsyncClient:
            client: httpx.AsyncClient = real()
            client.event_hooks = {"request": [record], "response": []}
            return client

        scene.app.state.http_client_factory = factory


@pytest.fixture
def journal(stage: Stage) -> _Journal:  # noqa: F811
    return _Journal(stage)


def _raw_git(slug: str, repository: str) -> str:
    """Un manifeste écrit à la main (poussé hors d'Ossie) : sans passer par sa validation."""
    return (
        f"version: 2\nslug: {slug}\nlabel: Dépôt\ntype: git\nconnection: forge-a\n"
        f"parameters:\n  repository: '{repository}'\n  branch: main\n"
        "  directories: [src]\n  parsers: [jsonschema-demo]\n"
    )


async def _forge_id(scene: Stage, slug: str) -> uuid.UUID:
    found = await db_fetchval(
        scene.app,
        "SELECT id FROM connections WHERE slug = $1 AND space_id = $2",
        slug,
        uuid.UUID(scene.space.space_id),
    )
    assert isinstance(found, uuid.UUID)
    return found


# --- La règle ----------------------------------------------------------------------------


def test_la_regle_refuse_ce_qui_sort_du_chemin_et_garde_les_noms_des_forges() -> None:
    assert [name for name in REFUSED if repository_name_valid(name)] == []
    assert [name for name in ACCEPTED if not repository_name_valid(name)] == []
    # Encodé segment par segment : rien ne sort du segment où il est écrit.
    assert repository_path("o/r.data") == "o/r.data"
    assert repository_path("Mon Projet/r%1") == "Mon%20Projet/r%251"
    assert repository_path("o%2F..%2Fr") == "o%252F..%252Fr"
    with pytest.raises(ForgeError) as refused:
        repository_path("o/../r")
    assert refused.value.code == REPOSITORY_INVALID


@pytest.mark.parametrize("forge", ["github", "gitlab", "azure_devops"])
async def test_chaque_forge_refuse_avant_tout_appel(forge: str) -> None:
    """Garde finale : la stratégie de chaque forge refuse le nom avant de construire une
    adresse, sans appel ; l'adresse de clone aussi."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(500)

    strategy = get_strategy(forge)
    url = "https://forge.example.org/org"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        for name in ("../../autre.example.org/o/r", "o/../r", "o/r?x=1"):
            with pytest.raises(ForgeError) as listing:
                await strategy.list_branches(client, url, "jeton", name)
            assert listing.value.code == REPOSITORY_INVALID, (forge, name)
            # Simple présélection : toute erreur donne None, ici sans appel.
            assert await strategy.default_branch(client, url, "jeton", name) is None
            with pytest.raises(ForgeError):
                strategy.git_clone_url(url, name)
    assert calls == []


def test_un_nom_azure_avec_espaces_reste_dans_son_segment() -> None:
    azure = get_strategy("azure_devops")
    base = "https://dev.example.org/org"
    assert azure.git_clone_url(base, "Mon Projet/Mon Dépôt") == (
        f"{base}/Mon%20Projet/_git/Mon%20D%C3%A9p%C3%B4t"
    )
    assert azure.git_clone_url(base, "projet/r%1") == f"{base}/projet/_git/r%251"
    github = get_strategy("github")
    assert (
        github.git_clone_url("https://github.com", "o/r.data") == "https://github.com/o/r.data.git"
    )


# --- Critères 1 et 2 : à la déclaration, sans appel sortant ------------------------------


async def test_declarer_avec_un_nom_qui_sort_du_depot_est_refuse_sans_appel(
    stage: Stage,  # noqa: F811
    journal: _Journal,
) -> None:
    token = await _agent(stage, "alice@example.org")
    for name in REFUSED:
        declared = await stage.alice.post(
            stage.sources,
            json={"slug": "vol", "type": "git", **_body("forge-a", repository=name)},
        )
        assert declared.status_code == 400, (name, declared.text)
        body = declared.json()
        assert body["error"] == "invalid_request", (name, body)
        assert "repository_invalid" in body["error_args"]["fields"], (name, body)
        # L'agent passe par la même validation.
        ok, refusal = await _tool(
            stage, token, "declare_source", slug="vol", type="git",
            **_body("forge-a", repository=name),
        )  # fmt: skip
        assert not ok and "repository_invalid" in str(refusal), (name, refusal)
    assert journal.urls == []
    assert stage.secrets_read == []


async def test_un_nom_valide_se_declare_comme_avant(
    stage: Stage,  # noqa: F811
    journal: _Journal,
) -> None:
    """Critère 3 et 6 : un nom valide atteint la forge, sous le chemin du dépôt."""
    declared = await stage.alice.post(
        stage.sources, json={"slug": "depot", "type": "git", **_body("forge-a")}
    )
    assert declared.status_code == 201, declared.text
    assert journal.urls and all(
        f"/repos/{GIT_PARAMS['repository']}/" in url for url in journal.urls
    ), journal.urls


# --- Critère 4 : la liste des branches du formulaire -------------------------------------


async def test_la_liste_des_branches_refuse_les_memes_noms_sans_appel(
    stage: Stage,  # noqa: F811
    journal: _Journal,
) -> None:
    forge = await _forge_id(stage, "forge-a")
    branches = f"/api/spaces/{stage.space.space_id}/connections/forges/{forge}/branches"
    for name in REFUSED:
        answer = await stage.alice.get(branches, params={"repo": name})
        assert answer.status_code == 400, (name, answer.text)
        assert answer.json()["error"] == REPOSITORY_INVALID, (name, answer.json())
    assert journal.urls == []
    assert stage.secrets_read == []
    for name in ("o/r.data", "groupe/sous-groupe/projet", "Mon Projet/Mon Dépôt"):
        journal.urls.clear()
        await stage.alice.get(branches, params={"repo": name})
        assert journal.urls, name
        assert f"/repos/{repository_path(name)}/branches" in journal.urls[0], journal.urls


# --- Critère 5 : un manifeste poussé hors d'Ossie ---------------------------------------


async def test_un_manifeste_pousse_avec_un_tel_nom_est_en_erreur_et_rien_n_est_appele(
    stage: Stage,  # noqa: F811
    journal: _Journal,
) -> None:
    stage.publish("vol", _raw_git("vol", "../../autre.example.org/o/r"))
    listed = (await stage.listed(stage.alice))["vol"]
    assert listed["ok"] is False and "repository_invalid" in listed["error"], listed
    for person in stage.everyone:
        for path in ("collect", "openapi-search", "diagrams-search"):
            answer = await person.post(f"{stage.sources}/vol/{path}")
            assert 400 <= answer.status_code < 500, (path, answer.text)
        watched = await person.put(
            f"{stage.sources}/vol/watch", json={"enabled": True, "interval_minutes": 60}
        )
        assert 400 <= watched.status_code < 500, watched.text
    assert journal.urls == []
    assert stage.secrets_read == [] and stage.forge.cloned == []
    assert await db_fetchval(stage.app, "SELECT count(*) FROM branch_watches") == 0


async def test_la_surveillance_d_une_source_refuse_un_tel_nom_avant_la_forge(
    stage: Stage,  # noqa: F811
) -> None:
    """Une surveillance enregistrée avec un tel nom (avant ce ticket) n'interroge pas la
    forge : la cible est refusée avec le même code."""
    async with stage.app.state.pool.acquire() as conn:
        watch = await db_save_settings(
            conn,
            space_id=uuid.UUID(stage.space.space_id),
            kind=KIND_SOURCE,
            source_slug="vol",
            label="Vol",
            enabled=True,
            interval_minutes=60,
            connection_slug="forge-a",
            repository="../../autre.example.org/o/r",
            branch="main",
            next_check_at=None,
        )
        with pytest.raises(TargetError) as refused:
            await resolve_target(conn, watch)
    assert refused.value.code == REPOSITORY_INVALID


async def test_la_liste_des_depots_ne_propose_pas_un_nom_refuse_et_ne_casse_pas(
    stage: Stage,  # noqa: F811
) -> None:
    """Un nom renvoyé par la forge que la règle refuse n'est pas proposé (il ne pourrait
    pas être cité) ; le reste de la liste est servi, adresse de clone comprise."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/user/repos"), request.url
        listed = [
            {"full_name": "acme/catalogue", "html_url": "https://forge.example.org/acme/c"},
            {"full_name": "acme/r?x=1", "html_url": "https://forge.example.org/acme/x"},
        ]
        return httpx.Response(200, json=listed)

    stage.app.state.http_client_factory = lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    )
    forge = await _forge_id(stage, "forge-a")
    listed = await stage.alice.get(
        f"/api/spaces/{stage.space.space_id}/connections/forges/{forge}/repositories"
    )
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [r["full_name"] for r in body["repositories"]] == ["acme/catalogue"]
    assert body["total"] == 1
    assert body["repositories"][0]["clone_url"].endswith("/acme/catalogue.git")
