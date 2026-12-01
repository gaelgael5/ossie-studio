"""En-tête de cache des composants d'édition servis par l'application (bug 926b3dc1).

`urban-archimate`, `urban-bpmn`, `urban-dmn` et `urban-json-editor` sont servis à une
adresse fixe (`/api/archimate/urban-archimate.js`…), sans numéro de version dans le
chemin et sans `Cache-Control`. Le navigateur appliquait alors une fraîcheur heuristique
(environ 10 % de l'âge du fichier) et resservait l'ancienne version pendant des heures
après une montée de paquet : Gael voyait encore urban-archimate 0.1.3 après le
déploiement de la 0.2.0. `no-cache` fait revalider à chaque chargement par l'`etag`
déjà fourni (304 si rien n'a changé) : le coût reste un aller-retour, jamais le fichier.

Middleware ASGI pur (et non `BaseHTTPMiddleware`) : il ne touche qu'aux en-têtes de
réponse des préfixes donnés.
"""

from __future__ import annotations

from collections.abc import Iterable

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class NoCacheAssets:
    def __init__(self, app: ASGIApp, prefixes: Iterable[str]) -> None:
        self.app = app
        self.prefixes = tuple(p.rstrip("/") + "/" for p in prefixes)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not str(scope.get("path", "")).startswith(self.prefixes):
            await self.app(scope, receive, send)
            return

        async def with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"
                ]
                headers.append((b"cache-control", b"no-cache"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, with_header)
