import unittest

from snowflake_mcp.security import (
    sanitize_fqn,
    sanitize_identifier,
    sanitize_like_pattern,
    validate_readonly_query,
)


class SecurityTests(unittest.TestCase):
    def test_readonly_select_is_allowed(self):
        query = validate_readonly_query("SELECT 1")
        self.assertIn("SELECT", query.upper())

    def test_mutation_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_readonly_query("DROP TABLE t")

    def test_identifier_sanitization(self):
        self.assertEqual(sanitize_identifier("orders"), "orders")
        self.assertEqual(sanitize_identifier('a"b'), '"a""b"')

    def test_fqn_sanitization(self):
        self.assertEqual(sanitize_fqn("db", "schema", "table"), "db.schema.table")

    def test_like_pattern_sanitization(self):
        self.assertEqual(sanitize_like_pattern("ab'cd"), "ab''cd")


if __name__ == "__main__":
    unittest.main()
