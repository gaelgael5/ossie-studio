"""Écran d'un type de cartographie : « Liens vers les référentiels » (ticket 43478978).

Un bloc de l'écran du type lie des propriétés du type à la clé d'un référentiel ;
le lien s'écrit dans le fichier d'extension du type
(`cartographie/types/<slug>.extend.yaml`), dans le brouillon de la personne. Les
règles et le format sont ceux de `cartographie/referentiel_links.py`, jamais refaits
ici. La fiche d'un objet prend ses choix de valeurs ici (`…/referentiels/valeurs`).
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import api_error, cartographie_target, draft_states
from ossie_studio.api.common import CartographieRead, CartographieWrite, ReferentielsWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.constraints import TYPE
from ossie_studio.cartographie.display import (
    DISPLAY_KEY,
    ICONS_REFERENTIEL,
    MAX_RULES,
    DisplayRule,
    check_rules,
    display_section,
    ensure_icons,
    read_icons,
)
from ossie_studio.cartographie.errors import CartographieError, problem_payload
from ossie_studio.cartographie.labels import MAX_LABELS, TypeLabel
from ossie_studio.cartographie.object_links import allowed_payload
from ossie_studio.cartographie.presentations import (
    MAX_COLUMNS,
    MAX_PRESENTATIONS,
    MAX_TREE_LABELS,
    TREEMAP,
    Column,
    Presentation,
    Size,
    TreeLabel,
)
from ossie_studio.cartographie.referentiel_links import (
    KeyIndex,
    ReferentielInfo,
    ReferentielLink,
    extend_path,
    property_kind,
    read_infos,
    shown,
    write_extend_sections,
)
from ossie_studio.cartographie.space import (
    Cartographie,
    constraint_index,
    read_cartographie,
    save_allowed_links,
    save_definition,
    save_labels,
    save_links,
    save_locks,
    save_presentations,
    save_views,
)
from ossie_studio.cartographie.type_locks import TypeLocks
from ossie_studio.cartographie.views import MAX_VIEWS, view_from_entry
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.property_display import DISPLAY_KEY as SETTINGS_DISPLAY_KEY
from ossie_studio.referentiels.values import key_of, label_of
from ossie_studio.schema_extend import PROPERTIES_KEY, properties_section
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/cartographie")

# Valeurs proposées au plus par lien sur la fiche d'un objet (au-delà : `truncated`).
MAX_CHOICES = 5000
# Une propriété qui décrit la valeur, montrée à côté de sa clé dans la liste.
_HINT_NAMES = ("libelle", "label", "nom", "name", "title", "titre", "description")


class LinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    referentiel: str = Field(min_length=1, max_length=200)
    proprietes: dict[str, str]


class LinksBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    links: list[LinkBody] = Field(default_factory=list, max_length=100)


def _type_or_404(space: Cartographie, slug: str) -> None:
    if slug not in space.types:
        raise ApiError("carto_type_not_found", status_code=404, slug=slug)


def _payload(
    space: Cartographie,
    slug: str,
    infos: dict[str, ReferentielInfo],
    states: dict[str, str],
) -> dict[str, Any]:
    """Les liens du type (avec leur référentiel, leurs problèmes et le nombre d'objets
    dont la valeur manque), les référentiels qu'on peut viser, et les propriétés
    simples du type qu'on peut lier."""
    path = extend_path(slug)
    objects = {p for p, _o in space.objects_of(slug)}
    problems = [p for p in space.problems if p.path == path]
    absent = [
        p for p in space.problems if p.code == "property_referentiel_unknown" and p.path in objects
    ]
    links = []
    for link in space.links.get(slug, []):
        info = infos.get(link.referentiel) or ReferentielInfo(link.referentiel, error="missing")
        mine = set(link.properties)
        links.append(
            {
                **link.payload(),
                "target": info.payload(),
                "problems": [problem_payload(p) for p in problems if p.field in mine],
                "absent": sum(1 for p in absent if p.field in mine),
            }
        )
    props = space.type_properties(slug)
    state = states.get(path)
    return {
        "slug": slug,
        "path": path,
        "state": state if state in ("created", "modified") else None,
        "links": links,
        # Problèmes du fichier entier (illisible) ou d'aucun lien en particulier.
        "problems": [problem_payload(p) for p in problems if not p.field],
        "referentiels": [
            i.payload() for i in sorted(infos.values(), key=lambda i: (i.title.casefold(), i.name))
        ],
        "properties": [
            {
                "name": name,
                "title": str(schema.get("title") or name) if isinstance(schema, dict) else name,
                "type": kind,
            }
            for name, schema in props.items()
            if (kind := property_kind(schema)) is not None
        ],
    }


def _read(root: Path, slug: str) -> tuple[Cartographie, dict[str, ReferentielInfo]]:
    space = read_cartographie(root)
    _type_or_404(space, slug)
    return space, read_infos(root)


@router.get("/types/{slug}/referentiels")
async def get_links(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Les liens du type vers des référentiels, et de quoi en ajouter."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        space, infos = await target.read(lambda root: _read(root, slug))
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return _payload(space, slug, infos, await draft_states(conn, workdir, branch_id))


@router.put("/types/{slug}/referentiels")
async def save_links_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: LinksBody,
) -> dict[str, object]:
    """Remplace les liens du type (fichier d'extension, dans le brouillon). Chaque
    lien couvre toute la clé du référentiel, de même type ; une propriété n'est liée
    qu'une fois. Refus `carto_type_links_invalid` avec les problèmes."""
    links = [ReferentielLink(b.referentiel, dict(b.proprietes)) for b in body.links]
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _saved, revision = await target.write(
            f"liens du type {slug} vers les référentiels",
            lambda root: save_links(root, slug, links),
        )
        space, infos = await target.read(lambda root: _read(root, slug))
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    states = await draft_states(conn, workdir, branch_id)
    return {**_payload(space, slug, infos, states), "revision": revision}


def _hint(value: dict[str, Any], key: list[str]) -> str:
    for name in _HINT_NAMES:
        if name not in key and isinstance(value.get(name), str) and value[name]:
            return str(value[name])
    for name, part in value.items():
        if name not in key and isinstance(part, str) and part:
            return part
    return ""


def _choice_text(
    value: dict[str, Any], key: list[str], parts: tuple[Any, ...], label: str | None
) -> dict[str, str]:
    """Le libellé d'un choix et son indice. Avec un label (`x-label`, ticket 16802124) :
    le label, et la clé en indice pour distinguer deux labels identiques ; un label vide
    montre la clé. Sans label : la clé et la première propriété parlante, comme avant.
    C'est toujours la clé (`value`) qui est enregistrée, jamais le label."""
    if label is None:
        return {"label": shown(parts), "hint": _hint(value, key)}
    text = label_of(value, label)
    if text is None:
        return {"label": shown(parts), "hint": ""}
    return {"label": text, "hint": shown(parts)}


def _choices(root: Path, slug: str, space: Cartographie) -> list[dict[str, Any]]:
    _type_or_404(space, slug)
    index = KeyIndex(root)
    out = []
    for link in space.links.get(slug, []):
        key = index.key(link.referentiel)
        label = index.label(link.referentiel)
        by_target = {target: prop for prop, target in link.properties.items()}
        values = index.values(link.referentiel)
        choices = []
        for value in values[:MAX_CHOICES]:
            parts = key_of(value, key)
            if parts is None or any(k not in by_target for k in key):
                continue
            choices.append(
                {
                    "value": {by_target[k]: part for k, part in zip(key, parts, strict=True)},
                    **_choice_text(value, key, parts, label),
                }
            )
        out.append(
            {
                **link.payload(),
                # Les propriétés du type, dans l'ordre de la clé du référentiel.
                "properties": [by_target[k] for k in key if k in by_target],
                "readable": index.keys(link.referentiel) is not None,
                # Ticket 16802124 : la fiche en lecture montre le libellé du choix au lieu
                # de la valeur brute seulement quand le référentiel a un label ; sans, elle
                # s'affiche comme avant (critère 4).
                "labelled": label is not None,
                "choices": choices,
                "truncated": len(values) > MAX_CHOICES,
            }
        )
    out.extend(_constraint_choices(root, space, slug))
    return out


def _constraint_choices(root: Path, space: Cartographie, slug: str) -> list[dict[str, Any]]:
    """Les contraintes vers un type ou un domaine (ticket 1a0b1abb), dans la forme d'un
    lien à clé simple : la fiche les présente de la même façon (liste de valeurs).
    Type : les objets du type (clé, nom en indice) ; domaine : les noms de ses datasets.
    La valeur prend le type de la propriété (un nombre pour une propriété numérique)."""
    constraints = space.constraints.get(slug, [])
    if not constraints:
        return []
    props = space.type_properties(slug)
    cindex = constraint_index(root, space)
    out: list[dict[str, Any]] = []
    for c in constraints:
        if c.kind == TYPE:
            items = sorted((o.key, o.name) for _p, o in space.objects_of(c.target))
            title = space.types[c.target].title if c.target in space.types else c.target
        else:
            items = sorted((name, "") for name in (cindex.allowed(c.kind, c.target) or set()))
            title = c.target
        kind = property_kind(props.get(c.property))
        out.append(
            {
                "referentiel": c.target,
                "proprietes": {c.property: "cle"},
                "kind": c.kind,
                "title": title,
                "properties": [c.property],
                "readable": cindex.allowed(c.kind, c.target) is not None,
                "choices": [
                    {"value": {c.property: _typed(key, kind)}, "label": key, "hint": hint}
                    for key, hint in items[:MAX_CHOICES]
                ],
                "truncated": len(items) > MAX_CHOICES,
            }
        )
    return out


def _typed(key: str, kind: str | None) -> Any:
    """La clé « 99 » pour une propriété numérique : 99 (le schéma du type la refuserait
    en texte). Une clé qui n'est pas un nombre reste du texte (signalée par le schéma)."""
    if kind == "integer" and key.lstrip("-").isdigit():
        return int(key)
    if kind == "number":
        try:
            number = float(key)
        except ValueError:
            return key
        return int(number) if number.is_integer() else number
    return key


def _targets(root: Path, slug: str) -> dict[str, Any]:
    space = read_cartographie(root)
    _type_or_404(space, slug)
    # Import tardif : le module des domaines dépend de modules qui lisent la cartographie.
    from ossie_studio.domains.documents import list_domains

    infos = read_infos(root)
    return {
        "referentiels": [
            i.payload() for i in sorted(infos.values(), key=lambda i: (i.title.casefold(), i.name))
        ],
        "types": [
            {"slug": t.slug, "title": t.title or t.slug}
            for t in sorted(
                space.types.values(), key=lambda t: ((t.title or t.slug).casefold(), t.slug)
            )
        ],
        "domains": [
            {"name": d.name, "label": d.label or d.name}
            for d in sorted(
                list_domains(root), key=lambda d: ((d.label or d.name).casefold(), d.name)
            )
        ],
    }


@router.get("/types/{slug}/contraintes/cibles")
async def get_constraint_targets(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Ce que le champ « Contrainte » de l'Inspecteur propose (ticket 1a0b1abb) : les
    référentiels (avec leur clé, pour la deuxième liste), les types de la cartographie
    et les domaines de la vue."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(lambda root: _targets(root, slug))
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


@router.get("/types/{slug}/referentiels/valeurs")
async def get_link_choices(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Pour la fiche d'un objet du type : chaque lien et les valeurs de son
    référentiel (la clé, rangée sous les propriétés du type, et un libellé)."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        # La cartographie gardée par vue : la fiche ne la relit pas à chaque route.
        space = await target.cartographie()
        links = await target.read(lambda root: _choices(root, slug, space))
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"slug": slug, "links": links}


# --- Exhaustivité d'une propriété (ticket f16cdab5) ----------------------------------------
# Gael : « une synthèse de toutes les valeurs de la propriété » d'un type, pour en faire
# un référentiel puis contraindre la propriété dessus. Une valeur simple (texte, nombre,
# booléen) est comptée ; un tableau compte chacun de ses éléments simples ; le reste
# (objets) est compté à part dans `other`, car il ne peut pas devenir la clé d'un
# référentiel.


def property_values(space: Cartographie, slug: str, prop: str) -> dict[str, Any]:
    """Les valeurs distinctes de `prop` dans les objets du type, avec le nombre
    d'objets qui portent chacune, triées par fréquence puis par valeur."""
    _type_or_404(space, slug)
    counts: dict[str, tuple[str | int | float | bool, int]] = {}
    objects = empty = other = 0
    for _path, obj in space.objects_of(slug):
        objects += 1
        value = obj.properties.get(prop)
        items = value if isinstance(value, list) else [value]
        simple = [v for v in items if isinstance(v, (str, int, float, bool)) and v != ""]
        if not simple:
            if value is None or value == "" or value == []:
                empty += 1
            else:
                other += 1
            continue
        # Un objet qui répète une valeur dans son tableau ne compte qu'une fois pour elle.
        for v in {json.dumps(v, ensure_ascii=False): v for v in simple}.values():
            key = json.dumps(v, ensure_ascii=False)
            counts[key] = (v, counts.get(key, (v, 0))[1] + 1)
    values = sorted(counts.values(), key=lambda vc: (-vc[1], str(vc[0]).casefold()))
    return {
        "property": prop,
        "objects": objects,
        "empty": empty,
        "other": other,
        "values": [{"value": v, "count": c} for v, c in values],
    }


@router.get("/types/{slug}/proprietes/{prop}/valeurs")
async def get_property_values(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    prop: str,
) -> dict[str, object]:
    """Exhaustivité d'une propriété du type : ses valeurs saisies (vue de la personne)."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(lambda root: property_values(read_cartographie(root), slug, prop))
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


# --- Affichage par valeur (ticket 65cacaec) -----------------------------------------------
# Gael : « en fonction de la valeur ajouter une icone spécifique et en couleur », pour une
# propriété contrainte sur un référentiel. Règles et format : `cartographie/display.py`.


class DisplayRuleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(max_length=500)
    icon: str = Field(max_length=200)
    color: str = Field(max_length=20)


class DisplayBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: list[DisplayRuleBody] = Field(default_factory=list, max_length=MAX_RULES)


def _single_links(space: Cartographie, slug: str) -> dict[str, str]:
    """Propriété → référentiel, pour les liens à clé simple du type."""
    return {
        prop: link.referentiel
        for link in space.links.get(slug, [])
        if len(link.properties) == 1
        for prop in link.properties
    }


def display_payload(root: Path, slug: str, space: Cartographie | None = None) -> dict[str, Any]:
    """Les règles d'affichage du type, les icônes du référentiel `icones` (None : il
    manque) et, pour chaque propriété qui peut en avoir, les valeurs de son référentiel.
    `space` : la cartographie déjà lue de la même vue (sinon relue ici)."""
    if space is None:
        space = read_cartographie(root)
    _type_or_404(space, slug)
    icons = read_icons(root)
    index = KeyIndex(root)
    properties = []
    for prop, referentiel in sorted(_single_links(space, slug).items()):
        key = index.key(referentiel)
        values = []
        for value in index.values(referentiel)[:MAX_CHOICES]:
            parts = key_of(value, key)
            if parts is not None and len(parts) == 1:
                values.append({"value": str(parts[0]), "hint": _hint(value, key)})
        properties.append({"property": prop, "referentiel": referentiel, "values": values})
    return {
        "slug": slug,
        "rules": _rules_payload(space.effective_settings(slug)),
        "icons": (
            None
            if icons is None
            else [{"code": c, **i} for c, i in sorted(icons.items(), key=lambda ci: ci[0])]
        ),
        "properties": properties,
    }


def _rules_payload(settings: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    """Les règles icône + couleur des affichages réglés, à plat (forme du ticket
    65cacaec, gardée pour l'API)."""
    out: list[dict[str, str]] = []
    for prop, entry in sorted(settings.items()):
        display = entry.get(SETTINGS_DISPLAY_KEY)
        valeurs = display.get("valeurs") if isinstance(display, dict) else None
        for value, rule in sorted((valeurs or {}).items()):
            if isinstance(rule, dict) and rule.get("icone") and rule.get("couleur"):
                icon, color = rule["icone"], rule["couleur"]
                out.append({"property": prop, "value": value, "icon": icon, "color": color})
    return out


def save_display(root: Path, slug: str, prop: str, rules: list[DisplayRule]) -> None:
    """Remplace les règles icône + couleur d'une propriété (liste vide : retirées).
    Refus nommés. Écrites dans `proprietes.<propriété>.affichage` du fichier d'extension
    (ticket 1341837e), le rendu réglé gardé ; l'ancienne section `affichage` de la
    propriété est reprise, sans perte."""
    space = read_cartographie(root)
    _type_or_404(space, slug)
    if prop not in _single_links(space, slug):
        raise CartographieError("display_not_referentiel", status=400, property=prop)
    check_rules(prop, rules, read_icons(root))
    settings = space.effective_settings(slug)
    entry = dict(settings.get(prop, {}))
    display = dict(entry.get(SETTINGS_DISPLAY_KEY) or {})
    display.pop("valeurs", None)
    if rules:
        display["valeurs"] = {r.value: {"icone": r.icon, "couleur": r.color} for r in rules}
    if display:
        entry[SETTINGS_DISPLAY_KEY] = display
    else:
        entry.pop(SETTINGS_DISPLAY_KEY, None)
    raw = {name: dict(e) for name, e in space.settings.get(slug, {}).items()}
    if entry:
        raw[prop] = {**raw.get(prop, {}), **entry}
        if SETTINGS_DISPLAY_KEY not in entry:
            raw[prop].pop(SETTINGS_DISPLAY_KEY, None)
    else:
        raw.pop(prop, None)
    others = [r for r in space.display.get(slug, []) if r.property != prop]
    write_extend_sections(
        root,
        slug,
        {DISPLAY_KEY: display_section(others), PROPERTIES_KEY: properties_section(raw)},
    )


@router.get("/types/{slug}/affichage")
async def get_display(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """L'affichage par valeur du type (fiche d'un objet, Inspecteur du type)."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        space = await target.cartographie()
        return await target.read(lambda root: display_payload(root, slug, space))
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


@router.put("/types/{slug}/affichage/{prop}")
async def save_display_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    prop: str,
    body: DisplayBody,
) -> dict[str, object]:
    """Remplace l'affichage d'une propriété du type, dans le brouillon."""
    rules = [DisplayRule(prop, r.value.strip(), r.icon, r.color.lower()) for r in body.rules]
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _none, revision = await target.write(
            f"affichage de {prop} dans le type {slug}",
            lambda root: save_display(root, slug, prop, rules),
        )
        payload = await target.read(lambda root: display_payload(root, slug))
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**payload, "revision": revision}


class LabelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    valeur: str = Field(max_length=500)
    couleur: str = Field(default="", max_length=7)
    fond: str = Field(default="", max_length=7)
    # Bornes métier (0 à MAX_MARGIN) refusées avec un code nommé par `check_labels`.
    marge_haute: int = 0
    marge_basse: int = 0
    largeur: int = 0  # 0 : la largeur par défaut du composant (ticket 4500481f)


class LabelsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Le plafond métier (MAX_LABELS) est refusé avec un code nommé ; ici, une borne
    # de sécurité seulement.
    labels: list[LabelBody] = Field(default_factory=list, max_length=MAX_LABELS * 10)


@router.put("/types/{slug}/etiquettes")
async def save_labels_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: LabelsBody,
) -> dict[str, object]:
    """Remplace les étiquettes des liens d'un type de relation dans les diagrammes
    ArchiMate (ticket 159bdc09), dans le brouillon. Liste vide : le nom de la relation."""
    labels = [
        TypeLabel(
            b.valeur.strip(),
            b.couleur.strip().lower(),
            b.fond.strip().lower(),
            b.marge_haute,
            b.marge_basse,
            b.largeur,
        )
        for b in body.labels
    ]
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _none, revision = await target.write(
            f"étiquettes des liens du type {slug}",
            lambda root: save_labels(root, slug, labels),
        )
        space = await target.cartographie()
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {
        "labels": [label.payload() for label in space.labels.get(slug, [])],
        "revision": revision,
    }


class DefinitionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Le plafond métier (500) est refusé avec un code nommé ; ici, une borne de sécurité.
    definition: str = Field(default="", max_length=5000)


@router.put("/types/{slug}/definition")
async def save_definition_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: DefinitionBody,
) -> dict[str, object]:
    """Remplace la définition propre au type (ticket 46a0d9b1), dans le brouillon.
    Vide : les fenêtres « Relier » reviennent à la définition d'ArchiMate."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _none, revision = await target.write(
            f"définition du type {slug}",
            lambda root: save_definition(root, slug, body.definition),
        )
        space = await target.cartographie()
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"definition": space.definitions.get(slug, ""), "revision": revision}


class LocksBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objets_importes: bool = False
    creation_bloquee: bool = False


@router.put("/types/{slug}/verrous")
async def save_locks_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: LocksBody,
) -> dict[str, object]:
    """Remplace les verrous du type (ticket 77515264), dans le brouillon : objets
    importés en lecture seule, création d'objets bloquée."""
    locks = TypeLocks(imported=body.objets_importes, creation=body.creation_bloquee)
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _none, revision = await target.write(
            f"verrous du type {slug}", lambda root: save_locks(root, slug, locks)
        )
        space = await target.cartographie()
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"verrous": space.locks.get(slug, TypeLocks()).payload(), "revision": revision}


class AllowedLinksBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contrat: bool = False
    dataset: bool = False
    documentation: bool = False


@router.put("/types/{slug}/liens-permis")
async def save_allowed_links_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: AllowedLinksBody,
) -> dict[str, object]:
    """Remplace les sortes de lien permises aux objets du type (ticket 0318d40d), dans le
    brouillon : contrat, dataset, documentation. Aucune n'est cochée par défaut (Gael,
    14/12/2026 : « c'est le paramétrage qui le donne »)."""
    kinds = [k for k, on in body.model_dump().items() if on]
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _none, revision = await target.write(
            f"liens permis du type {slug}", lambda root: save_allowed_links(root, slug, kinds)
        )
        space = await target.cartographie()
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    allowed = space.allowed_links.get(slug, frozenset())
    return {"liens_permis": allowed_payload(allowed), "revision": revision}


class ColumnBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sur: str = Field(max_length=20)
    propriete: str = Field(max_length=200)


class TreeLabelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relation: str = Field(max_length=200)
    sens: str = Field(default="sortantes", max_length=20)
    objets: list[str] = Field(default_factory=list, max_length=200)
    couleur_par: str = Field(default="", max_length=200)


class SizeBody(BaseModel):
    """La taille des blocs d'un treemap (ticket faf9d73f)."""

    model_config = ConfigDict(extra="forbid")
    selon: str = Field(max_length=40)
    relation: str = Field(default="", max_length=200)
    sens: str = Field(default="sortantes", max_length=20)
    objets: list[str] = Field(default_factory=list, max_length=200)
    propriete: str = Field(default="", max_length=200)


class PresentationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: str = Field(max_length=40)
    relation: str = Field(max_length=200)
    sens: str = Field(default="sortantes", max_length=20)
    ordre: str = Field(default="", max_length=200)
    objets: list[str] = Field(default_factory=list, max_length=200)
    ordre_sur: str = Field(default="relation", max_length=20)
    # Le plafond métier (80) est refusé avec un code nommé ; ici, une borne de sécurité.
    titre: str = Field(default="", max_length=1000)
    # Colonnes d'un tableau (ticket af5d4f3e) ; le plafond métier est refusé avec un code.
    colonnes: list[ColumnBody] = Field(default_factory=list, max_length=MAX_COLUMNS * 10)
    # Profondeur d'un arbre (ticket 1b8195c5) ; hors de 1 à 5, refus nommé.
    profondeur: int | None = None
    # Étiquettes d'un arbre (ticket 1fb8fac3) ; au-delà de 2, refus nommé.
    etiquettes: list[TreeLabelBody] = Field(default_factory=list, max_length=MAX_TREE_LABELS * 10)
    # Texte d'une carte sans étiquette (ticket 92014f4f) ; au-delà de 80, refus nommé.
    texte_sans_etiquette: str = Field(default="", max_length=1000)
    # Treemap (ticket faf9d73f) : taille des blocs (absente : tous égaux) et texte d'un
    # bloc sans valeur (au-delà de 80, refus nommé).
    taille: SizeBody | None = None
    texte_sans_valeur: str = Field(default="", max_length=1000)
    # Couleur des blocs d'un treemap (ticket 9c0553e1).
    couleur_par: str = Field(default="", max_length=200)


class PresentationsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Le plafond métier est refusé avec un code nommé ; ici, une borne de sécurité.
    presentations: list[PresentationBody] = Field(
        default_factory=list, max_length=MAX_PRESENTATIONS * 10
    )


class ViewBody(BaseModel):
    """Une vue des relations (ticket 9dcdab3d) : format, titre, puis les clés du format,
    contrôlées par le serveur selon le format."""

    model_config = ConfigDict(extra="allow")
    format: str = Field(max_length=40)
    # Le plafond métier (80) est refusé avec un code nommé ; ici, une borne de sécurité.
    titre: str = Field(default="", max_length=1000)


class ViewsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Le plafond métier est refusé avec un code nommé ; ici, une borne de sécurité.
    vues: list[ViewBody] = Field(default_factory=list, max_length=MAX_VIEWS * 10)


@router.put("/types/{slug}/vues")
async def save_views_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: ViewsBody,
) -> dict[str, object]:
    """Remplace les vues des relations dans la fiche des objets du type (ticket
    9dcdab3d), dans le brouillon."""
    items = [view_from_entry(b.model_dump()) for b in body.vues]
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _none, revision = await target.write(
            f"vues des relations dans les fiches du type {slug}",
            lambda root: save_views(root, slug, items),
        )
        space = await target.cartographie()
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"vues": [v.payload() for v in space.views.get(slug, [])], "revision": revision}


@router.put("/types/{slug}/presentations")
async def save_presentations_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: CartographieWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: PresentationsBody,
) -> dict[str, object]:
    """Remplace la présentation des objets reliés dans la fiche des objets du type
    (ticket 2db5c355), dans le brouillon."""
    items = [
        Presentation(
            b.format.strip(),
            b.relation.strip(),
            b.sens.strip(),
            b.ordre.strip(),
            tuple(dict.fromkeys(o.strip() for o in b.objets if o.strip())),
            b.ordre_sur.strip() or "relation",
            b.titre.strip(),
            tuple(Column(c.sur.strip(), c.propriete.strip()) for c in b.colonnes),
            b.profondeur,
            tuple(
                TreeLabel(
                    e.relation.strip(),
                    e.sens.strip() or "sortantes",
                    tuple(dict.fromkeys(o.strip() for o in e.objets if o.strip())),
                    e.couleur_par.strip(),
                )
                for e in b.etiquettes
            ),
            (
                b.texte_sans_valeur if b.format.strip() == TREEMAP else b.texte_sans_etiquette
            ).strip(),
            Size(
                b.taille.selon.strip(),
                b.taille.relation.strip(),
                b.taille.sens.strip() or "sortantes",
                tuple(dict.fromkeys(o.strip() for o in b.taille.objets if o.strip())),
                b.taille.propriete.strip(),
            )
            if b.taille is not None
            else None,
            b.couleur_par.strip(),
        )
        for b in body.presentations
    ]
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        _none, revision = await target.write(
            f"présentation des relations dans les fiches du type {slug}",
            lambda root: save_presentations(root, slug, items),
        )
        space = await target.cartographie()
    except CartographieError as exc:
        raise api_error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {
        "presentations": [p.payload() for p in space.presentations.get(slug, [])],
        "revision": revision,
    }


@router.post("/icones")
async def create_icons_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ReferentielsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Crée le référentiel d'icônes avec son jeu de départ s'il manque (idempotent :
    un référentiel existant n'est jamais écrasé)."""
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        created, revision = await target.write("crée le référentiel d'icônes", ensure_icons)
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {"created": created, "referentiel": ICONS_REFERENTIEL, "revision": revision}
