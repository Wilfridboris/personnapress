"""close public api access to tables

Revision ID: c194ebfad44f
Revises: a9d4c6e2b7f1
Create Date: 2026-12-24 15:07:00

Supabase serves every table of the public schema through its own REST API and
grants the public roles (anon, authenticated) access to new tables. The anon
key is sent to browsers for video uploads, so it must open no table. The app
never uses that API: it connects as the owner of the tables, which neither the
revoked rights nor row level security without policies affects.

No table, column or row changes. On a plain Postgres without the Supabase roles
only row level security is turned on.
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c194ebfad44f'
down_revision: Union[str, Sequence[str], None] = 'a9d4c6e2b7f1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Every table the app owns, so also apscheduler_jobs (created by the
    # scheduler, not by a migration) and alembic_version. The default rights
    # cover tables the app creates later.
    op.execute(
        """
        DO $$
        DECLARE
            item record;
            api_role text;
        BEGIN
            FOR item IN
                SELECT c.oid::regclass AS name, c.relkind, c.relowner = current_user::regrole AS owned
                FROM pg_class c
                WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
            LOOP
                IF NOT item.owned THEN
                    RAISE WARNING 'not closed, owned by another role: %', item.name;
                    CONTINUE;
                END IF;
                IF item.relkind IN ('r', 'p') THEN
                    EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', item.name);
                END IF;
                FOR api_role IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated') LOOP
                    EXECUTE format(
                        'REVOKE ALL ON %s %s FROM %I',
                        CASE WHEN item.relkind = 'S' THEN 'SEQUENCE' ELSE 'TABLE' END, item.name, api_role
                    );
                END LOOP;
            END LOOP;
            FOR api_role IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated') LOOP
                EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM %I', api_role);
                EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM %I', api_role);
            END LOOP;
        END
        $$
        """
    )


def downgrade() -> None:
    """Nothing to undo: giving the public API access to the tables again is never wanted."""
