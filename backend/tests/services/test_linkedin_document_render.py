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
            document_pdf._block_height(page.title_lines, page.title_size)
            + 2 * document_pdf.HEADING_GAP
            + document_pdf.HIGHLIGHT_BAR[1]
            + document_pdf._block_height(page.body_lines, page.body_size)
        )
        assert used <= height + 1e-6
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
    client = SimpleNamespace(brand_voice_profile=None, voice_samples=None)
    job = SimpleNamespace(id=uuid.uuid4(), campaign_id=campaign.id, status="pending",
                          started_at=None, completed_at=None, error_details=None)
    leg = _doc_leg()  # drafted, render pending
    mock_list.return_value = [leg]
    mock_llm.generate_document = AsyncMock()

    await run_format_generation(job.id, _gen_db(job, campaign, client))

    mock_llm.generate_document.assert_not_awaited()
    mock_update.assert_not_awaited()
    mock_render.assert_awaited_once()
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


def _route_patches(campaign, user_id, rows, job=None):
    return (
        patch("app.routers.campaigns.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.routers.campaigns.get_client", AsyncMock(return_value=SimpleNamespace(user_id=user_id))),
        patch("app.routers.campaigns.list_campaign_posts_for_campaign", AsyncMock(return_value=rows)),
        patch("app.routers.campaigns.get_active_format_generation_job", AsyncMock(return_value=job)),
        patch("app.routers.campaigns.post_format_file_messages", AsyncMock(return_value=[])),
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
