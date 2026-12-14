"""Règles de classification (ticket docflow cfc33d51) : format, correspondance
sur les champs raw, arbitrage entre règles, API et explorateur raw."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI

from ossie_studio.governance.classification_rules import (
    ClassificationRule,
    effect_errors,
    parse_rule,
    read_classification_rules,
    write_classification_rule,
)
from ossie_studio.governance.repo import Level, Scheme
from ossie_studio.governance.tag_rules import parse_rule as parse_tag_rule
from ossie_studio.parsers.conventions import dump_schema
from ossie_studio.sources.explorer import SourceEntries, clear_caches, collect_source_entries
from ossie_studio.sources.explorer_classes import apply_classification_rules
from ossie_studio.sources.explorer_tags import apply_tag_rules
from tests.raw_helpers import forge_collect
from tests.space_fixture import ApiSpace, make_api_space
from tests.test_raw_explorer import _manifest, _tech


@pytest.fixture(autouse=True)
def _fresh_caches() -> None:
    clear_caches()


def _schema(title: str, properties: dict[str, object], **extra: object) -> str:
    return dump_schema(
        {
            "$id": f"{title.lower()}.schema.yaml",
            "title": title,
            "type": "object",
            "x-kind": "class",
            "properties": properties,
            **extra,
        }
    )


def _files() -> dict[str, str]:
    raw = "sources/app/raw"
    return {
        "sources/app/manifest.yaml": _manifest("app"),
        f"{raw}/customer.schema.yaml": _schema(
            "Customer",
            {
                "Id": {"type": "string"},
                "Email": {"type": "string"},
                "customer_email": {"type": ["string", "null"]},
                "EmailSent": {"type": "boolean"},
                "BirthDate": {"type": "string", "format": "date-time"},
                "Phones": {"type": "array", "items": {"type": "string"}},
            },
        ),
        f"{raw}/customerdto.schema.yaml": _schema(
            "CustomerDto",
            {"Mail": {"type": "string"}, "Name": {"type": "string"}},
            allOf=[{"x-unresolved-type": "DtoBase"}],
        ),
        f"{raw}/manifest-csharp.yaml": _tech(
            {
                "src/Domain/Customer.cs": (["customer.schema.yaml"], "csharp"),
                "src/Dto/CustomerDto.cs": (["customerdto.schema.yaml"], "csharp"),
            }
        ),
    }


def _sources(tmp_path: Path) -> list[SourceEntries]:
    for rel, text in _files().items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return [collect_source_entries(tmp_path, "app")]


GDPR = Scheme(
    "rgpd",
    "GDPR",
    levels=[
        Level("1", "rgpd", "Non personnelle", rank=1),
        Level("2", "rgpd", "Donnée personnelle", rank=2),
        Level("3", "rgpd", "Catégorie particulière", rank=3),
    ],
)
LABELS = Scheme(
    "lab", "Labels", multi_value=True, levels=[Level("a", "lab", "A"), Level("b", "lab", "B")]
)


def _rule(rule_id: str = "r", **data: object) -> ClassificationRule:
    rule, errors = parse_rule(rule_id, {"scheme": "rgpd", "values": ["Donnée personnelle"], **data})
    assert rule is not None, errors
    return rule


def _classes(sources: list[SourceEntries]) -> dict[str, dict[str, tuple[str, ...]]]:
    """Titre → champ → valeurs (schéma rgpd ou lab)."""
    return {
        o.title: {f"{c.field}:{c.scheme}": c.values for c in o.field_classes}
        for s in sources
        for o in s.objects
        if o.field_classes
    }


def test_nom_sans_casse_et_type(tmp_path: Path) -> None:
    rule = _rule(when={"field": ["*email*"], "type": ["string"]})
    out = _classes(apply_classification_rules(_sources(tmp_path), [rule], [GDPR]))
    # EmailSent est un booléen : la condition de type l'écarte (match: all par défaut).
    assert set(out["Customer"]) == {"Email:rgpd", "customer_email:rgpd"}
    assert out["Customer"]["Email:rgpd"] == ("Donnée personnelle",)


def test_format_et_liste_reconnus_par_le_type(tmp_path: Path) -> None:
    rule = _rule(when={"type": ["date-time", "string[]"]})
    out = _classes(apply_classification_rules(_sources(tmp_path), [rule], [GDPR]))
    assert set(out["Customer"]) == {"BirthDate:rgpd", "Phones:rgpd"}


def test_match_any(tmp_path: Path) -> None:
    rule = _rule(match="any", when={"field": ["mail"], "type": ["boolean"]})
    out = _classes(apply_classification_rules(_sources(tmp_path), [rule], [GDPR]))
    assert set(out["Customer"]) == {"EmailSent:rgpd"}
    assert set(out["CustomerDto"]) == {"Mail:rgpd"}


def test_condition_de_classe_et_de_fichier(tmp_path: Path) -> None:
    by_class = _rule(when={"class": ["*dto"], "field": ["*"]})
    out = _classes(apply_classification_rules(_sources(tmp_path), [by_class], [GDPR]))
    assert list(out) == ["CustomerDto"]
    by_file = _rule(files=["src/Domain/*"], when={"field": ["*mail*"]})
    out = _classes(apply_classification_rules(_sources(tmp_path), [by_file], [GDPR]))
    assert list(out) == ["Customer"]


def test_condition_de_tag_y_compris_par_prefixe(tmp_path: Path) -> None:
    tag_rule, errors = parse_tag_rule(
        "dto", {"files": ["*.cs"], "when": {"inherits": ["DtoBase"]}, "tags": ["technique/dto"]}
    )
    assert tag_rule is not None, errors
    tagged = apply_tag_rules(_sources(tmp_path), [tag_rule])
    rule = _rule(when={"tag": ["technique"], "field": ["*mail*"]})
    out = _classes(apply_classification_rules(tagged, [rule], [GDPR]))
    assert out == {"CustomerDto": {"Mail:rgpd": ("Donnée personnelle",)}}


def test_plus_haut_rang_l_emporte_et_union_multi_valeurs(tmp_path: Path) -> None:
    low = _rule("low", when={"field": ["Email"]})
    high = _rule("high", when={"field": ["Email"]}, values=["Catégorie particulière"])
    a = _rule("a", when={"field": ["Email"]}, scheme="lab", values=["A"])
    b = _rule("b", when={"field": ["Email"]}, scheme="lab", values=["B"])
    sources = apply_classification_rules(_sources(tmp_path), [low, high, a, b], [GDPR, LABELS])
    out = _classes(sources)["Customer"]
    assert out["Email:rgpd"] == ("Catégorie particulière",)
    assert out["Email:lab"] == ("A", "B")
    lab = next(c for o in sources[0].objects for c in o.field_classes if c.scheme == "lab")
    assert lab.rule == "a,b"


def test_regle_desactivee_ou_invalide_ne_classe_rien(tmp_path: Path) -> None:
    off = _rule(enabled=False, when={"field": ["Email"]})
    gone = _rule(when={"field": ["Email"]}, values=["Inconnue"])
    assert effect_errors(gone, [GDPR]) == ["classification_rule_value_unknown"]
    assert effect_errors(_rule(scheme="absent", when={"field": ["x"]}), [GDPR]) == [
        "classification_rule_scheme_unknown"
    ]
    two = _rule(when={"field": ["x"]}, values=["Non personnelle", "Donnée personnelle"])
    assert effect_errors(two, [GDPR]) == ["classification_rule_single_value"]
    assert _classes(apply_classification_rules(_sources(tmp_path), [off, gone], [GDPR])) == {}


@pytest.mark.parametrize(
    ("data", "code"),
    [
        ({"scheme": "rgpd", "values": ["x"]}, "classification_rule_conditions_missing"),
        ({"when": {"field": ["x"]}}, "classification_rule_effect_missing"),
        (
            {"when": {"inherits": ["x"]}, "scheme": "s", "values": ["v"]},
            "classification_rule_condition_unknown",
        ),
        (
            {"when": {"field": ["x"]}, "scheme": "s", "values": ["v"], "match": "x"},
            "classification_rule_match_invalid",
        ),
    ],
)
def test_regle_invalide(data: dict[str, object], code: str) -> None:
    rule, errors = parse_rule("r", data)
    assert rule is None and code in errors


def test_aller_retour_fichier(tmp_path: Path) -> None:
    rule = _rule("emails", name="Emails", when={"field": ["*email*"]}, files=["*.cs"])
    write_classification_rule(tmp_path, rule)
    files = read_classification_rules(tmp_path)
    assert [f.rel for f in files] == ["governance/classification-rules/emails.yaml"]
    assert files[0].rule == rule


# --- API ---------------------------------------------------------------------------


@pytest.fixture
async def sp(client, app, tmp_path: Path) -> ApiSpace:  # type: ignore[no-untyped-def]
    return await make_api_space(client, app, tmp_path)


async def _gdpr(sp: ApiSpace) -> None:
    gov = f"{sp.base}/governance/classifications"
    r = await sp.client.post(gov, json={"name": "GDPR"})
    assert r.status_code == 201, r.text
    for rank, name in ((1, "Non personnelle"), (2, "Donnée personnelle")):
        r = await sp.client.post(
            f"{gov}/gdpr/levels", json={"name": name, "short_name": name[:2].upper(), "rank": rank}
        )
        assert r.status_code == 201, r.text


async def test_api_regle_classe_les_champs_visibles_dans_l_explorateur(
    sp: ApiSpace, app: FastAPI
) -> None:
    await forge_collect(app, sp, _files())
    await _gdpr(sp)
    rules = f"{sp.base}/governance/classification-rules"
    body = {
        "name": "Emails",
        "when": {"field": ["*email*"], "type": ["string"]},
        "scheme": "gdpr",
        "values": ["Donnée personnelle"],
    }
    # Aperçu sur l'index, avant enregistrement.
    preview = await sp.client.post(
        f"{sp.base}/raw-explorer/classification-rules/preview", json=body
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["fields"] == 2

    r = await sp.client.put(f"{rules}/emails", json=body)
    assert r.status_code == 200, r.text
    listing = (await sp.client.get(rules)).json()["rules"]
    own = [(x["id"], x["errors"]) for x in listing if not x["builtin"]]
    assert own == [("emails", [])]
    # Les règles fournies visent le schéma `rgpd`, absent ici : signalées, sans effet.
    provided = [x for x in listing if x["builtin"]]
    assert provided and all(x["errors"] == ["classification_rule_scheme_unknown"] for x in provided)

    detail = await sp.client.get(
        f"{sp.base}/raw-explorer/app/object", params={"file": "customer.schema.yaml"}
    )
    assert detail.status_code == 200, detail.text
    by_field = {f["name"]: f["classification"] for f in detail.json()["fields"]}
    assert by_field["Email"] == [
        {
            "scheme": "gdpr",
            "values": ["Donnée personnelle"],
            "rule": "emails",
            "rule_name": "Emails",
        }
    ]
    assert by_field["EmailSent"] == []
    usage = await sp.client.get(f"{sp.base}/raw-explorer/classification-rules/usage")
    assert usage.json()["rules"] == {"emails": 2}
    fields = await sp.client.get(f"{sp.base}/raw-explorer/classification-rules/emails/fields")
    assert fields.json()["objects"][0]["fields"] == ["Email", "customer_email"]

    # Désactivée : plus rien.
    r = await sp.client.put(f"{rules}/emails", json={**body, "enabled": False})
    assert r.status_code == 200
    usage = await sp.client.get(f"{sp.base}/raw-explorer/classification-rules/usage")
    assert usage.json()["rules"] == {}


async def test_api_valeur_inconnue_refusee_et_schema_supprime_signale(
    sp: ApiSpace, app: FastAPI
) -> None:
    await forge_collect(app, sp, _files())
    await _gdpr(sp)
    rules = f"{sp.base}/governance/classification-rules"
    bad = {"when": {"field": ["x"]}, "scheme": "gdpr", "values": ["Secret"]}
    r = await sp.client.put(f"{rules}/bad", json=bad)
    assert r.status_code == 400
    assert r.json()["error_args"]["fields"] == ["classification_rule_value_unknown"]
    ok = {**bad, "values": ["Non personnelle"]}
    assert (await sp.client.put(f"{rules}/ok", json=ok)).status_code == 200
    # Décision de Gael (ticket 3f9c7583) : le schéma utilisé par la règle ne se supprime
    # pas ; le refus nomme la règle. Le cas « schéma disparu, règle signalée » (fichier
    # retiré à la main) reste couvert par `test_regle_desactivee_ou_invalide_ne_classe_rien`.
    gdpr = f"{sp.base}/governance/classifications/gdpr"
    r = await sp.client.delete(gdpr)
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "scheme_in_use"
    assert r.json()["error_args"]["rules"] == ["ok"]
    listing = (await sp.client.get(rules)).json()["rules"]
    own = [x for x in listing if not x["builtin"]]
    assert own[0]["errors"] == []
    assert (await sp.client.delete(f"{rules}/ok")).status_code == 204
    assert (await sp.client.delete(f"{rules}/ok")).status_code == 404
    # La règle retirée, le schéma (sans asset) se supprime.
    assert (await sp.client.delete(gdpr)).status_code == 204


# --- Créer ne remplace jamais (ticket d86cb6ef) ------------------------------------


async def test_api_creation_sur_un_id_pris_refusee_sans_rien_ecrire(sp: ApiSpace) -> None:
    await _gdpr(sp)
    rules = f"{sp.base}/governance/classification-rules"
    first = {
        "name": "Emails",
        "when": {"field": ["*email*"]},
        "scheme": "gdpr",
        "values": ["Donnée personnelle"],
    }
    # Identifiant libre : même corps qu'un enregistrement sans le drapeau.
    r = await sp.client.put(f"{rules}/emails", params={"create": "true"}, json=first)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == "emails" and r.json()["rule"]["name"] == "Emails"
    assert r.json()["path"] == "governance/classification-rules/emails.yaml"

    other = {**first, "name": "Autre", "values": ["Non personnelle"]}
    r = await sp.client.put(f"{rules}/emails", params={"create": "true"}, json=other)
    assert r.status_code == 409, r.text
    assert r.json() == {
        "error": "classification_rule_id_taken",
        "error_args": {"rule_id": "emails"},
    }
    own = [x for x in (await sp.client.get(rules)).json()["rules"] if not x["builtin"]]
    assert [(x["id"], x["rule"]["name"], x["rule"]["values"]) for x in own] == [
        ("emails", "Emails", ["Donnée personnelle"])
    ]
    # Modifier (crayon, « Activer / Désactiver ») passe par la même route, sans le
    # drapeau : inchangé.
    r = await sp.client.put(f"{rules}/emails", json={**other, "enabled": False})
    assert r.status_code == 200, r.text
    own = [x for x in (await sp.client.get(rules)).json()["rules"] if not x["builtin"]]
    assert own[0]["rule"]["name"] == "Autre" and own[0]["rule"]["enabled"] is False


async def test_api_creation_sur_l_id_d_une_regle_fournie_ou_invalide(sp: ApiSpace) -> None:
    await _gdpr(sp)
    rules = f"{sp.base}/governance/classification-rules"
    body = {"when": {"field": ["x"]}, "scheme": "gdpr", "values": ["Non personnelle"]}
    r = await sp.client.put(f"{rules}/ossie-rgpd-email", params={"create": "true"}, json=body)
    assert r.status_code == 409, r.text
    assert r.json() == {
        "error": "classification_rule_id_taken",
        "error_args": {"rule_id": "ossie-rgpd-email"},
    }
    # Préfixe réservé sans règle fournie de ce nom, majuscules : l'identifiant reste
    # refusé pour ce qu'il est, pas pour une collision.
    for bad in ("ossie-perso", "Emails"):
        r = await sp.client.put(f"{rules}/{bad}", params={"create": "true"}, json=body)
        assert r.status_code == 400 and r.json()["error"] == "invalid_request", r.text
    assert all(x["builtin"] for x in (await sp.client.get(rules)).json()["rules"])


# --- Règles fournies par Ossie (ticket c7ce55aa) -----------------------------------


def test_regles_fournies_valides_prefixees_et_id_reserve() -> None:
    from ossie_studio.governance.builtin_classification_rules import (
        builtin_classification_rules,
    )

    rules = builtin_classification_rules()
    assert len(rules) == 13
    assert all(r.id.startswith("ossie-") and r.scheme == "rgpd" for r in rules)
    rule, errors = parse_rule(
        "ossie-x", {"when": {"field": ["x"]}, "scheme": "rgpd", "values": ["v"]}
    )
    assert rule is None and "classification_rule_id_reserved" in errors


RGPD = Scheme(
    "rgpd",
    "GDPR",
    levels=[
        Level("1", "rgpd", "Non personnelle", rank=1),
        Level("2", "rgpd", "Donnée personnelle", rank=2),
        Level("3", "rgpd", "Catégorie particulière", rank=3),
        Level("4", "rgpd", "Infraction pénale", rank=4),
    ],
)


@pytest.mark.parametrize(
    ("name", "kind", "classified"),
    [
        # Ce que le jeu classe (noms inventés, en anglais et en français).
        ("ContactEmail", "string", True),
        ("customer_email", "string", True),
        ("HomePhone", "string", True),
        ("FirstName", "string", True),
        ("last_name", "string", True),
        ("Surname", "string", True),
        ("Prenom", "string", True),
        ("Rue", "string", True),
        ("AddressLine1", "string", True),
        ("ZipCode", "string", True),
        ("postal_code", "string", True),
        ("CodePostal", "string", True),
        ("Ville", "string", True),
        ("IdCardNumber", "string", True),
        ("NumeroPasseport", "string", True),
        ("BirthDate", "string", True),
        ("login", "string", True),
        ("Signature", "string", True),
        ("Avatar", "string", True),
        ("DeviceId", "string", True),
        ("ip_address", "string", True),
        ("Iban", "string", True),
        ("HealthStatus", "string", True),
        # Ce qu'il ne classe pas : mots trop courts ou trop courants pour un fragment,
        # nom d'un objet, booléen.
        ("EmailSent", "boolean", False),
        ("Mailing", "string", False),
        ("Name", "string", False),
        ("ProductName", "string", False),
        ("FileName", "string", False),
        ("Nombre", "string", False),
        ("TrueValue", "string", False),
        ("Hotel", "string", False),
        ("Velocity", "string", False),
        ("StoreZipCode", "string", False),
        ("WarehouseAddress", "string", False),
        ("IndexSignature", "string", False),
        ("ServerIpAddress", "string", False),
        ("MobileApp", "string", False),
        ("TokenUsername", "string", False),
        ("HasGeographicCoordinates", "boolean", False),
    ],
)
def test_jeu_rgpd_classe_les_noms_de_personne_et_ecarte_les_faux_positifs(
    tmp_path: Path, name: str, kind: str, classified: bool
) -> None:
    """Échantillon inventé : des noms qui désignent une personne, et des noms voisins
    (même mot en fragment, objet, booléen) que les motifs génériques ne doivent pas classer."""
    from ossie_studio.governance.builtin_classification_rules import (
        builtin_classification_rules,
    )

    raw = tmp_path / "sources/app/raw"
    raw.mkdir(parents=True)
    (tmp_path / "sources/app/manifest.yaml").write_text(_manifest("app"), encoding="utf-8")
    (raw / "x.schema.yaml").write_text(_schema("X", {name: {"type": kind}}), encoding="utf-8")
    sources = apply_classification_rules(
        [collect_source_entries(tmp_path, "app")], builtin_classification_rules(), [RGPD]
    )
    found = [c.field for o in sources[0].objects for c in o.field_classes]
    assert (found == [name]) is classified


async def test_api_regle_fournie_desactivable(sp: ApiSpace, app: FastAPI) -> None:
    await forge_collect(app, sp, _files())
    gov = f"{sp.base}/governance/classifications"
    r = await sp.client.post(gov, json={"id": "rgpd", "name": "GDPR"})
    assert r.status_code == 201, r.text
    scheme_id = r.json()["id"]
    assert scheme_id == "rgpd"
    for rank, name in (
        (1, "Non personnelle"),
        (2, "Donnée personnelle"),
        (3, "Catégorie particulière"),
        (4, "Infraction pénale"),
    ):
        r = await sp.client.post(
            f"{gov}/rgpd/levels", json={"name": name, "short_name": name[:2], "rank": rank}
        )
        assert r.status_code == 201, r.text
    rules = f"{sp.base}/governance/classification-rules"
    listing = (await sp.client.get(rules)).json()["rules"]
    email = next(x for x in listing if x["id"] == "ossie-rgpd-email")
    assert email["builtin"] is True and email["errors"] == [] and email["rule"]["enabled"] is True
    usage = f"{sp.base}/raw-explorer/classification-rules/usage"
    # Email, customer_email (Customer) et Mail (CustomerDto) ; EmailSent est un booléen.
    assert (await sp.client.get(usage)).json()["rules"]["ossie-rgpd-email"] == 3
    r = await sp.client.put(f"{rules}/ossie-rgpd-email/state", json={"enabled": False})
    assert r.status_code == 200, r.text
    assert r.json()["rule"]["enabled"] is False
    assert "ossie-rgpd-email" not in (await sp.client.get(usage)).json()["rules"]
    r = await sp.client.put(f"{rules}/ossie-rgpd-email/state", json={"enabled": True})
    assert (await sp.client.get(usage)).json()["rules"]["ossie-rgpd-email"] == 3
    assert (
        await sp.client.put(f"{rules}/ossie-inconnue/state", json={"enabled": True})
    ).status_code == 404


async def test_api_renommer_niveau_vise_par_regle_fournie_exige_confirmation(
    sp: ApiSpace,
) -> None:
    """Décision de Gael (ticket 3f9c7583) : le renommage d'un niveau visé par une règle
    fournie est refusé sans confirmation, en listant les règles, puis passe confirmé."""
    gov = f"{sp.base}/governance/classifications"
    r = await sp.client.post(
        gov, json={"id": "rgpd", "name": "GDPR", "levels": [
            {"name": "Donnée personnelle", "short_name": "DP", "rank": 2},
        ]},
    )  # fmt: skip
    assert r.status_code == 201, r.text
    level = r.json()["levels"][0]
    body = {"name": "Données personnelles", "short_name": "DP", "rank": 2}
    r = await sp.client.put(f"{gov}/rgpd/levels/{level['id']}", json=body)
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "level_rename_breaks_builtin_rules"
    args = r.json()["error_args"]
    assert "ossie-rgpd-email" in args["rules"] and args["name"] == "Donnée personnelle"
    assert len(args["rule_names"]) == len(args["rules"])
    names = [lv["name"] for lv in (await sp.client.get(gov)).json()["schemes"][0]["levels"]]
    assert names == ["Donnée personnelle"]
    r = await sp.client.put(
        f"{gov}/rgpd/levels/{level['id']}", params={"confirm_builtin_rules": "true"}, json=body
    )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Données personnelles"
    # Annoncé, et constaté : la règle fournie ne correspond plus au schéma.
    listing = (await sp.client.get(f"{sp.base}/governance/classification-rules")).json()["rules"]
    email = next(x for x in listing if x["id"] == "ossie-rgpd-email")
    assert email["errors"] == ["classification_rule_value_unknown"]


def test_motif_de_fichier_invalide_ou_explosif_refuse() -> None:
    """Ticket a25d5ee4, critère 2 : un `/…/` du champ `files` est contrôlé comme ceux des
    règles de tags ; il était accepté et ne correspondait jamais, ou figeait l'index."""
    from tests.test_tag_rules import UNSUPPORTED

    base = {"scheme": "rgpd", "values": ["Donnée personnelle"], "when": {"field": ["Email"]}}
    # Sous RE2 (décision de Gael, ticket a25d5ee4) : illisible, ou construction que RE2 ne
    # sait pas compiler (référence arrière, regard arrière).
    for files in (["/(non fermé/"], [UNSUPPORTED[0]], ["*.sql", UNSUPPORTED[2]]):
        rule, errors = parse_rule("r", {**base, "files": files})
        assert (rule, errors) == (None, ["classification_rule_files_invalid"]), files
    rule, errors = parse_rule("r", {**base, "files": [r"/src/.*\.sql/", "*.yaml"]})
    assert rule is not None, errors
