from pathlib import Path
from datetime import UTC, datetime

import pytest

from zhanlu_worker import git_source
from zhanlu_worker.protocol import GitInput
from zhanlu_worker.sources import SourceAcquisitionError
from .e2e.test_engineering_loop import _commit
from .e2e.test_personal_loop import _run


@pytest.mark.parametrize(("subject", "want"), [
    ("【feature】【推理-仿真】【否】新增延时分解", "feat"),
    ("【bugfix】【训练】【否】修复梯度统计", "fix"),
    ("[fix][推理] 修复回退行为", "fix"),
])
def test_capture_detects_bracketed_history_labels(tmp_path: Path, subject: str, want: str) -> None:
    repo, head = _commit(tmp_path, subject)
    captured = git_source.capture_git(
        GitInput(kind="git", value=head, repository_path=str(repo)),
        vault=tmp_path / "vault", now=datetime.now(UTC),
    )
    assert captured.git.intent == want


@pytest.mark.parametrize(("host", "public"), [("github.com", True), ("github.com", False), ("gitlab.com", True)])
def test_forge_snapshot_matches_same_local_git_evidence(tmp_path: Path, monkeypatch, host: str, public: bool) -> None:
    repo, head = _commit(tmp_path, "feat: phase report")
    base = _run("git", "rev-parse", f"{head}^", cwd=repo).stdout.strip()
    _run("git", "remote", "add", "origin", f"https://{host}/example/project.git", cwd=repo)
    path = "pull/7" if host == "github.com" else "-/merge_requests/7"
    checked = []

    def forge(_repo, selected_host, endpoint):
        checked.append((selected_host, endpoint))
        if host == "github.com":
            return {
                "number": 7, "title": "feat: phase report", "merged": True, "merge_commit_sha": head,
                "base": {"sha": base, "repo": {"full_name": "example/project", "private": False, "visibility": "public"}},
                "head": {"sha": head, "repo": {"private": False, "visibility": "public" if public else "internal"}},
            }
        if endpoint == "projects/example%2Fproject":
            return {"id": 11, "visibility": "public", "path_with_namespace": "example/project"}
        return {
            "iid": 7, "title": "feat: phase report", "state": "merged", "merge_commit_sha": head,
            "diff_refs": {"base_sha": base, "head_sha": head},
            "target_project_id": 11, "source_project_id": 11,
        }

    monkeypatch.setattr(git_source, "_forge_json", forge, raising=False)
    now = datetime.now(UTC)
    remote = git_source.capture_git(
        GitInput(kind="git", value=f"https://{host}/example/project/{path}", repository_path=str(repo)),
        vault=tmp_path / "vault", now=now,
    )
    local = git_source.capture_git(
        GitInput(kind="git", value=head, repository_path=str(repo)), vault=tmp_path / "vault", now=now,
    )
    assert remote.git.head == head and remote.git.base == base
    assert remote.git.integrated and remote.git.public is public
    assert remote.source_id == local.source_id
    assert checked


def test_flag_syntax_is_not_a_git_reference(tmp_path: Path) -> None:
    repo, _ = _commit(tmp_path, "feat: phase report")
    with pytest.raises(SourceAcquisitionError, match="GIT_SOURCE_REFERENCE"):
        git_source.capture_git(
            GitInput(kind="git", value="--help", repository_path=str(repo)),
            vault=tmp_path / "vault", now=datetime.now(UTC),
        )


def test_credential_file_is_rejected_before_capture(tmp_path: Path) -> None:
    repo, _ = _commit(tmp_path, "feat: phase report")
    (repo / ".env").write_text("CONFIG_VALUE=placeholder\n", encoding="utf-8")
    _run("git", "add", ".env", cwd=repo)
    _run("git", "commit", "-m", "fix: local configuration", cwd=repo)
    head = _run("git", "rev-parse", "HEAD", cwd=repo).stdout.strip()
    with pytest.raises(SourceAcquisitionError, match="GIT_SENSITIVE_EVIDENCE"):
        git_source.capture_git(
            GitInput(kind="git", value=head, repository_path=str(repo)),
            vault=tmp_path / "vault", now=datetime.now(UTC),
        )


def test_shallow_boundary_is_not_treated_as_a_root_commit(tmp_path: Path) -> None:
    repo, head = _commit(tmp_path, "feat: phase report")
    shallow = tmp_path / "shallow"
    _run("git", "clone", "--depth", "1", repo.as_uri(), str(shallow), cwd=tmp_path)
    with pytest.raises(SourceAcquisitionError, match="GIT_SOURCE_UNAVAILABLE"):
        git_source.capture_git(
            GitInput(kind="git", value=head, repository_path=str(shallow)),
            vault=tmp_path / "vault", now=datetime.now(UTC),
        )


def test_quoted_multitoken_credential_value_is_redacted() -> None:
    sample = '{"password": "synthetic words for redaction", "format": "json"}'
    output = git_source.protect_text(sample)
    assert "synthetic" not in output and "words for redaction" not in output
    assert '"format": "json"' in output
