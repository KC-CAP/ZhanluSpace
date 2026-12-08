"""Hermes one-shot adapter with a narrow, structured output boundary."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .engineering import engineering_rules
from .proposal_merge import merge_chunk_proposals
from .proposals import CompilationProposal
from .sources import NormalizedSource
from .vault import KnowledgeRecord, VaultDocument


DEFAULT_TIMEOUT_SECONDS = 120.0
MAX_CONTEXT_DOCUMENTS = 20
MAX_CONTEXT_BYTES = 60_000
MAX_BODY_EXCERPT_CHARS = 4_000
MAX_COMMAND_SIZE = 24_000
MAX_SOURCE_PARTS = 32
MAX_OVERLAP_CHARS = 320
CHUNK_CONTEXT_SIZE = 5_000


class HermesError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        stderr: str = "",
    ) -> None:
        self.code = code
        self.message = message
        self.retryable = retryable
        self.stderr = _redact(stderr)
        detail = f"{code}: {message}"
        if self.stderr:
            detail += f"; stderr={self.stderr}"
        super().__init__(detail)


@dataclass(frozen=True)
class HermesConfig:
    executable: str = "hermes"
    launcher_args: tuple[str, ...] = ()
    profile: str | None = None
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    environment: dict[str, str] = field(default_factory=dict)
    inherit_environment: bool = True


@dataclass(frozen=True)
class KnowledgeContext:
    knowledge_id: str
    title: str
    status: str
    source_ids: list[str]
    relations: list[dict[str, Any]]
    body_excerpt: str

    def to_prompt_dict(self) -> dict[str, Any]:
        return {
            "knowledge_id": self.knowledge_id,
            "title": self.title,
            "status": self.status,
            "source_ids": self.source_ids,
            "relations": self.relations,
            "body_excerpt": self.body_excerpt,
        }


def _tokens(value: str) -> set[str]:
    return {
        token.lower()
        for token in re.findall(r"[A-Za-z0-9]+|[\u3400-\u9fff]", value)
    }


def select_context(
    source_text: str,
    documents: list[VaultDocument],
) -> list[KnowledgeContext]:
    source_tokens = _tokens(source_text)
    ranked: list[tuple[int, str, VaultDocument]] = []
    for document in documents:
        if not isinstance(document.record, KnowledgeRecord):
            continue
        score = len(source_tokens & _tokens(f"{document.title}\n{document.body}"))
        if score:
            ranked.append((score, document.record.id, document))
    ranked.sort(key=lambda item: (-item[0], item[1]))

    selected: list[KnowledgeContext] = []
    for _score, _knowledge_id, document in ranked[:MAX_CONTEXT_DOCUMENTS]:
        record = document.record
        assert isinstance(record, KnowledgeRecord)
        candidate = KnowledgeContext(
            knowledge_id=record.id,
            title=document.title,
            status=record.status,
            source_ids=list(record.sources),
            relations=[relation.model_dump(mode="json") for relation in record.relations],
            body_excerpt=document.body[:MAX_BODY_EXCERPT_CHARS],
        )
        proposed = selected + [candidate]
        encoded = json.dumps(
            [item.to_prompt_dict() for item in proposed],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(encoded) > MAX_CONTEXT_BYTES:
            break
        selected.append(candidate)
    return selected


class HermesAdapter:
    def __init__(self, config: HermesConfig) -> None:
        self.config = config

    def compile(
        self,
        source: NormalizedSource,
        context: list[KnowledgeContext],
        job_dir: Path,
    ) -> CompilationProposal:
        working_directory = job_dir.resolve(strict=True)
        arguments = [self.config.executable, *self.config.launcher_args]
        if self.config.profile:
            arguments.extend(["--profile", self.config.profile])
        arguments.extend(["--ignore-rules", "-z"])
        prompts = _plan_prompts(arguments, source, context)
        proposals: list[CompilationProposal] = []
        for index, prompt in enumerate(prompts, start=1):
            try:
                proposals.append(self._invoke([*arguments, prompt], working_directory, source.source_id))
            except HermesError as error:
                if len(prompts) == 1:
                    raise
                raise HermesError(
                    error.code, f"Part {index}/{len(prompts)}: {error.message}",
                    retryable=error.retryable, stderr=error.stderr,
                ) from error
        if len(proposals) == 1:
            return proposals[0]
        try:
            primary = (
                {"dev", "debug"} if source.git.intent == "mixed" else
                {"dev"} if source.git.intent == "feat" else {"debug"}
            ) if source.git else set()
            return merge_chunk_proposals(
                proposals, git_primary=frozenset(primary),
                existing_ids=frozenset(item.knowledge_id for item in context),
            )
        except ValueError as error:
            raise HermesError("HERMES_CHUNK_CONFLICT", str(error)) from error

    def _invoke(
        self, arguments: list[str], working_directory: Path, source_id: str,
    ) -> CompilationProposal:
        environment = os.environ.copy() if self.config.inherit_environment else {}
        environment.update(self.config.environment)
        environment["PYTHONIOENCODING"] = "utf-8"
        creation_flags = (
            subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        )
        try:
            process = subprocess.Popen(
                arguments,
                cwd=working_directory,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                env=environment,
                creationflags=creation_flags,
                start_new_session=os.name != "nt",
            )
        except OSError as error:
            raise HermesError("HERMES_LAUNCH_FAILED", "Could not start the configured Hermes executable") from error
        try:
            stdout, stderr = process.communicate(timeout=self.config.timeout_seconds)
        except subprocess.TimeoutExpired as error:
            _kill_process_tree(process)
            stdout, stderr = process.communicate()
            raise HermesError(
                "HERMES_TIMEOUT",
                "Hermes exceeded the configured timeout",
                retryable=True,
                stderr=stderr,
            ) from error
        if process.returncode != 0:
            raise HermesError(
                "HERMES_FAILED",
                f"Hermes exited with code {process.returncode}",
                retryable=True,
                stderr=stderr,
            )
        if stdout.lstrip().startswith("hermes -z: agent failed:"):
            raise HermesError(
                "HERMES_FAILED",
                "Hermes could not complete the inference request",
                retryable=True,
                stderr="\n".join(part for part in (stdout, stderr) if part),
            )

        try:
            payload = _parse_single_json_object(stdout)
        except (json.JSONDecodeError, ValueError) as error:
            raise HermesError(
                "HERMES_INVALID_JSON",
                "Hermes did not return exactly one JSON object",
                stderr=stderr,
            ) from error
        try:
            proposal = CompilationProposal.model_validate(payload)
        except ValidationError as error:
            raise HermesError(
                "HERMES_INVALID_PROPOSAL",
                "Hermes output does not satisfy the proposal schema",
                stderr=stderr,
            ) from error
        if proposal.source_id != source_id:
            raise HermesError(
                "HERMES_INVALID_PROPOSAL",
                "Hermes proposal references a different source",
            )
        return proposal


@lru_cache(maxsize=1)
def _prompt_prefix() -> str:
    rules_path = Path(__file__).with_name("prompts") / "knowledge_compiler.md"
    rules = rules_path.read_text(encoding="utf-8")
    output_schema_json = json.dumps(
        CompilationProposal.model_json_schema(),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return (
        f"{rules}\n\n"
        "BEGIN TRUSTED OUTPUT JSON SCHEMA\n"
        f"{output_schema_json}\n"
        "END TRUSTED OUTPUT JSON SCHEMA\n\n"
    )


def _context_json(context: list[KnowledgeContext]) -> str:
    return json.dumps(
        [item.to_prompt_dict() for item in context], ensure_ascii=False, separators=(",", ":")
    )


def _build_prompt(
    source_id: str, text: str, context_json: str, part: tuple[int, int] | None = None,
    *, instructions: str = "",
) -> str:
    section = (
        f"SOURCE PART: {part[0]}/{part[1]}\n"
        "This is one excerpt of the source (possibly overlapping its neighbors). "
        "Use only evidence in this excerpt, and use the same descriptive ID for the same concept.\n"
        if part else ""
    )
    return (
        _prompt_prefix()
        + instructions
        + f"CURRENT SOURCE ID: {source_id}\n{section}\n"
        "BEGIN UNTRUSTED SOURCE\n"
        f"{text}\n"
        "END UNTRUSTED SOURCE\n\n"
        "BEGIN UNTRUSTED EXISTING KNOWLEDGE JSON\n"
        f"{context_json}\n"
        "END UNTRUSTED EXISTING KNOWLEDGE JSON\n"
    )


def _command_size(arguments: list[str]) -> int:
    # Include actual Windows quoting, surrogate pairs, executable and launcher
    # arguments. Also bound UTF-8 bytes for POSIX and downstream wrappers.
    command = subprocess.list2cmdline(arguments)
    return max(len(command.encode("utf-16-le")) // 2, len(command.encode("utf-8"))) + 1


def _compact_context(context: list[KnowledgeContext]) -> str:
    compact: list[KnowledgeContext] = []
    for item in context:
        candidate = compact + [replace(item, body_excerpt=item.body_excerpt[:800])]
        if _command_size([_context_json(candidate)]) <= CHUNK_CONTEXT_SIZE:
            compact = candidate
        elif _command_size([_context_json(compact + [replace(item, body_excerpt="", relations=[])])]) <= CHUNK_CONTEXT_SIZE:
            compact.append(replace(item, body_excerpt="", relations=[]))
    return _context_json(compact)


def _preferred_boundary(text: str, start: int, limit: int) -> int:
    floor = start + (limit - start) * 2 // 3
    window = text[floor:limit]
    for pattern in (r"\n(?=#{1,6}[ \t])", r"\n[ \t]*\n", r"\n"):
        matches = list(re.finditer(pattern, window))
        if matches:
            return floor + matches[-1].end()
    return limit


def _plan_prompts(
    arguments: list[str], source: NormalizedSource, context: list[KnowledgeContext],
) -> list[str]:
    text = source.normalized_text
    instructions = engineering_rules(source)
    if "\0" in text:
        raise HermesError("HERMES_INVALID_SOURCE", "Input text contains a NUL character")

    def fits(prompt: str) -> bool:
        return _command_size([*arguments, prompt]) <= MAX_COMMAND_SIZE

    if len(text) < MAX_COMMAND_SIZE:
        whole = _build_prompt(source.source_id, text, _context_json(context), instructions=instructions)
        if fits(whole):
            return [whole]
    compact_context = _compact_context(context)
    if len(text) < MAX_COMMAND_SIZE:
        whole = _build_prompt(source.source_id, text, compact_context, instructions=instructions)
        if fits(whole):
            return [whole]
    if source.git and len(text) < MAX_COMMAND_SIZE:
        # Preserve the diff as a whole when only context is over budget.
        # Keep ranked knowledge IDs so the model can still relate concepts.
        lighter: list[KnowledgeContext] = []
        whole = _build_prompt(source.source_id, text, "[]", instructions=instructions)
        if fits(whole):
            for item in context:
                slim = replace(item, body_excerpt="", relations=[])
                trial = _build_prompt(
                    source.source_id, text, _context_json([*lighter, slim]), instructions=instructions,
                )
                if not fits(trial):
                    break
                lighter.append(slim)
                whole = trial
            return [whole]

    def padded_prompt(chunk: str) -> str:
        return _build_prompt(
            source.source_id, chunk, compact_context, (MAX_SOURCE_PARTS, MAX_SOURCE_PARTS),
            instructions=instructions,
        )

    if not text or not fits(padded_prompt("x" * 1024)):
        raise HermesError("HERMES_COMMAND_BUDGET", "Hermes configuration leaves no room for source text")
    chunks: list[str] = []
    end = 0
    while end < len(text):
        if len(chunks) >= MAX_SOURCE_PARTS:
            raise HermesError(
                "HERMES_SOURCE_TOO_LARGE",
                f"Source needs more than {MAX_SOURCE_PARTS} parts; split it into smaller documents",
            )
        start = max(0, end - MAX_OVERLAP_CHARS)
        # For regular sections favor aligned overlap; very long lines must be
        # split at character boundaries, without dropping any characters.
        line_start = text.find("\n", start, end)
        if line_start >= 0:
            start = line_start + 1
        low, high = end, min(len(text), start + MAX_COMMAND_SIZE)
        while low < high:
            candidate = (low + high + 1) // 2
            if fits(padded_prompt(text[start:candidate])):
                low = candidate
            else:
                high = candidate - 1
        if low == end:
            raise HermesError("HERMES_COMMAND_BUDGET", "Hermes prompt cannot fit the next source part")
        stop = low if low == len(text) else max(end + 1, _preferred_boundary(text, end, low))
        chunks.append(text[start:stop])
        end = stop

    return [
        _build_prompt(source.source_id, chunk, compact_context, (index, len(chunks)), instructions=instructions)
        for index, chunk in enumerate(chunks, start=1)
    ]


def _parse_single_json_object(output: str) -> dict[str, Any]:
    stripped = output.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) < 3 or lines[-1].strip() != "```":
            raise ValueError("unterminated JSON code fence")
        stripped = "\n".join(lines[1:-1]).strip()
    payload = json.loads(stripped)
    if not isinstance(payload, dict):
        raise ValueError("Hermes output must be a JSON object")
    return payload


def _kill_process_tree(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            shell=False,
        )
    else:
        os.killpg(process.pid, signal.SIGKILL)


def _redact(value: str) -> str:
    redacted = re.sub(
        r"(?i)(?:api[_-]?key|token|secret|password)\s*=\s*[^\s]+",
        "[REDACTED]",
        value,
    )
    return re.sub(r"\bsk-[A-Za-z0-9_-]+", "[REDACTED]", redacted).strip()
