"""Pages de l'IHM et documents : l'adresse d'un document, et la page que la personne
regarde (Gael, 08/12/2026 : « une primitive permettant à l'agent de connaître la page
dans laquelle on est » ; « une primitive pour que l'agent puisse connaître l'URL d'un
document pour l'afficher dans ses retours […] à la fin du travail l'agent lui affiche
une URL à cliquer pour consulter le thème »).

Une seule table relie un type de document à la page de l'IHM qui le montre : elle sert
dans les deux sens — de l'identité vers l'adresse (`get_document_url`), et de l'adresse
de la page regardée vers le document qu'elle montre (`get_current_page`).

L'espace regardé n'est pas dans le chemin des pages (il est choisi dans l'en-tête et
mémorisé par le navigateur) : un lien porte donc `?espace=<slug>`, que l'IHM applique en
ouvrant la page. La branche, elle, reste celle que la personne regarde.

La page regardée est celle du dernier message envoyé au compagnon (`companion_pages`) :
l'écran ne la signale pas à chaque navigation.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import quote, unquote, urlencode, urlsplit

import asyncpg
from pydantic import Field

from ossie_studio.mcp_surface.branch import BranchArgs, ViewParam, visible_spaces
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.mcp_surface.document_reads import require_read, resolve_document_type
from ossie_studio.spaces.service import db_get_space

SPACE_PARAM = "espace"


@dataclass(frozen=True)
class PageRoute:
    """La page qui montre un type de document. `{champ}` : un champ d'identité, dans le
    chemin ou en paramètre. Une page sans champ (la liste des tags…) montre le type sans
    désigner un document : l'adresse y mène, la page regardée n'en déduit rien."""

    document_type: str
    template: str


# Les types sans page propre mènent à la page qui les montre : la fiche du contrat pour
# ses versions et documents, celle du thème pour ses documents, l'explorateur raw de la
# source pour les objets bruts. Un type absent (graphique, règles de cartographie, fichier
# du code d'une source) n'a pas d'adresse : refus nommé.
ROUTES: tuple[PageRoute, ...] = (
    PageRoute("carto_type", "/cartographie/types/{slug}"),
    PageRoute("carto_objet", "/cartographie/objets/{type}/{key}"),
    PageRoute("carto_modele", "/cartographie/modeles/{slug}"),
    PageRoute("processus", "/cartographie/processus/{key}"),
    PageRoute("decision", "/cartographie/decisions/{key}"),
    PageRoute("sequence", "/cartographie/sequences/{key}"),
    # L'écran de personnalisation des séquences montre le catalogue et le réglage d'écart.
    PageRoute("icone_sequence", "/cartographie/icones-sequences"),
    PageRoute("reglage_sequences", "/cartographie/icones-sequences"),
    # La fiche produite d'un objet (epic bc81f597) mène à la page de son objet.
    PageRoute("carto_fiche", "/cartographie/objets/{type}/{key}"),
    # Les liens d'un objet (ticket 0318d40d) se montrent sur la fiche de l'objet.
    PageRoute("carto_liens", "/cartographie/objets/{type}/{key}"),
    PageRoute("referentiel_modele", "/referentiels/{referentiel}"),
    PageRoute("referentiel_valeur", "/referentiels/{referentiel}"),
    PageRoute("tag", "/governance/tags"),
    PageRoute("classification", "/governance/classifications"),
    PageRoute("certification", "/governance/certifications"),
    PageRoute("regle_tag", "/governance/tag-rules"),
    PageRoute("regle_classification", "/governance/classification-rules"),
    PageRoute("profil_relation", "/governance/relation-profiles"),
    PageRoute("source", "/sources/{source}"),
    PageRoute("regles_tri", "/sources/{source}"),
    PageRoute("domaine", "/domaines/{name}"),
    PageRoute("dataset", "/domaines/{domain}"),
    PageRoute("relation_dataset", "/domaines/{domain}"),
    PageRoute("reference_dataset", "/domaines/{domain}"),
    PageRoute("metrique_dataset", "/domaines/{domain}"),
    PageRoute("contrat", "/contrats/{key}"),
    PageRoute("contrat_version", "/contrats/{key}"),
    # Un document de contrat s'ouvre sur la fiche du contrat, ce document affiché.
    PageRoute("contrat_document", "/contrats/{key}?document={document}"),
    PageRoute("contrat_schema_version", "/contrats/{key}"),
    # Le document ouvert dans l'espace Documentation (`documentationDocPath` de l'écran).
    PageRoute("documentation", "/documentation?doc={path}"),
    PageRoute("theme", "/themes/{slug}"),
    PageRoute("theme_document", "/themes/{theme}"),
    PageRoute("schema_raw", "/curation?source={source}"),
    PageRoute("extension_raw", "/curation?source={source}"),
    PageRoute("point_entree", "/curation?source={source}"),
    PageRoute("vue_module", "/curation?source={source}"),
    PageRoute("schema_asset", "/curation?source={source}"),
)

_FIELD = re.compile(r"\{(\w+)\}")


def route_of(document_type: str) -> PageRoute | None:
    return next((r for r in ROUTES if r.document_type == document_type), None)


def document_path(document_type: str, identity: dict[str, Any]) -> str | None:
    """Le chemin de la page d'un document (sans l'espace), ou None si le type n'a pas de
    page. Un champ manquant lève KeyError (nommé par l'appelant)."""
    route = route_of(document_type)
    if route is None:
        return None
    path, _, query = route.template.partition("?")
    filled = _FIELD.sub(lambda m: quote(str(identity[m.group(1)]), safe=""), path)
    if not query:
        return filled
    params = {k: _FIELD.sub(lambda m: str(identity[m.group(1)]), v) for k, v in _pairs(query)}
    return f"{filled}?{urlencode(params)}"


def _pairs(query: str) -> list[tuple[str, str]]:
    return [tuple(p.split("=", 1)) for p in query.split("&") if "=" in p]  # type: ignore[misc]


def _pattern(template: str) -> re.Pattern[str]:
    path = template.partition("?")[0]
    parts = _FIELD.split(path)
    # split alterne texte et noms de champ : texte échappé, champ = un segment.
    regex = "".join(f"(?P<{p}>[^/]+)" if i % 2 else re.escape(p) for i, p in enumerate(parts))
    return re.compile(f"^{regex}/?$")


# Le sens inverse ne garde que les pages qui désignent un document par leur chemin, et
# pour chaque page le premier type déclaré (la fiche d'un contrat montre le contrat).
_REVERSE: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (_pattern(r.template), r.document_type)
    for i, r in enumerate(ROUTES)
    if "?" not in r.template
    and _FIELD.search(r.template)
    and all(o.template != r.template for o in ROUTES[:i])
)


def page_document(path: str) -> dict[str, Any] | None:
    """Le document que montre une page de l'IHM, d'après son chemin : type et identité."""
    bare = urlsplit(path).path
    for pattern, document_type in _REVERSE:
        found = pattern.match(bare)
        if found:
            identity = {k: unquote(v) for k, v in found.groupdict().items()}
            return {"document_type": document_type, "identity": identity}
    return None


def absolute(ctx: PrimitiveContext, path: str, space_slug: str | None) -> str | None:
    """L'adresse à cliquer : l'adresse publique de l'application, le chemin et l'espace.
    Sans adresse publique réglée, None (le chemin seul est rendu)."""
    base = _base(getattr(ctx.state.settings, "public_base_url", ""))
    return f"{base}{_with_space(path, space_slug)}" if base else None


def carto_object_path(type_slug: str, key: str) -> str:
    """Le lien vers la page d'un objet de la cartographie, à écrire dans un document
    produit (fiche d'un producteur de contenu, epic bc81f597) : le **chemin seul**, sans
    l'adresse du site ni l'espace. Gael (11/12/2026) : « il faut raccourcir l'url on enlève
    le host », et l'espace n'a pas à être précisé. Une fiche vit dans le
    dépôt de son espace : l'espace est implicite, et une fiche reste juste si l'adresse
    publique change. Écarté : l'adresse complète (`absolute`), longue et répétée sur chaque
    ligne de la fiche, donc autant de jetons pour l'indexation."""
    path = document_path("carto_objet", {"type": type_slug, "key": key})
    if path is None:  # pragma: no cover - la route est déclarée plus haut
        raise LookupError("carto_objet")
    return path


def _base(public_base_url: str | None) -> str:
    return (public_base_url or "").strip().rstrip("/")


def _with_space(path: str, space_slug: str | None) -> str:
    if not space_slug:
        return path
    return path + ("&" if "?" in path else "?") + urlencode({SPACE_PARAM: space_slug})


# --- La page regardée (rangée à l'envoi d'un message au compagnon) ------------------


async def db_set_page(
    conn: asyncpg.Connection,
    user_id: uuid.UUID,
    path: str,
    space_id: uuid.UUID | None,
    selected: dict[str, str] | None,
) -> None:
    await conn.execute(
        "INSERT INTO companion_pages (user_id, path, space_id, selected) "
        "VALUES ($1, $2, $3, $4::jsonb) ON CONFLICT (user_id) DO UPDATE SET "
        "path = EXCLUDED.path, space_id = EXCLUDED.space_id, selected = EXCLUDED.selected, "
        "updated_at = now()",
        user_id,
        path,
        space_id,
        None if selected is None else json.dumps(selected),
    )


async def _db_get_page(conn: asyncpg.Connection, user_id: uuid.UUID) -> asyncpg.Record | None:
    return await conn.fetchrow(
        "SELECT path, space_id, selected, updated_at FROM companion_pages WHERE user_id = $1",
        user_id,
    )


# --- Primitives ---------------------------------------------------------------------


class DocumentUrlArgs(BranchArgs):
    document_type: str = Field(
        description="Document type of the document (list_document_types), e.g. 'theme'."
    )
    identity: dict[str, Any] = Field(
        description=(
            "All the identity fields the document type requires, e.g. {slug: 'perimetre-vente'} "
            "for theme, {type: 'application', key: 'APP-CAISSE'} for carto_objet."
        )
    )


async def get_document_url(ctx: PrimitiveContext, args: DocumentUrlArgs) -> dict[str, Any]:
    doc_type = resolve_document_type(args.document_type)
    await require_read(ctx, args.space_id, doc_type, "get_document_url")
    missing = [f.name for f in doc_type.identity if f.name not in args.identity]
    if missing:
        raise PrimitiveError(
            "identity_incomplete",
            document_type=doc_type.name,
            missing=missing,
            message=(
                f"Champs d'identité manquants pour « {doc_type.label} » : {', '.join(missing)}."
            ),
        )
    path = document_path(doc_type.name, args.identity)
    if path is None:
        raise PrimitiveError(
            "document_page_unknown",
            document_type=doc_type.name,
            message=f"Aucune page de l'application ne montre un document « {doc_type.label} ».",
        )
    space = await db_get_space(ctx.conn, args.space_id)
    slug = space.slug if space is not None else None
    return {
        "document_type": doc_type.name,
        "identity": {f.name: args.identity[f.name] for f in doc_type.identity},
        # `path` vaut pour un lien relatif dans l'IHM ; `url` pour un lien à cliquer
        # ailleurs (absent sans adresse publique réglée).
        "path": _with_space(path, slug),
        "url": absolute(ctx, path, slug),
        "note": (
            "Give the url to the user as a Markdown link. The page opens on the branch the "
            "user is viewing: a document only in the user's draft shows there."
        ),
    }


async def get_current_page(ctx: PrimitiveContext, _args: ViewParam) -> dict[str, Any]:
    if ctx.caller.user_id is None:
        raise PrimitiveError(
            "person_required",
            message="Sans personne derrière l'agent, il n'y a pas de page regardée.",
        )
    row = await _db_get_page(ctx.conn, ctx.caller.user_id)
    if row is None:
        return {
            "page": None,
            "message": (
                "Aucune page connue : elle est signalée quand la personne écrit au compagnon "
                "depuis l'application."
            ),
        }
    path = str(row["path"])
    # Revu à la lecture, pour la personne (ticket 66be96c1) : un accès perdu depuis le
    # message (équipe détachée) ne laisse pas la page rendre le slug et le nom de l'espace.
    # La primitive ne prend pas d'espace : le contrôle par espace du serveur ne la couvre pas.
    space = None
    if row["space_id"] and ctx.user is not None:
        visible = await visible_spaces(ctx.conn, ctx.user)
        space = next((s for s in visible if s.id == row["space_id"]), None)
    selected = row["selected"]
    if isinstance(selected, str):
        selected = json.loads(selected)
    updated: datetime = row["updated_at"]
    return {
        "page": {
            "path": path,
            "url": absolute(ctx, path, space.slug if space else None),
            "space": {"slug": space.slug, "name": space.name} if space else None,
            # Le document que montre la page, à lire avec read_document (space ci-dessus).
            "document": page_document(path),
            # L'objet sélectionné sur la page, s'il y en a un (type, clé ou chemin).
            "selected": selected,
            "seen_at": updated.isoformat(),
        }
    }
