"""Shared speaker catalog and reusable library memberships."""
from alembic import op
import sqlalchemy as sa

revision = "0003_shared_speakers"
down_revision = "0002_admin_passwords"


def upgrade():
    op.add_column("web_speakers", sa.Column("owner_id", sa.String(32), nullable=True))
    op.execute(sa.text("UPDATE web_speakers SET owner_id = (SELECT owner_id FROM web_libraries WHERE web_libraries.id = web_speakers.library_id)"))
    with op.batch_alter_table("web_speakers") as batch:
        batch.alter_column("owner_id", existing_type=sa.String(32), nullable=False)
        batch.alter_column("library_id", existing_type=sa.String(32), nullable=True)
        batch.create_foreign_key("fk_web_speakers_owner", "web_users", ["owner_id"], ["id"])
        batch.create_index("ix_web_speakers_owner_id", ["owner_id"])
    op.create_table(
        "web_library_speakers",
        sa.Column("library_id", sa.String(32), sa.ForeignKey("web_libraries.id"), primary_key=True),
        sa.Column("speaker_id", sa.String(32), sa.ForeignKey("web_speakers.id"), primary_key=True),
    )


def downgrade():
    raise RuntimeError("Shared speakers cannot be moved back safely; restore a verified backup")
