"""069b：服务虚拟化

Revision ID: 069_virtual_services
Revises: 069_data_pools
"""
from alembic import op

revision = "069_virtual_services"
down_revision = "069_data_pools"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.database import Base
    from app import db_models  # noqa: F401

    Base.metadata.create_all(bind=op.get_bind(), tables=[db_models.VirtualService.__table__])


def downgrade() -> None:
    op.drop_table("virtual_services")
