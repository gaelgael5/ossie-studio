"""Le contrat derrière une URL (ticket docflow 88b24cc4) : la réponse lue telle quelle, ou,
si l'URL renvoie la page HTML de Swagger UI, le ou les contrats que cette page charge.

Ticket : « si l'URL renvoie la page HTML de Swagger UI et non le contrat, retrouver l'URL
du contrat qu'elle charge ; si elle en propose plusieurs (menu déroulant), l'utilisateur
choisit ». La configuration de Swagger UI se trouve dans la page (anciennes versions),
dans `swagger-initializer.js` (versions 4 et suivantes) ou derrière `configUrl`
(springdoc : `/v3/api-docs/swagger-config`) ; Redoc la porte en `spec-url`. Chaque
ressource lue passe par `url_fetch.fetch` (mêmes protections). Une page HTML qui n'est
pas Swagger UI est une page de connexion pour Ossie : le contrat est **protégé**.

Le format n'est pas jugé ici : l'appelant compare le contenu au format du contrat comme
pour un dépôt (`check_deposit`).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import PurePosixPath
from urllib.parse import urljoin, urlsplit

from ossie_studio import linear_re
from ossie_studio.contrats.format import default_filename
from ossie_studio.contrats.url_fetch import Answer, UrlFetchError, fetch

# Une configuration de Swagger UI pèse quelques Ko.
MAX_CONFIG_BYTES = 1_000_000
# Part d'une page HTML parcourue pour y trouver le contrat : une page Swagger UI ou Redoc
# en pèse quelques Ko, sa configuration est en tête (ticket 046c2bf1).
MAX_PAGE_SCAN = 1_000_000
_KNOWN_SUFFIXES = (
    ".json", ".yaml", ".yml", ".graphql", ".graphqls", ".wsdl", ".xml", ".avsc", ".avpr",
)  # fmt: skip
_MARKERS = ("swagger-ui", "swaggeruibundle", "<redoc")
# Expressions appliquées à une page venue de l'extérieur : en temps linéaire (RE2,
# `linear_re`). Avec le module `re`, une page de 240 Ko construite pour elles gelait tout
# le serveur 52 s (ticket 046c2bf1).
_URLS_BLOCK = linear_re.compile(r"""["']?urls["']?\s*:\s*\[(.*?)\]""", dot_all=True)
_OBJECT = linear_re.compile(r"\{[^{}]*\}")
# `(?:^|[^A-Za-z])` : `configUrl` ou `specUrl` ne sont pas `url` (RE2 n'a pas de regard
# arrière ; le caractère d'avant est lu, le groupe reste l'adresse).
_URL = linear_re.compile(r"""(?:^|[^A-Za-z])["']?url["']?\s*:\s*["']([^"']+)["']""")
_NAME = linear_re.compile(r"""["']?name["']?\s*:\s*["']([^"']+)["']""")
_CONFIG = linear_re.compile(r"""["']?configUrl["']?\s*:\s*["']([^"']+)["']""")
_INITIALIZER = linear_re.compile(
    r"""<script[^>]+src\s*=\s*["']([^"']*swagger-initializer[^"']*)["']""", ignore_case=True
)
_REDOC = linear_re.compile(r"""<redoc[^>]+spec-url\s*=\s*["']([^"']+)["']""", ignore_case=True)

Fetcher = Callable[[str, int], Awaitable[Answer]]


@dataclass(frozen=True)
class Candidate:
    url: str
    name: str


@dataclass(frozen=True)
class UrlContract:
    """Le contrat lu : l'URL qui l'a rendu (celle que la version garde), un nom de
    fichier déduit (extension de l'URL, sinon d'après le contenu) et les octets."""

    url: str
    filename: str
    content: bytes


@dataclass(frozen=True)
class UrlChoice:
    """La page Swagger UI propose plusieurs contrats : la personne choisit."""

    candidates: tuple[Candidate, ...]


def is_html(answer: Answer) -> bool:
    if "html" in answer.content_type.lower():
        return True
    head = answer.body[:512].lstrip().lower()
    return head.startswith((b"<!doctype html", b"<html"))


def guess_filename(url: str, content: bytes) -> str:
    name = PurePosixPath(urlsplit(url).path).name
    if name.lower().endswith(_KNOWN_SUFFIXES):
        return name
    return default_filename(content.decode("utf-8", errors="replace"))


def _joined(page: str, ref: str) -> str | None:
    """`ref` lu par rapport à la page, comme le fait Swagger UI ; None si `urljoin` le
    refuse (crochet mal fermé dans une adresse de la page : ticket d0290bb2). Une adresse
    venue du serveur distant qu'on ne sait pas lire est ignorée, pas une erreur 500."""
    try:
        return urljoin(page, ref)
    except ValueError:
        return None


def _candidates(page: str, found: list[tuple[str, str]]) -> list[Candidate]:
    return [Candidate(url, name) for ref, name in found if (url := _joined(page, ref))]


def _from_urls_block(text: str, page: str) -> list[Candidate]:
    block = _URLS_BLOCK.search(text)
    if block is None:
        return []
    found: list[tuple[str, str]] = []
    for item in _OBJECT.findall(block.group(1)):
        url, name = _URL.search(item), _NAME.search(item)
        if url is not None:
            found.append((url.group(1), name.group(1) if name else ""))
    return _candidates(page, found)


def _from_text(text: str, page: str) -> list[Candidate]:
    listed = _from_urls_block(text, page)
    if listed:
        return listed
    single = _URL.search(text) or _REDOC.search(text)
    return _candidates(page, [(single.group(1), "")]) if single else []


def _from_config(data: object, page: str) -> list[Candidate]:
    if not isinstance(data, dict):
        return []
    urls = data.get("urls")
    if isinstance(urls, list):
        return _candidates(
            page,
            [
                (str(u["url"]), str(u.get("name") or ""))
                for u in urls
                if isinstance(u, dict) and isinstance(u.get("url"), str)
            ],
        )
    url = data.get("url")
    return _candidates(page, [(url, "")]) if isinstance(url, str) else []


def _text_of(body: bytes) -> str:
    """Le texte parcouru : la tête de la ressource, bornée (ticket 046c2bf1)."""
    return body[:MAX_PAGE_SCAN].decode("utf-8", errors="replace")


def _initializer_of(html: str, page: str) -> str | None:
    found = _INITIALIZER.search(html)
    return _joined(page, found.group(1)) if found is not None else None


def _scan(text: str, page: str) -> tuple[list[Candidate], str | None]:
    """Les contrats cités par un texte, et l'adresse de sa configuration (`configUrl`)."""
    config = _CONFIG.search(text)
    return _from_text(text, page), _joined(page, config.group(1)) if config else None


async def swagger_candidates(page: Answer, fetcher: Fetcher) -> list[Candidate] | None:
    """Les contrats que charge une page Swagger UI (ou Redoc), dédoublonnés ; None si la
    page n'en est pas une. Les URL relatives se lisent par rapport à la page, comme le
    fait Swagger UI. Le texte est parcouru hors de la boucle d'événements, en temps
    linéaire (ticket 046c2bf1)."""
    html = _text_of(page.body)
    if not any(marker in html.lower() for marker in _MARKERS):
        return None
    texts = [html]
    script_url = await asyncio.to_thread(_initializer_of, html, page.url)
    if script_url is not None:
        script = await fetcher(script_url, MAX_CONFIG_BYTES)
        texts.append(_text_of(script.body))
    found: list[Candidate] = []
    for text in texts:
        listed, config_url = await asyncio.to_thread(_scan, text, page.url)
        found += listed
        if config_url is not None:
            answer = await fetcher(config_url, MAX_CONFIG_BYTES)
            try:
                found += _from_config(json.loads(answer.body), page.url)
            except ValueError:
                continue
    unique: dict[str, Candidate] = {}
    for candidate in found:
        unique.setdefault(candidate.url, candidate)
    return list(unique.values())


async def _contract_at(url: str, max_bytes: int, fetcher: Fetcher) -> UrlContract:
    answer = await fetcher(url, max_bytes)
    if is_html(answer):
        # Un candidat de Swagger UI qui rend du HTML : une page de connexion.
        raise UrlFetchError("contract_url_protected", url)
    return UrlContract(answer.url, guess_filename(answer.url, answer.body), answer.body)


async def read_contract_url(
    url: str, max_bytes: int, *, fetcher: Fetcher = fetch
) -> UrlContract | UrlChoice:
    """Le contrat derrière l'URL, ou le choix proposé par une page Swagger UI.
    UrlFetchError : ceux de `fetch`, « contract_url_protected » pour une page HTML qui
    n'est pas Swagger UI (page de connexion d'un portail), « contract_url_swagger_empty »
    pour une page Swagger UI dont on ne trouve pas le contrat."""
    answer = await fetcher(url, max_bytes)
    if not is_html(answer):
        return UrlContract(answer.url, guess_filename(answer.url, answer.body), answer.body)
    candidates = await swagger_candidates(answer, fetcher)
    if candidates is None:
        raise UrlFetchError("contract_url_protected", url)
    if not candidates:
        raise UrlFetchError("contract_url_swagger_empty", url)
    if len(candidates) > 1:
        return UrlChoice(tuple(candidates))
    return await _contract_at(candidates[0].url, max_bytes, fetcher)
