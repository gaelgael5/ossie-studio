"""Recherche plein texte de l'explorateur raw sur les contrats complets (Gael,
02/12/2026 : « quand on intègre des contrats via git, quand je fais des recherches
sur des mots clés rien ne ressort ») : nom d'origine, titre, version, chemin ;
chaque mot tapé, sans casse ni accents ; arbre filtré ; objets inchangés pour un
seul mot."""

from __future__ import annotations

from pathlib import Path

from ossie_studio.sources.explorer import (
    ExplorerContract,
    SearchCriteria,
    SourceIndex,
    build_source_index,
    match_counts,
    search_contracts,
    search_objects,
)
from ossie_studio.sources.text_search import fold, query_words, text_matches
from tests.test_raw_explorer import _git_files, _write

FULL = "contrat.full.openapi.yaml"
PICKUP = ExplorerContract(
    path=f"openapi_pickup_modules_ingress_v0.3.{FULL}",
    source="docs/specs/openapi_pickup_modules_ingress_v0.3.yaml",
    title="Pickup modules inbound events API (Anglais)",
    version="0.3",
    operations=4,
)
TRACKING = ExplorerContract(
    path=f"tracking/openapi_tracking_v0.39.{FULL}",
    source="docs/specs/tracking/openapi_tracking_v0.39.yaml",
    title="FastTrack - Tracking API — Évènements",
    version="2.0.0",
    operations=16,
)
SDL = ExplorerContract(
    path="graph/contrat.full.graphql",
    source="docs/graph/pickup.graphql",
    title="Pickup graph",
    version="",
    operations=2,
    format="graphql",
)


def _index(tmp_path: Path) -> SourceIndex:
    _write(tmp_path, _git_files())
    index = build_source_index(tmp_path, "app", "origin")
    index.folders["src/Domain"].contracts = [PICKUP]
    index.folders["src"].contracts = [TRACKING, SDL]
    return index


def _found(index: SourceIndex, criteria: SearchCriteria, path: str = "") -> list[str]:
    return [c.path for _folder, c in search_contracts(index, criteria, path)]


def test_un_contrat_se_trouve_par_les_mots_de_son_nom_d_origine(tmp_path: Path) -> None:
    index = _index(tmp_path)
    assert _found(index, SearchCriteria(text="pickup ingress")) == [PICKUP.path]
    assert _found(index, SearchCriteria(text="INGR modules")) == [PICKUP.path]


def test_par_son_titre_sans_casse_ni_accents(tmp_path: Path) -> None:
    index = _index(tmp_path)
    assert _found(index, SearchCriteria(text="inbound events")) == [PICKUP.path]
    assert _found(index, SearchCriteria(text="evenements tracking")) == [TRACKING.path]


def test_tous_les_mots_doivent_apparaitre(tmp_path: Path) -> None:
    index = _index(tmp_path)
    assert _found(index, SearchCriteria(text="pickup tracking")) == []
    # « pickup » seul : le contrat OpenAPI et le contrat GraphQL.
    assert sorted(_found(index, SearchCriteria(text="pickup"))) == sorted([PICKUP.path, SDL.path])


def test_la_famille_filtre_les_contrats_par_format(tmp_path: Path) -> None:
    index = _index(tmp_path)
    assert _found(index, SearchCriteria(text="pickup", family="graphql")) == [SDL.path]
    assert _found(index, SearchCriteria(text="pickup", family="openapi")) == [PICKUP.path]


def test_un_critere_propre_aux_objets_ecarte_les_contrats(tmp_path: Path) -> None:
    index = _index(tmp_path)
    for criteria in (
        SearchCriteria(text="pickup", tag="technique/service"),
        SearchCriteria(text="pickup", kind="enum"),
        SearchCriteria(text="pickup", changed=True),
        SearchCriteria(tag="technique/service"),
    ):
        assert _found(index, criteria) == []


def test_sans_texte_aucun_contrat(tmp_path: Path) -> None:
    assert _found(_index(tmp_path), SearchCriteria(text="   ")) == []


def test_la_portee_d_un_dossier_compte_ses_sous_dossiers(tmp_path: Path) -> None:
    index = _index(tmp_path)
    criteria = SearchCriteria(text="api")
    assert _found(index, criteria, "src/Domain") == [PICKUP.path]
    assert sorted(_found(index, criteria, "src")) == sorted([TRACKING.path, PICKUP.path])
    assert _found(index, criteria, "sr") == []


def test_l_arbre_filtre_mene_aux_contrats_trouves(tmp_path: Path) -> None:
    counts = match_counts(_index(tmp_path), SearchCriteria(text="ingress"))
    assert counts == {"": 1, "src": 1, "src/Domain": 1}


def test_les_objets_suivent_la_meme_regle_un_mot_comme_avant(tmp_path: Path) -> None:
    index = _index(tmp_path)

    def files(text: str) -> list[str]:
        return [o.file for _f, o in search_objects(index, SearchCriteria(text=text))]

    assert files("ORD") == ["order.schema.yaml"]
    assert files("order schema") == ["order.schema.yaml"]
    assert files("order zzz") == []


def test_comparaison_plein_texte() -> None:
    assert fold("Évènement ÇA") == "evenement ca"
    assert query_words("  Pickup   Modules ") == ["pickup", "modules"]
    assert text_matches([], ["x"])
    assert text_matches(["ab", "cd"], ["xxabxx", "", "yycd"])
    assert not text_matches(["ab", "zz"], ["ab"])
