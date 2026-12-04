"""rename eclipse source to NASA Eclipse Web Site

Revision ID: 6eb682c24ded
Revises: 9ddcac899927
Create Date: 2026-12-05 00:20:13.940354

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6eb682c24ded'
down_revision: Union[str, Sequence[str], None] = '9ddcac899927'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ECLIPSE_TYPES = ("SOLAR_ECLIPSE", "LUNAR_ECLIPSE")
OLD_SOURCE = "NASA"
NEW_SOURCE = "NASA Eclipse Web Site"

# migrare de date, fara schimbari de schema: source face parte din cheia unica
# (source, external_id), deci eclipsele salvate cu vechiul nume trebuie
# actualizate, altfel urmatorul import le-ar duplica


def rename_source(old: str, new: str) -> None:
    op.execute(
        sa.text("UPDATE astronomical_events SET source = :new "
                "WHERE source = :old AND event_type IN (:solar, :lunar)")
        .bindparams(new=new, old=old, solar=ECLIPSE_TYPES[0], lunar=ECLIPSE_TYPES[1])
    )


def upgrade() -> None:
    """Rename the source of eclipse events."""
    rename_source(OLD_SOURCE, NEW_SOURCE)


def downgrade() -> None:
    """Restore the previous source name of eclipse events."""
    rename_source(NEW_SOURCE, OLD_SOURCE)
