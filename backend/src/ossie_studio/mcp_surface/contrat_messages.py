"""Écrire un contrat de messages (MOM), pour l'agent (ticket docflow 49e90b62).

Le ticket demande que les outils MCP qui écrivent les contrats de fichiers acceptent aussi
ce format : mêmes principes que `contrat_files.py`.

- Créer le contrat : `write_documents`, type `contrat`, `format: messages` (existant).
- Lire : `read_document`, type `contrat_version` (le contenu d'une version, structuré, sous
  la forme écrite ici).
- Écrire : les actions de ce module, toujours dans le brouillon de la personne, par les
  écritures et les contrôles de l'écran (`contrats/messages.py`), mêmes codes de refus.

`write_messages_contract` ajoute ou remplace des **canaux entiers** (enveloppe et messages) ;
il ne retire jamais ce qu'il ne cite pas (remplacer toute une version d'un coup écraserait un
travail en cours) : un retrait passe par `remove_messages_contract_channels`.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.contrats.format import (
    MANIFEST_NAME,
    ContractError,
    contract_path,
    read_contract,
)
from ossie_studio.contrats.messages import (
    create_messages_version,
    drop_channel,
    put_channel,
    set_messages_version_note,
    set_technology,
    update_messages,
)
from ossie_studio.contrats.messages_model import MessagesSpec, spec_from_mapping, spec_problems
from ossie_studio.mcp_surface.contrat_documents import contract_message
from ossie_studio.mcp_surface.contrat_writes import ContractVersionArgs, _write
from ossie_studio.mcp_surface.core import PrimitiveContext

# --- Le contenu, sous la forme YAML d'une version (`contrats/messages_model.py`) ------------


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HeaderItem(_Item):
    name: str = Field(description="Header name, e.g. 'correlation-id'.")
    description: str = ""
    required: bool = False


class EnvelopeItem(_Item):
    topic: str = Field(default="", description="Kafka topic, or MQTT topic (+ and # allowed).")
    key: str = Field(default="", description="Kafka: what the message key holds.")
    exchange: str = Field(default="", description="RabbitMQ exchange.")
    exchange_type: str = Field(
        default="", description="RabbitMQ exchange type: direct, topic, fanout or headers."
    )
    routing_key: str = Field(default="", description="RabbitMQ routing key.")
    queue: str = Field(default="", description="RabbitMQ queue.")
    qos: int | None = Field(default=None, description="MQTT QoS: 0, 1 or 2.")
    retain: bool = Field(default=False, description="MQTT retain flag.")
    headers: list[HeaderItem] = Field(
        default_factory=list, max_length=200, description="Kafka, RabbitMQ, other."
    )


class PayloadItem(_Item):
    format: str = Field(default="json-schema", description="Only 'json-schema' today.")
    # Nommé `schema` dans le YAML d'une version ; `schema` est un attribut de BaseModel.
    schema_text: str = Field(
        default="",
        alias="schema",
        max_length=500_000,
        description="The JSON Schema as text (YAML or JSON), kept exactly as given.",
    )

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class MessageItem(_Item):
    name: str = Field(description="Message name, unique in its channel.")
    description: str = ""
    payload: PayloadItem = Field(default_factory=PayloadItem)


class ChannelItem(_Item):
    name: str = Field(description="Channel name, unique in the version.")
    description: str = ""
    envelope: EnvelopeItem = Field(default_factory=EnvelopeItem)
    messages: list[MessageItem] = Field(default_factory=list, max_length=200)


class CreateMessagesVersionArgs(ContractVersionArgs):
    technology: str = Field(
        default="",
        description=(
            "kafka, rabbitmq, mqtt or other: required for the first version; for a next "
            "version, empty keeps the technology of the copied version."
        ),
    )


class WriteMessagesContractArgs(ContractVersionArgs):
    technology: str = Field(
        default="",
        description=(
            "Change the technology first (kafka, rabbitmq, mqtt or other); envelope fields "
            "that no longer apply are removed. Empty: unchanged."
        ),
    )
    channels: list[ChannelItem] = Field(default_factory=list, max_length=200)
    note: str | None = Field(default=None, max_length=5000, description="The version note.")


class RemoveMessagesChannelsArgs(ContractVersionArgs):
    channels: list[str] = Field(description="Names of the channels to remove.", max_length=200)


# --- Actions ------------------------------------------------------------------------------


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _names(args: ContractVersionArgs) -> tuple[str, str]:
    return args.contrat.strip(), args.version.strip()


def _signaled(root: Path, key: str, name: str, spec: MessagesSpec) -> list[dict[str, str]]:
    """Ce qui reste signalé dans la version écrite (jamais bloquant : un canal encore sans
    message…), avec le message qui dit quoi faire."""
    contract = read_contract(root, key)
    if contract is None or contract.version(name) is None:
        return []
    rank = [v.ref for v in contract.versions].index(name)
    path = contract_path(contract, MANIFEST_NAME)
    return [
        {"code": p.code, "detail": p.detail, "message": contract_message(p.code, p.detail)}
        for p in spec_problems(spec, path, rank, name)
    ]


async def create_messages_contract_version(
    ctx: PrimitiveContext, args: CreateMessagesVersionArgs
) -> dict[str, Any]:
    key, name = _names(args)

    def create(root: Path) -> dict[str, Any]:
        contract = create_messages_version(
            root, key, name, technology=args.technology.strip(), now=_now()
        )
        return {"contract": key, "version": name, "versions": [v.ref for v in contract.versions]}

    return await _write(ctx, args, f"crée la version {name} du contrat {key}", create)


async def write_messages_contract(
    ctx: PrimitiveContext, args: WriteMessagesContractArgs
) -> dict[str, Any]:
    """Change la technologie (si donnée), puis ajoute ou remplace des canaux entiers de la
    dernière version ; ce qui n'est pas cité est gardé. Contrôles de l'écran sur la version
    obtenue : le premier problème bloquant refuse tout l'appel, rien n'est écrit. Le même
    appel rejoué ne change rien."""
    key, name = _names(args)
    given = spec_from_mapping({"channels": [c.model_dump(by_alias=True) for c in args.channels]})
    technology = args.technology.strip()

    def change(spec: MessagesSpec) -> MessagesSpec:
        if technology:
            spec = set_technology(spec, technology)
        for channel in given.channels:
            spec = put_channel(spec, channel, keep_messages=False)
        return spec

    def write(root: Path) -> dict[str, Any]:
        twice = sorted(n for n, c in Counter(c.name for c in given.channels).items() if c > 1)
        if twice:
            raise ContractError("contract_messages_duplicate", twice[0])
        _contract, spec = update_messages(root, key, name, change, now=_now())
        if args.note is not None:
            set_messages_version_note(root, key, name, args.note, now=_now())
        return {
            "contract": key,
            "version": name,
            "written": [c.name for c in given.channels],
            "problems": _signaled(root, key, name, spec),
        }

    return await _write(ctx, args, f"écrit le contrat de messages {key} ({name})", write)


async def remove_messages_contract_channels(
    ctx: PrimitiveContext, args: RemoveMessagesChannelsArgs
) -> dict[str, Any]:
    """Retire des canaux (et leurs messages) de la dernière version ; un canal inconnu est
    refusé, rien n'est écrit."""
    key, name = _names(args)

    def change(spec: MessagesSpec) -> MessagesSpec:
        for channel in args.channels:
            spec = drop_channel(spec, channel.strip())
        return spec

    def remove(root: Path) -> dict[str, Any]:
        _contract, spec = update_messages(root, key, name, change, now=_now())
        return {"contract": key, "version": name, "problems": _signaled(root, key, name, spec)}

    return await _write(ctx, args, f"retire des canaux du contrat {key} ({name})", remove)
