from __future__ import annotations

from ossie_studio.secretstore.categories import (
    SECRET_CATEGORY_INPUTS,
    USER_TOKEN,
    is_known_category,
)
from ossie_studio.secretstore.service import SLUG_PATTERN


def validate_new_secret(slug: str, label: str, category: str, value: str) -> list[str]:
    """Valide les champs AVANT tout usage ; renvoie des codes de champ."""
    errors: list[str] = []
    if not slug:
        errors.append("slug_required")
    elif not SLUG_PATTERN.fullmatch(slug):
        errors.append("slug_invalid")
    if not label.strip():
        errors.append("label_required")
    errors.extend(validate_category(category))
    errors.extend(validate_value(value))
    return errors


def validate_category(category: str) -> list[str]:
    if not category:
        return ["category_required"]
    if not is_known_category(category):
        return ["secret_category_unknown"]
    return []


def validate_value(value: str) -> list[str]:
    if not value:
        return ["secret_value_required"]
    return []


def combined_value(category: str, username: str, value: str) -> tuple[str, list[str]]:
    """La valeur à ranger et les champs fautifs. Pour une catégorie « user_token »
    (Listmonk, ticket 5d38be0c) : `utilisateur:jeton`, l'utilisateur étant requis et
    sans « : » (il casserait la forme relue par le code d'envoi). Pour les autres
    catégories, la valeur telle quelle, l'utilisateur ignoré."""
    if SECRET_CATEGORY_INPUTS.get(category) != USER_TOKEN:
        return value, []
    user = username.strip()
    errors: list[str] = []
    if not user:
        errors.append("api_user_required")
    elif ":" in user:
        errors.append("api_user_invalid")
    if not value:
        errors.append("secret_value_required")
    return (f"{user}:{value}" if not errors else ""), errors
