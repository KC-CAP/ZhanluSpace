"""End-to-end orchestration for one short-lived knowledge job."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
import json
import re
from typing import Protocol
from pydantic import ValidationError

from . import __version__
from .compiler import ChangeCompiler, CompileError, CompileMetadata
from .git import GitController, GitError
from .git_source import capture_git
from .github import GitHubError, GitHubPullRequests
from .hermes import HermesError, select_context
from .quality import KnowledgeQualityError
from .proposals import CompilationProposal, NoChangeAction
from .protocol import (
    CompletedEvent,
    ConfirmRequest,
    ErrorEvent,
    Event,
    GitInput,
    JobState,
    Request,
    StartRequest,
    StateEvent,
)
from .risk import classify_risk
from .sources import (
    SourceAcquisitionError,
    acquire_file_snapshot,
    acquire_url,
    write_staged_source,
)
from .vault import KNOWLEDGE_ID_PATTERN, KnowledgeRecord, SourceRecord, build_vault_index, parse_vault_text


class HermesCompiler(Protocol):
    def compile(self, source, context, job_dir: Path): ...


class StateTransitionError(Exception):
    pass


_TRANSITIONS: dict[JobState | None, set[JobState]] = {
    None: {"queued"},
    "queued": {"acquiring", "validating", "paused"},
    "acquiring": {"extracting", "paused"},
    "extracting": {"compiling", "paused"},
    "compiling": {"validating", "paused"},
    "validating": {"ready", "committed", "merged", "paused"},
    "committed": {"merged", "paused"},
    "ready": set(),
    "merged": set(),
    "paused": set(),
}


class JobStateMachine:
    def __init__(self) -> None:
        self.state: JobState | None = None

    def transition(self, state: JobState) -> None:
        if state not in _TRANSITIONS[self.state]:
            raise StateTransitionError(f"invalid transition: {self.state} -> {state}")
        self.state = state


def _utc_now() -> datetime:
    return datetime.now(UTC)


class JobRunner:
    def __init__(
        self,
        hermes: HermesCompiler,
        *,
        clock: Callable[[], datetime] = _utc_now,
        git_factory: Callable[[Path], GitController] = GitController,
        hermes_version: str = "unknown",
        hermes_profile: str | None = None,
        github_factory: Callable[[Path], GitHubPullRequests] = GitHubPullRequests,
        expected_ci_merge: tuple[str, str] | None = None,
    ) -> None:
        self.hermes = hermes
        self.clock = clock
        self.git_factory = git_factory
        self.hermes_version = hermes_version
        self.hermes_profile = hermes_profile
        self.github_factory = github_factory
        self.expected_ci_merge = expected_ci_merge

    def handle(
        self,
        request: Request,
        emit: Callable[[Event], None],
    ) -> CompletedEvent | ErrorEvent:
        machine = JobStateMachine()

        def state(value: JobState, message: str) -> None:
            machine.transition(value)
            emit(
                StateEvent(
                    version=1,
                    type="state",
                    job_id=request.job_id,
                    state=value,
                    message=message,
                )
            )

        state("queued", "任务已排队")
        try:
            if isinstance(request, StartRequest):
                return self._start(request, state)
            return self._confirm(request, state)
        except (Exception, KeyboardInterrupt) as error:
            if machine.state not in {"ready", "merged", "paused"}:
                state("paused", "任务已暂停")
            code, message, retryable = _error_details(error)
            return ErrorEvent(
                version=1,
                type="error",
                job_id=request.job_id,
                code=code,
                message=message,
                retryable=retryable,
            )

    def _start(
        self,
        request: StartRequest,
        state: Callable[[JobState, str], None],
    ) -> CompletedEvent:
        vault = Path(request.vault_path)
        git = self.git_factory(vault)
        engineering = request.input.kind == "git"
        team_repo: str | None = None
        if request.mode == "team" and not engineering:
            if not request.team_repository or not re.fullmatch(
                r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", request.team_repository
            ):
                raise GitError("TEAM_REPOSITORY_REQUIRED", "set the GitHub repository as owner/repository")
            team_repo = git.team_preflight(request.team_repository)
        else:
            git.preflight()
        state("acquiring", "正在获取素材")
        if request.input.kind == "file":
            source, original_bytes = acquire_file_snapshot(request.input.value, now=self.clock)
        elif request.input.kind == "url":
            source = acquire_url(str(request.input.value), now=self.clock)
            original_bytes = None
        else:
            git.require_private_runtime(str(request.job_id))
            source = self._capture_git(request.input, vault)
            original_bytes = None
            if (
                request.mode == "team" and source.git and source.git.integrated and source.git.public
                and source.git.context_sha256 is None
            ):
                if not request.team_repository or not re.fullmatch(
                    r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", request.team_repository
                ):
                    raise GitError("TEAM_REPOSITORY_REQUIRED", "set the GitHub repository as owner/repository")
                team_repo = git.team_preflight(request.team_repository)
        if request.input.kind != "git" and request.input.library:
            source = source.model_copy(update={"library": request.input.library})
        state("extracting", "正在规范化素材")
        jobs_root = vault / ".knowledge-runtime" / "jobs"
        jobs_root.mkdir(parents=True, exist_ok=True)
        job_dir = jobs_root / str(request.job_id)
        archived_input = write_staged_source(job_dir, source, original_bytes=original_bytes)

        state("compiling", "正在调用 Hermes 编译知识提案")
        index = build_vault_index(vault)
        context = select_context(source.normalized_text, [
            entry for entry in index.knowledge.values()
            if source.structured or not getattr(entry.record, "library", None)
        ])
        archived = index.sources.get(source.source_id)
        if (
            source.git and archived and isinstance(archived.record, SourceRecord)
            and archived.record.git
            and (
                not source.git.context_sha256
                or source.git.context_sha256 == archived.record.git.context_sha256
            )
            and not request.input.target_id
        ):
            proposal = CompilationProposal(
                schema_version=1, source_id=source.source_id,
                actions=[NoChangeAction(action="no-change", reason="Already captured")],
            )
        else:
            proposal = self.hermes.compile(source, context, job_dir)

        state("validating", "正在生成并校验确定性变更")
        previous = next((
            row for row in _pending_engineering(vault)
            if row["source_id"] == source.source_id
            or (row["repository"], row["reference"]) == (source.git.repository, source.git.reference)
        ), None) if source.git and request.mode != "team" else None
        metadata = CompileMetadata(
            ingest_id=str(request.job_id),
            submitted_by="zhanlu-ci" if self.expected_ci_merge else "local-user",
            hermes_version=self.hermes_version,
            hermes_profile=self.hermes_profile,
            compiler_version=__version__,
            schema_version=1,
            created_at=self.clock(),
        )
        change_set = ChangeCompiler(vault).compile(
            source, proposal, metadata, original_path=archived_input,
            target_id=request.input.target_id if request.input.kind == "git" else None,
            draft_ids=previous.get("knowledge_ids") if previous else None,
        )
        risk = classify_risk(
            change_set,
            extraction_quality=source.extraction_quality,
            validation_ok=True,
        )
        manifest = f"_meta/ingests/{request.job_id}.md"
        if team_repo and engineering and change_set.changes:
            current = self._capture_git(request.input, vault)
            if current.source_id != source.source_id or current.git != source.git:
                raise GitError("GIT_SOURCE_STALE", "source revision or sharing status changed; rerun the import")
        if request.mode == "team" and engineering and not team_repo:
            result = git.describe_preview(change_set)
            if result.outcome == "draft":
                preview = job_dir / "preview.md"
                parts = ["# 本地提案预览（未发布）\n"]
                for change in change_set.changes:
                    body = change.content.decode("utf-8")
                    fence = chr(96) * (1 + max([2, *(len(run) for run in re.findall(chr(96) + "+", body))]))
                    parts.extend([f"## {change.path.as_posix()}", "", fence, body.rstrip(), fence, ""])
                preview.write_text("\n".join(parts), encoding="utf-8", newline="\n")
                manifest = f".knowledge-runtime/jobs/{request.job_id}/preview.md"
                state("ready", "证据的集成状态或共享权限未确认，草稿仅保留在本机")
        else:
            result = (
                git.apply(change_set, risk, auto_merge=False)
                if request.mode == "team"
                else git.apply(change_set, risk)
            )
        pr_url: str | None = None
        if request.mode == "team" and result.outcome == "ready":
            if team_repo is None:
                raise GitError("TEAM_REPOSITORY_UNKNOWN", "could not resolve the GitHub repository")
            try:
                git.push_branch(result.branch)
                pr_url = self.github_factory(vault).create_or_update_pr(
                    result.branch, change_set, repo=team_repo,
                    risk_reasons=tuple(risk.reasons),
                )
            except GitError as error:
                raise GitError(
                    error.code,
                    f"{error}; contribution {result.branch} at {result.head} is preserved locally",
                ) from error
            except GitHubError as error:
                raise GitHubError(
                    error.code,
                    f"{error}; contribution {result.branch} at {result.head} is preserved locally",
                ) from error
        if result.outcome == "ready":
            if source.git and isinstance(request.input, GitInput) and request.mode != "team":
                knowledge_ids = {}
                for change in change_set.changes:
                    if change.path.parts[0] == "knowledge":
                        entry = parse_vault_text(change.content.decode("utf-8"), change.path).record
                        if isinstance(entry, KnowledgeRecord) and entry.library in {"dev", "debug"}:
                            knowledge_ids[entry.library] = entry.id
                (job_dir / "engineering-proposal.json").write_text(
                    json.dumps({
                        "branch": result.branch, "source_id": source.source_id,
                        "repository": source.git.repository, "reference": source.git.reference,
                        "input": request.input.model_dump(exclude={"context"}, mode="json"),
                        "knowledge_ids": knowledge_ids,
                    }), encoding="utf-8",
                )
            state(
                "ready",
                "团队变更已推送并创建 PR" if pr_url else (
                    "团队 Git 草稿仅保留本地；未发布"
                    if request.mode == "team" else "本地草稿等待确认"
                ),
            )
        elif result.outcome == "merged":
            state("committed", "变更已提交")
            state("merged", "低风险变更已合入 main")
        changed_files = [change.path.as_posix() for change in change_set.changes]
        return CompletedEvent.model_validate(
            {
                "version": 1,
                "type": "completed",
                "job_id": str(request.job_id),
                "result": {
                    "outcome": result.outcome,
                    "risk": risk.level,
                    "branch": result.branch,
                    "head": result.head,
                    "changed_files": changed_files,
                    "ingest_manifest": manifest,
                    "risk_reasons": list(risk.reasons),
                    "pr_url": pr_url,
                },
            }
        )

    def _capture_git(self, change: GitInput, vault: Path):
        args = {"expected_merge": self.expected_ci_merge} if self.expected_ci_merge else {}
        return capture_git(change, vault=vault, now=self.clock(), **args)

    def _confirm(
        self,
        request: ConfirmRequest,
        state: Callable[[JobState, str], None],
    ) -> CompletedEvent:
        state("validating", "正在重新校验提案分支")
        if request.mode == "team":
            raise GitError("TEAM_CONFIRM_DISABLED", "team changes must be approved and merged in GitHub")
        vault = Path(request.vault_path)
        proposals = _pending_engineering(vault)
        current = next((row for row in proposals if row["branch"] == request.branch), None)
        if current is not None:
            newest = next(
                row for row in proposals
                if row["source_id"] == current["source_id"]
                or (row["repository"], row["reference"]) == (current["repository"], current["reference"])
            )
            if newest["branch"] != request.branch:
                raise GitError("STALE_ENGINEERING_PROPOSAL", "A newer proposal exists for this change")
            pinned = GitInput.model_validate(current["input"])
            if pinned.value.startswith("https://"):
                fresh = capture_git(pinned, vault=vault, now=self.clock())
                if fresh.source_id != current["source_id"]:
                    raise GitError("STALE_ENGINEERING_PROPOSAL", "The source PR/MR revision changed; import it again")
        result = self.git_factory(vault).confirm(
            request.branch, request.expected_head
        )
        state("merged", "已确认并合入 main")
        return CompletedEvent.model_validate(
            {
                "version": 1,
                "type": "completed",
                "job_id": str(request.job_id),
                "result": {
                    "outcome": result.outcome,
                    "risk": "high",
                    "branch": result.branch,
                    "head": result.head,
                    "changed_files": [],
                    "ingest_manifest": "_meta/ingests/confirmed.md",
                    "risk_reasons": [],
                },
            }
        )


def _pending_engineering(vault: Path) -> list[dict]:
    paths = (vault / ".knowledge-runtime" / "jobs").glob("*/engineering-proposal.json")
    try:
        ordered = sorted(paths, key=lambda path: (path.stat().st_mtime_ns, path.parent.name), reverse=True)
        rows = [json.loads(path.read_text(encoding="utf-8")) for path in ordered]
        for row in rows:
            if not all(isinstance(row[key], str) for key in ("branch", "source_id", "repository", "reference")):
                raise ValueError
            GitInput.model_validate(row["input"])
            identities = row.get("knowledge_ids", {})
            if not isinstance(identities, dict) or any(
                library not in {"dev", "debug"} or not isinstance(key, str) or not KNOWLEDGE_ID_PATTERN.fullmatch(key)
                for library, key in identities.items()
            ):
                raise ValueError
        return rows
    except (OSError, KeyError, TypeError, ValueError, ValidationError) as error:
        raise GitError("ENGINEERING_PROPOSAL_METADATA", "Cannot verify pending Git proposal metadata") from error


def _error_details(error: BaseException) -> tuple[str, str, bool]:
    if isinstance(error, KeyboardInterrupt):
        return "CANCELLED", "job cancelled by parent process", False
    if isinstance(error, (HermesError, SourceAcquisitionError)):
        return error.code, str(error), error.retryable
    if isinstance(error, GitError):
        return error.code, str(error), False
    if isinstance(error, GitHubError):
        return error.code, str(error), False
    if isinstance(error, CompileError):
        return "COMPILE_FAILED", str(error), False
    if isinstance(error, KnowledgeQualityError):
        return "KNOWLEDGE_QUALITY_FAILED", str(error), False
    if isinstance(error, FileExistsError):
        return "JOB_ALREADY_EXISTS", str(error), False
    return "INTERNAL_ERROR", str(error), False
