"""Contrat de messages (MOM) : le contenu d'une version, son format YAML et ses contrôles
(ticket docflow 49e90b62, « Format Messages (MOM) »).

Gael, 17/12/2026 : « j'ai besoin de pouvoir ajouter des contrats mom types (kafka, RabbitMq,
mqtt, ...) il ont comme pour la partie fichier la particularité d'être une enveloppe dans
laquelle on passe un payload qui obéit à un contrat » ; « je voudrais que l'utilisateur
puisse maîtriser la technologie, en choisissant le type ».

Un contrat de messages (format `messages` de `contrats/format.py`) s'écrit dans Ossie comme
un contrat de fichiers (`files_model.py`, le modèle suivi) : chaque version a son contenu
complet dans un fichier à elle, seules les anciennes versions sont figées.

```
contrats/<domaine>.<clé>.<version>.messages.yaml
```

Le contenu (clés en anglais, comme tout fichier qu'Ossie écrit dans le dépôt ; les valeurs
restent celles saisies) :

```yaml
technology: kafka                # kafka | rabbitmq | mqtt | other
channels:
- name: commandes-passees        # unique dans la version
  description: …
  envelope:                      # seuls les champs de la technologie
    topic: boutique.commandes    # kafka, mqtt (jokers + et # admis en mqtt)
    key: Numéro de la commande   # kafka : ce que porte la clé du message
    exchange: boutique           # rabbitmq
    exchange_type: topic         # rabbitmq : direct | topic | fanout | headers
    routing_key: commande.*      # rabbitmq
    queue: commandes             # rabbitmq
    qos: 1                       # mqtt : 0 | 1 | 2
    retain: false                # mqtt
    headers:                     # kafka, rabbitmq, other
    - name: correlation-id
      description: …
      required: true
  messages:
  - name: CommandePassee         # unique dans le canal
    description: …
    payload:
      format: json-schema        # seule valeur pour l'instant
      schema: |                  # le texte tel que saisi (YAML ou JSON), jamais réécrit
        {"type": "object", …}
```

Décisions reportées ici :

- **le schéma est gardé tel qu'il a été saisi**, en texte : ni clés triées, ni JSON réécrit
  en YAML. Il est lu (YAML ou JSON) seulement pour être contrôlé et montré ;
- un schéma qui ne se lit pas, ou qui n'est pas un objet, est refusé à l'écriture ;
- les champs d'enveloppe dépendent de la technologie : une écriture ne garde que ceux de
  la technologie (`for_technology`) ; changer de technologie retire les autres, ce que
  l'écran fait confirmer. Un champ d'une autre technologie écrit à la main est signalé ;
- une version sans canal, un canal sans message, un message sans schéma sont **signalés**,
  jamais bloquants : on les écrit pas à pas (`SIGNALED`).

Ce module ne dépend pas de `contrats/format.py` (qui l'importe pour contrôler les
versions) ; les écritures sont dans `contrats/messages.py`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from typing import Any

import yaml

from ossie_studio.problems import Problem
from ossie_studio.referentiels.model import dump_model

KAFKA = "kafka"
RABBITMQ = "rabbitmq"
MQTT = "mqtt"
OTHER = "other"
TECHNOLOGIES = (KAFKA, RABBITMQ, MQTT, OTHER)
EXCHANGE_TYPES = ("direct", "topic", "fanout", "headers")
QOS_LEVELS = (0, 1, 2)
# Le format du contenu d'un payload : une seule valeur pour l'instant (Avro, Protobuf… hors
# du ticket). Le texte du schéma peut être en YAML ou en JSON.
JSON_SCHEMA = "json-schema"
PAYLOAD_FORMATS = (JSON_SCHEMA,)

# Les champs d'enveloppe de chaque technologie (hors nom et description du canal).
ENVELOPE_FIELDS: dict[str, tuple[str, ...]] = {
    KAFKA: ("topic", "key", "headers"),
    RABBITMQ: ("exchange", "exchange_type", "routing_key", "queue", "headers"),
    MQTT: ("topic", "qos", "retain"),
    OTHER: ("headers",),
}

# Signalés, jamais bloquants : une version, un canal ou un message s'écrivent pas à pas.
SIGNALED = frozenset(
    {
        "contract_messages_no_channel",
        "contract_messages_channel_no_message",
        "contract_messages_schema_missing",
        "contract_messages_destination_missing",
        "contract_messages_envelope_field_unused",
    }
)


# --- Modèle -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Header:
    name: str
    description: str = ""
    required: bool = False

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name}
        if self.description:
            out["description"] = self.description
        out["required"] = self.required
        return out


@dataclass(frozen=True)
class Envelope:
    """Les champs d'enveloppe d'un canal. Tous existent ici ; seuls ceux de la technologie
    sont écrits par l'écran et les primitives (`for_technology`). `qos` : None si non dit ;
    une valeur hors de 0, 1, 2 (ou pas un entier) est lue -1, signalée."""

    topic: str = ""
    key: str = ""
    exchange: str = ""
    exchange_type: str = ""
    routing_key: str = ""
    queue: str = ""
    qos: int | None = None
    retain: bool = False
    headers: tuple[Header, ...] = ()

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name in ("topic", "key", "exchange", "exchange_type", "routing_key", "queue"):
            if getattr(self, name):
                out[name] = getattr(self, name)
        if self.qos is not None:
            out["qos"] = self.qos
        if self.retain:
            out["retain"] = True
        if self.headers:
            out["headers"] = [h.mapping() for h in self.headers]
        return out

    def used_fields(self) -> list[str]:
        """Les champs renseignés, dans l'ordre du YAML."""
        return list(self.mapping())

    def for_technology(self, technology: str) -> Envelope:
        """La même enveloppe, sans les champs qui ne s'appliquent pas à la technologie."""
        kept = set(ENVELOPE_FIELDS.get(technology, ()))
        defaults = Envelope()
        return replace(
            self,
            **{name: getattr(defaults, name) for name in ENVELOPE_FIELDS_ALL if name not in kept},
        )


ENVELOPE_FIELDS_ALL = (
    "topic", "key", "exchange", "exchange_type", "routing_key", "queue", "qos", "retain",
    "headers",
)  # fmt: skip


@dataclass(frozen=True)
class Payload:
    """Le payload d'un message : le format de son contenu et le texte du schéma, tel que
    saisi (vide : pas encore de schéma)."""

    format: str = JSON_SCHEMA
    schema: str = ""

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"format": self.format}
        if self.schema:
            out["schema"] = self.schema
        return out


@dataclass(frozen=True)
class Message:
    name: str
    description: str = ""
    payload: Payload = Payload()

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name}
        if self.description:
            out["description"] = self.description
        out["payload"] = self.payload.mapping()
        return out


@dataclass(frozen=True)
class Channel:
    name: str
    description: str = ""
    envelope: Envelope = Envelope()
    messages: tuple[Message, ...] = ()

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name}
        if self.description:
            out["description"] = self.description
        out["envelope"] = self.envelope.mapping()
        out["messages"] = [m.mapping() for m in self.messages]
        return out

    def message(self, name: str) -> Message | None:
        return next((m for m in self.messages if m.name == name), None)


@dataclass(frozen=True)
class MessagesSpec:
    """Le contenu complet d'une version d'un contrat de messages."""

    technology: str = ""
    channels: tuple[Channel, ...] = ()

    def mapping(self) -> dict[str, Any]:
        return {
            "technology": self.technology,
            "channels": [c.mapping() for c in self.channels],
        }

    def channel(self, name: str) -> Channel | None:
        return next((c for c in self.channels if c.name == name), None)


class MessagesUnreadable(Exception):
    """Le contenu d'une version ne se lit pas (YAML illisible, ou pas un objet)."""


# --- Lecture et écriture du YAML --------------------------------------------------------


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _rows(value: Any) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _qos(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value in QOS_LEVELS:
        return value
    return -1


def _parse_envelope(value: Any) -> Envelope:
    data = value if isinstance(value, dict) else {}
    return Envelope(
        topic=_text(data.get("topic")),
        key=_text(data.get("key")),
        exchange=_text(data.get("exchange")),
        exchange_type=_text(data.get("exchange_type")),
        routing_key=_text(data.get("routing_key")),
        queue=_text(data.get("queue")),
        qos=_qos(data.get("qos")),
        retain=data.get("retain") is True,
        headers=tuple(
            Header(
                name=_text(h.get("name")),
                description=_text(h.get("description")),
                required=h.get("required") is True,
            )
            for h in _rows(data.get("headers"))
        ),
    )


def _parse_message(row: dict[str, Any]) -> Message:
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    return Message(
        name=_text(row.get("name")),
        description=_text(row.get("description")),
        payload=Payload(
            format=_text(payload.get("format")) or JSON_SCHEMA,
            schema=_text(payload.get("schema")),
        ),
    )


def spec_from_mapping(data: dict[str, Any]) -> MessagesSpec:
    """Le contenu d'une version depuis sa forme YAML déjà chargée, sans le contrôler : ce
    que `parse_messages` lit, et ce qu'un agent écrit par les primitives MCP."""
    return MessagesSpec(
        technology=_text(data.get("technology")),
        channels=tuple(
            Channel(
                name=_text(row.get("name")),
                description=_text(row.get("description")),
                envelope=_parse_envelope(row.get("envelope")),
                messages=tuple(_parse_message(m) for m in _rows(row.get("messages"))),
            )
            for row in _rows(data.get("channels"))
        ),
    )


def parse_messages(text: str) -> MessagesSpec:
    """Le contenu d'une version, lu sans le contrôler (`spec_problems`). Un texte vide est
    une version vide. Lève MessagesUnreadable pour un YAML illisible ou qui n'est pas un
    objet."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise MessagesUnreadable(str(exc).splitlines()[0]) from None
    if data is None:
        return MessagesSpec()
    if not isinstance(data, dict):
        raise MessagesUnreadable("objet attendu")
    return spec_from_mapping(data)


def dump_messages(spec: MessagesSpec) -> str:
    """Le YAML du contenu d'une version : même contenu, mêmes octets. Un schéma sur plusieurs
    lignes est écrit en bloc littéral, octet pour octet (`dump_model`)."""
    return dump_model(spec.mapping())


# --- Le schéma d'un payload -----------------------------------------------------------------


class SchemaUnreadable(Exception):
    """Un schéma qui ne se lit pas (`code` : illisible ou pas un objet), avec la raison."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(code)
        self.code = code
        self.reason = reason


def read_schema(text: str) -> dict[str, Any]:
    """Le schéma lu depuis son texte, JSON ou YAML. Un texte qui commence par `{` est lu en
    JSON d'abord : un JSON indenté par des tabulations n'est pas du YAML valide, et le message
    d'erreur de JSON dit mieux où est la faute. Lève SchemaUnreadable."""
    stripped = text.strip()
    if stripped.startswith(("{", "[")):
        try:
            data = json.loads(stripped)
        except ValueError as exc:
            data = _yaml_or_raise(text, f"JSON : {exc}")
    else:
        data = _yaml_or_raise(text, "")
    if not isinstance(data, dict):
        raise SchemaUnreadable("contract_messages_schema_not_object", type(data).__name__)
    return data


def _yaml_or_raise(text: str, json_reason: str) -> Any:
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        reason = json_reason or f"YAML : {' '.join(str(exc).split())}"
        raise SchemaUnreadable("contract_messages_schema_unreadable", reason[:300]) from None


# --- Contrôles à la lecture ----------------------------------------------------------------

# Un sujet MQTT : des niveaux séparés par `/` ; `+` occupe un niveau entier, `#` est seul
# sur le dernier niveau (spécification MQTT 3.1.1, § 4.7).
_MQTT_LEVEL = re.compile(r"^(?:\+|#|[^+#]*)$")


def is_valid_mqtt_topic(topic: str) -> bool:
    if not topic or "\x00" in topic:
        return False
    levels = topic.split("/")
    if any(not _MQTT_LEVEL.fullmatch(level) for level in levels):
        return False
    return all(level != "#" for level in levels[:-1])


class _Checker:
    """Accumule les problèmes d'une version : `detail` commence par le nom de la version,
    `field` désigne l'élément (`versions[0].channels[1].messages[0]`)."""

    def __init__(self, path: str, rank: int, version: str) -> None:
        self.path, self.rank, self.version = path, rank, version
        self.out: list[Problem] = []

    def add(self, code: str, label: str, where: str) -> None:
        detail = f"{self.version} · {label}" if label else self.version
        self.out.append(
            Problem(self.path, code, detail, self.rank, f"versions[{self.rank}]{where}")
        )


def _check_envelope(check: _Checker, technology: str, channel: Channel, where: str) -> None:
    envelope, label = channel.envelope, channel.name
    allowed = ENVELOPE_FIELDS.get(technology, ())
    for name in envelope.used_fields():
        if name not in allowed:
            check.add("contract_messages_envelope_field_unused", f"{label} · {name}", where)
    if technology in (KAFKA, MQTT) and not envelope.topic.strip():
        check.add("contract_messages_destination_missing", f"{label} · topic", where)
    if technology == MQTT and envelope.topic.strip() and not is_valid_mqtt_topic(envelope.topic):
        check.add("contract_messages_topic_invalid", f"{label} · {envelope.topic}", where)
    if envelope.exchange_type and envelope.exchange_type not in EXCHANGE_TYPES:
        check.add("contract_messages_exchange_type_unknown",
                  f"{label} · {envelope.exchange_type}", where)  # fmt: skip
    if envelope.qos == -1:
        check.add("contract_messages_qos_invalid", label, where)
    seen: set[str] = set()
    for rank, header in enumerate(envelope.headers):
        at = f"{where}.headers[{rank}]"
        if not header.name.strip():
            check.add("contract_messages_name_missing", f"{label} · #{rank + 1}", at)
        elif header.name in seen:
            check.add("contract_messages_duplicate", f"{label} · {header.name}", at)
        seen.add(header.name)


def _check_message(check: _Checker, channel: Channel, message: Message, where: str) -> None:
    label = f"{channel.name} · {message.name}"
    payload = message.payload
    if payload.format not in PAYLOAD_FORMATS:
        check.add("contract_messages_payload_format_unknown", f"{label} · {payload.format}",
                  f"{where}.payload")  # fmt: skip
        return
    if not payload.schema.strip():
        check.add("contract_messages_schema_missing", label, f"{where}.payload")
        return
    try:
        read_schema(payload.schema)
    except SchemaUnreadable as exc:
        check.add(exc.code, f"{label} · {exc.reason}", f"{where}.payload")


def spec_problems(spec: MessagesSpec, path: str, rank: int, version: str) -> list[Problem]:
    """Les problèmes du contenu d'une version (la `rank`-ième du manifeste `path`), chacun
    avec l'élément en cause ; signalés, jamais supprimés. Seuls ceux de `SIGNALED` ne
    bloquent pas une écriture."""
    check = _Checker(path, rank, version)
    if spec.technology not in TECHNOLOGIES:
        check.add("contract_messages_technology_unknown", spec.technology, ".technology")
    if not spec.channels:
        check.add("contract_messages_no_channel", "", ".channels")
    seen: set[str] = set()
    for at, channel in enumerate(spec.channels):
        where = f".channels[{at}]"
        if not channel.name.strip():
            check.add("contract_messages_name_missing", f"#{at + 1}", where)
            continue
        if channel.name in seen:
            check.add("contract_messages_duplicate", channel.name, where)
            continue
        seen.add(channel.name)
        if spec.technology in TECHNOLOGIES:
            _check_envelope(check, spec.technology, channel, f"{where}.envelope")
        if not channel.messages:
            check.add("contract_messages_channel_no_message", channel.name, f"{where}.messages")
        names: set[str] = set()
        for rank_message, message in enumerate(channel.messages):
            at_message = f"{where}.messages[{rank_message}]"
            if not message.name.strip():
                check.add("contract_messages_name_missing",
                          f"{channel.name} · #{rank_message + 1}", at_message)  # fmt: skip
                continue
            if message.name in names:
                check.add("contract_messages_duplicate", f"{channel.name} · {message.name}",
                          at_message)  # fmt: skip
                continue
            names.add(message.name)
            _check_message(check, channel, message, at_message)
    return check.out
