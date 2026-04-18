"""Snowflake MCP Server - compact, stable, and read-only by design.

This implementation intentionally keeps a small tool surface (7 tools)
to maximize practical agent performance in real conversations.
"""

import argparse
import logging
import os
import sys
import time
from io import TextIOWrapper
from typing import Any, Optional

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.stdio import stdio_server
from pydantic import BaseModel, ConfigDict, Field, field_validator

from snowflake_mcp import __version__
from snowflake_mcp.catalog import SemanticModel
from snowflake_mcp.connection import SnowflakeConnection
from snowflake_mcp.formatting import _to_columnar, compact_json, format_results
from snowflake_mcp.security import (
    sanitize_fqn,
    sanitize_identifier,
    sanitize_like_pattern,
    validate_readonly_query,
)

_original_stdout = sys.stdout
_original_stdin = sys.stdin

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("snowflake_mcp")

_db: Optional[SnowflakeConnection] = None
_catalog: Optional[SemanticModel] = None

mcp = FastMCP(
    "snowflake_mcp",
    instructions="""
You have access to Snowflake through a compact set of specialized tools.

Design intent:
- Use as few tools as possible for higher reliability in long conversations.
- Prefer structured tools over raw SQL.
- Keep queries read-only.

Tool selection guide:
- Databases      -> snowflake_list_databases
- Schemas        -> snowflake_list_schemas
- Tables/views   -> snowflake_list_tables
- Table structure-> snowflake_describe_table
- Table stats    -> snowflake_get_table_stats
- Find columns   -> snowflake_search_columns
- Custom SQL     -> snowflake_execute_query (last resort)
""",
)


def _get_db() -> SnowflakeConnection:
    global _db
    if _db is None:
        _db = SnowflakeConnection()
        logger.info("Snowflake connection initialized")
    return _db


def _get_catalog() -> SemanticModel:
    global _catalog
    if _catalog is None:
        _catalog = SemanticModel()
        logger.info("Semantic catalog loaded")
    return _catalog


def _safe_execute(db: SnowflakeConnection, query: str) -> list[dict[str, Any]]:
    cleaned = validate_readonly_query(query)
    return db.execute_query(cleaned)


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class ListDatabasesInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    environment: Optional[str] = Field(
        default=None,
        description="Filter by environment prefix when present (for example DEV or PROD)",
    )
    filter: Optional[str] = Field(
        default=None,
        description="Filter database names (SQL LIKE pattern, for example '%GOLD%')",
    )
    layer: Optional[str] = Field(
        default=None,
        description="Filter by semantic layer: bronze, silver, gold, platinum",
    )


class ListSchemasInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    database: str = Field(..., description="Database name", min_length=1)


class ListTablesInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    database: str = Field(..., description="Database name", min_length=1)
    schema_name: Optional[str] = Field(default=None, description="Schema name (default: all schemas)")
    filter: Optional[str] = Field(default=None, description="Filter table names (SQL LIKE pattern)")
    limit: int = Field(default=50, description="Max rows returned", ge=1, le=500)
    offset: int = Field(default=0, description="Pagination offset", ge=0)


class DescribeTableInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    database: str = Field(..., description="Database name", min_length=1)
    schema_name: str = Field(..., description="Schema name", min_length=1)
    table: str = Field(..., description="Table name", min_length=1)
    include_sample: bool = Field(default=True, description="Include 3 sample rows")


class ExecuteQueryInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    query: str = Field(..., description="Read-only SQL query", min_length=1)
    limit: int = Field(default=100, description="Max rows to return", ge=1, le=1000)
    offset: int = Field(default=0, description="Pagination offset", ge=0)

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Query cannot be empty")
        return value


class SearchColumnsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    database: str = Field(..., description="Database to search in", min_length=1)
    pattern: str = Field(..., description="Column name pattern (SQL LIKE)", min_length=1)
    schema_name: Optional[str] = Field(default=None, description="Optional schema filter")


class TableStatsInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    database: str = Field(..., description="Database name", min_length=1)
    schema_name: str = Field(..., description="Schema name", min_length=1)
    table: str = Field(..., description="Table name", min_length=1)


_TOOL_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


@mcp.tool(name="snowflake_list_databases", annotations={"title": "List Databases", **_TOOL_ANNOTATIONS}, structured_output=False)
async def snowflake_list_databases(params: ListDatabasesInput) -> str:
    """List databases and enrich with semantic metadata when available."""
    try:
        db = _get_db()
        catalog = _get_catalog()

        query = "SHOW DATABASES"
        if params.filter:
            query += f" LIKE '{sanitize_like_pattern(params.filter)}'"

        rows = db.execute_query(query)

        results = []
        for row in rows:
            name = row.get("name", "")
            enriched = catalog.enrich_database(name)
            if params.environment and enriched.get("environment") != params.environment.upper():
                continue
            if params.layer and enriched.get("layer") != params.layer.lower():
                continue
            results.append(enriched)

        return compact_json({"count": len(results), "databases": results})
    except Exception as e:
        return f"Error: {e}"


@mcp.tool(name="snowflake_list_schemas", annotations={"title": "List Schemas", **_TOOL_ANNOTATIONS}, structured_output=False)
async def snowflake_list_schemas(params: ListSchemasInput) -> str:
    """List schemas in one database."""
    try:
        db = _get_db()
        safe_db = sanitize_identifier(params.database)
        rows = db.execute_query(f"SHOW SCHEMAS IN DATABASE {safe_db}")

        schemas = []
        for row in rows:
            name = row.get("name", "")
            if name == "INFORMATION_SCHEMA":
                continue
            schemas.append(
                {
                    "name": name,
                    "owner": row.get("owner", ""),
                    "comment": row.get("comment", ""),
                }
            )

        return compact_json({"database": params.database, "count": len(schemas), "schemas": schemas})
    except Exception as e:
        return f"Error: {e}"


@mcp.tool(name="snowflake_list_tables", annotations={"title": "List Tables and Views", **_TOOL_ANNOTATIONS}, structured_output=False)
async def snowflake_list_tables(params: ListTablesInput) -> str:
    """List tables and views with pagination support."""
    try:
        db = _get_db()
        target = sanitize_fqn(params.database, params.schema_name) if params.schema_name else sanitize_identifier(params.database)

        query = f"SHOW TABLES IN {target}"
        if params.filter:
            query = f"SHOW TABLES LIKE '{sanitize_like_pattern(params.filter)}' IN {target}"

        rows = db.execute_query(query)

        view_query = query.replace("SHOW TABLES", "SHOW VIEWS")
        try:
            view_rows = db.execute_query(view_query)
            for row in view_rows:
                row["kind"] = "VIEW"
            rows.extend(view_rows)
        except Exception:
            pass

        total = len(rows)
        page = rows[params.offset : params.offset + params.limit]

        result_rows = []
        for row in page:
            result_rows.append(
                {
                    "name": row.get("name", ""),
                    "kind": row.get("kind", "TABLE"),
                    "schema": row.get("schema_name", params.schema_name or ""),
                    "rows": row.get("rows", ""),
                    "comment": row.get("comment", ""),
                }
            )

        result: dict[str, Any] = {
            "database": params.database,
            "count": len(result_rows),
            "total_count": total,
            "offset": params.offset,
            "has_more": params.offset + params.limit < total,
            "tables": result_rows,
        }
        if result["has_more"]:
            result["next_offset"] = params.offset + params.limit

        return compact_json(result)
    except Exception as e:
        return f"Error: {e}"


@mcp.tool(name="snowflake_describe_table", annotations={"title": "Describe Table", **_TOOL_ANNOTATIONS}, structured_output=False)
async def snowflake_describe_table(params: DescribeTableInput) -> str:
    """Describe table columns and optionally return a small sample."""
    try:
        db = _get_db()
        fqn = sanitize_fqn(params.database, params.schema_name, params.table)

        desc_rows = db.execute_query(f"DESCRIBE TABLE {fqn}")
        columns = []
        for row in desc_rows:
            columns.append(
                {
                    "name": row.get("name", ""),
                    "type": row.get("type", ""),
                    "nullable": row.get("null?", ""),
                    "default": row.get("default", ""),
                    "comment": row.get("comment", ""),
                }
            )

        result: dict[str, Any] = {
            "table": fqn,
            "column_count": len(columns),
            "columns": columns,
        }

        if params.include_sample:
            try:
                sample = db.execute_query(f"SELECT * FROM {fqn} LIMIT 3")
                result["sample"] = _to_columnar(sample)
            except Exception as e:
                result["sample_error"] = str(e)

        return compact_json(result)
    except Exception as e:
        return f"Error: {e}"


@mcp.tool(name="snowflake_get_table_stats", annotations={"title": "Get Table Stats", **_TOOL_ANNOTATIONS}, structured_output=False)
async def snowflake_get_table_stats(params: TableStatsInput) -> str:
    """Return row count, table size, and freshness metadata."""
    try:
        db = _get_db()
        safe_db = sanitize_identifier(params.database)
        safe_schema = sanitize_like_pattern(params.schema_name)
        safe_table = sanitize_like_pattern(params.table)

        query = f"""
            SELECT ROW_COUNT, BYTES, LAST_ALTERED, TABLE_TYPE, COMMENT
            FROM {safe_db}.INFORMATION_SCHEMA.TABLES
            WHERE TABLE_SCHEMA = '{safe_schema}'
              AND TABLE_NAME = '{safe_table}'
        """
        rows = _safe_execute(db, query)

        if not rows:
            return f"Table {params.database}.{params.schema_name}.{params.table} not found"

        row = rows[0]
        result = {
            "table": f"{params.database}.{params.schema_name}.{params.table}",
            "row_count": row.get("ROW_COUNT"),
            "size_bytes": row.get("BYTES"),
            "size_mb": round(row.get("BYTES", 0) / (1024 * 1024), 2) if row.get("BYTES") else None,
            "last_altered": row.get("LAST_ALTERED"),
            "table_type": row.get("TABLE_TYPE"),
            "comment": row.get("COMMENT"),
        }

        return compact_json(result)
    except Exception as e:
        return f"Error: {e}"


@mcp.tool(name="snowflake_search_columns", annotations={"title": "Search Columns", **_TOOL_ANNOTATIONS}, structured_output=False)
async def snowflake_search_columns(params: SearchColumnsInput) -> str:
    """Search columns by name pattern in one database."""
    try:
        db = _get_db()
        safe_db = sanitize_identifier(params.database)
        safe_pattern = sanitize_like_pattern(params.pattern)

        schema_clause = ""
        if params.schema_name:
            safe_schema = sanitize_like_pattern(params.schema_name)
            schema_clause = f"AND TABLE_SCHEMA = '{safe_schema}'"

        query = f"""
            SELECT TABLE_CATALOG, TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, DATA_TYPE
            FROM {safe_db}.INFORMATION_SCHEMA.COLUMNS
            WHERE COLUMN_NAME LIKE '{safe_pattern}'
            {schema_clause}
            ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION
            LIMIT 100
        """
        rows = _safe_execute(db, query)

        results = []
        for row in rows:
            results.append(
                {
                    "path": f"{row['TABLE_CATALOG']}.{row['TABLE_SCHEMA']}.{row['TABLE_NAME']}.{row['COLUMN_NAME']}",
                    "type": row.get("DATA_TYPE", ""),
                }
            )

        return compact_json({"count": len(results), "columns": results})
    except Exception as e:
        return f"Error: {e}"


@mcp.tool(name="snowflake_execute_query", annotations={"title": "Execute Read-Only SQL", **_TOOL_ANNOTATIONS}, structured_output=False)
async def snowflake_execute_query(params: ExecuteQueryInput) -> str:
    """Execute a read-only SQL query as a fallback when structured tools are insufficient."""
    try:
        db = _get_db()
        cleaned = validate_readonly_query(params.query)

        normalized = cleaned.strip().upper()
        if normalized.startswith(("SELECT", "WITH")):
            paginated = f"{cleaned}\nLIMIT {params.limit} OFFSET {params.offset}"
        else:
            paginated = cleaned

        start = time.time()
        rows = db.execute_query(paginated)
        elapsed = time.time() - start

        has_more = len(rows) == params.limit
        return format_results(rows, elapsed, offset=params.offset, has_more=has_more)
    except ValueError as e:
        return f"Query validation error: {e}"
    except Exception as e:
        return f"Error executing query: {e}"


@mcp.resource("snowflake://catalog")
async def get_catalog() -> str:
    """Return full semantic catalog text."""
    catalog = SemanticModel()
    return catalog.get_catalog_text()


@mcp.resource("snowflake://catalog/{database}")
async def get_database_catalog(database: str) -> str:
    """Return semantic metadata for a specific database."""
    info = SemanticModel().enrich_database(database)
    if info.get("theme"):
        return compact_json(info)
    return f"No catalog entry found for '{database}'."


@mcp.resource("snowflake://tools")
async def get_tool_guide() -> str:
    """Explain the minimal tool strategy."""
    return """
# Snowflake MCP Minimal Tool Guide

Use these tools in order:

1. snowflake_list_databases
2. snowflake_list_schemas
3. snowflake_list_tables
4. snowflake_describe_table
5. snowflake_get_table_stats
6. snowflake_search_columns
7. snowflake_execute_query (last resort)

Why only 7 tools?
- Better consistency in agent behavior across long sessions.
- Lower cognitive/tool-selection overhead.
- Easier maintenance and safer operational profile.
"""


@mcp.prompt("analyze_table")
async def analyze_table_prompt(database: str, schema_name: str, table: str) -> str:
    fqn = f"{database}.{schema_name}.{table}"
    return f"""Analyze table {fqn} using the minimal toolset:

1. Use `snowflake_describe_table` for schema understanding.
2. Use `snowflake_get_table_stats` for volume and freshness.
3. Use `snowflake_search_columns` if key fields are unclear.
4. Use `snowflake_execute_query` only for focused read-only analysis.
5. Provide a concise summary with data quality caveats.
"""


@mcp.prompt("answer_question")
async def answer_question_prompt(question: str) -> str:
    return f"""Question: {question}

Workflow:
1. Use `snowflake://catalog` for semantic context.
2. Discover candidate objects with list tools.
3. Inspect schema with `snowflake_describe_table`.
4. Run targeted read-only SQL only when needed.
5. Return a concise answer with evidence and assumptions.
"""


async def _run_stdio() -> None:
    """Run MCP stdio transport with Windows-safe line endings."""
    stdin_wrapper = anyio.wrap_file(
        TextIOWrapper(_original_stdin.buffer, encoding="utf-8", newline="\n")
    )
    stdout_wrapper = anyio.wrap_file(
        TextIOWrapper(_original_stdout.buffer, encoding="utf-8", newline="\n", write_through=True)
    )

    async with stdio_server(stdin=stdin_wrapper, stdout=stdout_wrapper) as (read_stream, write_stream):
        await mcp._mcp_server.run(
            read_stream,
            write_stream,
            mcp._mcp_server.create_initialization_options(),
        )


def main() -> None:
    """Console entry point."""
    parser = argparse.ArgumentParser(
        prog="snowflake-mcp",
        description="Run the Snowflake MCP server over stdio transport.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.parse_args()

    preload_catalog = _env_flag("SNOWFLAKE_PRELOAD_CATALOG", default=True)
    logger.info("Snowflake lazy connection enabled (connects on first tool call)")
    if preload_catalog:
        _get_catalog()

    try:
        anyio.run(_run_stdio)
    except KeyboardInterrupt:
        logger.info("Server stopped by user")


if __name__ == "__main__":
    main()
