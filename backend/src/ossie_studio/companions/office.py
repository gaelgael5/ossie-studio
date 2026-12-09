"""Texte d'un fichier bureautique joint au compagnon (Gael, 08/12/2026 : « je voudrais
pouvoir uploader d'autres types de fichiers dans la conversation de l'agent. ppt, vtt,
pptx, markdown »).

Le moteur du compagnon ne reçoit que du texte : une présentation PowerPoint (.pptx) est
lue ici, diapositive par diapositive (titres, textes, notes de l'orateur), et le
compagnon reçoit ce texte à la place du fichier. Le .pptx est une archive ZIP de XML :
la bibliothèque standard suffit, aucune dépendance. L'ancien .ppt (binaire d'avant
2007) n'est pas lu (décision de Gael : pas de LibreOffice dans l'image) : refus nommé.

Garde-fous : taille du fichier reçu bornée, lecture des XML de l'archive bornée en
taille décompressée, XML sans DTD ni entité, et texte produit borné (une archive piégée
ne remplit pas la mémoire).
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
import zlib
from xml.etree import ElementTree

from defusedxml import DefusedXmlException  # type: ignore[import-untyped]
from defusedxml import ElementTree as SafeET

# Un .pptx porte ses images : il est bien plus lourd que son texte. Le texte extrait
# reste borné par le paramètre de la page « Paramètres », comme tout fichier joint.
PPTX_MAX_BYTES = 20 * 1024 * 1024
# XML lus dans l'archive, cumulés, décompressés.
_XML_MAX_BYTES = 50 * 1024 * 1024

_DRAWING = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
_SLIDE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")


class OfficeError(Exception):
    """Fichier illisible : archive invalide, trop lourde, ou sans diapositive."""


class PptxTextTooLarge(OfficeError):
    """Le texte extrait dépasse la borne des fichiers joints (ticket 0f44e233)."""


# Ce qu'une archive dont le répertoire central est sain peut lever à la lecture d'un
# membre abîmé (ticket dcfadc10) : CRC faux ou en-tête local invalide (BadZipFile), flux
# deflate corrompu (zlib.error), membre tronqué (EOFError), membre chiffré (RuntimeError
# « password required »), méthode de compression inconnue (NotImplementedError). Le
# fichier vient de la personne : c'est un refus nommé, pas une panne du serveur.
_DAMAGED_MEMBER = (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError)


class _Budget:
    def __init__(self, archive: zipfile.ZipFile) -> None:
        self.archive = archive
        self.left = _XML_MAX_BYTES

    def read(self, name: str) -> bytes | None:
        try:
            info = self.archive.getinfo(name)
        except KeyError:
            return None
        if info.file_size > self.left:
            raise OfficeError("too_large")
        self.left -= info.file_size
        try:
            return self.archive.read(name)
        except _DAMAGED_MEMBER:
            raise OfficeError("damaged") from None


def _xml(data: bytes) -> ElementTree.Element:
    """Un XML de l'archive, sans DTD (ticket 0f44e233) : la bibliothèque standard
    développe les entités internes, et le budget ne compte que la taille déclarée dans
    l'archive — 12 Ko de XML donnaient 8 Mo de texte, par fichier. Un .pptx légitime ne
    porte jamais de DOCTYPE : tout fichier qui en déclare un est refusé avant qu'aucune
    entité ne soit lue (relever le seuil d'expat n'y suffirait pas)."""
    try:
        root: ElementTree.Element = SafeET.fromstring(data, forbid_dtd=True)
    except (ElementTree.ParseError, DefusedXmlException):
        raise OfficeError("not_pptx") from None
    return root


def _paragraphs(xml: bytes) -> list[str]:
    root = _xml(xml)
    out = []
    for paragraph in root.iter(f"{_DRAWING}p"):
        text = "".join(t.text or "" for t in paragraph.iter(f"{_DRAWING}t")).strip()
        if text:
            out.append(text)
    return out


def _notes_name(budget: _Budget, slide: str) -> str | None:
    rels = budget.read(posixpath.join("ppt/slides/_rels", posixpath.basename(slide) + ".rels"))
    if rels is None:
        return None
    for rel in _xml(rels).iter(_REL):
        target = rel.get("Target", "")
        if "notesSlide" in target:
            return posixpath.normpath(posixpath.join("ppt/slides", target))
    return None


def _slide_block(budget: _Budget, number: int, name: str) -> str:
    lines = [f"## Slide {number}"]
    lines += _paragraphs(budget.read(name) or b"")
    notes = _notes_name(budget, name)
    spoken = _paragraphs(budget.read(notes) or b"") if notes else []
    # Les notes répètent souvent le numéro de la diapositive : écarté.
    spoken = [p for p in spoken if not p.isdigit()]
    if spoken:
        lines.append("Speaker notes: " + " ".join(spoken))
    return "\n".join(lines)


def pptx_text(raw: bytes, max_text_bytes: int | None = None) -> str:
    """Le texte d'une présentation : par diapositive, ses paragraphes puis ses notes.
    `max_text_bytes` : taille en UTF-8 au-delà de laquelle l'extraction s'arrête."""
    if len(raw) > PPTX_MAX_BYTES:
        raise OfficeError("too_large")
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise OfficeError("not_pptx") from None
    with archive:
        budget = _Budget(archive)
        slides = sorted(
            (int(m.group(1)), name) for name in archive.namelist() if (m := _SLIDE.match(name))
        )
        if not slides:
            raise OfficeError("not_pptx")
        blocks: list[str] = []
        size = 0
        for number, name in slides:
            block = _slide_block(budget, number, name)
            # Compté au fil des diapositives, séparateurs compris (même total que la
            # taille du texte rendu) : un texte réel trop lourd s'arrête au premier
            # dépassement au lieu d'être construit en entier puis refusé (ticket 0f44e233).
            size += len(block.encode("utf-8")) + (2 if blocks else 0)
            if max_text_bytes is not None and size > max_text_bytes:
                raise PptxTextTooLarge("text_too_large")
            blocks.append(block)
    return "\n\n".join(blocks)
