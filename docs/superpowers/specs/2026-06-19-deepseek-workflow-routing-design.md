# Design: Auto-route mechanical workflow stages to DeepSeek

**Date:** 2026-06-19
**Status:** Approved (design phase)
**Scope:** Global Claude Code config (`~/.claude/`), not the deepseek-worker-mcp source.

## Goal

When authoring a Workflow, mechanical/bulk fan-out stages should automatically
delegate to the DeepSeek worker (via `deepseek-mcp`) to save orchestrator tokens,
while reasoning stages (verify/judge/synthesis/planning) stay on Claude. This must
work from **any** project's workflows, not just this repo.

## Key constraints (corrects the original framing)

1. **You cannot set a Workflow subagent's backing model to DeepSeek.** The Workflow
   `agent()` `model:` option only accepts Claude tiers (sonnet/opus/haiku/fable).
   "DeepSeek as a subagent" is therefore a **thin Claude proxy subagent** that
   immediately calls the `delegate_to_deepseek` MCP tool and returns its result.
2. **Workflow scripts cannot call MCP tools directly.** The only LLM entry point in a
   script is `agent()`. So routing work to DeepSeek *requires* a proxy subagent that
   holds the MCP tool — there is no script-level shortcut.
3. **There is no global "default every `agent()` to agentType X" switch.** "Automatic"
   is therefore an *authoring convention*: an instruction (in global `CLAUDE.md`) that
   makes the orchestrator default qualifying stages to `agentType:'deepseek'` when it
   writes a workflow.
4. **The DeepSeek worker is files-only** — Read/Write/Edit/Glob/Grep, no shell, no code
   execution, no web. Routing reasoning/verify/judge/shell/web stages to it would break
   them and contradicts the project's own design ("Claude keeps planning + verification").
   Hence routing is restricted to mechanical/bulk stages.
5. **Mode gate.** `delegate_to_deepseek` returns the string `"DeepSeek delegation is OFF
   ..."` (without running) when `_effective_mode()=="off"`. `_effective_mode()` defaults
   to **on** unless `DEEPSEEK_MODE=off` is set in the server env (`server.py:68-73`).
   The proxy must handle an OFF response.

## Architecture

Two global artifacts. No changes to `src/deepseek_worker_mcp/`.

```
~/.claude/agents/deepseek.md   <- proxy subagent definition (agentType: 'deepseek')
~/.claude/CLAUDE.md            <- routing-convention block (appended)
```

Data flow when a workflow runs a routed stage:

```
Workflow script:  agent(bulkPrompt, {agentType:'deepseek'})
   -> Claude proxy subagent (model: haiku)
        -> mcp__deepseek__delegate_to_deepseek(task=bulkPrompt, ...)
             -> DeepSeek agentic loop over files (Read/Write/Edit/Glob/Grep)
             <- manifest (final msg + files changed + assumptions + couldnt + metrics)
        <- returns manifest verbatim
   <- agent() resolves to the manifest string; orchestrator verifies on Claude
```

## Artifact 1 — `~/.claude/agents/deepseek.md`

A thin proxy subagent. Cheapest Claude tier (`haiku`) because it does no real work —
the heavy token volume runs on DeepSeek.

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

### Mode=OFF behavior (decided)

Self-enable + retry: on an OFF response the proxy calls `deepseek_set_mode('on')` once
and retries once. Trade-off accepted: this mutates session-global delegation state even
if the user set it OFF deliberately. Rationale: a workflow explicitly routed to DeepSeek
expresses clear intent to use it.

## Artifact 2 — routing block appended to `~/.claude/CLAUDE.md`

```markdown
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

These criteria intentionally mirror the existing `delegate-to-deepseek` SKILL triggers,
so manual delegation and workflow routing stay consistent.

## Verification plan

1. **No-cost resolution check:** confirm `mcp__deepseek__ping` reports connected +
   effective mode.
2. **Cheap live check (needs user OK — one real DeepSeek call):** spawn the proxy via the
   Agent tool with a trivial task (e.g. "create `hello.txt` containing `hi` in <tmp dir>").
   Confirms: (a) `agentType:'deepseek'` resolves from global `~/.claude/agents/`,
   (b) the proxy can reach the MCP tool, (c) the manifest returns verbatim.
3. **Workflow check (needs user OK):** a one-stage workflow `agent(task,{agentType:'deepseek'})`
   confirms MCP reachability from the *workflow* runtime specifically (doc says workflow
   agents reach session MCP tools via ToolSearch — must be verified, not assumed).

## Risks

- **Workflow→MCP reachability:** documented as supported but unverified for this server;
  step 3 above is the gate. If it fails, fallback is to use the proxy only via the Agent
  tool, not inside workflows.
- **Global agentType resolution:** `~/.claude/agents/deepseek.md` must resolve as an
  `agentType`. Verified by step 2.
- **Self-enable side effect:** mutates session delegation mode (accepted, see above).
- **Global CLAUDE.md noise:** the rule is scoped (only fires when authoring a workflow
  with deepseek-mcp connected), so cross-project noise is minimal.

## Out of scope (YAGNI)

- No "force every `agent()` to DeepSeek" global switch (rejected: breaks reasoning stages).
- No changes to `src/deepseek_worker_mcp/` or any new MCP tool.
- No hook-based runtime routing — an authoring convention is sufficient.
- No per-project routing overrides beyond the single global rule.

## Follow-up (non-blocking)

`memory/project-overview.md` claims "DEEPSEEK_MODE=off — default session off". Code
(`server.py:73`) defaults to **on** unless `DEEPSEEK_MODE=off`. Correct the memory
separately.
```
