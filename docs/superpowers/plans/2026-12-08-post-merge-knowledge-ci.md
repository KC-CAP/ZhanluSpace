# Post-Merge Knowledge CI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax.

**Goal:** Prepare default-off post-merge knowledge extraction without enabling remote automation.

**Architecture:** A dedicated CI adapter filters provider events, verifies forge metadata and Git ancestry, and then delegates to the existing engineering import and teams publishing code. CI templates and an operator runbook are delivered separately.

**Tech Stack:** Python 3.11+, pytest, Git, gh, glab, GitHub Actions, GitLab CI, GitCode AtomGit Actions.

**Spec:** [post-merge design](../specs/2026-12-08-post-merge-knowledge-ci-design.md)

## Global Constraints

Opt-in only; true merges only; public eligible evidence only; draft knowledge PR; no changes to remote settings; existing manual flow remains unchanged.

## Review Focus

Disabled or non-merge input must short-circuit; an unrelated GitLab direct push must not publish; a forged or stale merge SHA must fail closed; repeated runs and interrupted publishing must not duplicate a PR; live secrets and unreviewed source execution must not be required for tests.

## Task 1: CI runner and verified publishing

- [ ] Write and run failing tests in `tests/test_ci_merge.py` for event selection, GitLab association, verified integration and safe retry, then implement `zhanlu_worker.ci_merge` and the small Git/JobRunner/GitHub extensions.
- [ ] Verify test fixture uses real temporary Git repositories and a fake forge/model boundary. Check no movement of knowledge main when creating a knowledge draft.

## Task 2: Deliver default-off templates and runbook

- [ ] Add tests for template trigger and publisher invocation contracts; add GitHub/GitLab/GitCode templates under `integrations/ci/` and link the runbook from README/requirements.
- [ ] Run the entire Python suite and diff checks; leave remote state unchanged.
