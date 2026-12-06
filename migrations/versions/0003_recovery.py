"""Store an optional digest for a player's offline recovery key."""

import sqlalchemy as sa
from alembic import op

revision = "0003_recovery"
down_revision = "0002_auth"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("auth_credentials", sa.Column("recovery_key_hash", sa.String(64), nullable=True))
    op.create_check_constraint(
        "ck_auth_recovery_hash", "auth_credentials", "recovery_key_hash ~ '^[0-9a-f]{64}$'"
    )


def downgrade():
    op.drop_constraint("ck_auth_recovery_hash", "auth_credentials", type_="check")
    op.drop_column("auth_credentials", "recovery_key_hash")
