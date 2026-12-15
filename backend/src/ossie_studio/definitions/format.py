"""Format des définitions d'entreprise (ticket docflow 2b3be079, epic « Définitions
d'entreprise : un glossaire métier » b4ec4298).

Décisions de Gael (3 décembre 2026) :

- **une définition = une entrée de glossaire métier** : un terme, sa définition en texte
  riche (Markdown), des synonymes ou abréviations, un domaine ou une catégorie, un
  responsable ;
- **écrites comme le reste** : un fichier versionné par définition, modifié dans le
  brouillon de la personne et publié avec ses autres modifications (règle « Git source
  de vérité ») ; jamais d'enregistrement direct en base.

```
definitions/<clé>.yaml        ← chemin déduit de la clé (minuscules, chiffres, tirets)

cle: client-actif
terme: Client actif
definition: |
  Client ayant passé une commande dans les 12 derniers mois.
exemple: Un client actif reçoit la lettre d'information.   ← facultatif (ticket 85b7abe2)
synonymes:
- client en activité          ← dans la culture du terme
- terme: active client        ← dans une autre culture (ticket 85b7abe2)
  culture: en-GB
culture: fr-FR                ← culture du terme (ticket 85b7abe2 ; `langue`, ticket
                                071aa423, encore lue)
pluriels: false               ← pluriels calculés coupés (ticket 071aa423)
domaine: Ventes
responsable: Direction commerciale
objets:                       ← objets de la cartographie concernés (ticket 8b25f7c6)
- application/APP-CRM
datasets:                     ← datasets de domaine (ticket 68678a0d)
- domaine: ventes
  dataset: clients
champs:                       ← champs d'assets (ticket 68678a0d)
- source: crm
  asset: clients.schema.yaml
  champ: statut_client
cultures:                     ← le mot dans d'autres cultures (ticket 85b7abe2)
- culture: en-GB
  terme: Active customer
  definition: |
    Customer who placed an order in the last 12 months.
  exemple: Every active customer receives the newsletter.
proprietes:                   ← propriétés ajoutées par le modèle (ticket 9e8b6b9c)
  source_reglementaire: Règlement intérieur, article 4
```

**Propriétés ajoutées** (ticket 9e8b6b9c) : les valeurs des propriétés du modèle des
définitions (`definitions.values`), rangées sous `proprietes`, à part des champs fixes.
Absentes quand aucune n'est renseignée : une définition sans valeur garde ses octets.

**Unicité**, comparée sans casse ni accents (`fold`) : deux définitions n'ont pas le même
terme, et un synonyme n'est jamais le terme d'une autre définition (ni un terme le
synonyme d'une autre). Une écriture qui l'enfreindrait est refusée en nommant la
définition existante ; des fichiers modifiés à la main qui l'enfreignent sont signalés
par la validation avant publication (`definitions.rules`).

**Cultures** (ticket 85b7abe2). Une culture est un code BCP 47 (`fr-FR`, `en-GB`, `de`,
`pt-BR`), comme la culture d'un compte. Décisions de Gael :

- 14 décembre 2026 : « prévoir une déclinaison du mot dans une autre culture […] dans une
  culture tu as le mot, la définition et un exemple » (rubrique `cultures`) : le mot y est
  obligatoire, la définition (Markdown) et l'exemple facultatifs ; une culture ne paraît
  qu'une fois par définition ; le mot d'une culture est repéré dans les textes, mais ne
  compte pas dans l'unicité ;
- 15 décembre 2026 : « dans la définition ajoute la possibilité de préciser la culture.
  Dans les synonymes ajoute également la possibilité de préciser la culture. Par défaut
  la culture c'est celle de l'utilisateur » : la culture du terme (`culture`, à la place
  de la langue `fr`/`en` du ticket 071aa423) et celle d'un synonyme qui n'est pas dans la
  culture du terme ; la définition a aussi son exemple (`exemple`).

La culture d'un nom décide de ses pluriels calculés (règles françaises ou anglaises selon
sa langue, aucune pour une autre langue, `definitions.plurals`).

Écriture déterministe : même définition, mêmes octets.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.summary import excerpt
from ossie_studio.definitions.domain import DOMAIN_UNKNOWN, domain_to_write
from ossie_studio.definitions.folding import (
    fold as fold,  # réexporté : `format.fold` reste importable
)
from ossie_studio.definitions.links import (
    DataReader,
    DatasetRef,
    FieldRef,
    find_object,
    is_object_ref,
    parse_datasets,
    parse_fields,
)
from ossie_studio.definitions.values import (
    VALUES_KEY,
    ModelUnreadable,
    cleaned_values,
    read_model,
    value_problems,
)
from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.referentiels.model import dump_model
from ossie_studio.slugs import is_valid_slug
from ossie_studio.tree_guard import crosses_link, is_plain_dir, is_plain_file, read_plain_text

DEFINITIONS_DIR = "definitions"
SUFFIX = ".yaml"


# --- Comparaison des termes ------------------------------------------------------------------


# `fold` vit dans `folding` (sans dépendance) et reste importable d'ici.


# --- Cultures --------------------------------------------------------------------------------

# Un code de culture BCP 47 : la langue (2 ou 3 lettres), une écriture facultative
# (4 lettres) et une région facultative (2 lettres ou 3 chiffres). Lu sans tenir compte
# de la casse, écrit sous sa forme usuelle (`en-GB`, `zh-Hant-TW`).
_CULTURE = re.compile(r"([a-z]{2,3})(?:-([a-z]{4}))?(?:-([a-z]{2}|[0-9]{3}))?")


def culture_code(raw: str) -> str | None:
    """La forme usuelle d'un code de culture (`EN-gb` → `en-GB`), ou None s'il n'en est
    pas un."""
    match = _CULTURE.fullmatch(raw.strip().lower())
    if match is None:
        return None
    language, script, region = match.groups()
    parts = (language, script and script.title(), region and region.upper())
    return "-".join(p for p in parts if p)


@dataclass(frozen=True)
class Culture:
    """La définition dans une autre culture : son code, le mot, sa définition (Markdown)
    et un exemple d'emploi."""

    culture: str
    term: str
    text: str = ""
    example: str = ""

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"culture": self.culture, "terme": self.term}
        if self.text:
            out["definition"] = self.text
        if self.example:
            out["exemple"] = self.example
        return out


# --- Modèle ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Definition:
    key: str
    term: str
    text: str
    synonyms: tuple[str, ...] = ()
    domain: str = ""
    owner: str = ""
    # Objets de la cartographie concernés, `type/CLÉ` (ticket 8b25f7c6).
    objects: tuple[str, ...] = ()
    # Datasets de domaine et champs d'assets (ticket 68678a0d).
    datasets: tuple[DatasetRef, ...] = ()
    fields: tuple[FieldRef, ...] = ()
    # Ticket 85b7abe2 : la culture du terme (code BCP 47), choisie dans la fiche — par
    # défaut celle de la personne qui crée la définition. Vide tant que rien n'est choisi
    # (définition d'avant) : la langue détectée s'applique (`definitions.language`), et un
    # synonyme ajouté plus tard peut encore la faire changer.
    culture: str = ""
    # Faux : la case « pas de pluriel » est cochée (terme invariable, sigle).
    plurals: bool = True
    # Le mot dans d'autres cultures, dans l'ordre où la personne les a ajoutées.
    cultures: tuple[Culture, ...] = ()
    # Les synonymes qui ne sont pas dans la culture du terme : (synonyme, culture), dans
    # l'ordre des synonymes. Un synonyme absent d'ici est dans la culture du terme.
    synonym_cultures: tuple[tuple[str, str], ...] = ()
    # Un exemple d'emploi du terme, en texte libre.
    example: str = ""
    # Les valeurs des propriétés ajoutées par le modèle (ticket 9e8b6b9c). Hors du
    # hachage : une valeur peut être une liste ou un objet.
    properties: dict[str, Any] = field(default_factory=dict, hash=False)

    def synonym_culture(self, synonym: str) -> str:
        """La culture précisée d'un synonyme ; vide : celle du terme."""
        target = fold(synonym)
        return next((c for s, c in self.synonym_cultures if fold(s) == target), "")

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"cle": self.key, "terme": self.term, "definition": self.text}
        if self.example:
            out["exemple"] = self.example
        if self.synonyms:
            out["synonymes"] = [self._synonym_item(s) for s in self.synonyms]
        # Écrites seulement quand elles s'écartent du défaut (ticket 071aa423) : une
        # définition d'avant reste identique octet pour octet. Les pluriels calculés ne
        # s'écrivent jamais — corriger une règle corrige tout le glossaire sans réécrire
        # les fichiers.
        if self.culture:
            out["culture"] = self.culture
        if not self.plurals:
            out["pluriels"] = False
        if self.domain:
            out["domaine"] = self.domain
        if self.owner:
            out["responsable"] = self.owner
        if self.objects:
            out["objets"] = list(self.objects)
        if self.datasets:
            out["datasets"] = [d.mapping() for d in self.datasets]
        if self.fields:
            out["champs"] = [f.mapping() for f in self.fields]
        if self.cultures:
            out["cultures"] = [c.mapping() for c in self.cultures]
        # En dernier, et seulement s'il y en a (ticket 9e8b6b9c) : une définition sans
        # valeur reste identique octet pour octet à celle d'avant le modèle.
        values = cleaned_values(self.properties)
        if values:
            out[VALUES_KEY] = values
        return out

    def _synonym_item(self, synonym: str) -> str | dict[str, str]:
        """Un synonyme dans le fichier : son texte, ou son texte et sa culture quand elle
        n'est pas celle du terme."""
        culture = self.synonym_culture(synonym)
        return {"terme": synonym, "culture": culture} if culture else synonym

    def matches(self, needle: str) -> bool:
        """`needle` (déjà passé par `fold`) se trouve dans le terme, un synonyme, le
        texte ou l'exemple de la définition, ou le mot, la définition ou l'exemple d'une
        culture."""
        cultures = (t for c in self.cultures for t in (c.term, c.text, c.example))
        names = (self.term, *self.synonyms, self.text, self.example, *cultures)
        return any(needle in fold(t) for t in names)


@dataclass(frozen=True)
class DefinitionProblem:
    """Un problème d'une définition : le fichier en cause, un code stable et ses
    arguments (clé, terme en conflit, définition existante…), traduits par l'écran."""

    path: str
    code: str
    args: dict[str, str] = field(default_factory=dict)

    def payload(self) -> dict[str, object]:
        return {"path": self.path, "code": self.code, "args": dict(self.args)}


class DefinitionError(Exception):
    """Une écriture refusée, ou un fichier illisible : un code stable et ses arguments."""

    def __init__(self, code: str, **args: str) -> None:
        super().__init__(code)
        self.code = code
        self.args_dict = args


# --- Chemins (toujours déduits de la clé, jamais choisis) --------------------------------


def is_valid_key(key: str) -> bool:
    return is_valid_slug(key)


def definition_path(key: str) -> str:
    return f"{DEFINITIONS_DIR}/{key}{SUFFIX}"


def definition_files(root: Path) -> list[str]:
    """Les fichiers de définition de l'espace (`definitions/*.yaml`), triés. Règle de
    sécurité (ticket 15e80eea) : aucun lien symbolique du dépôt n'est suivi
    (`tree_guard`) — ni le dossier, ni un fichier : un lien désigne un fichier du
    serveur, que le glossaire afficherait."""
    base = root / DEFINITIONS_DIR
    if not is_plain_dir(root, base):
        return []
    return sorted(
        f"{DEFINITIONS_DIR}/{f.name}"
        for f in base.iterdir()
        if f.is_file() and not f.is_symlink() and f.name.endswith(SUFFIX)
    )


def _stem(path: str) -> str:
    return path.rsplit("/", 1)[-1][: -len(SUFFIX)]


# --- Lecture d'un fichier --------------------------------------------------------------------


def _text(value: Any) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    return str(value)


def _texts(raw: Any) -> tuple[tuple[str, ...], bool]:
    """Une liste de textes (vides écartés), et vrai si c'en est bien une (absente compris)."""
    items: list[Any] = raw if isinstance(raw, list) else []
    ok = raw is None or (
        isinstance(raw, list) and all(not isinstance(s, (dict, list)) for s in items)
    )
    return tuple(s for s in (_text(i).strip() for i in items) if s), ok


SYNONYMS_INVALID = "definition_synonyms_invalid"
OBJECTS_INVALID = "definition_objects_invalid"
DATASETS_INVALID = "definition_datasets_invalid"
FIELDS_INVALID = "definition_fields_invalid"
LANGUAGE_INVALID = "definition_language_invalid"
PLURALS_INVALID = "definition_plurals_invalid"
CULTURES_INVALID = "definition_cultures_invalid"
CULTURE_INVALID = "definition_culture_invalid"
CULTURE_TERM_MISSING = "definition_culture_term_missing"
CULTURE_DUPLICATE = "definition_culture_duplicate"
PROPERTIES_INVALID = "definition_properties_invalid"


def _culture(raw: Any) -> tuple[str, bool]:
    """La culture enregistrée du terme (vide : non choisie), et faux si la valeur n'en
    est pas une. Une ancienne `langue` (`fr`, `en`, ticket 071aa423) est une culture."""
    if raw is None:
        return "", True
    code = culture_code(raw) if isinstance(raw, str) else None
    return (code, True) if code else ("", False)


def _synonyms(raw: Any) -> tuple[tuple[str, ...], tuple[tuple[str, str], ...], bool]:
    """Les synonymes lus, la culture de ceux qui en précisent une, et faux si la rubrique
    est mal formée : pas une liste, un élément qui n'est ni un texte ni un terme avec sa
    culture, une culture invalide (le synonyme est gardé, dans la culture du terme)."""
    if raw is None:
        return (), (), True
    if not isinstance(raw, list):
        return (), (), False
    names: list[str] = []
    cultures: list[tuple[str, str]] = []
    ok = True
    for item in raw:
        if isinstance(item, list):
            ok = False
            continue
        if not isinstance(item, dict):
            name = _text(item).strip()
            if name:
                names.append(name)
            continue
        term, culture = item.get("terme"), item.get("culture")
        name = "" if isinstance(term, (dict, list)) else _text(term).strip()
        if not name:
            ok = False
            continue
        names.append(name)
        if culture is None:
            continue
        code = culture_code(culture) if isinstance(culture, str) else None
        if code is None:
            ok = False
            continue
        cultures.append((name, code))
    return tuple(names), tuple(cultures), ok


def _plurals_flag(raw: Any) -> tuple[bool, bool]:
    """La case des pluriels (absente : calculés), et faux si ce n'est pas un booléen YAML.
    Strict : `0` ou `"non"` ne sont pas lus comme faux, la validation les signale."""
    if raw is None:
        return True, True
    return (raw, True) if isinstance(raw, bool) else (True, False)


def _cultures(raw: Any) -> tuple[tuple[Culture, ...], bool]:
    """Les cultures lues, et faux si la rubrique est mal formée : pas une liste d'objets,
    un texte qui n'en est pas un, un code de culture invalide, un mot vide, une culture en
    double. Seules les cultures bien formées sont gardées, la première d'un code en double."""
    if raw is None:
        return (), True
    if not isinstance(raw, list):
        return (), False
    out: list[Culture] = []
    seen: set[str] = set()
    ok = True
    for item in raw:
        values = item if isinstance(item, dict) else {}
        texts = [values.get(k) for k in ("culture", "terme", "definition", "exemple")]
        if not isinstance(item, dict) or any(isinstance(v, (dict, list)) for v in texts):
            ok = False
            continue
        code = culture_code(_text(values.get("culture")))
        term = _text(values.get("terme")).strip()
        if code is None or not term or code.lower() in seen:
            ok = False
            continue
        seen.add(code.lower())
        text = _text(values.get("definition"))
        out.append(
            Culture(code, term, text if text.strip() else "", _text(values.get("exemple")).strip())
        )
    return tuple(out), ok


def parse_definition(text: str) -> tuple[Definition, tuple[str, ...]]:
    """La définition d'un fichier, lue sans la contrôler, et les codes des rubriques mal
    formées (synonymes ou objets qui ne sont pas une liste de textes, objet qui n'est pas
    un `type/CLÉ`, dataset ou champ incomplet ou mal désigné). Lève DefinitionError
    « definition_unreadable » pour un YAML illisible ou qui n'est pas un objet."""
    # Sans conversion implicite des dates (`load_schema`) : une propriété ajoutée
    # « Date de validation » écrite à la main `2026-12-15` reste un texte, comme le veut
    # son modèle (`format: date`), au lieu d'un objet date que l'écran ne recevrait pas.
    try:
        data = load_schema(text)
    except SchemaReadError as exc:
        raise DefinitionError("definition_unreadable", detail=str(exc)) from None
    if not isinstance(data, dict):
        raise DefinitionError("definition_unreadable", detail="objet attendu")
    synonyms, synonym_cultures, synonyms_ok = _synonyms(data.get("synonymes"))
    objects, objects_ok = _texts(data.get("objets"))
    invalid: list[str] = []
    if not synonyms_ok:
        invalid.append(SYNONYMS_INVALID)
    if not objects_ok or not all(is_object_ref(o) for o in objects):
        invalid.append(OBJECTS_INVALID)
    datasets, datasets_ok = parse_datasets(data.get("datasets"))
    if not datasets_ok:
        invalid.append(DATASETS_INVALID)
    fields, fields_ok = parse_fields(data.get("champs"))
    if not fields_ok:
        invalid.append(FIELDS_INVALID)
    # Une valeur invalide écrite à la main est lue comme absente (langue détectée,
    # pluriels calculés) et signalée par la validation avant publication.
    # La clé `langue` (ticket 071aa423) est lue quand `culture` est absente.
    culture, culture_ok = _culture(data["culture"] if "culture" in data else data.get("langue"))
    if not culture_ok:
        invalid.append(LANGUAGE_INVALID)
    plurals, plurals_ok = _plurals_flag(data.get("pluriels"))
    if not plurals_ok:
        invalid.append(PLURALS_INVALID)
    cultures, cultures_ok = _cultures(data.get("cultures"))
    if not cultures_ok:
        invalid.append(CULTURES_INVALID)
    # Une rubrique `proprietes` qui n'est pas un objet est lue comme vide et signalée.
    raw_values = data.get(VALUES_KEY)
    if raw_values is not None and not isinstance(raw_values, dict):
        invalid.append(PROPERTIES_INVALID)
    definition = Definition(
        key=_text(data.get("cle")),
        term=_text(data.get("terme")).strip(),
        text=_text(data.get("definition")),
        synonyms=synonyms,
        domain=_text(data.get("domaine")).strip(),
        owner=_text(data.get("responsable")).strip(),
        objects=objects,
        datasets=datasets,
        fields=fields,
        culture=culture,
        plurals=plurals,
        cultures=cultures,
        synonym_cultures=synonym_cultures,
        example=_text(data.get("exemple")).strip(),
        properties=dict(raw_values) if isinstance(raw_values, dict) else {},
    )
    return definition, tuple(invalid)


def dump_definition(definition: Definition) -> str:
    """Le fichier d'une définition : même définition, mêmes octets."""
    return dump_model(definition.mapping())


def check_definition(
    definition: Definition, path: str, invalid: tuple[str, ...] = ()
) -> list[DefinitionProblem]:
    """Les problèmes d'une définition seule (clé, chemin, terme, texte, rubriques mal
    formées) ; ceux qui dépendent des autres définitions sont vus par `read_definitions`,
    les objets disparus par la règle de publication (`definitions.rules`)."""
    args = {"key": definition.key or _stem(path)}
    out: list[DefinitionProblem] = []
    if not is_valid_key(definition.key):
        out.append(DefinitionProblem(path, "definition_key_invalid", args))
    elif path != definition_path(definition.key):
        out.append(DefinitionProblem(path, "definition_path_mismatch", args))
    if not definition.term:
        out.append(DefinitionProblem(path, "definition_term_missing", args))
    if not definition.text.strip():
        out.append(DefinitionProblem(path, "definition_text_missing", args))
    out.extend(DefinitionProblem(path, code, args) for code in invalid)
    return out


# --- Unicité ---------------------------------------------------------------------------------

TERM_DUPLICATE = "definition_term_duplicate"
TERM_IS_SYNONYM = "definition_term_is_synonym"
SYNONYM_IS_TERM = "definition_synonym_is_term"


@dataclass(frozen=True)
class Conflict:
    """Un nom de la définition (son terme ou un synonyme) qui heurte une autre définition."""

    code: str
    name: str
    other: Definition

    def args(self, key: str) -> dict[str, str]:
        return {
            "key": key,
            "name": self.name,
            "other": self.other.term,
            "other_key": self.other.key,
        }


def conflicts(definition: Definition, others: list[Definition]) -> list[Conflict]:
    """Ce que `definition` heurte parmi `others` (elle-même exclue, par sa clé) : même
    terme, terme qui est le synonyme d'une autre, synonyme qui est le terme d'une autre."""
    term = fold(definition.term)
    out: list[Conflict] = []
    for other in others:
        if other.key == definition.key:
            continue
        other_term = fold(other.term)
        if term and term == other_term:
            out.append(Conflict(TERM_DUPLICATE, definition.term, other))
        elif term and term in {fold(s) for s in other.synonyms}:
            out.append(Conflict(TERM_IS_SYNONYM, definition.term, other))
        for synonym in definition.synonyms:
            if other_term and fold(synonym) == other_term:
                out.append(Conflict(SYNONYM_IS_TERM, synonym, other))
    return out


class _Names:
    """Les définitions par terme et par synonyme repliés : `conflicts` ne compare une
    définition qu'à celles qui portent l'un de ses noms (ticket c56a976a : un glossaire
    de 1 000 termes demandait une trentaine de secondes, chaque définition repliant
    toutes les autres). Mêmes conflits, dans le même ordre."""

    def __init__(self, definitions: list[Definition]) -> None:
        self.definitions = definitions
        self.by_term: dict[str, list[int]] = {}
        self.by_synonym: dict[str, list[int]] = {}
        for i, definition in enumerate(definitions):
            self.by_term.setdefault(fold(definition.term), []).append(i)
            for synonym in definition.synonyms:
                self.by_synonym.setdefault(fold(synonym), []).append(i)

    def conflicts(self, definition: Definition) -> list[Conflict]:
        term = fold(definition.term)
        near = set(self.by_term.get(term, ())) | set(self.by_synonym.get(term, ()))
        for synonym in definition.synonyms:
            near.update(self.by_term.get(fold(synonym), ()))
        return conflicts(definition, [self.definitions[i] for i in sorted(near)])


# --- Lecture de l'espace ---------------------------------------------------------------------


@dataclass
class Glossary:
    """Les définitions lues (triées par terme), leur fichier et les problèmes vus."""

    definitions: list[Definition] = field(default_factory=list)
    paths: dict[str, str] = field(default_factory=dict)
    problems: list[DefinitionProblem] = field(default_factory=list)

    def get(self, key: str) -> Definition | None:
        return next((d for d in self.definitions if d.key == key), None)

    def problems_of(self, key: str) -> list[DefinitionProblem]:
        path = self.paths.get(key)
        return [p for p in self.problems if p.path == path]


def sort_key(definition: Definition) -> tuple[str, str]:
    return fold(definition.term), definition.key


def read_definitions(root: Path) -> Glossary:
    """Lit les définitions de l'espace et les contrôle ; un fichier illisible est signalé,
    les autres définitions restent lues."""
    out = Glossary()
    model = _model_for_reading(root)
    for path in definition_files(root):
        try:
            definition, invalid = parse_definition(read_plain_text(root, root / path))
        except (OSError, UnicodeDecodeError) as exc:
            out.problems.append(
                DefinitionProblem(
                    path, "definition_unreadable", {"key": _stem(path), "detail": str(exc)}
                )
            )
            continue
        except DefinitionError as exc:
            out.problems.append(
                DefinitionProblem(path, exc.code, {"key": _stem(path), **exc.args_dict})
            )
            continue
        out.problems.extend(check_definition(definition, path, invalid))
        # Ticket 9e8b6b9c : une valeur modifiée à la main hors du modèle est signalée
        # (erreur de la validation avant publication), la définition reste lue.
        if model is not None:
            out.problems.extend(
                DefinitionProblem(path, p.code, {"key": definition.key, "property": p.property,
                                                 "detail": p.detail})
                for p in value_problems(model, definition.properties)
            )  # fmt: skip
        if definition.key in out.paths:
            out.problems.append(
                DefinitionProblem(path, "definition_key_duplicate", {"key": definition.key})
            )
            continue
        out.paths[definition.key] = path
        out.definitions.append(definition)
    names = _Names(out.definitions)
    for definition in out.definitions:
        path = out.paths[definition.key]
        for conflict in names.conflicts(definition):
            out.problems.append(
                DefinitionProblem(path, conflict.code, conflict.args(definition.key))
            )
    out.definitions.sort(key=sort_key)
    return out


def _model_for_reading(root: Path) -> dict[str, Any] | None:
    """Le modèle contre lequel contrôler les valeurs lues ; None : aucun contrôle. Un
    modèle illisible ne rend pas le glossaire illisible : la règle de publication le
    signale (`definitions.rules`), et les valeurs ne sont pas contrôlées contre un
    modèle qu'on ne connaît pas."""
    try:
        model = read_model(root)
    except ModelUnreadable:
        return None
    # Sans modèle, une valeur écrite reste contrôlée : elle n'a aucune propriété où aller.
    return model if model is not None else {}


def read_definition(root: Path, key: str) -> Definition | None:
    """La définition de clé `key`, ou None. Lève DefinitionError pour un fichier illisible."""
    target = root / definition_path(key)
    # Lue par sa clé, sans passer par `definition_files` : même règle, un lien
    # symbolique n'est pas une définition (ticket 15e80eea).
    if not is_valid_key(key) or not is_plain_file(root, target):
        return None
    try:
        text = read_plain_text(root, target)
    except (OSError, UnicodeDecodeError) as exc:
        raise DefinitionError("definition_unreadable", key=key, detail=str(exc)) from None
    return parse_definition(text)[0]


def summary_excerpt(definition: Definition) -> str:
    """Le début du texte de la définition, sans la syntaxe Markdown courante."""
    return excerpt(definition.text)


# --- Écritures (déterministes, dans la copie de travail du brouillon) ---------------------


def _cleaned(definition: Definition) -> Definition:
    """Les espaces en bord retirés ; les synonymes vides, en double ou égaux au terme
    écartés (comparés sans casse ni accents) ; les objets, datasets et champs vides ou en
    double écartés. Les codes de culture prennent leur forme usuelle quand ils en sont
    (un code invalide est gardé tel quel, `save_definition` le refuse) ; la culture d'un
    synonyme égale à celle du terme n'est pas gardée : il suit celle du terme."""
    culture = culture_code(definition.culture) or definition.culture.strip()
    term = definition.term.strip()
    seen = {fold(term)}
    synonyms: list[str] = []
    for synonym in definition.synonyms:
        text = synonym.strip()
        if text and fold(text) not in seen:
            seen.add(fold(text))
            synonyms.append(text)
    synonym_cultures: list[tuple[str, str]] = []
    for synonym in synonyms:
        own = definition.synonym_culture(synonym).strip()
        own = culture_code(own) or own
        if own and own.lower() != culture.lower():
            synonym_cultures.append((synonym, own))
    text = definition.text if definition.text.strip() else ""
    objects = tuple(dict.fromkeys(o.strip() for o in definition.objects if o.strip()))
    datasets = tuple(
        dict.fromkeys(
            DatasetRef(d.domain.strip(), d.dataset.strip())
            for d in definition.datasets
            if d.domain.strip() or d.dataset.strip()
        )
    )
    fields = tuple(
        dict.fromkeys(
            FieldRef(f.source.strip(), f.asset.strip(), f.field.strip())
            for f in definition.fields
            if f.source.strip() or f.asset.strip() or f.field.strip()
        )
    )
    # Une culture sans rien de saisi est écartée ; le code prend sa forme usuelle quand
    # il en est un (un code invalide est gardé tel quel, `save_definition` le refuse).
    cultures = tuple(
        Culture(
            culture_code(c.culture) or c.culture.strip(),
            c.term.strip(),
            c.text if c.text.strip() else "",
            c.example.strip(),
        )
        for c in definition.cultures
        if c.culture.strip() or c.term.strip() or c.text.strip() or c.example.strip()
    )
    return replace(
        definition,
        key=definition.key.strip(),
        term=term,
        text=text,
        synonyms=tuple(synonyms),
        domain=definition.domain.strip(),
        owner=definition.owner.strip(),
        objects=objects,
        datasets=datasets,
        fields=fields,
        culture=culture,
        cultures=cultures,
        synonym_cultures=tuple(synonym_cultures),
        example=definition.example.strip(),
        properties=cleaned_values(definition.properties),
    )


def _check_cultures(definition: Definition) -> None:
    """La culture du terme et celles des synonymes sont des codes valides ; chaque culture
    de la rubrique `cultures` a un code valide, un mot, et ne paraît qu'une fois."""
    if definition.culture and culture_code(definition.culture) is None:
        raise DefinitionError(LANGUAGE_INVALID, key=definition.key, value=definition.culture)
    for _, culture in definition.synonym_cultures:
        if culture_code(culture) is None:
            raise DefinitionError(CULTURE_INVALID, key=definition.key, culture=culture)
    seen: set[str] = set()
    for c in definition.cultures:
        args = {"key": definition.key, "culture": c.culture}
        if culture_code(c.culture) is None:
            raise DefinitionError(CULTURE_INVALID, **args)
        if not c.term:
            raise DefinitionError(CULTURE_TERM_MISSING, **args)
        if c.culture.lower() in seen:
            raise DefinitionError(CULTURE_DUPLICATE, **args)
        seen.add(c.culture.lower())


def _check_values(root: Path, definition: Definition) -> None:
    """Les valeurs des propriétés ajoutées suivent le modèle ; la première qui ne le suit
    pas est refusée, nommée. Un modèle illisible refuse toute valeur (on ne sait pas ce
    qu'il permet) mais pas une définition sans valeur : le glossaire reste modifiable
    pendant qu'on répare le modèle."""
    try:
        model = read_model(root)
    except ModelUnreadable as exc:
        if not definition.properties:
            return
        raise DefinitionError("definitions_model_unreadable", detail=exc.detail) from None
    problems = value_problems(model or {}, definition.properties)
    if problems:
        first = problems[0]
        raise DefinitionError(
            first.code, key=definition.key, property=first.property, detail=first.detail
        )


def _refuse_unseen(reads: bool) -> None:
    """Ticket 518727da : sans le droit de lire le périmètre de la cible, un lien ajouté est
    refusé avant de regarder si elle existe. La fiche cache déjà nom et existence de ces
    cibles (`found: null`) ; un « inconnu » ou un 200 selon la cible les rendrait par essais.
    Écarté : accepter sans vérifier (liens cassés invisibles pour leur auteur)."""
    if not reads:
        raise DefinitionError("forbidden")


def _check_data(
    root: Path, definition: Definition, before: Definition | None, *, reads: bool = True
) -> None:
    """Les datasets et champs cités sont bien désignés ; ceux qu'on ajoute existent (un
    lien déjà présent et disparu depuis reste permis). `reads` : la personne lit les
    données (`curation:read`) ; sinon elle n'ajoute aucun lien, elle garde ou retire."""
    key = definition.key
    reader = DataReader(root)
    kept_datasets = set(before.datasets) if before is not None else set()
    for d in definition.datasets:
        if not d.is_valid():
            raise DefinitionError(
                "definition_dataset_invalid", key=key, domain=d.domain, dataset=d.dataset
            )
        if d in kept_datasets:
            continue
        _refuse_unseen(reads)
        if not reader.has_dataset(d):
            raise DefinitionError(
                "definition_dataset_unknown", key=key, domain=d.domain, dataset=d.dataset
            )
    kept_fields = set(before.fields) if before is not None else set()
    for f in definition.fields:
        args = {"key": key, "source": f.source, "asset": f.asset, "field": f.field}
        if not f.is_valid():
            raise DefinitionError("definition_field_invalid", **args)
        if f in kept_fields:
            continue
        _refuse_unseen(reads)
        if not reader.has_field(f):
            raise DefinitionError("definition_field_unknown", **args)


def save_definition(
    root: Path,
    definition: Definition,
    *,
    create: bool,
    # Vrai par défaut : les écritures sans personne derrière (tests, outils) gardent leur
    # contrôle d'existence. Toute route ou primitive au nom d'une personne passe ses droits.
    reads_objects: bool = True,
    reads_data: bool = True,
    keep_properties: bool = False,
) -> Definition:
    """Écrit le fichier d'une définition et rend la définition écrite. Refuse
    (DefinitionError, rien d'écrit) une clé invalide, déjà prise à la création ou
    introuvable à la modification, un terme ou un texte vides, un terme ou un synonyme qui
    heurte une autre définition (le refus la nomme), un objet qui n'est pas un `type/CLÉ`,
    un dataset ou un champ mal désigné, un lien qu'on ajoute vers une cible qui n'existe
    pas, ou une culture au code invalide, sans mot ou en double. Un lien déjà présent
    dont la cible a disparu depuis reste (la validation l'avertit) : la définition
    s'enregistre quand même.

    `reads_objects` / `reads_data` : la personne lit la cartographie / les données. Sans
    ce droit, ajouter un lien vers ce périmètre est refusé (`forbidden`), que la cible
    existe ou non ; garder ou retirer un lien reste permis.

    `keep_properties` (ticket 9e8b6b9c) : l'appelant n'a pas transmis les valeurs des
    propriétés ajoutées ; celles du fichier sont gardées. Une valeur hors du modèle est
    refusée (`definition_property_*`), comme à la validation avant publication."""
    definition = _cleaned(definition)
    key = definition.key
    if not is_valid_key(key):
        raise DefinitionError("definition_key_invalid", key=key)
    # Jamais à travers un lien symbolique du dépôt (ticket 15e80eea) : le fichier ou
    # `definitions/` liés feraient écrire dans un dossier du serveur. Refusé d'emblée,
    # sans dire si la cible du lien existe.
    if crosses_link(root, root / definition_path(key)):
        raise DefinitionError("draft_path_invalid", key=key)
    found = read_definitions(root)
    exists = (root / definition_path(key)).is_file()
    if create and (exists or found.get(key) is not None):
        raise DefinitionError("definition_key_duplicate", key=key)
    if not create and not exists:
        raise DefinitionError("definition_not_found", key=key)
    if not definition.term:
        raise DefinitionError("definition_term_missing", key=key)
    if not definition.text:
        raise DefinitionError("definition_text_missing", key=key)
    # Ticket 071aa423 : mêmes refus que la validation avant publication.
    if not isinstance(definition.plurals, bool):
        raise DefinitionError(PLURALS_INVALID, key=key)
    _check_cultures(definition)
    clash = conflicts(definition, found.definitions)
    if clash:
        raise DefinitionError(clash[0].code, **clash[0].args(key))
    before = found.get(key)
    # Ticket 16148981 : le domaine est un domaine de la cartographie, rangé par son slug ;
    # une valeur inconnue déjà rangée reste, une valeur inconnue nouvelle est refusée.
    stored = before.domain if before is not None and not create else ""
    domain = domain_to_write(definition.domain, stored, _carto_domain_labels(root))
    if domain is None:
        raise DefinitionError(DOMAIN_UNKNOWN, key=key, domain=definition.domain)
    definition = replace(definition, domain=domain)
    # Gael, 15/12/2026, critère du ticket 9e8b6b9c : « Écrire une définition sans les
    # propriétés ajoutées ne les efface pas ». Garder plutôt que vider : un écrivain
    # d'avant le modèle (outil, autre écran) ne connaît pas ces propriétés.
    if keep_properties and before is not None and not create:
        definition = replace(definition, properties=dict(before.properties))
    _check_values(root, definition)
    kept = set(before.objects) if before is not None and not create else set()
    for ref in definition.objects:
        if not is_object_ref(ref):
            raise DefinitionError("definition_object_invalid", key=key, ref=ref)
        if ref in kept:
            continue
        _refuse_unseen(reads_objects)
        if find_object(root, ref) is None:
            raise DefinitionError("definition_object_unknown", key=key, ref=ref)
    _check_data(root, definition, before if not create else None, reads=reads_data)
    target = root / definition_path(key)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(dump_definition(definition), encoding="utf-8")
    return definition


def _carto_domain_labels(root: Path) -> dict[str, str]:
    """Le libellé des domaines de la cartographie, par slug (ticket 16148981)."""
    # Import tardif : `cartographie.domains` passe par `themes.format`, qui importe ce module.
    from ossie_studio.cartographie.domains import domain_labels

    return domain_labels(root)


def delete_definition(root: Path, key: str) -> None:
    """Supprime le fichier de la définition (marqué supprimé dans le brouillon)."""
    target = root / definition_path(key)
    if not is_valid_key(key) or not is_plain_file(root, target):
        raise DefinitionError("definition_not_found", key=key)
    target.unlink()
