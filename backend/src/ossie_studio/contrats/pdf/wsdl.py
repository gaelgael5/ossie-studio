"""La lecture facile d'un contrat WSDL (ticket docflow 48c488ed, epic « Diffuser un contrat
d'API — page publique et PDF »), dans la fiche, sur la page publique et dans le PDF.

Gael (9 décembre 2026, choix « b ») : la fiche d'un contrat WSDL ne montrait que son XML,
très difficile à lire ; le partenaire lit un document, pas du code source. Une seule vue
(`wsdl_view`) sert les trois : la fiche la reçoit en JSON, la page publique et le PDF la
mettent en pages ici (`wsdl_content`) avec les mêmes mots (`wsdlReadable.*` de
`frontend/src/locales/fr.ts`).

La vue est tirée du lecteur WSDL (`parsers/wsdl.py`), 1.1 ou 2.0 :

- **les services** et leurs points d'accès : adresse, protocole (SOAP 1.1, SOAP 1.2, HTTP)
  et style, quand le fichier les donne ;
- **les opérations**, par interface (`portType`), dans l'ordre du fichier : documentation,
  ce qu'on envoie (le message d'entrée, ses parties et leur structure), ce qu'on reçoit,
  les erreurs possibles (fautes), l'action SOAP. Chacune porte son nom, celui des
  opérations du contrat et des schémas complémentaires ;
- **les types XSD**, rangés par sorte puis par nom : types complexes (champs avec leur
  type, obligatoire ou facultatif, au choix, répété, attribut ; type repris), types simples
  (valeurs permises, motif, longueurs, bornes), éléments. Un type anonyme s'affiche sous
  son champ ; un type nommé est cité par un lien vers sa description, si bien qu'un type
  qui se cite lui-même ne fait pas boucler le rendu ;
- **un type cité mais absent du fichier** garde son nom, sans lien, marqué « non décrit » ;
  **les imports** que le lecteur ne suit pas sont listés comme tels (rien n'est chargé) ;
- **les groupes réutilisables** (`xs:group`, `xs:attributeGroup`, ticket dd80c797) apportent
  leurs champs là où ils sont cités, avec les règles de la référence (facultatif, répété, au
  choix), comme le fait la conversion des schémas raw (`parsers/wsdl.py`). Un groupe absent
  du fichier est une ligne « champs du groupe », son nom marqué « non décrit » ; un groupe
  qui se cite lui-même n'est déplié qu'une fois.

**Un WSDL 2.0** (ticket 9ea15661) a la même présentation, avec ce que le 1.1 n'a pas, en
clés présentes pour lui seul (la vue d'un WSDL 1.1 ne change pas) : la version du WSDL
(`version`), le motif d'échange de chaque opération en mots simples (`pattern`, `PATTERNS`),
dont la phrase de l'opération est tirée, les opérations reçues d'une interface étendue
(`inherited` : l'interface qui les déclare ; une extension circulaire n'est suivie qu'une
fois) et les contenus spéciaux d'une entrée, d'une sortie ou d'une faute (`content` :
`#any`, `#none`, `#other`, `CONTENTS`). Le nombre d'opérations du contrat ne compte pas deux
fois une opération héritée.

La documentation du fichier (`wsdl:documentation`, `xs:documentation`) est du texte : ses
balises sont ôtées par le lecteur, elle n'est jamais interprétée comme du HTML et ne
charge rien.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any, Literal, NotRequired, TypedDict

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
from ossie_studio.parsers.base import ParserError
from ossie_studio.parsers.wsdl import (
    ATTRIBUTE_GROUP,
    GROUP,
    WSDL20_NS,
    XSD_NS,
    XSD_TYPES,
    Wsdl,
    WsdlMessageRef,
    WsdlOperation,
    WsdlPart,
    WsdlPortType,
    WsdlService,
    cited_group,
    local_name,
    occurs_many,
    occurs_optional,
    qname_local,
    qname_namespace,
    read_wsdl,
    xsd_children,
    xsd_documentation,
)

KINDS = ("complex", "simple", "element")
_NAME = re.compile(r"^[A-Za-z_][\w.-]*$")

# Les mots de l'écran (`wsdlReadable.*`).
KIND_GROUPS = {
    "complex": "Types complexes — des structures avec des champs",
    "simple": "Types simples — des valeurs et leurs règles",
    "element": "Éléments — ce qui circule dans les messages",
}
KIND_LABELS = {"complex": "type complexe", "simple": "type simple", "element": "élément"}
DERIVATIONS = {
    "extension": "Reprend tout ce que contient :",
    "restriction": "Repose sur :",
    "type": "De type :",
}
FACETS = {
    "length": "Longueur",
    "minLength": "Longueur minimale",
    "maxLength": "Longueur maximale",
    "pattern": "Motif",
    "minInclusive": "Minimum",
    "maxInclusive": "Maximum",
    "minExclusive": "Plus grand que",
    "maxExclusive": "Plus petit que",
    "totalDigits": "Chiffres au plus",
    "fractionDigits": "Décimales au plus",
}
GROUP_FIELDS = "champs du groupe"
SENTENCES = {
    "request": "On envoie une demande, le service répond.",
    "one_way": "On envoie un message, le service ne répond pas.",
    "notification": "Le service envoie un message, sans qu'on le demande.",
    "solicit": "Le service envoie une demande, on lui répond.",
}
# WSDL 2.0 : les motifs d'échange de la norme (`http://www.w3.org/ns/wsdl/<motif>`), en mots
# simples, et la phrase de l'opération qu'ils donnent.
PATTERNS = {
    "in-out": "demande et réponse",
    "in-opt-out": "demande, réponse facultative",
    "in-only": "envoi sans réponse",
    "robust-in-only": "envoi sans réponse, une erreur peut revenir",
    "out-in": "demande du service et réponse",
    "out-opt-in": "demande du service, réponse facultative",
    "out-only": "envoi du service, sans réponse",
    "robust-out-only": "envoi du service, sans réponse, une erreur peut revenir",
}
PATTERN_SENTENCES = {
    "in-out": "request",
    "in-opt-out": "request",
    "in-only": "one_way",
    "robust-in-only": "one_way",
    "out-in": "solicit",
    "out-opt-in": "solicit",
    "out-only": "notification",
    "robust-out-only": "notification",
}
PATTERN_LABEL = "Motif d'échange :"
INHERITED = "Héritée de l'interface {name}"
# WSDL 2.0 : les contenus spéciaux (`#any`, `#none`, `#other`).
CONTENTS = {
    "any": "N'importe quel contenu.",
    "none": "Rien.",
    "other": "Un contenu décrit hors XSD.",
}
VERSION_SENTENCE = "Ce contrat est écrit en WSDL {version}."


# --- La vue, commune à la fiche, à la page publique et au PDF --------------------------------


class FacetView(TypedDict):
    facet: str  # length, pattern… (`FACETS`)
    value: str


class RestrictionView(TypedDict):
    values: list[str]  # valeurs permises
    facets: list[FacetView]
    item: TypeText | None  # liste de valeurs (`xs:list`)
    members: list[TypeText]  # l'une des valeurs (`xs:union`)


class FieldView(TypedDict):
    name: str  # « * » : n'importe quel élément (`xs:any`)
    type: TypeText  # nom vide : structure anonyme, décrite par `fields`
    required: bool
    repeated: bool
    choice: bool  # un seul des champs du choix
    attribute: bool
    description: str  # texte (documentation XSD)
    restriction: RestrictionView | None
    fields: list[FieldView]
    # Présent et vrai seulement pour un groupe cité mais absent du fichier (ticket
    # dd80c797) : la ligne « champs du groupe `name` », son nom marqué « non décrit ».
    group: NotRequired[bool]


class StructureView(TypedDict):
    base: TypeText | None
    derivation: str  # extension | restriction | type (`DERIVATIONS`) | ""
    content: TypeText | None  # valeur d'un type complexe à contenu simple
    fields: list[FieldView]
    restriction: RestrictionView | None


class TypeView(StructureView):
    name: str
    kind: str  # complex | simple | element
    anchor: str
    description: str


class PartView(TypedDict):
    name: str
    type: TypeText  # l'élément ou le type de la partie
    structure: StructureView | None


class MessageView(TypedDict):
    name: str  # nom de la faute, ou du message
    message: str
    undescribed: bool  # message cité mais absent du fichier
    parts: list[PartView]
    # WSDL 2.0 : contenu spécial (`any`, `none`, `other`, cf. `CONTENTS`), sans parties.
    content: NotRequired[str]


class OperationView(TypedDict):
    name: str
    label: str  # opérations du contrat, schémas complémentaires
    description: str
    action: str  # action SOAP
    input: MessageView | None
    output: MessageView | None
    faults: list[MessageView]
    # WSDL 2.0 : le motif d'échange (une clé de `PATTERNS`, ou l'URI d'un autre motif) et,
    # pour une opération reçue d'une interface étendue, le nom de cette interface.
    pattern: NotRequired[str]
    inherited: NotRequired[str]


class InterfaceView(TypedDict):
    name: str
    description: str
    operations: list[OperationView]


class PortView(TypedDict):
    name: str
    address: str
    protocol: str
    style: str


class ServiceView(TypedDict):
    name: str
    description: str
    ports: list[PortView]


class WsdlView(TypedDict):
    kind: Literal["wsdl"]
    name: str
    description: str
    services: list[ServiceView]
    interfaces: list[InterfaceView]
    types: list[TypeView]
    imports: list[str]
    version: NotRequired[str]  # « 2.0 » : un WSDL 2.0 (absent pour un WSDL 1.1)


def wsdl_view(wsdl: Wsdl) -> WsdlView:
    """La lecture facile d'un WSDL 1.1 ou 2.0."""
    reader = _Reader(wsdl)
    namespaces = set(wsdl.schema_namespaces)
    # Un import par espace de noms seul, d'un schéma du fichier, n'est pas une lacune.
    imports = list(dict.fromkeys(i for i in wsdl.imports if i not in namespaces))
    view = WsdlView(
        kind="wsdl",
        name=wsdl.name,
        description=wsdl.documentation,
        services=[reader.service(s) for s in wsdl.services],
        interfaces=[reader.interface(p) for p in wsdl.port_types],
        types=reader.types(),
        imports=imports,
    )
    if wsdl.version != "1.1":
        view["version"] = wsdl.version
    return view


def pattern_key(uri: str) -> str:
    """`in-out` pour `http://www.w3.org/ns/wsdl/in-out` ; l'URI d'un motif hors norme."""
    short = uri.removeprefix(f"{WSDL20_NS}/")
    return short if short in PATTERNS else uri


def _text(name: str, anchor: str = "", *, undescribed: bool = False) -> TypeText:
    return TypeText(before="", name=name, after="", anchor=anchor, undescribed=undescribed)


def _anchors(prefix: str, names: Iterable[str]) -> dict[str, str]:
    return {
        name: f"{prefix}-{name if _NAME.match(name) else rank}"
        for rank, name in enumerate(names, start=1)
    }


def _sorted(names: Iterable[str]) -> list[str]:
    return sorted(names, key=lambda n: (n.casefold(), n))


_optional = occurs_optional
_many = occurs_many


def _missing_group(name: str, *, attribute: bool, repeated: bool, choice: bool) -> FieldView:
    """La ligne d'un groupe cité mais absent du fichier : ses champs sont inconnus."""
    return FieldView(
        name=name,
        type=_text(name, undescribed=True),
        required=False,
        repeated=repeated,
        choice=choice,
        attribute=attribute,
        description="",
        restriction=None,
        fields=[],
        group=True,
    )


class _Reader:
    """Les types XSD et les opérations d'un WSDL, écrits pour la lecture facile."""

    def __init__(self, wsdl: Wsdl) -> None:
        self.wsdl = wsdl
        self.complex_names = _sorted(wsdl.complex_types)
        self.simple_names = _sorted(wsdl.simple_types)
        self.element_names = _sorted(wsdl.elements)
        # Types et éléments ont chacun leurs noms : deux préfixes d'ancre.
        self.type_anchors = _anchors("wsdl-type", self.complex_names + self.simple_names)
        self.element_anchors = _anchors("wsdl-element", self.element_names)
        # Groupes en cours de dépliage (sorte, nom) : un groupe qui se cite ne l'est qu'une fois.
        self.expanding: set[tuple[str, str]] = set()

    # Les noms cités ---------------------------------------------------------------------

    def type_text(self, node: Any, value: str) -> TypeText:
        """Un type cité (`type="tns:Element"`, `base="xs:string"`)."""
        local = qname_local(value)
        builtin = qname_namespace(node, value) == XSD_NS or (
            ":" not in value and local in XSD_TYPES and local not in self.type_anchors
        )
        if builtin:
            return _text(local)
        anchor = self.type_anchors.get(local, "")
        return _text(local, anchor, undescribed=not anchor)

    def element_text(self, local: str) -> TypeText:
        anchor = self.element_anchors.get(local, "")
        return _text(local, anchor, undescribed=not anchor)

    # Les structures ---------------------------------------------------------------------

    def complex(self, node: Any) -> StructureView:
        base: TypeText | None = None
        derivation = ""
        content: TypeText | None = None
        fields: list[FieldView] = []
        for holder in (*xsd_children(node, "complexContent"), *xsd_children(node, "simpleContent")):
            simple_content = local_name(holder.tag)[1] == "simpleContent"
            for derived in (
                *xsd_children(holder, "extension"),
                *xsd_children(holder, "restriction"),
            ):
                value = derived.get("base")
                if value and simple_content:
                    content = self.type_text(derived, str(value))
                elif value:
                    base = self.type_text(derived, str(value))
                    derivation = local_name(derived.tag)[1]
                fields += self.particles(derived)
                fields += self.attributes(derived)
        fields += self.particles(node)
        fields += self.attributes(node)
        return StructureView(
            base=base, derivation=derivation, content=content, fields=fields, restriction=None
        )

    def simple(self, node: Any) -> tuple[TypeText | None, RestrictionView]:
        """Un type simple : le type sur lequel il repose, et ses règles."""
        base: TypeText | None = None
        found = RestrictionView(values=[], facets=[], item=None, members=[])
        for restriction in xsd_children(node, "restriction"):
            value = restriction.get("base")
            if value:
                base = self.type_text(restriction, str(value))
            found["values"] = [
                str(e.get("value")) for e in xsd_children(restriction, "enumeration")
            ]
            found["facets"] = [
                FacetView(facet=facet, value=str(f.get("value")))
                for facet in FACETS
                for f in xsd_children(restriction, facet)
            ]
        for listed in xsd_children(node, "list"):
            item = listed.get("itemType")
            found["item"] = self.type_text(listed, str(item)) if item else _text("")
        for union in xsd_children(node, "union"):
            found["members"] = [
                self.type_text(union, member)
                for member in str(union.get("memberTypes") or "").split()
            ]
        return base, found

    def particles(
        self, node: Any, *, optional: bool = False, repeated: bool = False, choice: bool = False
    ) -> list[FieldView]:
        """Les champs d'une séquence, d'un `all` ou d'un `choice`, imbriqués ou non."""
        out: list[FieldView] = []
        for child in node:
            ns, kind = local_name(child.tag)
            if ns != XSD_NS:
                continue
            if kind in ("sequence", "all", "choice"):
                out += self.particles(
                    child,
                    optional=optional or _optional(child),
                    repeated=repeated or _many(child),
                    choice=choice or kind == "choice",
                )
            elif kind in ("element", "any"):
                out.append(self.field(child, optional=optional, repeated=repeated, choice=choice))
            elif kind == GROUP:
                out += self.group(
                    child,
                    optional=optional or _optional(child),
                    repeated=repeated or _many(child),
                    choice=choice,
                )
        return out

    def group(self, node: Any, *, optional: bool, repeated: bool, choice: bool) -> list[FieldView]:
        """Les champs d'un groupe cité (`<xs:group ref>`), à sa place ; un groupe absent du
        fichier, une ligne qui le signale."""
        ref, local, target = cited_group(self.wsdl, node)
        if not ref:
            return []
        if target is None:
            return [_missing_group(local, attribute=False, repeated=repeated, choice=choice)]
        if (GROUP, local) in self.expanding:
            return []  # le groupe se cite : déjà déplié plus haut
        self.expanding.add((GROUP, local))
        try:
            return self.particles(target, optional=optional, repeated=repeated, choice=choice)
        finally:
            self.expanding.discard((GROUP, local))

    def field(self, node: Any, *, optional: bool, repeated: bool, choice: bool) -> FieldView:
        restriction: RestrictionView | None = None
        fields: list[FieldView] = []
        ref = node.get("ref")
        if local_name(node.tag)[1] == "any":
            name, shown = "*", _text("any")
        elif ref:
            name, shown = qname_local(str(ref)), self.element_text(qname_local(str(ref)))
        else:
            name = str(node.get("name") or "")
            shown, restriction, fields = self.inline(node)
        return FieldView(
            name=name,
            type=shown,
            required=not (optional or choice or _optional(node)),
            repeated=repeated or _many(node),
            choice=choice,
            attribute=False,
            description=xsd_documentation(node),
            restriction=restriction,
            fields=fields,
        )

    def inline(self, node: Any) -> tuple[TypeText, RestrictionView | None, list[FieldView]]:
        """Le type d'un élément ou d'un attribut : nommé, ou anonyme (décrit sur place)."""
        value = node.get("type")
        if value:
            return self.type_text(node, str(value)), None, []
        for complex_type in xsd_children(node, "complexType"):
            found = self.complex(complex_type)
            return found["base"] or found["content"] or _text(""), None, found["fields"]
        for simple_type in xsd_children(node, "simpleType"):
            base, restriction = self.simple(simple_type)
            return base or _text(""), restriction, []
        default = "anySimpleType" if local_name(node.tag)[1] == "attribute" else "anyType"
        return _text(default), None, []

    def attributes(self, node: Any) -> list[FieldView]:
        """Les attributs, et ceux des groupes d'attributs cités, dans l'ordre du fichier."""
        out: list[FieldView] = []
        for attribute in node:
            ns, kind = local_name(attribute.tag)
            if ns != XSD_NS:
                continue
            if kind == ATTRIBUTE_GROUP:
                out += self.attribute_group(attribute)
                continue
            if kind != "attribute":
                continue
            ref = attribute.get("ref")
            name = str(attribute.get("name") or qname_local(str(ref or "")))
            if not name:
                continue
            if ref:
                shown, restriction = _text(qname_local(str(ref))), None
            else:
                shown, restriction, _fields = self.inline(attribute)
            out.append(
                FieldView(
                    name=name,
                    type=shown,
                    required=attribute.get("use") == "required",
                    repeated=False,
                    choice=False,
                    attribute=True,
                    description=xsd_documentation(attribute),
                    restriction=restriction,
                    fields=[],
                )
            )
        return out

    def attribute_group(self, node: Any) -> list[FieldView]:
        ref, local, target = cited_group(self.wsdl, node)
        if not ref:
            return []
        if target is None:
            return [_missing_group(local, attribute=True, repeated=False, choice=False)]
        if (ATTRIBUTE_GROUP, local) in self.expanding:
            return []
        self.expanding.add((ATTRIBUTE_GROUP, local))
        try:
            return self.attributes(target)
        finally:
            self.expanding.discard((ATTRIBUTE_GROUP, local))

    def element(self, node: Any, *, expand: bool) -> StructureView:
        """La structure d'un élément. `expand` : un type complexe nommé montre aussi ses
        champs (sous une opération, pour voir le message sans quitter l'opération)."""
        value = node.get("type")
        if value:
            shown = self.type_text(node, str(value))
            named = self.wsdl.complex_types.get(shown["name"]) if shown["anchor"] else None
            fields = self.complex(named)["fields"] if expand and named is not None else []
            return StructureView(
                base=shown, derivation="type", content=None, fields=fields, restriction=None
            )
        for complex_type in xsd_children(node, "complexType"):
            return self.complex(complex_type)
        for simple_type in xsd_children(node, "simpleType"):
            base, restriction = self.simple(simple_type)
            return StructureView(
                base=base,
                derivation="restriction" if base else "",
                content=None,
                fields=[],
                restriction=restriction,
            )
        return StructureView(
            base=_text("anyType"), derivation="type", content=None, fields=[], restriction=None
        )

    def types(self) -> list[TypeView]:
        out: list[TypeView] = []
        for name in self.complex_names:
            node = self.wsdl.complex_types[name]
            out.append(self.type_view(name, "complex", self.complex(node), node))
        for name in self.simple_names:
            node = self.wsdl.simple_types[name]
            base, restriction = self.simple(node)
            structure = StructureView(
                base=base,
                derivation="restriction" if base else "",
                content=None,
                fields=[],
                restriction=restriction,
            )
            out.append(self.type_view(name, "simple", structure, node))
        for name in self.element_names:
            node = self.wsdl.elements[name]
            out.append(self.type_view(name, "element", self.element(node, expand=False), node))
        return out

    def type_view(self, name: str, kind: str, structure: StructureView, node: Any) -> TypeView:
        anchors = self.element_anchors if kind == "element" else self.type_anchors
        return TypeView(
            name=name,
            kind=kind,
            anchor=anchors[name],
            description=xsd_documentation(node),
            base=structure["base"],
            derivation=structure["derivation"],
            content=structure["content"],
            fields=structure["fields"],
            restriction=structure["restriction"],
        )

    # Les opérations et les services -----------------------------------------------------

    def part(self, part: WsdlPart) -> PartView:
        if part.kind == "element":
            node = self.wsdl.elements.get(part.target)
            structure = self.element(node, expand=True) if node is not None else None
            return PartView(
                name=part.name, type=self.element_text(part.target), structure=structure
            )
        if part.xsd:
            return PartView(name=part.name, type=_text(part.target), structure=None)
        anchor = self.type_anchors.get(part.target, "")
        named = self.wsdl.complex_types.get(part.target)
        return PartView(
            name=part.name,
            type=_text(part.target, anchor, undescribed=not anchor),
            structure=self.complex(named) if named is not None else None,
        )

    def message(self, ref: WsdlMessageRef) -> MessageView:
        if ref.content:  # WSDL 2.0 : `#any`, `#none`, `#other`
            return MessageView(
                name=ref.name, message="", undescribed=False, parts=[], content=ref.content
            )
        # Sans message : une faute WSDL 2.0 citée mais pas déclarée sur l'interface.
        parts = self.wsdl.messages.get(ref.message) if ref.message else None
        return MessageView(
            name=ref.name or ref.message,
            message=ref.message or ref.name,
            undescribed=parts is None,
            parts=[self.part(p) for p in parts or ()],
        )

    def interface(self, port_type: WsdlPortType) -> InterfaceView:
        operations = [self.operation(port_type, op, port_type) for op in port_type.operations]
        if self.wsdl.version != "1.1":
            names = {op.name for op in port_type.operations}
            for origin, op in self.inherited(port_type):
                if op.name not in names:
                    names.add(op.name)
                    operations.append(self.operation(port_type, op, origin))
        return InterfaceView(
            name=port_type.name, description=port_type.documentation, operations=operations
        )

    def inherited(self, port_type: WsdlPortType) -> list[tuple[WsdlPortType, WsdlOperation]]:
        """WSDL 2.0 : les opérations des interfaces que `port_type` étend, de proche en
        proche ; chaque interface n'est suivie qu'une fois (extension circulaire), une
        interface absente du fichier est ignorée."""
        by_name = {p.name: p for p in self.wsdl.port_types}
        seen = {port_type.name}
        out: list[tuple[WsdlPortType, WsdlOperation]] = []

        def walk(current: WsdlPortType) -> None:
            for name in current.extends:
                parent = by_name.get(name)
                if parent is None or name in seen:
                    continue
                seen.add(name)
                out.extend((parent, op) for op in parent.operations)
                walk(parent)

        walk(port_type)
        return out

    def operation(
        self, port_type: WsdlPortType, op: WsdlOperation, origin: WsdlPortType
    ) -> OperationView:
        """Une opération de `port_type`, déclarée par `origin` (elle-même, ou une interface
        WSDL 2.0 qu'elle étend)."""
        bindings = [b for b in self.wsdl.bindings.values() if b.port_type == port_type.name]
        if origin is not port_type:
            bindings += [b for b in self.wsdl.bindings.values() if b.port_type == origin.name]
        found = OperationView(
            name=op.name,
            label=op.name,
            description=op.documentation,
            action=next((b.actions[op.name] for b in bindings if op.name in b.actions), ""),
            input=self.message(op.input) if op.input else None,
            output=self.message(op.output) if op.output else None,
            faults=[self.message(f) for f in op.faults],
        )
        if self.wsdl.version != "1.1":
            found["pattern"] = pattern_key(op.pattern)
            if origin is not port_type:
                found["inherited"] = origin.name
        return found

    def service(self, service: WsdlService) -> ServiceView:
        ports = []
        for port in service.ports:
            binding = self.wsdl.bindings.get(port.binding)
            ports.append(
                PortView(
                    name=port.name,
                    address=port.address,
                    protocol=binding.protocol if binding else "",
                    style=binding.style if binding else "",
                )
            )
        return ServiceView(name=service.name, description=service.documentation, ports=ports)


# --- Le PDF et la page publique -------------------------------------------------------------


def wsdl_render(data: bytes, _rel: str, contract: Contract, name: str) -> PdfContent:
    """Le contenu d'une version WSDL. Lève ContractError si le fichier ne se lit pas."""
    try:
        wsdl = read_wsdl(data)
    except ParserError as exc:
        detail = exc.detail or exc.code
        raise ContractError("contract_version_content_unreadable", f"{name} · {detail}") from None
    return wsdl_content(wsdl_view(wsdl), contract)


wsdl_pdf_reader = api_reader(wsdl_render)


def wsdl_content(view: WsdlView, contract: Contract) -> PdfContent:
    """La vue `view` mise en pages."""
    return PdfContent(
        title=_title(view),
        body=Html(
            _presentation(view) + _operations(view, contract) + _types(view) + _imports(view)
        ),
    )


def operation_count(view: WsdlView) -> int:
    """Les opérations du contrat ; une opération héritée (WSDL 2.0) compte une fois."""
    return sum(1 for i in view["interfaces"] for op in i["operations"] if not op.get("inherited"))


def protocols(view: WsdlView) -> list[str]:
    return list(
        dict.fromkeys(p["protocol"] for s in view["services"] for p in s["ports"] if p["protocol"])
    )


def _title(view: WsdlView) -> Html:
    rows = [
        ("Services", esc(str(len(view["services"])))),
        ("Opérations", esc(str(operation_count(view)))),
        ("Types décrits", esc(str(len(view["types"])))),
        ("Protocole", esc(", ".join(protocols(view)) or "non précisé")),
    ]
    return Html(f'<section class="api-facts"><h2>Le contrat WSDL</h2>{facts(rows)}</section>')


def lead_sentence(view: WsdlView) -> str:
    """« Ce contrat propose 3 opérations. »"""
    total = operation_count(view)
    if total == 0:
        return "Ce contrat ne décrit aucune opération : il ne contient que des types."
    return f"Ce contrat propose {total} opération{'s' if total > 1 else ''}."


def _presentation(view: WsdlView) -> Html:
    parts = [Html(f'<p class="lead">{esc(lead_sentence(view))}</p>')]
    if "version" in view:
        version = VERSION_SENTENCE.format(version=view["version"])
        parts.append(Html(f'<p class="technical">{esc(version)}</p>'))
    parts += [text_html(view["description"], "op-desc"), tag("h3", esc("Les services"))]
    if not view["services"]:
        parts.append(Html(f'<p class="muted">{esc("Le fichier ne donne aucun service.")}</p>'))
    for service in view["services"]:
        parts.append(tag("h4", esc(service["name"])))
        parts.append(text_html(service["description"], "op-desc"))
        rows = [
            (
                mono(p["name"]),
                mono(p["address"]) if p["address"] else muted("non précisée"),
                esc(p["protocol"] or "—"),
                esc(p["style"] or "—"),
            )
            for p in service["ports"]
        ]
        if rows:
            headers = ("Point d'accès", "Adresse", "Protocole", "Style")
            parts.append(table(headers, rows, widths=(24, 44, 16, 16)))
    return Html(
        f'<section class="api-presentation"><h2>Présentation du contrat</h2>{join(parts)}</section>'
    )


def _operations(view: WsdlView, contract: Contract) -> Html:
    if not view["interfaces"]:
        return Html("")
    parts: list[Html] = []
    for interface in view["interfaces"]:
        parts.append(tag("h3", esc(f"Interface {interface['name']}"), "op-group"))
        parts.append(text_html(interface["description"], "op-desc"))
        parts.extend(_operation(op, contract) for op in interface["operations"])
    return Html(f'<section class="api-operations"><h2>Les opérations</h2>{join(parts)}</section>')


def sentence_key(op: OperationView) -> str:
    """La phrase de l'opération : d'après son motif d'échange (WSDL 2.0), sinon d'après
    son entrée et sa sortie."""
    pattern = op.get("pattern", "")
    if pattern in PATTERN_SENTENCES:
        return PATTERN_SENTENCES[pattern]
    if op["input"] and op["output"]:
        return "request"
    return "one_way" if op["input"] else "notification"


def sentence(op: OperationView) -> str:
    return SENTENCES[sentence_key(op)]


def _pattern(op: OperationView) -> Html:
    if "pattern" not in op:
        return Html("")
    words = PATTERNS.get(op["pattern"])
    shown = esc(words) if words else mono(op["pattern"])
    return Html(f'<p class="technical">{muted(PATTERN_LABEL)} {shown}</p>')


def _operation(op: OperationView, contract: Contract) -> Html:
    head = (
        f'<span class="verb verb-soap">{esc("Opération")}</span>'
        f' <span class="mono op-path">{esc(op["name"])}</span>'
    )
    faults = (
        f'<div class="faults">{tag("h5", esc("Les erreurs possibles"))}'
        f"{join(_message(f) for f in op['faults'])}</div>"
        if op["faults"]
        else ""
    )
    action = (
        f'<p class="technical">{muted("Action SOAP :")} {mono(op["action"])}</p>'
        if op["action"]
        else ""
    )
    inherited = (
        f'<p class="muted">{esc(INHERITED.format(name=op["inherited"]))}</p>'
        if op.get("inherited")
        else ""
    )
    return Html(
        '<article class="op op-soap">'
        f'<h4 class="op-head">{head}</h4>{inherited}'
        f'<p class="sentence">{esc(sentence(op))}</p>{_pattern(op)}'
        f"{text_html(op['description'], 'op-desc')}"
        '<div class="give-get">'
        f'<div class="give">{tag("h5", esc("Ce que tu envoies"))}{_message(op["input"])}</div>'
        f'<div class="get">{tag("h5", esc("Ce que tu reçois"))}{_message(op["output"])}</div>'
        f"</div>{faults}{action}"
        f"{operation_schemas_html(schemas_of(contract, op['label']), 'h5')}"
        "</article>"
    )


def _message(message: MessageView | None) -> Html:
    if message is None:
        return Html(f'<p class="muted">{esc("Rien.")}</p>')
    if message.get("content"):
        label = f"{esc(message['name'])} — " if message["name"] else ""
        return Html(f'<p class="muted">{label}{esc(CONTENTS[message["content"]])}</p>')
    if message["undescribed"]:
        return Html(f"<p>{type_html(_text(message['message'], undescribed=True))}</p>")
    if not message["parts"]:
        return Html(f'<p class="muted">{esc("Un message vide.")}</p>')
    parts = []
    for part in message["parts"]:
        label = f"{muted(part['name'])} — " if part["name"] else ""
        parts.append(Html(f'<p class="part">{label}{type_html(part["type"])}</p>'))
        if part["structure"] is not None:
            parts.append(_structure(part["structure"], empty=False))
    return join(parts)


def _types(view: WsdlView) -> Html:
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
    body = join(
        (head, text_html(typedef["description"], "object-desc"), _structure(typedef, empty=True))
    )
    return Html(f'<article class="object" id="{typedef["anchor"]}">{body}</article>')


def _structure(structure: StructureView, *, empty: bool) -> Html:
    """Le type repris, le contenu, les règles et les champs d'une structure ; `empty` :
    dire « Pas de champ » quand il n'y a rien."""
    parts: list[Html] = []
    if structure["base"] is not None:
        label = DERIVATIONS.get(structure["derivation"], DERIVATIONS["type"])
        parts.append(Html(f"<p>{esc(label)} {type_html(structure['base'])}</p>"))
    if structure["content"] is not None:
        parts.append(Html(f"<p>{esc('Contenu :')} {type_html(structure['content'])}</p>"))
    if structure["restriction"] is not None:
        parts.append(_restriction(structure["restriction"], "rules"))
    if structure["fields"]:
        parts.append(_fields(structure["fields"]))
    if not parts and empty:
        parts.append(Html(f'<p class="muted">{esc("Pas de champ.")}</p>'))
    return join(parts)


def restriction_lines(restriction: RestrictionView) -> list[Html]:
    lines: list[Html] = []
    if restriction["values"]:
        values = join((mono(v) for v in restriction["values"]), ", ")
        lines.append(Html(f"{esc('Valeurs permises :')} {values}"))
    if restriction["facets"]:
        lines.append(
            join(
                (
                    Html(f"{esc(FACETS[f['facet']] + ' :')} {mono(f['value'])}")
                    for f in restriction["facets"]
                ),
                " · ",
            )
        )
    if restriction["item"] is not None:
        lines.append(Html(f"{esc('Liste de :')} {type_html(restriction['item'])}"))
    if restriction["members"]:
        members = join((type_html(m) for m in restriction["members"]), ", ")
        lines.append(Html(f"{esc("L'un de :")} {members}"))
    return lines


def _restriction(restriction: RestrictionView, cls: str) -> Html:
    return join(Html(f'<p class="{cls}">{line}</p>') for line in restriction_lines(restriction))


def _pills(f: FieldView) -> Html:
    pills = [
        Html('<span class="pill">au choix</span>') if f["choice"] else required_html(f["required"])
    ]
    if f["repeated"]:
        pills.append(Html('<span class="pill">répété</span>'))
    if f["attribute"]:
        pills.append(Html('<span class="pill">attribut</span>'))
    return join(pills, " ")


def _rows(fields: Sequence[FieldView], prefix: str = "") -> Iterable[tuple[Html, Html, Html]]:
    """Les champs à plat : un champ d'une structure anonyme s'écrit `parent.champ`."""
    for f in fields:
        if f.get("group"):
            # Un groupe absent du fichier : « champs du groupe », son nom non décrit.
            yield muted(GROUP_FIELDS), type_html(f["type"]), Html("")
            continue
        path = f"{prefix}{f['name']}"
        name = Html(f'<strong class="mono">{esc(path)}</strong> {_pills(f)}')
        shown = type_html(f["type"]) if f["type"]["name"] else muted("structure")
        if f["restriction"] is not None:
            shown = Html(f"{shown}{_restriction(f['restriction'], 'small')}")
        yield name, shown, text_html(f["description"], "field-desc")
        yield from _rows(f["fields"], f"{path}.")


def _fields(fields: Sequence[FieldView]) -> Html:
    return table(("Champ", "Type", "Description"), list(_rows(fields)), widths=(34, 30, 36))


def _imports(view: WsdlView) -> Html:
    if not view["imports"]:
        return Html("")
    sentence_text = (
        "Le contrat cite ces fichiers sans les contenir. Ils ne sont pas lus : "
        "les types qu'ils décrivent sont marqués « non décrit »."
    )
    return Html(
        '<section class="api-imports"><h2>Les fichiers importés</h2>'
        f"<p>{esc(sentence_text)}</p>{bullet_list([mono(i) for i in view['imports']])}</section>"
    )
