"""058: sync schema with ORM metadata (idempotent).

This revision makes ``alembic upgrade head`` able to materialize the runtime
schema.  It is intentionally additive: missing tables are created, missing
columns are added as nullable, and missing indexes are created.  Destructive
changes still require a hand-written revision.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db_models import Base

revision: str = "058_schema_sync"
down_revision: Union[str, Sequence[str], None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_columns(inspector: sa.engine.Inspector, table: str) -> set[str]:
    try:
        return {c["name"] for c in inspector.get_columns(table)}
    except Exception:  # noqa: BLE001
        return set()


def upgrade() -> None:
    bind = op.get_bind()
    # 1) 缺失表一次性建出（含新表索引）
    Base.metadata.create_all(bind=bind)

    inspector = sa.inspect(bind)
    preparer = bind.dialect.identifier_preparer
    existing_tables = set(inspector.get_table_names())

    # 2) 已有表补缺失列
    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        existing = _existing_columns(inspector, table.name)
        for column in table.columns:
            if column.name in existing:
                continue
            op.add_column(
                table.name,
                sa.Column(column.name, column.type, nullable=True),
            )

    # 3) 缺失索引（create_all 只对新表生效）
    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        known = {idx["name"] for idx in inspector.get_indexes(table.name)}
        for index in table.indexes:
            if not index.name or index.name in known:
                continue
            cols = ", ".join(preparer.quote(c.name) for c in index.columns)
            op.execute(
                f"CREATE INDEX IF NOT EXISTS {preparer.quote(index.name)} "
                f"ON {preparer.quote(table.name)} ({cols})"
            )


def downgrade() -> None:
    # 只增不删；回退由人工 revision 处理。
    pass
