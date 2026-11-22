"""track repositories explicitly added to Schema Guard

Revision ID: 892c56fd21a0
Revises: 7ad2f094a731
Create Date: 2026-10-27 15:55:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "892c56fd21a0"
down_revision: Union[str, Sequence[str], None] = "7ad2f094a731"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "repositories",
        sa.Column(
            "is_selected",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.alter_column("repositories", "is_selected", server_default=None)


def downgrade() -> None:
    op.drop_column("repositories", "is_selected")
