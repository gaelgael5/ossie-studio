"""Retouches ciblées du texte d'un fichier XML de la cartographie (BPMN, DMN).

Ossie garde ces fichiers **tels quels** : il n'y change que ce qui doit l'être (l'`id`
du document, une référence `urban:reference` vers un objet), par des retouches du
texte. Un fichier venu d'un autre outil garde ses préfixes, ses extensions, ses
commentaires et son dessin (enabler 1d35290d pour le BPMN, c68594d6 pour le DMN).

La référence est l'extension des composants `urban-bpmn` et `urban-dmn`, même balise
et même espace de noms : `<urban:reference cle="…" type="…"/>` dans
`extensionElements`, ignorée par les autres outils.

Les tags gouvernés d'un processus ou d'une décision (ticket 7658c23f) sont rangés à côté,
dans le même `extensionElements` et le même espace de noms :
`<urban:tags><urban:tag>finance</urban:tag></urban:tags>`. Un conteneur plutôt que des
`urban:tag` isolés : un conteneur présent mais vide dit « aucun tag » (l'agent qui retire
tous les tags), son absence dit « l'écriture ne donne pas les tags » (éditeur, import),
comme la clé `tags` absente ou vide d'un modèle (ticket ee5256c9). Ossie n'écrit jamais
de conteneur vide. Les schémas BPMN 2.0 et DMN admettent tout élément d'un autre espace
de noms dans `extensionElements` (`xsd:any namespace="##other"`, `lax`) : le fichier
reste valide sans nouvelle version des composants urban-*.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable, Iterable
from xml.etree.ElementTree import Element

from ossie_studio.cartographie.errors import CartographieError

URBAN_NS = "https://github.com/gaelgael5/urban-bpmn/schema/1.0"

# Le corps d'une balise jusqu'à son `>` final : les valeurs entre guillemets sont sautées
# d'un bloc, car `>` (et `/>`) y est permis tel quel en XML (ticket ebc23784 : `[^>]*`
# coupait `name="a -> b"` et la retouche rendait le fichier illisible).
_TAG_BODY = r"""(?:[^>"']|"[^"]*"|'[^']*')*"""
_TAG_END = re.compile(_TAG_BODY + ">")
_START_TAG = r"<(?:(?P<prefix>[A-Za-z_][\w.-]*):)?{name}(?=[\s/>])" + _TAG_BODY + ">"
# Un attribut entier, valeur comprise (groupe 3) : parcourus dans l'ordre, chacun consomme
# sa valeur, si bien qu'un ` id="x"` écrit DANS une valeur n'est jamais pris pour un
# attribut (ticket 04660086 ; une recherche directe de `\sid=` le trouvait).
_ATTR = re.compile(r"""\s([A-Za-z_][\w.:-]*)\s*=\s*(["'])(.*?)\2""", re.DOTALL)
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def _attribute(tag: str, name: str) -> re.Match[str] | None:
    return next((m for m in _ATTR.finditer(tag) if m.group(1) == name), None)


def attribute_value(text: str, element: str, name: str) -> str | None:
    """La valeur (entités décodées) de l'attribut `name` du premier `element`, ou None
    (élément ou attribut absent)."""
    tag = start_tag(text, element)
    found = _attribute(tag.group(0), name) if tag is not None else None
    return html.unescape(found.group(3)) if found is not None else None


def start_tag(text: str, name: str, start: int = 0) -> re.Match[str] | None:
    """La première balise ouvrante `<x:name …>` (ou sans préfixe) à partir de `start`,
    hors commentaires et instructions."""
    pattern = re.compile(_START_TAG.format(name=re.escape(name)), re.DOTALL)
    position = start
    while True:
        found = pattern.search(text, position)
        if found is None:
            return None
        before = text[: found.start()]
        if before.rfind("<!--") > before.rfind("-->"):  # dans un commentaire
            position = found.end()
            continue
        return found


def escape_attr(value: str) -> str:
    """Une valeur d'attribut XML (entre guillemets doubles)."""
    return (
        value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
    )


def reference_xml(key: str, type_slug: str) -> str:
    """La référence vers un objet, l'espace de noms déclaré sur elle."""
    type_attr = f' type="{type_slug}"' if type_slug else ""
    return f'<urban:reference xmlns:urban="{URBAN_NS}" cle="{key}"{type_attr}/>'


def without_urban_references(text: str, inner: str) -> str:
    """`inner` sans ses références `urban:reference`, quel que soit leur préfixe : celui
    déclaré en tête du fichier (bpmn.io) ou sur la balise elle-même (Ossie)."""
    return _without_urban(text, inner, "reference")


def _without_urban(text: str, inner: str, local: str) -> str:
    """`inner` sans ses éléments `urban:<local>` (vides ou non), pour chaque préfixe lié à
    l'espace de noms urban dans le fichier."""
    declared = re.findall(r"xmlns:([A-Za-z_][\w.-]*)\s*=\s*[\"']" + re.escape(URBAN_NS), text)
    for prefix in set(declared):
        name = re.escape(prefix) + ":" + re.escape(local)
        inner = re.sub(rf"<{name}(?=[\s/>]){_TAG_BODY}/>", "", inner)
        inner = re.sub(rf"<{name}(?=[\s/>]){_TAG_BODY}>.*?</{name}\s*>", "", inner, flags=re.DOTALL)
    return inner


def direct_child(text: str, start: int, position: int) -> bool:
    """Vrai si la balise en `position` est un enfant direct de l'élément ouvert juste
    avant `start` : seul du blanc ou des commentaires les séparent."""
    return _COMMENT.sub("", text[start:position]).strip() == ""


def with_id(text: str, element: str, key: str, missing: str) -> str:
    """Le même texte, l'`id` du premier `element` remplacé par la clé (ajouté s'il
    manque). Rien d'autre ne change. Sans `element` : CartographieError `missing`."""
    tag = start_tag(text, element)
    if tag is None:
        raise CartographieError(missing)
    original = tag.group(0)
    found = _attribute(original, "id")
    if found:
        changed = original[: found.start(3)] + key + original[found.end(3) :]
    else:
        name_end = len(tag.group("prefix") or "") + (2 if tag.group("prefix") else 1)
        name_end += len(element)
        changed = f'{original[:name_end]} id="{key}"{original[name_end:]}'
    return text[: tag.start()] + changed + text[tag.end() :]


def with_name(text: str, element: str, name: str, missing: str) -> str:
    """Le même texte, le nom du premier `element` remplacé (ajouté s'il manque)."""
    tag = start_tag(text, element)
    if tag is None:
        raise CartographieError(missing)
    original = tag.group(0)
    value = escape_attr(name)
    found = _attribute(original, "name")
    if found:
        changed = original[: found.start(3)] + value + original[found.end(3) :]
    else:
        name_end = len(f"{tag.group('prefix')}:" if tag.group("prefix") else "") + len(element) + 1
        changed = f'{original[:name_end]} name="{value}"{original[name_end:]}'
    return text[: tag.start()] + changed + text[tag.end() :]


def _after_leading(text: str, position: int, leading: Iterable[str]) -> int:
    """La position après les premiers enfants directs nommés dans `leading` (par
    exemple `documentation` en BPMN, `description` en DMN, qui précèdent
    `extensionElements` dans les schémas)."""
    names = tuple(leading)
    while names:
        rest = text[position:]
        stripped = _COMMENT.sub(lambda m: " " * len(m.group(0)), rest)
        offset = len(stripped) - len(stripped.lstrip())
        found = re.match(r"<(?:(?P<prefix>[A-Za-z_][\w.-]*):)?(?P<name>[\w.-]+)", stripped[offset:])
        if found is None or found.group("name") not in names:
            return position
        prefix = f"{found.group('prefix')}:" if found.group("prefix") else ""
        # La fin de la balise, guillemets sautés (ticket ebc23784) : un `/>` dans une valeur
        # d'attribut la faisait prendre pour un enfant vide.
        tag_end = _TAG_END.match(text, position + offset)
        if tag_end is None:
            return position
        open_end = tag_end.end() - 1
        if text[open_end - 1] == "/":  # enfant vide, écrit en une balise
            position = open_end + 1
            continue
        closing = f"</{prefix}{found.group('name')}>"
        close = text.find(closing, open_end)
        if close == -1:
            return position
        position = close + len(closing)
    return position


def with_extension(
    text: str,
    element: str,
    edit: Callable[[str], str],
    *,
    missing: str,
    leading: Iterable[str] = (),
) -> str:
    """Le même texte, le contenu du `extensionElements` direct du premier `element` passé
    par `edit` (qui reçoit le contenu actuel, vide sans conteneur, et rend le nouveau).
    Le conteneur est créé au besoin, après les enfants `leading` (l'ordre du schéma), et
    retiré s'il ne reste que du blanc ; le reste du fichier est intact. Partagé par la
    référence (`with_reference`) et les tags (`with_urban_tags`, ticket 7658c23f)."""
    tag = start_tag(text, element)
    if tag is None:
        raise CartographieError(missing)
    prefix = f"{tag.group('prefix')}:" if tag.group("prefix") else ""
    opening = tag.group(0)
    if opening.endswith("/>"):  # élément vide, écrit en une balise
        added = edit("")
        if not added:
            return text
        body = f"<{prefix}extensionElements>{added}</{prefix}extensionElements>"
        return (
            text[: tag.start()] + opening[:-2].rstrip() + ">" + body + f"</{prefix}{element}>"
            + text[tag.end() :]
        )  # fmt: skip
    after = _after_leading(text, tag.end(), leading)
    close = text.find(f"</{prefix}{element}>", tag.end())
    ext = start_tag(text, "extensionElements", after)
    direct = ext is not None and close != -1 and ext.start() < close
    if ext is not None and direct and direct_child(text, after, ext.start()):
        ext_prefix = f"{ext.group('prefix')}:" if ext.group("prefix") else ""
        if ext.group(0).endswith("/>"):  # conteneur vide, écrit en une balise
            added = edit("")
            if not added:
                return text[: ext.start()] + text[ext.end() :]
            body = f"<{ext_prefix}extensionElements>{added}</{ext_prefix}extensionElements>"
            return text[: ext.start()] + body + text[ext.end() :]
        ext_close = text.find(f"</{ext_prefix}extensionElements>", ext.end())
        inner = edit(text[ext.end() : ext_close])
        if not inner.strip():  # plus rien : le conteneur part aussi
            end = ext_close + len(f"</{ext_prefix}extensionElements>")
            return text[: ext.start()] + text[end:]
        return text[: ext.end()] + inner + text[ext_close:]
    added = edit("")
    if not added:
        return text
    body = f"<{prefix}extensionElements>{added}</{prefix}extensionElements>"
    return text[:after] + body + text[after:]


def with_reference(
    text: str,
    element: str,
    key: str | None,
    type_slug: str,
    *,
    missing: str,
    leading: Iterable[str] = (),
) -> str:
    """Le même texte, le premier `element` rattaché à l'objet `key` (None : rattachement
    retiré). Seule la référence change, dans son `extensionElements` (créé au besoin,
    après les enfants `leading`, retiré s'il ne reste rien) ; le reste est intact."""
    reference = reference_xml(key, type_slug) if key is not None else ""
    return with_extension(
        text,
        element,
        lambda inner: reference + without_urban_references(text, inner),
        missing=missing,
        leading=leading,
    )


def tags_xml(tags: Iterable[str]) -> str:
    """Les tags gouvernés d'un diagramme XML (ticket 7658c23f), l'espace de noms déclaré
    sur le conteneur comme pour la référence :
    `<urban:tags xmlns:urban="…"><urban:tag>finance</urban:tag></urban:tags>`.
    Aucun tag : rien (jamais de conteneur vide écrit par Ossie)."""
    values = "".join(f"<urban:tag>{escape_text(t)}</urban:tag>" for t in tags)
    return f'<urban:tags xmlns:urban="{URBAN_NS}">{values}</urban:tags>' if values else ""


def without_urban_tags(text: str, inner: str) -> str:
    """`inner` sans son conteneur de tags `urban:tags`, quel que soit son préfixe."""
    return _without_urban(text, inner, "tags")


def with_urban_tags(
    text: str, element: str, tags: Iterable[str], *, missing: str, leading: Iterable[str] = ()
) -> str:
    """Le même texte, les tags du premier `element` remplacés (aucun : conteneur retiré, et
    `extensionElements` aussi s'il ne garde rien d'autre). Les tags suivent ce que le
    conteneur porte déjà (la référence d'abord) ; ajouter puis retirer rend le fichier à
    l'octet près quand l'élément n'est pas écrit en une balise vide."""
    added = tags_xml(tags)

    def edit(inner: str) -> str:
        kept = without_urban_tags(text, inner)
        if not added:
            return kept
        # Avant le blanc qui précède la balise fermante : le conteneur garde sa mise en page.
        body = kept.rstrip()
        return body + added + kept[len(body) :]

    return with_extension(text, element, edit, missing=missing, leading=leading)


def urban_tags_of(extension: Element | None) -> tuple[str, ...] | None:
    """Les tags rangés dans un `extensionElements` déjà lu (ticket 7658c23f) : le texte de
    chaque `urban:tag` du premier `urban:tags`, sans blanc ni vide, dans l'ordre écrit.
    None : pas de conteneur (l'écriture ne donne pas les tags et garde ceux du fichier) ;
    un conteneur vide donne `()` (l'écriture les retire tous)."""
    if extension is None:
        return None
    container = next((c for c in extension if c.tag == f"{{{URBAN_NS}}}tags"), None)
    if container is None:
        return None
    values = ("".join(c.itertext()).strip() for c in container if c.tag == f"{{{URBAN_NS}}}tag")
    return tuple(v for v in values if v)


def escape_text(value: str) -> str:
    """Un texte d'élément XML."""
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _first_child(text: str, position: int, child: str) -> tuple[int, int] | None:
    """Le premier enfant direct `child` (début, fin) de l'élément ouvert juste avant
    `position`, s'il vient avant tout autre enfant (commentaires et blancs sautés)."""
    blanked = _COMMENT.sub(lambda m: " " * len(m.group(0)), text[position:])
    offset = len(blanked) - len(blanked.lstrip())
    found = re.match(
        rf"<(?:(?P<prefix>[A-Za-z_][\w.-]*):)?{re.escape(child)}(?=[\s/>])", blanked[offset:]
    )
    if found is None:
        return None
    start = position + offset
    tag_end = _TAG_END.match(text, start)
    if tag_end is None:
        return None
    if text[tag_end.end() - 2] == "/":  # enfant vide, écrit en une balise
        return start, tag_end.end()
    prefix = f"{found.group('prefix')}:" if found.group("prefix") else ""
    close = re.compile(rf"</{re.escape(prefix + child)}\s*>").search(text, tag_end.end())
    return (start, close.end()) if close else None


def with_first_text_child(text: str, element: str, child: str, value: str, missing: str) -> str:
    """Le même texte, le premier enfant `child` du premier `element` porté à `value` :
    remplacé, ajouté en tête de l'élément, ou retiré si `value` est vide. En tête, parce
    que `documentation` (BPMN) et `description` (DMN) précèdent tout autre enfant dans
    leur schéma. L'enfant ajouté reprend le blanc qui suit la balise ouvrante et le
    retrait l'emporte avec lui : ajouter puis retirer rend le fichier à l'octet près."""
    tag = start_tag(text, element)
    if tag is None:
        raise CartographieError(missing)
    prefix = f"{tag.group('prefix')}:" if tag.group("prefix") else ""
    opening = tag.group(0)
    body = f"<{prefix}{child}>{escape_text(value)}</{prefix}{child}>" if value else ""
    if opening.endswith("/>"):  # élément vide, écrit en une balise
        if not value:
            return text
        closed = opening[:-2].rstrip() + ">" + body + f"</{prefix}{element}>"
        return text[: tag.start()] + closed + text[tag.end() :]
    found = _first_child(text, tag.end(), child)
    if found is not None:
        start, end = found
        if value:
            return text[:start] + body + text[end:]
        before = text[tag.end() : start]
        blank = len(before) - len(before.rstrip())
        return text[: start - blank] + text[end:]
    if not value:
        return text
    after = text[tag.end() :]
    indent = after[: len(after) - len(after.lstrip())]
    return text[: tag.end()] + indent + body + text[tag.end() :]
