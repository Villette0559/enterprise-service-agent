from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_order_exists():
    response = client.get("/orders/ORD-1001")
    assert response.status_code == 200
    assert response.json()["product_name"] == "蓝牙耳机"


def test_order_missing():
    response = client.get("/orders/NOT-FOUND")
    assert response.status_code == 404


def test_create_ticket():
    response = client.post(
        "/tickets",
        json={"order_id": "ORD-1001", "reason": "订单疑似超期未送达"},
    )
    assert response.status_code == 201
    assert response.json()["status"] == "open"
    assert response.json()["ticket_id"].startswith("T-")


def test_reject_unknown_order():
    response = client.post(
        "/tickets", json={"order_id": "NOT-FOUND", "reason": "需要售后"}
    )
    assert response.status_code == 404
