from __future__ import annotations

import asyncio
import base64
from typing import Any
from urllib.parse import quote, unquote

import httpx
import structlog

from ossie_studio.forges.base import (
    MALFORMED_BODY,
    MAX_BRANCH_TIPS,
    PR_CLOSED,
    PR_MERGED,
    PR_OPEN,
    BranchHead,
    BranchTip,
    ForgeError,
    ForgeFormSpec,
    ForgeIdentity,
    ForgeRepo,
    PullRequest,
    WriteCheck,
    body_guard,
    check_listing,
    json_object,
    listing_body,
    pr_error,
    read_body,
    read_items,
    repo_path,
)
from ossie_studio.forges.repository_name import checked_repository, repository_name_valid

_API_VERSION = "7.0"
# connectionData (identité du jeton) n'existe qu'en préversion : sans le
# suffixe « -preview », Azure répond 400 (« version under preview »).
_CONNECTION_DATA_VERSION = "7.1-preview.1"
_TOP = 100
_CONTINUATION_HEADER = "x-ms-continuationtoken"


def _headers(token: str) -> dict[str, str]:
    # Azure DevOps : authentification Basic, PAT en mot de passe, login vide.
    encoded = base64.b64encode(f":{token}".encode()).decode("ascii")
    return {"Authorization": f"Basic {encoded}"}


def _classify(status: int) -> None:
    # 203 et 3xx : Azure renvoie vers sa page de connexion quand le jeton est
    # refusé (ou absent) plutôt qu'un 401.
    if status in (401, 403, 203) or 300 <= status < 400:
        raise ForgeError("connection_token_invalid")
    if status == 404:
        raise ForgeError("connection_azure_org_not_found")
    if status >= 400:
        raise ForgeError("connection_url_unreachable")


log = structlog.get_logger(__name__)

_HEADS = "refs/heads/"
_STATUS = {"active": PR_OPEN, "completed": PR_MERGED, "abandoned": PR_CLOSED}
# Une fusion Azure se termine en tâche de fond : états de refus définitifs.
_MERGE_FAILED = {"conflicts", "rejectedByPolicy", "failure"}
_ZERO_SHA = "0" * 40
# Inscrite dans la PR quand Ossie-studio réclame le contournement des politiques.
BYPASS_REASON = "Publié depuis Ossie-studio par une personne autorisée à contourner les politiques"


class _MergeConflict(ForgeError):
    """Refus pour conflit : jamais contourné (ce n'est pas une politique)."""


def _is_conflict(error: ForgeError) -> bool:
    return isinstance(error, _MergeConflict)


def _segment(part: str) -> str:
    """Un projet ou un dépôt dans une adresse : encodé en entier (ticket ad34d808 ; un
    nom Azure peut porter des espaces ou un « % »)."""
    return quote(part, safe="")


def _repo_api(url: str, repo: str) -> str:
    """L'adresse d'un dépôt dans l'API : le dépôt de l'espace (pull requests), tiré de
    l'adresse réglée par un administrateur (`repo_name`), et la tête d'une branche
    surveillée, dont le nom a été contrôlé avant (`branch_watch.service.resolve_target`)."""
    project, _, name = repo.partition("/")
    if not project or not name:
        raise ForgeError("connection_url_unreachable")
    return f"{url.rstrip('/')}/{quote(project)}/_apis/git/repositories/{quote(name)}"


def _cited_repo_api(url: str, repo: str) -> str:
    """L'adresse d'un dépôt cité par une source Git (branches du formulaire, branche
    suivie) : le nom contrôlé (ticket ad34d808), le projet et le dépôt encodés chacun en
    entier."""
    project, _, name = checked_repository(repo).partition("/")
    if not project or not name:
        raise ForgeError("connection_url_unreachable")
    return f"{url.rstrip('/')}/{_segment(project)}/_apis/git/repositories/{_segment(name)}"


def _azure_pr(body: Any, url: str, repo: str) -> PullRequest:
    """Une pull request lue dans un corps de réponse ; un corps d'une autre forme lève
    l'une des exceptions de `MALFORMED_BODY` (voir `read_body`)."""
    data = json_object(body)
    number = int(data["pullRequestId"])
    project, _, name = repo.partition("/")
    web = (data.get("repository") or {}).get("webUrl") or (
        f"{url.rstrip('/')}/{project}/_git/{name}"
    )
    author = data.get("createdBy") or {}
    return PullRequest(
        id=str(number),
        number=number,
        url=f"{web}/pullrequest/{number}",
        state=_STATUS.get(str(data.get("status")), PR_CLOSED),
        source=str(data.get("sourceRefName") or "").removeprefix(_HEADS),
        target=str(data.get("targetRefName") or "").removeprefix(_HEADS),
        author=str(author.get("uniqueName") or author.get("displayName") or ""),
        title=str(data.get("title") or ""),
        # Azure ne renseigne `forkSource` que pour une PR venue d'un fork.
        from_fork=bool(data.get("forkSource")),
    )


def _pr_object(body: Any, url: str, repo: str) -> dict[str, Any]:
    """Le corps d'une réponse qui doit être une pull request, vérifié : il se lit comme
    une pull request (ticket D8). Un objet sans identifiant ni statut faisait attendre la
    fusion comme si la forge la traitait."""
    data = json_object(body)
    _azure_pr(data, url, repo)
    return data


def _failed(response: httpx.Response) -> bool:
    """Un refus : erreur HTTP, ou renvoi vers la page de connexion (jeton refusé)."""
    status = response.status_code
    return status >= 400 or status == 203 or 300 <= status < 400


async def _send(
    client: httpx.AsyncClient, method: str, url: str, token: str, **kwargs: Any
) -> httpx.Response:
    params = {"api-version": _API_VERSION, **kwargs.pop("params", {})}
    try:
        return await client.request(method, url, headers=_headers(token), params=params, **kwargs)
    except httpx.HTTPError as exc:
        raise ForgeError("connection_url_unreachable") from exc


class AzureDevOpsStrategy:
    # Suivi d'une fusion lancée (Azure la termine en tâche de fond).
    merge_poll_attempts = 10
    merge_poll_delay = 0.5

    async def verify(self, client: httpx.AsyncClient, url: str, token: str) -> ForgeIdentity:
        org = url.rstrip("/")
        try:
            response = await client.get(
                f"{org}/_apis/connectionData",
                headers=_headers(token),
                params={"api-version": _CONNECTION_DATA_VERSION},
            )
        except httpx.HTTPError as exc:
            raise ForgeError("connection_url_unreachable") from exc
        _classify(response.status_code)
        try:
            user = response.json().get("authenticatedUser", {})
        except ValueError:
            raise ForgeError("connection_token_invalid") from None
        name = user.get("providerDisplayName") or user.get("customDisplayName")
        if not name:
            raise ForgeError("connection_token_invalid")
        return ForgeIdentity(username=str(name))

    async def list_repositories(
        self, client: httpx.AsyncClient, url: str, token: str
    ) -> list[ForgeRepo]:
        org = url.rstrip("/")
        repos: list[ForgeRepo] = []
        for project in await self._list_projects(client, org, token):
            # Ticket 35a8631e : `_send` traduit la forge injoignable ; `check_listing` ne dit
            # « jeton invalide » que pour un jeton refusé (un 403 de quota ne l'est pas).
            response = await _send(client, "GET", f"{org}/{project}/_apis/git/repositories", token)
            check_listing(response)
            try:
                repos.extend(
                    ForgeRepo(full_name=f"{project}/{repo['name']}", url=str(repo["webUrl"]))
                    for repo in listing_body(response, "value")
                )
            except MALFORMED_BODY as exc:
                raise ForgeError("connection_url_unreachable") from exc
        return repos

    async def _list_projects(self, client: httpx.AsyncClient, org: str, token: str) -> list[str]:
        projects: list[str] = []
        continuation: str | None = None
        while True:
            params: dict[str, str | int] = {"$top": _TOP}
            if continuation:
                params["continuationToken"] = continuation
            response = await _send(client, "GET", f"{org}/_apis/projects", token, params=params)
            # Un 404 sur les projets : l'organisation n'existe pas (comme au test de connexion).
            check_listing(response, not_found="connection_azure_org_not_found")
            try:
                projects.extend(str(p["name"]) for p in listing_body(response, "value"))
            except MALFORMED_BODY as exc:
                raise ForgeError("connection_url_unreachable") from exc
            continuation = response.headers.get(_CONTINUATION_HEADER)
            if not continuation:
                return projects

    async def list_branches(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> list[str]:
        # full_name d'un dépôt Azure = "projet/depot" (`_cited_repo_api` le contrôle).
        # Ticket 35a8631e : même lecture que la liste des dépôts.
        response = await _send(
            client,
            "GET",
            f"{_cited_repo_api(url, repo)}/refs",
            token,
            params={"filter": "heads"},
        )
        check_listing(response)
        names: list[str] = []
        try:
            for ref in listing_body(response, "value"):
                name = str(ref.get("name", ""))
                if name.startswith("refs/heads/"):
                    names.append(name.removeprefix("refs/heads/"))
        except MALFORMED_BODY as exc:
            raise ForgeError("connection_url_unreachable") from exc
        return names

    async def list_branch_tips(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, prefix: str
    ) -> list[BranchTip]:
        # Les statistiques des branches : chaque branche avec son dernier commit (auteur,
        # date) en un appel ; le préfixe se filtre ici.
        response = await _send(client, "GET", f"{_repo_api(url, repo)}/stats/branches", token)
        check_listing(response)
        tips: list[BranchTip] = []
        try:
            for branch in listing_body(response, "value"):
                name = str(branch["name"]).removeprefix(_HEADS)
                if not name.startswith(prefix):
                    continue
                commit = branch.get("commit") or {}
                committer, author = commit.get("committer") or {}, commit.get("author") or {}
                tips.append(
                    BranchTip(
                        name,
                        str(commit.get("commitId") or ""),
                        committer.get("date") or author.get("date"),
                        author.get("name"),
                    )
                )
        except MALFORMED_BODY as exc:
            raise ForgeError("connection_url_unreachable") from exc
        return sorted(tips, key=lambda t: t.name)[:MAX_BRANCH_TIPS]

    async def default_branch(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> str | None:
        # Simple confort d'affichage (présélection) : toute erreur → None.
        project, _, repo_name = repo.partition("/")
        if not project or not repo_name or not repository_name_valid(repo):
            return None
        try:
            response = await client.get(
                _cited_repo_api(url, repo),
                headers=_headers(token),
                params={"api-version": _API_VERSION},
            )
        except httpx.HTTPError:
            return None
        if response.status_code >= 400:
            return None
        try:
            value = response.json().get("defaultBranch")
        except MALFORMED_BODY:
            return None  # corps inattendu : même repli que toute erreur (ticket bb744827)
        return str(value).removeprefix("refs/heads/") if value else None

    async def verify_write(
        self, client: httpx.AsyncClient, url: str, repo: str, token: str
    ) -> WriteCheck:
        # Le droit de pousser d'un PAT Azure DevOps ne se lit pas simplement par
        # l'API : on rend l'identité et « non vérifiable », jamais un oui deviné.
        identity = await self.verify(client, url, token)
        return WriteCheck(login=identity.username, can_write=None)

    def git_username(self) -> str:
        return "pat"

    def git_clone_url(self, base_url: str, repo: str) -> str:
        # full_name d'un dépôt Azure = "projet/depot" → .../projet/_git/depot
        project, _, name = checked_repository(repo).partition("/")
        return f"{base_url.rstrip('/')}/{_segment(project)}/_git/{_segment(name or project)}"

    def repo_name(self, base_url: str, repo_url: str) -> str:
        # L'adresse d'un dépôt Azure est « <organisation>/<projet>/_git/<dépôt> » (ou
        # « <organisation>/_git/<dépôt> » quand le projet porte le nom du dépôt), son nom
        # pour l'API « projet/dépôt ». Le chemin brut « projet/_git/dépôt » faisait viser à
        # l'API un dépôt nommé « _git/… » : 404 à l'ouverture de la PR de publication.
        # Les segments sont décodés (« Mon%20Projet ») : _repo_api les réencode.
        path = repo_path(base_url, repo_url)
        segments = path.split("/")
        if "_git" not in segments:
            return unquote(path)
        at = segments.index("_git")
        name = segments[at + 1] if at + 1 < len(segments) else ""
        project = segments[at - 1] if at > 0 else name
        return f"{unquote(project)}/{unquote(name)}"

    def form_spec(self) -> ForgeFormSpec:
        # Pas de défaut : l'URL de l'organisation (https://dev.azure.com/<org>)
        # est propre à chaque client, donc obligatoire.
        return ForgeFormSpec(forge="azure_devops", default_url="", url_required=True)

    # --- Pull requests (enabler 9200614c) ---------------------------------------------

    async def _raw_pr(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, pr_id: str
    ) -> dict[str, Any]:
        response = await _send(client, "GET", f"{_repo_api(url, repo)}/pullrequests/{pr_id}", token)
        if _failed(response):
            raise pr_error(response, token)
        return read_body(response, lambda body: _pr_object(body, url, repo))

    async def open_pull_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        token: str,
        repo: str,
        *,
        source: str,
        target: str,
        title: str,
        description: str,
    ) -> PullRequest:
        response = await _send(
            client,
            "POST",
            f"{_repo_api(url, repo)}/pullrequests",
            token,
            json={
                "sourceRefName": f"{_HEADS}{source}",
                "targetRefName": f"{_HEADS}{target}",
                "title": title,
                "description": description,
            },
        )
        if _failed(response):
            raise pr_error(response, token, not_found="forge_branch_not_found")
        return read_body(response, lambda data: _azure_pr(data, url, repo))

    async def get_pull_request(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, pr_id: str
    ) -> PullRequest:
        return _azure_pr(await self._raw_pr(client, url, token, repo, pr_id), url, repo)

    async def list_pull_requests(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, *, target: str
    ) -> list[PullRequest]:
        found: list[PullRequest] = []
        skip = 0
        while True:
            response = await _send(
                client,
                "GET",
                f"{_repo_api(url, repo)}/pullrequests",
                token,
                params={
                    "searchCriteria.status": "active",
                    "searchCriteria.targetRefName": f"{_HEADS}{target}",
                    "$top": _TOP,
                    "$skip": skip,
                },
            )
            if _failed(response):
                raise pr_error(response, token)
            batch = read_items(response, lambda item: _azure_pr(item, url, repo), "value")
            found.extend(batch)
            if len(batch) < _TOP:
                # Azure rend les plus récentes d'abord : la file se lit dans l'ordre.
                return sorted(found, key=lambda pr: pr.number)
            skip += _TOP

    async def close_pull_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        token: str,
        repo: str,
        pr_id: str,
        comment: str | None = None,
    ) -> PullRequest:
        base = f"{_repo_api(url, repo)}/pullrequests/{pr_id}"
        if comment:
            posted = await _send(
                client,
                "POST",
                f"{base}/threads",
                token,
                json={
                    "comments": [{"parentCommentId": 0, "content": comment, "commentType": 1}],
                    "status": 4,
                },
            )
            if _failed(posted):
                raise pr_error(posted, token)
        response = await _send(client, "PATCH", base, token, json={"status": "abandoned"})
        if _failed(response):
            raise pr_error(response, token)
        return read_body(response, lambda data: _azure_pr(data, url, repo))

    async def merge_pull_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        token: str,
        repo: str,
        pr_id: str,
        message: str | None = None,
    ) -> PullRequest:
        """Fusion ordinaire ; si une politique de branche la refuse, une seconde demande
        réclame le contournement des politiques (`bypassPolicy`).

        Gael, 07/12/2026 : « je devrais avoir le droit de pousser sans avoir l'obligation
        d'être relu » — son compte Azure a « Bypass policies when completing pull
        requests ». Azure n'applique ce droit que si la demande le réclame : sans cette
        seconde demande, la publication restait en attente d'un relecteur. C'est Azure
        qui décide qui peut contourner : sans la permission, la seconde demande est
        refusée et le refus de la première est rendu tel quel (la publication entre dans
        la file). Un conflit n'est jamais contourné : ce n'est pas une politique."""
        try:
            return await self._complete(client, url, token, repo, pr_id, message, bypass=False)
        except ForgeError as refused:
            if refused.code != "forge_merge_refused" or _is_conflict(refused):
                raise
            try:
                merged = await self._complete(client, url, token, repo, pr_id, message, bypass=True)
            except ForgeError as bypass_refused:
                log.info("azure_policy_bypass_refused", pr=pr_id, code=bypass_refused.code)
                raise refused from None
            log.info("azure_policy_bypassed", pr=pr_id, reason=refused.reason)
            return merged

    async def _complete(
        self,
        client: httpx.AsyncClient,
        url: str,
        token: str,
        repo: str,
        pr_id: str,
        message: str | None,
        *,
        bypass: bool,
    ) -> PullRequest:
        current = await self._raw_pr(client, url, token, repo, pr_id)
        commit = (current.get("lastMergeSourceCommit") or {}).get("commitId")
        options: dict[str, Any] = {"mergeStrategy": "noFastForward", "deleteSourceBranch": False}
        if message:
            options["mergeCommitMessage"] = message
        if bypass:
            options["bypassPolicy"] = True
            options["bypassReason"] = BYPASS_REASON
        response = await _send(
            client,
            "PATCH",
            f"{_repo_api(url, repo)}/pullrequests/{pr_id}",
            token,
            json={
                "status": "completed",
                "lastMergeSourceCommit": {"commitId": commit},
                "completionOptions": options,
            },
        )
        if _failed(response):
            raise pr_error(response, token, refused="forge_merge_refused")
        data = read_body(response, lambda body: _pr_object(body, url, repo))
        for attempt in range(self.merge_poll_attempts):
            if data.get("status") == "completed":
                return _azure_pr(data, url, repo)
            status = str(data.get("mergeStatus") or "")
            if status in _MERGE_FAILED:
                reason = str(data.get("mergeFailureMessage") or status)
                error = _MergeConflict if status == "conflicts" else ForgeError
                raise error("forge_merge_refused", reason[:300])
            if attempt < self.merge_poll_attempts - 1:
                await asyncio.sleep(self.merge_poll_delay)
                data = await self._raw_pr(client, url, token, repo, pr_id)
        raise ForgeError(
            "forge_merge_refused", "la fusion attend sur la forge (politiques de branche)"
        )

    async def delete_branch(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, branch: str
    ) -> None:
        refs = f"{_repo_api(url, repo)}/refs"
        response = await _send(client, "GET", refs, token, params={"filter": f"heads/{branch}"})
        if _failed(response):
            raise pr_error(response, token, not_found="forge_branch_not_found")
        name = f"{_HEADS}{branch}"
        refs_found = read_items(response, json_object, "value")
        with body_guard():
            found = [str(ref["objectId"]) for ref in refs_found if ref.get("name") == name]
        if not found:
            raise ForgeError("forge_branch_not_found")
        update = await _send(
            client,
            "POST",
            refs,
            token,
            json=[{"name": name, "oldObjectId": found[0], "newObjectId": _ZERO_SHA}],
        )
        if _failed(update):
            raise pr_error(update, token, not_found="forge_branch_not_found")
        results = read_items(update, json_object, "value")
        if results and not results[0].get("success", True):
            raise ForgeError("forge_refused", str(results[0].get("customMessage") or "")[:300])

    # --- Surveillance des branches distantes (ticket ccb505f1) ------------------------

    def watch_secret_category(self) -> str | None:
        return None  # le jeton d'accès personnel de la connexion Azure DevOps

    async def branch_head(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, branch: str
    ) -> BranchHead:
        # Les références de la branche (`refs?filter=heads/<branche>`) : la tête seule,
        # sans historique — le retard s'affiche alors « en retard », sans nombre.
        response = await _send(
            client,
            "GET",
            f"{_repo_api(url, repo)}/refs",
            token,
            params={"filter": f"heads/{branch}"},
        )
        status = response.status_code
        if status in (401, 203) or 300 <= status < 400:
            raise ForgeError("connection_token_invalid")
        if status == 403:
            raise ForgeError("forge_permission_denied")
        if status == 404:
            raise ForgeError("forge_repo_not_found")
        if status >= 400:
            raise ForgeError("connection_url_unreachable")
        try:
            refs = response.json().get("value", [])
        except (ValueError, AttributeError):
            raise ForgeError("connection_url_unreachable") from None
        # Le filtre est un préfixe (heads/main rend aussi heads/main-2) : nom exact.
        name = f"{_HEADS}{branch}"
        found = [r for r in refs if isinstance(r, dict) and r.get("name") == name]
        sha = str(found[0].get("objectId") or "") if found else ""
        if not sha:
            raise ForgeError("forge_branch_not_found")
        return BranchHead(sha=sha)
