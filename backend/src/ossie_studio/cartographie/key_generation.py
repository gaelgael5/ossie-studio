"""Identifiants générés (epic d7de066e, ticket bf0709ed) : la clé d'un objet créé dans un
type à règle active.

Demande de Gael : « choisir des clefs automatique pour certains objets, dans ce cas la
propriété code est en lecture seule puis que la formule va le donner ». La clé n'est pas
saisie : elle est calculée **une seule fois**, à l'enregistrement de la création, par la
formule du type (`key_rule_setting`), sur l'objet tel qu'il est rempli (champs calculés
compris). Elle est ensuite figée comme toute clé.

**Le contrôle final, dans Ossie-studio** (Gael : « apres la construction finale on teste que
l'id n'existe pas déja dans le referentiel de clef du type, sinon il faut rappeler la
fonction de base une nouvelle fois. et le check de fin doit etre packagé dans ossie
studio ») : la formule est évaluée, puis la clé obtenue est cherchée dans le type, dans la
vue de la personne (publié et son brouillon, fichiers compris) ; prise, la formule entière
est réévaluée (un nouveau numéro est tiré à chaque `sequence`). Ce contrôle ne vit ni dans
`sequence` ni dans urban-json (décision de Gael). Il rattrape les clés que le compteur
ignore : saisies à la main, importées, créées avant l'activation de la règle, ou un
compteur reparti de zéro (base reconstruite) alors que les fichiers existent.

Deux garde-fous :

- deux essais de suite qui donnent la même clé : refus tout de suite, « identifiant déjà
  pris » (`key_rule_key_taken`). La formule ne tire aucun numéro : la rappeler ne
  changerait rien ;
- un nombre d'essais maximal (`attempts_for`) : autant que de clés déjà prises dans le
  type, plus un. Chaque essai qui échoue bute sur une clé existante différente, il ne peut
  donc pas y en avoir davantage quand la formule donne une clé nouvelle à chaque essai ;
  un compteur reparti de zéro sur un type de 150 objets numérotés aboutit au 151ᵉ essai.
  Borné par `MAX_ATTEMPTS` pour ne jamais boucler sans fin (`key_rule_attempts`).

Refus (rien n'est écrit) : la formule ne s'évalue pas (`key_rule_failed`, avec le refus du
ticket 02199190 : code, détail, message) ; la clé obtenue n'a pas la forme d'une clé
d'objet (`key_rule_key_invalid`, qui montre la clé).

**Portée** (`generation_scope`) : l'écriture est synchrone, dans un fil. Elle trouve les
compteurs (`key_counters.counters_scope`) et les droits de la personne (ce que `object()`
peut lire de la vue, comme l'aperçu) dans la portée posée par la couche asynchrone qui
l'appelle : l'écran et l'API (création d'un objet : fiche, « Relier », « Rattacher »), les
agents MCP. Les imports n'appellent pas ce calcul (décision de Gael du 11/12/2026 : la
formule d'un import vit dans son template, ticket b2dbad17) ; ils posent la même portée
pour les fonctions de ce template (`import_target.CartoImportTarget.evaluator`).

Une clé envoyée par l'appelant pour un type à règle active est gardée telle quelle (aucun
changement pour lui) : refuser ou accepter cette clé est une question ouverte de l'epic,
posée à Gael. Seule une création **sans clé** est calculée.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING

from ossie_studio.authz.kind_rights import KindRights
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.key_counters import Counters, counters_scope, current_counters
from ossie_studio.cartographie.key_rules import (
    KeyRuleError,
    _sandbox,
    find_object,
    object_record,
    run_rule,
    type_record,
)
from ossie_studio.cartographie.model import (
    OBJECTS_DIR,
    CartoObject,
    is_valid_key,
    object_path,
    object_ref,
)
from ossie_studio.cartographie.visibility import CartoVisibility, space_lookup

if TYPE_CHECKING:
    from ossie_studio.cartographie.key_rule_setting import KeyRule
    from ossie_studio.cartographie.space import Cartographie

# Le plafond des essais, quel que soit le nombre d'objets du type : une évaluation prend
# quelques millisecondes (deux allers-retours au processus d'évaluation, un tirage).
MAX_ATTEMPTS = 10_000

# Codes des refus (`carto_<code>` pour l'API ; traduits à l'écran : `errors.carto_<code>`).
FAILED = "key_rule_failed"
KEY_INVALID = "key_rule_key_invalid"
KEY_TAKEN = "key_rule_key_taken"
ATTEMPTS = "key_rule_attempts"

_RIGHTS: ContextVar[KindRights | None] = ContextVar("key_generation_rights", default=None)
# Le moteur des essais : le processus d'évaluation (un test le remplace pour les compter).
sandbox_runner = _sandbox


@contextmanager
def generation_scope(counters: Counters | None, rights: KindRights | None) -> Iterator[None]:
    """Pose les compteurs et les droits que trouvera l'écriture synchrone qui suit (un fil
    lancé depuis cette portée en hérite)."""
    token = _RIGHTS.set(rights)
    try:
        with counters_scope(counters):
            yield
    finally:
        _RIGHTS.reset(token)


def visibility_in_scope(space: Cartographie) -> Callable[[str], bool] | None:
    """Ce que `object()` peut lire de la vue, d'après les droits posés par
    `generation_scope` : la personne peut-elle consulter cette fiche ? None : hors portée,
    aucun filtre (outils, tests)."""
    rights = _RIGHTS.get()
    return CartoVisibility(rights, space_lookup(space)).ref if rights is not None else None


def active_rule(space: Cartographie, type_slug: str) -> KeyRule | None:
    """La règle du type si elle est active, sinon None (clé saisie à la main)."""
    rule = space.key_rules.get(type_slug)
    return rule if rule is not None and rule.active else None


def needs_key(space: Cartographie, obj: CartoObject, *, create: bool) -> bool:
    """La création d'un objet sans clé, dans un type à règle active."""
    return create and not obj.key and active_rule(space, obj.type) is not None


def _taken_keys(
    root: Path, space: Cartographie, type_slug: str
) -> tuple[Callable[[str], bool], int]:
    """La clé est-elle déjà prise dans le type (objet de la vue, ou fichier présent) ? Et
    combien de clés le type porte déjà."""
    folder = root / OBJECTS_DIR / type_slug

    def taken(key: str) -> bool:
        if object_ref(type_slug, key) in space.objects:
            return True
        return (root / object_path(type_slug, key)).exists()

    count = max(
        sum(1 for _p, o in space.objects.values() if o.type == type_slug),
        sum(1 for _f in folder.glob("*.yaml")) if folder.is_dir() else 0,
    )
    return taken, count


def attempts_for(existing: int) -> int:
    """Le nombre d'essais maximal pour un type qui a déjà `existing` clés prises."""
    return min(existing + 1, MAX_ATTEMPTS)


def generate_key(root: Path, space: Cartographie, obj: CartoObject) -> str:
    """La clé de l'objet créé, calculée par la règle active de son type et libre dans le
    type (vue de la personne). Bloquant (processus d'évaluation, tirages) : à appeler
    depuis un fil. `CartographieError` si aucune clé ne convient ; rien n'est écrit."""
    rule = active_rule(space, obj.type)
    ctype = space.types.get(obj.type)
    if rule is None or ctype is None:
        raise CartographieError("object_not_found", status=404, key=obj.ref)
    visible = visibility_in_scope(space)
    counters = current_counters()
    taken, existing = _taken_keys(root, space, obj.type)
    limit = attempts_for(existing)
    record, type_info = object_record(obj), type_record(ctype)
    previous: str | None = None
    for attempt in range(1, limit + 1):
        try:
            key = run_rule(
                rule.formula,
                record,
                type_info,
                find=lambda key, type_slug: find_object(space, key, type_slug, visible),
                counters=counters,
                preview=False,
                runner=sandbox_runner,
            )
        except KeyRuleError as exc:
            raise CartographieError(
                FAILED, type=obj.type, rule_code=exc.code, detail=exc.detail, message=exc.message
            ) from None
        if not is_valid_key(key):
            raise CartographieError(KEY_INVALID, type=obj.type, key=key)
        if not taken(key):
            return key
        if key == previous:
            raise CartographieError(KEY_TAKEN, status=409, type=obj.type, key=key, attempts=attempt)
        previous = key
    raise CartographieError(ATTEMPTS, status=409, type=obj.type, key=previous, attempts=limit)
