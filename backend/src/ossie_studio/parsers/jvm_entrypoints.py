"""Points d'entrée Kotlin / Java (epic « Cartographie applicative dans raw », ticket
e34e5c29) : fonctions pures sur les annotations lues par le parseur `kotlin-java`.

- **HTTP** : méthodes d'une classe `@RestController` / `@Controller` portant
  `@GetMapping`, `@PostMapping`, `@PutMapping`, `@PatchMapping`, `@DeleteMapping`,
  ou `@RequestMapping(method = …)` ; route = `@RequestMapping` de la classe +
  chemin de la méthode. Un chemin qui n'est pas un texte littéral (constante,
  `${…}`) donne `route: null`. Un `@RequestMapping` de méthode sans `method` n'est
  pas retenu (le format exige un verbe). Un client Feign (interface sans
  `@RestController`) n'est pas un point d'entrée.
- **Tâche** : `@Scheduled`.
- **Message** : `@KafkaListener` (`topics`, `topicPattern`), `@RabbitListener`
  (`queues`) ; le sujet est lu quand c'est un texte littéral.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

MAPPINGS = {
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "PatchMapping": "PATCH",
    "DeleteMapping": "DELETE",
}
CONTROLLERS = frozenset({"RestController", "Controller"})
TASKS = frozenset({"Scheduled"})
LISTENERS = {"KafkaListener": ("topics", "topicPattern", "value"), "RabbitListener": ("queues",)}
_LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"')
_VERB = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b")
# Lecture d'un texte d'annotation par les constantes de la source.
Resolve = Callable[[str], str | None]


@dataclass(frozen=True)
class Annotation:
    """Une annotation et ses arguments **tels qu'écrits** (guillemets compris)."""

    name: str
    named: dict[str, str] = field(default_factory=dict)
    positional: tuple[str, ...] = ()

    def argument(self, *keys: str) -> str | None:
        """Le premier argument positionnel, sinon le premier argument nommé trouvé."""
        if self.positional:
            return self.positional[0]
        return next((self.named[k] for k in keys if k in self.named), None)


# Les échappements d'une seule lettre de Java et de Kotlin (`\s` : espace, Java 15).
_ESCAPES = {
    "b": "\b",
    "t": "\t",
    "n": "\n",
    "f": "\f",
    "r": "\r",
    "s": " ",
    '"': '"',
    "'": "'",
    "\\": "\\",
    "$": "$",
}
_HEX = frozenset("0123456789abcdefABCDEF")
_OCTAL = frozenset("01234567")


def _code_unit(text: str, backslash: int) -> tuple[int, int] | None:
    """(valeur, fin) de l'échappement `\\uXXXX` dont la barre est à `backslash` (Java
    admet plusieurs `u`), ou None s'il n'en est pas un complet."""
    end = backslash + 1
    while end < len(text) and text[end] == "u":
        end += 1
    digits = text[end : end + 4]
    if end == backslash + 1 or len(digits) < 4 or not _HEX.issuperset(digits):
        return None
    return int(digits, 16), end + 4


def unescape(text: str) -> str:
    """Le texte d'une chaîne Java ou Kotlin, échappements décodés.

    Caractère par caractère, sans passer par des octets : une lettre accentuée écrite
    telle quelle reste la même (`unicode_escape` lisait son UTF-8 comme du Latin-1, et
    `/café` devenait `/cafÃ©`, ticket 35f3d303). `\\uD83D\\uDE00` donne un seul
    caractère. Un échappement inconnu ou incomplet, ou une demi-paire isolée, est gardé
    tel qu'il est écrit : rien ne lève d'exception."""
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        follow = text[index + 1] if index + 1 < len(text) else ""
        if char != "\\" or not follow:
            out.append(char)
            index += 1
        elif follow in _ESCAPES:
            out.append(_ESCAPES[follow])
            index += 2
        elif follow == "u":
            index = _unicode(text, index, out)
        elif follow in _OCTAL:
            # Java : un à trois chiffres, au plus `\\377`.
            end = index + 2
            limit = index + (4 if follow in "0123" else 3)
            while end < min(limit, len(text)) and text[end] in _OCTAL:
                end += 1
            out.append(chr(int(text[index + 1 : end], 8)))
            index = end
        else:
            out.append(char)
            index += 1
    return "".join(out)


def _unicode(text: str, backslash: int, out: list[str]) -> int:
    """Ajoute à `out` l'échappement `\\u` dont la barre est à `backslash` ; rend la
    position qui le suit."""
    unit = _code_unit(text, backslash)
    if unit is None:
        out.append(text[backslash : backslash + 2])  # incomplet : gardé tel qu'écrit
        return backslash + 2
    value, end = unit
    if 0xD800 <= value < 0xDC00 and text.startswith("\\u", end):
        low = _code_unit(text, end)
        if low is not None and 0xDC00 <= low[0] < 0xE000:
            out.append(chr(0x10000 + ((value - 0xD800) << 10) + (low[0] - 0xDC00)))
            return low[1]
    if 0xD800 <= value < 0xE000:
        out.append(text[backslash:end])  # demi-paire isolée : gardée telle qu'écrite
    else:
        out.append(chr(value))
    return end


def literal(raw: str | None) -> str | None:
    """Le texte d'un argument s'il est littéral : `"/x"`, ou le premier élément de
    `{"/x", "/y"}` / `["/x"]`, échappements décodés (`"\\\\d"` donne `\\d`). None pour
    une constante ou une concaténation."""
    if raw is None:
        return None
    text = raw.strip()
    if text[:1] in "{[":
        text = text[1:-1].strip() if text[-1:] in "}]" else text[1:].strip()
        text = text.split(",", 1)[0].strip()
    match = _LITERAL.fullmatch(text)
    if not match:
        return None
    return unescape(match.group(1)) if "\\" in match.group(1) else match.group(1)


def _path(annotation: Annotation | None, resolve: Resolve | None = None) -> str | None:
    """Le chemin d'un mapping : "" s'il n'en donne pas, None s'il ne se lit pas (ni
    littéral, ni constante de la source lue par `resolve`)."""
    if annotation is None:
        return ""
    raw = annotation.argument("value", "path")
    if raw is None:
        return ""
    value = literal(raw)
    if value is None and resolve is not None:
        text = raw.strip()
        if text[:1] in "{[":
            text = text[1:-1].split(",", 1)[0] if text[-1:] in "}]" else text[1:]
        value = resolve(text)
    return None if value is None or "${" in value else value


def join_routes(base: str | None, path: str | None) -> str | None:
    if base is None or path is None:
        return None
    parts = [p.strip("/") for p in (base, path) if p.strip("/")]
    return "/" + "/".join(parts)


def entry_point(
    method: list[Annotation], owner: list[Annotation], resolve: Resolve | None = None
) -> dict[str, Any] | None:
    """Le point d'entrée d'une méthode (`method` : ses annotations ; `owner` :
    celles de sa classe), None si elle n'en est pas un. `resolve` lit un chemin écrit
    avec des constantes de la source (ticket 72995883)."""
    for annotation in method:
        if annotation.name in TASKS:
            return {"kind": "task"}
        if annotation.name in LISTENERS:
            topic = literal(annotation.argument(*LISTENERS[annotation.name]))
            return {"kind": "message", **({"topic": topic} if topic else {})}
    if not {a.name for a in owner} & CONTROLLERS:
        return None
    base = _path(next((a for a in owner if a.name == "RequestMapping"), None), resolve)
    for annotation in method:
        if annotation.name in MAPPINGS:
            verb: str | None = MAPPINGS[annotation.name]
        elif annotation.name == "RequestMapping":
            found = _VERB.search(annotation.named.get("method", ""))
            verb = found.group(1) if found else None
        else:
            continue
        if verb is None:
            continue
        route = join_routes(base, _path(annotation, resolve))
        return {"kind": "http", "verb": verb, "route": route}
    return None
