# tokencut

[![CI](https://github.com/rfc1180/tokencut/actions/workflows/ci.yml/badge.svg)](https://github.com/rfc1180/tokencut/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Zero-dependency CLI to profile codebase token weight, LLM context budgets, and input costs.

Python 3.10+ standard library only — no `tiktoken`, no Rust toolchain, no network calls.

```text
$ tokencut . --budget 128k --suggest-ignore
tokencut  .
Summary: 94,210 tokens · 68 files · 11,420 lines · 382.4 KB
Budget:  PASS  94,210 / 128,000 (73.6%, 33,790 remaining)

Directories
  src/             ██████████░░░░░░      58,410   62.0%
    ├─ api/        █████░░░░░░░░░░░      28,120   29.8%
    └─ core/       ████░░░░░░░░░░░░      21,890   23.2%
  (root files)     ████░░░░░░░░░░░░      24,900   26.4%
  tests/           ██░░░░░░░░░░░░░░      10,900   11.6%

Top 5 files
  ███░░░░░░░░░      23,410   24.8%   3,840L  package-lock.json
  ██░░░░░░░░░░      11,240   11.9%   1,210L  src/api/schema.ts
  █░░░░░░░░░░░       6,830    7.2%     820L  src/core/engine.py
  █░░░░░░░░░░░       5,410    5.7%     640L  tests/fixtures/events.json
  █░░░░░░░░░░░       3,920    4.2%     490L  src/api/routes.ts

Estimated input cost (single pass)
  Model               Window     Fill  Est. Cost  Status
  GPT-5                 400K    23.6%     $0.118  fits
  Claude Sonnet 4       200K    47.1%     $0.283  fits
  Claude Opus 4         200K    47.1%     $1.413  fits
  Gemini 2.5 Pro          1M     9.4%     $0.118  fits
  Gemini 2.5 Flash        1M     9.4%     $0.014  fits
  Grok 3                131K    71.9%     $0.283  fits

Suggested .llmignore rules
  package-lock.json  # -23,410 tokens (24.8%, 1 file: lockfile)
  tests/fixtures/    # -5,410 tokens (5.7%, 1 file: fixtures directory)
  Potential savings: -28,820 tokens (30.6% of context)
```

## Install

```bash
# Try instantly without installing (requires uv)
uvx --from git+https://github.com/rfc1180/tokencut.git tokencut --help

# Or install permanently
pip install git+https://github.com/rfc1180/tokencut.git
```

Or run directly from a checkout without installing:

```bash
PYTHONPATH=src python3 -m tokencut .
```

## Usage

```bash
# Profile the current directory (respects .gitignore and skips binary files)
tokencut

# Enforce a context budget in CI (exits 1 if over 128,000 tokens)
tokencut . --budget 128k

# Profile only files added or modified in a branch / PR
tokencut --diff main --budget 50k

# Focus on specific languages and ignore generated/test files
tokencut src --ext .py,.ts --ignore "*.test.ts" --top 20

# Suggest .llmignore rules for lockfiles, minified bundles, and fixtures
tokencut . --suggest-ignore

# Pipe logs, diffs, or prompts via stdin
git diff main | tokencut -

# Emit machine-readable JSON
tokencut . --json --budget 200k
```

## Flags

| Flag | Description |
| --- | --- |
| `paths` | Directories or files to scan (default: `.`, or `-` for stdin) |
| `--diff REF` | Profile only files added or modified compared to git `REF` (e.g. `main`, `HEAD~1`) |
| `--budget N` | Fail with exit code `1` if total tokens exceed `N` (supports `k`/`m` suffixes like `128k`, `1m`) |
| `--top N` | Number of heaviest files to display (default: `15`) |
| `--ext EXT` | Filter by file extensions, comma-separated or repeatable (e.g. `--ext .py,.ts`) |
| `--ignore PATTERN` | Additional gitignore-style exclusion pattern (repeatable) |
| `--no-gitignore` | Ignore `.gitignore` files when walking directories |
| `--suggest-ignore` | Suggest `.llmignore` patterns for the heaviest non-code bloat |
| `--json` | Output structured JSON instead of a terminal report |
| `--no-color` | Disable ANSI colors (also honors `NO_COLOR`) |
| `--mcp` | Run as a zero-dependency MCP stdio server (`tokencut_scan`, `tokencut_text`) |
| `--version` | Show version and exit |

## Use as an MCP Server (Cursor / Claude / Codex)

`tokencut` ships with a built-in zero-dependency MCP stdio server so AI coding agents can profile codebase token budgets directly:

```json
{
  "mcpServers": {
    "tokencut": {
      "command": "tokencut",
      "args": ["--mcp"]
    }
  }
}
```

## CI Integration

See [examples/github-action.yml](examples/github-action.yml) for a ready-to-use GitHub Actions workflow that enforces token budgets on pull requests (`--diff origin/${{ github.base_ref }}`) and pushes to `main`.

## Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Scan completed (and within `--budget`, if specified) |
| `1` | Total tokens exceeded `--budget` |
| `2` | Invalid arguments or missing input path |

## How Token Estimation Works

`tokencut` uses a calibrated regex/subword estimator that mirrors BPE pre-tokenization (contractions, 1–3 digit chunks, camelCase/snake_case subword splits, merged code operators, indentation runs, and script-weighted CJK/Cyrillic/emoji counts) to stay close to `cl100k_base` / `o200k_base` with zero external dependencies.

## Related

- [mcplint](https://github.com/rfc1180/mcplint) — MCP config linter & tool token-budget auditor
- [promptbench](https://github.com/rfc1180/promptbench) — repeatable LLM prompt eval & latency benchmark runner

## License

MIT
