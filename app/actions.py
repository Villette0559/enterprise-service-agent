"""阶段5：用户确认后才执行写操作，草稿和最终操作均持久化到数据库。"""

from datetime import datetime, timezone
from time import time
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from app.auth import Actor, require_customer
from app.models import AgentWorkflowDB, AgentWorkflowStepDB, OrderDB, PendingTicketActionDB
from app.schemas import Ticket, TicketRequest
from app.services import create_ticket_in_transaction

ACTION_TTL_SECONDS = 10 * 60  # 10分钟；演示配置


def _utc_timestamp() -> int:
    return int(time())


def prepare_ticket_in_transaction(
    session: Session, actor: Actor, payload: TicketRequest
) -> dict[str, Any]:
    """调用者拥有事务；草稿插入与外层工作流状态一起提交或回滚。"""
    customer_id = require_customer(actor)
    now = _utc_timestamp()
    order = session.get(OrderDB, payload.order_id)
    if order is None or order.customer_id != customer_id:
        raise HTTPException(status_code=404, detail="订单不存在")
    action_id = f"A-{uuid4().hex.upper()}"
    session.add(
        PendingTicketActionDB(
            action_id=action_id,
            customer_id=customer_id,
            order_id=payload.order_id,
            reason=payload.reason,
            status="pending",
            created_at=now,
            expires_at=now + ACTION_TTL_SECONDS,
        )
    )
    return {
        "action_id": action_id,
        "order_id": payload.order_id,
        "reason": payload.reason,
        "status": "pending",
        "expires_at": datetime.fromtimestamp(now + ACTION_TTL_SECONDS, tz=timezone.utc).isoformat(),
    }


def prepare_ticket_action(engine: Engine, actor: Actor, payload: TicketRequest) -> dict[str, Any]:
    """兼容第五阶段旧工具：创建草稿，不创建正式工单。"""
    with Session(engine) as session:
        with session.begin():
            return prepare_ticket_in_transaction(session, actor, payload)


def _visible_action(session: Session, action_id: str, customer_id: str) -> PendingTicketActionDB:
    action = session.get(PendingTicketActionDB, action_id)
    if action is None or action.customer_id != customer_id:
        raise HTTPException(status_code=404, detail="待确认操作不存在")
    return action


def get_ticket_action(session: Session, actor: Actor, action_id: str) -> dict[str, Any]:
    """供用户确认前复核草稿；与模型回复解耦。"""
    customer_id = require_customer(actor)
    action = _visible_action(session, action_id, customer_id)
    return _action_preview(action)


def _action_preview(action: PendingTicketActionDB) -> dict[str, Any]:
    return {
        "action_id": action.action_id,
        "order_id": action.order_id,
        "reason": action.reason,
        "status": action.status if action.status != "pending" or action.expires_at > _utc_timestamp() else "expired",
        "expires_at": datetime.fromtimestamp(action.expires_at, tz=timezone.utc).isoformat(),
    }


def _record_workflow_action(session: Session, action_id: str, event: str, state: str) -> None:
    """与第五阶段确认/取消同事务记录第八阶段工作流状态；旧草稿不受影响。"""
    workflow = session.scalar(
        select(AgentWorkflowDB).where(AgentWorkflowDB.action_id == action_id)
    )
    if workflow is None or workflow.state == state:
        return
    previous = workflow.state
    workflow.state = state
    workflow.version += 1
    workflow.updated_at = _utc_timestamp()
    session.add(AgentWorkflowStepDB(
        step_id=f"WS-{uuid4().hex.upper()}",
        workflow_id=workflow.workflow_id,
        event=event,
        sequence=workflow.version,
        old_state=previous,
        new_state=state,
        created_at=_utc_timestamp(),
    ))


def confirm_ticket_action(session: Session, actor: Actor, action_id: str) -> tuple[Ticket, bool]:
    """在同一数据库事务里：确认状态、工单创建、幂等记录写入。

    返回 (ticket, newly_created)。重复确认返回同一工单、不会再次写入。
    """
    customer_id = require_customer(actor)
    with session.begin():
        # 单条带条件UPDATE取得唯一执行资格，避免并发确认重复创建。
        claimed = session.execute(
            update(PendingTicketActionDB)
            .where(
                PendingTicketActionDB.action_id == action_id,
                PendingTicketActionDB.customer_id == customer_id,
                PendingTicketActionDB.status == "pending",
                PendingTicketActionDB.expires_at > _utc_timestamp(),
            )
            .values(status="confirmed")
        )
        if claimed.rowcount != 1:
            action = _visible_action(session, action_id, customer_id)
            if action.status == "confirmed" and action.ticket_id is not None:
                # 已确认动作的重复请求，返回原始工单；无需再次创建。
                from app.models import TicketDB

                ticket = session.get(TicketDB, action.ticket_id)
                if ticket is None:
                    raise HTTPException(status_code=500, detail="工单记录异常")
                return Ticket.model_validate(ticket), False
            if action.status == "cancelled":
                raise HTTPException(status_code=409, detail="操作已取消")
            if action.expires_at <= _utc_timestamp():
                raise HTTPException(status_code=410, detail="确认已过期，请重新发起")
            raise HTTPException(status_code=409, detail="操作不可确认")

        action = _visible_action(session, action_id, customer_id)
        ticket, _ = create_ticket_in_transaction(
            session,
            payload=TicketRequest(order_id=action.order_id, reason=action.reason),
            customer_id=customer_id,
            request_key=f"agent-action-{action.action_id}",
        )
        action.ticket_id = ticket.ticket_id
        _record_workflow_action(session, action_id, "confirmed", "completed")
        # context manager正常退出才会COMMIT；过程中任何异常都会撤销状态和工单。
        return ticket, True


def cancel_ticket_action(session: Session, actor: Actor, action_id: str) -> dict[str, Any]:
    customer_id = require_customer(actor)
    with session.begin():
        action = _visible_action(session, action_id, customer_id)
        if action.status == "confirmed":
            raise HTTPException(status_code=409, detail="工单已经创建，不能取消确认操作")
        if action.status == "pending":
            action.status = "cancelled"
            _record_workflow_action(session, action_id, "cancelled", "cancelled")
        return _action_preview(action)
