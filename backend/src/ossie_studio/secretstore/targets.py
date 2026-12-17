"""Où un secret partagé a le droit de partir (faille H4, migration 0140).

Partagé par l'administrateur, un secret sans propriétaire peut être choisi par toute
personne connectée. Sans autre règle, elle le faisait partir où elle voulait : une
connexion de forge vers un hôte à elle recevait le jeton en `Authorization`, une connexion
de base son mot de passe. Un secret partagé est donc **lié à des cibles**, que
l'administrateur des secrets pose (`secrets:write`, page Secrets) ; il ne part que vers
l'une d'elles.

La cible d'un usage est l'endroit où le secret part, sous une forme comparable :

- pour HTTP, l'**origine** de l'adresse réglée sur l'objet (`https://hôte[:port]`, schéma
  et hôte en minuscules, port par défaut omis). Les adresses que le serveur en déduit
  (l'API d'une forge, le point d'accès du jeton qu'un fournisseur annonce) suivent
  l'adresse réglée : c'est elle que la personne choisit ;
- pour une base, `hôte:port` (port toujours écrit, celui du moteur par défaut).

La règle est vérifiée deux fois par chaque usage : au **choix** du secret (enregistrer
l'objet), et à chaque **envoi** (le déchiffrer pour l'envoyer). Le second contrôle tient
même si l'adresse de l'objet change après coup, ou si l'administrateur retire une cible.

Ce qui n'est pas lié :

- le secret d'une personne : elle seule le choisit (`access.can_select`) et l'envoie où
  elle veut, comme avant ;
- le secret sans propriétaire **non partagé** : seul l'administrateur des secrets peut le
  choisir, et ce sont ses objets.

L'administrateur des secrets est soumis à la liste comme tout le monde, pour un secret
partagé. Il la tient, et une exception ne lui ferait gagner qu'un détour par la page
Secrets ; elle coûterait en revanche la règle elle-même : le contrôle à l'envoi ne sait
pas qui a réglé l'objet (une collecte, une passe de validation tournent sans personne),
et une exception au choix l'obligerait à écrire la liste en silence pour que l'envoi
passe. Le refus lui dit quelle cible ajouter.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from ossie_studio.errors import ApiError
from ossie_studio.models import Secret

_DEFAULT_PORTS = {"http": 80, "https": 443}
_PORT = re.compile(r"[0-9]{1,5}")
# Un hôte de base tel qu'on le saisit : nom ou adresse IPv4, ou adresse IPv6 entre
# crochets. Rien qui ressemble à une adresse complète (schéma, chemin, identifiants).
_HOST = re.compile(r"[a-z0-9._-]+|\[[0-9a-f:.]+\]")
# Assez pour les forges, bases et API d'une organisation ; une liste plus longue est
# probablement une erreur de saisie.
MAX_TARGETS = 50


class SecretTargetRefusedError(ApiError):
    """Le secret partagé ne peut pas partir vers cette cible. Le refus nomme le secret et
    la cible (que l'appelant a saisie ou peut lire) : il ne révèle pas les autres cibles."""

    def __init__(self, slug: str, target: str | None) -> None:
        super().__init__(
            "secret_target_not_allowed", status_code=409, secret=slug, target=target or ""
        )
        self.slug = slug
        self.target = target


def _host(name: str) -> str | None:
    host = name.strip().lower().rstrip(".")
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"  # une adresse IPv6, telle que `urlsplit` la rend
    return host if host and _HOST.fullmatch(host) else None


def http_target(url: str | None) -> str | None:
    """La cible d'une adresse http(s) : son origine, `schéma://hôte[:port]`, le port
    omis quand c'est celui du schéma. None si ce n'est pas une adresse http(s) avec un
    hôte (le secret partagé est alors refusé, jamais envoyé)."""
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


def host_target(host: str, port: int | str) -> str | None:
    """La cible d'une base : `hôte:port`, l'hôte en minuscules. None si l'hôte ou le
    port ne sont pas lisibles."""
    name = _host(host)
    text = str(port).strip()
    if name is None or not _PORT.fullmatch(text) or not 0 < int(text) < 65536:
        return None
    return f"{name}:{int(text)}"


def parse_target(text: str) -> str | None:
    """Une cible saisie par l'administrateur, sous sa forme comparable : une adresse
    http(s) (réduite à son origine, un chemin saisi est ignoré) ou `hôte:port`. None si
    ce n'est ni l'une ni l'autre."""
    raw = text.strip()
    if "://" in raw:
        return http_target(raw)
    host, sep, port = raw.rpartition(":")
    if not sep:
        return None
    return host_target(host, port)


def is_bound(secret: Secret) -> bool:
    """Le secret ne part que vers ses cibles : c'est un secret sans propriétaire partagé.
    Un secret retiré du partage ne sert plus qu'à l'administrateur et aux objets qui le
    désignaient déjà ; sa liste reste, pour un partage suivant."""
    return secret.owner_id is None and secret.shared is True


def allows(secret: Secret, target: str | None) -> bool:
    """`secret` peut-il partir vers `target` ? Toujours, s'il n'est pas lié ; sinon
    seulement vers une de ses cibles. Une cible inconnue (None) ne l'est jamais."""
    if not is_bound(secret):
        return True
    return target is not None and target in secret.allowed_targets


def require_target(secret: Secret, target: str | None) -> None:
    """Refuse (`SecretTargetRefusedError`, 409 `secret_target_not_allowed`) un secret
    partagé que l'usage enverrait hors de ses cibles."""
    if not allows(secret, target):
        raise SecretTargetRefusedError(secret.slug, target)


def require_targets(secret: Secret, targets: Iterable[str | None]) -> None:
    """Comme `require_target`, pour un usage qui envoie le secret, ou ce qu'il obtient
    avec lui, à plusieurs endroits (client OAuth2 d'un import : le point d'accès du jeton,
    puis l'API avec le jeton obtenu)."""
    for target in targets:
        require_target(secret, target)


def normalized_targets(texts: Iterable[str]) -> tuple[list[str], list[str]]:
    """(cibles comparables, dans l'ordre et sans doublon ; saisies refusées)."""
    kept: dict[str, None] = {}
    refused: list[str] = []
    for text in texts:
        if not text.strip():
            continue
        target = parse_target(text)
        if target is None:
            refused.append(text.strip())
        else:
            kept[target] = None
    return list(kept), refused
