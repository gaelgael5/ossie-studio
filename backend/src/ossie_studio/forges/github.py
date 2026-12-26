from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

import httpx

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
    check_listing,
    identity_field,
    json_object,
    listing_body,
    pr_error,
    read_body,
    read_items,
    repo_path,
)
from ossie_studio.forges.repository_name import repository_name_valid, repository_path

_PER_PAGE = 100
_GITHUB_COM = "https://github.com"
# Commits récents lus avec la tête d'une branche surveillée (ticket ccb505f1) : de quoi
# compter le retard d'une copie dans la même réponse.
_WATCH_WINDOW = 50
# Appels simultanés pour lire le dernier commit des branches d'un préfixe.
_TIP_CONCURRENCY = 8


def _api_base(url: str) -> str:
    # github.com → api.github.com ; une instance GitHub Enterprise → <url>/api/v3.
    normalized = url.rstrip("/")
    if normalized in (_GITHUB_COM, "https://www.github.com"):
        return "https://api.github.com"
    return f"{normalized}/api/v3"


def _repo_api(url: str, repo: str) -> str:
    """L'adresse d'un dépôt dans l'API, son nom tel quel : le dépôt de l'espace (pull
    requests, droit d'écriture), tiré de l'adresse réglée par un administrateur
    (`repo_name`), et la tête d'une branche surveillée, dont le nom a été contrôlé avant
    (`branch_watch.service.resolve_target`)."""
    return f"{_api_base(url)}/repos/{repo}"


def _cited_repo_api(url: str, repo: str) -> str:
    """L'adresse d'un dépôt cité par une source Git (branches du formulaire, branche
    suivie) : le nom contrôlé puis encodé (ticket ad34d808)."""
    return f"{_api_base(url)}/repos/{repository_path(repo)}"


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}


def _pull_request(body: Any) -> PullRequest:
    """Une pull request lue dans un corps de réponse ; un corps d'une autre forme lève
    l'une des exceptions de `MALFORMED_BODY` (voir `read_body`)."""
    data = json_object(body)
    if data.get("merged") or data.get("merged_at"):
        state = PR_MERGED
    else:
        state = PR_OPEN if data.get("state") == "open" else PR_CLOSED
    head, base = data.get("head") or {}, data.get("base") or {}
    return PullRequest(
        id=str(data["number"]),
        number=int(data["number"]),
        url=str(data.get("html_url") or ""),
        state=state,
        source=str(head.get("ref") or ""),
        target=str(base.get("ref") or ""),
        author=str((data.get("user") or {}).get("login") or ""),
        title=str(data.get("title") or ""),
        # Dépôt de la branche source différent de celui de la cible. Un fork supprimé
        # donne `head.repo` nul : c'est encore un autre dépôt.
        from_fork=_repo_id(head) != _repo_id(base),
    )


def _repo_id(side: dict[str, Any]) -> object:
    return (side.get("repo") or {}).get("id")


async def _send(
    client: httpx.AsyncClient, method: str, url: str, token: str, **kwargs: Any
) -> httpx.Response:
    try:
        return await client.request(method, url, headers=_headers(token), **kwargs)
    except httpx.HTTPError as exc:
        raise ForgeError("connection_url_unreachable") from exc


class GitHubStrategy:
    async def verify(self, client: httpx.AsyncClient, url: str, token: str) -> ForgeIdentity:
        try:
            response = await client.get(f"{_api_base(url)}/user", headers=_headers(token))
        except httpx.HTTPError as exc:
            raise ForgeError("connection_url_unreachable") from exc
        status = response.status_code
        # 203 ou redirection : renvoi vers une page de connexion, comme chez Azure.
        if status in (401, 403, 203) or 300 <= status < 400:
            raise ForgeError("connection_token_invalid")
        if status >= 400:
            raise ForgeError("connection_url_unreachable")
        return ForgeIdentity(username=identity_field(response, "login"))

    async def list_repositories(
        self, client: httpx.AsyncClient, url: str, token: str
    ) -> list[ForgeRepo]:
        repos: list[ForgeRepo] = []
        page = 1
        while True:
            # Ticket 35a8631e : forge injoignable, statut d'erreur et corps inattendu sont
            # des refus nommés, à chaque page (aucune liste partielle rendue complète).
            response = await _send(
                client,
                "GET",
                f"{_api_base(url)}/user/repos",
                token,
                params={
                    "per_page": _PER_PAGE,
                    "page": page,
                    "affiliation": "owner,collaborator,organization_member",
                },
            )
            # Un 404 sur la liste des dépôts de la personne : l'adresse n'est pas une API GitHub.
            check_listing(response, not_found="connection_url_unreachable")
            batch = listing_body(response)
            try:
                repos.extend(
                    ForgeRepo(full_name=str(r["full_name"]), url=str(r["html_url"])) for r in batch
                )
            except MALFORMED_BODY as exc:
                raise ForgeError("connection_url_unreachable") from exc
            if len(batch) < _PER_PAGE:
                return repos
            page += 1

    async def list_branches(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> list[str]:
        names: list[str] = []
        page = 1
        while True:
            # Ticket 35a8631e : même lecture que la liste des dépôts.
            response = await _send(
                client,
                "GET",
                f"{_cited_repo_api(url, repo)}/branches",
                token,
                params={"per_page": _PER_PAGE, "page": page},
            )
            check_listing(response)
            batch = listing_body(response)
            try:
                names.extend(str(b["name"]) for b in batch)
            except MALFORMED_BODY as exc:
                raise ForgeError("connection_url_unreachable") from exc
            if len(batch) < _PER_PAGE:
                return names
            page += 1

    async def list_branch_tips(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, prefix: str
    ) -> list[BranchTip]:
        # Les références d'un préfixe en un appel (`matching-refs`), puis le commit de
        # chacune : GitHub ne rend ni la date ni l'auteur avec la référence.
        response = await _send(
            client,
            "GET",
            f"{_repo_api(url, repo)}/git/matching-refs/heads/{quote(prefix, safe='/')}",
            token,
        )
        check_listing(response)
        heads: list[tuple[str, str]] = []
        try:
            for ref in listing_body(response):
                name = str(ref["ref"]).removeprefix("refs/heads/")
                if name.startswith(prefix):
                    heads.append((name, str(ref["object"]["sha"])))
        except MALFORMED_BODY as exc:
            raise ForgeError("connection_url_unreachable") from exc
        heads = sorted(heads)[:MAX_BRANCH_TIPS]
        gate = asyncio.Semaphore(_TIP_CONCURRENCY)

        async def tip(name: str, sha: str) -> BranchTip:
            async with gate:
                commit = await _send(client, "GET", f"{_repo_api(url, repo)}/commits/{sha}", token)
            if commit.status_code >= 300:
                return BranchTip(name, sha)
            try:
                data = commit.json().get("commit") or {}
                committer, author = data.get("committer") or {}, data.get("author") or {}
                return BranchTip(
                    name, sha, committer.get("date") or author.get("date"), author.get("name")
                )
            except MALFORMED_BODY:
                return BranchTip(name, sha)

        return list(await asyncio.gather(*(tip(n, sha) for n, sha in heads)))

    async def default_branch(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> str | None:
        # Simple confort d'affichage (présélection) : toute erreur → None.
        if not repository_name_valid(repo):
            return None  # nom refusé : aucun appel (ticket ad34d808)
        try:
            response = await client.get(_cited_repo_api(url, repo), headers=_headers(token))
        except httpx.HTTPError:
            return None
        if response.status_code >= 400:
            return None
        try:
            value = response.json().get("default_branch")
        except MALFORMED_BODY:
            return None  # corps inattendu : même repli que toute erreur (ticket cfc6baf5)
        return str(value).removeprefix("refs/heads/") if value else None

    async def verify_write(
        self, client: httpx.AsyncClient, url: str, repo: str, token: str
    ) -> WriteCheck:
        identity = await self.verify(client, url, token)
        try:
            response = await client.get(_repo_api(url, repo), headers=_headers(token))
        except httpx.HTTPError as exc:
            raise ForgeError("connection_url_unreachable") from exc
        if response.status_code == 404:
            # Dépôt invisible pour ce compte : il ne peut pas y pousser.
            return WriteCheck(login=identity.username, can_write=False)
        if response.status_code >= 400:
            raise ForgeError("connection_url_unreachable")
        try:
            permissions = response.json().get("permissions") or {}
            can_write = bool(permissions.get("push"))
        except MALFORMED_BODY as exc:
            # Ticket cfc6baf5 : une réponse qui n'est pas celle d'un dépôt (page HTML)
            # est un refus nommé, pas une erreur 500.
            raise ForgeError("connection_url_unreachable") from exc
        return WriteCheck(login=identity.username, can_write=can_write)

    def git_username(self) -> str:
        return "x-access-token"

    def git_clone_url(self, base_url: str, repo: str) -> str:
        return f"{base_url.rstrip('/')}/{repository_path(repo)}.git"

    def repo_name(self, base_url: str, repo_url: str) -> str:
        return repo_path(base_url, repo_url)

    def form_spec(self) -> ForgeFormSpec:
        return ForgeFormSpec(forge="github", default_url=_GITHUB_COM, url_required=False)

    # --- Pull requests (enabler 9200614c) ---------------------------------------------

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
            f"{_repo_api(url, repo)}/pulls",
            token,
            json={"title": title, "head": source, "base": target, "body": description},
        )
        if response.status_code >= 400:
            raise pr_error(response, token, not_found="forge_branch_not_found")
        return read_body(response, _pull_request)

    async def get_pull_request(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, pr_id: str
    ) -> PullRequest:
        response = await _send(client, "GET", f"{_repo_api(url, repo)}/pulls/{pr_id}", token)
        if response.status_code >= 400:
            raise pr_error(response, token)
        return read_body(response, _pull_request)

    async def list_pull_requests(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, *, target: str
    ) -> list[PullRequest]:
        found: list[PullRequest] = []
        page = 1
        while True:
            response = await _send(
                client,
                "GET",
                f"{_repo_api(url, repo)}/pulls",
                token,
                params={
                    "state": "open",
                    "base": target,
                    "sort": "created",
                    "direction": "asc",
                    "per_page": _PER_PAGE,
                    "page": page,
                },
            )
            if response.status_code >= 400:
                raise pr_error(response, token)
            batch = read_items(response, _pull_request)
            found.extend(batch)
            if len(batch) < _PER_PAGE:
                return found
            page += 1

    async def close_pull_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        token: str,
        repo: str,
        pr_id: str,
        comment: str | None = None,
    ) -> PullRequest:
        if comment:
            # Le commentaire d'une PR GitHub est celui de son ticket (issue).
            posted = await _send(
                client,
                "POST",
                f"{_repo_api(url, repo)}/issues/{pr_id}/comments",
                token,
                json={"body": comment},
            )
            if posted.status_code >= 400:
                raise pr_error(posted, token)
        response = await _send(
            client,
            "PATCH",
            f"{_repo_api(url, repo)}/pulls/{pr_id}",
            token,
            json={"state": "closed"},
        )
        if response.status_code >= 400:
            raise pr_error(response, token)
        return read_body(response, _pull_request)

    async def merge_pull_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        token: str,
        repo: str,
        pr_id: str,
        message: str | None = None,
    ) -> PullRequest:
        body: dict[str, str] = {"merge_method": "merge"}
        if message:
            body["commit_title"] = message
        response = await _send(
            client, "PUT", f"{_repo_api(url, repo)}/pulls/{pr_id}/merge", token, json=body
        )
        if response.status_code >= 400:
            raise pr_error(response, token, refused="forge_merge_refused")
        return await self.get_pull_request(client, url, token, repo, pr_id)

    async def delete_branch(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, branch: str
    ) -> None:
        response = await _send(
            client,
            "DELETE",
            f"{_repo_api(url, repo)}/git/refs/heads/{quote(branch, safe='/')}",
            token,
        )
        if response.status_code >= 400:
            # GitHub répond 422 « Reference does not exist » pour une branche absente.
            raise pr_error(
                response,
                token,
                refused="forge_branch_not_found",
                refused_statuses=(422,),
                not_found="forge_branch_not_found",
            )

    # --- Surveillance des branches distantes (ticket ccb505f1) ------------------------

    def watch_secret_category(self) -> str | None:
        return None  # le jeton de la connexion GitHub, avec le droit de lecture du dépôt

    async def branch_head(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, branch: str
    ) -> BranchHead:
        # Les derniers commits de la branche, tête en premier : la tête et le retard
        # d'une copie en un seul appel (vérification périodique, pas de webhook).
        response = await _send(
            client,
            "GET",
            f"{_repo_api(url, repo)}/commits",
            token,
            params={"sha": branch, "per_page": _WATCH_WINDOW},
        )
        status = response.status_code
        if status == 401:
            raise ForgeError("connection_token_invalid")
        if status == 403:
            raise ForgeError("forge_permission_denied")
        if status in (404, 409, 422):
            # Branche absente (422 « No commit found », 409 dépôt vide) ou dépôt
            # invisible pour ce jeton (404) : le dépôt lui-même départage.
            raise await self._missing(client, url, token, repo)
        if status >= 300:
            raise ForgeError("connection_url_unreachable")
        try:
            commits = response.json()
        except ValueError:
            raise ForgeError("connection_url_unreachable") from None
        shas = tuple(
            str(c["sha"])
            for c in (commits if isinstance(commits, list) else [])
            if isinstance(c, dict) and isinstance(c.get("sha"), str)
        )
        if not shas:
            raise ForgeError("forge_branch_not_found")
        return BranchHead(sha=shas[0], recent=shas)

    async def _missing(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> ForgeError:
        response = await _send(client, "GET", _repo_api(url, repo), token)
        if response.status_code == 404:
            # GitHub cache un dépôt privé sans droit de lecture derrière un 404.
            return ForgeError("forge_repo_not_found")
        if response.status_code == 401:
            return ForgeError("connection_token_invalid")
        if response.status_code < 300:
            return ForgeError("forge_branch_not_found")
        return ForgeError("connection_url_unreachable")
