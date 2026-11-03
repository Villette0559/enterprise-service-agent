"""仅供本地学习使用的虚拟订单。重复启动不会重复插入。"""

from datetime import date

from sqlalchemy.orm import Session

from app.models import OrderDB

DEMO_ORDERS = [
    OrderDB(
        order_id="ORD-1001",
        customer_id="DEMO-C001",
        product_name="蓝牙耳机",
        delivery_status="in_transit",
        promised_delivery_date=date(2026, 10, 28),
    ),
    OrderDB(
        order_id="ORD-1002",
        customer_id="DEMO-C002",
        product_name="智能台灯",
        delivery_status="delivered",
        promised_delivery_date=date(2026, 11, 1),
    ),
]


def seed_demo_orders(session: Session) -> None:
    for order in DEMO_ORDERS:
        if session.get(OrderDB, order.order_id) is None:
            session.add(OrderDB(
                order_id=order.order_id,
                customer_id=order.customer_id,
                product_name=order.product_name,
                delivery_status=order.delivery_status,
                promised_delivery_date=order.promised_delivery_date,
            ))
    session.commit()
