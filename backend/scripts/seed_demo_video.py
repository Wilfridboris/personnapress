"""Local only: seed the fictional demo account the homepage demo film is captured from.

Writes one demo user (``demo-video@example.com``) and only rows that
belong to it: an active Agency subscription, one Client whose website is
``https://example.com`` with a full voice profile, fake-token connections for
X, LinkedIn, Instagram, Facebook and Threads on that Client only, one Campaign
waiting for approval, three approved Campaigns scheduled in the coming week,
and one transcribed recording with its transcript and four suggested clips.

Every run replaces the demo user's rows; no other user, Client or connection
is read or changed. The password is generated on the first run and kept in
the git-ignored ``video/.demo-credentials.json``; it is never printed.

Refuses to run unless the database and storage the app is configured with
(``settings.DATABASE_URL`` and ``settings.SUPABASE_URL``) are on localhost or
127.0.0.1.

The scheduled Campaigns are approved, so a backend whose scheduler is on will
try to publish them (with fake tokens) once they are due. Capture with
``scripts/run_api_no_scheduler.py`` and run ``--remove`` as the last step.
``--remove`` deletes every demo row, the uploaded cover and the demo user.

    cd video && npm run make-recording      (once, writes out/demo-recording.mp4)
    cd backend
    set -a && . ./.env.test.local && set +a
    .venv/Scripts/python -m scripts.seed_demo_video
    .venv/Scripts/python -m scripts.seed_demo_video --remove
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import secrets
import struct
import sys
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

LOCAL_HOSTS = {"localhost", "127.0.0.1"}

# A reserved documentation domain (RFC 2606): fictional, and accepted by the API's email validation
# (which rejects special-use names such as .test, so such an address could not sign in).
DEMO_EMAIL = "demo-video@example.com"
REPO = Path(__file__).resolve().parents[2]
CREDENTIALS_FILE = REPO / "video" / ".demo-credentials.json"
RECORDING_FILE = REPO / "video" / "out" / "demo-recording.mp4"
RECORDING_META = REPO / "video" / "out" / "demo-recording.json"
COVER_FILE = REPO / "video" / "out" / "demo-cover.png"
# The single source of the recording's script, timing and format (DemoRecording.tsx and make-recording.mjs read it too).
TALK_FILE = REPO / "video" / "src" / "recording" / "talk.json"
COVER_BUCKET = "generated-images"
COVER_OBJECT = "demo-video/cover.png"
# The calendar is captured in this zone (capture.mjs reads it from the credentials file).
DEMO_TIMEZONE = "America/New_York"
# The clip editor's shortest clip.
MIN_CLIP_SECONDS = 15.0


def _host(url: str | None) -> str:
    """The URL's hostname, or "" when it is empty or does not parse."""
    if not url:
        return ""
    try:
        return urlparse(url.replace("+asyncpg", "")).hostname or ""
    except ValueError:
        return ""


def check_local(database_url: str | None, supabase_url: str | None) -> None:
    """Exit non-zero unless both URLs name localhost or 127.0.0.1 (an empty or unparseable host refuses)."""
    for name, url in (("DATABASE_URL", database_url), ("SUPABASE_URL", supabase_url)):
        host = _host(url)
        if host not in LOCAL_HOSTS:
            raise SystemExit(
                f"Refusing to run: {name} host is {host or 'empty or unreadable'!r}, not localhost or 127.0.0.1. "
                "Nothing was written."
            )


def _guard_local() -> None:
    """Checks the values the session and storage actually use, before anything connects."""
    from app.core.config import settings  # noqa: PLC0415

    check_local(settings.DATABASE_URL, settings.SUPABASE_URL)


# ---------------------------------------------------------------------------
# Fingerprint (same "v1" scheme as frontend/lib/clipping/fingerprint.ts)

_SAMPLE = 64 * 1024
_SAMPLES = 16
_WHOLE = 1024 * 1024


def file_fingerprint(path: Path) -> str:
    size = path.stat().st_size
    if size <= 0:
        raise SystemExit(f"{path} is empty.")
    if size <= _WHOLE:
        ranges = [(0, size)]
    else:
        last = size - _SAMPLE
        ranges = [((last * i) // (_SAMPLES - 1), (last * i) // (_SAMPLES - 1) + _SAMPLE) for i in range(_SAMPLES)]
    digest = hashlib.sha256()
    digest.update(struct.pack("<Q", size))
    with path.open("rb") as fh:
        for start, end in ranges:
            fh.seek(start)
            digest.update(fh.read(end - start))
    return f"v1:{size}:{digest.hexdigest()}"


# ---------------------------------------------------------------------------
# Demo content (fictional; the business is "Example Advisory" at example.com)

CLIENT_NAME = "Example Advisory"
WEBSITE = "https://example.com"

VOICE_PROFILE = {
    "tone": ["Direct", "Warm", "Practical", "Plain-spoken"],
    "cadence": {
        "avg_sentence_length": 14,
        "variation_pattern": "Short punchy lines between longer explanations",
        "paragraph_structure": "Two to three sentences, one idea each",
    },
    "banned_jargon": ["synergy", "leverage", "best-in-class", "game-changer"],
    "target_audience": "Founders and team leads at small B2B software companies",
    "sentence_length_avg": 14,
    "sentence_length_stdev": 6,
    "sentence_rhythm": "varied",
    "paragraph_density": "airy",
    "contraction_frequency": "frequent",
    "list_preference": "sometimes",
    "low_confidence": False,
    "casing_style": "standard",
    "comma_density": "light",
    "exclamation_frequency": "never",
    "ellipsis_usage": False,
    "parenthetical_usage": "rare",
    "pronoun_preference": "second_person",
    "formality_scale": 4,
    "humor_style": "dry",
    "vocabulary_complexity": "plain",
    "example_style": "story",
    "specificity_preference": "mixed",
    "opening_pattern": "problem",
    "closing_pattern": "one_liner",
    "header_style": "statement",
    "post_structure_template": "Name the problem, tell a short story, give one thing to try this week.",
    "signature_phrases": ["Start with the first week.", "Make the next step obvious."],
    "voice_anchor_sentences": [
        "Most customers decide in the first week whether your product is worth the effort.",
        "Nobody reads the welcome email. They read the first thing that helps.",
    ],
    "anti_pattern_example": "Unlock seamless onboarding synergy with our best-in-class framework.",
    "voice_brief": (
        "Writes like a calm advisor talking to one founder across the table: short sentences, "
        "plain words, a real story before any advice, and one concrete step to finish."
    ),
}

PENDING_BRAIN_DUMP = (
    "New customers sign up, poke around for a day, then go quiet. Most of it is the first week: "
    "too many setup steps, a welcome email nobody reads, and no clear first win. "
    "I want a post on fixing week one: cut setup to the one step that matters, "
    "send one helpful email, and book a short call with every new account."
)

PENDING_BLOG = """<h1>Why customers go quiet in their first week</h1>
<p>Most customers decide in the first week whether your product is worth the effort. If they go quiet by Friday, they rarely come back.</p>
<p>The cause is almost never the product. It is the path to the first win.</p>
<h2>Cut setup to the one step that matters</h2>
<p>Look at every step between sign-up and the first useful result. Keep the one that produces that result. Move the rest to later, when the customer already trusts you.</p>
<h2>Send one helpful email, not a welcome</h2>
<p>Nobody reads the welcome email. They read the first thing that helps. Replace the tour with a short note that answers the question every new customer has on day two.</p>
<h2>Talk to every new account</h2>
<p>A short call in the first week tells you more than a dashboard. You hear where they got stuck, in their words, and you can fix it the same day.</p>
<h2>Start with the first week</h2>
<p>You do not need a new onboarding program. Pick the step that matters, write the one email, and book the calls. Make the next step obvious.</p>
"""

PENDING_POSTS = {
    "linkedin_post": (
        "Most customers decide in the first week whether your product is worth the effort.\n\n"
        "When they go quiet, it is rarely the product. It is the path to the first win.\n\n"
        "Three things to try this week:\n"
        "- Cut setup to the one step that produces a result\n"
        "- Replace the welcome email with one that answers the day-two question\n"
        "- Book a short call with every new account\n\n"
        "Start with the first week."
    ),
    "x_post": (
        "Customers don't go quiet because of your product. They go quiet because the first win is too far away.\n\n"
        "Cut setup to the one step that matters. Make the next step obvious."
    ),
    "instagram_caption": (
        "Your first week is your real onboarding.\n\n"
        "One setup step. One helpful email. One short call.\n\n"
        "That's the whole plan. Start with the first week."
    ),
    "facebook_post": (
        "If new customers sign up and then go quiet, look at their first week before anything else. "
        "Keep the one setup step that gets them a result, send one email that actually helps, "
        "and talk to every new account. Make the next step obvious."
    ),
    "threads_post": (
        "Nobody reads the welcome email.\n\n"
        "They read the first thing that helps. Write that one instead."
    ),
}

SCHEDULED = [
    {
        "weekday": 1,
        "hour": 9,
        "brain_dump": "A note on writing the one onboarding email that customers actually read on day two.",
        "blog_title": "The one onboarding email customers read",
        "linkedin_post": "Nobody reads the welcome email. They read the first thing that helps. Here is how to write that one.",
        "x_post": "Skip the welcome email. Send the one that answers the day-two question.",
        "instagram_caption": "One email. One question answered. That's your welcome.",
        "facebook_post": "The welcome email gets skipped. The helpful one gets read. Write the helpful one.",
        "threads_post": "Your welcome email is a tour. Your customer wanted an answer.",
    },
    {
        "weekday": 3,
        "hour": 11,
        "brain_dump": "Why a short call with every new account beats another dashboard.",
        "blog_title": "Talk to every new account",
        "linkedin_post": "A short call in the first week tells you more than a dashboard. You hear where they got stuck, in their words.",
        "x_post": "Dashboards show you where customers stop. A short call tells you why.",
        "instagram_caption": "Book the call. Hear it in their words.",
        "facebook_post": "Before you build another report, call your newest customer and ask where they got stuck.",
        "threads_post": "The fastest onboarding research is a short call with someone who signed up yesterday.",
    },
    {
        "weekday": 5,
        "hour": 10,
        "brain_dump": "Finding the one setup step that produces the first result, and moving the rest to later.",
        "blog_title": "Find the one setup step that matters",
        "linkedin_post": "List every step between sign-up and the first useful result. Keep the one that produces it. Move the rest to later.",
        "x_post": "Every setup step you remove gets a customer closer to the first win.",
        "instagram_caption": "One step to the first result. Everything else can wait.",
        "facebook_post": "Look at your setup checklist. Which step actually produces a result? Keep that one first.",
        "threads_post": "Setup can wait until the customer trusts you. The first result can't.",
    },
]



def load_talk() -> dict:
    """The recording's script and timing from video/src/recording/talk.json."""
    try:
        talk = json.loads(TALK_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"Missing {TALK_FILE}.") from None
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{TALK_FILE} is not valid JSON ({exc}).") from None
    for key in ("talk", "leadSeconds", "tailSeconds", "seconds"):
        if key not in talk:
            raise SystemExit(f"{TALK_FILE} has no {key!r}.")
    return talk


# Each clip spans whole sentences and lasts at least 15 seconds (the editor's minimum).
CLIPS = [
    {
        "phrase": "Most customers decide in the first week",
        "until": "first win closer.",
        "title": "Customers decide in week one",
        "hook": "Most customers decide in the first week whether your product is worth the effort.",
        "score": 92,
        "reason": "A strong opening claim that stands on its own without context.",
    },
    {
        "phrase": "Look at every step",
        "until": "rest to later.",
        "title": "Keep the one setup step that matters",
        "hook": "Look at every step between sign-up and the first useful result.",
        "score": 86,
        "reason": "One clear instruction viewers can act on today.",
    },
    {
        "phrase": "Then rewrite the welcome email.",
        "until": "on day two.",
        "title": "Nobody reads the welcome email",
        "hook": "Nobody reads the welcome email.",
        "score": 81,
        "reason": "A short, surprising line with a practical follow-up.",
    },
    {
        "phrase": "Finally, talk to every",
        "until": "next step obvious.",
        "title": "Talk to every new account",
        "hook": "A short call tells you where they got stuck, in their words.",
        "score": 74,
        "reason": "A concrete habit with a clear benefit, easy to quote.",
    },
]


def _find(tokens: list[str], words: list[str], start: int, what: str) -> int:
    for i in range(start, len(tokens) - len(words) + 1):
        if tokens[i : i + len(words)] == words:
            return i
    raise SystemExit(f"The talk script has no {what} {' '.join(words)!r}. Check CLIPS against talk.json.")


def build_transcript(
    duration: float, talk: str, lead: float, tail: float, clips: list[dict] | None = None
) -> tuple[dict, dict, str, list[tuple[float, float]]]:
    """Evenly timed words over the recording, sentence segments, and clip ranges."""
    clips = CLIPS if clips is None else clips
    tokens = talk.split()
    if not tokens:
        raise SystemExit("The talk script is empty.")
    if duration <= lead + tail:
        raise SystemExit(
            f"The recording is {duration:g} s, too short for {lead:g} s lead plus {tail:g} s tail. "
            "Raise seconds in talk.json and re-run make-recording."
        )
    span = (duration - lead - tail) / len(tokens)
    starts = [round(lead + i * span, 3) for i in range(len(tokens))]
    ends = [round(s + span * 0.82, 3) for s in starts]
    raws = [re.sub(r"[^\w']", "", t).lower() for t in tokens]

    seg_start, seg_end, seg_text, seg_first = [], [], [], []
    first = 0
    for i, tok in enumerate(tokens):
        if tok.endswith((".", "?", "!")):
            seg_start.append(starts[first])
            seg_end.append(ends[i])
            seg_text.append(" ".join(tokens[first : i + 1]))
            seg_first.append(first)
            first = i + 1

    ranges = []
    for clip in clips:
        a = _find(tokens, clip["phrase"].split(), 0, f"start phrase for clip {clip['title']!r}:")
        until = clip["until"].split()
        b = _find(tokens, until, a, f"end text for clip {clip['title']!r}:") + len(until) - 1
        start, end = starts[a], ends[b]
        if end - start < MIN_CLIP_SECONDS:
            raise SystemExit(
                f"Clip {clip['title']!r} is {end - start:.1f} s; the editor needs at least {MIN_CLIP_SECONDS:g} s. "
                "Extend its until text or lengthen the recording in talk.json."
            )
        ranges.append((start, end))

    words = {"v": 1, "start": starts, "end": ends, "raw": raws, "text": tokens}
    segments = {"v": 1, "start": seg_start, "end": seg_end, "text": seg_text, "first_word": seg_first}
    return words, segments, " ".join(tokens), ranges


def scheduled_days(today: date, offsets: list[int]) -> list[date]:
    """Days in one calendar week row (Sunday first): next week, or the week after when next week spans two months.

    The calendar is a month grid with blank cells outside the month, so one
    row must sit inside one month; every day is after today.
    """
    sunday = today + timedelta(days=7 - (today.weekday() + 1) % 7)
    days = [sunday + timedelta(days=o) for o in offsets]
    if days[0].month != days[-1].month or (sunday + timedelta(days=6)).month != sunday.month:
        sunday += timedelta(days=7)
        days = [sunday + timedelta(days=o) for o in offsets]
    return days


def scheduled_times(today: date, tz: ZoneInfo) -> list[datetime]:
    """Aware local times for SCHEDULED (DST safe: each is built from a wall-clock time in ``tz``)."""
    days = scheduled_days(today, [item["weekday"] for item in SCHEDULED])
    return [datetime.combine(d, time(item["hour"]), tzinfo=tz) for d, item in zip(days, SCHEDULED)]


def blog_for(title: str, line: str) -> str:
    return f"<h1>{title}</h1>\n<p>{line}</p>\n<p>Start with the first week. Make the next step obvious.</p>\n"


# ---------------------------------------------------------------------------


def _read_credentials() -> dict:
    """The credentials file, or {} when it is missing or unreadable (then a new password is written)."""
    if not CREDENTIALS_FILE.exists():
        return {}
    try:
        data = json.loads(CREDENTIALS_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        print(f"{CREDENTIALS_FILE.relative_to(REPO)} is not valid JSON: writing a new one with a new password.")
        return {}
    return data if isinstance(data, dict) else {}


def _password() -> str:
    data = _read_credentials()
    if data.get("email") == DEMO_EMAIL and data.get("password"):
        return data["password"]
    password = secrets.token_urlsafe(18)
    CREDENTIALS_FILE.parent.mkdir(parents=True, exist_ok=True)
    CREDENTIALS_FILE.write_text(json.dumps({"email": DEMO_EMAIL, "password": password}, indent=2) + "\n", encoding="utf-8")
    return password


# Ownership links that may exist without a foreign-key constraint: column -> parent table.
_OWNER_COLUMNS = {
    "user_id": "users",
    "client_id": "clients",
    "campaign_id": "campaigns",
    "recording_id": "source_recordings",
}


async def _delete_demo_rows(db, user_id: uuid.UUID, *, include_user: bool) -> None:
    """Delete every row that belongs to the demo user, children before parents.

    Rows are found from the user outwards: through foreign keys (pg_constraint,
    so a child such as a row keyed by clip_id is reached through clips) and
    through the uuid owner columns above. Only public BASE TABLEs are touched.
    The user row itself goes only with ``include_user``.
    """
    from sqlalchemy import text  # noqa: PLC0415
    from sqlalchemy.exc import IntegrityError  # noqa: PLC0415

    tables = {
        r[0]
        for r in (
            await db.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'")
            )
        ).all()
    }
    uuid_cols: dict[str, set[str]] = {}
    for t, c in (
        await db.execute(
            text(
                "SELECT c.table_name, c.column_name FROM information_schema.columns c "
                "JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
                "WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' AND c.data_type = 'uuid'"
            )
        )
    ).all():
        uuid_cols.setdefault(t, set()).add(c)

    # edges: (child table, child column, parent table, parent column), single-column links only.
    edges: set[tuple[str, str, str, str]] = set()
    for child, col, parent, pcol in (
        await db.execute(
            text(
                "SELECT cl.relname, ca.attname, pl.relname, pa.attname FROM pg_constraint k "
                "JOIN pg_class cl ON cl.oid = k.conrelid JOIN pg_namespace cn ON cn.oid = cl.relnamespace "
                "JOIN pg_class pl ON pl.oid = k.confrelid "
                "JOIN pg_attribute ca ON ca.attrelid = k.conrelid AND ca.attnum = k.conkey[1] "
                "JOIN pg_attribute pa ON pa.attrelid = k.confrelid AND pa.attnum = k.confkey[1] "
                "WHERE k.contype = 'f' AND cn.nspname = 'public' AND array_length(k.conkey, 1) = 1"
            )
        )
    ).all():
        if child in tables and parent in tables and col in uuid_cols.get(child, set()):
            edges.add((child, col, parent, pcol))
    for t, cols in uuid_cols.items():
        for col, parent in _OWNER_COLUMNS.items():
            if col in cols and parent in tables and t != parent:
                edges.add((t, col, parent, "id"))

    # Walk out from the user: ids[table] = ids to delete (tables with a uuid id),
    # direct[(table, col, parent)] for tables without one (deleted by their link).
    ids: dict[str, set] = {"users": {user_id}}
    direct: set[tuple[str, str, str]] = set()
    frontier = ["users"]
    while frontier:
        parent = frontier.pop()
        for child, col, p, pcol in edges:
            if p != parent or pcol != "id":
                continue
            if "id" not in uuid_cols.get(child, set()):
                direct.add((child, col, parent))
                continue
            found = {
                r[0]
                for r in (
                    await db.execute(text(f'SELECT id FROM "{child}" WHERE "{col}" = ANY(:ids)'), {"ids": list(ids[parent])})
                ).all()
            }
            new = found - ids.get(child, set())
            if new:
                ids.setdefault(child, set()).update(new)
                frontier.append(child)
    if not include_user:
        ids.pop("users")

    async def delete(table: str) -> None:
        try:
            async with db.begin_nested():
                if table in ids:
                    await db.execute(text(f'DELETE FROM "{table}" WHERE id = ANY(:ids)'), {"ids": list(ids[table])})
                for child, col, parent in direct:
                    if child == table:
                        await db.execute(
                            text(f'DELETE FROM "{child}" WHERE "{col}" = ANY(:ids)'), {"ids": list(ids.get(parent, set()) or [user_id])}
                        )
        except IntegrityError:
            raise
        except Exception as exc:  # noqa: BLE001 (re-raised with the table named)
            raise RuntimeError(f"Deleting demo rows from {table!r} failed: {exc}") from exc

    # Children first: a table goes once no other pending table references it.
    pending = set(ids) | {c for c, _, _ in direct}
    refs = {t: {c for c, _, p, _ in edges if p == t and c != t and c in pending} for t in pending}
    for _ in range(len(pending) + 3):
        if not pending:
            break
        ready = [t for t in pending if not (refs[t] & pending)] or sorted(pending)  # a cycle: try them all
        failed = set()
        for table in sorted(ready):
            try:
                await delete(table)
            except IntegrityError:
                failed.add(table)
        done = set(ready) - failed
        if not done:
            raise SystemExit(f"Could not clear demo rows (foreign keys still point at them) from: {', '.join(sorted(failed))}")
        pending -= done
    if pending:
        raise SystemExit(f"Could not clear demo rows from: {', '.join(sorted(pending))}")


async def remove() -> None:
    from sqlalchemy import select  # noqa: PLC0415

    from app.db.connection import async_session_factory  # noqa: PLC0415
    from app.db.repositories.models import User  # noqa: PLC0415
    from app.integrations.supabase_storage import delete_file  # noqa: PLC0415

    async with async_session_factory() as db:
        user = (await db.execute(select(User).where(User.email == DEMO_EMAIL))).scalar_one_or_none()
        if user:
            await _delete_demo_rows(db, user.id, include_user=True)
            await db.commit()
    try:
        await delete_file(COVER_BUCKET, COVER_OBJECT)
        cover = "and the uploaded cover"
    except Exception as exc:  # noqa: BLE001 (best effort: the object may never have been uploaded)
        cover = f"(the cover object was not deleted: {type(exc).__name__})"
    if user:
        print(f"Removed the demo user {DEMO_EMAIL}, every row that belonged to it, {cover}.")
    else:
        print(f"No demo user in the database. Tried the uploaded cover {cover}.")
    if CREDENTIALS_FILE.exists():
        print(
            f"{CREDENTIALS_FILE.relative_to(REPO)} is kept (git-ignored); the next seed reuses its password. "
            "Delete it to start over with a new one."
        )


async def seed() -> None:
    from sqlalchemy import select, text  # noqa: PLC0415

    from app.core.security import encrypt_credential  # noqa: PLC0415
    from app.db.repositories.media_items import ensure_media_item_for_url  # noqa: PLC0415
    from app.integrations.supabase_storage import upload_image_bytes  # noqa: PLC0415
    from app.db.connection import async_session_factory  # noqa: PLC0415
    from app.db.repositories.models import (  # noqa: PLC0415
        Campaign,
        CampaignPost,
        Clip,
        Client,
        Job,
        PlatformConnection,
        SourceRecording,
        SourceTranscript,
        Subscription,
        User,
        utcnow,
    )
    from app.services.auth_service import _hash_password  # noqa: PLC0415

    if not RECORDING_FILE.exists() or not RECORDING_META.exists() or not COVER_FILE.exists():
        raise SystemExit(f"Missing {RECORDING_FILE.parent}/demo-recording.mp4, .json or demo-cover.png. Run `npm run make-recording` in video/ first.")
    meta = json.loads(RECORDING_META.read_text(encoding="utf-8"))
    fingerprint = file_fingerprint(RECORDING_FILE)
    duration = float(meta["duration_seconds"])
    talk = load_talk()
    if abs(duration - float(talk["seconds"])) > 0.5:
        raise SystemExit("out/demo-recording.mp4 does not match talk.json. Run `npm run make-recording` in video/ again.")
    # Checked before anything is written: a bad script or clip list stops here.
    words, segments, text_all, ranges = build_transcript(
        duration, talk["talk"], float(talk["leadSeconds"]), float(talk["tailSeconds"])
    )
    tz = ZoneInfo(DEMO_TIMEZONE)
    times = scheduled_times(datetime.now(tz).date(), tz)

    password = _password()
    now = utcnow()

    async with async_session_factory() as db:
        user = (await db.execute(select(User).where(User.email == DEMO_EMAIL))).scalar_one_or_none()
        if user is None:
            user = User(email=DEMO_EMAIL)
            db.add(user)
        user.hashed_password = _hash_password(password)
        user.verified = True
        user.onboarding_completed = True
        user.onboarding_step = None
        await db.flush()

        await _delete_demo_rows(db, user.id, include_user=False)
        db.add(
            Subscription(
                user_id=user.id,
                plan_tier="agency",
                status="active",
                clients_count=1,
                campaigns_used=4,
                billing_cycle_start=now - timedelta(days=5),
                billing_cycle_end=now + timedelta(days=25),
            )
        )

        client = Client(
            user_id=user.id,
            name=CLIENT_NAME,
            website_url=WEBSITE,
            brand_voice_profile=VOICE_PROFILE,
            voice_samples=[],
        )
        db.add(client)
        await db.flush()

        far = (datetime.now(timezone.utc) + timedelta(days=365)).isoformat()
        fake = {
            "x": {"access_token": "demo-fake-token", "refresh_token": "demo-fake-refresh", "expires_at": far,
                  "handle": "exampleadvisory", "user_id": "1000000000000000099"},
            "linkedin": {"access_token": "demo-fake-token", "refresh_token": "demo-fake-refresh", "expires_at": far,
                         "person_id": "exampleadvisory", "target": "member"},
            "instagram": {"access_token": "demo-fake-token", "ig_user_id": "17840000000000099",
                          "page_id": "100000000000099", "username": "exampleadvisory", "expires_at": far},
            "facebook_page": {"access_token": "demo-fake-token", "page_id": "100000000000099",
                              "page_name": "Example Advisory", "expires_at": far},
            "threads": {"access_token": "demo-fake-token", "threads_user_id": "20000000000000099",
                        "username": "exampleadvisory", "expires_at": far},
        }
        for platform, creds in fake.items():
            db.add(
                PlatformConnection(
                    client_id=client.id,
                    platform=platform,
                    encrypted_credentials=encrypt_credential(json.dumps(creds)),
                )
            )

        pending = Campaign(
                client_id=client.id,
                brain_dump=PENDING_BRAIN_DUMP,
                blog_html=PENDING_BLOG,
                excerpt="Most customers decide in the first week whether your product is worth the effort.",
                meta_description="Why new customers go quiet in their first week, and three fixes to try this week.",
                status="pending_approval",
                skip_image=False,
                voice_score={"tone_score": 9, "cadence_score": 9, "jargon_violations": 0},
                created_at=now - timedelta(minutes=20),
                updated_at=now - timedelta(minutes=20),
                **PENDING_POSTS,
        )
        db.add(pending)
        await db.flush()
        # An Instagram post needs a featured image: upload the rendered cover to local storage.
        # Same object every run (the upload upserts), so a re-seed overwrites it.
        cover_url = await upload_image_bytes(COVER_FILE.read_bytes(), f"{COVER_BUCKET}/{COVER_OBJECT}")
        pending.image_url = cover_url
        pending.image_alt = "Cover card reading: Why customers go quiet in their first week"
        await db.flush()
        await ensure_media_item_for_url(
            db, campaign_id=pending.id, client_id=client.id, url=cover_url, alt=pending.image_alt
        )
        # One calendar week row, in the zone the capture uses (see scheduled_times).
        for item, at_local in zip(SCHEDULED, times):
            at_utc = at_local.astimezone(timezone.utc).replace(tzinfo=None)
            if at_utc <= now:
                raise SystemExit(f"Scheduled time {at_local.isoformat()} is not in the future.")
            scheduled = Campaign(
                    client_id=client.id,
                    brain_dump=item["brain_dump"],
                    blog_html=blog_for(item["blog_title"], item["linkedin_post"]),
                    status="approved",
                    skip_image=True,
                    scheduled_at=at_utc,
                    voice_score={"tone_score": 9, "cadence_score": 8, "jargon_violations": 0},
                    linkedin_post=item["linkedin_post"],
                    x_post=item["x_post"],
                    instagram_caption=item["instagram_caption"],
                    facebook_post=item["facebook_post"],
                    threads_post=item["threads_post"],
                    # The calendar shows one slip per post row; keep three per day so cells stay readable.
                    excluded_platforms=["instagram", "facebook_page"],
                    created_at=now - timedelta(days=1),
                    updated_at=now - timedelta(days=1),
            )
            db.add(scheduled)
            await db.flush()
            for platform, field in (("linkedin", "linkedin_post"), ("x", "x_post"), ("threads", "threads_post")):
                db.add(
                    CampaignPost(
                        campaign_id=scheduled.id,
                        client_id=client.id,
                        platform=platform,
                        post_format="feed",
                        content={"text": item[field]},
                    )
                )

        recording = SourceRecording(
            client_id=client.id,
            user_id=user.id,
            file_name=meta["file_name"],
            byte_size=RECORDING_FILE.stat().st_size,
            duration_seconds=duration,
            width=int(meta["width"]),
            height=int(meta["height"]),
            frame_rate=float(meta["fps"]),
            container="mp4",
            video_codec="h264",
            audio_codec="aac",
            has_audio=True,
            fingerprint=fingerprint,
            status="transcribed",
            audio_format="audio/webm",
            audio_part_count=1,
            audio_parts=[],
            audio_ready_at=now - timedelta(hours=2),
            audio_deleted_at=now - timedelta(hours=2),
            created_at=now - timedelta(hours=2),
            updated_at=now - timedelta(hours=2),
        )
        db.add(recording)
        await db.flush()

        db.add(
            SourceTranscript(
                recording_id=recording.id,
                client_id=client.id,
                provider="demo",
                model="demo",
                language="en",
                duration_seconds=duration,
                word_count=len(words["text"]),
                words=words,
                segments=segments,
                text=text_all,
            )
        )
        job = Job(
            client_id=client.id,
            user_id=user.id,
            job_type="clip_suggestion",
            status="complete",
            started_at=now - timedelta(hours=1, minutes=55),
            completed_at=now - timedelta(hours=1, minutes=54),
            attempt_count=1,
            result={"recording_id": str(recording.id), "windows_total": 1, "windows_done": 1},
        )
        db.add(job)
        await db.flush()
        for clip, (start, end) in zip(CLIPS, ranges):
            db.add(
                Clip(
                    recording_id=recording.id,
                    client_id=client.id,
                    user_id=user.id,
                    status="suggested",
                    origin="suggested",
                    start_seconds=start,
                    end_seconds=end,
                    title=clip["title"],
                    hook=clip["hook"],
                    score=clip["score"],
                    reason=clip["reason"],
                    suggestion_job_id=job.id,
                )
            )

        await db.commit()
        ids = {"client_id": str(client.id), "recording_id": str(recording.id)}
        pending_id = (
            await db.execute(
                text("SELECT id FROM campaigns WHERE client_id = :c AND status = 'pending_approval'"), {"c": client.id}
            )
        ).scalar_one()
        ids["pending_campaign_id"] = str(pending_id)

    data = _read_credentials()
    data.update(ids, timezone=DEMO_TIMEZONE, scheduled_month=times[0].strftime("%Y-%m"))
    CREDENTIALS_FILE.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Seeded {DEMO_EMAIL}: client {ids['client_id']}, campaign {ids['pending_campaign_id']}, recording {ids['recording_id']}.")
    print(f"Credentials and ids are in {CREDENTIALS_FILE.relative_to(REPO)} (git-ignored).")
    print(
        "\nWARNING: three APPROVED demo Campaigns now sit in the shared local database, due "
        + ", ".join(t.strftime("%a %d %b %H:%M %Z") for t in times)
        + ".\nA backend with its scheduler on will try to publish them. Capture with "
        "scripts/run_api_no_scheduler.py, then run `python -m scripts.seed_demo_video --remove`."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--remove", action="store_true", help="delete the demo rows instead of seeding them")
    args = parser.parse_args()
    _guard_local()
    asyncio.run(remove() if args.remove else seed())


if __name__ == "__main__":
    sys.exit(main())
