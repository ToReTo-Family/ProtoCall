"""Persistent DiarizationLM defaults and meeting processing preferences."""
import sqlalchemy as sa
from alembic import op

revision = "0005_refinement_options"
down_revision = "0004_workspace"


def upgrade():
    op.add_column("web_meetings", sa.Column("processing_options", sa.JSON(), nullable=False, server_default="{}"))
    op.create_table("web_application_settings", sa.Column("key", sa.String(100), primary_key=True),
                    sa.Column("value", sa.JSON(), nullable=False))


def downgrade():
    op.drop_table("web_application_settings")
    op.drop_column("web_meetings", "processing_options")
