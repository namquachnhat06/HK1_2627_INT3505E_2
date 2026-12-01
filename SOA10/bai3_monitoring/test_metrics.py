import pytest

from app import app


@pytest.fixture
def client():
    app.config["TESTING"] = False
    with app.test_client() as test_client:
        yield test_client


def test_health_and_orders(client):
    assert client.get("/health").status_code == 200
    assert client.get("/healthz").status_code == 200
    assert client.get("/orders").status_code == 200

    resp = client.post("/orders")
    assert resp.status_code == 201
    assert resp.get_json() == {"id": 42}


def test_delay_and_error_simulation(client):
    resp_ok = client.post("/orders?delay=0.01")
    assert resp_ok.status_code == 201

    resp_bad = client.post("/orders?delay=abc")
    assert resp_bad.status_code == 400

    resp_slow = client.get("/api/slow?delay=0.01")
    assert resp_slow.status_code == 200

    resp_err = client.get("/api/error")
    assert resp_err.status_code == 500


def test_metrics_endpoint_exposes_red_metrics(client):
    client.post("/orders")
    client.get("/api/error")
    resp = client.get("/metrics")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "flask_http_request_duration_seconds_bucket" in body
    assert "flask_http_request_total" in body
