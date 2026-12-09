"""Renommer ou retirer une propriété d'un type de cartographie lue par une expression JSLT
(ticket a8162553, décision de Gael du 9 décembre 2026) : les conditions d'affichage, les
champs calculés, les règles par couple et par relation suivent le renommage ; retirer une
propriété encore lue est refusé en nommant les expressions. Sans base : `save_type` sur un
dossier temporaire."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from ossie_studio import jslt_paths
from ossie_studio.api.cartographie import api_error
from ossie_studio.cartographie.computed import Computed
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import CartoObject
from ossie_studio.cartographie.space import read_cartographie, save_object, save_type
from ossie_studio.property_conditions import conditions_payload, record_of

APP_SCHEMA = (
    "title: Application\nx-archimate: ApplicationComponent\ntype: object\nproperties:\n"
    "  statut:\n    type: string\n  statut_precedent:\n    type: string\n"
    "  date_fin:\n    type: string\n  lien:\n    type: string\n  resume:\n    type: string\n"
)
APP_EXTEND = (
    "proprietes:\n  date_fin:\n    condition: '$.statut == \"obsolete\"'\n  lien:\n"
    "    controle:\n      type: url_gabarit\n      gabarit: https://x.example/{$.statut}\n"
    "calculs:\n  resume:\n    template: '$.proprietes.statut'\n    mode: chaque_enregistrement\n"
)
SERVICE_SCHEMA = (
    "title: Service\nx-archimate: Serving\ntype: object\nproperties:\n"
    "  libelle:\n    type: string\n  code:\n    type: string\n"
)
PROCESS_SCHEMA = (
    "title: Processus\nx-archimate: BusinessProcess\ntype: object\nproperties:\n"
    "  phase:\n    type: string\n"
)


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        file = root / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    return root


def _extend(root: Path, slug: str) -> dict:
    return yaml.safe_load((root / f"cartographie/types/{slug}.extend.yaml").read_text())


def _renamed(root: Path, slug: str, renames: dict[str, str], **kwargs: object) -> None:
    ctype = read_cartographie(root).types[slug]
    props = {renames.get(k, k): v for k, v in ctype.properties.items()}
    save_type(root, replace(ctype, properties=props), create=False, **kwargs)  # type: ignore[arg-type]


def _without(root: Path, slug: str, name: str, **kwargs: object) -> None:
    ctype = read_cartographie(root).types[slug]
    props = {k: v for k, v in ctype.properties.items() if k != name}
    save_type(root, replace(ctype, properties=props), create=False, **kwargs)  # type: ignore[arg-type]


@pytest.fixture
def app_root(tmp_path: Path) -> Path:
    return _tree(
        tmp_path,
        {
            "cartographie/types/application.schema.yaml": APP_SCHEMA,
            "cartographie/types/application.extend.yaml": APP_EXTEND,
            "cartographie/objets/application/app-crm.yaml": (
                "cle: APP-CRM\ntype: application\nnom: CRM\nproprietes:\n  statut: obsolete\n"
                "  date_fin: '2026-12-31'\n  resume: obsolete\n"
            ),
        },
    )


@pytest.fixture
def couple_root(tmp_path: Path) -> Path:
    """Une relation `service` de APP-1 (application) vers PRC-1 (processus), une règle par
    couple dans le fichier du type source, une règle propre à la relation dans celui du
    type de relation : chacune lit les trois types."""
    template = "$.source.proprietes.statut + $.proprietes.code + $.cible.proprietes.phase"
    return _tree(
        tmp_path,
        {
            "cartographie/types/application.schema.yaml": APP_SCHEMA,
            "cartographie/types/service.schema.yaml": SERVICE_SCHEMA,
            "cartographie/types/processus.schema.yaml": PROCESS_SCHEMA,
            "cartographie/types/application.extend.yaml": (
                "calculs_relations:\n  service:\n    processus:\n      libelle:\n"
                f"        template: '{template}'\n        mode: chaque_enregistrement\n"
            ),
            "cartographie/types/service.extend.yaml": (
                "calculs_par_relation:\n  SRV-1:\n    libelle:\n"
                f"      template: '{template}'\n      mode: chaque_enregistrement\n"
            ),
            "cartographie/objets/application/app-1.yaml": "cle: APP-1\ntype: application\nnom: A\n",
            "cartographie/objets/processus/prc-1.yaml": "cle: PRC-1\ntype: processus\nnom: P\n",
            "cartographie/objets/service/srv-1.yaml": (
                "cle: SRV-1\ntype: service\nnom: S\nsource: application/APP-1\n"
                "cible: processus/PRC-1\n"
            ),
        },
    )


def _shown(root: Path) -> tuple[CartoObject, dict]:
    space = read_cartographie(root)
    obj = space.objects["application/APP-CRM"][1]
    record = record_of(obj.properties, {"cle": obj.key, "nom": obj.name})
    return obj, conditions_payload(space.effective_settings("application"), record)


# --- Décision 1 : les expressions suivent le renommage -----------------------------------


def test_renommage_condition_et_calcul_suivent_champ_affiche_valeur_gardee(app_root: Path) -> None:
    """Le scénario du ticket : après `statut` → `etat`, `date_fin` reste affichée et un
    enregistrement de la fiche garde `resume` (avant : masquée, et `resume` retiré)."""
    _renamed(app_root, "application", {"statut": "etat"})
    extend = _extend(app_root, "application")
    assert extend["proprietes"]["date_fin"]["condition"] == '$.etat == "obsolete"'
    assert extend["calculs"]["resume"]["template"] == "$.proprietes.etat"
    assert extend["proprietes"]["lien"]["controle"]["gabarit"] == "https://x.example/{$.etat}"
    obj, payload = _shown(app_root)
    assert payload == {"cachees": [], "erreurs": {}}
    saved = save_object(
        app_root,
        CartoObject("APP-CRM", "application", "CRM", properties=dict(obj.properties)),
        create=False,
    )
    assert saved.properties["resume"] == "obsolete"
    assert not read_cartographie(app_root).problems


def test_renommage_prefixe_et_texte_entre_guillemets_non_reecrits(app_root: Path) -> None:
    """`statut_precedent` commence par `statut` et `"$.statut"` est un texte : ni l'un ni
    l'autre ne bouge ; la lecture réelle de `statut` dans la même expression suit."""
    _tree(
        app_root,
        {
            "cartographie/types/application.extend.yaml": (
                "proprietes:\n  date_fin:\n"
                '    condition: \'$.statut_precedent == "$.statut" || $.statut == "x"\'\n'
                "calculs:\n  resume:\n"
                "    template: 'concat($.proprietes.statut_precedent, \"$.proprietes.statut\")'\n"
                "    mode: chaque_enregistrement\n"
            ),
        },
    )
    _renamed(app_root, "application", {"statut": "etat"})
    extend = _extend(app_root, "application")
    assert extend["proprietes"]["date_fin"]["condition"] == (
        '$.statut_precedent == "$.statut" || $.etat == "x"'
    )
    assert extend["calculs"]["resume"]["template"] == (
        'concat($.proprietes.statut_precedent, "$.proprietes.statut")'
    )


def test_renommage_calcul_ne_touche_pas_les_proprietes_des_voisins(app_root: Path) -> None:
    """Dans un calcul, `$.relations[…].proprietes` et un chemin lu dans une boucle
    désignent d'autres types : seul `$.proprietes.statut` suit ; la forme entre crochets
    suit aussi."""
    template = (
        '$.proprietes["statut"] + $.relations[0].proprietes.statut'
        ' + concat([{"$source": $.relations, "s": $.proprietes.statut}])'
    )
    _tree(
        app_root,
        {
            "cartographie/types/application.extend.yaml": yaml.safe_dump(
                {"calculs": {"resume": {"template": template, "mode": "chaque_enregistrement"}}}
            ),
        },
    )
    _renamed(app_root, "application", {"statut": "etat"})
    assert _extend(app_root, "application")["calculs"]["resume"]["template"] == (
        template.replace('["statut"]', '["etat"]', 1)
    )


def test_renommage_sans_expression_concernee_fichier_d_extension_intact(app_root: Path) -> None:
    """Critère 5 : un renommage qu'aucune expression ne lit ne change pas un octet."""
    before = (app_root / "cartographie/types/application.extend.yaml").read_bytes()
    _renamed(app_root, "application", {"statut_precedent": "ancien_statut"})
    after = (app_root / "cartographie/types/application.extend.yaml").read_bytes()
    assert after == before


def test_renommage_conditions_et_calculs_envoyes_par_l_ecran_suivent(app_root: Path) -> None:
    """L'écran renvoie réglages et calculs tels qu'il les a lus (anciennes expressions) :
    ils suivent le renommage comme ceux du fichier."""
    settings = {"date_fin": {"condition": '$.statut != "actif"'}}
    computed = [Computed("resume", 'concat("état : ", $.proprietes.statut)')]
    _renamed(app_root, "application", {"statut": "etat"}, settings=settings, computed=computed)
    extend = _extend(app_root, "application")
    assert extend["proprietes"]["date_fin"]["condition"] == '$.etat != "actif"'
    assert extend["calculs"]["resume"]["template"] == 'concat("état : ", $.proprietes.etat)'


def test_renommage_regle_par_couple_suit_les_trois_types(couple_root: Path) -> None:
    """Règles par couple (`calculs_relations`, fichier du type source) : la source, la
    relation (propriété calculée comprise) et la cible suivent, chacune avec son type."""
    _renamed(couple_root, "application", {"statut": "etat"})
    _renamed(couple_root, "service", {"libelle": "intitule", "code": "reference"})
    _renamed(couple_root, "processus", {"phase": "etape"})
    rules = _extend(couple_root, "application")["calculs_relations"]["service"]["processus"]
    assert list(rules) == ["intitule"]
    assert rules["intitule"]["template"] == (
        "$.source.proprietes.etat + $.proprietes.reference + $.cible.proprietes.etape"
    )
    assert not read_cartographie(couple_root).problems


def test_renommage_regle_par_relation_suit_les_trois_types(couple_root: Path) -> None:
    """Règle propre à une relation (`calculs_par_relation`, fichier du type de relation) :
    même chose, la source et la cible lues par la relation précise."""
    _renamed(couple_root, "application", {"statut": "etat"})
    _renamed(couple_root, "processus", {"phase": "etape"})
    _renamed(couple_root, "service", {"libelle": "intitule", "code": "reference"})
    rules = _extend(couple_root, "service")["calculs_par_relation"]["SRV-1"]
    assert list(rules) == ["intitule"]
    assert rules["intitule"]["template"] == (
        "$.source.proprietes.etat + $.proprietes.reference + $.cible.proprietes.etape"
    )


def test_renommage_de_deux_proprietes_lues_par_la_meme_expression(app_root: Path) -> None:
    """Deux renommages dans le même enregistrement, de longueurs différentes, lus par la
    même expression : chaque lecture prend son nouveau nom, aux bonnes places."""
    _tree(
        app_root,
        {
            "cartographie/types/application.extend.yaml": (
                "calculs:\n  resume:\n"
                "    template: 'concat($.proprietes.statut, $.proprietes.statut_precedent)'\n"
                "    mode: chaque_enregistrement\n"
            ),
        },
    )
    _renamed(app_root, "application", {"statut": "etat", "statut_precedent": "ancien_etat_connu"})
    assert _extend(app_root, "application")["calculs"]["resume"]["template"] == (
        "concat($.proprietes.etat, $.proprietes.ancien_etat_connu)"
    )


# --- Décision 2 : retirer une propriété encore lue est refusé ----------------------------


def test_retirer_une_propriete_lue_refus_nomme_rien_n_est_ecrit(app_root: Path) -> None:
    """`statut` lue par la condition de `date_fin` et par le calcul de `resume` : refus
    409 qui nomme les deux expressions ; ni le type ni l'objet ne bougent, même quand les
    valeurs devaient partir avec la propriété."""
    # Sans le gabarit de lien, qui a déjà son propre refus (`property_link_template_removed`).
    _tree(
        app_root,
        {
            "cartographie/types/application.extend.yaml": APP_EXTEND.replace(
                "  lien:\n    controle:\n      type: url_gabarit\n"
                "      gabarit: https://x.example/{$.statut}\n",
                "",
            )
        },
    )
    schema = (app_root / "cartographie/types/application.schema.yaml").read_bytes()
    obj = (app_root / "cartographie/objets/application/app-crm.yaml").read_bytes()
    with pytest.raises(CartographieError) as caught:
        _without(app_root, "application", "statut", drop_removed=True)
    exc = caught.value
    assert (exc.code, exc.status) == ("property_read", 409)
    assert exc.detail["properties"] == "statut"
    assert exc.detail["expressions"] == (
        "cartographie/types/application.extend.yaml : calculs.resume, "
        "cartographie/types/application.extend.yaml : proprietes.date_fin.condition"
    )
    assert api_error(exc).code == "carto_property_read"
    assert (app_root / "cartographie/types/application.schema.yaml").read_bytes() == schema
    assert (app_root / "cartographie/objets/application/app-crm.yaml").read_bytes() == obj


def test_retirer_une_propriete_corrigee_dans_le_meme_geste_accepte(app_root: Path) -> None:
    """L'écran envoie les expressions corrigées avec le retrait : plus de lecture, accepté.
    La condition portée par la propriété retirée part avec elle (elle ne compte pas)."""
    _tree(
        app_root,
        {
            "cartographie/objets/application/app-crm.yaml": (
                "cle: APP-CRM\ntype: application\nnom: CRM\n"
            )
        },
    )
    settings = {"statut": {"condition": "$.statut == 1"}, "date_fin": {"condition": "$.nom == 1"}}
    _without(app_root, "application", "statut", settings=settings, computed=[])
    assert "statut" not in read_cartographie(app_root).types["application"].properties
    assert _extend(app_root, "application")["proprietes"]["date_fin"]["condition"] == "$.nom == 1"


def test_retirer_une_propriete_de_relation_lue_par_une_regle_ailleurs_refuse(
    couple_root: Path,
) -> None:
    """`code` du type de relation est lue par la règle par couple (fichier du type source)
    et par la règle propre à SRV-1 : refus qui nomme les deux fichiers."""
    with pytest.raises(CartographieError) as caught:
        _without(couple_root, "service", "code")
    assert caught.value.code == "property_read"
    assert caught.value.detail["expressions"] == (
        "cartographie/types/application.extend.yaml : "
        "calculs_relations.service.processus.libelle, "
        "cartographie/types/service.extend.yaml : calculs_par_relation.SRV-1.libelle"
    )


def test_retirer_une_propriete_que_rien_ne_lit_accepte(couple_root: Path) -> None:
    """Témoin : `statut_precedent` n'est lue par aucune expression, le retrait passe."""
    _without(couple_root, "application", "statut_precedent")
    assert "statut_precedent" not in read_cartographie(couple_root).types["application"].properties


def test_renommage_lecture_non_reecrivable_refus_nomme(
    app_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filet de sécurité : une lecture dont le texte n'a pas pu être relu (aucune forme
    connue de la grammaire actuelle ne le provoque, d'où la doublure) n'est pas laissée
    cassée en silence : le renommage est refusé comme un retrait, rien n'est écrit."""
    monkeypatch.setattr(jslt_paths, "_span", lambda *_args: None)
    schema = (app_root / "cartographie/types/application.schema.yaml").read_bytes()
    with pytest.raises(CartographieError) as caught:
        _renamed(app_root, "application", {"statut": "etat"})
    assert caught.value.code == "property_read"
    assert caught.value.detail["properties"] == "statut"
    assert (app_root / "cartographie/types/application.schema.yaml").read_bytes() == schema
