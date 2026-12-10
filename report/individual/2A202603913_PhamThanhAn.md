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

`L3A_MOCK_007`. Khách viết đã trả cho đơn `17730abfa8d9d28e57620c6e99043790` và không nghe hồi âm. Coordinator giao `LOOKUP_ORDER` cho order-agent. Agent chỉ gọi `get_order`. Server trả `found: false` với ref `ev_MOCK_W0x3DRSZC6I1gDbY-JnVonYm7sGk_4ST`. Handoff `ORDER_NOT_FOUND`. Không gọi payment, shipment, refund hay policy. Verifier `PASS`. Kết luận `insufficient_evidence`, `needs_investigation`, confidence 0.2, hoàn 0 BRL, action `ESCALATE_TO_MANUAL_REVIEW`, cause `ORDER_NOT_FOUND`. Ref của sự vắng mặt là bằng chứng duy nhất. Không lấy câu "I paid" làm bằng chứng đã trừ tiền.

### 3.2 Một case có `data_conflicts`

`L3A_MOCK_021`. Khách nói đơn `be8e82214fcaada34c6b645f54e20737` trễ 22 ngày và xin bồi thường. Order-agent gọi `get_order` (`ev_MOCK_0vG_Xam4vXOjS6-0TwmSJ-uQVyIFxaBq`) và `get_order_items` (`ev_MOCK_9q6RjNsgdkKehutp027bBybS2n465C7I`). Payment-agent gọi `get_payments` (`ev_MOCK_WH1To-Z-Xp-nAlmdIkd_KxCGGD7PzOZz`) nhưng ref này không vào output vì kết luận không dùng số tiền đã trả. Shipment-agent gọi `get_shipment` (`ev_MOCK_0Q8NyU7BuMuXu0o_HyrKCPMxAC_-91vA`). Ngày giao trên đơn và trên vận đơn khác nhau. Policy-agent gọi `get_policy(topic=data_sources)` (`ev_MOCK_3NBn8lMpxj3GWcX_j9fauN12AGIXnA35`), `policy_decided` là `DELIVERY_DATE_SHIPMENT`. Output ghi `data_conflicts`: field `delivered_at`, sources `order` và `shipment`, `selected_source` `shipment`, `resolution_code` `PREFER_SHIPMENT`. Theo ngày của vận đơn, giao sau ngày ước tính, và `handed_to_carrier_at` trước `shipping_limit_date` của item, nên lỗi thuộc hãng. Policy `late_delivery` (`ev_MOCK_sF8sP8cTqv6cEt2XVU7H_zUw6prG6G63`) chỉ hoàn phí ship: 14.1 BRL, action `REFUND_FREIGHT`, party `logistics_provider` / `carrier_loggi`, confidence 0.9. Số "22 ngày" trong lời khách không được dùng.

### 3.3 Một case bạn làm sai hoặc không chắc

`L3A_MOCK_082`. Khách hỏi hoàn tiền của đơn đã huỷ `ec07c952b2e699cd885db38a3c9362f9`. Refund-agent thấy một refund `failed`. Code ưu tiên `refund_failed` trước `canceled_order_paid`, nên chỉ trích `get_refunds` (`ev_MOCK_Z-6kY1UMcvxAeBec32AuUgsl1-UvGq6j`) và `get_policy(refund_sla)` (`ev_MOCK_Is_lIUmbYbxC1-xq0CUxIWFBkfvb6WYP`). Kết luận `refund_failed`, hoàn lại 109.71 BRL cho `rf_f18a5320bea10016`, party `payment_provider`, confidence 0.9. Order-agent và payment-agent có gọi tool nhưng ref của họ không vào output. Chỗ không chắc: 109.71 có bằng toàn bộ tiền đã capture hay không. Nếu refund lỗi chỉ là một phần, phần còn lại của đơn huỷ chưa được hoàn. Sửa bằng cách so `amount` của refund lỗi với tổng capture, rồi thêm một dòng hoàn phần thiếu nếu policy `refund` yêu cầu hoàn đủ tiền đã trừ.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Refund, trừ trùng và lệch ngày giao không có trong Olist gốc. Kết luận `refund_failed` hay `duplicate_charge` chỉ đúng trên bản đã tiêm, không suy ra sàn Olist năm 2016–2018 thật sự hoàn tiền như vậy. |
| Lời khiếu nại sinh từ mẫu câu | Câu "22 ngày" hoặc "charged twice" là khuôn. Kết luận lấy từ evidence. Một tin nhắn thật, mơ hồ hoặc nhiều ngôn ngữ có thể không rơi vào 11 nhãn này. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | 503 ở `fault=0.2` làm 5 case thành `insufficient_evidence` dù dữ liệu còn đó. Trên mạng thật, lỗi có thể dính một tool lâu hơn 3 lần và không độc lập từng request. |
| Chấm bằng scorer so với đáp án có sẵn | Điểm đo khớp nhãn và ref của bộ case, không đo một nhân viên CSKH có chấp nhận hoàn 14.1 BRL phí ship hay không. |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

Cursor, model Grok, được dùng để viết `solve_case`, điền `ARCHITECTURE.md`, chạy thí nghiệm fault-rate và điền báo cáo này. Tài liệu đã đọc: `README.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `RUBRIC.md`, `SUBMISSION.md`. Không trao đổi code với người khác.

## 6. Bonus (nếu làm)

Đã làm cả hai bài trong `advanced/`. Cách chạy: `advanced/README.md`.

- MCP Apps: `python -m advanced.case_review.demo` (http://127.0.0.1:8010). Test `pytest advanced/tests/test_case_review.py`.
- AG-UI: mock-server `--fault-rate 0.05 --port 8002`, rồi `python -m advanced.agui.demo` (http://127.0.0.1:8011). Test `pytest advanced/tests/test_agui.py`.

![Duyệt case](bonus/case-review.png)

![Timeline và chat](bonus/agui.png)
