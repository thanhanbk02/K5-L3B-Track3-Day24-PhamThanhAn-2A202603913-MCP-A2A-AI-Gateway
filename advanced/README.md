# Bonus Day 24

Hai bài nằm ngoài `solve_case`. Chúng không ghi `outputs/` và không ghi `traces/trace.jsonl`.

## MCP Apps · duyệt case

Server `case-review` chỉ đọc `outputs/` và `traces/trace.jsonl`. `flag_case` ghi thêm `review/flags.jsonl`.

```powershell
python -m advanced.case_review.demo
```

Mở http://127.0.0.1:8010 . Host nhúng `review.html` trong iframe và nói chuyện bằng JSON-RPC `postMessage` (`ui/initialize`, `tool-result`, `tools/call`). Bấm ba case đầu, rồi đánh dấu một case. Đánh dấu cùng lý do lần nữa không thêm dòng.

```powershell
pytest advanced/tests/test_case_review.py
```

Vì sao tách khỏi Evidence Gateway: gateway cấp bằng chứng và ghi audit; màn duyệt chỉ xem kết luận đã lưu. Trộn hai việc sẽ cho UI quyền tạo `evidence_ref`. Người vận hành nên xem trước khi hoàn khi confidence thấp, số tiền lớn, hoặc có `data_conflicts`. Không gửi qua `postMessage` API key, prompt, hay chain-of-thought.

## AG-UI · timeline và chat

```powershell
day24 mock-server --fault-rate 0.05 --port 8002
$env:MCP_ENDPOINT = "http://127.0.0.1:8002/mcp"
python -m advanced.agui.demo
```

Mở http://127.0.0.1:8011 . Khung trái chạy đúng `solve_case`: mỗi lần gọi MCP là một tool call (lần 2 trở đi ghi `retry`), mỗi giao việc là một bước, timeline là JSON Patch. Khung phải chỉ trả lời từ output của phiên đó. Trace demo nằm ở `traces/agui-trace.jsonl`.

```powershell
pytest advanced/tests/test_agui.py
```

`TOOL_CALL_RESULT` chỉ có `evidence_ref`, `domain`, `found`: dữ liệu đơn hàng đầy đủ không cần ra trình duyệt. `STATE_SNAPSHOT` lúc bắt đầu; `STATE_DELTA` cho từng sự kiện. Nếu người dùng đóng tab, lần điều tra đang chạy vẫn kết thúc trong process và không sửa file nộp bài.
