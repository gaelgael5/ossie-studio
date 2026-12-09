"""La lecture facile d'un contrat GraphQL (ticket docflow 9a218c2b, epic « Diffuser un
contrat d'API — page publique et PDF »), dans la fiche, sur la page publique et dans le PDF.

Gael (9 décembre 2026, choix « b ») : la fiche d'un contrat GraphQL ne montrait que le texte
du fichier ; le partenaire lit un document, pas du code source. Une seule vue
(`graphql_view`) sert les trois : la fiche la reçoit en JSON, la page publique et le PDF la
mettent en pages ici (`graphql_content`) avec les mêmes mots (`graphqlReadable.*` de
`frontend/src/locales/fr.ts`).

La vue est tirée du modèle du lecteur GraphQL (`parsers/graphql.py`), le même pour un SDL
et pour un résultat d'introspection :

- **les opérations**, par racine (requêtes, mutations, abonnements), dans l'ordre du
  fichier : nom, description, arguments (obligatoire quand le type est non nul), type
  rendu ; chacune porte son nom technique (`Query.elements`), celui des opérations du
  contrat et des schémas complémentaires ;
- **les types**, rangés par sorte puis par nom (un SDL et l'introspection équivalente
  donnent la même vue, alors que l'ordre de leurs types diffère) : objets et interfaces
  (champs, arguments, interfaces respectées), entrées, énumérations, unions, scalaires.
  Les scalaires natifs de GraphQL (`Int`, `Float`, `String`, `Boolean`, `ID`) ne sont pas
  décrits : l'introspection les liste, un SDL jamais ;
- **un type s'écrit comme en GraphQL** (`[Element!]!`), son nom mène à sa description
  (`#gql-type-Element`) ; un type cité mais absent du fichier garde son nom, sans lien,
  marqué « non décrit ».

Les descriptions GraphQL sont du Markdown : elles sont rendues ici, sans HTML brut et sans
image (`markdown_html`), si bien que ni la fiche, ni la page publique, ni le PDF ne
chargent de ressource ou n'exécutent ce qu'une description contient.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Literal, TypedDict

from ossie_studio.contrats.format import Contract, ContractError
from ossie_studio.contrats.pdf.api import api_reader, operation_schemas_html, schemas_of
from ossie_studio.contrats.pdf.document import PdfContent
from ossie_studio.contrats.pdf.html import Html, esc, facts, join, mono, muted, table, tag
from ossie_studio.contrats.pdf.markdown import markdown_html
from ossie_studio.parsers.base import ParserError
from ossie_studio.parsers.graphql import FieldDef, GraphQLSchema, TypeRef, read_contract

ROOTS = ("query", "mutation", "subscription")
KINDS = ("object", "interface", "input", "enum", "union", "scalar")
BUILTIN_SCALARS = frozenset({"Int", "Float", "String", "Boolean", "ID"})
_NAME = re.compile(r"^[_A-Za-z][_0-9A-Za-z]*$")

# Les mots de l'écran (`graphqlReadable.*`).
ROOT_BADGES = {"query": "Requête", "mutation": "Mutation", "subscription": "Abonnement"}
ROOT_GROUPS = {
    "query": "Requêtes — lire des informations",
    "mutation": "Mutations — changer quelque chose",
    "subscription": "Abonnements — être prévenu",
}
ROOT_SENTENCES = {
    "query": "On demande des informations, sans rien changer.",
    "mutation": "On demande un changement : créer, modifier ou supprimer quelque chose.",
    "subscription": "On s'abonne : on est prévenu chaque fois que l'évènement se produit.",
}
ROOT_COUNTS = {
    "query": ("requête", "requêtes"),
    "mutation": ("mutation", "mutations"),
    "subscription": ("abonnement", "abonnements"),
}
KIND_GROUPS = {
    "object": "Objets — ce que l'API renvoie",
    "interface": "Interfaces — ce que plusieurs objets ont en commun",
    "input": "Entrées — ce qu'on envoie",
    "enum": "Énumérations — des listes de valeurs",
    "union": "Unions — l'un ou l'autre",
    "scalar": "Valeurs simples",
}
KIND_LABELS = {
    "object": "objet",
    "interface": "interface",
    "input": "entrée",
    "enum": "énumération",
    "union": "union",
    "scalar": "valeur simple",
}
UNDESCRIBED = "non décrit"


# --- La vue, commune à la fiche, à la page publique et au PDF --------------------------------


class TypeText(TypedDict):
    """Un type écrit comme en GraphQL : `before` + nom + `after` (`[`, `Element`, `!]!`)."""

    before: str
    name: str
    after: str
    anchor: str  # "" : pas de lien (scalaire natif, type non décrit)
    undescribed: bool


class ArgumentView(TypedDict):
    name: str
    type: TypeText
    required: bool
    description: str  # HTML sûr (Markdown rendu, sans HTML brut ni image)


class FieldView(TypedDict):
    name: str
    type: TypeText
    required: bool
    description: str
    arguments: list[ArgumentView]


class OperationView(FieldView):
    label: str  # « Query.elements » : opérations du contrat, schémas complémentaires


class RootView(TypedDict):
    root: str  # query | mutation | subscription
    type_name: str
    anchor: str
    description: str
    operations: list[OperationView]


class TypeView(TypedDict):
    name: str
    kind: str
    anchor: str
    description: str
    fields: list[FieldView]
    values: list[str]
    members: list[TypeText]
    interfaces: list[TypeText]


class GraphqlView(TypedDict):
    kind: Literal["graphql"]
    roots: list[RootView]
    types: list[TypeView]


def graphql_view(schema: GraphQLSchema) -> GraphqlView:
    """La lecture facile d'un schéma GraphQL (SDL ou introspection)."""
    root_names = {schema.roots[r]: r for r in ROOTS if r in schema.roots}
    described = sorted(
        (t for t in schema.types.values() if _described(t.name, t.kind, root_names)),
        key=lambda t: (KINDS.index(t.kind), t.name.casefold(), t.name),
    )
    anchors: dict[str, str] = {
        name: f"gql-root-{root}" for name, root in root_names.items() if name in schema.types
    }
    for rank, typedef in enumerate(described, start=1):
        key = typedef.name if _NAME.match(typedef.name) else str(rank)
        anchors[typedef.name] = f"gql-type-{key}"
    words = _Texts(schema, anchors)
    roots: list[RootView] = []
    for root in ROOTS:
        found = schema.types.get(schema.roots.get(root, ""))
        if found is None or not found.fields:
            continue
        operations = [words.operation(f, f"{root.capitalize()}.{f.name}") for f in found.fields]
        roots.append(
            RootView(
                root=root,
                type_name=found.name,
                anchor=anchors.get(found.name, f"gql-root-{root}"),
                description=_markdown(found.description),
                operations=operations,
            )
        )
    types = [
        TypeView(
            name=t.name,
            kind=t.kind,
            anchor=anchors[t.name],
            description=_markdown(t.description),
            fields=[words.field(f) for f in t.fields],
            values=list(t.values),
            members=[words.text(TypeRef("named", m)) for m in t.members],
            interfaces=[words.text(TypeRef("named", i)) for i in t.interfaces],
        )
        for t in described
    ]
    return GraphqlView(kind="graphql", roots=roots, types=types)


def _described(name: str, kind: str, root_names: dict[str, str]) -> bool:
    return kind in KINDS and name not in root_names and name not in BUILTIN_SCALARS


def _markdown(text: str) -> str:
    return str(markdown_html(text, shift=4)) if text.strip() else ""


class _Texts:
    """Les types écrits comme en GraphQL, avec le lien vers leur description."""

    def __init__(self, schema: GraphQLSchema, anchors: dict[str, str]) -> None:
        self.schema, self.anchors = schema, anchors

    def text(self, ref: TypeRef) -> TypeText:
        before, name, after = _unwrap(ref)
        builtin = name in BUILTIN_SCALARS
        return TypeText(
            before=before,
            name=name,
            after=after,
            anchor="" if builtin else self.anchors.get(name, ""),
            undescribed=bool(name) and not builtin and name not in self.schema.types,
        )

    def arguments(self, f: FieldDef) -> list[ArgumentView]:
        return [
            ArgumentView(
                name=a.name,
                type=self.text(a.type),
                required=a.type.kind == "non_null",
                description=_markdown(a.description),
            )
            for a in f.args
        ]

    def field(self, f: FieldDef) -> FieldView:
        return FieldView(
            name=f.name,
            type=self.text(f.type),
            required=f.type.kind == "non_null",
            description=_markdown(f.description),
            arguments=self.arguments(f),
        )

    def operation(self, f: FieldDef, label: str) -> OperationView:
        return OperationView(
            name=f.name,
            type=self.text(f.type),
            required=f.type.kind == "non_null",
            description=_markdown(f.description),
            arguments=self.arguments(f),
            label=label,
        )


def _unwrap(ref: TypeRef) -> tuple[str, str, str]:
    if ref.kind == "non_null" and ref.of is not None:
        before, name, after = _unwrap(ref.of)
        return before, name, f"{after}!"
    if ref.kind == "list" and ref.of is not None:
        before, name, after = _unwrap(ref.of)
        return f"[{before}", name, f"{after}]"
    return "", ref.name, ""


# --- Le PDF et la page publique -------------------------------------------------------------


def graphql_render(data: bytes, rel: str, contract: Contract, name: str) -> PdfContent:
    """Le contenu d'une version GraphQL (`rel` dit SDL ou introspection, par son
    extension). Lève ContractError si le fichier ne se lit pas."""
    try:
        schema = read_contract(rel, data)
    except ParserError as exc:
        detail = exc.detail or exc.code
        raise ContractError("contract_version_content_unreadable", f"{name} · {detail}") from None
    return graphql_content(graphql_view(schema), contract)


graphql_pdf_reader = api_reader(graphql_render)


def graphql_content(view: GraphqlView, contract: Contract) -> PdfContent:
    """La vue `view` mise en pages."""
    return PdfContent(
        title=_title(view),
        body=Html(_presentation(view) + _operations(view, contract) + _types(view)),
    )


def _count(view: GraphqlView, root: str) -> int:
    return sum(len(r["operations"]) for r in view["roots"] if r["root"] == root)


def _title(view: GraphqlView) -> Html:
    rows = [
        ("Requêtes", esc(str(_count(view, "query")))),
        ("Mutations", esc(str(_count(view, "mutation")))),
        ("Abonnements", esc(str(_count(view, "subscription")))),
        ("Types décrits", esc(str(len(view["types"])))),
    ]
    return Html(f'<section class="api-facts"><h2>Le schéma GraphQL</h2>{facts(rows)}</section>')


def lead_sentence(view: GraphqlView) -> str:
    """« Ce schéma propose 3 opérations : 1 requête, 1 mutation et 1 abonnement. »"""
    total = sum(len(r["operations"]) for r in view["roots"])
    if total == 0:
        return "Ce schéma ne décrit aucune opération : il ne contient que des types."
    parts = []
    for root in ROOTS:
        count = _count(view, root)
        if count:
            one, many = ROOT_COUNTS[root]
            parts.append(f"{count} {one if count == 1 else many}")
    listed = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} et {parts[-1]}"
    return f"Ce schéma propose {total} opération{'s' if total > 1 else ''} : {listed}."


def _presentation(view: GraphqlView) -> Html:
    return Html(
        '<section class="api-presentation"><h2>Présentation du schéma</h2>'
        f'<p class="lead">{esc(lead_sentence(view))}</p></section>'
    )


def _type_html(text: TypeText) -> Html:
    name = (
        Html(f'<a href="#{text["anchor"]}">{esc(text["name"])}</a>')
        if text["anchor"]
        else esc(text["name"])
    )
    shown = Html(f'<span class="mono">{esc(text["before"])}{name}{esc(text["after"])}</span>')
    if text["undescribed"]:
        return Html(f'{shown} <span class="pill">{esc(UNDESCRIBED)}</span>')
    return shown


def _required(required: bool) -> Html:
    if required:
        return Html('<span class="pill required">obligatoire</span>')
    return Html('<span class="pill">facultatif</span>')


def _description(html: str, cls: str) -> Html:
    return Html(f'<div class="{cls}">{html}</div>') if html else Html("")


def _operations(view: GraphqlView, contract: Contract) -> Html:
    if not view["roots"]:
        return Html("")
    parts = []
    for root in view["roots"]:
        group = esc(ROOT_GROUPS[root["root"]])
        parts.append(Html(f'<h3 class="op-group" id="{root["anchor"]}">{group}</h3>'))
        parts.append(_description(root["description"], "op-desc"))
        parts.extend(_operation(root["root"], op, contract) for op in root["operations"])
    return Html(f'<section class="api-operations"><h2>Les opérations</h2>{join(parts)}</section>')


def _operation(root: str, op: OperationView, contract: Contract) -> Html:
    head = (
        f'<span class="verb verb-{root}">{esc(ROOT_BADGES[root])}</span>'
        f' <span class="mono op-path">{esc(op["name"])}</span>'
    )
    items = [
        Html(
            f'<strong class="mono">{esc(a["name"])}</strong> {_required(a["required"])}'
            f" — {_type_html(a['type'])}{_description(a['description'], 'small muted')}"
        )
        for a in op["arguments"]
    ]
    give = _list(items) if items else Html(f'<p class="muted">{esc("Rien à donner.")}</p>')
    get = Html(f"<p>{_type_html(op['type'])}</p>")
    return Html(
        f'<article class="op op-{root}">'
        f'<h4 class="op-head">{head}</h4>'
        f'<p class="sentence">{esc(ROOT_SENTENCES[root])}</p>'
        f"{_description(op['description'], 'op-desc')}"
        '<div class="give-get">'
        f'<div class="give">{tag("h5", esc("Ce que tu donnes"))}{give}</div>'
        f'<div class="get">{tag("h5", esc("Ce que tu reçois"))}{get}</div></div>'
        f'<p class="technical">{muted("Nom technique :")}'
        f' <span class="mono">{esc(op["label"])}</span></p>'
        f"{operation_schemas_html(schemas_of(contract, op['label']), 'h5')}"
        "</article>"
    )


def _list(items: Sequence[Html]) -> Html:
    return Html("<ul>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>")


def _types(view: GraphqlView) -> Html:
    if not view["types"]:
        return Html("")
    parts: list[Html] = []
    kind = ""
    for typedef in view["types"]:
        if typedef["kind"] != kind:
            kind = typedef["kind"]
            parts.append(tag("h3", esc(KIND_GROUPS[kind]), "op-group"))
        parts.append(_type(typedef))
    return Html(f'<section class="api-objects"><h2>Les types du schéma</h2>{join(parts)}</section>')


def _type(typedef: TypeView) -> Html:
    kind = typedef["kind"]
    parts = [
        Html(
            f'<h4 class="object-head">{esc(typedef["name"])}'
            f' <span class="muted">· {esc(KIND_LABELS[kind])}</span></h4>'
        ),
        _description(typedef["description"], "object-desc"),
    ]
    if typedef["interfaces"]:
        links = join((_type_html(i) for i in typedef["interfaces"]), ", ")
        parts.append(Html(f"<p>{esc('Respecte :')} {links}</p>"))
    if kind in ("object", "interface", "input"):
        parts.append(_fields(typedef["fields"], inputs=kind == "input"))
    elif kind == "enum":
        values = join((mono(v) for v in typedef["values"]), ", ")
        parts.append(Html(f"<p>{esc('Valeurs possibles :')} {values or esc('aucune')}</p>"))
    elif kind == "union":
        members = join((_type_html(m) for m in typedef["members"]), ", ")
        parts.append(Html(f"<p>{esc('Peut être :')} {members or esc('rien')}</p>"))
    elif not typedef["description"]:
        parts.append(Html(f'<p class="muted">{esc("Une valeur simple, décrite par son nom.")}</p>'))
    return Html(f'<article class="object" id="{typedef["anchor"]}">{join(parts)}</article>')


def _fields(fields: Sequence[FieldView], *, inputs: bool) -> Html:
    if not fields:
        return Html(f'<p class="muted">{esc("Pas de champ.")}</p>')
    rows = []
    for f in fields:
        name = Html(f'<strong class="mono">{esc(f["name"])}</strong>')
        if inputs:
            name = Html(f"{name} {_required(f['required'])}")
        described = _description(f["description"], "field-desc")
        if f["arguments"]:
            arguments = join(
                (
                    Html(f'<span class="mono">{esc(a["name"])}</span> : {_type_html(a["type"])}')
                    for a in f["arguments"]
                ),
                ", ",
            )
            described = Html(
                f'{described}<div class="small">{muted("Arguments :")} {arguments}</div>'
            )
        rows.append((name, _type_html(f["type"]), described))
    return table(("Champ", "Type", "Description"), rows, widths=(26, 30, 44))
