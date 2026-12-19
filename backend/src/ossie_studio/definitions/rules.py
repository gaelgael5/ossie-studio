"""Règle de publication des définitions d'entreprise (ticket docflow 2b3be079).

Le répertoire `definitions/` est vérifié avant publication, comme les autres dossiers du
travail : un fichier illisible (déjà signalé par la règle « fichier lisible »,
`drafts.validation.ParseableRule`), un terme ou une définition vides, une clé invalide,
en double ou qui ne correspond pas au nom du fichier, un terme ou un synonyme qui heurte
une autre définition sont des **erreurs** : la publication est refusée. C'est la
contrainte d'unicité qu'on aurait posée en base, devenue une règle de validation (règle
« Git source de vérité »). Une `langue` hors de `fr`/`en` ou une case `pluriels` qui n'est
pas un booléen, écrites à la main, aussi (ticket 071aa423). Les pluriels calculés, eux,
ne participent pas à l'unicité : ils ne s'écrivent nulle part. Une rubrique `cultures`
mal formée (code invalide, mot vide, culture en double) est une erreur (ticket 85b7abe2) ;
le mot d'une culture ne participe pas à l'unicité.

Un domaine qui n'est pas un domaine de la cartographie (valeur écrite avant le ticket
16148981, ou domaine supprimé depuis) est un **avertissement** sur le fichier de la
définition.

Un lien vers une cible disparue est un **avertissement**, sur le fichier de la
définition : objet de la cartographie supprimé ou dont la clé a changé (ticket
8b25f7c6), dataset de domaine retiré, asset ou champ d'asset supprimé (ticket 68678a0d).
La définition garde la référence ; la publication n'est pas bloquée.

Une propriété d'un type de la cartographie qui renvoie à une définition absente (supprimée,
ticket 0a62d480) est aussi un **avertissement**, sur le fichier d'extension du type.

Propriétés ajoutées (ticket 9e8b6b9c) : une valeur écrite à la main hors du modèle des
définitions est une **erreur** sur le fichier de la définition (vue par
`read_definitions`) ; un modèle mal formé, une **erreur** sur le fichier du modèle.

Cultures gérées (Réglages, section « Cultures ») : un code invalide ou en double, ou une
liste mal formée, écrits à la main, sont une **erreur** sur leur fichier
(`definitions/_modele/cultures.yaml`).

Les définitions ne sont pas un type de document du registre (`mcp_surface`) : un constat
garde le niveau que la règle lui donne (`doc_index.rules.level_for`).
"""

from __future__ import annotations

from pathlib import Path

from ossie_studio.cartographie.domains import domain_labels
from ossie_studio.definitions.domain import DOMAIN_UNKNOWN, resolve_domain
from ossie_studio.definitions.format import read_definitions
from ossie_studio.definitions.links import DataReader, missing_objects
from ossie_studio.definitions.managed_cultures import CULTURES_PATH, read_managed_cultures
from ossie_studio.definitions.model import UNREADABLE, keyword_problems, shape_problems
from ossie_studio.definitions.properties import definition_exists, extend_file, property_refs
from ossie_studio.definitions.values import MODEL_PATH, ModelUnreadable, read_model
from ossie_studio.drafts.validation import VALIDATION_RULES, Finding, Level, ParseableRule, _digest

RULE = "definitions"
OBJECT_MISSING = "definition_object_missing"
DATASET_MISSING = "definition_dataset_missing"
FIELD_MISSING = "definition_field_missing"
PROPERTY_DEFINITION_MISSING = "property_definition_missing"

_PARSEABLE = ParseableRule()


class DefinitionRule:
    name = RULE

    def check(self, view: Path) -> list[Finding]:
        out: list[Finding] = []
        glossary = read_definitions(view)
        for problem in glossary.problems:
            file = view / problem.path
            try:
                data = file.read_bytes()
            except OSError:
                data = b""
            if _PARSEABLE.check_file(problem.path, data) is not None:
                continue  # déjà signalé : fichier illisible
            out.append(
                Finding("error", problem.path, self.name, problem.code, dict(problem.args),
                        _digest(file))
            )  # fmt: skip
        reader = DataReader(view)
        labels = domain_labels(view)
        for definition in glossary.definitions:
            path = glossary.paths[definition.key]
            digest = _digest(view / path)
            key = definition.key
            # Ticket 16148981 : un domaine qui n'est pas un domaine de la cartographie.
            if definition.domain and resolve_domain(definition.domain, labels) is None:
                out.append(
                    Finding("warning", path, self.name, DOMAIN_UNKNOWN,
                            {"key": key, "domain": definition.domain}, digest)
                )  # fmt: skip
            for ref in missing_objects(view, definition.objects):
                out.append(
                    Finding("warning", path, self.name, OBJECT_MISSING,
                            {"key": key, "ref": ref}, digest)
                )  # fmt: skip
            for d in definition.datasets:
                if d.is_valid() and not reader.has_dataset(d):
                    out.append(
                        Finding("warning", path, self.name, DATASET_MISSING,
                                {"key": key, "domain": d.domain, "dataset": d.dataset}, digest)
                    )  # fmt: skip
            for f in definition.fields:
                if f.is_valid() and not reader.has_field(f):
                    args = {"key": key, "source": f.source, "asset": f.asset, "field": f.field}
                    out.append(Finding("warning", path, self.name, FIELD_MISSING, args, digest))
        # Une propriété d'un type qui renvoie à une définition absente (ticket 0a62d480) :
        # avertissement sur le fichier d'extension du type, où le renvoi est écrit.
        for referring in property_refs(view):
            if definition_exists(view, referring.key):
                continue
            extend = extend_file(referring.type)
            args = {"type": referring.type, "property": referring.property, "key": referring.key}
            out.append(
                Finding("warning", extend, self.name, PROPERTY_DEFINITION_MISSING, args,
                        _digest(view / extend))
            )  # fmt: skip
        out.extend(self._model(view))
        out.extend(self._cultures(view))
        return out

    def _cultures(self, view: Path) -> list[Finding]:
        """La liste des cultures gérées mal formée (écrite à la main) : erreur sur son
        fichier. Un YAML illisible est déjà signalé par la règle « fichier lisible »."""
        found = read_managed_cultures(view)
        if not found.problems:
            return []
        file = view / CULTURES_PATH
        if _PARSEABLE.check_file(CULTURES_PATH, file.read_bytes()) is not None:
            return []
        digest = _digest(file)
        return [
            Finding("error", CULTURES_PATH, self.name, code, dict(args), digest)
            for code, args in found.problems
        ]

    def _model(self, view: Path) -> list[Finding]:
        """Le modèle des définitions mal formé (écrit à la main) : erreur sur son fichier."""
        file = view / MODEL_PATH
        try:
            model = read_model(view)
        except ModelUnreadable as exc:
            data = file.read_bytes() if file.is_file() else b""
            if _PARSEABLE.check_file(MODEL_PATH, data) is not None:
                return []  # déjà signalé : fichier illisible
            args = {"detail": exc.detail}
            return [Finding("error", MODEL_PATH, self.name, UNREADABLE, args, _digest(file))]
        if model is None:
            return []
        # Faille H5 : les mots-clés refusés depuis, sans effet à la validation des
        # définitions, ne refusent que le prochain enregistrement du modèle ; signalés ici
        # sans bloquer la publication.
        found: list[tuple[Level, tuple[str, dict[str, object]]]] = [
            ("error", problem) for problem in shape_problems(model)
        ]
        found += [("warning", problem) for problem in keyword_problems(model)]
        return [
            Finding(level, MODEL_PATH, self.name, code,
                    {k: ", ".join(map(str, v)) if isinstance(v, list) else str(v)
                     for k, v in args.items()},
                    _digest(file))
            for level, (code, args) in found
        ]  # fmt: skip


def register() -> None:
    """Ajoute la règle des définitions au journal du brouillon (idempotent)."""
    if not any(isinstance(r, DefinitionRule) for r in VALIDATION_RULES):
        VALIDATION_RULES.append(DefinitionRule())


register()
