"""Contrat de messages (MOM) : les écritures (ticket docflow 49e90b62).

Le modèle, le format YAML et les contrôles à la lecture sont dans
`contrats/messages_model.py`. Mêmes règles que les contrats de fichiers (`contrats/files.py`,
le modèle suivi), dans la copie de travail du brouillon, de façon déterministe ; le commit
local est fait par l'appelant. Rien n'est jamais écrit dans raw.

- **Seules les anciennes versions sont figées** : toute écriture sur une version qui n'est
  pas la dernière est refusée (« contract_version_frozen ») ; la dernière reste modifiable,
  même publiée.
- Une nouvelle version part d'une **copie complète de la dernière**.
- Chaque écriture date la version (`now`, fourni par l'appelant).
- Une écriture qui laisserait le contenu mal formé est refusée, rien n'est écrit : le
  premier problème est levé en ContractError (seuls ceux de `messages_model.SIGNALED` ne
  bloquent pas — une version sans canal, un canal sans message, un message sans schéma).
  Un schéma illisible ou qui n'est pas un objet est donc refusé avec sa raison.

Les modifications du contenu sont des fonctions pures (`MessagesSpec` → `MessagesSpec`),
passées à `update_messages`. Une enveloppe écrite ne garde que les champs de la technologie ;
changer de technologie retire des canaux ceux qui ne s'appliquent plus (l'écran le fait
confirmer avant d'écrire).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from ossie_studio.contrats.format import (
    FORMAT_MESSAGES,
    MANIFEST_NAME,
    Contract,
    ContractError,
    ContractVersion,
    contract_path,
    dump_contract,
    is_frozen,
    is_valid_version_name,
    messages_content_file,
    plain_target,
    read_contract,
)
from ossie_studio.contrats.messages_model import (
    SIGNALED,
    TECHNOLOGIES,
    Channel,
    Message,
    MessagesSpec,
    MessagesUnreadable,
    dump_messages,
    parse_messages,
    spec_problems,
)


def _write(root: Path, rel: str, content: str) -> None:
    # Jamais à travers un lien symbolique du dépôt (ticket cfe61975), comme les autres
    # écritures des contrats.
    target = plain_target(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def messages_contract(root: Path, key: str) -> Contract:
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    if contract.format != FORMAT_MESSAGES:
        raise ContractError("contract_messages_format_required", key)
    return contract


def _version(contract: Contract, name: str) -> ContractVersion:
    version = contract.version(name)
    if version is None:
        raise ContractError("contract_version_not_found", name)
    return version


def _writable(contract: Contract, name: str) -> ContractVersion:
    version = _version(contract, name)
    if is_frozen(contract, name):
        raise ContractError("contract_version_frozen", name)
    return version


def read_messages_spec(root: Path, contract: Contract, name: str) -> MessagesSpec:
    """Le contenu d'une version d'un contrat de messages. Lève ContractError : version
    inconnue, contenu absent ou illisible."""
    version = _version(contract, name)
    if version.content != messages_content_file(name):
        raise ContractError("contract_version_content_invalid", version.content)
    target = root / contract_path(contract, version.content)
    if not target.is_file():
        raise ContractError("contract_version_content_missing", name)
    try:
        return parse_messages(target.read_text(encoding="utf-8"))
    except (MessagesUnreadable, UnicodeDecodeError) as exc:
        raise ContractError("contract_version_content_unreadable", f"{name} · {exc}") from None


def latest_technology(root: Path, contract: Contract) -> str | None:
    """La technologie de la dernière version d'un contrat de messages, montrée sur sa
    vignette ; None pour un autre format, sans version, ou un contenu qui ne se lit pas."""
    if contract.format != FORMAT_MESSAGES or not contract.versions:
        return None
    try:
        spec = read_messages_spec(root, contract, contract.versions[-1].ref)
    except ContractError:
        return None
    return spec.technology or None


def _save_manifest(
    root: Path, contract: Contract, versions: tuple[ContractVersion, ...]
) -> Contract:
    updated = replace(contract, versions=versions)
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


def _touched(contract: Contract, name: str, **changes: str) -> tuple[ContractVersion, ...]:
    return tuple(replace(v, **changes) if v.ref == name else v for v in contract.versions)


def _check_writable(spec: MessagesSpec, contract: Contract, name: str) -> None:
    rank = [v.ref for v in contract.versions].index(name)
    blocking = [
        p
        for p in spec_problems(spec, contract_path(contract, MANIFEST_NAME), rank, name)
        if p.code not in SIGNALED
    ]
    if blocking:
        raise ContractError(blocking[0].code, blocking[0].detail)


def create_messages_version(
    root: Path, key: str, name: str, *, technology: str = "", now: str
) -> Contract:
    """Ajoute la version `name`, copie complète de la dernière ; elle devient la dernière, la
    précédente est figée. La première version part vide, avec la technologie choisie
    (obligatoire alors) ; `technology` donnée pour une version suivante la change (les
    champs d'enveloppe qui ne s'appliquent plus sont retirés). Lève ContractError : contrat
    introuvable ou d'un autre format, nom invalide ou déjà pris, technologie inconnue,
    contenu de la dernière version illisible."""
    contract = messages_contract(root, key)
    if not is_valid_version_name(name):
        raise ContractError("contract_version_name_invalid", name)
    if contract.version(name) is not None:
        raise ContractError("contract_version_taken", name)
    last = contract.versions[-1].ref if contract.versions else None
    spec = read_messages_spec(root, contract, last) if last is not None else MessagesSpec()
    if technology or last is None:
        if technology not in TECHNOLOGIES:
            raise ContractError("contract_messages_technology_unknown", technology)
        spec = set_technology(spec, technology)
    version = ContractVersion(name=name, content=messages_content_file(name), updated_at=now)
    _write(root, contract_path(contract, version.content), dump_messages(spec))
    return _save_manifest(root, contract, (*contract.versions, version))


def set_messages_version_note(root: Path, key: str, name: str, note: str, *, now: str) -> Contract:
    """Pose la note de version de la dernière version ; la même note ne réécrit rien."""
    contract = messages_contract(root, key)
    version = _writable(contract, name)
    if version.note == note.strip():
        return contract
    return _save_manifest(
        root, contract, _touched(contract, name, note=note.strip(), updated_at=now)
    )


def update_messages(
    root: Path,
    key: str,
    name: str,
    change: Callable[[MessagesSpec], MessagesSpec],
    *,
    now: str,
) -> tuple[Contract, MessagesSpec]:
    """Applique `change` au contenu de la dernière version et l'écrit, avec sa date de mise
    à jour. Lève ContractError : contrat introuvable ou d'un autre format, version inconnue
    ou figée, contenu illisible, élément introuvable (levé par `change`), ou contenu qui
    serait mal formé (le premier problème bloquant ; rien n'est écrit). Un contenu inchangé
    n'est pas réécrit et garde sa date : rejouer une écriture ne change rien."""
    contract = messages_contract(root, key)
    _writable(contract, name)
    current = read_messages_spec(root, contract, name)
    spec = change(current)
    if spec == current:
        return contract, spec
    _check_writable(spec, contract, name)
    version = _version(contract, name)
    _write(root, contract_path(contract, version.content), dump_messages(spec))
    return _save_manifest(root, contract, _touched(contract, name, updated_at=now)), spec


# --- Modifications du contenu (pures) ------------------------------------------------------


def _missing(label: str) -> ContractError:
    return ContractError("contract_messages_item_not_found", label)


def set_technology(spec: MessagesSpec, technology: str) -> MessagesSpec:
    """Change la technologie ; chaque canal perd les champs d'enveloppe qui ne s'appliquent
    plus. Une technologie inconnue est refusée au contrôle de l'écriture."""
    return replace(
        spec,
        technology=technology,
        channels=tuple(
            replace(c, envelope=c.envelope.for_technology(technology)) for c in spec.channels
        ),
    )


def _channel(spec: MessagesSpec, name: str) -> Channel:
    found = spec.channel(name)
    if found is None:
        raise _missing(name)
    return found


def put_channel(
    spec: MessagesSpec,
    channel: Channel,
    *,
    previous: str = "",
    create: bool = False,
    keep_messages: bool = True,
) -> MessagesSpec:
    """Ajoute un canal (à la fin), ou remplace le canal `previous` (renommage compris), à la
    même place. `keep_messages` : le canal remplacé garde ses messages (l'écran d'un canal
    n'écrit que son nom, sa description et son enveloppe). `create` (ou un renommage) refuse
    un nom déjà pris (« contract_messages_duplicate »). L'enveloppe ne garde que les champs
    de la technologie."""
    channel = replace(channel, envelope=channel.envelope.for_technology(spec.technology))
    target = previous or (channel.name if not create else "")
    existing = spec.channel(target) if target else None
    if previous and existing is None:
        raise _missing(previous)
    taken = spec.channel(channel.name)
    if taken is not None and taken is not existing:
        raise ContractError("contract_messages_duplicate", channel.name)
    if existing is None:
        return replace(spec, channels=(*spec.channels, channel))
    if keep_messages:
        channel = replace(channel, messages=existing.messages)
    return replace(spec, channels=tuple(channel if c is existing else c for c in spec.channels))


def drop_channel(spec: MessagesSpec, name: str) -> MessagesSpec:
    found = _channel(spec, name)
    return replace(spec, channels=tuple(c for c in spec.channels if c is not found))


def put_message(
    spec: MessagesSpec,
    channel_name: str,
    message: Message,
    *,
    previous: str = "",
    create: bool = False,
) -> MessagesSpec:
    """Ajoute un message au canal (à la fin), ou remplace le message `previous` (renommage
    compris), à la même place. Un nom déjà pris dans le canal est refusé à l'ajout et au
    renommage."""
    channel = _channel(spec, channel_name)
    target = previous or (message.name if not create else "")
    existing = channel.message(target) if target else None
    if previous and existing is None:
        raise _missing(f"{channel_name} · {previous}")
    taken = channel.message(message.name)
    if taken is not None and taken is not existing:
        raise ContractError("contract_messages_duplicate", f"{channel_name} · {message.name}")
    if existing is None:
        messages = (*channel.messages, message)
    else:
        messages = tuple(message if m is existing else m for m in channel.messages)
    updated = replace(channel, messages=messages)
    return replace(spec, channels=tuple(updated if c is channel else c for c in spec.channels))


def drop_message(spec: MessagesSpec, channel_name: str, name: str) -> MessagesSpec:
    channel = _channel(spec, channel_name)
    found = channel.message(name)
    if found is None:
        raise _missing(f"{channel_name} · {name}")
    updated = replace(channel, messages=tuple(m for m in channel.messages if m is not found))
    return replace(spec, channels=tuple(updated if c is channel else c for c in spec.channels))
