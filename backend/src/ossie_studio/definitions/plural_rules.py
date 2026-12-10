"""Le pluriel d'un mot, en français et en anglais (ticket docflow 071aa423) : les règles
du ticket, appliquées à un mot en minuscules ou commençant par une majuscule. Les sigles
et la place du mot dans un terme de plusieurs mots sont l'affaire de
`definitions.plurals`.

Règles maison plutôt qu'une bibliothèque : `inflect` (anglais seulement) aurait été une
dépendance de plus pour la moitié du besoin, et le français n'a pas d'équivalent sûr et
maintenu. Un oubli se corrige en ajoutant la forme en synonyme, ou en complétant ces
listes : le glossaire entier en profite à la lecture suivante, sans réécrire un fichier.
"""

from __future__ import annotations

# --- Français --------------------------------------------------------------------------------

_FR_IRREGULAR = {"œil": "yeux", "oeil": "yeux", "ciel": "cieux"}
_FR_AL_S = {
    "bal", "cal", "carnaval", "cérémonial", "chacal", "festival", "narval", "pal", "récital",
    "régal", "val", "étal", "banal", "bancal", "fatal", "natal", "naval",
}  # fmt: skip
_FR_AIL_AUX = {"bail", "corail", "émail", "soupirail", "travail", "vantail", "vitrail"}
_FR_AU_EU_S = {"landau", "sarrau", "bleu", "pneu", "émeu"}
_FR_OU_X = {"bijou", "caillou", "chou", "genou", "hibou", "joujou", "pou"}


def _cased(word: str, plural: str) -> str:
    """Une forme irrégulière avec la majuscule initiale du mot d'origine."""
    return plural[:1].upper() + plural[1:] if word[:1].isupper() else plural


def french_plural(word: str) -> str:
    low = word.lower()
    if low in _FR_IRREGULAR:
        return _cased(word, _FR_IRREGULAR[low])
    if low.endswith(("s", "x", "z")):
        return word
    if low.endswith("al"):
        return word + "s" if low in _FR_AL_S else word[:-2] + "aux"
    if low.endswith("ail"):
        return word[:-3] + "aux" if low in _FR_AIL_AUX else word + "s"
    if low.endswith(("au", "eu")):
        return word + "s" if low in _FR_AU_EU_S else word + "x"
    if low.endswith("ou"):
        return word + "x" if low in _FR_OU_X else word + "s"
    return word + "s"


# --- Anglais ---------------------------------------------------------------------------------

_EN_INVARIANT = {
    "advice", "aircraft", "baggage", "data", "deer", "equipment", "evidence", "feedback",
    "fish", "furniture", "hardware", "information", "knowledge", "luggage", "metadata",
    "middleware", "news", "personnel", "research", "series", "sheep", "software", "species",
    "staff", "traffic", "wildlife",
}  # fmt: skip
_EN_IRREGULAR = {
    "person": "people", "child": "children", "man": "men", "woman": "women", "foot": "feet",
    "tooth": "teeth", "goose": "geese", "mouse": "mice", "ox": "oxen",
    "criterion": "criteria", "phenomenon": "phenomena", "datum": "data", "medium": "media",
    "matrix": "matrices", "vertex": "vertices", "appendix": "appendices",
}  # fmt: skip
# Des mots en -man qui ne sont pas des composés de « man ».
_EN_MAN_S = {"human", "german", "roman", "shaman", "talisman", "caiman", "ottoman"}
# -f / -fe → -ves : la liste courante, reconnue aussi en fin de composé (« bookshelf »).
_EN_VES = (
    "leaf", "loaf", "half", "calf", "knife", "life", "wife", "shelf", "self", "wolf", "thief",
    "sheaf", "scarf", "wharf",
)  # fmt: skip
_EN_O_ES = {"hero", "potato", "tomato", "echo", "veto", "torpedo", "embargo"}
_VOWELS = "aeiou"


def _english_s(word: str, low: str) -> str:
    """Un mot terminé par « s » : -ss, -us → +es ; -is → -es ; sinon il est déjà au
    pluriel (« sales », « goods », « analytics ») et reste tel quel."""
    if low.endswith(("ss", "us")) and low != "us":
        return word + "es"
    if low.endswith("is"):
        return word[:-2] + "es"
    return word


def english_plural(word: str) -> str:
    low = word.lower()
    if low in _EN_INVARIANT:
        return word
    if low in _EN_IRREGULAR:
        return _cased(word, _EN_IRREGULAR[low])
    if low.endswith("person"):
        return word[:-6] + "people"
    if low.endswith("man") and low not in _EN_MAN_S:
        return word[:-3] + "men"
    if low.endswith(_EN_VES):
        return word[:-2] + "ves" if low.endswith("fe") else word[:-1] + "ves"
    if low.endswith("s"):
        return _english_s(word, low)
    if low.endswith(("x", "z", "ch", "sh")):
        return word + "es"
    if low.endswith("y") and len(low) > 1 and low[-2] not in _VOWELS:
        return word[:-1] + "ies"
    if low.endswith("o"):
        return word + "es" if low in _EN_O_ES else word + "s"
    return word + "s"
