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
