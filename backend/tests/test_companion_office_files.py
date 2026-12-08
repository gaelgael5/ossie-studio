"""Fichiers bureautiques et skills d'analyse par type de fichier (Gael, 08/12/2026) : le
.pptx devient le texte de ses diapositives, l'ancien .ppt est refusé, et la skill du type
joint accompagne le message d'office."""

from __future__ import annotations

import base64
import io
import zipfile

import pytest
from fastapi import FastAPI

from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.office import OfficeError, pptx_text
from tests.test_companions import FakeRuntime, _accept, _events, _ready

MESSAGES = f"/api/companions/{GITHUB_COPILOT}/messages"
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"


def _slide(*paragraphs: str) -> str:
    body = "".join(f"<a:p><a:r><a:t>{p}</a:t></a:r></a:p>" for p in paragraphs)
    return f'<p:sld xmlns:p="p" xmlns:a="{_A}"><p:cSld>{body}</p:cSld></p:sld>'


def _pptx() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("ppt/slides/slide2.xml", _slide("Flux colis", "API Pickup → SAP"))
        archive.writestr("ppt/slides/slide1.xml", _slide("Revue d'architecture"))
        archive.writestr(
            "ppt/slides/_rels/slide2.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="r1" Target="../notesSlides/notesSlide7.xml"/></Relationships>',
        )
        archive.writestr("ppt/notesSlides/notesSlide7.xml", _slide("Insister sur la latence", "2"))
    return out.getvalue()


def test_texte_d_une_presentation_par_diapositive_avec_les_notes() -> None:
    assert pptx_text(_pptx()) == (
        "## Slide 1\nRevue d'architecture\n\n"
        "## Slide 2\nFlux colis\nAPI Pickup → SAP\nSpeaker notes: Insister sur la latence"
    )
    with pytest.raises(OfficeError):
        pptx_text(b"pas une archive")
    empty = io.BytesIO()
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("word/document.xml", "<x/>")
    with pytest.raises(OfficeError):
        pptx_text(empty.getvalue())


@pytest.fixture
def fake_runtime(app: FastAPI) -> FakeRuntime:
    fake = FakeRuntime(app)
    app.state.companion_runtimes[GITHUB_COPILOT] = fake
    return fake


def _delta(events: list[dict[str, object]]) -> str:
    return "".join(str(e["text"]) for e in events if e["type"] == "delta")


async def test_le_compagnon_recoit_le_texte_et_la_skill_d_analyse(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    attachment = {
        "name": "revue.pptx",
        "content": base64.b64encode(_pptx()).decode(),
        "encoding": "base64",
    }
    text = _delta(
        _events(await ana.post(MESSAGES, json={"text": "résume", "attachments": [attachment]}))
    )
    # La skill livrée pour .pptx, puis le texte extrait, puis le message.
    assert "BEGIN SKILL analyse-presentation (for the attached .pptx files)" in text
    assert "----- BEGIN ATTACHED FILE: revue.pptx -----\n## Slide 1" in text
    assert text.index("SKILL analyse-presentation") < text.index("ATTACHED FILE")
    assert text.endswith("résume")
    # Un fichier texte d'un type sans skill : pas de skill jointe ; un .vtt : la sienne.
    plain = _delta(
        _events(
            await ana.post(
                MESSAGES, json={"text": "lis", "attachments": [{"name": "a.csv", "content": "x"}]}
            )
        )
    )
    assert "SKILL" not in plain
    vtt = {"name": "reunion.vtt", "content": "WEBVTT\n\n00:00.000 --> 00:02.000\nBonjour"}
    spoken = _delta(_events(await ana.post(MESSAGES, json={"text": "lis", "attachments": [vtt]})))
    assert "BEGIN SKILL analyse-transcription (for the attached .vtt, .srt files)" in spoken


async def test_ppt_et_binaire_inconnu_refuses_en_le_nommant(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])

    async def refused(attachment: dict[str, str]) -> list[str]:
        response = await ana.post(MESSAGES, json={"text": "x", "attachments": [attachment]})
        assert response.status_code == 400
        fields: list[str] = response.json()["error_args"]["fields"]
        return fields

    assert await refused({"name": "vieux.ppt", "content": "x"}) == [
        "companion_attachment_ppt_legacy"
    ]
    assert await refused({"name": "a.png", "content": "eA==", "encoding": "base64"}) == [
        "companion_attachment_not_text"
    ]
    assert await refused({"name": "a.pptx", "content": "eA==", "encoding": "base64"}) == [
        "companion_attachment_unreadable"
    ]


async def test_une_skill_publique_du_meme_nom_remplace_le_texte_d_ossie(
    app: FastAPI, fake_runtime: FakeRuntime
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    async with app.state.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO companion_skills (name, description, instructions, status) "
            "VALUES ('analyse-markdown', 'Markdown maison', 'Lis seulement les titres.', 'public')"
        )
    doc = {"name": "notes.md", "content": "# Titre"}
    text = _delta(_events(await ana.post(MESSAGES, json={"text": "lis", "attachments": [doc]})))
    assert (
        "BEGIN SKILL analyse-markdown (for the attached .md, .markdown files) -----\n"
        "Lis seulement les titres." in text
    )
