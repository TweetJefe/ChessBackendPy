"""Remember the optional client-supplied device label for each session."""

import sqlalchemy as sa
from alembic import op

revision = "0004_session_device"
down_revision = "0003_recovery"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("auth_sessions", sa.Column("device_name", sa.String(80), nullable=True))


def downgrade():
    op.drop_column("auth_sessions", "device_name")
