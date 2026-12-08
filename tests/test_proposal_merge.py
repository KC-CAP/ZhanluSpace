from __future__ import annotations

import pytest

from zhanlu_worker.proposal_merge import merge_chunk_proposals
from zhanlu_worker.proposals import CompilationProposal

SOURCE = "source:sha256:" + "a" * 64


def _part(knowledge_id: str, library: str, *, target: str | None = None) -> CompilationProposal:
    return CompilationProposal.model_validate({
        "schema_version": 1, "source_id": SOURCE, "actions": [{
            "action": "create", "knowledge_id": knowledge_id, "title": "Phase report",
            "knowledge_type": "topic", "status": "draft", "confidence": 0.9,
            "content": "A note about how the report presents timing.",
            "citations": [SOURCE], "library": library, "relations": ([{
                "type": "affected_feature", "target": target, "evidence": SOURCE, "confidence": 0.8,
            }] if target else []),
        }],
    })


def test_same_title_does_not_combine_different_library_notes() -> None:
    parts = [_part("topic:feature-report", "dev"), _part("topic:debug-report", "debug")]
    result = merge_chunk_proposals(parts, git_primary=frozenset({"dev", "debug"}))
    assert {a.knowledge_id for a in result.actions} == {"topic:feature-report", "topic:debug-report"}


def test_primary_merge_must_not_alias_an_existing_target_to_a_new_note() -> None:
    existing = "engineering:known-feature"
    parts = [_part("topic:new-feature", "dev", target=existing), _part(existing, "dev")]
    with pytest.raises(ValueError, match="existing note"):
        merge_chunk_proposals(parts, git_primary=frozenset({"dev"}), existing_ids=frozenset({existing}))
