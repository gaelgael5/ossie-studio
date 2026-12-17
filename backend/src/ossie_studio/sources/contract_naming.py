"""Nommage des contrats d'une source (ticket docflow 02db8d37, epic 88e9bd66).

Gael, 17/12/2026 : « dans le paramétrage de la source [...] un paramétrage permettant de
calculer automatiquement un nom de contrat ». Les noms proposés à l'exposition reprenaient
tout le chemin du fichier : trop longs, à retoucher un par un, et un nom retouché ne
retrouvait plus le contrat existant à l'exposition suivante.

La règle (facultative) vit dans le manifeste de la source (`contract_naming`) : un gabarit
à variables et des mots à retirer. Le calcul est **une seule fonction serveur**
(`propose`), pour que l'aperçu de l'onglet, l'exposition (ticket 1ffc4aab) et le MCP
donnent le même nom et la même clé ; la règle d'une source pourra venir d'un préréglage
(ticket 369cfbd2) sans changer ce calcul.

Module pur (ni base ni fichiers) : testable sans banc.
"""

from __future__ import annotations

import posixpath
import re
import unicodedata
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ossie_studio.parsers.contract_copies import COPY_KINDS
from ossie_studio.slugs import SLUG_MAX_LENGTH, slug_letters, slugify
from ossie_studio.sources.code_contracts import CODE_CONTRACT_SUFFIX

if TYPE_CHECKING:  # le manifeste importe ce module : pas d'import à l'exécution
    from ossie_studio.sources.manifest import SourceManifest

# Variables du gabarit, en français comme l'écran qui les montre (ticket 02db8d37).
VAR_TITLE = "titre"
VAR_FILE = "fichier"
VAR_SOURCE = "source"
VAR_FOLDER = "dossier"
_FOLDER = re.compile(r"dossier:([1-9][0-9]{0,2})")
_RULE_KEYS = {"template", "remove_words"}

# Suffixes fixes que la collecte ajoute au nom d'un contrat (copie intégrale par format,
# contrat reconstruit depuis le code) : les mêmes que `collectedFile` de
# `frontend/src/pages/RawContractPage.tsx`, du plus long au plus court pour qu'un suffixe
# n'en masque pas un autre.
_COLLECT_SUFFIXES = sorted(
    {
        *(k.name for k in COPY_KINDS.values() if not k.keep_suffixes),
        *(f"{k.name}{s}" for k in COPY_KINDS.values() for s in k.keep_suffixes),
        CODE_CONTRACT_SUFFIX[1:],
    },
    key=len,
    reverse=True,
)
# Marqueur de version en fin de radical (`-v1.0`, `_v3.1`, `.v1`) : Gael ne veut pas de
# version dans le nom d'un contrat (15/12/2026, ticket 5ae20732) ; même motif que
# `VERSION_MARK` de `frontend/src/contrats/Exposure.tsx`.
_VERSION_MARK = re.compile(r"[-_.]v\d+(?:[._-]\d+)*$", re.IGNORECASE)
_FILE_EXTENSION = re.compile(r"\.(ya?ml|json)$", re.IGNORECASE)
_EXTENSION = re.compile(r"\.[^./]+$")
# Un mot : une suite de lettres ou de chiffres (toutes écritures) ; tout le reste sépare,
# dont `-`, `_` et `.` demandés par le ticket.
_WORD_CHUNK = re.compile(r"[^\W_]+")


@dataclass(frozen=True)
class NamingRule:
    """La règle de nommage d'une source : gabarit et mots à retirer."""

    template: str
    remove_words: tuple[str, ...] = ()

    def to_mapping(self) -> dict[str, Any]:
        mapping: dict[str, Any] = {"template": self.template}
        if self.remove_words:
            mapping["remove_words"] = list(self.remove_words)
        return mapping


@dataclass(frozen=True)
class NamingInput:
    """Ce que le calcul lit d'un contrat collecté.

    `collected_path` : le fichier collecté (sous raw), qui donne `{fichier}` ;
    `origin_path` : le fichier d'origine dans la source (pour un contrat reconstruit, le
    fichier de code de sa classe), qui donne `{dossier:n}`."""

    title: str
    collected_path: str
    origin_path: str
    source_label: str


@dataclass(frozen=True)
class Proposal:
    """Nom et clé proposés ; `by_rule` faux : repli sur la proposition d'avant la règle."""

    name: str
    key: str
    by_rule: bool


# --- La règle ----------------------------------------------------------------------------


def template_problem(template: str) -> str | None:
    """Le premier morceau fautif d'un gabarit (variable inconnue, accolade seule), ou None.
    Ticket : « variable inconnue ou mal écrite : refusée à l'enregistrement, message
    lisible » — le morceau rendu est montré tel que la personne l'a tapé."""
    pos = 0
    while True:
        opening, closing = template.find("{", pos), template.find("}", pos)
        if opening < 0 and closing < 0:
            return None
        if opening < 0 or 0 <= closing < opening:
            return "}"
        end = template.find("}", opening + 1)
        nested = template.find("{", opening + 1)
        if end < 0 or 0 <= nested < end:
            return template[opening : nested if 0 <= nested < end else len(template)]
        token = template[opening + 1 : end]
        if token not in (VAR_TITLE, VAR_FILE, VAR_SOURCE) and not _FOLDER.fullmatch(token):
            return template[opening : end + 1]
        pos = end + 1


def validate_naming(value: Any) -> list[str]:
    """Champs fautifs de la section `contract_naming` d'un manifeste (vide = valide)."""
    if value is None:
        return []
    if not isinstance(value, dict):
        return ["contract_naming_invalid"]
    errors = [f"unknown_key:contract_naming.{k}" for k in sorted(set(value) - _RULE_KEYS, key=str)]
    template = value.get("template", "")
    words = value.get("remove_words", [])
    if not isinstance(template, str):
        errors.append("contract_naming_invalid")
    elif template_problem(template) is not None:
        errors.append("contract_naming_template_invalid")
    if not isinstance(words, list) or any(not isinstance(w, str) for w in words):
        errors.append("contract_naming_words_invalid")
    return errors


def rule_from_mapping(value: Any) -> NamingRule | None:
    """La règle d'une section déjà validée. Gabarit vide : pas de règle (critère du
    ticket), même si des mots sont donnés — ils ne retireraient rien d'un nom absent."""
    if not isinstance(value, dict):
        return None
    template = str(value.get("template") or "").strip()
    if not template:
        return None
    words = (str(w).strip() for w in value.get("remove_words") or [])
    return NamingRule(template, tuple(w for w in words if w))


def effective_rule(manifest: SourceManifest | None) -> NamingRule | None:
    """La règle qui nomme les contrats d'une source, là où on l'applique (exposition à
    l'écran et par le MCP, ticket 1ffc4aab). Aujourd'hui la section `contract_naming` du
    manifeste ; une source pourra désigner un préréglage (ticket 369cfbd2) : seul ce point
    d'entrée suivra, les appelants n'ont pas à savoir d'où vient la règle. None : source
    sans manifeste lisible (hors de la vue) ou sans règle."""
    if manifest is None:
        return None
    return rule_from_mapping(manifest.contract_naming)


# --- Le calcul ---------------------------------------------------------------------------


def split_words(text: str) -> list[str]:
    """Les mots d'un texte : coupés aux séparateurs, puis aux bosses du CamelCase
    (`LivresRecommandesApiController` → Livres, Recommandes, Api, Controller). Un sigle
    reste entier (`APIController` → API, Controller) ; un chiffre reste avec ce qui le
    précède (`V2Controller` → V2, Controller)."""
    words: list[str] = []
    for chunk in _WORD_CHUNK.findall(unicodedata.normalize("NFC", text)):
        start = 0
        for i in range(1, len(chunk)):
            prev, cur = chunk[i - 1], chunk[i]
            nxt = chunk[i + 1] if i + 1 < len(chunk) else ""
            if cur.isupper() and (
                prev.islower() or prev.isdigit() or (prev.isupper() and nxt.islower())
            ):
                words.append(chunk[start:i])
                start = i
        words.append(chunk[start:])
    return words


def _without(words: list[str], removed: tuple[str, ...]) -> list[str]:
    """Retire les mots de la liste, mot entier, casse ignorée. Un mot composé de la liste
    (`ApiController`) retire la suite de mots qu'il forme (`Api Controller`) ; le plus
    long l'emporte, pour qu'`ApiController` ne laisse pas `Api` derrière `Controller`."""
    sequences = sorted(
        {tuple(w.casefold() for w in split_words(entry)) for entry in removed} - {()},
        key=len,
        reverse=True,
    )
    folded = [w.casefold() for w in words]
    kept: list[str] = []
    i = 0
    while i < len(words):
        match = next((s for s in sequences if tuple(folded[i : i + len(s)]) == s), None)
        if match is None:
            kept.append(words[i])
            i += 1
        else:
            i += len(match)
    return kept


def collected_stem(collected_path: str) -> str:
    """Le nom du fichier collecté sans suffixe de collecte (`collectedFile` de l'écran).
    Vide pour une copie nommée du seul suffixe (`contrat.full.openapi.yaml`)."""
    name = posixpath.basename(collected_path)
    for suffix in _COLLECT_SUFFIXES:
        if name == suffix:
            return ""
        if name.endswith(f".{suffix}"):
            return name[: -len(suffix) - 1]
    return name


def _file_variable(item: NamingInput) -> str:
    stem = collected_stem(item.collected_path)
    if not stem:
        # Copie nommée du seul suffixe : le radical est celui du fichier d'origine.
        # Décision prise ici (le ticket ne tranche pas) plutôt qu'un `{fichier}` vide.
        stem = _EXTENSION.sub("", posixpath.basename(item.origin_path))
    return _VERSION_MARK.sub("", stem) or stem


def _folder_variable(item: NamingInput, rank: int) -> str:
    """`dossier:1` : le dossier qui contient le fichier d'origine ; hors limites : vide."""
    folders = [p for p in item.origin_path.split("/")[:-1] if p]
    return folders[-rank] if rank <= len(folders) else ""


def _variable(item: NamingInput, token: str) -> str:
    if token == VAR_TITLE:
        return item.title
    if token == VAR_FILE:
        return _file_variable(item)
    if token == VAR_SOURCE:
        return item.source_label
    folder = _FOLDER.fullmatch(token)
    assert folder is not None  # gabarit validé à l'enregistrement
    return _folder_variable(item, int(folder.group(1)))


def computed_name(rule: NamingRule, item: NamingInput) -> str:
    """Le nom que donne la règle, en majuscules comme les noms proposés jusque-là ; vide
    si rien ne reste. Les mots ne sont retirés que des valeurs des variables : le texte
    fixe du gabarit (un préfixe comme `BOUTIQUE`) est écrit exprès, il reste tel quel."""
    words: list[str] = []
    pos = 0
    for match in re.finditer(r"\{([^{}]*)\}", rule.template):
        words += split_words(rule.template[pos : match.start()])
        words += _without(split_words(_variable(item, match.group(1))), rule.remove_words)
        pos = match.end()
    words += split_words(rule.template[pos:])
    return " ".join(words).upper()


def _fingerprint(text: str) -> str:
    """FNV-1a sur 32 bits en base 36 : la même empreinte que `fingerprint` de
    `frontend/src/contrats/Exposure.tsx` (texte déjà réduit à l'ASCII par le slug)."""
    value = 0x811C9DC5
    for char in text:
        value = ((value ^ ord(char)) * 0x01000193) & 0xFFFFFFFF
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while True:
        value, rest = divmod(value, 36)
        out = digits[rest] + out
        if value == 0:
            return out


def contract_key(text: str) -> str:
    """La clé d'un nom : son slug en majuscules. Au-delà de la longueur d'une clé, le
    début suivi d'une empreinte du tout (`fileKey` de l'écran, porté ici) : couper la fin
    donnait la même clé à des noms qui ne diffèrent qu'à la fin (Gael, 17/12/2026)."""
    letters = slug_letters(text).strip("-")
    if len(letters) <= SLUG_MAX_LENGTH:
        return letters.upper()
    print_ = _fingerprint(letters)
    head = letters[: SLUG_MAX_LENGTH - len(print_) - 1].rstrip("-")
    return f"{head}-{print_}".upper()


def _ctr_key(text: str) -> str:
    """`suggestedContratKey` de l'écran : `CTR-` et le slug en majuscules."""
    slug = slugify(text, fallback="")
    return f"CTR-{slug.upper()}" if slug else ""


def current_proposal(item: NamingInput) -> Proposal:
    """La proposition d'avant la règle (`exposeProposal` de l'écran et sa clé de repli),
    gardée telle quelle : une source sans règle propose ce qu'elle proposait."""
    name_of_file = posixpath.basename(item.collected_path)
    stem = collected_stem(item.collected_path)
    if not stem:
        name = item.title.strip()
        return Proposal(name, _ctr_key(name), by_rule=False)
    name = _ctr_key(_VERSION_MARK.sub("", stem) or stem).replace("-", " ")
    key = contract_key(_FILE_EXTENSION.sub("", name_of_file)) or _ctr_key(name)
    return Proposal(name, key, by_rule=False)


def propose(rule: NamingRule | None, item: NamingInput) -> Proposal:
    """Nom et clé d'un contrat collecté. Sans règle, ou si la règle ne laisse rien (nom
    ou clé vide), la proposition d'avant (critère du ticket : « nom vide après calcul →
    repli sur la proposition actuelle »)."""
    if rule is not None:
        name = computed_name(rule, item)
        key = contract_key(name)
        if name and key:
            return Proposal(name, key, by_rule=True)
    return current_proposal(item)


def duplicate_keys(proposals: list[Proposal]) -> set[str]:
    """Les clés données à plusieurs fichiers : ces fichiers tomberaient dans le même
    contrat (ticket 02db8d37, aperçu : « signalement des doublons »)."""
    seen: set[str] = set()
    twice: set[str] = set()
    for proposal in proposals:
        (twice if proposal.key in seen else seen).add(proposal.key)
    return twice
