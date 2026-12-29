"""Story 36-4b: the one-time correction of the usage counters, on real SQL."""
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa


def _migration():
    path = next(Path("alembic/versions").glob("*_count_plan_usage_for_the_current_period_.py"))
    spec = importlib.util.spec_from_file_location("usage_counter_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def bind():
    engine = sa.create_engine("sqlite://")
    with engine.connect() as conn:
        for statement in (
            "CREATE TABLE subscriptions (user_id TEXT, billing_cycle_start TEXT, "
            "campaigns_used INT, roadmaps_used INT, image_gen_used INT)",
            "CREATE TABLE clients (id TEXT, user_id TEXT)",
            "CREATE TABLE campaigns (client_id TEXT, created_at TEXT)",
            "CREATE TABLE roadmaps (user_id TEXT, created_at TEXT)",
        ):
            conn.execute(sa.text(statement))
        yield conn
    engine.dispose()


def _customer(bind, name, *, start="2026-12-10", used=(0, 0, 0), campaigns=(), roadmaps=()):
    bind.execute(
        sa.text("INSERT INTO subscriptions VALUES (:u, :s, :c, :r, :i)"),
        {"u": name, "s": start, "c": used[0], "r": used[1], "i": used[2]},
    )
    bind.execute(sa.text("INSERT INTO clients VALUES (:c, :u)"), {"c": f"{name}-client", "u": name})
    for day in campaigns:
        bind.execute(sa.text("INSERT INTO campaigns VALUES (:c, :d)"), {"c": f"{name}-client", "d": day})
    for day in roadmaps:
        bind.execute(sa.text("INSERT INTO roadmaps VALUES (:u, :d)"), {"u": name, "d": day})


def _used(bind, name):
    return tuple(bind.execute(
        sa.text("SELECT campaigns_used, roadmaps_used, image_gen_used FROM subscriptions WHERE user_id = :u"),
        {"u": name},
    ).one())


def test_only_what_was_made_in_this_period_counts(bind):
    _customer(
        bind, "blocked", used=(10, 1, 7),
        campaigns=["2026-10-01"] * 8 + ["2026-12-10", "2026-12-20"], roadmaps=["2026-11-01"],
    )
    _customer(bind, "other", used=(3, 2, 1), campaigns=["2026-12-11"] * 3, roadmaps=["2026-12-12"] * 2)

    _migration().lower_counters(bind)

    assert _used(bind, "blocked") == (2, 0, 7)
    assert _used(bind, "other") == (3, 2, 1)


def test_a_counter_is_never_raised(bind):
    _customer(bind, "low", used=(1, 0, 0), campaigns=["2026-12-11"] * 4, roadmaps=["2026-12-12"])

    _migration().lower_counters(bind)

    assert _used(bind, "low") == (1, 0, 0)


def test_without_a_period_start_nothing_changes(bind):
    _customer(bind, "none", start=None, used=(9, 1, 4))

    _migration().lower_counters(bind)

    assert _used(bind, "none") == (9, 1, 4)
