"""059: project-level API concurrency limit."""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "059_project_concurrency"
down_revision: Union[str, Sequence[str], None] = "058_schema_sync"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE projects ADD COLUMN IF NOT EXISTS max_concurrency INTEGER")


def downgrade() -> None:
    op.execute("ALTER TABLE projects DROP COLUMN IF EXISTS max_concurrency")
