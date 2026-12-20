"""Add the recipient-owned project Inbox, including unstamped create_all databases."""

from alembic import op
from sqlalchemy import text
from sqlmodel import SQLModel

revision = "0054_project_inbox"
down_revision = "0053_revision_delivery_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from stackos.db.models import InboxMessage

    SQLModel.metadata.tables[InboxMessage.__tablename__].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    if op.get_bind().execute(text("SELECT 1 FROM inbox_messages LIMIT 1")).first():
        raise RuntimeError("Cannot downgrade a populated project Inbox")
    op.drop_table("inbox_messages")
