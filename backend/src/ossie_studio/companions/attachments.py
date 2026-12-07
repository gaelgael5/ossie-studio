"""Fichiers joints à un message au compagnon (demande de Gael du 07/12/2026 : « il faut
pouvoir uploader des fichiers pour que l'agent ait du contexte »).

Le navigateur lit le fichier et l'envoie comme texte avec le message : le compagnon le
reçoit en tête du message, entre deux bornes qui portent son nom. Seuls des fichiers
texte sont admis (CSV, JSON, YAML, SQL, Markdown, code…) : le moteur du compagnon ne
reçoit que du texte, et un binaire décodé en texte n'est que du bruit qui remplit sa
fenêtre de contexte.

Le contenu n'est jamais gardé en base : la conversation relue montre le nom et la taille
des fichiers, et le compagnon les garde dans sa session tant qu'elle vit.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

# Au-delà, l'envoi ressemble plus à un dépôt de fichiers qu'à du contexte pour une
# question ; la taille cumulée reste bornée par le paramètre de la page « Paramètres ».
MAX_ATTACHMENTS = 10
MAX_NAME_CHARS = 255

# Un nom de fichier tel que le navigateur le donne, sans chemin ni caractère de contrôle :
# il est recopié dans le message au compagnon et affiché dans la conversation.
_NAME = re.compile(r"^[^\x00-\x1f\x7f/\\]{1,255}$")

EMPTY = "companion_message_empty"
TOO_MANY = "companion_attachments_too_many"
TOO_LARGE = "companion_attachments_too_large"
NAME_INVALID = "companion_attachment_name_invalid"
NOT_TEXT = "companion_attachment_not_text"


class Attachment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Bornes vérifiées par `check`, pour un refus nommé (jamais une troncature).
    name: str
    content: str = Field(default="")


def size_of(attachment: Attachment) -> int:
    return len(attachment.content.encode("utf-8"))


def check(attachments: Sequence[Attachment], max_bytes: int) -> str | None:
    """Le premier refus, ou None. La taille comptée est celle du texte en UTF-8, cumulée
    sur les fichiers du message : c'est ce qui part chez le fournisseur."""
    if len(attachments) > MAX_ATTACHMENTS:
        return TOO_MANY
    for attachment in attachments:
        if not _NAME.match(attachment.name) or not attachment.name.strip():
            return NAME_INVALID
        # Un caractère nul n'apparaît pas dans un fichier texte : c'est un binaire que le
        # navigateur a lu comme du texte.
        if "\x00" in attachment.content:
            return NOT_TEXT
    if sum(size_of(a) for a in attachments) > max_bytes:
        return TOO_LARGE
    return None


def summary(attachments: Sequence[Attachment]) -> list[dict[str, object]]:
    """Ce qui est gardé en base et rendu à l'écran : le nom et la taille."""
    return [{"name": a.name, "size": size_of(a)} for a in attachments]


def prompt_block(attachments: Sequence[Attachment]) -> str:
    """Les fichiers tels que le compagnon les reçoit, avant le texte de la personne."""
    blocks = [
        f"----- BEGIN ATTACHED FILE: {a.name} -----\n{a.content}\n"
        f"----- END ATTACHED FILE: {a.name} -----"
        for a in attachments
    ]
    if not blocks:
        return ""
    head = "[The user attached these files to the message, as context:]"
    return head + "\n" + "\n\n".join(blocks) + "\n\n"
