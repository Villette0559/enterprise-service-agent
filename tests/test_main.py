"""测试使用临时独立 SQLite 文件，不修改开发者本地 service.db。"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.database import get_session, make_sqlite_engine
from app.main import app
from app.models import Base, TicketDB
from app.seed import seed_demo_orders


@pytest.fixture
def test_engine(tmp_path):
    engine = make_sqlite_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        seed_demo_orders(session)
    yield engine
    engine.dispose()


@pytest.fixture
def client(test_engine):
    def override_get_session():
        with Session(test_engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    # 这里不触发正式应用 lifespan：测试库已经独立建表并填充数据。
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_order_exists(client):
    response = client.get("/orders/ORD-1001")
    assert response.status_code == 200
    assert response.json()["product_name"] == "蓝牙耳机"


def test_order_missing(client):
    response = client.get("/orders/NOT-FOUND")
    assert response.status_code == 404


def test_create_ticket(client):
    response = client.post(
        "/tickets", json={"order_id": "ORD-1001", "reason": "订单疑似超期未送达"}
    )
    assert response.status_code == 201
    assert response.json()["status"] == "open"
    assert response.json()["ticket_id"].startswith("T-")


def test_reject_unknown_order(client):
    response = client.post(
        "/tickets", json={"order_id": "NOT-FOUND", "reason": "需要售后"}
    )
    assert response.status_code == 404


def test_ticket_can_be_read_after_commit(client):
    created = client.post(
        "/tickets", json={"order_id": "ORD-1001", "reason": "需要物流核实"}
    )
    ticket_id = created.json()["ticket_id"]
    result = client.get(f"/tickets/{ticket_id}")
    assert result.status_code == 200
    assert result.json()["order_id"] == "ORD-1001"


def test_ticket_saved_in_new_session(client, test_engine):
    created = client.post(
        "/tickets", json={"order_id": "ORD-1001", "reason": "请求人工客服"}
    )
    ticket_id = created.json()["ticket_id"]
    # 新建一个数据库 Session，验证记录不是存在于某个 Python 字典中。
    with Session(test_engine) as new_session:
        saved = new_session.get(TicketDB, ticket_id)
        assert saved is not None
        assert saved.reason == "请求人工客服"


def test_missing_ticket(client):
    assert client.get("/tickets/T-NOTFOUND").status_code == 404


def test_list_tickets_filter_and_page(client):
    """WHERE + ORDER BY + OFFSET + LIMIT：只返回符合条件的一页数据。"""
    ids = []
    for reason in ("第一次售后问题", "第二次售后问题", "第三次售后问题"):
        res = client.post("/tickets", json={"order_id": "ORD-1001", "reason": reason})
        assert res.status_code == 201
        ids.append(res.json()["ticket_id"])

    # 更新其中一张工单，让筛选条件有意义
    updated = client.patch(f"/tickets/{ids[0]}/status", json={"status": "processing"})
    assert updated.status_code == 200

    first = client.get("/tickets", params={"status": "open", "limit": 1, "offset": 0})
    second = client.get("/tickets", params={"status": "open", "limit": 1, "offset": 1})
    assert first.status_code == second.status_code == 200
    assert len(first.json()) == len(second.json()) == 1
    assert first.json()[0]["ticket_id"] != second.json()[0]["ticket_id"]
    assert all(x["status"] == "open" for x in first.json() + second.json())


def test_pagination_rejects_invalid_limit(client):
    assert client.get("/tickets", params={"limit": 0}).status_code == 422
    assert client.get("/tickets", params={"limit": 101}).status_code == 422


def test_status_update_and_event_are_both_committed(client, test_engine):
    from app.models import TicketEventDB
    from sqlalchemy import select

    created = client.post("/tickets", json={"order_id": "ORD-1001", "reason": "需要售后协助"})
    ticket_id = created.json()["ticket_id"]
    changed = client.patch(f"/tickets/{ticket_id}/status", json={"status": "processing"})
    assert changed.status_code == 200
    assert changed.json()["status"] == "processing"

    history = client.get(f"/tickets/{ticket_id}/events")
    assert history.status_code == 200
    assert len(history.json()) == 1
    assert history.json()[0]["old_status"] == "open"
    assert history.json()[0]["new_status"] == "processing"

    with Session(test_engine) as session:
        saved = session.get(TicketDB, ticket_id)
        events = session.scalars(
            select(TicketEventDB).where(TicketEventDB.ticket_id == ticket_id)
        ).all()
        assert saved.status == "processing"
        assert len(events) == 1


def test_invalid_status_transition_has_no_event(client):
    created = client.post("/tickets", json={"order_id": "ORD-1001", "reason": "需要售后协助"})
    ticket_id = created.json()["ticket_id"]
    invalid = client.patch(f"/tickets/{ticket_id}/status", json={"status": "closed"})
    assert invalid.status_code == 409
    assert client.get(f"/tickets/{ticket_id}").json()["status"] == "open"
    assert client.get(f"/tickets/{ticket_id}/events").json() == []


def test_transaction_rollback_restores_both_tables(test_engine):
    """故意在 flush 后抛错，验证两项写入都被撤销。"""
    from uuid import uuid4
    from app.models import TicketEventDB
    from sqlalchemy import select

    with Session(test_engine) as session:
        ticket = TicketDB(
            ticket_id=f"T-{uuid4().hex[:8].upper()}",
            order_id="ORD-1001",
            reason="事务回滚验证",
            status="open",
        )
        session.add(ticket)
        session.commit()
        ticket_id = ticket.ticket_id

    with pytest.raises(RuntimeError, match="模拟事件记录失败"):
        with Session(test_engine) as session:
            with session.begin():
                ticket = session.get(TicketDB, ticket_id)
                ticket.status = "processing"
                session.add(TicketEventDB(
                    event_id=f"E-{uuid4().hex[:12].upper()}",
                    ticket_id=ticket_id,
                    old_status="open",
                    new_status="processing",
                ))
                session.flush()  # 已把SQL发给数据库，但还没commit
                raise RuntimeError("模拟事件记录失败")

    with Session(test_engine) as session:
        saved = session.get(TicketDB, ticket_id)
        events = session.scalars(
            select(TicketEventDB).where(TicketEventDB.ticket_id == ticket_id)
        ).all()
        assert saved.status == "open"
        assert events == []


def test_missing_ticket_cannot_update(client):
    response = client.patch("/tickets/T-NOTFOUND/status", json={"status": "processing"})
    assert response.status_code == 404


def test_orders_tickets_scopes_by_order(client):
    first = client.post(
        "/tickets", json={"order_id": "ORD-1001", "reason": "需要物流协助"}
    ).json()["ticket_id"]
    client.post("/tickets", json={"order_id": "ORD-1002", "reason": "需要售后服务"})
    response = client.get("/orders/ORD-1001/tickets")
    assert response.status_code == 200
    assert [item["ticket_id"] for item in response.json()] == [first]
    assert client.get("/orders/UNKNOWN/tickets").status_code == 404
