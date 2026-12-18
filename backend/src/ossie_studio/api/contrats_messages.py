"""Fiche d'un contrat de messages (MOM, ticket docflow 49e90b62) : lire le contenu d'une
version et l'écrire avec des écrans.

Le format, ses contrôles et ses écritures sont dans `contrats/messages_model.py` et
`contrats/messages.py` : ici, seulement la traduction HTTP, comme `api/contrats_files.py`
pour les contrats de fichiers. Les écritures vont dans le brouillon de la personne (droit
`contrats:write`) et visent une version nommée : seule la dernière s'écrit, une ancienne est
refusée (« contract_version_frozen »). Chacune rend la fiche relue et le contenu écrit
(`messages`), pour que l'écran n'ait rien à relire.

Les adresses sont sous `/{key}/messages/…` et non sous `/{key}/versions/…` : celles-ci sont
celles des contrats de fichiers, qui ne changent pas. Un canal et un message sont désignés
dans le corps ou en paramètre : leur nom peut contenir n'importe quel caractère (un topic
porte des points, un sujet MQTT des barres obliques).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import ContratsRead, ContratsWrite
from ossie_studio.api.contrats import _error, _read, _require, _write, now_utc
from ossie_studio.api.contrats import router as contrats_router
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.contrats.format import (
    FORMAT_MESSAGES,
    ContractError,
    is_frozen,
    manifest_path,
)
from ossie_studio.contrats.messages import (
    create_messages_version,
    drop_channel,
    drop_message,
    put_channel,
    put_message,
    read_messages_spec,
    set_messages_version_note,
    set_technology,
    update_messages,
)
from ossie_studio.contrats.messages_model import (
    ENVELOPE_FIELDS,
    EXCHANGE_TYPES,
    PAYLOAD_FORMATS,
    QOS_LEVELS,
    TECHNOLOGIES,
    Channel,
    Envelope,
    Header,
    Message,
    MessagesSpec,
    Payload,
    SchemaUnreadable,
    read_schema,
    spec_problems,
)
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.deps import ConnDep
from ossie_studio.models import User

router = APIRouter(prefix=contrats_router.prefix)

_TEXT = 200
_LONG_TEXT = 5000
_ITEMS = 1000
# Un schéma de payload réel tient en quelques dizaines de kilo-octets ; au-delà, une erreur.
_SCHEMA_TEXT = 500_000


# --- Corps ------------------------------------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VersionBody(_Body):
    name: str = Field(max_length=_TEXT)
    # Obligatoire pour la première version ; ensuite, vide : celle de la version copiée.
    technology: str = Field(default="", max_length=_TEXT)


class NoteBody(_Body):
    note: str = Field(default="", max_length=_LONG_TEXT)


class TechnologyBody(_Body):
    technology: str = Field(max_length=_TEXT)


class HeaderBody(_Body):
    name: str = Field(max_length=_TEXT)
    description: str = Field(default="", max_length=_LONG_TEXT)
    required: bool = False


class EnvelopeBody(_Body):
    topic: str = Field(default="", max_length=_TEXT)
    key: str = Field(default="", max_length=_LONG_TEXT)
    exchange: str = Field(default="", max_length=_TEXT)
    exchange_type: str = Field(default="", max_length=_TEXT)
    routing_key: str = Field(default="", max_length=_TEXT)
    queue: str = Field(default="", max_length=_TEXT)
    qos: int | None = None
    retain: bool = False
    headers: list[HeaderBody] = Field(default_factory=list, max_length=_ITEMS)


class ChannelBody(_Body):
    name: str = Field(max_length=_TEXT)
    description: str = Field(default="", max_length=_LONG_TEXT)
    envelope: EnvelopeBody = Field(default_factory=EnvelopeBody)


class PutChannelBody(_Body):
    channel: ChannelBody
    # Le nom actuel du canal modifié (renommage compris) ; vide : un canal ajouté.
    previous: str = Field(default="", max_length=_TEXT)


class PayloadBody(_Body):
    format: str = Field(default="json-schema", max_length=_TEXT)
    # Le texte du schéma, écrit, téléversé ou collé : rangé tel quel.
    schema_text: str = Field(default="", max_length=_SCHEMA_TEXT, alias="schema")

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class MessageBody(_Body):
    name: str = Field(max_length=_TEXT)
    description: str = Field(default="", max_length=_LONG_TEXT)
    payload: PayloadBody = Field(default_factory=PayloadBody)


class PutMessageBody(_Body):
    channel: str = Field(max_length=_TEXT)
    message: MessageBody
    previous: str = Field(default="", max_length=_TEXT)


def _envelope(body: EnvelopeBody) -> Envelope:
    return Envelope(
        topic=body.topic.strip(),
        key=body.key.strip(),
        exchange=body.exchange.strip(),
        exchange_type=body.exchange_type.strip(),
        routing_key=body.routing_key.strip(),
        queue=body.queue.strip(),
        # Hors de 0, 1, 2 : lu -1, refusé au contrôle (« contract_messages_qos_invalid »).
        qos=body.qos if body.qos is None or body.qos in QOS_LEVELS else -1,
        retain=body.retain,
        headers=tuple(
            Header(name=h.name.strip(), description=h.description.strip(), required=h.required)
            for h in body.headers
        ),
    )


def _channel(body: ChannelBody) -> Channel:
    return Channel(
        name=body.name.strip(),
        description=body.description.strip(),
        envelope=_envelope(body.envelope),
    )


def _message(body: MessageBody) -> Message:
    # Le schéma est gardé tel que saisi (ticket : « pas de réécriture ») ; un texte fait de
    # blancs seulement est un schéma absent.
    text = body.payload.schema_text
    return Message(
        name=body.name.strip(),
        description=body.description.strip(),
        payload=Payload(format=body.payload.format.strip(), schema=text if text.strip() else ""),
    )


# --- Ce que l'écran reçoit --------------------------------------------------------------------


def _schema_document(text: str) -> dict[str, Any] | None:
    """Le schéma lu, pour la lecture facile de la fiche ; None s'il manque ou ne se lit pas
    (le problème le dit)."""
    if not text.strip():
        return None
    try:
        return read_schema(text)
    except SchemaUnreadable:
        return None


def _spec_payload(spec: MessagesSpec) -> dict[str, Any]:
    out = spec.mapping()
    for channel, written in zip(spec.channels, out["channels"], strict=True):
        for message, item in zip(channel.messages, written["messages"], strict=True):
            item["payload"]["document"] = _schema_document(message.payload.schema)
    return out


def _messages(root: Path, key: str, name: str) -> dict[str, Any]:
    """Le contenu d'une version, ses problèmes (chacun avec l'élément en cause : `where`, par
    exemple « channels[1].messages[0].payload ») et ce que l'écran propose dans ses listes."""
    contract = _require(root, key)
    if contract.format != FORMAT_MESSAGES:
        raise _error(ContractError("contract_messages_format_required", key))
    try:
        spec = read_messages_spec(root, contract, name)
    except ContractError as exc:
        raise _error(exc) from None
    version = contract.version(name)
    if version is None:  # read_messages_spec l'a déjà refusée
        raise _error(ContractError("contract_version_not_found", name))
    rank = contract.versions.index(version)
    prefix = f"versions[{rank}]"
    problems = spec_problems(spec, manifest_path(contract.domain, contract.key), rank, name)
    return {
        "version": name,
        "frozen": is_frozen(contract, name),
        "note": version.note,
        "updated_at": version.updated_at,
        "spec": _spec_payload(spec),
        "problems": [
            {"code": p.code, "detail": p.detail, "where": p.field.removeprefix(prefix).lstrip(".")}
            for p in problems
        ],
        "technologies": list(TECHNOLOGIES),
        "envelope_fields": {k: list(v) for k, v in ENVELOPE_FIELDS.items()},
        "exchange_types": list(EXCHANGE_TYPES),
        "qos_levels": list(QOS_LEVELS),
        "payload_formats": list(PAYLOAD_FORMATS),
    }


async def _write_messages(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    intent: str,
    key: str,
    fn: Callable[[Path], object],
    name: str,
) -> dict[str, object]:
    """Écrit dans le brouillon par `fn`, puis rend la fiche relue et le contenu écrit de la
    version `name`."""
    written: dict[str, Any] = {}

    def write(root: Path, _raw: RawContracts) -> None:
        fn(root)
        written.update(_messages(root, key, name))

    detail = await _write(conn, crypto, workdir, space_id, branch_id, user, intent, key, write)
    return {**detail, "messages": written}


def _change(
    key: str, name: str, change: Callable[[MessagesSpec], MessagesSpec]
) -> Callable[[Path], object]:
    return lambda root: update_messages(root, key, name, change, now=now_utc())


# --- Routes -----------------------------------------------------------------------------------


@router.get("/{key}/messages/versions/{name}")
async def get_messages(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
) -> dict[str, object]:
    """Le contenu d'une version d'un contrat de messages : technologie, canaux, enveloppes,
    messages et schémas, avec leurs problèmes."""
    return await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root, _raw: _messages(root, key, name),
    )  # fmt: skip


@router.post("/{key}/messages/versions", status_code=201)
async def create_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: VersionBody,
) -> dict[str, object]:
    """Ajoute une version : copie complète de la dernière (la première part vide, avec la
    technologie choisie) ; elle devient la dernière, la précédente est figée."""
    name = body.name.strip()
    technology = body.technology.strip()
    return await _write_messages(
        conn, crypto, workdir, space_id, branch_id, user,
        f"crée la version {name} du contrat {key}", key,
        lambda root: create_messages_version(
            root, key, name, technology=technology, now=now_utc()
        ),
        name,
    )  # fmt: skip


@router.put("/{key}/messages/versions/{name}/note")
async def put_note(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    body: NoteBody,
) -> dict[str, object]:
    """Pose la note de la dernière version ; une ancienne version est figée."""
    return await _write_messages(
        conn, crypto, workdir, space_id, branch_id, user,
        f"note de la version {name} du contrat {key}", key,
        lambda root: set_messages_version_note(root, key, name, body.note, now=now_utc()),
        name,
    )  # fmt: skip


@router.put("/{key}/messages/versions/{name}/technologie")
async def put_technology(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    body: TechnologyBody,
) -> dict[str, object]:
    """Change la technologie de la dernière version : les champs d'enveloppe qui ne
    s'appliquent plus sont retirés des canaux (l'écran le fait confirmer)."""
    technology = body.technology.strip()
    return await _write_messages(
        conn, crypto, workdir, space_id, branch_id, user,
        f"technologie {technology} du contrat {key} ({name})", key,
        _change(key, name, lambda spec: set_technology(spec, technology)),
        name,
    )  # fmt: skip


@router.put("/{key}/messages/versions/{name}/canaux")
async def put_channel_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    body: PutChannelBody,
) -> dict[str, object]:
    """Ajoute un canal (`previous` vide ; un nom déjà pris est refusé) ou modifie le canal
    `previous` (nom, description, enveloppe) ; ses messages sont gardés."""
    channel = _channel(body.channel)
    previous = body.previous.strip()
    return await _write_messages(
        conn, crypto, workdir, space_id, branch_id, user,
        f"canal {channel.name} du contrat {key} ({name})", key,
        _change(key, name, lambda spec: put_channel(
            spec, channel, previous=previous, create=not previous
        )),
        name,
    )  # fmt: skip


@router.delete("/{key}/messages/versions/{name}/canaux")
async def delete_channel_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    channel: str = Query(max_length=_TEXT),
) -> dict[str, object]:
    """Retire un canal et ses messages."""
    return await _write_messages(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire le canal {channel} du contrat {key} ({name})", key,
        _change(key, name, lambda spec: drop_channel(spec, channel)),
        name,
    )  # fmt: skip


@router.put("/{key}/messages/versions/{name}/canaux/messages")
async def put_message_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    body: PutMessageBody,
) -> dict[str, object]:
    """Ajoute un message à un canal (`previous` vide) ou modifie le message `previous`. Un
    schéma qui ne se lit pas (YAML ou JSON invalide) ou qui n'est pas un objet est refusé,
    avec la raison ; rien n'est écrit."""
    message = _message(body.message)
    channel, previous = body.channel, body.previous.strip()
    return await _write_messages(
        conn, crypto, workdir, space_id, branch_id, user,
        f"message {message.name} du contrat {key} ({name})", key,
        _change(key, name, lambda spec: put_message(
            spec, channel, message, previous=previous, create=not previous
        )),
        name,
    )  # fmt: skip


@router.delete("/{key}/messages/versions/{name}/canaux/messages")
async def delete_message_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    channel: str = Query(max_length=_TEXT),
    message: str = Query(max_length=_TEXT),
) -> dict[str, object]:
    """Retire un message d'un canal."""
    return await _write_messages(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire le message {message} du contrat {key} ({name})", key,
        _change(key, name, lambda spec: drop_message(spec, channel, message)),
        name,
    )  # fmt: skip
