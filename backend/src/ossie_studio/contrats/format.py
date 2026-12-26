"""Format de l'espace Contrats (ticket docflow c6725ef9, epic « Contrats — espace
Contrats et formats GraphQL / WSDL »). Socle de l'epic : les fichiers que les autres
tickets lisent et écrivent ; aucun écran.

Décisions de Gael :

- **exposer un contrat = le faire entrer dans l'espace Contrats** ;
- **un contrat = une API avec ses versions** (et non un fichier), d'un seul format
  (`openapi`, `graphql`, `wsdl` ou `avro` — ticket a4aa2865) ;
- une version est **soit un fichier déposé dans le contrat**, rangé dans l'espace
  Contrats, **soit un contrat trouvé par la collecte dans une source Git**, qui
  **reste dans raw** : l'espace pointe vers lui et suit ses changements, sans le
  copier ;
- **une liste de documents (clé, sujet)**, sans limite de nombre : rédigés dans le
  contrat (markdown), ou marqués depuis raw (un markdown collecté), qui restent dans
  raw, suivis et non éditables ici ;
- **un fichier déposé ne produit rien dans raw** (règle provisoire) : il vit sous
  `contrats/`, qu'aucune collecte ne lit ;
- **un domaine par contrat**, propre aux contrats (Gael, 07/12/2026 : libellé libre,
  sans lien avec les domaines des modèles), **obligatoire** ; les fichiers sont nommés
  **à plat comme les datasets**, préfixés par le domaine et la clé.

```
contrats/<domaine>.<clé>.contrat.yaml
contrats/<domaine>.<clé>.<version>.version.<ext>       ← fichiers déposés, tels quels
contrats/<domaine>.<clé>.<version>.swagger2.<ext>      ← Swagger 2.0 reçu, quand converti
contrats/<domaine>.<clé>.<document>.document.md        ← documents rédigés
contrats/<domaine>.<clé>.<document>.piece-jointe.<ext>  ← fichiers joints, tels quels
contrats/<domaine>.<clé>.<schéma>.<version>.schema.<ext> ← schémas complémentaires
contrats/<domaine>.<clé>.<version>.fichiers.yaml        ← contrat de fichiers : une version
contrats/<domaine>.<clé>.<version>.messages.yaml        ← contrat de messages : une version
```

`<clé>` est en minuscules. Ni un domaine (slug) ni une clé ne contiennent de point :
`<domaine>.<clé>.` se découpe sans ambiguïté. Un nom de version peut en contenir, d'où
le suffixe de nature avant l'extension : deux fichiers d'un contrat ne se confondent
jamais. Une version qui porte une vue (ticket 9cfc2116, `views.py`) est désignée par
sa **référence** `<version>@<vue>` (`ContractVersion.ref`), dans les noms de fichiers
comme dans les adresses de l'API : « 1.0 » sans vue et « 1.0 » vue `passerelle`
coexistent (`…1.0.version.yaml`, `…1.0@passerelle.version.yaml`). `@` n'entre ni dans un
nom de version ni dans une clé de vue : la référence se découpe sans ambiguïté, et une
version sans vue garde sa référence, son nom, donc ses fichiers à l'octet près.

Le domaine est porté par le nom de fichier seul (comme la nature d'un dataset) ;
la clé reste unique parmi tous les contrats, les références par clé restent valables.
Le manifeste garde des chemins **internes** (`versions/v1.yaml`, `documents/x.md`…),
traduits en noms à plat par `contract_file` : changer de domaine renomme les fichiers
sans réécrire le manifeste. L'ancien rangement en répertoire (`contrats/<clé>/`) n'est
plus lu (aucun contrat existant à reprendre, Gael, 07/12/2026).

Contrat de fichiers (ticket dd1813f8, format `fichiers`) : il **s'écrit dans Ossie**, il
n'est pas déposé. Chaque version a son contenu dans un fichier à elle (`files_model.py`) ;
le manifeste garde sa note et sa date de mise à jour. **Seules les anciennes versions sont
figées** (Gael : « on ne fige que les anciennes versions ») : toute écriture sur une version
qui n'est pas la dernière est refusée ; la dernière reste modifiable, même publiée.
Le contrat de messages (ticket 49e90b62, format `messages`, `messages_model.py`) suit la
même règle : ces deux formats sont les formats **écrits** (`WRITTEN_FORMATS`).

Les contrôles se font à la lecture, chacun avec la clé en cause ; une version ou un
document marqué depuis raw dont la cible a disparu est **signalé, pas supprimé**.

Raw vit en base, par espace (epic « Raw hors du dépôt de travail », ticket fe9b62bd) :
ce qu'une version ou un document marqué y lit vient de `RawContracts` (`contrats/raw.py`),
jamais de `sources/<source>/raw/` du dépôt ; seul le manifeste de la source se lit dans
la vue. Un chemin de contenu garde sa forme (`sources/<source>/raw/<copie>`) :
`read_content` le lit au bon endroit.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ossie_studio.cartographie.model import is_valid_key
from ossie_studio.contrats.files_model import SIGNALED as FILES_SIGNALED
from ossie_studio.contrats.files_model import FilesUnreadable, parse_files, spec_problems
from ossie_studio.contrats.messages_model import SIGNALED as MESSAGES_SIGNALED
from ossie_studio.contrats.messages_model import MessagesUnreadable, parse_messages
from ossie_studio.contrats.messages_model import spec_problems as messages_problems
from ossie_studio.contrats.raw import RawContracts, raw_path, split_raw_path
from ossie_studio.contrats.schema_model import (
    SCHEMAS_DIR,
    OperationSchema,
    parse_schemas,
    schema_problems,
)
from ossie_studio.contrats.schema_model import SIGNALED as SCHEMA_SIGNALED
from ossie_studio.contrats.url_fetch import is_acceptable_url, masked_url
from ossie_studio.parsers import avro, graphql, openapi, swagger2, wsdl
from ossie_studio.parsers.markdown import DOCS_DIR
from ossie_studio.problems import Problem
from ossie_studio.referentiels.model import dump_model
from ossie_studio.slugs import slugify
from ossie_studio.sources.paths import MANIFEST_FILENAME, SOURCES_DIR, is_valid_source_slug
from ossie_studio.tree_guard import (
    crosses_link,
    is_plain_dir,
    is_plain_file,
    read_plain_bytes,
    read_plain_text,
)

CONTRATS_DIR = "contrats"
MANIFEST_NAME = "contrat.yaml"
VERSIONS_DIR = "versions"
# Le Swagger 2.0 reçu, gardé tel quel à côté de sa conversion (ticket 88b24cc4). Un
# sous-répertoire et non un suffixe : un nom de version peut contenir des points
# (« 1.2.0.swagger » est un nom valide), un sous-répertoire ne peut pas entrer en collision.
ORIGINALS_DIR = "swagger2"
DOCUMENTS_DIR = "documents"
DOCUMENT_SUFFIX = ".md"
# Le fichier d'une version de contrat : un contrat d'API pèse quelques centaines de Ko ; au-delà,
# c'est une erreur. La même borne pour toute version déposée : à l'écran, par URL, par le MCP.
MAX_VERSION_BYTES = 5_000_000
# Un fichier joint (Gael, 24/12/2026 : « ajouter des documents à uploader dans les
# contrats ») : un document du contrat qui est un fichier téléversé, de tout type, gardé
# tel quel dans le dépôt de l'espace (il passe par le brouillon et la publication, comme le
# reste du contrat). Rangé sous la clé du document et l'extension de son nom d'origine ; le
# nom d'origine est dans le manifeste (`fichier`), rendu au téléchargement.
ATTACHMENTS_DIR = "pieces-jointes"
# 10 Mo par fichier (Gael) : chaque nouvelle version d'un fichier joint fait grossir le dépôt.
ATTACHMENT_MAX_BYTES = 10 * 1024 * 1024

FORMAT_OPENAPI = "openapi"
FORMAT_GRAPHQL = "graphql"
FORMAT_WSDL = "wsdl"
FORMAT_AVRO = "avro"
# Contrat de fichiers (ticket dd1813f8) : écrit dans Ossie, jamais déposé.
FORMAT_FILES = "fichiers"
# Contrat de messages (MOM, ticket 49e90b62) : écrit dans Ossie, jamais déposé.
FORMAT_MESSAGES = "messages"
FORMATS = (
    FORMAT_OPENAPI, FORMAT_GRAPHQL, FORMAT_WSDL, FORMAT_AVRO, FORMAT_FILES, FORMAT_MESSAGES,
)  # fmt: skip
# Les formats écrits dans Ossie : leurs versions ne se déposent pas, ne s'exposent pas depuis
# raw, et seules les anciennes sont figées.
WRITTEN_FORMATS = (FORMAT_FILES, FORMAT_MESSAGES)
# Le contenu d'une version d'un contrat de fichiers : `fichiers/<version>.yaml` (interne).
FILES_DIR = "fichiers"
# Le contenu d'une version d'un contrat de messages : `messages/<version>.yaml` (interne).
MESSAGES_DIR = "messages"

# Extension d'un fichier déposé → extension rangée, par format. Le fichier est gardé
# tel quel : JSON reste JSON (un JSON d'introspection pour GraphQL) ; un schéma Avro
# reste `.avsc`, un protocole `.avpr` (l'extension dit lequel des deux on lit).
_EXTENSIONS: dict[str, dict[str, str]] = {
    FORMAT_OPENAPI: {".yaml": "yaml", ".yml": "yaml", ".json": "json"},
    FORMAT_GRAPHQL: {".graphql": "graphql", ".graphqls": "graphql", ".json": "json"},
    FORMAT_WSDL: {".wsdl": "wsdl", ".xml": "wsdl"},
    FORMAT_AVRO: {".avsc": "avsc", ".avpr": "avpr"},
}
# Nom de version : minuscules, chiffres, points et tirets (« v1 », « 2.1.0 »).
_VERSION_NAME = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$")
# Clé d'une vue (`views.py`) : un slug.
_VIEW_KEY = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
VIEW_SEPARATOR = "@"
# Clé d'un document : minuscules, chiffres et tirets simples.
_DOCUMENT_KEY = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# Extension rangée d'un fichier joint : celle de son nom d'origine, en minuscules, si elle
# est faite de lettres et de chiffres ; « bin » sinon (sans extension, ou inattendue).
_ATTACHMENT_EXT = re.compile(r"^[a-z0-9]{1,16}$")
ATTACHMENT_DEFAULT_EXT = "bin"
# Nom d'origine d'un fichier joint : sans chemin ni caractère de contrôle, borné.
ATTACHMENT_NAME_MAX = 200
# Domaine d'un contrat : un slug (`slugs.slugify`), jamais de point (il préfixe les noms).
_DOMAIN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# Suffixes de nature des fichiers à plat (voir l'en-tête).
MANIFEST_SUFFIX = "contrat.yaml"
VERSION_SUFFIX = "version"
ORIGINAL_SUFFIX = "swagger2"
DOCUMENT_NATURE = "document"
ATTACHMENT_NATURE = "piece-jointe"
SCHEMA_SUFFIX = "schema"
FILES_NATURE = "fichiers"
MESSAGES_NATURE = "messages"
# Un chemin interne de forme inconnue (manifeste retouché à la main) ne désigne aucun
# fichier : ce nom, sans barre oblique, n'existe jamais et ne sort pas de `contrats/`.
_NOWHERE = "!inconnu"


# --- Modèle -------------------------------------------------------------------------------


@dataclass(frozen=True)
class ContractVersion:
    """Une version : déposée (`file`, relatif au répertoire du contrat) ou marquée
    depuis raw (`source` Git et `path` du contrat dans le dépôt).

    Version par URL (ticket 88b24cc4) : une version déposée qui garde l'`url` d'où sa
    copie a été lue et la date de la dernière récupération (`fetched_at`, ISO 8601 UTC).
    La copie est toujours gardée sous `versions/` : la publication ne dépend jamais du
    serveur distant (décision de Gael) ; pas de mise à jour automatique."""

    name: str
    file: str = ""
    source: str = ""
    path: str = ""
    url: str = ""
    fetched_at: str = ""
    # Swagger 2.0 converti (ticket 88b24cc4) : le fichier reçu, gardé tel quel
    # (`versions/swagger2/<version>.<ext>`) ; `file` porte la conversion OpenAPI 3, que
    # tout l'espace lit. Vide pour une version reçue directement en OpenAPI 3.
    original: str = ""
    # Contrat de fichiers (ticket dd1813f8) : le contenu écrit dans Ossie
    # (`fichiers/<version>.yaml`), la note de version écrite à la main et la date de la
    # dernière modification (ISO 8601 UTC), affichée « mise à jour le … ».
    content: str = ""
    note: str = ""
    updated_at: str = ""
    # La vue de la version (ticket 9cfc2116), clé d'une vue du format du contrat
    # (`views.py`) ; vide : le contrat tel que l'application l'expose elle-même.
    view: str = ""

    @property
    def deposited(self) -> bool:
        return bool(self.file)

    @property
    def written(self) -> bool:
        return bool(self.content)

    @property
    def ref(self) -> str:
        """Ce qui désigne la version dans son contrat (voir l'en-tête)."""
        return version_ref(self.name, self.view)

    def _head(self) -> dict[str, Any]:
        # Sans vue, aucune clé `vue` : le manifeste d'un contrat existant ne change pas.
        return {"version": self.name, "vue": self.view} if self.view else {"version": self.name}

    def mapping(self) -> dict[str, Any]:
        if self.content:
            written: dict[str, Any] = {**self._head(), "contenu": self.content}
            if self.note:
                written["note"] = self.note
            if self.updated_at:
                written["mis_a_jour_le"] = self.updated_at
            return written
        if self.file:
            out: dict[str, Any] = {**self._head(), "fichier": self.file}
            if self.original:
                out["original"] = self.original
            if self.url:
                out["url"] = self.url
                if self.fetched_at:
                    out["recupere_le"] = self.fetched_at
            # Contrat d'API diffusé (ticket 4fe25600) : la date du dernier dépôt qui a
            # changé le fichier, affichée « mise à jour le … » sur la page publique et le PDF.
            if self.updated_at:
                out["mis_a_jour_le"] = self.updated_at
            return out
        return {**self._head(), "source": self.source, "chemin": self.path}


@dataclass(frozen=True)
class ContractDocument:
    """Un document : rédigé dans le contrat (`documents/<clé>.md`), marqué depuis raw
    (`source` et `path` du markdown collecté), ou fichier joint (`file` : son nom d'origine,
    le fichier rangé sous `pieces-jointes/<clé>.<ext>`). `version` désigne, facultativement,
    une version du contrat, par sa référence."""

    key: str
    subject: str
    version: str = ""
    source: str = ""
    path: str = ""
    file: str = ""

    @property
    def written(self) -> bool:
        return not self.source and not self.path and not self.file

    @property
    def attached(self) -> bool:
        """Un fichier joint : téléversé, gardé tel quel, ni rédigé ni marqué depuis raw."""
        return bool(self.file) and not self.source and not self.path

    @property
    def origin(self) -> str:
        """« written », « raw » ou « file » (fichier joint), comme l'écran le reçoit."""
        return "written" if self.written else "file" if self.attached else "raw"

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"cle": self.key, "sujet": self.subject}
        if self.version:
            out["version"] = self.version
        if self.file:
            out["fichier"] = self.file
        if self.source or self.path:
            out.update(source=self.source, chemin=self.path)
        return out


@dataclass(frozen=True)
class Contract:
    key: str
    name: str
    format: str
    versions: tuple[ContractVersion, ...] = ()
    documents: tuple[ContractDocument, ...] = ()
    # Tags gouvernés posés sur le contrat (epic 7eb448d6, ticket c4377242), forme
    # normalisée ; contrôlés à l'écriture (`contrats/tags.py`), signalés à la lecture.
    tags: tuple[str, ...] = ()
    # Propriétaire (epic 7eb448d6, ticket 1ec36a9e) : un objet de la cartographie, désigné
    # « type/CLÉ » ; vide : aucun. Contrôlé à l'écriture (`contrats/owner.py`) ; un objet
    # disparu depuis est signalé par la page, jamais retiré d'ici.
    owner: str = ""
    # Schémas complémentaires rattachés à une opération (ticket 937bfcea,
    # `contrats/schema_model.py`).
    schemas: tuple[OperationSchema, ...] = ()
    # Le domaine (Gael, 07/12/2026) : lu dans le nom du manifeste, jamais écrit dedans
    # (`mapping`) ; vide pour un contrat qui n'est pas encore rangé. En dernier : les
    # contrats se construisent aussi par position.
    domain: str = ""
    # Description libre, en Markdown (Gael, 07/12/2026 : « sur les contrats il manque un
    # champ pour la description ») ; vide : aucune, et la clé n'est pas écrite. Après le
    # domaine pour ne pas décaler les constructions par position.
    description: str = ""
    # Les clés des contrats que celui-ci a absorbés (« Associer », ticket 551113b9,
    # `contrats/associate.py`), chaîne comprise. Décision de Gael (18/12/2026) : un lien
    # public, rangé en base par clé, dont le contrat n'est plus publié sert le contrat
    # publié qui déclare le remplacer (`replacing_contract`). Rien n'est modifié en base à
    # l'association : tout reste dans le brouillon et s'annule avec lui.
    replaces: tuple[str, ...] = ()

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"cle": self.key, "nom": self.name, "format": self.format}
        if self.description:
            out["description"] = self.description
        if self.tags:
            out["tags"] = list(self.tags)
        if self.owner:
            out["proprietaire"] = self.owner
        if self.versions:
            out["versions"] = [v.mapping() for v in self.versions]
        if self.documents:
            out["documents"] = [d.mapping() for d in self.documents]
        if self.schemas:
            out["schemas"] = [s.mapping() for s in self.schemas]
        if self.replaces:
            out["remplace"] = list(self.replaces)
        return out

    def schema(self, key: str) -> OperationSchema | None:
        return next((s for s in self.schemas if s.key == key), None)

    def version(self, ref: str) -> ContractVersion | None:
        """La version de cette référence : son nom seul pour une version sans vue."""
        return next((v for v in self.versions if v.ref == ref), None)

    def document(self, key: str) -> ContractDocument | None:
        return next((d for d in self.documents if d.key == key), None)


class ContractError(Exception):
    """Une écriture refusée, ou un manifeste illisible : un code stable et un détail."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


# --- Chemins (toujours déduits du domaine et de la clé, jamais choisis) -----------------


def is_valid_domain(domain: str) -> bool:
    return bool(_DOMAIN.fullmatch(domain))


def domain_slug(label: str) -> str:
    """Le domaine d'un libellé saisi (Gael, 07/12/2026 : libellé libre, slugifié) ; vide
    si le libellé n'a rien d'exploitable — le domaine est obligatoire, l'appelant refuse."""
    return slugify(label.strip(), fallback="")


def contract_prefix(domain: str, key: str) -> str:
    """Le préfixe commun à tous les fichiers d'un contrat : `contrats/<domaine>.<clé>`."""
    return f"{CONTRATS_DIR}/{domain}.{key.lower()}"


def _flat_name(inner: str) -> str:
    """Le nom à plat (après `<domaine>.<clé>.`) d'un chemin interne du manifeste."""
    parts = inner.split("/")
    if parts == [MANIFEST_NAME]:
        return MANIFEST_SUFFIX
    stem, dot, ext = parts[-1].rpartition(".")
    if not dot or not stem or not ext:
        return _NOWHERE
    if len(parts) == 2 and parts[0] == VERSIONS_DIR:
        return f"{stem}.{VERSION_SUFFIX}.{ext}"
    if len(parts) == 3 and parts[:2] == [VERSIONS_DIR, ORIGINALS_DIR]:
        return f"{stem}.{ORIGINAL_SUFFIX}.{ext}"
    if len(parts) == 2 and parts[0] == DOCUMENTS_DIR and f".{ext}" == DOCUMENT_SUFFIX:
        return f"{stem}.{DOCUMENT_NATURE}.{ext}"
    if len(parts) == 2 and parts[0] == ATTACHMENTS_DIR:
        return f"{stem}.{ATTACHMENT_NATURE}.{ext}"
    if len(parts) == 3 and parts[0] == SCHEMAS_DIR:
        return f"{parts[1]}.{stem}.{SCHEMA_SUFFIX}.{ext}"
    if len(parts) == 2 and parts[0] == FILES_DIR and ext == "yaml":
        return f"{stem}.{FILES_NATURE}.{ext}"
    if len(parts) == 2 and parts[0] == MESSAGES_DIR and ext == "yaml":
        return f"{stem}.{MESSAGES_NATURE}.{ext}"
    return _NOWHERE


def contract_file(domain: str, key: str, inner: str) -> str:
    """Le fichier à plat (relatif à la racine) d'un chemin interne du manifeste
    (`contrat.yaml`, `versions/…`, `versions/swagger2/…`, `documents/…`, `schemas/…`,
    `fichiers/…`)."""
    return f"{contract_prefix(domain, key)}.{_flat_name(inner)}"


def contract_path(contract: Contract, inner: str) -> str:
    return contract_file(contract.domain, contract.key, inner)


def manifest_path(domain: str, key: str) -> str:
    return contract_file(domain, key, MANIFEST_NAME)


def document_path(domain: str, key: str, document_key: str) -> str:
    return contract_file(domain, key, f"{DOCUMENTS_DIR}/{document_key}{DOCUMENT_SUFFIX}")


def attachment_extension(file_name: str) -> str:
    """L'extension rangée d'un fichier joint, tirée de son nom d'origine."""
    _stem, dot, ext = file_name.rpartition(".")
    ext = ext.lower()
    return ext if dot and _stem and _ATTACHMENT_EXT.fullmatch(ext) else ATTACHMENT_DEFAULT_EXT


def attachment_path(domain: str, key: str, document_key: str, file_name: str) -> str:
    """`contrats/<domaine>.<clé>.<document>.piece-jointe.<ext>` : le fichier d'un document
    joint, déduit de sa clé et de l'extension de son nom d'origine."""
    inner = f"{ATTACHMENTS_DIR}/{document_key}.{attachment_extension(file_name)}"
    return contract_file(domain, key, inner)


def attachment_name(file_name: str | None) -> str:
    """Le nom d'origine d'un fichier téléversé, gardé dans le manifeste : sans chemin (le
    navigateur peut en envoyer un, à barres obliques ou inverses), sans caractère de
    contrôle, borné ; vide s'il n'en reste rien. Stable (ticket D20c) : appliquée à son
    propre résultat, elle le rend tel quel, ce que `_check_attachment` exige. Le nom est
    donc coupé avant d'être nettoyé : une coupe juste après une espace ne laisse pas
    d'espace finale."""
    name = (file_name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip()[:ATTACHMENT_NAME_MAX].strip()
    return "" if name in (".", "..") else name


def split_contract_file(rel: str) -> tuple[str, str] | None:
    """Le domaine et la clé (en minuscules) d'un fichier de contrat à plat, ou None pour
    un chemin qui n'en est pas un."""
    parts = rel.split("/")
    if len(parts) != 2 or parts[0] != CONTRATS_DIR:
        return None
    pieces = parts[1].split(".")
    if len(pieces) < 3 or not is_valid_domain(pieces[0]) or not _DOMAIN.fullmatch(pieces[1]):
        return None
    return pieces[0], pieces[1]


def is_manifest_file(rel: str) -> bool:
    found = split_contract_file(rel)
    return found is not None and rel == manifest_path(*found)


def _is_own_file(entry: Path) -> bool:
    """Un fichier de `contrats/` qui n'est pas un lien symbolique. Règle de sécurité
    (ticket 15e80eea) : un lien poussé sur la forge désigne un fichier du serveur ; il
    n'est ni listé ni lu (`tree_guard`). Le dossier lui-même est contrôlé par l'appelant
    (`is_plain_dir`), une fois, plutôt qu'à chaque fichier."""
    return entry.is_file() and not entry.is_symlink()


def _own_file(root: Path, rel: str) -> Path | None:
    """Le fichier ordinaire de ce chemin, None s'il manque ou passe par un lien."""
    target = root / rel
    return target if is_plain_file(root, target) else None


def find_manifest(root: Path, key: str) -> str | None:
    """Le manifeste du contrat de cette clé, quel que soit son domaine, ou None."""
    if not is_valid_key(key):
        return None
    base = root / CONTRATS_DIR
    if not is_plain_dir(root, base):
        return None
    for found in sorted(base.glob(f"*.{key.lower()}.{MANIFEST_SUFFIX}")):
        rel = f"{CONTRATS_DIR}/{found.name}"
        if _is_own_file(found) and is_manifest_file(rel):
            return rel
    return None


def contract_files(root: Path, domain: str, key: str) -> list[str]:
    """Tous les fichiers d'un contrat (préfixe `<domaine>.<clé>.`), triés."""
    base = root / CONTRATS_DIR
    if not is_plain_dir(root, base):
        return []
    prefix = f"{domain}.{key.lower()}."
    return sorted(
        f"{CONTRATS_DIR}/{f.name}"
        for f in base.iterdir()
        if _is_own_file(f) and f.name.startswith(prefix)
    )


def version_file(name: str, extension: str) -> str:
    """Le chemin interne d'une version déposée (traduit par `contract_file`)."""
    return f"{VERSIONS_DIR}/{name}.{extension}"


def files_content_file(name: str) -> str:
    """Le chemin interne du contenu d'une version d'un contrat de fichiers."""
    return f"{FILES_DIR}/{name}.yaml"


def messages_content_file(name: str) -> str:
    """Le chemin interne du contenu d'une version d'un contrat de messages."""
    return f"{MESSAGES_DIR}/{name}.yaml"


def written_content_file(fmt: str, name: str) -> str:
    """Le chemin interne du contenu écrit d'une version, selon le format écrit du contrat
    (vide pour un format qui ne s'écrit pas dans Ossie)."""
    if fmt == FORMAT_FILES:
        return files_content_file(name)
    if fmt == FORMAT_MESSAGES:
        return messages_content_file(name)
    return ""


def is_frozen(contract: Contract, ref: str) -> bool:
    """Une version figée : d'un contrat écrit dans Ossie (fichiers, messages), et pas la
    dernière du manifeste (Gael : « on ne fige que les anciennes versions »)."""
    return (
        contract.format in WRITTEN_FORMATS
        and bool(contract.versions)
        and contract.versions[-1].ref != ref
    )


def is_valid_version_name(name: str) -> bool:
    return bool(_VERSION_NAME.fullmatch(name))


def is_valid_view_key(key: str) -> bool:
    return bool(_VIEW_KEY.fullmatch(key))


def version_ref(name: str, view: str = "") -> str:
    return f"{name}{VIEW_SEPARATOR}{view}" if view else name


def version_label(version: ContractVersion) -> str:
    """La version dans un message : son nom, et sa vue entre parenthèses."""
    return f"{version.name} ({version.view})" if version.view else version.name


def split_version_ref(ref: str) -> tuple[str, str]:
    """Le nom et la vue d'une référence de version (vue vide : aucune)."""
    name, _, view = ref.partition(VIEW_SEPARATOR)
    return name, view


def is_valid_version_ref(ref: str) -> bool:
    name, sep, view = ref.partition(VIEW_SEPARATOR)
    return is_valid_version_name(name) and (not sep or is_valid_view_key(view))


def is_valid_document_key(key: str) -> bool:
    return bool(_DOCUMENT_KEY.fullmatch(key))


def deposit_extension(fmt: str, filename: str) -> str | None:
    """L'extension rangée d'un fichier déposé dans un contrat de ce format, ou None
    si l'extension n'est pas celle du format."""
    return _EXTENSIONS.get(fmt, {}).get(PurePosixPath(filename.lower()).suffix)


def _expected_files(fmt: str, name: str) -> set[str]:
    return {version_file(name, ext) for ext in _EXTENSIONS.get(fmt, {}).values()}


def original_file(name: str, extension: str) -> str:
    """Le chemin interne du Swagger 2.0 reçu d'une version convertie."""
    return f"{VERSIONS_DIR}/{ORIGINALS_DIR}/{name}.{extension}"


def _expected_originals(fmt: str, name: str) -> set[str]:
    if fmt != FORMAT_OPENAPI:
        return set()
    return {original_file(name, ext) for ext in _EXTENSIONS[FORMAT_OPENAPI].values()}


# --- Lecture d'un manifeste ----------------------------------------------------------------


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def parse_contract(text: str) -> Contract:
    """Le contrat d'un `contrat.yaml`, lu sans le contrôler (`check_contract`). Lève
    ContractError « contract_unreadable » pour un YAML illisible ou qui n'est pas un
    objet."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ContractError("contract_unreadable", str(exc)) from None
    if not isinstance(data, dict):
        raise ContractError("contract_unreadable", "objet attendu")
    raw_versions, raw_documents = data.get("versions"), data.get("documents")
    raw_tags = data.get("tags")
    raw_replaces = data.get("remplace")
    versions: list[Any] = raw_versions if isinstance(raw_versions, list) else []
    documents: list[Any] = raw_documents if isinstance(raw_documents, list) else []
    return Contract(
        key=_text(data.get("cle")),
        name=_text(data.get("nom")),
        format=_text(data.get("format")),
        # Une clé `tags` absente ou mal formée : aucun tag (un contrat d'avant reste lisible).
        tags=tuple(_text(t) for t in raw_tags if isinstance(t, str))
        if isinstance(raw_tags, list)
        else (),
        # Propriétaire (ticket 1ec36a9e) : absent ou mal formé, aucun (contrat lisible).
        owner=data["proprietaire"] if isinstance(data.get("proprietaire"), str) else "",
        # Description (07/12/2026) : absente ou mal formée, aucune (contrat d'avant lisible).
        # Gardée telle quelle hors des blancs de bord : c'est du Markdown.
        description=data["description"].strip() if isinstance(data.get("description"), str) else "",
        versions=tuple(
            ContractVersion(
                name=_text(row.get("version")),
                file=_text(row.get("fichier")),
                source=_text(row.get("source")),
                path=_text(row.get("chemin")),
                url=_text(row.get("url")),
                fetched_at=_text(row.get("recupere_le")),
                original=_text(row.get("original")),
                content=_text(row.get("contenu")),
                note=_text(row.get("note")),
                updated_at=_text(row.get("mis_a_jour_le")),
                view=_text(row.get("vue")),
            )
            for row in versions
            if isinstance(row, dict)
        ),
        documents=tuple(
            ContractDocument(
                key=_text(row.get("cle")),
                subject=_text(row.get("sujet")),
                version=_text(row.get("version")),
                source=_text(row.get("source")),
                path=_text(row.get("chemin")),
                file=_text(row.get("fichier")),
            )
            for row in documents
            if isinstance(row, dict)
        ),
        schemas=parse_schemas(data.get("schemas")),
        # Absente ou mal formée : aucune (un contrat d'avant se réécrit à l'identique).
        replaces=tuple(k for k in raw_replaces if isinstance(k, str))
        if isinstance(raw_replaces, list)
        else (),
    )


def dump_contract(contract: Contract) -> str:
    """Le `contrat.yaml` d'un contrat : même contrat, mêmes octets."""
    return dump_model(contract.mapping())


# --- Ce que raw porte (cible d'une version ou d'un document marqué) ----------------------


def source_exists(root: Path, source: str) -> bool:
    """La source est dans la vue : son manifeste, travail humain, reste dans le dépôt."""
    return is_valid_source_slug(source) and is_plain_file(root, root / source_manifest_path(source))


def source_known(root: Path, raw: RawContracts | None, source: str) -> bool:
    """La source est dans la vue, ou en attente de publication pour elle (déclarée dans
    le brouillon d'une autre personne, ticket 15183a72) : son raw se lit, sans alerte
    « source disparue ». Raw inconnu ici (`raw` None) : la vue seule."""
    return source_exists(root, source) or (raw is not None and source in raw.pending)


def raw_contract_path(
    root: Path, raw: RawContracts | None, fmt: str, source: str, path: str
) -> str | None:
    """Le chemin (`sources/<source>/raw/contracts/…`) de la copie intégrale que la
    collecte tient en base pour le contrat `path` de la source, ou None si la source
    n'est plus dans la vue, si le contrat n'est pas dans raw, ou si raw n'est pas connu
    ici (`raw` None). Rien n'est copié dans `contrats/` : l'espace lit raw, et suit donc
    chaque collecte."""
    if raw is None or not source_known(root, raw, source):
        return None
    copy = raw.copy(fmt, source, path)
    return raw_path(source, copy) if copy is not None else None


def raw_contract_format(root: Path, raw: RawContracts, source: str, path: str) -> str | None:
    """Le format du contrat `path` collecté dans la source (celui de l'index de copies
    qui le porte), ou None s'il n'y est pas."""
    if not source_known(root, raw, source):
        return None
    return raw.contract_format(source, path)


def raw_contract_declared_version(
    root: Path, raw: RawContracts, fmt: str, source: str, path: str
) -> str:
    """La version déclarée d'un contrat collecté (`info.version` d'OpenAPI, retenue par
    l'index des copies), vide sinon."""
    if not source_known(root, raw, source):
        return ""
    return raw.declared_version(fmt, source, path)


def source_manifest_path(source: str) -> str:
    return f"{SOURCES_DIR}/{source}/{MANIFEST_FILENAME}"


def raw_document_rel(source: str, path: str) -> str | None:
    """Où la collecte tient la copie d'un markdown (`raw/docs/<chemin>`), sans vérifier
    qu'elle existe ; None pour une source ou un chemin invalides."""
    if not is_valid_source_slug(source) or not path or ".." in PurePosixPath(path).parts:
        return None
    return raw_path(source, f"{DOCS_DIR}/{path}")


def raw_document_path(root: Path, raw: RawContracts | None, source: str, path: str) -> str | None:
    """Le chemin de la copie d'un markdown collecté (`raw/docs/<chemin>`), si elle est en
    base et la source dans la vue ; None sinon (ou si raw n'est pas connu ici)."""
    rel = raw_document_rel(source, path)
    if rel is None or raw is None or not source_known(root, raw, source):
        return None
    return rel if raw.has(source, f"{DOCS_DIR}/{path}") else None


def version_content_path(
    root: Path, raw: RawContracts | None, contract: Contract, version: ContractVersion
) -> str | None:
    """Le fichier qui porte le contenu d'une version : le fichier déposé, ou la copie
    tenue dans raw, ou le contenu écrit d'une version d'un contrat de fichiers ; None s'il
    manque."""
    if version.written:
        rel = contract_path(contract, version.content)
        return rel if (root / rel).is_file() else None
    if version.deposited:
        rel = contract_path(contract, version.file)
        # Fichier ordinaire seulement (ticket 15e80eea) : les lecteurs de ce chemin
        # (téléchargement, opérations, comparaison à l'URL) lisent ce qu'il désigne.
        return rel if is_plain_file(root, root / rel) else None
    return raw_contract_path(root, raw, contract.format, version.source, version.path)


def original_path(contract: Contract, version: ContractVersion) -> str | None:
    """Le Swagger 2.0 reçu d'une version convertie (relatif à la racine), None sinon."""
    if not version.original:
        return None
    return contract_path(contract, version.original)


def document_content_path(
    root: Path, raw: RawContracts | None, contract: Contract, document: ContractDocument
) -> str | None:
    if document.written:
        rel = document_path(contract.domain, contract.key, document.key)
        return rel if is_plain_file(root, root / rel) else None
    if document.attached:
        if not is_valid_document_key(document.key):
            return None
        rel = attachment_path(contract.domain, contract.key, document.key, document.file)
        return rel if is_plain_file(root, root / rel) else None
    return raw_document_path(root, raw, document.source, document.path)


def read_content(root: Path, raw: RawContracts | None, rel: str) -> bytes | None:
    """Le contenu désigné par un chemin de `version_content_path` ou
    `document_content_path` : en base pour une copie raw (si son contenu est chargé,
    `db_with_contents`), dans la vue sinon."""
    found = split_raw_path(rel)
    if found is not None:
        return raw.content(*found) if raw is not None else None
    # Règle de sécurité (ticket 15e80eea) : ce contenu part tel quel dans la réponse
    # (aperçu, téléchargement). Un chemin qui passe par un lien symbolique du dépôt, ou
    # qui sort de la vue (clé de manifeste écrite à la main avec des « / »), n'est pas lu.
    target = root / rel
    return read_plain_bytes(root, target) if is_plain_file(root, target) else None


# --- Format d'un fichier -------------------------------------------------------------------


def detect_format(filename: str, raw: bytes) -> str | None:
    """Le format d'un fichier de contrat d'après son contenu (`openapi` pour OpenAPI
    3.x seulement), ou None s'il n'en est pas un."""
    lower = filename.lower()
    if lower.endswith((".yaml", ".yml", ".json")) and (
        openapi.sniff_contract(filename, raw) == openapi.CONTRACT_OPENAPI
    ):
        return FORMAT_OPENAPI
    if graphql.sniff_contract(filename, raw) is not None:
        return FORMAT_GRAPHQL
    # WSDL 1.1 ou 2.0 (ticket 9ea15661) : le même format, le même lecteur.
    if wsdl.sniff_contract(filename, raw) in (wsdl.CONTRACT_WSDL, wsdl.CONTRACT_WSDL20):
        return FORMAT_WSDL
    if avro.sniff_contract(filename, raw) is not None:
        return FORMAT_AVRO
    return None


def received_format(filename: str, raw: bytes) -> str | None:
    """Le format d'un fichier **reçu** (déposé ou lu à une URL) : comme `detect_format`,
    mais un Swagger 2.0 compte pour `openapi`, puisqu'il est converti à l'entrée
    (`converted_deposit`). `detect_format` reste strict : ce qui est rangé comme fichier
    d'une version est toujours de l'OpenAPI 3.x."""
    found = detect_format(filename, raw)
    if found is None and filename.lower().endswith((".yaml", ".yml", ".json")):
        if openapi.sniff_contract(filename, raw) == openapi.CONTRACT_SWAGGER:
            return FORMAT_OPENAPI
    return found


@dataclass(frozen=True)
class Received:
    """Un fichier reçu prêt à ranger : `content` est le fichier de la version (OpenAPI 3
    pour un contrat OpenAPI) ; `original` le Swagger 2.0 reçu quand il a été converti."""

    filename: str
    content: bytes
    original: bytes | None = None
    # Nom du fichier reçu (l'extension de `original` : un Swagger 2.0 JSON reste .json).
    received_name: str = ""


def converted_deposit(fmt: str, filename: str, raw: bytes) -> Received:
    """Le fichier reçu, prêt à ranger, pour un contrat OpenAPI :

    - un Swagger 2.0 est converti en OpenAPI 3 (Gael, 05/12/2026 : « il faut être capable
      de le lire puis de le convertir ») ; le fichier reçu est gardé (`original`) ;
    - un fichier JSON est rangé en YAML (Gael, 08/12/2026 : « quand je télécharge un
      contrat en JSON, il faut le convertir automatiquement en YAML ») : même document,
      plus lisible et comparable ligne à ligne dans Git. Le JSON reçu n'est pas gardé :
      la conversion est sans perte.

    Tel quel sinon. Lève ContractError « contract_version_malformed » (détail : la cause)
    pour un Swagger 2.0 qu'on ne sait pas convertir. Un seul chemin pour le dépôt, l'URL
    et les primitives MCP, qui passent tous par `deposit_version`."""
    if fmt != FORMAT_OPENAPI or received_format(filename, raw) != FORMAT_OPENAPI:
        return Received(filename, raw)
    content, original = raw, None
    if detect_format(filename, raw) is None:
        try:
            content = swagger2.convert_file(filename, raw)
        except openapi.OpenApiError as exc:
            detail = f"{exc.code} {exc.detail}".strip()
            raise ContractError("contract_version_malformed", detail) from None
        original = raw
    if filename.lower().endswith(".json"):
        as_yaml = _json_as_yaml(content)
        if as_yaml is not None:
            return Received(
                str(PurePosixPath(filename).with_suffix(".yaml")), as_yaml, original, filename
            )
    return Received(filename, content, original, filename)


def json_text_as_yaml(text: str) -> str | None:
    """Un texte JSON en YAML, par la même conversion que le dépôt ; None s'il ne se lit pas."""
    converted = _json_as_yaml(text.encode("utf-8"))
    return converted.decode("utf-8") if converted is not None else None


def _json_as_yaml(content: bytes) -> bytes | None:
    """Le même document en YAML (ordre des clés gardé) ; None s'il ne se lit pas : le
    contrôle du dépôt nommera alors le défaut sur le fichier reçu."""
    try:
        doc = json.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return None
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120).encode("utf-8")


def default_filename(content: str) -> str:
    """Un nom de fichier pour un contenu déposé sans nom (par un agent), d'après le
    contenu : JSON ou YAML OpenAPI, JSON d'introspection, WSDL, protocole ou schéma
    Avro, sinon un SDL GraphQL. Le format reconnu est ensuite comparé à celui du
    contrat (`check_deposit`)."""
    raw = content.encode("utf-8")
    for name in ("contrat.json", "contrat.yaml", "contrat.wsdl", "contrat.avpr", "contrat.avsc"):
        if received_format(name, raw) is not None:
            return name
    return "contrat.graphql"


def check_deposit(fmt: str, filename: str, raw: bytes) -> str:
    """L'extension rangée d'un fichier déposé dans un contrat de format `fmt`. Lève
    ContractError : « contract_version_format_mismatch » (un autre format que celui du
    contrat — le détail dit lequel, vide s'il n'est pas un contrat reconnu) ou
    « contract_version_malformed » (du bon format, mais mal formé) ;
    « contract_version_not_depositable » pour un contrat de fichiers, qui s'écrit dans
    Ossie."""
    if fmt in WRITTEN_FORMATS:
        raise ContractError("contract_version_not_depositable", filename)
    extension = deposit_extension(fmt, filename)
    found = detect_format(filename, raw)
    if extension is None or found != fmt:
        raise ContractError("contract_version_format_mismatch", found or "")
    inspected = {
        FORMAT_OPENAPI: openapi.inspect_contract,
        FORMAT_GRAPHQL: graphql.inspect_contract,
        FORMAT_WSDL: wsdl.inspect_contract,
        FORMAT_AVRO: avro.inspect_contract,
    }[fmt](filename, raw)
    if inspected is None or inspected.status != "supported":
        detail = inspected.error if inspected is not None else ""
        raise ContractError("contract_version_malformed", detail)
    return extension


def _next_free(contract: Contract) -> str:
    taken = {v.name for v in contract.versions}
    rank = 1
    while f"v{rank}" in taken:
        rank += 1
    return f"v{rank}"


def suggest_exposed_name(
    root: Path, raw: RawContracts, contract: Contract, source: str, path: str, view: str = ""
) -> str:
    """Le nom proposé pour exposer un contrat collecté : sa version déclarée (OpenAPI,
    lue dans l'index des copies en base), nettoyée comme au dépôt (`0.1` reste `0.1`) ;
    déjà prise dans le contrat, ou rien de déclaré : la version suivante de la dernière.

    Gael, 04/12/2026 : « il faut aussi remplir la version automatiquement » — la majeure
    seule (`0.1` → `v0`) proposée jusque-là ne disait pas la version du contrat ; même
    règle que le dépôt d'un fichier (ticket ac698745).

    « Prise » s'entend avec la vue choisie (ticket 9cfc2116) : « 1.0 » reste proposé pour
    la vue `passerelle` quand « 1.0 » existe sans vue."""
    declared = raw_contract_declared_version(root, raw, contract.format, source, path)
    name = clean_version_name(declared) if contract.format == FORMAT_OPENAPI else ""
    if name and contract.version(version_ref(name, view)) is None:
        return name
    return next_version_name(contract)


# D'où vient le nom proposé au dépôt (ticket ac698745) : lu dans le fichier, ou version
# suivante de la dernière du contrat.
FROM_FILE = "file"
FROM_NEXT = "next"
_VERSION_V = re.compile(r"^v(\d+)$")
_VERSION_DOTTED = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?$")


def clean_version_name(declared: str) -> str:
    """Une version déclarée ramenée à la règle des noms de version (minuscules, chiffres,
    points et tirets) : `2.3.0` reste `2.3.0`, `2.0 Beta` devient `2.0-beta` ; vide si
    rien n'en reste de valable."""
    text = re.sub(r"[^a-z0-9.-]+", "-", declared.strip().lower())
    text = re.sub(r"[.-]{2,}", lambda m: m.group(0)[0], text).strip(".-")
    return text if is_valid_version_name(text) else ""


def _sort_key(name: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", name)) or (-1,)


def next_version_name(contract: Contract) -> str:
    """La version qui suit la dernière du contrat (la plus haute) : `v2` → `v3`,
    `1.4.0` → `1.5.0`, aucune → `v1` ; un nom sans forme connue → `v<n>` libre."""
    taken = {v.name for v in contract.versions}
    if not taken:
        return "v1"
    last = max(taken, key=_sort_key)
    found_v = _VERSION_V.fullmatch(last)
    dotted = _VERSION_DOTTED.fullmatch(last)
    candidate = ""
    if found_v:
        candidate = f"v{int(found_v.group(1)) + 1}"
    elif dotted:
        major, minor, patch = dotted.groups()
        candidate = f"{major}.{int(minor) + 1}" + (".0" if patch is not None else "")
    return candidate if candidate and candidate not in taken else _next_free(contract)


def propose_version(contract: Contract, raw: bytes) -> tuple[str, str]:
    """Le nom proposé pour un fichier déposé et son origine (ticket ac698745, Gael : « que
    la version se préremplisse automatiquement ») : la version lue dans le fichier quand le
    format en porte une (OpenAPI 3.x et Swagger 2.0 : `info.version`, nettoyée selon la
    règle des noms) — si elle existe déjà, c'est un remplacement à confirmer ; sinon la
    version suivante de la dernière du contrat. Remplace la majeure préfixée de `v` qui
    était proposée avant (`4.0.0` → `v4`) ; l'exposition depuis raw suit la même règle
    depuis le 04/12/2026."""
    if contract.format == FORMAT_OPENAPI:
        try:
            declared = openapi.analyze(raw).declared_version
        except openapi.OpenApiError:
            declared = ""
        name = clean_version_name(declared)
        if name:
            return name, FROM_FILE
    return next_version_name(contract), FROM_NEXT


def suggest_version_name(contract: Contract, raw: bytes) -> str:
    return propose_version(contract, raw)[0]


# --- Contrôles -----------------------------------------------------------------------------


def _version_problems(
    root: Path,
    raw: RawContracts | None,
    contract: Contract,
    path: str,
    rank: int,
    version: ContractVersion,
) -> list[Problem]:
    def problem(code: str, detail: str = version.name, where: str = "") -> Problem:
        return Problem(path, code, detail, index=rank, field=where or f"versions[{rank}]")

    if not is_valid_version_name(version.name):
        return [problem("contract_version_name_invalid")]
    if contract.format in WRITTEN_FORMATS:
        return _written_version_problems(root, contract, path, rank, version)
    if version.written:
        return [problem("contract_version_origin_invalid")]
    has_raw = bool(version.source or version.path)
    if version.deposited == has_raw or (has_raw and not (version.source and version.path)):
        return [problem("contract_version_origin_invalid")]
    # Une URL ne se pose que sur une version déposée : sa copie est toujours gardée.
    if version.url and not version.deposited:
        return [problem("contract_version_origin_invalid")]
    if version.url and not is_http_url(version.url):
        return [problem("contract_version_url_invalid", masked_url(version.url)[:200])]
    if version.original and not version.deposited:
        return [problem("contract_version_origin_invalid")]
    if version.original and (
        version.original not in _expected_originals(contract.format, version.ref)
        or not is_plain_file(root, root / contract_path(contract, version.original))
    ):
        return [problem("contract_version_file_invalid", version.original)]
    if version.deposited:
        if version.file not in _expected_files(contract.format, version.ref):
            return [problem("contract_version_file_invalid", version.file)]
        target = root / contract_path(contract, version.file)
        # Un lien n'est pas le fichier de la version : manquant, et jamais ouvert pour en
        # détecter le format (ticket 15e80eea).
        if not is_plain_file(root, target):
            return [problem("contract_version_file_missing")]
        if detect_format(version.file, target.read_bytes()) != contract.format:
            return [problem("contract_version_format_mismatch")]
        return []
    # Marquée depuis raw : signalée si sa cible a disparu, jamais supprimée. La source
    # se lit dans la vue (son manifeste), l'objet en base — pas vérifié si raw n'est pas
    # connu ici.
    if not source_known(root, raw, version.source):
        return [problem("contract_version_source_missing", version.source)]
    copy = raw_contract_path(root, raw, contract.format, version.source, version.path)
    if raw is not None and copy is None:
        return [problem("contract_version_raw_missing", version.path)]
    return []


def _written_version_problems(
    root: Path, contract: Contract, path: str, rank: int, version: ContractVersion
) -> list[Problem]:
    """Une version d'un contrat écrit dans Ossie (fichiers, messages) : son contenu écrit,
    puis ce qu'il porte."""

    def problem(code: str, detail: str = version.name) -> Problem:
        return Problem(path, code, detail, index=rank, field=f"versions[{rank}]")

    if (
        not version.written
        or version.deposited
        or version.source
        or version.path
        or version.url
        or version.original
    ):
        return [problem("contract_version_origin_invalid")]
    if version.content != written_content_file(contract.format, version.ref):
        return [problem("contract_version_content_invalid", version.content)]
    target = root / contract_path(contract, version.content)
    if not target.is_file():
        return [problem("contract_version_content_missing")]
    if contract.format == FORMAT_MESSAGES:
        try:
            messages = parse_messages(target.read_text(encoding="utf-8"))
        except (MessagesUnreadable, UnicodeDecodeError) as exc:
            return [problem("contract_version_content_unreadable", f"{version.name} · {exc}")]
        return messages_problems(messages, path, rank, version.name)
    try:
        spec = parse_files(target.read_text(encoding="utf-8"))
    except (FilesUnreadable, UnicodeDecodeError) as exc:
        return [problem("contract_version_content_unreadable", f"{version.name} · {exc}")]
    return spec_problems(spec, path, rank, version.name)


def _document_problems(
    root: Path,
    raw: RawContracts | None,
    contract: Contract,
    path: str,
    rank: int,
    document: ContractDocument,
) -> list[Problem]:
    def problem(code: str, detail: str = document.key) -> Problem:
        return Problem(path, code, detail, index=rank, field=f"documents[{rank}]")

    if not is_valid_document_key(document.key):
        return [problem("contract_document_key_invalid")]
    out: list[Problem] = []
    if not document.subject.strip():
        out.append(problem("contract_document_subject_missing"))
    if document.version and contract.version(document.version) is None:
        out.append(problem("contract_document_version_unknown", document.version))
    if document.file and (document.source or document.path):
        out.append(problem("contract_document_origin_invalid"))
    elif document.attached:
        if attachment_name(document.file) != document.file:
            out.append(problem("contract_document_file_name_invalid", document.file))
        else:
            joined = attachment_path(contract.domain, contract.key, document.key, document.file)
            if not is_plain_file(root, root / joined):
                out.append(problem("contract_document_file_missing"))
    elif not document.written and not (document.source and document.path):
        out.append(problem("contract_document_origin_invalid"))
    elif document.written:
        written = root / document_path(contract.domain, contract.key, document.key)
        if not is_plain_file(root, written):
            out.append(problem("contract_document_file_missing"))
    elif raw is not None and raw_document_path(root, raw, document.source, document.path) is None:
        out.append(problem("contract_document_raw_missing", document.path))
    return out


def check_contract(
    root: Path, contract: Contract, path: str = "", raw: RawContracts | None = None
) -> list[Problem]:
    """Les problèmes d'un contrat (clé, nom, format, versions, documents), chacun avec
    la clé en cause ; ceux qui dépendent des autres contrats (clé en double) sont vus
    par `read_contracts`. Sans `raw`, les cibles marquées depuis raw ne sont pas
    vérifiées (inconnues ici) : seule l'existence de leur source l'est."""
    path = path or manifest_path(contract.domain, contract.key)
    problems: list[Problem] = []
    if not is_valid_key(contract.key):
        problems.append(Problem(path, "contract_key_invalid", contract.key))
    if not is_valid_domain(contract.domain):
        problems.append(Problem(path, "contract_domain_invalid", contract.domain or contract.key))
    if not contract.name.strip():
        problems.append(Problem(path, "contract_name_missing", contract.key))
    if contract.format not in FORMATS:
        problems.append(Problem(path, "contract_format_unknown", contract.format))
        return problems
    # Import tardif : le module des vues lit celui-ci.
    from ossie_studio.contrats.views import find_view, read_views

    views = read_views(root) if any(v.view for v in contract.versions) else ()
    # Unique par référence (Gael, ticket 9cfc2116) : le couple (nom, vue).
    seen: set[str] = set()
    for rank, version in enumerate(contract.versions):
        if version.ref in seen:
            problems.append(
                Problem(path, "contract_version_duplicate", version_label(version), rank,
                        f"versions[{rank}]")
            )  # fmt: skip
            continue
        seen.add(version.ref)
        if version.view and find_view(views, contract.format, version.view) is None:
            problems.append(
                Problem(path, "contract_version_view_unknown",
                        f"{version.name} · {version.view}", rank, f"versions[{rank}]")
            )  # fmt: skip
        problems.extend(_version_problems(root, raw, contract, path, rank, version))
    keys: set[str] = set()
    for rank, document in enumerate(contract.documents):
        if document.key in keys:
            problems.append(
                Problem(
                    path, "contract_document_duplicate", document.key, rank, f"documents[{rank}]"
                )
            )
            continue
        keys.add(document.key)
        problems.extend(_document_problems(root, raw, contract, path, rank, document))
    if contract.schemas:
        problems.extend(
            schema_problems(
                lambda inner: _own_file(root, contract_path(contract, inner)),
                path,
                contract.schemas,
                verifiable_operations(root, raw, contract),
            )
        )
    return problems


def verifiable_operations(
    root: Path, raw: RawContracts | None, contract: Contract
) -> set[str] | None:
    """Les opérations du contrat, toutes versions confondues ; None si une version n'est
    pas lisible ici (marquée depuis raw, raw inconnu) : l'opération d'un schéma n'est
    alors pas déclarée absente à tort."""
    # Import tardif : `operations` lit ce module.
    from ossie_studio.contrats.operations import version_operations

    # Sans version (contrat non téléchargeable, Gael 08/12/2026), rien à vérifier :
    # l'opération d'un schéma est saisie telle que la documentation la nomme.
    if not contract.versions:
        return None
    out: set[str] = set()
    for version in contract.versions:
        found = version_operations(root, raw, contract, version)
        if found is None:
            return None
        out |= found
    return out


def is_http_url(url: str) -> bool:
    """L'URL qu'une version peut garder : la règle de la lecture par URL (`check_url`),
    sans juger l'adresse. Avant, schéma et hôte seulement : un identifiant passait (puis
    écrit dans Git, ticket 3ca21178) et un crochet mal fermé levait (500, ticket
    d0290bb2)."""
    return is_acceptable_url(url)


@dataclass
class ContractsRead:
    """L'espace Contrats lu : les contrats (par clé), leur manifeste et les problèmes."""

    contracts: list[Contract] = field(default_factory=list)
    paths: dict[str, str] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)

    def get(self, key: str) -> Contract | None:
        return next((c for c in self.contracts if c.key == key), None)


def contract_manifests(root: Path) -> list[str]:
    """Les manifestes `<domaine>.<clé>.contrat.yaml` de l'espace (chemins relatifs), triés."""
    base = root / CONTRATS_DIR
    if not is_plain_dir(root, base):
        return []
    return sorted(
        rel
        for f in base.iterdir()
        if _is_own_file(f) and is_manifest_file(rel := f"{CONTRATS_DIR}/{f.name}")
    )


def read_manifest(root: Path, path: str) -> Contract:
    """Le contrat d'un manifeste, avec le domaine lu dans son nom. Lève comme
    `parse_contract` (et OSError, UnicodeDecodeError ; un manifeste atteint à travers un
    lien symbolique n'est pas lu : `LinkedPathError`, une OSError, ticket 15e80eea)."""
    contract = parse_contract(read_plain_text(root, root / path))
    found = split_contract_file(path)
    return replace(contract, domain=found[0] if found else "")


def read_contracts(root: Path, raw: RawContracts | None = None) -> ContractsRead:
    """Lit l'espace Contrats et le contrôle ; un manifeste illisible est signalé, les
    autres contrats restent lus. Sans `raw`, les cibles marquées depuis raw ne sont pas
    vérifiées (`check_contract`)."""
    out = ContractsRead()
    by_key: dict[str, str] = {}
    for path in contract_manifests(root):
        try:
            contract = read_manifest(root, path)
        except (OSError, UnicodeDecodeError) as exc:
            out.problems.append(Problem(path, "contract_unreadable", str(exc)))
            continue
        except ContractError as exc:
            out.problems.append(Problem(path, exc.code, exc.detail))
            continue
        out.problems.extend(check_contract(root, contract, path, raw))
        if contract.key in by_key:
            out.problems.append(Problem(path, "contract_key_duplicate", contract.key))
            continue
        if is_valid_key(contract.key) and path != manifest_path(contract.domain, contract.key):
            out.problems.append(Problem(path, "contract_file_mismatch", contract.key))
        by_key[contract.key] = path
        out.contracts.append(contract)
        out.paths[contract.key] = path
    out.contracts.sort(key=lambda c: c.key)
    return out


def load_contracts(root: Path) -> dict[str, Contract]:
    """Les contrats lisibles de l'espace, par clé, sans les contrôler (lecture rapide :
    les relations Flux qui les citent, ticket 38b57b11)."""
    out: dict[str, Contract] = {}
    for path in contract_manifests(root):
        try:
            contract = read_manifest(root, path)
        except (OSError, UnicodeDecodeError, ContractError):
            continue
        out.setdefault(contract.key, contract)
    return out


def read_contract(root: Path, key: str) -> Contract | None:
    """Le contrat de cette clé, quel que soit son domaine (lu dans le nom du manifeste)."""
    path = find_manifest(root, key)
    return read_manifest(root, path) if path is not None else None


def replacing_contract(root: Path, key: str) -> Contract | None:
    """Le contrat qui déclare avoir absorbé la clé `key` (`Contract.replaces`), ou None.
    Sert à la page publique d'un lien dont le contrat a été associé à un autre : la clé
    se compare sans la casse, comme le lien en base. Plusieurs (fusion Git) : le premier
    par clé, pour que la réponse ne dépende pas de l'ordre des fichiers."""
    wanted = key.upper()
    found = [c for c in load_contracts(root).values() if wanted in {k.upper() for k in c.replaces}]
    return min(found, key=lambda c: c.key) if found else None


def contract_domains(root: Path) -> list[str]:
    """Les domaines des contrats présents, triés : il n'y a pas d'autre liste des
    domaines (Gael, 07/12/2026), un domaine existe dès qu'un contrat y est rangé."""
    return sorted({found[0] for p in contract_manifests(root) if (found := split_contract_file(p))})


# --- Écritures (déterministes, dans la copie de travail du brouillon) ---------------------


def plain_target(root: Path, rel: str) -> Path:
    """Le chemin à écrire ou à déplacer. Règle de sécurité (ticket 15e80eea) : un chemin
    qui passe par un lien symbolique du dépôt ferait écrire le contenu déposé dans un
    fichier du serveur ; il est refusé (`draft_path_invalid`), jamais suivi."""
    target = root / rel
    if crosses_link(root, target):
        raise ContractError("draft_path_invalid", rel)
    return target


def _write(root: Path, rel: str, content: str | bytes) -> None:
    target = plain_target(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8")


def unlink_own_file(root: Path, rel: str) -> None:
    """Supprime un fichier du contrat. Un lien symbolique n'est pas un fichier du
    contrat : il est laissé en place (ticket 15e80eea) — retiré, il entrerait dans le
    brouillon comme une suppression que la publication refuserait ensuite."""
    target = root / rel
    if not crosses_link(root, target):
        target.unlink(missing_ok=True)


def utc_now() -> str:
    """L'instant présent, à la seconde, en UTC (ISO 8601)."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _same_deposit(
    root: Path, contract: Contract, existing: ContractVersion, new: ContractVersion, got: Received
) -> bool:
    """Le dépôt `new` porte exactement les fichiers déjà rangés pour `existing`."""
    if existing.file != new.file or existing.original != new.original:
        return False
    current = root / contract_path(contract, existing.file)
    if not current.is_file() or current.read_bytes() != got.content:
        return False
    if got.original is None:
        return True
    kept = root / contract_path(contract, existing.original)
    return kept.is_file() and kept.read_bytes() == got.original


def _unlink_version_file(root: Path, contract: Contract, version: ContractVersion) -> None:
    """Supprime le fichier d'une version déposée — seulement s'il est à l'emplacement
    que son nom désigne (un manifeste modifié à la main ne fait rien supprimer
    ailleurs)."""
    if version.file in _expected_files(contract.format, version.ref):
        unlink_own_file(root, contract_path(contract, version.file))
    if version.original in _expected_originals(contract.format, version.ref):
        unlink_own_file(root, contract_path(contract, version.original))


def _blocking(problems: list[Problem]) -> list[Problem]:
    """Ce qui empêche d'écrire un manifeste : sa forme. Une cible de raw disparue est
    signalée à la lecture, jamais bloquante (la collecte peut la faire revenir) : écrire
    un manifeste n'a donc pas besoin de raw. Une vue retirée des Réglages non plus : la
    publication la bloque, mais le contrat doit rester modifiable pour la corriger."""
    signaled = {"contract_version_source_missing", "contract_version_raw_missing",
                "contract_document_raw_missing", "contract_version_view_unknown",
                *SCHEMA_SIGNALED, *FILES_SIGNALED, *MESSAGES_SIGNALED}  # fmt: skip
    return [p for p in problems if p.code not in signaled]


def save_contract(root: Path, contract: Contract, *, create: bool) -> list[Problem]:
    """Écrit le manifeste. Refuse (problèmes rendus, rien d'écrit) un contrat mal formé,
    une clé déjà prise à la création — dans n'importe quel domaine : la clé reste unique
    parmi tous les contrats —, ou une clé changée (figée : le manifeste se réécrit
    toujours à l'emplacement que son domaine et sa clé désignent). Le domaine change par
    `move_contract`, jamais ici."""
    path = manifest_path(contract.domain, contract.key)
    existing = find_manifest(root, contract.key)
    if create and existing is not None:
        return [Problem(path, "contract_key_duplicate", contract.key)]
    if not create and existing != path:
        return [Problem(path, "contract_not_found", contract.key)]
    problems = _blocking(check_contract(root, contract, path))
    if problems:
        return problems
    _write(root, path, dump_contract(contract))
    return []


def deposit_version(
    root: Path,
    key: str,
    name: str,
    filename: str,
    raw: bytes,
    *,
    url: str | None = None,
    fetched_at: str = "",
    now: str | None = None,
) -> tuple[Contract, bool]:
    """Dépose un fichier comme version `name` du contrat (le remplace s'il existe) et
    met à jour le manifeste. Rend le contrat écrit et vrai si la version existait.
    Lève ContractError : contrat introuvable, nom de version invalide, version marquée
    depuis raw de même nom, fichier d'un autre format ou mal formé. Rien n'est écrit
    dans raw.

    Version par URL (ticket 88b24cc4) : `url` la pose (lecture directe, ou fichier
    déposé après « Ouvrir » quand un portail SSO protège le contrat) ; None garde celle
    de la version remplacée — « la version garde son URL ». `fetched_at` date la copie
    d'une version qui a une URL.

    Swagger 2.0 (ticket 88b24cc4) : converti en OpenAPI 3, rangé comme fichier de la
    version ; le fichier reçu est gardé tel quel sous `versions/swagger2/` (`original`) —
    l'espace garde une copie fidèle de ce qu'il a reçu, et « Rafraîchir » compare l'URL à
    cette copie, pas à la conversion.

    « Mise à jour le » (ticket 4fe25600) : la version porte l'instant du dépôt (`now`,
    l'instant présent par défaut) ; un dépôt qui ne change aucun fichier (même fichier
    redéposé, « Rafraîchir » sans changement) garde la date d'avant."""
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    if contract.format in WRITTEN_FORMATS:
        raise ContractError("contract_version_not_depositable", filename)
    # `name` peut être une référence (ticket 9cfc2116) : redéposer une version qui porte
    # une vue la garde.
    ref = name
    if not is_valid_version_ref(ref):
        raise ContractError("contract_version_name_invalid", ref)
    name, view = split_version_ref(ref)
    existing = contract.version(ref)
    if existing is not None and not existing.deposited:
        raise ContractError("contract_version_not_deposited", ref)
    if existing is None:
        require_view(root, contract, view)
    received = converted_deposit(contract.format, filename, raw)
    extension = check_deposit(contract.format, received.filename, received.content)
    kept = url if url is not None else (existing.url if existing is not None else "")
    if kept and not is_http_url(kept):
        # Détail rendu à l'écran : sans l'identifiant refusé (ticket 3ca21178).
        raise ContractError("contract_version_url_invalid", masked_url(kept)[:200])
    version = ContractVersion(
        name=name,
        file=version_file(ref, extension),
        url=kept,
        fetched_at=fetched_at if kept else "",
        original=original_file(
            ref, deposit_extension(contract.format, received.received_name) or extension
        )
        if received.original is not None
        else "",
        view=view,
    )
    unchanged = existing is not None and _same_deposit(root, contract, existing, version, received)
    version = replace(
        version,
        updated_at=existing.updated_at if existing is not None and unchanged else now or utc_now(),
    )
    if existing is not None:
        # Les fichiers de la version remplacée sont retirés avant d'écrire : autre
        # extension, ou Swagger 2.0 d'origine d'une version qui arrive cette fois en
        # OpenAPI 3 (il ne doit pas rester un original qui ne correspond plus).
        _unlink_version_file(root, contract, existing)
    versions = [version if v.ref == ref else v for v in contract.versions]
    if existing is None:
        versions.append(version)
    updated = replace(contract, versions=tuple(versions))
    _write(root, contract_path(contract, version.file), received.content)
    if received.original is not None:
        _write(root, contract_path(contract, version.original), received.original)
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated, existing is not None


def require_view(root: Path, contract: Contract, view: str) -> None:
    """Refuse une vue qui n'est pas déclarée dans les Réglages pour le format du contrat
    (Gael, ticket 9cfc2116 : « la vue doit être du même format que le contrat »)."""
    if not view:
        return
    from ossie_studio.contrats.views import find_view, read_views

    if not is_valid_view_key(view) or find_view(read_views(root), contract.format, view) is None:
        raise ContractError("contract_version_view_unknown", view)


def expose_version(
    root: Path,
    raw: RawContracts,
    contract: Contract,
    name: str,
    source: str,
    path: str,
    view: str = "",
) -> Contract:
    """Ajoute au contrat une version marquée depuis raw : le contrat `path` collecté
    dans la source Git, qui reste dans raw (rien n'est copié). Lève ContractError :
    nom invalide ou déjà pris avec cette vue, vue inconnue, source disparue, contrat
    absent de raw (en base), ou d'un autre format que celui du contrat. Le manifeste est
    écrit (le contrat peut être nouveau). Un contrat de fichiers s'écrit dans Ossie : rien
    ne s'y expose."""
    if contract.format in WRITTEN_FORMATS:
        raise ContractError("contract_version_not_depositable", path)
    if not is_valid_version_name(name):
        raise ContractError("contract_version_name_invalid", name)
    require_view(root, contract, view)
    taken = contract.version(version_ref(name, view))
    if taken is not None:
        raise ContractError("contract_version_taken", version_label(taken))
    if not source_known(root, raw, source):
        raise ContractError("contract_version_source_missing", source)
    exposed = exposed_version(root, source, path)
    if exposed is not None:
        raise ContractError("contract_version_already_exposed", exposed.contract_key)
    found = raw_contract_format(root, raw, source, path)
    if found is None:
        raise ContractError("contract_version_raw_missing", path)
    if found != contract.format:
        raise ContractError("contract_version_format_mismatch", found)
    version = ContractVersion(name=name, source=source, path=path, view=view)
    updated = replace(contract, versions=(*contract.versions, version))
    problems = _blocking(check_contract(root, updated, raw=raw))
    if problems:
        raise ContractError(problems[0].code, problems[0].detail)
    if find_manifest(root, contract.key) not in (None, contract_path(contract, MANIFEST_NAME)):
        # Le contrat existe déjà dans un autre domaine : la clé est unique (07/12/2026).
        raise ContractError("contract_key_duplicate", contract.key)
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


@dataclass(frozen=True)
class Exposure:
    """Un contrat ou un document de raw exposé dans un contrat de l'espace (badge
    « Exposé · <clé> » de l'explorateur raw)."""

    source: str
    path: str
    kind: str  # version | document
    contract_key: str
    contract_name: str
    format: str
    item: str  # référence de la version (nom@vue) ou clé du document

    def payload(self) -> dict[str, str]:
        return {
            "source": self.source,
            "path": self.path,
            "kind": self.kind,
            "contract_key": self.contract_key,
            "contract_name": self.contract_name,
            "format": self.format,
            "item": self.item,
        }


def exposed_version(root: Path, source: str, path: str) -> Exposure | None:
    """Le contrat de l'espace qui expose déjà ce contrat collecté comme version, s'il y
    en a un. Un fichier collecté n'est la version que d'un seul contrat (Gael,
    04/12/2026 : « après l'ajout du contrat, j'ai encore un bouton Exposer » — l'exposer
    une seconde fois créait un contrat en double). Un markdown, lui, peut documenter
    plusieurs contrats."""
    return next(
        (e for e in exposures(root, source) if e.kind == "version" and e.path == path), None
    )


def exposures(root: Path, source: str | None = None) -> list[Exposure]:
    """Ce que l'espace Contrats expose de raw (d'une source, ou de toutes), trié."""
    out: list[Exposure] = []
    for contract in read_contracts(root).contracts:
        for v in contract.versions:
            if not v.deposited and v.source and (source is None or v.source == source):
                out.append(
                    Exposure(
                        v.source,
                        v.path,
                        "version",
                        contract.key,
                        contract.name,
                        contract.format,
                        # La référence (`v1@vue`), pas le libellé « v1 (vue) » : « Ne plus
                        # exposer » la renvoie telle quelle au retrait de la version, qui
                        # cherche par référence (bug du 17/12/2026 : version introuvable
                        # pour toute version exposée avec une vue).
                        v.ref,
                    )
                )
        for d in contract.documents:
            if not d.written and d.source and (source is None or d.source == source):
                out.append(
                    Exposure(
                        d.source,
                        d.path,
                        "document",
                        contract.key,
                        contract.name,
                        contract.format,
                        d.key,
                    )
                )
    return sorted(out, key=lambda e: (e.source, e.path, e.contract_key, e.item))


def _drop_version_metadata(root: Path, contract: Contract, name: str) -> None:
    """Les métadonnées des colonnes d'une version retirée partent avec elle (ticket
    f48544d8)."""
    # Import tardif : le module des métadonnées lit celui-ci.
    from ossie_studio.contrats.column_metadata import file_read_metadata, file_write_metadata

    try:
        metadata = file_read_metadata(root, contract)
    except ContractError:
        # Repli volontaire : un fichier de métadonnées retouché à la main n'empêche pas de
        # retirer une version ; il reste tel quel, ses colonnes absentes signalées.
        return
    if metadata.of_version(name):
        file_write_metadata(root, contract, metadata.without_version(name))


def remove_version(root: Path, key: str, name: str) -> Contract:
    """Retire une version (`name` : sa référence) du manifeste ; supprime le fichier
    d'une version déposée ou le contenu écrit d'une version d'un contrat de fichiers,
    jamais ce qui est dans raw. Les documents qui la désignaient ne la désignent plus.
    Une version figée (contrat de fichiers, pas la dernière) ne se retire pas :
    « contract_version_frozen »."""
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    version = contract.version(name)
    if version is None:
        raise ContractError("contract_version_not_found", name)
    if is_frozen(contract, name):
        raise ContractError("contract_version_frozen", name)
    if version.deposited:
        _unlink_version_file(root, contract, version)
    if version.written and version.content == written_content_file(contract.format, name):
        (root / contract_path(contract, version.content)).unlink(missing_ok=True)
        _drop_version_metadata(root, contract, name)
    updated = replace(
        contract,
        versions=tuple(v for v in contract.versions if v.ref != name),
        documents=tuple(
            replace(d, version="") if d.version == name else d for d in contract.documents
        ),
    )
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


def _move_own_file(root: Path, contract: Contract, old: str, new: str) -> None:
    source = root / contract_path(contract, old)
    if is_plain_file(root, source):
        plain_target(root, contract_path(contract, new)).write_bytes(source.read_bytes())
        source.unlink()


def set_version_view(root: Path, key: str, ref: str, view: str) -> Contract:
    """Change la vue d'une version, ou la retire (`view` vide). Gael (ticket 9cfc2116) :
    « si on se trompe on a le droit de corriger ça dans l'édition du contrat ». Mêmes
    contrôles qu'à l'exposition : vue déclarée pour le format du contrat, couple (nom,
    vue) libre. La référence change : les fichiers d'une version déposée ou écrite sont
    renommés, les documents et les métadonnées des colonnes qui la désignaient suivent.
    Une version figée se corrige aussi : la vue dit où on la voit, pas ce qu'elle
    contient."""
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    version = contract.version(ref)
    if version is None:
        raise ContractError("contract_version_not_found", ref)
    if view == version.view:
        return contract
    require_view(root, contract, view)
    new_ref = version_ref(version.name, view)
    taken = contract.version(new_ref)
    if taken is not None:
        raise ContractError("contract_version_taken", version_label(taken))
    moved = replace(version, view=view)
    if version.deposited and version.file in _expected_files(contract.format, ref):
        extension = version.file.rpartition(".")[2]
        moved = replace(moved, file=version_file(new_ref, extension))
        _move_own_file(root, contract, version.file, moved.file)
    if version.original and version.original in _expected_originals(contract.format, ref):
        extension = version.original.rpartition(".")[2]
        moved = replace(moved, original=original_file(new_ref, extension))
        _move_own_file(root, contract, version.original, moved.original)
    if version.written and version.content == written_content_file(contract.format, ref):
        moved = replace(moved, content=written_content_file(contract.format, new_ref))
        _move_own_file(root, contract, version.content, moved.content)
        _rename_version_metadata(root, contract, ref, new_ref)
    updated = replace(
        contract,
        versions=tuple(moved if v.ref == ref else v for v in contract.versions),
        documents=tuple(
            replace(d, version=new_ref) if d.version == ref else d for d in contract.documents
        ),
    )
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


def _rename_version_metadata(root: Path, contract: Contract, old: str, new: str) -> None:
    from ossie_studio.contrats.column_metadata import file_read_metadata, file_write_metadata

    try:
        metadata = file_read_metadata(root, contract)
    except ContractError:
        # Même repli que `_drop_version_metadata` : un fichier retouché à la main reste tel
        # quel, ses colonnes signalées.
        return
    if metadata.of_version(old):
        file_write_metadata(root, contract, metadata.copied(old, new).without_version(old))


def add_document(root: Path, raw: RawContracts, key: str, document: ContractDocument) -> Contract:
    """Ajoute un document au manifeste. Un document rédigé reçoit son fichier, vide,
    pour être rédigé ensuite ; un document marqué depuis raw reste dans raw (sa copie doit
    être en base). Lève ContractError pour une clé invalide ou déjà prise, une version
    inconnue, un sujet vide ou une origine incomplète."""
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    if contract.document(document.key) is not None:
        raise ContractError("contract_document_duplicate", document.key)
    updated = replace(contract, documents=(*contract.documents, document))
    rank = len(contract.documents)
    problems = [
        p
        for p in _blocking(
            _document_problems(
                root, raw, updated, contract_path(contract, MANIFEST_NAME), rank, document
            )
        )
        if p.code != "contract_document_file_missing"
    ]
    if problems:
        raise ContractError(problems[0].code, problems[0].detail)
    if (
        not document.written
        and raw_document_path(root, raw, document.source, document.path) is None
    ):
        raise ContractError("contract_document_raw_missing", document.path)
    written = document_path(contract.domain, contract.key, document.key)
    if document.written and not is_plain_file(root, root / written):
        _write(root, written, "")
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


def attach_document(
    root: Path, raw: RawContracts, key: str, document: ContractDocument, data: bytes
) -> Contract:
    """Ajoute un fichier joint (Gael, 24/12/2026) : le document au manifeste et son fichier,
    tel quel, sous la clé du document. Lève ContractError comme `add_document`, et pour un
    nom de fichier vide ou un fichier de plus de `ATTACHMENT_MAX_BYTES`."""
    _check_attachment(document.file, data)
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    if contract.document(document.key) is not None:
        raise ContractError("contract_document_duplicate", document.key)
    updated = replace(contract, documents=(*contract.documents, document))
    problems = [
        p
        for p in _blocking(
            _document_problems(
                root, raw, updated, contract_path(contract, MANIFEST_NAME),
                len(contract.documents), document,
            )
        )
        if p.code != "contract_document_file_missing"
    ]  # fmt: skip
    if problems:
        raise ContractError(problems[0].code, problems[0].detail)
    _write(root, attachment_path(contract.domain, contract.key, document.key, document.file), data)
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


def replace_attachment(
    root: Path, key: str, document_key: str, file_name: str, data: bytes
) -> Contract:
    """Remplace le fichier d'un document joint ; son nom d'origine devient celui du nouveau
    fichier (l'ancien fichier part s'il change d'extension). Refuse un document qui n'est
    pas un fichier joint : « contract_document_not_attached »."""
    _check_attachment(file_name, data)
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    document = contract.document(document_key)
    if document is None:
        raise ContractError("contract_document_not_found", document_key)
    if not document.attached:
        raise ContractError("contract_document_not_attached", document_key)
    if not is_valid_document_key(document_key):
        raise ContractError("contract_document_key_invalid", document_key)
    old = attachment_path(contract.domain, contract.key, document_key, document.file)
    new = attachment_path(contract.domain, contract.key, document_key, file_name)
    if old != new:
        unlink_own_file(root, old)
    _write(root, new, data)
    updated = replace(
        contract,
        documents=tuple(
            replace(d, file=file_name) if d.key == document_key else d for d in contract.documents
        ),
    )
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


def _check_attachment(file_name: str, data: bytes) -> None:
    if not file_name or attachment_name(file_name) != file_name:
        raise ContractError("contract_document_file_name_invalid", file_name)
    if len(data) > ATTACHMENT_MAX_BYTES:
        raise ContractError("contract_attachment_too_large", str(ATTACHMENT_MAX_BYTES))


def remove_document(root: Path, key: str, document_key: str) -> Contract:
    """Retire un document du manifeste ; supprime le fichier d'un document rédigé,
    jamais ce qui est dans raw."""
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    document = contract.document(document_key)
    if document is None:
        raise ContractError("contract_document_not_found", document_key)
    if document.written and is_valid_document_key(document_key):
        unlink_own_file(root, document_path(contract.domain, contract.key, document_key))
    if document.attached and is_valid_document_key(document_key):
        unlink_own_file(
            root, attachment_path(contract.domain, contract.key, document_key, document.file)
        )
    updated = replace(
        contract, documents=tuple(d for d in contract.documents if d.key != document_key)
    )
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


def save_document_text(root: Path, key: str, document_key: str, text: str) -> None:
    """Écrit le texte d'un document rédigé ; refuse un document marqué depuis raw
    (non éditable ici) ou absent du manifeste."""
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    document = contract.document(document_key)
    if document is None:
        raise ContractError("contract_document_not_found", document_key)
    if not document.written:
        raise ContractError("contract_document_not_written", document_key)
    if not is_valid_document_key(document_key):
        raise ContractError("contract_document_key_invalid", document_key)
    _write(root, document_path(contract.domain, contract.key, document_key), text)


def delete_contract(root: Path, key: str) -> None:
    """Supprime tous les fichiers du contrat (préfixe `<domaine>.<clé>.`), jamais ce qui
    est dans raw."""
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    for rel in contract_files(root, contract.domain, contract.key):
        (root / rel).unlink()


def move_contract(root: Path, key: str, domain: str) -> Contract:
    """Range le contrat dans un autre domaine (Gael, 07/12/2026 : le domaine se change
    après la création) : chacun de ses fichiers est renommé, le manifeste n'est pas
    réécrit (ses chemins sont internes). Lève ContractError : contrat introuvable,
    domaine invalide. Même domaine : rien ne change."""
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    if not is_valid_domain(domain):
        raise ContractError("contract_domain_invalid", domain)
    if domain == contract.domain:
        return contract
    old = f"{contract.domain}.{contract.key.lower()}."
    new = f"{domain}.{contract.key.lower()}."
    moves = [
        (rel, f"{CONTRATS_DIR}/{new}{rel.split('/', 1)[1][len(old) :]}")
        for rel in contract_files(root, contract.domain, contract.key)
    ]
    # Tous les fichiers d'arrivée sont contrôlés avant le premier renommage : un lien à
    # l'arrivée refuse le tout (`plain_target`), sans contrat à moitié déplacé.
    targets = [plain_target(root, to) for _rel, to in moves]
    for (rel, _to), target in zip(moves, targets, strict=True):
        (root / rel).rename(target)
    return replace(contract, domain=domain)
