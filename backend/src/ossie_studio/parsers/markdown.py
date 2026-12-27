"""Plugin `markdown` : trouve les documents Markdown d'une source et les range
dans `raw/docs/`, avec un index.

Un document n'est **pas** un objet structuré : il n'est pas converti en JSON
Schema. Il est **recopié tel quel** sous `raw/docs/`, en conservant son chemin
relatif dans le dépôt, et décrit dans `raw/docs-index.yaml` : titre, sections,
**mentions** et ressources non copiées.

Les **mentions** sont les identifiants que le document cite dans son texte et ses
blocs de code (noms repérés tels quels). Le plugin ne sait pas si une mention
correspond à un vrai objet : il ne lit jamais la sortie d'un autre plugin. Le
rapprochement mention ↔ asset se fera plus tard, côté Curation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import yaml

from ossie_studio import linear_re
from ossie_studio.db.text import is_storable
from ossie_studio.parsers.base import (
    CIBLE_RAW,
    STATUT_ERREUR,
    STATUT_IGNORE,
    STATUT_INCHANGE,
    STATUT_TRAITE,
    OutputAction,
    PluginContext,
    PluginError,
    PluginParam,
    PluginResult,
    decode_error_detail,
    matches_globs,
)

MARKDOWN_PLUGIN_ID = "markdown"
MARKDOWN_PLUGIN_VERSION = "1.0"
DOCS_DIR = "docs"
DOCS_INDEX = "docs-index.yaml"
# Version 2 : clés en anglais (`title`, `resources`). La version 1 (`titre`,
# `ressources`) se relit en repli ; on réécrit toujours en version 2.
DOCS_INDEX_VERSION = 2
_GLOBS = ["**/*.md", "**/*.markdown"]
_DEFAULT_MAX_KB = 512
PARAM_MAX_KB = "taille_max_ko"

# Titres et blocs de code : motifs qui reviennent en arrière sur un fichier piégé (espaces
# au milieu d'un long titre, « ``` » répété sans fermeture). RE2, en temps linéaire
# (faille H6, ticket e4b892f0).
_H1 = linear_re.compile(r"^#\s+(.+?)\s*$", multi_line=True)
_HEADING = linear_re.compile(r"^#{2,6}\s+(.+?)\s*$", multi_line=True)
_FENCE = linear_re.compile(r"```.*?\n(.*?)```", dot_all=True)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{2,}")
# Les mots entiers d'un bloc de code, dont `_is_pascal` garde ceux en PascalCase : un motif
# qui cherchait ces noms directement revenait en arrière sur un bloc piégé (ticket
# 4c75c5fa). RE2, en temps linéaire ; `\w` y lit les lettres accentuées, comme avant.
_WORD = linear_re.compile(r"\w+", text_classes=True)
# La cible d'une image (`![…](cible)`) ou d'un lien (`[…](cible)`) : les deux vont dans
# la même liste. RE2 : `[` répété sans `]` faisait revenir `re` en arrière (faille H6).
_TARGET = linear_re.compile(r"\[[^\]]*\]\(([^)]+)\)")
_FOLLOWED_SCHEMES = ("http://", "https://", "mailto:", "#")


@dataclass
class DocEntry:
    path: str
    crc: str
    title: str
    sections: list[str] = field(default_factory=list)
    mentions: list[str] = field(default_factory=list)
    resources: list[str] = field(default_factory=list)

    def to_mapping(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "crc": self.crc,
            "title": self.title,
            "sections": list(self.sections),
            "mentions": list(self.mentions),
            "resources": list(self.resources),
        }


def parse_docs_index(text: str | None) -> dict[str, DocEntry]:
    data = yaml.safe_load(text) if text else None
    out: dict[str, DocEntry] = {}
    for row in (data or {}).get("documents", []) if isinstance(data, dict) else []:
        if not isinstance(row, dict):
            continue
        path = str(row.get("path", ""))
        out[path] = DocEntry(
            path=path,
            crc=str(row.get("crc", "")),
            title=str(row.get("title", row.get("titre", ""))),
            sections=[str(s) for s in row.get("sections") or []],
            mentions=[str(s) for s in row.get("mentions") or []],
            resources=[str(s) for s in row.get("resources", row.get("ressources")) or []],
        )
    return out


def dump_docs_index(entries: dict[str, DocEntry]) -> str:
    mapping = {
        "version": DOCS_INDEX_VERSION,
        "documents": [entries[p].to_mapping() for p in sorted(entries)],
    }
    return yaml.safe_dump(mapping, sort_keys=False, allow_unicode=True, default_flow_style=False)


def _title(path: str, text: str) -> str:
    match = _H1.search(text)
    if match:
        return str(match.group(1)).strip()
    return path.rsplit("/", 1)[-1]


def _is_pascal(word: str) -> bool:
    """Le mot est-il en PascalCase : lettres et chiffres sans accent, une majuscule en
    tête, au moins une minuscule (`Facture`, `LigneDeCommande2` ; ni `API`, ni `Ma_Classe`,
    ni `Élément`)."""
    return word.isascii() and word.isalnum() and word[0].isupper() and word != word.upper()


def _mentions(text: str) -> list[str]:
    """Identifiants cités : code inline qui ressemble à un identifiant, et noms
    PascalCase dans les blocs de code. Déterministe (trié, dédoublonné)."""
    found: set[str] = set()
    for code in _INLINE_CODE.findall(text):
        token = code.strip()
        if _IDENT.fullmatch(token):
            found.add(token)
    for block in _FENCE.findall(text):
        found.update(word for word in _WORD.findall(block) if _is_pascal(word))
    return sorted(found)


def _resources(text: str) -> list[str]:
    """Images et liens relatifs — non copiés, non suivis."""
    found: set[str] = set()
    for target in _TARGET.findall(text):
        ref = target.strip().split()[0] if target.strip() else ""
        if ref and not ref.lower().startswith(_FOLLOWED_SCHEMES):
            found.add(ref)
    return sorted(found)


def analyze_markdown(path: str, text: str, crc: str) -> DocEntry:
    return DocEntry(
        path=path,
        crc=crc,
        title=_title(path, text),
        sections=[m.strip() for m in _HEADING.findall(text)],
        mentions=_mentions(text),
        resources=_resources(text),
    )


def _drop_copy(result: PluginResult, prev: DocEntry | None, path: str) -> None:
    """Le document avait une copie dans `raw/docs/` (il était dans l'index précédent) et
    n'en a plus : elle part à cette collecte. C'est le cas d'un document devenu vide
    (décision de Gael, 22/11/2026) et d'un document en erreur, illisible ou trop gros
    (ticket C19) : sa copie ne correspond plus au fichier du dépôt, et, absent du nouvel
    index, plus rien ne la retirerait ensuite."""
    if prev is not None:
        result.deletes.append(f"{DOCS_DIR}/{path}")
        result.deleted += 1


class MarkdownPlugin:
    """Plugin de documentation : copie les `.md` dans `raw/docs/` et les indexe.
    Incrémental via `docs-index.yaml` (crc) ; ne retransforme que ce qui change."""

    id = MARKDOWN_PLUGIN_ID
    version = MARKDOWN_PLUGIN_VERSION
    label = "Documents Markdown"
    cible = CIBLE_RAW

    def globs(self) -> list[str]:
        return list(_GLOBS)

    def parameters(self) -> list[PluginParam]:
        return [
            PluginParam(
                slug=PARAM_MAX_KB,
                label="Taille maximale d'un document (Ko)",
                doc="Au-delà, le document est signalé et non copié.",
                type="int",
                default=str(_DEFAULT_MAX_KB),
            )
        ]

    def size_limit(self, params: dict[str, str]) -> int:
        """La taille au-delà de laquelle un document est refusé (`taille_max_ko`), en
        octets. La collecte ne charge pas un fichier plus gros (ticket B7)."""
        try:
            max_kb = int(params.get(PARAM_MAX_KB) or _DEFAULT_MAX_KB)
        except ValueError:
            max_kb = _DEFAULT_MAX_KB
        return max(1, max_kb) * 1024

    def run(self, context: PluginContext) -> PluginResult:
        max_bytes = self.size_limit(context.params)

        previous = parse_docs_index(context.raw.read_index(DOCS_INDEX))
        result = PluginResult()
        index: dict[str, DocEntry] = {}
        current = {f.path for f in context.files}

        for file in context.files:
            prev = previous.get(file.path)
            if prev is not None and prev.crc == file.crc and not context.force:
                index[file.path] = prev
                result.unchanged += 1
                result.statuses[file.path] = STATUT_INCHANGE
                continue
            # Un fichier refusé sur sa taille n'est pas remis : seule sa taille l'est.
            size = file.size if file.size is not None else len(context.contents[file.path])
            if size > max_bytes:
                size_kb = (size + 1023) // 1024
                result.errors.append(
                    PluginError(
                        source=file.path,
                        cause="too_large",
                        detail=f"{size_kb} KB > {max_bytes // 1024} KB ({PARAM_MAX_KB})",
                    )
                )
                result.statuses[file.path] = STATUT_ERREUR
                _drop_copy(result, prev, file.path)
                continue
            raw = context.contents[file.path]
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                result.errors.append(
                    PluginError(
                        source=file.path, cause="unreadable", detail=decode_error_detail(exc)
                    )
                )
                result.statuses[file.path] = STATUT_ERREUR
                _drop_copy(result, prev, file.path)
                continue
            if not is_storable(text):
                # Un caractère nul est de l'UTF-8 valide, mais la base ne le range pas
                # (filtre commun `db/text.py`) : copié tel quel, il faisait refuser toute
                # l'inscription de la collecte (ticket D6). Ce n'est pas un document texte.
                offset = raw.find(b"\x00")
                result.errors.append(
                    PluginError(
                        source=file.path,
                        cause="unreadable",
                        detail=f"byte 0x00 at offset {offset} (NUL)",
                    )
                )
                result.statuses[file.path] = STATUT_ERREUR
                _drop_copy(result, prev, file.path)
                continue
            if not text.strip():
                # Un document vide n'apprend rien : on ne le traite pas, sans
                # erreur (décision de Gael, 22/11/2026). S'il avait du contenu à
                # la collecte précédente, sa copie dans raw/docs/ part avec lui.
                result.statuses[file.path] = STATUT_IGNORE
                _drop_copy(result, prev, file.path)
                continue
            index[file.path] = analyze_markdown(file.path, text, file.crc)
            result.writes.append(OutputAction(path=f"{DOCS_DIR}/{file.path}", content=text))
            result.statuses[file.path] = STATUT_TRAITE
            if prev is None:
                result.added += 1
            else:
                result.modified += 1
            result.read += 1

        for path in previous:
            if path not in current:
                result.deletes.append(f"{DOCS_DIR}/{path}")
                result.deleted += 1

        result.retained = len(index)
        result.writes.append(OutputAction(path=DOCS_INDEX, content=dump_docs_index(index)))
        return result

    def handles(self, path: str) -> bool:
        return matches_globs(_GLOBS, path)
