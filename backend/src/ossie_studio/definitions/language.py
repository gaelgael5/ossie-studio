"""Langue d'une définition : français ou anglais (ticket docflow 071aa423, epic
« Définitions d'entreprise » b4ec4298), devenue la culture du terme (ticket 85b7abe2 :
« par défaut la culture c'est celle de l'utilisateur »). La détection ne sert plus qu'aux
définitions d'avant, qui n'ont pas de culture écrite, et à proposer une culture à l'écran
quand le terme semble d'une autre langue que celle choisie.

Gael (10 décembre 2026) : « il faut que le système détecte la langue et propose une coche
pour identifier la langue sur le terme, que l'utilisateur pourra modifier en cas
d'erreur ». La langue décide des règles de pluriel (`definitions.plurals`).

Sur deux ou trois mots, une détection ne peut être que fragile : des indices simples
(accents, mots-outils, terminaisons typiques, un petit lexique de mots anglais courants
dans un glossaire métier), comptés de part et d'autre ; **français en cas de doute**, à
égalité comme sans indice. Écarté : une bibliothèque de détection, entraînée sur des
phrases et pas plus sûre sur un terme isolé. C'est pour ça que la personne corrige, d'une
coche, et que son choix s'écrit dans le fichier (`langue`) et passe avant la détection.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ossie_studio.definitions.format import Definition

FRENCH, ENGLISH = "fr", "en"

# Un indice net (accent, mot-outil, mot du lexique) pèse plus qu'une terminaison.
_STRONG, _WEAK = 2, 1

_ACCENTS = set("àâäçéèêëîïôöùûüÿœæ")
_FRENCH_WORDS = {
    "de", "du", "des", "d", "la", "le", "les", "l", "au", "aux", "en", "pour", "et", "ou",
    "un", "une", "sur", "par", "sans", "avec", "chez", "entre", "sous",
}  # fmt: skip
_ENGLISH_WORDS = {"of", "the", "and", "for", "with", "per", "by", "to", "from", "in", "on", "at"}
# Des mots courants d'un glossaire métier anglais qui ne s'écrivent pas ainsi en français :
# sans eux, « Purchase order » n'aurait aucun indice et passerait pour du français.
_ENGLISH_LEXICON = {
    "account", "amount", "asset", "assets", "average", "bill", "billing", "booking",
    "business", "buyer", "cash", "churn", "company", "cost", "customer", "data", "deal",
    "delivery", "discount", "employee", "equity", "flow", "forecast", "goal", "gross",
    "headcount", "indicator", "inventory", "invoice", "item", "key", "lead", "liability",
    "loss", "monthly", "new", "order", "owner", "payment", "price", "purchase", "quantity",
    "rate", "refund", "report", "request", "revenue", "sales", "seller", "share",
    "shipment", "shop", "store", "supplier", "target", "team", "user", "value", "vendor",
    "warehouse", "weekly", "yearly",
}  # fmt: skip
_ENGLISH_ENDINGS = re.compile(r"(?:.{2,}ing|.+ship|.+ness|.+[^aeiouy]y|.+[^ieyhg]er|.*w.*|.*th.*)$")
_FRENCH_ENDINGS = re.compile(
    r".+(?:eaux?|eux|euse|oir|oire|aire|ique|ette|eurs?|if|ais|ois|ail|eil|ille)$"
)
_WORD = re.compile(r"[^\W\d_]+")


def _score(word: str) -> tuple[int, int]:
    """Les indices (français, anglais) d'un mot, en minuscules avec ses accents."""
    if any(c in _ACCENTS for c in word) or word in _FRENCH_WORDS:
        return _STRONG, 0
    if word in _ENGLISH_WORDS or word in _ENGLISH_LEXICON:
        return 0, _STRONG
    if _FRENCH_ENDINGS.match(word):
        return _WEAK, 0
    if _ENGLISH_ENDINGS.match(word):
        return 0, _WEAK
    return 0, 0


def detect_language(names: Iterable[str]) -> str:
    """La langue proposée pour ces noms (terme et synonymes) : anglais seulement si les
    indices anglais l'emportent, sinon français."""
    french = english = 0
    for name in names:
        for word in _WORD.findall(name.lower()):
            fr, en = _score(word)
            french += fr
            english += en
    return ENGLISH if english > french else FRENCH


def language_of(culture: str) -> str:
    """La langue d'une culture : son premier élément, en minuscules (`fr-CA` → `fr`)."""
    return culture.split("-", 1)[0].lower()


def definition_culture(definition: Definition) -> str:
    """La culture du terme (ticket 85b7abe2) : celle que la personne a choisie, sinon la
    langue détectée sur le terme et les synonymes de la même culture."""
    if definition.culture:
        return definition.culture
    own = [s for s in definition.synonyms if not definition.synonym_culture(s)]
    return detect_language((definition.term, *own))


def definition_language(definition: Definition) -> str:
    """La langue du terme : celle de sa culture."""
    return language_of(definition_culture(definition))


def synonym_language(definition: Definition, synonym: str) -> str:
    """La langue d'un synonyme : celle de sa culture, sinon celle du terme."""
    own = definition.synonym_culture(synonym)
    return language_of(own) if own else definition_language(definition)
