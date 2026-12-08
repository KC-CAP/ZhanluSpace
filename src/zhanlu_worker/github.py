"""GitHub Pull Request operations through the user's authenticated `gh` CLI."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .compiler import ChangeSet


class GitHubError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


class GitHubPullRequests:
    def __init__(
        self, vault_root: Path, *, timeout_seconds: float = 30, draft: bool = False,
        origin_change: tuple[str, str] | None = None,
    ) -> None:
        self.vault_root = vault_root.resolve(strict=True)
        self.timeout_seconds = timeout_seconds
        self.draft = draft
        self.origin_change = origin_change

    def find_pr(self, branch: str, *, repo: str, state: str) -> str | None:
        if self.draft:
            result = self._run(
                "pr", "list", "--repo", repo, "--head", branch, "--base", "main", "--state", state,
                "--limit", "100", "--json", "url,isCrossRepository",
            )
            try:
                rows = json.loads(result.stdout)
                if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                    raise ValueError
                pattern = re.compile(rf"https://github\.com/{re.escape(repo)}/pull/[1-9][0-9]*", re.I)
                for row in rows:
                    if row.get("isCrossRepository") is False and pattern.fullmatch(row["url"]):
                        return row["url"]
            except (TypeError, ValueError, KeyError) as error:
                raise GitHubError("GITHUB_PR_LOOKUP_FAILED", "could not verify the knowledge PR lookup") from error
            return None
        result = self._run(
            "pr", "list", "--repo", repo, "--head", branch, "--base", "main",
            "--state", state, "--json", "url", "--jq", ".[0].url // empty",
        )
        url = result.stdout.strip()
        return url or None

    def create_or_update_pr(
        self,
        branch: str,
        change_set: ChangeSet,
        *,
        repo: str,
        risk_reasons: tuple[str, ...] = (),
    ) -> str:
        title = f"knowledge: ingest {change_set.ingest_id}"
        body = render_pr_body(change_set, risk_reasons=risk_reasons, origin_change=self.origin_change)
        url = self.find_pr(branch, repo=repo, state="all" if self.draft else "open")
        if url:
            if self.draft:
                return url
            self._require(
                self._run("pr", "edit", url, "--repo", repo, "--title", title, "--body", body),
                "GITHUB_PR_UPDATE_FAILED",
            )
            return url
        return self.open_pr(branch, repo=repo, title=title, body=body)

    def open_pr(self, branch: str, *, repo: str, title: str, body: str) -> str:
        result = self._run(
            "pr", "create", "--head", branch, "--base", "main",
            "--title", title, "--body", body, "--repo", repo,
            *(("--draft",) if self.draft else ()), check=False,
        )
        self._require(result, "GITHUB_PR_CREATE_FAILED")
        url = result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ""
        if not url.startswith("https://github.com/"):
            raise GitHubError("GITHUB_PR_URL_MISSING", "gh did not return a GitHub PR URL")
        return url

    def _run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(
                ["gh", *args], cwd=self.vault_root, text=True, encoding="utf-8",
                errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                check=False, shell=False, timeout=self.timeout_seconds,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except FileNotFoundError as error:
            raise GitHubError("GITHUB_CLI_MISSING", "install GitHub CLI (gh) and sign in") from error
        except subprocess.TimeoutExpired as error:
            raise GitHubError("GITHUB_CLI_TIMEOUT", "GitHub CLI timed out; local branch is preserved") from error
        if check and result.returncode != 0:
            self._require(result, "GITHUB_CLI_FAILED")
        return result

    @staticmethod
    def _require(result: subprocess.CompletedProcess[str], code: str) -> None:
        if result.returncode != 0:
            raise GitHubError(code, "GitHub CLI request failed; check `gh auth status`, repository access, and network")


def render_pr_body(
    change_set: ChangeSet, *, risk_reasons: tuple[str, ...] = (), origin_change: tuple[str, str] | None = None,
) -> str:
    lines = [
        "## Zhanlu Knowledge change",
        "",
        f"- Ingest ID: `{change_set.ingest_id}`",
        f"- Source ID: `{change_set.source_id}`",
        f"- Semantic actions: {', '.join(change_set.semantic_actions)}",
    ]
    if origin_change is not None:
        url, landed = origin_change
        lines.extend([f"- Original change: {url}", f"- Landed commit: `{landed}`"])
    lines.extend(["", "### Changed files"])
    lines.extend(f"- `{change.operation}` `{change.path.as_posix()}`" for change in change_set.changes)
    lines.extend(["", "### Risk notes"])
    lines.extend(f"- {reason}" for reason in (*change_set.warnings, *risk_reasons))
    lines.extend(["", "Generated from the validated manifest and Git change set; review the Files changed tab before approval."])
    return "\n".join(lines)
