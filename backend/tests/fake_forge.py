from __future__ import annotations

import os
import subprocess
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

GOOD_TOKEN = "ghp_jeton-valide-discriminant"
GITHUB_LOGIN = "octocat"
# Jeton valide d'un autre compte, sans droit d'écriture sur les dépôts.
READONLY_TOKEN = "ghp_jeton-lecture-seule"
READONLY_LOGIN = "lecteur"


def _authorized(request: Request) -> bool:
    return request.headers.get("Authorization") == f"Bearer {GOOD_TOKEN}"


def _login(request: Request) -> str | None:
    header = request.headers.get("Authorization")
    if header == f"Bearer {GOOD_TOKEN}":
        return GITHUB_LOGIN
    if header == f"Bearer {READONLY_TOKEN}":
        return READONLY_LOGIN
    return None


async def _user(request: Request) -> Response:
    login = _login(request)
    if login is None:
        return JSONResponse({"message": "Bad credentials"}, status_code=401)
    return JSONResponse({"login": login})


async def _repo(request: Request) -> Response:
    login = _login(request)
    if login is None:
        return JSONResponse({"message": "Bad credentials"}, status_code=401)
    full_name = f"{request.path_params['owner']}/{request.path_params['repo']}"
    return JSONResponse(
        {"full_name": full_name, "permissions": {"pull": True, "push": login == GITHUB_LOGIN}}
    )


async def _repos(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"message": "Bad credentials"}, status_code=401)
    page = int(request.query_params.get("page", "1"))
    items = (
        [{"full_name": f"{GITHUB_LOGIN}/r{i}", "html_url": f"https://x/{i}"} for i in range(100)]
        if page == 1
        else [{"full_name": f"{GITHUB_LOGIN}/last", "html_url": "https://x/last"}]
    )
    return JSONResponse(items)


async def _branches(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"message": "Bad credentials"}, status_code=401)
    return JSONResponse([{"name": "main"}, {"name": "develop"}])


# --- Pull requests (ticket ee6b9813) ----------------------------------------------------
# Le dépôt d'un espace de test est un dépôt nu local (`file://…`) : le faux GitHub ouvre
# et fusionne les PR dedans, avec de vraies commandes git. Une base listée dans
# PROTECTED_BASES refuse la fusion, comme une protection de branche.
PROTECTED_BASES: set[str] = set()
MERGER = ("Forge Bot", "forge@exemple.org")
# Pannes passagères (ticket c0e5d9c0) : chaque statut listé est rendu une fois, à la place
# de la réponse normale, puis la forge répond de nouveau. MERGE_FAILURES : la demande de
# fusion, avant toute fusion ; READ_FAILURES : la lecture d'une PR.
MERGE_FAILURES: list[int] = []
READ_FAILURES: list[int] = []


def _bare(repo: str) -> str:
    return "/" + repo.split("file://", 1)[1].lstrip("/") + ".git"


def _git(
    bare: str, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "--git-dir", bare, *args],
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
        check=False,
    )


def _sha(bare: str, ref: str) -> str | None:
    found = _git(bare, "rev-parse", "--verify", "-q", f"refs/heads/{ref}")
    return found.stdout.strip() or None


def _pr_json(pr: dict[str, Any]) -> dict[str, Any]:
    return {
        "number": pr["number"],
        "html_url": f"https://github.com/fake/pull/{pr['number']}",
        "state": pr["state"],
        "merged": pr["merged"],
        "merged_at": "2026-11-29T12:00:00Z" if pr["merged"] else None,
        # Une PR marquée `fork` vient d'un autre dépôt (le même nom de branche y est possible).
        "head": {"ref": pr["head"], "repo": {"id": 2 if pr.get("fork") else 1}},
        "base": {"ref": pr["base"], "repo": {"id": 1}},
        "user": {"login": GITHUB_LOGIN},
        "title": pr["title"],
        "body": pr["body"],
    }


def _pulls(request: Request) -> dict[str, list[dict[str, Any]]]:
    store: dict[str, list[dict[str, Any]]] = request.app.state.pulls
    return store


async def _create_pull(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"message": "Bad credentials"}, status_code=401)
    bare = _bare(request.path_params["repo"])
    body = await request.json()
    if _sha(bare, body["head"]) is None or _sha(bare, body["base"]) is None:
        return JSONResponse({"message": "Validation Failed"}, status_code=422)
    pulls = _pulls(request).setdefault(bare, [])
    mine = [p for p in pulls if not p.get("fork")]
    if any(p["head"] == body["head"] and p["state"] == "open" for p in mine):
        return JSONResponse({"message": "A pull request already exists"}, status_code=422)
    pr = {
        "number": len(pulls) + 1,
        "head": body["head"],
        "base": body["base"],
        "title": body["title"],
        "body": body.get("body", ""),
        "state": "open",
        "merged": False,
    }
    pulls.append(pr)
    return JSONResponse(_pr_json(pr), status_code=201)


def _find(request: Request) -> dict[str, Any] | None:
    bare = _bare(request.path_params["repo"])
    number = int(request.path_params["number"])
    return next((p for p in _pulls(request).get(bare, []) if p["number"] == number), None)


async def _list_pulls(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"message": "Bad credentials"}, status_code=401)
    bare = _bare(request.path_params["repo"])
    base = request.query_params.get("base")
    items = [
        _pr_json(p)
        for p in _pulls(request).get(bare, [])
        if p["state"] == "open" and (base is None or p["base"] == base)
    ]
    return JSONResponse(items)


async def _pull(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"message": "Bad credentials"}, status_code=401)
    pr = _find(request)
    if pr is None:
        return JSONResponse({"message": "Not Found"}, status_code=404)
    if request.method == "GET" and READ_FAILURES:
        return JSONResponse({"message": "Unavailable"}, status_code=READ_FAILURES.pop(0))
    if request.method == "PATCH":
        body = await request.json()
        if body.get("state") == "closed":
            pr["state"] = "closed"
    return JSONResponse(_pr_json(pr))


async def _merge_pull(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"message": "Bad credentials"}, status_code=401)
    pr = _find(request)
    if pr is None:
        return JSONResponse({"message": "Not Found"}, status_code=404)
    if MERGE_FAILURES:
        return JSONResponse({"message": "Unavailable"}, status_code=MERGE_FAILURES.pop(0))
    if pr["state"] != "open":
        # Comme GitHub : une PR fermée (ou déjà fusionnée) ne se fusionne pas (ticket 536f2f3e).
        return JSONResponse({"message": "Pull Request is not mergeable"}, status_code=405)
    if pr["base"] in PROTECTED_BASES:
        message = "At least 1 approving review is required by reviewers with write access."
        return JSONResponse({"message": message}, status_code=405)
    bare = _bare(request.path_params["repo"])
    base, head = _sha(bare, pr["base"]), _sha(bare, pr["head"])
    assert base and head
    tree = _git(bare, "merge-tree", "--write-tree", base, head)
    if tree.returncode != 0:
        return JSONResponse({"message": "Pull Request is not mergeable"}, status_code=405)
    name, email = MERGER
    author = {
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
    }
    message = f"Merge pull request #{pr['number']} from {pr['head']}"
    commit = _git(
        bare,
        "commit-tree",
        tree.stdout.split()[0],
        "-p",
        base,
        "-p",
        head,
        "-m",
        message,
        env=author,
    ).stdout.strip()
    _git(bare, "update-ref", f"refs/heads/{pr['base']}", commit, base)
    pr["state"], pr["merged"] = "closed", True
    return JSONResponse({"merged": True, "sha": commit})


async def _comment(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"message": "Bad credentials"}, status_code=401)
    return JSONResponse({"id": 1}, status_code=201)


async def _delete_ref(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"message": "Bad credentials"}, status_code=401)
    bare = _bare(request.path_params["repo"])
    branch = request.path_params["branch"]
    if _sha(bare, branch) is None:
        return JSONResponse({"message": "Reference does not exist"}, status_code=422)
    _git(bare, "update-ref", "-d", f"refs/heads/{branch}")
    return Response(status_code=204)


def fake_github_app() -> Starlette:
    """Faux GitHub pour les tests de l'API des connexions et des sources."""
    app = Starlette(
        routes=[
            Route("/user", _user),
            Route("/user/repos", _repos),
            Route("/repos/{repo:path}/pulls/{number:int}/merge", _merge_pull, methods=["PUT"]),
            Route("/repos/{repo:path}/pulls/{number:int}", _pull, methods=["GET", "PATCH"]),
            Route("/repos/{repo:path}/pulls", _create_pull, methods=["POST"]),
            Route("/repos/{repo:path}/pulls", _list_pulls, methods=["GET"]),
            Route("/repos/{repo:path}/issues/{number:int}/comments", _comment, methods=["POST"]),
            Route(
                "/repos/{repo:path}/git/refs/heads/{branch:path}", _delete_ref, methods=["DELETE"]
            ),
            Route("/repos/{owner}/{repo}/branches", _branches),
            Route("/repos/{owner}/{repo}", _repo),
        ]
    )
    app.state.pulls = {}
    return app
