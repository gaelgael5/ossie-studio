"""Conversation stockée d'une personne avec un compagnon (volet, ticket 39c6c26c).

Une conversation par espace (ticket b8198b6f, Gael 27/12/2026) : la personne, le compagnon
et l'espace la désignent ensemble. `space_id` None est la conversation d'une personne qui
n'a choisi aucun espace, faute d'en voir un ; elle ne se mêle à aucune autre.

Toujours lue et écrite pour une personne désignée par la session de l'IHM : aucune
fonction ne prend l'identifiant d'un autre compte venu de l'extérieur. L'espace, lui, vient
du navigateur : l'appelant vérifie que la personne le voit avant d'appeler ces fonctions.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

import asyncpg

from ossie_studio.companions import errors
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import CompanionEvent

# Reprise après redémarrage du serveur : le moteur a perdu le fil, on lui rend les
# derniers échanges en tête du premier message. Bornée pour ne pas envoyer une
# conversation entière au fournisseur ; au-delà, les plus anciens échanges sont omis
# (le compagnon le sait, il est prévenu dans l'en-tête de la reprise).
REPLAY_MAX_CHARS = 30_000

# Le lien d'un message vers son espace (migration 0155).
_SPACE_KEY = "companion_messages_space_id_fkey"
_SELECT = (
    "SELECT id, role, content, tools, error, created_at, attachments, unsent, reply_to, "
    "space_id FROM companion_messages "
)


@dataclass(frozen=True)
class SpaceScope:
    """Les conversations qu'un geste vise, parmi celles d'une personne avec un compagnon :
    celle d'un espace (`one`), ou celles de tous les espaces (`ALL_SPACES`). Un type plutôt
    qu'un identifiant facultatif : None désigne déjà la conversation sans espace choisi, et
    vider « tout » faute d'espace serait une perte sans retour."""

    every: bool
    space_id: uuid.UUID | None = None

    @classmethod
    def one(cls, space_id: uuid.UUID | None) -> SpaceScope:
        return cls(every=False, space_id=space_id)

    def covers(self, space_id: uuid.UUID | None) -> bool:
        return self.every or self.space_id == space_id


ALL_SPACES = SpaceScope(every=True)


@dataclass(frozen=True)
class StoredMessage:
    id: int
    role: str
    content: str
    tools: list[dict[str, object]]
    error: str | None
    created_at: datetime
    # Fichiers joints au message de la personne : nom et taille, jamais le contenu.
    attachments: list[dict[str, object]] = field(default_factory=list)
    # Jamais envoyé au moteur (retiré, refusé, abandonné) : montré, jamais rejoué.
    unsent: bool = False
    # Réponse du compagnon : le message de la personne auquel elle répond.
    reply_to: int | None = None
    # L'espace de la conversation ; None : aucun espace choisi.
    space_id: uuid.UUID | None = None

    def payload(self) -> dict[str, object]:
        return {
            "id": self.id,
            "role": self.role,
            "content": self.content,
            "tools": self.tools,
            "error": self.error,
            "created_at": self.created_at.isoformat(),
            "attachments": self.attachments,
            "unsent": self.unsent,
        }


def _json_list(value: object) -> list[dict[str, object]]:
    """Une colonne jsonb lue en liste. Le pool décode déjà le jsonb : une valeur écrite
    par `db_add_message` (texte JSON passé au codec) revient en texte à relire, mais une
    valeur posée par la base elle-même revient déjà en liste — c'est le cas de la valeur
    par défaut `[]` des messages antérieurs à la migration 0085, sur laquelle
    `json.loads` plantait (conversation impossible à ouvrir, 07/12/2026)."""
    decoded = json.loads(value) if isinstance(value, str | bytes) else value
    if not isinstance(decoded, list):
        raise ValueError("companion_messages : colonne jsonb qui n'est pas une liste")
    return decoded


async def db_list_messages(
    conn: asyncpg.Connection,
    user_id: uuid.UUID,
    companion_id: str,
    space_id: uuid.UUID | None,
) -> list[StoredMessage]:
    rows = await conn.fetch(
        _SELECT + "WHERE user_id = $1 AND companion_id = $2 "
        "AND space_id IS NOT DISTINCT FROM $3 ORDER BY id",
        user_id,
        companion_id,
        space_id,
    )
    return in_reply_order([_stored(r) for r in rows])


async def db_has_other_messages(
    conn: asyncpg.Connection,
    user_id: uuid.UUID,
    companion_id: str,
    space_id: uuid.UUID | None,
) -> bool:
    """La personne a-t-elle une autre conversation que celle-ci : dans un autre espace, même
    un espace qu'elle ne voit plus, ou avec un autre compagnon ? Changer de moteur ou de
    modèle les efface toutes (ticket b8198b6f, décision 2) : le volet doit le dire avant."""
    found: bool = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM companion_messages WHERE user_id = $1 "
        "AND NOT (companion_id = $2 AND space_id IS NOT DISTINCT FROM $3))",
        user_id,
        companion_id,
        space_id,
    )
    return found


def _stored(row: asyncpg.Record) -> StoredMessage:
    return StoredMessage(
        row["id"],
        row["role"],
        row["content"],
        _json_list(row["tools"]),
        row["error"],
        row["created_at"],
        _json_list(row["attachments"]),
        row["unsent"],
        row["reply_to"],
        row["space_id"],
    )


async def db_unsent_since(
    conn: asyncpg.Connection,
    user_id: uuid.UUID,
    companion_id: str,
    question_id: int,
    scope: SpaceScope,
) -> list[StoredMessage]:
    """Les messages jamais envoyés rangés depuis la question d'un tour (`question_id`), dans
    les conversations visées : les refus survenus pendant ce tour, chacun avec sa réponse
    vide. Ni la question ni sa réponse, même marquées jamais envoyées (tour abandonné)."""
    rows = await conn.fetch(
        _SELECT + "WHERE user_id = $1 AND companion_id = $2 AND id > $3 "
        "AND unsent AND reply_to IS DISTINCT FROM $3 "
        "AND ($4 OR space_id IS NOT DISTINCT FROM $5) ORDER BY id",
        user_id,
        companion_id,
        question_id,
        scope.every,
        scope.space_id,
    )
    return in_reply_order([_stored(r) for r in rows])


async def db_copy_messages(
    conn: asyncpg.Connection,
    user_id: uuid.UUID,
    companion_id: str,
    messages: Sequence[StoredMessage],
) -> None:
    """Récrit ces messages, dans cet ordre, à la fin de la conversation de `companion_id`
    dans l'espace de chacun, chaque réponse liée à la copie de sa question."""
    copies: dict[int, int] = {}
    for message in messages:
        question = message.reply_to
        copies[message.id] = await db_add_message(
            conn,
            user_id,
            companion_id,
            message.space_id,
            message.role,
            message.content,
            message.tools,
            message.error,
            message.attachments,
            unsent=message.unsent,
            reply_to=copies.get(question) if question is not None else None,
        )


def in_reply_order(messages: Sequence[StoredMessage]) -> list[StoredMessage]:
    """Les messages dans l'ordre d'écriture, chaque réponse juste après sa question
    (troisième tour de revue de Gael, 11/12/2026 : « une réponse doit toujours suivre
    directement la question à laquelle elle répond »). Un refus « file pleine » rangé
    pendant un tour vient ainsi après la réponse de ce tour, écrite plus tard. Une réponse
    dont la question n'est plus là (vidée entre-temps) garde sa place d'écriture."""
    questions = {message.id for message in messages if message.reply_to is None}
    answers: dict[int, list[StoredMessage]] = {}
    others: list[StoredMessage] = []
    for message in messages:
        if message.reply_to is not None and message.reply_to in questions:
            answers.setdefault(message.reply_to, []).append(message)
        else:
            others.append(message)
    ordered: list[StoredMessage] = []
    for message in others:
        ordered.append(message)
        ordered.extend(answers.get(message.id, ()))
    return ordered


async def db_add_message(
    conn: asyncpg.Connection,
    user_id: uuid.UUID,
    companion_id: str,
    space_id: uuid.UUID | None,
    role: str,
    content: str,
    tools: Sequence[dict[str, object]] = (),
    error: str | None = None,
    attachments: Sequence[dict[str, object]] = (),
    *,
    unsent: bool = False,
    reply_to: int | None = None,
) -> int:
    """Ajoute un message à la conversation de cet espace ; rend son identifiant.
    `reply_to` : pour une réponse, le message de la personne auquel elle répond
    (`in_reply_order`).

    L'espace a pu être supprimé depuis l'envoi — pendant l'attente dans la file, ou pendant
    la réponse : `SPACE_NOT_FOUND`, sans rien écrire. La transaction de l'appelant reste
    utilisable (point de reprise)."""
    try:
        async with conn.transaction():
            message_id: int = await conn.fetchval(
                "INSERT INTO companion_messages (user_id, companion_id, space_id, role, "
                "content, tools, error, attachments, unsent, reply_to) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) RETURNING id",
                user_id,
                companion_id,
                space_id,
                role,
                content,
                json.dumps(list(tools)),
                error,
                json.dumps(list(attachments)),
                unsent,
                reply_to,
            )
    except asyncpg.ForeignKeyViolationError as exc:
        if exc.constraint_name == _SPACE_KEY:
            raise CompanionError(errors.SPACE_NOT_FOUND) from exc
        raise
    return message_id


async def db_mark_unsent(conn: asyncpg.Connection, message_id: int) -> None:
    """Le message, écrit au début de son tour, n'a finalement jamais atteint le moteur
    (session fermée entre-temps) : il n'est plus rejoué."""
    await conn.execute("UPDATE companion_messages SET unsent = true WHERE id = $1", message_id)


async def db_clear_messages(
    conn: asyncpg.Connection, user_id: uuid.UUID, companion_id: str, scope: SpaceScope
) -> None:
    await conn.execute(
        "DELETE FROM companion_messages WHERE user_id = $1 AND companion_id = $2 "
        "AND ($3 OR space_id IS NOT DISTINCT FROM $4)",
        user_id,
        companion_id,
        scope.every,
        scope.space_id,
    )


@dataclass
class ReplyRecorder:
    """Reconstitue la réponse à stocker à partir des fragments relayés au navigateur.

    Le moteur envoie des `delta` puis, pour chaque message terminé, un `message`
    complet qui fait foi ; un tour peut compter plusieurs messages (avant et après
    un appel d'outil)."""

    parts: list[str] = field(default_factory=list)
    pending: str = ""
    tools: list[dict[str, object]] = field(default_factory=list)
    _names: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    # Le tour a fini sans que son message atteigne le moteur (`CompanionEvent.undelivered`).
    undelivered: bool = False

    def add(self, event: CompanionEvent) -> None:
        if event.undelivered:
            self.undelivered = True
        if event.type == "delta" and event.text:
            self.pending += event.text
        elif event.type == "message" and event.text is not None:
            self.parts.append(event.text)
            self.pending = ""
        elif event.type == "tool_start" and event.tool:
            self._names[event.tool_call_id or event.tool] = event.tool
        elif event.type == "tool_end":
            name = self._names.get(event.tool_call_id or "", event.tool or "")
            self.tools.append({"tool": name, "success": bool(event.success)})
        elif event.type == "error":
            self.error = event.code

    @property
    def content(self) -> str:
        return "\n\n".join([*self.parts, *([self.pending] if self.pending else [])])


def replay_prefix(history: Sequence[StoredMessage]) -> str:
    """Les derniers échanges, à placer en tête du premier message d'une session neuve.

    Seulement ce que le moteur a réellement reçu, même en échec : un message jamais envoyé
    (retiré de la file, refusé, abandonné) et la réponse vide qui porte son erreur restent
    dans la conversation de la personne, mais ne sont pas rejoués (Gael, 11/12/2026)."""
    history = [message for message in history if not message.unsent]
    lines: list[str] = []
    size = 0
    for message in reversed(history):
        line = f"{'User' if message.role == 'user' else 'You'}: {message.content}"
        if message.attachments:
            # Le contenu des fichiers n'est pas gardé : le compagnon sait seulement qu'ils
            # avaient été joints, et peut demander de les joindre à nouveau.
            names = ", ".join(str(a.get("name", "")) for a in message.attachments)
            line += f"\n(attached files, content no longer available: {names})"
        if size + len(line) > REPLAY_MAX_CHARS:
            break
        lines.append(line)
        size += len(line)
    if not lines:
        return ""
    omitted = len(lines) < len(history)
    head = "Earlier messages of this conversation" + (" (oldest ones omitted)" if omitted else "")
    return f"[{head}:]\n" + "\n\n".join(reversed(lines)) + "\n[End of earlier messages.]\n\n"
