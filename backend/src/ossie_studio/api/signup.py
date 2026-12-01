"""Routes publiques de l'inscription et du mot de passe oublié (epic « Inscription »,
tickets e932a493 et cdd479c6). Sans session : ce sont les écrans d'avant la connexion.
Aucune réponse ne dit si une adresse a un compte."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.audit.service import CREATED, UPDATED, audited
from ossie_studio.auth.forms import parse_credentials, parse_email, parse_password
from ossie_studio.auth.service import db_get_user_by_id
from ossie_studio.auth.sessions import open_session
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.signup import service
from ossie_studio.signup.service import Context, SignupError

router = APIRouter(prefix="/api/auth")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
HttpDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]
MAX_NAME = 120


class SignupBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(default="", max_length=320)
    display_name: str = Field(default="", max_length=MAX_NAME)
    password: str = Field(default="", max_length=200)
    language: str = "fr"


class TokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(default="", max_length=200)


class ForgotBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(default="", max_length=320)


class ResetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(default="", max_length=200)
    password: str = Field(default="", max_length=200)


def _ip(request: Request) -> str:
    """L'adresse du visiteur : la première de X-Forwarded-For (posée par le proxy du
    frontend), sinon celle de la connexion. Sert seulement à limiter les demandes."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "")


def _ctx(request: Request, conn: Any, crypto: CryptoService, http: Any) -> Context:
    settings = request.app.state.settings
    return Context(conn, crypto, http, getattr(settings, "public_base_url", ""), _ip(request))


def _error(exc: SignupError) -> ApiError:
    return ApiError(f"signup_{exc.code}", status_code=exc.status)


@router.post("/signup")
async def signup(
    request: Request, conn: ConnDep, crypto: CryptoDep, http: HttpDep, body: SignupBody
) -> dict[str, bool]:
    form = parse_credentials(body.email, body.password)
    errors = list(form.errors)
    if not body.display_name.strip():
        errors.append("display_name_required")
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    try:
        await service.request_signup(
            _ctx(request, conn, crypto, http),
            form.email,
            body.display_name.strip(),
            form.password,
            body.language,
        )
    except SignupError as exc:
        raise _error(exc) from None
    return {"ok": True}


@router.post("/signup/confirm")
async def confirm(request: Request, conn: ConnDep, body: TokenBody) -> dict[str, Any]:
    """Le lien de confirmation : crée le compte et ouvre sa session."""
    try:
        user_id = await service.confirm_signup(conn, body.token)
    except SignupError as exc:
        raise _error(exc) from None
    user = await db_get_user_by_id(conn, user_id)
    assert user is not None
    async with audited(conn, user, CREATED, "user", user.id, user.email, {"via": "inscription"}):
        pass
    open_session(request, user.id)
    return {"ok": True, "email": user.email}


@router.post("/password/forgot")
async def forgot(
    request: Request, conn: ConnDep, crypto: CryptoDep, http: HttpDep, body: ForgotBody
) -> dict[str, bool]:
    """Toujours la même réponse, que l'adresse ait un compte ou non."""
    email, errors = parse_email(body.email)
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    try:
        user_id = await service.request_reset(_ctx(request, conn, crypto, http), email)
    except SignupError as exc:
        raise _error(exc) from None
    if user_id is not None:
        user = await db_get_user_by_id(conn, user_id)
        detail = {"change": "reset_requested"}
        async with audited(conn, user, UPDATED, "user", user_id, email, detail):
            pass
    return {"ok": True}


@router.post("/password/check")
async def check(conn: ConnDep, body: TokenBody) -> dict[str, bool]:
    """Le lien de réinitialisation est-il encore valable ? (la page le dit d'emblée)"""
    return {"valid": await service.check_reset_token(conn, body.token)}


@router.post("/password/reset")
async def reset(conn: ConnDep, body: ResetBody) -> dict[str, bool]:
    errors = parse_password(body.password)
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    try:
        user_id = await service.reset_password(conn, body.token, body.password)
    except SignupError as exc:
        raise _error(exc) from None
    user = await db_get_user_by_id(conn, user_id)
    assert user is not None
    async with audited(
        conn, user, UPDATED, "user", user.id, user.email, {"change": "password_reset"}
    ):
        pass
    return {"ok": True}
