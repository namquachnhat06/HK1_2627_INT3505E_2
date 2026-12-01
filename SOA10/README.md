# SOA10 — Service Operation: Change Strategy, Security và Monitoring

Thư mục `SOA10/` tổng hợp đầy đủ **3 bài thực hành trên lớp (4.1, 5.4, 6.2)** và **3 bài tập về nhà cuối slide Buổi 10**, tổ chức thành 3 phần độc lập:

- [`bai1_cicd/`](bai1_cicd/) — **Phần 1: CI/CD & Containerization** (Thực hành 4.1 + Bài tập 1)
- [`bai2_security/`](bai2_security/) — **Phần 2: Runtime API Security 4 lớp** (Thực hành 5.4 + Bài tập 2, mở rộng từ Auth + CRUD của [`SOA6/`](../SOA6/))
- [`bai3_monitoring/`](bai3_monitoring/) — **Phần 3: Monitoring Prometheus + Grafana RED Dashboard** (Thực hành 6.2 + Bài tập 3)

---

## Cấu trúc thư mục

```text
SOA10/
├── README.md
├── bai1_cicd/
│   ├── app.py                  # Flask API với /, /healthz, /readyz
│   ├── test_app.py             # Pytest suite (chạy trong GitHub Actions)
│   ├── requirements.txt        # flask, gunicorn, pytest
│   ├── Dockerfile              # Multi-stage python:3.12-slim, non-root USER 65532:65532
│   ├── .dockerignore
│   └── deploy.sh               # Script minh họa deploy & rollback (Thực hành 4.1)
├── bai2_security/
│   ├── app.py                  # Auth + Posts CRUD (SOA6) + /items (TH 5.4) với 4 lớp bảo vệ
│   ├── conftest.py             # Cấu hình env test cô lập cho pytest
│   ├── test_security.py        # Kiểm thử tự động 4 lớp bảo vệ + BOLA + JWT
│   ├── requirements.txt        # flask, gunicorn, pytest, flask-talisman, flask-limiter, redis, PyJWT
│   ├── .env.example            # Mẫu biến môi trường (JWT_SECRET, DATABASE_URL, REDIS_URL, FORCE_HTTPS)
│   ├── test_curl.ps1           # Script PowerShell kiểm thử curl 4 lớp bảo vệ
│   ├── test_curl.sh            # Script Bash kiểm thử curl 4 lớp bảo vệ
│   ├── curl_evidence.txt       # Kết quả chạy curl -i thực tế
│   ├── curl_evidence.png       # Ảnh minh chứng kết quả curl (phần 1)
│   └── curl_evidence_2.png     # Ảnh minh chứng kết quả curl (phần 2)
└── bai3_monitoring/
    ├── app.py                  # Flask API gắn prometheus_flask_exporter lộ /metrics
    ├── test_metrics.py         # Pytest kiểm tra endpoint & /metrics
    ├── requirements.txt        # flask, gunicorn, pytest, prometheus-flask-exporter
    ├── Dockerfile              # Multi-stage non-root chạy gunicorn -w 1
    ├── docker-compose.yml      # Chạy đồng thời flask-api + prometheus + grafana
    ├── prometheus.yml          # Scrape flask-api:8000/metrics và nạp rules/alert.yml
    ├── rules/
    │   └── alert.yml           # Alert rules: ApiP95High & HighErrorRate
    ├── grafana/
    │   ├── provisioning/
    │   │   ├── datasources/prometheus.yml
    │   │   └── dashboards/dashboards.yml
    │   └── dashboards/red_dashboard.json   # Dashboard RED 4 panels (Rate, 5xx %, p95, p50/p99)
    ├── generate_traffic.ps1    # Script bắn traffic mẫu (2xx, slow, 500) trên Windows
    ├── generate_traffic.sh     # Script bắn traffic mẫu trên Linux/macOS
    └── grafana_red_dashboard.png           # Ảnh dashboard Grafana RED (bổ sung khi nộp)
```

---

## Bài 1 — CI/CD & Multi-stage Dockerfile (`bai1_cicd/`)

- **Workflow GitHub Actions:** [`.github/workflows/soa10-ci.yml`](../.github/workflows/soa10-ci.yml)
  - Job `test`: chạy `pytest -q` cho cả 3 phần trong `SOA10/` khi push lên `main`.
  - Job `publish`: build image từ `SOA10/bai1_cicd/Dockerfile` và push lên `ghcr.io` với tag `${{ github.sha }}`.
  - *(Job `deploy` qua SSH được loại bỏ khỏi workflow tự động vì không có VM production thật; script tham khảo giữ tại `bai1_cicd/deploy.sh`.)*
- **Chạy test & build local:**

```powershell
cd SOA10/bai1_cicd
..\.venv\Scripts\python.exe -m pytest -q
docker build -t soa10-bai1:local .
docker run --rm -p 8000:8000 soa10-bai1:local
```

---

## Bài 2 — Runtime API Security 4 lớp (`bai2_security/`)

Triển khai API Auth + Posts CRUD (dựa trên đặc tả [`SOA6/openapi.yaml`](../SOA6/openapi.yaml) & kiểm toán [`SOA6/SecurityAudit.md`](../SOA6/SecurityAudit.md)) kết hợp endpoint `POST /items` của Thực hành 5.4 với **4 lớp bảo vệ**:

1. **Secrets & Config:** Đọc `JWT_SECRET`, `DATABASE_URL`, `REDIS_URL`, `FORCE_HTTPS` từ biến môi trường / `.env` (kèm `.env.example`), bật `DEBUG = False`, không hardcode secret production.
2. **Security Headers (`Flask-Talisman`):** `Strict-Transport-Security`, `Content-Security-Policy: default-src 'none'`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Cache-Control: no-store` cho các route `/api/v1/auth/*` và `/api/v1/me` (`FORCE_HTTPS` cấu hình qua env để test HTTP local bằng `curl`).
3. **Rate Limiting (`Flask-Limiter`):** Giới hạn theo `u:<user_id>` sau khi verify JWT hoặc fallback `ip:<remote_addr>`, bật `headers_enabled=True` (`X-RateLimit-Limit`, `X-RateLimit-Remaining`, `Retry-After`) và trả `429` khi vượt ngưỡng (`/api/v1/auth/login`: `5/minute;20/hour`, `/items` & `/api/v1/posts`: `10/minute`).
4. **Input Validation, BOLA & Parameterized Queries:** Kiểm tra chặt schema JSON, độ dài, kiểu dữ liệu, chặn mass assignment (`400`), kiểm tra quyền sở hữu bài viết private (`403`), thu hồi token qua `jti` khi logout (`401`), và dùng truy vấn SQLite tham số hóa (`?`).

- **Chạy test & tái tạo log `curl`:**

```powershell
cd SOA10/bai2_security
..\..\.venv\Scripts\python.exe -m pytest -q

# Chạy server local và kiểm thử curl:
Copy-Item .env.example .env
..\..\.venv\Scripts\python.exe app.py
# Ở terminal khác:
.\test_curl.ps1 -BaseUrl http://127.0.0.1:8000
```

- **Bằng chứng text:** [`bai2_security/curl_evidence.txt`](bai2_security/curl_evidence.txt)
- **Ảnh minh chứng `curl`:**

![Curl Security Evidence (Part 1)](bai2_security/curl_evidence.png)

![Curl Security Evidence (Part 2)](bai2_security/curl_evidence_2.png)

---

## Bài 3 — Monitoring Prometheus + Grafana RED Dashboard (`bai3_monitoring/`)

- **Ứng dụng Flask:** Gắn `PrometheusMetrics(app)` lộ `/metrics`, kèm `/health`, `/healthz`, `GET/POST /orders`, `/api/slow?delay=0.45`, `/api/error` (trả `500`) để tạo dữ liệu cho đủ 3 trục **RED (Rate, Errors, Duration)**.
- **Prometheus:** Scrape `flask-api:8000/metrics` mỗi `10s` (`prometheus.yml`) và nạp `rules/alert.yml` gồm 2 alert rule (`ApiP95High`, `HighErrorRate`).
- **Grafana Provisioning:** Tự động kết nối datasource Prometheus (`http://prometheus:9090`) và nạp dashboard **`Flask API - RED Dashboard`** gồm **4 panel**:
  1. **Request Rate (`req/s`)**
  2. **Error Rate (`5xx %`)**
  3. **Latency `p95`**
  4. **Latency `p50` & `p99`**

- **Khởi chạy stack Docker & bắn traffic mẫu:**

```powershell
cd SOA10/bai3_monitoring
# Nếu cổng 8000 trên máy đang bận, đổi sang cổng khác qua APP_PORT (vd: 8001):
$env:APP_PORT = "8001"
docker compose up -d --build
.\generate_traffic.ps1 -BaseUrl http://127.0.0.1:8001 -Rounds 20
```

- Truy cập sau khi chạy:
  - Flask API metrics: `http://localhost:8001/metrics` (hoặc `8000` nếu dùng cổng mặc định)
  - Prometheus UI & Alerts: `http://localhost:9090/alerts`
  - Grafana RED Dashboard: `http://localhost:3000/d/soa10-red-dashboard/flask-api-red-dashboard` (login `admin` / `admin` hoặc xem trực tiếp chế độ Anonymous Viewer)

- **Ảnh dashboard Grafana RED:**

![Grafana RED Dashboard](bai3_monitoring/grafana_red_dashboard.png)
