"""Initial Yanxu schema, including queue, research, evidence and artifact tables."""
from alembic import op

from app.frozen_0001 import FrozenBase

revision = "20261212_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    FrozenBase.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade():
    FrozenBase.metadata.drop_all(bind=op.get_bind(), checkfirst=True)
