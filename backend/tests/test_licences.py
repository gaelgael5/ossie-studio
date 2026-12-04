"""Ticket d66ecb98 : page « Licences ». La liste des paquets Python embarqués est
générée au build depuis les paquets installés ; la route est publique."""

from __future__ import annotations

import json
from email.message import Message
from pathlib import Path

from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.licences import _from_metadata, collect, detect_from_text, main


def _meta(**fields: str | list[str]) -> Message:
    meta = Message()
    for name, value in fields.items():
        for v in value if isinstance(value, list) else [value]:
            meta[name.replace("_", "-")] = v
    return meta


def test_licence_lue_dans_l_ordre_expression_champ_classifier() -> None:
    assert _from_metadata(_meta(License_Expression="MIT OR Apache-2.0", License="BSD")) == (
        "MIT OR Apache-2.0"
    )
    assert _from_metadata(_meta(License="Apache 2.0")) == "Apache-2.0"
    classifiers = ["Programming Language :: Python", "License :: OSI Approved :: MIT License"]
    assert _from_metadata(_meta(Classifier=classifiers)) == "MIT"
    # Un champ `License` qui contient le texte entier n'est pas un nom de licence.
    assert _from_metadata(_meta(License="Copyright (c) 2020\n" + "x" * 100)) == ""


def test_licence_reconnue_a_son_texte() -> None:
    mit = "Permission is hereby granted, free of charge, to any person obtaining a copy"
    assert detect_from_text(mit) == "MIT"
    bsd = "Redistribution and use in source and binary forms ... Neither the name of"
    assert detect_from_text(bsd) == "BSD-3-Clause"
    assert detect_from_text("GNU LESSER GENERAL PUBLIC LICENSE Version 3") == "LGPL"
    assert detect_from_text("tous droits réservés") == ""


def test_paquets_installes_listes_sans_l_application() -> None:
    names = {c["name"].lower(): c for c in collect()}
    assert "ossie-studio" not in names
    assert names["fastapi"]["license"] == "MIT"
    assert names["fastapi"]["version"]
    assert "urban-archimate" in names


def test_generation_ecrit_le_fichier(tmp_path: Path) -> None:
    target = tmp_path / "licences.json"
    assert main(["licences", str(target)]) == 0
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["generated_at"] and len(data["components"]) > 10


async def test_route_publique_sans_fichier_puis_avec(
    app: FastAPI, client: AsyncClient, tmp_path: Path
) -> None:
    app.state.settings.licences_file = tmp_path / "absent.json"
    answer = await client.get("/api/licences")
    assert (answer.status_code, answer.json()) == (200, {"server": None})
    produced = tmp_path / "licences.json"
    produced.write_text(json.dumps({"generated_at": "x", "components": []}), encoding="utf-8")
    app.state.settings.licences_file = produced
    answer = await client.get("/api/licences")
    assert answer.json() == {"server": {"generated_at": "x", "components": []}}
