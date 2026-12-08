---
name: zhanlu-knowledge
description: Use when a developer asks to import a selected PR, MR, or commit into ZhanluSpace, find Zhanlu engineering notes, or write, review, or organize its development, technical concept, and Debug documentation.
---

# Zhanlu Knowledge

For Git import and lookup, use the installed local `zhanlu-worker` CLI. Ask only for locations required by the requested operation if they are ambiguous: lookup needs the Vault, Git import also needs the source repository. Do not install software, inspect session history, add a hook, or run the importer merely because a code commit was made.

Choose the requested mode: read, edit documentation/navigation, or explicitly import a change. Reading or preparing an editorial draft is not authorization to import, publish, or submit a team PR.

## Import

1. Identify the user-selected GitHub PR, GitLab MR, full commit SHA, or full `BASE..HEAD` range and the corresponding full head SHA.
2. If the user wants Agent context, preview only a short summary from the current task: intent, relevant tradeoff, observed verification and unknowns. Exclude credentials, raw logs and transcript. If asked to preview first, wait before invoking the worker.
3. Serialize an input object with `repository_path`, `head`, and `summary` to UTF-8 standard input. Pass all paths and references as arguments, not as shell code:

```text
zhanlu-worker git-import --vault VAULT_ROOT --repo SOURCE_ROOT --ref SELECTED_CHANGE --context-stdin
```

Without an approved summary, omit `--context-stdin` and send no context. Use `--intent feat|fix|debug|mixed` only when explicitly selected or agreed. Use `--target-id` if the developer specified an existing feature or Debug note. Add `--team-repository OWNER/REPOSITORY` only if asked to submit to the configured team destination; a preview request is not authorization to do that.

Report the worker's terminal event. For `ready`, point to the diff or PR; for `draft`, give the local preview path without suggesting a push. Never confirm a generated proposal on the developer's behalf as part of this capture.

## Read and hand off existing knowledge

Use `zhanlu-worker search --vault VAULT_ROOT --query QUERY` (optionally `--library dev|tech-stack|debug`), then `zhanlu-worker get --vault VAULT_ROOT --id ID`. Search exact component names, symptoms, or error tokens first. The Worker reads committed local `main`: that identifies the visible revision, not technical review or a passing test.

Give the reader four things: **conclusion or hypothesis → applicable version/environment → note ID and source → next check**. Use a resolvable note link when available; otherwise give the exact title, without fabricating an ID. An earlier workaround is not proof that the current incident has the same cause.

## Write, review, or organize documents

Read [documentation.md](references/documentation.md) for the three document contracts, evidence language, and reusable navigation. Search for an existing note before drafting; prefer updating it with new evidence over duplicating it. Treat generated indexes, provenance blocks, and rendered relation blocks as build outputs.

For a reusable onboarding or cross-library entry, identify or propose a route in `_meta/专题导航.md` and reuse existing links. If the task is read-only or the Vault is unknown, return the proposed route instead of writing. Do not add graph relations based solely on co-location or shared words.
