# Changelog

All notable changes to deepseek-worker-mcp. Semantic versioning; format loosely
follows Keep a Changelog.

## [0.3.0] — 2026-06-12

### Added
- DeepSeek v4 thinking mode support: `thinking` + `reasoning_effort` config keys and
  per-call overrides on `delegate_to_deepseek` (`thinking="on"/"off"`,
  `reasoning_effort="low"/"medium"/"high"/"max"`). Sent as
  `extra_body={"thinking": {"type": "enabled"}}` + `reasoning_effort`; chain-of-thought
  (`reasoning_content`) round-trips between turns but is not included in tool output.
- `ping` reports thinking status (`thinking=on(effort=max)` / `thinking=off`).

### Changed
- Thinking is ON by default at `reasoning_effort="max"`. Disable per call with
  `thinking="off"` for purely mechanical bulk work, or set `"thinking": false` in config.

## [0.2.0] — 2026-06-10

### Added
- `deepseek_set_mode(mode)` MCP tool — turn delegation on/off on the fly, no restart.
  Accepts `"on"` / `"off"` / `"auto"` (revert to launch default). **Session-scoped:**
  the override is in-memory and resets when the server restarts, so a stale "off"
  cannot silently disable delegation in a later session.
- `ping` now reports the effective mode.

### Changed
- Delegation enable/disable precedence is now **runtime override > `DEEPSEEK_MODE` env > on**.
  Previously only the `DEEPSEEK_MODE=off` launch env could disable delegation.

## [0.1.0] — 2026-06-10

### Added
- Initial release. MCP server with `ping` and `delegate_to_deepseek`.
- Files-only DeepSeek worker (Read/Write/Edit/Glob/Grep, no shell); the path jail is the
  complete filesystem boundary (no exec = no write-then-run escape).
- Structured result manifest: files changed, assumptions, could-not-do, metrics.
- `deepseek-v4-pro` default with per-call `deepseek-v4-flash` override; thinking-mode
  (`reasoning_content`) passthrough.
- Config loader (`~/.deepseek-mcp/config.json` + env overrides); optional, empty-by-default
  `denylist`.
- `delegate-to-deepseek` orchestrator skill; `install.ps1` / `install.sh`.
