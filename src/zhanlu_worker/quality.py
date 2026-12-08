"""Deterministic readability checks for new model output, not historical notes."""

from __future__ import annotations

import re
import unicodedata
from pathlib import PurePath

from .proposals import CompilationProposal, CreateAction, NoChangeAction, SupersedeAction
from .sources import NormalizedSource


class KnowledgeQualityError(ValueError):
    pass


_DATE_PREFIX = re.compile(r"^(?:19|20)\d{2}(?:[-/._年]\d{1,2}[-/._月]\d{1,2}日?|\d{4})(?!\d)")
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_FILE_SUFFIX = re.compile(r"\.(?:md|markdown|txt|html?|pdf|docx?|pptx?|xlsx?)$")
_GENERIC_TITLE = {
    "source", "original", "untitled", "document", "notes", "summary", "overview", "readme",
    "原文", "来源", "素材", "无标题", "笔记", "知识点", "总结", "概述",
}
_PLACEHOLDER_BODY = {"todo", "tbd", "na", "none", "暂无内容", "待补充", "见原文", "seesource"}


def _normalized(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold().strip()


def _bad_label(title: str, source: NormalizedSource | None = None) -> bool:
    normalized = _normalized(title).strip("#*_ \x60")
    words = re.sub(r"[-_\s]+", " ", normalized)
    source_stem = _normalized(PurePath(source.original_name or "").stem) if source else ""
    return (
        len(title.splitlines()) != 1
        or not any(char.isalpha() for char in normalized)
        or words in _GENERIC_TITLE
        or bool(_UUID.fullmatch(normalized))
        or bool(_DATE_PREFIX.match(normalized))
        or bool(_FILE_SUFFIX.search(normalized))
        or (
            normalized == source_stem
            and bool(re.fullmatch(r"[a-z0-9_-]+", normalized))
        )
    )


def _prose_letters(content: str) -> list[str]:
    prose = re.sub(r"(?ms)^[ \t]*(?:\x60{3}|~~~).*?(?:^[ \t]*(?:\x60{3}|~~~)[ \t]*$|\Z)", "", content)
    prose = re.sub(r"(?m)^[ \t]*#{1,6}(?:[ \t].*)?$", "", prose)
    prose = re.sub(r"!?\[\[[^\]\n]*\]\]|!?\[[^\]\n]*\]\([^)\n]*\)|https?://\S+", "", prose)
    return [char for char in _normalized(prose) if char.isalpha()]


def validate_proposal_quality(proposal: CompilationProposal, source: NormalizedSource) -> None:
    for position, action in enumerate(proposal.actions, start=1):
        if isinstance(action, NoChangeAction):
            continue
        new_note = isinstance(action, (CreateAction, SupersedeAction))
        if isinstance(action, (CreateAction, SupersedeAction)):
            if _bad_label(action.title, source):
                raise KnowledgeQualityError(
                    f"knowledge quality: action {position} title must describe a concept or conclusion"
                )
            output_id = action.knowledge_id if isinstance(action, CreateAction) else action.replacement_id
            if _bad_label(output_id.split(":", 1)[1]):
                raise KnowledgeQualityError(
                    f"knowledge quality: action {position} knowledge ID needs a descriptive slug"
                )
        text = (
            "\n\n".join(action.sections.values())
            if source.structured and getattr(action, "sections", None) else action.content
        )
        letters = _prose_letters(text)
        if not letters or "".join(letters) in _PLACEHOLDER_BODY:
            raise KnowledgeQualityError(
                f"knowledge quality: action {position} content cannot be blank or a placeholder"
            )
        # Chinese and other wide scripts carry more information per character.
        weight = sum(2 if unicodedata.east_asian_width(char) in {"W", "F"} else 1 for char in letters)
        minimum, diversity = (48, 8) if new_note else (20, 5)
        if action.action != "cite-only" and (weight < minimum or len(set(letters)) < diversity):
            raise KnowledgeQualityError(
                f"knowledge quality: action {position} content must explain the knowledge in standalone prose"
            )
