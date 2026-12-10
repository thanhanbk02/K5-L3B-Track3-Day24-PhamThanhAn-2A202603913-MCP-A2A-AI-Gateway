"""AG-UI web app: investigation timeline plus a chat that only reads the saved output.

    # other terminal, fault injection so retries show up in the timeline
    day24 mock-server --fault-rate 0.05
    python -m advanced.agui.demo
    Open http://127.0.0.1:8011
"""

from __future__ import annotations

import json
from pathlib import Path

from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder

from .runtime import InvestigationSession

_PAGE = Path(__file__).with_name("static").joinpath("index.html").read_text(encoding="utf-8")
_SESSION = InvestigationSession(Path.cwd())
_ENCODER = EventEncoder()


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
    if path in {"/", "/index.html"} and method == "GET":
        body = _PAGE.encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"content-type", b"text/html; charset=utf-8"),
                (b"cache-control", b"no-store"),
            ],
        })
        await send({"type": "http.response.body", "body": body})
        return
    if path == "/agent" and method == "POST":
        try:
            payload = RunAgentInput.model_validate_json(await _body(receive) or b"{}")
        except Exception as exc:
            message = json.dumps({"message": f"Bad run input: {exc}"}).encode()
            await send({
                "type": "http.response.start",
                "status": 400,
                "headers": [(b"content-type", b"application/json")],
            })
            await send({"type": "http.response.body", "body": message})
            return
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"content-type", b"text/event-stream"),
                (b"cache-control", b"no-cache"),
            ],
        })
        async for event in _SESSION.iter_run(payload):
            await send({
                "type": "http.response.body",
                "body": _ENCODER.encode(event).encode("utf-8"),
                "more_body": True,
            })
        await send({"type": "http.response.body", "body": b"", "more_body": False})
        return
    await send({
        "type": "http.response.start",
        "status": 404,
        "headers": [(b"content-type", b"text/plain")],
    })
    await send({"type": "http.response.body", "body": b"not found"})


def main() -> None:
    import uvicorn

    print("AG-UI http://127.0.0.1:8011")
    uvicorn.run(app, host="127.0.0.1", port=8011, log_level="warning")


if __name__ == "__main__":
    main()
