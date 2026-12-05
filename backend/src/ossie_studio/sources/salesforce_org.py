"""Lecture de la **structure** d'une org Salesforce (ticket 8ee7db0e).

Ce module lit, par la session d'une connexion (`databases/salesforce.py`), la
description de **tous** les objets que l'utilisateur de la connexion voit, et la rend
dans la représentation commune (`parsers/salesforce_format.SfObject`). Il ne lit
**jamais** d'enregistrement : seulement des métadonnées.

Ce qu'il appelle, et rien d'autre :

- `GET /sobjects` : la liste des objets — 1 appel ;
- `GET /tooling/query` sur `CustomObject` et `CustomField` : les descriptions, que
  `describe` ne porte pas — 1 appel par page de 2 000 lignes ;
- `POST /composite` groupant des `GET /sobjects/<Objet>/describe` : la description
  des objets — 1 appel pour 25 objets ;
- `POST /tooling/composite` groupant des `GET /tooling/sobjects/RecordType/<id>` :
  les valeurs de picklist par record type — 1 appel pour 25 record types.

Le `POST` de la ressource *composite* ne fait que grouper des lectures : un appel
composite compte pour **un** appel dans le quota de l'org, quel que soit le nombre de
sous-requêtes. Si l'org refuse la ressource composite, les descriptions sont lues une
par une (un appel par objet), et le compte rendu le dit.

**Quota.** Chaque réponse porte l'usage du quota de l'org sur 24 heures
(`Sforce-Limit-Info`). Avant chaque appel, si ce qu'il reste est passé sous le seuil
de réserve, la lecture s'arrête : ce qui est lu en entier est rendu, le reste est « en
attente ». Elle s'arrête de la même façon si Salesforce refuse un appel pour limite
atteinte (`REQUEST_LIMIT_EXCEEDED` : quota épuisé, ou trop de requêtes longues en même
temps dans l'org). Les objets jamais collectés sont lus les premiers, pour qu'une
collecte reprise ne refasse pas ce qui est déjà fait. Les appels sont émis un par un,
jamais en parallèle.

Aucun corps de réponse ni jeton n'est journalisé ; d'une erreur de Salesforce, seul
le code (`errorCode`) est gardé.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

import structlog

from ossie_studio.databases.base import DbEngineError
from ossie_studio.databases.salesforce import UNEXPECTED, SalesforceSession
from ossie_studio.parsers.salesforce_describe import (
    DescribeExtras,
    child_relationship_names,
    object_from_describe,
)
from ossie_studio.parsers.salesforce_format import SfObject, clean_text

log = structlog.get_logger(__name__)

# Nombre de sous-requêtes d'un appel composite : le maximum de l'API.
BATCH = 25
# Une description groupée de 25 objets pèse plusieurs mégaoctets.
CALL_TIMEOUT = 90.0
DEFAULT_RESERVE_PERCENT = 10

# Causes (codes stables, traduits par l'interface).
DESCRIBE_REFUSED = "sf_describe_refused"
QUOTA_RESERVED = "sf_quota_reserved"
RECORD_TYPE_VALUES_UNREAD = "sf_record_type_values_unread"
DESCRIPTIONS_UNREAD = "sf_descriptions_unread"
COMPOSITE_UNAVAILABLE = "sf_composite_unavailable"
QUOTA_UNKNOWN = "sf_quota_unknown"

# Ligne du compte rendu qui ne tient pas à un objet : elle porte sur l'org.
ORG = "(org)"

_NAME = re.compile(r"^[A-Za-z0-9_]{1,255}$")
_RECORD_ID = re.compile(r"^[A-Za-z0-9]{15,18}$")
# Objets créés dans l'org : `<préfixe>__<suffixe>`, préfixe = `[espace de noms__]nom`.
_CUSTOM_OBJECT = re.compile(r"^(.+)__(c|mdt|e|b|x|kav)$")

_CUSTOM_OBJECTS = "SELECT Id, DeveloperName, NamespacePrefix, Description FROM CustomObject"
_CUSTOM_FIELDS = (
    "SELECT DeveloperName, NamespacePrefix, TableEnumOrId, Description FROM CustomField"
)


class _StopError(Exception):
    """La lecture s'arrête là : la réserve de quota est atteinte, ou (`refused`)
    Salesforce a refusé un appel pour limite de requêtes atteinte."""

    def __init__(self, *, refused: bool = False) -> None:
        super().__init__()
        self.refused = refused


@dataclass(frozen=True)
class OrgNote:
    """Une ligne pour le compte rendu : l'objet (ou `ORG`), la cause, la précision."""

    source: str
    cause: str
    detail: str = ""


@dataclass
class OrgRead:
    """Ce qu'une lecture de l'org a donné.

    - `listed` : tous les objets de l'org, par nom d'API ;
    - `objects` : ceux qui ont été lus **en entier** ;
    - `failed` : ceux que l'utilisateur de la connexion ne peut pas décrire ;
    - `pending` : ceux que le quota n'a pas laissé lire (« en attente ») ;
    - `notes` : ce qui a été lu sans une partie (valeurs par record type,
      descriptions), et pourquoi ;
    - `calls`, `used`, `limit` : appels consommés par cette lecture, et usage du
      quota de l'org sur 24 heures à la dernière réponse (None s'il n'est pas connu) ;
    - `stopped` : la lecture s'est arrêtée avant la fin ; `refused` : parce que
      Salesforce a refusé un appel (limite atteinte), et non pour tenir la réserve."""

    api_version: str
    listed: list[str] = field(default_factory=list)
    objects: dict[str, SfObject] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    pending: list[str] = field(default_factory=list)
    notes: list[OrgNote] = field(default_factory=list)
    calls: int = 0
    used: int | None = None
    limit: int | None = None
    stopped: bool = False
    refused: bool = False
    reserve_percent: int = DEFAULT_RESERVE_PERCENT

    def usage(self) -> dict[str, object]:
        """L'usage de l'API, pour le compte rendu de collecte."""
        remaining = None if self.used is None or self.limit is None else self.limit - self.used
        return {
            "calls": self.calls,
            "used": self.used,
            "limit": self.limit,
            "remaining": remaining,
            "reserve_percent": self.reserve_percent,
            "stopped": self.stopped,
            "refused": self.refused,
            "pending": len(self.pending),
        }


Progress = Callable[[int, int, str], None]


def _error_codes(body: Any) -> str:
    """Les codes d'erreur d'une réponse de Salesforce, sans son texte."""
    entries = body if isinstance(body, list) else [body]
    codes = [
        str(entry.get("errorCode"))
        for entry in entries
        if isinstance(entry, Mapping) and entry.get("errorCode")
    ]
    return ", ".join(codes)


def _chunks(items: list[Any], size: int) -> Iterable[list[Any]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


@dataclass
class _RecordType:
    owner: str
    name: str
    record_id: str


class OrgReader:
    """Une lecture de l'org. `known` : les objets déjà collectés (les autres sont lus
    les premiers). `reserve_percent` : part du quota quotidien à laisser à l'org.
    `record_type_values` : lire, par record type, les valeurs de picklist autorisées."""

    def __init__(
        self,
        session: SalesforceSession,
        *,
        known: Collection[str] = (),
        reserve_percent: int = DEFAULT_RESERVE_PERCENT,
        record_type_values: bool = True,
        progress: Progress | None = None,
    ) -> None:
        self._session = session
        self._known = set(known)
        self._reserve = max(0, min(100, reserve_percent))
        self._record_type_values = record_type_values
        self._progress = progress
        self._composite = True
        self._tooling = True
        self._calls_before = session.calls
        self._describes: dict[str, Mapping[str, Any]] = {}
        self._record_types: dict[str, dict[str, Mapping[str, Any]]] = {}
        # Record types décrits dont les valeurs restent à lire.
        self._waiting: list[_RecordType] = []
        self._descriptions: dict[str, str] = {}
        self._field_descriptions: dict[str, dict[str, str]] = {}
        self._result = OrgRead(api_version=session.version, reserve_percent=self._reserve)

    # --- Appels -----------------------------------------------------------------------

    def _reserved(self) -> bool:
        """Ce qu'il reste du quota est passé sous la réserve : on n'appelle plus."""
        usage = self._session.usage
        if usage is None or usage[1] <= 0:
            return False
        used, limit = usage
        return (limit - used) * 100 <= limit * self._reserve

    async def _call(
        self, method: str, path: str, *, json: Any = None, query: str = ""
    ) -> tuple[int, Any]:
        """Un appel de lecture de métadonnées. Rend `(statut, corps)`."""
        response = await self._session.request(
            method, path, json=json, params={"q": query} if query else None, wait=CALL_TIMEOUT
        )
        try:
            body = response.json()
        except ValueError:
            body = None
        if response.status_code == 403 and "REQUEST_LIMIT_EXCEEDED" in _error_codes(body):
            raise _StopError(refused=True)
        return response.status_code, body

    # --- Lecture ----------------------------------------------------------------------

    async def read(self) -> OrgRead:
        result = self._result
        session = self._session
        names = sorted(str(entry["name"]) for entry in await session.list_objects())
        result.listed = names
        # Jamais collectés d'abord : une collecte reprise ne refait pas ce qui est fait.
        queue = [n for n in names if n not in self._known] + [n for n in names if n in self._known]
        done = 0
        try:
            if self._reserved():
                raise _StopError
            await self._read_descriptions(names)
            for chunk in _chunks(queue, BATCH):
                if self._reserved():
                    raise _StopError
                await self._describe(chunk)
                done += len(chunk)
                if self._progress is not None:
                    self._progress(done, len(queue), chunk[-1])
                while len(self._waiting) >= BATCH:
                    await self._read_record_types(self._waiting[:BATCH])
                    del self._waiting[:BATCH]
            if self._waiting:
                await self._read_record_types(list(self._waiting))
                self._waiting.clear()
        except _StopError as stop:
            result.stopped = True
            result.refused = stop.refused
        # Un objet dont les record types attendent encore n'est pas lu en entier.
        incomplete = {record_type.owner for record_type in self._waiting}
        children = child_relationship_names(self._describes.values())
        for name, describe in self._describes.items():
            if name in incomplete:
                continue
            result.objects[name] = object_from_describe(
                describe,
                DescribeExtras(
                    description=self._descriptions.get(name, ""),
                    field_descriptions=self._field_descriptions.get(name, {}),
                    child_names={
                        column: child
                        for (owner, column), child in children.items()
                        if owner == name
                    },
                    record_types=self._record_types.get(name, {}),
                ),
            )
        result.pending = [n for n in queue if n not in result.objects and n not in result.failed]
        result.calls = session.calls - self._calls_before
        if session.usage is not None:
            result.used, result.limit = session.usage
        else:
            result.notes.append(OrgNote(ORG, QUOTA_UNKNOWN))
        log.info(
            "salesforce_org_read",
            listed=len(names),
            read=len(result.objects),
            failed=len(result.failed),
            pending=len(result.pending),
            calls=result.calls,
            stopped=result.stopped,
        )
        return result

    # --- Descriptions des objets --------------------------------------------------------

    async def _describe(self, names: list[str]) -> None:
        valid = [name for name in names if _NAME.fullmatch(name)]
        for name in names:
            if name not in valid:
                self._result.failed[name] = "nom inattendu"
        if self._composite and valid:
            status, body = await self._call(
                "POST",
                self._session.data_path("/composite"),
                json={
                    "allOrNone": False,
                    "compositeRequest": [
                        {
                            "method": "GET",
                            "url": self._session.data_path(f"/sobjects/{name}/describe"),
                            "referenceId": f"o{index}",
                        }
                        for index, name in enumerate(valid)
                    ],
                },
            )
            answers = body.get("compositeResponse") if isinstance(body, Mapping) else None
            if status == 200 and isinstance(answers, list):
                by_ref = {
                    str(answer.get("referenceId")): answer
                    for answer in answers
                    if isinstance(answer, Mapping)
                }
                for index, name in enumerate(valid):
                    answer = by_ref.get(f"o{index}", {})
                    self._described(name, answer.get("httpStatusCode"), answer.get("body"))
                return
            # La ressource composite est refusée : une description par appel.
            self._composite = False
            self._result.notes.append(
                OrgNote(ORG, COMPOSITE_UNAVAILABLE, f"{status} {_error_codes(body)}".strip())
            )
        for name in valid:
            if self._reserved():
                raise _StopError
            status, body = await self._call(
                "GET", self._session.data_path(f"/sobjects/{name}/describe")
            )
            self._described(name, status, body)

    def _described(self, name: str, status: Any, body: Any) -> None:
        if status == 200 and isinstance(body, Mapping) and body.get("name") == name:
            self._describes[name] = body
            self._waiting += self._record_types_of(body)
        else:
            # Non descriptible par l'utilisateur de la connexion : signalé, on continue.
            self._result.failed[name] = f"{status} {_error_codes(body)}".strip()

    # --- Valeurs de picklist par record type ------------------------------------------------

    def _record_types_of(self, describe: Mapping[str, Any]) -> list[_RecordType]:
        """Les record types d'un objet tout juste décrit, dont les valeurs sont à lire."""
        if not self._record_type_values:
            return []
        owner = str(describe.get("name") or "")
        found: list[_RecordType] = []
        for info in describe.get("recordTypeInfos") or []:
            if not isinstance(info, Mapping) or info.get("master"):
                continue
            developer_name = str(info.get("developerName") or "")
            record_id = str(info.get("recordTypeId") or "")
            if developer_name and _RECORD_ID.fullmatch(record_id):
                found.append(_RecordType(owner, developer_name, record_id))
        return found

    async def _read_record_types(self, batch: list[_RecordType]) -> None:
        if not self._tooling:
            for record_type in batch:
                self._unread(record_type, "")
            return
        if self._reserved():
            raise _StopError
        status, body = await self._call(
            "POST",
            self._session.data_path("/tooling/composite"),
            json={
                "allOrNone": False,
                "compositeRequest": [
                    {
                        "method": "GET",
                        "url": self._session.data_path(
                            f"/tooling/sobjects/RecordType/{record_type.record_id}"
                        ),
                        "referenceId": f"r{index}",
                    }
                    for index, record_type in enumerate(batch)
                ],
            },
        )
        answers = body.get("compositeResponse") if isinstance(body, Mapping) else None
        if status != 200 or not isinstance(answers, list):
            # La Tooling API est refusée à cet utilisateur : on ne la rappelle plus.
            self._tooling = False
            detail = f"{status} {_error_codes(body)}".strip()
            for record_type in batch:
                self._unread(record_type, detail)
            return
        by_ref = {
            str(answer.get("referenceId")): answer
            for answer in answers
            if isinstance(answer, Mapping)
        }
        for index, record_type in enumerate(batch):
            answer = by_ref.get(f"r{index}", {})
            row = answer.get("body")
            metadata = row.get("Metadata") if isinstance(row, Mapping) else None
            if answer.get("httpStatusCode") == 200 and isinstance(metadata, Mapping):
                self._record_types.setdefault(record_type.owner, {})[record_type.name] = metadata
            else:
                self._unread(
                    record_type, f"{answer.get('httpStatusCode')} {_error_codes(row)}".strip()
                )

    def _unread(self, record_type: _RecordType, detail: str) -> None:
        """Les valeurs d'un record type n'ont pas pu être lues : l'objet est écrit
        sans elles, et le compte rendu le dit."""
        text = f"{record_type.name} : {detail}" if detail else record_type.name
        self._result.notes.append(OrgNote(record_type.owner, RECORD_TYPE_VALUES_UNREAD, text))

    # --- Descriptions (Tooling API) -------------------------------------------------------

    async def _tooling_rows(self, query: str) -> list[Mapping[str, Any]] | None:
        """Les lignes d'une requête de métadonnées (Tooling API), toutes pages
        suivies. None si l'org la refuse."""
        rows: list[Mapping[str, Any]] = []
        path = self._session.data_path("/tooling/query")
        prefix = f"{path}/"
        status, body = await self._call("GET", path, query=query)
        while True:
            if status != 200 or not isinstance(body, Mapping):
                self._result.notes.append(
                    OrgNote(ORG, DESCRIPTIONS_UNREAD, f"{status} {_error_codes(body)}".strip())
                )
                return None
            rows += [row for row in body.get("records") or [] if isinstance(row, Mapping)]
            following = body.get("nextRecordsUrl")
            if body.get("done") is not False or not isinstance(following, str):
                return rows
            # La suite se lit à l'adresse que rend Salesforce : la même ressource, rien d'autre.
            if not following.startswith(prefix) or not _NAME.fullmatch(
                following[len(prefix) :].replace("-", "_")
            ):
                raise DbEngineError(UNEXPECTED)
            if self._reserved():
                raise _StopError
            status, body = await self._call("GET", following)

    async def _read_descriptions(self, names: list[str]) -> None:
        """Descriptions des objets et des champs personnalisés : `describe` ne les
        porte pas. Refusées, les objets sont écrits sans elles."""
        objects = await self._tooling_rows(_CUSTOM_OBJECTS)
        if objects is None:
            return
        if self._reserved():
            raise _StopError
        fields = await self._tooling_rows(_CUSTOM_FIELDS)
        if fields is None:
            return
        listed = set(names)
        by_prefix: dict[str, list[str]] = {}
        for name in names:
            match = _CUSTOM_OBJECT.fullmatch(name)
            if match:
                by_prefix.setdefault(match.group(1), []).append(name)
        # Identifiant (15 caractères) de l'objet personnalisé → son nom d'API. Deux
        # objets de même nom et de suffixes différents ne se départagent pas : sans nom.
        by_id: dict[str, str] = {}
        for row in objects:
            candidates = by_prefix.get(_qualified(row), [])
            if len(candidates) != 1:
                continue
            by_id[str(row.get("Id") or "")[:15]] = candidates[0]
            description = clean_text(row.get("Description"))
            if description:
                self._descriptions[candidates[0]] = description
        for row in fields:
            description = clean_text(row.get("Description"))
            table = str(row.get("TableEnumOrId") or "")
            owner = table if table in listed else by_id.get(table[:15])
            if description and owner:
                described = self._field_descriptions.setdefault(owner, {})
                described[f"{_qualified(row)}__c"] = description


def _qualified(row: Mapping[str, Any]) -> str:
    """`[espace de noms__]nom` d'un composant décrit par la Tooling API."""
    name = str(row.get("DeveloperName") or "")
    namespace = str(row.get("NamespacePrefix") or "")
    return f"{namespace}__{name}" if namespace else name
