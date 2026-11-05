"""Pydantic：HTTP 入参/出参，不等于 ORM 持久化模型。"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


TicketStatus = Literal["open", "processing", "closed"]


class Order(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    order_id: str
    customer_id: str
    product_name: str
    delivery_status: str
    promised_delivery_date: date


class TicketRequest(BaseModel):
    order_id: str
    reason: str = Field(min_length=3, max_length=500)


class Ticket(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ticket_id: str
    order_id: str
    reason: str
    status: TicketStatus


class TicketStatusUpdate(BaseModel):
    status: TicketStatus


class TicketEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_id: str
    ticket_id: str
    old_status: TicketStatus
    new_status: TicketStatus
    created_at: datetime
