# Documentation Pathways Implementation Plan

> **For agentic workers:** Use the existing Zhanlu contracts. Do not redeploy the plugin or alter the original import demo as part of this documentation iteration.

**Goal:** Keep the three libraries as the canonical store and give human readers and Agents a second way to navigate by topic, without overstating evidence.

**Approaches:** Folder restructuring would disrupt existing note links and make a multi-library topic hard to place. Automatically linking by keyword would imply relationships unsupported by evidence. Adopt curated Markdown topic pages instead: a page links to a few original notes in reading order and remains separate from the generated index.

- [x] Use the current Skill in a simulated urgent handoff as the baseline. Add evidence-status and non-duplicating navigation rules to the repository Skill, with three distinct document contracts in a companion reference. Retest the same handoff.
- [x] Add an empty topic-navigation example in the Vault template and three populated topic paths in the existing Modeling reading copy. Keep all knowledge and source files unchanged.
- [x] Check Skill schema, agreement with Worker sections, navigation links/anchors and unchanged canonical IDs. No real import, publish or new execution evidence.

Both dry runs treated the historical cache-key issue as a hypothesis and did not claim a passing test. The old Skill gave only a chat-local search suggestion; the revised Skill proposed a reusable section and a homepage link, reused the original notes, and kept navigation separate from a causal relationship. The final local reading copy has three topic anchors and 128 resolvable wikilinks; the knowledge and source trees are unchanged.
