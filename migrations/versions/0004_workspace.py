"""Direct library snapshots, personalization, deletion and processing events."""
import sqlalchemy as sa
from alembic import op

revision = "0004_workspace"
down_revision = "0003_shared_speakers"


def upgrade():
    op.add_column("web_users", sa.Column("avatar_file_id", sa.String(32), nullable=True))
    op.add_column("web_jobs", sa.Column("started_at", sa.Float(), nullable=True))
    op.add_column("web_jobs", sa.Column("settled_at", sa.Float(), nullable=True))
    op.add_column("web_jobs", sa.Column("cleanup_after", sa.Float(), nullable=True))
    for table in ("web_libraries", "web_speakers", "web_meetings"):
        op.add_column(table, sa.Column("deleted", sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table("web_meetings") as batch:
        batch.alter_column("preset_snapshot", new_column_name="library_snapshot", existing_type=sa.JSON())
    op.drop_table("web_presets")
    op.create_table(
        "web_processing_events",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("created", sa.Float(), nullable=False),
        sa.Column("user_id", sa.String(32)), sa.Column("meeting_id", sa.String(32)),
        sa.Column("job_id", sa.String(32)), sa.Column("run_id", sa.String(80)),
        sa.Column("stage", sa.String(100), nullable=False),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("message", sa.Text(), nullable=False), sa.Column("details", sa.JSON(), nullable=False),
    )
    for column in ("created", "user_id", "meeting_id", "job_id", "run_id"):
        op.create_index(f"ix_web_processing_events_{column}", "web_processing_events", [column])


def downgrade():
    raise RuntimeError("Restore a verified backup: removed presets cannot be reconstructed")
