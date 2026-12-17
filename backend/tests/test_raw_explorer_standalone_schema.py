"""« Copier le schéma » (ticket ef6b04ca) : le schéma de l'objet rendu autonome, les
schémas raw qu'il référence recopiés sous `$defs`. Exemples inventés : une librairie."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.parsers.conventions import dump_schema, load_schema
from ossie_studio.sources.explorer import clear_caches
from ossie_studio.sources.schema_bundle import standalone_schema, unique_schema_name
from tests.raw_helpers import store_raw
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_raw_explorer import _git_files


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


def _schema(title: str, **props: Any) -> dict[str, Any]:
    return {
        "$id": f"{title.lower()}.schema.yaml",
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": title,
        "type": "object",
        "properties": props,
    }


class _Space:
    """Les fichiers raw de quelques sources : source → fichier → schéma."""

    def __init__(self, sources: Mapping[str, Mapping[str, dict[str, Any]]]) -> None:
        self.texts = {
            s: {f: dump_schema(d) for f, d in files.items()} for s, files in sources.items()
        }
        self.loads: list[tuple[str, list[str]]] = []

    def locate(self, ref: str, slug: str, source: str) -> tuple[str, str] | None:
        name = ref.rsplit("/", 1)[-1]
        where = source or slug
        return (where, name) if name in self.texts.get(where, {}) else None

    async def load(self, slug: str, names: list[str]) -> dict[str, str]:
        self.loads.append((slug, names))
        files = self.texts.get(slug, {})
        return {n: files[n] for n in names if n in files}

    async def copy(self, slug: str, file: str) -> str:
        return await standalone_schema(self.texts[slug][file], slug, file, self.locate, self.load)


def _refs(value: Any) -> list[str]:
    if isinstance(value, list):
        return [r for v in value for r in _refs(v)]
    if not isinstance(value, dict):
        return []
    own = [value["$ref"]] if isinstance(value.get("$ref"), str) else []
    return own + [r for v in value.values() for r in _refs(v)]


_LIBRAIRIE = {
    "commande.schema.yaml": _schema(
        "Commande",
        client={"$ref": "client.schema.yaml"},
        lignes={"type": "array", "items": {"$ref": "lignecommande.schema.yaml"}},
    ),
    "client.schema.yaml": _schema("Client", nom={"type": "string"}),
    "lignecommande.schema.yaml": _schema(
        "LigneCommande", livre={"$ref": "livre.schema.yaml"}, quantite={"type": "integer"}
    ),
    "livre.schema.yaml": _schema("Livre", isbn={"type": "string"}),
}


async def test_references_transitives_recopiees_sous_defs() -> None:
    space = _Space({"shop": _LIBRAIRIE})
    out = load_schema(await space.copy("shop", "commande.schema.yaml"))
    assert sorted(out["$defs"]) == ["Client", "LigneCommande", "Livre"]
    assert out["properties"]["client"] == {"$ref": "#/$defs/Client"}
    assert out["properties"]["lignes"]["items"] == {"$ref": "#/$defs/LigneCommande"}
    assert out["$defs"]["LigneCommande"]["properties"]["livre"] == {"$ref": "#/$defs/Livre"}
    assert not [r for r in _refs(out) if ".schema.yaml" in r]
    # L'objet copié garde son identité ; les schémas recopiés perdent `$id` et `$schema`,
    # qui changeraient la base de résolution de leurs `$ref` internes.
    assert out["$id"] == "commande.schema.yaml" and "$schema" in out
    assert "$id" not in out["$defs"]["Livre"] and "$schema" not in out["$defs"]["Livre"]
    # Une lecture par niveau et par source, pas une par fichier.
    assert space.loads == [
        ("shop", ["client.schema.yaml", "lignecommande.schema.yaml"]),
        ("shop", ["livre.schema.yaml"]),
    ]


async def test_sans_reference_le_texte_exact_du_fichier() -> None:
    text = "title: Livre\ntype: object\n# commentaire gardé\n"
    space = _Space({})
    assert (
        await standalone_schema(text, "shop", "livre.schema.yaml", space.locate, space.load) == text
    )


async def test_reference_circulaire_chacun_une_fois() -> None:
    space = _Space(
        {
            "shop": {
                "livre.schema.yaml": _schema("Livre", auteur={"$ref": "auteur.schema.yaml"}),
                "auteur.schema.yaml": _schema(
                    "Auteur", livres={"type": "array", "items": {"$ref": "livre.schema.yaml"}}
                ),
            }
        }
    )
    out = load_schema(await space.copy("shop", "livre.schema.yaml"))
    assert list(out["$defs"]) == ["Auteur"]
    # Le retour vers l'objet copié vise la racine, sans le recopier.
    assert out["$defs"]["Auteur"]["properties"]["livres"]["items"] == {"$ref": "#"}


async def test_cible_absente_x_unresolved_ref() -> None:
    space = _Space(
        {"shop": {"livre.schema.yaml": _schema("Livre", editeur={"$ref": "editeur.schema.yaml"})}}
    )
    out = load_schema(await space.copy("shop", "livre.schema.yaml"))
    assert out["properties"]["editeur"] == {"x-unresolved-ref": "editeur.schema.yaml"}
    assert "$defs" not in out


async def test_deux_schemas_de_meme_titre_noms_distincts() -> None:
    space = _Space(
        {
            "shop": {
                "panier.schema.yaml": _schema(
                    "Panier",
                    prix={"$ref": "prix.schema.yaml"},
                    remise={"$ref": "remise.schema.yaml"},
                ),
                "prix.schema.yaml": _schema("Montant", valeur={"type": "number"}),
                "remise.schema.yaml": _schema("Montant", taux={"type": "number"}),
            }
        }
    )
    out = load_schema(await space.copy("shop", "panier.schema.yaml"))
    assert out["properties"]["prix"] == {"$ref": "#/$defs/Montant"}
    # Titre déjà pris : la clé du fichier.
    assert out["properties"]["remise"] == {"$ref": "#/$defs/remise"}
    assert sorted(out["$defs"]) == ["Montant", "remise"]


async def test_fragment_et_ref_internes_reancres() -> None:
    space = _Space(
        {
            "shop": {
                "commande.schema.yaml": {
                    **_schema(
                        "Commande",
                        statut={"$ref": "livre.schema.yaml#/$defs/Etat"},
                        devise={"$ref": "#/$defs/Devise"},
                    ),
                    "$defs": {"Devise": {"type": "string"}, "Livre": {"type": "string"}},
                },
                "livre.schema.yaml": {
                    **_schema("Livre", etat={"$ref": "#/$defs/Etat"}),
                    "$defs": {"Etat": {"enum": ["neuf", "occasion"]}},
                },
            }
        }
    )
    out = load_schema(await space.copy("shop", "commande.schema.yaml"))
    # Le nom `Livre` est déjà une définition de l'objet copié : pas d'écrasement.
    assert out["$defs"]["Livre"] == {"type": "string"}
    assert out["properties"]["statut"] == {"$ref": "#/$defs/livre/$defs/Etat"}
    assert out["properties"]["devise"] == {"$ref": "#/$defs/Devise"}
    assert out["$defs"]["livre"]["properties"]["etat"] == {"$ref": "#/$defs/livre/$defs/Etat"}


async def test_lien_vers_une_autre_source_suivi_dans_la_source_nommee() -> None:
    space = _Space(
        {
            "shop": {
                "commande.schema.yaml": _schema(
                    "Commande",
                    client={
                        "$ref": "client.schema.yaml",
                        "x-ref-source": "crm",
                        "x-unresolved-type": "Client",
                    },
                    vendeur={"$ref": "vendeur.schema.yaml", "x-ref-source": "crm"},
                ),
                # Homonyme dans la source de l'objet : le lien nomme `crm`, pas lui.
                "client.schema.yaml": _schema("ClientLocal"),
            },
            "crm": {"client.schema.yaml": _schema("Client", nom={"type": "string"})},
        }
    )
    out = load_schema(await space.copy("shop", "commande.schema.yaml"))
    assert out["properties"]["client"] == {"$ref": "#/$defs/Client", "x-unresolved-type": "Client"}
    assert list(out["$defs"]) == ["Client"]
    # Introuvable dans la source nommée : la source reste écrite.
    assert out["properties"]["vendeur"] == {
        "x-unresolved-ref": "vendeur.schema.yaml",
        "x-ref-source": "crm",
    }


async def test_champ_nomme_ref_et_valeurs_de_donnees_ne_sont_pas_des_references() -> None:
    space = _Space(
        {
            "shop": {
                "livre.schema.yaml": _schema(
                    "Livre",
                    **{"$ref": {"type": "string"}},
                    exemple={"type": "object", "default": {"$ref": "autre.schema.yaml"}},
                    auteur={"$ref": "auteur.schema.yaml"},
                ),
                "auteur.schema.yaml": _schema("Auteur"),
            }
        }
    )
    out = load_schema(await space.copy("shop", "livre.schema.yaml"))
    assert out["properties"]["$ref"] == {"type": "string"}
    assert out["properties"]["exemple"]["default"] == {"$ref": "autre.schema.yaml"}
    assert out["properties"]["auteur"] == {"$ref": "#/$defs/Auteur"}


def test_nommage_partage_titre_cle_puis_suffixe() -> None:
    taken: set[str] = set()
    assert unique_schema_name("Livre", "livre", taken) == "Livre"
    assert unique_schema_name("Livre", "livre-poche", taken) == "livre-poche"
    assert unique_schema_name("Livre", "livre-poche", taken) == "livre-poche_2"
    assert unique_schema_name(None, "", taken) == "schema"


# --- API ---------------------------------------------------------------------


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def test_api_schema_autonome(sp: ApiSpace, app: FastAPI) -> None:
    files = _git_files()
    for name, schema in _LIBRAIRIE.items():
        files[f"sources/app/raw/{name}"] = dump_schema({**schema, "x-kind": "class"})
    await store_raw(app, sp.space_id, files)
    base = f"{sp.base}/raw-explorer/app/object/standalone"
    r = await sp.client.get(base, params={"file": "commande.schema.yaml"})
    assert r.status_code == 200, r.text
    out = load_schema(r.json()["text"])
    assert sorted(out["$defs"]) == ["Client", "LigneCommande", "Livre"]
    assert not [x for x in _refs(out) if ".schema.yaml" in x]
    # Sans référence : le texte du fichier, à l'octet près.
    r = await sp.client.get(base, params={"file": "client.schema.yaml"})
    assert r.json()["text"] == files["sources/app/raw/client.schema.yaml"]
    for bad in ("absent.schema.yaml", "../x.schema.yaml"):
        r = await sp.client.get(base, params={"file": bad})
        assert r.status_code == 404, bad
