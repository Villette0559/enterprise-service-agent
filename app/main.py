"""阶段2：改为持久化 SQLite 数据库的订单/工单 API。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException,Query
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.database import engine, get_session
from app.models import Base, OrderDB, TicketDB
from app.schemas import Order, Ticket, TicketRequest,TicketStatus
from app.seed import seed_demo_orders



@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # 开发版启动时自动建表；上线后的结构变更应使用 Alembic 迁移。
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        seed_demo_orders(session)
    yield


app = FastAPI(title="Enterprise Service Agent Lab", version="0.2.0", lifespan=lifespan)
SessionDep = Annotated[Session, Depends(get_session)]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/orders/{order_id}", response_model=Order)
def get_order(order_id: str, session: SessionDep) -> Order:
    order = session.get(OrderDB, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="订单不存在")
    return Order.model_validate(order)


@app.post("/tickets", response_model=Ticket, status_code=201)
def create_ticket(request: TicketRequest, session: SessionDep) -> Ticket:
    if session.get(OrderDB, request.order_id) is None:
        raise HTTPException(status_code=404, detail="订单不存在")

    ticket = TicketDB(
        ticket_id=f"T-{uuid4().hex[:8].upper()}",
        order_id=request.order_id,
        reason=request.reason,
        status="open",
    )
    session.add(ticket)     # 标记要新增的记录
    session.commit()       # 提交事务，真正写入数据库
    session.refresh(ticket)  # 读取数据库中已保存的最新状态
    return Ticket.model_validate(ticket)


@app.get("/tickets/{ticket_id}", response_model=Ticket)
def get_ticket(ticket_id: str, session: SessionDep) -> Ticket:
    ticket = session.get(TicketDB, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="工单不存在")
    return Ticket.model_validate(ticket)

# 请帮我在这个文件里写一个 GET 接口，路径是 /orders/{order_id}/tickets
# 要求：接收订单号，去数据库里查询所有的工单，返回一个包含工单对象的列表（List）。
@app.get("/orders/{order_id}/tickets", response_model=list[Ticket])
def get_tickets(order_id: str, session: SessionDep) -> list[Ticket]:
    # 教程要求的 2.0 语法核心就在这里
    stmt = select(TicketDB).where(TicketDB.order_id == order_id)
    
    # 使用 scalars() 获取单列结果列表（非常推荐）
    tickets = session.scalars(stmt).all()
    
    if not tickets:
        raise HTTPException(status_code=404, detail="该订单下没有工单")
        
    return [Ticket.model_validate(ticket) for ticket in tickets]


@app.get("/tickets", response_model=list[Ticket])
def list_tickets(
    session: SessionDep,
    status: TicketStatus | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[Ticket]:

    stmt = select(TicketDB)

    if status is not None:
        stmt = stmt.where(TicketDB.status == status)

    stmt = (
        stmt.order_by(TicketDB.ticket_id)
        .offset(offset)
        .limit(limit)
    )

    tickets = session.scalars(stmt).all()

    return [Ticket.model_validate(t) for t in tickets]
