# deepseek-worker-mcp — Design Spec

**Date:** 2026-06-10
**Status:** Implemented (v0.3.0). This spec records the v1 (0.1.0) design and has been
refreshed to current; see [CHANGELOG.md](../../../CHANGELOG.md) for the version history —
notably the `deepseek_set_mode` runtime toggle added in 0.2.0 and the thinking-mode
toggle (on by default, `reasoning_effort="max"`) added in 0.3.0.
**Author:** Jim Zheng (with Claude)

## 1. Purpose

An MCP server that lets **Claude act as orchestrator** and **DeepSeek act as a file-editing worker**. Claude delegates bounded, mechanical, high-volume sub-tasks to DeepSeek through a single tool call; DeepSeek runs its own multi-turn agent loop over a restricted file-tool set and returns a structured, verifiable result. Goal: move bulk implementation token volume onto a cheaper model while Claude keeps planning + verification.

This is a clean implementation informed by an audit of `PsChina/deepseek-as-subagent` — **not** a fork.

## 2. Key decisions (locked)

1. **Worker is files-only.** Tools: Read, Write, Edit, Glob, Grep. **No Bash / no code execution.** This makes sandbox escape structurally impossible — there is no write-then-run vector, which was the entire escape surface in the audited project.
2. **Model:** default `deepseek-v4-pro`; per-call override to `deepseek-v4-flash` (or any id). Thinking mode is a per-request param (`extra_body={"thinking": {"type": "enabled"}}` + `reasoning_effort`), not a model property — on by default at `"max"`, toggleable in config or per call. When on, the loop must echo `reasoning_content` back each turn (it does, via full-message append).
3. **Workspace:** defaults to the server process cwd (Claude's launch dir). **No secret denylist by default** — accepted tradeoff that readable files are sent to DeepSeek's API. An empty-by-default, configurable `denylist` field is included so the lever exists without changing default behavior.
4. **Deliverable:** MCP server + a delegation skill (orchestrator brain) + a one-step install script. Windows-first (PowerShell), with a bash install for POSIX.

## 3. Non-goals (v1, YAGNI)

No Bash/exec, no container sandbox, no stateful multi-call worker sessions, no `/ds` slash command, no Dockerfile, no Codex adapter.

## 4. Orchestration shape

**One delegate call runs a full worker loop.** Claude calls `delegate_to_deepseek(task, …)` once; the server drives DeepSeek through as many internal tool-calling turns as needed, then returns one manifest. Claude spends ~one tool call + one result on a job of many worker turns — this is where the savings come from. (Rejected alternatives: thin per-tool proxy — Claude stays in the loop, no savings; stateful sessions — needless complexity for v1.)

## 5. Components

| File | Responsibility |
|---|---|
| `src/deepseek_worker_mcp/server.py` | FastMCP stdio server. Tools `ping()`, `delegate_to_deepseek(...)`, and `deepseek_set_mode(...)` (runtime on/off toggle). Windows `WindowsSelectorEventLoopPolicy`. Structured-result formatting. Usage logging. |
| `src/deepseek_worker_mcp/config.py` | Load `~/.deepseek-mcp/config.json` + env overrides. Dataclass `Config`. Validation with safe fallbacks. |
| `src/deepseek_worker_mcp/agent_loop.py` | OpenAI-compatible client → DeepSeek. Multi-turn tool loop. Thinking-mode (`reasoning_content`) passthrough. Transient-error retry. Returns final message + metrics + change manifest. |
| `src/deepseek_worker_mcp/tools.py` | Five file tools + OpenAI function schemas. Routes every path through `safety`. Tracks changed files. |
| `src/deepseek_worker_mcp/safety.py` | `resolve_safe_path` path jail + optional `denylist` matcher. |
| `src/deepseek_worker_mcp/__init__.py` | `__version__`. |
| `skills/delegate-to-deepseek/SKILL.md` | Orchestrator brain: when to delegate, how to spec a task, how to verify, when not to delegate. |
| `install.ps1`, `install.sh` | uv venv, editable install, `claude mcp add deepseek -s user`, deploy skill. |
| `pyproject.toml` | Package metadata, deps (`mcp`, `openai`), console script `deepseek-mcp`. |
| `tests/` | pytest suite (see §12). |

## 6. MCP tools exposed to Claude

### `ping() -> str`
Health check. Returns version, the **effective delegation mode** (see §6 `deepseek_set_mode`), and config status (workspace short path + default model + thinking status), or a `NOT_CONFIGURED` reason.

### `delegate_to_deepseek(task: str, context: str = "", model: str = "", workspace: str = "", thinking: str = "", reasoning_effort: str = "") -> str`
Runs a DeepSeek worker loop and returns a formatted structured result.

- `task` — what to accomplish, with success criteria and file paths.
- `context` — optional project conventions / output format / related files.
- `model` — optional per-call override (e.g. `deepseek-v4-flash`); empty = config default.
- `workspace` — optional per-call workspace override (must exist; else error). Empty = config default (cwd).
- `thinking` — optional `"on"`/`"off"` chain-of-thought override; empty = config default (on).
- `reasoning_effort` — optional `"low"`/`"medium"`/`"high"`/`"max"`; empty = config default (`max`). Ignored when thinking is off.

Short-circuits with a disabled message when the effective mode is `off`.

### `deepseek_set_mode(mode: str) -> str`
Turns delegation on/off for the rest of the session — **no restart**. `mode`:
- `"off"` — `delegate_to_deepseek` short-circuits with a disabled message.
- `"on"` — enables delegation.
- `"auto"` — clears the override, reverting to the `DEEPSEEK_MODE` launch default.

**Mode precedence:** runtime override (this tool) > `DEEPSEEK_MODE` env > `on`. The override is in-memory and **session-scoped** — it resets when the server restarts, so a stale "off" can't silently disable delegation in a later session. `ping` reports the effective mode.

## 7. Worker tool set (files-only)

All paths resolved through `resolve_safe_path` against the active workspace. Glob/Grep re-validate each returned path (symlink-out filter). Caps: tool output truncated at 50,000 chars; single Write ≤ 5,000,000 bytes. Tools return result strings (including `"ERROR: ..."`) and never raise into the loop.

| Tool | Args | Notes |
|---|---|---|
| `Read` | `path, offset?, limit?` | utf-8 with `errors="replace"`; binary sniff (null-byte) refuses binary; line slice when offset/limit given. |
| `Write` | `path, content` | Overwrite. Creates parent dirs. 5MB cap. Tracked as `written`. |
| `Edit` | `path, old_string, new_string, replace_all?` | Exact match. Refuse if `old_string` absent; refuse if multiple matches unless `replace_all`. Tracked as `edited`. |
| `Glob` | `pattern, path?` | `**` recursive. Returns workspace-relative paths, ≤500 shown. |
| `Grep` | `pattern, path?, glob?, max_matches?` | Python `re`. Skips binary. `max_matches` default 100, cap 1000. |

## 8. Security boundary

With no Bash/exec, `resolve_safe_path` is a **complete** filesystem boundary:
- Reject empty path and null byte.
- `expanduser`, make relative paths absolute under the workspace.
- `.resolve()` (follows symlinks) then require `relative_to(workspace.resolve())`; otherwise raise `SandboxViolation`.
- Glob/Grep re-check every match so a symlink pointing outside the workspace is filtered, not read.

No write-then-run vector exists because no tool executes code. Optional `denylist` (glob patterns; default `[]`) additionally refuses matching paths for all file ops when configured. **Accepted residual risk:** file contents the worker reads are transmitted to `api.deepseek.com` by design.

## 9. Result manifest (the value piece)

`delegate_to_deepseek` returns a human-readable string assembled from a structured result so Claude can verify cheaply (read only changed files / run tests) instead of re-reading everything:

```
<final_message>

--- files changed ---
- written  src/i18n/en.json        (412 lines)
- edited   src/components/App.tsx   (3 edit(s))

--- assumptions ---
- Treated keys with dots as nested paths.

--- could not do ---
- src/legacy.js: encoding errors, skipped.

--- metrics ---
model=deepseek-v4-pro  turns=12  tool_calls=34  tokens=18840 (prompt 15.2k / completion 3.6k)  duration=41.2s
```

Internally `run_agent` returns a dict: `final_message`, `files_changed: [{path, action, count}]` (`count` = line count for `written`, occurrences for `edited`), `assumptions: [str]`, `couldnt_do: [str]`, `status: "ok" | "max_turns"`, `metrics: {model, turns_used, tool_calls, tokens:{prompt,completion,total}, duration_seconds}`. `assumptions`/`couldnt_do` are parsed best-effort from the worker's final message via labeled sections in the system prompt; absence is fine.

## 10. Agent loop details

- OpenAI-compatible client: `base_url=https://api.deepseek.com`, `tool_choice="auto"`.
- System prompt states: workspace path, files-only tool list, "read before edit", "iterate file-by-file for batch work", "don't ask the parent questions — make and document assumptions", "on tool ERROR decide retry/skip/stop, don't loop". Asks the worker to end with optional `ASSUMPTIONS:` and `COULD NOT DO:` sections.
- **Thinking mode:** when enabled (default), each request adds `extra_body={"thinking": {"type": "enabled"}}` + `reasoning_effort`. Passthrough: append the full `response.model_dump(exclude_none=True)` assistant message (including `reasoning_content`) to `messages` each turn; required with tool calls or the API returns HTTP 400. `reasoning_content` is never included in the tool result returned to Claude.
- Loop until the assistant returns no `tool_calls` (done, `status="ok"`) or `max_turns` reached. On max_turns, return a result with `status="max_turns"` and the partial manifest (do not discard work). `AgentLoopError` is reserved for unrecoverable API errors and is caught by the server.
- **Retry:** connection error / rate limit / 5xx → retry with linear backoff (2 retries, 3 total attempts). 4xx → fail fast.
- Logs to `~/.deepseek-mcp/server.log` (600); `content`/`new_string` redacted. Usage line per delegation in `~/.deepseek-mcp/usage.log` (600), task truncated to 60 chars, context never logged.

## 11. Config

`~/.deepseek-mcp/config.json`, chmod 600 where supported:

```json
{
  "api_key": "sk-...",
  "model": "deepseek-v4-pro",
  "max_turns": 50,
  "workspace": "",
  "allowed_tools": ["Read", "Write", "Edit", "Glob", "Grep"],
  "denylist": [],
  "base_url": "https://api.deepseek.com",
  "thinking": true,
  "reasoning_effort": "max"
}
```

Precedence: env (`DEEPSEEK_API_KEY`, `DEEPSEEK_WORKSPACE`, `DEEPSEEK_MODE`) > config file > defaults. Empty/missing `workspace` → cwd. Invalid `max_turns`/`allowed_tools`/`reasoning_effort` → warn + default. `allowed_tools` is intersected with the implemented files-only set (Bash can never be enabled even if a user adds it).

## 12. Testing (TDD — tests first)

**Unit:**
- `resolve_safe_path`: rejects `../` escape, absolute-outside, null byte, empty; accepts in-workspace relative + absolute; symlink pointing outside is rejected.
- `denylist` matcher: matches configured globs, empty list = allow all.
- `Read`: happy path, not-found, binary refusal, offset/limit slice, truncation.
- `Write`: writes + creates parents, 5MB cap rejection, tracked in manifest.
- `Edit`: single replace, replace_all, not-found error, multi-match-without-replace_all error.
- `Glob`/`Grep`: matches, symlink-out filtered, max_matches cap, binary skipped.
- `Config.load`: env override, missing key error, bad JSON error, workspace fallback, allowed_tools sanitized to files-only.

**Server / mode** (`test_server.py`, `test_mode.py`):
- `_format_result` renders the manifest string (written/edited lines, assumptions, could-not-do, metrics).
- `deepseek_set_mode` + `_effective_mode`: precedence (runtime > env > on), on/off/auto, and `delegate_to_deepseek` short-circuits when off.

**Integration** (`test_agent_loop.py`):
- Mock the OpenAI client; feed a scripted tool-calling transcript (e.g. Read→Edit→final with `ASSUMPTIONS:`); assert the manifest captures files_changed, assumptions, metrics, and that the workspace was honored. No network in CI. Also covers max_turns → `status="max_turns"`.

**Live smoke (opt-in, `DEEPSEEK_LIVE=1` + key)** (`test_live_smoke.py`):
- Tiny task on `deepseek-v4-flash` against a temp workspace; assert a file gets written and a manifest returns.

## 13. Packaging & install

- Python ≥ 3.10. Deps: `mcp`, `openai`. Console script `deepseek-mcp` → `server:main`.
- `install.ps1` (primary, this is a Windows box): create venv via `uv`, `pip install -e .`, write config template (600) if absent and prompt for key (skippable), `claude mcp add deepseek -s user -- <cli>`, copy skill to `~/.claude/skills/delegate-to-deepseek`.
- `install.sh` mirrors it for macOS/Linux.
- No `curl | bash` remote installer — install from the local clone only.

## 14. Delegation skill (orchestrator brain)

`skills/delegate-to-deepseek/SKILL.md` teaches Claude:
- **Delegate when:** task is bounded, mechanical, high-volume, with clear success criteria and a cheap verification gate (tests exist, or output is sampleable). Examples: i18n extraction, bulk translation, pattern refactors across many files, codegen from a template, file-output ETL.
- **Don't delegate:** architectural/cross-file judgment, bug root-cause, anything needing project-specific idioms not expressible in the task+context.
- **How to spec:** give the worker explicit success criteria, file paths, and output format in `task`/`context`.
- **How to verify:** after delegation, read a sample of `files_changed` and/or run tests; never declare success on the worker's summary alone.
- **Cost note:** delegation only pays off when the verify gate is cheap. If Claude would have to re-read everything to trust the result, do it directly.

## 15. File layout

```
deepseek-worker-mcp/
  pyproject.toml
  README.md
  CHANGELOG.md
  install.ps1
  install.sh
  src/deepseek_worker_mcp/
    __init__.py
    server.py
    config.py
    agent_loop.py
    tools.py
    safety.py
  skills/delegate-to-deepseek/SKILL.md
  tests/
    test_safety.py
    test_tools.py
    test_config.py
    test_agent_loop.py
    test_server.py
    test_mode.py
    test_live_smoke.py
  docs/superpowers/specs/2026-06-10-deepseek-worker-mcp-design.md
  docs/superpowers/plans/2026-06-10-deepseek-worker-mcp.md
```
