"""Story 34-33: connection health (token expiry, granted permissions, reconnect marks).

Covers the add-only migration a9d4c6e2b7f1, the model and autogenerate drift,
the health rules per platform, the best-effort repository writes, every OAuth
callback and token refresh writing the fields, each marking path (a failed mark
never breaks a publish), clearing on reconnect, and the status API shape
including ``linkedin_org_posting_enabled``. No provider is ever called.
"""
import importlib.util
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import httpx
from sqlalchemy import create_engine, text

from app.core.exceptions import PlatformError

HEALTH_COLUMNS = ("token_expires_at", "granted_scopes", "reconnect_reason", "reconnect_marked_at")


# ── migration ─────────────────────────────────────────────────────────────────


def _migration():
    versions = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    (path,) = list(versions.glob("*_a9d4c6e2b7f1_*.py"))
    spec = importlib.util.spec_from_file_location("connection_health_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, path


def test_migration_sits_on_the_previous_head():
    mig, _ = _migration()
    assert mig.revision == "a9d4c6e2b7f1"
    assert mig.down_revision == "f3c7a1d9e5b2"


def test_no_other_revision_branches_from_the_same_parent():
    versions = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    children = [
        p.name
        for p in versions.glob("*.py")
        if 'down_revision: Union[str, Sequence[str], None] = "f3c7a1d9e5b2"' in p.read_text(encoding="utf-8")
    ]
    assert len(children) == 1 and "a9d4c6e2b7f1" in children[0]


def test_upgrade_only_adds_the_four_nullable_columns():
    mig, _ = _migration()
    op = MagicMock()
    with patch.object(mig, "op", op):
        mig.upgrade()
    assert op.add_column.call_count == 4
    added = {}
    for call in op.add_column.call_args_list:
        table, column = call.args
        assert table == "platform_connections"
        assert column.nullable is True
        added[column.name] = column
    assert set(added) == set(HEALTH_COLUMNS)
    assert added["token_expires_at"].type.timezone is True
    assert added["reconnect_marked_at"].type.timezone is True
    assert type(added["granted_scopes"].type).__name__ == "JSONB"
    assert type(added["reconnect_reason"].type).__name__ == "Text"
    for forbidden in ("drop_column", "drop_table", "drop_index", "alter_column", "execute", "drop_constraint"):
        assert not getattr(op, forbidden).called, forbidden


def test_downgrade_drops_only_those_four_columns():
    mig, _ = _migration()
    op = MagicMock()
    with patch.object(mig, "op", op):
        mig.downgrade()
    dropped = {call.args for call in op.drop_column.call_args_list}
    assert dropped == {("platform_connections", name) for name in HEALTH_COLUMNS}
    assert not op.add_column.called and not op.drop_table.called and not op.execute.called


def test_migration_source_has_no_drop_in_upgrade():
    _, path = _migration()
    src = path.read_text(encoding="utf-8")
    upgrade_src = src.split("def upgrade", 1)[1].split("def downgrade", 1)[0]
    assert "drop" not in upgrade_src.lower()


# ── model and autogenerate drift ──────────────────────────────────────────────


def test_model_declares_the_four_nullable_columns():
    from app.db.repositories.models import PlatformConnection

    cols = PlatformConnection.__table__.c
    for name in HEALTH_COLUMNS:
        assert cols[name].nullable is True
    assert cols.token_expires_at.type.timezone is True
    assert cols.reconnect_marked_at.type.timezone is True
    assert type(cols.granted_scopes.type).__name__ == "JSONB"
    pc = PlatformConnection(client_id=uuid.uuid4(), platform="x", encrypted_credentials="x")
    assert all(getattr(pc, name) is None for name in HEALTH_COLUMNS)


def _platform_connection_column_diffs(with_health_columns: bool):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlmodel import SQLModel

    from app.db.alembic_filters import include_name, include_object

    extra = (
        ", token_expires_at DATETIME, granted_scopes JSON, reconnect_reason TEXT, reconnect_marked_at DATETIME"
        if with_health_columns
        else ""
    )
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as conn:
            conn.execute(text(
                "CREATE TABLE platform_connections (id CHAR(32) PRIMARY KEY, client_id CHAR(32) NOT NULL, "
                "platform VARCHAR(13) NOT NULL, encrypted_credentials VARCHAR NOT NULL, "
                f"created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL{extra})"
            ))
            conn.execute(text("CREATE INDEX ix_platform_connections_client_id ON platform_connections (client_id)"))
        with engine.connect() as conn:
            ctx = MigrationContext.configure(
                conn,
                opts={"compare_type": False, "include_name": include_name, "include_object": include_object},
            )
            diffs = compare_metadata(ctx, SQLModel.metadata)
    finally:
        engine.dispose()
    flat = []
    for d in diffs:
        flat.extend(d if isinstance(d, list) else [d])
    out = []
    for d in flat:
        if d[0] in ("add_column", "remove_column") and d[2] == "platform_connections":
            out.append((d[0], d[3].name))
    return out


def test_autogenerate_sees_no_drift_once_the_columns_exist():
    assert _platform_connection_column_diffs(with_health_columns=True) == []


def test_autogenerate_without_the_columns_proposes_exactly_these_adds():
    diffs = _platform_connection_column_diffs(with_health_columns=False)
    assert sorted(diffs) == sorted(("add_column", name) for name in HEALTH_COLUMNS)


# ── health rules ──────────────────────────────────────────────────────────────

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)


def _health(platform, scopes=None, expires=None, reason=None, target=None, org_enabled=True):
    from app.services.connection_health import connection_health

    return connection_health(
        platform,
        granted_scopes=scopes,
        token_expires_at=expires,
        reconnect_reason=reason,
        linkedin_target=target,
        linkedin_org_enabled=org_enabled,
        now=NOW,
    )


def test_x_without_media_write_is_missing_permission_named_plainly():
    h = _health("x", scopes=["tweet.write", "users.read", "offline.access", "tweet.read"])
    assert h["health"] == "missing_permission"
    assert h["missing_permissions"] == ["Upload media to X"]
    assert h["reconnect_reason"] is None


def test_x_with_every_scope_is_connected():
    h = _health("x", scopes=["tweet.write", "users.read", "offline.access", "media.write"])
    assert h == {"health": "connected", "reconnect_reason": None, "token_expires_at": None, "missing_permissions": []}


def test_reconnect_wins_over_missing_permission():
    h = _health("x", scopes=["tweet.write"], reason="refresh_failed")
    assert h["health"] == "reconnect_needed"
    assert h["reconnect_reason"] == "refresh_failed"
    assert "Upload media to X" in h["missing_permissions"]


def test_unknown_scopes_are_never_missing():
    for platform in ("x", "linkedin", "threads"):
        assert _health(platform, scopes=None)["health"] == "connected"


@pytest.mark.parametrize("platform", ["instagram", "facebook_page", "wordpress", "wordpress-com", "webflow", "github_pages"])
def test_platforms_without_required_permissions_are_never_judged_missing(platform):
    assert _health(platform, scopes=["anything"])["health"] == "connected"


def test_linkedin_company_page_needs_the_organization_permission():
    scopes = ["openid", "profile", "w_member_social"]
    assert _health("linkedin", scopes=scopes, target="personal")["health"] == "connected"
    h = _health("linkedin", scopes=scopes, target="organization")
    assert h["health"] == "missing_permission"
    assert h["missing_permissions"] == ["Post to your LinkedIn Company Page"]
    assert _health("linkedin", scopes=scopes + ["w_organization_social"], target="organization")["health"] == "connected"


def test_linkedin_company_page_permission_is_not_required_while_org_posting_is_off():
    scopes = ["openid", "profile", "w_member_social"]
    h = _health("linkedin", scopes=scopes, target="organization", org_enabled=False)
    assert h["health"] == "connected"
    assert h["missing_permissions"] == []


def test_threads_missing_publish_permission():
    h = _health("threads", scopes=["threads_basic"])
    assert h["missing_permissions"] == ["Post to Threads"]


def test_linkedin_token_past_expiry_is_reconnect_needed_expired():
    h = _health("linkedin", scopes=["w_member_social"], expires=NOW - timedelta(minutes=1))
    assert h["health"] == "reconnect_needed"
    assert h["reconnect_reason"] == "expired"
    assert h["token_expires_at"] == (NOW - timedelta(minutes=1)).isoformat()


def test_future_expiry_is_connected_and_naive_expiry_reads_as_utc():
    h = _health("linkedin", expires=datetime(2027, 1, 1, 0, 0))
    assert h["health"] == "connected"
    assert h["token_expires_at"] == "2027-01-01T00:00:00+00:00"


def test_unknown_stored_reason_is_ignored():
    assert _health("x", reason="something_else")["health"] == "connected"


def test_parse_scopes_handles_both_separators_and_empty():
    from app.services.connection_health import parse_scopes

    assert parse_scopes("tweet.write users.read  offline.access") == ["tweet.write", "users.read", "offline.access"]
    assert parse_scopes("openid,profile, w_member_social") == ["openid", "profile", "w_member_social"]
    assert parse_scopes(["a", "a", " b "]) == ["a", "b"]
    assert parse_scopes("") is None
    assert parse_scopes(None) is None
    assert parse_scopes(42) is None


def test_expiry_helpers():
    from app.services.connection_health import expiry_from_expires_in, threads_token_expiry, x_token_expiry

    assert expiry_from_expires_in(5184000, now=NOW) == NOW + timedelta(days=60)
    assert expiry_from_expires_in(None, now=NOW) is None
    assert expiry_from_expires_in("bad", now=NOW) is None
    assert expiry_from_expires_in(0, now=NOW) is None
    # X with a refresh token renews itself: no blocking expiry.
    assert x_token_expiry({"refresh_token": "r", "expires_in": 7200}, now=NOW) is None
    assert x_token_expiry({"expires_in": 7200}, now=NOW) == NOW + timedelta(hours=2)
    assert threads_token_expiry(NOW.isoformat()) == NOW + timedelta(days=60)
    assert threads_token_expiry("2026-12-11T12:00:00") == NOW + timedelta(days=60)
    assert threads_token_expiry("not a date") is None
    assert threads_token_expiry(None) is None



def test_signed_out_and_refresh_refused_detection():
    from app.services.connection_health import is_refresh_refused, is_signed_out_error

    assert is_signed_out_error(PlatformError("LinkedIn", 401, "x"))
    meta = PlatformError("instagram", 400, "Error validating access token")
    meta.graph_code = 190
    assert is_signed_out_error(meta)
    assert not is_signed_out_error(PlatformError("instagram", 400, "bad media"))
    assert not is_signed_out_error(PlatformError("X", 403, "forbidden"))
    assert not is_signed_out_error(RuntimeError("boom"))
    for status in (400, 401, 403):
        assert is_refresh_refused(PlatformError("X", status, "no"))
    for status in (429, 0, 200, 500, 502, 503):
        assert not is_refresh_refused(PlatformError("X", status, "no"))
    assert not is_refresh_refused(httpx.ConnectError("boom"))


# ── Meta integration keeps the Graph code ─────────────────────────────────────


def _resp(status, body):
    resp = MagicMock()
    resp.status_code = status
    resp.json = MagicMock(return_value=body)
    resp.text = json.dumps(body)
    return resp


def test_meta_graph_errors_carry_the_oauth_code():
    from app.integrations import meta

    expired = {"error": {"message": "Error validating access token", "type": "OAuthException", "code": 190}}
    err = meta._graph_error("instagram", _resp(400, expired))
    assert err.status_code == 400 and err.graph_code == 190
    assert meta._graph_error("instagram", _resp(400, {"error": {"message": "bad", "code": 100}})).graph_code == 100
    assert meta._graph_error("facebook_page", _resp(500, "not json")).graph_code is None
    th = meta._threads_error(_resp(400, expired))
    assert th.graph_code == 190 and th.message == meta.THREADS_EXPIRED_MESSAGE
    fb = meta._facebook_page_error(_resp(400, expired))
    assert fb.status_code == 401 and fb.graph_code == 190


# ── upsert writes health with the credentials ─────────────────────────────────


def _upsert_db():
    db = MagicMock()
    db.add = MagicMock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    return db


async def test_sign_in_clears_the_mark_in_the_same_commit_as_the_credentials():
    from app.db.repositories.models import PlatformConnection
    from app.db.repositories.platform_connections import upsert_connection

    existing = PlatformConnection(client_id=uuid.uuid4(), platform="linkedin", encrypted_credentials="old")
    existing.reconnect_reason = "signed_out"
    existing.reconnect_marked_at = NOW
    seen_at_commit = []
    db = _upsert_db()
    db.commit = AsyncMock(side_effect=lambda: seen_at_commit.append(
        (existing.encrypted_credentials, existing.reconnect_reason, existing.reconnect_marked_at,
         existing.token_expires_at, existing.granted_scopes)
    ))
    expiry = NOW + timedelta(days=60)
    with patch("app.db.repositories.platform_connections.get_connection", AsyncMock(return_value=existing)):
        await upsert_connection(
            db, existing.client_id, "linkedin", "new",
            token_expires_at=expiry, granted_scopes=["w_member_social"], clear_reconnect=True,
        )
    assert seen_at_commit == [("new", None, None, expiry, ["w_member_social"])]


async def test_a_failed_sign_in_write_cannot_leave_a_stale_mark_with_new_credentials():
    """Credentials and the clear share one commit: if it fails, neither lands."""
    from app.db.repositories.models import PlatformConnection
    from app.db.repositories.platform_connections import upsert_connection

    existing = PlatformConnection(client_id=uuid.uuid4(), platform="x", encrypted_credentials="old")
    existing.reconnect_reason = "refresh_failed"
    db = _upsert_db()
    db.commit = AsyncMock(side_effect=RuntimeError("commit failed"))
    with patch("app.db.repositories.platform_connections.get_connection", AsyncMock(return_value=existing)):
        with pytest.raises(RuntimeError):
            await upsert_connection(db, existing.client_id, "x", "new", token_expires_at=None, clear_reconnect=True)
    db.commit.assert_awaited_once()


async def test_new_row_gets_health_fields():
    from app.db.repositories.platform_connections import upsert_connection

    with patch("app.db.repositories.platform_connections.get_connection", AsyncMock(return_value=None)):
        conn = await upsert_connection(
            _upsert_db(), uuid.uuid4(), "threads", "enc", token_expires_at=NOW, granted_scopes=None, clear_reconnect=True,
        )
    assert conn.token_expires_at == NOW and conn.reconnect_reason is None


async def test_upsert_without_health_kwargs_leaves_health_untouched():
    """A LinkedIn target change or GitHub repo pick keeps the mark and scopes."""
    from app.db.repositories.models import PlatformConnection
    from app.db.repositories.platform_connections import upsert_connection

    existing = PlatformConnection(client_id=uuid.uuid4(), platform="linkedin", encrypted_credentials="old")
    existing.reconnect_reason = "signed_out"
    existing.granted_scopes = ["w_member_social"]
    existing.token_expires_at = NOW
    with patch("app.db.repositories.platform_connections.get_connection", AsyncMock(return_value=existing)):
        await upsert_connection(_upsert_db(), existing.client_id, "linkedin", "new")
    assert existing.reconnect_reason == "signed_out"
    assert existing.granted_scopes == ["w_member_social"]
    assert existing.token_expires_at == NOW


# ── marks run in their own session ────────────────────────────────────────────


class _OwnSession:
    def __init__(self, rowcount=1, commit_error=None):
        self.execute = AsyncMock(return_value=MagicMock(rowcount=rowcount))
        self.commit = AsyncMock(side_effect=commit_error)
        self.rollback = AsyncMock()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _own(session):
    return patch("app.db.repositories.platform_connections._health_session_factory", lambda: session)


def _stmt_sql(session) -> str:
    from sqlalchemy.dialects import postgresql

    stmt = session.execute.await_args.args[0]
    return str(stmt.compile(dialect=postgresql.dialect()))


def _stmt_values(session) -> dict:
    stmt = session.execute.await_args.args[0]
    return {k: v for k, v in stmt.compile().params.items() if k in HEALTH_COLUMNS}


LOADED_AT = datetime(2026, 12, 10, 9, 0)


async def test_mark_reconnect_needed_uses_its_own_session_with_the_race_guard():
    from app.db.repositories.platform_connections import mark_reconnect_needed

    session = _OwnSession(rowcount=1)
    with _own(session):
        ok = await mark_reconnect_needed(uuid.uuid4(), "x", "signed_out", loaded_updated_at=LOADED_AT)
    assert ok is True
    values = _stmt_values(session)
    assert values["reconnect_reason"] == "signed_out"
    assert values["reconnect_marked_at"].tzinfo is not None
    assert "platform_connections.updated_at = " in _stmt_sql(session)
    session.commit.assert_awaited_once()


async def test_a_mark_matching_no_row_returns_false():
    """A reconnect since the publish loaded the row bumps updated_at: no row matches."""
    from app.db.repositories.platform_connections import mark_reconnect_needed

    session = _OwnSession(rowcount=0)
    with _own(session):
        assert await mark_reconnect_needed(uuid.uuid4(), "x", "signed_out", loaded_updated_at=NOW) is False


class _publish_state:
    """Stand in for a running publish that loaded ``platform`` at ``updated_at``."""

    def __init__(self, platform, updated_at, reason=None):
        self.platform, self.updated_at, self.reason = platform, updated_at, reason

    def __enter__(self):
        from app.services import publishing

        conn = MagicMock()
        conn.updated_at = self.updated_at
        conn.reconnect_reason = self.reason
        self.token = publishing._loaded_connections.set(publishing._PublishConnections())
        publishing._remember_loaded_connection(uuid.uuid4(), self.platform, conn)
        return publishing._loaded_connections.get()

    def __exit__(self, *exc):
        from app.services import publishing

        publishing._loaded_connections.reset(self.token)


async def test_a_failing_commit_rolls_back_its_own_session_and_never_touches_the_caller(caplog):
    from app.services.publishing import _note_signed_out

    session = _OwnSession(commit_error=RuntimeError("commit failed"))
    caller_db = MagicMock()
    with _own(session), _publish_state("x", LOADED_AT):
        await _note_signed_out(caller_db, uuid.uuid4(), "x", PlatformError("X", 401, "Unauthorized"))
    session.rollback.assert_awaited_once()
    # The caller's session was never used, so it needs no rollback and stays usable.
    assert caller_db.method_calls == []
    assert "Could not mark reconnect needed" in caplog.text


async def test_clear_reconnect_mark_only_clears_publish_marks():
    from app.db.repositories.platform_connections import clear_reconnect_mark

    session = _OwnSession(rowcount=1)
    with _own(session):
        assert await clear_reconnect_mark(uuid.uuid4(), "x", loaded_updated_at=NOW) is True
    sql = _stmt_sql(session)
    assert "reconnect_reason IN" in sql and "updated_at = " in sql
    assert _stmt_values(session) == {"reconnect_reason": None, "reconnect_marked_at": None}


# ── OAuth callbacks write the fields with the credentials ─────────────────────


def _client(user_id):
    c = MagicMock()
    c.id = uuid.uuid4()
    c.user_id = user_id
    return c


class _Router:
    """Patches the ownership lookup and the upsert on the router."""

    def __init__(self, client, **extra):
        self.client = client
        self.extra = extra
        self.upsert = AsyncMock()

    def __enter__(self):
        self._patches = [
            patch("app.routers.publishing.get_client", AsyncMock(return_value=self.client)),
            patch("app.routers.publishing.upsert_connection", self.upsert),
        ] + [patch(target, value) for target, value in self.extra.items()]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()

    def calls(self) -> dict:
        return {c.args[2]: c.kwargs for c in self.upsert.await_args_list}


SIGN_IN_NO_LIFETIME = {"token_expires_at": None, "granted_scopes": None, "clear_reconnect": True}


async def test_x_callback_with_refresh_token_stores_scopes_and_no_expiry():
    from app.routers.publishing import OAuthCallbackRequest, x_oauth_callback

    user_id = uuid.uuid4()
    client = _client(user_id)
    tokens = {
        "access_token": "a", "refresh_token": "r", "expires_in": 7200,
        "scope": "tweet.read tweet.write users.read offline.access",
    }
    with _Router(
        client,
        **{
            "app.routers.publishing.twitter_integration.exchange_code_for_tokens": AsyncMock(return_value=tokens),
            "app.routers.publishing.twitter_integration.get_user_handle": AsyncMock(return_value="acme"),
        },
    ) as r:
        await x_oauth_callback(client.id, OAuthCallbackRequest(code="c", code_verifier="v"), {"user_id": str(user_id)}, AsyncMock())
    assert r.calls()["x"] == {
        "token_expires_at": None,
        "granted_scopes": ["tweet.read", "tweet.write", "users.read", "offline.access"],
        "clear_reconnect": True,
    }


async def test_x_callback_without_refresh_token_stores_an_expiry():
    from app.routers.publishing import OAuthCallbackRequest, x_oauth_callback

    user_id = uuid.uuid4()
    client = _client(user_id)
    tokens = {"access_token": "a", "expires_in": 7200, "scope": "tweet.write"}
    with _Router(
        client,
        **{
            "app.routers.publishing.twitter_integration.exchange_code_for_tokens": AsyncMock(return_value=tokens),
            "app.routers.publishing.twitter_integration.get_user_handle": AsyncMock(return_value="acme"),
        },
    ) as r:
        await x_oauth_callback(client.id, OAuthCallbackRequest(code="c", code_verifier="v"), {"user_id": str(user_id)}, AsyncMock())
    expiry = r.calls()["x"]["token_expires_at"]
    assert expiry is not None and timedelta(hours=1, minutes=59) < expiry - datetime.now(timezone.utc) <= timedelta(hours=2)


async def test_linkedin_callback_stores_expiry_from_expires_in_and_scopes():
    from app.routers.publishing import OAuthCallbackRequest, linkedin_oauth_callback

    user_id = uuid.uuid4()
    client = _client(user_id)
    token_data = {"access_token": "a", "scope": "openid,profile,w_member_social", "expires_in": 5184000}
    with _Router(
        client,
        **{
            "app.routers.publishing.linkedin_integration.exchange_code_for_token": AsyncMock(return_value=token_data),
            "app.routers.publishing.linkedin_integration.get_user_name": AsyncMock(return_value="Ann"),
            "app.routers.publishing.get_connection": AsyncMock(return_value=None),
        },
    ) as r:
        await linkedin_oauth_callback(client.id, OAuthCallbackRequest(code="c"), {"user_id": str(user_id)}, AsyncMock())
    kw = r.calls()["linkedin"]
    assert kw["granted_scopes"] == ["openid", "profile", "w_member_social"]
    assert kw["clear_reconnect"] is True
    remaining = kw["token_expires_at"] - datetime.now(timezone.utc)
    assert timedelta(days=59, hours=23) < remaining <= timedelta(days=60)


async def test_linkedin_integration_returns_expires_in():
    from app.integrations.linkedin import exchange_code_for_token

    resp = MagicMock()
    resp.status_code = 200
    resp.json = MagicMock(return_value={"access_token": "a", "scope": "w_member_social", "expires_in": 5184000})
    client = AsyncMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.post = AsyncMock(return_value=resp)
    with patch("app.integrations.linkedin.httpx.AsyncClient", return_value=client):
        result = await exchange_code_for_token("c", "https://example.com/cb")
    assert result["expires_in"] == 5184000


def _stored_cred(r, platform):
    from app.core.security import decrypt_credential

    call = next(c for c in r.upsert.await_args_list if c.args[2] == platform)
    return json.loads(decrypt_credential(call.args[3]))


async def test_threads_callback_stores_acquired_plus_sixty_days():
    from app.routers.publishing import OAuthCallbackRequest, threads_oauth_callback

    user_id = uuid.uuid4()
    client = _client(user_id)
    with _Router(
        client,
        **{
            "app.routers.publishing.threads_auth.exchange_code_for_short_lived_token": AsyncMock(return_value="s"),
            "app.routers.publishing.threads_auth.exchange_short_lived_for_long_lived_token": AsyncMock(return_value="l"),
            "app.routers.publishing.threads_auth.get_threads_user": AsyncMock(return_value={"id": "1", "username": "u"}),
        },
    ) as r:
        await threads_oauth_callback(client.id, OAuthCallbackRequest(code="c"), {"user_id": str(user_id)}, AsyncMock())
    kw = r.calls()["threads"]
    assert kw["granted_scopes"] is None and kw["clear_reconnect"] is True
    acquired = datetime.fromisoformat(_stored_cred(r, "threads")["token_acquired_at"])
    assert kw["token_expires_at"] == acquired + timedelta(days=60)


async def test_wordpress_com_callback_stores_no_expiry_and_clears_the_mark():
    from app.routers.publishing import WpComCallbackRequest, wordpress_com_oauth_callback

    user_id = uuid.uuid4()
    client = _client(user_id)
    with _Router(
        client,
        **{
            "app.routers.publishing.wordpress_com_integration.exchange_code_for_tokens": AsyncMock(
                return_value={"access_token": "a", "blog_id": 1, "blog_url": "https://b.example.com"}
            ),
        },
    ) as r:
        await wordpress_com_oauth_callback(client.id, WpComCallbackRequest(code="c"), {"user_id": str(user_id)}, AsyncMock())
    assert r.calls()["wordpress-com"] == SIGN_IN_NO_LIFETIME


async def test_meta_single_page_callback_clears_each_connected_platform():
    from app.routers.publishing import OAuthCallbackRequest, meta_oauth_callback

    user_id = uuid.uuid4()
    client = _client(user_id)
    pages = [{
        "id": "p1", "name": "Page", "access_token": "pt",
        "instagram_business_account": {"id": "ig1", "username": "acme"},
    }]
    with _Router(
        client,
        **{
            "app.routers.publishing.meta_integration.exchange_code_for_short_lived_token": AsyncMock(return_value="s"),
            "app.routers.publishing.meta_integration.exchange_short_lived_for_long_lived_token": AsyncMock(return_value="l"),
            "app.routers.publishing.meta_integration.discover_accounts": AsyncMock(return_value=pages),
        },
    ) as r:
        await meta_oauth_callback(client.id, OAuthCallbackRequest(code="c"), {"user_id": str(user_id)}, AsyncMock())
    calls = r.calls()
    assert set(calls) == {"instagram", "facebook_page"}
    assert all(kw == SIGN_IN_NO_LIFETIME for kw in calls.values())


async def test_meta_select_page_threads_stores_acquired_time_and_sixty_day_expiry():
    from app.core.security import encrypt_credential
    from app.routers.publishing import MetaSelectPageRequest, meta_select_page

    user_id = uuid.uuid4()
    client = _client(user_id)
    pending = MagicMock()
    pending.platform = "meta_pending"
    pending.encrypted_credentials = encrypt_credential(json.dumps({
        "long_lived_token": "l",
        "pages": [{"id": "p1", "name": "Page", "access_token": "pt", "instagram_user_id": "ig1", "instagram_username": "acme"}],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }))
    with _Router(
        client,
        **{
            "app.routers.publishing.get_connections_for_client": AsyncMock(return_value=[pending]),
            "app.routers.publishing.meta_integration.discover_threads_user_id": AsyncMock(return_value="t1"),
            "app.routers.publishing.delete_connection": AsyncMock(),
        },
    ) as r:
        await meta_select_page(client.id, MetaSelectPageRequest(page_id="p1"), {"user_id": str(user_id)}, AsyncMock())
    calls = r.calls()
    assert set(calls) == {"instagram", "facebook_page", "threads"}
    assert calls["instagram"] == SIGN_IN_NO_LIFETIME and calls["facebook_page"] == SIGN_IN_NO_LIFETIME
    acquired = datetime.fromisoformat(_stored_cred(r, "threads")["token_acquired_at"])
    assert calls["threads"]["token_expires_at"] == acquired + timedelta(days=60)
    assert calls["threads"]["clear_reconnect"] is True


async def test_github_connect_clears_the_mark():
    from app.routers.publishing import GitHubConnectRequest, connect_github

    user_id = uuid.uuid4()
    client = _client(user_id)
    with _Router(
        client,
        **{
            "app.routers.publishing.github_integration.get_installation_token": AsyncMock(
                return_value={"token": "t", "expires_at": "2026-12-11T13:00:00Z"}
            ),
            "app.routers.publishing.settings.GITHUB_APP_CLIENT_SECRET": "",
            "app.routers.publishing._check_installation_without_sign_in": AsyncMock(),
            "app.routers.publishing._own_github_credentials": AsyncMock(return_value=[]),
            "app.routers.publishing.lock_github_credential": AsyncMock(return_value=None),
        },
    ) as r:
        await connect_github(client.id, GitHubConnectRequest(installation_id="123"), {"user_id": str(user_id)}, AsyncMock())
    assert r.calls()["github_pages"] == SIGN_IN_NO_LIFETIME


async def test_saving_wordpress_credentials_clears_the_mark():
    from app.routers.publishing import ConnectionCreate, create_platform_connection

    user_id = uuid.uuid4()
    client = _client(user_id)
    with _Router(
        client,
        **{"app.routers.publishing.wordpress_integration.validate_credentials": AsyncMock()},
    ) as r:
        await create_platform_connection(
            client.id,
            ConnectionCreate(platform="wordpress", site_url="https://wp.example.com", credential="pw"),
            {"user_id": str(user_id)},
            AsyncMock(),
        )
    assert r.calls()["wordpress"] == SIGN_IN_NO_LIFETIME


# ── token refresh ─────────────────────────────────────────────────────────────


async def test_x_refresh_success_clears_the_mark_with_the_new_tokens():
    from app.services.publishing import _refresh_x_token_if_needed

    stored = MagicMock()
    stored.updated_at = datetime(2026, 12, 11, 9, 0)
    upsert = AsyncMock(return_value=stored)
    mark = AsyncMock()
    with (
        _publish_state("x", LOADED_AT, reason="refresh_failed") as state,
        patch("app.services.publishing.twitter_integration.refresh_access_token", AsyncMock(
            return_value={"access_token": "new", "refresh_token": "r2", "expires_in": 7200, "scope": "tweet.write media.write"}
        )),
        patch("app.services.publishing.upsert_connection", upsert),
        patch("app.services.publishing.mark_reconnect_needed", mark),
    ):
        updated = await _refresh_x_token_if_needed({"access_token": "old", "refresh_token": "r1"}, AsyncMock(), uuid.uuid4())
        # The guard follows the new row, and the cleared mark is remembered.
        assert state.by_platform["x"].updated_at == stored.updated_at
        assert state.by_platform["x"].reconnect_reason is None
    assert updated["access_token"] == "new"
    assert upsert.await_args.kwargs == {
        "token_expires_at": None, "clear_reconnect": True, "granted_scopes": ["tweet.write", "media.write"],
    }
    mark.assert_not_awaited()


async def test_x_refresh_without_scope_keeps_the_stored_scopes():
    from app.services.publishing import _refresh_x_token_if_needed

    upsert = AsyncMock()
    with (
        patch("app.services.publishing.twitter_integration.refresh_access_token", AsyncMock(
            return_value={"access_token": "new"}
        )),
        patch("app.services.publishing.upsert_connection", upsert),
    ):
        await _refresh_x_token_if_needed({"access_token": "old", "refresh_token": "r1"}, AsyncMock(), uuid.uuid4())
    assert "granted_scopes" not in upsert.await_args.kwargs


@pytest.mark.parametrize("status", [400, 401, 403])
async def test_x_refresh_refused_marks_refresh_failed_against_the_loaded_row(status):
    from app.services.publishing import _refresh_x_token_if_needed

    mark = AsyncMock(return_value=True)
    client_id = uuid.uuid4()
    cred = {"access_token": "old", "refresh_token": "r1"}
    with (
        _publish_state("x", LOADED_AT),
        patch("app.services.publishing.twitter_integration.refresh_access_token", AsyncMock(
            side_effect=PlatformError("X", status, "invalid_request")
        )),
        patch("app.services.publishing.mark_reconnect_needed", mark),
    ):
        result = await _refresh_x_token_if_needed(cred, AsyncMock(), client_id)
    assert result is cred
    assert mark.await_args.args == (client_id, "x", "refresh_failed")
    assert mark.await_args.kwargs == {"loaded_updated_at": LOADED_AT}


@pytest.mark.parametrize("side_effect", [
    PlatformError("X", 429, "slow down"),
    PlatformError("X", 0, "no answer"),
    PlatformError("X", 200, "token refresh returned no access_token"),
    PlatformError("X", 500, "down"),
    PlatformError("X", 503, "down"),
    httpx.ConnectError("boom"),
])
async def test_x_refresh_rate_limit_outage_or_odd_answer_never_marks(side_effect):
    from app.services.publishing import _refresh_x_token_if_needed

    mark = AsyncMock()
    with (
        _publish_state("x", LOADED_AT),
        patch("app.services.publishing.twitter_integration.refresh_access_token", AsyncMock(side_effect=side_effect)),
        patch("app.services.publishing.mark_reconnect_needed", mark),
    ):
        await _refresh_x_token_if_needed({"access_token": "old", "refresh_token": "r1"}, AsyncMock(), uuid.uuid4())
    mark.assert_not_awaited()


async def test_a_refusal_with_no_loaded_row_never_marks():
    from app.services.publishing import _refresh_x_token_if_needed

    mark = AsyncMock()
    with (
        patch("app.services.publishing.twitter_integration.refresh_access_token", AsyncMock(
            side_effect=PlatformError("X", 400, "invalid_grant")
        )),
        patch("app.services.publishing.mark_reconnect_needed", mark),
    ):
        await _refresh_x_token_if_needed({"access_token": "old", "refresh_token": "r1"}, AsyncMock(), uuid.uuid4())
    mark.assert_not_awaited()


async def test_x_refresh_failed_mark_never_breaks_the_refresh_path():
    from app.services.publishing import _refresh_x_token_if_needed

    cred = {"access_token": "old", "refresh_token": "r1"}
    with (
        _publish_state("x", LOADED_AT),
        patch("app.services.publishing.twitter_integration.refresh_access_token", AsyncMock(
            side_effect=PlatformError("X", 401, "revoked")
        )),
        patch("app.services.publishing.mark_reconnect_needed", AsyncMock(side_effect=RuntimeError("down"))),
    ):
        assert await _refresh_x_token_if_needed(cred, AsyncMock(), uuid.uuid4()) is cred


async def test_threads_renewal_success_stores_new_expiry_and_clears_in_one_write():
    from app.services.publishing import _refresh_threads_token_if_needed

    upsert = AsyncMock()
    old = (datetime.now(timezone.utc) - timedelta(days=55)).isoformat()
    with (
        patch("app.services.publishing.threads_auth_integration.renew_long_lived_token", AsyncMock(return_value="new")),
        patch("app.services.publishing.upsert_connection", upsert),
    ):
        updated = await _refresh_threads_token_if_needed(
            {"user_access_token": "old", "token_acquired_at": old}, AsyncMock(), uuid.uuid4()
        )
    acquired = datetime.fromisoformat(updated["token_acquired_at"])
    assert upsert.await_args.args[2] == "threads"
    assert upsert.await_args.kwargs == {"token_expires_at": acquired + timedelta(days=60), "clear_reconnect": True}


async def test_threads_renewal_refused_marks_refresh_failed():
    from app.services.publishing import _refresh_threads_token_if_needed

    mark = AsyncMock(return_value=True)
    old = (datetime.now(timezone.utc) - timedelta(days=55)).isoformat()
    cred = {"user_access_token": "old", "token_acquired_at": old}
    with (
        _publish_state("threads", LOADED_AT),
        patch("app.services.publishing.threads_auth_integration.renew_long_lived_token", AsyncMock(
            side_effect=PlatformError("threads", 400, "expired")
        )),
        patch("app.services.publishing.mark_reconnect_needed", mark),
    ):
        assert await _refresh_threads_token_if_needed(cred, AsyncMock(), uuid.uuid4()) is cred
    assert mark.await_args.args[1:] == ("threads", "refresh_failed")


async def test_threads_renewal_rate_limited_does_not_mark():
    from app.services.publishing import _refresh_threads_token_if_needed

    mark = AsyncMock()
    old = (datetime.now(timezone.utc) - timedelta(days=55)).isoformat()
    with (
        _publish_state("threads", LOADED_AT),
        patch("app.services.publishing.threads_auth_integration.renew_long_lived_token", AsyncMock(
            side_effect=PlatformError("threads", 429, "slow")
        )),
        patch("app.services.publishing.mark_reconnect_needed", mark),
    ):
        await _refresh_threads_token_if_needed({"user_access_token": "o", "token_acquired_at": old}, AsyncMock(), uuid.uuid4())
    mark.assert_not_awaited()


# ── publish refused as signed out, and success clearing ───────────────────────


def _campaign():
    c = MagicMock()
    c.id = uuid.uuid4()
    c.client_id = uuid.uuid4()
    c.status = "approved"
    c.x_post = "post"
    c.linkedin_post = "post"
    c.instagram_caption = "caption"
    c.image_url = "https://cdn.example.com/a.jpg"
    return c


def _conn(platform, creds, reason=None):
    from app.core.security import encrypt_credential

    conn = MagicMock()
    conn.platform = platform
    conn.encrypted_credentials = encrypt_credential(json.dumps(creds))
    conn.updated_at = LOADED_AT
    conn.reconnect_reason = reason
    return conn


WP_CREDS = {"site_url": "https://wp.example.com", "username": "a", "credential": "p"}


async def _run_retry(campaign, conn, publish_mock, mark=None, clear=None):
    from contextlib import ExitStack

    from app.services.publishing import dispatch_publish_for_platform

    with ExitStack() as stack:
        for p in (
            patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
            patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=conn)),
            patch("app.services.publishing._reject_unpublishable_format", AsyncMock(return_value=None)),
            patch("app.services.publishing.wordpress_integration.publish_post", publish_mock),
            patch("app.services.publishing._remember_blog_link", AsyncMock()),
            patch("app.services.publishing.mark_reconnect_needed", mark or AsyncMock(return_value=True)),
            patch("app.services.publishing.clear_reconnect_mark", clear or AsyncMock(return_value=True)),
        ):
            stack.enter_context(p)
        return await dispatch_publish_for_platform(AsyncMock(), campaign.id, "wordpress")


async def test_retry_publish_401_marks_signed_out_against_the_loaded_row():
    campaign = _campaign()
    mark = AsyncMock(return_value=True)
    result = await _run_retry(
        campaign, _conn("wordpress", WP_CREDS),
        AsyncMock(side_effect=PlatformError("WordPress", 401, "not logged in")), mark=mark,
    )
    assert "401" in result["wordpress"]
    assert mark.await_args.args == (campaign.client_id, "wordpress", "signed_out")
    assert mark.await_args.kwargs == {"loaded_updated_at": LOADED_AT}


async def test_retry_publish_other_errors_do_not_mark():
    mark = AsyncMock()
    await _run_retry(
        _campaign(), _conn("wordpress", WP_CREDS),
        AsyncMock(side_effect=PlatformError("WordPress", 403, "forbidden")), mark=mark,
    )
    mark.assert_not_awaited()


async def test_successful_publish_clears_a_signed_out_mark():
    campaign = _campaign()
    clear = AsyncMock(return_value=True)
    result = await _run_retry(
        campaign, _conn("wordpress", WP_CREDS, reason="signed_out"), AsyncMock(return_value="https://wp/p"), clear=clear,
    )
    assert result == {"wordpress": "success"}
    assert clear.await_args.args == (campaign.client_id, "wordpress")
    assert clear.await_args.kwargs == {"loaded_updated_at": LOADED_AT}


async def test_successful_publish_without_a_mark_writes_nothing():
    clear = AsyncMock()
    await _run_retry(_campaign(), _conn("wordpress", WP_CREDS), AsyncMock(return_value="https://wp/p"), clear=clear)
    clear.assert_not_awaited()


async def test_failed_publish_never_clears_a_mark():
    clear = AsyncMock()
    await _run_retry(
        _campaign(), _conn("wordpress", WP_CREDS, reason="refresh_failed"),
        AsyncMock(side_effect=PlatformError("WordPress", 500, "down")), clear=clear,
    )
    clear.assert_not_awaited()


@pytest.mark.parametrize("status", [400, 401])
async def test_instagram_oauth_code_190_marks_signed_out(status):
    from contextlib import ExitStack

    from app.integrations import meta
    from app.services.publishing import dispatch_publish_for_platform

    campaign = _campaign()
    expired = meta._graph_error("instagram", _resp(status, {"error": {"message": "Session has expired", "code": 190}}))
    mark = AsyncMock(return_value=True)
    conn = _conn("instagram", {"instagram_user_id": "ig1", "page_access_token": "pt"})
    with ExitStack() as stack:
        for p in (
            patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
            patch("app.services.publishing.get_connection_for_platform", AsyncMock(return_value=conn)),
            patch("app.services.publishing._reject_unpublishable_format", AsyncMock(return_value=None)),
            patch("app.services.publishing._active_instagram_reel_leg", AsyncMock(return_value=None)),
            patch("app.services.publishing._active_instagram_carousel_leg", AsyncMock(return_value=None)),
            patch("app.services.publishing._active_instagram_story_leg", AsyncMock(return_value=None)),
            patch("app.services.publishing.meta_integration.publish_instagram_feed_post", AsyncMock(side_effect=expired)),
            patch("app.services.publishing.mark_reconnect_needed", mark),
        ):
            stack.enter_context(p)
        await dispatch_publish_for_platform(AsyncMock(), campaign.id, "instagram")
    assert mark.await_args.args == (campaign.client_id, "instagram", "signed_out")


async def test_facebook_oauth_code_190_marks_signed_out():
    from app.integrations import meta
    from app.services.publishing import _note_signed_out

    mark = AsyncMock(return_value=True)
    err = meta._graph_error("facebook_page", _resp(400, {"error": {"message": "expired", "code": 190}}))
    with _publish_state("facebook_page", LOADED_AT), patch("app.services.publishing.mark_reconnect_needed", mark):
        await _note_signed_out(MagicMock(), uuid.uuid4(), "facebook_page", err)
    assert mark.await_args.args[1:] == ("facebook_page", "signed_out")


async def test_threads_expired_answer_marks_signed_out():
    from app.integrations import meta
    from app.services.publishing import _note_signed_out

    mark = AsyncMock(return_value=True)
    err = meta._threads_error(_resp(400, {"error": {"message": "expired", "code": 190}}))
    with _publish_state("threads", LOADED_AT), patch("app.services.publishing.mark_reconnect_needed", mark):
        await _note_signed_out(MagicMock(), uuid.uuid4(), "threads", err)
    assert mark.await_args.args[1:] == ("threads", "signed_out")


async def test_meta_400_without_code_190_does_not_mark():
    from app.services.publishing import _note_signed_out

    mark = AsyncMock()
    err = PlatformError("instagram", 400, "Invalid parameter")
    err.graph_code = 100
    with _publish_state("instagram", LOADED_AT), patch("app.services.publishing.mark_reconnect_needed", mark):
        await _note_signed_out(MagicMock(), uuid.uuid4(), "instagram", err)
    mark.assert_not_awaited()


async def test_a_failed_mark_never_breaks_the_publish_result():
    from app.services.publishing import dispatch_publish

    campaign = _campaign()
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[_conn("wordpress", WP_CREDS)])),
        patch("app.services.publishing._reject_unpublishable_format", AsyncMock(return_value=None)),
        patch("app.services.publishing.wordpress_integration.publish_post", AsyncMock(
            side_effect=PlatformError("WordPress", 401, "not logged in")
        )),
        patch("app.services.publishing.mark_reconnect_needed", AsyncMock(side_effect=RuntimeError("db down"))),
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert "401" in results["wordpress"]


async def test_a_leg_publisher_401_marks_signed_out_after_recording_the_failure():
    """The X poll leg: the failure is recorded first, then the loaded row is marked."""
    from app.services.publishing import dispatch_publish

    campaign = _campaign()
    conn = _conn("x", {"access_token": "tok", "handle": "acme"})
    leg = MagicMock()
    leg.content = {"question": "Q?", "options": ["A", "B"], "duration_minutes": 60}
    order = []
    fail = AsyncMock(side_effect=lambda *a, **k: order.append("fail"))
    mark = AsyncMock(side_effect=lambda *a, **k: order.append("mark") or True)
    with (
        patch("app.services.publishing.get_campaign", AsyncMock(return_value=campaign)),
        patch("app.services.publishing.get_connections_for_client", AsyncMock(return_value=[conn])),
        patch("app.services.publishing.get_published_platforms_for_campaign", AsyncMock(return_value=set())),
        patch("app.services.publishing.get_campaign_post", AsyncMock(return_value=leg)),
        patch("app.services.publishing._refresh_x_token_if_needed", AsyncMock(side_effect=lambda creds, db, cid: creds)),
        patch("app.services.publishing.run_resumable_publish", AsyncMock(side_effect=PlatformError("X", 401, "Unauthorized"))),
        patch("app.services.publishing.set_publish_failure", fail),
        patch("app.services.publishing.mark_reconnect_needed", mark),
    ):
        results = await dispatch_publish(AsyncMock(), campaign.id, uuid.uuid4())
    assert "401" in results["x"]
    assert order == ["fail", "mark"]
    assert mark.await_args.args == (campaign.client_id, "x", "signed_out")
    assert mark.await_args.kwargs == {"loaded_updated_at": LOADED_AT}


async def test_publish_state_is_reset_after_dispatch():
    from app.services import publishing

    await _run_retry(_campaign(), _conn("wordpress", WP_CREDS), AsyncMock(return_value="https://wp/p"))
    assert publishing._loaded_connections.get() is None


# ── status API ────────────────────────────────────────────────────────────────


def _list_conn(platform, creds, **health):
    from app.core.security import encrypt_credential

    pc = MagicMock()
    pc.platform = platform
    pc.encrypted_credentials = encrypt_credential(json.dumps(creds))
    pc.token_expires_at = health.get("token_expires_at")
    pc.granted_scopes = health.get("granted_scopes")
    pc.reconnect_reason = health.get("reconnect_reason")
    return pc


async def _list(conns, *, org_enabled=True):
    from app.core.config import settings
    from app.routers.publishing import list_platform_connections

    user_id = uuid.uuid4()
    client = _client(user_id)
    db = MagicMock()
    factory = MagicMock(side_effect=AssertionError("GET must not write"))
    with (
        patch("app.routers.publishing.get_client", AsyncMock(return_value=client)),
        patch("app.routers.publishing.get_connections_for_client", AsyncMock(return_value=conns)),
        patch("app.db.repositories.platform_connections._health_session_factory", factory),
        patch.object(settings, "LINKEDIN_ORG_POSTING_ENABLED", org_enabled),
    ):
        response = await list_platform_connections(client.id, {"user_id": str(user_id)}, db)
    # Read-only: the request session is untouched and no health session opens.
    assert db.method_calls == []
    factory.assert_not_called()
    return response


async def test_status_api_reports_health_fields_and_org_flag():
    response = await _list([
        _list_conn("x", {"access_token": "a", "handle": "acme"}, granted_scopes=["tweet.write", "users.read", "offline.access"]),
        _list_conn("threads", {"username": "u"}, reconnect_reason="refresh_failed"),
        _list_conn("instagram", {"username": "i"}),
    ])
    assert response["linkedin_org_posting_enabled"] is True
    items = {i["platform"]: i for i in response["items"]}
    assert items["x"]["health"] == "missing_permission"
    assert items["x"]["missing_permissions"] == ["Upload media to X"]
    assert items["x"]["reconnect_reason"] is None and items["x"]["token_expires_at"] is None
    assert items["threads"]["health"] == "reconnect_needed"
    assert items["threads"]["reconnect_reason"] == "refresh_failed"
    assert items["instagram"]["health"] == "connected"
    assert items["instagram"]["missing_permissions"] == []
    assert "health" not in items["linkedin"]


async def test_status_api_org_flag_follows_settings():
    response = await _list([], org_enabled=False)
    assert response["linkedin_org_posting_enabled"] is False


async def test_status_api_reads_an_expired_linkedin_token_without_writing():
    past = datetime.now(timezone.utc) - timedelta(days=1)
    response = await _list([
        _list_conn("linkedin", {"access_token": "a", "name": "Ann", "scopes": "w_member_social"},
                   token_expires_at=past, granted_scopes=["w_member_social"]),
    ])
    li = next(i for i in response["items"] if i["platform"] == "linkedin")
    assert li["health"] == "reconnect_needed"
    assert li["reconnect_reason"] == "expired"
    assert li["token_expires_at"] == past.isoformat()


async def test_status_api_linkedin_company_page_permission_only_when_org_posting_is_on():
    conn = _list_conn("linkedin", {"access_token": "a", "name": "Ann", "target": "organization", "org_name": "Acme"},
                      granted_scopes=["w_member_social"])
    li = next(i for i in (await _list([conn]))["items"] if i["platform"] == "linkedin")
    assert li["health"] == "missing_permission"
    assert li["missing_permissions"] == ["Post to your LinkedIn Company Page"]
    li_off = next(i for i in (await _list([conn], org_enabled=False))["items"] if i["platform"] == "linkedin")
    assert li_off["health"] == "connected"


async def test_status_api_wordpress_com_under_wordpress_reads_its_own_health():
    response = await _list([
        _list_conn("wordpress-com", {"blog_url": "https://b.example.com"}, reconnect_reason="signed_out"),
    ])
    wp = next(i for i in response["items"] if i["platform"] == "wordpress")
    assert wp["connected_via"] == "wordpress-com"
    assert wp["health"] == "reconnect_needed"
    assert wp["reconnect_reason"] == "signed_out"


async def test_status_api_legacy_rows_read_connected():
    """Rows written before the migration (all NULL) show Connected."""
    response = await _list([_list_conn("x", {"access_token": "a", "handle": "acme"})])
    x = next(i for i in response["items"] if i["platform"] == "x")
    assert x["health"] == "connected"
