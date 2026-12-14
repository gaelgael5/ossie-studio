"""Module compilé de la grammaire Apex (ticket d1b32028) : `parser.c` de la grammaire et
le point d'entrée `binding.c`, en un seul fichier, avec l'interface stable de Python
(une roue pour toutes les versions à partir de 3.10)."""

from pathlib import Path

from setuptools import Extension, setup

HERE = Path(__file__).parent
SOURCES = sorted(p.relative_to(HERE).as_posix() for p in (HERE / "src").glob("*.c"))
if "src/parser.c" not in SOURCES:
    raise SystemExit("src/parser.c absent : lancer d'abord prepare.py (voir README.md)")

setup(
    ext_modules=[
        Extension(
            "tree_sitter_apex._binding",
            sources=["tree_sitter_apex/binding.c", *SOURCES],
            include_dirs=["src"],
            define_macros=[
                ("PY_SSIZE_T_CLEAN", None),
                ("TREE_SITTER_HIDE_SYMBOLS", None),
                ("Py_LIMITED_API", "0x030A0000"),
            ],
            extra_compile_args=["-std=c11", "-fvisibility=hidden"],
            py_limited_api=True,
        )
    ],
    options={"bdist_wheel": {"py_limited_api": "cp310"}},
)
