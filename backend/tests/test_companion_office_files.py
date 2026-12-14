"""Fichiers bureautiques et skills d'analyse par type de fichier (Gael, 08/12/2026) : le
.pptx devient le texte de ses diapositives, l'ancien .ppt est refusé, et la skill du type
joint accompagne le message d'office."""

from __future__ import annotations

import base64
import io
import threading
import tracemalloc
import zipfile
from collections.abc import Callable

import pytest
from fastapi import FastAPI

from ossie_studio.companions import attachments as attachments_module
from ossie_studio.companions.attachments import Attachment, decode
from ossie_studio.companions.catalog import GITHUB_COPILOT
from ossie_studio.companions.office import OfficeError, PptxTextTooLarge, pptx_text
from tests.test_companions import FakeRuntime, _accept, _events, _ready

MESSAGES = f"/api/companions/{GITHUB_COPILOT}/messages"
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"


def _slide(*paragraphs: str) -> str:
    body = "".join(f"<a:p><a:r><a:t>{p}</a:t></a:r></a:p>" for p in paragraphs)
    return f'<p:sld xmlns:p="p" xmlns:a="{_A}"><p:cSld>{body}</p:cSld></p:sld>'


def _pptx() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("ppt/slides/slide2.xml", _slide("Flux commandes", "API Acme → SAP"))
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
        "## Slide 2\nFlux commandes\nAPI Acme → SAP\nSpeaker notes: Insister sur la latence"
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


# --- Archive piégée ou abîmée (tickets 0f44e233 et dcfadc10) ---------------------------


def _bomb(refs: int = 810) -> bytes:
    """Une diapositive qui déclare une entité interne de 10 Ko et la cite `refs` fois :
    12,5 Ko de XML, 8 Mo de texte une fois développée (juste sous le seuil d'expat)."""
    entity = "A" * 10 * 1024
    return (
        f'<?xml version="1.0"?><!DOCTYPE p [<!ENTITY a "{entity}">]>'
        f'<p:sld xmlns:p="x" xmlns:a="{_A}"><a:p><a:t>' + "&a;" * refs + "</a:t></a:p></p:sld>"
    ).encode()


def _archive(members: dict[str, bytes | str], method: int = zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return out.getvalue()


def _decode(raw: bytes, max_bytes: int = 200 * 1024) -> tuple[list[Attachment], str | None]:
    attachment = Attachment(
        name="deck.pptx", content=base64.b64encode(raw).decode(), encoding="base64"
    )
    return decode([attachment], max_bytes)


def test_pptx_a_entites_internes_refuse_sans_developper_le_texte() -> None:
    # Trois diapositives suffisent à prouver le défaut (24 Mo de texte avant correction) ;
    # le pic d'allocation borne le test et dit qu'aucune entité n'a été développée.
    raw = _archive({f"ppt/slides/slide{i}.xml": _bomb() for i in range(1, 4)})
    tracemalloc.start()
    try:
        out, refused = _decode(raw)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert (out, refused) == ([], "companion_attachment_unreadable")
    assert peak < 4 * 1024 * 1024


def test_pptx_avec_doctype_sans_entite_refuse() -> None:
    doctype = f'<!DOCTYPE p><p:sld xmlns:p="x" xmlns:a="{_A}"><a:p><a:t>x</a:t></a:p></p:sld>'
    with pytest.raises(OfficeError):
        pptx_text(_archive({"ppt/slides/slide1.xml": doctype}))


def test_entites_dans_les_relations_ou_les_notes_refusees() -> None:
    rels = (
        '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY t "../notesSlides/notesSlide1.xml">]>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="r1" Target="&t;"/></Relationships>'
    )
    with pytest.raises(OfficeError):
        pptx_text(
            _archive(
                {"ppt/slides/slide1.xml": _slide("a"), "ppt/slides/_rels/slide1.xml.rels": rels}
            )
        )
    notes = {
        "ppt/slides/slide1.xml": _slide("a"),
        "ppt/slides/_rels/slide1.xml.rels": (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="r1" Target="../notesSlides/notesSlide1.xml"/></Relationships>'
        ),
        "ppt/notesSlides/notesSlide1.xml": _bomb(),
    }
    with pytest.raises(OfficeError):
        pptx_text(_archive(notes))


def test_extraction_arretee_des_que_le_texte_depasse_la_borne() -> None:
    # La diapositive 2 est illisible : si l'extraction allait au bout, l'erreur serait
    # « illisible » ; arrêtée au dépassement de la diapositive 1, c'est « trop lourd ».
    raw = _archive({"ppt/slides/slide1.xml": _slide("x" * 500), "ppt/slides/slide2.xml": "<"})
    with pytest.raises(PptxTextTooLarge):
        pptx_text(raw, max_text_bytes=100)
    assert _decode(raw, max_bytes=100) == ([], "companion_attachments_too_large")
    # Sous la borne, le texte est rendu tel qu'avant.
    assert pptx_text(_pptx(), max_text_bytes=10_000) == pptx_text(_pptx())


def test_la_borne_du_texte_est_cumulee_sur_les_fichiers_du_message() -> None:
    first = Attachment(name="a.md", content="y" * 80)
    deck = Attachment(
        name="b.pptx",
        content=base64.b64encode(_archive({"ppt/slides/slide1.xml": _slide("x" * 50)})).decode(),
        encoding="base64",
    )
    assert decode([first, deck], 100) == ([], "companion_attachments_too_large")


def test_trop_de_fichiers_refuses_avant_tout_decodage(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(raw: bytes, max_text_bytes: int | None = None) -> str:
        raise AssertionError("aucun .pptx ne doit être décodé")

    monkeypatch.setattr(attachments_module, "pptx_text", never)
    deck = Attachment(name="d.pptx", content=base64.b64encode(_pptx()).decode(), encoding="base64")
    assert decode([deck] * 11, 10**6) == ([], "companion_attachments_too_many")


def _crc_broken() -> bytes:
    raw = bytearray(_archive({"ppt/slides/slide1.xml": _slide("Bonjour") * 50}, zipfile.ZIP_STORED))
    raw[raw.find(b"Bonjour")] ^= 0x01
    return bytes(raw)


def _deflate_broken() -> bytes:
    raw = bytearray(_archive({"ppt/slides/slide1.xml": _slide("Bonjour") * 50}))
    at = raw.find(b"slide1.xml") + len("slide1.xml") + 5
    raw[at] ^= 0xFF
    raw[at + 1] ^= 0xFF
    return bytes(raw)


def _encrypted() -> bytes:
    raw = bytearray(_archive({"ppt/slides/slide1.xml": _slide("secret")}, zipfile.ZIP_STORED))
    # Drapeau « chiffré » (bit 0) : en-tête local (octet 6) et répertoire central (+8) ;
    # zipfile exige alors un mot de passe.
    raw[6] |= 0x01
    raw[raw.find(b"PK\x01\x02") + 8] |= 0x01
    return bytes(raw)


def _unknown_method() -> bytes:
    raw = bytearray(_archive({"ppt/slides/slide1.xml": _slide("x")}, zipfile.ZIP_STORED))
    # Méthode de compression 77, inconnue : en-tête local (octet 8) et répertoire central.
    raw[8] = 77
    raw[raw.find(b"PK\x01\x02") + 10] = 77
    return bytes(raw)


@pytest.mark.parametrize("make", [_crc_broken, _deflate_broken, _encrypted, _unknown_method])
def test_pptx_abime_refuse_comme_illisible(make: Callable[[], bytes]) -> None:
    assert _decode(make()) == ([], "companion_attachment_unreadable")


async def test_route_pptx_abime_refuse_en_400_et_decodage_hors_de_la_boucle(
    app: FastAPI, fake_runtime: FakeRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _accept(app)
    ana = await _ready(app, "ana@example.org", ["spaces:read"])
    threads: list[threading.Thread] = []
    real = attachments_module.pptx_text

    def spy(raw: bytes, max_text_bytes: int | None = None) -> str:
        threads.append(threading.current_thread())
        return real(raw, max_text_bytes)

    monkeypatch.setattr(attachments_module, "pptx_text", spy)
    for make in (_crc_broken, _deflate_broken):
        attachment = {
            "name": "deck.pptx",
            "content": base64.b64encode(make()).decode(),
            "encoding": "base64",
        }
        response = await ana.post(MESSAGES, json={"text": "x", "attachments": [attachment]})
        assert response.status_code == 400, response.text
        assert response.json()["error_args"]["fields"] == ["companion_attachment_unreadable"]
    # Le décodage a eu lieu dans un fil à part : la boucle d'événements reste libre pour
    # les autres requêtes pendant l'extraction d'un .pptx lourd (ticket 0f44e233).
    assert threads and all(t is not threading.main_thread() for t in threads)


@pytest.mark.parametrize("name", ["rapport.pptx\n", "a\n"])
def test_nom_de_piece_jointe_a_saut_de_ligne_final_refuse(name: str) -> None:
    # Ticket 8ac28bd1 : avec `match`, le `$` du motif acceptait un saut de ligne final.
    refused = attachments_module.check([Attachment(name=name, content="x")], 1000)
    assert refused == attachments_module.NAME_INVALID
    assert attachments_module.check([Attachment(name="rapport.pptx", content="x")], 1000) is None
