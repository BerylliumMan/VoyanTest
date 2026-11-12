"""058：ORM 元数据与数据库结构漂移检查。"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from app.db_models import Base

logger = logging.getLogger(__name__)


def inspect_schema(engine: Any) -> dict[str, list[str]]:
    """返回库中相对 ORM 元数据缺失的表/列/索引（只读）。"""
    inspector = sa.inspect(engine)
    existing_tables = set(inspector.get_table_names())
    missing_tables: list[str] = []
    missing_columns: list[str] = []
    missing_indexes: list[str] = []

    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            missing_tables.append(table.name)
            continue
        try:
            cols = {c["name"] for c in inspector.get_columns(table.name)}
        except Exception:  # noqa: BLE001
            cols = set()
        for column in table.columns:
            if column.name not in cols:
                missing_columns.append(f"{table.name}.{column.name}")
        try:
            idx = {i["name"] for i in inspector.get_indexes(table.name)}
        except Exception:  # noqa: BLE001
            idx = set()
        for index in table.indexes:
            if index.name and index.name not in idx:
                missing_indexes.append(index.name)

    return {
        "missing_tables": sorted(missing_tables),
        "missing_columns": sorted(missing_columns),
        "missing_indexes": sorted(missing_indexes),
    }


def is_clean(report: dict[str, list[str]]) -> bool:
    return not any(report.values())


async def inspect_schema_async(async_engine: Any) -> dict[str, list[str]]:
    async with async_engine.connect() as conn:
        return await conn.run_sync(inspect_schema)


async def _cli(check: bool, url: str | None) -> int:
    from app.config import get_settings

    database_url = url or get_settings().database_url
    if not database_url:
        print("DATABASE_URL 未配置")
        return 2
    engine = create_async_engine(database_url, poolclass=sa.pool.NullPool)
    try:
        report = await inspect_schema_async(engine)
    finally:
        await engine.dispose()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if check and not is_clean(report):
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="检查数据库结构与 ORM 模型是否一致")
    parser.add_argument("--check", action="store_true", help="存在漂移时退出码 1")
    parser.add_argument("--url", default=None, help="覆盖 DATABASE_URL")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_cli(args.check, args.url)))


if __name__ == "__main__":
    main()
