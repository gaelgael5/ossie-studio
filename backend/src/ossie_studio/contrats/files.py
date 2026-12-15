"""Contrat de fichiers : les écritures (ticket docflow dd1813f8).

Le modèle, le format YAML, les décisions de Gael et les contrôles à la lecture sont dans
`contrats/files_model.py`. Ici : créer une version, poser sa note, et modifier le contenu de
la dernière version, dans la copie de travail du brouillon, de façon déterministe (même
contenu, mêmes octets) ; le commit local est fait par l'appelant, comme pour le reste de
l'espace Contrats. Rien n'est jamais écrit dans raw.

- **Seules les anciennes versions sont figées** (Gael : « on ne fige que les anciennes
  versions ») : toute écriture sur une version qui n'est pas la dernière est refusée
  (« contract_version_frozen ») ; la dernière reste modifiable, même publiée.
- Une nouvelle version part d'une **copie complète de la dernière** ; elle ne lui doit plus
  rien ensuite.
- Chaque écriture date la version (« mise à jour le … ») : `now`, fourni par l'appelant.
- Une écriture qui laisserait le contenu mal formé est refusée, rien n'est écrit : le
  premier problème est levé en ContractError (seuls ceux de `files_model.SIGNALED` ne
  bloquent pas — un fichier qu'on vient d'ajouter n'a pas encore de colonne).

Les modifications du contenu sont des fonctions pures (`FilesSpec` → `FilesSpec`), passées à
`update_spec` seules ou composées (une primitive MCP peut en enchaîner plusieurs en une
écriture). Elles suivent les références de ce qu'elles touchent : retirer une colonne retire
ses cases de règles (et les règles si elle commandait) ; retirer une valeur d'une liste
retire les règles de cette valeur et la retire des valeurs permises ; renommer une colonne
suit dans les règles, renommer une valeur de liste aussi (quand l'appelant le dit : un retrait
et un ajout ne sont jamais pris pour un renommage). Elles ne réparent rien d'autre : un
contenu retouché à la main reste signalé tel quel.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

from ossie_studio.contrats.column_metadata import (
    ColumnMetadata,
    file_read_metadata,
    file_write_metadata,
)
from ossie_studio.contrats.files_model import (
    SIGNALED,
    Cell,
    Column,
    DataFile,
    FilesSpec,
    FilesUnreadable,
    Party,
    Rule,
    ValueList,
    dump_files,
    parse_files,
    spec_problems,
)
from ossie_studio.contrats.format import (
    FORMAT_FILES,
    MANIFEST_NAME,
    Contract,
    ContractError,
    ContractVersion,
    contract_path,
    dump_contract,
    files_content_file,
    is_frozen,
    is_valid_version_name,
    plain_target,
    read_contract,
)


def _write(root: Path, rel: str, content: str) -> None:
    # Jamais à travers un lien symbolique du dépôt (ticket cfe61975) : `plain_target`,
    # comme les autres écritures des contrats (refus `draft_path_invalid`).
    target = plain_target(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def _files_contract(root: Path, key: str) -> Contract:
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    if contract.format != FORMAT_FILES:
        raise ContractError("contract_files_format_required", key)
    return contract


def _version(contract: Contract, name: str) -> ContractVersion:
    version = contract.version(name)
    if version is None:
        raise ContractError("contract_version_not_found", name)
    return version


def _writable(contract: Contract, name: str) -> ContractVersion:
    """La version, si elle est la dernière ; figée sinon."""
    version = _version(contract, name)
    if is_frozen(contract, name):
        raise ContractError("contract_version_frozen", name)
    return version


def read_version_spec(root: Path, contract: Contract, name: str) -> FilesSpec:
    """Le contenu d'une version d'un contrat de fichiers. Lève ContractError : version
    inconnue, contenu absent (« contract_version_content_missing ») ou illisible."""
    version = _version(contract, name)
    if version.content != files_content_file(name):
        raise ContractError("contract_version_content_invalid", version.content)
    target = root / contract_path(contract, version.content)
    if not target.is_file():
        raise ContractError("contract_version_content_missing", name)
    try:
        return parse_files(target.read_text(encoding="utf-8"))
    except (FilesUnreadable, UnicodeDecodeError) as exc:
        raise ContractError("contract_version_content_unreadable", f"{name} · {exc}") from None


def _save_manifest(
    root: Path, contract: Contract, versions: tuple[ContractVersion, ...]
) -> Contract:
    updated = replace(contract, versions=versions)
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


def _touched(contract: Contract, name: str, **changes: str) -> tuple[ContractVersion, ...]:
    return tuple(replace(v, **changes) if v.name == name else v for v in contract.versions)


def create_files_version(root: Path, key: str, name: str, *, now: str) -> Contract:
    """Ajoute la version `name`, copie complète de la dernière (vide pour la première) ;
    elle devient la dernière, la précédente est figée. Lève ContractError : contrat
    introuvable ou d'un autre format, nom invalide ou déjà pris, contenu de la dernière
    version illisible."""
    contract = _files_contract(root, key)
    if not is_valid_version_name(name):
        raise ContractError("contract_version_name_invalid", name)
    if contract.version(name) is not None:
        raise ContractError("contract_version_taken", name)
    last = contract.versions[-1].name if contract.versions else None
    spec = read_version_spec(root, contract, last) if last is not None else FilesSpec()
    # Les métadonnées des colonnes suivent la copie (ticket f48544d8) : la nouvelle version
    # a les mêmes colonnes. Un fichier de métadonnées illisible refuse la version plutôt que
    # de la créer sans elles en silence.
    metadata = file_read_metadata(root, contract)
    version = ContractVersion(name=name, content=files_content_file(name), updated_at=now)
    _write(root, contract_path(contract, version.content), dump_files(spec))
    if last is not None and metadata.of_version(last):
        file_write_metadata(root, contract, metadata.copied(last, name))
    return _save_manifest(root, contract, (*contract.versions, version))


def set_version_note(root: Path, key: str, name: str, note: str, *, now: str) -> Contract:
    """Pose la note de version (écrite à la main) de la dernière version. La même note
    ne réécrit rien (ni la date de mise à jour) : rejouer l'écriture ne change rien."""
    contract = _files_contract(root, key)
    version = _writable(contract, name)
    if version.note == note.strip():
        return contract
    return _save_manifest(
        root, contract, _touched(contract, name, note=note.strip(), updated_at=now)
    )


def _columns(spec: FilesSpec) -> set[tuple[str, str]]:
    return {(f.key, c.name) for f in spec.files for c in f.columns}


def _next_metadata(
    root: Path,
    contract: Contract,
    name: str,
    gone: set[tuple[str, str]],
    metadata: Callable[[ColumnMetadata], ColumnMetadata] | None,
) -> tuple[ColumnMetadata, ColumnMetadata] | None:
    """(avant, après) les métadonnées des colonnes d'une écriture ; None : rien à y faire.
    Une colonne disparue (retirée, fichier retiré) perd ses métadonnées (ticket f48544d8 :
    « la retirer retire ses références ») ; `metadata` les modifie d'abord (renommage,
    métadonnées d'une colonne enregistrée)."""
    if metadata is None and not gone:
        return None
    try:
        before = file_read_metadata(root, contract)
    except ContractError:
        if metadata is not None:
            raise
        # Repli volontaire : retirer une colonne n'est pas bloqué par un fichier de
        # métadonnées retouché à la main ; il reste tel quel, et ses colonnes absentes sont
        # signalées à la publication.
        return None
    changed = metadata(before) if metadata is not None else before
    return before, changed.without_columns(name, gone)


def update_spec(
    root: Path,
    key: str,
    name: str,
    change: Callable[[FilesSpec], FilesSpec],
    *,
    now: str,
    metadata: Callable[[ColumnMetadata], ColumnMetadata] | None = None,
) -> tuple[Contract, FilesSpec]:
    """Applique `change` au contenu de la dernière version et l'écrit, avec sa date de mise
    à jour. Lève ContractError : contrat introuvable ou d'un autre format, version inconnue
    ou figée, contenu illisible, élément introuvable (levé par `change`), ou contenu qui
    serait mal formé (le premier problème bloquant ; rien n'est écrit). Un contenu inchangé
    n'est pas réécrit et garde sa date de mise à jour : rejouer une écriture ne change
    rien, au même octet près (ticket 5a6c232e). `metadata` : la modification des
    métadonnées des colonnes écrite avec le contenu (`contract_metadata_unreadable` si leur
    fichier est illisible) ; celles d'une colonne disparue sont retirées, même sans
    `metadata` (un fichier illisible est alors laissé tel quel)."""
    contract = _files_contract(root, key)
    version = _writable(contract, name)
    current = read_version_spec(root, contract, name)
    spec = change(current)
    metadata_change = _next_metadata(
        root, contract, name, _columns(current) - _columns(spec), metadata
    )
    metadata_changed = metadata_change is not None and metadata_change[0] != metadata_change[1]
    if spec == current and not metadata_changed:
        return contract, spec
    rank = contract.versions.index(version)
    blocking = [
        p
        for p in spec_problems(spec, contract_path(contract, MANIFEST_NAME), rank, name)
        if p.code not in SIGNALED
    ]
    if blocking:
        raise ContractError(blocking[0].code, blocking[0].detail)
    if spec != current:
        _write(root, contract_path(contract, version.content), dump_files(spec))
    if metadata_change is not None and metadata_changed:
        file_write_metadata(root, contract, metadata_change[1])
    return _save_manifest(root, contract, _touched(contract, name, updated_at=now)), spec


# --- Modifications du contenu (pures) ------------------------------------------------------


def _missing(label: str) -> ContractError:
    return ContractError("contract_files_item_not_found", label)


def _put[T](
    items: tuple[T, ...],
    item: T,
    same: Callable[[T], bool],
    *,
    create: bool = False,
    label: str = "",
) -> tuple[T, ...]:
    """Remplace l'élément désigné, ou l'ajoute à la fin. `create` : l'élément doit être
    nouveau — une clé déjà prise est refusée (« contract_files_duplicate », `label`) au lieu
    de remplacer ce qui existe."""
    if any(same(i) for i in items):
        if create:
            raise ContractError("contract_files_duplicate", label)
        return tuple(item if same(i) else i for i in items)
    return (*items, item)


def _file(spec: FilesSpec, file_key: str) -> DataFile:
    found = spec.file(file_key)
    if found is None:
        raise _missing(file_key)
    return found


def _with_file(spec: FilesSpec, data_file: DataFile) -> FilesSpec:
    return replace(spec, files=_put(spec.files, data_file, lambda f: f.key == data_file.key))


def put_party(spec: FilesSpec, party: Party, *, create: bool = False) -> FilesSpec:
    """Ajoute une partie, ou change le nom de celle qui a cette clé (la clé est figée).
    `create` : refusée si la clé est prise."""
    parties = _put(
        spec.parties, party, lambda p: p.key == party.key, create=create, label=party.key
    )
    return replace(spec, parties=parties)


def drop_party(spec: FilesSpec, party_key: str) -> FilesSpec:
    """Retire une partie ; refusée ensuite (partie inconnue) si un fichier ou une règle la
    cite encore."""
    if spec.party(party_key) is None:
        raise _missing(party_key)
    return replace(spec, parties=tuple(p for p in spec.parties if p.key != party_key))


def put_file(spec: FilesSpec, data_file: DataFile) -> FilesSpec:
    """Ajoute un fichier, ou remplace en entier celui qui a cette clé."""
    return _with_file(spec, data_file)


def put_file_header(spec: FilesSpec, data_file: DataFile, *, create: bool = False) -> FilesSpec:
    """Ajoute un fichier, ou change l'en-tête de celui qui a cette clé (nom, description,
    parties émettrices, modèle du nom, forme) sans toucher à ses colonnes ni à ses règles :
    ce que l'écran d'un fichier modifie. La clé est figée ; `create` : refusé si elle est
    prise."""
    existing = spec.file(data_file.key)
    if existing is not None and create:
        raise ContractError("contract_files_duplicate", data_file.key)
    if existing is None:
        return _with_file(spec, replace(data_file, columns=(), controlled_by="", rules=()))
    header = replace(
        existing,
        name=data_file.name,
        description=data_file.description,
        emitters=data_file.emitters,
        name_pattern=data_file.name_pattern,
        shape=data_file.shape,
    )
    return _with_file(spec, header)


def drop_file(spec: FilesSpec, file_key: str) -> FilesSpec:
    _file(spec, file_key)
    return replace(spec, files=tuple(f for f in spec.files if f.key != file_key))


def _pruned(data_file: DataFile, spec: FilesSpec, name: str) -> DataFile:
    """Les règles d'un fichier après une écriture sur la colonne `name` (ou sur sa liste) :
    ses cases perdent les valeurs et les clés qu'elle ne permet plus, et disparaissent avec
    elle ; si elle commande, les règles des valeurs sorties de sa liste disparaissent, et
    toutes si elle a disparu. Rien d'autre n'est touché."""
    column = data_file.column(name)
    if data_file.controlled_by == name and column is None:
        return replace(data_file, controlled_by="", rules=())
    allowed = spec.value_list(column.list_key) if column and column.list_key else None
    keys = (
        column.multiple.key_set() if column and column.multiple and column.multiple.pairs else set()
    )
    rules: list[Rule] = []
    for rule in data_file.rules:
        if data_file.controlled_by == name and (
            allowed is None or rule.value not in allowed.value_set()
        ):
            continue
        cells: list[Cell] = []
        for cell in rule.cells:
            if cell.column != name:
                cells.append(cell)
            elif column is not None:
                values = tuple(v for v in cell.values if allowed and v in allowed.value_set())
                cells.append(
                    replace(cell, values=values, keys=tuple(k for k in cell.keys if k in keys))
                )
        rules.append(replace(rule, cells=tuple(cells)))
    return replace(data_file, rules=tuple(rules))


def put_column(
    spec: FilesSpec,
    file_key: str,
    column: Column,
    *,
    previous: str = "",
    position: int | None = None,
) -> FilesSpec:
    """Ajoute une colonne (à la fin, ou au rang `position`), ou remplace la colonne
    `previous` (renommage compris : la colonne qui commande et les cases de règles
    suivent). Les règles qui citaient ce que la colonne ne permet plus (valeurs, clés) le
    perdent."""
    data_file = _file(spec, file_key)
    if previous and data_file.column(previous) is None:
        raise _missing(f"{file_key} · {previous}")
    if previous:
        columns = tuple(column if c.name == previous else c for c in data_file.columns)
        renamed = previous != column.name
        rules = (
            tuple(
                replace(
                    r,
                    cells=tuple(
                        replace(c, column=column.name) if c.column == previous else c
                        for c in r.cells
                    ),
                )
                for r in data_file.rules
            )
            if renamed
            else data_file.rules
        )
        control = column.name if renamed and data_file.controlled_by == previous else None
        updated = replace(
            data_file,
            columns=columns,
            rules=rules,
            controlled_by=control if control is not None else data_file.controlled_by,
        )
    else:
        at = len(data_file.columns) if position is None else max(0, position)
        columns = (*data_file.columns[:at], column, *data_file.columns[at:])
        updated = replace(data_file, columns=columns)
    return _with_file(spec, _pruned(updated, spec, column.name))


def move_column(spec: FilesSpec, file_key: str, name: str, position: int) -> FilesSpec:
    """Déplace une colonne au rang `position` (borné) ; son numéro suit l'ordre."""
    data_file = _file(spec, file_key)
    column = data_file.column(name)
    if column is None:
        raise _missing(f"{file_key} · {name}")
    others = [c for c in data_file.columns if c.name != name]
    at = min(max(0, position), len(others))
    return _with_file(spec, replace(data_file, columns=(*others[:at], column, *others[at:])))


def drop_column(spec: FilesSpec, file_key: str, name: str) -> FilesSpec:
    """Retire une colonne et ses cases de règles ; si elle commandait, le fichier n'a plus
    de colonne qui commande et ses règles disparaissent."""
    data_file = _file(spec, file_key)
    if data_file.column(name) is None:
        raise _missing(f"{file_key} · {name}")
    updated = replace(data_file, columns=tuple(c for c in data_file.columns if c.name != name))
    return _with_file(spec, _pruned(updated, spec, name))


def _renamed(data_file: DataFile, name: str, renames: Mapping[str, str]) -> DataFile:
    """Les règles d'un fichier après le renommage de valeurs de la liste de la colonne
    `name` : la règle d'une valeur renommée (si la colonne commande) et ses valeurs permises
    dans les cases de cette colonne suivent le nouveau nom, à la même place."""

    def renamed(value: str) -> str:
        return renames.get(value, value)

    rules: list[Rule] = []
    for rule in data_file.rules:
        value = renamed(rule.value) if data_file.controlled_by == name else rule.value
        cells = tuple(
            replace(c, values=tuple(renamed(v) for v in c.values)) if c.column == name else c
            for c in rule.cells
        )
        rules.append(replace(rule, value=value, cells=cells))
    return replace(data_file, rules=tuple(rules))


def put_list(
    spec: FilesSpec,
    value_list: ValueList,
    *,
    create: bool = False,
    renames: Mapping[str, str] | None = None,
) -> FilesSpec:
    """Ajoute une liste, ou remplace celle qui a cette clé (`create` : refusée si la clé est
    prise). Une valeur retirée l'est aussi des règles : la règle de cette valeur (colonne qui
    commande) et les valeurs permises. `renames` (ancien nom → nouveau, ticket a7bf1580) :
    les règles des valeurs renommées suivent le nouveau nom ; l'ancien doit être dans la
    liste actuelle et le nouveau dans la liste écrite (« contract_files_rename_invalid »)."""
    renames = {old: new for old, new in (renames or {}).items() if old != new}
    current = spec.value_list(value_list.key)
    for old, new in renames.items():
        if current is None or old not in current.value_set() or new not in value_list.value_set():
            raise ContractError(
                "contract_files_rename_invalid", f"{value_list.key} · {old} → {new}"
            )
    lists = _put(
        spec.lists, value_list, lambda v: v.key == value_list.key, create=create,
        label=value_list.key,
    )  # fmt: skip
    updated = replace(spec, lists=lists)
    files: list[DataFile] = []
    for data_file in updated.files:
        for column in data_file.columns:
            if column.list_key == value_list.key:
                if renames:
                    data_file = _renamed(data_file, column.name, renames)
                data_file = _pruned(data_file, updated, column.name)
        files.append(data_file)
    return replace(updated, files=tuple(files))


def drop_list(spec: FilesSpec, list_key: str) -> FilesSpec:
    """Retire une liste ; refusée ensuite (liste inconnue) si une colonne ou une clé la
    cite encore."""
    if spec.value_list(list_key) is None:
        raise _missing(list_key)
    return replace(spec, lists=tuple(v for v in spec.lists if v.key != list_key))


def set_control(spec: FilesSpec, file_key: str, column: str) -> FilesSpec:
    """Choisit la colonne qui commande (vide : aucune). En changer retire les règles, qui
    portaient sur les valeurs de l'ancienne."""
    data_file = _file(spec, file_key)
    if column == data_file.controlled_by:
        return spec
    return _with_file(spec, replace(data_file, controlled_by=column, rules=()))


def put_rule(spec: FilesSpec, file_key: str, rule: Rule) -> FilesSpec:
    """Ajoute les règles d'une valeur, ou remplace celles de cette valeur."""
    data_file = _file(spec, file_key)
    return _with_file(
        spec, replace(data_file, rules=_put(data_file.rules, rule, lambda r: r.value == rule.value))
    )


def drop_rule(spec: FilesSpec, file_key: str, value: str) -> FilesSpec:
    data_file = _file(spec, file_key)
    if data_file.rule(value) is None:
        raise _missing(f"{file_key} · {value}")
    return _with_file(
        spec, replace(data_file, rules=tuple(r for r in data_file.rules if r.value != value))
    )


def copy_rule(spec: FilesSpec, file_key: str, source: str, target: str) -> FilesSpec:
    """Copie les cases de la valeur `source` vers la valeur `target` (créée si besoin ; sa
    partie émettrice et sa description sont gardées) : saisir une valeur proche sans
    reprendre chaque case."""
    data_file = _file(spec, file_key)
    found = data_file.rule(source)
    if found is None:
        raise _missing(f"{file_key} · {source}")
    current = data_file.rule(target) or Rule(value=target)
    return put_rule(spec, file_key, replace(current, cells=found.cells))
