"""Alembic autogenerate filters.

Exportable predicates for ``context.configure(include_name=...)`` so future
autogenerate runs never emit a ``drop_table('apscheduler_jobs')`` diff.
APScheduler owns that table at runtime; it must never be touched by migrations.
"""


def include_name(name: str, type_: str, parent_names: object) -> bool:
    """Return False only for the ``apscheduler_jobs`` table; pass everything else.

    Wired into both ``run_migrations_offline`` and ``do_run_migrations`` in
    ``alembic/env.py`` via ``include_name=include_name``.
    """
    if type_ == "table" and name == "apscheduler_jobs":
        return False
    return True


def include_object(object_: object, name: str, type_: str, reflected: bool, compare_to: object) -> bool:
    """Never let autogenerate drop a table the SQLAlchemy metadata does not own.

    A table that exists in the database (``reflected``) but has no model
    counterpart (``compare_to is None``) belongs to something else: APScheduler's
    job store today, any extension or manually managed table tomorrow.
    Autogenerate would otherwise emit ``op.drop_table`` for it, which is how
    migration 5c08a8909153 ended up dropping ``apscheduler_jobs``. Removing a
    model therefore needs a hand-written ``drop_table``; that is deliberate.

    Indexes are not filtered here: the fix for unmodeled indexes is to declare
    them on the model (see the ``post_metrics`` indexes in models.py), so a
    genuinely removed index is still detected.
    """
    if type_ == "table" and reflected and compare_to is None:
        return False
    return True
