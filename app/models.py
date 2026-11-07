"""ORM 模型：Python 类与 SQLite 表之间的映射。"""

from datetime import date, datetime, timezone

from sqlalchemy import Date, DateTime, ForeignKey, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class OrderDB(Base):
    __tablename__ = "orders"

    order_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(32), nullable=False)
    product_name: Mapped[str] = mapped_column(String(100), nullable=False)
    delivery_status: Mapped[str] = mapped_column(String(30), nullable=False)
    promised_delivery_date: Mapped[date] = mapped_column(Date, nullable=False)


class TicketDB(Base):
    __tablename__ = "tickets"

    ticket_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    order_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("orders.order_id"), nullable=False, index=True
    )
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")


class TicketEventDB(Base):
    """工单状态变化审计记录；必须与工单状态更新一起提交。"""

    __tablename__ = "ticket_events"

    event_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    ticket_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("tickets.ticket_id"), nullable=False, index=True
    )
    old_status: Mapped[str] = mapped_column(String(20), nullable=False)
    new_status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class IdempotencyRecordDB(Base):
    """防重复提交：每位客户同一个请求键只对应一张工单。"""

    __tablename__ = "idempotency_records"

    # 复合主键同时保证 customer_id + request_key 的唯一性。
    customer_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    request_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ticket_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("tickets.ticket_id"), nullable=True
    )


class PendingTicketActionDB(Base):
    """用户确认前的待执行操作；操作状态和最终工单在同一事务提交。"""

    __tablename__ = "pending_ticket_actions"

    action_id: Mapped[str] = mapped_column(String(34), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    order_id: Mapped[str] = mapped_column(String(32), ForeignKey("orders.order_id"), nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    created_at: Mapped[int] = mapped_column(nullable=False)  # UTC Unix seconds
    expires_at: Mapped[int] = mapped_column(nullable=False)
    ticket_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("tickets.ticket_id"), nullable=True
    )


class AgentWorkflowDB(Base):
    """阶段8：持久化的多轮售后申请工作流；不保存原始用户对话。"""

    __tablename__ = "agent_workflows"

    workflow_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    order_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    action_id: Mapped[str | None] = mapped_column(
        String(34), ForeignKey("pending_ticket_actions.action_id"), nullable=True
    )
    version: Mapped[int] = mapped_column(nullable=False, default=0)
    created_at: Mapped[int] = mapped_column(nullable=False)
    updated_at: Mapped[int] = mapped_column(nullable=False)


class AgentWorkflowStepDB(Base):
    """每次状态转移的可审计记录，不记录完整Prompt或用户原文。"""

    __tablename__ = "agent_workflow_steps"

    step_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("agent_workflows.workflow_id"), nullable=False, index=True
    )
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    sequence: Mapped[int] = mapped_column(nullable=False)
    old_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_state: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[int] = mapped_column(nullable=False)
