"""Import des rôles et skills du compagnon depuis des dépôts (back-office des compagnons).

Gael : « url import. dedans on peut ajouter des fichiers sur des repos qui pointent sur
une toc » ; « dans le bloc Roles tu fais un bouton importer. ca appelle tout les fichiers
toc et ca affiche les roles à l'écran. si un role porte déjà le nom ca le grise, on ne
peut pas l'importer. tu fait pareil pour les skills ».

Une **source** est l'URL d'une table des matières et la langue des fichiers à en lire
(table `companion_import_sources`). La TOC est un YAML, sur le modèle de `roles/toc.yml`
d'Ossie-studio :

    roles:
      architect:
        - fr-fr/role.md
        - en-us/role.md
    skills:
      framing:
        - fr-fr/skill.md

Une entrée par dossier (son nom), sous lequel ses fichiers, un par langue : la langue
est le premier segment du chemin. Les dossiers des rôles sont à côté de la TOC
(`<dossier de la TOC>/<nom>/`), ceux des skills dans `skills/`
(`<dossier de la TOC>/skills/<nom>/`). Chaque fichier est un Markdown : le premier
titre `#` (libellé d'un rôle, nom d'une skill), le titre `##` qui suit (description),
puis tout le reste (consignes d'un rôle, instructions d'une skill).

Ce module **lit et montre**, il n'écrit rien au catalogue : l'écran crée ensuite les
entrées choisies par les routes habituelles des rôles et des skills (mêmes contrôles,
même journal d'audit). Une entrée dont le nom existe déjà au catalogue est rendue avec
`exists` : l'écran la grise, elle ne s'importe pas.

Les URL sont saisies par une personne et lues **par le serveur** : chaque lecture passe
par le lecteur protégé des contrats (`contrats/url_fetch.py` : adresses publiques
seulement, redirections revérifiées, taille et délai bornés), et l'ensemble d'une
lecture tient dans `READ_BUDGET_S`.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from urllib.parse import urljoin, urlsplit

import asyncpg
import yaml

from ossie_studio.companions import roles as role_rules
from ossie_studio.companions import skills as skill_rules
from ossie_studio.contrats.url_fetch import UrlFetchError, check_url, fetch

Kind = Literal["roles", "skills"]

URL_MAX = 500
TOC_MAX_BYTES = 64 * 1024
# Un fichier tient au plus 20 000 caractères de consignes et ses deux titres : quatre
# octets par caractère au pire.
FILE_MAX_BYTES = 96 * 1024
# Entrées d'une sorte dans une TOC : au-delà, la TOC est refusée plutôt que tronquée.
ENTRIES_MAX = 100
# Lectures simultanées vers les dépôts, et durée totale d'une lecture (toutes sources).
PARALLEL_READS = 6
READ_BUDGET_S = 60
# Langues proposées à l'écran ; la base en accepte d'autres de même forme.
LANGUAGES = ("fr-fr", "en-us")

_LANGUAGE = re.compile(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})?")
# Un nom de dossier sûr dans une URL : minuscules, chiffres et tirets.
_ENTRY = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_GITHUB_BLOB = re.compile(r"https://github\.com/([^/]+)/([^/]+)/blob/(.+)")

# Refus de saisie d'une source (clés i18n `fields.<code>`).
FIELD_URL_REQUIRED = "companion_import_url_required"
FIELD_URL_TOO_LONG = "companion_import_url_too_long"
FIELD_URL_INVALID = "companion_import_url_invalid"
FIELD_LANGUAGE_INVALID = "companion_import_language_invalid"

# Refus de l'API (registre `errors.py`).
SOURCE_NOT_FOUND = "companion_import_source_not_found"
SOURCE_TAKEN = "companion_import_source_taken"

# Ce qui empêche de lire une source ou une entrée : rendu avec elle et montré à côté
# d'elle (codes du registre `errors.py`, traduits comme les erreurs d'API).
READ_UNREACHABLE = "companion_import_unreachable"
READ_FORBIDDEN = "companion_import_forbidden"
READ_TIMEOUT = "companion_import_timeout"
READ_PROTECTED = "companion_import_protected"
READ_STATUS = "companion_import_status"
READ_REDIRECTS = "companion_import_redirects"
READ_TOO_LARGE = "companion_import_too_large"
READ_BAD_URL = "companion_import_bad_url"
TOC_INVALID = "companion_import_toc_invalid"
TOC_TOO_MANY = "companion_import_toc_too_many"
FILE_INVALID = "companion_import_file_invalid"
PATH_INVALID = "companion_import_path_invalid"
LANGUAGE_MISSING = "companion_import_language_missing"

# Refus du lecteur protégé, renommés : ses codes parlent de contrats.
_FETCH_CODES = {
    "contract_url_invalid": READ_BAD_URL,
    "contract_url_forbidden": READ_FORBIDDEN,
    "contract_url_unreachable": READ_UNREACHABLE,
    "contract_url_timeout": READ_TIMEOUT,
    "contract_url_protected": READ_PROTECTED,
    "contract_url_status": READ_STATUS,
    "contract_url_redirects": READ_REDIRECTS,
    "contract_file_too_large": READ_TOO_LARGE,
}

_SOURCES = "SELECT id, url, language, created_at FROM companion_import_sources "


# --- Sources ---------------------------------------------------------------------------


class SourceTakenError(Exception):
    """Cette URL est déjà une source, dans cette langue."""


@dataclass(frozen=True)
class SourceInput:
    url: str
    language: str


@dataclass(frozen=True)
class ImportSource:
    id: uuid.UUID
    url: str
    language: str
    created_at: datetime

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> ImportSource:
        return cls(row["id"], row["url"], row["language"], row["created_at"])


def clean_source(url: str, language: str) -> SourceInput:
    return SourceInput(url.strip(), language.strip().lower())


def _acceptable_url(url: str) -> bool:
    """HTTPS, un hôte, ni identifiant ni mot de passe (la forme ; l'adresse est vérifiée
    à chaque lecture)."""
    try:
        check_url(url)
    except UrlFetchError:
        return False
    return urlsplit(url).scheme == "https"


def invalid_source_fields(source: SourceInput) -> list[str]:
    """Ce qui empêche d'enregistrer ; vide = saisie recevable."""
    fields: list[str] = []
    if not source.url:
        fields.append(FIELD_URL_REQUIRED)
    elif len(source.url) > URL_MAX:
        fields.append(FIELD_URL_TOO_LONG)
    elif not _acceptable_url(source.url):
        fields.append(FIELD_URL_INVALID)
    if _LANGUAGE.fullmatch(source.language) is None:
        fields.append(FIELD_LANGUAGE_INVALID)
    return fields


def source_label(source: ImportSource) -> str:
    """Pour le journal d'audit : l'URL sans sa requête (un lien partagé peut y porter un
    jeton), et la langue."""
    parts = urlsplit(source.url)
    return f"{parts.scheme}://{parts.netloc}{parts.path} ({source.language})"


async def db_list_sources(conn: asyncpg.Connection) -> list[ImportSource]:
    rows = await conn.fetch(_SOURCES + "ORDER BY created_at, id")
    return [ImportSource.from_row(row) for row in rows]


async def db_add_source(conn: asyncpg.Connection, source: SourceInput) -> ImportSource:
    """Lève SourceTakenError : l'unicité est tranchée par l'index."""
    try:
        row = await conn.fetchrow(
            "INSERT INTO companion_import_sources (url, language) VALUES ($1, $2) "
            "RETURNING id, url, language, created_at",
            source.url,
            source.language,
        )
    except asyncpg.UniqueViolationError as exc:
        raise SourceTakenError from exc
    assert row is not None
    return ImportSource.from_row(row)


async def db_delete_source(conn: asyncpg.Connection, source_id: uuid.UUID) -> ImportSource | None:
    row = await conn.fetchrow(
        "DELETE FROM companion_import_sources WHERE id = $1 "
        "RETURNING id, url, language, created_at",
        source_id,
    )
    return ImportSource.from_row(row) if row is not None else None


# --- Lecture des TOC -------------------------------------------------------------------


@dataclass(frozen=True)
class Problem:
    """Ce qui empêche de lire : un code du registre et son paramètre `detail`."""

    code: str
    detail: str = ""


class _ReadError(Exception):
    def __init__(self, problem: Problem) -> None:
        super().__init__(problem.code)
        self.problem = problem


@dataclass(frozen=True)
class TocEntry:
    name: str
    files: tuple[str, ...]


@dataclass(frozen=True)
class Parsed:
    title: str
    subtitle: str
    body: str


@dataclass(frozen=True)
class Candidate:
    """Une entrée d'une TOC, lue dans la langue de sa source et prête à être créée."""

    source_id: uuid.UUID
    entry: str
    file_url: str
    # Libellé d'un rôle, nom d'une skill ; puis description et consignes, nettoyés
    # comme à la saisie.
    name: str
    description: str
    instructions: str
    # Le nom existe déjà au catalogue : grisée à l'écran, elle ne s'importe pas.
    exists: bool
    # Ce que la saisie refuserait (clés `fields.<code>` des rôles ou des skills).
    fields: tuple[str, ...]
    problem: Problem | None

    @property
    def importable(self) -> bool:
        return self.problem is None and not self.fields and not self.exists


@dataclass(frozen=True)
class SourceReading:
    source: ImportSource
    problem: Problem | None
    candidates: tuple[Candidate, ...]


def readable_url(url: str) -> str:
    """Un lien de page GitHub (`github.com/<compte>/<dépôt>/blob/<branche>/<chemin>`)
    mène à une page HTML, pas au fichier : on lit sa version brute. Les autres URL sont
    lues telles quelles. Les chemins des fichiers se résolvent depuis l'URL lue."""
    found = _GITHUB_BLOB.fullmatch(url)
    if found is None:
        return url
    owner, repo, rest = found.groups()
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{rest}"


def name_key(kind: Kind, name: str) -> str:
    """Ce qui rend deux noms identiques pour le catalogue : un rôle par libellé, à la
    casse et aux espaces près (index `uq_companion_role_label`) ; une skill par nom
    exact (index `uq_companion_skill_public_name`)."""
    return " ".join(name.split()).lower() if kind == "roles" else name.strip()


def parse_toc(text: str) -> dict[Kind, tuple[TocEntry, ...]]:
    """Les entrées des deux sortes ; _ReadError si la TOC n'a pas la forme attendue."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        raise _ReadError(Problem(TOC_INVALID)) from None
    if not isinstance(data, dict):
        raise _ReadError(Problem(TOC_INVALID))
    toc: dict[Kind, tuple[TocEntry, ...]] = {}
    kinds: tuple[Kind, ...] = ("roles", "skills")
    for kind in kinds:
        section = data.get(kind) or {}
        if not isinstance(section, dict):
            raise _ReadError(Problem(TOC_INVALID, kind))
        if len(section) > ENTRIES_MAX:
            raise _ReadError(Problem(TOC_TOO_MANY, str(ENTRIES_MAX)))
        entries: list[TocEntry] = []
        for name, files in section.items():
            listed = [files] if isinstance(files, str) else files
            if (
                not isinstance(name, str)
                or not isinstance(listed, list)
                or not all(isinstance(f, str) for f in listed)
            ):
                raise _ReadError(Problem(TOC_INVALID, str(name)))
            entries.append(TocEntry(name, tuple(f.strip() for f in listed)))
        toc[kind] = tuple(entries)
    return toc


def parse_markdown(text: str) -> Parsed:
    """Le premier titre `#`, le titre `##` qui le suit (lignes vides permises entre eux),
    puis tout le reste ; _ReadError si le fichier ne commence pas ainsi."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    def heading(start: int, marker: str) -> tuple[int, str]:
        for index in range(start, len(lines)):
            line = lines[index].strip()
            if not line:
                continue
            if line.startswith(marker):
                return index, line[len(marker) :].strip()
            break
        raise _ReadError(Problem(FILE_INVALID))

    title_at, title = heading(0, "# ")
    subtitle_at, subtitle = heading(title_at + 1, "## ")
    return Parsed(title, subtitle, "\n".join(lines[subtitle_at + 1 :]))


def _file_for(files: tuple[str, ...], language: str) -> str | None:
    """Le fichier de la langue : celui dont le premier segment du chemin est la langue."""
    for path in files:
        if path.split("/", 1)[0].lower() == language:
            return path
    return None


def _safe_path(path: str) -> bool:
    """Un chemin relatif qui reste sous le dossier de l'entrée."""
    parts = urlsplit(path)
    return (
        bool(path)
        and not parts.scheme
        and not parts.netloc
        and not parts.query
        and not parts.fragment
        and not path.startswith("/")
        and "\\" not in path
        and all(segment not in ("", ".", "..") for segment in path.split("/"))
    )


class _Reader:
    """Une lecture : ses lectures simultanées bornées, et son échéance commune."""

    def __init__(self) -> None:
        self._gate = asyncio.Semaphore(PARALLEL_READS)
        self._deadline = asyncio.get_running_loop().time() + READ_BUDGET_S

    async def text(self, url: str, max_bytes: int, undecodable: str) -> str:
        try:
            async with asyncio.timeout_at(self._deadline), self._gate:
                answer = await fetch(url, max_bytes)
        except TimeoutError:
            raise _ReadError(Problem(READ_TIMEOUT, str(READ_BUDGET_S))) from None
        except UrlFetchError as exc:
            code = _FETCH_CODES.get(exc.code, READ_UNREACHABLE)
            raise _ReadError(Problem(code, exc.detail)) from None
        try:
            return answer.body.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise _ReadError(Problem(undecodable)) from None


async def read_candidates(
    sources: list[ImportSource], kind: Kind, taken: set[str]
) -> list[SourceReading]:
    """Lit toutes les sources et rend, pour chacune, ses entrées de la sorte demandée.
    `taken` : les noms déjà au catalogue (`name_key`). Ne lève pas : ce qui ne se lit
    pas est rendu avec son `problem`, à côté du reste."""
    reader = _Reader()
    readings = await asyncio.gather(*(_read_source(reader, s, kind, taken) for s in sources))
    return list(readings)


async def _read_source(
    reader: _Reader, source: ImportSource, kind: Kind, taken: set[str]
) -> SourceReading:
    toc_url = readable_url(source.url)
    try:
        toc = parse_toc(await reader.text(toc_url, TOC_MAX_BYTES, TOC_INVALID))
    except _ReadError as exc:
        return SourceReading(source, exc.problem, ())
    candidates = await asyncio.gather(
        *(_read_entry(reader, source, toc_url, kind, entry, taken) for entry in toc[kind])
    )
    return SourceReading(source, None, tuple(candidates))


async def _read_entry(
    reader: _Reader,
    source: ImportSource,
    toc_url: str,
    kind: Kind,
    entry: TocEntry,
    taken: set[str],
) -> Candidate:
    def refused(problem: Problem, file_url: str = "") -> Candidate:
        return Candidate(source.id, entry.name, file_url, entry.name, "", "", False, (), problem)

    if _ENTRY.fullmatch(entry.name) is None:
        return refused(Problem(PATH_INVALID, entry.name))
    path = _file_for(entry.files, source.language)
    if path is None:
        return refused(Problem(LANGUAGE_MISSING, source.language))
    if not _safe_path(path):
        return refused(Problem(PATH_INVALID, path))
    folder = entry.name if kind == "roles" else f"skills/{entry.name}"
    file_url = urljoin(toc_url, f"{folder}/{path}")
    try:
        parsed = parse_markdown(await reader.text(file_url, FILE_MAX_BYTES, FILE_INVALID))
    except _ReadError as exc:
        return refused(exc.problem, file_url)
    if kind == "roles":
        role = role_rules.clean_role(parsed.title, parsed.subtitle, parsed.body)
        name, description, instructions = role.label, role.description, role.instructions
        fields = role_rules.invalid_fields(role)
    else:
        skill = skill_rules.clean_skill(parsed.title, parsed.subtitle, parsed.body)
        name, description, instructions = skill.name, skill.description, skill.instructions
        fields = skill_rules.invalid_fields(skill)
    return Candidate(
        source_id=source.id,
        entry=entry.name,
        file_url=file_url,
        name=name,
        description=description,
        instructions=instructions,
        exists=name_key(kind, name) in taken,
        fields=tuple(fields),
        problem=None,
    )
