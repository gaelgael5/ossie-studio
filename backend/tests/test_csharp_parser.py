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
    assert CSharpParser().version.startswith("1.6-ts")


def test_namespace_d_origine() -> None:
    schemas = _parse(
        "namespace Colis.Api.Models {\n public class Outer { public class Inner {} } }\n"
        "namespace Colis.Core;\n"
    )
    assert schemas["colis-api-models-outer"]["x-namespace"] == "Colis.Api.Models"
    # Une classe imbriquée garde le namespace, pas la classe englobante.
    assert schemas["colis-api-models-outer-inner"]["x-namespace"] == "Colis.Api.Models"
    sans = _parse("public class Libre { public int A { get; set; } }")
    assert "x-namespace" not in sans["libre"]


def test_commentaire_xml_balises_internes_nettoyees() -> None:
    schemas = _parse(
        "namespace App;\n"
        "/// <summary>\n"
        '/// Voir <see cref="Parcel"/> et <c>Track</c>, <see cref="T:App.Other"/>.\n'
        '/// <para>Vaut <see langword="null"/> si &lt;vide&gt;.</para>\n'
        "/// </summary>\n"
        "/// <remarks>Ignoré.</remarks>\n"
        "public class C {\n"
        '  /// <summary>Poids en <b>grammes</b> (<paramref name="x"/>).</summary>\n'
        "  public int Weight { get; set; }\n"
        "}\n"
    )
    c = schemas["app-c"]
    assert c["description"] == "Voir Parcel et Track, App.Other. Vaut null si <vide>."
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
        "using System;\nusing static System.Math;\nusing Alias = Colis.Other;\n"
        "using Colis.Shipment;\n"
        "namespace Colis.Api {\n  using Colis.Model;\n"
        "  public class C { public int A {get;set;} }\n}\n"
    )
    assert schemas["colis-api-c"]["x-usings"] == ["System", "Colis.Shipment", "Colis.Model"]


# --- Membres des enums (ticket a972e813) --------------------------------------


def test_enum_valeurs_explicites_seuil_type() -> None:
    # Critère 1 : l'exemple réel de colis-21 ; `enum` reste la liste des noms.
    schemas = _parse(
        "namespace Colis; public enum SeuilTypeEnum"
        " { Unknown = 0, Temp = 1, Backup = 2, Contract = 3 }"
    )
    schema = schemas["colis-seuiltypeenum"]
    assert schema["enum"] == ["Unknown", "Temp", "Backup", "Contract"]
    assert schema["x-enum-members"] == [
        {"name": "Unknown", "value": 0},
        {"name": "Temp", "value": 1},
        {"name": "Backup", "value": 2},
        {"name": "Contract", "value": 3},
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
    # La clé reste celle d'avant (`b-c`) : la passer à `a-b-c` change l'identité
    # d'un objet déjà collecté, décision laissée à Gael par le ticket.
    assert list(schemas) == ["b-c"]
    assert schemas["b-c"]["x-namespace"] == "A.B"


def test_namespace_imbrique_sur_trois_niveaux_x_namespace_complet() -> None:
    schemas = _parse("namespace A { namespace B.C { namespace D { class E {} } } }")
    assert [s["x-namespace"] for s in schemas.values()] == ["A.B.C.D"]


def test_namespace_de_portee_fichier_inchange() -> None:
    schemas = _parse("namespace N; public class C { public int X {get;set;} }")
    assert list(schemas) == ["n-c"]
    assert schemas["n-c"]["x-namespace"] == "N"


def test_homonyme_generique_parametre_de_type_reconnu_dans_l_objet_commun() -> None:
    # `Result` et `Result<T>` restent un seul objet tant que la forme de la clé du
    # générique n'est pas décidée (question à Gael du ticket) ; au moins, `T` n'y
    # sort plus comme un type à résoudre.
    schemas = _parse(
        "namespace N; public class Result { public bool Ok {get;set;} }"
        " public class Result<T> { public T Value {get;set;} }"
    )
    result = schemas["n-result"]
    assert result["x-generic-parameters"] == ["T"]
    assert result["properties"]["Value"] == {"x-generic-type": "T", "x-visibility": "public"}
    assert result["properties"]["Ok"]["type"] == "boolean"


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
    assert schema["allOf"] == [{"x-unresolved-type": "Base"}]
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
