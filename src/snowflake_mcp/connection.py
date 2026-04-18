"""Snowflake connection management with Azure AD SSO support."""

import contextlib
import json
import logging
import os
import sys
import time
from typing import Any, Optional

import snowflake.connector
from dotenv import load_dotenv

logger = logging.getLogger("snowflake_mcp")

load_dotenv()

# Capture the TRUE original stdout once at import time, before anything
# else can overwrite it. This is the handle the MCP stdio transport uses.
_true_stdout = sys.stdout


@contextlib.contextmanager
def _stdout_to_stderr():
    """Redirect sys.stdout to sys.stderr for the duration of the block.

    The Snowflake externalbrowser authenticator calls print() directly on stdout
    (upstream bug SNOW-1178890, open since Feb 2024). For MCP stdio transport,
    stdout is the JSON-RPC channel, so any stray text breaks protocol parsing.
    This context manager safely reroutes those prints to stderr (the log channel),
    then restores the TRUE original stdout (not whatever sys.stdout happens to
    be at call-time, which may already be stderr).
    """
    prev = sys.stdout
    try:
        sys.stdout = sys.stderr
        yield
    finally:
        sys.stdout = prev


class SnowflakeConnection:
    """Manages a persistent Snowflake connection with SSO authentication."""

    def __init__(
        self,
        account: Optional[str] = None,
        user: Optional[str] = None,
        authenticator: Optional[str] = None,
        role: Optional[str] = None,
        warehouse: Optional[str] = None,
        database: Optional[str] = None,
    ):
        self.config: dict[str, str] = {}

        # Explicit params take precedence over env vars
        pairs = {
            "account": account or os.getenv("SNOWFLAKE_ACCOUNT"),
            "user": user or os.getenv("SNOWFLAKE_USER"),
            "authenticator": authenticator or os.getenv("AUTHENTICATOR", "externalbrowser"),
            "role": role or os.getenv("SNOWFLAKE_ROLE"),
        }
        # Optional params only added if set
        wh = warehouse or os.getenv("SNOWFLAKE_WAREHOUSE")
        db = database or os.getenv("SNOWFLAKE_DATABASE")
        if wh:
            pairs["warehouse"] = wh
        if db:
            pairs["database"] = db

        for key, value in pairs.items():
            if value:
                self.config[key] = value

        if not self.config.get("account") or not self.config.get("user"):
            raise ValueError(
                "SNOWFLAKE_ACCOUNT and SNOWFLAKE_USER must be set "
                "(via env vars or parameters)"
            )

        logger.info("Snowflake config: %s", json.dumps({k: v for k, v in self.config.items() if k != "authenticator"}))
        self.conn: Optional[snowflake.connector.SnowflakeConnection] = None

    def ensure_connection(self) -> snowflake.connector.SnowflakeConnection:
        """Establish connection if not already connected. Opens browser for SSO.

        stdout is redirected to stderr during the connection handshake to prevent
        the Snowflake externalbrowser authenticator from polluting the MCP stdio
        transport with print() messages (known upstream bug SNOW-1178890).

        Also detects stale/closed connections and reconnects automatically.
        """
        if self.conn is not None:
            try:
                # Lightweight health check — detects expired sessions
                self.conn.cursor().execute("SELECT 1")
                return self.conn
            except Exception:
                logger.warning("Stale connection detected, reconnecting...")
                self.close()

        try:
            logger.info("Connecting via SSO (browser window will open)...")
            # Redirect stdout → stderr for the duration of connect() to prevent
            # the externalbrowser authenticator from writing human-readable text
            # onto stdout, which would corrupt the MCP JSON-RPC stream.
            with _stdout_to_stderr():
                self.conn = snowflake.connector.connect(**self.config)

            cursor = self.conn.cursor()
            cursor.execute("SELECT CURRENT_USER(), CURRENT_ROLE(), CURRENT_ACCOUNT()")
            sf_user, sf_role, sf_account = cursor.fetchone()
            logger.info("Connected as %s (role=%s, account=%s)", sf_user, sf_role, sf_account)

            cursor.execute("ALTER SESSION SET TIMEZONE = 'UTC'")
            return self.conn

        except snowflake.connector.errors.DatabaseError as e:
            logger.error("Snowflake connection error: %s", e)
            raise
        except Exception as e:
            logger.error("Unexpected connection error (%s): %s", type(e).__name__, e)
            raise

    def execute_query(self, query: str) -> list[dict[str, Any]]:
        """Execute a SQL query and return results as list of dicts."""
        start = time.time()
        logger.info("Executing: %s", query[:200])

        try:
            conn = self.ensure_connection()
            with conn.cursor() as cursor:
                cursor.execute(query)
                if cursor.description:
                    columns = [col[0] for col in cursor.description]
                    rows = cursor.fetchall()
                    results = [dict(zip(columns, row)) for row in rows]
                    logger.info("Returned %d rows in %.2fs", len(results), time.time() - start)
                    return results
                return []

        except snowflake.connector.errors.ProgrammingError as e:
            logger.error("SQL error (code=%s): %s", getattr(e, "errno", "?"), e)
            raise
        except Exception as e:
            logger.error("Query error (%s): %s", type(e).__name__, e)
            raise

    def close(self):
        """Close the connection gracefully."""
        if self.conn:
            try:
                self.conn.close()
                logger.info("Connection closed")
            except Exception as e:
                logger.error("Error closing connection: %s", e)
            finally:
                self.conn = None
