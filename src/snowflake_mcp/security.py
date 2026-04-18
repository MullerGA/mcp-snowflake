"""SQL security: comment stripping and read-only query validation."""

ALLOWED_COMMANDS = ("SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN")

FORBIDDEN_KEYWORDS = (
    "INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "MERGE",
    "TRUNCATE", "GRANT", "REVOKE", "SET", "UNSET", "USE", "BEGIN",
    "COMMIT", "ROLLBACK",
)


def strip_sql_comments(sql: str) -> str:
    """Remove SQL comments (-- and /* */) without touching quoted strings."""
    result: list[str] = []
    i = 0
    n = len(sql)
    in_single = False
    in_double = False

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        # Track quote state
        if not in_double and ch == "'":
            in_single = not in_single
            result.append(ch)
            i += 1
            continue
        if not in_single and ch == '"':
            in_double = not in_double
            result.append(ch)
            i += 1
            continue

        # Strip comments outside quotes
        if not in_single and not in_double:
            if ch == "-" and nxt == "-":
                i += 2
                while i < n and sql[i] not in ("\n", "\r"):
                    i += 1
                continue
            if ch == "/" and nxt == "*":
                i += 2
                while i < n - 1 and not (sql[i] == "*" and sql[i + 1] == "/"):
                    i += 1
                i = i + 2 if i < n - 1 else n
                continue

        result.append(ch)
        i += 1

    return "".join(result)


def validate_readonly_query(sql: str) -> str:
    """Validate that a SQL query is read-only. Returns cleaned SQL or raises ValueError."""
    cleaned = strip_sql_comments(sql)
    normalized = cleaned.strip().upper()

    if not any(normalized.startswith(cmd) for cmd in ALLOWED_COMMANDS):
        raise ValueError(
            f"Only these commands are allowed: {', '.join(ALLOWED_COMMANDS)}"
        )

    if normalized.startswith("WITH") and " SELECT " not in normalized:
        raise ValueError("WITH queries must contain a SELECT")

    for keyword in FORBIDDEN_KEYWORDS:
        if f" {keyword} " in f" {normalized} ":
            raise ValueError(f"Forbidden keyword detected: {keyword}")

    return cleaned


# ---------------------------------------------------------------------------
# Identifier & LIKE pattern sanitisation
# ---------------------------------------------------------------------------
import re

_VALID_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def sanitize_identifier(name: str) -> str:
    """Quote a Snowflake identifier to prevent SQL injection.

    If the name is a simple alphanumeric identifier it is returned as-is
    (upper-cased). Otherwise it is double-quoted with internal quotes escaped.
    """
    name = name.strip()
    if not name:
        raise ValueError("Identifier cannot be empty")
    if _VALID_IDENTIFIER.match(name):
        return name
    # Double-quote: escape any embedded " as ""
    safe = name.replace('"', '""')
    return f'"{safe}"'


def sanitize_fqn(*parts: str) -> str:
    """Build a fully-qualified name from individual parts, each sanitized."""
    return ".".join(sanitize_identifier(p) for p in parts if p)


def sanitize_like_pattern(pattern: str) -> str:
    """Escape a LIKE pattern value to prevent SQL injection.

    Replaces single quotes so the value can safely be placed inside '...' .
    """
    return pattern.replace("'", "''")

