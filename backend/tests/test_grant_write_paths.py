"""Les chemins d'écriture des droits passent par le service gardé (cause n° 6, ticket aae92938).

Un garde-fou posé dans une route manque à sa voisine, qui produit le même effet par un autre
geste (campagne du 24/12/2026 : A2, A4, A5, F1). La règle vit donc dans la fonction du
service qui écrit. Ce test la tient à jour, par lecture du code (aucune base) :

1. chaque requête SQL qui écrit un profil, une équipe, un rattachement, une correspondance
   OIDC, un réglage d'inscription ou le profil d'un compte est dans une fonction listée ici :
   gardée (elle refuse elle-même), brute (appelée seulement par sa fonction gardée), ou
   exemptée avec sa raison ;
2. une fonction brute n'est appelée, dans le code de l'application, que par sa fonction
   gardée ;
3. une fonction gardée reçoit l'auteur du geste et appelle son garde-fou ;
4. chaque route qui atteint une de ces écritures passe par une fonction gardée, ou est
   listée avec sa raison ; aucun outil MCP n'en atteint.

Une nouvelle écriture, une nouvelle route ou un nouvel outil qui touche ces données fait
échouer ce test tant qu'il n'est pas rangé ici : la prochaine route voisine est vue à sa
création.
"""

from __future__ import annotations

import ast
import inspect
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from starlette.routing import BaseRoute

import ossie_studio
from ossie_studio.app import create_app
from tests.conftest import make_settings

PKG = "ossie_studio"
SRC = Path(ossie_studio.__file__).parent

# Une écriture SQL sur les données qui donnent des droits. Pour `users`, seules comptent les
# colonnes du profil et de l'état actif (le dernier administrateur actif) ; la création et la
# suppression d'un compte aussi.
_WRITE = re.compile(
    r"(?is)\b(INSERT\s+INTO|DELETE\s+FROM|UPDATE)\s+"
    r"(users|user_teams|teams|space_team_profiles|oidc_role_mappings|profiles|signup_\w+)\b"
)
_USER_RIGHTS_COLUMNS = re.compile(
    r"(?is)^[^;]*?\bSET\b.*?\b(profile_id|profile_pinned|disabled_at)\b"
)

# Fonction gardée → les garde-fous qu'elle appelle elle-même, avant d'écrire.
GUARDED: dict[str, set[str]] = {
    "users.service.assign_user_profile": {
        "resolve_profile_grant_refusal",
        "resolve_personal_admin_removal_refusal",
    },
    "users.service.db_remove_pin": {"resolve_pin_removal_refusal"},
    "users.service.db_disable_account": {"db_ensure_active_admin_remains"},
    "users.departure.db_delete_account": {"db_ensure_active_admin_remains"},
    "teams.rights.add_member": {"resolve_team_join_refusal"},
    "teams.rights.remove_member": {"resolve_team_admin_removal_refusal"},
    "teams.rights.remove_team": {"resolve_team_admin_removal_refusal"},
    "teams.rights.change_team_profile": {
        "resolve_team_admin_removal_refusal",
        "resolve_team_profile_refusal",
    },
    "teams.rights.attach_space_team": {"resolve_team_profile_refusal"},
    "profiles.edits.new_profile": {"_refuse_if_exceeds"},
    "profiles.edits.edit_profile": {"_refuse_if_exceeds"},
    "profiles.edits.mark_default_profile": {"resolve_profile_grant_refusal"},
    "oidc.mapping.create_mapping": {"resolve_given_profile_refusal"},
    "oidc.mapping.remove_mapping": {"_refuse_if_connector_gives_beyond"},
    "oidc.mapping.order_mappings": {"_refuse_if_connector_gives_beyond"},
    "signup.settings.db_save": {"resolve_own_rights_refusal"},
    "signup.configs.db_replace_configs": {"resolve_own_rights_refusal"},
}

# Écriture brute → la seule fonction gardée qui l'appelle (les tests peuvent l'appeler pour
# préparer leurs données).
RAW: dict[str, str] = {
    "users.service.db_assign_profile": "users.service.assign_user_profile",
    "teams.service.db_add_user_team": "teams.rights.add_member",
    "teams.service.db_remove_user_team": "teams.rights.remove_member",
    "teams.service.db_delete_team": "teams.rights.remove_team",
    "teams.service.db_set_team_profile": "teams.rights.change_team_profile",
    "profiles.service.db_create_profile": "profiles.edits.new_profile",
    "profiles.service.db_update_profile": "profiles.edits.edit_profile",
    "profiles.service.db_set_default_profile": "profiles.edits.mark_default_profile",
    "oidc.mapping.db_create_mapping": "oidc.mapping.create_mapping",
    "oidc.mapping.db_delete_mapping": "oidc.mapping.remove_mapping",
    "oidc.mapping.db_reorder_mappings": "oidc.mapping.order_mappings",
}

# Écritures sans garde-fou de personne, et pourquoi.
EXEMPT: dict[str, str] = {
    "auth.service.db_create_bootstrap_admin": "premier démarrage : aucun auteur, aucun compte",
    "devtools.agent_account.ensure_agent_account": "outil de déploiement, hors de l'application",
    "oidc.mapping._apply_role_mapping": "connexion : applique les correspondances gardées",
    "oidc.service._db_provision_user": "première connexion : profil des correspondances gardées",
    "teams.service.apply_team_mapping": "connexion : équipes nommées par le fournisseur",
    "signup.service.confirm_signup": "inscription : applique les réglages gardés",
    "signup.arrival.db_join_arrival_team": "inscription : équipe des configurations gardées",
    "signup.settings.db_set_public_url": "adresse publique : ne donne aucun droit",
    "teams.service.db_get_or_create_team_by_name": "équipe nouvelle, sans profil",
    "teams.service.db_claim_team": "équipe nouvelle, sans profil",
    "teams.service.db_insert_team_manual": "équipe nouvelle, sans profil",
    "teams.service.db_rename_team": "libellé seulement",
    "teams.rights.db_detach_space_team": "retire des droits sur un espace ; pas de règle à ce jour",
    "users.service.db_enable_account": "réactiver un compte : réservé à l'administrateur",
    "profiles.service.db_delete_profile": "profil que plus aucun compte ni réglage n'utilise",
}

# Routes qui atteignent une écriture exemptée sans passer par une fonction gardée, et pourquoi.
ROUTES_WITHOUT_GUARD: dict[str, str] = {
    "POST /api/setup": "amorçage : le premier administrateur, sans auteur",
    "POST /api/auth/signup/confirm": "inscription : applique les réglages gardés",
    "PUT /api/public-url": "adresse publique : ne donne aucun droit",
    "POST /api/teams": "créer une équipe, sans profil",
    "PUT /api/teams/{team_id}": "renommer une équipe",
    "DELETE /api/spaces/{space_id}/teams/{team_id}": "détacher une équipe d'un espace",
    "DELETE /api/profiles/{profile_id}": "supprimer un profil inutilisé",
}


def _qual(name: str) -> str:
    return f"{PKG}.{name}"


@dataclass
class _Function:
    module: str
    node: ast.AST
    writes: list[str] = field(default_factory=list)
    calls: set[str] = field(default_factory=set)
    names: set[str] = field(default_factory=set)


def _modules() -> Iterator[tuple[str, Path]]:
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC.parent).with_suffix("")
        if "migrations" in rel.parts:
            continue
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts.pop()
        yield ".".join(parts), path


def _is_rights_write(sql: str) -> bool:
    for match in _WRITE.finditer(sql):
        if match.group(2).lower() != "users" or match.group(1).upper() != "UPDATE":
            return True
        if _USER_RIGHTS_COLUMNS.search(sql[match.end() :]):
            return True
    return False


def _imports(tree: ast.Module, module: str) -> tuple[dict[str, str], dict[str, str]]:
    """Noms importés (`from X import a as b` → b : X.a) et modules importés (alias : X)."""
    names: dict[str, str] = {}
    modules: dict[str, str] = {}
    package = module.rsplit(".", 1)[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = ".".join(
                    [*package.split(".")[: len(package.split(".")) - node.level + 1], base]
                )
            for alias in node.names:
                names[alias.asname or alias.name] = f"{base}.{alias.name}"
                modules[alias.asname or alias.name] = f"{base}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                modules[alias.asname or alias.name.split(".")[0]] = alias.name
    return names, modules


def _docstring_ids(tree: ast.Module) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            ids.add(id(node.value))
    return ids


@dataclass
class _Module:
    """Un module lu : ses imports, pour nommer en entier ce qu'appelle chaque fonction."""

    name: str
    tree: ast.Module
    names: dict[str, str]
    modules: dict[str, str]
    local: set[str]
    docstrings: set[int]

    def resolve(self, call: ast.expr) -> str | None:
        if isinstance(call, ast.Name):
            if call.id in self.names:
                return self.names[call.id]
            return f"{self.name}.{call.id}" if call.id in self.local else None
        if isinstance(call, ast.Attribute) and isinstance(call.value, ast.Name):
            target = self.modules.get(call.value.id)
            return f"{target}.{call.attr}" if target else None
        return None

    def function(self, node: ast.AST) -> _Function:
        fn = _Function(self.name, node)
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                if id(sub) not in self.docstrings and _is_rights_write(sub.value):
                    fn.writes.append(sub.value)
            elif isinstance(sub, ast.Call):
                if (target := self.resolve(sub.func)) is not None:
                    fn.calls.add(target)
                if isinstance(sub.func, ast.Name):
                    fn.names.add(sub.func.id)
                elif isinstance(sub.func, ast.Attribute):
                    fn.names.add(sub.func.attr)
        return fn


def _read(module: str, path: Path) -> _Module:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names, modules = _imports(tree, module)
    local = {
        n.name
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }
    return _Module(module, tree, names, modules, local, _docstring_ids(tree))


@cache
def _graph() -> dict[str, _Function]:
    functions: dict[str, _Function] = {}
    for name, path in _modules():
        module = _read(name, path)
        for node in module.tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions[f"{name}.{node.name}"] = module.function(node)
            elif isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        functions[f"{name}.{node.name}.{item.name}"] = module.function(item)
    return functions


def _reachable(start: str) -> set[str]:
    graph = _graph()
    seen: set[str] = set()
    todo = [start]
    while todo:
        current = todo.pop()
        if current in seen or current not in graph:
            continue
        seen.add(current)
        todo.extend(graph[current].calls)
    return seen


def _writers() -> set[str]:
    return {q for q, fn in _graph().items() if fn.writes}


def test_chaque_ecriture_des_droits_est_rangee() -> None:
    known = {_qual(q) for q in [*GUARDED, *RAW, *EXEMPT]}
    unlisted = sorted(_writers() - known)
    assert not unlisted, (
        "Écriture de droits hors du service gardé : à faire passer par une fonction de "
        f"`GUARDED`, ou à exempter avec sa raison : {unlisted}"
    )
    graph = _graph()
    stale = sorted(q for q in known if q not in graph)
    assert not stale, f"Fonction listée qui n'existe plus : {stale}"


def test_une_ecriture_brute_n_est_appelee_que_par_sa_fonction_gardee() -> None:
    raw = {_qual(r): _qual(g) for r, g in RAW.items()}
    wrong = sorted(
        f"{caller} → {callee}"
        for caller, fn in _graph().items()
        for callee in fn.calls & raw.keys()
        if caller != raw[callee]
    )
    assert not wrong, f"Écriture brute appelée sans son garde-fou : {wrong}"


@pytest.mark.parametrize("qual", sorted(GUARDED))
def test_une_fonction_gardee_recoit_l_auteur_et_appelle_son_garde_fou(qual: str) -> None:
    fn = _graph()[_qual(qual)]
    assert isinstance(fn.node, (ast.FunctionDef, ast.AsyncFunctionDef))
    params = [a.arg for a in fn.node.args.args + fn.node.args.kwonlyargs]
    assert "author" in params, f"{qual} doit recevoir l'auteur du geste"
    missing = GUARDED[qual] - fn.names
    assert not missing, f"{qual} n'appelle pas {sorted(missing)}"


def _api_routes(routes: list[BaseRoute]) -> Iterator[APIRoute]:
    """Les routes de l'application, y compris celles des routeurs inclus (FastAPI les garde
    dans le routeur d'origine, dont les chemins portent déjà le préfixe)."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif (included := getattr(route, "original_router", None)) is not None:
            yield from _api_routes(included.routes)


def _rights_routes() -> Iterator[tuple[str, set[str]]]:
    app = create_app(make_settings(Path("/nonexistent"), "postgresql://unused/unused"))
    targets = {_qual(q) for q in [*GUARDED, *EXEMPT]}
    routes = list(_api_routes(app.routes))
    assert len(routes) > 100, "les routes de l'application ne sont pas lues"
    for route in routes:
        endpoint = inspect.unwrap(route.endpoint)
        reach = _reachable(f"{endpoint.__module__}.{endpoint.__qualname__}")
        hit = reach & (targets | {_qual(q) for q in RAW})
        for method in sorted(route.methods & {"POST", "PUT", "PATCH", "DELETE"}):
            if hit:
                yield f"{method} {route.path}", reach


def test_chaque_route_qui_ecrit_des_droits_passe_par_le_service_garde() -> None:
    guarded = {_qual(q) for q in GUARDED}
    unguarded = sorted(
        key
        for key, reach in _rights_routes()
        if not reach & guarded and key not in ROUTES_WITHOUT_GUARD
    )
    assert not unguarded, (
        "Route qui écrit des droits sans passer par une fonction gardée : à faire passer par "
        f"le service, ou à lister avec sa raison : {unguarded}"
    )


def test_les_routes_sans_garde_fou_listees_existent() -> None:
    seen = {key for key, _reach in _rights_routes()}
    stale = sorted(set(ROUTES_WITHOUT_GUARD) - seen)
    assert not stale, f"Route listée qui n'écrit plus de droits ou n'existe plus : {stale}"


def test_aucun_outil_mcp_n_ecrit_des_droits() -> None:
    targets = {_qual(q) for q in [*GUARDED, *RAW, *EXEMPT]}
    hits = sorted(
        f"{qual} → {sorted(_reachable(qual) & targets)}"
        for qual in _graph()
        if qual.startswith(f"{PKG}.mcp_surface.") and _reachable(qual) & targets
    )
    assert not hits, (
        f"Un outil MCP écrit des droits : l'ajouter à ce test et au service gardé : {hits}"
    )
