"""remove the NEO events imported from NeoWs

Revision ID: b7c41d2e9a60
Revises: adf9879f79de
Create Date: 2026-12-28 01:10:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'b7c41d2e9a60'
down_revision: Union[str, Sequence[str], None] = 'adf9879f79de'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# migrare de date, fara schimbari de schema: NEO vin acum de la JPL, cu alti
# identificatori, deci apropierile din NeoWs ar aparea de doua ori
NEOWS_EVENTS = "SELECT id FROM astronomical_events WHERE event_type = 'NEO' AND source = 'NASA NeoWs'"


def upgrade() -> None:
    """Delete the NeoWs events, their messages and the asteroids left without approaches."""
    op.execute(f"DELETE FROM outbox WHERE event_id IN ({NEOWS_EVENTS})")
    op.execute(f"DELETE FROM neo_approaches WHERE event_id IN ({NEOWS_EVENTS})")
    op.execute("DELETE FROM astronomical_events WHERE event_type = 'NEO' AND source = 'NASA NeoWs'")
    op.execute("DELETE FROM asteroids WHERE NOT EXISTS "
               "(SELECT 1 FROM neo_approaches WHERE neo_approaches.asteroid_id = asteroids.id)")


def downgrade() -> None:
    """Nothing to do: the schema is the same and the deleted events cannot be restored."""
