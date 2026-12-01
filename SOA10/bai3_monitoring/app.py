import os
import time

from flask import Flask, jsonify, request
from prometheus_flask_exporter import PrometheusMetrics

app = Flask(__name__)
metrics = PrometheusMetrics(app)


@app.get("/health")
@app.get("/healthz")
def health():
    """Health check endpoint (Practice 6.2)."""
    return jsonify(status="ok"), 200


@app.get("/orders")
def list_orders():
    """Sample GET endpoint returning orders."""
    return jsonify(orders=[{"id": 42, "status": "created"}]), 200


@app.post("/orders")
def create_order():
    """Sample POST endpoint for RED metrics with optional delay or 500 error simulation."""
    raw_delay = request.args.get("delay")
    if raw_delay is not None:
        try:
            delay = float(raw_delay)
        except ValueError:
            return jsonify(err="invalid delay"), 400
        if not 0 <= delay <= 10:
            return jsonify(err="delay out of range"), 400
        if delay > 0:
            time.sleep(delay)

    if request.args.get("fail", "").lower() in ("1", "true", "yes"):
        return jsonify(err="simulated order failure"), 500

    return jsonify(id=42), 201


@app.get("/api/slow")
def slow_endpoint():
    """Endpoint simulating latency for p50/p95/p99 latency charts."""
    raw_delay = request.args.get("delay", "0.35")
    try:
        delay = float(raw_delay)
    except ValueError:
        return jsonify(err="invalid delay"), 400
    if not 0 <= delay <= 10:
        return jsonify(err="delay out of range"), 400
    time.sleep(delay)
    return jsonify(status="slow_ok", delay=delay), 200


@app.get("/api/error")
def error_endpoint():
    """Endpoint returning HTTP 500 to generate 5xx error rate metrics."""
    return jsonify(error="simulated internal server error"), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
