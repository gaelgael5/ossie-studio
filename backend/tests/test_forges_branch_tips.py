"""Les branches d'un préfixe et leur dernier commit, capacité du contrat des forges
(ticket 66f3d824 : les branches de publication abandonnées).

Aucun appel réseau : chaque forge est simulée par un `httpx.MockTransport`."""

from __future__ import annotations

import httpx
import pytest

from ossie_studio.forges.azure import AzureDevOpsStrategy
from ossie_studio.forges.base import BranchTip, ForgeError
from ossie_studio.forges.github import GitHubStrategy
from ossie_studio.forges.gitlab import GitLabStrategy
from ossie_studio.forges.links import forge_branch_url

SHA_A = "a" * 40
SHA_B = "b" * 40
DATE_A = "2026-12-20T10:15:00Z"
DATE_B = "2026-12-21T08:00:00Z"
PREFIX = "ossie/"


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


def _github(request: httpx.Request) -> httpx.Response:
    if request.headers.get("Authorization") != "Bearer good":
        return httpx.Response(401, json={"message": "Bad credentials"})
    path = request.url.path
    if path == "/repos/octo/app/git/matching-refs/heads/ossie/":
        return httpx.Response(
            200,
            json=[
                {"ref": "refs/heads/ossie/zoe-1/main", "object": {"sha": SHA_B}},
                {"ref": "refs/heads/ossie/ana-1/main", "object": {"sha": SHA_A}},
            ],
        )
    if path == f"/repos/octo/app/commits/{SHA_A}":
        return httpx.Response(
            200,
            json={
                "commit": {"author": {"name": "Ana", "date": "x"}, "committer": {"date": DATE_A}}
            },
        )
    if path == f"/repos/octo/app/commits/{SHA_B}":
        return httpx.Response(500)  # le commit d'une branche ne se lit pas : date inconnue
    return httpx.Response(404, json={"message": "Not Found"})


async def test_github_branches_du_prefixe_avec_leur_commit() -> None:
    async with _client(_github) as client:
        tips = await GitHubStrategy().list_branch_tips(
            client, "https://github.com", "good", "octo/app", PREFIX
        )
    assert tips == [
        BranchTip("ossie/ana-1/main", SHA_A, DATE_A, "Ana"),
        BranchTip("ossie/zoe-1/main", SHA_B, None, None),
    ]


async def test_github_jeton_refuse() -> None:
    async with _client(_github) as client:
        with pytest.raises(ForgeError) as exc:
            await GitHubStrategy().list_branch_tips(
                client, "https://github.com", "bad", "octo/app", PREFIX
            )
    assert exc.value.code == "connection_token_invalid"


def _gitlab(request: httpx.Request) -> httpx.Response:
    if request.headers.get("PRIVATE-TOKEN") != "good":
        return httpx.Response(401, json={"message": "401 Unauthorized"})
    if request.url.raw_path.startswith(b"/api/v4/projects/octo%2Fapp/repository/branches"):
        assert request.url.params.get("search") == "^ossie/"
        return httpx.Response(
            200,
            json=[
                {
                    "name": "ossie/ana-1/main",
                    "commit": {"id": SHA_A, "committed_date": DATE_A, "author_name": "Ana"},
                },
                # La recherche GitLab est large : le préfixe est revérifié.
                {"name": "main-ossie/", "commit": {"id": SHA_B}},
            ],
        )
    return httpx.Response(404)


async def test_gitlab_branches_du_prefixe_en_un_appel() -> None:
    async with _client(_gitlab) as client:
        tips = await GitLabStrategy().list_branch_tips(
            client, "https://gitlab.example.org", "good", "octo/app", PREFIX
        )
    assert tips == [BranchTip("ossie/ana-1/main", SHA_A, DATE_A, "Ana")]


async def test_gitlab_droit_manquant() -> None:
    async with _client(lambda _r: httpx.Response(403)) as client:
        with pytest.raises(ForgeError) as exc:
            await GitLabStrategy().list_branch_tips(
                client, "https://gitlab.example.org", "good", "octo/app", PREFIX
            )
    assert exc.value.code == "forge_permission_denied"


def _azure(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/org/octo/_apis/git/repositories/app/stats/branches":
        return httpx.Response(
            200,
            json={
                "value": [
                    {"name": "main", "commit": {"commitId": SHA_A}},
                    {
                        "name": "ossie/ana-1/main",
                        "commit": {
                            "commitId": SHA_B,
                            "author": {"name": "Ana", "date": DATE_A},
                            "committer": {"name": "Ana", "date": DATE_B},
                        },
                    },
                ]
            },
        )
    return httpx.Response(404)


async def test_azure_statistiques_des_branches_filtrees_par_prefixe() -> None:
    async with _client(_azure) as client:
        tips = await AzureDevOpsStrategy().list_branch_tips(
            client, "https://dev.azure.example.org/org", "good", "octo/app", PREFIX
        )
    # La date est celle du commit (committer), l'auteur celui qui l'a écrit.
    assert tips == [BranchTip("ossie/ana-1/main", SHA_B, DATE_B, "Ana")]


async def test_azure_corps_inattendu() -> None:
    async with _client(lambda _r: httpx.Response(200, json={"oops": 1})) as client:
        with pytest.raises(ForgeError) as exc:
            await AzureDevOpsStrategy().list_branch_tips(
                client, "https://dev.azure.example.org/org", "good", "octo/app", PREFIX
            )
    assert exc.value.code == "connection_url_unreachable"


def test_lien_vers_la_branche_par_forge() -> None:
    branch = "ossie/ana-1/work/main"
    assert (
        forge_branch_url("github", "https://github.com", "octo/app", branch)
        == "https://github.com/octo/app/tree/ossie/ana-1/work/main"
    )
    assert (
        forge_branch_url("gitlab", "https://gitlab.example.org", "octo/app", branch)
        == "https://gitlab.example.org/octo/app/-/tree/ossie/ana-1/work/main"
    )
    assert forge_branch_url("azure_devops", "https://dev.example.org/org", "p/app", branch) == (
        "https://dev.example.org/org/p/_git/app?version=GBossie%2Fana-1%2Fwork%2Fmain"
    )
    assert forge_branch_url("inconnue", "https://x.example.org", "o/a", branch) is None
