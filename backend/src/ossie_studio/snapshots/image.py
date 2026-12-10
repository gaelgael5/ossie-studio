"""Contrôle de l'image d'un cliché reçue du navigateur (ticket 713ea657).

L'image est calculée dans le navigateur de la personne puis envoyée : le serveur ne lui fait
pas confiance. Elle sera servie sans compte, sur l'origine d'Ossie, et parfois ouverte
directement dans un onglet : un SVG piégé y exécuterait du code avec les droits d'Ossie.
Défense en profondeur, en deux couches : ce contrôle refuse à l'entrée ce qui pourrait agir
ou charger quoi que ce soit, et la route publique sert avec une politique de contenu stricte
(`api/snapshots.py`).

PNG : signature, structure en blocs (CRC compris) jusqu'à IEND sans rien après, et taille
égale au double du cadre. SVG : XML sans DTD ni entité, racine `svg`, rien hors de l'espace
de noms SVG, aucun élément actif (script, foreignObject, animations…), aucun attribut
`on*`, aucune référence extérieure (`href` vers autre chose qu'une ancre `#…` ou une image
`data:`, `url()` de même, `@import`), aucune instruction de traitement.
"""

from __future__ import annotations

import re
import zlib
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException  # type: ignore[import-untyped]
from defusedxml import ElementTree as SafeET

PNG = "png"
SVG = "svg"
FORMATS: tuple[str, ...] = (PNG, SVG)
CONTENT_TYPES: dict[str, str] = {PNG: "image/png", SVG: "image/svg+xml"}

# Tailles au plus : un PNG de 4800x4800 (cadre maximal) bien compressé tient largement ;
# un SVG de diagramme fait quelques centaines de Ko.
PNG_MAX_BYTES = 15 * 1024 * 1024
SVG_MAX_BYTES = 5 * 1024 * 1024

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_SVG_NS = "http://www.w3.org/2000/svg"
_XML_NS = "http://www.w3.org/XML/1998/namespace"
# Éléments qui exécutent, embarquent un autre document ou animent (une animation peut
# réécrire un `href` après le contrôle).
_FORBIDDEN_ELEMENTS = frozenset(
    {
        "script",
        "foreignObject",
        "iframe",
        "object",
        "embed",
        "audio",
        "video",
        "canvas",
        "animate",
        "animateMotion",
        "animateTransform",
        "animateColor",
        "set",
        "discard",
        "handler",
        "listener",
    }
)
# Images embarquées admises : données en base64 d'un format matriciel, ou une police
# embarquée par le composant. Jamais un SVG embarqué, ni une adresse.
_SAFE_DATA = re.compile(
    r"data:(image/(png|jpeg|gif|webp)|font/(woff2?|ttf|otf)|application/(font-woff|x-font-woff))"
    r";base64,",
    re.IGNORECASE,
)
_URL = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE | re.DOTALL)
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
# Échappements CSS (`\69` pour « i », `\@`) : décodés avant le contrôle, sinon
# `@\69mport` passerait pour autre chose qu'un `@import`.
_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})\s?|(.))", re.DOTALL)
_CSS_FORBIDDEN = ("@import", "expression(", "javascript:", "behavior:", "-moz-binding")
_DECLARATION = re.compile(r"^\s*<\?xml\s[^?]*\?>")


class ImageRefused(ValueError):
    """Image refusée ; `reason` dit pourquoi, sans rien recopier de son contenu."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ImageTooLarge(ImageRefused):
    def __init__(self, limit: int) -> None:
        super().__init__("too_large")
        self.limit = limit


def check_image(data: bytes, fmt: str, size: tuple[int, int]) -> None:
    """Lève ImageRefused si `data` n'est pas une image sûre du format `fmt` à la taille
    `size` (largeur, hauteur de l'image produite)."""
    if fmt == PNG:
        check_png(data, size)
    elif fmt == SVG:
        check_svg(data, size)
    else:
        raise ImageRefused("format")


# --- PNG ---------------------------------------------------------------------------------


def check_png(data: bytes, size: tuple[int, int]) -> None:
    if len(data) > PNG_MAX_BYTES:
        raise ImageTooLarge(PNG_MAX_BYTES)
    if not data.startswith(_PNG_SIGNATURE):
        raise ImageRefused("png_signature")
    pos = len(_PNG_SIGNATURE)
    first = True
    while True:
        if pos + 12 > len(data):
            raise ImageRefused("png_structure")
        length = int.from_bytes(data[pos : pos + 4], "big")
        kind = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > len(data):
            raise ImageRefused("png_structure")
        body = data[pos + 8 : pos + 8 + length]
        crc = int.from_bytes(data[pos + 8 + length : end], "big")
        if zlib.crc32(kind + body) != crc:
            raise ImageRefused("png_structure")
        if first:
            if kind != b"IHDR" or length != 13:
                raise ImageRefused("png_structure")
            width = int.from_bytes(body[0:4], "big")
            height = int.from_bytes(body[4:8], "big")
            if (width, height) != size:
                raise ImageRefused("size")
            first = False
        pos = end
        if kind == b"IEND":
            break
    # Rien après IEND : un fichier « polyglotte » n'a pas sa place derrière l'image.
    if pos != len(data):
        raise ImageRefused("png_structure")


# --- SVG ---------------------------------------------------------------------------------


def _local(tag: str) -> tuple[str, str]:
    if tag.startswith("{"):
        ns, _, name = tag[1:].partition("}")
        return ns, name
    return "", tag


def _safe_reference(value: str) -> bool:
    text = value.strip()
    return text.startswith("#") or bool(_SAFE_DATA.match(text))


def _unescape(match: re.Match[str]) -> str:
    code = match.group(1)
    if code is None:
        return match.group(2)
    value = int(code, 16)
    return chr(value) if 0 < value <= 0x10FFFF else "�"


def _check_css(text: str) -> None:
    lowered = _CSS_ESCAPE.sub(_unescape, _CSS_COMMENT.sub("", text)).lower()
    if any(word in lowered for word in _CSS_FORBIDDEN):
        raise ImageRefused("svg_style")
    for match in _URL.finditer(lowered):
        if not _safe_reference(match.group(2)):
            raise ImageRefused("svg_reference")
    # Un `url(` que l'expression n'a pas su lire (parenthèse manquante…) : refusé.
    if lowered.count("url(") != len(_URL.findall(lowered)):
        raise ImageRefused("svg_reference")


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    text = value.strip().removesuffix("px")
    try:
        return float(text)
    except ValueError:
        return None


def _check_element(element: Element) -> None:
    ns, name = _local(str(element.tag))
    if ns != _SVG_NS:
        raise ImageRefused("svg_element")
    if name in _FORBIDDEN_ELEMENTS:
        raise ImageRefused("svg_element")
    for key, value in element.attrib.items():
        attr_ns, attr = _local(key)
        if attr.lower().startswith("on"):
            raise ImageRefused("svg_handler")
        if attr_ns == _XML_NS and attr == "base":
            raise ImageRefused("svg_reference")
        if attr == "href" and not _safe_reference(value):
            raise ImageRefused("svg_reference")
        lowered = value.lower()
        if "javascript:" in lowered.replace(" ", "") or "url(" in lowered or attr == "style":
            _check_css(value)
    if name == "style":
        _check_css("".join(element.itertext()))


def check_svg(data: bytes, size: tuple[int, int]) -> None:
    if len(data) > SVG_MAX_BYTES:
        raise ImageTooLarge(SVG_MAX_BYTES)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ImageRefused("svg_encoding") from None
    body = _DECLARATION.sub("", text.removeprefix("﻿"), count=1)
    # Instruction de traitement (`<?xml-stylesheet …?>` charge une feuille extérieure) ou
    # DTD : refusées avant même la lecture.
    if "<?" in body or "<!DOCTYPE" in body.upper() or "<!ENTITY" in body.upper():
        raise ImageRefused("svg_structure")
    try:
        root = SafeET.fromstring(text, forbid_dtd=True)
    except (ParseError, DefusedXmlException, ValueError):
        raise ImageRefused("svg_structure") from None
    if _local(str(root.tag)) != (_SVG_NS, "svg"):
        raise ImageRefused("svg_structure")
    width, height = _number(root.get("width")), _number(root.get("height"))
    if width is None or height is None or (round(width), round(height)) != size:
        raise ImageRefused("size")
    for element in root.iter():
        _check_element(element)
