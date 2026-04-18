"""Result formatting and truncation utilities.

All formatters produce **compact** output to minimise token consumption
when results are fed back to an LLM.  Tabular data uses a columnar
layout (column names listed once, rows as value-arrays) instead of
repeating keys on every row.
"""

import json
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

MAX_RESPONSE_CHARS = 25000


def _serialize_value(v: Any) -> Any:
    """Convert non-JSON-serializable values to strings."""
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, time):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, bytes):
        return v.hex()
    return v


def serialize_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Make all values in result rows JSON-serializable."""
    return [{k: _serialize_value(v) for k, v in row.items()} for row in rows]


def _to_columnar(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Convert list-of-dicts to columnar format: columns + data arrays.

    Input:  [{"A": 1, "B": "x"}, {"A": 2, "B": "y"}]
    Output: {"columns": ["A", "B"], "data": [[1, "x"], [2, "y"]]}

    This avoids repeating column names on every row, cutting tokens
    dramatically for wide result sets.
    """
    if not rows:
        return {"columns": [], "data": []}
    columns = list(rows[0].keys())
    data = [[_serialize_value(row.get(c)) for c in columns] for row in rows]
    return {"columns": columns, "data": data}


def compact_json(obj: Any) -> str:
    """Serialize to compact JSON (no indent, no extra spaces)."""
    return json.dumps(obj, ensure_ascii=False, default=str, separators=(",", ":"))


def format_results(
    rows: list[dict[str, Any]],
    execution_time: float,
    total_count: int | None = None,
    offset: int = 0,
    has_more: bool = False,
) -> str:
    """Format query results as compact columnar JSON."""
    columnar = _to_columnar(rows)

    response: dict[str, Any] = {
        "count": len(rows),
        "execution_time_s": round(execution_time, 2),
        **columnar,
    }

    if offset:
        response["offset"] = offset
    if total_count is not None:
        response["total_count"] = total_count
    if has_more:
        response["has_more"] = True
        response["next_offset"] = offset + len(rows)

    text = compact_json(response)

    if len(text) > MAX_RESPONSE_CHARS:
        # Truncate rows progressively until under limit
        data = columnar["data"]
        while len(data) > 1:
            data = data[: len(data) // 2]
            response["data"] = data
            response["count"] = len(data)
            response["truncated"] = True
            response["has_more"] = True
            response["next_offset"] = offset + len(data)
            text = compact_json(response)
            if len(text) <= MAX_RESPONSE_CHARS:
                break

    return text


def format_table_list(tables: list[dict[str, Any]]) -> str:
    """Format a list of tables as a concise markdown-like output."""
    if not tables:
        return "No tables found."

    lines = []
    for t in tables:
        name = t.get("name", t.get("TABLE_NAME", "?"))
        kind = t.get("kind", t.get("TABLE_TYPE", ""))
        rows = t.get("rows", t.get("ROW_COUNT", ""))
        line = f"- {name}"
        if kind:
            line += f" ({kind})"
        if rows not in ("", None):
            line += f" [{rows} rows]"
        lines.append(line)
    return "\n".join(lines)
