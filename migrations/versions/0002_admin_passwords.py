"""Remove email recovery; administrators now set account passwords directly."""
from alembic import op
import sqlalchemy as sa

revision = "0002_admin_passwords"
down_revision = "0001_web"


def upgrade():
    op.execute(sa.text("UPDATE web_jobs SET status = 'cancelled', cancel = true, error = 'Email recovery has been removed' WHERE kind = 'reset_email' AND status IN ('pending', 'queued', 'running')"))
    op.drop_table("web_password_resets")


def downgrade():
    raise RuntimeError("Email recovery is disabled; restore a verified backup to roll back")
