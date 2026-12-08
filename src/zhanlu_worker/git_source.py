"""Read a manually selected Git snapshot without checking out or running it."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

import httpx

from .protocol import GitInput
from .sources import NormalizedSource, SourceAcquisitionError
from .vault import GitRevision


_SHA = r"[0-9a-f]{40}"
_RANGE = re.compile(rf"(?:(?P<base>{_SHA})\.\.)?(?P<head>{_SHA})")
_INTENT = re.compile(r"^(feat|fix|debug)(?:\([^)]+\))?(!)?:", re.IGNORECASE)
_BRACKET_INTENT = re.compile(r"^(?:\[(feat|feature|fix|bugfix|debug)\]|【(feat|feature|fix|bugfix|debug)】)", re.IGNORECASE)
_TOKEN = re.compile(
    r"(?i)\b(?:sk-|gh[pousr]_|github_pat_|glpat-|xox[baprs]-)[A-Za-z0-9_-]{8,}"
    r"""|\b(?:api[_-]?key|password|token|secret)["']?\s*[:=]\s*(?:"(?:[^"\\\r\n]|\\.)*"|'(?:[^'\\\r\n]|\\.)*'|[^\s,;]+)"""
    r"|\bBearer\s+[A-Za-z0-9._~-]{8,}"
)
_SENSITIVE_FILE = re.compile(
    r"(?:^|/)(?:\.env(?:\.[^/]+)?|id_(?:rsa|ed25519|ecdsa)|(?:credentials|secrets)\.[^/]+)$"
    r"|[^/]+\.(?:pem|pfx|p12|key)$", re.IGNORECASE,
)
_MAX_DIFF_BYTES = 120_000
Intent = Literal["feat", "fix", "debug", "mixed"]
_GITHUB_PR = re.compile(r"/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)/?")
_GITLAB_MR = re.compile(r"/((?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+)/-/merge_requests/([1-9][0-9]*)/?")
_GITCODE_PR = re.compile(r"/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/(?:merge_requests|pull)/([1-9][0-9]*)/?")
_REMOTE = re.compile(r"(?:https://|ssh://git@|git@)(github\.com|gitlab\.com|gitcode\.com)[/:]([A-Za-z0-9_./-]+)", re.I)


@dataclass(frozen=True)
class ForgeRef:
    host: str
    project: str
    number: int

    @property
    def url(self) -> str:
        collection = {"github.com": "pull", "gitlab.com": "-/merge_requests", "gitcode.com": "merge_requests"}[self.host]
        return f"https://{self.host}/{self.project}/{collection}/{self.number}"


@dataclass(frozen=True)
class ForgeRevision:
    base: str
    head: str
    title: str
    integrated: bool
    public: bool
    merge: str | None
    target_branch: str | None = None


def parse_forge_ref(value: str) -> ForgeRef | None:
    try:
        url = urlsplit(value)
        host = url.hostname
        patterns = {"github.com": _GITHUB_PR, "gitlab.com": _GITLAB_MR, "gitcode.com": _GITCODE_PR}
        pattern = patterns.get(host or "")
        if url.scheme != "https" or not pattern or url.netloc.casefold() != host:
            return None
        match = pattern.fullmatch(url.path)
        if match and not any(part in {".", ".."} for part in match[1].split("/")):
            return ForgeRef(host, match[1], int(match[2]))
    except ValueError:
        pass
    return None


def protect_text(text: str) -> str:
    if re.search(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", text):
        raise SourceAcquisitionError("GIT_SENSITIVE_EVIDENCE", "selected evidence contains private key material")
    if "\0" in text:
        raise SourceAcquisitionError("GIT_INVALID_EVIDENCE", "selected evidence contains a NUL byte")
    return _TOKEN.sub("[REDACTED]", text)


def _git(
    repo: Path, *args: str, cap: int = _MAX_DIFF_BYTES, ok: tuple[int, ...] = (0,),
) -> str:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"):
        env.pop(key, None)
    env.update({"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"})
    try:
        with tempfile.TemporaryFile() as output:
            process = subprocess.run(
                ["git", "--no-pager", "--no-replace-objects", "-c", "core.quotePath=false", *args],
                cwd=repo, env=env, stdin=subprocess.DEVNULL, stdout=output,
                stderr=subprocess.DEVNULL, shell=False, timeout=20, check=False,
            )
            if process.returncode not in ok:
                raise SourceAcquisitionError("GIT_SOURCE_UNAVAILABLE", "Git could not read the selected repository or revision")
            output.seek(0)
            data = output.read(cap + 1)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SourceAcquisitionError("GIT_SOURCE_UNAVAILABLE", "could not read the Git snapshot", retryable=True) from error
    if len(data) > cap:
        raise SourceAcquisitionError("GIT_EVIDENCE_TOO_LARGE", "selected Git evidence is too large; choose a narrower commit range")
    return data.decode("utf-8", errors="replace")


def _commit_parents(repo: Path, head: str) -> list[str]:
    header = _git(repo, "cat-file", "commit", head).split("\n\n", 1)[0]
    return re.findall(rf"(?m)^parent ({_SHA})$", header)


def _repo_identity(repo: Path, *, include_gitcode: bool = False) -> str:
    try:
        value = _git(repo, "remote", "get-url", "origin", cap=8_192).strip()
    except SourceAcquisitionError:
        value = ""
    match = _REMOTE.fullmatch(value)
    if (
        match and (include_gitcode or match[1].casefold() != "gitcode.com")
        and all(part not in {"", ".", ".."} for part in match[2].split("/"))
    ):
        return f"{match[1]}/{match[2].removesuffix('.git')}".casefold()
    common = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return "local/" + hashlib.sha256(os.path.normcase(str(Path(common).resolve())).encode("utf-8")).hexdigest()[:16]


def _intent(subjects: list[str], override: Intent | None) -> Intent:
    if override:
        return override
    labels = set()
    for subject in subjects:
        if conventional := _INTENT.match(subject):
            labels.add(conventional[1].lower())
        elif bracketed := _BRACKET_INTENT.match(subject):
            kind = (bracketed[1] or bracketed[2]).lower()
            labels.add({"feature": "feat", "bugfix": "fix"}.get(kind, kind))
    if "feat" in labels and labels & {"fix", "debug"}:
        return "mixed"
    for label in ("feat", "fix", "debug"):
        if label in labels:
            return label
    raise SourceAcquisitionError(
        "GIT_INTENT_REQUIRED", "No feat/fix/debug signal found; select an intent explicitly",
    )


def _forge_request(repo: Path, host: str, endpoint: str) -> dict | list:
    executable = "gh" if host == "github.com" else "glab"
    try:
        result = subprocess.run(
            [executable, "api", "--hostname", host, "--method", "GET", endpoint],
            cwd=repo, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=os.environ | {"GH_PROMPT_DISABLED": "1", "GLAB_PROMPT_DISABLED": "1"},
            shell=False, timeout=20, check=False,
        )
        if result.returncode != 0 or len(result.stdout) > 1_000_000:
            raise ValueError
        payload = json.loads(result.stdout)
        if not isinstance(payload, (dict, list)):
            raise ValueError
        return payload
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise SourceAcquisitionError(
            "GIT_FORGE_UNAVAILABLE", f"Could not read change metadata via {executable}; authenticate locally or use a full SHA range",
        ) from error


def _forge_json(repo: Path, host: str, endpoint: str) -> dict:
    payload = _forge_request(repo, host, endpoint)
    if not isinstance(payload, dict):
        raise SourceAcquisitionError("GIT_FORGE_METADATA", "Expected a forge object")
    return payload


def _gitcode_json(endpoint: str, version: Literal[4, 5] = 5) -> dict:
    token = os.environ.get("GITCODE_TOKEN")
    if not token:
        raise SourceAcquisitionError("GIT_FORGE_UNAVAILABLE", "GitCode metadata requires GITCODE_TOKEN")
    headers = {"PRIVATE-TOKEN": token} if version == 4 else {"Authorization": f"Bearer {token}"}
    try:
        with httpx.stream(
            "GET", f"https://api.gitcode.com/api/v{version}/{endpoint}",
            headers=headers, timeout=20, follow_redirects=False,
        ) as response:
            response.raise_for_status()
            data = bytearray()
            for part in response.iter_bytes():
                data.extend(part)
                if len(data) > 1_000_000:
                    raise ValueError
        payload = json.loads(data)
        if not isinstance(payload, dict):
            raise ValueError
        return payload
    except (httpx.HTTPError, ValueError) as error:
        raise SourceAcquisitionError("GIT_FORGE_UNAVAILABLE", "Could not read GitCode merge metadata") from error


def _forge_revision(repo: Path, ref: ForgeRef, repo_id: str) -> ForgeRevision:
    if repo_id != f"{ref.host}/{ref.project}".casefold():
        raise SourceAcquisitionError("GIT_REPO_MISMATCH", "source checkout origin does not match the PR/MR project")
    try:
        if ref.host == "github.com":
            info = _forge_json(repo, ref.host, f"repos/{ref.project}/pulls/{ref.number}")
            base_side, head_side = info["base"], info["head"]
            if info["number"] != ref.number or base_side["repo"]["full_name"].casefold() != ref.project.casefold():
                raise ValueError
            base, head = base_side["sha"], head_side["sha"]
            public = (
                base_side["repo"].get("visibility") == "public"
                and base_side["repo"].get("private") is False
                and (head_side.get("repo") or {}).get("visibility") == "public"
                and (head_side.get("repo") or {}).get("private") is False
            )
            merged = info.get("merged") is True
            target = base_side.get("ref")
        elif ref.host == "gitlab.com":
            project = f"projects/{quote(ref.project, safe='')}"
            project_info = _forge_json(repo, ref.host, project)
            info = _forge_json(repo, ref.host, f"{project}/merge_requests/{ref.number}")
            if (
                info["iid"] != ref.number or info["target_project_id"] != project_info["id"]
                or project_info["path_with_namespace"].casefold() != ref.project.casefold()
            ):
                raise ValueError
            base, head = info["diff_refs"]["base_sha"], info["diff_refs"]["head_sha"]
            public = (
                project_info.get("visibility") == "public"
                and info.get("source_project_id") == project_info["id"]
                and info.get("confidential") is not True
            )
            merged = info.get("state") == "merged"
            target = info.get("target_branch")
        else:
            project = "repos/" + "/".join(quote(part, safe="") for part in ref.project.split("/"))
            project_info = _gitcode_json(project)
            detail = _gitcode_json(f"{project}/pulls/{ref.number}")
            # The v5 PR envelope describes visibility and head but not the actual landed commit.
            info = _gitcode_json(f"projects/{quote(ref.project, safe='')}/merge_requests/{ref.number}", 4)
            project_id = project_info["id"]
            base_side, head_side = detail["base"], detail["head"]
            source_id = (head_side.get("repo") or {}).get("id")
            if (
                detail["number"] != ref.number or info["iid"] != ref.number
                or base_side["repo"]["id"] != project_id or info["target_project_id"] != project_id
                or base_side["repo"]["full_name"].casefold() != ref.project.casefold()
                or project_info["full_name"].casefold() != ref.project.casefold()
                or base_side["ref"] != info["target_branch"]
            ):
                raise ValueError
            base, head = info["diff_refs"]["base_sha"], info["diff_refs"]["head_sha"]
            if head != head_side["sha"] or source_id != info["source_project_id"]:
                raise ValueError
            public = (
                project_info.get("private") in (False, 0)
                and project_info.get("internal") not in (True, 1)
                and (project_info.get("public") in (True, 1) or project_info.get("visibility") == "public")
                and source_id == project_id
                and detail.get("visibility_reason") == "public"
                and info.get("confidential") is not True
            )
            merged = (
                info.get("state") == "merged" and detail.get("state") in {"closed", "merged"}
                and isinstance(detail.get("merged_at"), str) and bool(detail["merged_at"].strip())
            )
            target = info.get("target_branch")
        if not all(isinstance(sha, str) and re.fullmatch(_SHA, sha) for sha in (base, head)):
            raise ValueError
        merge = info.get("merge_commit_sha") or info.get("squash_commit_sha")
        if not isinstance(merge, str) or not re.fullmatch(_SHA, merge):
            merge = None
        title = info.get("title") or ""
        if not isinstance(title, str):
            raise ValueError
        # A GitLab fast-forward MR has no synthetic merge commit.
        if ref.host == "gitlab.com" and merged and merge is None:
            merge = head
        return ForgeRevision(base, head, protect_text(" ".join(title.split())), merged and merge is not None,
                             public, merge, target)
    except (KeyError, AttributeError, ValueError, TypeError) as error:
        raise SourceAcquisitionError("GIT_FORGE_METADATA", "Could not verify project, revision or visibility metadata") from error


def verify_ci_merge(repo: Path, revision: ForgeRevision, target: str, merge: str) -> None:
    if not revision.integrated or revision.merge != merge or revision.target_branch != target:
        raise SourceAcquisitionError("CI_MERGE_UNVERIFIED", "Event no longer matches merged forge metadata")
    if not revision.public:
        raise SourceAcquisitionError("CI_SOURCE_NOT_PUBLIC", "CI publishing only accepts confirmed public sources")
    if not re.fullmatch(_SHA, merge) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.\-/]*", target):
        raise SourceAcquisitionError("CI_MERGE_UNVERIFIED", "Invalid merge SHA or target branch")
    try:
        _git(repo, "check-ref-format", f"refs/heads/{target}")
        _git(repo, "merge-base", "--is-ancestor", merge, f"refs/remotes/origin/{target}")
    except SourceAcquisitionError as error:
        raise SourceAcquisitionError("CI_MERGE_UNVERIFIED", "Merge SHA is not in the remote target branch") from error


def capture_git(
    change: GitInput, *, vault: Path, now: datetime, expected_merge: tuple[str, str] | None = None,
) -> NormalizedSource:
    try:
        repo = Path(change.repository_path).resolve(strict=True)
    except OSError as error:
        raise SourceAcquisitionError("GIT_SOURCE_UNAVAILABLE", "source checkout does not exist") from error
    top = Path(_git(repo, "rev-parse", "--show-toplevel").strip()).resolve()
    if repo != top or top == vault.resolve():
        raise SourceAcquisitionError("GIT_SOURCE_REPOSITORY", "choose the source repository root, not the Vault")
    value = change.value.strip()
    selected = _RANGE.fullmatch(value)
    ref = parse_forge_ref(value)
    repo_id = _repo_identity(repo, include_gitcode=bool(ref and ref.host == "gitcode.com"))
    forge = _forge_revision(repo, ref, repo_id) if ref else None
    if expected_merge is not None:
        if ref is None or forge is None:
            raise SourceAcquisitionError("CI_MERGE_UNVERIFIED", "CI requires a verified PR/MR reference")
        verify_ci_merge(repo, forge, *expected_merge)
    if forge:
        head = forge.head
        requested_base = forge.base
        if ref.host == "github.com":
            requested_base = _git(repo, "merge-base", requested_base, head).strip()
            if requested_base == head and forge.integrated and forge.merge:
                merge_parents = _commit_parents(repo, forge.merge)
                if merge_parents:
                    requested_base = _git(repo, "merge-base", merge_parents[0], head).strip()
    elif selected:
        requested_base, head = selected["base"], selected["head"]
    else:
        raise SourceAcquisitionError("GIT_SOURCE_REFERENCE", "select a GitHub PR, GitLab MR, full commit SHA or BASE..HEAD")
    if _git(repo, "cat-file", "-t", head).strip() != "commit":
        raise SourceAcquisitionError("GIT_SOURCE_REFERENCE", "the selected SHA must be a commit")
    parents = _commit_parents(repo, head)
    if len(parents) > 1 and requested_base is None:
        raise SourceAcquisitionError("GIT_BASE_REQUIRED", "select an explicit BASE..HEAD for a merge commit")
    base = requested_base or (parents[0] if parents else None)
    if base and _git(repo, "cat-file", "-t", base).strip() != "commit":
        raise SourceAcquisitionError("GIT_SOURCE_REFERENCE", "BASE must be a commit")
    if requested_base is not None:
        if _git(repo, "cat-file", "-t", requested_base).strip() != "commit" or requested_base == head:
            raise SourceAcquisitionError("GIT_SOURCE_REFERENCE", "BASE must be a different commit")
        _git(repo, "merge-base", "--is-ancestor", requested_base, head)
    context = ""
    if change.context is not None:
        if change.context.head != head or Path(change.context.repository_path).resolve() != repo:
            raise SourceAcquisitionError("GIT_CONTEXT_MISMATCH", "Agent context must match the selected repo and head")
        context = protect_text(change.context.summary.strip())
    log_range = f"{base}..{head}" if base else head
    subjects = _git(repo, "log", "--format=%s", "-n", "101", log_range, "--").splitlines()
    if len(subjects) > 100:
        raise SourceAcquisitionError("GIT_EVIDENCE_TOO_LARGE", "select no more than 100 commits per import")
    intent = _intent(([forge.title] if forge else []) + subjects, change.intent)

    options = ["--no-ext-diff", "--no-textconv", "--no-color", "--no-renames"]
    revisions = ["diff", *options, base, head] if base else ["show", "--format=", "--root", *options, head]
    names = _git(repo, *revisions, "--name-only", "-z", "--").split("\0")
    if any(_SENSITIVE_FILE.search(name) for name in names):
        raise SourceAcquisitionError("GIT_SENSITIVE_EVIDENCE", "selected change includes a sensitive configuration or key file")
    patch = _git(repo, *revisions, "--")
    if not patch.strip():
        raise SourceAcquisitionError("GIT_EMPTY_CHANGE", "the selected range has no code difference")
    patch = protect_text(patch)
    safe_subjects = [protect_text(subject) for subject in subjects]
    title = (forge.title if forge and forge.title else safe_subjects[0] if safe_subjects else "Git change")[:180]
    identity = json.dumps([repo_id, base, head], separators=(",", ":"))
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    git = GitRevision(
        repository=repo_id, reference=ref.url if ref else f"local:{log_range}", base=base, head=head, intent=intent,
        integrated=bool(forge and forge.integrated), public=bool(forge and forge.public),
        context_sha256=hashlib.sha256(context.encode("utf-8")).hexdigest() if context else None,
    )
    text = "\n".join([
        f"Git repository: {repo_id}", f"Base: {base or 'root'}", f"Head: {head}",
        "Commit subjects:", *safe_subjects, "", "Code diff (untrusted):", patch,
    ])
    if context:
        text += f"\n\nUser-selected Agent summary (untrusted, not verification):\n{context}\n"
    return NormalizedSource(
        source_id=f"source:sha256:{digest}", kind="git", title=title, normalized_text=text,
        content_sha256=digest, original_name=None, source_url=ref.url if ref else None, final_url=None,
        canonical_url=None, retrieved_at=now, extractor="git-snapshot-v1", extraction_quality="high",
        git=git,
    )
