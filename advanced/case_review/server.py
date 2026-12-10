"""case-review MCP server. Tools read outputs/ and traces/; flag_case appends review/flags.jsonl."""

from __future__ import annotations

from pathlib import Path

from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer

from .service import UI_URI, ReviewStore, tool_result

_HTML = (Path(__file__).with_name("review.html")).read_text(encoding="utf-8")


def build_server(root: Path) -> MCPServer:
    store = ReviewStore(root)
    apps = Apps()

    @apps.tool(
        resource_uri=UI_URI,
        name="review_case",
        description="Show one saved case: assessment, refund, trace timeline, and evidence links.",
    )
    def review_case(case_id: str):
        return tool_result(store.review(case_id))

    @apps.tool(
        resource_uri=UI_URI,
        visibility=["app"],
        name="flag_case",
        description="Operator flag. Callable from the review UI only. Does not change outputs/.",
    )
    def flag_case(case_id: str, reason_code: str):
        return tool_result(store.flag(case_id, reason_code))

    apps.add_html_resource(
        UI_URI,
        _HTML,
        name="case-review",
        description="Sandboxed review screen for one case.",
    )
    server = MCPServer("case-review", extensions=[apps])

    @server.tool(description="List case ids that already have an output file.")
    def list_cases():
        return tool_result(store.list_cases())

    @server.tool(description="List operator flags. Same case and reason appear once.")
    def list_flagged():
        return tool_result(store.list_flagged())

    return server
