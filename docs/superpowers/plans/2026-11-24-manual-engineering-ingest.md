# Manual Engineering Ingest Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Import an explicitly selected development change, with or without Agent context, into the same three-library workflow.

**Architecture:** A read-only Git capture adapter produces an immutable evidence snapshot. The existing Hermes proposal boundary and compiler render fixed engineering templates and use the existing knowledge Git review flow.

**Tech Stack:** Python, Git, Hermes, Obsidian/TypeScript.

**Spec:** [Requirements](../../requirements.md) and [design §22](../specs/2026-08-03-obsidian-hermes-knowledge-vault-design.md#22-三库工程知识闭环).

## Global Constraints

- File/URL requests and legacy note IDs/paths stay compatible. Manual invocation only; no hooks or monitoring.
- Both Git paths use the same schema, templates, IDs and approval; missing evidence is explicitly unknown.
- Never execute captured code. Raw diffs and summaries are not committed as source attachments.
- A personal Git proposal is not automatically merged. Team publication fails closed if source integration or sharing scope cannot be verified.
- Preserve existing branch edits and the actual Vault. No push or merge as part of development.

## Review Focus

- Git snapshots use exact SHA(s) rather than shell/revision expressions; external diff and text conversions stay off.
- Agent context must match the selected repo and head; it must not be archived as source text.
- A replay should not create duplicate notes. A richer replay preserves the earlier knowledge identity.
- Generated sections/paths are deterministic; unknown intent is not promoted to a formal record.
- Existing note, file and URL workflows remain readable and runnable without new metadata.

### Task 1: Local Git vertical slice

- [x] Write E2E coverage for the JSONL Git input, local read-only snapshot, classification, fixed sections, and explicit confirmation.
- [x] Run the new tests and confirm the old protocol rejects the input.
- [x] Add the Git protocol and capture module, one shared engineering proposal schema/renderer, and additive library support in the compiler and Vault.
- [x] Verify the real Git fixtures and simulated Hermes end to end.

### Task 2: Integrate manual entry surfaces

- [x] Add tests for Git requests and context mismatch handling.
- [x] Provide an Obsidian manual action and a portable agent/CLI entry using the same JSON boundary. Reserve visible three-library indexes in the template.
- [x] Verify Python/TypeScript protocol parity, plugin build and a manual Agent stdin smoke run. Codex plugin source validates; no host installation was performed.

### Task 3: Forge and read-side integration

- [x] Add provider fixtures and tests for immutable PR/MR reads and bounded visibility; add read-only lookup by library or ID.
- [x] Add the capture providers and read entry without changing the file or URL path; fail closed to local preview when team publication cannot be verified.
- [x] Complete independent review and rerun all checks: 157 Worker tests, 37 plugin tests, TypeScript typecheck and production build.

Provider metadata was tested with fixtures, not live accounts. Team Git imports with an Agent summary stay local under the initial sharing policy. dsh can use the shared CLI/JSON interface; a native wrapper and live host/model checks are not verified.
