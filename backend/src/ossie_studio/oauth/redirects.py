"""Adresses de retour OAuth admises.

L'enregistrement d'un client est public (`POST /register`, sans session) : l'adresse
de retour est une donnée hostile. Or l'écran de consentement y navigue, dans l'origine
d'Ossie-studio et avec la session de la personne : une adresse en `javascript:` y
exécute du script (ticket 6c684154). Le SDK MCP ne contrôle aucun schéma.
"""

from __future__ import annotations

from urllib.parse import urlsplit

# RFC 8252 § 7.3 : un client natif écoute sur la boucle locale, en `http`.
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# Un navigateur retire ces caractères d'une adresse avant d'en lire le schéma
# (« java<TAB>script: » y vaut « javascript: »), et lit « \ » comme « / ».
_BROWSER_REWRITTEN = frozenset("\\\x7f") | {chr(code) for code in range(0x21)}


def redirect_uri_scheme(uri: str) -> str:
    """Schéma de l'adresse, pour le journal (borné : l'adresse vient d'un inconnu)."""
    return uri.partition(":")[0].strip().lower()[:32]


def redirect_uri_allowed(uri: str) -> bool:
    """`https://<hôte>…`, ou `http://` vers la boucle locale ; rien d'autre.

    Liste de ce qui est admis, et non de ce qui est refusé : un schéma oublié d'une
    liste noire (`data:`, `vbscript:`, `blob:`…) suffirait à rouvrir le défaut. Les
    schémas propres à une application native (`cursor://`, `vscode://`) sont donc
    refusés eux aussi, tant que Gael n'a pas dit lesquels admettre (ticket 6c684154).
    """
    # Refusée plutôt que nettoyée : nettoyer, c'est parier que le navigateur lira le
    # même schéma que nous.
    if not uri or not _BROWSER_REWRITTEN.isdisjoint(uri):
        return False
    try:
        parts = urlsplit(uri)
        host = parts.hostname
    except ValueError:
        return False
    if not host:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and host in LOOPBACK_HOSTS
