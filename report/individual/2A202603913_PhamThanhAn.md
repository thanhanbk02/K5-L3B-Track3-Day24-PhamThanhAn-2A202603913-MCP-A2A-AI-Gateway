# Báo cáo Day 24 · Track 3 · Pham Thanh An · 2A202603913

Fork: https://github.com/thanhanbk02/K5-L3B-Track3-Day24-PhamThanhAn-2A202603913-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit>

Lần `day24 run --note "dev"` đã đo 561 lời gọi logic, 561 `server_calls`, 0 retry, 0 fallback. Workflow không gọi trùng một tool trong cùng case, nên cache idempotency không làm giảm `requests`. Mỗi case còn đơn thì khoảng 6 lời gọi (`get_order`, `get_order_items`, `get_payments`, `get_shipment`, `get_refunds`, `get_policy`); 9 case đơn không tồn tại chỉ gọi `get_order`. `RetryPolicy` thử tối đa 3 lần. `retries` chỉ đếm lần gọi lại sau lỗi tạm, không đếm lần cuối cùng nếu cả 3 lần đều lỗi. Với xác suất lỗi `p` mỗi lần gọi, số retry kỳ vọng trên một lời gọi là `p + p²`. Một case thành fallback khi một lời gọi của nó hết 3 lần.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có 503. Mọi lời gọi thành công ngay lần đầu, nên `server_calls` bằng `requests` (khoảng 561) và `retries` bằng 0. |
| `fault=0.05` | 30 | 0 | `p + p² = 0.0525`. Trên khoảng 561 lời gọi thì khoảng 30 retry. Xác suất một lời gọi hết 3 lần là `0.05³ = 0.000125`, tức khoảng 0.07 lời gọi trên cả lần chạy, nên `fallback_cases` kỳ vọng là 0. |
| `fault=0.2` | 130 | 4 | `p + p² = 0.24`, khoảng 130 retry nếu hầu hết 561 lời gọi vẫn được thực hiện. Xác suất một case 6 lời gọi chết là khoảng 4.7% (`1 - 0.992⁶`), nhân với khoảng 90 case thì khoảng 4 case fallback. Case chết giữa chừng không gọi tiếp, nên `requests` có thể thấp hơn 561 một chút và `retries` có thể thấp hơn 135. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
