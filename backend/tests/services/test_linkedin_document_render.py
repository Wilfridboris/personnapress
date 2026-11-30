"""Story 28.9: render Campaign content into a LinkedIn Document PDF.

Covers the real renderer (a valid PDF from fixture content, page count, size
limit, determinism, no overflow, glyph fallback), the (linkedin, document)
content schema and validation, the drafting prompt, the render-and-store
service (success and plain failures), the format_generation job path, the
review-surface state, and the selectable-but-not-publishable gate.
"""
import re
import uuid
import zlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.db.repositories.models import PostFormat
from app.schemas.content_schemas import DocumentContent, validate_content
from app.services import document_pdf
from app.services.document_pdf import (
    DocumentRenderError,
    SlideText,
    clean_text,
    content_fingerprint,
    layout_pages,
    render_document_pdf,
    wrap_text,
)
from app.services.platform_limits import (
    DOCUMENT_MAX_RENDERED_PAGES,
    LINKEDIN_DOCUMENT_FILE_TYPES,
    LINKEDIN_DOCUMENT_MAX_BYTES,
    LINKEDIN_DOCUMENT_MAX_PAGES,
    document_page_limit,
)

FIXTURE = {
    "title": "Ship a month of content from one brain dump",
    "text": "Most content calendars die by week three. Here is the five step fix we use with every client.",
    "slides": [
        {"title": "Why calendars fail", "body": "Teams plan thirty posts in one burst.\nThen client work lands and the calendar quietly stops."},
        {"title": "Start from one idea", "body": "One brain dump becomes a blog post, a LinkedIn post, and an X thread."},
        {"title": "Keep your voice", "body": "Every draft is checked against the way you already write, so nothing reads generic."},
        {"title": "Review once", "body": "Approve everything in one place and schedule it for the week."},
        {"title": "The takeaway", "body": "Fewer decisions per post beats more discipline."},
    ],
}


def _slides(content=FIXTURE):
    return [SlideText(s["title"], s.get("body", "")) for s in content["slides"]]


def _inflated(pdf: bytes) -> bytes:
    """The file with every Flate stream inflated (pydyf packs objects into
    compressed object streams), so page objects can be counted."""
    out = [pdf]
    for match in re.finditer(rb"stream\r?\n", pdf):
        start = match.end()
        end = pdf.find(b"endstream", start)
        try:
            out.append(zlib.decompress(pdf[start:end].rstrip(b"\r\n")))
        except zlib.error:
            continue
    return b"\n".join(out)


def _page_count(pdf: bytes) -> int:
    return len(re.findall(rb"/Type\s*/Page(?![s\w])", _inflated(pdf)))


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------

def test_renders_a_valid_pdf_from_fixture_content():
    rendered = render_document_pdf(FIXTURE["title"], _slides())
    pdf = rendered.pdf
    assert pdf.startswith(b"%PDF-1.7")
    assert pdf.rstrip().endswith(b"%%EOF")
    assert b"startxref" in pdf and b"xref" in pdf
    # One cover page plus one page per slide.
    assert rendered.page_count == 1 + len(FIXTURE["slides"])
    assert _page_count(pdf) == rendered.page_count
    inflated = _inflated(pdf)
    assert re.search(rb"/Count\s*%d\b" % rendered.page_count, inflated)
    # The bundled font is embedded (subset), so every machine renders the same.
    assert b"/FontFile2" in inflated and b"/Identity-H" in inflated and b"/ToUnicode" in inflated
    assert len(pdf) <= LINKEDIN_DOCUMENT_MAX_BYTES
    assert rendered.replaced_characters == 0


def test_render_is_deterministic():
    first = render_document_pdf(FIXTURE["title"], _slides())
    second = render_document_pdf(FIXTURE["title"], _slides())
    assert first.pdf == second.pdf
    assert first.sha256 == second.sha256


def test_linkedin_document_limits_are_named_constants():
    assert LINKEDIN_DOCUMENT_MAX_BYTES == 100_000_000
    assert LINKEDIN_DOCUMENT_MAX_PAGES == 300
    assert "pdf" in LINKEDIN_DOCUMENT_FILE_TYPES
    assert document_page_limit() == min(DOCUMENT_MAX_RENDERED_PAGES, LINKEDIN_DOCUMENT_MAX_PAGES)


def test_wrapped_lines_never_exceed_the_text_width():
    font = document_pdf._font()
    _, _, width, _ = document_pdf._inner_box()
    long_word = "Supercalifragilisticexpialidocious" * 4
    text = f"Short words then {long_word} and more words to wrap across several lines."
    lines = wrap_text(text, 19.0, width, font)
    assert len(lines) > 1
    for line in lines:
        assert font.width(line, 19.0) <= width + 1e-6
    # Nothing is dropped by wrapping.
    assert "".join(lines).replace(" ", "") == text.replace(" ", "")


def test_overlong_slide_shrinks_then_continues_on_next_page():
    _, _, _, height = document_pdf._inner_box()
    body = "This sentence is part of a very long slide body. " * 60
    pages, _ = layout_pages("Deck", [SlideText("A heading", body)])
    # Cover plus at least two continuation pages, at the floor sizes.
    assert len(pages) >= 3
    for page in pages[1:]:
        assert page.body_size == document_pdf.BODY_SIZES[1]
        used = (
            document_pdf._title_height(page.title_lines, page.title_size)
            + 2 * document_pdf.HEADING_GAP
            + document_pdf.HIGHLIGHT_BAR[1]
            + document_pdf._block_height(page.body_lines, page.body_size)
        )
        assert used <= height + 1e-6
        # Continued pages are top aligned so the repeated heading never moves.
        assert page.continued is True
        assert document_pdf.block_top(page) == document_pdf._inner_box()[1]
    assert [p.label for p in pages] == [f"{i:02d} / {len(pages):02d}" for i in range(1, len(pages) + 1)]


def test_short_slide_keeps_the_large_type():
    pages, _ = layout_pages("Deck", [SlideText("Short", "One line.")])
    assert pages[1].title_size == document_pdf.SLIDE_TITLE_SIZES[0]
    assert pages[1].body_size == document_pdf.BODY_SIZES[0]


def test_page_cap_fails_plainly():
    slides = [SlideText(f"Slide {i}", "x " * 2000) for i in range(10)]
    with pytest.raises(DocumentRenderError) as exc:
        render_document_pdf("Deck", slides)
    message = str(exc.value)
    assert "page limit" in message
    assert "—" not in message and "--" not in message


def test_missing_title_or_slides_fail_plainly():
    with pytest.raises(DocumentRenderError):
        render_document_pdf("   ", _slides())
    with pytest.raises(DocumentRenderError):
        render_document_pdf("Deck", [])


def test_unsupported_glyphs_become_question_marks_and_are_counted():
    text, replaced = clean_text("Café Привет 中文 ’quote’​")
    # Latin accents and Cyrillic are in the font; the two CJK characters are not.
    assert text.startswith("Café Привет ??")
    assert replaced == 2
    assert "​" not in text  # zero-width characters draw nothing
    rendered = render_document_pdf("Deck 中", [SlideText("Heading", "Body \U0001F600")])
    assert rendered.replaced_characters == 2
    assert rendered.pdf.startswith(b"%PDF-")


def test_fixed_renderer_text_has_no_dash_forms():
    pages, _ = layout_pages(FIXTURE["title"], _slides())
    for page in pages:
        assert "—" not in page.label and "--" not in page.label


def test_content_fingerprint_tracks_slides_not_post_text():
    base = content_fingerprint(FIXTURE)
    assert content_fingerprint({**FIXTURE, "text": "Other post text"}) == base
    changed = {**FIXTURE, "slides": FIXTURE["slides"][:-1]}
    assert content_fingerprint(changed) != base


# ---------------------------------------------------------------------------
# Content schema and validation
# ---------------------------------------------------------------------------

def test_document_schema_registered_and_strict():
    out = validate_content(PostFormat.document, FIXTURE)
    assert out["title"] == FIXTURE["title"]
    assert len(out["slides"]) == 5
    with pytest.raises(Exception):
        validate_content(PostFormat.document, {**FIXTURE, "pdf_url": "x"})
    with pytest.raises(Exception):
        validate_content(PostFormat.document, {**FIXTURE, "slides": []})
    with pytest.raises(Exception):
        validate_content(PostFormat.document, {**FIXTURE, "title": "  "})
    assert DocumentContent.model_validate({"title": "T", "slides": [{"title": "S"}]}).text == ""


def test_validate_post_document_rules():
    from app.services.pre_publish_validation import validate_post

    assert validate_post("linkedin", "document", FIXTURE) == []
    bad = {
        "title": "T" * 121,
        "text": "",
        "slides": [{"title": "H" * 91, "body": "B" * 501}] + [{"title": "S", "body": ""}] * 10,
    }
    messages = validate_post("linkedin", "document", bad)
    assert "The document title is over the 120 character limit." in messages
    assert "A LinkedIn Document needs between 1 and 10 slides." in messages
    assert "The heading of slide 1 is over the 90 character limit." in messages
    assert "The text of slide 1 is over the 500 character limit." in messages
    for message in messages:
        assert "—" not in message and "--" not in message and "!" not in message


# ---------------------------------------------------------------------------
# Selectable, not publishable (28.10 adds the publisher)
# ---------------------------------------------------------------------------

def test_document_selectable_and_publishable_for_linkedin():
    # Story 28.9 shipped Document selectable only; Story 28.10 made it publishable.
    from app.services.post_formats import (
        available_formats,
        format_not_publishable_message,
        is_format_publishable,
        is_format_valid,
        unpublishable_formats,
    )

    assert PostFormat.document in available_formats("linkedin")
    assert is_format_valid("linkedin", "document")
    assert not is_format_valid("x", "document")
    assert is_format_publishable("linkedin", "document") is True
    assert unpublishable_formats("linkedin") == []
    # The message helper still words the gate for any future unpublished format.
    assert format_not_publishable_message("linkedin", "document") == (
        "LinkedIn Document publishing is not available yet."
    )


# ---------------------------------------------------------------------------
# Drafting prompt and parser (Anthropic and Gemini share both)
# ---------------------------------------------------------------------------

def test_document_prompt_has_limits_and_no_dash_forms():
    from app.integrations.generation_prompts import build_document_prompt

    prompt = build_document_prompt({"tone": ["direct"]}, "My brain dump", "")
    assert "My brain dump" in prompt
    assert "between 3 and 10 slides" in prompt
    assert "—" not in prompt and "--" not in prompt


def test_parse_document_draft_cleans_and_validates():
    from app.integrations.generation_prompts import parse_document_draft

    raw = (
        '{"title": "Deck — title", "text": "Intro -- text", '
        '"slides": [{"title": "One", "body": "A"}, {"title": "", "body": "dropped"}, "junk"]}'
    )
    out = parse_document_draft(raw, "generate_document")
    assert out == {"title": "Deck ,  title", "text": "Intro ,  text", "slides": [{"title": "One", "body": "A"}]}
    with pytest.raises(ValueError):
        parse_document_draft("not json", "generate_document")
    with pytest.raises(ValueError):
        parse_document_draft('{"title": "T", "slides": []}', "generate_document")


@pytest.mark.asyncio
@pytest.mark.parametrize("module", ["anthropic_client", "gemini"])
async def test_generate_document_provider_parity(module):
    import importlib

    mod = importlib.import_module(f"app.integrations.{module}")
    payload = '{"title": "Deck", "text": "Post", "slides": [{"title": "S1", "body": "B1"}]}'
    if module == "anthropic_client":
        with patch.object(mod, "_call", AsyncMock(return_value=payload)):
            out = await mod.generate_document("dump", None)
    else:
        response = SimpleNamespace(text=payload)
        client = MagicMock()
        client.aio.models.generate_content = AsyncMock(return_value=response)
        with patch.object(mod, "_client", client):
            out = await mod.generate_document("dump", None)
    assert out == {"title": "Deck", "text": "Post", "slides": [{"title": "S1", "body": "B1"}]}


# ---------------------------------------------------------------------------
# Render and store service
# ---------------------------------------------------------------------------

def _doc_leg(content=None, meta=None, media_refs=None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        platform="linkedin",
        post_format=PostFormat.document,
        content=content if content is not None else dict(FIXTURE),
        meta=meta if meta is not None else {"document_render": {"status": "pending"}},
        media_refs=media_refs if media_refs is not None else [],
        status="pending",
    )


@pytest.mark.asyncio
async def test_render_document_leg_stores_pdf_and_references_it():
    from app.services import document_render as dr

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4())
    old_id = str(uuid.uuid4())
    leg = _doc_leg(media_refs=[old_id])
    item = SimpleNamespace(id=uuid.uuid4())
    db = MagicMock()
    db.add = MagicMock()
    with patch.object(dr, "lock_document_leg", AsyncMock(return_value=leg)), \
            patch.object(dr, "lock_campaign_media", AsyncMock()), \
            patch.object(dr, "create_media_item", AsyncMock(return_value=item)) as create, \
            patch.object(dr, "drop_document_items", AsyncMock()) as drop, \
            patch.object(dr.supabase_storage, "upload_public_bytes",
                         AsyncMock(return_value="https://cdn.example/doc.pdf")) as upload:
        ok = await dr.render_document_leg(db, campaign, leg)

    assert ok is True
    bucket, path, data = upload.await_args.args
    assert bucket == "campaign-documents"
    assert path.startswith(f"{campaign.id}/{leg.id}-") and path.endswith(".pdf")
    assert data.startswith(b"%PDF-")
    kwargs = create.await_args.kwargs
    assert kwargs["media_type"] == "document"
    assert kwargs["meta"]["mime_type"] == "application/pdf"
    assert kwargs["meta"]["page_count"] == 6
    assert leg.media_refs == [str(item.id)]
    state = leg.meta["document_render"]
    assert state["status"] == "ready"
    assert state["media_item_id"] == str(item.id)
    assert state["url"] == "https://cdn.example/doc.pdf"
    assert state["page_count"] == 6 and state["slide_count"] == 5
    assert state["content_hash"] == content_fingerprint(FIXTURE)
    assert drop.await_args.args == (db, campaign.id, [old_id])
    assert drop.await_args.kwargs["keep_paths"] == {path}


@pytest.mark.asyncio
async def test_render_failure_is_recorded_plainly_and_never_raises():
    from app.services import document_render as dr

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4())
    leg = _doc_leg()
    db = MagicMock()
    with patch.object(dr, "lock_document_leg", AsyncMock(return_value=leg)), \
            patch.object(dr.supabase_storage, "upload_public_bytes",
                         AsyncMock(side_effect=RuntimeError("storage down"))):
        ok = await dr.render_document_leg(db, campaign, leg)
    assert ok is False
    assert leg.meta["document_render"]["status"] == "failed"
    assert leg.meta["document_render"]["error"] == dr.RENDER_STORE_MESSAGE

    leg = _doc_leg()
    with patch.object(dr, "lock_document_leg", AsyncMock(return_value=leg)), \
            patch.object(dr, "render_document_pdf", side_effect=DocumentRenderError("Too long, shorten it.")):
        ok = await dr.render_document_leg(db, campaign, leg)
    assert ok is False
    assert leg.meta["document_render"] == {
        "status": "failed", "error": "Too long, shorten it.", "failed_at": leg.meta["document_render"]["failed_at"],
    }


@pytest.mark.asyncio
async def test_render_discarded_when_leg_changed_during_render():
    from app.services import document_render as dr

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4())
    leg = _doc_leg()
    changed = _doc_leg(content={**FIXTURE, "slides": FIXTURE["slides"][:2]})
    with patch.object(dr, "lock_document_leg", AsyncMock(return_value=changed)), \
            patch.object(dr, "lock_campaign_media", AsyncMock()), \
            patch.object(dr, "create_media_item", AsyncMock()) as create, \
            patch.object(dr, "_delete_objects_quietly", AsyncMock()) as delete, \
            patch.object(dr.supabase_storage, "upload_public_bytes", AsyncMock(return_value="https://cdn/x.pdf")):
        ok = await dr.render_document_leg(MagicMock(), campaign, leg)
    assert ok is False
    create.assert_not_awaited()
    delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_delete_campaign_documents_is_best_effort():
    from app.services import document_render as dr

    ids = [uuid.uuid4(), uuid.uuid4()]
    with patch.object(dr.supabase_storage, "delete_prefix",
                      AsyncMock(side_effect=[RuntimeError("boom"), 1])) as delete:
        await dr.delete_campaign_documents(ids)
    assert [c.args for c in delete.await_args_list] == [
        ("campaign-documents", str(ids[0])), ("campaign-documents", str(ids[1])),
    ]
    await dr.delete_campaign_documents(None)  # tolerated


def test_mark_render_pending_keeps_last_good_pdf_facts():
    from app.services.document_render import mark_render_pending, needs_render

    leg = _doc_leg(meta={"document_render": {"status": "ready", "url": "u", "page_count": 3}, "other": 1})
    mark_render_pending(leg)
    assert leg.meta["other"] == 1
    assert leg.meta["document_render"]["status"] == "pending"
    assert leg.meta["document_render"]["previous_url"] == "u"
    assert needs_render(leg) is True
    assert needs_render(_doc_leg(content={})) is False


# ---------------------------------------------------------------------------
# format_generation job path
# ---------------------------------------------------------------------------

def _gen_db(job, campaign, client):
    db = MagicMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()

    async def execute(stmt):
        result = MagicMock()
        s = str(stmt)
        value = None
        if "jobs" in s:
            value = job
        elif "campaigns" in s:
            value = campaign
        elif "clients" in s:
            value = client
        result.scalar_one_or_none = MagicMock(return_value=value)
        return result

    db.execute = AsyncMock(side_effect=execute)
    return db


@pytest.mark.asyncio
@patch("app.services.generation.render_document_leg", new_callable=AsyncMock)
@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_drafts_then_renders_document(mock_llm, mock_list, mock_update, mock_render):
    from app.services.generation import run_format_generation

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), brain_dump="dump")
    client = SimpleNamespace(brand_voice_profile=None, voice_samples=None)
    job = SimpleNamespace(id=uuid.uuid4(), campaign_id=campaign.id, status="pending",
                          started_at=None, completed_at=None, error_details=None)
    leg = _doc_leg(content={})
    drafted = {**FIXTURE, "slides": FIXTURE["slides"] * 3}  # 15 slides, capped to 10

    async def list_posts(db, campaign_id):
        return [leg]

    mock_list.side_effect = list_posts

    async def update(db, **kwargs):
        leg.content = kwargs["content"]
        return 1

    mock_update.side_effect = update
    mock_llm.generate_document = AsyncMock(return_value=drafted)
    mock_render.return_value = True

    await run_format_generation(job.id, _gen_db(job, campaign, client))

    assert mock_update.await_args.kwargs["post_format"] == "document"
    assert len(mock_update.await_args.kwargs["content"]["slides"]) == 10
    mock_render.assert_awaited_once()
    assert job.status == "complete"


@pytest.mark.asyncio
@patch("app.services.generation.render_document_leg", new_callable=AsyncMock)
@patch("app.services.generation.update_campaign_post_content_if_empty", new_callable=AsyncMock)
@patch("app.services.generation.list_campaign_posts_for_campaign")
@patch("app.services.generation._llm")
async def test_run_format_generation_rerenders_without_redrafting(mock_llm, mock_list, mock_update, mock_render):
    from app.services.generation import run_format_generation

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), brain_dump="dump")
    client = SimpleNamespace(brand_voice_profile=None, voice_samples=None, name="Northwind Studio")
    job = SimpleNamespace(id=uuid.uuid4(), campaign_id=campaign.id, status="pending",
                          started_at=None, completed_at=None, error_details=None)
    leg = _doc_leg()  # drafted, render pending
    mock_list.return_value = [leg]
    mock_llm.generate_document = AsyncMock()

    await run_format_generation(job.id, _gen_db(job, campaign, client))

    mock_llm.generate_document.assert_not_awaited()
    mock_update.assert_not_awaited()
    mock_render.assert_awaited_once()
    # The Client name goes to the renderer for the cover and footer.
    assert mock_render.await_args.kwargs["client_name"] == "Northwind Studio"
    assert job.status == "complete"


# ---------------------------------------------------------------------------
# Review-surface state
# ---------------------------------------------------------------------------

def _state_for(leg, job_active):
    from app.routers.campaigns import build_post_format_state
    from app.services.post_formats import available_formats

    return build_post_format_state(
        "linkedin", available_formats("linkedin"), leg,
        job_id=uuid.uuid4() if job_active else None,
    )


def test_state_ready_links_the_pdf_and_flags_stale_slides():
    meta = {"document_render": {
        "status": "ready", "url": "https://cdn/x.pdf", "page_count": 6, "slide_count": 5,
        "content_hash": content_fingerprint(FIXTURE), "replaced_characters": 0,
    }}
    state = _state_for(_doc_leg(meta=meta), job_active=False)
    assert state.document.status == "ready"
    assert state.document.url == "https://cdn/x.pdf"
    assert state.document.stale is False
    assert state.document.stale_message is None  # Story 28.11
    assert state.publish_ready is True  # Story 28.10
    assert "document" in state.publishable_formats

    edited = _doc_leg(content={**FIXTURE, "slides": FIXTURE["slides"][:1]}, meta=meta)
    state = _state_for(edited, job_active=False)
    assert state.document.stale is True
    assert any("changed after the PDF was made" in m for m in state.validation.messages)
    # Story 28.11: the gate reads the stale sentence from the payload; it is the
    # same single-sourced message the validation list carries.
    from app.services.document_render import DOCUMENT_PDF_STALE_MESSAGE
    assert state.document.stale_message == DOCUMENT_PDF_STALE_MESSAGE
    assert DOCUMENT_PDF_STALE_MESSAGE in state.validation.messages


def test_state_pending_without_a_live_job_reads_as_failed_never_stuck():
    leg = _doc_leg()  # render pending
    assert _state_for(leg, job_active=True).document.status == "rendering"
    state = _state_for(leg, job_active=False)
    assert state.document.status == "failed"
    assert state.document.error == "Creating the PDF did not finish. Try again."


def test_state_failed_carries_the_plain_error():
    leg = _doc_leg(meta={"document_render": {"status": "failed", "error": "The PDF could not be created. Try again in a moment."}})
    state = _state_for(leg, job_active=False)
    assert state.document.status == "failed"
    assert state.validation.valid is False


def test_non_document_leg_has_no_document_state():
    leg = SimpleNamespace(platform="linkedin", post_format=PostFormat.feed, content={}, meta={},
                          media_refs=[], status="pending")
    assert _state_for(leg, job_active=False).document is None


# ---------------------------------------------------------------------------
# Glyph fallbacks, storage cleanup, and the routes (review pass)
# ---------------------------------------------------------------------------

def test_fallback_marks_use_plain_stand_ins_when_the_font_lacks_them():
    from app.services.document_pdf import _FALLBACKS

    assert all(len(key) == 1 for key in _FALLBACKS)
    font = document_pdf._font()
    fake = MagicMock(wraps=font)
    fake.has = lambda ch: ch != "\u2019" and font.has(ch)
    text, replaced = clean_text("it\u2019s", fake)
    assert text == "it's"
    assert replaced == 0


@pytest.mark.asyncio
async def test_delete_prefix_continues_past_a_failed_delete_and_stops():
    from app.integrations import supabase_storage as st

    listing = [{"name": "a.pdf", "id": "1"}, {"name": "b.pdf", "id": "2"}, {"name": "folder", "id": None}]
    with patch.object(st.settings, "SUPABASE_URL", "https://s.example"), \
            patch.object(st.settings, "SUPABASE_SERVICE_ROLE_KEY", "k"), \
            patch.object(st, "list_files", AsyncMock(return_value=listing)), \
            patch.object(st, "delete_file", AsyncMock(side_effect=[RuntimeError("boom"), None])) as delete:
        deleted = await st.delete_prefix("campaign-documents", "c1")
    assert deleted == 1
    assert [c.args for c in delete.await_args_list] == [
        ("campaign-documents", "c1/a.pdf"), ("campaign-documents", "c1/b.pdf"),
    ]


def _route_campaign(status="pending_approval"):
    return SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4(), status=status)


def _route_patches(campaign, user_id, rows, job=None, publish_job=None):
    return (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=SimpleNamespace(user_id=user_id))),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=rows)),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=job)),
        patch("app.routers.campaigns.post_format_file_messages", AsyncMock(return_value=[])),
        patch("app.routers.campaigns.get_publish_job_for_campaign", AsyncMock(return_value=publish_job)),
    )


@pytest.mark.asyncio
async def test_regenerate_requires_the_document_format_and_an_editable_campaign():
    from contextlib import ExitStack

    from fastapi import HTTPException

    from app.routers.campaigns import regenerate_campaign_document
    from app.schemas.campaign import RegenerateDocumentRequest

    user_id = uuid.uuid4()
    feed = SimpleNamespace(platform="linkedin", post_format=PostFormat.feed, content={}, meta={},
                           media_refs=[], status="pending")
    for campaign, rows, code in (
        (_route_campaign(), [feed], 422),
        (_route_campaign(status="published"), [_doc_leg()], 409),
    ):
        with ExitStack() as stack:
            for p in _route_patches(campaign, user_id, rows):
                stack.enter_context(p)
            with pytest.raises(HTTPException) as exc:
                await regenerate_campaign_document(
                    campaign_id=campaign.id, platform="linkedin", background_tasks=MagicMock(),
                    body=RegenerateDocumentRequest(redraft=False),
                    current_user={"user_id": str(user_id)}, db=AsyncMock(),
                )
            assert exc.value.status_code == code


@pytest.mark.asyncio
async def test_regenerate_redraft_clears_slides_and_enqueues_a_job():
    from contextlib import ExitStack

    from app.routers.campaigns import regenerate_campaign_document
    from app.schemas.campaign import RegenerateDocumentRequest

    user_id = uuid.uuid4()
    campaign = _route_campaign()
    leg = _doc_leg(meta={"document_render": {"status": "failed", "error": "x"}})
    job = SimpleNamespace(id=uuid.uuid4())
    tasks = MagicMock()
    with ExitStack() as stack:
        for p in _route_patches(campaign, user_id, [leg]):
            stack.enter_context(p)
        stack.enter_context(patch("app.routers.campaigns.lock_document_leg", AsyncMock(return_value=leg)))
        create = stack.enter_context(patch("app.routers.campaigns.create_job", AsyncMock(return_value=job)))
        state = await regenerate_campaign_document(
            campaign_id=campaign.id, platform="linkedin", background_tasks=tasks,
            body=RegenerateDocumentRequest(redraft=True),
            current_user={"user_id": str(user_id)}, db=AsyncMock(),
        )
    assert leg.content == {}
    assert leg.meta["document_render"]["status"] == "pending"
    create.assert_awaited_once()
    tasks.add_task.assert_called_once()
    assert state.job_id == job.id
    assert state.document.status == "rendering"


@pytest.mark.asyncio
async def test_switch_out_of_document_drops_the_pdf_and_clears_refs():
    from contextlib import ExitStack

    from app.routers.campaigns import set_campaign_post_format
    from app.schemas.campaign import SetPostFormatRequest

    user_id = uuid.uuid4()
    campaign = _route_campaign()
    pdf_id = str(uuid.uuid4())
    leg = _doc_leg(media_refs=[pdf_id], meta={"document_render": {"status": "ready"}})
    switched = SimpleNamespace(platform="linkedin", post_format=PostFormat.multi_image, content={},
                               meta=dict(leg.meta), media_refs=[pdf_id], status="pending")
    with ExitStack() as stack:
        for p in _route_patches(campaign, user_id, [leg]):
            stack.enter_context(p)
        stack.enter_context(patch("app.routers.campaigns.get_connections_for_client",
                                  AsyncMock(return_value=[SimpleNamespace(platform="linkedin")])))
        stack.enter_context(patch("app.routers.campaigns.set_post_format", AsyncMock(return_value=switched)))
        stack.enter_context(patch("app.routers.campaigns.resolve_platform_text", MagicMock(return_value="Post")))
        drop = stack.enter_context(patch("app.routers.campaigns.drop_document_items", AsyncMock()))
        db = AsyncMock()
        db.add = MagicMock()
        state = await set_campaign_post_format(
            campaign_id=campaign.id, platform="linkedin", body=SetPostFormatRequest(post_format="multi_image"),
            background_tasks=MagicMock(), current_user={"user_id": str(user_id)}, db=db,
        )
    drop.assert_awaited_once_with(db, campaign.id, [pdf_id])
    assert switched.media_refs == []
    assert "document_render" not in switched.meta
    # The media seed ran after the reset, so slides match the (empty) refs.
    assert switched.content["slides"] == []
    assert state.document is None


# ---------------------------------------------------------------------------
# Layout polish: vertical rhythm, Client identity, cover, heading weight
# ---------------------------------------------------------------------------

def _drawn_texts(title, slides, **kwargs):
    """Render for real and record every text run: (page, text, x, y, size, resource, faux_bold)."""
    calls = []
    original_draw = document_pdf._draw_text
    original_stream = document_pdf._page_stream
    page_index = {"n": 0}

    def page_stream(page, faces, name):
        page_index["n"] += 1
        return original_stream(page, faces, name)

    def draw(stream, face, text, x, y, size, color, faux_bold=False):
        calls.append((page_index["n"], text, x, y, size, face.resource, faux_bold))
        return original_draw(stream, face, text, x, y, size, color, faux_bold)

    with patch.object(document_pdf, "_draw_text", draw), \
            patch.object(document_pdf, "_page_stream", page_stream):
        rendered = render_document_pdf(title, slides, **kwargs)
    return rendered, calls


def _inner_bottom():
    _, top, _, height = document_pdf._inner_box()
    return top - height


def _footer(calls):
    return [c for c in calls if c[3] == document_pdf.MARGIN and c[4] == document_pdf.FOOTER_SIZE]


def test_short_slide_block_is_placed_with_an_upper_bias():
    pages, _ = layout_pages("Deck", [SlideText("Short", "One line.")])
    page = pages[1]
    _, top, _, height = document_pdf._inner_box()
    block = document_pdf._slide_block_height(page)
    start = document_pdf.block_top(page)
    above = top - start
    below = (start - block) - _inner_bottom()
    # Not pinned to the top, and more room below than above (upper bias).
    assert above > 100
    assert above < below
    assert above == pytest.approx((height - block) * document_pdf.SLIDE_BLOCK_BIAS)


def test_long_single_page_slide_sits_higher_and_never_overflows():
    body = "A sentence that fills the slide body with words. " * 8
    pages, _ = layout_pages("Deck", [SlideText("A heading", body)])
    assert len(pages) == 2 and pages[1].continued is False
    page = pages[1]
    start = document_pdf.block_top(page)
    short_start = document_pdf.block_top(layout_pages("Deck", [SlideText("A heading", "x")])[0][1])
    # Longer content starts higher than short content; its bottom stays inside the card.
    assert start > short_start
    assert start - document_pdf._slide_block_height(page) >= _inner_bottom() - 1e-6


def test_every_text_line_stays_inside_the_card_for_varied_content():
    slides = [
        SlideText("Short", "One line."),
        SlideText("A much longer heading that needs to wrap across two or three lines of type", "Body."),
        SlideText("Long body", "Words that wrap and wrap again across the card. " * 70),
        SlideText("Привет, мир", "Кириллица и 中文."),
        SlideText("Heading only", ""),
    ]
    _, calls = _drawn_texts("Ship a month of content", slides, client_name="Northwind Studio")
    x, top, width, _ = document_pdf._inner_box()
    font = document_pdf._font()
    footer = _footer(calls)
    for call in calls:
        if call in footer:
            continue
        _, text, tx, ty, size, resource, _ = call
        face = document_pdf._title_font() if resource == "F2" else font
        assert tx >= x - 1e-6
        assert tx + face.width(text, size) <= x + width + 1e-6
        assert _inner_bottom() - 1e-6 <= ty <= top


def test_footer_carries_client_name_and_counter_on_every_page_but_the_cover():
    rendered, calls = _drawn_texts(FIXTURE["title"], _slides(), client_name="  Northwind   Studio ")
    assert rendered.client_name == "Northwind Studio"
    footer = _footer(calls)
    # The cover shows the name once, as its overline: its footer has the counter only.
    assert [c[1] for c in footer if c[0] == 1] == [f"01 / {rendered.page_count:02d}"]
    for n in range(2, rendered.page_count + 1):
        assert [c[1] for c in footer if c[0] == n] == ["Northwind Studio", f"{n:02d} / {rendered.page_count:02d}"]
    # The name starts at the page margin; the counter is right aligned to it.
    font = document_pdf._font()
    for _, text, tx, _, size, _, _ in footer:
        if "/" in text:
            assert tx + font.width(text, size) == pytest.approx(document_pdf.PAGE_WIDTH - document_pdf.MARGIN)
        else:
            assert tx == document_pdf.MARGIN
    # The footer sits under the card's shadow.
    _, card_bottom, _, _ = document_pdf._card_box()
    assert document_pdf.MARGIN + document_pdf.FOOTER_SIZE < card_bottom - document_pdf.SHADOW_OFFSET
    # The cover also carries the name as an overline at the top of the card.
    _, top, _, _ = document_pdf._inner_box()
    overline = [c for c in calls if c[0] == 1 and c[4] == document_pdf.OVERLINE_SIZE]
    assert [c[1] for c in overline] == ["Northwind Studio"]
    assert overline[0][3] == pytest.approx(top - document_pdf.OVERLINE_SIZE)
    assert not [c for c in calls if c[0] > 1 and c[4] == document_pdf.OVERLINE_SIZE]


@pytest.mark.parametrize("name", [None, "", "   ", "東京スタジオ"])
def test_footer_and_overline_omitted_cleanly_without_a_drawable_name(name):
    rendered, calls = _drawn_texts(FIXTURE["title"], _slides(), client_name=name)
    assert rendered.client_name is None
    assert rendered.replaced_characters == 0  # an undrawable name is left off, never counted
    footer = [c[1] for c in _footer(calls)]
    assert footer == [f"{n:02d} / {rendered.page_count:02d}" for n in range(1, rendered.page_count + 1)]
    assert not [c for c in calls if c[4] == document_pdf.OVERLINE_SIZE]


def test_long_client_name_is_shortened_to_fit_beside_the_counter():
    name = "The Exceptionally Long Named Consulting and Advisory Partnership of Northern Europe Limited"
    rendered, calls = _drawn_texts("Deck", [SlideText("One", "Two")], client_name=name)
    assert rendered.client_name == name
    font = document_pdf._font()
    for n in range(2, rendered.page_count + 1):
        drawn_name, counter = [c for c in _footer(calls) if c[0] == n]
        assert drawn_name[1].endswith("…") and drawn_name[1] != name
        name_end = drawn_name[2] + font.width(drawn_name[1], drawn_name[4])
        assert name_end + document_pdf.FOOTER_NAME_GAP <= counter[2] + 1e-6
    _, _, width, _ = document_pdf._inner_box()
    overline = [c for c in calls if c[4] == document_pdf.OVERLINE_SIZE][0]
    assert font.width(overline[1], overline[4]) <= width + 1e-6
    assert document_pdf.fit_line("Short", 10, 500) == "Short"


def test_client_name_never_changes_wrapping_or_pagination():
    plain, _ = layout_pages(FIXTURE["title"], _slides())
    named = render_document_pdf(FIXTURE["title"], _slides(), client_name="Northwind Studio")
    unnamed = render_document_pdf(FIXTURE["title"], _slides())
    assert named.page_count == unnamed.page_count == len(plain)
    assert named.pdf != unnamed.pdf


def test_render_with_client_name_is_deterministic():
    first = render_document_pdf(FIXTURE["title"], _slides(), client_name="Northwind Studio")
    second = render_document_pdf(FIXTURE["title"], _slides(), client_name="Northwind Studio")
    assert first.pdf == second.pdf and first.sha256 == second.sha256


def test_cover_title_sits_low_under_the_overline_room():
    pages, _ = layout_pages(FIXTURE["title"], _slides())
    cover = pages[0]
    _, top, _, height = document_pdf._inner_box()
    start = document_pdf.block_top(cover)
    assert cover.cover and cover.title_size == document_pdf.COVER_TITLE_SIZES[0]
    assert start <= top - document_pdf._overline_room()
    # The title block sits low: more free space above it than below it, and
    # the bar stays inside the card.
    end = start - document_pdf._cover_block_height(cover)
    assert (top - document_pdf._overline_room()) - start > end - _inner_bottom()
    assert end >= _inner_bottom() - 1e-6


def test_headings_use_the_semibold_face_when_it_can_draw_them():
    from app.services.document_pdf import REGULAR, SEMIBOLD, title_face

    assert title_face("Ship a month of content") == SEMIBOLD
    assert title_face("Zażółć gęślą jaźń") == SEMIBOLD  # Latin Extended
    assert title_face("Привет") == REGULAR  # Cyrillic: Regular with a faux bold stroke
    rendered, calls = _drawn_texts("Deck", [SlideText("Привет", "Тело"), SlideText("Latin", "Body")])
    headings = {c[1]: (c[5], c[6]) for c in calls if c[4] >= document_pdf.SLIDE_TITLE_SIZES[1]}
    assert headings["Deck"] == ("F2", False)
    assert headings["Latin"] == ("F2", False)
    assert headings["Привет"] == ("F1", True)
    bodies = {c[1]: (c[5], c[6]) for c in calls if c[4] == document_pdf.BODY_SIZES[0]}
    assert bodies == {"Тело": ("F1", False), "Body": ("F1", False)}
    inflated = _inflated(rendered.pdf)
    assert b"Geist-SemiBold" in inflated and b"Geist-Regular" in inflated
    # Headings all outside the SemiBold face: only Regular is embedded.
    only_regular = render_document_pdf("Привет", [SlideText("Мир", "Тело")])
    assert b"Geist-SemiBold" not in _inflated(only_regular.pdf)


def test_bundled_fonts_carry_the_open_font_licence():
    from fontTools.ttLib import TTFont

    for path in (document_pdf.FONT_PATH, document_pdf.TITLE_FONT_PATH):
        name = TTFont(str(path))["name"]
        assert "Geist Project Authors" in name.getDebugName(0)
        assert "Open Font License" in (name.getDebugName(13) or "")
    assert "Geist-SemiBold.ttf" in (document_pdf.FONT_DIR / "OFL.txt").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_render_records_the_drawn_client_name_and_keeps_the_content_hash():
    from app.services import document_render as dr

    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4())
    leg = _doc_leg()
    item = SimpleNamespace(id=uuid.uuid4())
    with patch.object(dr, "lock_document_leg", AsyncMock(return_value=leg)), \
            patch.object(dr, "lock_campaign_media", AsyncMock()), \
            patch.object(dr, "create_media_item", AsyncMock(return_value=item)), \
            patch.object(dr, "drop_document_items", AsyncMock()), \
            patch.object(dr.supabase_storage, "upload_public_bytes", AsyncMock(return_value="https://cdn/d.pdf")):
        ok = await dr.render_document_leg(MagicMock(), campaign, leg, client_name="Northwind Studio")
    assert ok is True
    state = leg.meta["document_render"]
    assert state["client_name"] == "Northwind Studio"
    # content_hash covers content only: a layout change or a Client rename
    # never makes a rendered PDF stale.
    assert state["content_hash"] == content_fingerprint(FIXTURE)
    assert dr.document_publish_blocker(leg) is None


def test_pdf_rendered_before_the_layout_polish_still_publishes():
    """A stored Story 28.9 render (no client_name key) stays current and publishable."""
    from app.services.document_render import document_publish_blocker

    item_id = str(uuid.uuid4())
    meta = {"document_render": {
        "status": "ready", "media_item_id": item_id, "url": "https://cdn/old.pdf",
        "content_hash": content_fingerprint(FIXTURE), "page_count": 6, "slide_count": 5,
    }}
    leg = _doc_leg(meta=meta, media_refs=[item_id])
    assert document_publish_blocker(leg) is None
    state = _state_for(leg, job_active=False)
    assert state.document.stale is False
    assert state.document.client_name is None

    meta["document_render"]["client_name"] = "Northwind Studio"
    named = _state_for(_doc_leg(meta=meta, media_refs=[item_id]), job_active=False)
    assert named.document.client_name == "Northwind Studio"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "meta,publish_job",
    [
        ({"publish_progress": [{"step": "li_document_upload_abc", "ref": "urn:li:document:D1", "done_at": "x"}]}, None),
        ({"publish_claim": {"token": "t", "expires_at": 9_999_999_999, "claimed_at": "x"}}, None),
        ({"publish_attempt": {"step": "li_document_post_abc", "started_at": "x"}}, None),
        ({}, SimpleNamespace(status="in_progress")),
        ({}, SimpleNamespace(status="pending")),
    ],
    ids=["upload-recorded", "claim-held", "attempt-marker", "job-running", "job-queued"],
)
async def test_regenerate_is_refused_while_a_publish_is_in_flight(meta, publish_job):
    """FN-6: the PDF a publish is uploading or posting cannot be replaced."""
    from contextlib import ExitStack

    from fastapi import HTTPException

    from app.routers.campaigns import regenerate_campaign_document
    from app.schemas.campaign import RegenerateDocumentRequest
    from app.services.document_render import DOCUMENT_PUBLISH_IN_FLIGHT_MESSAGE

    user_id = uuid.uuid4()
    campaign = _route_campaign(status="approved")
    leg = _doc_leg(meta={"document_render": {"status": "ready"}, **meta})
    with ExitStack() as stack:
        for p in _route_patches(campaign, user_id, [leg], publish_job=publish_job):
            stack.enter_context(p)
        stack.enter_context(patch("app.routers.campaigns.lock_document_leg", AsyncMock(return_value=leg)))
        create = stack.enter_context(patch("app.routers.campaigns.create_job", AsyncMock()))
        with pytest.raises(HTTPException) as exc:
            await regenerate_campaign_document(
                campaign_id=campaign.id, platform="linkedin", background_tasks=MagicMock(),
                body=RegenerateDocumentRequest(redraft=False),
                current_user={"user_id": str(user_id)}, db=AsyncMock(),
            )
    assert exc.value.status_code == 409
    assert exc.value.detail["error"]["message"] == DOCUMENT_PUBLISH_IN_FLIGHT_MESSAGE
    assert leg.meta["document_render"]["status"] == "ready"
    create.assert_not_awaited()


def test_publish_in_flight_ignores_an_expired_claim():
    from app.services.document_render import document_publish_in_flight

    leg = SimpleNamespace(meta={"publish_claim": {"token": "t", "expires_at": 100.0}})
    assert document_publish_in_flight(leg, now_epoch=200.0) is False
    assert document_publish_in_flight(leg, now_epoch=50.0) is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,meta",
    [
        ("published", {}),
        ("pending", {"publish_progress": [{"step": "li_document_ready_abc", "ref": "urn:li:document:D1"}]}),
    ],
    ids=["published", "publishing"],
)
async def test_reference_render_never_repoints_a_published_or_publishing_leg(status, meta):
    """FN-6: a render finishing during a publish leaves the leg and its PDF alone."""
    from app.services import document_render as dr

    leg = _doc_leg(meta={"document_render": {"status": "ready", "url": "https://s/old.pdf"}, **meta},
                   media_refs=["old-id"])
    leg.status = status
    campaign = SimpleNamespace(id=uuid.uuid4(), client_id=uuid.uuid4())
    with patch.object(dr, "lock_campaign_media", AsyncMock()), \
            patch.object(dr, "lock_document_leg", AsyncMock(return_value=leg)), \
            patch.object(dr, "create_media_item", AsyncMock()) as create, \
            patch.object(dr, "_delete_objects_quietly", AsyncMock()) as delete:
        written = await dr._reference_render(
            AsyncMock(), campaign, "linkedin", MagicMock(), MagicMock(), "fp", "https://s/new.pdf", "c/new.pdf"
        )
    assert written is False
    create.assert_not_awaited()
    delete.assert_awaited_once_with(["c/new.pdf"])
    assert leg.media_refs == ["old-id"]


def test_review_messages_skip_a_recorded_document_post_like_the_gate():
    """FN-14: once LinkedIn accepted the post, review shows no PDF blocker either."""
    from app.routers.campaigns import _document_messages
    from app.schemas.campaign import DocumentRenderInfo

    stale = DocumentRenderInfo(status="ready", stale=True)
    leg = _doc_leg(meta={"publish_progress": [{"step": "li_document_post_abc", "ref": "urn:li:share:1"}]})
    assert _document_messages(stale, leg) == []
    fresh_leg = _doc_leg(meta={})
    assert _document_messages(stale, fresh_leg) != []
