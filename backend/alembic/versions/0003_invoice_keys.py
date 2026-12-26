"""simplified names and numbers, to find the same invoice quickly"""
import sqlalchemy as sa
from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name, source in (('number_key', 'invoice_number'), ('supplier_key', 'supplier_name'), ('customer_key', 'customer_name')):
        op.add_column('invoices', sa.Column(name, sa.String(length=255), nullable=True))
        # Good enough for old rows. New rows get theirs from app/models.py.
        op.execute(f"UPDATE invoices SET {name} = NULLIF(lower(regexp_replace({source}, '[^[:alnum:]]', '', 'g')), '')")
    op.create_index('ix_invoices_number_key', 'invoices', ['number_key'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_invoices_number_key', table_name='invoices')
    for name in ('customer_key', 'supplier_key', 'number_key'):
        op.drop_column('invoices', name)
