"""Local MCP Apps host: iframe + postMessage, backed by the same review store.

    python -m advanced.case_review.demo
    Open http://127.0.0.1:8010
"""

from __future__ import annotations

import json
from pathlib import Path

from .service import ReviewStore

_ROOT = Path.cwd()
_STORE = ReviewStore(_ROOT)
_UI = Path(__file__).with_name("review.html").read_text(encoding="utf-8")

_HOST = """<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <title>case-review host</title>
  <style>
    body { margin: 0; font: 15px/1.4 "Segoe UI", sans-serif; color: #1c1917; background: #e7e5e4; }
    header {
      display: flex; gap: 8px; align-items: center;
      padding: 10px 12px; background: #1c1917; color: #fafaf9;
    }
    header button, header input { font: inherit; }
    header button { background: #fff; border: 0; padding: 6px 10px; cursor: pointer; }
    iframe { width: 100%; height: calc(100vh - 52px); border: 0; background: #f6f1e7; }
  </style>
</head>
<body>
<header>
  <strong>case-review</strong>
  <span id="cases"></span>
  <input id="case-id" value="L3A_MOCK_001">
  <button id="open" type="button">Mở case</button>
</header>
<iframe id="view" title="review"></iframe>
<script>
const frame = document.getElementById("view");
const caseInput = document.getElementById("case-id");
let ready = false;

function post(message) {
  frame.contentWindow.postMessage(message, "*");
}

async function pushCase(caseId) {
  const response = await fetch("/api/review?case_id=" + encodeURIComponent(caseId));
  const data = await response.json();
  post({
    jsonrpc: "2.0",
    method: "ui/notifications/tool-input",
    params: { arguments: { case_id: caseId } }
  });
  post({
    jsonrpc: "2.0",
    method: "ui/notifications/tool-result",
    params: { structuredContent: data }
  });
}

window.addEventListener("message", async (event) => {
  if (event.source !== frame.contentWindow) return;
  const msg = event.data;
  if (!msg || msg.jsonrpc !== "2.0") return;
  if (msg.method === "ui/initialize") {
    post({ jsonrpc: "2.0", id: msg.id, result: { protocolVersion: "2026-01-26" } });
    return;
  }
  if (msg.method === "ui/notifications/initialized") {
    ready = true;
    await pushCase(caseInput.value.trim());
    return;
  }
  if (msg.method === "tools/call" && msg.params && msg.params.name === "flag_case") {
    const response = await fetch("/api/flag", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(msg.params.arguments || {})
    });
    const data = await response.json();
    post({
      jsonrpc: "2.0",
      id: msg.id,
      result: {
        structuredContent: data,
        content: [{ type: "text", text: data.summary || "" }]
      }
    });
  }
});

document.getElementById("open").addEventListener("click", () => {
  if (ready) pushCase(caseInput.value.trim());
});

fetch("/api/cases").then((response) => response.json()).then((data) => {
  const box = document.getElementById("cases");
  (data.case_ids || []).slice(0, 3).forEach((caseId) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = caseId;
    button.addEventListener("click", () => {
      caseInput.value = caseId;
      if (ready) pushCase(caseId);
    });
    box.appendChild(button);
  });
});

frame.src = "/ui/review.html";
</script>
</body>
</html>
"""


def _json(send_status: int, payload: dict) -> tuple[int, bytes, bytes]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return send_status, b"application/json; charset=utf-8", body


async def _body(receive) -> bytes:
    chunks = []
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break
        chunks.append(message.get("body") or b"")
        if not message.get("more_body"):
            break
    return b"".join(chunks)


async def app(scope, receive, send) -> None:
    if scope["type"] != "http":
        return
    path = scope.get("path") or "/"
    method = scope.get("method") or "GET"
    status = 200
    content_type = b"text/html; charset=utf-8"
    body = b""
    if path in {"/", "/index.html"}:
        body = _HOST.encode("utf-8")
    elif path == "/ui/review.html":
        content_type = b"text/html;profile=mcp-app; charset=utf-8"
        body = _UI.encode("utf-8")
    elif path == "/api/cases":
        status, content_type, body = _json(200, _STORE.list_cases())
    elif path == "/api/review":
        query = (scope.get("query_string") or b"").decode()
        case_id = ""
        for part in query.split("&"):
            if part.startswith("case_id="):
                from urllib.parse import unquote
                case_id = unquote(part.split("=", 1)[1])
        try:
            status, content_type, body = _json(200, _STORE.review(case_id))
        except Exception as exc:
            status, content_type, body = _json(400, {"summary": str(exc)})
    elif path == "/api/flag" and method == "POST":
        try:
            payload = json.loads(await _body(receive) or b"{}")
            flagged = _STORE.flag(
                payload.get("case_id", ""), payload.get("reason_code", ""),
            )
            status, content_type, body = _json(200, flagged)
        except Exception as exc:
            status, content_type, body = _json(400, {"summary": str(exc)})
    else:
        status, content_type, body = 404, b"text/plain", b"not found"
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", content_type),
            (b"cache-control", b"no-store"),
        ],
    })
    await send({"type": "http.response.body", "body": body})


def main() -> None:
    import uvicorn

    print("case-review host http://127.0.0.1:8010")
    uvicorn.run(app, host="127.0.0.1", port=8010, log_level="warning")


if __name__ == "__main__":
    main()
