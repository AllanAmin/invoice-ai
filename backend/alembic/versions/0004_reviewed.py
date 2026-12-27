"""remember who approved an invoice"""
import sqlalchemy as sa
from alembic import op

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('invoices', sa.Column('reviewed_by', sa.Integer(), nullable=True))
    op.add_column('invoices', sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key('fk_invoices_reviewed_by', 'invoices', 'users', ['reviewed_by'], ['id'])


def downgrade() -> None:
    op.drop_constraint('fk_invoices_reviewed_by', 'invoices', type_='foreignkey')
    op.drop_column('invoices', 'reviewed_at')
    op.drop_column('invoices', 'reviewed_by')
