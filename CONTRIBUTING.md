# Contributing

Thanks for your interest in contributing.

## Development Setup

```bash
uv sync --all-extras
```

## Local Checks

```bash
uv run python -m compileall -q src tests
uv run python -m unittest discover -s tests -p "test_*.py"
```

## Pull Requests
- Keep changes focused and documented.
- Add tests for behavior changes when possible.
- Never commit secrets or environment-specific credentials.
- Update docs when public behavior changes.
