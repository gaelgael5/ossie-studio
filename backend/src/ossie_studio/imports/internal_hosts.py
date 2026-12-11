"""Adresses internes admises pour les imports par API (décision de Gael du 11/12/2026,
ticket 5172f09c).

L'envoi gardé (`imports/api_send.py`) n'appelle que des adresses publiques. Gael : « une
liste d'adresses admises pour les imports par API vers une API interne, gérée par
l'administrateur d'Ossie dans un réglage global ». Liste vide par défaut : la règle
stricte reste celle de toutes les instances qui ne la règlent pas.

Une entrée est :
- un **nom d'hôte** exact (`api.interne.exemple`), sans joker : il admet les adresses
  privées vers lesquelles CE nom se résout ;
- une **adresse IP** ou une **plage** (`10.20.0.0/16`, `fd00:1::/64`) : elle admet ces
  adresses, quel que soit le nom saisi qui y mène.

Seuls les réseaux privés peuvent être listés (`LISTABLE` : 10/8, 172.16/12, 192.168/16,
100.64/10, fc00::/7). La boucle locale, le lien local (dont les métadonnées des
hébergeurs, 169.254.169.254), les adresses publiques (toujours appelables), non
spécifiées ou de multidiffusion sont refusées à l'enregistrement, et jamais admises à
l'appel, même par un nom listé.

À l'appel, la garde de `companions/mcp_net.py` reste la seule résolution : **toutes** les
adresses du nom doivent être publiques ou admises, et la connexion part vers l'adresse
vérifiée. Une adresse admise n'ouvre donc pas la voie à une autre : un nom listé qui
répond aussi la boucle locale est refusé en entier, une redirection n'est jamais suivie,
une page suivante d'une autre origine est refusée (`import_api_next_foreign`), et
l'adresse du jeton OAuth2 passe par la même règle. Les MCP supplémentaires ne lisent pas
cette liste.
"""

from __future__ import annotations

import ipaddress
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import asyncpg

SETTING_KEY = "import_api_internal_hosts"
MAX_ENTRIES = 100
MAX_ENTRY = 253

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

# Les réseaux privés : les seuls qu'une entrée de la liste peut viser.
LISTABLE: tuple[IpNetwork, ...] = tuple(
    ipaddress.ip_network(net)
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_NAME = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")


class HostsError(ValueError):
    """Des entrées de la liste sont refusées ; `entries` les nomme telles que saisies."""

    def __init__(self, entries: list[str]) -> None:
        super().__init__(", ".join(entries))
        self.entries = entries


def _unwrapped(address: IpAddress) -> IpAddress:
    # Une adresse IPv4 enrobée (`::ffff:10.0.0.1`) est jugée sur l'adresse IPv4.
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _listable(network: IpNetwork) -> bool:
    return any(
        network.version == allowed.version and network.subnet_of(allowed)  # type: ignore[arg-type]
        for allowed in LISTABLE
    )


def host_name(host: str) -> str:
    """Forme comparable d'un nom d'hôte : minuscules, encodage IDNA, sans point final."""
    text = host.strip().rstrip(".").lower()
    try:
        return text.encode("idna").decode("ascii")
    except UnicodeError:
        return text


def _entry(raw: str) -> str | None:
    """L'entrée mise en forme, ou None si elle est refusée."""
    text = raw.strip()
    if not text or len(text) > MAX_ENTRY:
        return None
    try:
        network = ipaddress.ip_network(text, strict=False)
    except ValueError:
        network = None
    if network is not None:
        if not _listable(network):
            return None
        if network.prefixlen == network.max_prefixlen:
            return str(network.network_address)
        return str(network)
    name = host_name(text)
    # Un dernier libellé tout en chiffres est une adresse écrite autrement (`2130706433`,
    # `10.1`) : elle s'écrit en adresse IP, ou ne s'écrit pas.
    if not _NAME.fullmatch(name) or len(name) > MAX_ENTRY or name.rsplit(".", 1)[-1].isdigit():
        return None
    return name


def parse_entries(entries: Iterable[str]) -> list[str]:
    """Les entrées saisies, mises en forme et sans doublon (ordre gardé) ; lève
    `HostsError` avec les entrées refusées, ou avec « + » si la liste est trop longue."""
    kept: dict[str, None] = {}
    refused: list[str] = []
    for raw in entries:
        if not raw.strip():
            continue
        found = _entry(raw)
        if found is None:
            refused.append(raw.strip()[:MAX_ENTRY])
        else:
            kept[found] = None
    if refused:
        raise HostsError(refused)
    if len(kept) > MAX_ENTRIES:
        raise HostsError([f"> {MAX_ENTRIES}"])
    return list(kept)


@dataclass(frozen=True)
class AdmittedHosts:
    """La liste en vigueur, prête pour la garde des connexions (`mcp_net.resolve_public`)."""

    names: frozenset[str] = frozenset()
    networks: tuple[IpNetwork, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.names or self.networks)

    def admits(self, host: str, address: IpAddress) -> bool:
        """Une adresse non publique est admise si elle est d'un réseau privé, et que le nom
        saisi est listé ou qu'elle est dans une adresse ou une plage listée."""
        address = _unwrapped(address)
        if not any(address in allowed for allowed in LISTABLE):
            return False
        return host_name(host) in self.names or any(address in net for net in self.networks)


def admitted_from(entries: Iterable[Any]) -> AdmittedHosts:
    """La liste rangée, relue : une entrée devenue invalide est ignorée (la règle stricte
    vaut pour elle), jamais élargie."""
    names: set[str] = set()
    networks: list[IpNetwork] = []
    for raw in entries:
        if not isinstance(raw, str):
            continue
        found = _entry(raw)
        if found is None:
            continue
        try:
            networks.append(ipaddress.ip_network(found))
        except ValueError:
            names.add(found)
    return AdmittedHosts(frozenset(names), tuple(networks))


async def db_get(conn: asyncpg.Connection) -> list[str]:
    value = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", SETTING_KEY)
    return [str(v) for v in value] if isinstance(value, list) else []


async def db_set(conn: asyncpg.Connection, entries: list[str], user_id: uuid.UUID) -> None:
    """Range la liste ; vide, la ligne est retirée (comportement par défaut)."""
    if not entries:
        await conn.execute("DELETE FROM app_settings WHERE key = $1", SETTING_KEY)
        return
    await conn.execute(
        "INSERT INTO app_settings (key, value, updated_at, updated_by) "
        "VALUES ($1, $2::jsonb, now(), $3) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now(), "
        "updated_by = EXCLUDED.updated_by",
        SETTING_KEY,
        entries,
        user_id,
    )


async def db_admitted(conn: asyncpg.Connection) -> AdmittedHosts:
    return admitted_from(await db_get(conn))
