from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml import DefusedXmlException  # type: ignore[import-untyped]
from defusedxml import ElementTree as SafeET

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
from ossie_studio.forges.repository_name import (
    checked_repository,
    repository_name_valid,
    repository_path,
)
from ossie_studio.logging import protect_http_logs

_PER_PAGE = 100

# Surveillance des branches (ticket ccb505f1) : le flux Atom des commits d'une branche,
# lu avec le jeton de flux (feed token) de l'utilisateur GitLab. GitLab ne l'accepte que
# dans l'adresse : les journaux des clients HTTP le masquent.
FEED_SECRET_CATEGORY = "gitlab_feed"  # noqa: S105 — nom d'une catégorie, pas un secret
_ATOM = "{http://www.w3.org/2005/Atom}"
_COMMIT_SHA = re.compile(r"/commit/([0-9a-f]{40,64})\b")
protect_http_logs()


def _api(url: str) -> str:
    return f"{url.rstrip('/')}/api/v4"


def _headers(token: str) -> dict[str, str]:
    # GitLab accepte le PAT dans l'en-tête PRIVATE-TOKEN.
    return {"PRIVATE-TOKEN": token}


# Niveau d'accès GitLab à partir duquel on peut pousser (Developer).
_DEVELOPER_ACCESS = 30


_STATES = {"opened": PR_OPEN, "merged": PR_MERGED, "closed": PR_CLOSED, "locked": PR_CLOSED}


def _merge_request(body: Any) -> PullRequest:
    """Une merge request lue dans un corps de réponse ; un corps d'une autre forme lève
    l'une des exceptions de `MALFORMED_BODY` (voir `read_body`)."""
    data = json_object(body)
    return PullRequest(
        id=str(data["iid"]),
        number=int(data["iid"]),
        url=str(data.get("web_url") or ""),
        state=_STATES.get(str(data.get("state")), PR_CLOSED),
        source=str(data.get("source_branch") or ""),
        target=str(data.get("target_branch") or ""),
        author=str((data.get("author") or {}).get("username") or ""),
        title=str(data.get("title") or ""),
        from_fork=data.get("source_project_id") != data.get("target_project_id"),
    )


async def _send(
    client: httpx.AsyncClient, method: str, url: str, token: str, **kwargs: Any
) -> httpx.Response:
    try:
        return await client.request(method, url, headers=_headers(token), **kwargs)
    except httpx.HTTPError as exc:
        raise ForgeError("connection_url_unreachable") from exc


def _project(repo: str) -> str:
    """L'identifiant du projet de l'espace dans l'API (pull requests, droit d'écriture) :
    son chemin, tiré de l'adresse du dépôt réglée par un administrateur, encodé en entier."""
    return quote(repo, safe="")


def _cited_project(repo: str) -> str:
    """Un projet cité par une source Git (branches du formulaire, branche suivie) : son
    chemin contrôlé (ticket ad34d808), puis encodé en entier."""
    return quote(checked_repository(repo), safe="")


def _mrs(url: str, repo: str) -> str:
    return f"{_api(url)}/projects/{_project(repo)}/merge_requests"


class GitLabStrategy:
    async def verify(self, client: httpx.AsyncClient, url: str, token: str) -> ForgeIdentity:
        try:
            response = await client.get(f"{_api(url)}/user", headers=_headers(token))
        except httpx.HTTPError as exc:
            raise ForgeError("connection_url_unreachable") from exc
        if response.status_code == 403:
            # Jeton reconnu mais portée insuffisante (GitLab : « insufficient_scope ») :
            # à distinguer d'un jeton expiré, sinon on cherche au mauvais endroit.
            raise ForgeError("connection_token_scope_insufficient")
        status = response.status_code
        # 203 ou redirection : renvoi vers une page de connexion (ticket cfc6baf5).
        if status in (401, 203) or 300 <= status < 400:
            raise ForgeError("connection_token_invalid")
        if status >= 400:
            raise ForgeError("connection_url_unreachable")
        return ForgeIdentity(username=identity_field(response, "username"))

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
                f"{_api(url)}/projects",
                token,
                params={"membership": "true", "per_page": _PER_PAGE, "page": page},
            )
            # Un 404 sur la liste des projets de la personne : l'adresse n'est pas une API GitLab.
            check_listing(response, not_found="connection_url_unreachable")
            batch = listing_body(response)
            try:
                repos.extend(
                    ForgeRepo(full_name=str(p["path_with_namespace"]), url=str(p["web_url"]))
                    for p in batch
                )
            except MALFORMED_BODY as exc:
                raise ForgeError("connection_url_unreachable") from exc
            if len(batch) < _PER_PAGE:
                return repos
            page += 1

    async def list_branches(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> list[str]:
        encoded = _cited_project(repo)
        names: list[str] = []
        page = 1
        while True:
            # Ticket 35a8631e : même lecture que la liste des projets.
            response = await _send(
                client,
                "GET",
                f"{_api(url)}/projects/{encoded}/repository/branches",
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
        # `search=^préfixe` : les branches qui commencent par le préfixe, avec leur
        # dernier commit (date, auteur) dans la même réponse.
        tips: list[BranchTip] = []
        page = 1
        while True:
            response = await _send(
                client,
                "GET",
                f"{_api(url)}/projects/{_project(repo)}/repository/branches",
                token,
                params={"search": f"^{prefix}", "per_page": _PER_PAGE, "page": page},
            )
            check_listing(response)
            batch = listing_body(response)
            try:
                for branch in batch:
                    name = str(branch["name"])
                    commit = branch.get("commit") or {}
                    if name.startswith(prefix):
                        tips.append(
                            BranchTip(
                                name,
                                str(commit.get("id") or ""),
                                commit.get("committed_date") or commit.get("authored_date"),
                                commit.get("author_name"),
                            )
                        )
            except MALFORMED_BODY as exc:
                raise ForgeError("connection_url_unreachable") from exc
            if len(batch) < _PER_PAGE or len(tips) >= MAX_BRANCH_TIPS:
                return sorted(tips, key=lambda t: t.name)[:MAX_BRANCH_TIPS]
            page += 1

    async def default_branch(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> str | None:
        # Simple confort d'affichage (présélection) : toute erreur → None.
        if not repository_name_valid(repo):
            return None  # nom refusé : aucun appel (ticket ad34d808)
        try:
            response = await client.get(
                f"{_api(url)}/projects/{_cited_project(repo)}", headers=_headers(token)
            )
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
            response = await client.get(
                f"{_api(url)}/projects/{_project(repo)}", headers=_headers(token)
            )
        except httpx.HTTPError as exc:
            raise ForgeError("connection_url_unreachable") from exc
        if response.status_code == 404:
            return WriteCheck(login=identity.username, can_write=False)
        if response.status_code >= 400:
            raise ForgeError("connection_url_unreachable")
        try:
            permissions = response.json().get("permissions") or {}
            levels = [
                int((permissions.get(key) or {}).get("access_level") or 0)
                for key in ("project_access", "group_access")
            ]
        except MALFORMED_BODY as exc:
            # Ticket cfc6baf5 : une réponse qui n'est pas celle d'un projet (page HTML)
            # est un refus nommé, pas une erreur 500.
            raise ForgeError("connection_url_unreachable") from exc
        return WriteCheck(login=identity.username, can_write=max(levels) >= _DEVELOPER_ACCESS)

    def git_username(self) -> str:
        return "oauth2"

    def git_clone_url(self, base_url: str, repo: str) -> str:
        return f"{base_url.rstrip('/')}/{repository_path(repo)}.git"

    def repo_name(self, base_url: str, repo_url: str) -> str:
        return repo_path(base_url, repo_url)

    def form_spec(self) -> ForgeFormSpec:
        return ForgeFormSpec(forge="gitlab", default_url="https://gitlab.com", url_required=False)

    # --- Merge requests (enabler 9200614c) --------------------------------------------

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
            _mrs(url, repo),
            token,
            json={
                "source_branch": source,
                "target_branch": target,
                "title": title,
                "description": description,
            },
        )
        if response.status_code >= 400:
            raise pr_error(response, token, not_found="forge_branch_not_found")
        return read_body(response, _merge_request)

    async def get_pull_request(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, pr_id: str
    ) -> PullRequest:
        response = await _send(client, "GET", f"{_mrs(url, repo)}/{pr_id}", token)
        if response.status_code >= 400:
            raise pr_error(response, token)
        return read_body(response, _merge_request)

    async def list_pull_requests(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, *, target: str
    ) -> list[PullRequest]:
        found: list[PullRequest] = []
        page = 1
        while True:
            response = await _send(
                client,
                "GET",
                _mrs(url, repo),
                token,
                params={
                    "state": "opened",
                    "target_branch": target,
                    "order_by": "created_at",
                    "sort": "asc",
                    "per_page": _PER_PAGE,
                    "page": page,
                },
            )
            if response.status_code >= 400:
                raise pr_error(response, token)
            batch = read_items(response, _merge_request)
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
            posted = await _send(
                client, "POST", f"{_mrs(url, repo)}/{pr_id}/notes", token, json={"body": comment}
            )
            if posted.status_code >= 400:
                raise pr_error(posted, token)
        response = await _send(
            client, "PUT", f"{_mrs(url, repo)}/{pr_id}", token, json={"state_event": "close"}
        )
        if response.status_code >= 400:
            raise pr_error(response, token)
        return read_body(response, _merge_request)

    async def merge_pull_request(
        self,
        client: httpx.AsyncClient,
        url: str,
        token: str,
        repo: str,
        pr_id: str,
        message: str | None = None,
    ) -> PullRequest:
        body = {"merge_commit_message": message} if message else {}
        response = await _send(client, "PUT", f"{_mrs(url, repo)}/{pr_id}/merge", token, json=body)
        if response.status_code >= 400:
            raise pr_error(response, token, refused="forge_merge_refused")
        return read_body(response, _merge_request)

    async def delete_branch(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, branch: str
    ) -> None:
        response = await _send(
            client,
            "DELETE",
            f"{_api(url)}/projects/{_project(repo)}/repository/branches/{quote(branch, safe='')}",
            token,
        )
        if response.status_code >= 400:
            raise pr_error(response, token, not_found="forge_branch_not_found")

    # --- Surveillance des branches distantes (ticket ccb505f1) ------------------------

    def watch_secret_category(self) -> str | None:
        return FEED_SECRET_CATEGORY

    async def branch_head(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, branch: str
    ) -> BranchHead:
        # Flux Atom des commits de la branche, le plus récent en premier : la tête et
        # le retard d'une copie (dans la limite des entrées du flux) en un seul appel.
        feed = f"{url.rstrip('/')}/{repo}/-/commits/{quote(branch, safe='/')}"
        response = await _feed(client, feed, token, {"format": "atom"})
        if response.status_code == 404:
            # Branche absente, ou projet absent ou invisible avec ce jeton : le flux
            # d'activité du projet départage.
            raise await _missing(client, url, repo, token)
        shas = _feed_commits(response)
        if not shas:
            raise ForgeError("forge_branch_not_found")
        return BranchHead(sha=shas[0], recent=shas)


async def _feed(
    client: httpx.AsyncClient, url: str, token: str, params: dict[str, str]
) -> httpx.Response:
    try:
        response = await client.get(url, params={**params, "feed_token": token})
    except httpx.HTTPError as exc:
        raise ForgeError("connection_url_unreachable") from exc
    status = response.status_code
    # Jeton refusé : 401, ou renvoi vers la page de connexion (3xx).
    if status == 401 or 300 <= status < 400:
        raise ForgeError("connection_token_invalid")
    if status == 403:
        raise ForgeError("forge_permission_denied")
    if status != 404 and status >= 400:
        raise ForgeError("connection_url_unreachable")
    return response


async def _missing(client: httpx.AsyncClient, url: str, repo: str, token: str) -> ForgeError:
    response = await _feed(client, f"{url.rstrip('/')}/{repo}.atom", token, {})
    if response.status_code == 404:
        return ForgeError("forge_repo_not_found")
    return ForgeError("forge_branch_not_found")


def _feed_commits(response: httpx.Response) -> tuple[str, ...]:
    """Les commits d'un flux Atom GitLab, dans l'ordre du flux. Une page qui n'est pas
    un flux (page de connexion servie en 200) : le jeton n'a pas été accepté."""
    try:
        root = SafeET.fromstring(response.content)
    except (ParseError, DefusedXmlException):
        raise ForgeError("connection_token_invalid") from None
    if root.tag != f"{_ATOM}feed":
        raise ForgeError("connection_token_invalid")
    shas: list[str] = []
    for entry in root.iter(f"{_ATOM}entry"):
        texts = [entry.findtext(f"{_ATOM}id") or ""]
        texts += [link.get("href", "") for link in entry.iter(f"{_ATOM}link")]
        for text in texts:
            match = _COMMIT_SHA.search(text)
            if match:
                shas.append(match.group(1))
                break
    return tuple(shas)
