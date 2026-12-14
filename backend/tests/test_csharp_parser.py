from __future__ import annotations

from ossie_studio.parsers.conventions import load_schema, validate_schema
from ossie_studio.parsers.csharp import CSharpParser


def _parse(code: str, path: str = "a.cs") -> dict[str, dict]:
    objects = CSharpParser().parse({path: code.encode("utf-8")})
    out: dict[str, dict] = {}
    for obj in objects:
        schema = load_schema(obj.schema)
        validate_schema(schema)  # critère 6 : tout passe le validateur
        out[obj.key] = schema
    return out


def test_classe_proprietes_et_types() -> None:
    schemas = _parse(
        "namespace App; public class C {"
        " public string Nom { get; set; }"
        " public int Age { get; set; }"
        " public bool Actif { get; init; }"
        " public Guid Id { get; set; }"
        " public DateTime Cree { get; set; }"
        "}"
    )
    c = schemas["app-c"]
    assert c["title"] == "C"
    assert c["x-language"] == "csharp"
    assert c["x-visibility"] == "public"
    assert c["properties"]["Nom"]["type"] == "string"
    # Type référence (string) sans annotation : facultatif et signalé.
    assert c["properties"]["Nom"]["x-nullability"] == "unknown"
    assert c["properties"]["Age"] == {
        "type": "integer",
        "format": "int32",
        "x-visibility": "public",
    }
    assert c["properties"]["Id"]["format"] == "uuid"
    assert c["properties"]["Cree"]["format"] == "date-time"
    # Types valeur non nullables → obligatoires.
    assert set(c["required"]) == {"Age", "Actif", "Id", "Cree"}


def test_membres_prives_et_statiques_ignores() -> None:
    schemas = _parse(
        "namespace App; public class C {"
        " public int A { get; set; }"
        " private int B { get; set; }"
        " public static int C2 { get; set; }"
        " internal int D { get; set; }"
        "}"
    )
    assert set(schemas["app-c"]["properties"]) == {"A"}


def test_nullable_et_reference_sans_annotation() -> None:
    schemas = _parse(
        "namespace App; public class C {"
        " public int? Total { get; set; }"
        " public string Nom { get; set; }"
        "}"
    )
    props = schemas["app-c"]["properties"]
    assert "Total" not in schemas["app-c"].get("required", [])
    # Type référence (string) sans annotation : facultatif et signalé.
    assert props["Nom"]["x-nullability"] == "unknown"
    assert "Nom" not in schemas["app-c"].get("required", [])


def test_collections_et_dictionnaire() -> None:
    schemas = _parse(
        "namespace App; public class C {"
        " public List<int> L { get; set; }"
        " public int[] T { get; set; }"
        " public Dictionary<string,int> M { get; set; }"
        "}"
    )
    props = schemas["app-c"]["properties"]
    assert props["L"]["type"] == "array" and props["L"]["items"]["type"] == "integer"
    assert props["T"]["type"] == "array"
    assert props["M"]["type"] == "object"
    assert props["M"]["additionalProperties"]["type"] == "integer"


def test_record_positionnel() -> None:
    schemas = _parse("namespace App; public record Point(double X, double Y);")
    point = schemas["app-point"]
    assert point["x-kind"] == "record"
    assert set(point["properties"]) == {"X", "Y"}
    assert set(point["required"]) == {"X", "Y"}


def test_enum() -> None:
    schemas = _parse("namespace App; public enum S { A, B, C }")
    assert schemas["app-s"]["enum"] == ["A", "B", "C"]
    assert schemas["app-s"]["x-kind"] == "enum"


def test_heritage_allof_sans_aplatir() -> None:
    schemas = _parse(
        "namespace App;"
        " public class Base { public int Id { get; set; } }"
        " public class Fille : Base { public string Nom { get; set; } }"
    )
    fille = schemas["app-fille"]
    # allOf + $ref vers le parent (résolu, même source) ; pas d'aplatissement.
    assert fille["allOf"] == [{"$ref": "app-base.schema.yaml"}]
    assert set(fille["properties"]) == {"Nom"}


def test_reference_resolue_vs_externe() -> None:
    schemas = _parse(
        "namespace App;"
        " public class Ligne { public int N { get; set; } }"
        " public class Commande {"
        "   public Ligne L { get; set; }"
        "   public Autre A { get; set; }"
        " }"
    )
    props = schemas["app-commande"]["properties"]
    assert props["L"]["$ref"] == "app-ligne.schema.yaml"
    assert props["A"]["x-unresolved-type"] == "Autre"


def test_generiques() -> None:
    schemas = _parse("namespace App; public class Boite<T> { public T V { get; set; } }")
    boite = schemas["app-boite"]
    assert boite["x-generic-parameters"] == ["T"]
    assert boite["properties"]["V"]["x-generic-type"] == "T"


def test_classe_imbriquee() -> None:
    schemas = _parse(
        "namespace App; public class Outer { public class Inner { public int A { get; set; } } }"
    )
    assert "app-outer" in schemas
    assert "app-outer-inner" in schemas
    assert schemas["app-outer-inner"]["title"] == "Inner"


def test_attributs() -> None:
    schemas = _parse(
        "namespace App;"
        ' [Table("t")] public class C {'
        " [Required][MaxLength(20)] public string Nom { get; set; }"
        " }"
    )
    c = schemas["app-c"]
    assert any(a["nom"] == "Table" for a in c["x-annotations"])
    nom = c["properties"]["Nom"]
    assert nom["maxLength"] == 20
    assert "Nom" in c["required"]  # [Required]


def test_commentaire_xml_description() -> None:
    schemas = _parse(
        "namespace App;\n/// <summary>Doc de C.</summary>\n"
        "public class C { public int A {get;set;} }"
    )
    assert schemas["app-c"]["description"] == "Doc de C."


def test_visibilite_internal() -> None:
    schemas = _parse("namespace App; internal class C { public int A { get; set; } }")
    assert schemas["app-c"]["x-visibility"] == "internal"


def test_classes_partielles_fusionnees() -> None:
    f1 = "namespace App; public partial class Foo { public int A { get; set; } }"
    f2 = "namespace App; public partial class Foo { public int B { get; set; } }"
    objects = CSharpParser().parse({"f1.cs": f1.encode(), "f2.cs": f2.encode()})
    assert len(objects) == 1
    obj = objects[0]
    assert obj.key == "app-foo"
    assert sorted(obj.sources) == ["f1.cs", "f2.cs"]
    schema = load_schema(obj.schema)
    assert set(schema["properties"]) == {"A", "B"}


def test_fichier_sans_type_ne_produit_rien() -> None:
    objects = CSharpParser().parse({"a.cs": b"using System;\n// rien\n"})
    assert objects == []


def test_version_inclut_la_grammaire() -> None:
    # 1.6 : la sortie a changé (ticket d7ae0640), les fichiers collectés sont relus.
    # 1.7 : clés des namespaces imbriqués et des génériques homonymes (décision de Gael).
    # 1.8 : arité des références non résolues (`x-type-arity`, ticket 6cca030b).
    # 1.9 : contrat OpenAPI reconstruit (ticket a3be8bb0) — les points d'entrée changent.
    # 1.10 : attribut de route maison (ticket 59235e4e) — des actions changent d'adresse.
    assert CSharpParser().version.startswith("1.10-ts")


def test_namespace_d_origine() -> None:
    schemas = _parse(
        "namespace Shop.Api.Models {\n public class Outer { public class Inner {} } }\n"
        "namespace Shop.Core;\n"
    )
    assert schemas["shop-api-models-outer"]["x-namespace"] == "Shop.Api.Models"
    # Une classe imbriquée garde le namespace, pas la classe englobante.
    assert schemas["shop-api-models-outer-inner"]["x-namespace"] == "Shop.Api.Models"
    sans = _parse("public class Libre { public int A { get; set; } }")
    assert "x-namespace" not in sans["libre"]


def test_commentaire_xml_balises_internes_nettoyees() -> None:
    schemas = _parse(
        "namespace App;\n"
        "/// <summary>\n"
        '/// Voir <see cref="Order"/> et <c>Track</c>, <see cref="T:App.Other"/>.\n'
        '/// <para>Vaut <see langword="null"/> si &lt;vide&gt;.</para>\n'
        "/// </summary>\n"
        "/// <remarks>Ignoré.</remarks>\n"
        "public class C {\n"
        '  /// <summary>Poids en <b>grammes</b> (<paramref name="x"/>).</summary>\n'
        "  public int Weight { get; set; }\n"
        "}\n"
    )
    c = schemas["app-c"]
    assert c["description"] == "Voir Order et Track, App.Other. Vaut null si <vide>."
    assert c["properties"]["Weight"]["description"] == "Poids en grammes (x)."


def test_record_positionnel_doc_des_parametres() -> None:
    schemas = _parse(
        "namespace App;\n"
        "/// <summary>Adresse.</summary>\n"
        '/// <param name="Street">La <c>rue</c>.</param>\n'
        '/// <param name="City">La ville.</param>\n'
        "public record Address(string Street, string City, string Zip);\n"
    )
    props = schemas["app-address"]["properties"]
    assert props["Street"]["description"] == "La rue."
    assert props["City"]["description"] == "La ville."
    assert "description" not in props["Zip"]
    assert schemas["app-address"]["description"] == "Adresse."


def test_usings_du_fichier_et_du_namespace() -> None:
    schemas = _parse(
        "using System;\nusing static System.Math;\nusing Alias = Shop.Other;\n"
        "using Shop.Lending;\n"
        "namespace Shop.Api {\n  using Shop.Model;\n"
        "  public class C { public int A {get;set;} }\n}\n"
    )
    assert schemas["shop-api-c"]["x-usings"] == ["System", "Shop.Lending", "Shop.Model"]


# --- Membres des enums (ticket a972e813) --------------------------------------


def test_enum_valeurs_explicites_statut_de_pret() -> None:
    # Critère 1 : un exemple à valeurs explicites ; `enum` reste la liste des noms.
    schemas = _parse(
        "namespace Library; public enum LoanStatusEnum"
        " { Unknown = 0, Borrowed = 1, Returned = 2, Overdue = 3 }"
    )
    schema = schemas["library-loanstatusenum"]
    assert schema["enum"] == ["Unknown", "Borrowed", "Returned", "Overdue"]
    assert schema["x-enum-members"] == [
        {"name": "Unknown", "value": 0},
        {"name": "Borrowed", "value": 1},
        {"name": "Returned", "value": 2},
        {"name": "Overdue", "value": 3},
    ]


def test_enum_sans_valeurs_explicites_membres_sans_value() -> None:
    # Critère 2 : la valeur implicite n'est pas inventée.
    schema = _parse("namespace App; public enum S { A, B, C }")["app-s"]
    assert schema["x-enum-members"] == [{"name": "A"}, {"name": "B"}, {"name": "C"}]


def test_enum_membre_documente_et_flags_en_texte() -> None:
    # Critère 3 : `/// <summary>` ; `[Flags]` : une expression ou un hexadécimal
    # restent tels qu'écrits ; `[Description]` sert à défaut de commentaire.
    schemas = _parse(
        "namespace App; [Flags] public enum Droits {\n"
        "  /// <summary>Aucun droit.</summary>\n"
        "  Aucun = 0,\n"
        '  [Description("Lecture seule")] Lire = 1 << 0,\n'
        "  Ecrire = 0x02,\n"
        "  Tout = Lire | Ecrire,\n"
        "  Neg = -1\n"
        "}"
    )
    assert schemas["app-droits"]["x-enum-members"] == [
        {"name": "Aucun", "value": 0, "description": "Aucun droit."},
        {"name": "Lire", "value": "1 << 0", "description": "Lecture seule"},
        {"name": "Ecrire", "value": "0x02"},
        {"name": "Tout", "value": "Lire | Ecrire"},
        {"name": "Neg", "value": -1},
    ]


# --- Sept cas d'extraction fausse (ticket d7ae0640) ----------------------------


def _objects(code: str) -> dict[str, tuple[dict, dict]]:
    """Par clé : (schéma, extension), l'extension vide quand l'objet n'en a pas."""
    return {
        o.key: (load_schema(o.schema), load_schema(o.extend) if o.extend else {})
        for o in CSharpParser().parse({"a.cs": code.encode("utf-8")})
    }


def test_namespace_imbrique_x_namespace_complet() -> None:
    schemas = _parse("namespace A { namespace B { public class C { public int X {get;set;} } } }")
    # Décision de Gael (ticket d7ae0640) : la clé suit le namespace complet.
    assert list(schemas) == ["a-b-c"]
    assert schemas["a-b-c"]["x-namespace"] == "A.B"
    assert schemas["a-b-c"]["$id"] == "a-b-c.schema.yaml"


def test_namespace_imbrique_sur_trois_niveaux_x_namespace_complet() -> None:
    schemas = _parse("namespace A { namespace B.C { namespace D { class E {} } } }")
    assert list(schemas) == ["a-b-c-d-e"]
    assert [s["x-namespace"] for s in schemas.values()] == ["A.B.C.D"]


def test_namespace_imbrique_type_imbrique_et_reference_suivent_la_cle_complete() -> None:
    schemas = _parse(
        "namespace A { namespace B {"
        " public class Outer { public class Inner {} public Inner I {get;set;} } } }"
    )
    assert set(schemas) == {"a-b-outer", "a-b-outer-inner"}
    assert schemas["a-b-outer"]["properties"]["I"]["$ref"] == "a-b-outer-inner.schema.yaml"


def test_deux_namespaces_imbriques_homonymes_deux_objets() -> None:
    """`A.B.C` et `X.B.C` donnaient la même clé `b-c` : fondus en un objet."""
    schemas = _parse(
        "namespace A { namespace B { public class C { public int Ax {get;set;} } } }\n"
        "namespace X { namespace B { public class C { public int Xx {get;set;} } } }"
    )
    assert set(schemas["a-b-c"]["properties"]) == {"Ax"}
    assert set(schemas["x-b-c"]["properties"]) == {"Xx"}


def test_namespace_de_portee_fichier_inchange() -> None:
    schemas = _parse("namespace N; public class C { public int X {get;set;} }")
    assert list(schemas) == ["n-c"]
    assert schemas["n-c"]["x-namespace"] == "N"


def test_homonyme_generique_deux_objets_suffixe_d_arite_sur_le_generique_seul() -> None:
    # Décision de Gael (ticket d7ae0640) : `Result` → `n-result`, `Result<T>` → `n-result-1`.
    schemas = _parse(
        "namespace N; public class Result { public bool Ok {get;set;} }"
        " public class Result<T> { public T Value {get;set;} }"
    )
    assert set(schemas) == {"n-result", "n-result-1"}
    plain, generic = schemas["n-result"], schemas["n-result-1"]
    assert set(plain["properties"]) == {"Ok"} and "x-generic-parameters" not in plain
    assert generic["$id"] == "n-result-1.schema.yaml" and generic["title"] == "Result"
    assert generic["x-generic-parameters"] == ["T"]
    assert generic["properties"] == {"Value": {"x-generic-type": "T", "x-visibility": "public"}}


def test_homonyme_generique_ordre_des_declarations_sans_effet() -> None:
    schemas = _parse(
        "namespace N; public class Result<T> { public T Value {get;set;} }"
        " public class Result { public bool Ok {get;set;} }"
    )
    assert set(schemas["n-result"]["properties"]) == {"Ok"}
    assert set(schemas["n-result-1"]["properties"]) == {"Value"}


def test_generique_sans_homonyme_garde_sa_cle() -> None:
    schemas = _parse("namespace N; public class Box<T> { public T Item {get;set;} }")
    assert list(schemas) == ["n-box"]


def test_classe_partielle_generique_de_meme_arite_fusionnee() -> None:
    f1 = "namespace N; public partial class Foo<T> { public T A { get; set; } }"
    f2 = "namespace N; public partial class Foo<T> { public int B { get; set; } }"
    objects = CSharpParser().parse({"f1.cs": f1.encode(), "f2.cs": f2.encode()})
    assert [o.key for o in objects] == ["n-foo"]
    assert set(load_schema(objects[0].schema)["properties"]) == {"A", "B"}


def test_reference_a_un_homonyme_generique_vise_l_objet_de_son_arite() -> None:
    """Écueil du ticket : la résolution par nom court ne départageait pas les arités."""
    schemas = _parse(
        "namespace N; public class Result { } public class Result<T> { }"
        " public class Use : Result<int> {"
        " public Result<string> R {get;set;} public Result S {get;set;} }"
    )
    use = schemas["n-use"]
    assert use["properties"]["R"]["$ref"] == "n-result-1.schema.yaml"
    assert use["properties"]["S"]["$ref"] == "n-result.schema.yaml"
    assert use["allOf"] == [{"$ref": "n-result-1.schema.yaml"}]


def test_deux_generiques_d_arites_differentes_sans_non_generique_jamais_fondus() -> None:
    """Cas que la décision ne couvre pas : `Result<T>` et `Result<T, E>` sans `Result`.
    Aucune forme de clé n'est inventée ; ils ne sont plus fondus : le moteur de collecte
    met les deux fichiers en `key_collision` et n'écrit aucun des deux."""
    from ossie_studio.sources.collect_core import KEY_COLLISION, TechManifest, run_collection

    code = (
        b"namespace N; public class Result<T> { public T V {get;set;} }"
        b" public class Result<T, E> { public E Err {get;set;} }"
    )
    keys = [o.key for o in CSharpParser().parse({"a.cs": code})]
    assert keys == ["n-result", "n-result"]
    plan = run_collection({"a.cs": code}, (CSharpParser(),), TechManifest(), {})
    assert [(e.source, e.cause) for e in plan.errors] == [("a.cs", KEY_COLLISION)]
    assert plan.writes == {}


def test_constructeur_primaire_de_classe_ou_de_struct_parametres_pas_des_proprietes() -> None:
    schemas = _parse(
        "namespace N;"
        " public class OrderService(IOrderRepository repo, ILogger<OrderService> logger)"
        " { public int Count {get;set;} }"
        " public struct S(int a) { }"
    )
    assert list(schemas["n-orderservice"]["properties"]) == ["Count"]
    assert "properties" not in schemas["n-s"]


def test_record_et_record_struct_gardent_leurs_parametres_en_proprietes() -> None:
    schemas = _parse(
        "namespace N; public record Point(double X, double Y);"
        " public record struct P(int A); public record class RC(int B) { public int C {get;set;} }"
    )
    assert list(schemas["n-point"]["properties"]) == ["X", "Y"]
    assert list(schemas["n-p"]["properties"]) == ["A"]
    assert list(schemas["n-rc"]["properties"]) == ["B", "C"]


def test_interface_proprietes_sans_mot_cle_publiques() -> None:
    objects = _objects(
        "namespace N; public interface IFoo {"
        " string Name { get; } int Age { get; set; } void Run();"
        " private string Cache { get; } static string Partage { get; } public string Dit { get; }"
        " }"
    )
    schema, extend = objects["n-ifoo"]
    assert schema["properties"] == {
        "Name": {"type": "string", "x-nullability": "unknown", "x-visibility": "public"},
        "Age": {"type": "integer", "format": "int32", "x-visibility": "public"},
        "Dit": {"type": "string", "x-nullability": "unknown", "x-visibility": "public"},
    }
    assert schema["required"] == ["Age"]
    assert [m["name"] for m in extend["methods"]] == ["Run"]


def test_classe_propriete_sans_mot_cle_toujours_ignoree() -> None:
    # Sans mot-clé, un membre de classe est privé : seule l'interface change.
    schemas = _parse("namespace N; public class C { string Cache { get; set; } }")
    assert "properties" not in schemas["n-c"]


def test_compilation_conditionnelle_types_et_membres_lus() -> None:
    objects = _objects(
        "namespace N;\n"
        "#if NET8_0\n"
        "public class OnlyNet8 { public int X {get;set;} }\n"
        "#endif\n"
        "public class Always {\n"
        "#if DEBUG\n"
        " public int Dbg {get;set;}\n"
        " public void Trace() {}\n"
        "#endif\n"
        " public int Y {get;set;} }\n"
    )
    assert sorted(objects) == ["n-always", "n-onlynet8"]
    assert list(objects["n-onlynet8"][0]["properties"]) == ["X"]
    assert list(objects["n-always"][0]["properties"]) == ["Dbg", "Y"]
    assert [m["name"] for m in objects["n-always"][1]["methods"]] == ["Trace"]


def test_compilation_conditionnelle_toutes_les_branches_lues_sans_evaluer() -> None:
    objects = _objects(
        "namespace N;\n"
        "#if A\n"
        "public class PourA { }\n"
        "#elif B\n"
        "public class PourB { }\n"
        "#else\n"
        "public class Sinon { }\n"
        "#endif\n"
        "public class C {\n"
        "#if A\n"
        " public int Vrai {get;set;}\n"
        "#else\n"
        " public int Faux {get;set;}\n"
        " public class Dedans { }\n"
        "#endif\n"
        "}\n"
        "public enum E {\n"
        " Un,\n"
        "#if A\n"
        " Deux,\n"
        "#endif\n"
        "}\n"
    )
    assert sorted(objects) == ["n-c", "n-c-dedans", "n-e", "n-poura", "n-pourb", "n-sinon"]
    assert list(objects["n-c"][0]["properties"]) == ["Faux", "Vrai"]
    assert objects["n-e"][0]["enum"] == ["Un", "Deux"]


def test_type_ecrit_avec_son_namespace_lu_comme_son_dernier_segment() -> None:
    objects = _objects(
        "namespace N; public class Q : Some.Ns.Base<int> {"
        " public System.Collections.Generic.List<Foo> Items {get;set;}"
        " public System.Nullable<int> Nb {get;set;}"
        " public global::System.Collections.Generic.Dictionary<string, int> M {get;set;}"
        " public global::System.Guid Id {get;set;}"
        " public global::Foo Direct {get;set;}"
        " public System.Threading.Tasks.Task<Foo> Get() => null;"
        " }"
    )
    schema, extend = objects["n-q"]
    props = {
        name: {k: v for k, v in prop.items() if k not in ("x-visibility", "x-nullability")}
        for name, prop in schema["properties"].items()
    }
    assert props == {
        "Items": {"type": "array", "items": {"x-unresolved-type": "Foo"}},
        "Nb": {"type": "integer", "format": "int32"},
        "M": {"type": "object", "additionalProperties": {"type": "integer", "format": "int32"}},
        "Id": {"type": "string", "format": "uuid"},
        "Direct": {"x-unresolved-type": "Foo"},
    }
    assert schema["required"] == ["Id"]
    # Même lecture pour un type de base et pour le résultat d'une méthode.
    # Avec son arité (ticket 6cca030b) : le socle vise `Base<T>`, pas un `Base` homonyme.
    assert schema["allOf"] == [{"x-unresolved-type": "Base", "x-type-arity": 1}]
    assert extend["methods"][0]["returns"] == {
        "type": "System.Threading.Tasks.Task<Foo>",
        "schema": {"x-unresolved-type": "Foo"},
    }


def test_modificateur_required_propriete_obligatoire() -> None:
    schemas = _parse(
        "namespace N; public class T {"
        " public required string R {get;set;} public required string F;"
        " public string Libre {get;set;} }"
    )
    t = schemas["n-t"]
    assert t["properties"]["R"] == {"type": "string", "x-visibility": "public"}
    assert t["properties"]["F"] == {"type": "string", "x-visibility": "public"}
    assert t["required"] == ["F", "R"]
    assert t["properties"]["Libre"]["x-nullability"] == "unknown"


# --- Homonymes génériques répartis sur deux fichiers (décision de Gael, ticket d7ae0640) ---
# `run_collection` lit les fichiers par groupe : la clé du générique dépend de l'homonyme
# présent dans le groupe lu.
_RESULT = b"namespace N; public class Result { public bool Ok {get;set;} }"
_RESULT_T = b"namespace N; public class Result<T> { public T Value {get;set;} }"


def _collect(files: dict[str, bytes], previous=None, disk=None):  # type: ignore[no-untyped-def]
    from ossie_studio.sources.collect_core import TechManifest, run_collection

    plan = run_collection(files, (CSharpParser(),), previous or TechManifest(), disk or {})
    disk = dict(disk or {})
    disk.update(plan.writes)
    for dest in plan.deletes:
        disk.pop(dest, None)
    return plan, disk


def _props(disk: dict[str, str], dest: str) -> set[str]:
    return set(load_schema(disk[dest])["properties"])


def test_homonymes_generiques_dans_deux_fichiers_deux_objets_des_la_premiere_collecte() -> None:
    plan, disk = _collect({"a.cs": _RESULT, "b.cs": _RESULT_T})
    assert plan.errors == []
    assert _props(disk, "n-result.schema.yaml") == {"Ok"}
    assert _props(disk, "n-result-1.schema.yaml") == {"Value"}


def test_homonyme_generique_seul_fichier_modifie_garde_sa_cle_suffixee() -> None:
    first, disk = _collect({"a.cs": _RESULT, "b.cs": _RESULT_T})
    changed = _RESULT_T.replace(b"Value", b"Other")
    plan, disk = _collect({"a.cs": _RESULT, "b.cs": changed}, first.manifest, disk)
    assert plan.errors == [] and plan.deletes == []
    assert _props(disk, "n-result-1.schema.yaml") == {"Other"}
    assert _props(disk, "n-result.schema.yaml") == {"Ok"}


def test_homonyme_non_generique_ajoute_apres_coup_le_generique_prend_le_suffixe() -> None:
    """À annoncer : `Result<T>` seul a la clé `n-result` ; quand `Result` arrive, il la
    lui laisse et passe à `n-result-1` (ses assets deviennent orphelins)."""
    first, disk = _collect({"b.cs": _RESULT_T})
    assert _props(disk, "n-result.schema.yaml") == {"Value"}
    plan, disk = _collect({"a.cs": _RESULT, "b.cs": _RESULT_T}, first.manifest, disk)
    assert plan.errors == []
    assert _props(disk, "n-result.schema.yaml") == {"Ok"}
    assert _props(disk, "n-result-1.schema.yaml") == {"Value"}


def test_fichier_collecte_en_1_6_relu_ancienne_cle_retiree_nouvelle_ecrite() -> None:
    """Ce qui sera annoncé : le fichier inchangé est relu à la première collecte après la
    mise à jour ; `b-c` part, `a-b-c` arrive."""
    from dataclasses import replace

    code = b"namespace A { namespace B { public class C { public int X {get;set;} } } }"
    first, disk = _collect({"a.cs": code})
    entry = replace(first.manifest.entries["a.cs"], destinations=["b-c.schema.yaml"])
    old = replace(first.manifest, parsers={"csharp": "1.6-ts0"}, entries={"a.cs": entry})
    plan, disk = _collect({"a.cs": code}, old, {"b-c.schema.yaml": disk["a-b-c.schema.yaml"]})
    assert plan.deletes == ["b-c.schema.yaml"]
    assert set(disk) == {"a-b-c.schema.yaml"}


def test_reference_entre_fichiers_a_un_homonyme_generique_resolue_par_arite() -> None:
    """Ticket 6cca030b : la référence d'un autre fichier porte son arité
    (`x-type-arity`) ; le socle vise l'objet de cette arité. `Result<int>` vise
    `n-result-1`, `Result` seul `n-result`, une base `Result<int>` aussi ; une arité
    qu'aucun homonyme n'a (`Result<int, string>`) reste non résolue (jamais liée au
    mauvais objet)."""
    from ossie_studio.parsers.base import OutputAction
    from ossie_studio.sources.schema_resolve import resolve_source_schemas

    use = (
        b"namespace N; public class Use { public Result<int> R {get;set;}"
        b" public Result P {get;set;} public Result<int, string> E {get;set;} }"
    )
    derived = b"namespace N; public class Derived : Result<int> { }"
    plan, _disk = _collect({"a.cs": _RESULT, "b.cs": _RESULT_T, "c.cs": use, "d.cs": derived})
    writes = [OutputAction(path=p, content=c) for p, c in plan.writes.items()]
    resolved, _count = resolve_source_schemas({}, writes, [])
    final = {a.path: load_schema(a.content) for a in resolved}
    props = final["n-use.schema.yaml"]["properties"]
    target = {name: (p.get("$ref"), p.get("x-type-arity")) for name, p in props.items()}
    assert target["R"] == ("n-result-1.schema.yaml", None)
    assert target["P"] == ("n-result.schema.yaml", None)
    assert target["E"] == (None, 2)
    assert props["E"]["x-unresolved-type"] == "Result"
    assert final["n-derived.schema.yaml"]["allOf"] == [{"$ref": "n-result-1.schema.yaml"}]


def test_reference_d_un_autre_langage_sans_arite_inchangee() -> None:
    """Une référence sans arité venue d'un schéma qui n'est pas du C# garde la règle
    d'avant : deux `Result` dans le même namespace, on ne devine pas."""
    from ossie_studio.sources.schema_resolve import SchemaIndex

    schemas = {
        "n-result.schema.yaml": "title: Result\nx-namespace: N\nx-language: csharp\n",
        "n-result-1.schema.yaml": (
            "title: Result\nx-namespace: N\nx-language: csharp\nx-generic-parameters: [T]\n"
        ),
    }
    index = SchemaIndex(schemas)
    assert index.resolve_in("Result", index.contexts["n-result.schema.yaml"]) is None
    from ossie_studio.sources.schema_resolve import RefContext

    assert index.resolve_in("Result", RefContext(namespace="N")) is None
    assert index.resolve_in("Result", RefContext(namespace="N"), arity=1) == (
        "n-result-1.schema.yaml"
    )


def test_homonyme_non_generique_supprime_le_generique_reprend_sa_cle_aussitot() -> None:
    """Ticket 6cca030b : quand `Result` disparaît, le fichier de `Result<T>`, inchangé,
    est relu à la même collecte ; il reprend la clé `n-result` sans attendre sa
    prochaine modification, et `n-result-1` est supprimé."""
    first, disk = _collect({"a.cs": _RESULT, "b.cs": _RESULT_T})
    plan, disk = _collect({"b.cs": _RESULT_T}, first.manifest, disk)
    assert plan.errors == []
    assert plan.deletes == ["n-result-1.schema.yaml"]
    assert _props(disk, "n-result.schema.yaml") == {"Value"}
    assert "n-result-1.schema.yaml" not in disk
    assert plan.manifest.entries["b.cs"].destinations == ["n-result.schema.yaml"]


def test_homonyme_retire_de_son_fichier_le_generique_reprend_sa_cle_aussitot() -> None:
    first, disk = _collect({"a.cs": _RESULT, "b.cs": _RESULT_T})
    other = b"namespace N; public class Other { public bool Ok {get;set;} }"
    plan, disk = _collect({"a.cs": other, "b.cs": _RESULT_T}, first.manifest, disk)
    assert plan.errors == []
    assert _props(disk, "n-result.schema.yaml") == {"Value"}
    assert _props(disk, "n-other.schema.yaml") == {"Ok"}
    assert "n-result-1.schema.yaml" not in disk


def test_fichier_de_l_homonyme_modifie_les_deux_cles_restent() -> None:
    """Le fichier de `Result` change sans le retirer : le générique, relu avec lui,
    garde `n-result-1` ; aucun des deux objets n'écrase l'autre."""
    first, disk = _collect({"a.cs": _RESULT, "b.cs": _RESULT_T})
    changed = _RESULT.replace(b"Ok", b"Done")
    plan, disk = _collect({"a.cs": changed, "b.cs": _RESULT_T}, first.manifest, disk)
    assert plan.errors == []
    assert _props(disk, "n-result.schema.yaml") == {"Done"}
    assert _props(disk, "n-result-1.schema.yaml") == {"Value"}
    assert plan.deletes == []
