"""Friend requests, account presence and private match invitations."""

import sqlalchemy as sa
from alembic import op

revision = "0005_social"
down_revision = "0004_session_device"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "friendships",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "first_id", sa.Uuid(), sa.ForeignKey("auth_credentials.player_id"), nullable=False
        ),
        sa.Column(
            "second_id", sa.Uuid(), sa.ForeignKey("auth_credentials.player_id"), nullable=False
        ),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("first_id", "second_id", name="uq_friendship_pair"),
        sa.CheckConstraint("first_id < second_id", name="ck_friendship_order"),
        sa.CheckConstraint("requested_by IN (first_id, second_id)", name="ck_friendship_requester"),
        sa.CheckConstraint(
            "state IN ('pending', 'accepted', 'declined')", name="ck_friendship_state"
        ),
    )
    op.create_index("ix_friendships_second", "friendships", ["second_id"])
    op.create_table(
        "social_presence",
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("auth_sessions.session_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("status", sa.String(6), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('online', 'away')", name="ck_presence_status"),
    )
    op.create_table(
        "match_invites",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "friendship_id",
            sa.Uuid(),
            sa.ForeignKey("friendships.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "sender_id", sa.Uuid(), sa.ForeignKey("auth_credentials.player_id"), nullable=False
        ),
        sa.Column("state", sa.String(10), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("friendship_id", name="uq_match_invite_friendship"),
        sa.CheckConstraint(
            "state IN ('pending', 'accepted', 'closed')", name="ck_match_invite_state"
        ),
    )


def downgrade():
    op.drop_table("match_invites")
    op.drop_table("social_presence")
    op.drop_table("friendships")
