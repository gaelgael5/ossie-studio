"""Adresses internes admises pour les imports par API (Réglages > Paramètres ; décision de
Gael du 11/12/2026, ticket 5172f09c). La règle et le format : `imports/internal_hosts.py`.

Lecture : `settings:read` ; modification : `settings:write`, journalisée. Une liste vide
retire le réglage : seules les adresses publiques sont appelées (comportement par défaut).
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import SettingsRead, SettingsWrite
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.imports import internal_hosts

router = APIRouter(prefix="/api/import-api-hosts")


class HostsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # La borne fine (nombre d'entrées distinctes, longueur) est dans `parse_entries` ;
    # celle-ci n'arrête qu'un corps démesuré.
    hosts: list[str] = Field(default_factory=list, max_length=1000)


@router.get("")
async def get_hosts(conn: ConnDep, _user: SettingsRead) -> dict[str, list[str]]:
    return {"hosts": await internal_hosts.db_get(conn)}


@router.put("")
async def save_hosts(conn: ConnDep, user: SettingsWrite, body: HostsBody) -> dict[str, list[str]]:
    try:
        hosts = internal_hosts.parse_entries(body.hosts)
    except internal_hosts.HostsError as exc:
        raise ApiError(
            "import_api_hosts_invalid", status_code=422, entries=", ".join(exc.entries)
        ) from None
    before = await internal_hosts.db_get(conn)
    async with audited(
        conn, user, UPDATED, "app_setting", internal_hosts.SETTING_KEY, internal_hosts.SETTING_KEY,
        {"hosts": hosts, "previous": before},
    ) as entry:  # fmt: skip
        entry.skip = before == hosts
        await internal_hosts.db_set(conn, hosts, user.id)
    return {"hosts": hosts}
