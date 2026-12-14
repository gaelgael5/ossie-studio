"""Export d'un modèle en Mermaid (epic fcb186f5, ticket db06b8e6) : flowchart ArchiMate
stylé d'une vue, versions 11 et 10, libellés échappés, cadres en sous-graphes, notes et
références cassées comptées ; la route en lecture seule."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.cartographie import export_theme
from ossie_studio.cartographie.catalog import catalog
from ossie_studio.cartographie.diagram import Connection, Diagram, Node, View
from ossie_studio.cartographie.export_mermaid import ExportError, label_text, model_to_mermaid
from ossie_studio.cartographie.export_plantuml import macro_of, model_to_plantuml
from ossie_studio.cartographie.labels import TypeLabel
from ossie_studio.cartographie.model import CartoObject
from tests.space_fixture import ApiSpace, forge_edit
from tests.test_cartographie_models import space  # noqa: F401 — même espace que les modèles

ARCHIMATE = {
    "application": "ApplicationComponent",
    "processus": "BusinessProcess",
    "sert": "Serving",
}


def _objects() -> dict[str, CartoObject]:
    return {
        "APP-CRM": CartoObject("APP-CRM", "application", 'CRM "pro" <v2>'),
        "PRC-VENTE": CartoObject("PRC-VENTE", "processus", "Vendre"),
        "REL-SERT": CartoObject("REL-SERT", "sert", "", source="APP-CRM", target="PRC-VENTE"),
    }


def _diagram(nodes: list[Node], connections: list[Connection]) -> Diagram:
    return Diagram(
        id="MOD-A",
        rules="r",
        graphic="g",
        views=[View("V1", "Vue 1", nodes=nodes, connections=connections), View("V2", "Vide")],
    )


def test_flowchart_stylé_en_version_11() -> None:
    diagram = _diagram(
        [Node("N1", element="APP-CRM"), Node("N2", element="PRC-VENTE")],
        [Connection("C1", "REL-SERT", "N1", "N2")],
    )
    result = model_to_mermaid(diagram, _objects(), ARCHIMATE, catalog())
    lines = result.text.splitlines()
    # Le thème d'Ossie d'abord (Gael, 08/12/2026), puis le diagramme.
    assert lines[0].startswith('%%{init: {"theme": "base"') and lines[0].endswith("}%%")
    assert '"primaryColor": "#ffffff"' in lines[0]
    assert lines[1] == "flowchart LR"
    assert (
        '  n_N1@{ shape: rect, label: "CRM #quot;pro#quot; #lt;v2#gt;<br/>'
        '<small>Composant applicatif</small>" }' in lines
    )
    assert '  n_N2@{ shape: rounded, label: "Vendre<br/><small>Processus métier</small>" }' in lines
    # Relation sans nom ni étiquette réglée : flèche sans libellé, comme sur le dessin.
    assert "  n_N1 --> n_N2" in lines
    assert "  class n_N1 application" in lines and "  class n_N2 business" in lines
    assert (
        "  classDef application fill:#ffffff,stroke:#0072b2,stroke-width:2px,color:#0d1c26" in lines
    )
    assert "  linkStyle default stroke:#4f626e,color:#0a5a56" in lines
    assert (result.nodes, result.connections, result.skipped, result.view) == (2, 1, {}, "V1")


def test_version_10_sans_forme_propre_a_la_11() -> None:
    diagram = _diagram([Node("N1", element="APP-CRM"), Node("N2", element="PRC-VENTE")], [])
    text = model_to_mermaid(diagram, _objects(), ARCHIMATE, catalog(), version="10").text
    assert "@{" not in text
    assert (
        '  n_N1["CRM #quot;pro#quot; #lt;v2#gt;<br/><small>Composant applicatif</small>"]' in text
    )
    assert '  n_N2("Vendre<br/><small>Processus métier</small>")' in text


def test_cadre_en_sous_graphe_note_et_references_cassees_comptees() -> None:
    diagram = _diagram(
        [
            Node("F1", frame="Ventes", children=[Node("N1", element="APP-CRM")]),
            Node("T1", note="À revoir"),
            Node("N9", element="DISPARU"),
        ],
        [Connection("C1", "REL-SERT", "N1", "N9"), Connection("C2", "REL-INCONNUE", "N1", "N1")],
    )
    result = model_to_mermaid(diagram, _objects(), ARCHIMATE, catalog())
    lines = result.text.splitlines()
    assert '  subgraph n_F1["Ventes"]' in lines
    assert lines.index('  subgraph n_F1["Ventes"]') < lines.index("  end")
    assert any(line.startswith("    n_N1@{") for line in lines)  # dans le cadre
    assert result.skipped == {"notes": 1, "elements": 1, "connections": 2}


def test_vue_choisie_vue_inconnue_version_inconnue() -> None:
    diagram = _diagram([Node("N1", element="APP-CRM")], [])
    assert model_to_mermaid(
        diagram, _objects(), ARCHIMATE, catalog(), view_id="V2"
    ).text.splitlines()[1:] == ["flowchart LR"]
    with pytest.raises(ExportError) as unknown:
        model_to_mermaid(diagram, _objects(), ARCHIMATE, catalog(), view_id="V9")
    assert unknown.value.code == "export_view_unknown"
    with pytest.raises(ExportError) as version:
        model_to_mermaid(diagram, _objects(), ARCHIMATE, catalog(), version="9")
    assert version.value.code == "export_version_unknown"
    with pytest.raises(ExportError) as none:
        model_to_mermaid(Diagram("M", "r", "g"), {}, {}, catalog())
    assert none.value.code == "export_view_missing"


def test_type_nomme_par_l_espace_et_couleurs_reglees() -> None:
    # Gael, 08/12/2026 : le sous-titre est le type Ossie (« Application »), pas le type
    # ArchiMate (« Application Component ») ; les couleurs réglées remplacent le thème.
    diagram = _diagram(
        [Node("N1", element="APP-CRM"), Node("N2", element="PRC-VENTE")],
        [Connection("C1", "REL-SERT", "N1", "N2")],
    )
    titles = {"application": "Application", "sert": "Dessert"}
    theme = {"layer_application": "#123456", "node_fill": "#fafafa"}
    text = model_to_mermaid(
        diagram, _objects(), ARCHIMATE, catalog(), titles=titles, theme=theme
    ).text
    assert "<small>Application</small>" in text
    # Type sans titre : le type ArchiMate en repli.
    assert "<small>Processus métier</small>" in text
    # Le titre du type ne nomme plus la flèche : elle porte ce que montre le dessin.
    assert "Dessert" not in text
    assert "classDef application fill:#fafafa,stroke:#123456" in text


def test_fleche_avec_les_etiquettes_du_dessin() -> None:
    """Gael (12/12/2026) : l'export « ne reflète pas les labels qu'il y a dans le document ».
    Étiquettes réglées sur le type de relation : leurs valeurs, dans l'ordre, sans les vides ;
    sans réglage, le nom de la relation."""
    objects = {
        **_objects(),
        "REL-SERT": CartoObject(
            "VNT-0007-1", "sert", "transmet les ventes du jour",
            properties={"canal": ["kafka", "rest"]}, source="APP-CRM", target="PRC-VENTE",
        ),
    }  # fmt: skip
    diagram = _diagram(
        [Node("N1", element="APP-CRM"), Node("N2", element="PRC-VENTE")],
        [Connection("C1", "REL-SERT", "N1", "N2")],
    )
    labels = {
        "sert": [
            TypeLabel("$.cle"),
            TypeLabel("$.nom"),
            TypeLabel("$.proprietes.absente"),
            TypeLabel("$.proprietes.canal"),
            TypeLabel("via <bus>"),
        ]
    }
    mermaid = model_to_mermaid(diagram, objects, ARCHIMATE, catalog(), labels=labels).text
    assert (
        '  n_N1 -->|"VNT-0007-1<br/>transmet les ventes du jour<br/>kafka, rest<br/>'
        'via #lt;bus#gt;"| n_N2' in mermaid.splitlines()
    )
    plantuml = model_to_plantuml(diagram, objects, ARCHIMATE, catalog(), labels=labels).text
    assert (
        'Rel_Serving(n_N1, n_N2, "VNT-0007-1\\ntransmet les ventes du jour\\nkafka, rest'
        '\\nvia <bus>")' in plantuml.splitlines()
    )
    # Sans étiquette réglée : le nom de la relation, comme sur le dessin.
    plain = model_to_mermaid(diagram, objects, ARCHIMATE, catalog()).text
    assert '  n_N1 -->|"transmet les ventes du jour"| n_N2' in plain.splitlines()


def test_identifiants_surs_et_uniques() -> None:
    diagram = _diagram([Node("a-b", element="APP-CRM"), Node("a_b", element="PRC-VENTE")], [])
    text = model_to_mermaid(diagram, _objects(), ARCHIMATE, catalog()).text
    assert "n_a_b@{" in text and "n_a_b_2@{" in text


def test_libelles_echappes() -> None:
    assert label_text('A "b" <c> #1\nsuite') == "A #quot;b#quot; #lt;c#gt; #35;1 suite"


def test_libelles_barre_oblique_inverse_et_accent_grave_en_entites() -> None:
    # Ticket e19129ab : `\` ouvre un échappement YAML dans le bloc `@{ … }` de la 11, et
    # `"` suivi d'un accent grave ouvre une chaîne Markdown dans la 10.
    assert label_text(r"CORP\svc-crm") == "CORP#92;svc-crm"
    assert label_text("Lecteur C:\\") == "Lecteur C:#92;"
    assert label_text("`crm`") == "#96;crm#96;"
    assert label_text('M \\ "x" #1 <b>\nsuite') == "M #92; #quot;x#quot; #35;1 #lt;b#gt; suite"
    # Sans caractère particulier : mêmes octets qu'avant.
    assert label_text("Boutique en ligne : accès/écriture") == "Boutique en ligne : accès/écriture"


@pytest.mark.parametrize("frame", ["", "   "])
def test_cadre_sans_titre_garde_un_libelle_non_vide(frame: str) -> None:
    diagram = _diagram([Node("F1", frame=frame, children=[Node("N1", element="APP-CRM")])], [])
    for version in ("10", "11"):
        text = model_to_mermaid(diagram, _objects(), ARCHIMATE, catalog(), version=version).text
        assert '  subgraph n_F1[" "]' in text.splitlines(), version


GOLDEN = Path(__file__).parent / "fixtures" / "export_mermaid"
_ODD_NAMES = {
    "APP-UNC": r"\\srv01\partage",
    "APP-DOM": r"CORP\svc-crm",
    "APP-LECTEUR": "Lecteur C:\\",
    "APP-TICK": "`crm`",
    "APP-MIX": 'M \\ "x" #1 <b>\nsuite',
}


def _odd_model() -> tuple[Diagram, dict[str, CartoObject]]:
    objects = {key: CartoObject(key, "application", name) for key, name in _ODD_NAMES.items()}
    objects["PRC-VENTE"] = CartoObject("PRC-VENTE", "processus", "Vendre")
    objects["REL-SERT"] = CartoObject("REL-SERT", "sert", "", source="APP-DOM", target="PRC-VENTE")
    nodes = [Node(f"N-{key}", element=key) for key in _ODD_NAMES]
    frames = [
        Node("F1", frame="", children=[Node("N-VENTE", element="PRC-VENTE")]),
        Node("F2", frame="   ", children=nodes[:2]),
    ]
    link = Connection("C1", "REL-SERT", "N-APP-DOM", "N-VENTE")
    return _diagram(frames + nodes[2:], [link]), objects


@pytest.mark.parametrize("version", ["10", "11"])
def test_libelles_particuliers_egaux_au_fichier_d_or(version: str) -> None:
    """Ticket e19129ab : le fichier d'or est relu par la bibliothèque `mermaid` du frontend
    (`frontend/src/exportMermaidText.test.ts`), qui refuse un texte illisible."""
    diagram, objects = _odd_model()
    text = model_to_mermaid(diagram, objects, ARCHIMATE, catalog(), version=version).text
    assert text == (GOLDEN / f"libelles_particuliers_v{version}.mmd").read_text("utf-8")


@pytest.mark.parametrize("bad", ["#fff\n", "#ffffff\n", " #fff", "#fff ", "#ggg"])
def test_couleur_hors_forme_exacte_refusee(bad: str) -> None:
    # Ticket 3535728a : `$` admettait un saut de ligne final, recopié dans `classDef`.
    with pytest.raises(export_theme.ThemeError) as refused:
        export_theme.check({"node_fill": bad})
    assert refused.value.fields == ["node_fill"]


def test_couleurs_valides_en_minuscules_et_valeur_rangee_invalide_ignoree() -> None:
    assert export_theme.check({"node_fill": "#FFF", "line": "#4F626E"}) == {"node_fill": "#fff"}
    assert export_theme.check({"layer_application": "#0072b2"}) == {}  # égale au thème
    # Une valeur déjà rangée avec un saut de ligne : le thème d'Ossie la remplace.
    theme = export_theme.merged({"node_fill": "#fff\n", "line": "#123456"})
    assert (theme["node_fill"], theme["line"]) == (export_theme.OSSIE_THEME["node_fill"], "#123456")


def _url(target: ApiSpace, rest: str = "") -> str:
    return f"{target.base}/cartographie/modeles{rest}"


async def test_route_export_mermaid(space: ApiSpace) -> None:  # noqa: F811
    answer = await space.client.get(_url(space, "/boutique-applicatif/export"))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["filename"] == "boutique-applicatif-cooperation-applicative.mmd"
    assert body["views"] == [
        {"id": "VUE-COOPERATION", "name": "Coopération applicative"},
        {"id": "VUE-2", "name": ""},
    ]
    assert (body["view"], body["nodes"], body["connections"]) == ("VUE-COOPERATION", 2, 1)
    # La flèche porte le nom de la relation, comme le dessin (plus le type « Accès »).
    assert '|"Écrit la commande"|' in body["text"] and "Boutique en ligne" in body["text"]
    assert '|"Accès"|' not in body["text"]
    # Le type de l'espace (« Application »), pas le type ArchiMate (Gael, 08/12/2026).
    assert "<small>Application</small>" in body["text"]
    assert "Application Component" not in body["text"]
    v10 = await space.client.get(
        _url(space, "/boutique-applicatif/export"), params={"version": "10", "vue": "VUE-2"}
    )
    assert v10.json()["text"].splitlines()[1:] == ["flowchart LR"]
    # Lecture seule : rien dans le brouillon.
    draft = (await space.client.get(f"{space.base}/draft")).json()
    assert draft["objects"] == []


async def test_route_refus_nommes(space: ApiSpace) -> None:  # noqa: F811
    for params, code, status in (
        ({"format": "png"}, "export_format_unknown", 422),
        ({"genre": "c4"}, "export_genre_unknown", 422),
        ({"version": "9"}, "export_version_unknown", 422),
        ({"vue": "AUCUNE"}, "export_view_unknown", 404),
    ):
        refused = await space.client.get(_url(space, "/boutique-applicatif/export"), params=params)
        assert (refused.status_code, refused.json()["error"]) == (status, code), params
    missing = await space.client.get(_url(space, "/absent/export"))
    assert missing.status_code == 404
    formats = await space.client.get(_url(space, "/export/formats"))
    assert formats.json() == {
        "formats": {
            "mermaid": {"genres": ["flowchart"], "versions": ["11", "10"]},
            "plantuml": {"genres": ["archimate"], "versions": ["1.2023+"]},
            # Rendu par l'écran (ticket aa46a2bf), jamais par `/export`.
            "svg": {"genres": ["view"], "versions": ["1.1"], "client": True},
        }
    }
    svg = await space.client.get(
        _url(space, "/boutique-applicatif/export"), params={"format": "svg"}
    )
    assert (svg.status_code, svg.json()["error"]) == (422, "export_format_unknown")


# --- PlantUML (ticket 410c205e) -------------------------------------------------------


def test_plantuml_bibliotheque_archimate() -> None:
    objects = {
        **_objects(),
        "REL-ECRIT": CartoObject("REL-ECRIT", "acces", "Écrit", properties={"acces": "Write"}),
        "J1": CartoObject("J1", "jonction", "", properties={"jonction": "Or"}),
    }
    arch = {**ARCHIMATE, "acces": "Access", "jonction": "Junction"}
    diagram = _diagram(
        [
            Node("F1", frame="Ventes", children=[Node("N1", element="APP-CRM")]),
            Node("N2", element="PRC-VENTE"),
            Node("N3", element="J1"),
            Node("T1", note="x"),
        ],
        [Connection("C1", "REL-SERT", "N1", "N2"), Connection("C2", "REL-ECRIT", "N2", "N1")],
    )
    result = model_to_plantuml(diagram, objects, arch, catalog())
    lines = result.text.splitlines()
    assert lines[:2] == ["@startuml", "!include <archimate/Archimate>"] and lines[-1] == "@enduml"
    assert 'Grouping(n_F1, "Ventes") {' in lines
    assert "  Application_Component(n_N1, \"CRM 'pro' <v2>\")" in lines
    assert 'Business_Process(n_N2, "Vendre")' in lines
    assert 'Junction_Or(n_N3, " ")' in lines
    assert 'Rel_Serving(n_N1, n_N2, "")' in lines
    assert 'Rel_Access_w(n_N2, n_N1, "Écrit")' in lines
    assert (result.nodes, result.connections, result.skipped) == (3, 2, {"notes": 1})


def test_plantuml_nom_des_macros() -> None:
    assert macro_of("ApplicationComponent", "application") == "Application_Component"
    assert macro_of("TechnologyService", "technology") == "Technology_Service"
    assert macro_of("Node", "technology") == "Technology_Node"
    assert macro_of("DataObject", "application") == "Application_DataObject"
    assert macro_of("ImplementationEvent", "implementation") == "Implementation_Event"
    assert macro_of("Location", "other") == "Other_Location"
    assert macro_of("Grouping", "other") == "Grouping"
    assert macro_of("Inconnu", "") is None


def test_plantuml_version_inconnue() -> None:
    with pytest.raises(ExportError):
        model_to_plantuml(_diagram([], []), {}, {}, catalog(), version="0")


async def test_route_export_plantuml(space: ApiSpace) -> None:  # noqa: F811
    answer = await space.client.get(
        _url(space, "/boutique-applicatif/export"), params={"format": "plantuml"}
    )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["filename"].endswith(".puml")
    assert 'Application_Component(n_N1, "Boutique en ligne")' in body["text"]
    assert 'Rel_Access_w(n_N1, n_N2, "Écrit la commande")' in body["text"]


async def test_route_export_reprend_les_etiquettes_du_type(space: ApiSpace) -> None:  # noqa: F811
    """Par la route : les étiquettes réglées sur le type de relation (fichier d'extension)
    nomment la flèche en Mermaid comme en PlantUML."""
    forge_edit(
        space,
        {"cartographie/types/acces.extend.yaml": "etiquettes:\n- valeur: $.cle\n- valeur: $.nom\n"},
    )
    url = _url(space, "/boutique-applicatif/export")
    mermaid = (await space.client.get(url)).json()["text"]
    # Un accès est une relation « faible » : trait pointillé.
    assert '-.->|"REL-ECRIT-COMMANDE<br/>Écrit la commande"|' in mermaid
    plantuml = (await space.client.get(url, params={"format": "plantuml"})).json()["text"]
    assert '"REL-ECRIT-COMMANDE\\nÉcrit la commande")' in plantuml


async def test_couleurs_reglees_puis_theme_d_ossie(space: ApiSpace) -> None:  # noqa: F811
    # Page « Couleurs des exports » (Gael, 08/12/2026) : le thème d'Ossie par défaut.
    base = "/api/settings/export-theme/mermaid"
    initial = (await space.client.get(base)).json()
    assert initial["colors"] == initial["defaults"] and initial["changed"] == []
    refused = await space.client.put(base, json={"colors": {"node_fill": "rouge"}})
    assert (refused.status_code, refused.json()["error"]) == (400, "export_theme_invalid")
    # Ticket 3535728a : un saut de ligne final passait le contrôle et coupait l'export.
    refused = await space.client.put(base, json={"colors": {"node_fill": "#fff\n"}})
    assert refused.status_code == 400
    assert refused.json()["error_args"] == {"fields": ["node_fill"]}
    assert (await space.client.get(base)).json()["changed"] == []
    saved = await space.client.put(
        base, json={"colors": {"layer_application": "#123456", "line": "#4f626e"}}
    )
    # Une couleur égale au thème d'Ossie n'est pas gardée : elle le suit.
    assert saved.json()["changed"] == ["layer_application"]
    text = (await space.client.get(_url(space, "/boutique-applicatif/export"))).json()["text"]
    assert "stroke:#123456" in text
    reset = await space.client.delete(base)
    assert reset.json()["changed"] == []
    text = (await space.client.get(_url(space, "/boutique-applicatif/export"))).json()["text"]
    assert "stroke:#0072b2" in text
