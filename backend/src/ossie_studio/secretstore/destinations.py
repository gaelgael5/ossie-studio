"""Où part le secret d'une connexion, sous une forme comparable.

Le secret d'une connexion ne part que là où il a été confié : changer l'adresse d'une
connexion d'espace vers une autre destination exige de saisir le secret de nouveau
(`secret_required_new_address`, `api/space_connections.py`). Sans cette règle, qui
administre l'espace dirigerait vers un hôte à lui le jeton saisi par un autre.

La destination d'une connexion :

- pour HTTP, l'**origine** de l'adresse réglée (`https://hôte[:port]`, schéma et hôte en
  minuscules, port par défaut omis). Le chemin n'y compte pas : changer de chemin sur le
  même hôte ne déplace pas le secret ;
- pour une base, `hôte:port` (port toujours écrit, celui du moteur par défaut), donné par
  chaque moteur (`databases.registry.secret_destination`).
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}
_PORT = re.compile(r"[0-9]{1,5}")
# Un hôte de base tel qu'on le saisit : nom ou adresse IPv4, ou adresse IPv6 entre
# crochets. Rien qui ressemble à une adresse complète (schéma, chemin, identifiants).
_HOST = re.compile(r"[a-z0-9._-]+|\[[0-9a-f:.]+\]")


def _host(name: str) -> str | None:
    host = name.strip().lower().rstrip(".")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"  # une adresse IPv6, telle que `urlsplit` la rend
    return host if host and _HOST.fullmatch(host) else None


def effective_port(scheme: str, port: int | None) -> int | None:
    """Le port d'une adresse http(s) : celui écrit, sinon celui du schéma (80, 443). Deux
    adresses qui ne diffèrent que par l'écriture du port par défaut vont au même endroit
    (ticket D20b)."""
    return _DEFAULT_PORTS.get(scheme.lower()) if port is None else port


def http_destination(url: str | None) -> str | None:
    """La destination d'une adresse http(s) : son origine, `schéma://hôte[:port]`, le port
    omis quand c'est celui du schéma. None si ce n'est pas une adresse http(s) avec un
    hôte."""
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = _host(parts.hostname or "")
    if scheme not in _DEFAULT_PORTS or host is None:
        return None
    origin = f"{scheme}://{host}"
    return origin if port in (None, _DEFAULT_PORTS[scheme]) else f"{origin}:{port}"


def host_destination(host: str, port: int | str) -> str | None:
    """La destination d'une base : `hôte:port`, l'hôte en minuscules. None si l'hôte ou le
    port ne sont pas lisibles."""
    name = _host(host)
    text = str(port).strip()
    if name is None or not _PORT.fullmatch(text) or not 0 < int(text) < 65536:
        return None
    return f"{name}:{int(text)}"
