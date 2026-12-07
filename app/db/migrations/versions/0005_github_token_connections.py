"""GitHub connections with the organization's own token (no server-wide GitHub App needed)

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("github_installations") as b:
        b.alter_column("github_installation_id", existing_type=sa.BigInteger(), nullable=True)
        b.add_column(sa.Column("auth_type", sa.String(length=20), nullable=False, server_default="app"))
        b.add_column(sa.Column("token_ciphertext", sa.Text(), nullable=True))
        b.add_column(sa.Column("token_hint", sa.String(length=20), nullable=True))
        b.add_column(sa.Column("token_login", sa.String(length=200), nullable=True))
        b.add_column(sa.Column("last_polled_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("github_installations") as b:
        for c in ("last_polled_at", "token_login", "token_hint", "token_ciphertext", "auth_type"):
            b.drop_column(c)
        b.alter_column("github_installation_id", existing_type=sa.BigInteger(), nullable=False)
