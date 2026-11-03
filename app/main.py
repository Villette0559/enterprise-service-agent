"""阶段2：改为持久化 SQLite 数据库的订单/工单 API。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy.orm import Session

from app.database import engine, get_session
from app.models import Base, OrderDB, TicketDB
from app.schemas import Order, Ticket, TicketRequest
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
