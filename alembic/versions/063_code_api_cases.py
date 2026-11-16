"""063: code repo auto-generate API cases flag."""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "063_code_api_cases"
down_revision: Union[str, Sequence[str], None] = "062_runtime_governance"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE code_repo_bindings "
        "ADD COLUMN IF NOT EXISTS auto_generate_cases BOOLEAN NOT NULL DEFAULT FALSE"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE code_repo_bindings DROP COLUMN IF EXISTS auto_generate_cases")
