"""Default-off CI adapter. Read merged source evidence; publish only a Vault draft PR."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote
from uuid import NAMESPACE_URL, UUID, uuid5

from .__main__ import build_runner
from .git import GitController, GitError
from .git_source import (
    ForgeRef, _forge_request, _forge_revision, _git, _repo_identity, capture_git,
    parse_forge_ref, verify_ci_merge,
)
from .github import GitHubError, GitHubPullRequests
from .hermes import HermesAdapter
from .jobs import JobRunner
from .protocol import GitInput, StartRequest
from .sources import SourceAcquisitionError


_SHA = re.compile(r"[0-9a-f]{40}")
_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-/]*")
_GH_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


@dataclass(frozen=True)
class MergeEvent:
    ref: ForgeRef
    target: str
    merge: str

    def branch_for(self, repo: Path) -> str:
        date = _git(repo, "show", "-s", "--format=%cs", self.merge).strip().replace("-", "")
        if not re.fullmatch(r"[0-9]{8}", date):
            raise SourceAcquisitionError("CI_MERGE_UNVERIFIED", "Invalid merge commit date")
        return f"knowledge/{date}-ci-{self.ingest_id.hex}"

    @property
    def ingest_id(self) -> UUID:
        return uuid5(NAMESPACE_URL, f"zhanlu:merge:{self.ref.url.casefold()}:{self.merge}")


def _host_project(env: Mapping[str, str]) -> tuple[str, str] | None:
    if env.get("ZHANLU_KNOWLEDGE_CI_ENABLED") != "true":
        return None
    if env.get("ZHANLU_ATOMGIT_EVENT_PATH"):
        return "gitcode.com", env.get("ZHANLU_ATOMGIT_REPOSITORY", "")
    if env.get("GITHUB_EVENT_NAME") in {"pull_request", "pull_request_target"}:
        return "github.com", env.get("GITHUB_REPOSITORY", "")
    if env.get("CI_PIPELINE_SOURCE") == "push" and env.get("CI_SERVER_HOST") == "gitlab.com":
        return "gitlab.com", env.get("CI_PROJECT_PATH", "")
    return None


def _source_ref(host: str, project: str, number: int) -> ForgeRef:
    ref = ForgeRef(host, project, number)
    if parse_forge_ref(ref.url) != ref:
        raise SourceAcquisitionError("CI_INVALID_REPOSITORY", "Invalid CI source project")
    return ref


def _target(env: Mapping[str, str]) -> str:
    target = env.get("ZHANLU_CI_TARGET_BRANCH") or "main"
    if not _BRANCH.fullmatch(target):
        raise SourceAcquisitionError("CI_CONFIG_INVALID", "Invalid target branch")
    return target


def _event_payload(path: str) -> dict:
    with Path(path).open("rb") as raw:
        content = raw.read(2_000_001)
    if len(content) > 2_000_000:
        raise ValueError
    payload = json.loads(content)
    if not isinstance(payload, dict):
        raise ValueError
    return payload


def _github_events(env: Mapping[str, str], project: str, target: str) -> list[MergeEvent]:
    try:
        payload = _event_payload(env.get("GITHUB_EVENT_PATH", ""))
        pr = payload["pull_request"]
        if payload["action"] != "closed" or pr["merged"] is not True or pr["base"]["ref"] != target:
            return []
        number, merge = pr["number"], pr["merge_commit_sha"]
        if (
            type(number) is not int or number <= 0 or payload["number"] != number
            or payload["repository"]["full_name"].casefold() != project.casefold()
            or pr["base"]["repo"]["full_name"].casefold() != project.casefold()
            or not isinstance(merge, str) or not _SHA.fullmatch(merge)
        ):
            raise ValueError
    except (KeyError, AttributeError, ValueError, TypeError) as error:
        raise SourceAcquisitionError("CI_EVENT_INVALID", "Could not verify the GitHub event") from error
    return [MergeEvent(_source_ref("github.com", project, number), target, merge)]


def _gitcode_candidate(env: Mapping[str, str], project: str, target: str) -> ForgeRef | None:
    try:
        payload = _event_payload(env["ZHANLU_ATOMGIT_EVENT_PATH"])
        if payload.get("object_kind") == "merge_request":
            pr = payload["object_attributes"]
            if pr["action"] != "merge" or pr["target_branch"] != target:
                return None
            number = pr["iid"]
            receiver = payload["project"]
            if (
                receiver["path_with_namespace"].casefold() != project.casefold()
                or receiver["id"] != pr["target_project_id"]
            ):
                raise ValueError
        else:
            # AtomGit Actions also documents a GitHub-style PR envelope.
            pr = payload["pull_request"]
            if (
                payload["action"] not in {"merge", "closed"}
                or pr["merged"] is not True or pr["base"]["ref"] != target
            ):
                return None
            number = pr["number"]
            if pr["base"]["repo"]["full_name"].casefold() != project.casefold():
                raise ValueError
        if type(number) is not int or number <= 0:
            raise ValueError
    except (KeyError, AttributeError, ValueError, TypeError) as error:
        raise SourceAcquisitionError("CI_EVENT_INVALID", "Could not verify the GitCode event") from error
    return _source_ref("gitcode.com", project, number)


def _gitcode_event(repo: Path, ref: ForgeRef, target: str) -> MergeEvent:
    revision = _forge_revision(repo, ref, _repo_identity(repo, include_gitcode=True))
    if not revision.integrated or not revision.merge or revision.target_branch != target:
        raise SourceAcquisitionError("CI_MERGE_UNVERIFIED", "GitCode API did not confirm the target merge")
    return MergeEvent(ref, target, revision.merge)


def _gitlab_events(env: Mapping[str, str], project: str, target: str, repo: Path) -> list[MergeEvent]:
    before, head = env.get("CI_COMMIT_BEFORE_SHA", ""), env.get("CI_COMMIT_SHA", "")
    if before == "0" * 40:
        return []  # first branch push is not a verified MR delivery
    project_id = env.get("CI_PROJECT_ID", "")
    if not _SHA.fullmatch(before) or not _SHA.fullmatch(head) or not re.fullmatch(r"[1-9][0-9]*", project_id):
        raise SourceAcquisitionError("CI_EVENT_INVALID", "Could not verify the GitLab push range")
    _git(repo, "merge-base", "--is-ancestor", before, head)
    commits = _git(repo, "rev-list", "--first-parent", "--reverse", "--max-count=25", f"{before}..{head}").splitlines()
    if len(commits) > 24:
        raise SourceAcquisitionError("CI_RANGE_TOO_LARGE", "Push exceeds 24 first-parent commits; import MRs manually")
    events = []
    for sha in commits:
        endpoint = f"projects/{quote(project, safe='')}/repository/commits/{sha}/merge_requests?state=merged&per_page=100"
        rows = _forge_request(repo, "gitlab.com", endpoint)
        if not isinstance(rows, list) or len(rows) >= 100 or not all(isinstance(row, dict) for row in rows):
            raise SourceAcquisitionError("CI_EVENT_INVALID", "Could not verify GitLab MR associations")
        for row in rows:
            # A squash commit can precede a separate merge commit. Select only the final landed SHA.
            landed = row.get("merge_commit_sha") or row.get("squash_commit_sha") or row.get("sha")
            number = row.get("iid")
            if (
                row.get("state") == "merged" and row.get("target_branch") == target
                and row.get("target_project_id") == int(project_id) and landed == sha
                and type(number) is int and number > 0
            ):
                events.append(MergeEvent(_source_ref("gitlab.com", project, number), target, sha))
    return list(dict.fromkeys(events))


def detect_events(env: Mapping[str, str], repo: Path | None = None) -> list[MergeEvent]:
    identity = _host_project(env)
    if not identity:
        return []
    host, project = identity
    target = _target(env)
    if host == "github.com":
        return _github_events(env, project, target)
    if host == "gitcode.com":
        candidate = _gitcode_candidate(env, project, target)
        if candidate is None:
            return []
        if repo is None:
            raise SourceAcquisitionError("CI_CONFIG_INVALID", "GitCode merge detection requires a source clone")
        return [_gitcode_event(repo, candidate, target)]
    if env.get("CI_COMMIT_BRANCH") != target:
        return []
    _source_ref(host, project, 1)
    if repo is None:
        raise SourceAcquisitionError("CI_CONFIG_INVALID", "GitLab push detection requires a source clone")
    return _gitlab_events(env, project, target, repo)


def _git_setup(*args: str) -> None:
    try:
        result = subprocess.run(
            ["git", *args], env=os.environ | {"GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=False, timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SourceAcquisitionError("CI_GIT_FAILED", "Could not prepare the CI checkout") from error
    if result.returncode != 0:
        raise SourceAcquisitionError("CI_GIT_FAILED", "Could not prepare the CI checkout")


def _source_checkout(path: Path, ref: ForgeRef, target: str) -> None:
    _git_setup("check-ref-format", f"refs/heads/{target}")
    _git_setup("clone", "--no-checkout", "--no-tags", "--single-branch", "--branch", target, "--",
               f"https://{ref.host}/{ref.project}.git", str(path))


def _prepare_evidence(repo: Path, event: MergeEvent) -> None:
    revision = _forge_revision(repo, event.ref, _repo_identity(repo, include_gitcode=event.ref.host == "gitcode.com"))
    verify_ci_merge(repo, revision, event.target, event.merge)
    try:
        _git(repo, "cat-file", "-e", f"{revision.head}^{{commit}}")
    except SourceAcquisitionError:
        namespace = "pull" if event.ref.host == "github.com" else "merge-requests"
        try:
            _git_setup("-C", str(repo), "fetch", "--no-tags", "origin", f"refs/{namespace}/{event.ref.number}/head")
        except SourceAcquisitionError:
            _git_setup("-C", str(repo), "fetch", "--no-tags", "origin", revision.head)


def _vault_checkout(path: Path, destination: str) -> None:
    helper = "credential.https://github.com.helper"
    _git_setup("clone", "-c", f"{helper}=", "-c", f"{helper}=!gh auth git-credential",
               "--no-tags", "--single-branch", "--branch", "main", "--",
               f"https://github.com/{destination}.git", str(path))
    _git_setup("-C", str(path), "config", "user.name", "Zhanlu Knowledge CI")
    _git_setup("-C", str(path), "config", "user.email", "zhanlu-knowledge-ci@users.noreply.github.com")
    _git_setup("-C", str(path), "config", "core.hooksPath", os.devnull)


def _ci_hermes() -> HermesAdapter:
    launcher = Path(os.environ.get("ZHANLU_CI_HERMES_EXECUTABLE", ""))
    if not launcher.is_absolute() or not launcher.is_file():
        raise SourceAcquisitionError("CI_CONFIG_INVALID", "Set an absolute path to the dedicated Hermes launcher")
    runner = build_runner()
    # No forge credentials or generic CI secret variables are inherited by Hermes.
    model_env = {
        "PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG",
        "HERMES_HOME", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENROUTER_API_KEY",
    }
    settings = {key: value for key, value in os.environ.items() if value and key.upper() in model_env}
    return HermesAdapter(replace(
        runner.hermes.config, executable=str(launcher), launcher_args=(), environment=settings, inherit_environment=False,
    ))


def import_merge(repo: Path, vault: Path, destination: str, event: MergeEvent, hermes) -> dict:
    change = GitInput(kind="git", value=event.ref.url, repository_path=str(repo.resolve()))
    try:
        source = capture_git(change, vault=vault, now=datetime.now(UTC), expected_merge=(event.target, event.merge))
    except SourceAcquisitionError as error:
        if error.code in {"GIT_INTENT_REQUIRED", "GIT_EMPTY_CHANGE"}:
            return {"outcome": "skipped", "reason": error.code}
        raise
    branch = event.branch_for(repo)
    git = GitController(vault, proposal_branch=branch)
    github = GitHubPullRequests(vault, draft=True, origin_change=(event.ref.url, event.merge))
    git.team_preflight(destination)
    if url := github.find_pr(branch, repo=destination, state="all"):
        return {"outcome": "already_proposed", "pr_url": url}
    if changes := git.recover_ci_branch(str(event.ingest_id), source.source_id):
        body = "\n".join([
            "## Recovered Zhanlu Knowledge draft", "", f"- Original change: {event.ref.url}",
            f"- Landed commit: `{event.merge}`", f"- Source ID: `{source.source_id}`", "", "### Changed files",
            *(f"- `{change}`" for change in changes), "",
            "Review the Files changed tab before approving.",
        ])
        url = github.open_pr(branch, repo=destination, title=f"knowledge: ingest {event.ingest_id}", body=body)
        return {"outcome": "recovered", "pr_url": url}

    runner = JobRunner(
        hermes, git_factory=lambda _: git, github_factory=lambda _: github,
        expected_ci_merge=(event.target, event.merge),
    )
    request = StartRequest(
        version=1, type="start", job_id=event.ingest_id, vault_path=str(vault.resolve()),
        mode="team", team_repository=destination, input=change,
    )
    terminal = runner.handle(request, lambda _: None)
    if terminal.type == "error":
        # Avoid printing forge diagnostics, raw evidence, or model stderr into CI logs.
        raise SourceAcquisitionError(terminal.code, "Knowledge import did not publish; inspect the CI configuration")
    if terminal.result.outcome not in {"no_change", "ready"} or (
        terminal.result.outcome == "ready" and not terminal.result.pr_url
    ):
        raise SourceAcquisitionError("CI_PUBLISH_UNEXPECTED", "Expected a draft knowledge PR or no change")
    return terminal.result.model_dump(mode="json", exclude_none=True)


def main() -> int:
    env = os.environ
    identity = _host_project(env)
    if identity is None:
        print(json.dumps({"outcome": "skipped", "reason": "disabled_or_unsupported_event"}))
        return 0
    host, project = identity
    try:
        target = _target(env)
        events = detect_events(env) if host == "github.com" else []
        candidate = _gitcode_candidate(env, project, target) if host == "gitcode.com" else None
        if (host == "github.com" and not events) or (
            host == "gitlab.com" and env.get("CI_COMMIT_BRANCH") != target
        ) or (host == "gitcode.com" and candidate is None):
            print(json.dumps({"outcome": "skipped", "reason": "not_a_target_merge"}))
            return 0
        with tempfile.TemporaryDirectory(prefix="zhanlu-ci-") as temporary:
            repo, vault = Path(temporary) / "source", Path(temporary) / "vault"
            _source_checkout(repo, _source_ref(host, project, 1), target)
            if host == "gitlab.com":
                events = detect_events(env, repo)
            elif candidate is not None:
                events = [_gitcode_event(repo, candidate, target)]
            if not events:
                print(json.dumps({"outcome": "skipped", "reason": "no_verified_merge"}))
                return 0
            destination = env.get("ZHANLU_VAULT_REPOSITORY", "")
            if (
                not _GH_REPO.fullmatch(destination)
                or any(part in {".", ".."} for part in destination.split("/"))
                or (host == "github.com" and destination.casefold() == project.casefold())
                or not env.get("GH_TOKEN")
            ):
                raise SourceAcquisitionError("CI_CONFIG_INVALID", "Configure a separate GitHub Vault and GH_TOKEN")
            # GitHub slugs are case-insensitive. Use the same casing in the clone and preflight.
            destination = destination.lower()
            hermes = _ci_hermes()
            for event in events:
                _prepare_evidence(repo, event)
                if not vault.exists():
                    _vault_checkout(vault, destination)
                result = import_merge(repo, vault, destination, event, hermes)
                print(json.dumps({"source": event.ref.url, **result}, ensure_ascii=True))
    except (SourceAcquisitionError, GitError, GitHubError, OSError, ValueError) as error:
        print(json.dumps({"outcome": "error", "code": getattr(error, "code", "CI_FAILURE")}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
