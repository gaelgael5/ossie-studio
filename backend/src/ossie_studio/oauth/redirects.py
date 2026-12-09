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

# Applications natives admises (décision de Gael du 9 décembre 2026, ticket 6c684154) : une
# liste FERMÉE, schéma → autorités admises. L'autorité est épinglée elle aussi : le client
# s'enregistre sans session, et un schéma seul laisserait n'importe quel inconnu lancer
# n'importe quelle commande `cursor://…` au clic sur « Autoriser » ou « Refuser ».
# N'y entre que ce qu'une source publique atteste, citée ici :
# - Cursor : `cursor://anysphere.cursor-mcp/oauth/callback`, envoyé à l'enregistrement
#   dynamique avec une adresse https et une adresse en boucle locale (forum Cursor, « MCP
#   OAuth redirect URI mismatch in Cursor Desktop » ; Atlassian, Splunk et Linear demandent
#   de l'enregistrer).
# Écartés faute de source : `vscode` et `vscode-insiders`. VS Code enregistre
# `https://vscode.dev/redirect`, `https://insiders.vscode.dev/redirect` et la boucle locale
# (`http://127.0.0.1:33418/`), déjà admis (microsoft/vscode, issue 278512). Aucune source
# trouvée non plus pour Windsurf. Élargir : ici ET dans `ConsentPage.tsx` (même constante).
NATIVE_APP_REDIRECTS: dict[str, frozenset[str]] = {
    "cursor": frozenset({"anysphere.cursor-mcp"}),
}

# Un navigateur retire ces caractères d'une adresse avant d'en lire le schéma
# (« java<TAB>script: » y vaut « javascript: »), et lit « \ » comme « / ».
_BROWSER_REWRITTEN = frozenset("\\\x7f") | {chr(code) for code in range(0x21)}


def redirect_uri_scheme(uri: str) -> str:
    """Schéma de l'adresse, pour le journal (borné : l'adresse vient d'un inconnu)."""
    return uri.partition(":")[0].strip().lower()[:32]


def redirect_uri_allowed(uri: str) -> bool:
    """`https://<hôte>…`, `http://` vers la boucle locale, ou une application native de
    `NATIVE_APP_REDIRECTS` (schéma et autorité) ; rien d'autre.

    Liste de ce qui est admis, et non de ce qui est refusé : un schéma oublié d'une
    liste noire (`data:`, `vbscript:`, `blob:`…) suffirait à rouvrir le défaut. Un schéma
    d'application native hors de la liste fermée est donc refusé lui aussi (ticket 6c684154).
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
    if parts.scheme == "http":
        return host in LOOPBACK_HOSTS
    # `urlsplit` rend le schéma et l'hôte en minuscules : `CURSOR://Anysphere…` est admis
    # comme le navigateur le lirait, un sous-domaine de l'autorité ne l'est pas.
    return host in NATIVE_APP_REDIRECTS.get(parts.scheme, frozenset())
