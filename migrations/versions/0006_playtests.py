"""Подключить внешнюю идентичность участника без пароля и регистрации."""

import sqlalchemy as sa
from alembic import op

revision = "0006_playtests"
down_revision = "0005_social"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("auth_credentials", "password_hash", nullable=True)
    op.create_table(
        "playtest_accounts",
        sa.Column(
            "player_id", sa.Uuid(), sa.ForeignKey("auth_credentials.player_id"), primary_key=True
        ),
        sa.Column("playtest_id", sa.String(48), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    # Не превращать внешние профили в обычные аккаунты и не удалять их прогресс.
    connection = op.get_bind()
    if connection.scalar(
        sa.text("SELECT count(*) FROM auth_credentials WHERE password_hash IS NULL")
    ):
        raise RuntimeError("Cannot downgrade while passwordless playtest accounts exist")
    op.drop_table("playtest_accounts")
    op.alter_column("auth_credentials", "password_hash", nullable=False)
