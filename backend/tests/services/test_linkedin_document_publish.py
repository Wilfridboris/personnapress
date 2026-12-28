"""Tests for Story 28.10: upload and publish a LinkedIn Document post.

Covers the thin Documents API calls (``upload_document``, ``get_document_status``,
``create_document_post``), the registered ``(linkedin, document)`` step and its
three actions (PDF load checks, bounded readiness wait), the shared
``document_publish_blocker`` rule at the publish gate, on the review state, and
in the publisher, the publisher end to end through the real engine (only
repository writers, storage, and LinkedIn HTTP calls are mocked) for member and
organization authors, retry and discard behavior, and dispatcher routing in
both chains. No live API calls.
"""
import hashlib
import json
import uuid
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.integrations.linkedin_version import LINKEDIN_API_VERSION
from app.core.exceptions import PlatformError
from app.db.repositories.models import CampaignPost, CampaignPostStatus, PostFormat
from app.services.document_pdf import content_fingerprint


VALID_DOC = {
    "title": "Five planning habits",
    "text": "What we learned (the hard way) about #planning.",
    "slides": [
        {"title": "Start with the outcome", "body": "Name the result first."},
        {"title": "Review weekly", "body": "Fifteen minutes is enough."},
    ],
}
PDF_BYTES = b"%PDF-1.7\n1 0 obj << /Type /Pages /Count 2 >> endobj\n<< /Type /Page >>\n<< /Type /Page >>\n%%EOF"
PDF_SHA = hashlib.sha256(PDF_BYTES).hexdigest()
MEMBER_CREDS = {"access_token": "secret-token", "target": "personal"}
ORG_CREDS = {"access_token": "secret-token", "target": "organization", "org_id": "9001", "org_name": "Press"}


def _render_state(item_id, content, **overrides):
    state = {
        "status": "ready",
        "media_item_id": str(item_id),
        "url": "https://cdn.example/doc.pdf",
        "page_count": 3,
        "slide_count": 2,
        "byte_size": len(PDF_BYTES),
        "sha256": PDF_SHA,
        "content_hash": content_fingerprint(content),
    }
    state.update(overrides)
    return state


def _leg(content=None, *, meta=None, status=CampaignPostStatus.pending, platform="linkedin", item_id=None,
         render=None, refs=None):
    content = dict(VALID_DOC if content is None else content)
    item_id = item_id or uuid.uuid4()
    leg_meta = {"document_render": render if render is not None else _render_state(item_id, content)}
    leg_meta.update(meta or {})
    return CampaignPost(
        campaign_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        platform=platform,
        post_format=PostFormat.document,
        media_refs=[str(item_id)] if refs is None else refs,
        content=content,
        status=status,
        meta=leg_meta,
    )


def _item(leg, *, media_type="document", sha=PDF_SHA, storage_path="c/leg-abc.pdf"):
    return SimpleNamespace(
        id=uuid.UUID(str(leg.media_refs[0])),
        url="https://cdn.example/doc.pdf",
        media_type=media_type,
        meta={"storage_path": storage_path, "sha256": sha, "mime_type": "application/pdf"},
    )


def _campaign():
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.status = "approved"
    c.image_url = None
    c.linkedin_post = "Legacy LinkedIn text"
    c.blog_html = ""
    return c


class _Repo:
    def __init__(self, leg):
        self.leg = leg
        self.progress_writes = []
        self.upserts = []
        self.failures = []

    async def get_campaign_post(self, db, campaign_id, platform, post_format, for_update=False):
        if self.leg is None:
            return None
        return self.leg if (platform, post_format) == ("linkedin", "document") else None

    async def set_publish_progress(self, db, **kwargs):
        self.progress_writes.append([dict(r) for r in kwargs["progress"]])
        self.leg.meta = {**(self.leg.meta or {}), "publish_progress": list(kwargs["progress"])}

    async def upsert_campaign_post(self, db, **kwargs):
        self.upserts.append(kwargs)

    async def set_publish_failure(self, db, **kwargs):
        self.failures.append(kwargs)


def _mocks(post="urn:li:share:88", statuses=("AVAILABLE",)):
    return {
        "upload_document": AsyncMock(return_value="urn:li:document:D1"),
        "get_document_status": AsyncMock(side_effect=list(statuses)),
        "create_document_post": AsyncMock(return_value=post),
        "author": AsyncMock(return_value="person-42"),
        "download_file": AsyncMock(return_value=PDF_BYTES),
        "create_ugc_post": AsyncMock(),
        "sleep": AsyncMock(),
    }


async def _run(leg, mocks, *, creds=None, repo=None, snapshot=None, items=None):
    from app.services.publishing import _publish_linkedin_document

    repo = repo or _Repo(leg)
    found = [_item(leg)] if items is None and leg is not None else (items or [])
    with ExitStack() as stack:
        for p in (
            patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=repo.get_campaign_post)),
            patch("app.services.publishing.set_publish_progress", AsyncMock(side_effect=repo.set_publish_progress)),
            patch("app.services.publishing.upsert_campaign_post", AsyncMock(side_effect=repo.upsert_campaign_post)),
            patch("app.services.publishing.set_publish_failure", AsyncMock(side_effect=repo.set_publish_failure)),
            patch("app.services.publishing.clear_publish_failure", AsyncMock()),
            patch("app.services.publishing.get_media_items_by_ids", AsyncMock(return_value=found)),
            patch("app.integrations.linkedin._get_linkedin_author_urn", mocks["author"]),
            patch("app.services.publishing.httpx.AsyncClient", MagicMock()),
            patch("app.integrations.supabase_storage.download_file", mocks["download_file"]),
            patch("app.services.publish_dispatch.asyncio.sleep", mocks["sleep"]),
        ):
            stack.enter_context(p)
        for name in ("upload_document", "get_document_status", "create_document_post", "create_ugc_post"):
            stack.enter_context(patch(f"app.integrations.linkedin.{name}", mocks[name]))
        result = await _publish_linkedin_document(
            AsyncMock(), _campaign(), dict(creds or MEMBER_CREDS), snapshot or leg
        )
    return result, repo


# ---------------------------------------------------------------------------
# Thin LinkedIn calls
# ---------------------------------------------------------------------------

class _FakeClient:
    calls: list = []
    responses: list = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def _next(self, method, url, headers, body):
        _FakeClient.calls.append((method, url, headers, body))
        return _FakeClient.responses.pop(0)

    async def post(self, url, headers=None, json=None, **kwargs):
        return self._next("POST", url, headers, json)

    async def put(self, url, content=None, headers=None, **kwargs):
        return self._next("PUT", url, headers, content)

    async def get(self, url, headers=None, **kwargs):
        return self._next("GET", url, headers, None)


def _response(status, *, headers=None, body=None):
    return httpx.Response(status, headers=headers or {}, json=body, request=httpx.Request("POST", "https://li"))


async def test_upload_document_initializes_then_puts_the_pdf():
    from app.integrations import linkedin

    _FakeClient.calls = []
    _FakeClient.responses = [
        _response(200, body={"value": {"uploadUrl": "https://www.linkedin.com/dms-uploads/x", "document": "urn:li:document:D9"}}),
        _response(201),
    ]
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        urn = await linkedin.upload_document("tok", "urn:li:organization:9", PDF_BYTES)
    assert urn == "urn:li:document:D9"
    (m1, url1, h1, body1), (m2, url2, h2, body2) = _FakeClient.calls
    assert (m1, url1) == ("POST", "https://api.linkedin.com/rest/documents?action=initializeUpload")
    assert body1 == {"initializeUploadRequest": {"owner": "urn:li:organization:9"}}
    assert h1["LinkedIn-Version"] == LINKEDIN_API_VERSION and h1["X-Restli-Protocol-Version"] == "2.0.0"
    assert (m2, url2, body2) == ("PUT", "https://www.linkedin.com/dms-uploads/x", PDF_BYTES)
    assert h2["Content-Type"] == "application/pdf"


async def test_upload_document_errors():
    from app.integrations import linkedin

    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        _FakeClient.responses = [_response(401)]
        with pytest.raises(PlatformError) as exc:
            await linkedin.upload_document("tok", "urn:li:person:1", PDF_BYTES)
        assert exc.value.status_code == 401 and "Reconnect" in exc.value.message

        _FakeClient.responses = [_response(403, body={"message": "Accessing this document resource is forbidden."})]
        with pytest.raises(PlatformError) as exc:
            await linkedin.upload_document("tok", "urn:li:organization:1", PDF_BYTES)
        assert exc.value.status_code == 403

        _FakeClient.responses = [_response(200, body={"value": {}})]
        with pytest.raises(PlatformError):
            await linkedin.upload_document("tok", "urn:li:person:1", PDF_BYTES)

        _FakeClient.responses = [
            _response(200, body={"value": {"uploadUrl": "https://www.linkedin.com/dms-uploads/u", "document": "urn:li:document:D"}}),
            _response(500),
        ]
        with pytest.raises(PlatformError) as exc:
            await linkedin.upload_document("tok", "urn:li:person:1", PDF_BYTES)
        assert exc.value.status_code == 500


async def test_get_document_status_encodes_the_urn_and_reads_status():
    from app.integrations import linkedin

    _FakeClient.calls = []
    _FakeClient.responses = [_response(200, body={"status": "PROCESSING", "id": "urn:li:document:D1"})]
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        status = await linkedin.get_document_status("tok", "urn:li:document:D1")
    assert status == "PROCESSING"
    assert _FakeClient.calls[0][1] == "https://api.linkedin.com/rest/documents/urn%3Ali%3Adocument%3AD1"

    _FakeClient.responses = [_response(404, body={"message": "Could not find entity"})]
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        with pytest.raises(PlatformError) as exc:
            await linkedin.get_document_status("tok", "urn:li:document:D1")
    assert exc.value.status_code == 404


async def test_create_document_post_sends_media_title_and_escaped_commentary():
    from app.integrations import linkedin

    _FakeClient.calls = []
    _FakeClient.responses = [_response(201, headers={"x-restli-id": "urn:li:share:7"})]
    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        urn = await linkedin.create_document_post(
            "tok", "urn:li:person:42", "Deck (v2)", "urn:li:document:D1", "Notes (draft) #tag"
        )
    assert urn == "urn:li:share:7"
    _m, url, _h, body = _FakeClient.calls[0]
    assert url == "https://api.linkedin.com/rest/posts"
    assert body["content"] == {"media": {"title": "Deck (v2)", "id": "urn:li:document:D1"}}
    assert body["commentary"] == "Notes \\(draft\\) \\#tag"
    assert body["lifecycleState"] == "PUBLISHED"
    assert "adContext" not in body


# ---------------------------------------------------------------------------
# Step
# ---------------------------------------------------------------------------

async def test_step_is_registered_and_dispatches_each_action():
    from app.services.publish_dispatch import PublishStepResult, resolve_step

    step = resolve_step("linkedin", PostFormat.document)
    with (
        patch("app.integrations.supabase_storage.download_file", AsyncMock(return_value=PDF_BYTES)) as dl,
        patch("app.integrations.linkedin.upload_document", AsyncMock(return_value="urn:li:document:D1")) as up,
        patch("app.integrations.linkedin.get_document_status", AsyncMock(return_value="AVAILABLE")),
        patch("app.integrations.linkedin.create_document_post", AsyncMock(return_value="urn:li:share:3")) as post,
    ):
        uploaded = await step(action="upload", access_token="tok", owner="urn:li:person:1",
                              storage_path="c/x.pdf", sha256=PDF_SHA)
        ready = await step(action="await_ready", access_token="tok", document_urn="urn:li:document:D1")
        posted = await step(action="post", access_token="tok", author="urn:li:person:1", title="T",
                            commentary="C", document_urn="urn:li:document:D1")
    assert uploaded == PublishStepResult(ref="urn:li:document:D1", extra={"byte_size": len(PDF_BYTES)})
    dl.assert_awaited_once_with("campaign-documents", "c/x.pdf")
    up.assert_awaited_once_with("tok", "urn:li:person:1", PDF_BYTES)
    assert ready.ref == "urn:li:document:D1" and ready.extra == {"status": "AVAILABLE"}
    assert posted.ref == "urn:li:share:3"
    post.assert_awaited_once_with("tok", "urn:li:person:1", "T", "urn:li:document:D1", "C")
    with pytest.raises(ValueError):
        await step(action="post", access_token="tok", author="a", title="", document_urn="d")
    with pytest.raises(ValueError):
        await step(action="nope", access_token="tok")


async def test_load_refuses_changed_oversized_and_too_many_pages():
    from app.services import publish_dispatch as pd

    async def load(data, sha=None):
        with patch("app.integrations.supabase_storage.download_file", AsyncMock(return_value=data)):
            return await pd._load_linkedin_document("p.pdf", None, sha or hashlib.sha256(data).hexdigest())

    with pytest.raises(pd.LinkedInDocumentError) as exc:
        await load(PDF_BYTES, sha="0" * 64)
    # Refused before any upload, so there is nothing recorded to discard.
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_CHANGED and not exc.value.discard_upload
    with pytest.raises(pd.LinkedInDocumentError) as exc:
        await load(b"<html>error</html>")
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_CHANGED
    with patch.object(pd, "LINKEDIN_DOCUMENT_MAX_BYTES", 10):
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await load(PDF_BYTES)
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_TOO_LARGE
    with patch.object(pd, "LINKEDIN_DOCUMENT_MAX_PAGES", 1):
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await load(PDF_BYTES)
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_TOO_MANY_PAGES
    with patch("app.integrations.supabase_storage.download_file",
               AsyncMock(side_effect=httpx.ConnectError("down"))):
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await pd._load_linkedin_document("p.pdf", None, PDF_SHA)
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_LOAD_FAILED and not exc.value.discard_upload


def test_page_count_reads_a_real_rendered_pdf():
    from app.services.document_pdf import SlideText, render_document_pdf
    from app.services.publish_dispatch import pdf_page_count

    rendered = render_document_pdf("Title", [SlideText(title="One", body="Body"), SlideText(title="Two", body="")])
    assert pdf_page_count(rendered.pdf) == rendered.page_count == 3
    assert pdf_page_count(PDF_BYTES) == 2


async def test_readiness_wait_is_bounded_and_words_each_outcome():
    from app.services import publish_dispatch as pd

    checks = 1 + pd.LINKEDIN_DOCUMENT_POLL_MAX_WAIT_SECONDS // pd.LINKEDIN_DOCUMENT_POLL_INTERVAL_SECONDS
    status = AsyncMock(return_value="PROCESSING")
    sleep = AsyncMock()
    with patch("app.integrations.linkedin.get_document_status", status), patch.object(pd.asyncio, "sleep", sleep):
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await pd._await_linkedin_document_ready("tok", "urn:li:document:D1")
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_TIMEOUT and not exc.value.discard_upload
    assert status.await_count == checks
    assert sleep.await_count == checks - 1
    sleep.assert_awaited_with(pd.LINKEDIN_DOCUMENT_POLL_INTERVAL_SECONDS)

    with patch("app.integrations.linkedin.get_document_status",
               AsyncMock(side_effect=["WAITING_UPLOAD", "PROCESSING_FAILED"])), patch.object(pd.asyncio, "sleep", AsyncMock()):
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await pd._await_linkedin_document_ready("tok", "urn:li:document:D1")
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_PROCESSING_FAILED_MESSAGE and exc.value.discard_upload


def test_messages_have_no_dashes_or_exclamations():
    from app.services import document_render as dr
    from app.services import publish_dispatch as pd
    from app.services import publishing as pub

    for message in (
        pd.LINKEDIN_DOCUMENT_LOAD_FAILED, pd.LINKEDIN_DOCUMENT_CHANGED, pd.LINKEDIN_DOCUMENT_TOO_LARGE,
        pd.LINKEDIN_DOCUMENT_TOO_MANY_PAGES, pd.LINKEDIN_DOCUMENT_PROCESSING_FAILED_MESSAGE,
        pd.LINKEDIN_DOCUMENT_TIMEOUT, dr.DOCUMENT_PDF_NOT_READY_MESSAGE, dr.DOCUMENT_PDF_MISSING_MESSAGE,
        dr.DOCUMENT_PDF_STALE_MESSAGE, pub._LI_DOCUMENT_UNEXPECTED, pub._LI_DOCUMENT_FORMAT_CHANGED,
    ):
        assert "—" not in message and "--" not in message and "!" not in message


# ---------------------------------------------------------------------------
# Shared blocker: gate and review state
# ---------------------------------------------------------------------------

def test_blocker_requires_ready_referenced_and_current_pdf():
    from app.services.document_render import (
        DOCUMENT_PDF_MISSING_MESSAGE,
        DOCUMENT_PDF_NOT_READY_MESSAGE,
        DOCUMENT_PDF_STALE_MESSAGE,
        document_publish_blocker,
    )

    assert document_publish_blocker(_leg()) is None
    assert document_publish_blocker(_leg(render={"status": "pending"})) == DOCUMENT_PDF_NOT_READY_MESSAGE
    assert document_publish_blocker(_leg(render={"status": "failed", "error": "x"})) == DOCUMENT_PDF_NOT_READY_MESSAGE
    assert document_publish_blocker(_leg(refs=[])) == DOCUMENT_PDF_MISSING_MESSAGE
    assert document_publish_blocker(_leg(refs=[str(uuid.uuid4())])) == DOCUMENT_PDF_MISSING_MESSAGE
    stale = _leg()
    stale.content = {**VALID_DOC, "title": "Edited"}
    assert document_publish_blocker(stale) == DOCUMENT_PDF_STALE_MESSAGE
    # The commentary is not drawn in the PDF, so editing it never stales the PDF.
    text_edit = _leg()
    text_edit.content = {**VALID_DOC, "text": "New commentary"}
    assert document_publish_blocker(text_edit) is None


async def test_publish_gate_blocks_a_stale_or_missing_pdf():
    from app.services.document_render import DOCUMENT_PDF_MISSING_MESSAGE, DOCUMENT_PDF_STALE_MESSAGE
    from app.services.pre_publish_validation import validate_campaign_for_publish

    stale = _leg()
    stale.content = {**VALID_DOC, "title": "Edited"}
    with patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign",
               AsyncMock(return_value=[stale])):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations == [{"platform": "linkedin", "post_format": "document", "messages": [DOCUMENT_PDF_STALE_MESSAGE]}]

    with patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign",
               AsyncMock(return_value=[_leg(refs=[])])):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert violations[0]["messages"] == [DOCUMENT_PDF_MISSING_MESSAGE]

    for leg in (_leg(), _leg(refs=[], status=CampaignPostStatus.published)):
        with patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign",
                   AsyncMock(return_value=[leg])):
            assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []


def test_review_state_reports_missing_pdf_and_publish_outcome():
    from app.routers.campaigns import build_post_format_state
    from app.services.document_render import DOCUMENT_PDF_MISSING_MESSAGE
    from app.services.post_formats import available_formats

    options = available_formats("linkedin")
    state = build_post_format_state("linkedin", options, _leg(refs=[]))
    assert state.publish_ready is True
    assert state.validation.messages == [DOCUMENT_PDF_MISSING_MESSAGE]

    failed = _leg(status=CampaignPostStatus.failed, meta={"publish_failure": {"reason": "LinkedIn said no.", "failed_at": "x"}})
    state = build_post_format_state("linkedin", options, failed)
    assert state.document.publish_error == "LinkedIn said no."
    assert state.document.published is False

    live = _leg(status=CampaignPostStatus.published, refs=[])
    live.permalink = "https://www.linkedin.com/feed/update/urn:li:share:1"
    live.content = {**VALID_DOC, "title": "Edited after publish"}
    state = build_post_format_state("linkedin", options, live)
    assert state.document.published is True
    assert state.document.permalink == "https://www.linkedin.com/feed/update/urn:li:share:1"
    assert state.document.stale is False
    assert state.document.stale_message is None  # Story 28.11
    assert state.validation.messages == []


# ---------------------------------------------------------------------------
# Publisher
# ---------------------------------------------------------------------------

async def test_member_happy_path_uploads_waits_posts_and_stamps():
    leg = _leg()
    mocks = _mocks(statuses=("PROCESSING", "AVAILABLE"))
    result, repo = await _run(leg, mocks)

    assert result == "success"
    mocks["download_file"].assert_awaited_once_with("campaign-documents", "c/leg-abc.pdf")
    mocks["upload_document"].assert_awaited_once_with("secret-token", "urn:li:person:person-42", PDF_BYTES)
    assert mocks["get_document_status"].await_count == 2
    mocks["create_document_post"].assert_awaited_once_with(
        "secret-token", "urn:li:person:person-42", VALID_DOC["title"], "urn:li:document:D1", VALID_DOC["text"]
    )
    mocks["create_ugc_post"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"]
    assert len(stamp) == 1
    assert stamp[0]["platform_post_id"] == "urn:li:share:88"
    assert stamp[0]["permalink"] == "https://www.linkedin.com/feed/update/urn:li:share:88"
    assert stamp[0]["post_format"] == "document"
    assert repo.failures == []
    steps = [r["step"] for r in repo.progress_writes[-1]]
    assert [s.rsplit("_", 1)[0] for s in steps] == ["li_document_upload", "li_document_ready", "li_document_post"]
    assert "secret-token" not in json.dumps(repo.progress_writes)


async def test_organization_posts_as_page_without_member_lookup():
    mocks = _mocks()
    result, _ = await _run(_leg(), mocks, creds=ORG_CREDS)
    assert result == "success"
    mocks["author"].assert_not_awaited()
    assert mocks["upload_document"].await_args.args[1] == "urn:li:organization:9001"
    assert mocks["create_document_post"].await_args.args[1] == "urn:li:organization:9001"


async def test_organization_without_page_and_org_403():
    from app.services.publishing import LINKEDIN_ORG_FORBIDDEN, LINKEDIN_ORG_MISSING

    mocks = _mocks()
    result, repo = await _run(_leg(), mocks, creds={"access_token": "t", "target": "organization"})
    assert result == LINKEDIN_ORG_MISSING
    mocks["upload_document"].assert_not_awaited()
    mocks["author"].assert_not_awaited()

    mocks = _mocks()
    mocks["upload_document"] = AsyncMock(side_effect=PlatformError("LinkedIn", 403, "DOCUMENT_FORBIDDEN"))
    result, repo = await _run(_leg(), mocks, creds=ORG_CREDS)
    assert result == LINKEDIN_ORG_FORBIDDEN
    mocks["create_document_post"].assert_not_awaited()
    assert repo.failures[0]["post_format"] == "document"


async def test_stale_or_missing_pdf_blocks_before_any_linkedin_call():
    from app.services.document_render import DOCUMENT_PDF_MISSING_MESSAGE, DOCUMENT_PDF_STALE_MESSAGE

    stale = _leg()
    stale.content = {**VALID_DOC, "title": "Edited"}
    mocks = _mocks()
    result, repo = await _run(stale, mocks)
    assert result == DOCUMENT_PDF_STALE_MESSAGE
    assert repo.failures[0]["reason"] == DOCUMENT_PDF_STALE_MESSAGE
    mocks["author"].assert_not_awaited()
    mocks["upload_document"].assert_not_awaited()

    leg = _leg()
    mocks = _mocks()
    result, _ = await _run(leg, mocks, items=[_item(leg, media_type="image")])
    assert result == DOCUMENT_PDF_MISSING_MESSAGE
    mocks["upload_document"].assert_not_awaited()


async def test_invalid_locked_row_is_blocked_before_any_call():
    snapshot = _leg()
    locked = _leg({**VALID_DOC, "title": "x" * 200})
    mocks = _mocks()
    result, repo = await _run(locked, mocks, snapshot=snapshot)
    assert "120" in result
    mocks["upload_document"].assert_not_awaited()
    assert repo.failures[0]["platform"] == "linkedin"


async def test_published_snapshot_locked_row_and_vanished_row():
    mocks = _mocks()
    result, _ = await _run(_leg(status=CampaignPostStatus.published), mocks)
    assert result == "already_published"
    result, _ = await _run(_leg(status=CampaignPostStatus.published), mocks, snapshot=_leg())
    assert result == "already_published"
    result, _ = await _run(_leg(), mocks, repo=_Repo(None))
    assert result == "This LinkedIn post is no longer a Document. Review it and publish again."
    mocks["upload_document"].assert_not_awaited()


async def test_post_recorded_earlier_is_stamped_before_any_call_even_if_pdf_is_stale():
    leg = _leg(meta={"publish_progress": [
        {"step": "li_document_post_oldfingerprint", "ref": "urn:li:share:1", "done_at": "2026-11-30T10:00:00"}
    ]})
    leg.content = {**VALID_DOC, "title": "Edited later"}
    mocks = _mocks()
    result, repo = await _run(leg, mocks)
    assert result == "already_published"
    mocks["author"].assert_not_awaited()
    mocks["upload_document"].assert_not_awaited()
    stamp = [u for u in repo.upserts if u["status"] == "published"][0]
    assert stamp["platform_post_id"] == "urn:li:share:1"


async def test_timeout_fails_with_distinct_reason_and_retry_reuses_the_upload():
    from app.services.publish_dispatch import LINKEDIN_DOCUMENT_TIMEOUT

    leg = _leg()
    mocks = _mocks()
    mocks["get_document_status"] = AsyncMock(return_value="PROCESSING")
    result, repo = await _run(leg, mocks)
    assert result == LINKEDIN_DOCUMENT_TIMEOUT
    assert repo.failures[-1]["reason"] == LINKEDIN_DOCUMENT_TIMEOUT
    mocks["create_document_post"].assert_not_awaited()

    leg.status = CampaignPostStatus.failed
    mocks["get_document_status"] = AsyncMock(return_value="AVAILABLE")
    result, _ = await _run(leg, mocks, repo=repo)
    assert result == "success"
    assert mocks["upload_document"].await_count == 1  # the recorded upload is reused
    mocks["create_document_post"].assert_awaited_once()


async def test_processing_failed_discards_the_upload_so_a_retry_uploads_again():
    from app.services.publish_dispatch import LINKEDIN_DOCUMENT_PROCESSING_FAILED_MESSAGE

    leg = _leg()
    mocks = _mocks(statuses=("PROCESSING_FAILED",))
    result, repo = await _run(leg, mocks)
    assert result == LINKEDIN_DOCUMENT_PROCESSING_FAILED_MESSAGE
    assert leg.meta["publish_progress"] == []

    leg.status = CampaignPostStatus.failed
    mocks["get_document_status"] = AsyncMock(return_value="AVAILABLE")
    result, _ = await _run(leg, mocks, repo=repo)
    assert result == "success"
    assert mocks["upload_document"].await_count == 2


async def test_expired_and_unexpected_errors_are_plain():
    from app.services.publishing import LINKEDIN_EXPIRED

    mocks = _mocks()
    mocks["create_document_post"] = AsyncMock(side_effect=PlatformError("LinkedIn", 401, "expired"))
    result, _ = await _run(_leg(), mocks)
    assert result == LINKEDIN_EXPIRED

    mocks = _mocks()
    mocks["upload_document"] = AsyncMock(side_effect=RuntimeError("boom secret-token"))
    result, _ = await _run(_leg(), mocks)
    assert result == "LinkedIn Document publishing failed unexpectedly. Try publishing again."


def test_plan_fingerprints():
    from app.services.publishing import build_linkedin_document_step_calls

    def names(**overrides):
        kwargs = dict(access_token="tok", author="urn:li:person:1", storage_path="p", pdf_url="u",
                      sha256="a" * 64, title="T", commentary="C")
        kwargs.update(overrides)
        calls = build_linkedin_document_step_calls(**kwargs)
        assert all("tok" not in c["name"] for c in calls)
        assert calls[1]["refs_from"] == {"document_urn": calls[0]["name"]}
        assert calls[2]["refs_from"] == {"document_urn": calls[0]["name"]}
        return tuple(c["name"] for c in calls)

    base = names()
    assert names(access_token="other") == base
    # Text or title edits keep the upload, a new PDF or author rebuilds it.
    assert names(commentary="C2")[0] == base[0] and names(commentary="C2")[2] != base[2]
    assert names(title="T2")[0] == base[0] and names(title="T2")[2] != base[2]
    assert names(sha256="b" * 64)[0] != base[0]
    assert names(author="urn:li:organization:2")[0] != base[0]


async def test_stale_unposted_upload_is_rebuilt():
    leg = _leg()
    mocks = _mocks()
    from app.services.publishing import build_linkedin_document_step_calls

    calls = build_linkedin_document_step_calls(
        access_token="secret-token", author="urn:li:person:person-42", storage_path="c/leg-abc.pdf",
        pdf_url="https://cdn.example/doc.pdf", sha256=PDF_SHA, title=VALID_DOC["title"], commentary=VALID_DOC["text"],
    )
    leg.meta["publish_progress"] = [
        {"step": calls[0]["name"], "ref": "urn:li:document:OLD", "done_at": "2020-01-01T00:00:00"}
    ]
    result, _ = await _run(leg, mocks)
    assert result == "success"
    mocks["upload_document"].assert_awaited_once()
    assert mocks["create_document_post"].await_args.args[3] == "urn:li:document:D1"


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------

def _conn(creds=None):
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = "linkedin"
    conn.encrypted_credentials = encrypt_credential(json.dumps(creds or ORG_CREDS))
    return conn


def _rows_getter(rows):
    async def _get(db, campaign_id, platform, post_format, for_update=False):
        for row in rows:
            fmt = row.post_format.value if hasattr(row.post_format, "value") else row.post_format
            if (row.platform, fmt) == (platform, post_format):
                return row
        return None
    return _get


async def test_dispatch_publish_routes_active_document_without_linkedin_post():
    from app.services.publishing import dispatch_publish

    leg = _leg()
    campaign = _campaign()
    campaign.linkedin_post = None
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn()])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_linkedin_document", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing._publish_linkedin_poll", AsyncMock()) as poll,
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as ugc,
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert results == {"linkedin": "success"}
    assert pub.await_args.args[3] is leg
    poll.assert_not_awaited()
    ugc.assert_not_awaited()


async def test_dispatch_publish_for_platform_routes_active_document():
    from app.services.publishing import dispatch_publish_for_platform

    leg = _leg()
    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=_conn())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(side_effect=_rows_getter([leg]))),
        patch("app.services.publishing._publish_linkedin_document", AsyncMock(return_value="success")) as pub,
        patch("app.services.publishing.linkedin_integration.create_ugc_post", AsyncMock()) as ugc,
    ):
        results = await dispatch_publish_for_platform(AsyncMock(), campaign.id, "linkedin")
    assert results == {"linkedin": "success"}
    pub.assert_awaited_once()
    ugc.assert_not_awaited()


# ---------------------------------------------------------------------------
# Review fixes
# ---------------------------------------------------------------------------

async def test_wait_retries_transient_errors_and_discards_missing_or_unreceived_uploads():
    from app.services import publish_dispatch as pd

    status = AsyncMock(side_effect=[PlatformError("LinkedIn", 429, "slow down"),
                                    PlatformError("LinkedIn", 503, "busy"), "AVAILABLE"])
    with patch("app.integrations.linkedin.get_document_status", status), patch.object(pd.asyncio, "sleep", AsyncMock()):
        assert await pd._await_linkedin_document_ready("tok", "urn:li:document:D1") == "AVAILABLE"
    assert status.await_count == 3

    with patch("app.integrations.linkedin.get_document_status",
               AsyncMock(side_effect=PlatformError("LinkedIn", 404, "Could not find entity"))):
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await pd._await_linkedin_document_ready("tok", "urn:li:document:D1")
    assert exc.value.discard_upload

    with patch("app.integrations.linkedin.get_document_status", AsyncMock(return_value="WAITING_UPLOAD")), \
            patch.object(pd.asyncio, "sleep", AsyncMock()):
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await pd._await_linkedin_document_ready("tok", "urn:li:document:D1")
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_TIMEOUT and exc.value.discard_upload

    with patch("app.integrations.linkedin.get_document_status",
               AsyncMock(side_effect=PlatformError("LinkedIn", 401, "expired"))):
        with pytest.raises(PlatformError) as exc:
            await pd._await_linkedin_document_ready("tok", "urn:li:document:D1")
    assert exc.value.status_code == 401


async def test_load_falls_back_to_the_public_url_when_storage_fails():
    from app.services import publish_dispatch as pd

    from app.core.safe_fetch import FetchedMedia, MediaFetchError

    seen: dict = {}

    async def fetch(url, *, max_bytes, timeout=15.0):
        seen.update({"url": url, "max_bytes": max_bytes})
        return FetchedMedia(data=PDF_BYTES, content_type="application/pdf")

    with (
        patch("app.integrations.supabase_storage.download_file", AsyncMock(side_effect=RuntimeError("no bucket"))),
        patch("app.services.publish_dispatch.fetch_media", fetch),
    ):
        assert await pd._load_linkedin_document("p.pdf", "https://cdn.example/doc.pdf", PDF_SHA) == PDF_BYTES
    # The public-URL fallback goes through the safe fetch with the LinkedIn cap (FN-1).
    assert seen == {"url": "https://cdn.example/doc.pdf", "max_bytes": pd.LINKEDIN_DOCUMENT_MAX_BYTES}

    async def refuse(url, *, max_bytes, timeout=15.0):
        raise MediaFetchError("not_allowed")

    with (
        patch("app.integrations.supabase_storage.download_file", AsyncMock(side_effect=RuntimeError("no bucket"))),
        patch("app.services.publish_dispatch.fetch_media", refuse),
    ):
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await pd._load_linkedin_document("p.pdf", "https://elsewhere.example/doc.pdf", PDF_SHA)
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_LOAD_FAILED
    with patch("app.integrations.supabase_storage.download_file", AsyncMock(side_effect=RuntimeError("no bucket"))):
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await pd._load_linkedin_document("p.pdf", None, PDF_SHA)
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_LOAD_FAILED


async def test_upload_document_refuses_a_non_linkedin_upload_url_and_odd_bodies():
    from app.integrations import linkedin

    with patch("app.integrations.linkedin.httpx.AsyncClient", _FakeClient):
        for value in (
            {"value": {"uploadUrl": "https://evil.example/x", "document": "urn:li:document:D"}},
            {"value": {"uploadUrl": "http://www.linkedin.com/x", "document": "urn:li:document:D"}},
        ):
            _FakeClient.calls = []
            _FakeClient.responses = [_response(200, body=value)]
            with pytest.raises(PlatformError) as exc:
                await linkedin.upload_document("tok", "urn:li:person:1", PDF_BYTES)
            assert exc.value.status_code == 502
            assert len(_FakeClient.calls) == 1  # no PUT, the token never left LinkedIn
        _FakeClient.responses = [_response(200, body=["not", "an", "object"])]
        with pytest.raises(PlatformError) as exc:
            await linkedin.upload_document("tok", "urn:li:person:1", PDF_BYTES)
        assert exc.value.status_code == 502


async def test_gate_skips_a_recorded_post_and_a_stray_document_row():
    from app.services.pre_publish_validation import validate_campaign_for_publish

    posted = _leg(meta={"publish_progress": [{"step": "li_document_post_x", "ref": "urn:li:share:1", "done_at": "t"}]})
    posted.content = {**VALID_DOC, "title": "Edited"}
    with patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign",
               AsyncMock(return_value=[posted])):
        assert await validate_campaign_for_publish(AsyncMock(), uuid.uuid4()) == []

    from datetime import datetime
    feed = CampaignPost(campaign_id=uuid.uuid4(), client_id=uuid.uuid4(), platform="linkedin",
                        post_format=PostFormat.feed, media_refs=[], content={}, status=CampaignPostStatus.pending,
                        meta={}, created_at=datetime(2026, 1, 1))
    stray = _leg(render={"status": "pending"}, refs=[])
    stray.created_at = datetime(2026, 2, 1)
    with patch("app.services.pre_publish_validation.list_campaign_posts_for_campaign",
               AsyncMock(return_value=[feed, stray])):
        violations = await validate_campaign_for_publish(AsyncMock(), uuid.uuid4())
    assert all("PDF" not in m for v in violations for m in v["messages"])


def test_publish_error_hidden_once_a_newer_pdf_exists():
    from app.routers.campaigns import document_render_info

    leg = _leg(status=CampaignPostStatus.failed,
               meta={"publish_failure": {"reason": "Old reason.", "failed_at": "2026-11-30T10:00:00"}})
    assert document_render_info(leg, job_active=False).publish_error == "Old reason."
    leg.meta["document_render"]["rendered_at"] = "2026-11-30T11:00:00+00:00"
    assert document_render_info(leg, job_active=False).publish_error is None
    leg.meta["document_render"] = {"status": "pending"}
    assert document_render_info(leg, job_active=True).publish_error is None


async def test_wait_keeps_the_upload_when_no_status_was_ever_read():
    """FN-4: an outage on every check must not throw away a possibly good upload."""
    from app.services import publish_dispatch as pd

    status = AsyncMock(side_effect=PlatformError("LinkedIn", 503, "busy"))
    with patch("app.integrations.linkedin.get_document_status", status), patch.object(pd.asyncio, "sleep", AsyncMock()):
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await pd._await_linkedin_document_ready("tok", "urn:li:document:D1")
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_TIMEOUT
    assert not exc.value.discard_upload


async def test_wait_enforces_a_total_deadline_including_slow_checks():
    """FN-4: slow status calls cannot stretch the wait past the deadline."""
    import asyncio
    import time

    from app.services import publish_dispatch as pd

    async def slow_status(token, urn):
        await asyncio.sleep(5)
        return "PROCESSING"

    with (
        patch("app.integrations.linkedin.get_document_status", slow_status),
        patch.object(pd, "LINKEDIN_DOCUMENT_POLL_MAX_WAIT_SECONDS", 0.2),
        patch.object(pd, "LINKEDIN_DOCUMENT_POLL_INTERVAL_SECONDS", 0.05),
    ):
        started = time.monotonic()
        with pytest.raises(pd.LinkedInDocumentError) as exc:
            await pd._await_linkedin_document_ready("tok", "urn:li:document:D1")
        elapsed = time.monotonic() - started
    assert elapsed < 2
    assert exc.value.message == pd.LINKEDIN_DOCUMENT_TIMEOUT and not exc.value.discard_upload
