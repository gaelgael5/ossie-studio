"""Taille maximale du corps d'une requête, avant toute lecture et toute session (faille H7).

Sans borne, un corps de plusieurs centaines de Mo envoyé sans compte était lu en entier en
mémoire : la garde des nombres non finis (`json_guard.py`) lit tout corps JSON, et un corps
sans `Content-Type` en est un (FastAPI le lit alors comme du JSON). Quelques requêtes
suffisaient à épuiser la mémoire du serveur. nginx pose aussi une limite, mais le serveur
peut être exposé sans lui : la règle est ici, devant toutes les routes et la surface MCP.

La règle, la même pour toutes les routes :

- un corps lu comme du JSON (déclaré `application/json`, `…+json`, ou sans type) ne dépasse
  pas `MAX_JSON_BODY_BYTES` : c'est celui qui est gardé en mémoire d'un bloc ;
- tout autre corps (formulaires d'envoi de fichiers, flux) ne dépasse pas `MAX_BODY_BYTES`,
  la plus grande limite propre d'un envoi légitime (sauvegarde d'un brouillon, 100 Mo) avec
  la marge de l'enveloppe du formulaire ; chaque route garde sa limite plus fine ;
- une taille annoncée (`Content-Length`) trop grande est refusée sans rien lire ; un corps
  sans taille annoncée (`Transfer-Encoding: chunked`) est coupé dès que ce qui est lu
  dépasse la limite. Le refus est un 413 `request_too_large`, qui donne la limite.

Seule exception, `STREAMED_PATHS` : l'archive de restauration de l'instance, qui part sur
le disque au fil de l'eau (jamais en mémoire), après la vérification du droit
d'administration et de la place libre (`api/restore.py`). Sans limite ici, son corps
n'est lu par aucune garde posée devant les routes, quel que soit son type déclaré : la
garde des nombres non finis le rend tel quel à sa route (ticket a824c514).
"""

from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_JSON_BODY_BYTES = 32 * 1024 * 1024
MAX_BODY_BYTES = 101 * 1024 * 1024
STREAMED_PATHS = frozenset({"/api/admin/restore/upload"})
TOO_LARGE = "request_too_large"


def _header(scope: Scope, name: bytes) -> bytes | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return bytes(value)
    return None


def is_json_body(scope: Scope) -> bool:
    """Corps lu comme du JSON par FastAPI : `application/json`, `…+json`, ou aucun type
    déclaré (FastAPI tente alors le JSON)."""
    content_type = _header(scope, b"content-type") or b""
    main = content_type.split(b";", 1)[0].strip().lower()
    return not main or main == b"application/json" or main.endswith(b"+json")


def body_limit(scope: Scope) -> int | None:
    """La taille maximale du corps de cette requête ; `None` : sans limite ici."""
    if scope.get("path", "") in STREAMED_PATHS:
        return None
    return MAX_JSON_BODY_BYTES if is_json_body(scope) else MAX_BODY_BYTES


def _too_large(limit: int) -> JSONResponse:
    return JSONResponse({"error": TOO_LARGE, "error_args": {"max_bytes": limit}}, status_code=413)


class BodySizeLimit:
    """Middleware ASGI : refuse (413) un corps plus grand que sa limite, avant de le lire
    s'il annonce sa taille, sinon dès que la lecture la dépasse. La suite de la pile voit
    alors la fin de la connexion (`http.disconnect`) ; ce qu'elle répond est remplacé par
    le refus."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        limit = body_limit(scope) if scope["type"] == "http" else None
        if limit is None:
            await self.app(scope, receive, send)
            return
        declared = (_header(scope, b"content-length") or b"").strip()
        if declared.isdigit() and int(declared) > limit:
            await _too_large(limit)(scope, receive, send)
            return

        received = 0
        exceeded = False
        started = False

        async def bounded_receive() -> Message:
            nonlocal received, exceeded
            if exceeded:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # Le morceau qui dépasse n'est pas transmis : rien de plus n'est lu.
                    exceeded = True
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            if exceeded and not started:
                return  # la réponse de la suite est remplacée par le refus
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, bounded_receive, guarded_send)
        except Exception:
            # La suite a pu échouer de voir la connexion fermée en pleine lecture.
            if not exceeded or started:
                raise
        if exceeded and not started:
            await _too_large(limit)(scope, bounded_receive, send)
