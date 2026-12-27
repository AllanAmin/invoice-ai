"""search by meaning: one vector per invoice instead of per page"""
import pgvector.sqlalchemy
import sqlalchemy as sa
from alembic import op

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('invoices', sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=True))
    op.drop_column('document_pages', 'embedding')


def downgrade() -> None:
    op.add_column('document_pages', sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=True))
    op.drop_column('invoices', 'embedding')
