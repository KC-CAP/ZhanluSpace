"""Deterministic reading and provenance views for typed knowledge."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import PurePosixPath

from .vault import KnowledgeRecord, SourceRecord, VaultDocument, VaultIndex

READING_START = "<!-- knowledge-reading:start -->"
READING_END = "<!-- knowledge-reading:end -->"
_READING_BLOCK = re.compile(rf"(?ms)^({re.escape(READING_START)}).*?^{re.escape(READING_END)}\n*")
_RESERVED = re.compile(r"(?i)^(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\.|$)")
_LABELS = {"dev": "开发库", "tech-stack": "技术栈库", "debug": "Debug 库"}
_OPENING = {"dev": "摘要", "tech-stack": "定义与别名", "debug": "症状与检索词"}


def readable_path(folder: PurePosixPath, title: str, identity: str, occupied: set[str]) -> PurePosixPath:
    title = unicodedata.normalize("NFKC", title)
    title = "".join(
        " " if char in '<>:"/\\|?*[]#^%{}' or unicodedata.category(char).startswith("C") else char
        for char in title
    )
    stem = re.sub(r"\s+", " ", title).strip(" .")[:48].rstrip(" .")
    if not stem or _RESERVED.match(stem):
        stem = "知识 " + (stem or identity.split(":", 1)[-1][:32])
    path = folder / f"{stem}.md"
    if path.as_posix().casefold() in occupied:
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:8]
        path = folder / f"{stem} · {digest}.md"
        ordinal = 2
        while path.as_posix().casefold() in occupied:
            path = folder / f"{stem} · {digest}-{ordinal}.md"
            ordinal += 1
    return path


def link_label(text: str) -> str:
    return " ".join(text.translate(str.maketrans({"|": "／", "[": "（", "]": "）", "<": "〈", ">": "〉"})).split())


def strip_reading(body: str) -> str:
    return _READING_BLOCK.sub("", body)


def with_reading(body: str, record: KnowledgeRecord, index: VaultIndex) -> str:
    body = strip_reading(body).strip()
    if not record.library:
        return body
    lines = [READING_START, "> [!info] 来源与复核提示",
             f"> {_LABELS[record.library]} · 入库不等于事实复核；变更摘要不是实测结果。"]
    for source_id in record.sources:
        entry = index.sources.get(source_id)
        if not entry or not isinstance(entry.record, SourceRecord):
            continue
        source = entry.record
        label = f"Git {source.git.head[:9]}" if source.git else source.original_name or source.title
        path = entry.relative_path.with_suffix("").as_posix()
        lines.append(f"> - [[{path}|{link_label(label)}]]")
    lines.append(READING_END)
    heading, sep, tail = body.partition("\n")
    block = "\n".join(lines)
    if not sep or not heading.startswith("# "):
        return block + "\n\n" + body
    return f"{heading}\n\n{block}\n\n{tail.lstrip()}"


def preview(document: VaultDocument, library: str) -> str:
    heading = _OPENING[library]
    match = re.search(rf"(?m)^## {heading}\s*\n\s*([^\n]+)", document.body)
    if not match:
        return ""
    summary = match[1].strip()
    if summary in {"未知", "未验证"} or summary.startswith(("#", "<", "```")):
        return ""
    summary = re.sub(r"^[-*]\s+", "", summary).strip()
    summary = re.split(r"(?<=[。；！？])", summary, maxsplit=1)[0]
    summary = link_label(summary.replace("`", "").replace("*", "").replace("\\", ""))
    return summary if len(summary) <= 96 else summary[:95].rstrip() + "…"
