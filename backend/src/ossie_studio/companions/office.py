"""Texte d'un fichier bureautique joint au compagnon (Gael, 08/12/2026 : « je voudrais
pouvoir uploader d'autres types de fichiers dans la conversation de l'agent. ppt, vtt,
pptx, markdown »).

Le moteur du compagnon ne reçoit que du texte : une présentation PowerPoint (.pptx) est
lue ici, diapositive par diapositive (titres, textes, notes de l'orateur), et le
compagnon reçoit ce texte à la place du fichier. Le .pptx est une archive ZIP de XML :
la bibliothèque standard suffit, aucune dépendance. L'ancien .ppt (binaire d'avant
2007) n'est pas lu (décision de Gael : pas de LibreOffice dans l'image) : refus nommé.

Garde-fous : taille du fichier reçu bornée, et lecture des XML de l'archive bornée en
taille décompressée (une archive piégée ne remplit pas la mémoire).
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from xml.etree import ElementTree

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
        return self.archive.read(name)


def _paragraphs(xml: bytes) -> list[str]:
    root = ElementTree.fromstring(xml)  # noqa: S314 — pas d'entité externe en stdlib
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
    for rel in ElementTree.fromstring(rels).iter(_REL):  # noqa: S314
        target = rel.get("Target", "")
        if "notesSlide" in target:
            return posixpath.normpath(posixpath.join("ppt/slides", target))
    return None


def pptx_text(raw: bytes) -> str:
    """Le texte d'une présentation : par diapositive, ses paragraphes puis ses notes."""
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
        blocks = []
        try:
            for number, name in slides:
                lines = [f"## Slide {number}"]
                lines += _paragraphs(budget.read(name) or b"")
                notes = _notes_name(budget, name)
                spoken = _paragraphs(budget.read(notes) or b"") if notes else []
                # Les notes répètent souvent le numéro de la diapositive : écarté.
                spoken = [p for p in spoken if not p.isdigit()]
                if spoken:
                    lines.append("Speaker notes: " + " ".join(spoken))
                blocks.append("\n".join(lines))
        except ElementTree.ParseError:
            raise OfficeError("not_pptx") from None
    return "\n\n".join(blocks)
