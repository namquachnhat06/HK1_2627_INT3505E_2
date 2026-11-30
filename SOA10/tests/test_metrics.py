import pytest

from app import app


@pytest.fixture
def client():
    app.config["TESTING"] = False
    with app.test_client() as test_client:
        yield test_client


def test_create_order_returns_201(client):
    resp = client.post("/orders")
    assert resp.status_code == 201
    assert resp.get_json() == {"id": 42}


def test_create_order_with_delay_and_invalid_delay(client):
    resp_ok = client.post("/orders?delay=0.01")
    assert resp_ok.status_code == 201
    assert resp_ok.get_json() == {"id": 42}

    resp_bad = client.post("/orders?delay=abc")
    assert resp_bad.status_code == 400

    resp_neg = client.post("/orders?delay=-1")
    assert resp_neg.status_code == 400


def test_metrics_endpoint_exposes_red_metrics(client):
    client.post("/orders")
    resp = client.get("/metrics")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "flask_http_request_duration_seconds_bucket" in body
    assert "flask_http_request_total" in body
