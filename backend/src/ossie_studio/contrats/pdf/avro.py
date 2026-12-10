"""La lecture facile d'un contrat Avro (ticket docflow c25b606e, epic « Diffuser un contrat
d'API — page publique et PDF »), dans la fiche, sur la page publique et dans le PDF.

Gael (9 décembre 2026, choix « b ») : la fiche d'un contrat Avro ne montrait que son JSON ;
le partenaire lit un document, pas du code source. Une seule vue (`avro_view`) sert les
trois : la fiche la reçoit en JSON, la page publique et le PDF la mettent en pages ici
(`avro_content`) avec les mêmes mots (`avroReadable.*` de `frontend/src/locales/fr.ts`).

La vue est tirée du lecteur Avro (`parsers/avro.py`), pour un protocole (`.avpr`) ou un
schéma (`.avsc`) :

- **la présentation** : le protocole ou le type principal, l'espace de noms, la
  documentation ;
- **les messages** d'un protocole, dans l'ordre du fichier : documentation, paramètres de
  la requête, type de la réponse, erreurs possibles, et s'il est sans réponse (`one-way`).
  Chacun porte son nom, celui des opérations du contrat et des schémas complémentaires.
  Un schéma `.avsc` n'a pas de messages : la section n'est pas montrée ;
- **les types nommés**, rangés par sorte puis par nom : enregistrements et erreurs (champs
  avec leur type, obligatoire ou facultatif, valeur par défaut, documentation, alias),
  énumérations (symboles, symbole par défaut), types fixes (taille) ;
- **les types écrits lisiblement** : une union avec `null` se lit « facultatif » suivi du
  type ; un tableau `array<…>`, une table `map<…>`, une autre union `A | B` (notation de
  l'IDL Avro) ; un type logique par son nom (`timestamp-millis`, `decimal(10, 2)`) et son
  sens en clair (« Horodatage… »). Un type nommé est cité par un lien vers sa
  description, si bien qu'un type qui se cite lui-même ne fait pas boucler le rendu ; un
  type cité mais absent du fichier garde son nom, sans lien, marqué « non décrit ».

La documentation (`doc`) est du texte : jamais interprétée comme du HTML, elle ne charge
rien.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from typing import Any, Literal, TypedDict

from ossie_studio.contrats.format import Contract, ContractError
from ossie_studio.contrats.pdf.api import (
    TypeText,
    api_reader,
    bullet_list,
    operation_schemas_html,
    required_html,
    schemas_of,
    text_html,
    type_html,
)
from ossie_studio.contrats.pdf.document import PdfContent
from ossie_studio.contrats.pdf.html import Html, esc, facts, join, mono, muted, table, tag
from ossie_studio.parsers.avro import (
    PRIMITIVES,
    AvroContract,
    Message,
    NamedType,
    full_name,
    read_contract,
)
from ossie_studio.parsers.base import ParserError

KINDS = ("record", "error", "enum", "fixed")
_NAME = re.compile(r"^[A-Za-z_][\w.-]*$")

# Les mots de l'écran (`avroReadable.*`).
KIND_GROUPS = {
    "record": "Enregistrements — des structures avec des champs",
    "error": "Erreurs — ce qu'un message peut renvoyer en cas d'échec",
    "enum": "Énumérations — des listes de valeurs",
    "fixed": "Types fixes — un nombre d'octets donné",
}
KIND_LABELS = {
    "record": "enregistrement",
    "error": "erreur",
    "enum": "énumération",
    "fixed": "type fixe",
}
SENTENCES = {
    "request": "On envoie une demande, le service répond.",
    "empty": "On envoie une demande, le service répond sans rien renvoyer.",
    "one_way": "On envoie un message, le service ne répond pas.",
}
# Le sens des types logiques (`avroReadable.logical.*`). Un type logique inconnu ou invalide
# garde son type de base, comme le prévoit la spécification Avro. `decimal` : voir `_decimal`
# et `logical_note`.
LOGICAL_NOTES = {
    "date": "Date (un jour, sans heure)",
    "time-millis": "Heure de la journée, en millisecondes",
    "time-micros": "Heure de la journée, en microsecondes",
    "timestamp-millis": "Horodatage (date et heure UTC), en millisecondes",
    "timestamp-micros": "Horodatage (date et heure UTC), en microsecondes",
    "timestamp-nanos": "Horodatage (date et heure UTC), en nanosecondes",
    "local-timestamp-millis": "Date et heure locales, sans fuseau, en millisecondes",
    "local-timestamp-micros": "Date et heure locales, sans fuseau, en microsecondes",
    "local-timestamp-nanos": "Date et heure locales, sans fuseau, en nanosecondes",
    "uuid": "Identifiant unique (UUID)",
    "duration": "Durée (mois, jours et millisecondes)",
    "big-decimal": "Nombre décimal, sans limite de chiffres",
}


# --- La vue, commune à la fiche, à la page publique et au PDF --------------------------------


class LogicalView(TypedDict):
    name: str  # timestamp-millis, decimal… (`LOGICAL_NOTES`)
    precision: int | None  # decimal
    scale: int | None


class AvroType(TypedDict):
    """Un type écrit : ses morceaux, chacun avec au plus un nom de type (`array<`,
    `Element`, `>` ; `string`, ` | Element`), et ses types logiques, à dire en clair."""

    parts: list[TypeText]
    logical: list[LogicalView]


class FieldView(TypedDict):
    name: str
    type: AvroType
    required: bool  # faux : union avec `null`
    default: str | None  # la valeur par défaut, en JSON
    description: str  # texte (`doc`)
    aliases: list[str]


class MessageView(TypedDict):
    name: str
    label: str  # opérations du contrat, schémas complémentaires
    description: str
    request: list[FieldView]
    response: AvroType | None  # None : `null`, rien n'est renvoyé
    errors: list[AvroType]
    one_way: bool


class TypeView(TypedDict):
    name: str  # nom court, ou nom complet quand deux types ont le même nom court
    fullname: str
    kind: str  # record | error | enum | fixed
    anchor: str
    description: str
    aliases: list[str]
    fields: list[FieldView]
    symbols: list[str]
    default: str | None  # symbole par défaut d'une énumération
    size: int | None  # octets d'un type fixe
    logical: list[LogicalView]  # type logique d'un type fixe


class AvroView(TypedDict):
    kind: Literal["avro"]
    form: Literal["protocol", "schema"]
    name: str  # protocole, ou nom complet du premier type nommé
    namespace: str
    description: str
    messages: list[MessageView]
    types: list[TypeView]


def avro_view(contract: AvroContract) -> AvroView:
    """La lecture facile d'un protocole ou d'un schéma Avro."""
    writer = _Writer(contract)
    return AvroView(
        kind="avro",
        form="protocol" if contract.protocol else "schema",
        name=contract.title,
        namespace=contract.namespace,
        description=contract.doc,
        messages=[writer.message(m) for m in contract.messages],
        types=[writer.type_view(t) for t in writer.ordered],
    )


def _plain(name: str) -> TypeText:
    return TypeText(before="", name=name, after="", anchor="", undescribed=False)


def _with(text: TypeText, before: str = "", after: str = "") -> TypeText:
    return TypeText(
        before=before + text["before"],
        name=text["name"],
        after=text["after"] + after,
        anchor=text["anchor"],
        undescribed=text["undescribed"],
    )


def _wrap(parts: list[TypeText], before: str, after: str) -> list[TypeText]:
    """Les morceaux d'un type entourés de `before` et `after` (`array<` … `>`)."""
    if len(parts) == 1:
        return [_with(parts[0], before, after)]
    return [_with(parts[0], before=before), *parts[1:-1], _with(parts[-1], after=after)]


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _names(value: Any) -> list[str]:
    return [a for a in value if isinstance(a, str)] if isinstance(value, list) else []


def _integer(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _decimal(node: dict[str, Any]) -> LogicalView | None:
    """Un `decimal` valide : une précision d'au moins 1, une échelle entre 0 et la précision
    (0 si elle est absente). Invalide, il est ignoré, comme le prévoit la spécification
    Avro : le type de base s'affiche seul."""
    precision, scale = _integer(node.get("precision")), _integer(node.get("scale", 0))
    if precision is None or precision < 1 or scale is None or not 0 <= scale <= precision:
        return None
    return LogicalView(name="decimal", precision=precision, scale=scale)


def _logical(node: dict[str, Any]) -> LogicalView | None:
    """Le type logique d'un schéma, s'il est connu et valide."""
    name = node.get("logicalType")
    if name == "decimal":
        return _decimal(node)
    if isinstance(name, str) and name in LOGICAL_NOTES:
        return LogicalView(name=name, precision=None, scale=None)
    return None


def logical_text(logical: LogicalView) -> str:
    """Le type logique écrit dans le type : `timestamp-millis`, `decimal(10, 2)`."""
    if logical["precision"] is None:
        return logical["name"]
    return f"{logical['name']}({logical['precision']}, {logical['scale']})"


def logical_note(logical: LogicalView) -> str:
    """Le sens d'un type logique : « Nombre décimal de 10 chiffres, dont 2 après la
    virgule »."""
    precision, scale = logical["precision"], logical["scale"]
    if logical["name"] != "decimal" or precision is None:
        return LOGICAL_NOTES[logical["name"]]
    if not scale:
        return f"Nombre décimal de {precision} chiffres, sans chiffre après la virgule"
    return f"Nombre décimal de {precision} chiffres, dont {scale} après la virgule"


class _Writer:
    """Les types écrits lisiblement, avec le lien vers leur description."""

    def __init__(self, contract: AvroContract) -> None:
        self.contract = contract
        shorts = Counter(t.name for t in contract.types.values())
        self.display = {
            full: (t.name if shorts[t.name] == 1 else full) for full, t in contract.types.items()
        }
        self.ordered = sorted(
            contract.types.values(),
            key=lambda t: (KINDS.index(t.kind), self.display[t.fullname].casefold(), t.fullname),
        )
        self.anchors: dict[str, str] = {}
        for rank, named in enumerate(self.ordered, start=1):
            shown = self.display[named.fullname]
            self.anchors[named.fullname] = f"avro-type-{shown if _NAME.match(shown) else rank}"

    def named(self, fullname: str, written: str) -> TypeText:
        if fullname in self.contract.types:
            return TypeText(
                before="",
                name=self.display[fullname],
                after="",
                anchor=self.anchors[fullname],
                undescribed=False,
            )
        return TypeText(before="", name=written, after="", anchor="", undescribed=True)

    def parts(self, node: Any, space: str, found: list[LogicalView]) -> list[TypeText]:
        if isinstance(node, str):
            if node in PRIMITIVES:
                return [_plain(node)]
            return [self.named(self.contract.resolve(node, space), node)]
        if isinstance(node, list):  # union : `A | B`
            out: list[TypeText] = []
            for rank, branch in enumerate(node):
                written = self.parts(branch, space, found)
                out.extend(_wrap(written, " | ", "") if rank else written)
            return out or [_plain("null")]
        kind = node["type"]
        if kind in KINDS:  # type nommé défini sur place : décrit avec les autres
            return [self.named(full_name(node, space)[0], str(node["name"]))]
        if kind == "array":
            return _wrap(self.parts(node["items"], space, found), "array<", ">")
        if kind == "map":
            return _wrap(self.parts(node["values"], space, found), "map<", ">")
        logical = _logical(node)
        if logical is not None:
            if logical not in found:
                found.append(logical)
            return [_plain(logical_text(logical))]
        return self.parts(kind, space, found)

    def avro_type(self, node: Any, space: str) -> AvroType:
        found: list[LogicalView] = []
        parts = self.parts(node, space, found)
        return AvroType(parts=parts, logical=found)

    def field(self, item: dict[str, Any], space: str) -> FieldView:
        """Un champ (ou un paramètre) : une union avec `null` le rend facultatif."""
        node, required = item["type"], True
        if isinstance(node, list) and "null" in node:
            others = [branch for branch in node if branch != "null"]
            required = False
            node = others[0] if len(others) == 1 else (others or "null")
        return FieldView(
            name=str(item.get("name", "")),
            type=self.avro_type(node, space),
            required=required,
            default=json.dumps(item["default"], ensure_ascii=False) if "default" in item else None,
            description=_text(item.get("doc")),
            aliases=_names(item.get("aliases")),
        )

    def message(self, message: Message) -> MessageView:
        space = self.contract.namespace
        response = message.response
        return MessageView(
            name=message.name,
            label=message.name,
            description=message.doc,
            request=[self.field(param, space) for param in message.request],
            response=None if response == "null" else self.avro_type(response, space),
            errors=[self.avro_type(error, space) for error in message.errors],
            one_way=message.one_way,
        )

    def type_view(self, named: NamedType) -> TypeView:
        node = named.node
        fields: list[FieldView] = []
        if named.kind in ("record", "error"):
            fields = [self.field(item, named.namespace) for item in node["fields"]]
        logical = _logical(node) if named.kind == "fixed" else None
        default = node.get("default") if named.kind == "enum" else None
        return TypeView(
            name=self.display[named.fullname],
            fullname=named.fullname,
            kind=named.kind,
            anchor=self.anchors[named.fullname],
            description=_text(node.get("doc")),
            aliases=_names(node.get("aliases")),
            fields=fields,
            symbols=list(node["symbols"]) if named.kind == "enum" else [],
            default=default if isinstance(default, str) else None,
            size=node["size"] if named.kind == "fixed" else None,
            logical=[logical] if logical else [],
        )


# --- Le PDF et la page publique -------------------------------------------------------------


def avro_render(data: bytes, rel: str, contract: Contract, name: str) -> PdfContent:
    """Le contenu d'une version Avro (`.avpr` : un protocole, sinon un schéma). Lève
    ContractError si le fichier ne se lit pas."""
    try:
        found = read_contract(rel, data)
    except ParserError as exc:
        detail = exc.detail or exc.code
        raise ContractError("contract_version_content_unreadable", f"{name} · {detail}") from None
    return avro_content(avro_view(found), contract)


avro_pdf_reader = api_reader(avro_render)


def avro_content(view: AvroView, contract: Contract) -> PdfContent:
    """La vue `view` mise en pages."""
    return PdfContent(
        title=_title(view),
        body=Html(_presentation(view) + _messages(view, contract) + _types(view)),
    )


def _title(view: AvroView) -> Html:
    protocol = view["form"] == "protocol"
    rows = [
        ("Forme", esc("Protocole" if protocol else "Schéma")),
        ("Protocole" if protocol else "Type principal", mono(view["name"])),
        ("Espace de noms", mono(view["namespace"]) if view["namespace"] else muted("aucun")),
    ]
    if protocol:
        rows.append(("Messages", esc(str(len(view["messages"])))))
    rows.append(("Types décrits", esc(str(len(view["types"])))))
    return Html(f'<section class="api-facts"><h2>Le contrat Avro</h2>{facts(rows)}</section>')


def lead_sentence(view: AvroView) -> str:
    """« Ce protocole propose 2 messages. »"""
    if view["form"] == "schema":
        total = len(view["types"])
        return f"Ce schéma décrit {total} type{'s' if total > 1 else ''}, sans messages."
    total = len(view["messages"])
    if total == 0:
        return "Ce protocole ne décrit aucun message : il ne contient que des types."
    return f"Ce protocole propose {total} message{'s' if total > 1 else ''}."


def _presentation(view: AvroView) -> Html:
    parts = (Html(f'<p class="lead">{esc(lead_sentence(view))}</p>'),
             text_html(view["description"], "op-desc"))  # fmt: skip
    return Html(
        f'<section class="api-presentation"><h2>Présentation du contrat</h2>{join(parts)}</section>'
    )


def avro_type_html(found: AvroType) -> Html:
    return join(type_html(part) for part in found["parts"])


def sentence(message: MessageView) -> str:
    if message["one_way"]:
        return SENTENCES["one_way"]
    return SENTENCES["request"] if message["response"] else SENTENCES["empty"]


def _messages(view: AvroView, contract: Contract) -> Html:
    if not view["messages"]:
        return Html("")
    body = join(_message(m, contract) for m in view["messages"])
    return Html(f'<section class="api-operations"><h2>Les messages</h2>{body}</section>')


def _message(message: MessageView, contract: Contract) -> Html:
    head = (
        f'<span class="verb verb-avro">{esc("Message")}</span>'
        f' <span class="mono op-path">{esc(message["name"])}</span>'
    )
    request = (
        _fields(message["request"], "Paramètre")
        if message["request"]
        else Html(f'<p class="muted">{esc("Rien.")}</p>')
    )
    answer = message["response"]
    response = (
        Html(f'<p class="part">{avro_type_html(answer)}</p>{_notes(answer["logical"], "rules")}')
        if answer
        else Html(f'<p class="muted">{esc("Rien.")}</p>')
    )
    errors = (
        f'<div class="faults">{tag("h5", esc("Les erreurs possibles"))}'
        f"{bullet_list([avro_type_html(e) for e in message['errors']])}</div>"
        if message["errors"]
        else ""
    )
    return Html(
        '<article class="op op-avro">'
        f'<h4 class="op-head">{head}</h4>'
        f'<p class="sentence">{esc(sentence(message))}</p>'
        f"{text_html(message['description'], 'op-desc')}"
        '<div class="give-get">'
        f'<div class="give">{tag("h5", esc("Ce que tu envoies"))}{request}</div>'
        f'<div class="get">{tag("h5", esc("Ce que tu reçois"))}{response}</div>'
        f"</div>{errors}"
        f"{operation_schemas_html(schemas_of(contract, message['label']), 'h5')}"
        "</article>"
    )


def _notes(logical: Sequence[LogicalView], cls: str) -> Html:
    return join(Html(f'<p class="{cls}">{esc(logical_note(item))}</p>') for item in logical)


def _line(label: str, value: Html, cls: str) -> Html:
    """« Par défaut : `null` » : un libellé et sa valeur, dans un paragraphe."""
    return Html(f'<p class="{cls}">{esc(label)} {value}</p>')


def _codes(items: Sequence[str]) -> Html:
    return join((mono(item) for item in items), ", ")


def _types(view: AvroView) -> Html:
    if not view["types"]:
        return Html("")
    parts: list[Html] = []
    kind = ""
    for typedef in view["types"]:
        if typedef["kind"] != kind:
            kind = typedef["kind"]
            parts.append(tag("h3", esc(KIND_GROUPS[kind]), "op-group"))
        parts.append(_type(typedef))
    return Html(
        f'<section class="api-objects"><h2>Les types du contrat</h2>{join(parts)}</section>'
    )


def _type(typedef: TypeView) -> Html:
    head = Html(
        f'<h4 class="object-head">{esc(typedef["name"])}'
        f' <span class="muted">· {esc(KIND_LABELS[typedef["kind"]])}</span></h4>'
    )
    parts = [head]
    if typedef["fullname"] != typedef["name"]:
        parts.append(_line("Nom complet :", mono(typedef["fullname"]), "technical"))
    parts.append(text_html(typedef["description"], "object-desc"))
    if typedef["aliases"]:
        parts.append(_line("Aussi appelé :", _codes(typedef["aliases"]), "rules"))
    if typedef["kind"] == "enum":
        parts.append(_line("Valeurs permises :", _codes(typedef["symbols"]), "rules"))
        if typedef["default"] is not None:
            parts.append(_line("Par défaut :", mono(typedef["default"]), "rules"))
    elif typedef["kind"] == "fixed":
        size = typedef["size"] or 0
        plural = "s" if size > 1 else ""
        parts.append(Html(f'<p class="rules">{esc(f"Taille : {size} octet{plural}")}</p>'))
        parts.append(_notes(typedef["logical"], "rules"))
    elif typedef["fields"]:
        parts.append(_fields(typedef["fields"], "Champ"))
    else:
        parts.append(Html(f'<p class="muted">{esc("Pas de champ.")}</p>'))
    return Html(f'<article class="object" id="{typedef["anchor"]}">{join(parts)}</article>')


def _fields(fields: Sequence[FieldView], heading: str) -> Html:
    rows = []
    for f in fields:
        name = Html(
            f'<strong class="mono">{esc(f["name"])}</strong> {required_html(f["required"])}'
        )
        shown = [avro_type_html(f["type"]), _notes(f["type"]["logical"], "small")]
        if f["default"] is not None:
            shown.append(_line("Par défaut :", mono(f["default"]), "small"))
        about = [text_html(f["description"], "field-desc")]
        if f["aliases"]:
            about.append(_line("Aussi appelé :", _codes(f["aliases"]), "small"))
        rows.append((name, join(shown), join(about)))
    return table((heading, "Type", "Description"), rows, widths=(30, 34, 36))
