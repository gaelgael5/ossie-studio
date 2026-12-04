"""Les liens des modules suivent la collecte (enabler 6c97ad98), de bout en bout :
création, ancre déplacée gardée, module supprimé, collecte sans changement.

Depuis la bascule (ticket 1e5b3664), la collecte ne produit plus de `.view.yaml` : les
liens se calculent depuis le module en base, et les ancres choisies vivent sous
`sources/<source>/views/`, dans le brouillon de la personne, que la collecte ne touche
pas.

Les modules sont fournis ici par le parseur de démonstration (`*.schema.json`) :
les vrais producteurs (`.csproj`, `.sqlproj`…) arrivent avec leurs tickets."""

from __future__ import annotations

import json
from pathlib import Path

from ossie_studio.models import GitSpace
from ossie_studio.parsers.application import module_links
from ossie_studio.parsers.conventions import dump_schema, load_schema
from ossie_studio.sources.module_views import module_view_path
from tests.draft_helpers import DraftCollector
from tests.test_collect_service import (
    _assert_no_raw_in_work,
    _base_branch,
    _collect,
    _draft,
    _make_bare_with,
    _push,
    _raw,
)
from tests.test_collect_service import setup as setup  # fixture réutilisée

MOVED = {"from": "auto", "to": {"side": "top", "at": 0.5}}


def _module(name: str, deps: list[str]) -> str:
    return json.dumps(
        {
            "title": name,
            "x-kind": "module",
            # Pas « csharp » : les modules C# viennent des seuls `.csproj` de la source.
            "x-language": "demo",
            "x-source": [{"file": f"src/{name}/{name}.csproj"}],
            "x-module": {
                "project": f"src/{name}/{name}.csproj",
                "nature": "library",
                "dependencies": [
                    {"project": f"src/{d}/{d}.csproj", "module": f"module-{d.lower()}.schema.yaml"}
                    for d in deps
                ],
            },
        }
    )


def _links(raw: Path, name: str) -> list[str] | None:
    """Les liens d'un module, calculés depuis son objet en base (copie de lecture)."""
    file = raw / f"module-{name}.schema.yaml"
    return module_links(load_schema(file.read_text(encoding="utf-8"))) if file.is_file() else None


async def test_les_liens_suivent_les_modules_les_ancres_restent(
    setup: tuple[DraftCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    src, work = _make_bare_with(
        tmp_path,
        "src",
        {
            "module-api.schema.json": _module("Api", ["Domain", "Infra"]),
            "module-domain.schema.json": _module("Domain", []),
            "module-infra.schema.json": _module("Infra", []),
        },
    )
    await _collect(collector, space, src)
    raw = _raw(tmp_path, space)
    assert _links(raw, "api") == ["module-domain.schema.yaml", "module-infra.schema.yaml"]
    assert _links(raw, "domain") == []
    # Plus aucun `.view.yaml` produit, ni en base ni dans le volume de travail.
    assert not list(raw.rglob("*.view.yaml"))
    _assert_no_raw_in_work(tmp_path)

    # Une personne déplace l'ancre d'arrivée du lien Api → Domain : dans son brouillon,
    # sous views/, avec la seule ancre choisie.
    anchors = {"links": {"module-domain.schema.yaml": MOVED}}
    view = module_view_path("api", "module-api")
    assert view == "sources/api/views/module-api.view.yaml"

    def move(root: Path) -> None:
        target = root / view
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(dump_schema(anchors), encoding="utf-8")

    await collector.dw.commit_to_branch(
        space.id, "work/principale", space.repo_url, "x", None, "a", "a", "ancre", move
    )
    draft = await _draft(collector)
    assert load_schema(draft[1][view] or b"") == anchors

    # Collecte sans changement : rien n'est réécrit, l'ancre reste.
    again = await _collect(collector, space, src)
    assert (again.added, again.modified, again.deleted) == (0, 0, 0)
    assert await _draft(collector) == draft

    # Infra disparaît de la source : le lien n'est plus calculé ; le fichier des ancres
    # n'est pas touché par la collecte.
    (work / "module-infra.schema.json").unlink()
    (work / "module-api.schema.json").write_text(_module("Api", ["Domain"]), encoding="utf-8")
    _push(work)
    await _collect(collector, space, src)
    assert _links(raw, "api") == ["module-domain.schema.yaml"]
    assert _links(raw, "infra") is None
    assert await _draft(collector) == draft
    assert not list(raw.rglob("*.view.yaml"))
