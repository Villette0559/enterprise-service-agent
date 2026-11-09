"""阶段3：身份范围、幂等请求、条件更新（教学用本地演示）。"""
from collections.abc import AsyncIterator
from time import perf_counter
from uuid import uuid4
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai_routes import router as ai_router
from app.workflow_routes import router as workflow_router
from app.auth import Actor, get_actor, require_customer, require_staff
from app.database import engine, get_session
from app.models import Base, OrderDB, TicketDB, TicketEventDB
from app.schemas import Order, Ticket, TicketEvent, TicketRequest, TicketStatus, TicketStatusUpdate
from app.observability import configure_telemetry, enter_request, leave_request, observe
from app.seed import seed_demo_orders
from app.services import create_ticket_once, transition_ticket


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_telemetry()
    # 本地SQLite保留阶段1～8的即开即用体验；它不能代替数据库迁移。
    if engine.dialect.name == "sqlite":
        Base.metadata.create_all(bind=engine)
    else:
        # PostgreSQL严禁启动时隐式建表；要求先执行Alembic迁移。
        from app.db_admin import require_current_schema
        require_current_schema(engine)
    with Session(engine) as session:
        seed_demo_orders(session)
    yield


app = FastAPI(title="Enterprise Service Agent Lab", version="0.4.0", lifespan=lifespan)
app.include_router(ai_router)
app.include_router(workflow_router)


@app.middleware("http")
async def request_trace(request: Request, call_next):
    """Generate a server-owned trace ID, log route templates only, even on errors."""
    request_id = f"req-{uuid4().hex[:12]}"
    token = enter_request(request_id)
    start = perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        route = request.scope.get("route")
        template = getattr(route, "path", "unmatched")
        observe(
            "http_request",
            outcome="ok" if status_code < 400 else "error",
            error_code="none" if status_code < 400 else "http_error",
            method=request.method,
            route=template,
            status_code=status_code,
            duration_ms=(perf_counter() - start) * 1000,
        )
        leave_request(token)


SessionDep = Annotated[Session, Depends(get_session)]
ActorDep = Annotated[Actor, Depends(get_actor)]


def _visible_order(session: Session, actor: Actor, order_id: str) -> OrderDB:
    order = session.get(OrderDB, order_id)
    if order is None or (not actor.is_staff and order.customer_id != actor.customer_id):
        raise HTTPException(status_code=404, detail="订单不存在")
    return order


def _visible_ticket(session: Session, actor: Actor, ticket_id: str) -> TicketDB:
    ticket = session.get(TicketDB, ticket_id)
    if ticket is None:
        raise HTTPException(status_code=404, detail="工单不存在")
    _visible_order(session, actor, ticket.order_id)
    return ticket


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/orders/{order_id}", response_model=Order)
def get_order(order_id: str, session: SessionDep, actor: ActorDep) -> Order:
    return Order.model_validate(_visible_order(session, actor, order_id))


@app.get("/orders/{order_id}/tickets", response_model=list[Ticket])
def list_order_tickets(order_id: str, session: SessionDep, actor: ActorDep) -> list[Ticket]:
    _visible_order(session, actor, order_id)
    stmt = select(TicketDB).where(TicketDB.order_id == order_id).order_by(TicketDB.ticket_id)
    return [Ticket.model_validate(row) for row in session.scalars(stmt).all()]


@app.post("/tickets", response_model=Ticket, status_code=201)
def create_ticket(
    request: TicketRequest,
    session: SessionDep,
    actor: ActorDep,
    response: Response,
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=128)],
) -> Ticket:
    customer_id = require_customer(actor)
    ticket, is_new = create_ticket_once(
        session, payload=request, customer_id=customer_id, request_key=idempotency_key
    )
    if not is_new:
        response.status_code = 200
    return ticket


@app.get("/tickets", response_model=list[Ticket])
def list_tickets(
    session: SessionDep,
    actor: ActorDep,
    status: TicketStatus | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[Ticket]:
    stmt = select(TicketDB)
    if not actor.is_staff:
        stmt = stmt.join(OrderDB, TicketDB.order_id == OrderDB.order_id).where(
            OrderDB.customer_id == actor.customer_id
        )
    if status is not None:
        stmt = stmt.where(TicketDB.status == status)
    stmt = stmt.order_by(TicketDB.ticket_id).offset(offset).limit(limit)
    return [Ticket.model_validate(row) for row in session.scalars(stmt).all()]


@app.get("/tickets/{ticket_id}", response_model=Ticket)
def get_ticket(ticket_id: str, session: SessionDep, actor: ActorDep) -> Ticket:
    return Ticket.model_validate(_visible_ticket(session, actor, ticket_id))


@app.patch("/tickets/{ticket_id}/status", response_model=Ticket)
def update_ticket_status(
    ticket_id: str, payload: TicketStatusUpdate, session: SessionDep, actor: ActorDep
) -> Ticket:
    require_staff(actor)
    return transition_ticket(session, ticket_id, payload.status)


@app.get("/tickets/{ticket_id}/events", response_model=list[TicketEvent])
def get_ticket_events(ticket_id: str, session: SessionDep, actor: ActorDep) -> list[TicketEvent]:
    _visible_ticket(session, actor, ticket_id)
    stmt = (
        select(TicketEventDB)
        .where(TicketEventDB.ticket_id == ticket_id)
        .order_by(TicketEventDB.created_at, TicketEventDB.event_id)
    )
    return [TicketEvent.model_validate(row) for row in session.scalars(stmt).all()]
