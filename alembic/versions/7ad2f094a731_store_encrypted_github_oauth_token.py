"""store encrypted GitHub OAuth tokens for active sessions

Revision ID: 7ad2f094a731
Revises: 1fe1cec74e19
Create Date: 2026-10-27 15:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "7ad2f094a731"
down_revision: Union[str, Sequence[str], None] = "1fe1cec74e19"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "user_sessions",
        sa.Column("github_access_token_encrypted", sa.String(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("user_sessions", "github_access_token_encrypted")
