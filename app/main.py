"""阶段 1：独立商家售后系统的基础业务 API。

此阶段全部采用虚构数据，不连接真实电商平台，也不调用大模型。
"""

from datetime import date
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Enterprise Service Agent Lab", version="0.1.0")


class Order(BaseModel):
    order_id: str
    customer_id: str
    product_name: str
    delivery_status: str
    promised_delivery_date: date


class TicketRequest(BaseModel):
    order_id: str
    reason: str = Field(min_length=3, max_length=500)


class Ticket(BaseModel):
    ticket_id: str
    order_id: str
    reason: str
    status: str


# 仅供本地演示：先使用内存字典，下一阶段换成数据库。
ORDERS: dict[str, Order] = {
    "ORD-1001": Order(
        order_id="ORD-1001",
        customer_id="DEMO-C001",
        product_name="蓝牙耳机",
        delivery_status="in_transit",
        promised_delivery_date=date(2026, 10, 28),
    ),
    "ORD-1002": Order(
        order_id="ORD-1002",
        customer_id="DEMO-C002",
        product_name="智能台灯",
        delivery_status="delivered",
        promised_delivery_date=date(2026, 11, 1),
    ),
}
TICKETS: dict[str, Ticket] = {}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/orders/{order_id}", response_model=Order)
def get_order(order_id: str) -> Order:
    order = ORDERS.get(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="订单不存在")
    return order


@app.post("/tickets", response_model=Ticket, status_code=201)
def create_ticket(request: TicketRequest) -> Ticket:
    if request.order_id not in ORDERS:
        raise HTTPException(status_code=404, detail="订单不存在")

    ticket = Ticket(
        ticket_id=f"T-{uuid4().hex[:8].upper()}",
        order_id=request.order_id,
        reason=request.reason,
        status="open",
    )
    TICKETS[ticket.ticket_id] = ticket
    return ticket
