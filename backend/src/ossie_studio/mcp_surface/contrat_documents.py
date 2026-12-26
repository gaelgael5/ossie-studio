"""Les types de document de l'espace Contrats dans les primitives communes (ticket docflow
118300dc, epic « Contrats — espace Contrats et formats GraphQL / WSDL »).

Gael : les agents lisent et écrivent dans l'espace Contrats, comme pour les autres types
de document ; « les MCP restent, juste ça bouge l'endroit où ça les stocke ». Trois types,
avec le même validateur que l'écran (`contrats.format`) :

- `contrat` (identité `{key}`) : le manifeste `contrat.yaml` — nom, format, versions
  marquées depuis raw, liste des documents ;
- `contrat_version` (identité `{key, version}`) : écrire = déposer un fichier (mêmes
  analyses et mêmes refus que l'écran) ; lire = le fichier tel quel, déposé ou tenu
  dans raw par la collecte ;
- `contrat_document` (identité `{key, document}`) : écrire = rédiger un document
  (markdown) ; un document marqué depuis raw se lit mais ne s'écrit pas.

Ce qui est marqué depuis raw se lit en base (epic « Raw hors du dépôt de travail », ticket
fe9b62bd), dans la portée que pose chaque primitive (`contrats.raw.db_raw_scope`) : le
chemin rendu garde sa forme (`sources/<source>/raw/…`), le contenu vient de l'objet en
base et sa version est son empreinte en base (un objet raw ne s'écrit pas ici).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import yaml

from ossie_studio.cartographie.model import is_valid_key, split_ref
from ossie_studio.cartographie.space import read_cartographie
from ossie_studio.contrats.domains import ensure_domain_file
from ossie_studio.contrats.format import (
    FILES_NATURE,
    FORMAT_FILES,
    FORMAT_MESSAGES,
    MESSAGES_NATURE,
    Contract,
    ContractError,
    attachment_path,
    check_contract,
    contract_path,
    default_filename,
    delete_contract,
    deposit_version,
    document_content_path,
    document_path,
    domain_slug,
    find_manifest,
    is_valid_document_key,
    is_valid_version_ref,
    load_contracts,
    manifest_path,
    move_contract,
    parse_contract,
    plain_target,
    raw_contract_format,
    raw_document_path,
    raw_document_rel,
    read_contract,
    remove_document,
    remove_version,
    require_view,
    save_contract,
    save_document_text,
    source_exists,
    source_manifest_path,
    split_contract_file,
    verifiable_operations,
    version_content_path,
)
from ossie_studio.contrats.indexed import (
    DOCUMENT_FACT,
    FILES_FACT,
    MANIFEST_FACT,
    files_text,
    is_manifest,
)
from ossie_studio.contrats.owner import (
    reads_cartographie_in_scope,
    resolve_owner,
    resolve_owner_unread,
)
from ossie_studio.contrats.raw import RawContracts, scoped_raw, split_raw_path
from ossie_studio.contrats.schema_model import is_valid_schema_key
from ossie_studio.contrats.url_fetch import masked_url
from ossie_studio.doc_index.search import Snapshot
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface.document_type_base import (
    Document,
    DocumentError,
    Item,
    ListFilter,
    ListQuery,
    Location,
)
from ossie_studio.problems import Problem
from ossie_studio.tree_guard import is_plain_file, read_plain_bytes, read_plain_text

STANDARD = "contrat"
# Le contenu d'une version d'un contrat de fichiers : `<domaine>.<clé>.<version>.fichiers.yaml`.
FILES_CONTENT_SUFFIX = f".{FILES_NATURE}.yaml"
# Le contenu d'une version d'un contrat de messages (ticket 49e90b62).
MESSAGES_CONTENT_SUFFIX = f".{MESSAGES_NATURE}.yaml"
FORMAT: ListFilter = ListFilter(
    "format",
    "Format of the contract: 'openapi', 'graphql', 'wsdl', 'avro', 'fichiers' or 'messages'.",
)
# Ticket 67f86d80 : retrouver les contrats d'une application sans les lire un par un. Règle
# de Gael (18/12/2026) : le côté serveur d'une API est le propriétaire du contrat.
PROPRIETAIRE: ListFilter = ListFilter(
    "proprietaire",
    "The owner of the contract (the server side of the API), as 'type/KEY' of a map object, "
    "e.g. 'application/APP-CAISSE': the contracts it owns. Same form and case as the "
    "'source' / 'cible' filters of carto_objet, but the type is required. An unknown object "
    "gives an empty list. Not with 'sans_proprietaire'.",
)
SANS_PROPRIETAIRE: ListFilter = ListFilter(
    "sans_proprietaire",
    "'true': only the contracts that have no owner. Not with 'proprietaire'.",
    choices=("true",),
)


def _bad(doc_type: str, field: str, value: Any, expected: str) -> DocumentError:
    return DocumentError(
        "write_identity_invalid",
        field,
        f"« {value} » n'est pas {expected} (type de document {doc_type}).",
        expected=expected,
        received=value,
    )


def _key(doc_type: str, identity: Mapping[str, Any]) -> str:
    key = identity.get("key")
    if not isinstance(key, str) or not is_valid_key(key):
        raise _bad(doc_type, "key", key, "une clé de contrat (majuscules, chiffres, tirets)")
    return key


def _refusal(exc: ContractError, field: str = "$") -> DocumentError:
    return DocumentError(exc.code, field, _message(exc.code, exc.detail), received=exc.detail)


def _problem(problem: Problem) -> DocumentError:
    field = f"$.{problem.field}" if problem.field else "$"
    return DocumentError(problem.code, field, _message(problem.code, problem.detail))


_MESSAGES = {
    "contract_not_found": "Le contrat {d} n'existe pas (list_documents, type contrat).",
    "contract_key_duplicate": "Un contrat porte déjà la clé {d}.",
    "contract_domain_invalid": (
        "Domaine manquant ou invalide : « {d} ». Le contenu porte « domaine » : un libellé "
        "libre (slugifié), obligatoire à la création."
    ),
    "contract_key_invalid": "Clé de contrat invalide : {d} (majuscules, chiffres, tirets).",
    "contract_name_missing": "Le contrat doit avoir un nom (`nom`).",
    "contract_format_unknown": "Format inconnu : {d} (openapi, graphql, wsdl, avro ou fichiers).",
    "contract_unreadable": "Le manifeste du contrat est illisible : {d}.",
    "contract_version_taken": "La version {d} existe déjà : la retirer d'abord.",
    "contract_version_not_found": "La version {d} n'existe pas dans ce contrat.",
    "contract_file_too_large": (
        "Le fichier du contrat dépasse {d} octets, la borne d'une version (la même qu'à "
        "l'écran) : déposer un fichier plus petit, par exemple sans les exemples ni la "
        "documentation qu'il embarque."
    ),
    "contract_version_not_deposited": (
        "La version {d} est marquée depuis raw : elle ne se remplace pas par un dépôt."
    ),
    "contract_version_name_invalid": (
        "Nom de version invalide : {d} (minuscules, chiffres, points et tirets)."
    ),
    "contract_version_format_mismatch": (
        "Le fichier n'est pas du format du contrat (format reconnu : {d})."
    ),
    "contract_version_malformed": "Le fichier est mal formé : {d}.",
    "contract_version_origin_invalid": (
        "La version {d} doit être déposée (`fichier`) ou marquée depuis raw (`source` et "
        "`chemin`) ; un dépôt passe par le type contrat_version."
    ),
    "contract_version_file_invalid": "Fichier de version mal placé : {d}.",
    "contract_version_source_missing": "La source {d} n'existe pas.",
    "contract_version_raw_missing": "Le contrat {d} n'est pas dans raw (collecte de la source).",
    "contract_document_duplicate": "Le document {d} existe déjà dans ce contrat.",
    "contract_document_not_found": (
        "Le document {d} n'est pas dans le contrat : l'ajouter d'abord à la liste `documents` "
        "du manifeste (type contrat)."
    ),
    "contract_document_not_written": (
        "Le document {d} est marqué depuis raw ou est un fichier joint : il se lit mais ne "
        "s'écrit pas ici."
    ),
    "contract_document_file_name_invalid": "Nom de fichier joint invalide : {d}.",
    "contract_document_key_invalid": "Clé de document invalide : {d} (minuscules, chiffres, -).",
    "contract_document_subject_missing": "Le document {d} doit avoir un sujet.",
    "contract_document_version_unknown": "Le document désigne une version inconnue : {d}.",
    "contract_document_origin_invalid": (
        "Le document {d} doit être rédigé, ou marqué depuis raw (`source` et `chemin`)."
    ),
    "contract_document_file_missing": (
        "Le document {d} n'a pas son fichier : l'ajouter à la liste `documents` crée celui "
        "d'un document rédigé ; un fichier joint se téléverse depuis la fiche du contrat."
    ),
    "contract_document_raw_missing": "Le markdown {d} n'est pas dans raw.",
    # Version par URL et schémas complémentaires (tickets 88b24cc4, 937bfcea, 61508122).
    "contract_url_protected": (
        "Le contrat à l'URL {d} est protégé (connexion demandée, ou page qui n'est pas un "
        "contrat) : rien n'est écrit. Seule une personne peut l'ouvrir dans son navigateur "
        "puis déposer le fichier (écran du contrat)."
    ),
    "contract_url_forbidden": "L'adresse {d} est sur un réseau interne : le serveur ne la lit pas.",
    "contract_url_invalid": "URL non acceptée : {d} (http ou https, sans identifiant).",
    "contract_url_unreachable": "Serveur injoignable : {d}.",
    "contract_url_timeout": "Le serveur n'a pas répondu à temps ({d} s).",
    "contract_url_status": "Le serveur a répondu avec le statut {d}.",
    "contract_url_not_contract": "La réponse de {d} n'est pas un contrat reconnu.",
    "contract_url_choice_required": (
        "Cette URL (page Swagger UI) propose plusieurs contrats : donner l'URL de l'un d'eux."
    ),
    "contract_version_url_invalid": "URL invalide : {d}.",
    "contract_schema_not_found": (
        "Le schéma {d} n'est pas dans le contrat : l'ajouter d'abord à la liste `schemas` du "
        "manifeste (type contrat)."
    ),
    "contract_schema_key_invalid": "Clé de schéma invalide : {d} (minuscules, chiffres, -).",
    "contract_schema_duplicate": "Le schéma {d} existe déjà dans ce contrat.",
    "contract_schema_name_missing": "Le schéma {d} doit avoir un nom (`nom`).",
    "contract_schema_format_unknown": (
        "Format de schéma inconnu : {d} (json-schema, avro, xsd ou protobuf)."
    ),
    "contract_schema_operation_required": "Le schéma {d} doit désigner une opération.",
    "contract_schema_operation_unknown": (
        "L'opération n'existe dans aucune version du contrat : {d} (signalé, le schéma reste)."
    ),
    "contract_schema_version_name_invalid": "Nom de version invalide : {d}.",
    "contract_schema_version_taken": "La version de schéma {d} existe déjà.",
    "contract_schema_version_not_found": "La version de schéma {d} n'existe pas.",
    "contract_schema_version_file_missing": (
        "Le fichier de la version de schéma {d} est absent : un fichier se dépose avec le "
        "type contrat_schema_version, pas en écrivant `fichier` dans le manifeste."
    ),
    "contract_schema_version_file_invalid": "Fichier de version de schéma mal placé : {d}.",
    "contract_schema_content_invalid": "Le fichier ne correspond pas au format du schéma : {d}.",
    # Contrat de fichiers (tickets dd1813f8, 5a6c232e) : les mêmes codes que l'écran ; le
    # détail nomme la version et l'élément en cause (`1.0 · fichier-b · Code`).
    "contract_version_not_depositable": (
        "Un contrat de fichiers s'écrit dans Ossie, il ne se dépose pas ({d}) : créer une "
        "version avec create_files_contract_version, puis écrire son contenu avec "
        "write_files_contract."
    ),
    "contract_version_frozen": (
        "La version {d} est figée : seule la dernière version se modifie. Créer une nouvelle "
        "version (create_files_contract_version), copie de la dernière, et l'écrire."
    ),
    "contract_files_format_required": (
        "Le contrat {d} n'est pas un contrat de fichiers (format « fichiers ») : ces actions "
        "ne s'appliquent qu'à lui."
    ),
    "contract_files_duplicate": "« {d} » apparaît deux fois : une clé ou un nom est unique.",
    "contract_files_key_invalid": "Clé invalide : {d} (minuscules, chiffres et tirets simples).",
    "contract_files_value_invalid": (
        "Valeur invalide : {d} (texte sur une ligne, sans espace au début ni à la fin ; une clé "
        "de catalogue sans espace)."
    ),
    "contract_files_name_missing": "Nom manquant : {d} (`nom`).",
    "contract_files_party_unknown": (
        "Partie inconnue : {d}. La déclarer dans `parties` (même appel ou avant)."
    ),
    "contract_files_file_no_column": "Le fichier n'a encore aucune colonne : {d}.",
    "contract_files_shape_invalid": (
        "Forme de fichier invalide : {d}. Seul `type: separateur` existe ; `guillemet` et "
        "`echappement` tiennent en un caractère."
    ),
    "contract_files_separator_missing": "Séparateur manquant : {d} (`forme.separateur`).",
    "contract_files_encoding_unknown": (
        "Encodage inconnu : {d} (`forme.encodage`, par exemple utf-8, iso-8859-1, windows-1252)."
    ),
    "contract_files_column_type_unknown": (
        "Type inconnu : {d} (texte, entier, decimal, date, date-heure ou booleen)."
    ),
    "contract_files_length_invalid": "Longueur invalide : {d} (`longueur`, un entier positif).",
    "contract_files_obligation_unknown": (
        "Obligation inconnue : {d} (obligatoire, facultative ou vide)."
    ),
    "contract_files_list_unknown": (
        "Liste de valeurs inconnue : {d}. La déclarer dans `listes` (même appel ou avant)."
    ),
    "contract_files_control_column_unknown": (
        "La colonne qui commande (`commande`) n'existe pas dans le fichier : {d}."
    ),
    "contract_files_control_column_no_list": (
        "La colonne qui commande doit avoir une liste de valeurs (`liste`) : {d}."
    ),
    "contract_files_rule_without_control": (
        "Le fichier a des règles (`regles`) mais aucune colonne qui commande (`commande`) : {d}."
    ),
    "contract_files_rule_value_unknown": (
        "La valeur d'une règle n'est pas dans la liste de la colonne qui commande : {d}. "
        "L'ajouter à la liste, ou corriger la valeur."
    ),
    "contract_files_rule_column_unknown": (
        "Une règle cite une colonne absente du fichier : {d}. Corriger `colonne`, ou ajouter "
        "la colonne au fichier."
    ),
    "contract_files_value_not_allowed": (
        "Valeur permise absente de la liste de la colonne : {d}. L'ajouter à la liste, ou la "
        "retirer de `valeurs`."
    ),
    "contract_files_key_not_allowed": (
        "Clé permise absente du catalogue de la colonne (`plusieurs.cles`) : {d}."
    ),
    "contract_files_item_not_found": "Élément introuvable : {d}.",
    # Contrat de messages (ticket 49e90b62) : les mêmes codes que l'écran ; le détail nomme
    # la version, le canal et le message en cause (`v1 · commandes · CommandePassee`).
    "contract_messages_not_depositable": (
        "Un contrat de messages s'écrit dans Ossie, il ne se dépose pas ({d}) : créer une "
        "version avec create_messages_contract_version, puis écrire ses canaux avec "
        "write_messages_contract."
    ),
    "contract_messages_format_required": (
        "Le contrat {d} n'est pas un contrat de messages (format « messages ») : ces actions "
        "ne s'appliquent qu'à lui."
    ),
    "contract_messages_technology_unknown": (
        "Technologie inconnue : « {d} » (kafka, rabbitmq, mqtt ou other)."
    ),
    "contract_messages_no_channel": "La version {d} n'a encore aucun canal.",
    "contract_messages_channel_no_message": "Le canal n'a encore aucun message : {d}.",
    "contract_messages_schema_missing": "Le message n'a pas encore de schéma : {d}.",
    "contract_messages_destination_missing": (
        "Canal sans destination : {d} (`envelope.topic`, obligatoire en kafka et en mqtt)."
    ),
    "contract_messages_envelope_field_unused": (
        "Champ d'enveloppe d'une autre technologie : {d}. Le retirer, ou changer de technologie."
    ),
    "contract_messages_name_missing": "Nom manquant : {d} (`name`).",
    "contract_messages_duplicate": "« {d} » apparaît deux fois : un nom est unique.",
    "contract_messages_topic_invalid": (
        "Sujet MQTT invalide : {d}. `+` occupe un niveau entier ; `#` est seul, au dernier niveau."
    ),
    "contract_messages_exchange_type_unknown": (
        "Type d'exchange inconnu : {d} (direct, topic, fanout ou headers)."
    ),
    "contract_messages_qos_invalid": "QoS invalide : {d} (`envelope.qos` : 0, 1 ou 2).",
    "contract_messages_payload_format_unknown": (
        "Format de payload inconnu : {d} (seul `json-schema` existe)."
    ),
    "contract_messages_schema_unreadable": (
        "Le schéma ne se lit pas : {d}. Le texte doit être du JSON ou du YAML valide."
    ),
    "contract_messages_schema_not_object": (
        "Le schéma n'est pas un objet : {d}. Un JSON Schema est un objet (`type`, "
        "`properties`…), pas une liste ni une valeur seule."
    ),
    "contract_messages_item_not_found": "Élément introuvable : {d}.",
    "contract_owner_invalid": (
        "Propriétaire mal désigné : « {d} ». « proprietaire » porte la référence « type/CLÉ » "
        "d'un objet de la cartographie."
    ),
    "contract_owner_unknown": (
        "Aucun objet « {d} » dans la cartographie : choisir un objet existant."
    ),
    # Seul `resolve_owner_unread` lève ce code dans l'espace Contrats : le message le dit
    # sans citer l'objet demandé, dont l'existence n'est pas à confirmer.
    "forbidden": (
        "Sans la lecture de la cartographie (cartographie:read), le propriétaire ne peut "
        "qu'être retiré ou gardé tel qu'il est en place."
    ),
    "contract_owner_type_not_allowed": (
        "« {d} » n'est pas d'un type associable aux sources : le propriétaire d'un contrat est "
        "un objet d'un type coché « Associable aux sources » sur sa fiche (x-source-owner, "
        "composant ou service applicatif)."
    ),
    "contract_version_view_unknown": (
        "Vue inconnue pour ce format : « {d} ». Une vue se déclare dans les Réglages "
        "(section « Vues des contrats ») ; « vue » porte sa clé."
    ),
    # Associer des contrats (ticket 551113b9).
    "contract_compare_count": "Associer porte sur 2 à {d} contrats, le contrat gardé compris.",
    "contract_associate_formats": "Seuls des contrats de même format s'associent ({d}).",
    "contract_associate_view_collision": (
        "Deux versions du même contrat arriveraient sous la même référence ({d}) : choisir "
        "une autre vue pour l'une des deux (views)."
    ),
    "contract_associate_unconfirmed": (
        "{d} élément(s) du contrat gardé seraient remplacés par un contenu différent : relire "
        "le plan (plan_only) puis rappeler avec confirm_replacements=true."
    ),
    "contract_associate_file_missing": (
        "Un fichier à reprendre manque ({d}) : rien n'a été associé."
    ),
    "contract_associate_link_unreadable": (
        "Le fichier de liens {d} ne se lit pas et cite un contrat absorbé : le corriger avant "
        "d'associer. Rien n'a été associé."
    ),
    "contract_associate_link_left": (
        "L'objet {d} citerait encore un contrat absorbé après l'association : rien n'a été associé."
    ),
}


def _message(code: str, detail: str) -> str:
    return _MESSAGES.get(code, "Refus de l'espace Contrats : {d}.").format(d=detail or code)


def contract_message(code: str, detail: str) -> str:
    """Le message en français d'un refus de l'espace Contrats : ce qui ne va pas et quoi
    corriger (partagé par les types de document et les actions de l'espace)."""
    return _message(code, detail)


# --- Localisation ----------------------------------------------------------------------------


def locate_contrat(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """Le manifeste du contrat, retrouvé par sa clé quel que soit son domaine (07/12/2026) ;
    sans chemin tant qu'il n'existe pas (son domaine viendra du contenu écrit)."""
    key = _key("contrat", identity)
    return Location("contrat", {"key": key}, find_manifest(root, key) if root is not None else None)


def locate_version(root: Path | None, identity: Mapping[str, Any]) -> Location:
    key = _key("contrat_version", identity)
    name = identity.get("version")
    if not isinstance(name, str) or not is_valid_version_ref(name):
        raise _bad(
            "contrat_version", "version", name,
            "un nom de version (ex. « v1 »), suivi de « @<vue> » pour une version qui a une vue",
        )  # fmt: skip
    path = None
    contract = read_contract(root, key) if root is not None else None
    version = contract.version(name) if contract is not None else None
    if root is not None and contract is not None and version is not None:
        path = version_content_path(root, scoped_raw(), contract, version)
    return Location("contrat_version", {"key": key, "version": name}, path)


def locate_document(root: Path | None, identity: Mapping[str, Any]) -> Location:
    key = _key("contrat_document", identity)
    doc_key = identity.get("document")
    if not isinstance(doc_key, str) or not is_valid_document_key(doc_key):
        raise _bad("contrat_document", "document", doc_key, "une clé de document (ex. « auth »)")
    contract = read_contract(root, key) if root is not None else None
    path: str | None = (
        document_path(contract.domain, key, doc_key) if contract is not None else None
    )
    document = contract.document(doc_key) if contract is not None else None
    if root is not None and contract is not None and document is not None and not document.written:
        path = document_content_path(root, scoped_raw(), contract, document)
    return Location("contrat_document", {"key": key, "document": doc_key}, path)


# --- Validateurs (le service de l'écran) -----------------------------------------------------


def _raw_version(path: str) -> str | None:
    """La version d'un objet raw : son empreinte en base (None hors raw ou hors portée)."""
    found = split_raw_path(path)
    raw = scoped_raw()
    return raw.checksum(*found) if found is not None and raw is not None else None


def _file(root: Path, path: str | None, parse: Any) -> Document | None:
    """Le document au chemin donné : un fichier de la vue, ou un objet raw lu en base.

    Le contenu d'un objet raw se charge à la demande : une lecture est refaite une fois
    chargé (`contrats.raw.reread`). Une écriture ne peut pas l'attendre ; elle voit le
    document (sa version, son empreinte en base) sans contenu, ce qui suffit à le
    supprimer ou à refuser de le réécrire (un objet raw ne s'écrit pas ici)."""
    if path is None:
        return None
    found = split_raw_path(path)
    if found is not None:
        raw = scoped_raw()
        version = _raw_version(path)
        if raw is None or version is None:
            return None
        data = raw.content(*found)
        return Document(parse(data) if data is not None else None, version, path)
    # Même règle que l'écran (ticket 15e80eea) : un fichier atteint à travers un lien
    # symbolique du dépôt est absent, jamais lu ni rendu à l'agent.
    if not is_plain_file(root, root / path):
        return None
    data = read_plain_bytes(root, root / path)
    return Document(parse(data), git_blob_sha(data), path)


def _require(root: Path, key: str) -> Contract:
    try:
        contract = read_contract(root, key)
    except ContractError as exc:
        raise _refusal(exc) from None
    if contract is None:
        raise _refusal(ContractError("contract_not_found", key), "key")
    return contract


class ContratStore:
    """Le manifeste d'un contrat : écrit par `save_contract` (contrôles de forme du
    format). Un dépôt de fichier passe par `contrat_version`, un texte de document par
    `contrat_document`."""

    @staticmethod
    def _placed(root: Path, contract: Contract, label: Any, *, create: bool) -> Contract:
        """Le contrat avec son domaine (Gael, 07/12/2026) : celui du contenu (`domaine`),
        obligatoire à la création ; à la mise à jour, l'actuel s'il est omis, et un autre
        domaine range le contrat ailleurs (fichiers renommés) avant d'écrire."""
        current = None if create else read_contract(root, contract.key)
        if label is None and current is not None:
            return replace(contract, domain=current.domain)
        domain = domain_slug(label) if isinstance(label, str) else ""
        if not domain:
            raise _refusal(ContractError("contract_domain_invalid", str(label or "")), "$.domaine")
        if current is not None and current.domain != domain:
            move_contract(root, contract.key, domain)
        # Un domaine nouveau garde le libellé donné par l'agent, comme à l'écran (07/12/2026).
        ensure_domain_file(root, domain, label)
        return replace(contract, domain=domain)

    def read(self, root: Path, location: Location) -> Document | None:
        # Le domaine n'est pas dans le manifeste (il est dans le nom du fichier, 07/12/2026) :
        # rendu dans le contenu lu, pour que l'agent le relise et le réécrive tel quel.
        found = split_contract_file(location.path) if location.path else None

        def parse(data: bytes) -> Any:
            content = yaml.safe_load(data.decode("utf-8"))
            if isinstance(content, dict) and found is not None:
                return {"domaine": found[0], **content}
            return content

        return _file(root, location.path, parse)

    def write(self, root: Path, location: Location, content: Any, *, create: bool) -> list[str]:
        if not isinstance(content, Mapping):
            raise DocumentError(
                "write_content_invalid",
                "$",
                "Le contenu d'un contrat est son manifeste : un objet (cle, nom, format, "
                "versions, documents).",
                received=type(content).__name__,
            )
        manifest = dict(content)
        label = manifest.pop("domaine", None)
        try:
            contract = parse_contract(yaml.safe_dump(manifest, allow_unicode=True))
        except ContractError as exc:
            raise _refusal(exc) from None
        contract = self._placed(root, contract, label, create=create)
        if not create:
            contract = _kept_views(contract, read_contract(root, contract.key))
        _check_new_views(root, contract, None if create else read_contract(root, contract.key))
        if contract.key != location.identity["key"]:
            raise DocumentError(
                "write_identity_mismatch",
                "$.cle",
                f"La clé du contenu ({contract.key}) n'est pas celle de l'identité.",
                expected=location.identity["key"],
                received=contract.key,
            )
        _check_new_owner(root, contract, None if create else read_contract(root, contract.key))
        raw = scoped_raw()
        _check_new_raw_targets(
            root, raw, contract, None if create else read_contract(root, contract.key)
        )
        # Un document rédigé ajouté reçoit son fichier (vide), comme à l'écran. Règle de
        # sécurité (ticket bed6872e) : le chemin est contrôlé avant `exists`, qui suivrait un
        # lien symbolique ; un lien est refusé, jamais suivi.
        for document in contract.documents:
            if not (document.written and is_valid_document_key(document.key)):
                continue
            try:
                target = plain_target(
                    root, document_path(contract.domain, contract.key, document.key)
                )
            except ContractError as exc:
                raise _refusal(exc) from None
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("", encoding="utf-8")
        before = None if create else read_contract(root, contract.key)
        _check_new_schemas(root, raw, contract, before)
        problems = save_contract(root, contract, create=create)
        if problems:
            raise _problem(problems[0])
        # Un schéma retiré de la liste emporte ses fichiers, comme à l'écran (ticket
        # 937bfcea : « supprimer un schéma supprime ses fichiers, rien d'autre »).
        kept = {s.key for s in contract.schemas}
        for schema in before.schemas if before is not None else ():
            if schema.key in kept or not is_valid_schema_key(schema.key):
                continue
            for version in schema.versions:
                try:
                    stale = plain_target(root, contract_path(contract, version.file))
                except ContractError as exc:
                    raise _refusal(exc) from None
                stale.unlink(missing_ok=True)
        # Un fichier joint retiré de la liste (ou remplacé par un document rédigé) emporte son
        # fichier, comme « Retirer » à l'écran : jusqu'à 10 Mo ne restent pas orphelins.
        joined = {
            attachment_path(contract.domain, contract.key, d.key, d.file)
            for d in contract.documents
            if d.attached
        }
        for document in before.documents if before is not None else ():
            if not (document.attached and is_valid_document_key(document.key)):
                continue
            path = attachment_path(before.domain, before.key, document.key, document.file)
            if path in joined:
                continue
            try:
                plain_target(root, path).unlink(missing_ok=True)
            except ContractError as exc:
                raise _refusal(exc) from None
        return [
            _message(p.code, p.detail)
            for p in check_contract(root, contract, raw=raw)
            if p.code.endswith("raw_missing") or p.code.endswith("source_missing")
        ]

    def delete(self, root: Path, location: Location) -> None:
        try:
            delete_contract(root, location.identity["key"])
        except ContractError as exc:
            raise _refusal(exc, "key") from None


def _check_new_owner(root: Path, contract: Contract, before: Contract | None) -> None:
    """Un propriétaire nouveau suit la règle de l'écran (ticket de0043eb, critère 5) : un objet
    existant d'un type associable aux sources, mêmes codes d'erreur. Celui déjà en place, relu
    puis réécrit tel quel, n'est pas revérifié : il est signalé par la page du contrat, jamais
    effacé ni refusé (un agent qui modifie autre chose ne doit pas buter dessus). Sans
    `cartographie:read` de la personne, comme à l'écran (ticket 518727da) : seulement retirer
    ou garder ; tout autre choix est `forbidden` avant forme et existence, sans quoi
    `contract_owner_unknown` dirait quels objets existent."""
    current = before.owner if before is not None else ""
    try:
        if not reads_cartographie_in_scope():
            resolve_owner_unread(current, contract.owner)
        elif contract.owner and contract.owner != current:
            resolve_owner(read_cartographie(root), contract.owner)
    except ContractError as exc:
        raise _refusal(exc, "$.proprietaire") from None


def _kept_views(contract: Contract, before: Contract | None) -> Contract:
    """Les versions réécrites sans `vue` gardent celle qu'elles avaient (ticket 9cfc2116 :
    les outils « gardent celle en place quand un appel ne la transmet pas ») : un agent qui
    relit puis réécrit un manifeste d'avant les vues ne les efface pas. Une version sans vue
    de ce nom existait déjà, ou plusieurs vues pour ce nom : rien à deviner, l'entrée reste
    sans vue."""
    if before is None:
        return contract
    given = {v.ref for v in contract.versions}
    versions = []
    for version in contract.versions:
        if not version.view and version.name not in {b.ref for b in before.versions}:
            same = [b for b in before.versions if b.name == version.name and b.ref not in given]
            if len(same) == 1:
                version = replace(version, view=same[0].view)
                given.add(version.ref)
        versions.append(version)
    return replace(contract, versions=tuple(versions))


def _check_new_views(root: Path, contract: Contract, before: Contract | None) -> None:
    """Une vue **posée** par l'appel doit être déclarée pour le format, comme à l'écran ;
    une vue déjà en place et retirée depuis des Réglages reste seulement signalée (la
    publication la bloque)."""
    for rank, version in enumerate(contract.versions):
        known = before is not None and before.version(version.ref) is not None
        if not version.view or known:
            continue
        try:
            require_view(root, contract, version.view)
        except ContractError as exc:
            raise _refusal(exc, f"$.versions[{rank}].vue") from None


def _check_new_schemas(
    root: Path, raw: RawContracts | None, contract: Contract, before: Contract | None
) -> None:
    """Un schéma **ajouté** doit désigner une opération du contrat, comme à l'écran (ticket
    61508122 : « même résultat que par l'écran ») ; un schéma déjà là dont l'opération a
    disparu reste seulement signalé (ticket 937bfcea)."""
    operations = verifiable_operations(root, raw, contract)
    for rank, schema in enumerate(contract.schemas):
        known = before is not None and before.schema(schema.key) is not None
        if known or operations is None or not schema.operation or schema.operation in operations:
            continue
        detail = f"{schema.key} · {schema.operation}"
        raise _problem(
            Problem("", "contract_schema_operation_unknown", detail, rank, f"schemas[{rank}]")
        )


def _check_new_raw_targets(
    root: Path, raw: RawContracts | None, contract: Contract, before: Contract | None
) -> None:
    """Une version ou un document **ajouté** depuis raw doit y exister, en base (et, pour
    une version, être du format du contrat) : c'est ce que l'écran propose (« Exposer… »).
    Une entrée déjà là dont la cible a disparu reste seulement signalée. Hors portée raw
    (aucune primitive), rien n'est vérifiable ici : l'espace Contrats le signalera."""
    if raw is None:
        return
    for rank, version in enumerate(contract.versions):
        known = before is not None and before.version(version.ref) == version
        if version.deposited or known or not (version.source and version.path):
            continue
        found = raw_contract_format(root, raw, version.source, version.path)
        if found is None:
            code = (
                "contract_version_raw_missing"
                if source_exists(root, version.source)
                else "contract_version_source_missing"
            )
            detail = version.path if code.endswith("raw_missing") else version.source
            raise _problem(Problem("", code, detail, rank, f"versions[{rank}]"))
        if found != contract.format:
            raise _problem(
                Problem("", "contract_version_format_mismatch", found, rank, f"versions[{rank}]")
            )
    for rank, document in enumerate(contract.documents):
        known = before is not None and before.document(document.key) == document
        if document.written or known or not (document.source and document.path):
            continue
        if raw_document_path(root, raw, document.source, document.path) is None:
            raise _problem(
                Problem(
                    "", "contract_document_raw_missing", document.path, rank, f"documents[{rank}]"
                )
            )


def _files_content(data: bytes) -> Any:
    text = data.decode("utf-8", errors="replace")
    try:
        content = yaml.safe_load(text)
    except yaml.YAMLError:
        return text
    return content if isinstance(content, dict) else ({} if content is None else text)


class ContratVersionStore:
    """Une version : déposer (création) ou remplacer (modification) un fichier, mêmes
    analyses et refus que l'écran ; rien n'est écrit dans raw. Supprimer = retirer la
    version (une version marquée depuis raw quitte seulement le contrat)."""

    def read(self, root: Path, location: Location) -> Document | None:
        # Une version d'un contrat de fichiers (ticket 5a6c232e) se lit structurée : parties,
        # fichiers (forme, colonnes, colonne qui commande, règles) et listes, sous la forme
        # que write_files_contract écrit. Un contenu illisible est rendu tel quel, en texte.
        # Celle d'un contrat de messages (ticket 49e90b62) aussi, sous la forme que
        # write_messages_contract écrit.
        if location.path is not None and location.path.endswith(
            (FILES_CONTENT_SUFFIX, MESSAGES_CONTENT_SUFFIX)
        ):
            return _file(root, location.path, _files_content)
        return _file(root, location.path, lambda d: d.decode("utf-8-sig", errors="replace"))

    def write(self, root: Path, location: Location, content: Any, *, create: bool) -> list[str]:
        key, name = location.identity["key"], location.identity["version"]
        contract = _require(root, key)
        if contract.format == FORMAT_FILES:
            # Écrire toute une version d'un coup écraserait un travail en cours : un contrat de
            # fichiers s'écrit élément par élément (write_files_contract).
            raise _refusal(ContractError("contract_version_not_depositable", f"{key} · {name}"))
        if contract.format == FORMAT_MESSAGES:
            raise _refusal(ContractError("contract_messages_not_depositable", f"{key} · {name}"))
        if not isinstance(content, str):
            raise DocumentError(
                "write_content_invalid",
                "$",
                "Le contenu d'une version est le fichier du contrat, en texte.",
                received=type(content).__name__,
            )
        existing = contract.version(name)
        if create and existing is not None:
            raise _refusal(ContractError("contract_version_taken", name), "version")
        try:
            deposit_version(root, key, name, default_filename(content), content.encode())
        except ContractError as exc:
            raise _refusal(exc) from None
        return []

    def delete(self, root: Path, location: Location) -> None:
        try:
            remove_version(root, location.identity["key"], location.identity["version"])
        except ContractError as exc:
            raise _refusal(exc, "version") from None


class ContratDocumentStore:
    """Le texte d'un document rédigé (markdown) ; un document marqué depuis raw se lit
    mais ne s'écrit pas. Le document doit figurer dans le manifeste (type `contrat`)."""

    def read(self, root: Path, location: Location) -> Document | None:
        contract = read_contract(root, location.identity["key"])
        document = contract.document(location.identity["document"]) if contract else None
        if document is not None and document.attached:
            # Un fichier joint (Gael, 24/12/2026) n'est jamais rendu comme du texte : ce
            # qu'il est, et où le trouver.
            name = document.file
            return _file(
                root,
                location.path,
                lambda d: (
                    f"Fichier joint « {name} » ({len(d)} octets) : il ne se lit pas ici, il "
                    "se télécharge depuis la fiche du contrat."
                ),
            )
        return _file(root, location.path, lambda d: d.decode("utf-8", errors="replace"))

    def write(self, root: Path, location: Location, content: Any, *, create: bool) -> list[str]:
        if not isinstance(content, str):
            raise DocumentError(
                "write_content_invalid",
                "$",
                "Le contenu d'un document est son texte markdown.",
                received=type(content).__name__,
            )
        try:
            save_document_text(
                root, location.identity["key"], location.identity["document"], content
            )
        except ContractError as exc:
            raise _refusal(exc, "document") from None
        return []

    def delete(self, root: Path, location: Location) -> None:
        try:
            remove_document(root, location.identity["key"], location.identity["document"])
        except ContractError as exc:
            raise _refusal(exc, "document") from None


# --- Listes : fichiers ou index (ticket 050b96ea) ----------------------------------------------


class _FileContrats:
    """Les contrats d'une copie de travail."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def contracts(self) -> dict[str, Contract]:
        return load_contracts(self.root)

    def written_text(self, contract: Contract, document_key: str) -> str:
        rel = document_path(contract.domain, contract.key, document_key)
        try:
            # Pas à travers un lien symbolique du dépôt (15e80eea) : `LinkedPathError`.
            return read_plain_text(self.root, self.root / rel)
        except (OSError, UnicodeDecodeError):
            return ""

    def files_text(self, rel: str) -> str:
        try:
            return files_text((self.root / rel).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            return ""

    def raw_document(self, source: str, path: str) -> str | None:
        return raw_document_path(self.root, scoped_raw(), source, path)

    def version(self, path: str) -> str | None:
        # Celle du fichier, calculée par la liste ; celle de l'objet en base pour raw.
        return _raw_version(path)


class _IndexContrats:
    """Les contrats d'une vue, lus dans l'index : le texte des manifestes et des documents
    rédigés (`contrats.indexed`), et la présence des copies tenues dans raw — en base
    dans la portée raw des primitives, dans l'index sinon."""

    def __init__(self, snap: Snapshot) -> None:
        self._files = snap.files

    def _text(self, path: str, fact: str) -> str | None:
        found = self._files.get(path)
        value = (found[1] or {}).get(fact) if found is not None else None
        return value if isinstance(value, str) else None

    def contracts(self) -> dict[str, Contract]:
        out: dict[str, Contract] = {}
        for path in sorted(p for p in self._files if is_manifest(p)):
            text = self._text(path, MANIFEST_FACT)
            if text is None:
                continue
            try:
                contract = parse_contract(text)
            except ContractError:
                continue
            found = split_contract_file(path)
            out.setdefault(contract.key, replace(contract, domain=found[0] if found else ""))
        return out

    def written_text(self, contract: Contract, document_key: str) -> str:
        rel = document_path(contract.domain, contract.key, document_key)
        return self._text(rel, DOCUMENT_FACT) or ""

    def files_text(self, rel: str) -> str:
        return self._text(rel, FILES_FACT) or ""

    def raw_document(self, source: str, path: str) -> str | None:
        rel = raw_document_rel(source, path)
        if rel is None or source_manifest_path(source) not in self._files:
            return None
        raw, found = scoped_raw(), split_raw_path(rel)
        if raw is not None and found is not None:
            return rel if raw.has(*found) else None
        return rel if rel in self._files else None

    def version(self, path: str) -> str | None:
        raw_version = _raw_version(path)
        if raw_version is not None:
            return raw_version
        found = self._files.get(path)
        return found[0] if found is not None else None


_Contrats = _FileContrats | _IndexContrats


def _given(query: ListQuery, name: str) -> str | None:
    value = query.identity.get(name)
    return value if isinstance(value, str) and value else None


def _latest_files_text(provider: _Contrats, contract: Contract) -> str:
    """Ce que décrit la dernière version d'un contrat de fichiers (ticket 65146a30) ; vide
    pour les autres formats. Les anciennes versions ne sont pas cherchées : une valeur
    retirée depuis ne retrouve plus le contrat."""
    if contract.format != FORMAT_FILES or not contract.versions:
        return ""
    last = contract.versions[-1]
    return provider.files_text(contract_path(contract, last.content)) if last.content else ""


def _owner_wanted(query: ListQuery) -> str | None:
    """Le propriétaire que demandent les filtres (ticket 67f86d80) : sa référence, « » pour
    les contrats sans propriétaire, None sans filtre. Comparé tel quel au propriétaire rangé,
    comme `source` / `cible` comparent la référence d'un objet : même casse. La forme
    complète est exigée, comme à l'écriture (`resolve_owner`) : une clé seule ne désigne pas
    le propriétaire rangé. Un objet inexistant n'est pas cherché dans la cartographie :
    aucun contrat ne le porte, la liste est vide."""
    value = query.filters.get(PROPRIETAIRE.name)
    without = query.filters.get(SANS_PROPRIETAIRE.name) is not None
    if value is None:
        return "" if without else None
    where = f"$.filters.{PROPRIETAIRE.name}"
    if without:
        raise DocumentError(
            "list_filter_invalid",
            where,
            f"« {PROPRIETAIRE.name} » et « {SANS_PROPRIETAIRE.name} » s'excluent : en "
            "donner un seul.",
            received=[PROPRIETAIRE.name, SANS_PROPRIETAIRE.name],
            expected=[PROPRIETAIRE.name],
        )
    type_slug, key = split_ref(value.strip())
    if not type_slug or not key:
        raise DocumentError(
            "list_filter_invalid",
            where,
            f"« {value} » ne désigne pas un objet de la cartographie : le propriétaire se "
            "donne sous la forme « type/CLÉ », par exemple « application/APP-CAISSE ».",
            received=value,
            expected="type/KEY",
        )
    return value.strip()


def _contrats(provider: _Contrats, query: ListQuery) -> list[Item]:
    """Les contrats de l'espace : clé, nom, format, versions et documents. La recherche
    porte sur le nom, les sujets des documents et le texte des documents rédigés ; pour un
    contrat de fichiers, aussi sur ce que décrit sa dernière version (fichiers, colonnes,
    listes et valeurs)."""
    wanted = _given(query, "key")
    fmt = query.filters.get("format")
    owned = _owner_wanted(query)
    out = []
    for key, contract in sorted(provider.contracts().items()):
        if (wanted and key != wanted) or (fmt and contract.format != fmt):
            continue
        if owned is not None and contract.owner != owned:
            continue
        path = manifest_path(contract.domain, key)
        summary = {
            "domaine": contract.domain,
            "format": contract.format,
            # Ticket 67f86d80 : l'agent voit le propriétaire sans relire chaque contrat.
            "proprietaire": contract.owner or None,
            "versions": [v.ref for v in contract.versions],
            "documents": [d.key for d in contract.documents],
            "schemas": [s.key for s in contract.schemas],
        }
        # Le propriétaire « type/CLÉ » : la recherche globale le nomme sur le résultat.
        if contract.owner:
            summary["owner"] = contract.owner
        written = [provider.written_text(contract, d.key) for d in contract.documents if d.written]
        described = _latest_files_text(provider, contract)
        text = " ".join(
            [contract.name, *(d.subject for d in contract.documents), *written]
            + ([described] if described else [])
        )
        name = contract.name or key
        out.append(
            Item({"key": key}, name, path, summary, text=text, version=provider.version(path))
        )
    return out


def contrat_versions(root: Path, query: ListQuery) -> list[Item]:
    """Les versions des contrats : déposées, ou marquées depuis raw (source, chemin ; la
    copie en base)."""
    wanted = _given(query, "key")
    raw = scoped_raw()
    out = []
    for key, contract in sorted(load_contracts(root).items()):
        if wanted and key != wanted:
            continue
        for version in contract.versions:
            path = version_content_path(root, raw, contract, version) or (
                contract_path(contract, version.file) if version.deposited else ""
            )
            summary: dict[str, Any] = {
                "format": contract.format,
                "origin": "deposited" if version.deposited else "raw",
            }
            if not version.deposited:
                summary.update(source=version.source, chemin=version.path)
            if version.url:
                # Version par URL (ticket 61508122) : l'agent lit son origine, sans
                # identifiant ni jeton (décision de Gael, ticket 3ca21178 : masquée comme
                # à l'écran ; le manifeste lu par `read_document` reste celui de Git).
                summary.update(url=masked_url(version.url), recupere_le=version.fetched_at)
            if version.view:
                # La vue de la version (ticket 9cfc2116) ; l'identité porte sa référence.
                summary["vue"] = version.view
            out.append(
                Item(
                    {"key": key, "version": version.ref},
                    f"{key} {version.ref}",
                    path,
                    summary,
                    version=_raw_version(path) if path else None,
                )
            )
    return out


def _contrat_documents(provider: _Contrats, query: ListQuery) -> list[Item]:
    """Les documents des contrats : rédigés (la recherche porte sur leur texte), ou
    marqués depuis raw (lecture seule). Un document marqué n'est listé qu'une fois, sous
    le contrat qui l'expose ; son texte est celui d'un document de raw, il n'est pas
    repris ici."""
    wanted = _given(query, "key")
    out = []
    for key, contract in sorted(provider.contracts().items()):
        if wanted and key != wanted:
            continue
        for document in contract.documents:
            summary: dict[str, Any] = {
                "subject": document.subject,
                "origin": document.origin,
            }
            if document.version:
                summary["version"] = document.version
            if document.written:
                path = document_path(contract.domain, key, document.key)
                text = f"{document.subject} {provider.written_text(contract, document.key)}"
            elif document.attached:
                summary["fichier"] = document.file
                path = attachment_path(contract.domain, key, document.key, document.file)
                text = f"{document.subject} {document.file}"
            else:
                summary.update(source=document.source, chemin=document.path)
                path = (
                    provider.raw_document(document.source, document.path)
                    or raw_document_rel(document.source, document.path)
                    or ""
                )
                text = document.subject
            out.append(
                Item(
                    {"key": key, "document": document.key},
                    document.subject or document.key,
                    path,
                    summary,
                    text=text,
                    version=provider.version(path) if path else None,
                )
            )
    return out


def contrats(root: Path, query: ListQuery) -> list[Item]:
    return _contrats(_FileContrats(root), query)


def contrats_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    return _contrats(_IndexContrats(snap), query)


def contrat_documents(root: Path, query: ListQuery) -> list[Item]:
    return _contrat_documents(_FileContrats(root), query)


def contrat_documents_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    return _contrat_documents(_IndexContrats(snap), query)
