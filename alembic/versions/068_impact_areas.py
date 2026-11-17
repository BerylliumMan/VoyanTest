"""068: impact areas and GitLab integrations."""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "068_impact_areas"
down_revision: Union[str, Sequence[str], None] = "065_plan_completion"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("gitlab_integrations", "impact_areas")


def upgrade() -> None:
    from app.database import Base
    from app.models import impact  # noqa: F401

    Base.metadata.create_all(bind=op.get_bind(), tables=[Base.metadata.tables[t] for t in TABLES])


def downgrade() -> None:
    for name in TABLES:
        op.execute(f'DROP TABLE IF EXISTS "{name}"')
