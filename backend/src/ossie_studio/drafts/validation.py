"""Tests de validation du travail d'un espace, et leur journal.

Des règles tournent sur la vue fusionnée (branche publiée + brouillon) et produisent
des entrées de niveau **erreur** (bloquant) ou **avertissement** (informatif). Depuis
le ticket d7139b17, elles sont déclarées par type de document et appliquées par les
passes de validation de l'index (`doc_index/rules.py`) ; le journal se lit dans
l'index. **Règle d'or** (Gael) : « tu ne peux pousser que des choses valides et
conformes » — une erreur bloque même si elle existait avant le brouillon (« sinon
personne ne corrige les problèmes ») ; un avertissement ne s'accepte plus, il ne
bloque jamais. Liste de règles extensible : la gouvernance, les domaines, la
cartographie et les référentiels y ajoutent les leurs.

Raw vit en base, par espace, hors de la vue (ticket 8e38a05e) : une règle qui le lit
(asset orphelin, domaines, valeurs des référentiels) le reçoit de la passe, chargé
avant elle (`ReadsRaw.bind`, `run_rules(…, raw=…)`). Aucune règle ne porte plus sur
des fichiers raw de la vue (ticket 1e5b3664) : un `sources/<source>/raw/` resté dans
un dépôt d'avant l'epic ne produit aucune entrée (`is_raw_path`).

**Une règle qui lève ne fait pas échouer la passe** (cause commune n° 3 de la campagne
du 24/12/2026, enabler 95c13cb5) : un fichier poussé par Git sans passer par l'écran
peut avoir une forme qu'une règle n'attend pas. L'exception devient un constat
d'erreur `rule_crashed` sur le fichier en cause (`guarded_file`), ou, s'il n'est pas
connu, `rule_crashed_unlocated` sur un fichier de la portée de la règle ; elle est
écrite au journal avec sa pile, et les autres règles s'exécutent. Erreur et non
avertissement : un fichier qu'une règle ne sait pas lire ne se publie pas en silence."""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

import yaml

from ossie_studio.db.text import is_storable, storable_text
from ossie_studio.drafts.impacts import refs_in
from ossie_studio.imports.contracts import IMPORT_CONTRACTS_DIR
from ossie_studio.parsers.conventions import SCHEMA_SUFFIX, load_schema
from ossie_studio.sources.collect_core import crash_detail, log_crash
from ossie_studio.sources.manifest import ManifestError, parse_manifest
from ossie_studio.sources.paths import is_raw_path
from ossie_studio.sources.pending import SOURCE_PENDING

if TYPE_CHECKING:
    from ossie_studio.sources.raw_reads import RawState

# Analyseur YAML en C (libyaml) quand l'image l'a : relire ~5 700 fichiers prend 3 s
# au lieu de 25 s en Python pur, et la passe de validation tient le verrou de la vue
# d'autant (bug c6a4ab74). Mêmes fichiers acceptés ou refusés.
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

Level = Literal["error", "warning"]


@dataclass(frozen=True)
class Finding:
    level: Level
    path: str
    rule: str
    message_code: str
    args: dict[str, str] = field(default_factory=dict)
    fingerprint: str = ""

    @property
    def key(self) -> str:
        return f"{self.rule}:{self.path}:{self.message_code}"


class ValidationRule(Protocol):
    name: str

    def check(self, view: Path) -> list[Finding]: ...


@runtime_checkable
class ReadsRaw(Protocol):
    """Une règle qui lit le raw de l'espace (en base, ticket 8e38a05e) : la passe charge
    l'état raw, avec le contenu des fichiers que la règle lira (`raw_wanted`), puis la
    lie à cet état (`bind`). Non liée, elle ne dit rien de ce qui en dépend (un état
    inconnu n'est pas un raw vide)."""

    def raw_wanted(self, view: Path) -> Mapping[str, set[str]]: ...

    def bind(self, raw: RawState) -> ValidationRule: ...


def raw_wanted(view: Path, rules: list[ValidationRule]) -> dict[str, set[str]]:
    """Par source, les fichiers raw dont les règles liront le contenu."""
    out: dict[str, set[str]] = {}
    for rule in rules:
        if isinstance(rule, ReadsRaw):
            for source, paths in rule.raw_wanted(view).items():
                out.setdefault(source, set()).update(paths)
    return out


def _digest(file: Path) -> str:
    try:
        return hashlib.sha256(file.read_bytes()).hexdigest()
    except OSError:
        return ""


# Dossiers du travail versionné. Domaines, cartographie et référentiels n'y étaient
# pas : un `valeurs.json` ou un `.extend.yaml` de domaine illisible passait la
# publication sans un mot (ticket 661efd1c). L'espace Contrats (ticket 872a2cd7) aussi,
# les contrats d'import (ticket 7b164d3f), les définitions d'entreprise (ticket
# 2b3be079), l'espace Documentation (enabler e51e0eab) et les thèmes (enabler c652580c).
_WORK_FOLDERS = (
    "sources",
    "governance",
    "domaines",
    "cartographie",
    "referentiels",
    "contrats",
    IMPORT_CONTRACTS_DIR,
    "definitions",
    "documentation",
    "themes",
)


def _work_files(view: Path) -> Iterator[Path]:
    for folder in _WORK_FOLDERS:
        root = view / folder
        if root.is_dir():
            yield from (p for p in root.rglob("*") if p.is_file())


class ParseableRule:
    """Tout fichier YAML ou JSON du travail se lit (raw resté dans le dépôt excepté)."""

    name = "parseable"

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        for file in _work_files(view):
            try:
                data = file.read_bytes()
            except OSError:
                data = b"\xff"
            found = self.check_file(file.relative_to(view).as_posix(), data)
            if found is not None:
                out.append(found)
        return out

    def check_file(self, rel: str, data: bytes) -> Finding | None:
        """Le constat d'un fichier seul, par son chemin et son contenu (la même règle,
        réutilisable par empreinte : ticket d7139b17)."""
        if not rel.startswith(tuple(f"{f}/" for f in _WORK_FOLDERS)) or is_raw_path(rel):
            return None
        suffix = posixpath.splitext(rel)[1]
        if suffix not in (".json", ".yaml", ".yml"):
            return None
        if ".exemple." in posixpath.basename(rel):
            # Fichier d'exemple d'un import (`<slug>.exemple.json`…) : donnée
            # brute déposée par l'utilisateur, pas un document de l'application ;
            # il peut ne pas être du JSON (test des référentiels).
            return None
        try:
            text = data.decode("utf-8")
            if suffix == ".json":
                json.loads(text)
            else:
                yaml.load(text, Loader=_YAML_LOADER)  # noqa: S506 — chargeur sûr
        except (UnicodeDecodeError, ValueError, yaml.YAMLError):
            digest = hashlib.sha256(data).hexdigest()
            return Finding("error", rel, self.name, "file_unreadable", {}, digest)
        return None


class FileNameRule:
    """Un nom de fichier du dépôt se lit en UTF-8 (ticket D6). Un fichier poussé sous un
    nom qui ne l'est pas (Latin-1, par exemple) est dans la vue sous son nom affichable
    (`doc_index.service.storable_listing`) ; il est signalé ici, avec ses octets
    d'origine, pour être renommé dans le dépôt. Un avertissement : Ossie ne renomme
    rien, et le reste de l'espace se valide et se publie."""

    name = "file_name"

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        for folder, folders, files in os.walk(view):
            if folder == str(view):
                folders[:] = [f for f in folders if f != ".git"]
            for name in files:
                rel = (Path(folder) / name).relative_to(view).as_posix()
                if is_storable(rel) or is_raw_path(rel):
                    continue
                # Les octets d'origine, écrits en ASCII (`\xe9`) : deux noms que le
                # nom affichable confond restent distincts.
                original = os.fsencode(rel).decode("ascii", "backslashreplace")
                out.append(
                    Finding(
                        "warning",
                        storable_text(rel),
                        self.name,
                        "file_name_unreadable",
                        {"name": original},
                        _digest(Path(folder) / name),
                    )
                )
        return out


class SourceManifestRule:
    """Un manifeste de source respecte sa validation."""

    name = "source_manifest"

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        for file in (view / "sources").glob("*/manifest.yaml"):
            try:
                text = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                # Ticket 3a9c354a : un manifeste qui ne se lit pas est signalé par la
                # règle « fichier lisible » (`file_unreadable`) ; lever ici faisait
                # échouer toute la passe sans nommer le fichier. Pas de décodage « au
                # mieux » : le contenu lu ne serait pas celui du dépôt.
                continue
            try:
                parse_manifest(text)
            except ManifestError as exc:
                rel = file.relative_to(view).as_posix()
                if exc.fields == ["yaml_invalid"]:
                    continue  # déjà signalé par ParseableRule
                out.append(
                    Finding(
                        "error",
                        rel,
                        self.name,
                        "manifest_invalid",
                        {"fields": ", ".join(exc.fields)},
                        _digest(file),
                    )
                )
        return out


class BrokenRefRule:
    """Un `$ref` d'un asset désigne un schéma qui existe. Les `$ref` entre objets raw
    ne se contrôlent plus : raw vit en base, hors de la vue (ticket 1e5b3664)."""

    name = "broken_ref"

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        for file in (view / "sources").glob(f"*/assets/*{SCHEMA_SUFFIX}"):
            rel = file.relative_to(view).as_posix()
            try:
                data = load_schema(file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for ref in sorted(set(refs_in(data))):
                if ref.startswith("#") or "://" in ref:
                    continue
                target = posixpath.normpath(
                    posixpath.join(posixpath.dirname(rel), ref.split("#")[0])
                )
                # Un raw resté dans le dépôt n'est pas lu : il ne rend pas une cible valide.
                if is_raw_path(target) or not (view / target).is_file():
                    out.append(
                        Finding(
                            "error", rel, self.name, "ref_broken", {"target": target}, _digest(file)
                        )
                    )
        return out


class OrphanAssetRule:
    """Un asset curé sans son raw (son objet n'existe plus en base pour sa source,
    ticket 8e38a05e) : à regarder."""

    name = "orphan_asset"

    def __init__(self, raw: RawState | None = None) -> None:
        self.raw = raw

    def raw_wanted(self, view: Path) -> dict[str, set[str]]:
        return {}  # la présence des objets suffit

    def bind(self, raw: RawState) -> OrphanAssetRule:
        return OrphanAssetRule(raw)

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        for file in (view / "sources").glob(f"*/assets/*{SCHEMA_SUFFIX}"):
            source = file.parent.parent
            rel = file.relative_to(view).as_posix()
            if not (source / "manifest.yaml").is_file():
                if self.raw is not None and source.name in self.raw.pending:
                    # Source en attente de publication (ticket 15183a72) : déclarée dans
                    # le brouillon d'un autre, pas disparue. Ni orphelin ni « source
                    # supprimée » ; la publication attend la sienne.
                    out.append(
                        Finding("warning", rel, self.name, SOURCE_PENDING,
                                {"source": source.name}, _digest(file))
                    )  # fmt: skip
                    continue
                # La source elle-même a disparu (ticket 014d0d80) : un message à part,
                # car le geste diffère (supprimer les assets orphelins, pas recollecter).
                out.append(
                    Finding(
                        "warning",
                        rel,
                        self.name,
                        "asset_source_missing",
                        {"source": source.name},
                        _digest(file),
                    )
                )
            elif self.raw is not None and not self.raw.has(source.name, file.name):
                out.append(Finding("warning", rel, self.name, "asset_orphan", {}, _digest(file)))
        return out


# Liste extensible : un domaine ajoute ses règles en s'enregistrant (la
# gouvernance : governance/rules.py).
VALIDATION_RULES: list[ValidationRule] = [
    ParseableRule(),
    FileNameRule(),
    SourceManifestRule(),
    BrokenRefRule(),
    OrphanAssetRule(),
]


# Une règle qui a levé (enabler 95c13cb5) : sur le fichier en cause, ou, quand la règle
# n'a pas dit quel fichier elle lisait, sur un fichier de sa portée.
RULE_CRASHED = "rule_crashed"
RULE_CRASHED_UNLOCATED = "rule_crashed_unlocated"


@dataclass
class _RuleRun:
    """La règle en cours dans `run_rules`, et les constats de ses fichiers qui ont levé."""

    view: Path
    rule: str
    crashed: list[Finding] = field(default_factory=list)


_RUNNING: ContextVar[_RuleRun | None] = ContextVar("validation_rule_run", default=None)


def _crash_finding(view: Path, rule: str, rel: str, code: str, exc: Exception) -> Finding:
    log_crash("validation_rule_crashed", exc, rule=rule, path=rel)
    args = {"rule": rule, "detail": crash_detail(exc)}
    return Finding("error", rel, rule, code, args, _digest(view / rel) if rel else "")


@contextmanager
def guarded_file(rel: str) -> Iterator[None]:
    """Garde, dans une règle, du travail sur un fichier (`rel`, chemin dans la vue).

    Pendant `run_rules`, une exception levée dans le bloc devient un constat d'erreur
    `rule_crashed` sur ce fichier, avec sa pile au journal, et la règle passe au fichier
    suivant (le code qui suit le bloc s'exécute). Hors de `run_rules` (une règle appelée
    seule), l'exception monte comme avant. `Exception` et non `BaseException` : une
    interruption ou une annulation n'est jamais rattrapée."""
    run = _RUNNING.get()
    if run is None:
        yield
        return
    try:
        yield
    except Exception as exc:
        run.crashed.append(_crash_finding(run.view, run.rule, rel, RULE_CRASHED, exc))


def _scope_file(view: Path, rule: object) -> str:
    """Le fichier qui porte le constat d'une règle qui a levé sans dire quel fichier elle
    lisait : le premier fichier du travail de ses dossiers (`folders`, si elle les
    déclare), sinon de tout le travail. Le constat doit porter sur un fichier de la vue :
    c'est par les fichiers que la publication se bloque. Vide si la vue n'en a aucun."""
    folders = getattr(rule, "folders", None) or _WORK_FOLDERS
    for folder in folders:
        root = view / folder
        if root.is_dir():
            found = sorted(
                rel
                for rel in (p.relative_to(view).as_posix() for p in root.rglob("*") if p.is_file())
                if not is_raw_path(rel)
            )
            if found:
                return found[0]
    return ""


def _checked(view: Path, rule: ValidationRule) -> list[Finding]:
    """Les constats d'une règle ; une exception devient un constat nommé (enabler 95c13cb5),
    jamais l'échec de la passe."""
    run = _RuleRun(view, rule.name)
    token = _RUNNING.set(run)
    try:
        found = list(rule.check(view))
    except Exception as exc:
        rel = _scope_file(view, rule)
        found = [_crash_finding(view, rule.name, rel, RULE_CRASHED_UNLOCATED, exc)]
    finally:
        _RUNNING.reset(token)
    return [*found, *run.crashed]


def run_rules(
    view: Path, rules: list[ValidationRule] | None = None, raw: RawState | None = None
) -> list[Finding]:
    """Les constats des règles sur la vue ; `raw` : l'état raw de l'espace en base,
    donné aux règles qui le lisent (`ReadsRaw`). Une règle qui lève donne un constat
    d'erreur nommé et les autres s'exécutent (`_checked`)."""
    findings: list[Finding] = []
    for rule in rules if rules is not None else VALIDATION_RULES:
        if raw is not None and isinstance(rule, ReadsRaw):
            rule = rule.bind(raw)
        findings.extend(_checked(view, rule))
    return sorted(findings, key=lambda f: (f.level != "error", f.path, f.rule))


@dataclass(frozen=True)
class LoggedFinding:
    """Une entrée du journal de validation d'une vue (ticket d7139b17) : le constat, au
    niveau que lui donne le type de son document, et ce document (pour un lien vers
    lui). Règle d'or : une erreur bloque, qu'elle soit dans le brouillon ou non, qu'elle
    ait existé avant ou non ; un avertissement informe et ne bloque jamais."""

    finding: Finding
    document_type: str | None = None
    identity: dict[str, object] | None = None

    @property
    def blocking(self) -> bool:
        return self.finding.level == "error"

    def payload(self) -> dict[str, object]:
        f = self.finding
        return {
            "level": f.level,
            "path": f.path,
            "rule": f.rule,
            "message_code": f.message_code,
            "args": f.args,
            "blocking": self.blocking,
            "document_type": self.document_type,
            "identity": self.identity,
        }


def blocking(log: list[LoggedFinding]) -> list[LoggedFinding]:
    return [entry for entry in log if entry.blocking]
