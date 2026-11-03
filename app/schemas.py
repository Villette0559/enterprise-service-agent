"""Pydantic 模型：只负责 HTTP 请求和响应的数据校验。"""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field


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
    status: str
