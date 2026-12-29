"""count plan usage for the current period only

Revision ID: 09055409acd5
Revises: 2aa62cd3cde3
Create Date: 2026-12-28 14:21:29.801251

Story 36-4b. ``campaigns_used`` and ``roadmaps_used`` only ever went up, so
they hold everything since sign-up. Lower them once to what was made since the
current billing period started. A counter is never raised, and image use is
left alone because nothing dates it; it starts at 0 with the next period.
The app resets all three from now on (``_store_billing_period``).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '09055409acd5'
down_revision: Union[str, Sequence[str], None] = '2aa62cd3cde3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_SINCE_THE_PERIOD_STARTED = {
    "campaigns_used": """
        SELECT COUNT(*) FROM campaigns c JOIN clients cl ON cl.id = c.client_id
        WHERE cl.user_id = subscriptions.user_id AND c.created_at >= subscriptions.billing_cycle_start
    """,
    "roadmaps_used": """
        SELECT COUNT(*) FROM roadmaps r
        WHERE r.user_id = subscriptions.user_id AND r.created_at >= subscriptions.billing_cycle_start
    """,
}


def lower_counters(bind) -> None:
    for column, count in _SINCE_THE_PERIOD_STARTED.items():
        bind.execute(sa.text(
            f"UPDATE subscriptions SET {column} = ({count}) "
            f"WHERE billing_cycle_start IS NOT NULL AND {column} > ({count})"
        ))


def upgrade() -> None:
    lower_counters(op.get_bind())


def downgrade() -> None:
    """The old totals are not kept; nothing to undo."""
