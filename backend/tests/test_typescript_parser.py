from __future__ import annotations

import pytest
import structlog
from structlog.testing import capture_logs

from ossie_studio.parsers import typescript
from ossie_studio.parsers.conventions import load_schema, validate_schema
from ossie_studio.parsers.typescript import TypeScriptParser, file_functions


def _parse(code: str, path: str = "a.ts") -> dict[str, dict]:
    objects = TypeScriptParser().parse({path: code.encode("utf-8")})
    out: dict[str, dict] = {}
    for obj in objects:
        schema = load_schema(obj.schema)
        validate_schema(schema)  # critère 4 : tout passe le validateur des conventions
        out[obj.key] = schema
    return out


def test_interface_types_optionnel_et_nullable() -> None:
    schemas = _parse(
        "export interface Point {\n"
        "  x: number;\n"
        "  y?: number;\n"
        "  label: string | null;\n"
        "  actif: boolean;\n"
        "}\n"
    )
    point = schemas["a-point"]
    assert point["x-language"] == "typescript"
    assert point["x-kind"] == "interface"
    assert point["x-visibility"] == "public"
    assert point["properties"]["x"] == {"type": "number", "x-visibility": "public"}
    # `| null` : null admis dans le type, et facultatif.
    assert point["properties"]["label"]["type"] == ["string", "null"]
    # y? facultatif, label nullable → hors required.
    assert set(point["required"]) == {"x", "actif"}


def test_alias_objet_vs_non_objet() -> None:
    schemas = _parse(
        "export type Alias = { a: number };\n"
        "export type Id = string;\n"
        "export interface C { code: Id; }\n"
    )
    # Alias objet → schéma propre ; alias non objet (Id) → pas de schéma propre.
    assert "a-alias" in schemas
    assert "a-id" not in schemas
    # Une propriété de type Id reçoit le type résolu (alias dans le même fichier).
    assert schemas["a-c"]["properties"]["code"]["type"] == "string"


def test_enum_valeurs() -> None:
    schemas = _parse("export enum Color { Red, Green = 2, Blue }\n")
    assert schemas["a-color"]["enum"] == [0, 2, 3]
    assert schemas["a-color"]["x-kind"] == "enum"


def test_enum_chaine() -> None:
    schemas = _parse("export enum E { A = 'a', B = 'b' }\n")
    assert schemas["a-e"]["enum"] == ["a", "b"]


def test_union_de_litteraux_devient_enum() -> None:
    schemas = _parse("export interface C { k: 'a' | 'b'; }\n")
    assert schemas["a-c"]["properties"]["k"]["enum"] == ["a", "b"]


def test_union_objets_oneof() -> None:
    schemas = _parse(
        "export interface A { a: number; }\n"
        "export interface B { b: number; }\n"
        "export interface C { v: A | B; }\n"
    )
    v = schemas["a-c"]["properties"]["v"]
    assert v["oneOf"] == [{"$ref": "a-a.schema.yaml"}, {"$ref": "a-b.schema.yaml"}]


def test_intersection_allof() -> None:
    schemas = _parse(
        "export interface A { a: number; }\n"
        "export interface B { b: number; }\n"
        "export interface C { v: A & B; }\n"
    )
    v = schemas["a-c"]["properties"]["v"]
    assert v["allOf"] == [{"$ref": "a-a.schema.yaml"}, {"$ref": "a-b.schema.yaml"}]


def test_heritage_allof_resolu_et_externe() -> None:
    schemas = _parse(
        "export interface Base { id: number; }\n"
        "export interface Fille extends Base { nom: string; }\n"
        "export interface Autre extends Externe { a: number; }\n"
    )
    assert schemas["a-fille"]["allOf"] == [{"$ref": "a-base.schema.yaml"}]
    assert set(schemas["a-fille"]["properties"]) == {"nom"}
    assert schemas["a-autre"]["allOf"] == [{"x-unresolved-type": "Externe"}]


def test_reference_resolue_vs_externe() -> None:
    schemas = _parse(
        "export interface Ligne { n: number; }\n"
        "export interface Commande { ligne: Ligne; autre: Autre; }\n"
    )
    props = schemas["a-commande"]["properties"]
    assert props["ligne"]["$ref"] == "a-ligne.schema.yaml"
    assert props["autre"]["x-unresolved-type"] == "Autre"


def test_type_utilitaire_non_resolu() -> None:
    schemas = _parse(
        "export interface Point { x: number; }\n"
        "export interface C { p: Partial<Point>; o: Omit<Point, 'x'>; }\n"
    )
    props = schemas["a-c"]["properties"]
    assert props["p"]["x-unresolved-type"] == "Partial<Point>"
    assert props["o"]["x-unresolved-type"] == "Omit<Point, 'x'>"


def test_collections_record_et_index() -> None:
    schemas = _parse(
        "export interface C {\n"
        "  tags: string[];\n"
        "  arr: Array<number>;\n"
        "  meta: Record<string, number>;\n"
        "}\n"
        "export interface M { [k: string]: number; }\n"
    )
    props = schemas["a-c"]["properties"]
    assert props["tags"]["type"] == "array" and props["tags"]["items"]["type"] == "string"
    assert props["arr"]["type"] == "array"
    assert props["meta"]["additionalProperties"]["type"] == "number"
    assert schemas["a-m"]["additionalProperties"]["type"] == "number"


def test_classe_decorateurs_et_parametres_constructeur() -> None:
    schemas = _parse(
        "export class Order {\n"
        "  @Column() name: string;\n"
        "  private secret: number;\n"
        "  constructor(public tag: string, plain: number, readonly ro: boolean) {}\n"
        "  compute(): number { return 1; }\n"
        "}\n"
    )
    order = schemas["a-order"]
    assert order["x-kind"] == "class"
    assert any(a["nom"] == "Column" for a in order["properties"]["name"]["x-annotations"])
    assert order["properties"]["secret"]["x-visibility"] == "private"
    # Paramètres de constructeur public / readonly → propriétés ; `plain` exclu.
    assert "tag" in order["properties"] and "ro" in order["properties"]
    assert "plain" not in order["properties"]
    # La méthode est ignorée.
    assert "compute" not in order["properties"]


def test_jsdoc_description() -> None:
    schemas = _parse("/** Doc de C. */\nexport interface C { a: number; }\n")
    assert schemas["a-c"]["description"] == "Doc de C."


def test_tuple() -> None:
    schemas = _parse("export interface C { t: [number, string]; }\n")
    t = schemas["a-c"]["properties"]["t"]
    assert t["type"] == "array"
    assert t["prefixItems"] == [{"type": "number"}, {"type": "string"}]


def test_non_exporte_est_interne() -> None:
    schemas = _parse("interface C { a: number; }\n")
    assert schemas["a-c"]["x-visibility"] == "internal"


def test_tsx_est_lu() -> None:
    schemas = _parse("export interface Props { title: string; }\n", path="a.tsx")
    assert schemas["a-props"]["properties"]["title"]["type"] == "string"


def test_d_ts_est_exclu() -> None:
    parser = TypeScriptParser()
    assert parser.handles("a.ts") is True
    assert parser.handles("a.tsx") is True
    assert parser.handles("a.d.ts") is False


def test_module_dans_la_cle() -> None:
    schemas = _parse("export interface User { a: number; }\n", path="models/user.ts")
    assert "models-user-user" in schemas


def test_fichier_invalide_lit_les_types_lisibles() -> None:
    objects = TypeScriptParser().parse(
        {"a.ts": b"export interface Good { a: number; }\ninterface Bad { a: ; \n"}
    )
    keys = {o.key for o in objects}
    assert "a-good" in keys


def test_fichier_sans_type_ne_produit_rien() -> None:
    objects = TypeScriptParser().parse({"a.ts": b"const x = 1;\nfunction f() { return 2; }\n"})
    assert objects == []


def test_version_inclut_la_grammaire() -> None:
    # 1.5 : paramètres de type des déclarations génériques (ticket e200c3db) ; les
    # fichiers collectés sont relus une fois.
    assert TypeScriptParser().version.startswith("1.5-ts")


def test_module_comme_espace_de_noms() -> None:
    schemas = _parse("export interface Order { id: number }", path="src/api/order.ts")
    ns = next(iter(schemas.values()))["x-namespace"]
    assert ns and "order" in ns


# --- Membres des enums (ticket a972e813) --------------------------------------


def test_enum_numerique_membres_valeur_ecrite_seulement() -> None:
    schemas = _parse("export enum Color {\n  /** Rouge vif */ Red,\n  Green = 2,\n  Blue\n}\n")
    color = schemas["a-color"]
    # `enum` garde son sens historique (valeurs, implicites comprises).
    assert color["enum"] == [0, 2, 3]
    assert color["x-enum-members"] == [
        {"name": "Red", "description": "Rouge vif"},
        {"name": "Green", "value": 2},
        {"name": "Blue"},
    ]


def test_enum_chaine_membres() -> None:
    schemas = _parse("export enum E { A = 'a', /** Le B */ B = \"b\", C = -1, D = 1 << 2 }\n")
    assert schemas["a-e"]["x-enum-members"] == [
        {"name": "A", "value": "a"},
        {"name": "B", "value": "b", "description": "Le B"},
        {"name": "C", "value": -1},
        {"name": "D", "value": "1 << 2"},
    ]


# --- Dix cas d'extraction fausse (ticket 5639625a) -----------------------------


def _prop(schema: dict, name: str) -> dict:
    """La propriété sans sa visibilité : seul le type importe à ces tests."""
    return {k: v for k, v in schema["properties"][name].items() if k != "x-visibility"}


def test_union_avec_undefined_champ_facultatif_sans_valeur_undefined() -> None:
    a = _parse("export interface A { o: string | undefined; v: undefined | number; }\n")["a-a"]
    assert a["properties"]["o"] == {"type": "string", "x-visibility": "public"}
    assert _prop(a, "v") == {"type": "number"}
    assert "required" not in a


def test_litteral_chaine_undefined_reste_une_valeur() -> None:
    # Interdit du ticket : `'undefined'` écrit en chaîne est une valeur, pas l'absence.
    a = _parse("export interface A { k: 'undefined' | 'a'; }\n")["a-a"]
    assert _prop(a, "k") == {"enum": ["undefined", "a"]}
    assert a["required"] == ["k"]


def test_union_null_et_undefined_type_externe_hors_required() -> None:
    a = _parse("export interface A { n: Foo | null | undefined; }\n")["a-a"]
    assert a["properties"]["n"] == {"x-unresolved-type": "Foo", "x-visibility": "public"}
    assert "required" not in a


def test_union_null_et_undefined_type_du_fichier_ref_ou_null() -> None:
    schemas = _parse(
        "export interface Foo { id: number }\nexport interface A { n: Foo | null | undefined; }\n"
    )
    assert _prop(schemas["a-a"], "n") == {
        "oneOf": [{"$ref": "a-foo.schema.yaml"}, {"type": "null"}]
    }
    assert "required" not in schemas["a-a"]


def test_union_null_au_milieu_ou_en_tete_null_conserve() -> None:
    a = _parse(
        "export interface A {\n"
        "  milieu: string | null | number;\n"
        "  tete: null | string | number;\n"
        "  fin: string | number | null;\n"
        "  parentheses: (string | null) | number;\n"
        "  requis: boolean;\n"
        "}\n"
    )["a-a"]
    attendu = {"oneOf": [{"type": "string"}, {"type": "number"}, {"type": "null"}]}
    for name in ("milieu", "tete", "fin", "parentheses"):
        assert _prop(a, name) == attendu, name
    assert a["required"] == ["requis"]


def test_union_de_trois_types_un_seul_oneof_a_plat() -> None:
    a = _parse("export interface A { v: string | number | boolean; }\n")["a-a"]
    assert _prop(a, "v") == {"oneOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}]}
    assert a["required"] == ["v"]


def test_union_de_litteraux_avec_null_au_milieu_enum_nullable() -> None:
    a = _parse("export interface A { k: 'a' | null | 'b'; l: 'a' | 'b'; }\n")["a-a"]
    assert _prop(a, "k") == {"enum": ["a", "b", None]}
    # Non-régression (critère 11) : la fusion des littéraux en `enum` demeure.
    assert _prop(a, "l") == {"enum": ["a", "b"]}
    assert a["required"] == ["l"]


def test_alias_non_generique_nullable_dans_une_union_null_conserve() -> None:
    # Le `null` porté par un alias inliné ne se voit qu'à la résolution.
    schemas = _parse(
        "export type MaybeS = string | null;\nexport interface A { v: MaybeS | number; }\n"
    )
    a = schemas["a-a"]
    assert _prop(a, "v") == {"oneOf": [{"type": "string"}, {"type": "number"}, {"type": "null"}]}
    assert "required" not in a


def test_classe_abstraite_objet_proprietes_methodes_et_heritage() -> None:
    objects = {
        o.key: o
        for o in TypeScriptParser().parse(
            {
                "a.ts": b"export abstract class Shape { name: string; abstract area(): number; }\n"
                b"export class Circle extends Shape { r: number = 0; }\n"
            }
        )
    }
    shape = load_schema(objects["a-shape"].schema)
    assert shape["x-kind"] == "class"
    assert shape["properties"]["name"] == {"type": "string", "x-visibility": "public"}
    assert load_schema(objects["a-circle"].schema)["allOf"] == [{"$ref": "a-shape.schema.yaml"}]
    # La méthode abstraite figure comme une méthode ordinaire d'une classe exportée.
    methods = load_schema(objects["a-shape"].extend or "")["methods"]
    assert [(m["name"], m["visibility"], m["returns"]["type"]) for m in methods] == [
        ("area", "public", "number")
    ]


def test_classe_abstraite_non_exportee_interne_sans_methodes() -> None:
    objects = TypeScriptParser().parse({"a.ts": b"abstract class S { abstract f(): void; }\n"})
    assert [(o.key, o.extend) for o in objects] == [("a-s", None)]
    assert load_schema(objects[0].schema)["x-visibility"] == "internal"


def test_namespaces_et_modules_declares_un_objet_par_type() -> None:
    schemas = _parse(
        "export namespace Api { export interface User { id: number } interface Prive {} }\n"
        "namespace Internal { export interface Hidden { x: string } }\n"
        "declare module 'foo' { export interface Bar { y: number } }\n"
        "declare namespace Glob { interface G { z: number } }\n"
        "declare enum DE { Q }\n"
    )
    assert sorted(schemas) == [
        "a-api-prive",
        "a-api-user",
        "a-de",
        "a-foo-bar",
        "a-glob-g",
        "a-internal-hidden",
    ]
    assert set(schemas["a-api-user"]["properties"]) == {"id"}
    assert set(schemas["a-internal-hidden"]["properties"]) == {"x"}
    assert set(schemas["a-foo-bar"]["properties"]) == {"y"}
    assert set(schemas["a-glob-g"]["properties"]) == {"z"}
    assert schemas["a-de"]["x-kind"] == "enum" and schemas["a-de"]["enum"] == [0]
    # Le namespace d'origine se lit dans `x-namespace`, à la suite du module.
    assert schemas["a-api-user"]["x-namespace"] == "a.Api"
    assert schemas["a-foo-bar"]["x-namespace"] == "a.foo"
    assert schemas["a-de"]["x-namespace"] == "a"
    # Public : écrit avec `export` (dans un namespace exporté ou non, comme
    # `module X { export … }` avant ce ticket), ou membre d'une déclaration
    # ambiante exportée ou d'un `declare module` ; interne sinon.
    assert {k: s["x-visibility"] for k, s in schemas.items()} == {
        "a-api-user": "public",
        "a-api-prive": "internal",
        "a-internal-hidden": "public",
        "a-foo-bar": "public",
        "a-glob-g": "internal",
        "a-de": "internal",
    }


def test_namespaces_emboites_cle_qualifiee_par_chaque_niveau() -> None:
    schemas = _parse(
        "namespace A { namespace B { interface C {} } }\n"
        "export namespace X.Y { export interface Z { u: C } }\n"
    )
    assert sorted(schemas) == ["a-a-b-c", "a-x-y-z"]
    assert schemas["a-a-b-c"]["x-namespace"] == "a.A.B"
    assert schemas["a-x-y-z"]["x-visibility"] == "public"
    # Un type rangé dans un namespace se résout comme les autres dans le groupe.
    assert _prop(schemas["a-x-y-z"], "u") == {"$ref": "a-a-b-c.schema.yaml"}


def test_declarations_ambiantes_exportees_objets_publics() -> None:
    schemas = _parse(
        "export declare namespace EN { interface I { a: number } }\n"
        "export declare class EDC { b: number; }\n"
        "declare interface DI { c: number }\n"
    )
    assert {k: s["x-visibility"] for k, s in schemas.items()} == {
        "a-en-i": "public",
        "a-edc": "public",
        "a-di": "internal",
    }
    assert set(schemas["a-edc"]["properties"]) == {"b"}


def test_module_ancien_mot_cle_resultat_d_avant_garde() -> None:
    # `module X { … }` (ancienne écriture de `namespace`) était déjà lu avant le
    # ticket 5639625a : la clé, la visibilité et les méthodes d'une classe
    # exportée ne bougent pas ; seul `x-namespace` suit le namespace d'origine.
    objects = {
        o.key: o
        for o in TypeScriptParser().parse(
            {
                "a.ts": b"module Old { export interface O { o: number }\n"
                b"  export class K { run(): void {} } }\n"
            }
        )
    }
    assert sorted(objects) == ["a-old-k", "a-old-o"]
    o = load_schema(objects["a-old-o"].schema)
    assert (o["x-visibility"], o["x-namespace"]) == ("public", "a.Old")
    assert load_schema(objects["a-old-k"].schema)["x-visibility"] == "public"
    methods = load_schema(objects["a-old-k"].extend or "")["methods"]
    assert [m["name"] for m in methods] == ["run"]


def test_declare_global_non_lu_et_jsdoc_d_une_declaration_ambiante() -> None:
    schemas = _parse(
        "declare global { interface Window { w: number } }\n"
        "/** Les modes. */\nexport declare enum Mode { A }\n"
    )
    assert sorted(schemas) == ["a-mode"]
    assert schemas["a-mode"]["description"] == "Les modes."


def test_type_de_premier_niveau_prioritaire_sur_homonyme_de_namespace() -> None:
    # La cible d'une référence déjà collectée ne bouge pas quand un namespace,
    # désormais lu, porte un type du même nom.
    schemas = _parse(
        "namespace Api { export interface User { id: number } }\n"
        "export interface User { nom: string }\n"
        "export interface Order { u: User }\n"
    )
    assert _prop(schemas["a-order"], "u") == {"$ref": "a-user.schema.yaml"}
    assert set(schemas["a-user"]["properties"]) == {"nom"}
    assert set(schemas["a-api-user"]["properties"]) == {"id"}


def test_alias_generique_argument_de_type_substitue() -> None:
    schemas = _parse(
        "export type Nullable<T> = T | null;\n"
        "export interface User { id: number }\n"
        "export interface A { owner: Nullable<User>; liste: Nullable<string[]>; }\n"
    )
    a = schemas["a-a"]
    assert _prop(a, "owner") == {"oneOf": [{"$ref": "a-user.schema.yaml"}, {"type": "null"}]}
    assert _prop(a, "liste") == {"type": ["array", "null"], "items": {"type": "string"}}
    assert "required" not in a
    assert "a-nullable" not in schemas


def test_alias_generique_a_deux_parametres_chaque_argument_a_sa_place() -> None:
    a = _parse(
        "export type Paire<K, V> = { cle: K; valeurs: V[] } | null;\n"
        "export interface A { p: Paire<string, number>; }\n"
    )["a-a"]
    assert _prop(a, "p") == {
        "type": ["object", "null"],
        "properties": {
            "cle": {"type": "string", "x-visibility": "public"},
            "valeurs": {"type": "array", "items": {"type": "number"}, "x-visibility": "public"},
        },
        "required": ["cle", "valeurs"],
    }


def test_alias_generique_sans_ses_arguments_parametre_jamais_rendu() -> None:
    # Repli volontaire : sans de quoi substituer, l'alias n'est pas inliné.
    a = _parse(
        "export type Nullable<T> = T | null;\n"
        "export type Paire<K, V> = [K, V];\n"
        "export interface A { nu: Nullable; un: Paire<string>; }\n"
    )["a-a"]
    assert _prop(a, "nu") == {"x-unresolved-type": "Nullable"}
    assert _prop(a, "un") == {"x-unresolved-type": "Paire<string>"}
    assert a["required"] == ["nu", "un"]


def test_alias_generique_recursif_ne_boucle_pas() -> None:
    a = _parse(
        "export type Arbre<T> = T | Arbre<T>[];\nexport interface A { racine: Arbre<number>; }\n"
    )["a-a"]
    assert _prop(a, "racine")["oneOf"][0] == {"type": "number"}


def test_nom_de_propriete_entre_guillemets_sans_guillemets() -> None:
    a = _parse("export interface A { 'content-type': string; \"x-id\": number; }\n")["a-a"]
    assert a["properties"] == {
        "content-type": {"type": "string", "x-visibility": "public"},
        "x-id": {"type": "number", "x-visibility": "public"},
    }
    assert a["required"] == ["content-type", "x-id"]


def test_nom_de_champ_de_classe_entre_guillemets_sans_guillemets() -> None:
    k = _parse("export class K { 'content-type': string; }\n")["a-k"]
    assert list(k["properties"]) == ["content-type"]
    assert k["required"] == ["content-type"]


def test_interfaces_fusionnees_meme_fichier_proprietes_reunies() -> None:
    schemas = _parse(
        "export interface Base { id: number }\n"
        "export interface Cfg { a: string }\n"
        "export interface Cfg extends Base { b: number; a: string }\n"
    )
    cfg = schemas["a-cfg"]
    assert list(cfg["properties"]) == ["a", "b"]
    assert cfg["required"] == ["a", "b"]
    assert cfg["allOf"] == [{"$ref": "a-base.schema.yaml"}]


def test_meme_nom_qualifie_dans_deux_fichiers_premier_garde_sans_fusion() -> None:
    # `a.ts` et `a.tsx` donnent le même module : une collision de clé, pas une
    # fusion de déclarations (qui n'existe qu'au sein d'un fichier).
    objects = TypeScriptParser().parse(
        {
            "a.ts": b"export interface Cfg { a: string }\n",
            "a.tsx": b"export interface Cfg { b: number }\n",
        }
    )
    assert [(o.key, o.sources) for o in objects] == [("a-cfg", ["a.ts", "a.tsx"])]
    assert list(load_schema(objects[0].schema)["properties"]) == ["a"]


def test_classe_et_interface_homonymes_non_fusionnees() -> None:
    schemas = _parse("export class Cfg { a: string }\nexport interface Cfg { b: number }\n")
    assert schemas["a-cfg"]["x-kind"] == "class"
    assert list(schemas["a-cfg"]["properties"]) == ["a"]


def test_readonly_tableau_lu_comme_tableau() -> None:
    r = _parse(
        "export interface R { tags?: readonly string[]; ro: ReadonlyArray<string>; "
        "t: readonly [number, string]; }\n"
    )["a-r"]
    tableau = {"type": "array", "items": {"type": "string"}}
    assert _prop(r, "tags") == tableau
    assert _prop(r, "ro") == tableau
    assert _prop(r, "t") == {
        "type": "array",
        "prefixItems": [{"type": "number"}, {"type": "string"}],
    }
    assert r["required"] == ["ro", "t"]


def test_enum_valeur_negative_nombre_et_compteur_repris() -> None:
    e = _parse("export enum E { A, B = 5, C, D = 'd', E = -1, F }\n")["a-e"]
    assert e["enum"] == [0, 5, 6, "d", -1, 0]
    assert e["x-enum-members"] == [
        {"name": "A"},
        {"name": "B", "value": 5},
        {"name": "C"},
        {"name": "D", "value": "d"},
        {"name": "E", "value": -1},
        {"name": "F"},
    ]


def test_enum_chaine_qui_ressemble_a_un_nombre_reste_une_chaine() -> None:
    e = _parse("export enum E { A = '-1', B = 1.5, C }\n")["a-e"]
    assert e["enum"] == ["-1", 1.5, 2.5]


def test_enum_expression_calculee_gardee_en_texte() -> None:
    e = _parse("export enum E { A = 1 << 2, B = -X }\n")["a-e"]
    assert e["enum"] == ["1 << 2", "-X"]


# Ticket 5a768c0b : une méthode ou un paramètre sans nom (fichier en cours d'écriture)
# levait `ConventionError(functions_invalid)` et faisait échouer toute la collecte.
def _method_names(code: str, path: str, key: str) -> list[str]:
    objects = {o.key: o for o in TypeScriptParser().parse({path: code.encode()})}
    return [m["name"] for m in load_schema(objects[key].extend or "{}").get("methods", [])]


def test_methode_avec_parametre_sans_nom_ecartee() -> None:
    for signature in ("find(?: number): void {}", "find(@Param() ?: number): void {}"):
        code = f"export class Ctl {{\n  {signature}\n  ok(a: number): void {{}}\n}}\n"
        assert _method_names(code, "ctl.ts", "ctl-ctl") == ["ok"], signature


def test_methode_sans_nom_tsx_ecartee() -> None:
    code = (
        "export class UserController extends BaseCtl implements OnInit {\n"
        "(public readonly a: string, private b?: number, c = 1) { super(); }\n"
        "ok(): void {}\n}\n"
    )
    assert _method_names(code, "a.tsx", "a-usercontroller") == ["ok"]


def test_methode_ecartee_tracee_au_journal(monkeypatch: pytest.MonkeyPatch) -> None:
    code = "export class Ctl {\n  find(?: number): void {}\n}\n"
    # Un journaliseur neuf : celui du module garde sa configuration à sa première utilisation
    # (`cache_logger_on_first_use`), et un test précédent a pu déjà s'en servir.
    monkeypatch.setattr(typescript, "log", structlog.get_logger())
    with capture_logs() as logs:
        _method_names(code, "ctl.ts", "ctl-ctl")
    assert [(e["event"], e["file"], e["line"]) for e in logs] == [
        ("typescript_method_unreadable", "ctl.ts", 2)
    ]


def test_fonction_exportee_avec_parametre_sans_nom_ecartee() -> None:
    code = b"export function find(?: number): void {}\nexport function ok(a: number): void {}\n"
    assert [f["name"] for f in file_functions("f.ts", code)] == ["ok"]


# --- Paramètres de type d'une déclaration générique (ticket e200c3db) ----------


def test_interface_generique_parametre_de_type_nomme() -> None:
    box = _parse("export interface Box<T> { v: T; w: T[]; n?: T | null; }\n")["a-box"]
    assert box["x-generic-parameters"] == ["T"]
    assert _prop(box, "v") == {"x-generic-type": "T"}
    assert _prop(box, "w") == {"type": "array", "items": {"x-generic-type": "T"}}
    assert _prop(box, "n") == {"x-generic-type": "T"}
    assert box["required"] == ["v", "w"]


def test_alias_objet_et_classe_generiques_parametres_nommes() -> None:
    schemas = _parse(
        "export type Paire<K, V extends object = {}> = { cle: K; valeur: { v: V } };\n"
        "export class Depot<T> { item: T; constructor(public dernier: T) {} }\n"
    )
    paire = schemas["a-paire"]
    assert paire["x-generic-parameters"] == ["K", "V"]
    assert _prop(paire, "cle") == {"x-generic-type": "K"}
    assert _prop(paire, "valeur")["properties"]["v"] == {
        "x-generic-type": "V",
        "x-visibility": "public",
    }
    depot = schemas["a-depot"]
    assert depot["x-generic-parameters"] == ["T"]
    assert _prop(depot, "item") == {"x-generic-type": "T"}
    assert _prop(depot, "dernier") == {"x-generic-type": "T"}


def test_vrai_type_t_hors_des_declarations_qui_le_prennent_en_parametre() -> None:
    schemas = _parse(
        "export interface T { id: number }\n"
        "export interface Box<T> { v: T }\n"
        "export interface Autre { t: T; b: Box<T> }\n"
        "export type Nullable<U> = U | null;\n"
        "export interface Enveloppe<T> { n: Nullable<T> }\n"
    )
    assert _prop(schemas["a-box"], "v") == {"x-generic-type": "T"}
    autre = schemas["a-autre"]
    assert "x-generic-parameters" not in autre
    assert _prop(autre, "t") == {"$ref": "a-t.schema.yaml"}
    assert _prop(autre, "b") == {"$ref": "a-box.schema.yaml"}
    # Un alias générique inliné dans une déclaration générique garde le paramètre.
    assert _prop(schemas["a-enveloppe"], "n") == {"x-generic-type": "T"}
