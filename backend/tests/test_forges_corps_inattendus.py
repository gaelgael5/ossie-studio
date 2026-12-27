"""Une forge qui répond par un succès avec autre chose que le corps attendu (page HTML
d'un portail de connexion, corps vide, JSON d'une autre forme) : les appels de pull
request rendent un refus nommé, jamais une autre exception (ticket D8)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest

from ossie_studio.forges.azure import AzureDevOpsStrategy
from ossie_studio.forges.base import ForgeError
from ossie_studio.forges.github import GitHubStrategy
from ossie_studio.forges.gitlab import GitLabStrategy

TOKEN = "jeton-secret-de-la-personne"
_PORTAL = "<html>Portail de connexion jeton-secret-de-la-personne</html>"

# (contenu, type) des corps reçus avec un statut de succès.
_BODIES: dict[str, tuple[str, str]] = {
    "html": (_PORTAL, "text/html"),
    "vide": ("", "application/json"),
    "liste": ("[]", "application/json"),
    "objet_vide": ("{}", "application/json"),
    "null": ("null", "application/json"),
    "sans_le_champ": ('{"title": "Publication", "state": "open"}', "application/json"),
    "liste_d_objets_vides": ("[{}]", "application/json"),
    "valeur_de_mauvaise_forme": ('{"value": [null], "number": "x"}', "application/json"),
}

Call = Callable[[Any, httpx.AsyncClient], Awaitable[object]]

_FORGES: dict[str, tuple[Callable[[], Any], str, str]] = {
    "github": (GitHubStrategy, "https://github.com", "acme/boutique"),
    "gitlab": (GitLabStrategy, "https://git.example.com", "acme/boutique"),
    "azure_devops": (AzureDevOpsStrategy, "https://dev.azure.com/acme", "boutique/depot"),
}


def _calls(url: str, repo: str) -> dict[str, Call]:
    return {
        "get": lambda f, c: f.get_pull_request(c, url, TOKEN, repo, "12"),
        "list": lambda f, c: f.list_pull_requests(c, url, TOKEN, repo, target="main"),
        "open": lambda f, c: f.open_pull_request(
            c,
            url,
            TOKEN,
            repo,
            source="ossie/alice",
            target="main",
            title="Publication",
            description="",
        ),
        "close": lambda f, c: f.close_pull_request(c, url, TOKEN, repo, "12"),
        "merge": lambda f, c: f.merge_pull_request(c, url, TOKEN, repo, "12"),
        "delete_branch": lambda f, c: f.delete_branch(c, url, TOKEN, repo, "ossie/alice"),
    }


# Les appels qui ne lisent aucun corps : rien à garder (GitHub et GitLab répondent sans
# corps à la suppression d'une branche).
_NO_BODY = {("github", "delete_branch"), ("gitlab", "delete_branch")}


@pytest.mark.parametrize("body", list(_BODIES))
@pytest.mark.parametrize("operation", ["get", "list", "open", "close", "merge", "delete_branch"])
@pytest.mark.parametrize("forge_key", list(_FORGES))
async def test_corps_inattendu_rend_un_refus_nomme(
    forge_key: str, operation: str, body: str
) -> None:
    if (forge_key, operation) in _NO_BODY:
        pytest.skip("aucun corps lu")
    content, kind = _BODIES[body]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=content, headers={"content-type": kind})

    factory, url, repo = _FORGES[forge_key]
    forge = factory()
    if isinstance(forge, AzureDevOpsStrategy):
        forge.merge_poll_delay = 0
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        try:
            await _calls(url, repo)[operation](forge, client)
        except ForgeError as error:
            # Un refus nommé ; ni le corps reçu ni le jeton dans l'erreur.
            assert error.code == "connection_url_unreachable"
            text = f"{error} {error.reason} {error.args}"
            assert TOKEN not in text and "Portail" not in text
            return
    # Un corps de la bonne forme sans pull request ouverte : une liste vide n'est pas
    # un refus (`[]` à la liste de GitHub et GitLab).
    assert (operation, body) == ("list", "liste") and forge_key != "azure_devops"
