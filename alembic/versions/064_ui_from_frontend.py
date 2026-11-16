"""064: frontend repo bindings, ui pages, links, generation sessions."""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "064_ui_from_frontend"
down_revision: Union[str, Sequence[str], None] = "063_code_api_cases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = (
    "ui_generation_sessions",
    "ui_page_case_links",
    "ui_pages",
    "frontend_repo_bindings",
)


def upgrade() -> None:
    from app.database import Base
    from app.models import ui_page  # noqa: F401

    Base.metadata.create_all(bind=op.get_bind(), tables=[Base.metadata.tables[t] for t in TABLES])


def downgrade() -> None:
    for name in TABLES:
        op.execute(f'DROP TABLE IF EXISTS "{name}"')
