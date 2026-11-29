from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from ossie_studio.forges.base import (
    PR_CLOSED,
    PR_MERGED,
    PR_OPEN,
    ForgeError,
    ForgeFormSpec,
    ForgeIdentity,
    ForgeRepo,
    PullRequest,
    WriteCheck,
    pr_error,
)

_PER_PAGE = 100


def _api(url: str) -> str:
    return f"{url.rstrip('/')}/api/v4"


def _headers(token: str) -> dict[str, str]:
    # GitLab accepte le PAT dans l'en-tête PRIVATE-TOKEN.
    return {"PRIVATE-TOKEN": token}


# Niveau d'accès GitLab à partir duquel on peut pousser (Developer).
_DEVELOPER_ACCESS = 30


_STATES = {"opened": PR_OPEN, "merged": PR_MERGED, "closed": PR_CLOSED, "locked": PR_CLOSED}


def _merge_request(data: dict[str, Any]) -> PullRequest:
    return PullRequest(
        id=str(data["iid"]),
        number=int(data["iid"]),
        url=str(data.get("web_url") or ""),
        state=_STATES.get(str(data.get("state")), PR_CLOSED),
        source=str(data.get("source_branch") or ""),
        target=str(data.get("target_branch") or ""),
        author=str((data.get("author") or {}).get("username") or ""),
        title=str(data.get("title") or ""),
    )


async def _send(
    client: httpx.AsyncClient, method: str, url: str, token: str, **kwargs: Any
) -> httpx.Response:
    try:
        return await client.request(method, url, headers=_headers(token), **kwargs)
    except httpx.HTTPError as exc:
        raise ForgeError("connection_url_unreachable") from exc


def _mrs(url: str, repo: str) -> str:
    return f"{_api(url)}/projects/{quote(repo, safe='')}/merge_requests"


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
        if response.status_code == 401:
            raise ForgeError("connection_token_invalid")
        if response.status_code >= 400:
            raise ForgeError("connection_url_unreachable")
        return ForgeIdentity(username=str(response.json()["username"]))

    async def list_repositories(
        self, client: httpx.AsyncClient, url: str, token: str
    ) -> list[ForgeRepo]:
        repos: list[ForgeRepo] = []
        page = 1
        while True:
            response = await client.get(
                f"{_api(url)}/projects",
                headers=_headers(token),
                params={"membership": "true", "per_page": _PER_PAGE, "page": page},
            )
            if response.status_code >= 400:
                raise ForgeError("connection_token_invalid")
            batch = response.json()
            repos.extend(
                ForgeRepo(full_name=p["path_with_namespace"], url=p["web_url"]) for p in batch
            )
            if len(batch) < _PER_PAGE:
                return repos
            page += 1

    async def list_branches(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> list[str]:
        encoded = quote(repo, safe="")
        names: list[str] = []
        page = 1
        while True:
            response = await client.get(
                f"{_api(url)}/projects/{encoded}/repository/branches",
                headers=_headers(token),
                params={"per_page": _PER_PAGE, "page": page},
            )
            if response.status_code >= 400:
                raise ForgeError("connection_token_invalid")
            batch = response.json()
            names.extend(str(b["name"]) for b in batch)
            if len(batch) < _PER_PAGE:
                return names
            page += 1

    async def default_branch(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str
    ) -> str | None:
        # Simple confort d'affichage (présélection) : toute erreur → None.
        try:
            response = await client.get(
                f"{_api(url)}/projects/{quote(repo, safe='')}", headers=_headers(token)
            )
        except httpx.HTTPError:
            return None
        if response.status_code >= 400:
            return None
        value = response.json().get("default_branch")
        return str(value).removeprefix("refs/heads/") if value else None

    async def verify_write(
        self, client: httpx.AsyncClient, url: str, repo: str, token: str
    ) -> WriteCheck:
        identity = await self.verify(client, url, token)
        try:
            response = await client.get(
                f"{_api(url)}/projects/{quote(repo, safe='')}", headers=_headers(token)
            )
        except httpx.HTTPError as exc:
            raise ForgeError("connection_url_unreachable") from exc
        if response.status_code == 404:
            return WriteCheck(login=identity.username, can_write=False)
        if response.status_code >= 400:
            raise ForgeError("connection_url_unreachable")
        permissions = response.json().get("permissions") or {}
        levels = [
            (permissions.get(key) or {}).get("access_level") or 0
            for key in ("project_access", "group_access")
        ]
        return WriteCheck(login=identity.username, can_write=max(levels) >= _DEVELOPER_ACCESS)

    def git_username(self) -> str:
        return "oauth2"

    def git_clone_url(self, base_url: str, repo: str) -> str:
        return f"{base_url.rstrip('/')}/{repo}.git"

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
        return _merge_request(response.json())

    async def get_pull_request(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, pr_id: str
    ) -> PullRequest:
        response = await _send(client, "GET", f"{_mrs(url, repo)}/{pr_id}", token)
        if response.status_code >= 400:
            raise pr_error(response, token)
        return _merge_request(response.json())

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
            batch = response.json()
            found.extend(_merge_request(item) for item in batch)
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
        return _merge_request(response.json())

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
        return _merge_request(response.json())

    async def delete_branch(
        self, client: httpx.AsyncClient, url: str, token: str, repo: str, branch: str
    ) -> None:
        response = await _send(
            client,
            "DELETE",
            f"{_api(url)}/projects/{quote(repo, safe='')}/repository/branches/"
            f"{quote(branch, safe='')}",
            token,
        )
        if response.status_code >= 400:
            raise pr_error(response, token, not_found="forge_branch_not_found")
