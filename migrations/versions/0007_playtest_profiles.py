"""Один постоянный игровой профиль может участвовать в нескольких волнах."""

import sqlalchemy as sa
from alembic import op

revision = "0007_playtest_profiles"
down_revision = "0006_playtests"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("playtest_accounts_pkey", "playtest_accounts", type_="primary")
    op.create_primary_key(
        "playtest_accounts_pkey", "playtest_accounts", ["player_id", "playtest_id"]
    )


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT count(*) FROM (SELECT player_id FROM playtest_accounts "
            "GROUP BY player_id HAVING count(*) > 1) AS multiple_waves"
        )
    ):
        raise RuntimeError("Cannot downgrade profiles participating in multiple waves")
    op.drop_constraint("playtest_accounts_pkey", "playtest_accounts", type_="primary")
    op.create_primary_key("playtest_accounts_pkey", "playtest_accounts", ["player_id"])
