"""Contrat OpenAPI reconstruit depuis du code Java et Kotlin (ticket 72995883) :
provenance des paramètres, réponses, autorisation et tags des contrôleurs Spring, au
format commun des points d'entrée, puis le contrat écrit par le générateur commun
(inchangé)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ossie_studio.models import GitSpace
from ossie_studio.parsers.application import module_key
from ossie_studio.parsers.conventions import load_schema
from ossie_studio.parsers.jvm_entrypoints import Annotation, entry_point
from ossie_studio.parsers.jvm_http import (
    ANONYMOUS,
    DENY,
    JvmScope,
    authorization,
    expression_requirement,
    status_of,
)
from ossie_studio.parsers.kotlin_java import (
    CONSTANTS_INDEX,
    KotlinJavaParser,
    _constants_index,
)
from ossie_studio.parsers.openapi import load_document
from ossie_studio.parsers.source_constants import Constants
from ossie_studio.sources.code_contracts import _http_points, build_contract
from ossie_studio.sources.collect import SourceCollector
from tests.test_collect_service import _base_branch, _make_bare_with, _push, _raw
from tests.test_collect_service import setup as setup  # fixture réutilisée
from tests.test_contract_from_code import _oas_errors
from tests.test_jvm_cartography import API_BUILD, ROOT_BUILD, _collect

KOTLIN = b"""package fr.boutique.api

@RestController
@RequestMapping("/api/commandes")
@PreAuthorize("hasAnyRole('ADMIN','MANAGER')")
class CommandeController(private val service: CommandeService) {
    @GetMapping("/{id}")
    fun lire(@PathVariable id: UUID): ResponseEntity<Commande> = TODO()

    @GetMapping(Routes.RECHERCHE)
    fun rechercher(
        @RequestParam client: String?,
        @RequestHeader("X-Trace") trace: String = "",
        n: Int = 2,
        auth: Authentication,
    ): List<Commande> = TODO()

    @DeleteMapping("/{id}")
    fun supprimer(@PathVariable id: UUID) {}

    @KafkaListener(topics = ["commandes"])
    fun ecouter(message: String) {}

    @Scheduled(cron = "0 0 * * * *")
    fun nettoyer() {}
}

object Routes {
    const val RECHERCHE = "/recherche"
}
"""

COMMANDES = b"""package fr.boutique.web;

@RestController
@RequestMapping(Chemins.BASE + "/commandes")
@PreAuthorize("hasRole('USER')")
public class CommandesController {
    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    public Commande creer(@RequestBody @Valid NouvelleCommande c, Principal p) { return null; }

    @GetMapping
    public List<Commande> chercher(
            @RequestParam("etat") String statut,
            @RequestParam(required = false) String client,
            Pageable pageable) { return null; }

    @PutMapping("/{id}")
    @PreAuthorize("hasRole('ADMIN')")
    public void remplacer(@PathVariable("id") Long ref, @RequestBody Commande c) {}

    @PatchMapping("/{id}")
    @PreAuthorize("hasRole('ADMIN') and hasAuthority('commandes:ecrire')")
    public Commande modifier(@PathVariable UUID id, @RequestBody Commande c) { return null; }

    @DeleteMapping("/{id}")
    @PreAuthorize("@securite.proprietaire(#id)")
    public void supprimer(@PathVariable UUID id) {}

    @GetMapping(path = "/{id}", produces = "application/xml")
    public Commande exporter(@PathVariable UUID id, Optional<String> format) { return null; }

    @PostMapping(path = "/{id}/pieces", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
    @ResponseStatus(code = Statuts.ACCEPTE)
    public void joindre(@PathVariable UUID id, MultipartFile fichier, Filtre filtre) {}
}
"""

CATALOGUE = b"""package fr.boutique.web;

@RestController
@RequestMapping("/catalogue")
@RolesAllowed(Roles.ADMIN)
@Tag(name = "produits")
public class CatalogueController {
    @GetMapping
    @PermitAll
    public List<Produit> lister() { return null; }

    @GetMapping("/stats")
    public Stats stats() { return null; }

    @PostMapping("/vider")
    @Secured("ROLE_ADMIN")
    public void vider() {}

    @PostMapping("/geler")
    @DenyAll
    public void geler() {}
}
"""

LIBRE = b"""package fr.boutique.web;

@RestController
public class LibreController {
    @GetMapping("/sante")
    public String sante() { return "ok"; }
}
"""

CHEMINS = b"""package fr.boutique.web;

public final class Chemins {
    public static final String BASE = "/api";
    private Chemins() {}
}
"""

ROLES = b"""package fr.boutique.web;

public interface Roles {
    String ADMIN = "ADMIN";
}
"""

STATUTS = b"""package fr.boutique.web;

public class Statuts {
    public static final int ACCEPTE = 202;
}
"""

FILES = {
    "api/src/main/kotlin/CommandeController.kt": KOTLIN,
    "api/src/main/java/fr/boutique/web/CommandesController.java": COMMANDES,
    "api/src/main/java/fr/boutique/web/CatalogueController.java": CATALOGUE,
    "api/src/main/java/fr/boutique/web/LibreController.java": LIBRE,
    "api/src/main/java/fr/boutique/web/Chemins.java": CHEMINS,
    "api/src/main/java/fr/boutique/web/Roles.java": ROLES,
    "api/src/main/java/fr/boutique/web/Statuts.java": STATUTS,
}


def _table(files: dict[str, bytes] = FILES) -> Constants:
    crcs = {path: str(len(text)) for path, text in files.items()}
    return _constants_index(None, files, crcs, False).table


def _methods(files: dict[str, bytes] = FILES) -> dict[str, list[dict[str, Any]]]:
    """Clé de la classe → méthodes de son `.extend.yaml`."""
    objects = KotlinJavaParser(_table(files)).parse(files)
    return {o.key: load_schema(o.extend)["methods"] for o in objects if o.extend}


def _by_name(methods: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {m["name"]: m for m in methods}


def _params(method: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["name"]: p for p in method.get("parameters", [])}


def _contract(key: str) -> dict[str, Any]:
    methods = _methods()[key]
    return build_contract(list(_http_points(methods)), {}, title=key, module=None, class_key=key)


KOTLIN_KEY = "fr-boutique-api-commandecontroller"
JAVA_KEY = "fr-boutique-web-commandescontroller"
CATALOGUE_KEY = "fr-boutique-web-cataloguecontroller"
LIBRE_KEY = "fr-boutique-web-librecontroller"


# --- Lecture au format commun ----------------------------------------------------------------


def test_kotlin_chemin_roles_et_constante() -> None:
    methods = _by_name(_methods()[KOTLIN_KEY])
    # 1. Chemin de la classe + méthode, `id` de chemin obligatoire, 200 Commande,
    # ADMIN ou MANAGER, tag du contrôleur.
    lire = methods["lire"]
    entry = lire["entryPoint"]
    assert (entry["verb"], entry["route"]) == ("GET", "/api/commandes/{id}")
    assert _params(lire)["id"] == {
        "name": "id",
        "type": "UUID",
        "schema": {"type": "string", "format": "uuid"},
        "in": "path",
        "required": True,
    }
    # Rien de déclaré : le contrat prend 200 et le type de retour (voir plus bas).
    assert "responses" not in entry
    assert lire["returns"]["schema"] == {"x-unresolved-type": "Commande"}
    assert entry["authorization"] == {"requires": [{"roles": ["ADMIN", "MANAGER"]}]}
    assert entry["tags"] == ["CommandeController"]
    # `const val` de la même source : route lue. Nullable et valeur par défaut :
    # facultatifs ; `Authentication` hors contrat ; `Int` sans annotation en requête.
    rechercher = methods["rechercher"]
    assert rechercher["entryPoint"]["route"] == "/api/commandes/recherche"
    params = _params(rechercher)
    assert (params["client"]["in"], params["client"].get("required")) == ("query", None)
    assert params["client"]["optional"] is True
    assert (params["trace"]["in"], params["trace"]["httpName"]) == ("header", "X-Trace")
    assert "required" not in params["trace"]
    assert params["n"]["in"] == "query"
    assert params["auth"]["in"] == "none"
    # `Unit` : pas de type de retour, donc une réponse sans contenu.
    assert "returns" not in methods["supprimer"]
    # 11. Kafka et tâche planifiée : pas des points HTTP.
    assert methods["ecouter"]["entryPoint"]["kind"] == "message"
    assert methods["nettoyer"]["entryPoint"]["kind"] == "task"


def test_java_provenance_reponses_et_roles() -> None:
    methods = _by_name(_methods()[JAVA_KEY])
    # Constante `static final` d'un autre fichier : chemin lu.
    creer = methods["creer"]
    assert creer["entryPoint"]["route"] == "/api/commandes"
    # 2. Corps, 201, `Principal` hors contrat.
    params = _params(creer)
    assert (params["c"]["in"], params["c"]["required"]) == ("body", True)
    assert params["p"]["in"] == "none"
    assert creer["entryPoint"]["responses"][0]["status"] == 201
    # 3. `etat` obligatoire, `client` facultatif, `Pageable` en requête (objet éclaté).
    params = _params(methods["chercher"])
    assert params["statut"] == {
        **params["statut"],
        "in": "query",
        "httpName": "etat",
        "required": True,
    }
    assert params["client"]["in"] == "query" and "required" not in params["client"]
    assert params["pageable"]["in"] == "query"
    assert set(params["pageable"]["schema"]["properties"]) == {"page", "size", "sort"}
    # 4. La méthode l'emporte sur la classe (même famille) : ADMIN seul.
    remplacer = methods["remplacer"]
    assert remplacer["entryPoint"]["authorization"] == {"requires": [{"roles": ["ADMIN"]}]}
    assert _params(remplacer)["ref"]["httpName"] == "id"
    # 6. Rôle et autorité dans une même exigence.
    assert methods["modifier"]["entryPoint"]["authorization"] == {
        "requires": [{"roles": ["ADMIN"]}, {"roles": ["commandes:ecrire"]}]
    }
    # 8. Expression non lue : texte gardé, aucun rôle.
    assert methods["supprimer"]["entryPoint"]["authorization"] == {
        "requires": [{"unresolved": ["@securite.proprietaire(#id)"]}]
    }
    # 10. `produces` ; `Optional<T>` facultatif.
    exporter = methods["exporter"]
    assert exporter["entryPoint"]["produces"] == ["application/xml"]
    assert _params(exporter)["format"]["in"] == "query"
    assert "required" not in _params(exporter)["format"]
    # Fichier → formulaire ; objet complexe sans annotation → non placé ; statut constant.
    joindre = methods["joindre"]
    params = _params(joindre)
    assert params["fichier"]["in"] == "form"
    assert "in" not in params["filtre"]
    assert joindre["entryPoint"]["consumes"] == ["multipart/form-data"]
    assert joindre["entryPoint"]["responses"] == [{"status": 202}]


def test_java_familles_d_autorisation() -> None:
    methods = _by_name(_methods()[CATALOGUE_KEY])
    # 5. `@PermitAll` de la méthode l'emporte sur `@RolesAllowed` de la classe.
    assert methods["lister"]["entryPoint"]["authorization"] == {"anonymous": True}
    assert methods["lister"]["entryPoint"]["tags"] == ["produits"]
    # Constante d'interface : rôle lu.
    assert methods["stats"]["entryPoint"]["authorization"] == {"requires": [{"roles": ["ADMIN"]}]}
    # 7. `ROLE_` retiré ; deux familles présentes : elles s'ajoutent.
    assert methods["vider"]["entryPoint"]["authorization"] == {"requires": [{"roles": ["ADMIN"]}]}
    # `@DenyAll` : texte gardé (le format n'a pas de champ « refusé à tous »).
    assert methods["geler"]["entryPoint"]["authorization"] == {
        "requires": [{"unresolved": ["@DenyAll"]}]
    }
    # 9. Aucune annotation de sécurité : autorisation inconnue.
    [sante] = _methods()[LIBRE_KEY]
    assert "authorization" not in sante["entryPoint"]


# --- Contrat reconstruit ---------------------------------------------------------------------


def test_contrat_reconstruit() -> None:
    doc = _contract(JAVA_KEY)
    assert _oas_errors(doc) == []  # 12 : valide OpenAPI 3.1
    paths = doc["paths"]
    creer = paths["/api/commandes"]["post"]
    assert set(creer["responses"]) == {"201"}
    assert creer["requestBody"]["required"] is True
    assert "parameters" not in creer  # 2 : `p` absent du contrat
    assert creer["tags"] == ["CommandesController"]
    chercher = paths["/api/commandes"]["get"]
    assert [(p["name"], p["in"], p.get("required", False)) for p in chercher["parameters"]] == [
        ("etat", "query", True),
        ("client", "query", False),
        ("pageable", "query", False),
    ]
    assert paths["/api/commandes/{id}"]["patch"]["security"] == [
        {"default": ["ADMIN", "commandes:ecrire"]}
    ]
    supprimer = paths["/api/commandes/{id}"]["delete"]
    assert supprimer["security"] != []  # 8
    assert supprimer["x-ossie-authorization-unresolved"] == ["@securite.proprietaire(#id)"]
    exporter = paths["/api/commandes/{id}"]["get"]
    assert list(exporter["responses"]["200"]["content"]) == ["application/xml"]  # 10
    joindre = paths["/api/commandes/{id}/pieces"]["post"]
    assert joindre["requestBody"]["content"]["multipart/form-data"]["schema"]["properties"][
        "fichier"
    ] == {"type": "string", "format": "binary"}
    assert joindre["x-ossie-unplaced-parameters"] == [
        {"name": "filtre", "in": "unknown", "reason": "unplaced"}
    ]
    kotlin = _contract(KOTLIN_KEY)
    assert _oas_errors(kotlin) == []
    lire = kotlin["paths"]["/api/commandes/{id}"]["get"]
    assert lire["security"] == [{"default": ["ADMIN"]}, {"default": ["MANAGER"]}]  # 1
    assert lire["responses"]["200"]["content"]["application/json"]["schema"] == {
        "x-unresolved-type": "Commande"
    }
    assert kotlin["paths"]["/api/commandes/{id}"]["delete"]["responses"] == {
        "200": {"description": "OK"}
    }
    # 11. Ni Kafka ni tâche planifiée dans le contrat.
    functions = {op["x-ossie-function"] for p in kotlin["paths"].values() for op in p.values()}
    assert functions == {"lire", "rechercher", "supprimer"}
    catalogue = _contract(CATALOGUE_KEY)
    assert catalogue["paths"]["/catalogue"]["get"]["security"] == []  # 5
    libre = _contract(LIBRE_KEY)
    assert "security" not in libre["paths"]["/sante"]["get"]  # 9


# --- Règles pures ----------------------------------------------------------------------------


def test_contrainte_de_route_a_accolades() -> None:
    """Ticket E2 : une contrainte qui porte ses propres accolades (`{1,5}`) ne donne pas
    de paramètre ; le paramètre de chemin du contrat est celui de la méthode."""
    files = {
        "src/main/java/com/acme/shop/CommandeController.java": b"""package com.acme.shop;
import org.springframework.web.bind.annotation.*;
@RestController
@RequestMapping("/api/commandes")
public class CommandeController {
    @GetMapping("/{id:[0-9]{1,5}}")
    public Commande lire(@PathVariable Long id) { return null; }
}
class Commande { private Long id; }
"""
    }
    key = "com-acme-shop-commandecontroller"
    methods = _methods(files)[key]
    doc = build_contract(list(_http_points(methods)), {}, title=key, module=None, class_key=key)
    assert list(doc["paths"]) == ["/api/commandes/{id}"]
    parameters = doc["paths"]["/api/commandes/{id}"]["get"]["parameters"]
    assert [(p["name"], p["in"]) for p in parameters] == [("id", "path")]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('"/commandes"', "/commandes"),
        ('""', ""),
        ('"/café\\tx"', "/café\tx"),
        ('"/période/{id:\\\\d+}"', "/période/{id:\\d+}"),
        ('"\\t\\n\\\\\\"\\\'\\u00e9"', "\t\n\\\"'é"),
        ('"/prix/€\\u20ac"', "/prix/€€"),
        ('"/smile/\\uD83D\\uDE00"', "/smile/\U0001f600"),
        ('"C:\\x"', "C:\\x"),
        ('"fin\\u12"', "fin\\u12"),
        ('"demi\\uD83D"', "demi\\uD83D"),
        ('"\\uuu0041\\101\\40"', "AA "),
    ],
)
def test_echappements_d_une_chaine(raw: str, expected: str) -> None:
    """Ticket E9 : les échappements sont décodés caractère par caractère ; une lettre
    accentuée écrite telle quelle n'est pas relue comme du Latin-1, et un échappement
    inconnu ou incomplet est gardé tel qu'écrit, sans exception."""
    assert JvmScope().value(raw) == expected


@pytest.mark.parametrize(
    ("path", "source"),
    [
        (
            "src/main/java/com/acme/shop/CommandeController.java",
            b"""package com.acme.shop;
import org.springframework.web.bind.annotation.*;
@RestController
@RequestMapping("/api")
public class CommandeController {
    @GetMapping("/p\xc3\xa9riode/{id:\\\\d+}")
    public String periode(@PathVariable String id) { return ""; }
}
""",
        ),
        (
            "src/main/kotlin/com/acme/shop/CommandeController.kt",
            b"""package com.acme.shop

@RestController
@RequestMapping("/api")
class CommandeController {
    @GetMapping("/p\xc3\xa9riode/{id:\\\\d+}")
    fun periode(@PathVariable id: String): String = ""
}
""",
        ),
    ],
)
def test_route_accentuee_avec_echappement(path: str, source: bytes) -> None:
    """Ticket E9 : la route garde son accent quand elle porte aussi un échappement."""
    methods = _methods({path: source})["com-acme-shop-commandecontroller"]
    assert [m["entryPoint"]["route"] for m in methods] == ["/api/période/{id:\\d+}"]


def test_sujet_de_message_echappements_decodes() -> None:
    """Ticket E9 : le sujet littéral d'un écouteur est lu comme la route, échappements
    décodés (`\\\\.` d'un motif de sujet donne `\\.`)."""
    listener = Annotation("KafkaListener", {"topicPattern": '"r\\u00e9assort\\\\..*"'})
    assert entry_point([listener], []) == {"kind": "message", "topic": "réassort\\..*"}


def test_expressions_pre_authorize() -> None:
    read = expression_requirement
    assert read("hasRole('ROLE_ADMIN') or hasRole('USER')") == [{"roles": ["ADMIN", "USER"]}]
    assert read("isAuthenticated()") == [{}]
    assert read("permitAll()") == ANONYMOUS
    assert read("denyAll()") == DENY
    assert read("(hasRole('A') or hasRole('B')) and hasAnyAuthority('x', 'y')") == [
        {"roles": ["A", "B"]},
        {"roles": ["x", "y"]},
    ]
    # `not`, ou une expression non lue mêlée d'un « ou » : tout le texte reste non résolu.
    assert read("!hasRole('A')") == [{"unresolved": ["!hasRole('A')"]}]
    assert read("hasRole('A') or #id == 1") == [{"unresolved": ["hasRole('A') or #id == 1"]}]


def test_autorisation_inconnue_sans_annotation() -> None:
    assert authorization([], [], JvmScope()) is None
    owner = [Annotation("PermitAll")]
    assert authorization([], owner, JvmScope()) == {"anonymous": True}


def test_codes_de_statut() -> None:
    scope = JvmScope(Constants({"fr.Statuts.OK": 200}), "fr.Ctl")
    assert status_of("HttpStatus.NO_CONTENT", scope) == 204
    assert status_of("201", scope) == 201
    assert status_of("Statuts.OK", scope) == 200
    assert status_of("Inconnu.X", scope) is None


def test_index_des_constantes_kotlin_et_java() -> None:
    table = _table()
    assert table.values["fr.boutique.api.Routes.RECHERCHE"] == "/recherche"
    assert table.values["fr.boutique.web.Chemins.BASE"] == "/api"
    assert table.values["fr.boutique.web.Roles.ADMIN"] == "ADMIN"
    assert table.values["fr.boutique.web.Statuts.ACCEPTE"] == 202
    # Une constante qui en nomme une autre du même fichier se lit.
    kotlin = {
        "K.kt": b'package p\n\nobject R {\n    const val A = "/a"\n    const val B = A + "/b"\n}\n'
    }
    assert _table(kotlin).values["p.R.B"] == "/a/b"


# --- Collecte ---------------------------------------------------------------------------------

BUILD = "api/build.gradle.kts"
CONTRACT = f"{JAVA_KEY}.code.openapi.yaml"
KOTLIN_CONTRACT = f"{KOTLIN_KEY}.code.openapi.yaml"


def _repo() -> dict[str, bytes]:
    return {
        "settings.gradle.kts": b'rootProject.name = "boutique"\ninclude(":api")\n',
        "build.gradle.kts": ROOT_BUILD,
        BUILD: API_BUILD,
        **FILES,
        "api/src/main/java/fr/boutique/web/Commande.java": (
            b"package fr.boutique.web;\n\npublic class Commande { public String ref; }\n"
        ),
    }


async def test_collecte_ecrit_le_contrat_des_controleurs_spring(
    setup: tuple[SourceCollector, GitSpace, Path, Path],
) -> None:
    collector, space, tmp_path, _ = setup
    await _base_branch(collector, space)
    url, work = _make_bare_with(tmp_path, "src", {k: v.decode() for k, v in _repo().items()})
    report = await _collect(collector, space, url)
    assert report.errors == []
    raw = _raw(tmp_path, space)
    assert (raw / CONSTANTS_INDEX).is_file()
    text = (raw / CONTRACT).read_text("utf-8")
    doc = load_document(text.encode("utf-8"))  # 12 : se charge
    assert _oas_errors(doc) == []  # 12 : valide OpenAPI 3.1
    # Module Gradle Kotlin, classe Java : Java et Kotlin partagent leurs modules (accord
    # de Gael du 14/12/2026), le contrat est rattaché au module.
    assert doc["info"]["x-ossie-module"] == f"{module_key(BUILD)}.schema.yaml"
    # Méthodes de classe : le socle relie les types, le modèle est recopié.
    creer = doc["paths"]["/api/commandes"]["post"]
    assert creer["responses"]["201"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/Commande"
    }
    kotlin = load_document((raw / KOTLIN_CONTRACT).read_bytes())
    assert _oas_errors(kotlin) == []
    assert kotlin["info"]["x-ossie-module"] == f"{module_key(BUILD)}.schema.yaml"
    # 12. Deux collectes identiques : mêmes octets, rien de réécrit.
    again = await _collect(collector, space, url)
    assert (again.added, again.modified, again.deleted) == (0, 0, 0)
    assert (raw / CONTRACT).read_text("utf-8") == text
    # Une constante change dans un autre fichier : le contrat qui la nomme suit.
    (work / "api/src/main/java/fr/boutique/web/Chemins.java").write_text(
        CHEMINS.decode().replace('"/api"', '"/v2"')
    )
    _push(work)
    await _collect(collector, space, url)
    moved = load_document((raw / CONTRACT).read_bytes())
    assert "/v2/commandes" in moved["paths"]
