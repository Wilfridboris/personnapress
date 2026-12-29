"""keep only counts of facebook comments in post_metrics

Revision ID: 01ec99fa7a64
Revises: 34be9a2c8b80
Create Date: 2026-12-28 17:34:29.266627

Story 36-5b. The release before it asked Facebook for the comments of a post
together with their number, so ``post_metrics.raw`` holds what other people
wrote, with their names. Only the number is used. This removes the rest.

The old code reads nothing of what goes, so it can run on. It changes only the
rows that have such texts, and no other column: publishing does not use this
table. What the old code still writes until its restart, the first sweep of the
new code cleans the same way (``post_metrics.adopt_old_readings``). There is no
way back, and none is needed.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '01ec99fa7a64'
down_revision: Union[str, Sequence[str], None] = '34be9a2c8b80'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    cleaned = op.get_bind().execute(sa.text("""
        UPDATE post_metrics
        SET raw = raw #- '{_object,comments,data}' #- '{_object,comments,paging}'
        WHERE platform = 'facebook_page'
          AND (raw #> '{_object,comments,data}' IS NOT NULL OR raw #> '{_object,comments,paging}' IS NOT NULL)
    """)).rowcount
    print(f"Facebook readings that keep only the number of comments: {cleaned}")


def downgrade() -> None:
    """Nothing to undo: the texts are gone, and no code reads them."""
