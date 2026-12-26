"""remember which pages the AI has finished"""
import sqlalchemy as sa
from alembic import op

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('document_pages', sa.Column('extracted', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('documents', sa.Column('pages_extracted', sa.Integer(), server_default='0', nullable=False))


def downgrade() -> None:
    op.drop_column('documents', 'pages_extracted')
    op.drop_column('document_pages', 'extracted')
