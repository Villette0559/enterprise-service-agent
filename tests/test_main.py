"""阶段3：独立临时数据库；校验权限、幂等、状态原子更新及回滚。"""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_session, make_sqlite_engine
from app.main import app
from app.models import Base, IdempotencyRecordDB, TicketDB, TicketEventDB
from app.schemas import TicketRequest
from app.seed import seed_demo_orders
from app.services import create_ticket_once, transition_ticket

CUSTOMER1 = {"Authorization": "Bearer demo-c001-token"}
CUSTOMER2 = {"Authorization": "Bearer demo-c002-token"}
STAFF = {"Authorization": "Bearer demo-staff-token"}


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
    # 不使用 with TestClient(...)：避免触发正式 app.lifespan，误建 service.db。
    test_client = TestClient(app, headers=CUSTOMER1)
    yield test_client
    test_client.close()
    app.dependency_overrides.clear()


def make_ticket(client, order_id="ORD-1001", reason="需要售后协助", *, key=None, headers=None):
    headers = {**(headers or {}), "Idempotency-Key": key or f"req-{uuid4().hex}"}
    return client.post(
        "/tickets", json={"order_id": order_id, "reason": reason}, headers=headers
    )


def make_ticket_id(client, **kwargs):
    result = make_ticket(client, **kwargs)
    assert result.status_code == 201, result.text
    return result.json()["ticket_id"]


def change_status(client, ticket_id, status):
    return client.patch(
        f"/tickets/{ticket_id}/status", json={"status": status}, headers=STAFF
    )


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_order_exists(client):
    result = client.get("/orders/ORD-1001")
    assert result.status_code == 200
    assert result.json()["product_name"] == "蓝牙耳机"


def test_order_missing(client):
    assert client.get("/orders/NOT-FOUND").status_code == 404


def test_create_ticket(client):
    result = make_ticket(client, reason="物流异常需人工协助")
    assert result.status_code == 201
    assert result.json()["status"] == "open"
    assert result.json()["ticket_id"].startswith("T-")


def test_reject_unknown_order(client):
    assert make_ticket(client, order_id="NOT-FOUND").status_code == 404


def test_ticket_can_be_read_after_commit(client):
    ticket_id = make_ticket_id(client, reason="物流需要核实")
    result = client.get(f"/tickets/{ticket_id}")
    assert result.status_code == 200
    assert result.json()["order_id"] == "ORD-1001"


def test_ticket_saved_in_new_session(client, test_engine):
    ticket_id = make_ticket_id(client, reason="请求人工客服")
    with Session(test_engine) as session:
        saved = session.get(TicketDB, ticket_id)
        assert saved is not None
        assert saved.reason == "请求人工客服"


def test_missing_ticket(client):
    assert client.get("/tickets/T-NOTFOUND").status_code == 404


def test_list_tickets_filter_and_page(client):
    ids = [make_ticket_id(client, reason=f"第{i}次售后问题") for i in range(3)]
    assert change_status(client, ids[0], "processing").status_code == 200
    first = client.get("/tickets", params={"status": "open", "limit": 1, "offset": 0})
    second = client.get("/tickets", params={"status": "open", "limit": 1, "offset": 1})
    assert first.status_code == second.status_code == 200
    assert len(first.json()) == len(second.json()) == 1
    assert first.json()[0]["ticket_id"] != second.json()[0]["ticket_id"]
    assert all(x["status"] == "open" for x in first.json() + second.json())


def test_pagination_invalid_limit(client):
    assert client.get("/tickets", params={"limit": 0}).status_code == 422
    assert client.get("/tickets", params={"limit": 101}).status_code == 422


def test_status_update_and_event_committed(client, test_engine):
    ticket_id = make_ticket_id(client)
    updated = change_status(client, ticket_id, "processing")
    assert updated.status_code == 200
    assert updated.json()["status"] == "processing"
    history = client.get(f"/tickets/{ticket_id}/events")
    assert len(history.json()) == 1
    assert history.json()[0]["old_status"] == "open"
    assert history.json()[0]["new_status"] == "processing"
    with Session(test_engine) as session:
        assert session.get(TicketDB, ticket_id).status == "processing"
        events = session.scalars(
            select(TicketEventDB).where(TicketEventDB.ticket_id == ticket_id)
        ).all()
        assert len(events) == 1


def test_invalid_status_transition_no_event(client):
    ticket_id = make_ticket_id(client)
    assert change_status(client, ticket_id, "closed").status_code == 409
    assert client.get(f"/tickets/{ticket_id}").json()["status"] == "open"
    assert client.get(f"/tickets/{ticket_id}/events").json() == []


def test_transaction_rollback_restores_ticket_and_log(test_engine):
    ticket_id = f"T-{uuid4().hex[:12].upper()}"
    with Session(test_engine) as session:
        session.add(TicketDB(
            ticket_id=ticket_id, order_id="ORD-1001", reason="验证回滚", status="open"
        ))
        session.commit()

    with pytest.raises(RuntimeError, match="模拟失败"):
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
                session.flush()
                raise RuntimeError("模拟失败")

    with Session(test_engine) as session:
        assert session.get(TicketDB, ticket_id).status == "open"
        assert session.scalars(select(TicketEventDB)).all() == []


def test_missing_ticket_cannot_update(client):
    assert change_status(client, "T-NOTFOUND", "processing").status_code == 404


def test_orders_tickets_scopes_by_order(client):
    first = make_ticket_id(client, order_id="ORD-1001")
    other = make_ticket_id(client, order_id="ORD-1002", headers=CUSTOMER2)
    res = client.get("/orders/ORD-1001/tickets")
    assert res.status_code == 200
    assert [item["ticket_id"] for item in res.json()] == [first]
    assert other not in str(res.json())
    assert client.get("/orders/UNKNOWN/tickets").status_code == 404


def test_requires_bearer_token(client):
    assert client.get("/orders/ORD-1001", headers={"Authorization": ""}).status_code == 401
    assert client.get("/orders/ORD-1001", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/health", headers={"Authorization": ""}).status_code == 200


def test_other_customer_order_hidden(client):
    assert client.get("/orders/ORD-1002").status_code == 404
    assert make_ticket(client, order_id="ORD-1002").status_code == 404


def test_customer_cannot_edit_ticket_status(client):
    ticket_id = make_ticket_id(client)
    result = client.patch(f"/tickets/{ticket_id}/status", json={"status": "processing"})
    assert result.status_code == 403
    assert client.get(f"/tickets/{ticket_id}").json()["status"] == "open"


def test_staff_cannot_create_customer_ticket(client):
    assert make_ticket(client, headers=STAFF).status_code == 403


def test_other_customer_ticket_hidden(client):
    foreign_ticket = make_ticket_id(client, order_id="ORD-1002", headers=CUSTOMER2)
    assert client.get(f"/tickets/{foreign_ticket}").status_code == 404
    assert client.get(f"/tickets/{foreign_ticket}/events").status_code == 404
    assert foreign_ticket not in str(client.get("/tickets").json())
    assert client.get("/tickets", headers=STAFF).status_code == 200
    assert foreign_ticket in str(client.get("/tickets", headers=STAFF).json())


def test_idempotency_requires_header(client):
    res = client.post("/tickets", json={"order_id": "ORD-1001", "reason": "申请人工客服"})
    assert res.status_code == 422


def test_idempotency_replay_returns_same_ticket(client, test_engine):
    key = "same-event-001"
    first = make_ticket(client, reason="订单配送异常", key=key)
    second = make_ticket(client, reason="订单配送异常", key=key)
    assert first.status_code == 201
    assert second.status_code == 200
    assert first.json() == second.json()
    with Session(test_engine) as session:
        assert len(session.scalars(select(TicketDB)).all()) == 1
        assert len(session.scalars(select(IdempotencyRecordDB)).all()) == 1


def test_same_key_different_payload_is_conflict(client):
    key = "same-event-002"
    assert make_ticket(client, key=key, reason="申请人工客服").status_code == 201
    assert make_ticket(client, key=key, reason="另一种申请原因").status_code == 409


def test_idempotency_key_scoped_to_customer(client):
    key = "same-key-per-user"
    user1 = make_ticket(client, key=key, order_id="ORD-1001")
    user2 = make_ticket(client, key=key, order_id="ORD-1002", headers=CUSTOMER2)
    assert user1.status_code == user2.status_code == 201
    assert user1.json()["ticket_id"] != user2.json()["ticket_id"]


def test_idempotent_retry_after_restart_new_session(test_engine):
    payload = TicketRequest(order_id="ORD-1001", reason="重复请求场景")
    with Session(test_engine) as session:
        first, created = create_ticket_once(
            session, payload=payload, customer_id="DEMO-C001", request_key="restart-retry-key"
        )
        assert created
    with Session(test_engine) as new_session:
        second, created = create_ticket_once(
            new_session, payload=payload, customer_id="DEMO-C001", request_key="restart-retry-key"
        )
        assert not created
    assert first.ticket_id == second.ticket_id


def test_two_concurrent_status_updates_only_one_wins(test_engine):
    ticket_id = f"T-{uuid4().hex[:12].upper()}"
    with Session(test_engine) as session:
        session.add(TicketDB(ticket_id=ticket_id, order_id="ORD-1001", reason="并发更新", status="open"))
        session.commit()

    def work():
        with Session(test_engine) as session:
            try:
                return transition_ticket(session, ticket_id, "processing").status
            except Exception as error:
                if getattr(error, "status_code", None) == 409:
                    return "conflict"
                raise

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: work(), range(2)))
    assert sorted(results) == ["conflict", "processing"]
    with Session(test_engine) as session:
        assert session.get(TicketDB, ticket_id).status == "processing"
        events = session.scalars(
            select(TicketEventDB).where(TicketEventDB.ticket_id == ticket_id)
        ).all()
        assert len(events) == 1


def test_two_concurrent_same_key_only_one_ticket(test_engine):
    def work():
        with Session(test_engine) as session:
            return create_ticket_once(
                session,
                payload=TicketRequest(order_id="ORD-1001", reason="相同请求并发提交"),
                customer_id="DEMO-C001",
                request_key="two-concurrent-requests",
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: work(), range(2)))
    assert results[0][0].ticket_id == results[1][0].ticket_id
    assert sorted([created for _, created in results]) == [False, True]
    with Session(test_engine) as session:
        assert len(session.scalars(select(TicketDB)).all()) == 1
        assert len(session.scalars(select(IdempotencyRecordDB)).all()) == 1
