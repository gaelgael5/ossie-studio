"""Calcul de la fiche Markdown d'un objet à partir d'un gabarit, et son aperçu (epic
bc81f597 « Producteurs de contenu », ticket 5e7cb508).

Jeu de test du ticket : « Portail client » (application) a trois propriétés dont une vide,
envoie un flux à « Paiement » et en reçoit un de « Annuaire »."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.fiches import (
    computed_title,
    estimate_tokens,
    fiche_preview,
    render_fiche,
    type_tree,
)
from ossie_studio.cartographie.gabarits import Case, Gabarit, Seen
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.space import Cartographie, read_cartographie
from tests.space_fixture import ApiSpace, forge_edit, make_api_space

BASE = "https://ossie.example"


def _obj(type_slug: str, key: str, name: str, extra: str = "") -> tuple[str, str]:
    return (
        f"cartographie/objets/{type_slug}/{key.lower()}.yaml",
        f"cle: {key}\ntype: {type_slug}\nnom: {name}\n{extra}",
    )


def _rel(type_slug: str, key: str, source: str, target: str) -> tuple[str, str]:
    return _obj(type_slug, key, key, f"source: {source}\ncible: {target}\n")


FILES: dict[str, str] = {
    "cartographie/types/application.schema.yaml": (
        "title: Application\n"
        "x-archimate: ApplicationComponent\n"
        "properties:\n"
        "  criticite:\n"
        "    type: string\n"
        "    title: Criticité\n"
        "  cout:\n"
        "    type: number\n"
        "    title: Coût annuel\n"
        "  adresse:\n"
        "    type: string\n"
    ),
    "cartographie/types/flux.schema.yaml": "title: Flux\nx-archimate: Flow\n",
    # « contrat » coché (ticket 0318d40d) : l'arbre du flux garde la ligne des contrats.
    "cartographie/types/flux.extend.yaml": "liens_permis:\n- contrat\n",
    "cartographie/types/sert.schema.yaml": "title: Sert\nx-archimate: Serving\n",
    **dict(
        [
            _obj(
                "application",
                "PORTAIL-CLIENT",
                "Portail client",
                "documentation: |-\n  Le portail des clients.\n\n  Ouvert la nuit.\n"
                "proprietes:\n  criticite: haute\n  cout: 1200.0\n  adresse: ''\n",
            ),
            _obj("application", "PAIEMENT", "Paiement"),
            _obj("application", "ANNUAIRE", "Annuaire"),
            _obj("application", "ISOLE", "Isolé", "proprietes:\n  criticite: basse\n"),
            _rel("flux", "F1", "application/PORTAIL-CLIENT", "application/PAIEMENT"),
            _rel("flux", "F2", "application/ANNUAIRE", "application/PORTAIL-CLIENT"),
        ]
    ),
}

PORTAIL = "cartographie/objets/application/portail-client.yaml"


def _write(root: Path, files: dict[str, str]) -> None:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _write(tmp_path, FILES)
    return tmp_path


def _link(obj: CartoObject) -> str:
    return f"{BASE}/cartographie/objets/{obj.type}/{obj.key}?espace=essai"


def _fiche(space: Cartographie, ref: str, gabarit: Gabarit) -> str:
    obj = space.objects[ref][1]
    return render_fiche(space, obj, gabarit, type_tree(space, obj.type), _link)


# --- Critère 1 : l'arbre d'un type --------------------------------------------------------


def test_l_arbre_propose_les_proprietes_et_deux_cases_par_relation(root: Path) -> None:
    space = read_cartographie(root)
    tree = type_tree(space, "application")
    assert [(p.name, p.label) for p in tree.properties] == [
        ("criticite", "Criticité"),
        ("cout", "Coût annuel"),
        ("adresse", "adresse"),
    ]
    cases = [(c.case, c.relation_title, c.computed_title) for c in tree.cases]
    # Par libellé du type de relation, puis l'objet source avant l'objet cible.
    assert cases == [
        (Case("flux", "sortantes"), "Flux", "Flux : transmet à"),
        (Case("flux", "entrantes"), "Flux", "Flux : reçoit de"),
        (Case("sert", "sortantes"), "Sert", "Sert : sert"),
        (Case("sert", "entrantes"), "Sert", "Sert : servi par"),
    ]
    flux_out, flux_in = tree.cases[0], tree.cases[1]
    assert flux_out.computed_title != flux_in.computed_title
    assert tree.payload()["relations"][0] == {
        "relation": "flux",
        "sens": "sortantes",
        "titre_relation": "Flux",
        "titre_calcule": "Flux : transmet à",
        # Ticket 6991e1d8 : les propriétés du type de relation (un flux qui permet les
        # contrats a la ligne `contrats`, tickets 38b57b11 et 0318d40d).
        "proprietes": [{"nom": "contrats", "libelle": "Contrats"}],
    }
    contracts = ("contrats",)
    assert tree.seen() == Seen(
        ("criticite", "cout", "adresse"),
        tuple(c.case for c in tree.cases),
        ((Case("flux", "sortantes"), contracts), (Case("flux", "entrantes"), contracts)),
    )


def test_une_case_n_est_proposee_que_si_la_relation_est_permise_dans_ce_sens(
    tmp_path: Path,
) -> None:
    """Un accès va d'une application vers une donnée : la donnée n'a que la case « l'objet
    est la cible », l'application que « l'objet est la source ». Un type sans relation
    permise n'a que ses propriétés."""
    _write(
        tmp_path,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\n"
            ),
            "cartographie/types/donnee.schema.yaml": "title: Donnée\nx-archimate: DataObject\n",
            "cartographie/types/acces.schema.yaml": "title: Accès\nx-archimate: Access\n",
            "cartographie/types/compose.schema.yaml": "title: Compose\nx-archimate: Composition\n",
        },
    )
    space = read_cartographie(tmp_path)
    by_type = {
        slug: [(c.case.relation, c.case.direction) for c in type_tree(space, slug).cases]
        for slug in ("application", "donnee")
    }
    assert ("acces", "sortantes") in by_type["application"]
    assert ("acces", "entrantes") not in by_type["application"]
    assert ("acces", "entrantes") in by_type["donnee"]
    assert ("acces", "sortantes") not in by_type["donnee"]
    # Une règle désactivée par le type source retire la case.
    _write(
        tmp_path,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\n"
                "x-relations:\n  desactivees:\n  - relation: acces\n    cibles: [donnee]\n"
            )
        },
    )
    space = read_cartographie(tmp_path)
    assert ("acces", "sortantes") not in [
        (c.case.relation, c.case.direction) for c in type_tree(space, "application").cases
    ]
    assert ("acces", "entrantes") not in [
        (c.case.relation, c.case.direction) for c in type_tree(space, "donnee").cases
    ]
    # Sans type de relation du tout : les propriétés seules.
    seul = tmp_path / "seul"
    _write(
        seul, {"cartographie/types/donnee.schema.yaml": "title: Donnée\nx-archimate: DataObject\n"}
    )
    assert type_tree(read_cartographie(seul), "donnee").cases == ()


def test_titre_calcule_quand_les_deux_sens_se_lisent_pareil() -> None:
    """L'association se lit « associé à » dans les deux sens : le sens est ajouté."""
    out = computed_title("Lien", ("associé à", "associé à"), "sortantes")
    inc = computed_title("Lien", ("associé à", "associé à"), "entrantes")
    assert out == "Lien : associé à (l'objet est la source)"
    assert inc == "Lien : associé à (l'objet est la cible)"
    assert computed_title("Lien", ("", ""), "entrantes") == "Lien (l'objet est la cible)"


def test_type_inconnu(root: Path) -> None:
    with pytest.raises(CartographieError) as exc:
        type_tree(read_cartographie(root), "inconnu")
    assert (exc.value.code, exc.value.status) == ("type_not_found", 404)


# --- Critères 2 à 7 : le corps de la fiche ------------------------------------------------

EXPECTED = """\
---
type: application
cle: PORTAIL-CLIENT
gabarit: indexation
---
# Portail client (Application)

Le portail des clients.

Ouvert la nuit.

- Criticité : haute
- Coût annuel : 1200

## Flux : transmet à

- [Paiement](https://ossie.example/cartographie/objets/application/PAIEMENT?espace=essai)

## Flux : reçoit de

- [Annuaire](https://ossie.example/cartographie/objets/application/ANNUAIRE?espace=essai)
"""


def test_gabarit_sans_rien_de_decoche(root: Path) -> None:
    """Critère 2 : titre, documentation, les deux propriétés renseignées, une section par
    sens du flux avec les objets reliés en liens ; une case sans objet relié n'écrit
    rien."""
    space = read_cartographie(root)
    assert _fiche(space, "application/PORTAIL-CLIENT", Gabarit("indexation")) == EXPECTED


def test_case_cible_decochee(root: Path) -> None:
    """Critère 3."""
    space = read_cartographie(root)
    text = _fiche(
        space,
        "application/PORTAIL-CLIENT",
        Gabarit("indexation", unchecked_cases=(Case("flux", "entrantes"),)),
    )
    assert "reçoit de" not in text and "Annuaire" not in text
    assert "## Flux : transmet à" in text and "[Paiement]" in text


def test_propriete_decochee(root: Path) -> None:
    space = read_cartographie(root)
    text = _fiche(
        space, "application/PORTAIL-CLIENT", Gabarit("indexation", unchecked_properties=("cout",))
    )
    assert "Coût" not in text and "- Criticité : haute" in text


def test_titre_modifie(root: Path) -> None:
    """Critère 4."""
    space = read_cartographie(root)
    text = _fiche(
        space,
        "application/PORTAIL-CLIENT",
        Gabarit("indexation", titles=((Case("flux", "sortantes"), "Envoie ses flux à"),)),
    )
    assert "## Envoie ses flux à\n" in text
    assert "transmet à" not in text and "## Flux : reçoit de\n" in text


def test_objet_sans_relation(root: Path) -> None:
    """Critère 5 : la fiche s'arrête après les propriétés."""
    space = read_cartographie(root)
    assert _fiche(space, "application/ISOLE", Gabarit("resume")) == (
        "---\ntype: application\ncle: ISOLE\ngabarit: resume\n---\n"
        "# Isolé (Application)\n\n- Criticité : basse\n"
    )


def test_fiche_d_une_relation(root: Path) -> None:
    """Critère 6 : la fiche d'une relation porte sa source et sa cible en liens."""
    space = read_cartographie(root)
    assert _fiche(space, "flux/F1", Gabarit("indexation")) == (
        "---\ntype: flux\ncle: F1\ngabarit: indexation\n---\n"
        "# F1 (Flux)\n\n"
        "- Source : [Portail client]"
        "(https://ossie.example/cartographie/objets/application/PORTAIL-CLIENT?espace=essai)\n"
        "- Cible : [Paiement]"
        "(https://ossie.example/cartographie/objets/application/PAIEMENT?espace=essai)\n"
    )


def test_deux_calculs_rendent_le_meme_texte(root: Path) -> None:
    """Critère 7, et l'ordre ne dépend pas de l'ordre de lecture des fichiers."""
    first = _fiche(read_cartographie(root), "application/PORTAIL-CLIENT", Gabarit("indexation"))
    second = _fiche(read_cartographie(root), "application/PORTAIL-CLIENT", Gabarit("indexation"))
    assert first == second == EXPECTED


def test_lignes_rangees_dedoublonnees_et_bout_introuvable_ignore(root: Path) -> None:
    """Un objet relié deux fois par la même case n'apparaît qu'une fois ; les lignes sont
    rangées par nom puis par clé ; une relation dont l'autre bout est introuvable est
    ignorée ; un objet sans nom est cité par sa clé ; les crochets d'un nom sont échappés."""
    _write(
        root,
        dict(
            [
                _obj("application", "ZETA", "alpha"),
                _obj("application", "BETA", "Alpha"),
                _obj("application", "CROCHETS", "Outil [v2]"),
                _rel("flux", "F3", "application/PORTAIL-CLIENT", "application/PAIEMENT"),
                _rel("flux", "F4", "application/PORTAIL-CLIENT", "application/ZETA"),
                _rel("flux", "F5", "application/PORTAIL-CLIENT", "application/BETA"),
                _rel("flux", "F6", "application/PORTAIL-CLIENT", "application/DISPARU"),
                _rel("flux", "F7", "application/PORTAIL-CLIENT", "application/CROCHETS"),
            ]
        ),
    )
    (root / "cartographie/objets/application/paiement.yaml").write_text(
        "cle: PAIEMENT\ntype: application\nnom: ''\n", encoding="utf-8"
    )
    space = read_cartographie(root)
    text = _fiche(space, "application/PORTAIL-CLIENT", Gabarit("indexation"))
    section = text.split("## Flux : transmet à\n\n")[1].split("\n\n")[0]
    names = [line.split("](")[0].removeprefix("- [") for line in section.splitlines()]
    assert names == ["Alpha", "alpha", "Outil \\[v2\\]", "PAIEMENT"]
    assert "DISPARU" not in text


# --- Plafond de lignes par section (décision de Gael du 11/12/2026) -----------------------


def _flows_to(root: Path, count: int) -> None:
    """`count` applications de plus, chacune recevant un flux de « Portail client »."""
    files: list[tuple[str, str]] = []
    for index in range(count):
        key = f"CIBLE-{index:03d}"
        files.append(_obj("application", key, f"Cible {index:03d}"))
        files.append(
            _rel("flux", f"FX-{index:03d}", "application/PORTAIL-CLIENT", f"application/{key}")
        )
    _write(root, dict(files))


def _section(text: str, title: str) -> str:
    return text.split(f"## {title}\n\n")[1].split("\n\n## ")[0].rstrip("\n")


def test_au_dela_de_200_lignes_la_fiche_le_dit(root: Path) -> None:
    """Par défaut, une section cite au plus 200 objets, les premiers par nom ; au-delà, la
    fiche dit en clair combien de liens ne sont pas affichés."""
    _flows_to(root, 237)  # avec « Paiement », 238 objets reçoivent un flux du portail
    text = _fiche(read_cartographie(root), "application/PORTAIL-CLIENT", Gabarit("indexation"))
    section = _section(text, "Flux : transmet à")
    rows = [line for line in section.splitlines() if line.startswith("- ")]
    assert len(rows) == 200
    assert rows[0].startswith("- [Cible 000](") and rows[-1].startswith("- [Cible 199](")
    assert section.endswith("\n\n… et 38 autres liens non affichés (au plus 200 par section).")
    # L'autre section n'est pas touchée.
    assert _section(text, "Flux : reçoit de").startswith("- [Annuaire](")
    assert "non affiché" not in _section(text, "Flux : reçoit de")


def test_plafond_regle_dans_le_gabarit(root: Path) -> None:
    """Le plafond du gabarit s'applique ; un seul lien de trop se dit au singulier ;
    exactement au plafond, rien n'est ajouté."""
    _flows_to(root, 2)  # « Cible 000 », « Cible 001 » et « Paiement »
    space = read_cartographie(root)
    over = _section(
        _fiche(space, "application/PORTAIL-CLIENT", Gabarit("indexation", cap=2)),
        "Flux : transmet à",
    )
    assert over == (
        f"- [Cible 000]({BASE}/cartographie/objets/application/CIBLE-000?espace=essai)\n"
        f"- [Cible 001]({BASE}/cartographie/objets/application/CIBLE-001?espace=essai)\n"
        "\n"
        "… et 1 autre lien non affiché (au plus 2 par section)."
    )
    exact = _section(
        _fiche(space, "application/PORTAIL-CLIENT", Gabarit("indexation", cap=3)),
        "Flux : transmet à",
    )
    assert len(exact.splitlines()) == 3
    assert "non affiché" not in exact


def test_valeurs_mises_en_forme(tmp_path: Path) -> None:
    """Une valeur s'écrit sur une ligne : booléen en oui/non, liste séparée par des
    virgules, valeur ArchiMate par son libellé, nombre entier sans décimale."""
    _write(
        tmp_path,
        {
            "cartographie/types/application.schema.yaml": (
                "title: Application\nx-archimate: ApplicationComponent\n"
                "properties:\n"
                "  actif:\n    type: boolean\n"
                "  etiquettes:\n    type: array\n    items:\n      type: string\n"
                "  note:\n    type: string\n"
                "  ratio:\n    type: number\n"
            ),
            "cartographie/types/donnee.schema.yaml": "title: Donnée\nx-archimate: DataObject\n",
            "cartographie/types/acces.schema.yaml": "title: Accès\nx-archimate: Access\n",
            **dict(
                [
                    _obj(
                        "application",
                        "APP",
                        "App",
                        "proprietes:\n  actif: false\n  etiquettes: [a, b]\n"
                        "  note: |-\n    deux\n    lignes\n  ratio: 0.5\n",
                    ),
                    _obj("donnee", "D", "Donnée"),
                    _obj(
                        "acces",
                        "A1",
                        "Lecture",
                        "source: application/APP\ncible: donnee/D\nproprietes:\n  acces: Read\n",
                    ),
                ]
            ),
        },
    )
    space = read_cartographie(tmp_path)
    app = _fiche(space, "application/APP", Gabarit("g"))
    assert "- actif : non\n- etiquettes : a, b\n- note : deux lignes\n- ratio : 0.5\n" in app
    relation = _fiche(space, "acces/A1", Gabarit("g"))
    label = space.type_properties("acces")["acces"]
    assert isinstance(label, dict)
    assert f"- {label['title']} : {label['x-labels']['Read']}\n" in relation


# --- Critère 8 : l'aperçu ---------------------------------------------------------------


def test_apercu_rend_la_meme_fiche_avec_sa_taille(root: Path) -> None:
    _write(
        root,
        {
            "cartographie/types/application.extend.yaml": yaml.safe_dump(
                {"gabarits": [{"nom": "indexation"}]}
            )
        },
    )
    space = read_cartographie(root)
    preview = fiche_preview(space, "application", "PORTAIL-CLIENT", "indexation", None, _link)
    assert preview == {
        "chemin": "cartographie/generated/application/portail-client.indexation.gab.md",
        "fiche": EXPECTED,
        "tokens": estimate_tokens(EXPECTED),
    }
    assert 0 < estimate_tokens(EXPECTED) < len(EXPECTED)
    # Un gabarit en cours de saisie (pas encore enregistré) : son réglage est pris tel quel.
    draft = Gabarit("brouillon", unchecked_cases=(Case("flux", "entrantes"),))
    preview = fiche_preview(space, "application", "PORTAIL-CLIENT", "brouillon", draft, _link)
    assert "Annuaire" not in preview["fiche"] and "gabarit: brouillon" in preview["fiche"]
    for args, code in (
        (("application", "INCONNU", "indexation", None), ("object_not_found", {"key": "INCONNU"})),
        (
            ("application", "PORTAIL-CLIENT", "absent", None),
            ("gabarit_not_found", {"slug": "application", "name": "absent"}),
        ),
        (
            ("flux", "PORTAIL-CLIENT", "indexation", None),
            ("object_not_found", {"key": "PORTAIL-CLIENT"}),
        ),
    ):
        with pytest.raises(CartographieError) as exc:
            fiche_preview(space, *args, _link)
        assert (exc.value.code, exc.value.detail) == code
        assert exc.value.status == 404


@pytest.fixture
async def api_space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    space = await make_api_space(client, app, tmp_path)
    forge_edit(
        space,
        {
            **FILES,
            "cartographie/types/application.extend.yaml": yaml.safe_dump(
                {"gabarits": [{"nom": "indexation"}]}
            ),
        },
    )
    return space


async def test_apercu_et_arbre_par_l_api(
    app: FastAPI, api_space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app.state.settings, "public_base_url", BASE + "/")
    async with app.state.pool.acquire() as conn:
        slug = await conn.fetchval(
            "SELECT slug FROM git_spaces WHERE id = $1::uuid", api_space.space_id
        )
    base = f"{api_space.base}/cartographie/types/application/gabarits"
    listed = await api_space.client.get(base)
    assert listed.status_code == 200, listed.text
    body: dict[str, Any] = listed.json()
    assert body["gabarits"] == [{"nom": "indexation"}]
    assert [(c["relation"], c["sens"]) for c in body["arbre"]["relations"]][:2] == [
        ("flux", "sortantes"),
        ("flux", "entrantes"),
    ]
    assert body["arbre"]["proprietes"][0] == {"nom": "criticite", "libelle": "Criticité"}
    preview = await api_space.client.post(
        f"{base}/apercu", json={"objet": "PORTAIL-CLIENT", "nom": "indexation"}
    )
    assert preview.status_code == 200, preview.text
    fiche = preview.json()["fiche"]
    # Le chemin seul, même avec une adresse publique réglée (Gael, 11/12/2026 : « on enlève
    # le host », et l'espace n'a pas à être précisé).
    assert "[Paiement](/cartographie/objets/application/PAIEMENT)" in fiche
    assert BASE not in fiche and "espace=" not in fiche and slug not in fiche
    assert preview.json()["tokens"] == estimate_tokens(fiche)
    # Un réglage en cours de saisie.
    draft = await api_space.client.post(
        f"{base}/apercu",
        json={
            "objet": "PORTAIL-CLIENT",
            "nom": "nouveau",
            "reglage": {
                "proprietes_decochees": ["cout"],
                "relations_decochees": [{"relation": "flux", "sens": "entrantes"}],
                "titres": [{"relation": "flux", "sens": "sortantes", "titre": "Envoie à"}],
            },
        },
    )
    assert draft.status_code == 200, draft.text
    text = draft.json()["fiche"]
    assert "## Envoie à\n" in text and "Annuaire" not in text and "Coût" not in text
    for payload, code in (
        ({"objet": "INCONNU", "nom": "indexation"}, "carto_object_not_found"),
        ({"objet": "PORTAIL-CLIENT", "nom": "absent"}, "carto_gabarit_not_found"),
        (
            {
                "objet": "PORTAIL-CLIENT",
                "nom": "nouveau",
                "reglage": {"relations_decochees": [{"relation": "flux", "sens": "aller"}]},
            },
            "carto_gabarit_direction_unknown",
        ),
    ):
        refused = await api_space.client.post(f"{base}/apercu", json=payload)
        assert refused.json()["error"] == code, refused.text
    missing = await api_space.client.get(f"{api_space.base}/cartographie/types/inconnu/gabarits")
    assert (missing.status_code, missing.json()["error"]) == (404, "carto_type_not_found")
    # Sans adresse publique réglée : le même chemin seul.
    monkeypatch.setattr(app.state.settings, "public_base_url", "")
    preview = await api_space.client.post(
        f"{base}/apercu", json={"objet": "PORTAIL-CLIENT", "nom": "indexation"}
    )
    assert "[Paiement](/cartographie/objets/application/PAIEMENT)" in preview.json()["fiche"]
