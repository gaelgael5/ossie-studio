"""Le contenu du PDF et de la page publique d'une version de contrat OpenAPI (ticket docflow
4fe25600, epic « Diffuser un contrat d'API — page publique et PDF »).

Le même contenu que la lecture facile de la fiche (Gael, 9 décembre 2026) : la vue est
celle de `readable_contract` (`parsers/openapi_full.py`), sans en dupliquer la logique, et
les mots sont ceux de l'écran (`rawContract.*` de `frontend/src/locales/fr.ts`) :

- sur la page de titre : le titre de l'API, la version qu'elle déclare, ses adresses (en
  texte, jamais en liens), le nombre d'actions et d'objets ;
- la présentation de l'API ; puis chaque action, rangée par son premier tag comme à
  l'écran : ce qu'on donne (paramètres, paquet envoyé), ce qu'on reçoit (réponses par
  code), et les schémas complémentaires rattachés à l'action ;
- les objets décrits, avec leurs propriétés : les objets nommés du contrat, puis ceux
  décrits sur place (un paquet envoyé, une réponse, une propriété), chacun sous l'objet
  qui le contient. Un objet cité est un lien vers sa description, dans le document
  (`#objet-N`) : rien ne sort de la page.

Ni exemples, ni texte brut, ni relations Flux (voir `api.py`). Un schéma complémentaire
rattaché à une action absente de cette version n'est pas montré : il ne fait pas partie du
contrat de cette version.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ossie_studio.contrats.format import Contract, ContractError
from ossie_studio.contrats.pdf.api import api_reader, operation_schemas_html, schemas_of
from ossie_studio.contrats.pdf.document import PdfContent
from ossie_studio.contrats.pdf.html import (
    Html,
    esc,
    facts,
    join,
    lines,
    mono,
    muted,
    or_empty,
    table,
    tag,
)
from ossie_studio.contrats.pdf.markdown import markdown_html
from ossie_studio.parsers import openapi
from ossie_studio.parsers.openapi_full import readable_contract

VERBS = {
    "GET": ("get", "Lire"),
    "POST": ("post", "Envoyer"),
    "PUT": ("put", "Remplacer"),
    "PATCH": ("patch", "Modifier"),
    "DELETE": ("delete", "Supprimer"),
}
SENTENCES = {
    "get": "On demande des informations à l'adresse {path}, sans rien changer.",
    "post": "On envoie quelque chose à l'adresse {path} : souvent pour créer ou déclencher.",
    "put": "On remplace entièrement ce qui se trouve à l'adresse {path}.",
    "patch": "On change une partie de ce qui se trouve à l'adresse {path}.",
    "delete": "On efface ce qui se trouve à l'adresse {path}.",
    "other": "Action technique sur l'adresse {path}.",
}
LOCATIONS = {
    "path": "dans l'adresse",
    "query": "à la fin de l'adresse (après le « ? »)",
    "header": "dans l'en-tête du message",
    "cookie": "dans un cookie",
}
CODES = {
    "200": "Ça a marché",
    "201": "C'est créé",
    "202": "Demande acceptée, ça arrive",
    "204": "C'est fait (rien à renvoyer)",
    "2xx": "Ça a marché",
    "3xx": "Il faut aller voir ailleurs",
    "400": "La demande est mal écrite",
    "401": "Il faut s'identifier",
    "403": "Pas le droit",
    "404": "Introuvable",
    "409": "Conflit avec ce qui existe déjà",
    "422": "Les informations ne sont pas bonnes",
    "429": "Trop de demandes, attendre un peu",
    "4xx": "Problème dans la demande",
    "500": "Le serveur a un problème",
    "503": "Le service n'est pas disponible",
    "5xx": "Le serveur a un problème",
    "default": "Dans les autres cas",
}
OTHER_CODE = "Autre réponse"
TYPES = {
    "string": "du texte",
    "integer": "un nombre entier",
    "number": "un nombre",
    "boolean": "oui ou non",
    "object": "un objet",
}
ANY_TYPE = "n'importe quoi"
BODY = "Le paquet envoyé"
# « Element > adresse » (écrit avec le chevron simple, U+203A) : la propriété `adresse` de
# l'objet Element.
INSIDE = "\u203a"

_BODY_KEY = re.compile(r"^~body:(\d+)$")
_RESPONSE_KEY = re.compile(r"^~resp:(\d+):")


def openapi_render(data: bytes, _rel: str, contract: Contract, name: str) -> PdfContent:
    """Le contenu d'une version OpenAPI. Lève ContractError si le fichier ne se lit pas
    comme un contrat OpenAPI 3."""
    try:
        doc = openapi.load_document(data)
    except openapi.OpenApiError as exc:
        raise ContractError("contract_version_content_unreadable", f"{name} · {exc}") from None
    return readable_content(readable_contract(doc, {}), contract)


openapi_pdf_reader = api_reader(openapi_render)


def readable_content(view: Mapping[str, Any], contract: Contract) -> PdfContent:
    """La lecture facile `view` (forme de `readable_contract`) mise en pages."""
    words = _Words(view)
    return PdfContent(
        title=_title(view),
        body=Html(_presentation(view) + _operations(view, words, contract) + _objects(words)),
    )


# --- Page de titre et présentation -----------------------------------------------------------


def _title(view: Mapping[str, Any]) -> Html:
    servers: list[str] = list(view["servers"])
    rows: list[tuple[str, Html]] = [
        ("Titre de l'API", or_empty(view["title"])),
        ("Version déclarée par l'API", or_empty(view["version"], code=True)),
        (
            "Adresse" if len(servers) <= 1 else "Adresses",
            lines(mono(s) for s in servers) if servers else or_empty(""),
        ),
        ("Actions", esc(str(len(view["operations"])))),
        ("Objets décrits", esc(str(len(view["objects"])))),
    ]
    return Html(f'<section class="api-facts"><h2>L\'API</h2>{facts(rows)}</section>')


def _presentation(view: Mapping[str, Any]) -> Html:
    count = len(view["operations"])
    if count == 0:
        lead = "Ce contrat ne décrit aucune action : il ne contient que des objets."
    else:
        lead = f"Cette API sait faire {count} chose{'s' if count > 1 else ''}."
    description = (
        Html(f'<div class="api-desc">{markdown_html(view["description"], shift=2)}</div>')
        if view["description"]
        else Html("")
    )
    return Html(
        '<section class="api-presentation"><h2>Présentation de l\'API</h2>'
        f'<p class="lead">{esc(lead)}</p>{description}</section>'
    )


# --- Actions --------------------------------------------------------------------------------


def _operations(view: Mapping[str, Any], words: _Words, contract: Contract) -> Html:
    operations: Sequence[Mapping[str, Any]] = view["operations"]
    if not operations:
        return Html("")
    # Rangées par premier tag, comme à l'écran : c'est ainsi que l'auteur du contrat a
    # groupé ses actions ; sans aucun tag, une seule liste.
    groups: dict[str, list[tuple[int, Mapping[str, Any]]]] = {}
    for index, op in enumerate(operations):
        groups.setdefault(op["tags"][0] if op["tags"] else "", []).append((index, op))
    grouped = list(groups) != [""]
    level = 4 if grouped else 3
    parts = []
    for name, ops in groups.items():
        if grouped:
            parts.append(tag("h3", esc(name or "Autres actions"), "op-group"))
        parts.extend(_operation(op, words, contract, level) for _index, op in ops)
    return Html(
        f'<section class="api-operations"><h2>Les actions de l\'API</h2>{join(parts)}</section>'
    )


def _operation(op: Mapping[str, Any], words: _Words, contract: Contract, level: int) -> Html:
    method, path = str(op["method"]), str(op["path"])
    verb, label = VERBS.get(method, ("other", "Autre"))
    head = (
        f'<span class="verb verb-{verb}">{esc(label)} <span class="http">{esc(method)}</span>'
        f'</span> <span class="mono op-path">{esc(path)}</span>'
    )
    summary = op["summary"] or op["operation_id"]
    if summary:
        head += f' <span class="op-summary">{esc(summary)}</span>'
    if op["deprecated"]:
        head += f' <span class="deprecated">{esc("à ne plus utiliser")}</span>'
    description = (
        Html(f'<div class="op-desc">{markdown_html(op["description"], shift=level)}</div>')
        if op["description"]
        else Html("")
    )
    sub = f"h{level + 1}"
    technical = (
        f'<p class="technical">{muted("Nom technique :")} {mono(op["operation_id"])}</p>'
        if op["operation_id"]
        else ""
    )
    return Html(
        f'<article class="op op-{verb}">'
        f'<h{level} class="op-head">{head}</h{level}>'
        f'<p class="sentence">{esc(SENTENCES[verb].format(path=path))}</p>{description}'
        f'<div class="give-get">{_give(op, words, sub)}{_get(op, words, sub)}</div>'
        f"{technical}{operation_schemas_html(schemas_of(contract, f'{method} {path}'), sub)}"
        "</article>"
    )


def _required(required: bool) -> Html:
    if required:
        return Html('<span class="pill required">obligatoire</span>')
    return Html('<span class="pill">facultatif</span>')


def _give(op: Mapping[str, Any], words: _Words, heading: str) -> Html:
    items = []
    for p in op["parameters"]:
        where = LOCATIONS.get(p["in"], p["in"])
        item = Html(f'<strong class="mono">{esc(p["name"])}</strong> {_required(p["required"])} ')
        item = Html(item + muted(where))
        if p["schema"]:
            item = Html(f"{item} — {words.schema(p['schema'])}")
        items.append(Html(item + _small(p["description"])))
    body = op["body"]
    if body:
        item = Html(f"<strong>{esc(BODY)}</strong> {_required(body['required'])}")
        if body.get("schema"):
            item = Html(f"{item} — {words.schema(body['schema'])}{words.detail(body['inline'])}")
        items.append(Html(item + _small(body["description"])))
    content = _list(items) if items else Html(f'<p class="muted">{esc("Rien à donner.")}</p>')
    return Html(f'<div class="give">{tag(heading, esc("Ce que tu donnes"))}{content}</div>')


def _get(op: Mapping[str, Any], words: _Words, heading: str) -> Html:
    items = []
    for r in op["responses"]:
        code = str(r["code"])
        item = Html(
            f'<span class="code code-{_tone(code)}">{esc(_code_words(code))}'
            f' <span class="http">{esc(code)}</span></span>'
        )
        if r.get("schema"):
            carried = Html(words.schema(r["schema"]) + words.detail(r["inline"]))
            item = Html(f"{item} — tu reçois {carried}")
        items.append(Html(item + _small(r["description"])))
    content = (
        _list(items)
        if items
        else Html(f'<p class="muted">{esc("Le contrat ne dit pas ce qui revient.")}</p>')
    )
    return Html(f'<div class="get">{tag(heading, esc("Ce que tu reçois"))}{content}</div>')


def _list(items: Sequence[Html]) -> Html:
    return Html("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>")


def _small(text: str) -> Html:
    return Html(f'<div class="small muted">{esc(text)}</div>') if text else Html("")


def _response_key(code: str) -> str:
    if code in CODES:
        return code
    return f"{code[:1]}xx"


def _code_words(code: str) -> str:
    return CODES.get(_response_key(code), OTHER_CODE)


def _tone(code: str) -> str:
    return code[:1] if code[:1] in "2345" and code[:1] else "other"


# --- Objets ---------------------------------------------------------------------------------


@dataclass
class _Words:
    """Ce que transporte un schéma, en mots (comme `SchemaWords` à l'écran), et les objets
    du contrat dans l'ordre où le document les décrit, chacun avec son ancre."""

    view: Mapping[str, Any]

    def __post_init__(self) -> None:
        self.schemas: Mapping[str, Mapping[str, Any]] = self.view["schemas"]
        self.order = _object_order(self.schemas)
        self.anchors = {key: f"objet-{rank}" for rank, key in enumerate(self.order, start=1)}

    def title(self, key: str) -> str:
        """Le nom court d'un objet, celui des liens (comme `objectTitle` à l'écran)."""
        detail = self.schemas.get(key, {})
        if detail.get("title"):
            return str(detail["title"])
        if detail.get("inline") == "body":
            return BODY
        if detail.get("inline") == "response":
            return f"Réponse {detail.get('code', '')}"
        return key

    def heading(self, key: str) -> str:
        """Le nom complet d'un objet, celui de sa description : un objet décrit sur place
        dit où il se trouve (« Le paquet envoyé — POST /elements », « Element > adresse »)."""
        parent = _parent(key, self.schemas)
        if parent is not None:
            return f"{self.heading(parent)} {INSIDE} {self.title(key)}"
        operation = self._operation_of(key)
        if operation is not None:
            return f"{self.title(key)} — {operation['method']} {operation['path']}"
        return self.title(key)

    def _operation_of(self, key: str) -> Mapping[str, Any] | None:
        found = _BODY_KEY.match(key) or _RESPONSE_KEY.match(key)
        if found is None:
            return None
        index = int(found.group(1))
        operations = self.view["operations"]
        return operations[index] if index < len(operations) else None

    def link(self, key: str) -> Html:
        anchor = self.anchors.get(key)
        if anchor is None:
            return esc(self.title(key))
        return Html(f'<a href="#{anchor}">{esc(self.title(key))}</a>')

    def detail(self, inline: Mapping[str, Any] | None) -> Html:
        """Le lien vers l'objet décrit sur place dans un paquet ou une réponse."""
        if not inline or inline.get("key") not in self.anchors:
            return Html("")
        return Html(f' (<a href="#{self.anchors[inline["key"]]}">détail</a>)')

    def schema(self, schema: Mapping[str, Any]) -> Html:
        kind = schema.get("kind")
        if kind == "ref":
            target = self.schemas.get(schema["name"], {})
            lead = "une liste —" if target.get("inline") == "list" else "l'objet"
            return Html(f"{esc(lead)} {self.link(schema['name'])}")
        if kind == "list":
            return Html(f"{esc('une liste de')} {self.schema(schema['of'])}")
        if kind == "object":
            fields = schema.get("fields") or []
            return esc(f"un objet avec : {', '.join(fields)}" if fields else "un objet")
        if kind in ("oneOf", "anyOf", "allOf"):
            sep = " et " if kind == "allOf" else " ou "
            lead = "un mélange de" if kind == "allOf" else "au choix"
            options = join((self.schema(o) for o in schema.get("options") or []), sep)
            return Html(f"{esc(lead)} {options}")
        enum = schema.get("enum") or []
        if enum:
            return esc(f"un choix parmi : {', '.join(enum)}")
        fmt = schema.get("format") or ""
        if fmt == "date":
            return esc("une date")
        if fmt == "date-time":
            return esc("une date et une heure")
        kind_type = str(schema.get("type") or "")
        return esc(TYPES.get(kind_type, kind_type or ANY_TYPE))


def _parent(key: str, schemas: Mapping[str, Any]) -> str | None:
    """L'objet qui contient un objet décrit sur place (« ~Element/adresse » est dans
    `Element`, « ~body:0/lignes » dans le paquet envoyé de la première action)."""
    if not key.startswith("~") or "/" not in key:
        return None
    parent = key.rsplit("/", 1)[0]
    if parent in schemas:
        return parent
    return parent[1:] if parent[1:] in schemas else None


def _object_order(schemas: Mapping[str, Any]) -> list[str]:
    """Les objets dans l'ordre du document : ceux qui ne sont dans aucun autre, dans
    l'ordre de la vue (les objets nommés par ordre alphabétique, puis les paquets et les
    réponses décrits sur place, action par action), chacun suivi de ceux qu'il contient."""
    children: dict[str | None, list[str]] = {}
    for key in schemas:
        children.setdefault(_parent(key, schemas), []).append(key)
    order: list[str] = []

    def visit(key: str) -> None:
        order.append(key)
        for child in children.get(key, ()):
            visit(child)

    for root in children.get(None, ()):
        visit(root)
    return order


def _objects(words: _Words) -> Html:
    if not words.order:
        return Html("")
    parts = [_object(key, words) for key in words.order]
    return Html(
        f'<section class="api-objects"><h2>Les objets du contrat</h2>{join(parts)}</section>'
    )


def _object(key: str, words: _Words) -> Html:
    detail = words.schemas[key]
    extends = detail.get("extends") or []
    parts = [Html(f'<h3 class="object-head">{esc(words.heading(key))}</h3>')]
    if detail.get("description"):
        parts.append(Html(f"<p>{esc(detail['description'])}</p>"))
    if extends:
        links = join((words.link(name) for name in extends), ", ")
        parts.append(Html(f"<p>{esc('Reprend tout ce que contient :')} {links}</p>"))
    properties = detail.get("properties") or []
    if properties:
        rows = [
            (
                mono(p["name"]),
                esc("obligatoire" if p["required"] else "facultatif"),
                words.schema(p["schema"]),
                or_empty(p["description"]),
            )
            for p in properties
        ]
        parts.append(
            table(
                ("Propriété", "Obligatoire", "Ce que c'est", "Description"),
                rows,
                widths=(22, 13, 30, 35),
            )
        )
    else:
        shape = detail.get("shape") or {"kind": "type", "type": ""}
        no_property = esc("Pas de propriété : c'est")
        parts.append(Html(f"<p>{no_property} {words.schema(shape)}</p>"))
    return Html(f'<article class="object" id="{words.anchors[key]}">{join(parts)}</article>')
