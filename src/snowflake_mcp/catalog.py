"""Semantic model loader and catalog utilities."""

import logging
import os
import re
from pathlib import Path
from typing import Any, Optional

import yaml

logger = logging.getLogger("snowflake_mcp")

# Medallion layer detection from database name
LAYER_PATTERNS = {
    "bronze": re.compile(r"_BRONZE_", re.IGNORECASE),
    "silver": re.compile(r"_SILVER_", re.IGNORECASE),
    "platinum": re.compile(r"_PLATINUM_", re.IGNORECASE),
    "gold": re.compile(r"_GOLD_", re.IGNORECASE),
}

ENV_PATTERN = re.compile(r"^(DEV|PROD|LOCAL)_", re.IGNORECASE)


class SemanticModel:
    """Loads and serves the semantic model YAML catalog."""

    def __init__(self, yaml_path: Optional[str] = None):
        self.data: dict[str, Any] = {}
        self.databases: dict[str, dict[str, Any]] = {}
        self.layers: dict[str, str] = {}
        self.example_queries: list[dict[str, str]] = []

        path = yaml_path or os.getenv("SEMANTIC_MODEL_PATH")
        if path:
            self._load(path)
        else:
            # Try locations in order:
            # 1. Next to the package source (bundled in wheel)
            # 2. Project root (dev mode: src/snowflake_mcp/../../)
            candidates = [
                Path(__file__).parent / "semantic_model.yaml",
                Path(__file__).parent.parent.parent / "semantic_model.yaml",
            ]
            for candidate in candidates:
                if candidate.exists():
                    self._load(str(candidate))
                    return
            logger.info("No semantic model found - catalog enrichment disabled")

    def _load(self, path: str):
        """Load the YAML semantic model."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                self.data = yaml.safe_load(f) or {}
            self.databases = self.data.get("databases", {})
            self.layers = self.data.get("layers", {})
            self.example_queries = self.data.get("example_queries", [])
            logger.info("Loaded semantic model from %s (%d databases)", path, len(self.databases))
        except Exception as e:
            logger.warning("Failed to load semantic model from %s: %s", path, e)

    def get_database_theme(self, db_name: str) -> Optional[str]:
        """Get the theme/description for a database name.

        Strips environment prefix (DEV_/PROD_) and tries multiple matching strategies.
        """
        # Strip env prefix: DEV_BRONZE_CRM -> BRONZE_CRM
        canonical = ENV_PATTERN.sub("", db_name)

        # Try exact match first (for names already present in the catalog)
        if canonical in self.databases:
            return self.databases[canonical].get("theme")

        # Try stripping layer prefix: BRONZE_CRM -> CRM
        for layer in ("BRONZE_", "SILVER_", "GOLD_", "PLATINUM_"):
            if canonical.startswith(layer):
                source_name = canonical[len(layer):]
                # Direct source match (CRM, SALES, etc.)
                if source_name in self.databases:
                    return self.databases[source_name].get("theme")
                # Prefixed match (GOLD_REVENUE_MANAGEMENT)
                key = f"{layer.rstrip('_')}_{source_name}"
                if key in self.databases:
                    return self.databases[key].get("theme")

        return None

    def detect_layer(self, db_name: str) -> Optional[str]:
        """Detect the medallion layer from a database name."""
        for layer, pattern in LAYER_PATTERNS.items():
            if pattern.search(db_name):
                return layer
        return None

    def detect_environment(self, db_name: str) -> Optional[str]:
        """Detect the environment (DEV/PROD) from a database name."""
        m = ENV_PATTERN.match(db_name)
        return m.group(1).upper() if m else None

    def enrich_database(self, db_name: str) -> dict[str, Any]:
        """Return enriched info for a database: layer, env, theme."""
        info: dict[str, Any] = {"name": db_name}
        layer = self.detect_layer(db_name)
        if layer:
            info["layer"] = layer
        env = self.detect_environment(db_name)
        if env:
            info["environment"] = env
        theme = self.get_database_theme(db_name)
        if theme:
            info["theme"] = theme
        return info

    def get_catalog_text(self) -> str:
        """Return the full catalog as readable text."""
        if not self.data:
            return "No semantic model loaded."

        lines = []
        desc = self.data.get("description", "")
        if desc:
            lines.append(f"# {desc}")
            lines.append("")

        if self.layers:
            lines.append("## Layers")
            for name, description in self.layers.items():
                lines.append(f"- **{name}**: {description}")
            lines.append("")

        if self.databases:
            lines.append("## Databases")
            for name, info in sorted(self.databases.items()):
                theme = info.get("theme", "")
                layers = info.get("layer", [])
                layer_str = ", ".join(layers) if isinstance(layers, list) else str(layers)
                lines.append(f"- **{name}** [{layer_str}]: {theme}")
            lines.append("")

        if self.example_queries:
            lines.append("## Example Queries")
            for ex in self.example_queries:
                lines.append(f"### {ex.get('name', 'Query')}")
                lines.append(ex.get("description", ""))
                lines.append(f"```sql\n{ex.get('query', '')}\n```")
                lines.append("")

        return "\n".join(lines)

    def get_examples_text(self) -> str:
        """Return just the example queries as text."""
        if not self.example_queries:
            return "No example queries in catalog."
        lines = []
        for ex in self.example_queries:
            lines.append(f"## {ex.get('name', 'Query')}")
            lines.append(ex.get("description", ""))
            lines.append(f"```sql\n{ex.get('query', '')}\n```")
            lines.append("")
        return "\n".join(lines)
