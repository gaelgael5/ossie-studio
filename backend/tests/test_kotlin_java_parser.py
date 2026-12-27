from __future__ import annotations

from structlog.testing import capture_logs

from ossie_studio.parsers.base import STATUT_TRAITE
from ossie_studio.parsers.conventions import load_schema, validate_schema
from ossie_studio.parsers.kotlin_java import KotlinJavaParser
from ossie_studio.parsers.treesitter import parse as ts_parse
from ossie_studio.sources.collect_core import TechManifest, run_collection


def _parse(files: dict[str, str]) -> dict[str, dict]:
    objects = KotlinJavaParser().parse({p: c.encode("utf-8") for p, c in files.items()})
    out: dict[str, dict] = {}
    for obj in objects:
        schema = load_schema(obj.schema)
        validate_schema(schema)  # critère 5 : tout passe le validateur des conventions
        out[obj.key] = schema
    return out


def _java(code: str, path: str = "a.java") -> dict[str, dict]:
    return _parse({path: code})


def _kotlin(code: str, path: str = "a.kt") -> dict[str, dict]:
    return _parse({path: code})


# --- Java --------------------------------------------------------------------


def test_java_champs_types_et_obligatoires() -> None:
    schemas = _java(
        "public class C {\n"
        "  private int total;\n"
        "  private Long count;\n"
        "  private String nom;\n"
        "  @NotNull private String tag;\n"
        "  private static int CACHE;\n"
        "  private transient String tmp;\n"
        "}\n"
    )
    c = schemas["c"]
    assert c["x-language"] == "java"
    assert c["properties"]["total"] == {
        "type": "integer", "format": "int32", "x-visibility": "private",
    }
    # static / transient ignorés.
    assert "CACHE" not in c["properties"] and "tmp" not in c["properties"]
    # primitif → obligatoire ; objet → facultatif ; @NotNull → obligatoire.
    assert set(c["required"]) == {"total", "tag"}
    assert "count" not in c.get("required", [])
    assert "nom" not in c.get("required", [])


def test_java_column_nullable_false_et_id() -> None:
    schemas = _java(
        "public class C {\n"
        "  @Id private Long id;\n"
        "  @Column(nullable = false) private String ref;\n"
        "  @Column private String autre;\n"
        "}\n"
    )
    c = schemas["c"]
    assert set(c["required"]) == {"id", "ref"}
    assert "autre" not in c.get("required", [])


def test_java_size_et_annotations() -> None:
    schemas = _java(
        'public class C { @Size(max = 20, min = 2) @Pattern(regexp = "^[A-Z]+$")'
        " private String code; }\n"
    )
    code = schemas["c"]["properties"]["code"]
    assert code["maxLength"] == 20 and code["minLength"] == 2
    assert code["pattern"] == "^[A-Z]+$"
    assert any(a["nom"] == "Size" for a in code["x-annotations"])


def test_java_record() -> None:
    schemas = _java("public record Point(double x, double y) {}\n")
    point = schemas["point"]
    assert point["x-kind"] == "record"
    assert set(point["properties"]) == {"x", "y"}
    assert set(point["required"]) == {"x", "y"}
    assert point["properties"]["x"]["x-visibility"] == "public"


def test_java_enum() -> None:
    schemas = _java("public enum Color { RED, GREEN, BLUE }\n")
    assert schemas["color"]["enum"] == ["RED", "GREEN", "BLUE"]
    assert schemas["color"]["x-kind"] == "enum"


def test_java_collections() -> None:
    schemas = _java(
        "import java.util.*;\n"
        "public class C {\n"
        "  private List<Integer> l;\n"
        "  private java.util.Map<String, Integer> m;\n"
        "  private int[] arr;\n"
        "}\n"
    )
    props = schemas["c"]["properties"]
    assert props["l"]["type"] == "array" and props["l"]["items"]["format"] == "int32"
    assert props["m"]["type"] == "object"
    assert props["m"]["additionalProperties"]["format"] == "int32"
    assert props["arr"]["type"] == "array"


def test_java_heritage_allof() -> None:
    schemas = _parse(
        {
            "Base.java": "public class Base { private int id; }",
            "Child.java": "public class Child extends Base implements Named { private int a; }",
            "Named.java": "public interface Named { String getName(); }",
        }
    )
    child = schemas["child"]
    assert {"$ref": "base.schema.yaml"} in child["allOf"]
    assert {"$ref": "named.schema.yaml"} in child["allOf"]


def test_java_entite_jpa_manytoone_ref() -> None:
    # Critère 2 : @Table + @ManyToOne → annotations présentes, propriété en $ref.
    schemas = _parse(
        {
            "a/Order.java": (
                "package com.ex;\n"
                '@Table(name = "orders")\n'
                "public class Order {\n"
                "  @ManyToOne private Customer customer;\n"
                "}\n"
            ),
            "a/Customer.java": "package com.ex;\npublic class Customer { private Long id; }",
        }
    )
    order = schemas["com-ex-order"]
    assert any(a["nom"] == "Table" for a in order["x-annotations"])
    customer = order["properties"]["customer"]
    assert customer["$ref"] == "com-ex-customer.schema.yaml"
    assert any(a["nom"] == "ManyToOne" for a in customer["x-annotations"])


def test_java_reference_externe() -> None:
    schemas = _java("public class C { private Autre a; }\n")
    assert schemas["c"]["properties"]["a"]["x-unresolved-type"] == "Autre"


def test_java_visibilite_package_private() -> None:
    schemas = _java("class C { int a; }\n")
    assert schemas["c"]["x-visibility"] == "internal"
    assert schemas["c"]["properties"]["a"]["x-visibility"] == "internal"


def test_java_javadoc_description() -> None:
    schemas = _java("/** Doc de C. */\npublic class C { private int a; }\n")
    assert schemas["c"]["description"] == "Doc de C."


def test_java_generiques() -> None:
    schemas = _java("public class Box<T> { private T v; }\n")
    box = schemas["box"]
    assert box["x-generic-parameters"] == ["T"]
    assert box["properties"]["v"]["x-generic-type"] == "T"


# --- Kotlin ------------------------------------------------------------------


def test_kotlin_data_class_nullabilite() -> None:
    schemas = _kotlin(
        "data class P(\n"
        "  val id: Long,\n"
        "  val nom: String,\n"
        "  val note: String?,\n"
        '  val code: String = "x"\n'
        ")\n"
    )
    p = schemas["p"]
    assert p["x-kind"] == "data"
    assert p["x-language"] == "kotlin"
    # T → obligatoire (même avec valeur par défaut) ; T? → facultatif.
    assert set(p["required"]) == {"id", "nom", "code"}
    assert "note" not in p.get("required", [])


def test_kotlin_proprietes_de_corps() -> None:
    schemas = _kotlin(
        "class C {\n"
        "  val x: Int = 0\n"
        "  var y: String? = null\n"
        "  private val z: Int = 2\n"
        "}\n"
    )
    c = schemas["c"]
    assert set(c["properties"]) == {"x", "y", "z"}
    assert c["properties"]["z"]["x-visibility"] == "private"
    assert set(c["required"]) == {"x", "z"}


def test_kotlin_enum() -> None:
    schemas = _kotlin("enum class Etat { ACTIF, INACTIF }\n")
    assert schemas["etat"]["enum"] == ["ACTIF", "INACTIF"]
    assert schemas["etat"]["x-kind"] == "enum"


def test_kotlin_collections_et_ref() -> None:
    schemas = _kotlin(
        "data class C(\n"
        "  val lignes: List<Ligne>,\n"
        "  val index: Map<String, Int>\n"
        ")\n"
    )
    props = schemas["c"]["properties"]
    assert props["lignes"]["type"] == "array"
    assert props["lignes"]["items"]["x-unresolved-type"] == "Ligne"
    assert props["index"]["additionalProperties"]["format"] == "int32"


def test_kotlin_heritage_allof() -> None:
    schemas = _parse(
        {
            "Base.kt": "open class Base(val id: Int)",
            "Child.kt": "data class Child(val nom: String) : Base(0), Named",
        }
    )
    child = schemas["child"]
    assert {"$ref": "base.schema.yaml"} in child["allOf"]
    assert {"x-unresolved-type": "Named"} in child["allOf"]


def test_kotlin_kdoc_description() -> None:
    schemas = _kotlin("/** Doc de C. */\ndata class C(val a: Int)\n")
    assert schemas["c"]["description"] == "Doc de C."


def test_kotlin_annotation_jpa() -> None:
    schemas = _kotlin(
        'data class O(@Id val id: Long, @ManyToOne val client: Client)\n'
    )
    o = schemas["o"]
    assert any(a["nom"] == "Id" for a in o["properties"]["id"]["x-annotations"])
    assert o["properties"]["client"]["x-unresolved-type"] == "Client"


def test_kotlin_object_et_sealed() -> None:
    assert _kotlin("object S { val a: Int = 1 }\n")["s"]["x-kind"] == "object"
    assert _kotlin("sealed class Shape\n")["shape"]["x-kind"] == "sealed"


# --- Commun ------------------------------------------------------------------


def test_package_dans_la_cle() -> None:
    schemas = _java("package com.ex.model;\npublic class User { private int a; }\n")
    assert "com-ex-model-user" in schemas


def test_fichier_invalide_tolere() -> None:
    objects = KotlinJavaParser().parse(
        {"a.java": b"public class Good { private int a; }\npublic class Bad { private ; }\n"}
    )
    assert "good" in {o.key for o in objects}


def test_version_inclut_les_grammaires() -> None:
    version = KotlinJavaParser().version
    # 1.4 : la sortie a changé (ticket dfcc5745), les fichiers collectés sont relus.
    assert version.startswith("1.5-java") and "-kt" in version


def test_paquet_comme_espace_de_noms() -> None:
    java = _java("package com.acme.orders;\npublic class Order { public int id; }")
    assert java["com-acme-orders-order"]["x-namespace"] == "com.acme.orders"
    kt = _parse({"a.kt": "package com.acme.kt\ndata class Line(val id: Int)"})
    assert next(iter(kt.values()))["x-namespace"] == "com.acme.kt"


# --- Membres des enums (ticket a972e813) --------------------------------------


def test_java_enum_membres_valeur_du_constructeur_et_javadoc() -> None:
    schemas = _java(
        "public enum Statut {\n"
        "  /** Brouillon non envoyé */ BROUILLON(0),\n"
        "  ENVOYE(\"E\"),\n"
        "  MIXTE(\"m\", 2),\n"
        "  CALCULE(calcul()),\n"
        "  NU;\n"
        "  Statut(Object... a) {}\n"
        "}\n"
    )
    statut = schemas["statut"]
    assert statut["enum"] == ["BROUILLON", "ENVOYE", "MIXTE", "CALCULE", "NU"]
    assert statut["x-enum-members"] == [
        {"name": "BROUILLON", "value": 0, "description": "Brouillon non envoyé"},
        {"name": "ENVOYE", "value": "E"},
        # Plusieurs arguments : leur texte, sans les évaluer.
        {"name": "MIXTE", "value": '"m", 2'},
        # Un appel n'est pas une valeur « simple » : pas de valeur.
        {"name": "CALCULE"},
        {"name": "NU"},
    ]


def test_java_enum_sans_argument_membres_sans_value() -> None:
    schemas = _java("public enum Color { RED, GREEN }\n")
    assert schemas["color"]["x-enum-members"] == [{"name": "RED"}, {"name": "GREEN"}]


def test_kotlin_enum_membres_valeur_et_kdoc() -> None:
    schemas = _kotlin(
        "enum class Niveau(val code: Int) {\n  /** Le plus bas */ BAS(1),\n  HAUT(-2)\n}\n"
        "enum class Sens { NORD, SUD }\n"
    )
    assert schemas["niveau"]["enum"] == ["BAS", "HAUT"]
    assert schemas["niveau"]["x-enum-members"] == [
        {"name": "BAS", "value": 1, "description": "Le plus bas"},
        {"name": "HAUT", "value": -2},
    ]
    assert schemas["sens"]["x-enum-members"] == [{"name": "NORD"}, {"name": "SUD"}]


# --- Classe annotée lue comme une expression par la grammaire (ticket dfcc5745) --

_BEFORE = "package p\n\nclass Before(val a: Int)\n\n"
_AFTER = "\nclass After(val b: Int)\n"
_CTL = 'class Ctl {\n    @GetMapping("/x")\n    fun get(): String = ""\n}\n'
# Variante A du ticket : la classe aux deux annotations disparaissait.
_VARIANT_A = (
    _BEFORE
    + '@RestController\n@RequestMapping("/api")\nclass Ctl {\n    fun get(): String = ""\n}\n'
    + _AFTER
)


def _kotlin_objects(code: str) -> tuple[dict[str, tuple[dict, dict]], list[tuple[str, str]]]:
    """(par clé : schéma et extension ; notes en (cause, détail)) d'un fichier `a/K.kt`."""
    objects, notes = KotlinJavaParser().parse_with_notes({"a/K.kt": code.encode("utf-8")})
    found = {
        o.key: (load_schema(o.schema), load_schema(o.extend) if o.extend else {}) for o in objects
    }
    return found, [(n.cause, n.detail) for n in notes]


def test_grammaire_kotlin_lit_toujours_la_variante_a_comme_une_expression() -> None:
    # Sentinelle : la grammaire épinglée rend la classe annotée comme une
    # expression, sans erreur. Si ce test échoue, la grammaire a été corrigée :
    # la relecture de `_kotlin_reread` n'a plus d'objet pour ce cas et peut partir.
    root = ts_parse("kotlin", _VARIANT_A.encode()).root_node
    assert root.has_error is False
    assert [c.type for c in root.named_children] == [
        "package_header",
        "class_declaration",
        "annotated_expression",
        "class_declaration",
    ]


def test_kotlin_classe_a_deux_annotations_apres_classe_sans_corps_objet_ecrit() -> None:
    objects, notes = _kotlin_objects(_VARIANT_A)
    assert sorted(objects) == ["p-after", "p-before", "p-ctl"]
    schema, extend = objects["p-ctl"]
    assert [a["nom"] for a in schema["x-annotations"]] == ["RestController", "RequestMapping"]
    assert [m["name"] for m in extend["methods"]] == ["get"]
    assert notes == []


def test_kotlin_controleur_relu_point_d_entree_et_ligne_du_fichier() -> None:
    objects, notes = _kotlin_objects(
        _BEFORE + '@RestController\n@RequestMapping("/api")\n' + _CTL + _AFTER
    )
    assert sorted(objects) == ["p-after", "p-before", "p-ctl"]
    (method,) = objects["p-ctl"][1]["methods"]
    assert method["entryPoint"] == {
        "kind": "http",
        "verb": "GET",
        "route": "/api/x",
        "tags": ["Ctl"],
    }
    # La relecture ne décale rien : la ligne est celle du fichier entier.
    assert method["source"] == {"file": "a/K.kt", "line": 9}
    assert notes == []


def test_kotlin_classe_annotee_relue_trois_annotations_arguments_nommes_sans_ligne_vide() -> None:
    trois = _BEFORE + '@RestController\n@RequestMapping("/api")\n@Validated\n' + _CTL + _AFTER
    nommes = (
        _BEFORE + '@Entity\n@Table(name = "t")\nclass Thing {\n    var id: Long = 0\n}\n' + _AFTER
    )
    collee = (
        "package p\n\nclass Before(val a: Int)\n"
        + '@RestController\n@RequestMapping("/api")\n'
        + _CTL
        + _AFTER
    )
    assert sorted(_kotlin_objects(trois)[0]) == ["p-after", "p-before", "p-ctl"]
    assert [a["nom"] for a in _kotlin_objects(trois)[0]["p-ctl"][0]["x-annotations"]] == [
        "RestController",
        "RequestMapping",
        "Validated",
    ]
    thing = _kotlin_objects(nommes)[0]["p-thing"][0]
    assert thing["x-annotations"][1] == {"nom": "Table", "arguments": ["name=t"]}
    assert list(thing["properties"]) == ["id"]
    assert sorted(_kotlin_objects(collee)[0]) == ["p-after", "p-before", "p-ctl"]


def test_kotlin_annotations_detachees_de_la_classe_qui_suit_rattachees() -> None:
    # Autre forme du même défaut : les annotations seules sont lues comme une
    # expression, et la classe qui suit sortait sans elles (contrôleur sans route).
    objects, notes = _kotlin_objects(
        _BEFORE
        + '/** Le contrôleur. */\n@RestController\n@RequestMapping("/api")\n'
        + _CTL.replace("class Ctl {", "class Ctl : Base() {")
        + _AFTER
    )
    assert sorted(objects) == ["p-after", "p-before", "p-ctl"]
    schema, extend = objects["p-ctl"]
    assert [a["nom"] for a in schema["x-annotations"]] == ["RestController", "RequestMapping"]
    assert schema["description"] == "Le contrôleur."
    assert schema["allOf"] == [{"x-unresolved-type": "Base"}]
    assert extend["methods"][0]["entryPoint"]["route"] == "/api/x"
    assert notes == []


def test_kotlin_variantes_deja_bien_lues_resultat_inchange() -> None:
    # Variantes B à H du ticket : aucune ne passe par la relecture.
    thing = "class Thing {\n    var id: Long = 0\n}\n"
    table = '@Entity\n@Table(name = "t")\n'
    variantes = {
        "B": (_BEFORE + "@RestController\n" + _CTL, ["p-before", "p-ctl"]),
        "C": (
            "package p\n\ndata class Before(val a: Int)\n\n"
            '@RestController\n@RequestMapping("/api")\n' + _CTL,
            ["p-before", "p-ctl"],
        ),
        "D": (
            _BEFORE
            + '@RestController\n@RequestMapping("/api")\n'
            + _CTL.replace("class Ctl {", "class Ctl(val s: Svc) {"),
            ["p-before", "p-ctl"],
        ),
        "E": ("package p\n\nenum class Kind { A, B }\n\n" + table + thing, ["p-kind", "p-thing"]),
        "F": ("package p\n\ninterface Marker\n\n" + table + thing, ["p-marker", "p-thing"]),
        "G": ("package p\n\nimport a.b.C\n\n" + table + thing, ["p-thing"]),
        "H": (
            "package p\n\nclass Before {\n    val a = 1\n}\n\n" + table + thing,
            ["p-before", "p-thing"],
        ),
    }
    for name, (code, keys) in variantes.items():
        objects, notes = _kotlin_objects(code)
        assert sorted(objects) == keys, name
        assert notes == [], name


def test_kotlin_declaration_que_la_relecture_ne_rend_pas_signalee_avec_sa_ligne() -> None:
    # Un corps d'objet sur une ligne, que la grammaire ne sait pas lire, sous deux
    # annotations : la classe reste absente, mais le fichier le dit.
    code = (
        _BEFORE
        + '@RestController\n@RequestMapping("/api")\n'
        + "class Ctl {\n    companion object { const val X = 1 }\n}\n"
        + _AFTER
    )
    objects, notes = _kotlin_objects(code)
    assert sorted(objects) == ["p-after", "p-before"]
    assert notes == [("declaration_unread", "line 5")]
    # `parse` rend les mêmes objets, sans les notes.
    assert [o.key for o in KotlinJavaParser().parse({"a/K.kt": code.encode()})] == [
        "p-after",
        "p-before",
    ]
    # Dans une collecte : le fichier est traité, et l'avertissement est au compte rendu.
    plan = run_collection({"a/K.kt": code.encode()}, (KotlinJavaParser(),), TechManifest(), {})
    assert plan.statuses == {"a/K.kt": STATUT_TRAITE}
    assert [(n.source, n.cause, n.detail) for n in plan.notes] == [
        ("a/K.kt", "declaration_unread", "line 5")
    ]


def test_kotlin_annotations_d_une_fonction_lues_comme_expression_sans_note() -> None:
    # Aucune classe n'est en jeu : rien à signaler, rien à relire.
    objects, notes = _kotlin_objects(_BEFORE + '@A\n@B("x")\nfun helper(): Int = 1\n' + _AFTER)
    assert sorted(objects) == ["p-after", "p-before"]
    assert notes == []


def test_java_parse_with_notes_sans_note() -> None:
    objects, notes = KotlinJavaParser().parse_with_notes({"a.java": b"public class C { int a; }"})
    assert [o.key for o in objects] == ["c"]
    assert notes == []


# Ticket 5a768c0b : une méthode ou un paramètre que la grammaire n'a pas su nommer
# levait `ConventionError(functions_invalid)` et faisait échouer toute la collecte.
_KT_SANS_NOM = (
    'package p\n\nclass Ctl {\n    fun get(@PathVariable: Long): String = ""\n'
    "    fun ok(id: Long): Long = id\n}\n"
)


def _method_names(code: str, path: str, key: str) -> list[str]:
    objects = {o.key: o for o in KotlinJavaParser().parse({path: code.encode()})}
    return [m["name"] for m in load_schema(objects[key].extend or "{}").get("methods", [])]


def test_kotlin_parametre_sans_nom_collecte_continue() -> None:
    good = "package p\n\ndata class Good(val a: Int)\n"
    plan = run_collection(
        {"Good.kt": good.encode(), "Ctl.kt": _KT_SANS_NOM.encode()},
        (KotlinJavaParser(),),
        TechManifest(),
        {},
    )
    assert plan.statuses == {"Good.kt": STATUT_TRAITE, "Ctl.kt": STATUT_TRAITE}
    assert {"p-good.schema.yaml", "p-ctl.schema.yaml"} <= set(plan.writes)
    methods = load_schema(plan.writes["p-ctl.extend.yaml"])["methods"]
    assert [m["name"] for m in methods] == ["ok"]


def test_kotlin_methode_ecartee_tracee_au_journal() -> None:
    with capture_logs() as logs:
        _method_names(_KT_SANS_NOM, "Ctl.kt", "p-ctl")
    assert [(e["event"], e["file"], e["line"]) for e in logs] == [
        ("kotlin_java_method_unreadable", "Ctl.kt", 4)
    ]


def test_java_methode_sans_nom_ecartee() -> None:
    code = (
        "public class OrderController<T extends Comparable<T>> extends Base<String> "
        "implements Ser {\nArrayList<>();\npublic int ok(int a) { return a; }\n}\n"
    )
    assert _method_names(code, "A.java", "ordercontroller") == ["ok"]


def test_kotlin_methode_nommee_dynamic_lue() -> None:
    code = "package p\n\nclass A {\n    fun dynamic(x: Int): Int = 1\n}\n"
    assert _method_names(code, "A.kt", "p-a") == ["dynamic"]


# Ticket D23 : deux déclarations dont le corps tient sur une ligne, dans le même fichier.
# La grammaire épinglée fait du reste du fichier un seul nœud `ERROR` dont elle saute le
# texte : aucune des deux classes n'était écrite, sans aucune note.
_COMPANION_LINE = 'class C {\n  companion object { const val X = "a" }\n}\n'
_COMPANION_BLOCK = 'class C {\n  companion object {\n    const val X = "a"\n  }\n}\n'
_INTERFACE_LINE = "interface I { fun f(): Int }\n"
_INTERFACE_BLOCK = "interface I {\n  fun f(): Int\n}\n"
_D23 = "package a\n\n" + _COMPANION_LINE + "\n" + _INTERFACE_LINE


def _kt(code: str) -> tuple[list[str], list[tuple[str, str]]]:
    objects, notes = KotlinJavaParser().parse_with_notes(
        {"src/main/kotlin/a/k.kt": code.encode("utf-8")}
    )
    return [o.key for o in objects], [(n.cause, n.detail) for n in notes]


def test_grammaire_kotlin_cache_toujours_deux_declarations_sur_une_ligne() -> None:
    # Sentinelle : si ce test échoue, la grammaire lit bien ce cas, et la relecture de
    # `_kotlin_error` n'a plus d'objet pour lui.
    root = ts_parse("kotlin", _D23.encode()).root_node
    assert [c.type for c in root.named_children] == ["package_header", "ERROR"]


def test_kotlin_deux_corps_sur_une_ligne_les_deux_objets() -> None:
    assert _kt(_D23) == (["a-c", "a-i"], [])
    # Le KDoc et les membres de la classe relue sont gardés.
    code = (
        "package a\n\n/** Le C. */\n"
        'class C {\n  companion object { const val X = "a" }\n  val nom: String = ""\n}\n\n'
        + _INTERFACE_LINE
    )
    found, notes = _kotlin_objects(code)
    assert sorted(found) == ["a-c", "a-i"]
    assert found["a-c"][0]["description"] == "Le C."
    assert list(found["a-c"][0]["properties"]) == ["nom"]
    assert notes == []


def test_kotlin_deux_corps_sur_une_ligne_variantes_inchangees() -> None:
    variantes = {
        "companion sur une ligne, interface sur trois": (
            _COMPANION_LINE + "\n" + _INTERFACE_BLOCK,
            ["a-c", "a-i"],
        ),
        "companion sur trois lignes, interface sur une": (
            _COMPANION_BLOCK + "\n" + _INTERFACE_LINE,
            ["a-c", "a-i"],
        ),
        "interface seule": (_INTERFACE_LINE, ["a-i"]),
        "classe seule": (_COMPANION_LINE, ["a-c"]),
        "classe sans corps puis interface": (
            "class D(val v: String)\n" + _INTERFACE_LINE,
            ["a-d", "a-i"],
        ),
        "trois déclarations": (
            _COMPANION_LINE + _INTERFACE_LINE + "object O { val y = 1 }\n",
            ["a-c", "a-i", "a-o"],
        ),
    }
    for name, (body, keys) in variantes.items():
        assert _kt("package a\n\n" + body) == (keys, []), name


def test_kotlin_mots_cles_dans_un_commentaire_ou_une_chaine_sans_fausse_note() -> None:
    code = (
        "package a\n\n// class Z {\n"
        'class C {\n  companion object { const val X = "class } interface {" }\n}\n'
        '/* interface Q { /* object R */ } */\nval s = """object ${"}"} class"""\n'
        "val k = String::class\n" + _INTERFACE_LINE
    )
    assert _kt(code) == (["a-c", "a-i"], [])


def test_kotlin_fichier_vide_ou_mal_forme_sans_exception() -> None:
    assert _kt("") == ([], [])
    # Accolade manquante : la classe n'est pas lue, et le fichier le dit.
    assert _kt("package a\n\nclass C {\n  fun f() {\n") == ([], [("declaration_unread", "line 3")])
    assert _kt("package a\n\n" + "class C {\n" * 300)[0] == []
