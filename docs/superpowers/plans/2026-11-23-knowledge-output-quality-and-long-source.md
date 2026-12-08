# Knowledge Output Quality and Long Source Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Keep the default graph focused on useful knowledge and import long sources without losing content or applying partial changes.

**Architecture:** The compiler owns archival bytes, rendering and final quality checks. The Hermes adapter budgets the serialized command, partitions long inputs and merges strictly validated proposals before the compiler runs.

**Tech Stack:** Python 3.11+, Pydantic, Git, Hermes CLI, Obsidian Vault template.

**Spec:** `docs/superpowers/specs/2026-11-23-knowledge-output-quality-and-long-source-design.md`

## Global Constraints

- Keep schema v1, existing IDs, team PR flow, and user Vault data/configuration unchanged.
- New Markdown archives retain exact bytes as `original.md.txt`; never create partial Vault changes.
- Work locally on `dev_1123`; no push or merge. Use the existing venv with `PYTHONPATH=src` for checks.

## Review Focus

- CRLF bytes: check the committed Git blob, not only disk bytes.
- Multiline source headings: render an escaped, single-line manifest title and keep the ingest ID.
- Punctuation and skeletal placeholders: quality checks measure prose, not raw string length.
- Quoted/non-BMP text and large existing context: check the serialized command budget, not source characters alone.
- A failed later chunk or contradictory proposal: emit a typed error before Git apply and keep the Vault unchanged.

### Task 1: Graph template and audit artifacts

- [x] RED: In `tests/test_compiler.py`, assert Markdown gets `original.md.txt` with exact bytes; Git hashes match even under text normalization; TXT keeps `original.txt`; manifest heading contains the source title and the ID remains present. In `tests/e2e/test_personal_loop.py`, assert the template carries an anchored knowledge-only graph query.
- [x] GREEN: Update `ChangeCompiler._source_changes`, `_render_manifest`, staged input usage if needed, and `vault-template/.obsidian/graph.json`. Keep manifest path unchanged.
- [x] Verify: `pytest tests/test_compiler.py tests/e2e/test_personal_loop.py -q`.

### Task 2: Knowledge quality

- [x] RED: Add compiler/job tests for date, UUID, filename and placeholder titles, plus brief/punctuation-only bodies. Assert substantive Chinese and English prose is accepted and historical Vault notes are not revalidated semantically.
- [x] GREEN: Add `quality.validate_proposal_quality(proposal, source)`, invoke it before constructing compiler changes, and surface `KNOWLEDGE_QUALITY_FAILED` via the job boundary. Keep `cite-only` usable for short reason text. Update the prompt and test fixtures.
- [x] Verify: `pytest tests/test_compiler.py tests/test_jobs.py tests/e2e/test_personal_loop.py -q`.

### Task 3: Long sources and published usage

- [x] RED: Extend the fake Hermes subprocess and add adapter tests: multi-chunk coverage, full content including start/end markers, UTF-16 command budget, title/ID merge and relation rewrites, incompatible proposals, no-change, and later-chunk failure. Add an end-to-end atomicity check.
- [x] GREEN: Extend `HermesAdapter.compile(source, context, job_dir)` without changing callers. Use bounded command serialization, scoped context packing, heading/paragraph breaks and capped overlap; return one schema-valid merge. Limit chunk count, retain configured per-call timeout and document the Obsidian whole-job timeout.
- [x] Verify: targeted adapter/E2E tests, independent branch review and full `scripts/verify.ps1` after fixes (139 Worker tests, 36 plugin tests, typecheck and build).

### Review adjustments

- Use a single immutable file snapshot for both normalization and archival; test a source save between acquisition and staging.
- Reject conflicting titles on the same ID. Preserve repetitions within a Markdown body, fold only exact repeated evidence, and label additions by source part.
- Exclude links from prose scoring. Apply a smaller minimum to substantive updates while preserving brief cite-only reasons.
- Keep readable, potentially repeated manifest headings and distinguish them by stable IDs and paths. Graph configuration remains tracked by the template; document the clean-worktree implication.
