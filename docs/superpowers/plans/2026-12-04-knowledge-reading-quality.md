# Knowledge Reading Quality Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Make the Obsidian vault useful for finding, scanning, and checking technical claims.

**Architecture:** Keep stable knowledge IDs and the three section contracts. Derive new readable filenames and source links deterministically. Build a separate, reversible preview of the existing Modeling vault.

**Constraints:** No third-party theme dependency, no automatic renaming of existing user vaults, no new model calls and no push. Source review means comparison with archived input or the fixed Git diff; it does not imply tests ran.

- [x] Add tests for readable portable filenames, collisions, click-through provenance and task-based indexes. Watch them fail; update the compiler and prompt without altering existing note identities.
- [x] In a separate Modeling copy, migrate the existing 27 paths, rewrite links, and cross-check representative notes and relations against source. Preserve the original.
- [x] Verify link resolution, fixed sections, actual Worker search and full regression. Label notes that have not been source-checked.

Observed: 27 canonical note labels, 115 resolved wikilinks, two source-checked relations, six scoped factual spot-checks, six successful keyword probes, and 176 Worker tests. The migration leaves source blobs and original Vault unchanged. No Modeling tests or live model calls were made.
