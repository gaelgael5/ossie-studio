"""Lecture de la tête d'une branche, capacité du contrat des forges (ticket ccb505f1).

Aucun appel réseau : chaque forge est simulée par un `httpx.MockTransport`.
"""

from __future__ import annotations

import base64
import logging

import httpx
import pytest

from ossie_studio.forges.azure import AzureDevOpsStrategy
from ossie_studio.forges.base import BranchHead, ForgeError, commits_behind
from ossie_studio.forges.github import GitHubStrategy
from ossie_studio.forges.gitlab import GitLabStrategy
from ossie_studio.forges.registry import get_strategy
from ossie_studio.logging import protect_http_logs, redact_url_secrets

SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


def test_retard_compte_dans_les_commits_recents() -> None:
    head = BranchHead(sha=SHA_C, recent=(SHA_C, SHA_B, SHA_A))
    assert commits_behind(head, SHA_C) == 0
    assert commits_behind(head, SHA_A) == 2
    # Hors de la fenêtre, ou forge qui ne rend que la tête : « en retard », sans nombre.
    assert commits_behind(head, "d" * 40) is None
    assert commits_behind(BranchHead(sha=SHA_C), SHA_A) is None
    assert commits_behind(head, None) is None


def test_chaque_forge_du_registre_sait_lire_une_tete() -> None:
    for forge in ("github", "gitlab", "azure_devops"):
        strategy = get_strategy(forge)
        assert callable(strategy.branch_head)
    assert get_strategy("gitlab").watch_secret_category() == "gitlab_feed"
    assert get_strategy("github").watch_secret_category() is None
    assert get_strategy("azure_devops").watch_secret_category() is None


# --- GitHub ---------------------------------------------------------------------------


def _github(request: httpx.Request) -> httpx.Response:
    if request.headers.get("Authorization") != "Bearer good":
        return httpx.Response(401, json={"message": "Bad credentials"})
    path = request.url.path
    if path == "/repos/octo/app/commits":
        if request.url.params.get("sha") == "main":
            return httpx.Response(200, json=[{"sha": SHA_C}, {"sha": SHA_B}, {"sha": SHA_A}])
        return httpx.Response(404, json={"message": "No commit found for SHA: x"})
    if path == "/repos/octo/app":
        return httpx.Response(200, json={"full_name": "octo/app"})
    return httpx.Response(404, json={"message": "Not Found"})


async def test_github_tete_et_commits_recents() -> None:
    async with _client(_github) as client:
        head = await GitHubStrategy().branch_head(
            client, "https://github.com", "good", "octo/app", "main"
        )
    assert head.sha == SHA_C
    assert head.recent == (SHA_C, SHA_B, SHA_A)


@pytest.mark.parametrize(
    ("token", "repo", "branch", "code"),
    [
        ("bad", "octo/app", "main", "connection_token_invalid"),
        ("good", "octo/app", "supprimee", "forge_branch_not_found"),
        ("good", "octo/disparu", "main", "forge_repo_not_found"),
    ],
)
async def test_github_causes_d_echec(token: str, repo: str, branch: str, code: str) -> None:
    async with _client(_github) as client:
        with pytest.raises(ForgeError) as exc:
            await GitHubStrategy().branch_head(client, "https://github.com", token, repo, branch)
    assert exc.value.code == code


async def test_github_sans_droit_et_injoignable() -> None:
    async with _client(lambda _r: httpx.Response(403, json={"message": "nope"})) as client:
        with pytest.raises(ForgeError) as exc:
            await GitHubStrategy().branch_head(client, "https://github.com", "t", "o/r", "main")
    assert exc.value.code == "forge_permission_denied"

    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with _client(boom) as client:
        with pytest.raises(ForgeError) as exc:
            await GitHubStrategy().branch_head(client, "https://ghe.interne", "t", "o/r", "main")
    assert exc.value.code == "connection_url_unreachable"


# --- GitLab ---------------------------------------------------------------------------

FEED_TOKEN = "glft-jeton-de-flux-secret"


def _atom(shas: list[str]) -> str:
    entries = "".join(
        f"<entry><id>https://gitlab.example/g/app/-/commit/{sha}</id>"
        f'<link href="https://gitlab.example/g/app/-/commit/{sha}"/><title>c</title></entry>'
        for sha in shas
    )
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'


def _gitlab(request: httpx.Request) -> httpx.Response:
    token = request.url.params.get("feed_token")
    if token == "expire":
        return httpx.Response(302, headers={"Location": "https://gitlab.example/users/sign_in"})
    if token == "page":
        return httpx.Response(200, text="<html><body>Sign in</body></html>")
    if token != FEED_TOKEN:
        return httpx.Response(401)
    path = request.url.path
    if path == "/g/app/-/commits/main" and request.url.params.get("format") == "atom":
        return httpx.Response(200, text=_atom([SHA_C, SHA_B, SHA_A]))
    if path == "/g/app/-/commits/feature/x":
        return httpx.Response(200, text=_atom([SHA_B]))
    if path == "/g/app.atom":
        return httpx.Response(200, text=_atom([]))
    return httpx.Response(404)


async def test_gitlab_lit_le_flux_atom_avec_le_jeton_de_flux() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _gitlab(request)

    async with _client(handler) as client:
        head = await GitLabStrategy().branch_head(
            client, "https://gitlab.example/", FEED_TOKEN, "g/app", "main"
        )
        slashed = await GitLabStrategy().branch_head(
            client, "https://gitlab.example", FEED_TOKEN, "g/app", "feature/x"
        )
    assert head == BranchHead(sha=SHA_C, recent=(SHA_C, SHA_B, SHA_A))
    assert slashed.sha == SHA_B
    # Le jeton de flux va dans l'adresse (GitLab n'accepte rien d'autre), jamais l'en-tête
    # du jeton personnel.
    assert "PRIVATE-TOKEN" not in seen[0].headers


@pytest.mark.parametrize(
    ("token", "repo", "branch", "code"),
    [
        ("expire", "g/app", "main", "connection_token_invalid"),
        ("revoque", "g/app", "main", "connection_token_invalid"),
        ("page", "g/app", "main", "connection_token_invalid"),
        (FEED_TOKEN, "g/app", "supprimee", "forge_branch_not_found"),
        (FEED_TOKEN, "g/disparu", "main", "forge_repo_not_found"),
    ],
)
async def test_gitlab_causes_d_echec(token: str, repo: str, branch: str, code: str) -> None:
    async with _client(_gitlab) as client:
        with pytest.raises(ForgeError) as exc:
            await GitLabStrategy().branch_head(
                client, "https://gitlab.example", token, repo, branch
            )
    assert exc.value.code == code
    assert token not in str(exc.value)


def test_le_jeton_de_flux_est_masque_dans_les_journaux_http(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert redact_url_secrets(f"GET https://g/x?format=atom&feed_token={FEED_TOKEN}") == (
        "GET https://g/x?format=atom&feed_token=***"
    )
    protect_http_logs()
    caplog.set_level(logging.INFO, logger="httpx")
    logging.getLogger("httpx").info(
        'HTTP Request: %s %s "%s"', "GET", f"https://g/x?feed_token={FEED_TOKEN}", "200 OK"
    )
    assert "feed_token=***" in caplog.text
    assert FEED_TOKEN not in caplog.text


# --- Azure DevOps ---------------------------------------------------------------------


def _azure(request: httpx.Request) -> httpx.Response:
    expected = "Basic " + base64.b64encode(b":pat").decode()
    if request.headers.get("Authorization") != expected:
        return httpx.Response(203, text="<html>sign in</html>")
    if request.url.path != "/org/proj/_apis/git/repositories/app/refs":
        return httpx.Response(404)
    assert request.url.params.get("filter", "").startswith("heads/")
    # Le filtre est un préfixe : heads/main rend aussi heads/main-2.
    refs = [
        {"name": "refs/heads/main-2", "objectId": SHA_A},
        {"name": "refs/heads/main", "objectId": SHA_C},
    ]
    wanted = request.url.params["filter"].removeprefix("heads/")
    return httpx.Response(
        200, json={"value": [r for r in refs if r["name"].startswith(f"refs/heads/{wanted}")]}
    )


async def test_azure_lit_la_reference_exacte_de_la_branche() -> None:
    async with _client(_azure) as client:
        head = await AzureDevOpsStrategy().branch_head(
            client, "https://dev.azure.com/org", "pat", "proj/app", "main"
        )
    assert head == BranchHead(sha=SHA_C)


@pytest.mark.parametrize(
    ("token", "repo", "branch", "code"),
    [
        ("expire", "proj/app", "main", "connection_token_invalid"),
        ("pat", "proj/app", "supprimee", "forge_branch_not_found"),
        ("pat", "proj/disparu", "main", "forge_repo_not_found"),
    ],
)
async def test_azure_causes_d_echec(token: str, repo: str, branch: str, code: str) -> None:
    async with _client(_azure) as client:
        with pytest.raises(ForgeError) as exc:
            await AzureDevOpsStrategy().branch_head(
                client, "https://dev.azure.com/org", token, repo, branch
            )
    assert exc.value.code == code
