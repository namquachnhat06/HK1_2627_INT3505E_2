from flask import Flask, jsonify

app = Flask(__name__)


@app.get("/")
def index():
    """Root endpoint returning service metadata."""
    return jsonify(service="soa10-bai1-cicd", status="running"), 200


@app.get("/healthz")
def healthz():
    """Liveness probe endpoint (Practice 4.1)."""
    return jsonify(status="ok"), 200


@app.get("/readyz")
def readyz():
    """Readiness probe endpoint."""
    return jsonify(status="ready"), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
