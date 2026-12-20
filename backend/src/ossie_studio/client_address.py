"""L'adresse réelle du visiteur, derrière les relais de confiance (bug 8cdbfa19).

Chaque relais **ajoute** à la fin de `X-Forwarded-For` l'adresse de qui lui a parlé. Les
éléments du début sont donc écrits par l'appelant, qui peut y mettre n'importe quoi ; seuls
les derniers, posés par les relais de confiance, sont sûrs. Avec `hops` relais devant le
serveur, l'adresse du visiteur est le `hops`-ième élément en partant de la fin :

- `hops = 1` (le nginx du front seul) : `<forgé>, <visiteur>` → le dernier ;
- `hops = 2` (relais HTTPS de la machine, puis nginx du front) :
  `<forgé>, <visiteur>, <relais>` → l'avant-dernier ;
- `hops = 0` (serveur exposé sans relais) : l'en-tête est ignoré, l'adresse de la connexion
  fait foi.

Un en-tête absent, trop court, ou dont l'élément retenu n'est pas une adresse IP : repli
sur l'adresse de la connexion. Jamais d'erreur, et jamais une valeur de longueur
arbitraire fournie par l'appelant.
"""

from __future__ import annotations

import ipaddress

from starlette.requests import Request

# Au-delà, l'en-tête n'est pas lu : un relais n'en écrit pas autant.
_MAX_HEADER = 4096


def forwarded_address(header: str, hops: int) -> str | None:
    """L'adresse posée par le relais de confiance le plus éloigné, ou None."""
    if hops <= 0 or not header or len(header) > _MAX_HEADER:
        return None
    parts = [p.strip() for p in header.split(",")]
    if len(parts) < hops:
        return None
    try:
        return str(ipaddress.ip_address(parts[-hops]))
    except ValueError:
        return None


def client_ip(request: Request) -> str:
    """L'adresse du visiteur, d'après le réglage `trusted_proxy_hops`."""
    settings = getattr(request.app.state, "settings", None)
    hops = int(getattr(settings, "trusted_proxy_hops", 1))
    found = forwarded_address(request.headers.get("x-forwarded-for", ""), hops)
    if found is not None:
        return found
    return request.client.host if request.client else ""
