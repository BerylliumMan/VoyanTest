"""069：测试数据池与环境隔离

Revision ID: 069_data_pools
Revises: 068_impact_areas
"""
from alembic import op

revision = "069_data_pools"
down_revision = "068_impact_areas"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.database import Base
    from app import db_models  # noqa: F401  确保模型已注册

    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, tables=[
        db_models.TestDataPool.__table__,
        db_models.TestDataItem.__table__,
    ])


def downgrade() -> None:
    op.drop_table("test_data_items")
    op.drop_table("test_data_pools")
