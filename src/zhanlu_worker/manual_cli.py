"""Human/Agent adapter for explicit imports and read-only lookup."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path, PurePosixPath
from typing import TextIO
from uuid import uuid4

from .git_source import _git
from .reading import strip_reading
from .sources import SourceAcquisitionError
from .vault import (
    KNOWLEDGE_ID_PATTERN, RELATION_END, RELATION_START, SOURCE_ID_PATTERN, KnowledgeRecord,
    SourceRecord, VaultDocument, VaultFormatError, parse_vault_text,
)

_RELATION_BLOCK = re.compile(rf"(?ms)^{re.escape(RELATION_START)}.*?^{re.escape(RELATION_END)}$")
_SOURCE_LINE = re.compile(r"^\[来源：`source:sha256:[0-9a-f]{64}`\]$")
_HEADING = re.compile(r"^ {0,3}#{1,6}\s+(.+?)\s*$")
_FULL_WIDTH_ASCII = str.maketrans({**{code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}, 0x3000: 32})
_IDENTIFIER = re.compile(r"[a-z0-9_][a-z0-9_.-]*")


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="zhanlu-worker")
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("git-import", help="manually generate knowledge from a Git revision")
    ingest.add_argument("--vault", required=True)
    ingest.add_argument("--repo", required=True)
    ingest.add_argument("--ref", required=True)
    ingest.add_argument("--intent", choices=("feat", "fix", "debug", "mixed"))
    ingest.add_argument("--target-id")
    ingest.add_argument("--team-repository", help="destination team Vault: owner/repository")
    ingest.add_argument("--context-stdin", action="store_true", help="read a selected Agent summary as JSON")
    confirm = commands.add_parser("confirm", help="confirm an exact personal proposal")
    confirm.add_argument("--vault", required=True)
    confirm.add_argument("--branch", required=True)
    confirm.add_argument("--head", required=True)
    search = commands.add_parser("search", help="search committed knowledge on local main")
    search.add_argument("--vault", required=True)
    search.add_argument("--query", required=True)
    search.add_argument("--library", choices=("dev", "tech-stack", "debug", "legacy"))
    search.add_argument("--limit", type=int, choices=range(1, 51), default=10, metavar="1-50")
    search.add_argument("--format", choices=("json", "text"), default="json")
    get = commands.add_parser("get", help="read a committed knowledge note by ID")
    get.add_argument("--vault", required=True)
    get.add_argument("--id", required=True)
    get.add_argument("--with-sources", action="store_true", help="resolve source metadata at the same commit")
    return parser


def request_line(args: argparse.Namespace, stdin: TextIO) -> str:
    request: dict = {"version": 1, "job_id": str(uuid4()), "vault_path": str(Path(args.vault).resolve())}
    if args.command == "confirm":
        request.update(type="confirm", branch=args.branch, expected_head=args.head)
    else:
        source = {
            "kind": "git", "value": args.ref, "repository_path": str(Path(args.repo).resolve()),
        }
        if args.intent:
            source["intent"] = args.intent
        if args.target_id:
            source["target_id"] = args.target_id
        if args.context_stdin:
            try:
                context = stdin.read(65_537)
                if len(context) > 65_536:
                    raise ValueError
                selection = json.loads(context)
                if not isinstance(selection, dict):
                    raise ValueError
                source["context"] = selection
            except ValueError as error:
                raise SourceAcquisitionError("GIT_CONTEXT_INVALID", "Provide one Agent context object as JSON") from error
        request.update(type="start", input=source)
        if args.team_repository:
            request.update(mode="team", team_repository=args.team_repository)
    return json.dumps(request) + "\n"


def _match_excerpt(text: str, words: list[str]) -> str:
    text = " ".join(text.split())
    if len(text) <= 300:
        return text
    # Center the excerpt on the first matched term, even if it occurs late.
    folded = _lookup_text(text)
    position = min((i for word in words if (i := folded.find(word)) >= 0), default=0)
    if len(folded) != len(text):
        # Case folding may expand characters such as ß.
        for i, char in enumerate(text):
            width = len(_lookup_text(char))
            if position < width:
                position = i
                break
            position -= width
    start = max(0, position - 55)
    end = start + 298
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def _lookup_text(value: str) -> str:
    return value.translate(_FULL_WIDTH_ASCII).casefold()


def _bounded_title_hits(title: str, words: list[str]) -> int:
    return sum(
        bool(re.search(rf"(?<![a-z0-9_]){re.escape(word)}(?![a-z0-9_])", title))
        for word in words if _IDENTIFIER.fullmatch(word)
    )


def _search_hit(
    doc: VaultDocument, note_id: str, words: list[str],
) -> tuple[tuple[int, ...], dict] | None:
    title = " ".join(_lookup_text(doc.title).split())
    body = _RELATION_BLOCK.sub("", strip_reading(doc.body.replace("\r\n", "\n")))
    section = None
    lines: list[tuple[str | None, str, bool]] = []
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith("<!--") or _SOURCE_LINE.fullmatch(line):
            continue
        heading = _HEADING.match(raw)
        if heading:
            section = heading[1] if not raw.lstrip().startswith("# ") else None
            if section is None:
                continue
        lines.append((section, line, heading is not None))
    prose = _lookup_text("\n".join(text for _, text, _ in lines))
    if not all(term in title or term in prose or term in note_id for term in words):
        return None
    phrase = " ".join(words)
    title_hits = sum(term in title for term in words)
    best = (0, 0, 0)
    matched_section = None
    matched_text = ""
    for label, line, heading in lines:
        value = _lookup_text(line)
        count = sum(term in value for term in words)
        if not count:
            continue
        score = (int(phrase in value), count, int(not heading))
        if score > best:
            best, matched_section, matched_text = score, label, line
    kind = "title" if title_hits == len(words) else "body" if matched_text else "id"
    # Prefer the line that actually matched even when the title also matched.
    excerpt = _match_excerpt(matched_text or doc.title, words)
    score = (int(title == phrase), _bounded_title_hits(title, words), int(phrase in title), title_hits, *best)
    return score, {"excerpt": excerpt, "match": {"kind": kind, "section": matched_section}}


def _grep_paths(
    vault: Path, head: str, scope: str, words: list[str], *, all_match: bool, suffix: str,
    width_aware: bool = False,
) -> list[PurePosixPath]:
    if not words:
        return []
    flags = ("--all-match",) if all_match else ()
    query = [arg for word in words for arg in ("-e", _width_pattern(word) if width_aware else word)]
    matcher = "-E" if width_aware else "-F"
    hits = _git(vault, "grep", "-l", "-z", "-i", matcher, *flags, *query, head, "--", scope,
                ok=(0, 1), cap=1_000_000)
    return [PurePosixPath(item.removeprefix(f"{head}:")) for item in hits.split("\0")
            if item.startswith(f"{head}:{scope}/") and item.endswith(suffix)]


def _width_pattern(word: str) -> str:
    """Build an ERE from literal characters with only ASCII width alternatives."""
    parts = []
    for char in word:
        literal = "\\" + char if char in "\\.^$*+?{}[]|()" else char
        if 0x21 <= ord(char) <= 0x7E:
            wide = {chr(ord(variant) + 0xFEE0) for variant in (char, char.upper())}
            parts.append("(" + "|".join([literal, *sorted(wide)]) + ")")
        else:
            parts.append(literal)
    return "".join(parts)


def _source_details(vault: Path, head: str, source_ids: list[str]) -> list[dict]:
    distinct = list(dict.fromkeys(source_ids))
    if len(distinct) > 64:
        raise SourceAcquisitionError("KNOWLEDGE_LOOKUP_LIMIT", "At most 64 sources can be resolved per note")
    selected = [item for item in distinct if SOURCE_ID_PATTERN.fullmatch(item)]
    indexed: dict[str, list[dict]] = {item: [] for item in selected}
    # Inspect the versioned records, not grep matches: an ID can be written
    # with YAML quoting/escapes, but still decode to the same ID.
    listed = _git(vault, "ls-tree", "-r", "-z", "--name-only", head, "--", "sources", cap=1_000_000)
    paths = [PurePosixPath(item) for item in listed.split("\0")
             if item.startswith("sources/") and item.endswith("/source.md")]
    if len(paths) > 512:
        raise SourceAcquisitionError("KNOWLEDGE_LOOKUP_LIMIT", "At most 512 source records can be checked in one snapshot")
    has_unreadable = False
    for path in paths:
        try:
            raw = _git(vault, "show", f"{head}:{path.as_posix()}", cap=1_000_000)
            record = parse_vault_text(raw, path).record
        except (VaultFormatError, ValueError):
            # Incomplete indexing cannot establish that a displayed match
            # is unique. Do not offer a citation path in this case.
            has_unreadable = True
            continue
        except SourceAcquisitionError as error:
            if error.code != "GIT_EVIDENCE_TOO_LARGE":
                raise
            has_unreadable = True
            continue
        if not isinstance(record, SourceRecord) or record.id not in indexed:
            continue
        fields = {"resolution": "resolved", "kind": record.kind, "path": path.as_posix(), "title": record.title}
        if record.git:
            fields["git"] = {"head": record.git.head, "base": record.git.base, "reference": record.git.reference}
        if record.source_url is not None:
            fields["url"] = str(record.source_url)
        indexed[record.id].append(fields)
    results = []
    for item in distinct:
        options = indexed.get(item, [])
        if len(options) > 1:
            fields = {"resolution": "ambiguous"}
        elif has_unreadable:
            fields = {"resolution": "unreadable", "reason": "incomplete_source_index"}
        else:
            fields = options[0] if options else {"resolution": "missing"}
        results.append({"id": item} | fields)
    return results


def format_search_text(result: dict) -> str:
    def clean(value: str | None) -> str:
        return "".join(char if char.isprintable() else " " for char in value or "")

    lines = [f"本地 main · {result['head'][:12]} · 已入库不等于事实复核"]
    for position, item in enumerate(result["results"], start=1):
        section = clean(item["match"]["section"])
        lines.extend([
            "",
            f"{position}. {clean(item['title'])} [{item['library']} / {item['status']}]",
            f"   {item['id']} · {clean(item['path'])}",
            f"   {section + '：' if section else ''}{clean(item['excerpt'])}",
        ])
    if not result["results"]:
        lines.extend(["", "未找到匹配笔记；可尝试错误关键词、模块名，或去掉分库限制。"])
    return "\n".join(lines)


def read_reviewed(args: argparse.Namespace) -> dict:
    vault = Path(args.vault).resolve(strict=True)
    if Path(_git(vault, "rev-parse", "--show-toplevel").strip()).resolve() != vault:
        raise SourceAcquisitionError("GIT_SOURCE_REPOSITORY", "Choose the knowledge Vault repository root")
    head = _git(vault, "rev-parse", "--verify", "refs/heads/main").strip()
    terms = _lookup_text(args.query).split() if args.command == "search" else []
    if args.command == "search":
        if not terms:
            return {"head": head, "results": []}
        if len(args.query) > 512 or len(terms) > 12:
            raise SourceAcquisitionError("KNOWLEDGE_LOOKUP_LIMIT", "Use up to 12 searchable terms")
        query = terms
    else:
        if not KNOWLEDGE_ID_PATTERN.fullmatch(args.id):
            raise SourceAcquisitionError("KNOWLEDGE_LOOKUP_ID", "Provide a valid stable knowledge ID")
        query = [args.id]
    scope = f"knowledge/{args.library}" if (
        args.command == "search" and args.library not in {None, "legacy"}
    ) else "knowledge"
    paths = _grep_paths(
        vault, head, scope, query, all_match=True, suffix=".md", width_aware=args.command == "search",
    )
    if len(paths) > 2_000:
        raise SourceAcquisitionError("KNOWLEDGE_LOOKUP_LIMIT", "This Vault exceeds the local lookup limit of 2000 notes")

    results: list[tuple[tuple[int, ...], dict]] = []
    for path in sorted(paths):
        if args.command == "search" and args.library not in {None, "legacy"} and path.parts[1] != args.library:
            continue
        try:
            document = parse_vault_text(
                _git(vault, "show", f"{head}:{path.as_posix()}", cap=1_000_000), path
            )
        except VaultFormatError:
            continue
        except SourceAcquisitionError as error:
            if args.command == "search" and error.code == "GIT_EVIDENCE_TOO_LARGE":
                continue
            raise
        record = document.record
        if not isinstance(record, KnowledgeRecord) or record.status == "archived":
            continue
        entry = {
            "id": record.id, "title": document.title, "status": record.status,
            "library": record.library or "legacy", "template": record.template,
            "path": path.as_posix(), "sources": record.sources,
            "relations": [relation.model_dump(mode="json") for relation in record.relations],
        }
        if args.command == "get" and record.id == args.id:
            if getattr(args, "with_sources", False):
                entry["source_details"] = _source_details(vault, head, record.sources)
            return {"head": head, "document": entry | {"body": document.body.strip()}}
        if args.command == "search" and (args.library is None or args.library == entry["library"]):
            hit = _search_hit(document, record.id, terms)
            if hit:
                score, fields = hit
                results.append((score, entry | fields))
    if args.command == "get":
        return {"head": head, "document": None}
    results.sort(key=lambda row: (tuple(-value for value in row[0]), row[1]["id"]))
    return {"head": head, "results": [entry for _, entry in results[:args.limit]]}
