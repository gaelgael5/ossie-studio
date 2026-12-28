"""Ce que l'index retient d'un fichier (enabler 15863091) : ses documents (type de
document, identité, nom, champs filtrables), les identités qu'il porte (`keys`) et
celles qu'il cite (`refs`).

Une fonction pure de **(chemin, contenu)** : le type de document et l'identité se
lisent dans le chemin (le pendant des « emplacements » du registre des types de
document, `mcp_surface/document_types.py`), le reste dans le contenu. Un même
contenu au même chemin donne toujours le même résultat : il n'est indexé qu'une fois,
pour toutes les vues qui le contiennent.

**Clés et références** : chaînes `<espèce>:<identité>`, comparées telles quelles.
- tout fichier porte `path:<chemin>` (un modèle cite ses objets par chemin) ;
- un document porte `<type de document>:<identité>`, les champs d'identité dans
  l'ordre du registre, séparés par `/` (`carto_objet:application/APP-01`) ;
- un objet de cartographie porte aussi `carto_objet:*/<CLÉ>` : une extrémité de
  relation écrite en clé seule (forme d'avant le ticket 421832ee) le cite ainsi ;
- les fichiers d'un référentiel portent `referentiel:<nom>` (le lien d'un type de
  cartographie vise le référentiel entier : modèle et valeurs).

Un fichier illisible n'est pas une erreur ici : il est indexé sans document (sa
validation le dira, ticket des règles). Un fichier que rien ne reconnaît non plus.

`INDEXER_VERSION` : à augmenter quand l'extraction change ; un contenu indexé par une
version plus ancienne est réindexé.

**Faits** (ticket 4618ee38) : pour un fichier de `sources/<source>/` (manifeste,
assets), l'index garde aussi ce que l'Explorateur et la curation en lisent
(`sources/raw_facts.py`) ; les listes d'assets et de sources se calculent sans relire
les fichiers. Raw n'entre plus dans l'index (epic « Raw hors du dépôt de travail »,
ticket 1e5b3664) : il vit en base, avec ses faits (`sources/raw_index.py`), et un
`sources/<source>/raw/` resté dans un dépôt n'est pas indexé (`service.indexable`).
Pour un référentiel (ticket c854ad1e) : le modèle, les valeurs
entières et la lisibilité de ses déclarations d'import (`referentiels/indexed.py`). Pour
toute déclaration d'import par API : la connexion d'API de l'espace qu'elle cite (ticket
06e4a2f2, `imports/connection_citations.py`).
Pour un domaine (ticket fc5bb3b4) : ses documents lus (`domains/indexed.py`). Pour la
gouvernance (ticket bb279dd6) : le texte de ses fichiers (`governance/files.py`). Pour
les modèles de la cartographie (ticket 3ad04bfc) : le texte des modèles, graphiques et
règles, et ce que la liste des processus montre d'un BPMN (`cartographie/indexed.py`).
Pour l'espace Contrats (ticket 050b96ea) : le texte des manifestes et des documents
rédigés (`contrats/indexed.py`). Pour le glossaire (ticket c56a976a) : le texte utile de
la description d'un objet et d'un document rédigé (`glossary_text`,
`definitions/matching.py`) ; la correspondance avec les termes se calcule à la lecture
(`definitions/mentions.py`).

**Séquences** (ticket b81d7bf6) : une séquence de la cartographie est un couple de
fichiers, chacun indexé comme le document `sequence` de sa clé : le diagramme Mermaid
(`.mmd`) porte la clé ; l'annexe (`.extend.yaml`) porte le nom, l'objet détaillé et les
références vers la cartographie. Pour la liste, l'index garde le texte exact des deux
fichiers (`cartographie/indexed.py`).

**Documentation** (ticket e00feca5) : un document de l'espace Documentation est fait d'un
ou deux fichiers de `documentation/`, chacun indexé comme le document `documentation` de
son identité (son chemin sans extension) : le Markdown et le fichier d'un lien externe
portent la clé ; l'annexe d'une copie de raw porte la liaison avec l'original. Pour la
liste, l'index garde ce qu'elle lit de chaque fichier (`documentation/indexed.py`).

**Thèmes** (ticket 12843b76) : le manifeste d'un thème (`themes/<slug>/manifest.yaml`) est
le document `theme` de son slug ; il cite les éléments qu'il référence, par la clé qu'ils
portent ici (`<type>:<identité>`). Un document local (`themes/<slug>/<document>.md`) est
le document `theme_document` du thème et de son slug. Pour la liste, l'index garde ce
qu'elle lit de chaque fichier (`themes/indexed.py`).

**Définitions** (recherche globale, décisions de Gael du 16/12/2026) : une définition du
glossaire (`definitions/<clé>.yaml`) est le document `definition` de sa clé, qu'elle porte ;
son nom est son terme, ses champs gardent ses autres noms (synonymes, mot dans chaque
culture). Ce n'est pas un type de document du registre : la recherche globale la lit dans
l'index sans passer par les primitives communes.

**Cartographie** (ticket 06171fd3, la recherche passe par l'index) : un type et un objet
sont aussi lus par le service de la cartographie (`parse_type`, `parse_object`), aux
mêmes chemins que `read_cartographie` ; leurs champs gardent ce qu'il en lit
(`readable`, et pour un objet `object` : clé, type, nom, extrémités, extrait de la
documentation et premières propriétés). Les listes tirées de l'index rendent ainsi
exactement ce que rendait la lecture des fichiers.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.gabarits import fiche_of_path, split_fiche
from ossie_studio.cartographie.model import (
    is_source_owner,
    parse_object,
    parse_type,
    relation_style,
    seen_as_object,
)
from ossie_studio.cartographie.summary import (
    excerpt,
    indexed_properties,
    searchable_texts,
    shown_properties,
)
from ossie_studio.parsers.conventions import SchemaReadError, load_schema

# 18 : `x-details` d'un type gardé en liste (ticket 2e089666) ; diagrammes PlantUML et
# Mermaid (ticket ee2949c2). 19 : diagrammes de séquence de la cartographie (ticket
# b81d7bf6). 20 : texte utile des descriptions d'objets et des documents rédigés des
# contrats, pour le glossaire (ticket c56a976a). 21 : raw n'est plus indexé (ticket
# 1e5b3664) ; la nouvelle version fait comparer de nouveau chaque vue, qui perd ainsi
# les fichiers raw qu'elle gardait d'avant. 22 : documents de l'espace Documentation
# (ticket e00feca5). 23 : thèmes (ticket 12843b76). 24 : tags gouvernés des objets de la
# cartographie, montrés par la liste des objets (ticket 77a27410). 25 : fichiers d'un
# domaine, un jeu par dataset et un `<domaine>.domain.yaml` (ticket 8962ed8d). 26 :
# dépendances d'une vue SQL (`x-depends-on`) lues comme références du raw (08/12/2026).
# 27 : trigramme des objets de la cartographie (`_key`), montré et cherché par la liste des
# objets (ticket 77a0c330). 28 : trigramme des types (`x-trigram`), donné par la liste des
# types pour prévenir un doublon dans la fenêtre « Ajouter un type » (ticket 68e9dbd1).
# 29 : pris par les fiches des producteurs de contenu (`carto_fiche`, ticket 47a22a91, sur
# leur branche). 30 : le trigramme des objets est retiré (ticket cbd86bc0) ; la nouvelle
# version fait réindexer chaque vue, dont les objets perdent le champ. 31 : schéma SQL
# d'une table d'un projet SQL Server (`x-db-schema`) gardé dans les faits d'un schéma
# raw, pour la règle de tri « Schéma SQL » (ticket 2d89ce07). 32 : secret cité par la
# déclaration d'un import par API (`import_secret`), pour nommer les imports qui citent un
# secret au partage jamais réglé (ticket 666d7d9a, réindexation acceptée par Gael).
# 33 : style du trait des types de relation (`x-style`), donné par la liste des types pour
# que les dessins le transmettent au composant (ticket 19e6b7fe). 34 : type de relation « vu
# comme un objet » (`x-as-object`), donné par la liste des types à l'onglet Objets (ticket
# 09a64d56).
# 35 : définitions du glossaire (`definition`), cherchées par la recherche globale
# (réindexation acceptée par Gael, 16/12/2026).
# 36 : type « associable aux sources » (`x-source-owner`), donné par la liste des types au
# choix du propriétaire d'un contrat (ticket de0043eb).
# 37 : texte intégral des objets (documentation et valeurs des propriétés, `texts`) et
# propriétés cherchées de chaque type (`indexed`), pour la recherche globale et la liste des
# objets (Gael, 18/12/2026, réindexation acceptée).
# 38 : connexion d'API citée par la déclaration d'un import par API (`import_connection`),
# pour compter les imports qui la citent et refuser sa suppression (ticket 06e4a2f2). Le
# secret cité (`import_secret`, version 32) n'est plus extrait : les secrets ne se
# partagent plus (ticket b8e6820c), et la même réindexation l'efface.
# 39 : description et tags gouvernés des processus BPMN et des décisions DMN, dans la
# synthèse gardée de chaque fichier (`process_summary`, `decision_summary`), pour que la
# recherche globale les cherche sans relire les fichiers (tickets feb1dd99 et 7658c23f ;
# Gael, 19/12/2026, réindexation acceptée, faite à la livraison).
# 40 : liens permis écrits dans le fichier d'extension de chaque type (`liens_permis`), pour
# que la liste des types du MCP les montre sans relire les fichiers (ticket 8349628a).
# 41 : nom des fichiers que le registre ne connaît pas (contrats, domaines de la cartographie
# et des contrats, contrats d'import, préréglages de nommage : `doc_index/names.py`), montré
# par la page Publier (ticket 24e04c21 ; Gael, 27/12/2026, réindexation acceptée).
INDEXER_VERSION = 41

ANY_TYPE = "*"


@dataclass(frozen=True)
class IndexedDocument:
    document_type: str
    identity: dict[str, Any]
    name: str = ""
    fields: dict[str, Any] = field(default_factory=dict)

    def payload(self) -> dict[str, Any]:
        return {
            "document_type": self.document_type,
            "identity": self.identity,
            "name": self.name,
            "fields": self.fields,
        }


@dataclass(frozen=True)
class IndexedFile:
    documents: list[IndexedDocument] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    # Les faits d'un fichier de `sources/<source>/` que lisent l'Explorateur et la
    # curation (`sources/raw_facts.py`, ticket 4618ee38) ; None pour les autres.
    facts: dict[str, Any] | None = None


def path_key(path: str) -> str:
    return f"path:{path}"


def doc_key(document_type: str, *parts: Any) -> str:
    return f"{document_type}:{'/'.join(str(p) for p in parts)}"


def carto_ref(value: Any) -> str | None:
    """La clé que cite une extrémité de relation : `type/CLÉ`, ou clé seule."""
    if not isinstance(value, str) or not value:
        return None
    if "/" in value:
        type_slug, _sep, key = value.partition("/")
        return doc_key("carto_objet", type_slug, key)
    return doc_key("carto_objet", ANY_TYPE, value)


# --- Lecture tolérante du contenu ------------------------------------------------------------


def _yaml(data: bytes) -> Any:
    try:
        return load_schema(data)
    except (SchemaReadError, UnicodeDecodeError, ValueError):
        return None


def _json(data: bytes) -> Any:
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return None


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


# --- Les reconnaissances, par type de document ------------------------------------------------

Extractor = Callable[[re.Match[str], bytes], IndexedFile]


def _carto_type(m: re.Match[str], data: bytes) -> IndexedFile:
    slug = m["slug"]
    doc = _mapping(_yaml(data))
    refs = []
    relations = _mapping(doc.get("x-relations"))
    for side in relations.values():
        for targets in _mapping(side).values():
            if isinstance(targets, list):
                refs += [doc_key("carto_type", t) for t in targets if isinstance(t, str)]
    fields: dict[str, Any] = {"archimate": _text(doc.get("x-archimate")), "readable": False}
    try:
        ctype = parse_type(slug, data.decode("utf-8"))
    except (CartographieError, UnicodeDecodeError):
        pass
    else:
        fields.update(
            readable=True,
            title=ctype.title,
            archimate=ctype.archimate,
            properties=len(ctype.properties),
            # `x-details` tel qu'écrit, en liste (tickets 2b16e67b et 2e089666 ; None : clé
            # absente) ; l'effectif dépend du repère.
            details=list(ctype.details) if ctype.details is not None else None,
            # `x-trigram` tel qu'écrit (ticket 68e9dbd1) ; "" : aucun.
            trigram=ctype.trigram or "",
            # `x-style` tel que les dessins le transmettent (ticket 19e6b7fe) : champs
            # valides d'un type de relation ; None sinon.
            style=relation_style(ctype, catalog().get(ctype.archimate)),
            as_object=seen_as_object(ctype, catalog().get(ctype.archimate)),
            source_owner=is_source_owner(ctype),
            indexed=indexed_properties(ctype.properties),
        )
    document = IndexedDocument(
        "carto_type", {"slug": slug}, _text(doc.get("title")) or slug, fields
    )
    return IndexedFile([document], [doc_key("carto_type", slug)], refs)


def _carto_type_extend(m: re.Match[str], data: bytes) -> IndexedFile:
    """Le fichier d'extension d'un type (liens vers les référentiels, ticket 43478978) :
    pas un document du registre ; il cite son type et ses référentiels."""
    doc = _mapping(_yaml(data))
    refs = [doc_key("carto_type", m["slug"])]
    links = doc.get("referentiels")
    for link in links if isinstance(links, list) else []:
        name = _mapping(link).get("referentiel")
        if isinstance(name, str) and name:
            refs.append(doc_key("referentiel", name))
    return IndexedFile([], [], refs)


def _carto_fiche(m: re.Match[str], data: bytes) -> IndexedFile:
    """Une fiche des producteurs de contenu (epic bc81f597, ticket 47a22a91) : son identité
    se lit dans le chemin (`gabarits.fiche_of_path`) et, pour la clé, dans son en-tête (à
    défaut, le nom du fichier de l'objet en majuscules) ; son nom est son titre. Elle ne
    cite rien : une fiche suit son objet, elle ne le fait pas exister."""
    found = fiche_of_path(m.group(0))
    if found is None:
        return IndexedFile()
    type_slug, stem, gabarit = found
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = ""
    header, body = split_fiche(text)
    key = _text((header or {}).get("cle")) or stem.upper()
    title = next((line[2:].strip() for line in body.splitlines() if line.startswith("# ")), "")
    identity = {"type": type_slug, "key": key, "gabarit": gabarit}
    document = IndexedDocument(
        "carto_fiche", identity, title or key, {"readable": header is not None}
    )
    return IndexedFile([document], [doc_key("carto_fiche", type_slug, key, gabarit)], [])


def _referentiel_extend(m: re.Match[str], _data: bytes) -> IndexedFile:
    """Le fichier d'extension du modèle d'un référentiel (réglages d'affichage des
    propriétés, ticket 675c2a5a) : pas un document du registre ; il cite son
    référentiel."""
    return IndexedFile([], [], [doc_key("referentiel", m["name"])])


def _carto_objet(m: re.Match[str], data: bytes) -> IndexedFile:
    type_slug = m["type"]
    doc = _mapping(_yaml(data))
    key = _text(doc.get("cle")) or m["stem"].upper()
    refs = [doc_key("carto_type", type_slug)]
    for end in ("source", "cible"):
        ref = carto_ref(doc.get(end))
        if ref:
            refs.append(ref)
    fields: dict[str, Any] = {"nom": _text(doc.get("nom"))}
    if "source" in doc or "cible" in doc:
        fields.update(source=_text(doc.get("source")), cible=_text(doc.get("cible")))
    try:
        obj = parse_object(data.decode("utf-8"))
    except (CartographieError, UnicodeDecodeError):
        fields["readable"] = False
    else:
        fields["readable"] = True
        fields["object"] = {
            "key": obj.key,
            "type": obj.type,
            "name": obj.name,
            "source": obj.source,
            "cible": obj.target,
            # Ce que la liste des objets en montre (écran de la cartographie).
            "excerpt": excerpt(obj.documentation),
            "properties": shown_properties(obj.properties),
            # Badges et filtre par tag de la liste (ticket 77a27410).
            "tags": list(obj.tags or ()),
            # Texte intégral (version 37) : le type choisit à la recherche ce qui compte.
            "texts": searchable_texts(obj.documentation, obj.properties),
        }
    document = IndexedDocument(
        "carto_objet", {"type": type_slug, "key": key}, _text(doc.get("nom")) or key, fields
    )
    keys = [doc_key("carto_objet", type_slug, key), doc_key("carto_objet", ANY_TYPE, key)]
    return IndexedFile([document], keys, refs)


def _carto_modele(m: re.Match[str], data: bytes) -> IndexedFile:
    slug = m["slug"]
    doc = _mapping(_yaml(data))
    refs = []
    documents = doc.get("documents")
    for path in documents if isinstance(documents, list) else []:
        if isinstance(path, str) and path:
            refs.append(path_key(path))
    for name in ("regles", "graphique"):
        if isinstance(doc.get(name), str) and doc[name]:
            refs.append(path_key(doc[name]))
    document = IndexedDocument("carto_modele", {"slug": slug}, _text(doc.get("nom")) or slug)
    return IndexedFile([document], [doc_key("carto_modele", slug)], refs)


def _single(document_type: str, field_name: str, group: str, name_of: str = "") -> Extractor:
    """Un document par fichier, d'identité à un champ lu dans le chemin ; son nom est
    `name_of` dans le contenu YAML, sinon l'identité."""

    def extract(m: re.Match[str], data: bytes) -> IndexedFile:
        value = m[group]
        name = _text(_mapping(_yaml(data)).get(name_of)) if name_of else ""
        document = IndexedDocument(document_type, {field_name: value}, name or value)
        return IndexedFile([document], [doc_key(document_type, value)], [])

    return extract


def _processus(m: re.Match[str], data: bytes) -> IndexedFile:
    """Un processus BPMN : il cite les objets de la cartographie auxquels ses éléments
    sont rattachés (extension d'urban-bpmn), dont le processus métier qu'il détaille."""
    # Import local : le module des processus lit aussi toute la cartographie.
    from ossie_studio.cartographie.errors import CartographieError
    from ossie_studio.cartographie.process import parse_process

    key = m["stem"].upper()
    try:
        process = parse_process(data.decode("utf-8"))
    except (CartographieError, UnicodeDecodeError):
        return IndexedFile(
            [IndexedDocument("processus", {"key": key}, key)], [doc_key("processus", key)]
        )
    refs = [ref for r in process.references if (ref := carto_ref(r.designation))]
    document = IndexedDocument("processus", {"key": key}, process.name or key)
    return IndexedFile([document], [doc_key("processus", key)], refs)


def _decision(m: re.Match[str], data: bytes) -> IndexedFile:
    """Une décision DMN (ticket 970e183d) : elle cite les objets de la cartographie
    auxquels ses éléments sont rattachés, dont l'objet qu'elle détaille ; son nom est
    celui du `dmn:definitions` (la recherche la retrouve par son nom)."""
    from ossie_studio.cartographie.decision import parse_decision
    from ossie_studio.cartographie.errors import CartographieError

    key = m["stem"].upper()
    try:
        decision = parse_decision(data.decode("utf-8"))
    except (CartographieError, UnicodeDecodeError):
        return IndexedFile(
            [IndexedDocument("decision", {"key": key}, key)], [doc_key("decision", key)]
        )
    refs = [ref for r in decision.references if (ref := carto_ref(r.designation))]
    fields = {"detail_of": decision.detail_of, "version": decision.version}
    document = IndexedDocument("decision", {"key": key}, decision.name or key, fields)
    return IndexedFile([document], [doc_key("decision", key)], refs)


def _sequence(m: re.Match[str], data: bytes) -> IndexedFile:
    """Le diagramme d'une séquence (`<clé>.mmd`, ticket b81d7bf6) : le document `sequence`
    de sa clé, qu'il porte ; lisible ou non par le parseur du paquet urban-sequence. Son
    nom, l'objet qu'il détaille et ses liens vivent dans l'annexe (`_sequence_annex`)."""
    from ossie_studio.cartographie.sequence import is_sequence_diagram

    key = m["stem"].upper()
    try:
        readable = is_sequence_diagram(data.decode("utf-8"))
    except UnicodeDecodeError:
        readable = False
    fields = {"part": "diagram", "readable": readable}
    document = IndexedDocument("sequence", {"key": key}, key, fields)
    return IndexedFile([document], [doc_key("sequence", key)], [])


def _sequence_annex(m: re.Match[str], data: bytes) -> IndexedFile:
    """L'annexe d'une séquence (`<clé>.extend.yaml`, ticket b81d7bf6) : le même document
    `sequence`, car c'est elle qui porte le nom (la recherche retrouve la séquence par son
    nom) et l'objet détaillé. Elle cite l'objet détaillé, les objets liés au diagramme et
    ceux des participants et des messages. La clé `sequence:<CLÉ>` reste au diagramme :
    une annexe seule n'est pas une séquence.

    Ces références ne passent pas par la règle des références de l'index (le type de
    document ne la déclare pas) : la règle « carto » les contrôle déjà, avec le diagramme
    (entrée orpheline, clé seule retrouvée), sans les signaler deux fois."""
    from ossie_studio.cartographie.errors import CartographieError
    from ossie_studio.cartographie.sequence import annex_sequence, parse_annex

    key = m["stem"].upper()
    try:
        sequence = annex_sequence(parse_annex(data.decode("utf-8")))
    except (CartographieError, UnicodeDecodeError):
        fields: dict[str, Any] = {"part": "annex", "readable": False}
        return IndexedFile([IndexedDocument("sequence", {"key": key}, key, fields)])
    refs = [ref for d in sequence.designations() if (ref := carto_ref(d))]
    fields = {"part": "annex", "readable": True, "detail_of": sequence.detail_of}
    document = IndexedDocument("sequence", {"key": key}, sequence.name or key, fields)
    return IndexedFile([document], [], refs)


def _documentation(m: re.Match[str], data: bytes) -> IndexedFile:
    """Un fichier d'un document de l'espace Documentation (ticket e00feca5) : le document
    `documentation` de son identité (`<répertoire>/<slug>`, son chemin sans extension).

    - Le Markdown (`part: markdown`) porte la clé `documentation:<identité>` et le titre
      (premier titre de niveau 1, le slug à défaut) : la recherche le retrouve par son
      titre. Sa nature ne se lit pas dans ce seul fichier : local sans annexe, copie de raw
      avec elle.
    - L'annexe d'une copie de raw (`part: annex`, `nature: raw_copy`) porte la liaison avec
      l'original (source et chemin). La clé reste au Markdown : une annexe seule n'est pas
      un document.
    - Un lien externe (`part: link`, `nature: link`) porte la clé, son titre et son URL.

    Le manifeste d'un répertoire, un fichier d'un autre genre ou au nom invalide ne sont
    pas des documents : indexés sans document, la règle « documentation » les signale."""
    from ossie_studio.documentation.format import split_id
    from ossie_studio.documentation.indexed import (
        PART_ANNEX,
        PART_DIRECTORY,
        PART_LINK,
        file_part,
    )

    part = file_part(m.string, data)
    if part is None or part["part"] == PART_DIRECTORY:
        return IndexedFile()
    doc_id = part["id"]
    directory, slug = split_id(doc_id)
    fields: dict[str, Any] = {
        "part": part["part"],
        "directory": directory,
        "readable": part["readable"],
    }
    name, keys = _text(part.get("title")) or slug, [doc_key("documentation", doc_id)]
    if part["part"] == PART_ANNEX:
        origin = _mapping(part.get("origin"))
        fields.update(
            nature="raw_copy",
            source=_text(origin.get("source")),
            chemin=_text(origin.get("chemin")),
        )
        keys = []
    elif part["part"] == PART_LINK:
        fields.update(nature="link", url=_text(part.get("url")))
    document = IndexedDocument("documentation", {"path": doc_id}, name, fields)
    return IndexedFile([document], keys, [])


def _theme(m: re.Match[str], data: bytes) -> IndexedFile:
    """Un fichier du répertoire d'un thème (ticket 12843b76).

    - Le manifeste (`manifest.yaml`) : le document `theme` de son slug, qu'il porte ; son
      nom est le label du thème (le slug à défaut : manifeste illisible ou sans label). Il
      cite chaque élément référencé par la clé que cet élément porte dans l'index
      (`Reference.key`) : supprimer l'élément fait revalider le manifeste. Une référence de
      type inconnu ou d'identité mal formée ne désigne rien : elle n'est pas citée.
    - Un document local (`<document>.md`) : le document `theme_document` du thème et de son
      slug, qu'il porte, avec son titre (premier titre de niveau 1, le slug à défaut).

    Ces références ne passent pas par la règle des références de l'index (le type de
    document ne la déclare pas) : la règle « themes » signale une référence cassée, par le
    service des thèmes, sans la signaler deux fois. Un autre fichier (sous-répertoire,
    autre genre, nom invalide) n'est pas un document : la règle « themes » le signale."""
    from ossie_studio.themes.indexed import PART_MANIFEST, file_part, references_of

    part = file_part(m.string, data)
    if part is None:
        return IndexedFile()
    slug = part["slug"]
    if part["part"] == PART_MANIFEST:
        references = references_of(part)
        fields: dict[str, Any] = {"readable": part["readable"], "references": len(references)}
        label = _text(part.get("label")) or slug
        refs = [r.key for r in references if r.is_valid()]
        document = IndexedDocument("theme", {"slug": slug}, label, fields)
        return IndexedFile([document], [doc_key("theme", slug)], refs)
    name = part["document"]
    title = _text(part.get("title")) or name
    fields = {"theme": slug, "readable": part["readable"]}
    document = IndexedDocument("theme_document", {"theme": slug, "document": name}, title, fields)
    return IndexedFile([document], [doc_key("theme_document", slug, name)], [])


def _definition(m: re.Match[str], data: bytes) -> IndexedFile:
    """Une définition du glossaire (`definitions/<clé>.yaml`) : le document `definition`
    de sa clé, celle du chemin (l'écran l'ouvre par elle), qu'il porte. Son nom est le
    terme ; ses champs gardent les autres noms sous lesquels on la cherche : ses synonymes
    et son mot dans chaque culture. Un fichier illisible reste le document de sa clé, nommé
    par elle (la règle des définitions le signale).

    Elle ne cite rien : ses liens vers la cartographie et les données sont contrôlés par la
    règle des définitions (`definitions.rules`), pas par celle des références de l'index.
    Le modèle et les cultures gérées (`definitions/_modele/`) ne sont pas reconnus : leur
    chemin n'est pas celui d'une clé."""
    from ossie_studio.definitions.format import DefinitionError, parse_definition

    key = m["key"]
    keys = [doc_key("definition", key)]
    try:
        definition, _invalid = parse_definition(data.decode("utf-8"))
    except (DefinitionError, UnicodeDecodeError):
        unreadable = IndexedDocument("definition", {"key": key}, key, {"readable": False})
        return IndexedFile([unreadable], keys, [])
    fields: dict[str, Any] = {
        "readable": True,
        "synonyms": list(definition.synonyms),
        "cultures": [c.term for c in definition.cultures if c.term],
    }
    document = IndexedDocument("definition", {"key": key}, definition.term or key, fields)
    return IndexedFile([document], keys, [])


def _referentiel_modele(m: re.Match[str], data: bytes) -> IndexedFile:
    name = m["name"]
    doc = _mapping(_yaml(data))
    tags = doc.get("x-tags")
    document = IndexedDocument(
        "referentiel_modele",
        {"referentiel": name},
        _text(doc.get("title")) or name,
        {"tags": [t for t in tags if isinstance(t, str)] if isinstance(tags, list) else []},
    )
    keys = [doc_key("referentiel_modele", name), doc_key("referentiel", name)]
    return IndexedFile([document], keys, [])


def _referentiel_valeurs(m: re.Match[str], data: bytes) -> IndexedFile:
    """Les valeurs d'un référentiel : leur clé dépend du modèle (un autre fichier) ; le
    fichier porte le référentiel entier, les valeurs elles-mêmes se lisent dans Git."""
    name = m["name"]
    return IndexedFile([], [doc_key("referentiel", name)], [doc_key("referentiel_modele", name)])


def _source(m: re.Match[str], data: bytes) -> IndexedFile:
    source = m["source"]
    doc = _mapping(_yaml(data))
    name = _text(doc.get("label")) or _text(doc.get("name")) or source
    documents = [
        IndexedDocument("source", {"source": source}, name, {"type": _text(doc.get("type"))}),
        IndexedDocument("regles_tri", {"source": source}, name),
    ]
    return IndexedFile(documents, [doc_key("source", source)], [])


def _schema_file(document_type: str) -> Extractor:
    def extract(m: re.Match[str], data: bytes) -> IndexedFile:
        source, name = m["source"], m["name"]
        doc = _mapping(_yaml(data) if not name.endswith(".json") else _json(data))
        title = _text(doc.get("title")) or name
        document = IndexedDocument(document_type, {"source": source, "name": name}, title)
        keys = [doc_key(document_type, source, name)]
        return IndexedFile([document], keys, [doc_key("source", source)])

    return extract


def _module_view(m: re.Match[str], data: bytes) -> IndexedFile:
    """La vue d'un module (ticket 34bfd05b), ses ancres choisies rangées hors de raw
    (`views/`, ticket 1e5b3664) : elle cite le schéma raw de son module."""
    source, key = m["source"], m["key"]
    document = IndexedDocument("vue_module", {"source": source, "module": key}, key)
    keys = [doc_key("vue_module", source, key)]
    refs = [doc_key("schema_raw", source, f"{key}.schema.yaml")]
    return IndexedFile([document], keys, refs)


def _governance(document_type: str, name_of: str) -> Extractor:
    def extract(m: re.Match[str], data: bytes) -> IndexedFile:
        doc = _mapping(_yaml(data))
        ident = _text(doc.get("id")) or m["id"]
        name = _text(doc.get(name_of)) or ident
        document = IndexedDocument(document_type, {"id": ident}, name)
        return IndexedFile([document], [doc_key(document_type, ident)], [])

    return extract


def _certification(m: re.Match[str], data: bytes) -> IndexedFile:
    doc = _mapping(_yaml(data))
    slug = _text(doc.get("slug")) or m["id"]
    document = IndexedDocument("certification", {"slug": slug}, _text(doc.get("label")) or slug)
    return IndexedFile([document], [doc_key("certification", slug)], [])


def _domain_members(
    domain: str, items: Any, document_type: str, cited: Callable[[dict[str, Any]], list[Any]]
) -> tuple[list[IndexedDocument], list[str], list[str]]:
    """Les documents nommés d'une liste de `<domaine>.domain.yaml` (relations,
    références, métriques), leurs clés, et les datasets qu'ils citent."""
    documents: list[IndexedDocument] = []
    keys: list[str] = []
    refs: list[str] = []
    for item in items if isinstance(items, list) else []:
        entry = _mapping(item)
        name = _text(entry.get("name"))
        if not name:
            continue
        documents.append(IndexedDocument(document_type, {"domain": domain, "name": name}, name))
        keys.append(doc_key(document_type, domain, name))
        refs += [doc_key("dataset", domain, _text(d)) for d in cited(entry) if _text(d)]
    return documents, keys, refs


def _domaine(m: re.Match[str], data: bytes) -> IndexedFile:
    """`<domaine>.domain.yaml` (ticket 8962ed8d) : le domaine, ses relations, ses
    références entre datasets et ses métriques (ticket 82701310), chacune citant ses
    datasets — qui vivent chacun dans son fichier."""
    domain = m["name"]
    doc = _mapping(_yaml(data))
    documents = [IndexedDocument("domaine", {"name": domain}, _text(doc.get("label")) or domain)]
    keys = [doc_key("domaine", domain)]
    refs: list[str] = []
    extensions = _mapping(doc.get("metric_extensions"))

    def ends(entry: dict[str, Any]) -> list[Any]:
        return [entry.get("from"), entry.get("to")]

    def metric_datasets(entry: dict[str, Any]) -> list[Any]:
        datasets = _mapping(extensions.get(_text(entry.get("name")))).get("datasets")
        return datasets if isinstance(datasets, list) else []

    for items, document_type, cited in (
        (doc.get("relationships"), "relation_dataset", ends),
        (doc.get("references"), "reference_dataset", ends),
        (doc.get("metrics"), "metrique_dataset", metric_datasets),
    ):
        found = _domain_members(domain, items, document_type, cited)
        documents += found[0]
        keys += found[1]
        refs += found[2]
    return IndexedFile(documents, keys, refs)


def _domain_dataset(m: re.Match[str], data: bytes) -> IndexedFile:
    """Le document Ossie d'un dataset (`.dataset.yaml` consultable, `.vdataset.yaml`
    virtuel) : son dataset, qui cite son domaine. L'extension d'un dataset
    (`.extend.yaml`) et un fichier de mise en page d'un diagramme (`.class.yaml`) ne
    sont reconnus par aucun motif : ni domaine ni dataset, aucun document."""
    domain = m["name"]
    doc = _mapping(_yaml(data))
    documents: list[IndexedDocument] = []
    keys: list[str] = []
    models = doc.get("semantic_model")
    for model in models if isinstance(models, list) else []:
        datasets = _mapping(model).get("datasets")
        for item in datasets if isinstance(datasets, list) else []:
            name = _text(_mapping(item).get("name"))
            if name:
                documents.append(IndexedDocument("dataset", {"domain": domain, "name": name}, name))
                keys.append(doc_key("dataset", domain, name))
    return IndexedFile(documents, keys, [doc_key("domaine", domain)])


_SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"
_ID = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
_SCHEMA = r"(?:\.schema\.yaml|\.schema\.json|\.json)"

# Dans l'ordre : la première reconnaissance qui correspond au chemin l'emporte.
_RECOGNIZERS: list[tuple[re.Pattern[str], Extractor]] = [
    # Types et objets : les chemins que lit `read_cartographie` (tout nom de fichier).
    (re.compile(r"^cartographie/types/(?P<slug>[^/]+)\.extend\.yaml$"), _carto_type_extend),
    (re.compile(r"^cartographie/types/(?P<slug>[^/]+)\.schema\.yaml$"), _carto_type),
    (re.compile(r"^cartographie/objets/(?P<type>[^/]+)/(?P<stem>[^/]+)\.yaml$"), _carto_objet),
    # Les fiches des producteurs de contenu (epic bc81f597) : `<objet>.<gabarit>.gab.md`.
    (re.compile(r"^cartographie/generated/[^/]+/[^/]+\.gab\.md$"), _carto_fiche),
    (re.compile(rf"^cartographie/modeles/(?P<slug>{_SLUG})\.modele\.yaml$"), _carto_modele),
    (
        re.compile(rf"^cartographie/modeles/(?P<slug>{_SLUG})\.graphique\.yaml$"),
        _single("carto_graphique", "slug", "slug"),
    ),
    (
        re.compile(rf"^cartographie/regles/(?P<slug>{_SLUG})\.rules\.yaml$"),
        _single("carto_regles", "slug", "slug"),
    ),
    (re.compile(r"^cartographie/processus/(?P<stem>[a-z0-9-]+)\.bpmn$"), _processus),
    (re.compile(r"^cartographie/decisions/(?P<stem>[a-z0-9-]+)\.dmn$"), _decision),
    (re.compile(r"^cartographie/sequences/(?P<stem>[a-z0-9-]+)\.mmd$"), _sequence),
    (
        re.compile(r"^cartographie/sequences/(?P<stem>[a-z0-9-]+)\.extend\.yaml$"),
        _sequence_annex,
    ),
    (re.compile(rf"^definitions/(?P<key>{_SLUG})\.yaml$"), _definition),
    (
        re.compile(rf"^referentiels/(?P<name>{_SLUG})/modele\.schema\.yaml$"),
        _referentiel_modele,
    ),
    (re.compile(rf"^referentiels/(?P<name>{_SLUG})/valeurs\.json$"), _referentiel_valeurs),
    (re.compile(rf"^referentiels/(?P<name>{_SLUG})/modele\.extend\.yaml$"), _referentiel_extend),
    (re.compile(rf"^sources/(?P<source>{_SLUG})/manifest\.yaml$"), _source),
    (
        re.compile(rf"^sources/(?P<source>{_SLUG})/views/(?P<key>module-{_SLUG})\.view\.yaml$"),
        _module_view,
    ),
    (
        re.compile(
            rf"^sources/(?P<source>{_SLUG})/assets/(?P<name>(?:[^/]+/)*(?![^/]*\.extend\.yaml$)[^/]+{_SCHEMA})$"
        ),
        _schema_file("schema_asset"),
    ),
    (re.compile(rf"^governance/tags/(?P<id>{_ID}(?:/{_ID})*)\.yaml$"), _governance("tag", "label")),
    (
        re.compile(rf"^governance/classifications/(?P<id>{_ID})\.yaml$"),
        _governance("classification", "label"),
    ),
    (re.compile(rf"^governance/certifications/(?P<id>{_ID})\.yaml$"), _certification),
    (
        re.compile(rf"^governance/tag-rules/(?P<id>{_ID})\.yaml$"),
        _governance("regle_tag", "label"),
    ),
    (
        re.compile(rf"^governance/classification-rules/(?P<id>{_ID})\.yaml$"),
        _governance("regle_classification", "label"),
    ),
    (
        re.compile(rf"^governance/relation-profiles/(?P<id>{_ID})\.yaml$"),
        _governance("profil_relation", "label"),
    ),
    # L'espace Documentation (ticket e00feca5) : l'identité se lit dans le chemin par la
    # règle du service (`document_of_path` : slugs, profondeur), pas par un motif recopié.
    (re.compile(r"^documentation/.+$"), _documentation),
    # Les thèmes (ticket 12843b76) : le slug du thème et celui d'un document local se
    # lisent dans le chemin par la règle du service (`themes/indexed.py`).
    (re.compile(r"^themes/.+$"), _theme),
    # Un domaine (ticket 8962ed8d) : `<domaine>.domain.yaml` et un document Ossie par
    # dataset. Un slug n'a pas de point : les deux motifs ne se recouvrent pas.
    (re.compile(rf"^domaines/(?P<name>{_SLUG})\.domain\.yaml$"), _domaine),
    (
        re.compile(rf"^domaines/(?P<name>{_SLUG})\.(?P<dataset>{_SLUG})\.v?dataset\.yaml$"),
        _domain_dataset,
    ),
]


def index_file(path: str, data: bytes) -> IndexedFile:
    """Ce que l'index retient du fichier `path` de contenu `data`."""
    found = IndexedFile()
    for pattern, extract in _RECOGNIZERS:
        match = pattern.match(path)
        if match is not None:
            found = extract(match, data)
            break
    keys = [path_key(path), *found.keys]
    refs = [r for r in dict.fromkeys(found.refs) if r not in keys]
    # Import local : les faits viennent des services des sources, qui importent
    # eux-mêmes des modules proches de l'index.
    from ossie_studio.cartographie.indexed import file_facts as carto_facts
    from ossie_studio.contrats.indexed import file_facts as contract_facts
    from ossie_studio.doc_index.names import file_facts as name_facts
    from ossie_studio.documentation.indexed import file_facts as documentation_facts
    from ossie_studio.domains.indexed import file_facts as domain_facts
    from ossie_studio.governance.files import file_facts as governance_facts
    from ossie_studio.imports.connection_citations import file_facts as import_connection_facts
    from ossie_studio.referentiels.indexed import file_facts as referentiel_facts
    from ossie_studio.sources.raw_facts import file_facts as source_facts
    from ossie_studio.themes.indexed import file_facts as theme_facts

    facts = (
        source_facts(path, data)
        or referentiel_facts(path, data)
        or domain_facts(path, data)
        or governance_facts(path, data)
        or carto_facts(path, data)
        or contract_facts(path, data)
        or documentation_facts(path, data)
        or theme_facts(path, data)
    )
    # La connexion d'API citée par une déclaration d'import (ticket 06e4a2f2), à côté des
    # faits du référentiel pour un import de référentiel. Le nom d'un fichier hors registre
    # (ticket 24e04c21), à côté du texte que l'index garde d'un contrat ou d'un préréglage.
    for beside in (import_connection_facts(path, data), name_facts(path, data)):
        if beside is not None:
            facts = {**(facts or {}), **beside}
    return IndexedFile(found.documents, list(dict.fromkeys(keys)), refs, facts)
