from __future__ import annotations

import ast
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.errors import ERROR_CODES, ApiError
from ossie_studio.parsers.conventions import load_schema

_FRONTEND_CODES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "errorCodes.json"
_SOURCES = Path(__file__).resolve().parents[1] / "src" / "ossie_studio"


def test_api_error_refuse_un_code_inconnu() -> None:
    with pytest.raises(ValueError, match="inconnu"):
        ApiError("pas_un_code")


def test_draft_path_invalid_toujours_409_quel_que_soit_le_statut_demande() -> None:
    """Décision de Gael du 11/12/2026 (ticket 2850728e) : un refus de chemin du brouillon
    est un conflit avec le contenu de la branche, pas une panne de la forge, en un seul
    point pour toutes les routes qui traduisent une `WorkdirError`."""
    for asked in (400, 502):
        assert ApiError("draft_path_invalid", status_code=asked).status_code == 409
    assert ApiError("git_failed", status_code=502).status_code == 502


def test_codes_backend_et_frontend_ne_divergent_pas() -> None:
    """La liste des codes est partagée : le JSON du front doit refléter le backend."""
    frontend_codes = load_schema(_FRONTEND_CODES.read_text(encoding="utf-8"))
    assert sorted(frontend_codes) == sorted(ERROR_CODES)


def _carto_codes_raised() -> set[str]:
    """Les codes passés à `CartographieError` dans tout le serveur : littéraux, et construits
    par `_load` de `diagram.py` (`f"{kind}_unreadable"`), développés avec chaque `kind` que
    reçoit `_load` (ticket D1)."""
    codes: set[str] = set()
    patterns: set[tuple[str, str]] = set()
    kinds: set[str] = set()
    for file in _SOURCES.rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", None))
            first = node.args[0]
            if name == "_load" and file.name == "diagram.py" and isinstance(first, ast.Constant):
                kinds.add(str(first.value))
            if name != "CartographieError":
                continue
            if isinstance(first, ast.Constant):
                codes.add(str(first.value))
            elif isinstance(first, ast.JoinedStr):
                # `f"{kind}_suffixe"` : un préfixe variable, puis un texte fixe.
                head, *rest = first.values
                fixed = [v.value for v in rest if isinstance(v, ast.Constant)]
                if isinstance(head, ast.FormattedValue) and len(fixed) == len(rest):
                    patterns.add((ast.unparse(head.value), "".join(map(str, fixed))))
    assert ("kind", "_unreadable") in patterns  # le parcours voit bien les codes construits
    codes.update(f"{kind}{suffix}" for name, suffix in patterns if name == "kind" for kind in kinds)
    return codes


# Construits par `_load` mais rangés en problèmes, ou ignorés, par chaque lecteur du graphique
# et des règles de l'API (`diagram.py`, clichés, voisinage) : aucune route ne les fait monter
# jusqu'à `api_error` (recherche du ticket D1). La surface MCP en fait un refus sans passer par
# `ApiError` (`write_errors._carto`). Un nouveau chemin qui les ferait monter jusqu'à
# `api_error` doit d'abord les déclarer.
_CARTO_CODES_NEVER_RAISED_TO_API = {"graphic_unreadable", "graphic_invalid", "rules_unreadable"}


def test_codes_de_la_cartographie_tous_declares() -> None:
    """Ticket fdcd642c (critère 4) : `api_error` de la cartographie fabrique le code d'API
    par préfixe ; un code levé absent de la liste faisait lever `ValueError` (500). Ticket D1 :
    les codes construits à l'exécution (`_load` de `diagram.py`) sont vus aussi. Ceux du
    modèle montent jusqu'à `api_error` (les tags d'un modèle illisible) et sont déclarés ;
    ceux du graphique et des règles sont rangés en problèmes par leurs lecteurs."""
    raised = _carto_codes_raised()
    assert {"object_not_found", "model_unreadable", "graphic_unreadable"} <= raised
    missing = sorted(c for c in raised if f"carto_{c}" not in ERROR_CODES)
    assert missing == sorted(_CARTO_CODES_NEVER_RAISED_TO_API)


async def test_handler_emet_code_et_args_sans_message_redige() -> None:
    app = FastAPI()
    from ossie_studio.errors import api_error_handler

    app.add_exception_handler(ApiError, api_error_handler)

    @app.get("/boom")
    async def boom() -> None:
        raise ApiError("oidc_issuer_unreachable", status_code=400, issuer="https://x")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/boom")
    assert response.status_code == 400
    body = response.json()
    assert body == {"error": "oidc_issuer_unreachable", "error_args": {"issuer": "https://x"}}


# --- Refus de validation de FastAPI (ticket c8d91e9d) -----------------------------------------
# Sans gestionnaire, FastAPI répondait `{"detail": [...]}` : l'écran affichait « Une erreur
# est survenue () » et les agents recevaient un format différent selon l'endroit du refus.


class _Item(BaseModel):
    k: int


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="", max_length=3)
    n: int = 1
    items: list[_Item] = []


def _validation_app() -> FastAPI:
    # Importé ici : avant la correction, son absence ne fait échouer que ces tests.
    from ossie_studio.errors import api_error_handler, request_validation_handler

    app = FastAPI()
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(RequestValidationError, request_validation_handler)

    @app.post("/b/{sid}")
    async def post_b(sid: uuid.UUID, body: _Body, q: int = 0) -> dict[str, str]:
        return {}

    @app.post("/doc")
    async def post_doc() -> None:
        raise ApiError("documentation_id_invalid", status_code=422)

    return app


async def _post(path: str, **kwargs: object) -> tuple[int, dict[str, object], str]:
    transport = ASGITransport(app=_validation_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(path, **kwargs)  # type: ignore[arg-type]
    return response.status_code, response.json(), response.text


_SID = "/b/6f1c1d1e-2c47-4f43-9d9b-1b2f0b7a8c11"


async def test_refus_de_validation_code_de_l_application_sans_message_ni_saisie() -> None:
    status, body, text = await _post(_SID, json={"name": "abcd", "password": "secret-xyz"})
    assert status == 422
    assert body == {
        "error": "invalid_request",
        "error_args": {
            "problems": [
                {"field": "name", "type": "string_too_long"},
                {"field": "password", "type": "extra_forbidden"},
            ]
        },
    }
    # Jamais la saisie (un mot de passe refusé reviendrait en clair) ni le message
    # anglais de pydantic : le serveur ne rédige pas le message affiché.
    assert "secret-xyz" not in text
    assert "abcd" not in text
    assert "should" not in text


@pytest.mark.parametrize(
    ("path", "kwargs", "problems"),
    [
        (_SID, {"json": {"n": 7.5}}, [{"field": "n", "type": "int_from_float"}]),
        (_SID, {"json": {}, "params": {"q": "x"}}, [{"field": "q", "type": "int_parsing"}]),
        ("/b/pas-un-uuid", {"json": {}}, [{"field": "sid", "type": "uuid_parsing"}]),
        (
            _SID,
            {"json": {"items": [{"k": "z"}]}},
            [{"field": "items.0.k", "type": "int_parsing"}],
        ),
        # JSON cassé : la position de l'erreur n'est pas un champ.
        (
            _SID,
            {"content": b"{bad", "headers": {"content-type": "application/json"}},
            [{"field": "", "type": "json_invalid"}],
        ),
        (_SID, {}, [{"field": "", "type": "missing"}]),
    ],
)
async def test_refus_de_validation_nomme_le_champ_en_cause(
    path: str, kwargs: dict[str, object], problems: list[dict[str, str]]
) -> None:
    status, body, _text = await _post(path, **kwargs)
    assert status == 422
    assert body == {"error": "invalid_request", "error_args": {"problems": problems}}


async def test_refus_de_validation_laisse_passer_les_api_error_en_422() -> None:
    status, body, _text = await _post("/doc")
    assert (status, body) == (422, {"error": "documentation_id_invalid", "error_args": {}})
