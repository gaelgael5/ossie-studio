"""Un faux Listmonk pour les tests de l'epic « Inscription » : il répond aux appels que
fait Ossie (listes, modèles, envoi transactionnel), vérifie l'authentification et garde
les mails « envoyés » pour que le test lise le lien qu'ils portent."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi import FastAPI
from httpx import AsyncClient

from tests.conftest import ADMIN_EMAIL

TOKEN = "ossie-api:jeton-listmonk"
URL = "http://listmonk.test"


@dataclass
class FakeListmonk:
    templates: dict[int, dict[str, Any]] = field(default_factory=dict)
    sent: list[dict[str, Any]] = field(default_factory=list)
    down: bool = False
    next_id: int = 10

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("injoignable", request=request)
        if request.headers.get("Authorization") != f"token {TOKEN}":
            return httpx.Response(403, json={"message": "invalid API credentials"})
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        if path == "/api/lists":
            return httpx.Response(200, json={"data": {"results": []}})
        if path == "/api/templates" and request.method == "GET":
            data = [
                {"id": i, "name": t["name"], "type": t["type"]} for i, t in self.templates.items()
            ]
            return httpx.Response(200, json={"data": data})
        if path == "/api/templates" and request.method == "POST":
            self.next_id += 1
            self.templates[self.next_id] = body
            return httpx.Response(200, json={"data": {"id": self.next_id, **body}})
        if path.startswith("/api/templates/") and request.method == "PUT":
            tid = int(path.rsplit("/", 1)[1])
            if tid not in self.templates:
                return httpx.Response(404, json={"message": "template not found"})
            self.templates[tid] = body
            return httpx.Response(200, json={"data": {"id": tid, **body}})
        if path == "/api/tx":
            template = self.templates.get(int(body.get("template_id", 0)))
            if template is None:
                return httpx.Response(400, json={"message": "unknown template"})
            self.sent.append({**body, "template": template["name"]})
            return httpx.Response(200, json={"data": True})
        return httpx.Response(404, json={"message": "not found"})

    def wire(self, app: FastAPI) -> None:
        transport = httpx.MockTransport(self.handler)
        app.state.http_client_factory = lambda: AsyncClient(transport=transport)

    def last_to(self, email: str) -> dict[str, Any]:
        found = [m for m in self.sent if email in m.get("subscriber_emails", [])]
        assert found, f"aucun mail envoyé à {email}"
        return found[-1]


async def configure(client: AsyncClient, fake: FakeListmonk, app: FastAPI) -> None:
    """Secret Listmonk, serveur activé, modèles synchronisés : prêt à envoyer."""
    fake.wire(app)
    user, token = TOKEN.split(":", 1)
    created = await client.post(
        "/api/secrets",
        json={
            "slug": "listmonk",
            "label": "Listmonk",
            "category": "listmonk",
            "username": user,
            "value": token,
        },
    )
    assert created.status_code == 201, created.text
    saved = await client.put(
        "/api/mail/server",
        json={
            "enabled": True,
            "url": URL,
            "secret_slug": "listmonk",
            "from_email": "no-reply@ossie.test",
            "from_name": "Ossie Studio",
        },
    )
    assert saved.status_code == 200, saved.text
    synced = await client.post("/api/mail/templates/sync")
    assert synced.status_code == 200, synced.text


__all__ = ["ADMIN_EMAIL", "URL", "FakeListmonk", "configure"]
