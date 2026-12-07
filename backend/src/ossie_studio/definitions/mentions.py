"""« Employé dans » : où un terme du glossaire est employé (ticket docflow c56a976a, epic
« Définitions d'entreprise » b4ec4298).

Gael (3 décembre 2026) : repérer les termes du glossaire « à chaque enregistrement de
document text markdown et description ». Les textes Markdown enregistrés dans
l'application — la description d'un objet de la cartographie, un document rédigé d'un
contrat — sont repérés à l'enregistrement : l'index des documents, tenu à jour à chaque
écriture du brouillon, garde leur texte utile (fait `glossary_text`,
`definitions.matching`). La correspondance avec le glossaire se calcule ici, à la
lecture, depuis l'index, **sans relire `cartographie/` ni `contrats/`** : un terme ajouté
au glossaire apparaît sans réenregistrer les textes, un texte supprimé ou modifié
disparaît dès l'enregistrement. Rien n'est écrit dans les fichiers du dépôt : une donnée
calculée y serait fausse dès qu'un terme change.

C'est distinct des « Objets concernés » d'une définition (ticket 8b25f7c6) : un lien posé
à la main et une simple mention ne disent pas la même chose.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import asyncpg

from ossie_studio.cartographie.indexed import load as load_cartographie
from ossie_studio.cartographie.model import OBJECTS_DIR
from ossie_studio.contrats.format import (
    CONTRATS_DIR,
    ContractError,
    document_path,
    manifest_path,
    parse_contract,
    split_contract_file,
)
from ossie_studio.contrats.indexed import MANIFEST_FACT, is_written_document
from ossie_studio.definitions.matching import TEXT_FACT, Glossary, terms_in
from ossie_studio.doc_index import search
from ossie_studio.doc_index.store import ViewKey


def _texts(value: Any) -> list[str]:
    return [t for t in value if isinstance(t, str)] if isinstance(value, list) else []


def employing(found: Mapping[str, Any], glossary: Glossary, key: str) -> set[str]:
    """Les chemins dont le texte utile (valeur du fait `glossary_text`) emploie la
    définition `key`. Le glossaire entier décide : « client actif » emploie « Client
    actif », pas « Client »."""
    return {path for path, value in found.items() if key in terms_in(_texts(value), glossary)}


async def object_usages(
    conn: asyncpg.Connection, view: ViewKey, glossary: Glossary, key: str
) -> list[dict[str, Any]]:
    """Les objets de la cartographie de la vue dont la description emploie la définition
    `key`, triés par nom : de quoi ouvrir leur fiche (`ref`) et les montrer comme les
    « Objets concernés » (type, clé, relation)."""
    found = await search.fact_under(conn, view, (f"{OBJECTS_DIR}/",), TEXT_FACT)
    paths = employing(found, glossary, key)
    if not paths:
        return []
    # Les objets lisibles, rangés comme la cartographie (première occurrence d'un
    # identifiant), lus dans l'index.
    space = await load_cartographie(conn, view)
    out = [
        {
            "ref": obj.ref,
            "type": obj.type,
            "key": obj.key,
            "type_title": str(space.types.get(obj.type, {}).get("title") or obj.type),
            "name": obj.name,
            "relation": obj.is_relation,
        }
        for obj in space.objects.values()
        if obj.path in paths
    ]
    return sorted(out, key=lambda o: (str(o["name"] or o["key"]).casefold(), str(o["ref"])))


async def document_usages(
    conn: asyncpg.Connection, view: ViewKey, glossary: Glossary, key: str
) -> list[dict[str, Any]]:
    """Les documents rédigés des contrats de la vue dont le texte emploie la définition
    `key`, triés par contrat puis dans l'ordre du contrat : le contrat (clé, nom) et le
    document (clé, sujet). Seuls comptent les documents que le manifeste de leur contrat
    déclare rédigés, à leur chemin ; seuls les manifestes de ces contrats sont relus,
    dans l'index."""
    found = await search.fact_under(conn, view, (f"{CONTRATS_DIR}/",), TEXT_FACT)
    paths = {p for p in employing(found, glossary, key) if is_written_document(p)}
    if not paths:
        return []
    # Domaine et clé en tête du nom à plat (07/12/2026) : le manifeste du contrat.
    manifests = sorted({manifest_path(*dk) for p in paths if (dk := split_contract_file(p))})
    texts = await search.fact_under(conn, view, tuple(manifests), MANIFEST_FACT)
    out: list[dict[str, Any]] = []
    for manifest in manifests:
        text = texts.get(manifest)
        if not isinstance(text, str):
            continue
        try:
            contract = parse_contract(text)
        except ContractError:
            continue
        domain = split_contract_file(manifest)
        if domain is None:
            continue
        out.extend(
            {
                "contract": contract.key,
                "contract_name": contract.name or contract.key,
                "key": document.key,
                "subject": document.subject or document.key,
            }
            for document in contract.documents
            if document.written and document_path(domain[0], contract.key, document.key) in paths
        )
    return sorted(out, key=lambda d: (str(d["contract_name"]).casefold(), str(d["contract"])))
