# Architecture Record · Day 24 · Track 3

Thiết kế của `src/student_agent/workflow.py`. Mọi số liệu nghiệp vụ đi qua `gateway.call`. Trace chỉ ghi sự kiện và `decision_code`.

## 1. System overview

`day24 run` đọc `inputs/<case_id>.json` và gọi `solve_case(case, gateway, trace)`. Hàm đó là coordinator. Các specialist là các đoạn trong cùng hàm, không phải process riêng. Mỗi specialist gọi đúng tool của mình qua `ResilientGateway`. Verifier không gọi tool. CLI ghi `outputs/<case_id>.json` và hai sự kiện `case_received`, `case_finalized`.

```text
inputs/<case_id>.json
        │
        v
coordinator (solve_case)
        │  task_assigned / handoff
        v
order-agent → payment-agent → shipment-agent → refund-agent → policy-agent
        │              gateway.call                    │
        v                                               v
ResilientGateway → EvidenceGateway → mock-server :8001/mcp
        │
        v
verifier → outputs/<case_id>.json
        │
        └── traces/trace.jsonl
```

Đơn `found: false` thì dừng sau order-agent. Không có vòng lặp giữa các agent.

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff | Tool được gọi |
| --- | --- | --- | --- | --- |
| Coordinator | `case_id`, `referenced_order_ids`, `received_at` | Giao việc, chọn `primary_issue` theo thứ tự ưu tiên, ghép output | `task_assigned`; nhận handoff | Không |
| Order/item | `order_id` từ `referenced_order_ids` | Đơn có tồn tại không, item, giá, phí ship, `shipping_limit_date`, seller | `ORDER_FOUND` hoặc `ORDER_NOT_FOUND` | `get_order`, `get_order_items` |
| Payment | `order_id` | Các lần capture, tổng đã trả, capture trùng cùng `authorization_id` và cùng số tiền | `PAYMENTS_REVIEWED` | `get_payments` |
| Shipment | `order_id` | `delivered_at`, `handed_to_carrier_at`, `shipment_id`, `carrier_id` | `SHIPMENT_REVIEWED` | `get_shipment` |
| Refund | `order_id` | Refund `failed` hoặc `pending`, hạn `expected_by` | `REFUNDS_REVIEWED` | `get_refunds` |
| Policy | topic đã chọn | Luật hoàn tiền, SLA, thanh toán, giao trễ, nguồn ngày giao | `DATA_SOURCE_SELECTED`, `POLICY_APPLIED` | `get_policy` |
| Verifier | bản nháp và tập ref đã nhận trong case | Kiểm bất biến ở mục 6. Không đạt thì hạ cấp | `verification_completed` | Không |

Thứ tự chọn `primary_issue` khi đơn tồn tại: `refund_failed`, `refund_pending`, `duplicate_charge`, `canceled_order_paid`, `unavailable_order_paid`, `payment_mismatch`, `valid_split_payment`, `late_delivery_seller` hoặc `late_delivery_logistics`, còn lại `unsupported_claim`. Thiếu ngày giao thì `insufficient_evidence`.

Order-agent không gọi `get_seller`. Seller id lấy từ item. Đơn `unavailable_order_paid` để `seller_ids` rỗng.

## 3. Giao tiếp giữa các agent

Không có message bus. Coordinator và specialist dùng chung bộ nhớ của một lần gọi `solve_case`. Mọi trace event mang `case_id`. `forget_case` ở CLI xoá cache gateway khi case kết thúc, nên ref không sang case sau.

| Bước | Coordinator giao | Agent trả lại | Điều kiện handoff |
| --- | --- | --- | --- |
| Order | `order_id` | order, items, hoặc `found: false` | Luôn một lần. `ORDER_NOT_FOUND` thì dừng |
| Payment | `order_id` | danh sách capture | Chỉ khi đơn tồn tại. Một lần |
| Shipment | `order_id` | shipment hoặc `found: false` | Chỉ khi đơn tồn tại. Một lần |
| Refund | `order_id` | danh sách refund | Chỉ khi đơn tồn tại. Một lần |
| Policy | `topic` | object policy | `data_sources` khi hai ngày giao khác nhau; topic nghiệp vụ khi đã chọn issue |

Không có timeout riêng giữa agent. Mỗi `gateway.call` dùng `call_timeout` 60 giây của `RetryPolicy`. Không có nhánh nào giao lại cho agent đã chạy, nên không có vòng lặp.

`decision_code` quan sát được: `LOOKUP_ORDER`, `CHECK_PAYMENTS`, `CHECK_SHIPMENT`, `CHECK_REFUNDS`, `RESOLVE_DATA_CONFLICT`, `APPLY_POLICY`, `ORDER_NOT_FOUND`, `ORDER_FOUND`, `PAYMENTS_REVIEWED`, `SHIPMENT_REVIEWED`, `REFUNDS_REVIEWED`, `DATA_SOURCE_SELECTED`, `POLICY_APPLIED`, `DELIVERY_DATE_SHIPMENT`, `PASS`.

## 4. Evidence lifecycle

`EvidenceGateway` kiểm envelope `day24-mcp-evidence-v1` trước khi trả cho agent. `ResilientGateway` cache theo `(case_id, tool, args)`. Cùng bộ ba trong một case không gọi server lần nữa.

Agent nào dùng một kết quả thì `trace.emit(tool_result_consumed)` với đúng `evidence_ref`. Output chỉ đưa ref chống đỡ kết luận:

| Issue | Ref được trích |
| --- | --- |
| `insufficient_evidence` vì đơn vắng | `get_order` |
| `refund_failed`, `refund_pending` | `get_refunds`, `get_policy(refund_sla)` |
| `duplicate_charge` | `get_payments`, `get_policy(payments)` |
| `canceled_order_paid` | `get_order`, `get_payments`, `get_policy(refund)` |
| `unavailable_order_paid` | thêm `get_order_items` |
| `payment_mismatch`, `valid_split_payment` | `get_payments`, `get_order_items`, `get_policy(payments)` |
| giao trễ | `get_order`, `get_order_items`, `get_shipment`, `get_policy(late_delivery)` |
| `unsupported_claim` | `get_order`, `get_shipment`, `get_policy(late_delivery)` |

Nếu có `data_conflicts`, thêm ref của `get_policy(data_sources)`. Ref trong output mà không có `tool_result_consumed` thì verifier hạ cấp.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`) | Hết lần retry thì `GatewayError(transient)`, case ra `insufficient_evidence` (`fallback.py`) | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Not found | Không: cache âm theo idempotency key | `try_call` để agent hạ cấp kết luận, hoặc fallback của CLI | `FALLBACK_TOOL_NOT_FOUND` |
| Response sai evidence contract | Không | Fallback, không dùng dữ liệu đó | `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua provider kế tiếp, circuit breaker (`llm_gateway.py`) | Rule fallback bắt buộc | Không trace prompt; ghi `provider` vào attributes nếu cần |
| Source conflict | Không retry. Hai timestamp khác nhau là dữ liệu, không phải lỗi mạng | Dùng nguồn policy chỉ định. Ghi `data_conflicts` với `field=delivered_at`, `sources=[order, shipment]`, `selected_source`, `resolution_code` là `PREFER_SHIPMENT` hoặc `PREFER_ORDER` | `policy_decided` mã `DELIVERY_DATE_SHIPMENT` hoặc `DELIVERY_DATE_ORDER` |
| Invalid specialist result | Không | Verifier đặt `needs_investigation`, confidence 0.2, hoàn 0, action `ESCALATE_TO_MANUAL_REVIEW`, party `unknown` | `verification_completed` với mã lỗi, ví dụ `REFUND_TOTAL_MISMATCH` |

`solve_case` dùng `gateway.call`, không dùng `try_call`. Một tool chết làm cả case fallback ở CLI. Workflow này không gọi LLM. `LLM_PROVIDER` để trống.

Xung đột ngày giao: so `order.order_delivered_customer_date` với `shipment.delivered_at`. Policy `data_sources.delivery_date` có chữ `shipment` hoặc `carrier` thì chọn shipment. Trễ tính theo ngày lịch của nguồn đã chọn so với `order_estimated_delivery_date`. Bàn giao sau `shipping_limit_date` muộn nhất của item, tính cả giờ, là `late_delivery_seller`. Ngược lại là `late_delivery_logistics`.

## 6. Verification invariants

Verifier chạy trong process, trước khi trả dict cho CLI:

- tổng `refund_lines[].amount_brl` bằng `recommended_refund_brl` sau khi làm tròn 2 chữ số;
- `no_action` thì tiền hoàn bằng 0;
- `action_required` thì `resolution_actions` không rỗng;
- mọi ref trong output nằm trong tập ref `gateway.call` đã trả cho đúng case này;
- `confidence` nằm trong `[0, 1]`;
- `insufficient_evidence` thì confidence không quá 0.4 và hoàn 0;
- `late_delivery_seller` thì party là `seller`; `late_delivery_logistics` thì party là `logistics_provider`.

CLI kiểm thêm schema `day24-l3a-output-v2` và `case_id` khớp file input. Entity trong output lấy từ evidence của tool đã trích: `order_id` đã gọi, item id, seller id, payment reference, shipment id. Không thêm id cắt từ lời khách.

## 7. Reproducibility

Không dùng model. Kết luận là luật trên evidence và text của `get_policy`.

| Hạng mục | Giá trị |
| --- | --- |
| Python | 3.11 trở lên. Máy chạy này dùng 3.14. Dependency trong `pyproject.toml`, cài `pip install -e ".[dev]"` |
| Song song | `solve_case` gọi tool tuần tự. CLI chạy 100 case tuần tự |
| Retry | `max_attempts=3`, `base_delay=0.5`, `max_delay=8`, `jitter=0.25`, `call_timeout=60` |
| Seed lỗi | `day24 mock-server` không nhận seed. `fault=0.05` và `fault=0.2` là một lần bốc. `fault=0` và `--note final` không tiêm lỗi |
| Lệnh | `day24 mock-server` rồi `day24 run --note final`. Thí nghiệm: `--fault-rate` 0, 0.05, 0.2 với `--note fault=...` |
| Hash code lần đo | `workflow_sha` `9aeec50035bf` trong `results/runs.csv` |

Không ghi API key. `MCP_API_KEY` chỉ nằm trong `.env`, không commit.
