"""阶段3：原子状态更新 + 幂等工单创建。

所有写入都置于明确事务中。此模块不直接处理 HTTP 身份凭证。
"""
import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.orm import Session

from app.models import IdempotencyRecordDB, OrderDB, TicketDB, TicketEventDB
from app.schemas import Ticket, TicketRequest, TicketStatus

# 使用一个条件UPDATE（比较并更新）避免同时读取旧状态后相互覆盖。
EXPECTED_OLD_STATUS = {"processing": "open", "closed": "processing"}


def _payload_hash(payload: TicketRequest) -> str:
    # 同一个键 + 不同内容必须报错，防止错误复用Idempotency-Key。
    normalized = json.dumps(payload.model_dump(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()



def make_idempotency_insert(dialect_name: str, *, customer_id: str, request_key: str, payload_hash: str):
    """两个数据库都支持ON CONFLICT，但SQLAlchemy对应不同的方言实现。"""
    values = dict(
        customer_id=customer_id, request_key=request_key,
        payload_hash=payload_hash, ticket_id=None,
    )
    if dialect_name == "sqlite":
        statement = sqlite_insert(IdempotencyRecordDB)
    elif dialect_name == "postgresql":
        statement = postgres_insert(IdempotencyRecordDB)
    else:
        raise RuntimeError(f"不支持幂等插入的数据库：{dialect_name}")
    # INSERT的rowcount在不同DBAPI下可能是-1，不能作为是否成功插入的判断。
    # SQLite(>=3.35)和PostgreSQL都支持RETURNING；冲突时DO NOTHING不返回行。
    return statement.values(**values).on_conflict_do_nothing(
        index_elements=["customer_id", "request_key"]
    ).returning(IdempotencyRecordDB.request_key)

def create_ticket_in_transaction(
    session: Session,
    *,
    payload: TicketRequest,
    customer_id: str,
    request_key: str,
) -> tuple[Ticket, bool]:
    """在调用者已开启的事务内执行幂等写入；不要在这里再次begin/commit。"""
    if not session.in_transaction():
        raise RuntimeError("必须在数据库事务中调用create_ticket_in_transaction")
    digest = _payload_hash(payload)
    reserve = make_idempotency_insert(
        session.get_bind().dialect.name,
        customer_id=customer_id, request_key=request_key, payload_hash=digest,
    )
    inserted_key = session.execute(reserve).scalar_one_or_none()

    if inserted_key is None:
        record = session.get(
            IdempotencyRecordDB,
            {"customer_id": customer_id, "request_key": request_key},
        )
        if record is None or record.payload_hash != digest:
            raise HTTPException(status_code=409, detail="请求键已用于不同的请求内容")
        if record.ticket_id is None:
            raise HTTPException(status_code=409, detail="请求仍在处理中，请稍后重试")
        old_ticket = session.get(TicketDB, record.ticket_id)
        if old_ticket is None:
            raise HTTPException(status_code=500, detail="幂等记录异常")
        return Ticket.model_validate(old_ticket), False

    order = session.get(OrderDB, payload.order_id)
    # 对非本人订单一律返回404，避免透露其他用户订单存在与否。
    if order is None or order.customer_id != customer_id:
        raise HTTPException(status_code=404, detail="订单不存在")

    ticket = TicketDB(
        ticket_id=f"T-{uuid4().hex[:12].upper()}",
        order_id=payload.order_id,
        reason=payload.reason,
        status="open",
    )
    session.add(ticket)
    session.flush()  # 工单先入库，满足下一步幂等记录的外键约束。

    record = session.get(
        IdempotencyRecordDB,
        {"customer_id": customer_id, "request_key": request_key},
    )
    assert record is not None
    record.ticket_id = ticket.ticket_id
    result_ticket = Ticket.model_validate(ticket)
    return result_ticket, True


def create_ticket_once(
    session: Session,
    *,
    payload: TicketRequest,
    customer_id: str,
    request_key: str,
) -> tuple[Ticket, bool]:
    """保留原有API行为：独立事务中创建幂等工单。"""
    with session.begin():
        return create_ticket_in_transaction(
            session, payload=payload, customer_id=customer_id, request_key=request_key
        )


def transition_ticket(session: Session, ticket_id: str, new_status: TicketStatus) -> Ticket:
    """单SQL条件更新；如果当前状态不匹配则拒绝，避免过期更新。"""
    expected_old = EXPECTED_OLD_STATUS.get(new_status)
    if expected_old is None:
        raise HTTPException(status_code=409, detail=f"不允许改成 {new_status}")

    with session.begin():
        stmt = (
            update(TicketDB)
            .where(TicketDB.ticket_id == ticket_id, TicketDB.status == expected_old)
            .values(status=new_status)
        )
        updated = session.execute(stmt)
        if updated.rowcount != 1:
            found = session.get(TicketDB, ticket_id)
            if found is None:
                raise HTTPException(status_code=404, detail="工单不存在")
            raise HTTPException(
                status_code=409,
                detail=f"当前状态为 {found.status}，不能更新为 {new_status}",
            )

        session.add(
            TicketEventDB(
                event_id=f"E-{uuid4().hex[:12].upper()}",
                ticket_id=ticket_id,
                old_status=expected_old,
                new_status=new_status,
            )
        )
        # 回滚时UPDATE和事件INSERT都撤销。
        ticket = session.get(TicketDB, ticket_id)
        response = Ticket.model_validate(ticket)
    return response
