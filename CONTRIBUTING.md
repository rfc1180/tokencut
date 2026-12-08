# Contributing to tokencut

Thank you for your interest in contributing to `tokencut`!

## Core Principles

- **Zero runtime dependencies**: `tokencut` uses only the Python 3.10+ standard library. Please do not add third-party runtime dependencies.
- **Fast and deterministic**: Keep scans, estimation, and CLI startup lightweight and offline-only (no network calls).
- **Clean, focused changes**: Keep pull requests scoped to a single feature, fix, or improvement with matching tests.

## Development Setup

```bash
git clone https://github.com/rfc1180/tokencut.git
cd tokencut
```

Run the CLI directly from a checkout without installing:

```bash
PYTHONPATH=src python3 -m tokencut .
```

## Running Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Please ensure all existing tests pass and add new unit/CLI tests covering your change.

## Pull Request Checklist

- [ ] No third-party runtime dependencies added.
- [ ] Works on Python 3.10+.
- [ ] Tests added or updated and passing (`unittest discover -s tests -v`).
- [ ] `README.md` / `CHANGELOG.md` updated if CLI flags or public behavior changed.
