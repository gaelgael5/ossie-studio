from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from ossie_studio.forges.azure import AzureDevOpsStrategy
from ossie_studio.forges.base import ForgeError
from ossie_studio.forges.github import GitHubStrategy
from ossie_studio.forges.gitlab import GitLabStrategy


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


# --- GitHub ---------------------------------------------------------------


def _github_handler(request: httpx.Request) -> httpx.Response:
    if request.headers.get("Authorization") != "Bearer good":
        return httpx.Response(401)
    if request.url.path == "/user":
        return httpx.Response(200, json={"login": "octocat"})
    if request.url.path == "/user/repos":
        page = int(request.url.params.get("page", "1"))
        items = (
            [{"full_name": f"octocat/repo{i}", "html_url": f"https://x/{i}"} for i in range(100)]
            if page == 1
            else [{"full_name": "octocat/last", "html_url": "https://x/last"}]
        )
        return httpx.Response(200, json=items)
    return httpx.Response(404)


async def test_github_verify_rend_identite() -> None:
    async with _client(_github_handler) as client:
        identity = await GitHubStrategy().verify(client, "https://github.com", "good")
    assert identity.username == "octocat"


async def test_github_jeton_invalide_refuse() -> None:
    async with _client(_github_handler) as client:
        with pytest.raises(ForgeError) as exc:
            await GitHubStrategy().verify(client, "https://github.com", "bad")
    assert exc.value.code == "connection_token_invalid"


async def test_github_liste_gere_la_pagination() -> None:
    async with _client(_github_handler) as client:
        repos = await GitHubStrategy().list_repositories(client, "https://github.com", "good")
    assert len(repos) == 101  # 100 (page 1) + 1 (page 2)


async def test_github_url_injoignable() -> None:
    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with _client(boom) as client:
        with pytest.raises(ForgeError) as exc:
            await GitHubStrategy().verify(client, "https://ghe.interne", "good")
    assert exc.value.code == "connection_url_unreachable"


# --- GitLab ---------------------------------------------------------------


def _gitlab_handler(request: httpx.Request) -> httpx.Response:
    if request.headers.get("PRIVATE-TOKEN") != "good":
        return httpx.Response(401)
    if request.url.path == "/api/v4/user":
        return httpx.Response(200, json={"username": "gluser"})
    if request.url.path == "/api/v4/projects":
        page = int(request.url.params.get("page", "1"))
        items = (
            [{"path_with_namespace": f"g/p{i}", "web_url": f"https://g/{i}"} for i in range(100)]
            if page == 1
            else []
        )
        return httpx.Response(200, json=items)
    return httpx.Response(404)


async def test_gitlab_verify_rend_identite() -> None:
    async with _client(_gitlab_handler) as client:
        identity = await GitLabStrategy().verify(client, "https://gitlab.com", "good")
    assert identity.username == "gluser"


async def test_gitlab_liste_paginee() -> None:
    async with _client(_gitlab_handler) as client:
        repos = await GitLabStrategy().list_repositories(client, "https://gitlab.com", "good")
    assert len(repos) == 100


# --- Azure DevOps ---------------------------------------------------------


def _azure_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if "/orga-absente/" in path:
        return httpx.Response(404)
    if request.headers.get("Authorization", "").startswith("Basic ") is False:
        return httpx.Response(401)
    if path.endswith("/_apis/connectionData"):
        return httpx.Response(200, json={"authenticatedUser": {"providerDisplayName": "Az User"}})
    if path.endswith("/_apis/projects"):
        return httpx.Response(200, json={"value": [{"name": "Proj"}]})
    if path.endswith("/_apis/git/repositories"):
        return httpx.Response(200, json={"value": [{"name": "repo1", "webUrl": "https://az/r1"}]})
    return httpx.Response(404)


async def test_azure_verify_rend_identite() -> None:
    async with _client(_azure_handler) as client:
        identity = await AzureDevOpsStrategy().verify(client, "https://dev.azure.com/orga", "good")
    assert identity.username == "Az User"


async def test_azure_organisation_inexistante() -> None:
    async with _client(_azure_handler) as client:
        with pytest.raises(ForgeError) as exc:
            await AzureDevOpsStrategy().verify(client, "https://dev.azure.com/orga-absente", "good")
    assert exc.value.code == "connection_azure_org_not_found"


async def test_azure_liste_projets_puis_depots() -> None:
    async with _client(_azure_handler) as client:
        repos = await AzureDevOpsStrategy().list_repositories(
            client, "https://dev.azure.com/orga", "good"
        )
    assert [r.full_name for r in repos] == ["Proj/repo1"]


def test_erreurs_de_forge_ne_portent_jamais_le_jeton() -> None:
    # Le message d'une ForgeError est le code seul, jamais une valeur sensible.
    err = ForgeError("connection_token_invalid")
    assert json.dumps(str(err)) == '"connection_token_invalid"'


# --- Droit d'écriture d'un jeton personnel sur un dépôt -------------------------


def test_repo_path_depuis_l_url_de_clone() -> None:
    from ossie_studio.forges.base import repo_path

    assert repo_path("https://github.com", "https://github.com/octocat/r.git") == "octocat/r"
    assert repo_path("https://gitlab.x.org/", "https://gitlab.x.org/g/sous/p") == "g/sous/p"


async def test_github_depot_invisible_pas_d_ecriture() -> None:
    async with _client(_github_handler) as client:  # /repos/... → 404
        check = await GitHubStrategy().verify_write(client, "https://github.com", "o/r", "good")
    assert (check.login, check.can_write) == ("octocat", False)


def _gitlab_access_handler(level: int) -> object:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v4/user":
            return httpx.Response(200, json={"username": "gl-user"})
        if request.url.path.startswith("/api/v4/projects/"):
            assert request.url.raw_path.endswith(b"/projects/g%2Fp")
            return httpx.Response(
                200,
                json={
                    "permissions": {"project_access": None, "group_access": {"access_level": level}}
                },
            )
        return httpx.Response(404)

    return handler


@pytest.mark.parametrize(("level", "expected"), [(30, True), (40, True), (20, False)])
async def test_gitlab_niveau_d_acces_developer(level: int, expected: bool) -> None:
    async with _client(_gitlab_access_handler(level)) as client:
        check = await GitLabStrategy().verify_write(client, "https://gitlab.x.org", "g/p", "t")
    assert (check.login, check.can_write) == ("gl-user", expected)


async def test_azure_droit_non_verifiable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"authenticatedUser": {"providerDisplayName": "Alice Azure"}}
        )

    async with _client(handler) as client:
        check = await AzureDevOpsStrategy().verify_write(
            client, "https://dev.azure.com/o", "p/r", "t"
        )
    assert (check.login, check.can_write) == ("Alice Azure", None)


async def test_azure_connection_data_en_preversion() -> None:
    # Azure refuse connectionData en version non « preview » (400) : la
    # vérification du jeton doit demander une préversion.
    def handler(request: httpx.Request) -> httpx.Response:
        if not request.url.params.get("api-version", "").endswith("-preview.1"):
            return httpx.Response(400, json={"message": "version under preview"})
        return httpx.Response(200, json={"authenticatedUser": {"providerDisplayName": "Gaël"}})

    async with _client(handler) as client:
        identity = await AzureDevOpsStrategy().verify(client, "https://dev.azure.com/o", "t")
    assert identity.username == "Gaël"


async def test_azure_redirection_vers_la_connexion_jeton_refuse() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://login"}, text="<html>moved</html>")

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as exc:
            await AzureDevOpsStrategy().verify(client, "https://dev.azure.com/o", "mauvais")
    assert exc.value.code == "connection_token_invalid"


async def test_gitlab_portee_insuffisante_distinguee_du_jeton_invalide() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("PRIVATE-TOKEN") == "sans-portee":
            return httpx.Response(403, json={"error": "insufficient_scope"})
        return httpx.Response(401, json={"message": "401 Unauthorized"})

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as scope:
            await GitLabStrategy().verify(client, "https://gitlab.com", "sans-portee")
        with pytest.raises(ForgeError) as invalid:
            await GitLabStrategy().verify(client, "https://gitlab.com", "expire")
    assert scope.value.code == "connection_token_scope_insufficient"
    assert invalid.value.code == "connection_token_invalid"


def test_branche_par_defaut_declaree_puis_main_master_root() -> None:
    from ossie_studio.api.connections import pick_default_branch

    assert pick_default_branch(["dev", "main", "release"], "release") == "release"
    # Déclarée mais absente de la liste (ou inconnue) : main, puis master, puis root.
    assert pick_default_branch(["dev", "main"], "disparue") == "main"
    assert pick_default_branch(["dev", "master", "root"], None) == "master"
    assert pick_default_branch(["dev", "root"], None) == "root"
    assert pick_default_branch(["dev", "feature"], None) == ""


async def test_github_branche_par_defaut_lue_ou_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/repos/acme/app"):
            return httpx.Response(200, json={"default_branch": "develop"})
        return httpx.Response(404)

    async with _client(handler) as client:
        assert (
            await GitHubStrategy().default_branch(client, "https://github.com", "t", "acme/app")
            == "develop"
        )
        assert (
            await GitHubStrategy().default_branch(client, "https://github.com", "t", "acme/x")
            is None
        )


@pytest.mark.parametrize(
    ("base", "url", "expected"),
    [
        # La forme d'adresse qui renvoyait 404 à la publication.
        (
            "https://dev.azure.com/acmecorp",
            "https://dev.azure.com/acmecorp/Acme/_git/Catalogue-Produits",
            "Acme/Catalogue-Produits",
        ),
        ("https://dev.azure.com/org/", "https://dev.azure.com/org/P/_git/R.git", "P/R"),
        ("https://dev.azure.com/org", "https://dev.azure.com/org/P/_git/R/", "P/R"),
        ("https://dev.azure.com/org", "https://org@dev.azure.com/org/P/_git/R", "P/R"),
        (
            "https://dev.azure.com/org",
            "https://dev.azure.com/org/Mon%20Projet/_git/Mon%20D",
            "Mon Projet/Mon D",
        ),
        ("https://dev.azure.com/org", "https://dev.azure.com/org/_git/Solo", "Solo/Solo"),
        ("https://dev.azure.com/org", "https://dev.azure.com/org/my_git/_git/R", "my_git/R"),
        ("https://org.visualstudio.com", "https://org.visualstudio.com/P/_git/R", "P/R"),
        ("https://dev.azure.com/org", "https://dev.azure.com/org/P/R", "P/R"),
    ],
)
def test_azure_nom_du_depot_pour_l_api(base: str, url: str, expected: str) -> None:
    """Azure DevOps : l'adresse est « projet/_git/dépôt », l'API attend « projet/dépôt »."""
    from ossie_studio.forges.azure import _repo_api

    strategy = AzureDevOpsStrategy()
    name = strategy.repo_name(base, url)
    assert name == expected
    assert "/_git" not in _repo_api(base, name)
    # L'inverse de l'URL de clone.
    assert strategy.repo_name(base, strategy.git_clone_url(base, name)) == name


def test_github_et_gitlab_nom_du_depot_inchange() -> None:
    github = GitHubStrategy()
    gitlab = GitLabStrategy()
    assert github.repo_name("https://github.com", "https://github.com/octocat/r.git") == "octocat/r"
    assert gitlab.repo_name("https://gitlab.x.org/", "https://gitlab.x.org/g/sous/p") == "g/sous/p"


@pytest.mark.parametrize(
    ("forge", "base", "saisie", "expected"),
    [
        # Les trois cas du ticket : majuscules dans l'hôte, port par défaut d'un côté.
        ("gitlab", "https://git.example.com", "https://Git.Example.com/acme/shop", "acme/shop"),
        ("gitlab", "https://git.example.com:443", "https://git.example.com/acme/shop", "acme/shop"),
        (
            "github",
            "https://git.example.com",
            "https://git.example.com:443/acme/shop.git",
            "acme/shop",
        ),
        # Tout à la fois : barre finale, `.git`, majuscules, port par défaut.
        (
            "github",
            "HTTPS://GIT.EXAMPLE.COM:443/",
            "https://git.example.com/acme/shop.git/",
            "acme/shop",
        ),
        # Port non standard, le même des deux côtés.
        (
            "gitlab",
            "https://git.example.com:8443",
            "https://GIT.example.com:8443/g/sous/p",
            "g/sous/p",
        ),
        # Organisation de la connexion écrite avec une autre casse (Azure).
        (
            "azure_devops",
            "https://dev.azure.com/Acme",
            "https://Dev.Azure.com/acme/P/_git/R",
            "P/R",
        ),
        (
            "azure_devops",
            "https://dev.azure.com/acme",
            "https://dev.azure.com:443/Acme/_git/Solo",
            "Solo/Solo",
        ),
    ],
)
def test_nom_du_depot_lu_par_composants(forge: str, base: str, saisie: str, expected: str) -> None:
    """Une adresse acceptée à la création de l'espace donne un nom de dépôt sans schéma,
    hôte ni port : c'est lui qui part vers l'API de la forge à la publication."""
    from ossie_studio.forges.registry import get_strategy
    from ossie_studio.spaces.forms import is_repo_under_connection, normalize_repo_url

    url = normalize_repo_url(saisie)
    assert is_repo_under_connection(url, base)
    assert get_strategy(forge).repo_name(base, url) == expected


def test_nom_du_depot_hors_connexion_inchange() -> None:
    """Une adresse qui n'est pas sous la connexion garde la lecture d'avant, à la lettre."""
    from ossie_studio.forges.base import repo_path

    assert repo_path("https://github.com", "https://ailleurs.example.org/o/r.git") == (
        "https://ailleurs.example.org/o/r"
    )
    assert repo_path("https://github.com", "o/r") == "o/r"


# --- Listes de dépôts et de branches : la vraie cause d'un échec (ticket 35a8631e) -----------

_FORGES = (
    (GitHubStrategy(), "https://github.com", "octocat/repo"),
    (GitLabStrategy(), "https://gitlab.exemple", "groupe/projet"),
    (AzureDevOpsStrategy(), "https://dev.azure.com/org", "projet/depot"),
)
_FORGE_IDS = ["github", "gitlab", "azure"]


async def _listing_codes(strategy: Any, url: str, repo: str, handler: object) -> list[str]:
    """Le code levé par `list_repositories` puis par `list_branches`."""
    calls = (
        lambda c: strategy.list_repositories(c, url, "t"),
        lambda c: strategy.list_branches(c, url, "t", repo),
    )
    codes: list[str] = []
    for call in calls:
        async with _client(handler) as client:
            with pytest.raises(ForgeError) as exc:
                await call(client)
        codes.append(exc.value.code)
    return codes


def _down(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("forge injoignable", request=request)


def _timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("délai dépassé", request=request)


@pytest.mark.parametrize(("strategy", "url", "repo"), _FORGES, ids=_FORGE_IDS)
@pytest.mark.parametrize("handler", [_down, _timeout], ids=["coupee", "delai"])
async def test_liste_forge_injoignable_url_injoignable(
    strategy: Any, url: str, repo: str, handler: object
) -> None:
    """Critère 1 : réseau coupé ou délai dépassé → `connection_url_unreachable`, pas une
    exception httpx (500 côté route)."""
    codes = await _listing_codes(strategy, url, repo, handler)
    assert codes == ["connection_url_unreachable", "connection_url_unreachable"]


@pytest.mark.parametrize(("strategy", "url", "repo"), _FORGES, ids=_FORGE_IDS)
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (503, "connection_url_unreachable"),
        (500, "connection_url_unreachable"),
        (401, "connection_token_invalid"),
        (403, "forge_permission_denied"),
    ],
)
async def test_liste_statut_d_erreur_rend_sa_vraie_cause(
    strategy: Any, url: str, repo: str, status: int, expected: str
) -> None:
    """Critère 2 : 5xx → forge injoignable ; 401 → jeton invalide ; 403 (droit, quota) →
    `forge_permission_denied`, jamais « jeton invalide »."""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"message": "API rate limit exceeded"})

    assert await _listing_codes(strategy, url, repo, handler) == [expected, expected]


@pytest.mark.parametrize(("strategy", "url", "repo"), _FORGES, ids=_FORGE_IDS)
async def test_branches_d_un_depot_inconnu_ne_disent_pas_jeton_invalide(
    strategy: Any, url: str, repo: str
) -> None:
    """Critère 3 : 404 sur les branches d'un dépôt → `forge_permission_denied` (inconnu ou
    invisible pour ce jeton)."""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Not Found"})

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as exc:
            await strategy.list_branches(client, url, "t", repo)
    assert exc.value.code == "forge_permission_denied"


@pytest.mark.parametrize("status", [203, 302])
async def test_azure_redirection_sur_une_liste_reste_jeton_refuse(status: int) -> None:
    """Écueil du ticket 35a8631e : pour Azure, 203 ou redirection = jeton refusé."""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    codes = await _listing_codes(*_FORGES[2], handler)
    assert codes == ["connection_token_invalid", "connection_token_invalid"]


@pytest.mark.parametrize(
    ("strategy", "url"),
    [(GitHubStrategy(), "https://github.com"), (GitLabStrategy(), "https://gitlab.exemple")],
    ids=["github", "gitlab"],
)
async def test_echec_a_la_deuxieme_page_pas_de_liste_partielle(strategy: Any, url: str) -> None:
    """Critère 4 : la deuxième page échoue ; la liste n'est pas rendue tronquée."""
    item = {"full_name": "a/b", "html_url": "x", "path_with_namespace": "a/b", "web_url": "x"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page", "1") != "1":
            return httpx.Response(503)
        return httpx.Response(200, json=[item] * 100)

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as exc:
            await strategy.list_repositories(client, url, "t")
    assert exc.value.code == "connection_url_unreachable"


@pytest.mark.parametrize(("strategy", "url", "repo"), _FORGES, ids=_FORGE_IDS)
@pytest.mark.parametrize(
    "body",
    [b"<html>Connexion</html>", b'{"message": "ok"}', b'["x", 3]', b"[{}]", b'"texte"'],
    ids=["html", "objet", "liste-de-scalaires", "elements-incomplets", "chaine"],
)
async def test_liste_corps_inattendu_refus_nomme(
    strategy: Any, url: str, repo: str, body: bytes
) -> None:
    """Critère 5 : un 200 dont le corps n'est pas la liste attendue → refus nommé, pas une
    exception de lecture (500 côté route)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/_apis/projects"):
            # Azure : la liste des projets se lit, celle des dépôts non.
            return httpx.Response(200, json={"value": [{"name": "projet"}]})
        return httpx.Response(200, content=body)

    codes = await _listing_codes(strategy, url, repo, handler)
    assert codes == ["connection_url_unreachable", "connection_url_unreachable"]


# --- Vérifier une connexion : 200 sans le JSON attendu (ticket cfc6baf5) --------------------

_VERIFIED = (
    (GitHubStrategy(), "https://ghe.exemple.fr", "/api/v3/user", "login"),
    (GitLabStrategy(), "https://gitlab.exemple.fr", "/api/v4/user", "username"),
)
_VERIFIED_IDS = ["github", "gitlab"]


@pytest.mark.parametrize(("strategy", "url", "path", "field"), _VERIFIED, ids=_VERIFIED_IDS)
@pytest.mark.parametrize(
    "body",
    [b"<html>Connexion</html>", b"{}", b"null", b'["x"]', None, ""],
    ids=["html", "objet-vide", "null", "liste", "champ-null", "champ-vide"],
)
async def test_verify_corps_inattendu_refus_nomme(
    strategy: Any, url: str, path: str, field: str, body: bytes | str | None
) -> None:
    """Critères 1 et 2 : 200 avec une page HTML, un JSON sans l'identité (absente, nulle,
    vide) ou une liste → refus nommé `connection_url_unreachable`, jamais une identité
    ni une exception de lecture (500 côté route)."""
    content = body if isinstance(body, bytes) else json.dumps({field: body}).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == path
        return httpx.Response(200, content=content)

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as exc:
            await strategy.verify(client, url, "t")
    assert exc.value.code == "connection_url_unreachable"


@pytest.mark.parametrize(("strategy", "url", "path", "field"), _VERIFIED, ids=_VERIFIED_IDS)
@pytest.mark.parametrize("status", [203, 302])
async def test_verify_redirection_jeton_refuse(
    strategy: Any, url: str, path: str, field: str, status: int
) -> None:
    """Critère 3 : 203 ou redirection (page de connexion) → refus nommé, pas une identité."""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={field: "quelqu-un"})

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as exc:
            await strategy.verify(client, url, "t")
    assert exc.value.code == "connection_token_invalid"


@pytest.mark.parametrize(("strategy", "url", "path", "field"), _VERIFIED, ids=_VERIFIED_IDS)
async def test_verify_write_corps_inattendu_refus_nomme(
    strategy: Any, url: str, path: str, field: str
) -> None:
    """Critère 5 : l'identité se lit, la réponse du dépôt n'est pas du JSON → refus nommé."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == path:
            return httpx.Response(200, json={field: "moi"})
        return httpx.Response(200, text="<html>Connexion</html>")

    async with _client(handler) as client:
        with pytest.raises(ForgeError) as exc:
            await strategy.verify_write(client, url, "org/depot", "t")
    assert exc.value.code == "connection_url_unreachable"


@pytest.mark.parametrize(("strategy", "url", "path", "field"), _VERIFIED, ids=_VERIFIED_IDS)
@pytest.mark.parametrize("body", [b"<html>Connexion</html>", b'["main"]'], ids=["html", "liste"])
async def test_branche_par_defaut_corps_inattendu_none(
    strategy: Any, url: str, path: str, field: str, body: bytes
) -> None:
    """Écueil du ticket : la présélection avale toute erreur, corps inattendu compris."""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    async with _client(handler) as client:
        assert await strategy.default_branch(client, url, "t", "org/depot") is None


@pytest.mark.parametrize(
    "body",
    [b"<html>Connexion</html>", b"", b"null", b'["main"]', b"{}", b'{"defaultBranch": null}'],
    ids=["html", "vide", "null", "liste", "objet-vide", "champ-null"],
)
async def test_branche_par_defaut_azure_corps_inattendu_none(body: bytes) -> None:
    """Ticket bb744827 : une réponse 200 qui n'est pas le JSON attendu levait (500 côté
    route) ; comme GitHub et GitLab (cfc6baf5), la présélection rend None."""

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    async with _client(handler) as client:
        found = await AzureDevOpsStrategy().default_branch(
            client, "https://dev.azure.com/orga", "t", "projet/depot"
        )
    assert found is None


async def test_branche_par_defaut_azure_reponse_normale() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/orga/projet/_apis/git/repositories/depot"
        return httpx.Response(200, json={"defaultBranch": "refs/heads/principale"})

    async with _client(handler) as client:
        found = await AzureDevOpsStrategy().default_branch(
            client, "https://dev.azure.com/orga", "t", "projet/depot"
        )
    assert found == "principale"
