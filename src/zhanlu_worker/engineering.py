"""One fixed document contract for both manual engineering capture paths."""

from __future__ import annotations

import hashlib
import re
from collections import Counter

from .git_source import protect_text
from .proposals import CompilationProposal, CreateAction, ExistingAction, NoChangeAction, ProposedRelation
from .sources import NormalizedSource, SourceAcquisitionError
from .vault import KnowledgeRecord, Library, SourceRecord, VaultIndex


SECTIONS: dict[Library, dict[str, str]] = {
    "dev": {
        "summary": "摘要", "goal": "背景与目标", "design": "设计与取舍",
        "implementation": "实现与影响", "verification": "验证",
        "risk": "风险、回滚与未决", "evidence": "证据与相关知识",
    },
    "tech-stack": {
        "definition": "定义与别名", "principle": "原理与图解", "scope": "适用与不适用",
        "example": "示例", "evidence": "来源与项目案例",
    },
    "debug": {
        "symptom": "症状与检索词", "trigger": "环境与触发条件", "diagnosis": "诊断与证据",
        "cause": "根因", "fix": "修复与回归", "prevention": "防复发与适用边界",
        "evidence": "证据与关联",
    },
}


def engineering_rules(source: NormalizedSource) -> str:
    if not source.structured:
        return ""
    mode = (
        "ENGINEERING CHANGE MODE. The user selected this immutable Git change manually. "
        f"Intent: {source.git.intent}. For a feature use library dev; for a fix or debug use debug; "
        "produce exactly one primary note per applicable library for this change, not one per file. "
        "For mixed use one of each only when independently evidenced. Create a separate tech-stack note only "
        "for substantial independently supported concepts; prefer linking known concepts to duplicating them."
    ) if source.git else (
        f"STRUCTURED MATERIAL MODE. The user selected library {source.library}. "
        "Use only that library. Summarize explicit implementation and verification as such; "
        "a proposal or example in the material is not proof that the change shipped."
    )
    selected = SECTIONS if source.git else {source.library: SECTIONS[source.library]}
    template = "; ".join(f"{library}: {', '.join(fields)}" for library, fields in selected.items())
    return (
        f"\n{mode} Start the main section with the answer in one sentence. Use a short Chinese title "
        "(component or error keyword + outcome), ideally 12–28 characters; keep standard identifiers as written. "
        "Use short paragraphs or bullets, one idea each. State the version or trigger when evidenced. "
        "Cite a repository-relative evidence pointer in inline code (symbol, test name or changed module) when available; "
        "do not emit machine-local absolute paths or infer a test result. "
        "For dev, explain the problem, chosen design, affected components and checks; "
        "only record alternatives, risk or rollback if documented. "
        "For tech-stack, explain the mechanism and scope in your own words with a grounded example. "
        "For debug, distinguish symptoms, trigger, confirmed cause, patch and regression; "
        "a plausible cause inferred from the patch is a hypothesis, not established root cause. "
        "For every create, set library and a sections object, mapping the exact allowed keys below "
        "to standalone Markdown prose, without top-level headings. Set content to a short overview. "
        "For updates to a known engineering note use supplement with sections, citing the current source. "
        "Only supply substantiated sections, omit unknown ones. Never infer developer motives, "
        "an investigation sequence, or a passing test from a patch. "
        "User-supplied Agent summaries explain intent, not proof of execution. "
        "Do not repeat raw code, diffs, identifiers containing secrets, or transcripts. "
        f"Section keys: {template}.\n"
    )


def _error(message: str) -> SourceAcquisitionError:
    return SourceAcquisitionError("ENGINEERING_PROPOSAL_INVALID", message)


def _breaks_section_markup(value: str) -> bool:
    fence = None
    for line in value.splitlines():
        # The same structural markers are used by the deterministic in-place
        # section updater, so they must not appear even in fenced examples.
        if re.match(r"^ {0,3}(?:#{1,2}(?:[ \t]|$)|\[来源：)", line):
            return True
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if fence:
            if (marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence)
                    and not marker[2].strip()):
                fence = None
            continue
        if marker:
            fence = marker[1]
        elif re.match(r"^ {0,3}(?:(?:=+|-+)[ \t]*$|</?[a-zA-Z][a-zA-Z0-9-]*(?:[ \t/>]|$))", line):
            return True
    return fence is not None


def approved_sections(library: Library, sections: dict[str, str] | None) -> dict[str, str]:
    sections = sections or {}
    if set(sections) - SECTIONS[library].keys():
        raise _error("Proposal supplied an unknown section key")
    clean: dict[str, str] = {}
    for key, value in sections.items():
        value = protect_text(value.strip())
        if len(value) > 12_000 or "<!--" in value or _breaks_section_markup(value):
            raise _error("Section contains invalid markup or exceeds the length limit")
        if value and value not in {"未知", "未验证", "证据待补", "Unknown", "Unverified"}:
            clean[key] = value
    return clean


def render_sections(library: Library, sections: dict[str, str]) -> str:
    return "\n\n".join(
        f"## {heading}\n\n{sections.get(key, '未验证' if key == 'verification' else '未知')}"
        for key, heading in SECTIONS[library].items()
    )


def extend_sections(body: str, library: Library, sections: dict[str, str], source_id: str) -> str:
    for key, value in sections.items():
        heading = SECTIONS[library][key]
        match = re.search(
            rf"(?ms)(^## {re.escape(heading)}\n\n)(.*?)(?=\n\n(?:## |"
            r"\[来源：)|\Z)", body,
        )
        if match is None:
            raise _error("Existing document is missing a required section")
        evidence = f"\n\n[来源：" + chr(96) + source_id + chr(96) + "]"
        previous = match[2].rstrip()
        if value in previous:
            continue
        replacement = value + evidence if previous in {"未知", "未验证"} else previous + "\n\n" + value + evidence
        body = body[:match.start(2)] + replacement + body[match.end(2):]
    return body


def prepare_engineering(
    source: NormalizedSource, proposal: CompilationProposal, index: VaultIndex, target_id: str | None,
    draft_ids: dict[str, str] | None = None,
) -> CompilationProposal:
    git = source.git
    if not source.structured:
        return proposal
    allowed = {"tech-stack"} if git else {source.library}
    if git and git.intent in {"feat", "mixed"}:
        allowed.add("dev")
    if git and git.intent in {"fix", "debug", "mixed"}:
        allowed.add("debug")
    same_change = {
        sid for sid, entry in index.sources.items()
        if git and isinstance(entry.record, SourceRecord) and entry.record.git
        and entry.record.git.repository == git.repository
        and entry.record.git.reference == git.reference
    } | {source.source_id}
    aliases: dict[str, str] = {}
    for action in proposal.actions:
        if not isinstance(action, CreateAction):
            continue
        library = action.library
        if library not in allowed:
            raise _error("Create action library does not match selected change intent")
        candidates = [
            item.record.id for item in index.knowledge.values()
            if isinstance(item.record, KnowledgeRecord) and item.record.library == library
            and (
                ((not git or library == "tech-stack") and (
                    item.title.casefold() == action.title.casefold() or item.record.id == action.knowledge_id
                ))
                or (git and library != "tech-stack" and same_change.intersection(item.record.sources))
            )
        ]
        if target_id and library != "tech-stack":
            target = index.knowledge.get(target_id)
            if target and isinstance(target.record, KnowledgeRecord) and target.record.library == library:
                candidates = [target_id]
            elif git.intent != "mixed":
                raise _error("Explicit target does not belong to the selected engineering library")
        if len(candidates) > 1:
            raise _error("Multiple existing notes match the change; select a target explicitly")
        if candidates:
            aliases[action.knowledge_id] = candidates[0]
        elif library != "tech-stack" and draft_ids and library in draft_ids:
            aliases[action.knowledge_id] = draft_ids[library]
        elif git and library != "tech-stack":
            label = action.knowledge_id.split(":", 1)[1]
            suffix = hashlib.sha256(
                f"{git.repository}\n{git.reference}\n{library}".encode("utf-8")
            ).hexdigest()[:10]
            aliases[action.knowledge_id] = f"engineering:{label[:104]}-{suffix}"

    def rewrite(relations: list[ProposedRelation], owner: str) -> list[dict]:
        updated: dict[str, dict] = {}
        for item in relations:
            target = aliases.get(item.target, item.target)
            if owner != target:
                updated.setdefault(target, item.model_dump() | {"target": target})
        return list(updated.values())

    output = []
    for action in proposal.actions:
        if isinstance(action, NoChangeAction):
            output.append(action.model_dump())
            continue
        if isinstance(action, CreateAction):
            library = action.library
            assert library is not None
            sections = approved_sections(library, action.sections)
            if not sections:
                raise _error("Engineering notes need at least one evidenced section")
            key = aliases.get(action.knowledge_id, action.knowledge_id)
            relations = rewrite(action.relations, key)
            if key in index.knowledge:
                existing_record = index.knowledge[key].record
                if not isinstance(existing_record, KnowledgeRecord) or existing_record.library != library:
                    raise _error("Selected target is not in the intended engineering library")
                output.append({
                    "action": "supplement", "target_id": key, "content": "\n\n".join(sections.values()),
                    "citations": action.citations, "relations": relations,
                    "confidence": action.confidence, "sections": sections,
                })
            else:
                output.append(action.model_dump() | {
                    "knowledge_id": key, "status": "draft", "content": render_sections(library, sections),
                    "sections": sections, "relations": relations, "title": protect_text(action.title),
                })
        elif isinstance(action, ExistingAction) and action.action in {"supplement", "cite-only"}:
            entry = index.knowledge.get(action.target_id)
            if not entry or not isinstance(entry.record, KnowledgeRecord) or entry.record.library not in allowed:
                raise _error("Update target is not in the intended engineering library")
            if target_id and entry.record.library != "tech-stack" and action.target_id != target_id:
                raise _error("Update does not match the requested target")
            if git and entry.record.library != "tech-stack" and (
                action.target_id != target_id and not same_change.intersection(entry.record.sources)
            ):
                raise _error("An existing feature or Debug note must be selected or belong to the same change")
            sections = approved_sections(entry.record.library, action.sections)
            if action.action == "supplement" and not sections:
                raise _error("Supplement requires evidenced sections")
            output.append(action.model_dump() | {
                "content": "\n\n".join(sections.values()) or "引用当前变更，未提供新的正文证据。",
                "sections": sections, "relations": rewrite(action.relations, action.target_id),
            })
        else:
            raise _error("Engineering import must not automatically supersede or contradict a note")
    if git and not isinstance(proposal.actions[0], NoChangeAction):
        primary: Counter[str] = Counter()
        for item in output:
            library = item.get("library")
            if library is None:
                record = index.knowledge[item["target_id"]].record
                library = record.library if isinstance(record, KnowledgeRecord) else None
            if library in {"dev", "debug"}:
                primary[library] += 1
        expected = (
            {"dev": 1, "debug": 1} if git.intent == "mixed" else
            {"dev": 1} if git.intent == "feat" else {"debug": 1}
        )
        if dict(primary) != expected:
            raise _error("Use one primary note per change intent, or return no-change")
    try:
        return CompilationProposal.model_validate(proposal.model_dump() | {"actions": output})
    except ValueError as error:
        raise _error("Multiple proposal actions target the same note or refer to invalid evidence") from error
