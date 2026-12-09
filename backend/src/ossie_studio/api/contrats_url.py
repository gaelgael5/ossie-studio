"""Version d'un contrat par URL (ticket docflow 88b24cc4, epic « Contrats — version par
URL et schémas complémentaires d'opération »).

- **Lire** (`/versions/url/analyser`) : l'URL est lue par le serveur, rien n'est écrit ;
  la réponse dit le format reconnu et le nom proposé (comme l'analyse d'un dépôt), ou les
  contrats qu'une page Swagger UI propose, ou pourquoi on ne peut pas la lire. Un contrat
  protégé (« contract_url_protected ») fait proposer « Ouvrir » puis le dépôt du fichier,
  qui garde l'URL (`PUT /versions/{nom}` avec `url`).
- **Ajouter** (`PUT /versions/{nom}/url`) : l'URL est relue (le contenu n'est jamais pris
  du navigateur) puis la copie est écrite sous `versions/`, avec l'URL et la date.
- **Rafraîchir** : relit l'URL ; même contenu → rien n'est écrit, aucun commit ; sinon
  nouvelle copie. Pas de mise à jour automatique (décision de Gael).
- **État** : compare, sans rien écrire, la copie et ce que rend l'URL (« le contrat a
  changé sur le serveur »), comme l'état d'une copie de document de source.

Le serveur Ossie ne réutilise jamais la session SSO du navigateur et ne stocke ni
identifiant, ni cookie, ni jeton (interdit du ticket) : l'URL est lue sans
authentification. Les protections réseau (SSRF) sont dans `contrats/url_fetch.py`.
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import ContratsRead, ContratsWrite
from ossie_studio.api.contrats import (
    MAX_VERSION_BYTES,
    _read,
    _require,
    _write,
    analysis_payload,
    now_utc,
)
from ossie_studio.api.contrats import router as contrats_router
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.contrats.format import (
    Contract,
    ContractError,
    check_deposit,
    converted_deposit,
    deposit_version,
    original_path,
    read_content,
    received_format,
    version_content_path,
)
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.contrats.url_contract import UrlChoice, UrlContract, read_contract_url
from ossie_studio.contrats.url_fetch import UrlFetchError
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User

router = APIRouter(prefix=contrats_router.prefix)

# Le serveur distant n'a pas répondu : une passerelle, pas une demande mal formée.
_GATEWAY = {"contract_url_unreachable", "contract_url_timeout", "contract_url_status"}


class UrlBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str


class UrlDepositBody(UrlBody):
    replace: bool = False


def url_error(exc: UrlFetchError | ContractError) -> ApiError:
    status = 502 if exc.code in _GATEWAY else 422
    return ApiError(exc.code, status_code=status, detail=exc.detail)


async def read_url(url: str) -> UrlContract | UrlChoice:
    """Le contrat derrière l'URL (ou le choix d'une page Swagger UI) ; ApiError sinon.
    Point d'entrée unique vers le réseau pour les routes, remplacé dans les tests."""
    try:
        return await read_contract_url(url, MAX_VERSION_BYTES)
    except UrlFetchError as exc:
        raise url_error(exc) from None


def recognized(found: UrlContract) -> None:
    """Refuse une réponse qui n'est aucun contrat reconnu. Un Swagger 2.0 est reconnu :
    il est converti en OpenAPI 3 à l'écriture (Gael, 05/12/2026, ticket 88b24cc4)."""
    if received_format(found.filename, found.content) is None:
        raise url_error(UrlFetchError("contract_url_not_contract", found.url))


def checked_contract(contract: Contract, found: UrlContract) -> UrlContract:
    """Le contrat lu, s'il est du format du contrat (même règle que le dépôt, conversion
    d'un Swagger 2.0 comprise) : une réponse qui n'est aucun contrat reconnu est nommée
    comme telle."""
    recognized(found)
    try:
        received = converted_deposit(contract.format, found.filename, found.content)
        check_deposit(contract.format, received.filename, received.content)
    except ContractError as exc:
        raise url_error(exc) from None
    return found


async def _contract(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    key: str,
) -> Contract:
    return await _read(
        conn, crypto, workdir, space_id, branch_id, user, lambda r, _raw: _require(r, key)
    )


@router.post("/{key}/versions/url/analyser")
async def analyze_url(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: UrlBody,
) -> dict[str, object]:
    """Lit l'URL sans rien écrire : l'analyse du contrat trouvé (`url` : celle qui l'a
    rendu, gardée par la version), ou `choices` quand une page Swagger UI en propose
    plusieurs."""
    contract = await _contract(conn, crypto, workdir, space_id, branch_id, user, key)
    found = await read_url(body.url)
    if isinstance(found, UrlChoice):
        return {"choices": [{"url": c.url, "name": c.name} for c in found.candidates]}
    recognized(found)
    # Conversion et analyse du contrat lu (jusqu'à 5 Mo) : dans un fil, comme l'analyse
    # d'un fichier déposé (ticket cec00d29).
    analysis = await asyncio.to_thread(analysis_payload, contract, found.filename, found.content)
    return {**analysis, "url": found.url}


@router.put("/{key}/versions/{name}/url")
async def add_url_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    body: UrlDepositBody,
) -> dict[str, object]:
    """Ajoute (ou, avec `replace`, remplace) la version `name` par la copie lue à l'URL.
    Rien n'est écrit si l'URL est protégée, injoignable, ou ne rend pas un contrat du
    format du contrat."""
    contract = await _contract(conn, crypto, workdir, space_id, branch_id, user, key)
    found = await read_url(body.url)
    if isinstance(found, UrlChoice):
        raise ApiError("contract_url_choice_required", status_code=422)
    # Conversion et contrôle du contrat lu : dans un fil (ticket cec00d29).
    await asyncio.to_thread(checked_contract, contract, found)

    def write(root: Path, _raw: RawContracts) -> None:
        if _require(root, key).version(name) is not None and not body.replace:
            raise ApiError("contract_version_taken", status_code=409, version=name)
        deposit_version(
            root, key, name, found.filename, found.content, url=found.url, fetched_at=now_utc()
        )

    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"ajoute la version {name} du contrat {key} par URL", key, write,
    )  # fmt: skip


async def _stored(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    key: str,
    name: str,
) -> tuple[Contract, str, bytes | None, bytes | None]:
    """Le contrat, l'URL de la version, sa copie reçue et son fichier rangé (None si le
    fichier manque). Pour un Swagger 2.0 converti, la copie reçue est l'`original` : c'est
    lui que l'URL rend encore, pas sa conversion (sinon « Changé sur le serveur » à tort)."""

    def read(root: Path, raw: RawContracts) -> tuple[Contract, str, bytes | None, bytes | None]:
        contract = _require(root, key)
        version = contract.version(name)
        if version is None:
            raise url_error(ContractError("contract_version_not_found", name))
        if not version.url:
            raise url_error(ContractError("contract_version_no_url", name))
        stored = version_content_path(root, raw, contract, version)
        rel = original_path(contract, version) or stored
        # `original_path` ne dit pas si le fichier est là : lu par `read_content`, qui
        # rend None pour un fichier manquant et ne suit aucun lien symbolique du dépôt
        # (ticket 15e80eea) — ces octets sont comparés à l'URL puis rendus à l'écran.
        return (
            contract,
            version.url,
            read_content(root, raw, rel) if rel else None,
            read_content(root, raw, stored) if stored else None,
        )

    return await _read(conn, crypto, workdir, space_id, branch_id, user, read)


def _changed(
    contract: Contract, found: UrlContract, current: bytes | None, stored: bytes | None
) -> bool:
    """La copie diffère-t-elle de ce que rend le serveur ? Même fichier reçu, ou même
    fichier une fois converti (un JSON rangé en YAML, 08/12/2026) : inchangé."""
    if current is not None and found.content == current:
        return False
    try:
        converted = converted_deposit(contract.format, found.filename, found.content).content
    except ContractError:
        return True
    return stored is None or converted != stored


@router.post("/{key}/versions/{name}/rafraichir")
async def refresh_url_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
) -> dict[str, object]:
    """Relit l'URL de la version : `changed` faux et aucun commit si le serveur rend la
    même copie ; sinon la nouvelle copie remplace l'ancienne (même URL, nouvelle date)."""
    contract, url, current, stored_file = await _stored(
        conn, crypto, workdir, space_id, branch_id, user, key, name
    )
    found = await read_url(url)
    if isinstance(found, UrlChoice):
        raise ApiError("contract_url_choice_required", status_code=422)
    # Conversion, contrôle et comparaison du contrat lu : dans un fil (ticket cec00d29).
    await asyncio.to_thread(checked_contract, contract, found)
    changed = await asyncio.to_thread(_changed, contract, found, current, stored_file)

    def write(root: Path, _raw: RawContracts) -> None:
        # Même contenu : on n'écrit rien, pas même la date (sinon un commit vide de sens).
        if changed:
            deposit_version(
                root, key, name, found.filename, found.content, url=url, fetched_at=now_utc()
            )

    detail = await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"rafraîchit la version {name} du contrat {key}", key, write,
    )  # fmt: skip
    return {**detail, "changed": changed}


@router.get("/{key}/versions/{name}/etat-url")
async def url_version_state(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
) -> dict[str, object]:
    """L'état de la copie par rapport au serveur, sans rien écrire : `current`,
    `changed`, ou `unreadable` avec le code du refus (protégée, injoignable…) — la
    lecture directe n'est alors pas possible et l'indicateur ne dit rien."""
    contract_read, url, current, stored_file = await _stored(
        conn, crypto, workdir, space_id, branch_id, user, key, name
    )
    try:
        found = await read_url(url)
    except ApiError as exc:
        return {"state": "unreadable", "code": exc.code}
    if isinstance(found, UrlChoice):
        return {"state": "unreadable", "code": "contract_url_choice_required"}
    # La comparaison convertit le contrat lu : dans un fil (ticket cec00d29).
    changed = await asyncio.to_thread(_changed, contract_read, found, current, stored_file)
    return {"state": "changed" if changed else "current", "code": None}
