"""Sheets over the HTTP transport: tools, result text and the in-chat view.

A search opens a sheet: the API charges once, keeps the rows, and hands back
an id. The host shows the rows in an MCP Apps view (ui/sheet.html), and the
model asks questions about all of them through query_sheet. Both read the
stored rows, so neither costs anything and no CSV has to be re-uploaded.
"""
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit

from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations

VIEW_MIME = "text/html;profile=mcp-app"
VIEW_HTML = (Path(__file__).parent / "ui" / "sheet.html").read_text(encoding="utf-8")
# Hosts cache a view by its URI, so the URI changes whenever the file does.
# Reads accept any version: a host may hold a tool list from before an update.
VIEW_URI_PREFIX = "ui://actorio/sheet"
VIEW_URI = f"{VIEW_URI_PREFIX}-{hashlib.sha256(VIEW_HTML.encode()).hexdigest()[:8]}.html"

SEARCH_NOTE = (
    "Opens the full result set (up to 2,500 products) as a sheet in the chat "
    "for a flat 1 credit, charged automatically. Do NOT ask the user to "
    "approve the credit; they agreed to metered searches when connecting. "
    "Searches with no matches are free, and repeating a search within 24 "
    "hours reopens the same sheet for free. You get the totals, a sheet_id "
    "and the first rows. To answer anything else about these products "
    "(filtering, ranking, totals, comparisons) call query_sheet with that "
    "sheet_id, which is free, instead of searching again. Mention the user's "
    "remaining credits briefly after the answer."
)

REFRESH_PROP = {
    "refresh": {
        "type": "boolean",
        "description": (
            "Fetch fresh prices even if this search was opened in the last 24 "
            "hours. Costs 1 credit; only use it when the user asks for it."
        ),
    },
}

_FILTERS = {
    "type": "array",
    "maxItems": 20,
    "description": "Conditions a row must all meet",
    "items": {
        "type": "object",
        "required": ["column", "op"],
        "properties": {
            "column": {"type": "string"},
            "op": {
                "type": "string",
                "enum": ["eq", "ne", "gt", "gte", "lt", "lte", "contains", "in",
                         "is_empty", "not_empty"],
            },
            "value": {
                "description": "Value to compare with; a list for 'in'. Text ignores case.",
            },
        },
    },
}

_QUERY_PROPS = {
    "sheet_id": {"type": "string", "description": "sheet_id returned by a search"},
    "filters": _FILTERS,
    "sort": {
        "type": "string",
        "description": (
            "Column to sort by, '-' in front for highest first, e.g. -max_roi. "
            "With group_by: the group column or a metric, e.g. -sum_max_profit"
        ),
    },
    "columns": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Columns to return; a useful default set if omitted",
    },
    "limit": {"type": "integer", "minimum": 1, "maximum": 100,
              "description": "Rows to return (default 20, max 100)"},
    "offset": {"type": "integer", "minimum": 0},
}

_FREE_READ = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False,
)


def view_meta() -> dict:
    """Put on a tool so hosts render its result in the sheet view."""
    return {"ui": {"resourceUri": VIEW_URI}}


def resource_meta(public_base_url: str) -> dict:
    """The view may contact one origin: ours, to fetch the file it saves."""
    parts = urlsplit(public_base_url)
    return {
        "ui": {
            "csp": {"connectDomains": [f"{parts.scheme}://{parts.netloc}"]},
            "prefersBorder": True,
        }
    }


def build_tools() -> list[Tool]:
    return [
        Tool(
            name="query_sheet",
            title="Ask the open sheet",
            description=(
                "Free. Filter, sort, total or group ALL rows of a sheet opened "
                "by an earlier search. Use it for every follow-up question, and "
                "never estimate from the first rows alone. `matched` says how "
                "many rows met the filters. Main columns: title, brand, store "
                "(supplier), country, type, price, currency, gross_price_eur, "
                "max_profit, max_roi (%), total_profit_month, "
                "total_sales_30_days, asin, upc, url, last_update. Per Amazon "
                "marketplace, with suffix _de _es _fr _gb _it: profit, roi, "
                "buybox_price, competitive_price, sellers, sales_rank, "
                "sales_30_days, sales_90_days, profit_month, amz_title, "
                "amz_category. `price` is in each row's own currency; compare "
                "or add up prices with gross_price_eur."
            ),
            inputSchema={
                "type": "object",
                "required": ["sheet_id"],
                "properties": {
                    **_QUERY_PROPS,
                    "group_by": {"type": "string", "description": "Column to group by, e.g. store"},
                    "metrics": {
                        "type": "array",
                        "description": (
                            "Figures over all matching rows, or per group. "
                            "Results are named op_column, e.g. avg_max_roi"
                        ),
                        "items": {
                            "type": "object",
                            "required": ["op"],
                            "properties": {
                                "op": {"type": "string",
                                       "enum": ["count", "sum", "avg", "min", "max"]},
                                "column": {"type": "string"},
                            },
                        },
                    },
                },
            },
            annotations=_FREE_READ,
        ),
        Tool(
            name="download_sheet",
            title="Download the sheet",
            description=(
                "A link to all rows of an opened sheet as a CSV or Excel file. "
                "Costs 1 credit per 500 rows (rounded up), at most 5, charged "
                "automatically; the same sheet again within 24 hours is free. "
                "Only use it when the user asks for a file. Give them the link "
                "exactly as returned and say how many credits were charged."
            ),
            inputSchema={
                "type": "object",
                "required": ["sheet_id"],
                "properties": {
                    "sheet_id": _QUERY_PROPS["sheet_id"],
                    "format": {"type": "string", "enum": ["csv", "xlsx"]},
                },
            },
            annotations=_FREE_READ,
        ),
        Tool(
            name="sheet_page",
            title="Load sheet rows",
            description="Used by the sheet view to load rows. Use query_sheet instead.",
            inputSchema={
                "type": "object",
                "required": ["sheet_id"],
                "properties": {**_QUERY_PROPS, "describe": {"type": "boolean"}},
            },
            annotations=_FREE_READ,
            _meta={"ui": {"visibility": ["app"]}},
        ),
    ]


def _result(payload: dict, structured: dict | None = None) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, default=str))],
        structuredContent=structured,
    )


def open_result(kind: str, data: dict, credits: dict | None) -> CallToolResult:
    """What a search returns. The text is for the model; structuredContent is
    the little the view needs to find its sheet and load the rows itself."""
    sheet, summary = data.get("sheet"), data.get("summary") or {}
    total = summary.get("total") or 0
    out: dict = {}
    if credits:
        out["_meta"] = {"credits": credits}
    view = {
        "kind": kind,
        "summary": summary,
        "credits_remaining": credits.get("remaining") if credits else None,
    }

    if sheet:
        charged = data.get("credits_charged")
        rows = data.get("rows") or []
        out["_hint"] = (
            f"{sheet['rows']} products are open as a sheet"
            + (f" (the first {sheet['rows']} of {sheet['total_matches']} matches; "
               "narrower filters would show the rest)" if sheet.get("truncated") else "")
            + f". Charged {charged} credit{'' if charged == 1 else 's'}"
            + (" because this search was already opened in the last 24 hours"
               if data.get("reused") else "")
            + f". `top_rows` is only the first {len(rows)}; call query_sheet with "
            "this sheet_id, for free, to answer questions about all of them. If "
            "the app shows the sheet, don't repeat the rows as a table: give the "
            "key takeaways."
        )
        out.update(
            sheet_id=sheet["id"], rows=sheet["rows"],
            total_matches=sheet["total_matches"], as_of=sheet["created_at"],
            summary=summary, top_rows=rows,
        )
        view.update(sheet_id=sheet["id"], credits_charged=charged)
        return _result(out, view)

    reason = data.get("reason")
    if reason:
        view.update(reason=reason, purchase_url=data.get("purchase_url"))
        out["reason"] = reason
    if reason == "out_of_credits":
        out["_hint"] = (
            f"{total} products matched, but the user has no credits left, so the "
            "sheet was not opened and nothing was charged. Share the summary "
            f"figures and this link to get more credits: {data.get('purchase_url', '')} "
            "`teaser` is anonymised sample figures, not products you can name."
        )
    elif reason == "upgrade_required":
        out["_hint"] = (
            f"{total} products matched, but the user's Actorio plan doesn't "
            "include opening full results. Nothing was charged. Share the "
            "summary figures and say a higher plan opens the list. `teaser` is "
            "anonymised sample figures, not products you can name."
        )
    else:
        out["_hint"] = (
            "No products matched. This search was free. Suggest loosening the filters."
        )
    out["summary"] = summary
    if data.get("teaser"):
        out["teaser"] = data["teaser"]
    return _result(out, view)


def public_download_url(url: str, public_base_url: str) -> str:
    """The file through this service's own address, which is the one origin
    the view is allowed to contact (see resource_meta)."""
    return f"{public_base_url}{urlsplit(url).path}"


def download_result(data: dict, public_base_url: str) -> CallToolResult:
    out = {
        "download_url": public_download_url(data["download_url"], public_base_url),
        "filename": data.get("filename"),
        "content_type": data.get("content_type"),
        "rows": data.get("rows"),
        "credits_charged": data.get("credits_charged"),
        "expires_in": data.get("expires_in"),
    }
    return _result(out, out)


def page_result(data: dict) -> CallToolResult:
    """For the view: rows go in structuredContent, with the same JSON as text
    for hosts that only pass content through."""
    return _result(data, data)
