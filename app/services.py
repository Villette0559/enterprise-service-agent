"""业务操作：一个事务同时改变状态并写入事件，避免部分成功。"""

from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import TicketDB, TicketEventDB
from app.schemas import Ticket, TicketStatus

# 教学版状态机：只允许 open -> processing -> closed
ALLOWED_TRANSITIONS = {
    "open": {"processing"},
    "processing": {"closed"},
    "closed": set(),
}


def transition_ticket(session: Session, ticket_id: str, new_status: TicketStatus) -> Ticket:
    # 注意：要求传进来的是没有开始查询的“新 Session”。
    # SQLAlchemy 2.0 一次查询后会自动开启事务；如果外面先查询
    # 再执行 session.begin()，会抛 InvalidRequestError。
    with session.begin():
        ticket = session.get(TicketDB, ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="工单不存在")

        old_status = ticket.status
        if new_status not in ALLOWED_TRANSITIONS.get(old_status, set()):
            raise HTTPException(
                status_code=409,
                detail=f"不允许状态从 {old_status} 改为 {new_status}",
            )

        ticket.status = new_status
        session.add(
            TicketEventDB(
                event_id=f"E-{uuid4().hex[:12].upper()}",
                ticket_id=ticket.ticket_id,
                old_status=old_status,
                new_status=new_status,
            )
        )
        # 这里无需自行 commit：退出 with 会自动提交；异常自动 rollback。
        # 输出在事务内构造，避免离开事务后属性过期触发不必要的查询。
        result = Ticket.model_validate(ticket)
    return result
