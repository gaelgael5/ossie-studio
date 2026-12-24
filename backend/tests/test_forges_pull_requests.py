"""Pull requests dans le contrat des forges (epic « Publication par branche personnelle
et pull requests », enabler 9200614c) : ouvrir, lire, lister, fermer, fusionner,
supprimer une branche, pour GitHub, GitLab et Azure DevOps, avec réponses simulées de
l'API comme les tests existants des forges."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from ossie_studio.forges.azure import AzureDevOpsStrategy
from ossie_studio.forges.base import PR_CLOSED, PR_MERGED, PR_OPEN, ForgeError
from ossie_studio.forges.github import GitHubStrategy
from ossie_studio.forges.gitlab import GitLabStrategy

TOKEN = "jeton-de-la-personne"
Handler = Callable[[httpx.Request], httpx.Response]


def _client(handler: Handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _body(request: httpx.Request) -> Any:
    return json.loads(request.content) if request.content else None


# --- GitHub ---------------------------------------------------------------------------------

GH = "https://api.github.com/repos/o/r"


def _gh_pr(number: int, state: str = "open", merged: bool = False) -> dict[str, Any]:
    return {
        "number": number,
        "html_url": f"https://github.com/o/r/pull/{number}",
        "state": state,
        "merged": merged,
        "merged_at": "2026-11-29T10:00:00Z" if merged else None,
        "head": {"ref": "ossie/alice"},
        "base": {"ref": "main"},
        "user": {"login": "alice"},
        "title": "Publication",
    }


def _github(calls: list[tuple[str, str, Any]], *, merge_status: int = 200) -> Handler:
    state = {"merged": False, "closed": False}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        calls.append((request.method, request.url.path, _body(request)))
        path, method = str(request.url).split("?")[0], request.method
        if method == "POST" and path == f"{GH}/pulls":
            return httpx.Response(201, json=_gh_pr(7))
        if method == "GET" and path == f"{GH}/pulls":
            return httpx.Response(200, json=[_gh_pr(3), _gh_pr(7)])
        if method == "GET" and path == f"{GH}/pulls/7":
            pr = _gh_pr(7, "closed" if state["closed"] or state["merged"] else "open")
            pr["merged"] = state["merged"]
            return httpx.Response(200, json=pr)
        if method == "GET" and path == f"{GH}/pulls/404":
            return httpx.Response(404, json={"message": "Not Found"})
        if method == "PUT" and path == f"{GH}/pulls/7/merge":
            if merge_status != 200:
                message = "At least 1 approving review is required by reviewers with write access."
                return httpx.Response(merge_status, json={"message": message})
            state["merged"] = True
            return httpx.Response(200, json={"merged": True, "sha": "abc"})
        if method == "POST" and path == f"{GH}/issues/7/comments":
            return httpx.Response(201, json={"id": 1})
        if method == "PATCH" and path == f"{GH}/pulls/7":
            state["closed"] = True
            return httpx.Response(200, json=_gh_pr(7, "closed"))
        if method == "DELETE" and path == f"{GH}/git/refs/heads/ossie/alice":
            return httpx.Response(204)
        if method == "DELETE":
            return httpx.Response(422, json={"message": "Reference does not exist"})
        return httpx.Response(500)

    return handler


async def test_github_ouvrir_lire_lister_fermer_fusionner_supprimer() -> None:
    """Critère 1 (GitHub)."""
    calls: list[tuple[str, str, Any]] = []
    forge = GitHubStrategy()
    async with _client(_github(calls)) as client:
        opened = await forge.open_pull_request(
            client,
            "https://github.com",
            TOKEN,
            "o/r",
            source="ossie/alice",
            target="main",
            title="Publication",
            description="Commentaire de la personne",
        )
        assert (opened.id, opened.number, opened.state) == ("7", 7, PR_OPEN)
        assert (opened.source, opened.target, opened.author) == ("ossie/alice", "main", "alice")
        assert opened.url == "https://github.com/o/r/pull/7"
        assert calls[-1][2] == {
            "title": "Publication",
            "head": "ossie/alice",
            "base": "main",
            "body": "Commentaire de la personne",
        }
        listed = await forge.list_pull_requests(
            client, "https://github.com", TOKEN, "o/r", target="main"
        )
        assert [p.number for p in listed] == [3, 7]
        read = await forge.get_pull_request(client, "https://github.com", TOKEN, "o/r", "7")
        assert read.state == PR_OPEN
        merged = await forge.merge_pull_request(
            client, "https://github.com", TOKEN, "o/r", "7", message="Fusion"
        )
        assert merged.state == PR_MERGED
        await forge.delete_branch(client, "https://github.com", TOKEN, "o/r", "ossie/alice")
        with pytest.raises(ForgeError) as exc:
            await forge.delete_branch(client, "https://github.com", TOKEN, "o/r", "absente")
        assert exc.value.code == "forge_branch_not_found"
        with pytest.raises(ForgeError) as exc:
            await forge.get_pull_request(client, "https://github.com", TOKEN, "o/r", "404")
        assert exc.value.code == "forge_pr_not_found"
    calls.clear()
    async with _client(_github(calls)) as client:
        closed = await forge.close_pull_request(
            client, "https://github.com", TOKEN, "o/r", "7", comment="Refusée : à reprendre"
        )
    assert closed.state == PR_CLOSED
    assert calls[0] == ("POST", "/repos/o/r/issues/7/comments", {"body": "Refusée : à reprendre"})
    assert calls[1] == ("PATCH", "/repos/o/r/pulls/7", {"state": "closed"})


async def test_github_fusion_refusee_par_une_protection() -> None:
    """Critère 2 : la raison de la forge remonte."""
    forge = GitHubStrategy()
    async with _client(_github([], merge_status=405)) as client:
        with pytest.raises(ForgeError) as exc:
            await forge.merge_pull_request(client, "https://github.com", TOKEN, "o/r", "7")
    assert exc.value.code == "forge_merge_refused"
    assert "approving review is required" in exc.value.reason
    assert TOKEN not in str(exc.value) and TOKEN not in exc.value.reason


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "connection_token_invalid"),
        (403, "forge_permission_denied"),
        (502, "connection_url_unreachable"),
    ],
)
async def test_github_jeton_sans_le_droit(status: int, code: str) -> None:
    """Critère 3 : erreur explicite, sans plantage."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"message": f"Resource not accessible ({TOKEN})"})

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as exc:
            await GitHubStrategy().open_pull_request(
                client,
                "https://github.com",
                TOKEN,
                "o/r",
                source="a",
                target="main",
                title="t",
                description="",
            )
    assert exc.value.code == code
    assert TOKEN not in exc.value.reason


async def test_github_forge_injoignable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("injoignable", request=request)

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as exc:
            await GitHubStrategy().get_pull_request(client, "https://github.com", TOKEN, "o/r", "1")
    assert exc.value.code == "connection_url_unreachable"


# --- GitLab ---------------------------------------------------------------------------------

GL = "https://gitlab.exemple.org/api/v4/projects/groupe%2Fprojet"


def _gl_mr(iid: int, state: str = "opened") -> dict[str, Any]:
    return {
        "iid": iid,
        "web_url": f"https://gitlab.exemple.org/groupe/projet/-/merge_requests/{iid}",
        "state": state,
        "source_branch": "ossie/alice",
        "target_branch": "main",
        "author": {"username": "alice"},
        "title": "Publication",
    }


def _gitlab(calls: list[tuple[str, str, Any]], *, merge_status: int = 200) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["PRIVATE-TOKEN"] == TOKEN
        raw = request.url.raw_path.decode().split("?")[0]
        calls.append((request.method, raw, _body(request)))
        base = "/api/v4/projects/groupe%2Fprojet"
        if request.method == "POST" and raw == f"{base}/merge_requests":
            return httpx.Response(201, json=_gl_mr(4))
        if request.method == "GET" and raw == f"{base}/merge_requests":
            assert request.url.params["state"] == "opened"
            assert request.url.params["target_branch"] == "main"
            return httpx.Response(200, json=[_gl_mr(2), _gl_mr(4)])
        if request.method == "GET" and raw == f"{base}/merge_requests/4":
            return httpx.Response(200, json=_gl_mr(4))
        if request.method == "PUT" and raw == f"{base}/merge_requests/4/merge":
            if merge_status != 200:
                return httpx.Response(merge_status, json={"message": "Branch cannot be merged"})
            return httpx.Response(200, json=_gl_mr(4, "merged"))
        if request.method == "POST" and raw == f"{base}/merge_requests/4/notes":
            return httpx.Response(201, json={"id": 1})
        if request.method == "PUT" and raw == f"{base}/merge_requests/4":
            return httpx.Response(200, json=_gl_mr(4, "closed"))
        if request.method == "DELETE" and raw == f"{base}/repository/branches/ossie%2Falice":
            return httpx.Response(204)
        if request.method == "DELETE":
            return httpx.Response(404, json={"message": "404 Branch Not Found"})
        return httpx.Response(500)

    return handler


async def test_gitlab_merge_requests() -> None:
    """Critère 1 (GitLab)."""
    calls: list[tuple[str, str, Any]] = []
    forge = GitLabStrategy()
    url = "https://gitlab.exemple.org"
    async with _client(_gitlab(calls)) as client:
        opened = await forge.open_pull_request(
            client,
            url,
            TOKEN,
            "groupe/projet",
            source="ossie/alice",
            target="main",
            title="Publication",
            description="Commentaire",
        )
        assert (opened.id, opened.state, opened.author) == ("4", PR_OPEN, "alice")
        assert calls[-1][2] == {
            "source_branch": "ossie/alice",
            "target_branch": "main",
            "title": "Publication",
            "description": "Commentaire",
        }
        listed = await forge.list_pull_requests(client, url, TOKEN, "groupe/projet", target="main")
        assert [p.number for p in listed] == [2, 4]
        assert (await forge.get_pull_request(client, url, TOKEN, "groupe/projet", "4")).state == (
            PR_OPEN
        )
        merged = await forge.merge_pull_request(client, url, TOKEN, "groupe/projet", "4", "Fusion")
        assert merged.state == PR_MERGED
        assert calls[-1][2] == {"merge_commit_message": "Fusion"}
        closed = await forge.close_pull_request(
            client, url, TOKEN, "groupe/projet", "4", comment="Refusée"
        )
        assert closed.state == PR_CLOSED
        assert calls[-2][2] == {"body": "Refusée"} and calls[-1][2] == {"state_event": "close"}
        await forge.delete_branch(client, url, TOKEN, "groupe/projet", "ossie/alice")
        with pytest.raises(ForgeError) as exc:
            await forge.delete_branch(client, url, TOKEN, "groupe/projet", "absente")
        assert exc.value.code == "forge_branch_not_found"


@pytest.mark.parametrize("status", [405, 406, 409, 422])
async def test_gitlab_fusion_refusee(status: int) -> None:
    """Critère 2 (GitLab)."""
    async with _client(_gitlab([], merge_status=status)) as client:
        with pytest.raises(ForgeError) as exc:
            await GitLabStrategy().merge_pull_request(
                client, "https://gitlab.exemple.org", TOKEN, "groupe/projet", "4"
            )
    assert exc.value.code == "forge_merge_refused" and exc.value.reason == "Branch cannot be merged"


async def test_gitlab_droit_manquant() -> None:
    """Critère 3 (GitLab)."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "403 Forbidden"})

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as exc:
            await GitLabStrategy().close_pull_request(
                client, "https://gitlab.exemple.org", TOKEN, "groupe/projet", "4"
            )
    assert (exc.value.code, exc.value.reason) == ("forge_permission_denied", "403 Forbidden")


# --- Azure DevOps ---------------------------------------------------------------------------

AZ = "https://dev.azure.com/org/projet/_apis/git/repositories/depot"


def _az_pr(number: int, status: str = "active", merge_status: str = "succeeded") -> dict[str, Any]:
    return {
        "pullRequestId": number,
        "status": status,
        "mergeStatus": merge_status,
        "sourceRefName": "refs/heads/ossie/alice",
        "targetRefName": "refs/heads/main",
        "createdBy": {"uniqueName": "alice@exemple.org", "displayName": "Alice"},
        "title": "Publication",
        "lastMergeSourceCommit": {"commitId": "c0ffee"},
        "repository": {"webUrl": "https://dev.azure.com/org/projet/_git/depot"},
    }


def _azure(calls: list[tuple[str, str, Any]], *, after_merge: list[dict[str, Any]]) -> Handler:
    states = list(after_merge)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"].startswith("Basic ")
        assert request.url.params["api-version"] == "7.0"
        path = str(request.url).split("?")[0]
        calls.append((request.method, path, _body(request)))
        if request.method == "POST" and path == f"{AZ}/pullrequests":
            return httpx.Response(201, json=_az_pr(12))
        if request.method == "GET" and path == f"{AZ}/pullrequests":
            assert request.url.params["searchCriteria.status"] == "active"
            assert request.url.params["searchCriteria.targetRefName"] == "refs/heads/main"
            return httpx.Response(200, json={"value": [_az_pr(12), _az_pr(9)]})
        if request.method == "GET" and path == f"{AZ}/pullrequests/12":
            return httpx.Response(200, json=states.pop(0) if states else _az_pr(12))
        if request.method == "PATCH" and path == f"{AZ}/pullrequests/12":
            body = _body(request)
            if body["status"] == "abandoned":
                return httpx.Response(200, json=_az_pr(12, "abandoned"))
            return httpx.Response(200, json=_az_pr(12, "active", "queued"))
        if request.method == "POST" and path == f"{AZ}/pullrequests/12/threads":
            return httpx.Response(200, json={"id": 1})
        if request.method == "GET" and path == f"{AZ}/refs":
            name = request.url.params["filter"].removeprefix("heads/")
            value = [{"name": f"refs/heads/{name}", "objectId": "abc"}] if name == "a" else []
            return httpx.Response(200, json={"value": value})
        if request.method == "POST" and path == f"{AZ}/refs":
            return httpx.Response(200, json={"value": [{"success": True}]})
        return httpx.Response(500)

    return handler


async def test_azure_pull_requests() -> None:
    """Critère 1 (Azure DevOps) : la fusion se termine en tâche de fond, suivie."""
    calls: list[tuple[str, str, Any]] = []
    forge = AzureDevOpsStrategy()
    forge.merge_poll_delay = 0
    url = "https://dev.azure.com/org"
    first = _az_pr(12)
    done = [first, _az_pr(12, "active", "queued"), _az_pr(12, "completed")]
    async with _client(_azure(calls, after_merge=done)) as client:
        opened = await forge.open_pull_request(
            client,
            url,
            TOKEN,
            "projet/depot",
            source="ossie/alice",
            target="main",
            title="Publication",
            description="Commentaire",
        )
        assert (opened.id, opened.state, opened.source, opened.target) == (
            "12",
            PR_OPEN,
            "ossie/alice",
            "main",
        )
        assert opened.url == "https://dev.azure.com/org/projet/_git/depot/pullrequest/12"
        assert opened.author == "alice@exemple.org"
        listed = await forge.list_pull_requests(client, url, TOKEN, "projet/depot", target="main")
        assert [p.number for p in listed] == [9, 12]  # dans l'ordre d'ouverture
        merged = await forge.merge_pull_request(client, url, TOKEN, "projet/depot", "12", "Fusion")
        assert merged.state == PR_MERGED
        patch = next(c for c in calls if c[0] == "PATCH")
        assert patch[2]["status"] == "completed"
        assert patch[2]["lastMergeSourceCommit"] == {"commitId": "c0ffee"}
        assert patch[2]["completionOptions"]["mergeCommitMessage"] == "Fusion"
        closed = await forge.close_pull_request(
            client, url, TOKEN, "projet/depot", "12", comment="Refusée"
        )
        assert closed.state == PR_CLOSED
        await forge.delete_branch(client, url, TOKEN, "projet/depot", "a")
        assert calls[-1][2] == [
            {"name": "refs/heads/a", "oldObjectId": "abc", "newObjectId": "0" * 40}
        ]
        with pytest.raises(ForgeError) as exc:
            await forge.delete_branch(client, url, TOKEN, "projet/depot", "absente")
        assert exc.value.code == "forge_branch_not_found"


async def test_azure_fusion_refusee_par_une_politique() -> None:
    """Critère 2 (Azure DevOps) : refus immédiat (400) ou en tâche de fond."""
    forge = AzureDevOpsStrategy()
    forge.merge_poll_delay = 0
    url = "https://dev.azure.com/org"
    rejected = _az_pr(12, "active", "rejectedByPolicy")
    rejected["mergeFailureMessage"] = "La stratégie de branche exige deux relecteurs."
    async with _client(_azure([], after_merge=[_az_pr(12), rejected])) as client:
        with pytest.raises(ForgeError) as exc:
            await forge.merge_pull_request(client, url, TOKEN, "projet/depot", "12")
    assert exc.value.code == "forge_merge_refused"
    assert exc.value.reason == "La stratégie de branche exige deux relecteurs."

    def refused(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=_az_pr(12))
        message = "TF401181: The pull request cannot be completed because of policies."
        return httpx.Response(400, json={"message": message})

    async with _client(refused) as client:
        with pytest.raises(ForgeError) as exc:
            await forge.merge_pull_request(client, url, TOKEN, "projet/depot", "12")
    assert exc.value.code == "forge_merge_refused" and exc.value.reason.startswith("TF401181")


async def test_azure_jeton_refuse_redirige() -> None:
    """Critère 3 (Azure DevOps) : jeton refusé (redirection vers la connexion)."""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(203, text="<html>connexion</html>")

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as exc:
            await AzureDevOpsStrategy().get_pull_request(
                client, "https://dev.azure.com/org", TOKEN, "projet/depot", "12"
            )
    assert exc.value.code == "connection_token_invalid"


# --- Critère 4 : tout passe par le contrat ---------------------------------------------------

_FORGE_APIS = re.compile(r"api\.github\.com|/api/v4|/api/v3|_apis/|gitlab\.com/api")
# Des API qui ne sont pas des forges, mais dont les chemins ressemblent à ceux d'une forge :
# `/api/v3` est aussi l'API d'administration de dbt Cloud (ticket 6bddc167).
_NOT_FORGES = {"databases/dbt_cloud.py"}


def test_aucun_service_n_appelle_l_api_d_une_forge_en_direct() -> None:
    src = Path(__file__).resolve().parents[1] / "src" / "ossie_studio"
    offenders = [
        str(path.relative_to(src))
        for path in src.rglob("*.py")
        if path.parent.name != "forges"
        and str(path.relative_to(src)) not in _NOT_FORGES
        and _FORGE_APIS.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def _azure_policy(patches: list[dict[str, Any]], *, bypass_status: int) -> Handler:
    """Une branche protégée : la fusion ordinaire est refusée par une politique ; la
    fusion qui réclame le contournement répond `bypass_status` (200 : fusionnée)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=_az_pr(12))
        body = _body(request)
        patches.append(body)
        if not body["completionOptions"].get("bypassPolicy"):
            message = "TF401181: The pull request cannot be completed because of policies."
            return httpx.Response(400, json={"message": message})
        if bypass_status != 200:
            return httpx.Response(bypass_status, json={"message": "TF401027: permission"})
        return httpx.Response(200, json=_az_pr(12, "completed"))

    return handler


async def test_azure_politique_contournee_par_qui_en_a_le_droit() -> None:
    """Gael, 07/12/2026 : avec « Bypass policies when completing pull requests », la
    publication fusionne sans relecteur ; le contournement est réclamé et motivé."""
    patches: list[dict[str, Any]] = []
    forge = AzureDevOpsStrategy()
    async with _client(_azure_policy(patches, bypass_status=200)) as client:
        merged = await forge.merge_pull_request(
            client, "https://dev.azure.com/org", TOKEN, "projet/depot", "12", "Fusion"
        )
    assert merged.state == PR_MERGED
    assert "bypassPolicy" not in patches[0]["completionOptions"]
    options = patches[1]["completionOptions"]
    assert options["bypassPolicy"] is True
    assert options["bypassReason"].startswith("Publié depuis Ossie-studio")
    assert options["mergeCommitMessage"] == "Fusion"


async def test_azure_sans_le_droit_de_contourner_le_refus_de_la_politique_est_rendu() -> None:
    patches: list[dict[str, Any]] = []
    async with _client(_azure_policy(patches, bypass_status=403)) as client:
        with pytest.raises(ForgeError) as exc:
            await AzureDevOpsStrategy().merge_pull_request(
                client, "https://dev.azure.com/org", TOKEN, "projet/depot", "12"
            )
    assert exc.value.code == "forge_merge_refused"
    assert exc.value.reason.startswith("TF401181")
    assert len(patches) == 2


async def test_azure_un_conflit_n_est_jamais_contourne() -> None:
    forge = AzureDevOpsStrategy()
    forge.merge_poll_delay = 0
    conflict = _az_pr(12, "active", "conflicts")
    conflict["mergeFailureMessage"] = "Conflit sur a.yaml"
    calls: list[tuple[str, str, Any]] = []
    async with _client(_azure(calls, after_merge=[_az_pr(12), conflict])) as client:
        with pytest.raises(ForgeError) as exc:
            await forge.merge_pull_request(
                client, "https://dev.azure.com/org", TOKEN, "projet/depot", "12"
            )
    assert exc.value.reason == "Conflit sur a.yaml"
    assert [c for c in calls if c[0] == "PATCH"] and all(
        "bypassPolicy" not in c[2]["completionOptions"] for c in calls if c[0] == "PATCH"
    )


# --- PR déjà ouverte, PR venue d'un fork (ticket c0e5d9c0) -------------------------------------
# La publication reprend la PR qu'un essai interrompu a laissée : elle s'appuie, pour les
# trois forges, sur le même refus (`forge_refused`) et sur `from_fork`.


def _already_exists(status: int, payload: dict[str, Any]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    return handler


@pytest.mark.parametrize(
    ("forge", "url", "repo", "status", "payload"),
    [
        (
            GitHubStrategy(),
            "https://github.com",
            "o/r",
            422,
            {
                "message": "Validation Failed",
                "errors": [{"message": "A pull request already exists for o:ossie/alice."}],
            },
        ),
        (
            GitLabStrategy(),
            "https://gitlab.exemple.org",
            "groupe/projet",
            409,
            {"message": ["Another open merge request already exists for this source branch: !4"]},
        ),
        (
            AzureDevOpsStrategy(),
            "https://dev.azure.com/org",
            "projet/depot",
            409,
            {"message": "TF401179: An active pull request for the source and target exists."},
        ),
    ],
    ids=["github", "gitlab", "azure"],
)
async def test_ouvrir_une_pr_deja_ouverte_est_un_refus_de_la_forge(
    forge: Any, url: str, repo: str, status: int, payload: dict[str, Any]
) -> None:
    async with _client(_already_exists(status, payload)) as client:
        with pytest.raises(ForgeError) as exc:
            await forge.open_pull_request(
                client,
                url,
                TOKEN,
                repo,
                source="ossie/alice",
                target="main",
                title="Publication",
                description="",
            )
    assert exc.value.code == "forge_refused"


def _listing(payload: Any) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    return handler


async def test_github_pr_d_un_fork_reconnue() -> None:
    """Même nom de branche source, autre dépôt : `from_fork`. Un fork supprimé
    (`head.repo` nul) reste un autre dépôt."""
    same, fork, gone = _gh_pr(1), _gh_pr(2), _gh_pr(3)
    same["head"]["repo"], same["base"]["repo"] = {"id": 10}, {"id": 10}
    fork["head"]["repo"], fork["base"]["repo"] = {"id": 99}, {"id": 10}
    gone["head"]["repo"], gone["base"]["repo"] = None, {"id": 10}
    async with _client(_listing([same, fork, gone])) as client:
        listed = await GitHubStrategy().list_pull_requests(
            client, "https://github.com", TOKEN, "o/r", target="main"
        )
    assert [(p.number, p.source, p.from_fork) for p in listed] == [
        (1, "ossie/alice", False),
        (2, "ossie/alice", True),
        (3, "ossie/alice", True),
    ]


async def test_gitlab_mr_d_un_fork_reconnue() -> None:
    same = {**_gl_mr(1), "source_project_id": 5, "target_project_id": 5}
    fork = {**_gl_mr(2), "source_project_id": 8, "target_project_id": 5}
    async with _client(_listing([same, fork])) as client:
        listed = await GitLabStrategy().list_pull_requests(
            client, "https://gitlab.exemple.org", TOKEN, "groupe/projet", target="main"
        )
    assert [(p.number, p.from_fork) for p in listed] == [(1, False), (2, True)]


async def test_azure_pr_d_un_fork_reconnue() -> None:
    fork = {**_az_pr(13), "forkSource": {"name": "refs/heads/ossie/alice", "repository": {}}}
    async with _client(_listing({"value": [_az_pr(12), fork]})) as client:
        listed = await AzureDevOpsStrategy().list_pull_requests(
            client, "https://dev.azure.com/org", TOKEN, "projet/depot", target="main"
        )
    assert [(p.number, p.from_fork) for p in listed] == [(12, False), (13, True)]
