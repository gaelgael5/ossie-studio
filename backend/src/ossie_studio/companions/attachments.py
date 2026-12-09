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

import base64
import binascii
import re
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.companions.office import OfficeError, PptxTextTooLarge, pptx_text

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
# Fichiers bureautiques (Gael, 08/12/2026) : le .pptx est lu, l'ancien .ppt refusé.
PPT_LEGACY = "companion_attachment_ppt_legacy"
UNREADABLE = "companion_attachment_unreadable"

# Les fichiers binaires dont le serveur sait tirer le texte, par extension.
BINARY_EXTENSIONS = frozenset({"pptx"})


class Attachment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Bornes vérifiées par `check`, pour un refus nommé (jamais une troncature).
    name: str
    content: str = Field(default="")
    # `base64` : un fichier binaire lu tel quel par le navigateur (.pptx), dont le texte
    # est tiré ici (`decode`) ; `text` : un fichier texte, envoyé comme tel.
    encoding: Literal["text", "base64"] = "text"


def extension(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def decode(
    attachments: Sequence[Attachment], max_bytes: int
) -> tuple[list[Attachment], str | None]:
    """Les fichiers en texte : un .pptx devient le texte de ses diapositives. Refus
    nommé (et liste vide) pour un .ppt, un binaire que le serveur ne sait pas lire, un
    .pptx illisible, ou dès que le texte cumulé dépasse `max_bytes`."""
    # Le nombre de fichiers avant tout décodage (ticket 0f44e233) : `check` ne passe
    # qu'après, et chaque .pptx décodé coûte de la mémoire et du temps.
    if len(attachments) > MAX_ATTACHMENTS:
        return [], TOO_MANY
    out: list[Attachment] = []
    for attachment in attachments:
        ext = extension(attachment.name)
        if ext == "ppt":
            return [], PPT_LEGACY
        if attachment.encoding == "text":
            out.append(attachment)
            continue
        if ext not in BINARY_EXTENSIONS:
            return [], NOT_TEXT
        # Le texte extrait est borné par ce qui reste de la borne cumulée du message : un
        # .pptx dont le texte la dépasse s'arrête là, sans être construit en entier.
        left = max_bytes - sum(size_of(a) for a in out)
        try:
            raw = base64.b64decode(attachment.content, validate=True)
            text = pptx_text(raw, max_text_bytes=max(left, 0))
        except PptxTextTooLarge:
            return [], TOO_LARGE
        except (binascii.Error, ValueError, OfficeError):
            return [], UNREADABLE
        out.append(Attachment(name=attachment.name, content=text))
    return out, None


def size_of(attachment: Attachment) -> int:
    return len(attachment.content.encode("utf-8"))


def check(attachments: Sequence[Attachment], max_bytes: int) -> str | None:
    """Le premier refus, ou None. La taille comptée est celle du texte en UTF-8, cumulée
    sur les fichiers du message : c'est ce qui part chez le fournisseur."""
    if len(attachments) > MAX_ATTACHMENTS:
        return TOO_MANY
    for attachment in attachments:
        # `fullmatch`, pas `match` (ticket 8ac28bd1, comme 9f2c134d) : le `$` accepte un
        # saut de ligne final, « rapport.pptx\n » passait malgré l'exclusion des contrôles.
        if not _NAME.fullmatch(attachment.name) or not attachment.name.strip():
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
