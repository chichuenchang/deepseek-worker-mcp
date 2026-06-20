# deepseek-worker-mcp Implementation Plan

> **Status (historical):** This plan delivered v0.1.0 (Tasks 0–12). Work added since — the `deepseek_set_mode` toggle (v0.2.0) and DeepSeek v4 thinking mode (v0.3.0) — is not covered here; see [CHANGELOG.md](../../../CHANGELOG.md) and the design spec. Kept as the v1 implementation record.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An MCP server where Claude delegates bounded file-editing tasks to a DeepSeek worker that runs a files-only agent loop and returns a structured, verifiable manifest.

**Architecture:** FastMCP stdio server exposes `delegate_to_deepseek`. One call runs DeepSeek through an internal multi-turn tool loop (Read/Write/Edit/Glob/Grep only — no shell). A path jail (`resolve()` + `relative_to(workspace)`) is the complete filesystem boundary because no tool executes code. Result is a structured manifest of files changed + assumptions + metrics.

**Tech Stack:** Python ≥3.10, `mcp` (FastMCP), `openai` (DeepSeek is OpenAI-compatible), pytest.

---

## File Structure

```
deepseek-worker-mcp/
  pyproject.toml
  README.md
  install.ps1 / install.sh
  src/deepseek_worker_mcp/{__init__,safety,config,tools,agent_loop,server}.py
  skills/delegate-to-deepseek/SKILL.md
  tests/{test_safety,test_tools,test_config,test_agent_loop}.py
```

Module responsibilities: `safety` = path jail + denylist; `tools` = 5 file tools + schemas + change tracker; `config` = load/validate config; `agent_loop` = DeepSeek tool-calling loop + manifest; `server` = MCP tools + result formatting.

---

## Task 0: Scaffold

**Files:** Create `pyproject.toml`, `src/deepseek_worker_mcp/__init__.py`, `tests/__init__.py`, `tests/conftest.py`.

- [ ] **Step 1: pyproject.toml**

```toml
[project]
name = "deepseek-worker-mcp"
version = "0.1.0"
description = "Claude-orchestrator / DeepSeek-worker MCP (files-only)"
requires-python = ">=3.10"
dependencies = ["mcp>=1.0.0", "openai>=1.0.0"]

[project.optional-dependencies]
dev = ["pytest>=8.0.0"]

[project.scripts]
deepseek-mcp = "deepseek_worker_mcp.server:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/deepseek_worker_mcp"]

[tool.pytest.ini_options]
testpaths = ["tests"]
```

- [ ] **Step 2: `src/deepseek_worker_mcp/__init__.py`**

```python
__version__ = "0.1.0"
```

- [ ] **Step 3: `tests/__init__.py`** (empty) and **`tests/conftest.py`**

```python
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def make_symlink(link: Path, target: Path) -> bool:
    """Create a symlink; return False if the OS/privileges disallow it."""
    try:
        link.symlink_to(target)
        return True
    except (OSError, NotImplementedError):
        return False
```

- [ ] **Step 4: Create venv + install** (uv present on this box)

Run:
```
uv venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```
Expected: installs `mcp`, `openai`, `pytest`.

- [ ] **Step 5: Commit**

```
git add -A
git commit -m "chore: scaffold deepseek-worker-mcp package"
```

---

## Task 1: safety.py — path jail + denylist

**Files:** Create `src/deepseek_worker_mcp/safety.py`, `tests/test_safety.py`.

- [ ] **Step 1: Write failing tests** — `tests/test_safety.py`

```python
import pytest
from pathlib import Path

from deepseek_worker_mcp.safety import resolve_safe_path, SandboxViolation
from tests.conftest import make_symlink


def test_relative_path_resolves_inside(tmp_path):
    p = resolve_safe_path("a/b.txt", tmp_path)
    assert p == (tmp_path / "a" / "b.txt").resolve()


def test_absolute_inside_ok(tmp_path):
    target = tmp_path / "x.txt"
    assert resolve_safe_path(str(target), tmp_path) == target.resolve()


def test_dotdot_escape_rejected(tmp_path):
    with pytest.raises(SandboxViolation):
        resolve_safe_path("../outside.txt", tmp_path)


def test_absolute_outside_rejected(tmp_path):
    with pytest.raises(SandboxViolation):
        resolve_safe_path(str(tmp_path.parent / "evil.txt"), tmp_path)


def test_empty_rejected(tmp_path):
    with pytest.raises(SandboxViolation):
        resolve_safe_path("", tmp_path)


def test_null_byte_rejected(tmp_path):
    with pytest.raises(SandboxViolation):
        resolve_safe_path("a\x00b", tmp_path)


def test_symlink_out_rejected(tmp_path):
    outside = tmp_path.parent / "secret.txt"
    outside.write_text("s")
    link = tmp_path / "link.txt"
    if not make_symlink(link, outside):
        pytest.skip("symlinks not permitted on this host")
    with pytest.raises(SandboxViolation):
        resolve_safe_path("link.txt", tmp_path)


def test_denylist_blocks_matching(tmp_path):
    with pytest.raises(SandboxViolation):
        resolve_safe_path(".env", tmp_path, denylist=[".env*"])


def test_denylist_blocks_segment(tmp_path):
    with pytest.raises(SandboxViolation):
        resolve_safe_path(".git/config", tmp_path, denylist=[".git"])


def test_denylist_empty_allows(tmp_path):
    assert resolve_safe_path(".env", tmp_path, denylist=[]) == (tmp_path / ".env").resolve()
```

- [ ] **Step 2: Run, expect fail**

Run: `.venv\Scripts\python -m pytest tests/test_safety.py -q`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement `src/deepseek_worker_mcp/safety.py`**

```python
from __future__ import annotations

import fnmatch
from pathlib import Path


class SandboxViolation(Exception):
    """A tool call violated the workspace sandbox."""


def _denied(rel_posix: str, denylist: list[str]) -> str | None:
    parts = rel_posix.split("/")
    for raw in denylist:
        pattern = raw.rstrip("/")
        if not pattern:
            continue
        if fnmatch.fnmatch(rel_posix, pattern):
            return raw
        if any(fnmatch.fnmatch(part, pattern) for part in parts):
            return raw
    return None


def resolve_safe_path(
    rel_or_abs: str, workspace: Path, denylist: list[str] | None = None
) -> Path:
    """Resolve a worker-supplied path and confine it to the workspace.

    Returns the resolved absolute path. Raises SandboxViolation if the path
    escapes the workspace or matches a denylist pattern.
    """
    if not rel_or_abs:
        raise SandboxViolation("empty path is not allowed")
    if "\x00" in rel_or_abs:
        raise SandboxViolation("null byte in path is not allowed")

    p = Path(rel_or_abs).expanduser()
    if not p.is_absolute():
        p = workspace / p
    abs_path = p.resolve()
    ws_resolved = workspace.resolve()

    try:
        rel = abs_path.relative_to(ws_resolved)
    except ValueError as e:
        raise SandboxViolation(
            f"Path {abs_path} is outside workspace {ws_resolved}."
        ) from e

    if denylist:
        hit = _denied(rel.as_posix(), denylist)
        if hit is not None:
            raise SandboxViolation(
                f"Path {rel.as_posix()} matches denylist pattern '{hit}'."
            )

    return abs_path
```

- [ ] **Step 4: Run, expect pass**

Run: `.venv\Scripts\python -m pytest tests/test_safety.py -q`
Expected: PASS (symlink test may skip on Windows without privilege).

- [ ] **Step 5: Commit**

```
git add -A && git commit -m "feat(safety): path jail + denylist"
```

---

## Task 2: tools.py — ChangeTracker + Read + Write

**Files:** Create `src/deepseek_worker_mcp/tools.py`, `tests/test_tools.py`.

- [ ] **Step 1: Write failing tests** — `tests/test_tools.py`

```python
import pytest
from pathlib import Path

from deepseek_worker_mcp.tools import ChangeTracker, execute_tool


def run(name, args, ws, denylist=None):
    tracker = ChangeTracker()
    out = execute_tool(name, args, ws, denylist or [], tracker)
    return out, tracker


def test_write_creates_and_tracks(tmp_path):
    out, tracker = run("Write", {"path": "a/b.txt", "content": "x\ny\n"}, tmp_path)
    assert out.startswith("OK")
    assert (tmp_path / "a" / "b.txt").read_text() == "x\ny\n"
    assert tracker.manifest() == [{"path": "a/b.txt", "action": "written", "count": 2}]


def test_write_too_big_rejected(tmp_path):
    out, _ = run("Write", {"path": "big.txt", "content": "a" * 5_000_001}, tmp_path)
    assert "exceeds" in out


def test_read_happy(tmp_path):
    (tmp_path / "f.txt").write_text("hello", encoding="utf-8")
    out, _ = run("Read", {"path": "f.txt"}, tmp_path)
    assert out == "hello"


def test_read_missing(tmp_path):
    out, _ = run("Read", {"path": "nope.txt"}, tmp_path)
    assert "file not found" in out


def test_read_binary_refused(tmp_path):
    (tmp_path / "b.bin").write_bytes(b"\x00\x01\x02")
    out, _ = run("Read", {"path": "b.bin"}, tmp_path)
    assert "binary" in out


def test_read_offset_limit(tmp_path):
    (tmp_path / "f.txt").write_text("l0\nl1\nl2\nl3", encoding="utf-8")
    out, _ = run("Read", {"path": "f.txt", "offset": 1, "limit": 2}, tmp_path)
    assert out == "l1\nl2"


def test_read_outside_blocked(tmp_path):
    out, _ = run("Read", {"path": "../x"}, tmp_path)
    assert out.startswith("ERROR")
```

- [ ] **Step 2: Run, expect fail**

Run: `.venv\Scripts\python -m pytest tests/test_tools.py -q`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement `tools.py` (part 1 — tracker, helpers, Read, Write, registry stub)**

```python
from __future__ import annotations

import glob as _glob
import re
from dataclasses import dataclass, field
from pathlib import Path

from .safety import SandboxViolation, resolve_safe_path

MAX_TOOL_OUTPUT = 50_000
MAX_WRITE_BYTES = 5_000_000


@dataclass
class ChangeTracker:
    changes: dict = field(default_factory=dict)  # path -> {"action", "count"}

    def record(self, path: str, action: str, count: int) -> None:
        existing = self.changes.get(path)
        if existing and existing["action"] == "written":
            existing["count"] = count
        else:
            self.changes[path] = {"action": action, "count": count}

    def manifest(self) -> list[dict]:
        return [{"path": p, **v} for p, v in self.changes.items()]


def _truncate(text: str) -> str:
    if len(text) > MAX_TOOL_OUTPUT:
        return text[:MAX_TOOL_OUTPUT] + (
            f"\n... [truncated, total {len(text)} chars, showing first {MAX_TOOL_OUTPUT}]"
        )
    return text


def _is_binary(path: Path, sniff: int = 8192) -> bool:
    try:
        with path.open("rb") as f:
            return b"\x00" in f.read(sniff)
    except Exception:
        return False


def _line_count(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def _safe_match(path_str: str, ws_resolved: Path) -> Path | None:
    try:
        p = Path(path_str).resolve()
        p.relative_to(ws_resolved)
        return p
    except (ValueError, OSError):
        return None


def _execute_read(args, workspace, denylist, tracker):
    path = args.get("path", "")
    if not path:
        return "ERROR: missing required 'path' argument"
    try:
        abs_path = resolve_safe_path(path, workspace, denylist)
    except SandboxViolation as e:
        return f"ERROR: {e}"
    if not abs_path.exists():
        return f"ERROR: file not found: {path}"
    if not abs_path.is_file():
        return f"ERROR: not a file: {path}"
    if _is_binary(abs_path):
        return f"ERROR: {path} appears to be binary; refusing to read as text."
    try:
        text = abs_path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"ERROR: failed to read {path}: {e}"
    offset = int(args.get("offset", 0) or 0)
    limit = args.get("limit")
    if offset or limit:
        lines = text.splitlines()
        end = offset + int(limit) if limit else len(lines)
        text = "\n".join(lines[offset:end])
    return _truncate(text)


def _execute_write(args, workspace, denylist, tracker):
    path = args.get("path", "")
    content = args.get("content", "")
    if not path:
        return "ERROR: missing required 'path' argument"
    if not isinstance(content, str):
        return "ERROR: 'content' must be a string"
    if len(content.encode("utf-8", errors="replace")) > MAX_WRITE_BYTES:
        return f"ERROR: content exceeds {MAX_WRITE_BYTES} bytes; split into smaller writes."
    try:
        abs_path = resolve_safe_path(path, workspace, denylist)
    except SandboxViolation as e:
        return f"ERROR: {e}"
    try:
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        abs_path.write_text(content, encoding="utf-8")
    except Exception as e:
        return f"ERROR: failed to write {path}: {e}"
    tracker.record(path, "written", _line_count(content))
    return f"OK: wrote {len(content)} chars to {path}"


TOOL_REGISTRY = {
    "Read": _execute_read,
    "Write": _execute_write,
}


def execute_tool(name, args, workspace, denylist, tracker):
    fn = TOOL_REGISTRY.get(name)
    if fn is None:
        return f"ERROR: unknown tool '{name}'. Available: {list(TOOL_REGISTRY)}"
    return fn(args, workspace, denylist, tracker)
```

- [ ] **Step 4: Run, expect pass**

Run: `.venv\Scripts\python -m pytest tests/test_tools.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```
git add -A && git commit -m "feat(tools): ChangeTracker + Read + Write"
```

---

## Task 3: tools.py — Edit

**Files:** Modify `src/deepseek_worker_mcp/tools.py`, `tests/test_tools.py`.

- [ ] **Step 1: Append failing tests** to `tests/test_tools.py`

```python
def test_edit_single(tmp_path):
    (tmp_path / "f.txt").write_text("foo bar", encoding="utf-8")
    out, tracker = run("Edit", {"path": "f.txt", "old_string": "foo", "new_string": "baz"}, tmp_path)
    assert out.startswith("OK")
    assert (tmp_path / "f.txt").read_text() == "baz bar"
    assert tracker.manifest()[0]["action"] == "edited"


def test_edit_not_found(tmp_path):
    (tmp_path / "f.txt").write_text("foo", encoding="utf-8")
    out, _ = run("Edit", {"path": "f.txt", "old_string": "zzz", "new_string": "x"}, tmp_path)
    assert "not found" in out


def test_edit_multi_without_replace_all(tmp_path):
    (tmp_path / "f.txt").write_text("a a a", encoding="utf-8")
    out, _ = run("Edit", {"path": "f.txt", "old_string": "a", "new_string": "b"}, tmp_path)
    assert "appears 3 times" in out


def test_edit_replace_all(tmp_path):
    (tmp_path / "f.txt").write_text("a a a", encoding="utf-8")
    out, _ = run("Edit", {"path": "f.txt", "old_string": "a", "new_string": "b", "replace_all": True}, tmp_path)
    assert (tmp_path / "f.txt").read_text() == "b b b"
```

- [ ] **Step 2: Run, expect fail** — `.venv\Scripts\python -m pytest tests/test_tools.py -q` → FAIL (unknown tool 'Edit').

- [ ] **Step 3: Add `_execute_edit` and register it** in `tools.py`

```python
def _execute_edit(args, workspace, denylist, tracker):
    path = args.get("path", "")
    old = args.get("old_string", "")
    new = args.get("new_string", "")
    replace_all = bool(args.get("replace_all", False))
    if not path or old == "":
        return "ERROR: missing required 'path' or 'old_string'"
    try:
        abs_path = resolve_safe_path(path, workspace, denylist)
    except SandboxViolation as e:
        return f"ERROR: {e}"
    if not abs_path.exists():
        return f"ERROR: file not found: {path}"
    if _is_binary(abs_path):
        return f"ERROR: {path} appears to be binary; refusing to edit as text."
    try:
        text = abs_path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"ERROR: failed to read {path}: {e}"
    count = text.count(old)
    if count == 0:
        return f"ERROR: old_string not found in {path}"
    if count > 1 and not replace_all:
        return (
            f"ERROR: old_string appears {count} times in {path}. "
            f"Use replace_all=true or add surrounding context to make it unique."
        )
    new_text = text.replace(old, new) if replace_all else text.replace(old, new, 1)
    try:
        abs_path.write_text(new_text, encoding="utf-8")
    except Exception as e:
        return f"ERROR: failed to write {path}: {e}"
    n = count if replace_all else 1
    tracker.record(path, "edited", n)
    return f"OK: replaced {n} occurrence(s) in {path}"
```

Add to `TOOL_REGISTRY`: `"Edit": _execute_edit,`.

- [ ] **Step 4: Run, expect pass** — `.venv\Scripts\python -m pytest tests/test_tools.py -q` → PASS.

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat(tools): Edit"`

---

## Task 4: tools.py — Glob + Grep

**Files:** Modify `src/deepseek_worker_mcp/tools.py`, `tests/test_tools.py`.

- [ ] **Step 1: Append failing tests**

```python
def test_glob_matches(tmp_path):
    (tmp_path / "a.py").write_text("x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("y")
    out, _ = run("Glob", {"pattern": "**/*.py"}, tmp_path)
    assert "a.py" in out and "b.py" in out.replace("\\", "/")


def test_grep_matches(tmp_path):
    (tmp_path / "f.txt").write_text("alpha\nbeta\nalgae", encoding="utf-8")
    out, _ = run("Grep", {"pattern": "^al"}, tmp_path)
    assert "alpha" in out and "algae" in out and "beta" not in out


def test_grep_no_match(tmp_path):
    (tmp_path / "f.txt").write_text("xyz", encoding="utf-8")
    out, _ = run("Grep", {"pattern": "qqq"}, tmp_path)
    assert "No matches" in out


def test_grep_bad_regex(tmp_path):
    out, _ = run("Grep", {"pattern": "([", }, tmp_path)
    assert "invalid regex" in out
```

- [ ] **Step 2: Run, expect fail** → FAIL (unknown tool 'Glob').

- [ ] **Step 3: Add `_execute_glob`, `_execute_grep`, register them**

```python
def _execute_glob(args, workspace, denylist, tracker):
    pattern = args.get("pattern", "")
    if not pattern:
        return "ERROR: missing required 'pattern' argument"
    base = args.get("path", "")
    try:
        base_path = resolve_safe_path(base, workspace, denylist) if base else workspace.resolve()
    except SandboxViolation as e:
        return f"ERROR: {e}"
    ws_resolved = workspace.resolve()
    raw = sorted(_glob.glob(str(base_path / pattern), recursive=True))
    safe, rejected = [], 0
    for m in raw:
        p = _safe_match(m, ws_resolved)
        if p is None:
            rejected += 1
            continue
        safe.append(p)
    rel = []
    for p in safe[:500]:
        try:
            rel.append(str(p.relative_to(ws_resolved)))
        except ValueError:
            rel.append(str(p))
    summary = f"Found {len(safe)} match(es)"
    if len(safe) > 500:
        summary += " (showing first 500)"
    if rejected:
        summary += f" [{rejected} hidden: outside workspace]"
    return summary + ":\n" + "\n".join(rel)


def _execute_grep(args, workspace, denylist, tracker):
    pattern = args.get("pattern", "")
    if not pattern:
        return "ERROR: missing required 'pattern' argument"
    base = args.get("path", "")
    file_glob = args.get("glob", "**/*")
    try:
        max_matches = max(1, min(int(args.get("max_matches", 100)), 1000))
    except (TypeError, ValueError):
        max_matches = 100
    try:
        base_path = resolve_safe_path(base, workspace, denylist) if base else workspace.resolve()
    except SandboxViolation as e:
        return f"ERROR: {e}"
    try:
        regex = re.compile(pattern)
    except re.error as e:
        return f"ERROR: invalid regex: {e}"
    ws_resolved = workspace.resolve()
    results = []
    for fp in _glob.iglob(str(base_path / file_glob), recursive=True):
        p = _safe_match(fp, ws_resolved)
        if p is None or not p.is_file() or _is_binary(p):
            continue
        try:
            for lineno, line in enumerate(
                p.read_text(encoding="utf-8", errors="replace").splitlines(), 1
            ):
                if regex.search(line):
                    try:
                        rel = p.relative_to(ws_resolved)
                    except ValueError:
                        rel = p
                    results.append(f"{rel}:{lineno}: {line}")
                    if len(results) >= max_matches:
                        break
        except Exception:
            continue
        if len(results) >= max_matches:
            break
    if not results:
        return f"No matches found for pattern: {pattern}"
    header = f"Found {len(results)} match(es)"
    if len(results) >= max_matches:
        header += f" (limit {max_matches} reached)"
    return header + ":\n" + "\n".join(results)
```

Add to `TOOL_REGISTRY`: `"Glob": _execute_glob, "Grep": _execute_grep,`.

- [ ] **Step 4: Run, expect pass** → PASS.

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat(tools): Glob + Grep"`

---

## Task 5: tools.py — build_tool_schemas

**Files:** Modify `src/deepseek_worker_mcp/tools.py`, `tests/test_tools.py`.

- [ ] **Step 1: Append failing test**

```python
from deepseek_worker_mcp.tools import build_tool_schemas


def test_schemas_only_allowed_and_no_bash():
    schemas = build_tool_schemas(["Read", "Write", "Edit", "Glob", "Grep", "Bash"])
    names = {s["function"]["name"] for s in schemas}
    assert names == {"Read", "Write", "Edit", "Glob", "Grep"}  # Bash never present
    for s in schemas:
        assert s["type"] == "function"
        assert "parameters" in s["function"]
```

- [ ] **Step 2: Run, expect fail** → FAIL (ImportError).

- [ ] **Step 3: Add `build_tool_schemas`** at end of `tools.py`

```python
_SCHEMAS = {
    "Read": {
        "name": "Read",
        "description": "Read a UTF-8 text file. Use before editing.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path relative to the workspace."},
                "offset": {"type": "integer", "description": "Start line (0-indexed). Optional."},
                "limit": {"type": "integer", "description": "Number of lines. Optional."},
            },
            "required": ["path"],
        },
    },
    "Write": {
        "name": "Write",
        "description": "Write/overwrite a file (UTF-8). Creates parent dirs. Max 5MB.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
        },
    },
    "Edit": {
        "name": "Edit",
        "description": "Exact string replace. Fails on multiple matches unless replace_all=true.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_string": {"type": "string"},
                "new_string": {"type": "string"},
                "replace_all": {"type": "boolean"},
            },
            "required": ["path", "old_string", "new_string"],
        },
    },
    "Glob": {
        "name": "Glob",
        "description": "Find files by glob pattern (e.g. **/*.py). Paths outside the workspace are filtered.",
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "path": {"type": "string", "description": "Base dir, relative. Optional."},
            },
            "required": ["pattern"],
        },
    },
    "Grep": {
        "name": "Grep",
        "description": "Regex search file contents. Binary files skipped.",
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "path": {"type": "string"},
                "glob": {"type": "string", "description": "File glob filter (default **/*)."},
                "max_matches": {"type": "integer", "description": "Default 100, cap 1000."},
            },
            "required": ["pattern"],
        },
    },
}


def build_tool_schemas(allowed):
    return [
        {"type": "function", "function": _SCHEMAS[name]}
        for name in allowed
        if name in _SCHEMAS
    ]
```

- [ ] **Step 4: Run, expect pass** → PASS.

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat(tools): OpenAI function schemas"`

---

## Task 6: config.py

**Files:** Create `src/deepseek_worker_mcp/config.py`, `tests/test_config.py`.

- [ ] **Step 1: Write failing tests** — `tests/test_config.py`

```python
import json
import pytest
from pathlib import Path

from deepseek_worker_mcp.config import Config, FILES_ONLY_TOOLS


def write_cfg(tmp_path, data):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_load_basic(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_WORKSPACE", raising=False)
    monkeypatch.chdir(tmp_path)
    p = write_cfg(tmp_path, {"api_key": "sk-abc"})
    cfg = Config.load(config_path=p)
    assert cfg.api_key == "sk-abc"
    assert cfg.model == "deepseek-v4-pro"
    assert cfg.allowed_tools == FILES_ONLY_TOOLS
    assert cfg.workspace == Path.cwd()


def test_env_key_override(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env")
    p = write_cfg(tmp_path, {"api_key": "sk-file"})
    assert Config.load(config_path=p).api_key == "sk-env"


def test_missing_key_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    p = write_cfg(tmp_path, {"model": "x"})
    with pytest.raises(RuntimeError):
        Config.load(config_path=p)


def test_bad_json_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    p = tmp_path / "config.json"
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(RuntimeError):
        Config.load(config_path=p)


def test_allowed_tools_sanitized(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    p = write_cfg(tmp_path, {"api_key": "sk-x", "allowed_tools": ["Read", "Bash", "Write"]})
    cfg = Config.load(config_path=p)
    assert "Bash" not in cfg.allowed_tools
    assert cfg.allowed_tools == ["Read", "Write"]


def test_workspace_missing_falls_back_to_cwd(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_WORKSPACE", raising=False)
    monkeypatch.chdir(tmp_path)
    p = write_cfg(tmp_path, {"api_key": "sk-x", "workspace": str(tmp_path / "nope")})
    assert Config.load(config_path=p).workspace == Path.cwd()
```

- [ ] **Step 2: Run, expect fail** → FAIL.

- [ ] **Step 3: Implement `config.py`**

```python
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_PATH = Path.home() / ".deepseek-mcp" / "config.json"
DEFAULT_MODEL = "deepseek-v4-pro"
DEFAULT_MAX_TURNS = 50
FILES_ONLY_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep"]
DEFAULT_BASE_URL = "https://api.deepseek.com"

logger = logging.getLogger(__name__)


@dataclass
class Config:
    api_key: str
    workspace: Path
    model: str = DEFAULT_MODEL
    max_turns: int = DEFAULT_MAX_TURNS
    allowed_tools: list = field(default_factory=lambda: list(FILES_ONLY_TOOLS))
    denylist: list = field(default_factory=list)
    base_url: str = DEFAULT_BASE_URL

    @classmethod
    def load(cls, config_path: Path | None = None) -> "Config":
        path = config_path or CONFIG_PATH
        data: dict = {}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                raise RuntimeError(f"Invalid JSON in {path}: {e}") from e
            if not isinstance(data, dict):
                raise RuntimeError(f"Top-level of {path} must be a JSON object")

        api_key = (os.getenv("DEEPSEEK_API_KEY") or data.get("api_key", "")).strip()
        if not api_key or api_key == "PASTE_YOUR_DEEPSEEK_KEY_HERE":
            raise RuntimeError(
                f"DeepSeek API key not configured. Set DEEPSEEK_API_KEY or edit {path}"
            )

        workspace_str = os.getenv("DEEPSEEK_WORKSPACE") or data.get("workspace", "")
        if workspace_str:
            workspace = Path(os.path.expanduser(workspace_str)).resolve()
            if not workspace.exists():
                logger.warning("workspace %s missing; falling back to cwd", workspace)
                workspace = Path.cwd()
        else:
            workspace = Path.cwd()

        try:
            max_turns = int(data.get("max_turns", DEFAULT_MAX_TURNS))
        except (TypeError, ValueError):
            max_turns = DEFAULT_MAX_TURNS
        if max_turns < 1:
            max_turns = DEFAULT_MAX_TURNS

        allowed = data.get("allowed_tools", list(FILES_ONLY_TOOLS))
        if not isinstance(allowed, list) or not all(isinstance(t, str) for t in allowed):
            allowed = list(FILES_ONLY_TOOLS)
        allowed = [t for t in allowed if t in FILES_ONLY_TOOLS]
        if not allowed:
            allowed = list(FILES_ONLY_TOOLS)

        denylist = data.get("denylist", [])
        if not isinstance(denylist, list) or not all(isinstance(d, str) for d in denylist):
            denylist = []

        return cls(
            api_key=api_key,
            workspace=workspace,
            model=str(data.get("model", DEFAULT_MODEL)),
            max_turns=max_turns,
            allowed_tools=allowed,
            denylist=denylist,
            base_url=str(data.get("base_url", DEFAULT_BASE_URL)),
        )
```

- [ ] **Step 4: Run, expect pass** → PASS.

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat(config): load + validate config"`

---

## Task 7: agent_loop.py — section parsing + log redaction

**Files:** Create `src/deepseek_worker_mcp/agent_loop.py`, `tests/test_agent_loop.py`.

- [ ] **Step 1: Write failing tests** — `tests/test_agent_loop.py`

```python
from deepseek_worker_mcp.agent_loop import _parse_sections, _redact_args_for_log


def test_parse_sections():
    text = (
        "Did the thing.\n"
        "ASSUMPTIONS:\n- keys are nested\n- utf8 only\n"
        "COULD NOT DO:\n- legacy.js: bad encoding\n"
    )
    assumptions, couldnt = _parse_sections(text)
    assert assumptions == ["keys are nested", "utf8 only"]
    assert couldnt == ["legacy.js: bad encoding"]


def test_parse_sections_absent():
    assert _parse_sections("just a summary") == ([], [])


def test_redact_sensitive():
    out = _redact_args_for_log({"path": "a", "content": "x" * 200, "new_string": "y"})
    assert out["path"] == "a"
    assert "redacted" in out["content"]
    assert "redacted" in out["new_string"]
```

- [ ] **Step 2: Run, expect fail** → FAIL.

- [ ] **Step 3: Implement `agent_loop.py` (helpers + skeleton)** — full file:

```python
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from openai import APIConnectionError, APIError, OpenAI, RateLimitError

from .config import Config
from .tools import ChangeTracker, build_tool_schemas, execute_tool

logger = logging.getLogger(__name__)

API_RETRY_ATTEMPTS = 2
API_RETRY_BACKOFF_SECONDS = 2.0
SENSITIVE_TOOL_ARG_KEYS = {"content", "new_string"}

SYSTEM_PROMPT_TEMPLATE = """You are DeepSeek working as a sub-agent for Claude.

You are given a focused task to complete autonomously within a workspace.
You have local file tools (no shell, no code execution): {tools}

Rules:
1. Stay strictly within the workspace: {workspace}
2. Read before editing. Do not guess file contents.
3. For batch tasks (translate / extract / refactor many files), iterate file-by-file.
4. Do NOT ask the parent (Claude) questions. Make reasonable assumptions and document them.
5. If a tool returns "ERROR: ...", read it and decide: retry with fixed input, skip, or stop. Do not loop on the same error.
6. When finished, reply with a short summary for the parent. End with two OPTIONAL labeled
   sections, one item per line:
   ASSUMPTIONS:
   - <assumption you made>
   COULD NOT DO:
   - <file or item>: <reason>
"""


class AgentLoopError(Exception):
    """Agent loop failed (unrecoverable API error)."""


def _parse_sections(text: str):
    assumptions: list[str] = []
    couldnt: list[str] = []
    current = None
    for line in text.splitlines():
        s = line.strip()
        low = s.lower()
        if low.startswith("assumptions:"):
            current = assumptions
            rest = s.split(":", 1)[1].strip()
            if rest:
                current.append(rest)
            continue
        if low.startswith(("could not do:", "couldn't do:", "couldnt do:")):
            current = couldnt
            rest = s.split(":", 1)[1].strip()
            if rest:
                current.append(rest)
            continue
        if current is not None:
            if not s:
                current = None
                continue
            item = s.lstrip("-*0123456789. ").strip()
            if item:
                current.append(item)
    return assumptions, couldnt


def _redact_args_for_log(args: dict) -> dict:
    out = {}
    for k, v in args.items():
        if k in SENSITIVE_TOOL_ARG_KEYS and isinstance(v, str):
            out[k] = f"<{len(v)} chars, redacted>"
        elif isinstance(v, str) and len(v) >= 100:
            out[k] = f"<{len(v)} chars>"
        else:
            out[k] = v
    return out
```

- [ ] **Step 4: Run, expect pass** → PASS.

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat(agent_loop): section parsing + log redaction"`

---

## Task 8: agent_loop.py — run_agent (mocked integration)

**Files:** Modify `src/deepseek_worker_mcp/agent_loop.py`, `tests/test_agent_loop.py`.

- [ ] **Step 1: Append failing test** using a fake OpenAI client. The fake yields a tool call, then a final message.

```python
import types
from pathlib import Path
from deepseek_worker_mcp.agent_loop import run_agent
from deepseek_worker_mcp.config import Config


class _FakeFn:
    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments


class _FakeToolCall:
    def __init__(self, id, name, arguments):
        self.id = id
        self.function = _FakeFn(name, arguments)


class _FakeMessage:
    def __init__(self, content=None, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls


class _FakeUsage:
    prompt_tokens = 10
    completion_tokens = 5


class _FakeResponse:
    def __init__(self, message, dump):
        self.choices = [types.SimpleNamespace(message=message)]
        self.usage = _FakeUsage()
        self._dump = dump

    def model_dump(self, exclude_none=True):
        return {"choices": [{"message": self._dump}]}


class _FakeCompletions:
    def __init__(self, responses):
        self._responses = list(responses)

    def create(self, **kwargs):
        return self._responses.pop(0)


class _FakeClient:
    def __init__(self, responses):
        self.chat = types.SimpleNamespace(completions=_FakeCompletions(responses))


def _cfg(ws):
    return Config(api_key="sk-x", workspace=ws, model="deepseek-v4-flash", max_turns=10)


def test_run_agent_writes_file_and_manifests(tmp_path):
    tc = _FakeToolCall("c1", "Write", json.dumps({"path": "out.txt", "content": "hi\n"}))
    responses = [
        _FakeResponse(
            _FakeMessage(content=None, tool_calls=[tc]),
            {"role": "assistant", "tool_calls": [{"id": "c1", "type": "function",
             "function": {"name": "Write", "arguments": json.dumps({"path": "out.txt", "content": "hi\n"})}}]},
        ),
        _FakeResponse(
            _FakeMessage(content="Done.\nASSUMPTIONS:\n- none\n", tool_calls=None),
            {"role": "assistant", "content": "Done.\nASSUMPTIONS:\n- none\n"},
        ),
    ]
    result = run_agent("write hi", _cfg(tmp_path), client=_FakeClient(responses))
    assert (tmp_path / "out.txt").read_text() == "hi\n"
    assert result["status"] == "ok"
    assert result["files_changed"] == [{"path": "out.txt", "action": "written", "count": 1}]
    assert result["assumptions"] == ["none"]
    assert result["metrics"]["tool_calls"] == 1
    assert result["metrics"]["tokens"]["total"] == 30  # 2 calls * (10+5)


def test_run_agent_hits_max_turns(tmp_path):
    def always_tool():
        tc = _FakeToolCall("c", "Read", json.dumps({"path": "x"}))
        return _FakeResponse(
            _FakeMessage(content="thinking", tool_calls=[tc]),
            {"role": "assistant", "content": "thinking", "tool_calls": [{"id": "c", "type": "function",
             "function": {"name": "Read", "arguments": json.dumps({"path": "x"})}}]},
        )
    cfg = Config(api_key="sk-x", workspace=tmp_path, max_turns=3)
    result = run_agent("loop", cfg, client=_FakeClient([always_tool() for _ in range(3)]))
    assert result["status"] == "max_turns"
    assert result["metrics"]["turns_used"] == 3
```

- [ ] **Step 2: Run, expect fail** → FAIL (run_agent not defined).

- [ ] **Step 3: Append `run_agent` + `_call_with_retry`** to `agent_loop.py`

```python
def run_agent(task, config, model=None, workspace=None, client=None) -> dict:
    ws = workspace or config.workspace
    use_model = model or config.model
    client = client or OpenAI(api_key=config.api_key, base_url=config.base_url)
    tools = build_tool_schemas(config.allowed_tools)
    tracker = ChangeTracker()
    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
        tools=", ".join(config.allowed_tools), workspace=ws
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": task},
    ]
    total_prompt = total_completion = tool_call_count = 0
    started = time.time()

    def _metrics(turns):
        return {
            "model": use_model,
            "turns_used": turns,
            "tool_calls": tool_call_count,
            "tokens": {
                "prompt": total_prompt,
                "completion": total_completion,
                "total": total_prompt + total_completion,
            },
            "duration_seconds": round(time.time() - started, 2),
        }

    for turn in range(config.max_turns):
        response = _call_with_retry(client, use_model, messages, tools, turn)
        usage = getattr(response, "usage", None)
        if usage:
            total_prompt += usage.prompt_tokens
            total_completion += usage.completion_tokens
        msg = response.choices[0].message
        raw = response.model_dump(exclude_none=True)
        messages.append(raw["choices"][0]["message"])

        if not msg.tool_calls:
            final = msg.content or "(empty response)"
            assumptions, couldnt = _parse_sections(final)
            return {
                "final_message": final,
                "files_changed": tracker.manifest(),
                "assumptions": assumptions,
                "couldnt_do": couldnt,
                "status": "ok",
                "metrics": _metrics(turn + 1),
            }

        for tc in msg.tool_calls:
            tool_call_count += 1
            try:
                args = json.loads(tc.function.arguments)
            except json.JSONDecodeError as e:
                result = f"ERROR: invalid JSON in tool arguments: {e}"
            else:
                logger.info(
                    "Turn %d tool_call: %s(%s)",
                    turn, tc.function.name, _redact_args_for_log(args),
                )
                result = execute_tool(tc.function.name, args, ws, config.denylist, tracker)
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": result})

    last_text = ""
    for m in reversed(messages):
        if m.get("role") == "assistant" and m.get("content"):
            last_text = str(m["content"])
            break
    assumptions, couldnt = _parse_sections(last_text)
    return {
        "final_message": f"[stopped: hit max_turns={config.max_turns}] " + (last_text or "(no final text)"),
        "files_changed": tracker.manifest(),
        "assumptions": assumptions,
        "couldnt_do": couldnt,
        "status": "max_turns",
        "metrics": _metrics(config.max_turns),
    }


def _call_with_retry(client, model, messages, tools, turn):
    last_exc = None
    for attempt in range(1 + API_RETRY_ATTEMPTS):
        try:
            return client.chat.completions.create(
                model=model, messages=messages, tools=tools, tool_choice="auto",
            )
        except (APIConnectionError, RateLimitError) as e:
            last_exc = e
            time.sleep(API_RETRY_BACKOFF_SECONDS * (attempt + 1))
        except APIError as e:
            status = getattr(e, "status_code", None)
            if status and 500 <= status < 600:
                last_exc = e
                time.sleep(API_RETRY_BACKOFF_SECONDS * (attempt + 1))
                continue
            raise AgentLoopError(f"DeepSeek API error on turn {turn}: {e}") from e
        except Exception as e:
            raise AgentLoopError(f"DeepSeek API error on turn {turn}: {e}") from e
    raise AgentLoopError(
        f"DeepSeek API unreachable after {1 + API_RETRY_ATTEMPTS} attempts on turn {turn}: {last_exc}"
    ) from last_exc
```

- [ ] **Step 4: Run, expect pass** → `.venv\Scripts\python -m pytest tests/ -q` → PASS (all).

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat(agent_loop): run_agent loop + manifest + retry"`

---

## Task 9: server.py — MCP tools + result formatting

**Files:** Create `src/deepseek_worker_mcp/server.py`.

- [ ] **Step 1: Implement `server.py`** (FastMCP; manual smoke instead of unit test since it wraps the loop)

```python
from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from mcp.server.fastmcp import FastMCP

from . import __version__
from .agent_loop import AgentLoopError, run_agent
from .config import Config

_LOG_DIR = Path.home() / ".deepseek-mcp"
_LOG_DIR.mkdir(parents=True, exist_ok=True)
_SERVER_LOG = _LOG_DIR / "server.log"
_USAGE_LOG = _LOG_DIR / "usage.log"

try:
    os.chmod(_LOG_DIR, 0o700)
except OSError:
    pass
for _p in (_SERVER_LOG, _USAGE_LOG):
    if not _p.exists():
        try:
            _p.touch(mode=0o600)
        except OSError:
            pass
    try:
        os.chmod(_p, 0o600)
    except OSError:
        pass

logging.basicConfig(
    filename=str(_SERVER_LOG),
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)

mcp = FastMCP("deepseek-mcp")


def _shorten_path(p: Path) -> str:
    s = str(p)
    home = str(Path.home())
    if s.startswith(home):
        s = "~" + s[len(home):]
    return s


@mcp.tool()
def ping() -> str:
    """Health check. Returns version, mode, and config status."""
    mode = os.getenv("DEEPSEEK_MODE", "auto")
    try:
        cfg = Config.load()
        status = f"workspace={_shorten_path(cfg.workspace)} (sandbox), model={cfg.model}"
    except Exception as e:
        status = f"NOT_CONFIGURED ({e})"
    return f"pong from deepseek-worker-mcp v{__version__} | mode={mode} | {status}"


@mcp.tool()
def delegate_to_deepseek(task: str, context: str = "", model: str = "", workspace: str = "") -> str:
    """Delegate a focused, mechanical file task to DeepSeek as a files-only sub-agent.

    DeepSeek runs its own loop with Read/Write/Edit/Glob/Grep inside the workspace
    (no shell). Good for batch extraction, translation, pattern refactors, codegen,
    file-output ETL. Returns a manifest of files changed + assumptions + metrics.
    ALWAYS verify by reading a sample of changed files before declaring success.

    Args:
        task: What to accomplish, with success criteria and file paths.
        context: Optional conventions / output format / related files.
        model: Optional model override (e.g. "deepseek-v4-flash"). Empty = config default.
        workspace: Optional workspace override (must exist). Empty = config default.
    """
    if os.getenv("DEEPSEEK_MODE", "auto") == "off":
        return "DeepSeek delegation disabled (DEEPSEEK_MODE=off). Continue the task yourself."
    try:
        config = Config.load()
    except Exception as e:
        return f"ERROR: deepseek-worker-mcp not configured: {e}"

    ws_override = None
    if workspace:
        ws_path = Path(os.path.expanduser(workspace)).resolve()
        if not ws_path.exists():
            return f"ERROR: workspace override does not exist: {workspace}"
        ws_override = ws_path

    full_task = task if not context else f"{task}\n\n# Additional context\n{context}"
    logger.info("delegate invoked. task_len=%d context_len=%d model=%s",
                len(task), len(context), model or config.model)
    try:
        result = run_agent(full_task, config, model=model or None, workspace=ws_override)
    except AgentLoopError as e:
        logger.exception("agent loop failed")
        return f"ERROR: DeepSeek agent loop failed: {e}"
    except Exception as e:
        logger.exception("unexpected delegation failure")
        return f"ERROR: unexpected failure: {e}"

    _log_usage(task, result)
    return _format_result(result)


def _format_result(result: dict) -> str:
    parts = [result["final_message"].strip()]
    fc = result["files_changed"]
    if fc:
        lines = []
        for c in fc:
            if c["action"] == "written":
                lines.append(f"- written  {c['path']}  ({c['count']} lines)")
            else:
                lines.append(f"- edited   {c['path']}  ({c['count']} edit(s))")
        parts.append("--- files changed ---\n" + "\n".join(lines))
    if result["assumptions"]:
        parts.append("--- assumptions ---\n" + "\n".join(f"- {a}" for a in result["assumptions"]))
    if result["couldnt_do"]:
        parts.append("--- could not do ---\n" + "\n".join(f"- {c}" for c in result["couldnt_do"]))
    m = result["metrics"]
    t = m["tokens"]
    status = result.get("status", "ok")
    suffix = "" if status == "ok" else f"  status={status}"
    parts.append(
        "--- metrics ---\n"
        f"model={m['model']}  turns={m['turns_used']}  tool_calls={m['tool_calls']}  "
        f"tokens={t['total']} (prompt {t['prompt']} / completion {t['completion']})  "
        f"duration={m['duration_seconds']}s{suffix}"
    )
    return "\n\n".join(parts)


def _log_usage(task: str, result: dict) -> None:
    try:
        if _USAGE_LOG.exists() and _USAGE_LOG.stat().st_size > 10 * 1024 * 1024:
            try:
                _USAGE_LOG.replace(_USAGE_LOG.with_suffix(".log.1"))
            except OSError:
                pass
        m = result["metrics"]
        with open(_USAGE_LOG, "a", encoding="utf-8") as f:
            f.write(
                f"{m['duration_seconds']:.1f}s  turns={m['turns_used']:>2}  "
                f"tools={m['tool_calls']:>2}  tokens={m['tokens']['total']:>6}  "
                f"status={result.get('status', 'ok')}  task={task[:60]!r}\n"
            )
        try:
            os.chmod(_USAGE_LOG, 0o600)
        except OSError:
            pass
    except Exception:
        pass


def main() -> None:
    logger.info("deepseek-worker-mcp v%s starting (mode=%s)",
                __version__, os.getenv("DEEPSEEK_MODE", "auto"))
    try:
        mcp.run()
    except Exception as e:
        logger.exception("MCP server crashed: %s", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Add a `_format_result` unit test** — `tests/test_server.py`

```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from deepseek_worker_mcp.server import _format_result


def test_format_result_full():
    result = {
        "final_message": "Done.",
        "files_changed": [
            {"path": "a.txt", "action": "written", "count": 10},
            {"path": "b.py", "action": "edited", "count": 2},
        ],
        "assumptions": ["nested keys"],
        "couldnt_do": ["c.js: encoding"],
        "status": "ok",
        "metrics": {"model": "deepseek-v4-pro", "turns_used": 5, "tool_calls": 9,
                    "tokens": {"prompt": 100, "completion": 20, "total": 120},
                    "duration_seconds": 3.1},
    }
    out = _format_result(result)
    assert "written  a.txt  (10 lines)" in out
    assert "edited   b.py  (2 edit(s))" in out
    assert "nested keys" in out and "c.js: encoding" in out
    assert "model=deepseek-v4-pro" in out and "tokens=120" in out
```

- [ ] **Step 3: Run full suite** — `.venv\Scripts\python -m pytest tests/ -q` → PASS.

- [ ] **Step 4: Import smoke** — `.venv\Scripts\python -c "import deepseek_worker_mcp.server as s; print(s.ping())"` (will print NOT_CONFIGURED or pong depending on env; must not crash).

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat(server): MCP tools + result formatting"`

---

## Task 10: Delegation skill

**Files:** Create `skills/delegate-to-deepseek/SKILL.md`.

- [ ] **Step 1: Write the skill**

```markdown
---
name: delegate-to-deepseek
description: Use when a task is bounded, mechanical, and high-volume (bulk extraction, translation, pattern refactors across many files, codegen from a template, file-output ETL) and a cheap verification gate exists. Delegates the execution to a DeepSeek worker via the deepseek-mcp server to save orchestrator tokens.
---

# Delegating to the DeepSeek worker

You are the orchestrator. DeepSeek is a files-only worker (Read/Write/Edit/Glob/Grep, no shell)
reached through the `delegate_to_deepseek` MCP tool. Delegating moves bulk token volume to a
cheaper model — but only pays off when you can verify the result cheaply.

## Delegate when ALL hold
- The task is bounded and mechanical (clear, repeatable transformation).
- Success criteria are explicit and expressible in the task text.
- A cheap verification gate exists: tests you can run, or output you can sample-check.
- Volume is high enough that doing it yourself would burn many tokens.

Good fits: extract i18n keys across N files, bulk translate, apply one refactor pattern to many
files, generate boilerplate from a template, file-output ETL.

## Do NOT delegate
- Architectural or cross-file judgment, API design.
- Bug root-cause analysis.
- Anything needing project idioms you cannot put into task/context.
If verifying would cost as much as doing it, do it yourself.

## How to write the task
Give the worker, in `task`: the exact goal, success criteria, file paths/globs, and output
format. Put conventions and related-file pointers in `context`. The worker will not ask you
questions — it makes documented assumptions, so be explicit.

## Model
Default is deepseek-v4-pro. For large mechanical volume, pass `model="deepseek-v4-flash"` to cut
cost. Escalate to pro only when the task needs reasoning.

## After delegation — ALWAYS verify
The tool returns a manifest (files changed, assumptions, could-not-do, metrics). Do NOT trust the
summary alone:
1. Read a sample of the changed files.
2. Run tests / the build if they exist.
3. Check the "assumptions" and "could not do" sections for anything wrong.
Only then report success to the user.
```

- [ ] **Step 2: Commit** — `git add -A && git commit -m "feat(skill): delegate-to-deepseek orchestrator skill"`

---

## Task 11: Install scripts + README

**Files:** Create `install.ps1`, `install.sh`, `README.md`.

- [ ] **Step 1: `install.ps1`** (primary — Windows box)

```powershell
# install.ps1 — set up deepseek-worker-mcp and register it with Claude Code.
$ErrorActionPreference = "Stop"
$proj = $PSScriptRoot
$venv = Join-Path $proj ".venv"
$cfgDir = Join-Path $HOME ".deepseek-mcp"
$cfg = Join-Path $cfgDir "config.json"
$skillsDir = Join-Path $HOME ".claude\skills\delegate-to-deepseek"

Write-Host "deepseek-worker-mcp installer"

if (-not (Test-Path $venv)) {
    if (Get-Command uv -ErrorAction SilentlyContinue) { uv venv $venv }
    else { python -m venv $venv }
}
$py = Join-Path $venv "Scripts\python.exe"
& $py -m pip install --quiet -e $proj
$cli = Join-Path $venv "Scripts\deepseek-mcp.exe"

New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
if (-not (Test-Path $cfg)) {
    $key = Read-Host "Paste DeepSeek API key (Enter to skip)"
    if (-not $key) { $key = "PASTE_YOUR_DEEPSEEK_KEY_HERE" }
    @{ api_key = $key; model = "deepseek-v4-pro"; max_turns = 50;
       allowed_tools = @("Read","Write","Edit","Glob","Grep"); denylist = @() } |
       ConvertTo-Json | Set-Content -Encoding utf8 $cfg
    Write-Host "wrote $cfg"
}

if (Get-Command claude -ErrorAction SilentlyContinue) {
    $listed = claude mcp list 2>$null
    if ($listed -notmatch "deepseek") { claude mcp add deepseek -s user -- $cli }
    else { Write-Host "already registered" }
} else { Write-Host "claude CLI not found; register manually: claude mcp add deepseek -- $cli" }

New-Item -ItemType Directory -Force -Path (Split-Path $skillsDir) | Out-Null
Copy-Item -Recurse -Force (Join-Path $proj "skills\delegate-to-deepseek") $skillsDir
Write-Host "deployed skill to $skillsDir"
Write-Host "Done. Restart Claude Code to load the new MCP server."
```

- [ ] **Step 2: `install.sh`** (macOS/Linux mirror)

```bash
#!/usr/bin/env bash
set -euo pipefail
PROJ="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$PROJ/.venv"
CFG_DIR="$HOME/.deepseek-mcp"; CFG="$CFG_DIR/config.json"
SKILL_DST="$HOME/.claude/skills/delegate-to-deepseek"

[ -d "$VENV" ] || { command -v uv >/dev/null && uv venv "$VENV" || python3 -m venv "$VENV"; }
"$VENV/bin/python" -m pip install --quiet -e "$PROJ"
CLI="$VENV/bin/deepseek-mcp"

mkdir -p "$CFG_DIR"
if [ ! -f "$CFG" ]; then
    read -rsp "Paste DeepSeek API key (Enter to skip): " KEY < /dev/tty || true; echo
    [ -z "$KEY" ] && KEY="PASTE_YOUR_DEEPSEEK_KEY_HERE"
    ( umask 077; cat > "$CFG" <<EOF
{"api_key":"$KEY","model":"deepseek-v4-pro","max_turns":50,"allowed_tools":["Read","Write","Edit","Glob","Grep"],"denylist":[]}
EOF
)
fi

if command -v claude >/dev/null 2>&1; then
    claude mcp list 2>/dev/null | grep -q deepseek || claude mcp add deepseek -s user -- "$CLI"
else
    echo "claude CLI not found; register manually: claude mcp add deepseek -- $CLI"
fi
mkdir -p "$(dirname "$SKILL_DST")"
cp -rf "$PROJ/skills/delegate-to-deepseek" "$SKILL_DST"
echo "Done. Restart Claude Code to load the new MCP server."
```

- [ ] **Step 3: `README.md`** — brief: what it is, install (`./install.ps1`), config fields, security note (files-only worker, path jail is complete boundary, data sent to DeepSeek API), `DEEPSEEK_MODE=off` to disable, how to run tests.

- [ ] **Step 4: Commit** — `git add -A && git commit -m "feat: install scripts + README"`

---

## Task 12: Live smoke test (opt-in) + final verification

**Files:** Create `tests/test_live_smoke.py`.

- [ ] **Step 1: Write opt-in live test**

```python
import os
import json
import pytest
from pathlib import Path

from deepseek_worker_mcp.agent_loop import run_agent
from deepseek_worker_mcp.config import Config

pytestmark = pytest.mark.skipif(
    os.getenv("DEEPSEEK_LIVE") != "1" or not os.getenv("DEEPSEEK_API_KEY"),
    reason="set DEEPSEEK_LIVE=1 and DEEPSEEK_API_KEY to run live test",
)


def test_live_write(tmp_path):
    cfg = Config(api_key=os.environ["DEEPSEEK_API_KEY"], workspace=tmp_path,
                 model="deepseek-v4-flash", max_turns=8)
    result = run_agent(
        "Create a file named hello.txt containing exactly: hello world",
        cfg,
    )
    assert result["status"] == "ok"
    assert (tmp_path / "hello.txt").exists()
    assert "hello world" in (tmp_path / "hello.txt").read_text()
```

- [ ] **Step 2: Run full offline suite** — `.venv\Scripts\python -m pytest tests/ -q` → PASS (live test skips).

- [ ] **Step 3: Run live smoke** — `$env:DEEPSEEK_LIVE=1; .venv\Scripts\python -m pytest tests/test_live_smoke.py -q` → PASS (real DeepSeek call on flash).

- [ ] **Step 4: Manual MCP registration check** — run `install.ps1`, then `claude mcp list` shows `deepseek`.

- [ ] **Step 5: Commit** — `git add -A && git commit -m "test: opt-in live smoke test"`

---

## Self-Review notes

- **Spec coverage:** §6 tools → Tasks 9; §7 worker tools → Tasks 2-5; §8 security → Task 1; §9 manifest → Tasks 8-9; §10 loop/retry/thinking → Task 8; §11 config → Task 6; §12 testing → all + Task 12; §13 packaging → Tasks 0,11; §14 skill → Task 10. Covered.
- **Manifest field is `count`** (lines for written, occurrences for edited), formatted by `_format_result`. Spec §9 example said `lines`; field renamed to `count` for clarity — update spec note.
- **max_turns returns** a result with `status="max_turns"` + partial manifest rather than raising; `AgentLoopError` is reserved for unrecoverable API errors. Refines spec §10.
- **Thinking-mode passthrough:** handled by appending `model_dump(exclude_none=True)` message dict every turn (includes `reasoning_content`).
```
