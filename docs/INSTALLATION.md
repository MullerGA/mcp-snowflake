# Installation Guide (Template MCP)

This project is a generic Snowflake MCP template focused on:
- minimal toolset,
- token-efficient responses,
- safe read-only querying.

## Prerequisites
- Python 3.10+
- Snowflake account access
- MCP client (Claude Code, Cursor, VS Code MCP, etc.)

## Install

```bash
uv sync --all-extras
```

## Configure

```bash
cp .env.template .env
```

```env
SNOWFLAKE_ACCOUNT=<your_account>
SNOWFLAKE_USER=<your_email>
SNOWFLAKE_ROLE=ANALYST
AUTHENTICATOR=externalbrowser
```

Use least privilege roles.

## Run

```bash
uv run snowflake-mcp
```

Or check CLI:

```bash
uv run snowflake-mcp --help
uv run snowflake-mcp --version
```

## MCP client setup example

```json
{
  "mcpServers": {
    "snowflake": {
      "command": "snowflake-mcp",
      "env": {
        "SNOWFLAKE_ACCOUNT": "<your_account>",
        "SNOWFLAKE_USER": "<your_email>",
        "SNOWFLAKE_ROLE": "ANALYST",
        "AUTHENTICATOR": "externalbrowser"
      }
    }
  }
}
```

## What to customize first
1. `src/snowflake_mcp/semantic_model.yaml`
2. Tool descriptions and prompt wording in `src/snowflake_mcp/server.py`
3. Role and access model in your deployment environment

## French Note

Ce guide reste volontairement simple: installe, configure, lance.
Le but est de servir de base reutilisable pour construire ton propre MCP.
