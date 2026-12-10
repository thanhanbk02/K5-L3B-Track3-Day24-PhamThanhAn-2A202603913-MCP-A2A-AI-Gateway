# Báo cáo Day 24 · Track 3 · Pham Thanh An · 2A202603913

Fork: https://github.com/thanhanbk02/K5-L3B-Track3-Day24-PhamThanhAn-2A202603913-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: e03dfcb

Lần `day24 run --note "dev"` đã đo 561 lời gọi logic, 561 `server_calls`, 0 retry, 0 fallback. Workflow không gọi trùng một tool trong cùng case, nên cache idempotency không làm giảm `requests`. Mỗi case còn đơn thì khoảng 6 lời gọi (`get_order`, `get_order_items`, `get_payments`, `get_shipment`, `get_refunds`, `get_policy`); 9 case đơn không tồn tại chỉ gọi `get_order`. `RetryPolicy` thử tối đa 3 lần. `retries` chỉ đếm lần gọi lại sau lỗi tạm, không đếm lần cuối cùng nếu cả 3 lần đều lỗi. Với xác suất lỗi `p` mỗi lần gọi, số retry kỳ vọng trên một lời gọi là `p + p²`. Một case thành fallback khi một lời gọi của nó hết 3 lần.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có 503. Mọi lời gọi thành công ngay lần đầu, nên `server_calls` bằng `requests` (khoảng 561) và `retries` bằng 0. |
| `fault=0.05` | 30 | 0 | `p + p² = 0.0525`. Trên khoảng 561 lời gọi thì khoảng 30 retry. Xác suất một lời gọi hết 3 lần là `0.05³ = 0.000125`, tức khoảng 0.07 lời gọi trên cả lần chạy, nên `fallback_cases` kỳ vọng là 0. |
| `fault=0.2` | 130 | 4 | `p + p² = 0.24`, khoảng 130 retry nếu hầu hết 561 lời gọi vẫn được thực hiện. Xác suất một case 6 lời gọi chết là khoảng 4.7% (`1 - 0.992⁶`), nhân với khoảng 90 case thì khoảng 4 case fallback. Case chết giữa chừng không gọi tiếp, nên `requests` có thể thấp hơn 561 một chút và `retries` có thể thấp hơn 135. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

`fault=0` đúng cả hai số: 0 retry, 0 fallback. `fault=0.05` đúng fallback 0; retry đo được 28, dự đoán 30. Lệch 2 vì 503 được bốc ngẫu nhiên quanh trung bình `561 × 0.0525 ≈ 29`. `fault=0.2` đo 150 retry và 5 fallback, dự đoán 130 và 4. Cơ chế đúng: 5 case chết giữa chừng nên `requests` tụt từ 561 xuống 548 (ít hơn 13 lời gọi). Trung bình `548 × 0.24 ≈ 132` retry; lần bốc này gặp nhiều 503 ở lần gọi đầu hơn trung bình nên retry thành 150, và số case hết 3 lần là 5 thay vì 4.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `9aeec50035bf` | 561 | 561 | 0 | 0 | 0 |
| `fault=0.05` | `9aeec50035bf` | 561 | 589 | 28 | 0 | 0 |
| `fault=0.2` | `9aeec50035bf` | 548 | 698 | 150 | 5 | 5 |

`failures` ở `fault=0.2` là 5 lỗi `transient`. Cùng `workflow_sha` nên ba dòng so cùng một bản `solve_case`.

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được hết lỗi ở `fault=0.05`: 28 retry, 0 failure, 0 fallback. Ở `fault=0.2` retry vẫn xử lý phần lớn (150 retry) nhưng 5 lời gọi hết 3 lần, nên 5 case fallback.
- `server_calls` lớn hơn `requests` đúng bằng số retry, vì mỗi lần 503 được gọi lại tính thêm một lần tới server. `fault=0`: 561 bằng 561. `fault=0.05`: 589 − 561 = 28. `fault=0.2`: 698 − 548 = 150.
- Ở `fault=0.2`, năm case fallback là `L3A_MOCK_008` (`get_payments`), `L3A_MOCK_013` (`get_policy`), `L3A_MOCK_015` (`get_order`), `L3A_MOCK_049` (`get_order_items`), `L3A_MOCK_054` (`get_refunds`). CLI ghi các case đó thành `insufficient_evidence`, hoàn 0, confidence 0.2, dù evidence các tool trước đó có thể đã đủ để kết luận. Vì vậy sau thí nghiệm server được bật lại với fault-rate 0 và chạy `day24 run --note "final"`: 561 requests, 0 retry, 0 fallback. Output được chấm là lần chạy này.

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: ở `server_503_twice`, naive chết ngay lần 503 đầu (`CRASH`, 1 call). `ResilientGateway` xếp lỗi này vào `transient`, gọi lại tối đa 3 lần với backoff, nên resilient thành `OK` với 2 retry và 4 server calls. Ở `duplicate_calls`, naive gọi server 5 lần; resilient chỉ 2 lần và `dedup` 3, vì cache theo `(case_id, tool, args)` trả lại kết quả cũ và các lời gọi song song dùng chung một future.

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
