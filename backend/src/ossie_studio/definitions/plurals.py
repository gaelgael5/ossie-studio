"""Pluriels calculés d'une définition (ticket docflow 071aa423, epic « Définitions
d'entreprise » b4ec4298).

Gael (10 décembre 2026) : « un champ calculé humanize […] permet d'ajouter en synonyme
le pluriel du mot ». Ses réponses :

- **calculés à la lecture**, pour le terme et chaque synonyme, jamais écrits dans
  `definitions/<clé>.yaml` : corriger une règle corrige tout le glossaire ;
- **une seule implémentation** : le serveur les calcule et les rend avec la définition
  (`plurals`), l'écran les reçoit et les repère comme des synonymes
  (`glossaryMatch.ts`). Une copie des règles en TypeScript ferait diverger les deux
  repérages — c'est interdit par le ticket ;
- règles françaises ou anglaises selon la langue de la définition
  (`definitions.language`), coupées par la case `pluriels: false` ;
- ticket 85b7abe2 : chaque nom suit la langue de sa culture — le terme celle de la
  définition, un synonyme la sienne s'il en précise une, le terme d'une culture celle de
  sa culture ; une langue autre que le français et l'anglais n'a pas de pluriel calculé ;
- un mot tout en majuscules, avec plusieurs majuscules ou avec un chiffre (« CA »,
  « KPI », « B2B ») est un sigle : il n'a pas de pluriel calculé ;
- un pluriel qui serait un nom écrit d'une autre définition (terme, synonyme, terme d'une
  culture) est ignoré, sans erreur ni refus d'écriture (`glossary_plurals`) : ce n'est
  pas un nom écrit par quelqu'un, il ne participe pas à l'unicité.

Les termes des cultures et leurs pluriels (`glossary_culture_names`) sont repérés dans les
textes après les pluriels (ticket 85b7abe2, Gael : « souligne-le »).

Coût : linéaire dans la taille du glossaire, sans appel réseau ; calculé à chaque
lecture.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from itertools import pairwise

from ossie_studio.definitions.format import Definition, fold
from ossie_studio.definitions.language import (
    ENGLISH,
    FRENCH,
    definition_language,
    language_of,
    synonym_language,
)
from ossie_studio.definitions.plural_rules import english_plural, french_plural

# Ce qui suit l'une de ces prépositions reste tel quel (« bons de commande »,
# « chiffres d'affaires », « mises à jour »).
_FR_STOPS = {
    "de", "du", "des", "à", "au", "aux", "en", "pour", "sur", "par", "sans", "avec",
    "chez", "contre", "entre", "selon", "sous",
}  # fmt: skip
_FR_ELIDED_STOP = re.compile("d['\u2019\u02bc]", re.IGNORECASE)
# Article en tête et sa forme plurielle ; « les » et « des » sont déjà au pluriel.
_FR_ARTICLES = {"le": "les", "la": "les", "les": "les", "un": "des", "une": "des", "des": "des"}
_FR_ELIDED_ARTICLE = re.compile("l['\u2019\u02bc]", re.IGNORECASE)
# Les mots de liaison passent sans marque, la suite continue (« fusions et acquisitions »).
_FR_LINKS = {"et", "ou"}
# Le mot devant l'une de ces prépositions prend la marque (« bills of materials »).
_EN_STOPS = {"of", "in", "on", "for", "per", "by", "with", "to", "from", "at"}
# Un mot et sa ponctuation de bord : « (net) » se met au pluriel sur « net ».
_EDGES = re.compile(r"^(\W*)(.*?)(\W*)$", re.DOTALL)
_SPACES = re.compile(r"(\s+)")


def _is_acronym(word: str) -> bool:
    """Sigle ou abréviation, laissé tel quel (décision 6 du ticket). Plusieurs majuscules
    comptent aussi (« KPIs », « SaaS ») : leur appliquer -s ou -es donnerait « KPIses »."""
    return (
        any(c.isdigit() for c in word) or word.isupper() or sum(1 for c in word if c.isupper()) >= 2
    )


def _inflect(token: str, rule: Callable[[str], str]) -> str:
    match = _EDGES.match(token)
    if match is None:
        return token
    before, core, after = match.groups()
    if not core or _is_acronym(core):
        return token
    return before + rule(core) + after


def _keep_case(model: str, word: str) -> str:
    return word.capitalize() if model[:1].isupper() else word


def _french_article(parts: list[str]) -> tuple[list[str], int]:
    """Un article en tête prend sa forme plurielle (« La facture » → « Les factures »,
    « L'entreprise » → « Les entreprises », « une commande » → « des commandes ») ; sans
    cela, la règle des noms le traitait comme un nom (« Las factures »). Rend les parties
    et l'indice du premier mot à mettre au pluriel."""
    out = list(parts)
    first = parts[0] if parts else ""
    low = first.lower()
    if low in _FR_ARTICLES and len(parts) > 2:
        out[0] = _keep_case(first, _FR_ARTICLES[low])
        return out, 2
    elided = _FR_ELIDED_ARTICLE.match(first)
    if elided and len(first) > elided.end():
        # « L'entreprise » : un seul jeton ; l'article devient un mot à part.
        out[0:1] = [_keep_case(first, "les"), " ", first[elided.end() :]]
        return out, 2
    return out, 0


def _french(parts: list[str]) -> list[str]:
    """Le premier nom et les adjectifs qui le suivent prennent la marque, jusqu'à la
    première préposition ; un article en tête prend sa forme plurielle."""
    out, start = _french_article(parts)
    parts = list(out)
    for i in range(start, len(parts), 2):
        low = parts[i].lower()
        if low in _FR_STOPS or _FR_ELIDED_STOP.match(low):
            break
        if low not in _FR_LINKS:
            out[i] = _inflect(parts[i], french_plural)
    return out


def _english(parts: list[str]) -> list[str]:
    """Le dernier mot prend la marque, ou le mot devant la première préposition."""
    words = [i for i in range(0, len(parts), 2) if parts[i]]
    if not words:
        return parts
    target = words[-1]
    for before, current in pairwise(words):
        if parts[current].lower() in _EN_STOPS:
            target = before
            break
    out = list(parts)
    out[target] = _inflect(parts[target], english_plural)
    return out


def plural_of(text: str, language: str) -> str:
    """Le pluriel d'un terme (identique au terme quand il n'en a pas), dans cette langue.
    Les espaces et la casse sont gardés : seuls les mots qui prennent la marque changent."""
    parts = _SPACES.split(text.strip())
    inflected = _english(parts) if language == ENGLISH else _french(parts)
    return "".join(inflected)


# Les langues dont Ossie connaît les pluriels (ticket 071aa423).
PLURAL_LANGUAGES = (FRENCH, ENGLISH)


def _plurals(names: Iterable[tuple[str, str]], seen: set[str]) -> list[str]:
    """Les pluriels de ces noms (nom, langue), sans ceux déjà dans `seen` (repliés), qui
    s'enrichit ; rien pour une langue dont Ossie ne connaît pas les pluriels."""
    out: list[str] = []
    for name, language in names:
        if language not in PLURAL_LANGUAGES:
            continue
        plural = plural_of(name, language)
        if fold(plural) not in seen:
            seen.add(fold(plural))
            out.append(plural)
    return out


def definition_plurals(definition: Definition) -> tuple[str, ...]:
    """Les pluriels du terme et des synonymes, chacun dans la langue de sa culture, sans
    ceux qui redisent l'un de ses noms (« prix ») ni les doublons, comparés repliés
    (`fold`) ; rien si la case les coupe."""
    if not definition.plurals:
        return ()
    names = [(definition.term, definition_language(definition))]
    names += [(s, synonym_language(definition, s)) for s in definition.synonyms]
    return tuple(_plurals(names, {fold(n) for n, _ in names}))


def culture_names(definition: Definition) -> tuple[str, ...]:
    """Les termes des cultures (ticket 85b7abe2), puis leurs pluriels dans la langue de
    chaque culture (sauf si la case les coupe), sans redire un nom de la définition."""
    own = {fold(n) for n in (definition.term, *definition.synonyms)}
    own.update(fold(p) for p in definition_plurals(definition))
    terms: list[str] = []
    for c in definition.cultures:
        if fold(c.term) not in own:
            own.add(fold(c.term))
            terms.append(c.term)
    if not definition.plurals:
        return tuple(terms)
    names = [(c.term, language_of(c.culture)) for c in definition.cultures]
    return (*terms, *_plurals(names, own))


def _written(items: list[Definition]) -> set[str]:
    """Les noms écrits du glossaire, repliés : termes, synonymes, termes des cultures."""
    return {fold(n) for d in items for n in (d.term, *d.synonyms, *(c.term for c in d.cultures))}


def glossary_plurals(definitions: Iterable[Definition]) -> dict[str, tuple[str, ...]]:
    """Les pluriels de chaque définition, par clé, sans ceux qui seraient un nom écrit
    d'une définition du glossaire : l'autre garde son repérage (décision 7)."""
    items = list(definitions)
    taken = _written(items)
    return {d.key: tuple(p for p in definition_plurals(d) if fold(p) not in taken) for d in items}


def glossary_culture_names(definitions: Iterable[Definition]) -> dict[str, tuple[str, ...]]:
    """Les termes des cultures de chaque définition et leurs pluriels, par clé, sans les
    pluriels qui seraient un nom écrit d'une définition du glossaire."""
    items = list(definitions)
    taken = _written(items)
    out: dict[str, tuple[str, ...]] = {}
    for d in items:
        terms = {fold(c.term) for c in d.cultures}
        names = culture_names(d)
        out[d.key] = tuple(n for n in names if fold(n) in terms or fold(n) not in taken)
    return out
