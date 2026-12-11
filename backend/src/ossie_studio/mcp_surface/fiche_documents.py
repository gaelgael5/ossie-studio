"""Les fiches des producteurs de contenu dans les primitives communes (epic bc81f597,
ticket 47a22a91) : le type de document en lecture seule `carto_fiche`.

Une fiche est le fichier Markdown produit pour un objet de la cartographie et un gabarit de
son type (`cartographie.gabarits`) : `cartographie/generated/<type>/<objet>.<gabarit>.gab.md`.
Identité : `{type, key, gabarit}` (le type, la clé de l'objet, le nom du gabarit) ; le
chemin s'en déduit par la règle de la cartographie (`gabarits.fiche_path`, le nom du
fichier de l'objet étant sa clé en minuscules).

Lecture et liste par les primitives communes, comme les autres types de document en lecture
seule (`schema_raw`, `vue_module`) ; la liste se lit dans l'index des documents. L'écriture
est refusée en nommant ce qui la produit : la publication, d'après le gabarit du type. Une
fiche modifiée à la main dans le dépôt n'est pas protégée : elle est réécrite à la
prochaine production.

Contenu rendu par `read_document` : l'en-tête de la fiche (`type`, `cle`, `gabarit`) et son
corps (`markdown`) ; sans en-tête lisible (fichier modifié à la main), le seul `markdown`,
qui porte le texte entier.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.gabarits import fiche_path, split_fiche
from ossie_studio.cartographie.model import is_valid_key
from ossie_studio.doc_index.search import Snapshot
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface.document_type_base import (
    Document,
    DocumentError,
    Item,
    ListQuery,
    Location,
)
from ossie_studio.mcp_surface.document_type_stores import read_only
from ossie_studio.slugs import is_valid_slug

DOCUMENT_TYPE = "carto_fiche"
STANDARD = "carto-fiche"
LABEL = "fiche produite d'un objet de cartographie"
PRODUCED_BY = ("publication",)
READ_ONLY_REASON = (
    "Une fiche produite ne s'écrit pas directement : elle est calculée à la publication, "
    "d'après le gabarit de son type (onglet « Producteurs de contenu » de la page du type). "
    "Modifier l'objet, ses relations ou le gabarit, puis publier."
)


def _bad(field: str, value: Any, expected: str) -> DocumentError:
    return DocumentError(
        "write_identity_invalid",
        field,
        f"« {field} » invalide pour le type de document {DOCUMENT_TYPE} : {expected} ; reçu "
        f"« {value} ».",
        received=value,
    )


def locate(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Le fichier de la fiche : `cartographie/generated/<type>/<clé en minuscules>.<gabarit>
    .gab.md`."""
    type_slug, key, gabarit = identity["type"], identity["key"], identity["gabarit"]
    if not isinstance(type_slug, str) or not is_valid_slug(type_slug):
        raise _bad("type", type_slug, "le slug d'un type (ex. « application »)")
    if not isinstance(key, str) or not is_valid_key(key):
        raise _bad("key", key, "la clé de l'objet, majuscules, chiffres et tirets")
    if not isinstance(gabarit, str) or not is_valid_slug(gabarit):
        raise _bad("gabarit", gabarit, "le nom d'un gabarit du type, un slug sans point")
    ids = {"type": type_slug, "key": key, "gabarit": gabarit}
    return Location(DOCUMENT_TYPE, ids, fiche_path(type_slug, key.lower(), gabarit))


def content_of(text: str) -> dict[str, Any]:
    """Le contenu rendu d'une fiche : son en-tête et son corps, ou son texte entier."""
    header, body = split_fiche(text)
    if header is None:
        return {"markdown": text}
    return {**header, "markdown": body}


class FicheStore:
    """Une fiche lue telle qu'écrite ; jamais écrite ni supprimée par un agent."""

    def read(self, root: Path, location: Location) -> Document | None:
        if location.path is None:
            return None
        file = root / location.path
        if not file.is_file():
            return None
        data = file.read_bytes()
        return Document(
            content_of(data.decode("utf-8", errors="replace")), git_blob_sha(data), location.path
        )

    def write(self, root: Path, location: Location, content: Any, *, create: bool) -> list[str]:
        raise read_only(LABEL, PRODUCED_BY, READ_ONLY_REASON)

    def delete(self, root: Path, location: Location) -> None:
        raise read_only(LABEL, PRODUCED_BY, READ_ONLY_REASON)


def fiches_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """Les fiches de la vue, tirées de l'index des documents : par type, clé de l'objet et
    gabarit (les fiches d'un objet se suivent). L'identité partielle filtre (commune)."""
    out = [
        Item(
            dict(doc.identity),
            doc.name,
            doc.path,
            {"gabarit": doc.identity.get("gabarit")},
            version=doc.blob,
        )
        for doc in snap.of(DOCUMENT_TYPE)
    ]
    out.sort(
        key=lambda i: (
            str(i.identity.get("type")),
            str(i.identity.get("key")),
            str(i.identity.get("gabarit")),
        )
    )
    return out
