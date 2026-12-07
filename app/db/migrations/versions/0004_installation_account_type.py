"""github_installations.account_type (User | Organization) for the dashboard's GitHub connections

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("github_installations", sa.Column("account_type", sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column("github_installations", "account_type")
