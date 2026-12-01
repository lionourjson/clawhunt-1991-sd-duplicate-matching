"""Create supply-demand items and pair decisions."""
from alembic import op
import sqlalchemy as sa

revision = "0001_sd_duplicates"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sd_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("kind_type", sa.String(length=96), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("embedding", sa.JSON(), nullable=True),
        sa.Column("close_reason", sa.String(length=32), nullable=True),
        sa.Column("duplicate_of", sa.Uuid(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("site_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.CheckConstraint("kind IN ('request', 'capability')", name="ck_sd_items_kind"),
        sa.CheckConstraint(
            "status IN ('draft', 'pending_review', 'published', 'closed', 'rejected')",
            name="ck_sd_items_status",
        ),
        sa.ForeignKeyConstraint(["duplicate_of"], ["sd_items.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sd_items_org_id", "sd_items", ["org_id"])
    op.create_index("ix_sd_items_site_id", "sd_items", ["site_id"])
    op.create_index("ix_sd_items_scope_created", "sd_items", ["org_id", "site_id", "created_at"])
    op.create_table(
        "sd_duplicate_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("left_item_id", sa.Uuid(), nullable=False),
        sa.Column("right_item_id", sa.Uuid(), nullable=False),
        sa.Column("decision", sa.String(length=24), nullable=False),
        sa.Column("decided_by", sa.String(length=64), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("site_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.CheckConstraint("left_item_id < right_item_id", name="ck_sd_duplicate_pair_order"),
        sa.CheckConstraint("decision = 'not_duplicate'", name="ck_sd_duplicate_decision"),
        sa.ForeignKeyConstraint(["left_item_id"], ["sd_items.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["right_item_id"], ["sd_items.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "site_id", "left_item_id", "right_item_id", name="uq_sd_duplicate_pair"),
    )
    op.create_index("ix_sd_duplicate_decisions_org_id", "sd_duplicate_decisions", ["org_id"])
    op.create_index("ix_sd_duplicate_decisions_site_id", "sd_duplicate_decisions", ["site_id"])


def downgrade() -> None:
    op.drop_table("sd_duplicate_decisions")
    op.drop_index("ix_sd_items_scope_created", table_name="sd_items")
    op.drop_index("ix_sd_items_site_id", table_name="sd_items")
    op.drop_index("ix_sd_items_org_id", table_name="sd_items")
    op.drop_table("sd_items")
