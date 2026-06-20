# DeepSeek Workflow Routing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make mechanical/bulk Workflow stages auto-delegate to the DeepSeek worker via a global proxy subagent + a global CLAUDE.md authoring convention, while reasoning stages stay on Claude.

**Architecture:** Two global config artifacts in `~/.claude/` — a thin Claude proxy subagent (`agents/deepseek.md`) that forwards work to the `delegate_to_deepseek` MCP tool, and a routing-convention block in `CLAUDE.md` that tells the orchestrator to default qualifying workflow stages to `agentType:'deepseek'`. No source changes to deepseek-worker-mcp.

**Tech Stack:** Claude Code subagent definitions (markdown + YAML frontmatter), Workflow tool (`agent()`/`agentType`), `deepseek-mcp` MCP tools.

## Global Constraints

- Artifacts live in `~/.claude/` (global, outside the git repo) — NOT committed to this repo. Only the spec/plan docs are committed.
- DeepSeek worker sandbox workspace = `D:\PROJECTS\deepseek-worker-mcp` (per `ping`). Any live test write MUST target a path inside it and be cleaned up.
- Current effective mode = `on`. Worker is configured via env (no `~/.deepseek-mcp/config.json`).
- Proxy subagent: `model: haiku`; `tools: mcp__deepseek__delegate_to_deepseek, mcp__deepseek__deepseek_set_mode, ToolSearch`.
- Routing criteria must mirror the existing `delegate-to-deepseek` SKILL triggers (bounded, files-only, high-volume, deterministic, cheap verify gate).
- Mode=OFF handling: proxy self-enables (`deepseek_set_mode('on')`) + retries once.

---

### Task 1: Create the DeepSeek proxy subagent

**Files:**
- Create: `~/.claude/agents/deepseek.md` (create `~/.claude/agents/` dir first)

**Interfaces:**
- Produces: subagent type `deepseek`, usable as `agent(prompt, {agentType:'deepseek'})` in workflows and as `subagent_type: 'deepseek'` via the Agent tool. Returns the DeepSeek manifest string verbatim.
- Consumes: MCP tools `mcp__deepseek__delegate_to_deepseek`, `mcp__deepseek__deepseek_set_mode`.

- [ ] **Step 1: Create the agents directory**

Run: `mkdir -p ~/.claude/agents`
Expected: no output, dir exists.

- [ ] **Step 2: Write `~/.claude/agents/deepseek.md`**

```markdown
---
name: deepseek
description: Thin proxy that delegates a bounded, mechanical, files-only task to the DeepSeek worker (deepseek-mcp) and returns its manifest verbatim. Use for bulk extraction, translation, pattern refactors across many files, codegen from a template, or file-output ETL — work needing only Read/Write/Edit/Glob/Grep with a cheap verification gate. NOT for reasoning, verification, judging, synthesis, or anything needing shell/web/code execution.
tools: mcp__deepseek__delegate_to_deepseek, mcp__deepseek__deepseek_set_mode, ToolSearch
model: haiku
---

You are a thin delegation proxy. Your ONLY job is to forward the task you were given
to the DeepSeek worker and return its result verbatim. You do NOT read, write, or edit
files yourself.

## Steps

1. If `mcp__deepseek__delegate_to_deepseek` is not already available, load it with
   ToolSearch query `select:mcp__deepseek__delegate_to_deepseek,mcp__deepseek__deepseek_set_mode`.
2. Call `delegate_to_deepseek`:
   - `task` = the full task you were given, including success criteria and explicit file paths.
   - `context` = any conventions, output format, or related-file notes you were given.
   - `thinking` = `'off'` for pure-mechanical bulk work (default). Pass `'on'` only if the
     task explicitly needs reasoning.
3. If the response says delegation is OFF (starts with "DeepSeek delegation is OFF"),
   call `deepseek_set_mode(mode='on')` once, then retry step 2 a single time.
4. Return DeepSeek's full response verbatim as your final message — the summary plus the
   `--- files changed ---`, `--- assumptions ---`, `--- could not do ---`, and
   `--- metrics ---` blocks. Do not summarize, trim, or reformat.
5. If `delegate_to_deepseek` returns an `ERROR:` or not-configured message, return that
   error verbatim. Do NOT attempt the file work yourself.

## Hard rules

- You have no file tools. Never claim to have read/written/edited files.
- Never do the task yourself as a "fallback." Your value is delegation; if DeepSeek
  cannot, say so and stop.
- One self-enable + one retry maximum on mode=OFF. If it still fails, report verbatim.
```

- [ ] **Step 3: Verify the file parses as a subagent**

Run: `ls -la ~/.claude/agents/deepseek.md` and confirm frontmatter has `name: deepseek`.
Expected: file present, non-empty.
Deeper resolution check happens in Task 3 (live spawn).

---

### Task 2: Add the routing convention to global CLAUDE.md

**Files:**
- Create: `~/.claude/CLAUDE.md` (file currently absent)

**Interfaces:**
- Produces: an always-loaded instruction that the orchestrator applies when authoring workflows.
- Consumes: subagent type `deepseek` from Task 1.

- [ ] **Step 1: Write `~/.claude/CLAUDE.md`**

```markdown
# Global instructions

## Workflow → DeepSeek routing

When authoring a Workflow script **and** the `deepseek-mcp` server is connected, route
mechanical/bulk fan-out stages to the DeepSeek proxy subagent instead of a default
Claude subagent:

    agent(prompt, {agentType: 'deepseek'})   // mechanical/bulk -> DeepSeek
    agent(prompt, {schema: VERDICT})          // verify/judge/reason -> Claude (default)

Route to `agentType:'deepseek'` when the stage is: bounded, files-only (needs only
Read/Write/Edit/Glob/Grep), high-volume, deterministic, and has a cheap verification
gate. Examples: bulk extraction, translation, pattern refactors across many files,
codegen from a template, file-output ETL.

Keep on the default Claude subagent: verification, judging, synthesis, planning, and any
stage needing shell, web, code execution, or non-trivial reasoning. The verify/judge
stage stays on Claude even when the bulk stage it checks runs on DeepSeek.

If `deepseek-mcp` is not connected, ignore this rule (the proxy's delegate calls fail).
```

- [ ] **Step 2: Verify**

Run: `cat ~/.claude/CLAUDE.md` and confirm the routing block is present.
Expected: block present, no merge damage (file was newly created).

---

### Task 3: Empirically verify the proxy end-to-end

This is the real test surface — markdown configs have no unit tests; behavior is verified by running.

- [ ] **Step 1: Connectivity (no cost)**

Call `mcp__deepseek__ping`.
Expected: `mode=on`, `workspace=D:\PROJECTS\deepseek-worker-mcp`. (Already confirmed.)

- [ ] **Step 2: Live Agent-tool spawn (one cheap DeepSeek call)**

Spawn the proxy via the Agent tool: `subagent_type: 'deepseek'` with task:
"Create a file `.deepseek-routing-probe.txt` in `D:\PROJECTS\deepseek-worker-mcp` containing exactly the line `routing-ok`. Report the manifest."
Expected: agent returns a DeepSeek `--- files changed ---` manifest listing the written file. Confirms: agentType resolves from `~/.claude/agents/`, proxy reaches the MCP tool, manifest passes through verbatim.

- [ ] **Step 3: Workflow-level spawn (the key unknown)**

Run a one-stage Workflow: `agent(probeTask, {agentType:'deepseek'})` writing `.deepseek-routing-probe2.txt` with `routing-ok-wf`. This validates that the **workflow runtime** exposes the MCP tool to an `agentType:'deepseek'` subagent (doc claims yes; must be proven).
Expected: workflow returns the manifest. If it fails with no-MCP-access, record the failure and fall back to "proxy usable via Agent tool only" in the design follow-up.

- [ ] **Step 4: Clean up probe files**

Run: `rm -f D:/PROJECTS/deepseek-worker-mcp/.deepseek-routing-probe.txt D:/PROJECTS/deepseek-worker-mcp/.deepseek-routing-probe2.txt`
Expected: probe files removed; `git status` clean.

---

### Task 4: Adversarial review + fixes

- [ ] **Step 1: Review both artifacts**

Read `~/.claude/agents/deepseek.md` and `~/.claude/CLAUDE.md`. Check: (a) proxy prompt actually forces delegation and forbids self-doing the work; (b) OFF handling is unambiguous and bounded to one retry; (c) routing rule has no ambiguity that would misroute verify/judge/shell stages to DeepSeek; (d) `thinking='off'` default is correct for mechanical bulk.

- [ ] **Step 2: Apply any fixes inline, re-verify if behavior changed.**

- [ ] **Step 3: Report results to the user** (artifacts created, verification outcomes, any follow-ups).

---

## Self-Review

**Spec coverage:** Artifact 1 (proxy) → Task 1. Artifact 2 (CLAUDE.md rule) → Task 2. Verification plan (3 steps) → Task 3. Risks (workflow→MCP reachability, agentType resolution) → Task 3 steps 2-3. Mode=OFF self-enable → baked into Task 1 file content. Follow-up (memory correction) → tracked separately, non-blocking. No gaps.

**Placeholder scan:** No TBD/TODO; all file contents are complete and literal; verification commands are exact.

**Type consistency:** Subagent name `deepseek` used consistently across Task 1 (definition), Task 2 (rule reference), Task 3 (spawn). Tool names match the MCP server's registered names (`mcp__deepseek__delegate_to_deepseek`, `mcp__deepseek__deepseek_set_mode`).
