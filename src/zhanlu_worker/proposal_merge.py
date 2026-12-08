"""Combine separately validated proposals without guessing through conflicts."""

from __future__ import annotations

import unicodedata

from .proposals import (
    CompilationProposal, CreateAction, ExistingAction, NoChangeAction,
    ProposedRelation, SupersedeAction,
)
from .vault import Library

_Mutation = CreateAction | ExistingAction | SupersedeAction


def _output_id(action: _Mutation) -> str:
    if isinstance(action, CreateAction):
        return action.knowledge_id
    if isinstance(action, SupersedeAction):
        return action.replacement_id
    return action.target_id


def _aliases(actions: list[_Mutation]) -> dict[str, str]:
    title_ids: dict[tuple[Library | None, str], str] = {}
    id_titles: dict[str, tuple[Library | None, str]] = {}
    aliases: dict[str, str] = {}
    for action in actions:
        if isinstance(action, ExistingAction):
            continue
        output_id = _output_id(action)
        title = " ".join(unicodedata.normalize("NFKC", action.title).casefold().split())
        key = (action.library if isinstance(action, CreateAction) else None, title)
        if id_titles.setdefault(output_id, key) != key:
            raise ValueError("segments assign different libraries or titles to the same knowledge ID")
        aliases[output_id] = title_ids.setdefault(key, output_id)
    return aliases


def _rewrite(action: _Mutation, aliases: dict[str, str]) -> _Mutation:
    output_id = _output_id(action)
    canonical = aliases.get(output_id, output_id) if not isinstance(action, ExistingAction) else output_id
    relations = []
    for relation in action.relations:
        target = aliases.get(relation.target, relation.target)
        if target == canonical and relation.target != output_id:
            continue  # Two previously separate aliases now refer to the same note.
        relations.append(relation.model_copy(update={"target": target}))
    updates: dict[str, object] = {"relations": _combine_relations([], relations)}
    if isinstance(action, CreateAction):
        updates["knowledge_id"] = canonical
    elif isinstance(action, SupersedeAction):
        updates["replacement_id"] = canonical
    return action.model_copy(update=updates)


def _combine_relations(
    first: list[ProposedRelation], second: list[ProposedRelation],
) -> list[ProposedRelation]:
    combined: dict[str, ProposedRelation] = {}
    for relation in [*first, *second]:
        previous = combined.get(relation.target)
        if previous is not None and previous.type != relation.type:
            raise ValueError("segments disagree on a knowledge relation")
        if previous is None or relation.confidence > previous.confidence:
            combined[relation.target] = relation
    return list(combined.values())


def _extend_content(first: str, second: str, part: int) -> str:
    left, right = first.strip(), second.strip()
    if f"\n\n{right}\n\n" in f"\n\n{left}\n\n":
        return left
    # Only remove an exact repeated body prefix, never paragraphs within a
    # section; identical text can have distinct meaning under other headings.
    if right.startswith(left + "\n\n"):
        right = right[len(left):].lstrip()
    return f"{left}\n\n### 素材第 {part} 段补充\n\n{right}"


def _combine(first: _Mutation, second: _Mutation, part: int) -> _Mutation:
    # Reject incompatible operations or metadata. Keep both bodies rather than
    # choosing a winner when independent chunks add different evidence.
    excluded = {"confidence", "content", "citations", "relations", "title", "sections"}
    if first.model_dump(exclude=excluded) != second.model_dump(exclude=excluded):
        raise ValueError("segments disagree on the action for a knowledge item")
    change = {
        "confidence": min(first.confidence, second.confidence),
        "content": _extend_content(first.content, second.content, part),
        "citations": list(dict.fromkeys([*first.citations, *second.citations])),
        "relations": _combine_relations(first.relations, second.relations),
    }
    if hasattr(first, "sections") and (first.sections or second.sections):
        sections = dict(first.sections or {})
        for key, value in (second.sections or {}).items():
            sections[key] = _extend_content(sections[key], value, part) if key in sections else value
        change["sections"] = sections
    return first.model_copy(update=change)


def _group_git_creates(
    parts: list[tuple[int, _Mutation]], primary: frozenset[Library],
) -> tuple[list[tuple[int, _Mutation]], dict[str, str]]:
    chosen: dict[Library, CreateAction] = {}
    seen: set[tuple[int, Library]] = set()
    scopes: dict[str, Library | None] = {}
    aliases: dict[str, str] = {}
    output: list[tuple[int, _Mutation]] = []
    for part, action in parts:
        if not isinstance(action, CreateAction):
            output.append((part, action))
            continue
        if scopes.setdefault(action.knowledge_id, action.library) != action.library:
            raise ValueError("segments assign the same ID to different libraries")
        library = action.library
        if library is not None and library in primary:
            if (part, library) in seen:
                raise ValueError("a Git segment proposed multiple primary notes for one library")
            seen.add((part, library))
            first = chosen.setdefault(library, action)
            aliases[action.knowledge_id] = first.knowledge_id
            action = action.model_copy(update={
                "knowledge_id": first.knowledge_id, "title": first.title,
                "knowledge_type": first.knowledge_type, "status": first.status,
            })
        output.append((part, action))
    return output, aliases


def merge_chunk_proposals(
    proposals: list[CompilationProposal], *, git_primary: frozenset[Library] = frozenset(),
    existing_ids: frozenset[str] = frozenset(),
) -> CompilationProposal:
    parts = [
        (part, action)
        for part, proposal in enumerate(proposals, start=1)
        for action in proposal.actions
        if not isinstance(action, NoChangeAction)
    ]
    if not parts:
        return proposals[0]
    git_aliases: dict[str, str] = {}
    if git_primary:
        parts, git_aliases = _group_git_creates(parts, git_primary)
    aliases = _aliases([action for _, action in parts])
    aliases.update({original: aliases.get(canonical, canonical) for original, canonical in git_aliases.items()})
    if any(before != after and before in existing_ids for before, after in aliases.items()):
        raise ValueError("segments tried to alias an existing note to a different ID")
    merged: dict[str, _Mutation] = {}
    for part, action in parts:
        action = _rewrite(action, aliases)
        key = _output_id(action)
        merged[key] = _combine(merged[key], action, part) if key in merged else action

    superseded: set[str] = set()
    for action in merged.values():
        if isinstance(action, SupersedeAction):
            if action.target_id in superseded or action.target_id in merged:
                raise ValueError("segments propose overlapping replacement actions")
            superseded.add(action.target_id)

    return CompilationProposal.model_validate({
        "schema_version": 1,
        "source_id": proposals[0].source_id,
        "actions": [action.model_dump() for action in merged.values()],
    })
