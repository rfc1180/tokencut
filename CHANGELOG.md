# Changelog

All notable changes to `tokencut` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - 2026-12-08

### Added
- `--diff <git-ref>` CLI flag and `scan_git_diff()` API to profile token weight of only files added or modified compared to a git reference (e.g. `main`, `origin/main`, `HEAD~1`), with full support for `--budget`, `--ext`, `--ignore`, `--json`, and `--suggest-ignore`.
- Example GitHub Actions context-budget workflow in `examples/github-action.yml`.
- `CHANGELOG.md`, `CONTRIBUTING.md`, and GitHub issue templates.

### Fixed
- Spec-compliant `NO_COLOR` handling: an empty `NO_COLOR=""` no longer disables ANSI color output (per [no-color.org](https://no-color.org/)).

## [0.2.0] - 2026-12-08

### Added
- Zero-dependency MCP stdio server mode (`tokencut --mcp`) exposing `tokencut_scan` and `tokencut_text`.
- Consolidated module structure (`core`, `report`, `mcp`, `cli`).

## [0.1.0] - 2026-12-08

### Added
- Initial release of `tokencut` with calibrated zero-dependency token estimation, `.gitignore` support, binary detection, LLM input cost estimates, `.llmignore` suggestions, `--budget` exit codes, stdin support, and `--json` output.

[0.3.0]: https://github.com/rfc1180/tokencut/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/rfc1180/tokencut/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/rfc1180/tokencut/releases/tag/v0.1.0
