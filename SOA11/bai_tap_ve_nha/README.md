# Bài tập về nhà — Phân tích API Design Patterns trên GitHub REST API

> **Yêu cầu:** Phân tích một API công khai, liệt kê các pattern nó dùng và chỉ ra ít nhất một anti-pattern.

---

## 1. Giới thiệu API được chọn

- **Tên API:** GitHub REST API (`https://api.github.com`, phiên bản `2022-11-28`)
- **Tài liệu chính thức:** https://docs.github.com/en/rest
- **Lý do chọn:** Là một trong những REST API công khai lớn nhất, phục vụ hàng triệu lập trình viên và thể hiện rõ gần như đủ **5 họ API Design Patterns** (CRUD lõi, Truy vấn & Batch, Quan hệ, Bất đồng bộ, Bền vững) đồng thời cũng tồn tại những **anti-pattern lịch sử** rất đáng học hỏi.

---

## 2. Các API Design Patterns mà GitHub REST API đang áp dụng

| Họ Pattern | Pattern cụ thể | Ví dụ endpoint / cơ chế thực tế trên GitHub REST API | Đánh giá / Đánh đổi |
|---|---|---|---|
| **1. CRUD lõi** | **Standard Methods** (`GET`, `POST`, `PATCH`, `DELETE`) | `GET /repos/{owner}/{repo}/issues`, `POST /repos/{owner}/{repo}/issues`, `DELETE /repos/{owner}/{repo}` | Nhất quán, dễ đoán; `GET`/`DELETE` idempotent. |
| **1. CRUD lõi** | **Partial Update (`PATCH`)** | `PATCH /repos/{owner}/{repo}/issues/{issue_number}` với body chỉ chứa `{"state": "closed"}` | Tránh "bẫy của PUT" (không ghi đè `title`, `body`, `labels` khi chỉ muốn đóng issue). |
| **1. CRUD lõi** | **Custom Methods (hành động ngoài CRUD)** | `PUT /repos/{owner}/{repo}/pulls/{pull_number}/merge`, `POST /repos/{owner}/{repo}/actions/runs/{run_id}/rerun` | Diễn đạt rõ thao tác nghiệp vụ phức tạp như merge PR hoặc chạy lại workflow thay vì ép thành CRUD thuần. |
| **2. Truy vấn** | **Filtering qua Query Params** | `GET /repos/{owner}/{repo}/issues?state=open&labels=bug&sort=updated&direction=desc` | Thu hẹp tập kết quả trên một endpoint duy nhất, chỉ cho phép lọc trên tập trường có chỉ mục định sẵn. |
| **2. Truy vấn** | **Pagination (`Link` header & Cursor)** | Response trả header `Link: <...&after=Y3Vyc29y...>; rel="next"` (các endpoint mới hỗ trợ cursor `after`/`before` bên cạnh `per_page`) | Tránh trả toàn bộ hàng triệu bản ghi trong 1 response; cursor giảm lệch trang khi dữ liệu thay đổi liên tục. |
| **3. Quan hệ** | **Nested Hierarchy (Cha–Con)** | `/repos/{owner}/{repo}/issues/{issue_number}/comments` | Thể hiện rõ quan hệ sở hữu: comment thuộc về issue của repo. |
| **3. Quan hệ** | **Association Resource (Cầu nối có metadata)** | `GET /orgs/{org}/memberships/{username}` trả về `role` (`admin`/`member`), `state` (`active`/`pending`) | Phù hợp quan hệ nhiều–nhiều `User ↔ Org` vì liên kết có vai trò và trạng thái lời mời riêng. |
| **3. Quan hệ** | **Cross Reference (Tham chiếu ID/URL)** | Trong Issue JSON chỉ nhúng rút gọn `user: {id, login, url}` và tham chiếu `repository_url` | Gọn payload, tránh nhân bản toàn bộ profile user đầy đủ vào mọi issue. |
| **4. Bất đồng bộ** | **Long-running Operations (`202 Accepted`)** | `POST /orgs/{org}/migrations` trả `202 Accepted` kèm `id` và `state: pending`; client poll `GET /orgs/{org}/migrations/{migration_id}` đến khi `exported` rồi tải archive | Không giữ kết nối HTTP mở hàng chục phút khi xuất dữ liệu lớn. |
| **4. Bất đồng bộ** | **Webhooks (Push)** | Đăng ký callback URL nhận sự kiện `push`, `pull_request`, `workflow_run` | Loại bỏ polling liên tục; đi kèm delivery ID (`X-GitHub-Delivery`) để receiver chống xử lý trùng. |
| **5. Bền vững** | **Webhook Security + Rate Limit + `Retry-After`** | Ký payload bằng `X-Hub-Signature-256` (HMAC-SHA256); trả `403`/`429` kèm `X-RateLimit-Remaining`, `X-RateLimit-Reset`, `Retry-After` | Cho phép client xác thực nguồn gửi, chống replay/trùng sự kiện và chờ đúng luật thay vì retry mù quáng. |

---

## 3. Các Anti-pattern được phát hiện trên GitHub REST API

### Anti-pattern 1: Phân cấp URL quá sâu (Overly Deep Resource Hierarchies)
- **Dẫn chứng thực tế:**
  - `GET /repos/{owner}/{repo}/actions/runs/{run_id}/attempts/{attempt_number}/jobs`
  - `GET /orgs/{org}/teams/{team_slug}/discussions/{discussion_number}/comments/{comment_number}/reactions`
- **Vì sao là anti-pattern (đối chiếu Slide 38):**
  - Đường dẫn lồng 5–6 cấp làm tăng sự phụ thuộc cứng vào toàn bộ cây phân cấp. Nếu một repo đổi tên (`repo`) hoặc chuyển tổ chức (`owner`), hoặc client chỉ đang có `job_id` / `comment_id`, client không thể truy cập trực tiếp mà phải giữ theo hàng loạt khóa cha.
- **Đề xuất cải thiện:**
  - Làm phẳng (flatten) các tài nguyên có định danh toàn cục (như `GET /actions/jobs/{job_id}` hoặc giữ tối đa 2 cấp cha–con).

### Anti-pattern 2: Lạm dụng `PUT` không có body cho thao tác Add/Remove & dùng `404` làm kết quả Boolean
- **Dẫn chứng thực tế:**
  - Gắn sao repo: `PUT /user/starred/{owner}/{repo}` (không có request body, trả `204 No Content`).
  - Kiểm tra đã gắn sao chưa: `GET /user/starred/{owner}/{repo}` trả `204` nếu **đã gắn sao** và trả **`404 Not Found`** nếu **chưa gắn sao**.
- **Vì sao là anti-pattern:**
  - `PUT` theo chuẩn HTTP dùng để thay thế biểu diễn tài nguyên bằng payload gửi lên; việc dùng `PUT` rỗng để thêm liên kết làm mờ ngữ nghĩa (theo Geewax nên dùng custom method `POST /users/{id}/starredRepos:add` hoặc tài nguyên liên kết).
  - Dùng mã lỗi `404` để biểu diễn giá trị nghiệp vụ `false` khiến hệ thống monitoring / log của client hiểu nhầm thành lỗi HTTP 4xx, khó phân biệt giữa "chưa star" và "endpoint/repo không tồn tại".
- **Đề xuất cải thiện:**
  - Trả `200 OK` kèm JSON tường minh `{"starred": false}` hoặc cung cấp field `viewer_has_starred` ngay trên tài nguyên `GET /repos/{owner}/{repo}`.

### Anti-pattern 3: Không hỗ trợ Partial Retrieval (Field Mask) trên REST & Offset Pagination bị giới hạn cứng
- **Dẫn chứng thực tế:**
  - `GET /repos/{owner}/{repo}` trả về payload JSON rất lớn (>80 trường gồm hàng chục URL phụ), không có tham số `?fields=id,full_name,stargazers_count` để chọn trường (chính vì hạn chế này mà GitHub phải phát triển thêm GraphQL API v4).
  - Nhiều endpoint tìm kiếm/danh sách cũ (`GET /search/issues?page=...&per_page=100`) dùng **offset/page pagination** và bị chặn cứng tối đa 1.000 kết quả đầu tiên do chi phí quét offset lớn và lệch dữ liệu khi danh sách biến động.
- **Đề xuất cải thiện:**
  - Hỗ trợ `fields` mask (hoặc `view=basic|full`) để giảm băng thông cho mobile/client nhẹ, và chuyển đồng bộ sang cursor pagination cho toàn bộ collection lớn.

---

## 4. Kết luận

GitHub REST API là minh chứng thực tế rõ ràng cho việc **chọn và kết hợp nhiều pattern** (`PATCH`, `202` Long-running Operation, Association Resource, Webhook + HMAC + `X-GitHub-Delivery`, `Retry-After`) giúp hệ thống vận hành bền vững ở quy mô lớn. Đồng thời, các anti-pattern tồn tại từ giai đoạn đầu (hierarchy sâu, `404` làm boolean, thiếu field mask, offset pagination) cho thấy chi phí bảo trì tương thích ngược rất lớn nếu thiết kế API thiếu nhất quán ngay từ đầu.
