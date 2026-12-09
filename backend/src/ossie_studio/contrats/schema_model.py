"""Schémas complémentaires d'une opération : le modèle et ses contrôles (ticket docflow
937bfcea, epic « Contrats — version par URL et schémas complémentaires d'opération »).

Gael : « j'ai un cas où le système a fait un tuyau générique et j'ai besoin de
référencer des schémas en plus ». Une API expose une opération générique (`POST
/messages`, corps « objet libre ») ; on rattache à l'opération les schémas des messages
qui y passent réellement.

```
contrats/<domaine>.<clé>.<clé du schéma>.<version>.schema.<ext>
```

Le manifeste garde le chemin interne `schemas/<clé du schéma>/<version>.<ext>`, traduit
en nom à plat par `contrats/format.py` (`contract_file`, domaines du 07/12/2026).

```yaml
schemas:
  - cle: commande-creee
    nom: Commande créée
    operation: POST /messages
    format: json-schema
    reconnaissance: "le modèle porte typeEvenement = COMMANDE_CREEE"   # facultatif
    versions:
      - version: "1.0"
        fichier: schemas/commande-creee/1.0.json
      - version: "1.1"
        fichier: schemas/commande-creee/1.1.json
        url: https://exemple.test/schemas/commande-creee.json
        recupere_le: "2026-12-04T10:00:00Z"
```

Décisions de Gael reportées ici :

- un schéma est rattaché à **une opération précise** (même notation que la relation
  Flux : `METHODE /chemin`, `Query.x`, nom d'operation WSDL…) ;
- **format ouvert** : JSON Schema d'abord ; un format s'ajoute par une ligne de
  `SCHEMA_FORMATS`, sans changer le YAML. Seul JSON Schema est analysé aujourd'hui ;
- **versions propres**, indépendantes de celles du contrat ;
- **aucun discriminant** : rien dans Ossie ne suppose qu'un champ du tuyau désigne le
  message (« ça peut être dans le modèle ») ; `reconnaissance` est un texte libre que
  rien ne lit ;
- un schéma utilisé par plusieurs contrats est **dupliqué** dans chacun : pas de
  catalogue partagé.

Ce module ne dépend pas de `contrats/format.py` (qui l'importe pour lire et écrire le
manifeste) ; les écritures sont dans `contrats/schemas.py`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import yaml
from jsonschema import SchemaError
from jsonschema.validators import validator_for

from ossie_studio.contrats.url_fetch import is_acceptable_url
from ossie_studio.problems import Problem

SCHEMAS_DIR = "schemas"
SCHEMA_JSON = "json-schema"
# Format → extension du fichier déposé → extension rangée. Ajouter un format = ajouter
# une ligne (Gael : « il faut prévoir tous les cas ») ; son contenu n'est pas analysé
# tant que `check_schema_content` ne sait pas le lire.
SCHEMA_FORMATS: dict[str, dict[str, str]] = {
    SCHEMA_JSON: {".json": "json", ".yaml": "yaml", ".yml": "yaml"},
    "avro": {".avsc": "avsc", ".json": "avsc"},
    "xsd": {".xsd": "xsd", ".xml": "xsd"},
    "protobuf": {".proto": "proto"},
}
_SCHEMA_KEY = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# Même règle que les noms de version d'un contrat (« 1.0 », « v2 »).
_VERSION_NAME = re.compile(r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$")


@dataclass(frozen=True)
class SchemaVersion:
    """Une version d'un schéma : toujours un fichier dans le contrat (déposé, ou copie
    lue par URL, qui garde `url` et la date de la dernière récupération)."""

    name: str
    file: str
    url: str = ""
    fetched_at: str = ""

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {"version": self.name, "fichier": self.file}
        if self.url:
            out["url"] = self.url
            if self.fetched_at:
                out["recupere_le"] = self.fetched_at
        return out


@dataclass(frozen=True)
class OperationSchema:
    key: str
    name: str
    operation: str
    format: str
    # Texte libre, facultatif : comment reconnaître le message. Rien ne le lit.
    recognition: str = ""
    versions: tuple[SchemaVersion, ...] = ()

    def mapping(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "cle": self.key,
            "nom": self.name,
            "operation": self.operation,
            "format": self.format,
        }
        if self.recognition:
            out["reconnaissance"] = self.recognition
        if self.versions:
            out["versions"] = [v.mapping() for v in self.versions]
        return out

    def version(self, name: str) -> SchemaVersion | None:
        return next((v for v in self.versions if v.name == name), None)


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _parse_version(row: dict[str, Any]) -> SchemaVersion:
    return SchemaVersion(
        name=_text(row.get("version")),
        file=_text(row.get("fichier")),
        url=_text(row.get("url")),
        fetched_at=_text(row.get("recupere_le")),
    )


def parse_schemas(value: Any) -> tuple[OperationSchema, ...]:
    """Les schémas d'un manifeste ; une clé `schemas` absente ou mal formée : aucun
    (un contrat d'avant ce ticket reste lisible, et se réécrit à l'identique)."""
    out: list[OperationSchema] = []
    for row in value if isinstance(value, list) else ():
        if not isinstance(row, dict):
            continue
        versions = row.get("versions")
        out.append(
            OperationSchema(
                key=_text(row.get("cle")),
                name=_text(row.get("nom")),
                operation=_text(row.get("operation")),
                format=_text(row.get("format")),
                recognition=_text(row.get("reconnaissance")),
                versions=tuple(
                    _parse_version(v)
                    for v in (versions if isinstance(versions, list) else ())
                    if isinstance(v, dict)
                ),
            )
        )
    return tuple(out)


def is_valid_schema_key(key: str) -> bool:
    return bool(_SCHEMA_KEY.fullmatch(key))


def is_valid_schema_version(name: str) -> bool:
    return bool(_VERSION_NAME.fullmatch(name))


def schema_dir(schema_key: str) -> str:
    """Le préfixe interne des versions d'un schéma (déduit de la clé)."""
    return f"{SCHEMAS_DIR}/{schema_key}"


def schema_version_file(schema_key: str, version: str, extension: str) -> str:
    return f"{schema_dir(schema_key)}/{version}.{extension}"


def schema_extension(fmt: str, filename: str) -> str | None:
    return SCHEMA_FORMATS.get(fmt, {}).get(PurePosixPath(filename.lower()).suffix)


def expected_schema_files(schema: OperationSchema, version: str) -> set[str]:
    return {
        schema_version_file(schema.key, version, ext)
        for ext in SCHEMA_FORMATS.get(schema.format, {}).values()
    }


def check_schema_content(fmt: str, filename: str, raw: bytes) -> str | None:
    """Pourquoi le contenu ne correspond pas au format déclaré (le message), ou None.
    Seul JSON Schema est analysé : un document JSON (ou YAML) objet ou booléen que le
    méta-schéma de son `$schema` accepte. Les autres formats ne sont pas lus (ticket :
    « son contenu n'est pas analysé »)."""
    if fmt != SCHEMA_JSON:
        return None
    try:
        text = raw.decode("utf-8-sig")
        is_yaml = PurePosixPath(filename.lower()).suffix in (".yaml", ".yml")
        document = yaml.safe_load(text) if is_yaml else json.loads(text)
    except (UnicodeDecodeError, ValueError, yaml.YAMLError) as exc:
        return str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    except RecursionError:
        return _TOO_DEEP
    if isinstance(document, bool):
        return None  # `true` / `false` : schémas valides (tout accepter, tout refuser)
    if not isinstance(document, dict):
        return "objet JSON attendu"
    # Ticket 90979ac6 : `validator_for` cherche `$schema` dans un dictionnaire d'URI et
    # lève (AttributeError, TypeError) sur une valeur qui n'est pas un texte, avant toute
    # validation : erreur 500 au dépôt, et liste des contrats tombée à la lecture.
    if "$schema" in document and not isinstance(document["$schema"], str):
        return "$schema : l'URI d'un méta-schéma (un texte) est attendue"
    try:
        validator_for(document).check_schema(document)
    except SchemaError as exc:
        return exc.message
    except RecursionError:
        return _TOO_DEEP
    return None


# Un document imbriqué sur des milliers de niveaux épuise la pile du lecteur ou du
# validateur : refusé avec un motif plutôt qu'en erreur 500 (ticket 90979ac6).
_TOO_DEEP = "document trop profondément imbriqué"


# --- Contrôles à la lecture ------------------------------------------------------------------

# Signalé, jamais bloquant : l'opération a pu disparaître d'une version (ticket : « signalée,
# pas supprimée ») ; le schéma reste, la personne décide.
SIGNALED = frozenset({"contract_schema_operation_unknown"})


def _version_problems(
    locate: Callable[[str], Path | None], path: str, rank: int, schema: OperationSchema
) -> list[Problem]:
    def problem(code: str, detail: str) -> Problem:
        return Problem(path, code, detail, index=rank, field=f"schemas[{rank}]")

    out: list[Problem] = []
    seen: set[str] = set()
    for version in schema.versions:
        label = f"{schema.key} · {version.name}"
        if version.name in seen:
            out.append(problem("contract_schema_version_duplicate", label))
            continue
        seen.add(version.name)
        if not is_valid_schema_version(version.name):
            out.append(problem("contract_schema_version_name_invalid", label))
        # Même règle qu'au dépôt (`check_url`) : un identifiant dans l'URL est signalé
        # (ticket 3ca21178), pas seulement un schéma autre que http(s).
        elif version.url and not is_acceptable_url(version.url):
            out.append(problem("contract_version_url_invalid", label))
        elif version.file not in expected_schema_files(schema, version.name):
            out.append(problem("contract_schema_version_file_invalid", label))
        elif (target := locate(version.file)) is None:
            out.append(problem("contract_schema_version_file_missing", label))
        else:
            why = check_schema_content(schema.format, version.file, target.read_bytes())
            if why is not None:
                out.append(problem("contract_schema_content_invalid", f"{label} : {why}"))
    return out


def schema_problems(
    locate: Callable[[str], Path | None],
    path: str,
    schemas: tuple[OperationSchema, ...],
    operations: set[str] | None,
) -> list[Problem]:
    """Les problèmes des schémas d'un contrat, chacun avec la clé en cause. `locate` : le
    fichier ordinaire d'un chemin interne du manifeste, None s'il manque ou n'est atteint
    qu'à travers un lien symbolique (jamais lu, ticket 15e80eea : c'est l'appelant, qui
    connaît la racine de la vue, qui en décide) ; `operations` : celles du contrat, toutes
    versions confondues, None si elles ne sont pas vérifiables ici (une version marquée
    depuis raw sans raw connu) — l'opération n'est alors pas contrôlée."""
    out: list[Problem] = []
    keys: set[str] = set()
    for rank, schema in enumerate(schemas):

        def problem(code: str, detail: str = schema.key, at: int = rank) -> Problem:
            return Problem(path, code, detail, index=at, field=f"schemas[{at}]")

        if schema.key in keys:
            out.append(problem("contract_schema_duplicate"))
            continue
        keys.add(schema.key)
        if not is_valid_schema_key(schema.key):
            out.append(problem("contract_schema_key_invalid"))
            continue
        if not schema.name.strip():
            out.append(problem("contract_schema_name_missing"))
        if schema.format not in SCHEMA_FORMATS:
            out.append(problem("contract_schema_format_unknown", f"{schema.key} · {schema.format}"))
            continue
        if not schema.operation.strip():
            out.append(problem("contract_schema_operation_required"))
        elif operations is not None and schema.operation not in operations:
            out.append(
                problem("contract_schema_operation_unknown", f"{schema.key} · {schema.operation}")
            )
        out += _version_problems(locate, path, rank, schema)
    return out
