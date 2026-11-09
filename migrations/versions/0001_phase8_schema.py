"""Initial schema at the end of Phase 8.

Revision ID: p9_initial_0001
Revises:
"""
from alembic import op
import sqlalchemy as sa

revision = "p9_initial_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "orders",
        sa.Column("order_id", sa.String(32), primary_key=True),
        sa.Column("customer_id", sa.String(32), nullable=False),
        sa.Column("product_name", sa.String(100), nullable=False),
        sa.Column("delivery_status", sa.String(30), nullable=False),
        sa.Column("promised_delivery_date", sa.Date(), nullable=False),
    )
    op.create_table(
        "tickets",
        sa.Column("ticket_id", sa.String(32), primary_key=True),
        sa.Column("order_id", sa.String(32), sa.ForeignKey("orders.order_id"), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
    )
    op.create_index("ix_tickets_order_id", "tickets", ["order_id"])
    op.create_table(
        "ticket_events",
        sa.Column("event_id", sa.String(32), primary_key=True),
        sa.Column("ticket_id", sa.String(32), sa.ForeignKey("tickets.ticket_id"), nullable=False),
        sa.Column("old_status", sa.String(20), nullable=False),
        sa.Column("new_status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ticket_events_ticket_id", "ticket_events", ["ticket_id"])
    op.create_table(
        "idempotency_records",
        sa.Column("customer_id", sa.String(32), primary_key=True),
        sa.Column("request_key", sa.String(128), primary_key=True),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("ticket_id", sa.String(32), sa.ForeignKey("tickets.ticket_id"), nullable=True),
    )
    op.create_table(
        "pending_ticket_actions",
        sa.Column("action_id", sa.String(34), primary_key=True),
        sa.Column("customer_id", sa.String(32), nullable=False),
        sa.Column("order_id", sa.String(32), sa.ForeignKey("orders.order_id"), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.Column("ticket_id", sa.String(32), sa.ForeignKey("tickets.ticket_id"), nullable=True),
    )
    op.create_index("ix_pending_ticket_actions_customer_id", "pending_ticket_actions", ["customer_id"])
    op.create_table(
        "agent_workflows",
        sa.Column("workflow_id", sa.String(40), primary_key=True),
        sa.Column("customer_id", sa.String(32), nullable=False),
        sa.Column("state", sa.String(32), nullable=False),
        sa.Column("order_id", sa.String(32), nullable=True),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("action_id", sa.String(34), sa.ForeignKey("pending_ticket_actions.action_id"), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Integer(), nullable=False),
    )
    op.create_index("ix_agent_workflows_customer_id", "agent_workflows", ["customer_id"])
    op.create_table(
        "agent_workflow_steps",
        sa.Column("step_id", sa.String(40), primary_key=True),
        sa.Column("workflow_id", sa.String(40), sa.ForeignKey("agent_workflows.workflow_id"), nullable=False),
        sa.Column("event", sa.String(32), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("old_state", sa.String(32), nullable=True),
        sa.Column("new_state", sa.String(32), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
    )
    op.create_index("ix_agent_workflow_steps_workflow_id", "agent_workflow_steps", ["workflow_id"])


def downgrade() -> None:
    raise RuntimeError("Initial migration downgrade would delete business data; restore a backup instead")
