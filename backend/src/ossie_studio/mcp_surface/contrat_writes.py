"""Déposer et retirer une version d'un contrat, pour l'agent (tickets docflow e3ea0336 et
118300dc, epic « Contrats — espace Contrats et formats GraphQL / WSDL »).

Gael, 30/11 : « ce n'est pas un retrait, c'est un déplacement » ; « les MCP restent,
juste ça bouge l'endroit où ça les stocke ». Les actions `deposit_contract` et
`remove_contract` gardent leur nom : elles écrivent désormais dans l'espace Contrats
(`contrats/<domaine>.<clé>.<version>.version.<ext>` depuis le 07/12/2026), avec le même
validateur que l'écran (`contrats.format`),
au lieu du répertoire `contrats/` d'une source. Un fichier déposé ne produit rien dans
raw. L'agent ne remplace jamais une version existante : il la retire d'abord (geste
destructif, confirmé par le client), puis la redépose.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ossie_studio.contrats.associate import Plan, associate, plan_association
from ossie_studio.contrats.domains import ensure_domain_file
from ossie_studio.contrats.exposure_naming import (
    ExposureNaming,
    db_exposure_naming,
    recognized_by_key,
    same_name,
)
from ossie_studio.contrats.format import (
    MAX_VERSION_BYTES,
    Contract,
    ContractError,
    contract_path,
    default_filename,
    deposit_version,
    domain_slug,
    expose_version,
    exposed_version,
    raw_contract_format,
    read_contract,
    read_contracts,
    received_format,
    remove_version,
    require_view,
    save_contract,
    suggest_exposed_name,
)
from ossie_studio.contrats.raw import RawContracts, scoped_raw
from ossie_studio.contrats.schema_model import SCHEMA_FORMATS
from ossie_studio.contrats.schemas import deposit_schema_version
from ossie_studio.contrats.url_contract import UrlChoice, is_html, read_contract_url
from ossie_studio.contrats.url_fetch import UrlFetchError, fetch
from ossie_studio.mcp_surface.branch import BranchArgs
from ossie_studio.mcp_surface.contrat_documents import contract_message
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.mcp_surface.source_writes import _changed, _snapshot
from ossie_studio.mcp_surface.writes import open_for_write
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.sources.source_owner import (
    owner_for_existing_contract,
    owner_for_new_contract,
    source_contract_domain,
)
from ossie_studio.spaces.workdir import WorkdirError

_CONTRACT_KEY = (
    "Key of the contract in the Contracts space (list_documents, document type 'contrat')."
)


class ContractVersionArgs(BranchArgs):
    contrat: str = Field(description=_CONTRACT_KEY)
    version: str = Field(description="Version name, e.g. 'v1' (lowercase, digits, dots, hyphens).")


class DepositContractArgs(ContractVersionArgs):
    content: str = Field(
        description=(
            "The contract file as text, in the contract's format: OpenAPI 3.x (YAML or JSON), "
            "GraphQL (SDL, or JSON introspection), WSDL 1.1 or 2.0 (XML), or Avro (JSON: an .avsc "
            "schema or an .avpr protocol)."
        )
    )
    filename: str = Field(
        default="",
        description=(
            "Original file name (its extension tells YAML from JSON, SDL from introspection, "
            "an Avro schema .avsc from a protocol .avpr); "
            "deduced from the content when empty."
        ),
    )


def _refusal(exc: ContractError) -> PrimitiveError:
    """Le refus de l'espace Contrats : son code (celui de l'écran), son détail et le message
    en français qui dit quoi corriger (ticket 5a6c232e)."""
    extra: dict[str, object] = {"detail": exc.detail} if exc.detail else {}
    return PrimitiveError(exc.code, **extra, message=contract_message(exc.code, exc.detail))


async def _write(
    ctx: PrimitiveContext,
    args: BranchArgs,
    intent: str,
    fn: Any,
    opened: tuple[Any, Any] | None = None,
) -> dict[str, Any]:
    """`opened` : la branche déjà ouverte par l'appelant (qui a lu avant d'écrire)."""
    bv, user = opened or await open_for_write(ctx, args)
    before = await _snapshot(ctx, user, bv)
    results: list[Any] = []
    try:
        await bv.workdir.commit_to_branch(
            bv.space.id,
            bv.branch.git_ref,
            bv.space.repo_url,
            bv.username,
            bv.token,
            user.email,
            user.email,
            f"contrats : {intent}",
            lambda root: results.append(fn(root)),
            # Ticket 04b5a07f : comme à l'écran (cec00d29), le calcul (conversion, contrôle
            # du format, manifeste) tourne dans un fil, sous le verrou de la vue.
            offload=True,
        )
    except ContractError as exc:
        raise _refusal(exc) from None
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None
    return {
        "view": "draft",
        "changed_paths": _changed(before, await _snapshot(ctx, user, bv)),
        **(results[-1] if results else {}),
    }


async def deposit_contract(ctx: PrimitiveContext, args: DepositContractArgs) -> dict[str, Any]:
    key, name = args.contrat.strip(), args.version.strip()
    # La borne de l'écran (`MAX_VERSION_BYTES`), en octets UTF-8, avant tout travail.
    raw = args.content.encode("utf-8")
    if len(raw) > MAX_VERSION_BYTES:
        raise _refusal(ContractError("contract_file_too_large", str(MAX_VERSION_BYTES)))

    def deposit(root: Path) -> dict[str, Any]:
        contract = read_contract(root, key)
        if contract is None:
            raise ContractError("contract_not_found", key)
        if contract.version(name) is not None:
            raise ContractError("contract_version_taken", name)
        filename = args.filename.strip() or default_filename(args.content)
        written, _replaced = deposit_version(root, key, name, filename, raw)
        version = written.version(name)
        file = contract_path(written, version.file) if version is not None else ""
        return {"contract": {"key": key, "version": name, "format": written.format, "file": file}}

    return await _write(ctx, args, f"dépose la version {name} du contrat {key}", deposit)


async def remove_contract(ctx: PrimitiveContext, args: ContractVersionArgs) -> dict[str, Any]:
    key, name = args.contrat.strip(), args.version.strip()

    def remove(root: Path) -> dict[str, Any]:
        remove_version(root, key, name)
        return {}

    return await _write(ctx, args, f"retire la version {name} du contrat {key}", remove)


# --- Version par URL (ticket 61508122) -----------------------------------------------------


class DepositFromUrlArgs(ContractVersionArgs):
    url: str = Field(
        description=(
            "URL of the contract file (or of a Swagger UI page that loads a single contract), "
            "read directly by the server, without authentication. A protected URL (sign-in "
            "portal, 401/403, HTML page) is refused and nothing is written: only a person can "
            "open it in a browser and deposit the file."
        )
    )
    schema_key: str = Field(
        default="",
        description=(
            "Key of an additional schema of the contract (declared in its manifest, "
            "'schemas'): the URL is then read as a version of this schema, not of the contract."
        ),
    )


async def _read_url(url: str, for_schema: bool) -> tuple[str, str, bytes]:
    """L'URL lue par le serveur (lecture protégée de `contrats/url_fetch.py`) : l'URL qui a
    rendu le fichier, un nom de fichier, les octets. PrimitiveError : protégée, injoignable,
    choix d'une page Swagger UI, pas un contrat. Un schéma n'a pas de page Swagger UI."""
    try:
        if for_schema:
            answer = await fetch(url, MAX_VERSION_BYTES)
            if is_html(answer):
                raise UrlFetchError("contract_url_protected", answer.url)
            return answer.url, "", answer.body
        found = await read_contract_url(url, MAX_VERSION_BYTES)
    except UrlFetchError as exc:
        raise PrimitiveError(exc.code, detail=exc.detail) from None
    if isinstance(found, UrlChoice):
        raise PrimitiveError(
            "contract_url_choice_required", choices=[c.url for c in found.candidates]
        )
    # Un Swagger 2.0 est reconnu : `deposit_version` le convertit (ticket 88b24cc4).
    if received_format(found.filename, found.content) is None:
        raise PrimitiveError("contract_url_not_contract", detail=found.url)
    return found.url, found.filename, found.content


async def deposit_contract_from_url(
    ctx: PrimitiveContext, args: DepositFromUrlArgs
) -> dict[str, Any]:
    """Déclare une version par URL et la lit tout de suite (lecture directe) : la copie est
    écrite dans le contrat avec son URL et sa date, comme « Ajouter par URL » à l'écran. Le
    parcours « Ouvrir » puis dépôt d'un portail SSO reste humain (ticket 61508122). Comme
    `deposit_contract`, ne remplace jamais une version existante."""
    key, name, schema = args.contrat.strip(), args.version.strip(), args.schema_key.strip()
    url, filename, content = await _read_url(args.url, bool(schema))
    fetched_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def deposit(root: Path) -> dict[str, Any]:
        contract = read_contract(root, key)
        if contract is None:
            raise ContractError("contract_not_found", key)
        if schema:
            found = contract.schema(schema)
            if found is None:
                raise ContractError("contract_schema_not_found", schema)
            if found.version(name) is not None:
                raise ContractError("contract_schema_version_taken", name)
            extension = next(iter(SCHEMA_FORMATS.get(found.format, {})), ".txt")
            deposit_schema_version(
                root, key, schema, name, f"schema{extension}", content,
                url=url, fetched_at=fetched_at,
            )  # fmt: skip
            return {"contract": {"key": key, "schema": schema, "version": name, "url": url}}
        if contract.version(name) is not None:
            raise ContractError("contract_version_taken", name)
        deposit_version(root, key, name, filename, content, url=url, fetched_at=fetched_at)
        return {"contract": {"key": key, "version": name, "url": url, "recupere_le": fetched_at}}

    what = f"du schéma {schema} " if schema else ""
    intent = f"ajoute la version {name} {what}du contrat {key} par URL"
    return await _write(ctx, args, intent, deposit)


# --- Exposer un contrat collecté (ticket 1ffc4aab) -----------------------------------------


class ExposeContractArgs(BranchArgs):
    source: str = Field(description="Slug of the Git source that collected the contract.")
    path: str = Field(
        description=(
            "Path under which the contract is exposed, as the raw explorer and the contract "
            "exploration give it (exposure_path): the origin file of a found contract, the raw "
            "file of a contract rebuilt from code."
        )
    )
    contrat: str = Field(
        default="",
        description=(
            "Key of the contract to expose into (created if absent). Empty: the key computed by "
            "the source's naming rule; an existing contract of the same format with that key "
            "receives the version."
        ),
    )
    name: str = Field(
        default="",
        description="Name of a contract to create. Empty: the name given by the naming rule.",
    )
    domain: str = Field(
        default="",
        description=(
            "Domain (label or slug) of a contract to create. Empty: the source's contract "
            "domain (update_source), required when the source has none. Ignored when the "
            "contract exists: it stays in its domain."
        ),
    )
    version: str = Field(
        default="", description="Version name. Empty: the name the screen proposes."
    )
    view: str = Field(default="", description="View of the version (Settings); empty: none.")
    # Ticket 83d5fc46 : même règle de préremplissage que la fenêtre « Exposer ce contrat ».
    owner: str | None = Field(
        default=None,
        description=(
            "Owner of a contract to create ('type/KEY' of a cartography object of a type "
            "checked 'source owner'). Omitted: the owner of the source (update_source), if "
            "it still designates such an object; empty: none. Ignored when the contract "
            "exists: it takes the source's owner only if it has none, never replacing one."
        ),
    )


def _recognized(root: Path, naming: ExposureNaming) -> tuple[Contract | None, str]:
    """Le contrat existant que désigne la proposition, et comment il a été reconnu : par
    la clé calculée avec une règle ; sans règle, par le nom comme l'écran (`sameName`),
    seulement s'il n'y en a qu'un — l'écran choisit alors par domaine, ce que l'agent
    n'a pas : il crée plutôt que de deviner."""
    found = recognized_by_key(root, naming.format, naming.proposal)
    if found is not None:
        return found, "key"
    wanted = same_name(naming.proposal.name)
    if naming.proposal.by_rule or not wanted:
        return None, ""
    namesakes = [
        c
        for c in read_contracts(root).contracts
        if c.format == naming.format and same_name(c.name) == wanted
    ]
    return (namesakes[0], "name") if len(namesakes) == 1 else (None, "")


def _create_for_exposure(
    root: Path, raw: RawContracts, key: str, name: str, args: ExposeContractArgs, owner: str
) -> Contract:
    """Crée le contrat qui recevra la version, comme la route `exposer` de l'écran :
    refusé avant d'écrire si le fichier est déjà exposé, sinon un contrat vide resterait."""
    source, path, view = args.source.strip(), args.path.strip(), args.view.strip()
    exposed = exposed_version(root, source, path)
    if exposed is not None:
        raise ContractError("contract_version_already_exposed", exposed.contract_key)
    fmt = raw_contract_format(root, raw, source, path)
    if fmt is None:
        raise ContractError("contract_version_raw_missing", path)
    # Sans domaine nommé, celui de la source (Gael, 19/12/2026), comme la fenêtre le
    # présélectionne ; sans l'un ni l'autre, refusé : le domaine est obligatoire.
    given = args.domain.strip() or source_contract_domain(root, source)
    domain = domain_slug(given)
    if not domain:
        raise ContractError("contract_domain_invalid", args.domain)
    created = Contract(key=key, name=name, format=fmt, domain=domain, owner=owner)
    require_view(root, created, view)
    problems = save_contract(root, created, create=True)
    if problems:
        raise ContractError(problems[0].code, problems[0].detail)
    ensure_domain_file(root, domain, given)
    return created


async def expose_contract(ctx: PrimitiveContext, args: ExposeContractArgs) -> dict[str, Any]:
    """Expose un contrat collecté comme version d'un contrat de l'espace Contrats, comme
    « Exposer ce contrat » à l'écran. Sans clé ni nom, ceux de la règle de nommage de la
    source et la même reconnaissance du contrat existant (ticket 1ffc4aab)."""
    source, path, view = args.source.strip(), args.path.strip(), args.view.strip()
    key, name = args.contrat.strip(), args.name.strip()
    opened = await open_for_write(ctx, args)
    bv = opened[0]
    reads_cartographie = "cartographie:read" in await load_capabilities(
        ctx.conn, opened[1], bv.space.id
    )
    naming: ExposureNaming | None = None
    if not key or not name:
        try:
            naming = await db_exposure_naming(
                ctx.conn, bv.workdir, bv.space, bv.branch.git_ref, bv.username, bv.token,
                source, path,
            )  # fmt: skip
        except WorkdirError as exc:
            raise PrimitiveError(exc.code) from None
        if naming is None:
            raise _refusal(ContractError("contract_version_raw_missing", path))

    def expose(root: Path) -> dict[str, Any]:
        raw = scoped_raw() or RawContracts()
        recognized_by = ""
        if key:
            target = read_contract(root, key)
        else:
            assert naming is not None  # calculée sans clé fournie
            target, recognized_by = _recognized(root, naming)
        created = target is None
        inherited = ""
        if target is None:
            proposal = naming.proposal if naming is not None else None
            owner = owner_for_new_contract(
                root, source, args.owner, reads_cartographie=reads_cartographie
            )
            target = _create_for_exposure(
                root, raw, key or (proposal.key if proposal else ""),
                name or (proposal.name if proposal else ""), args, owner,
            )  # fmt: skip
        else:
            inherited = owner_for_existing_contract(root, source, target.owner)
        version = args.version.strip() or suggest_exposed_name(
            root, raw, target, source, path, view
        )
        updated = expose_version(root, raw, target, version, source, path, view)
        if inherited:
            # Contrat existant sans propriétaire : celui de la source, comme à l'écran.
            updated = replace(updated, owner=inherited)
            problems = save_contract(root, updated, create=False)
            if problems:
                raise ContractError(problems[0].code, problems[0].detail)
        return {
            "contract": {
                "key": target.key,
                "name": target.name,
                "domain": target.domain,
                "created": created,
                # « key » : reconnu par la clé de la règle ; « name » : par le nom (sans
                # règle) ; vide : clé fournie, ou contrat créé.
                "recognized_by": recognized_by,
                "by_rule": bool(naming and naming.proposal.by_rule),
                "version": version,
                "view": view,
                # Le propriétaire du contrat après l'exposition ; `owner_from_source` : celui
                # de la source vient d'être posé sur un contrat existant qui n'en avait pas.
                "owner": updated.owner or None,
                "owner_from_source": bool(inherited),
            }
        }

    return await _write(ctx, args, f"expose {path} ({source})", expose, opened=opened)


# --- Associer des contrats (ticket 551113b9) -----------------------------------------------


class AssociateViewArgs(BaseModel):
    contrat: str = Field(description="Key of an absorbed contract.")
    version: str = Field(description="Reference of its version (name, or 'name@view').")
    view: str = Field(
        default="", description="View under which the kept contract stores it; empty: none."
    )


class AssociateContractsArgs(BranchArgs):
    kept: str = Field(description="Key of the contract that is kept; the others are absorbed.")
    contrats: list[str] = Field(
        description="Keys of all the contracts to associate (the kept one included), same format.",
        max_length=50,
    )
    views: list[AssociateViewArgs] = Field(
        default_factory=list,
        description="View chosen for a version of an absorbed contract; a version not listed "
        "keeps its own view.",
        max_length=2000,
    )
    plan_only: bool = Field(
        default=False, description="Only compute the plan (nothing is written)."
    )
    confirm_replacements: bool = Field(
        default=False,
        description="Required when the plan replaces content of the kept contract "
        "(same reference, different content): the user has seen it.",
    )


def _association_plan(plan: Plan) -> dict[str, Any]:
    return {
        "kept": plan.kept.key,
        "absorbed": [c.key for c in plan.absorbed],
        "steps": [s.payload() for s in plan.steps],
        "replaced": plan.replaced,
        "objects": [o.payload() for o in plan.objects],
        "replaces": list(plan.replaces),
        "tags": list(plan.tags),
    }


async def associate_contracts(
    ctx: PrimitiveContext, args: AssociateContractsArgs
) -> dict[str, Any]:
    """« Associer » de l'écran (ticket 551113b9) : même calcul, mêmes refus
    (`contrats/associate.py`)."""
    kept = args.kept.strip()
    keys = [k.strip() for k in args.contrats]
    views = {(v.contrat.strip(), v.version.strip()): v.view.strip() for v in args.views}
    opened = await open_for_write(ctx, args)
    bv = opened[0]
    if args.plan_only:

        def read(root: Path) -> dict[str, Any]:
            try:
                plan = plan_association(root, scoped_raw(), kept, keys, views)
            except ContractError as exc:
                raise _refusal(exc) from None
            return {"plan": _association_plan(plan)}

        try:
            found: dict[str, Any] = await bv.workdir.read_branch(
                bv.space.id, bv.branch.git_ref, bv.space.repo_url, bv.username, bv.token, read,
                offload=True,
            )  # fmt: skip
        except WorkdirError as exc:
            raise PrimitiveError(exc.code) from None
        return found

    def write(root: Path) -> dict[str, Any]:
        done = associate(root, scoped_raw(), kept, keys, views, confirmed=args.confirm_replacements)
        return {
            "association": {
                **_association_plan(done.plan),
                "deleted": [c.key for c in done.plan.absorbed],
                "links": done.links,
            }
        }

    others = ", ".join(k for k in keys if k != kept)
    return await _write(ctx, args, f"associe {others} au contrat {kept}", write, opened=opened)
