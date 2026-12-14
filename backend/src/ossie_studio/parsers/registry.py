from __future__ import annotations

from ossie_studio.parsers.apex import ApexParser
from ossie_studio.parsers.avro import AvroParser
from ossie_studio.parsers.base import Plugin
from ossie_studio.parsers.csharp import CSharpParser
from ossie_studio.parsers.demo import DemoJsonSchemaParser
from ossie_studio.parsers.diagrams import DiagramParser
from ossie_studio.parsers.graphql import GraphQLParser
from ossie_studio.parsers.kotlin_java import KotlinJavaParser
from ossie_studio.parsers.markdown import MarkdownPlugin
from ossie_studio.parsers.mermaid import MermaidParser
from ossie_studio.parsers.openapi import OpenApiParser
from ossie_studio.parsers.plantuml import PlantUmlParser
from ossie_studio.parsers.python import PythonParser
from ossie_studio.parsers.sfdx import SfdxParser
from ossie_studio.parsers.sqlserver_project import SqlServerProjectParser
from ossie_studio.parsers.typescript import TypeScriptParser
from ossie_studio.parsers.wsdl import WsdlParser

# Plugins **en dur** pour l'instant. L'interface et le registre sont pensés pour
# qu'on puisse en brancher d'autres plus tard sans relivrer l'application.
_DEMO = DemoJsonSchemaParser()
_MARKDOWN = MarkdownPlugin()
_CSHARP = CSharpParser()
_PYTHON = PythonParser()
_TYPESCRIPT = TypeScriptParser()
_KOTLIN_JAVA = KotlinJavaParser()
_SQLSERVER_PROJECT = SqlServerProjectParser()
# Le parseur `openapi` d'une source Git : il cherche les contrats parmi les YAML /
# JSON du dépôt (reconnaissance par contenu) — ticket 56be38c6. Le dépôt de contrats
# se fait dans l'espace Contrats (ticket e3ea0336).
_OPENAPI_REPO = OpenApiParser()
# Les contrats GraphQL et WSDL d'une source Git (ticket e98c93a1), reconnus eux aussi
# par leur contenu.
_GRAPHQL = GraphQLParser()
_WSDL = WsdlParser()
# Les contrats Avro d'une source Git (ticket a4aa2865) : `.avsc` et `.avpr` seulement.
_AVRO = AvroParser()
# Les diagrammes PlantUML et Mermaid d'une source Git (ticket ee2949c2) : une copie
# intégrale par diagramme, PlantUML reconnu aussi par son contenu (`.txt`).
_PLANTUML = PlantUmlParser()
_MERMAID = MermaidParser()
# Les objets Salesforce d'un dépôt au format source SFDX (ticket ebc1ff75) : reconnus à
# leur place dans l'arbre (`objects/<Objet>/…-meta.xml`).
_SFDX = SfdxParser()
# Les classes Apex d'un dépôt Salesforce (ticket a2f5afa8) : un langage de plus pour les
# parseurs de code. Un `.cls` hors d'un dossier `classes/` n'est pris que s'il porte une
# déclaration de type Apex (c'est aussi l'extension d'une classe LaTeX).
_APEX = ApexParser()

# Plugins appliqués au **code** d'une source Git (choisis par le manifeste, défaut
# : tous). `openapi` en fait partie depuis le ticket 56be38c6 : sans risque par
# défaut, il ne prend que les fichiers dont la racine porte la clé `openapi`.
_CODE_PLUGINS: tuple[Plugin, ...] = (
    _CSHARP,
    _PYTHON,
    _TYPESCRIPT,
    _KOTLIN_JAVA,
    _SQLSERVER_PROJECT,
    _DEMO,
    _MARKDOWN,
    _OPENAPI_REPO,
    _GRAPHQL,
    _WSDL,
    _AVRO,
    _PLANTUML,
    _MERMAID,
    _SFDX,
    _APEX,
)
_ALL_PLUGINS: tuple[Plugin, ...] = (
    _CSHARP,
    _PYTHON,
    _TYPESCRIPT,
    _KOTLIN_JAVA,
    _SQLSERVER_PROJECT,
    _DEMO,
    _MARKDOWN,
    _OPENAPI_REPO,
    _GRAPHQL,
    _WSDL,
    _AVRO,
    _PLANTUML,
    _MERMAID,
    _SFDX,
    _APEX,
)


def all_plugins() -> tuple[Plugin, ...]:
    """Tous les plugins installés (pour la page de gestion des plugins)."""
    return _ALL_PLUGINS


def code_plugins() -> tuple[Plugin, ...]:
    """Les plugins de code applicables à une source Git."""
    return _CODE_PLUGINS


def plugin_by_id(plugin_id: str) -> Plugin | None:
    return next((p for p in _ALL_PLUGINS if p.id == plugin_id), None)


def unknown_code_parseur(parseurs: list[str]) -> str | None:
    """Le premier identifiant qui ne correspond à aucun plugin de code, s'il y en
    a un (pour refuser un manifeste nommant un parseur inconnu)."""
    known = {p.id for p in _CODE_PLUGINS}
    return next((pid for pid in parseurs if pid not in known), None)


def _by_content(plugin: Plugin) -> bool:
    """Le plugin reconnaît ses fichiers par leur contenu (méthode `claims`) : un
    contrat OpenAPI, GraphQL, WSDL ou Avro, un diagramme PlantUML ou Mermaid. Deux tels
    plugins peuvent partager un motif (`**/*.json`, `**/*.txt`) sans se disputer un
    fichier : chacun ne prend que les siens."""
    return getattr(plugin, "claims", None) is not None


def conflicting_glob(parseurs: list[str]) -> str | None:
    """Un motif globing pris en charge par deux des parseurs choisis, s'il existe
    (pour refuser deux parseurs qui se disputent le même fichier). Deux parseurs qui
    reconnaissent leurs fichiers par le contenu ne se disputent rien (ticket e98c93a1)."""
    owner: dict[str, Plugin] = {}
    # Les instances « source Git » (dont `openapi` en mode dépôt), pas celles
    # des types de source : ce sont leurs motifs qui se disputent les fichiers.
    by_id = {p.id: p for p in _CODE_PLUGINS}
    for pid in parseurs:
        plugin = by_id.get(pid)
        if plugin is None:
            continue
        # Motifs partagés avec le parseur qui possède ces fichiers : ils ne se
        # disputent rien (les blocs Mermaid d'un Markdown, ticket 945275bd).
        shared = set(getattr(plugin, "shared_patterns", ()))
        for pattern in plugin.globs():
            if pattern in shared:
                continue
            other = owner.get(pattern)
            if other is not None and other.id != pid:
                if not (_by_content(other) and _by_content(plugin)):
                    return pattern
                continue
            owner[pattern] = plugin
    return None


def contract_plugins() -> list[Plugin]:
    """Les parseurs de contrats d'une source Git (OpenAPI, GraphQL, WSDL, Avro), pour
    « Rechercher les contrats »."""
    return [_OPENAPI_REPO, _GRAPHQL, _WSDL, _AVRO]


def diagram_plugins() -> list[DiagramParser]:
    """Les parseurs de diagrammes d'une source Git (PlantUML, Mermaid), pour
    « Rechercher les diagrammes » (ticket ee2949c2)."""
    return [_PLANTUML, _MERMAID]


def select_code_plugins(parseurs: list[str] | None) -> list[Plugin]:
    """Les plugins de code à lancer sur une source : ceux nommés dans le manifeste
    (ordre du manifeste, inconnus ignorés), ou tous par défaut."""
    if not parseurs:
        return list(_CODE_PLUGINS)
    by_id = {p.id: p for p in _CODE_PLUGINS}
    return [by_id[pid] for pid in parseurs if pid in by_id]


# --- Plugins utilisés par un espace (ticket a30b4bd8) ---------------------------

ORIGIN_NATIVE = "native"


def plugin_usage(sources: list[tuple[str, str, str, list[str] | None]]) -> dict[str, list[str]]:
    """Identifiant de plugin → slugs des sources qui l'utilisent, d'après les
    manifestes (`(slug, label, type, parseurs)`). L'usage vit dans le Git de
    l'espace ; les plugins natifs, eux, sont dans l'application.

    - source Git : les parseurs nommés par son manifeste, ou tous les parseurs
      de code s'il n'en nomme aucun (c'est ce que la collecte lance) ;
    - source base de données : un extracteur SQL, pas un plugin installé — rien.
    Un parseur inconnu de l'installation est ignoré (Gael, cadrage du 24/11).
    """
    from ossie_studio.sources.manifest import GIT_TYPE

    usage: dict[str, list[str]] = {}
    for slug, _label, source_type, parseurs in sources:
        ids = [p.id for p in select_code_plugins(parseurs)] if source_type == GIT_TYPE else []
        for pid in dict.fromkeys(ids):
            usage.setdefault(pid, []).append(slug)
    return usage
