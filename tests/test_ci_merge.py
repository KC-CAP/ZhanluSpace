from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from zhanlu_worker import ci_merge, git_source
from zhanlu_worker.git import GitController, GitError
from zhanlu_worker.github import GitHubPullRequests
from zhanlu_worker.git_source import ForgeRevision
from zhanlu_worker.hermes import HermesAdapter, HermesConfig
from zhanlu_worker.protocol import GitInput
from zhanlu_worker.sources import SourceAcquisitionError

from .e2e.test_engineering_loop import _commit
from .e2e.test_personal_loop import FAKE_HERMES, _run, _vault


SHA = "e" * 40
OLD = "d" * 40


def github_payload(*, merged=True, target="main"):
    return {
        "action": "closed", "number": 34, "repository": {"full_name": "example/modeling"},
        "pull_request": {
            "number": 34, "merged": merged, "merge_commit_sha": SHA,
            "base": {"ref": target, "repo": {"full_name": "example/modeling"}},
        },
    }


def github_env(tmp_path, payload):
    event_path = tmp_path / "event.json"
    event_path.write_text(json.dumps(payload), encoding="utf-8")
    return {
        "GITHUB_EVENT_NAME": "pull_request_target", "GITHUB_EVENT_PATH": str(event_path),
        "GITHUB_REPOSITORY": "example/modeling", "ZHANLU_KNOWLEDGE_CI_ENABLED": "true",
    }


def test_disabled_path_never_needs_event_or_credentials():
    assert ci_merge.detect_events({"GITHUB_EVENT_PATH": "missing-file.json"}) == []


@pytest.mark.parametrize("payload", [github_payload(merged=False), github_payload(target="feature")])
def test_closed_unmerged_or_non_target_pr_does_not_start_import(tmp_path, payload):
    assert ci_merge.detect_events(github_env(tmp_path, payload)) == []


def test_github_event_is_pinned_to_the_merged_pr_and_sha(tmp_path):
    event, = ci_merge.detect_events(github_env(tmp_path, github_payload()))
    assert (event.ref.url, event.target, event.merge) == (
        "https://github.com/example/modeling/pull/34", "main", SHA,
    )


def test_gitlab_ignores_direct_push_and_rejects_mrs_landed_at_other_shas(monkeypatch, tmp_path):
    base = {"iid": 14, "target_branch": "main", "state": "merged", "target_project_id": 15}
    env = {
        "ZHANLU_KNOWLEDGE_CI_ENABLED": "true", "CI_PIPELINE_SOURCE": "push",
        "CI_SERVER_HOST": "gitlab.com", "CI_PROJECT_PATH": "example/sub/modeling", "CI_PROJECT_ID": "15",
        "CI_COMMIT_BRANCH": "main", "CI_COMMIT_SHA": SHA, "CI_COMMIT_BEFORE_SHA": OLD,
    }
    monkeypatch.setattr(ci_merge, "_git", lambda *args, **kw: SHA + "\n")
    rows = []
    monkeypatch.setattr(ci_merge, "_forge_request", lambda *args: rows)
    assert ci_merge.detect_events(env, tmp_path) == []
    rows[:] = [base | {"merge_commit_sha": OLD, "squash_commit_sha": SHA}]
    assert ci_merge.detect_events(env, tmp_path) == []
    rows[:] = [base | {"merge_commit_sha": SHA}]
    event, = ci_merge.detect_events(env, tmp_path)
    assert (event.ref.url, event.target, event.merge) == (
        "https://gitlab.com/example/sub/modeling/-/merge_requests/14", "main", SHA,
    )


def test_gitlab_mr_pipeline_never_queries_the_forge():
    assert ci_merge.detect_events({
        "ZHANLU_KNOWLEDGE_CI_ENABLED": "true", "CI_PIPELINE_SOURCE": "merge_request_event",
    }) == []


@pytest.mark.parametrize("action, expected", [("open", []), ("merge", [SHA])])
def test_gitcode_merge_event_uses_api_landed_sha_instead_of_the_preview_sha(tmp_path, monkeypatch, action, expected):
    event_file = tmp_path / "atomgit-event.json"
    event_file.write_text(json.dumps({
        "object_kind": "merge_request",
        "project": {"path_with_namespace": "example/modeling", "id": 11},
        "object_attributes": {
            "action": action, "iid": 12, "target_branch": "main", "target_project_id": 11,
        },
        "git_commit_no": OLD,
    }), encoding="utf-8")
    env = {
        "ZHANLU_KNOWLEDGE_CI_ENABLED": "true", "ZHANLU_ATOMGIT_EVENT_PATH": str(event_file),
        "ZHANLU_ATOMGIT_REPOSITORY": "example/modeling",
    }
    if action != "merge":
        def must_not_use_api(*args):
            pytest.fail("non-merge GitCode event called the API")
        monkeypatch.setattr(ci_merge, "_forge_revision", must_not_use_api)
    else:
        def revision(repo, ref, identity):
            assert ref.url == "https://gitcode.com/example/modeling/merge_requests/12"
            assert identity == "gitcode.com/example/modeling"
            return ForgeRevision(OLD, SHA, "feat: example", True, True, SHA, "main")
        monkeypatch.setattr(ci_merge, "_forge_revision", revision)
        monkeypatch.setattr(ci_merge, "_repo_identity", lambda _, **kwargs: "gitcode.com/example/modeling")
    assert [event.merge for event in ci_merge.detect_events(env, tmp_path)] == expected


def test_gitcode_api_requires_matching_project_public_visibility_and_merged_sha(tmp_path, monkeypatch):
    ref = git_source.parse_forge_ref("https://gitcode.com/example/modeling/merge_requests/12")
    project = {"full_name": "example/modeling", "id": 11, "private": 0, "public": 1}
    detail = {
        "number": 12, "state": "closed", "merged_at": "2026-12-08T13:01:00+08:00",
        "base": {"sha": SHA, "ref": "main", "repo": {"id": 11, "full_name": "example/modeling"}},
        "head": {"sha": "c" * 40, "repo": {"id": 11}},
        "visibility_reason": "public",
    }
    revision_data = {
        "iid": 12, "source_project_id": 11, "target_project_id": 11, "state": "merged", "target_branch": "main",
        "merge_commit_sha": SHA, "diff_refs": {"base_sha": OLD, "head_sha": "c" * 40},
    }
    def fake_api(path, version=5):
        return {
            (5, "repos/example/modeling"): project,
            (5, "repos/example/modeling/pulls/12"): detail,
            (4, "projects/example%2Fmodeling/merge_requests/12"): revision_data,
        }[version, path]
    monkeypatch.setattr(git_source, "_gitcode_json", fake_api, raising=False)
    assert ref is not None
    revision = git_source._forge_revision(tmp_path, ref, "gitcode.com/example/modeling")
    assert revision.integrated and revision.public and revision.merge == SHA
    project["public"] = 0
    assert not git_source._forge_revision(tmp_path, ref, "gitcode.com/example/modeling").public
    project["public"] = 1
    detail.pop("visibility_reason")
    assert not git_source._forge_revision(tmp_path, ref, "gitcode.com/example/modeling").public
    detail["visibility_reason"] = "public"
    detail["head"]["repo"]["id"] = revision_data["source_project_id"] = 13
    assert not git_source._forge_revision(tmp_path, ref, "gitcode.com/example/modeling").public
    revision_data["target_project_id"] = 14
    with pytest.raises(SourceAcquisitionError, match="metadata"):
        git_source._forge_revision(tmp_path, ref, "gitcode.com/example/modeling")


def test_direct_gitcode_sha_keeps_legacy_local_identity(tmp_path):
    repo, _ = _commit(tmp_path, "feat: phase report")
    before = git_source._repo_identity(repo)
    _run("git", "remote", "add", "origin", "https://gitcode.com/example/modeling.git", cwd=repo)
    assert git_source._repo_identity(repo) == before
    assert git_source._repo_identity(repo, include_gitcode=True) == "gitcode.com/example/modeling"


def test_ci_capture_checks_expected_sha_target_remote_ancestry_and_public_policy(tmp_path, monkeypatch):
    repo, head = _commit(tmp_path, "feat: phase report")
    vault = _vault(tmp_path)
    parent = _run("git", "rev-parse", "HEAD^", cwd=repo).stdout.strip()
    _run("git", "remote", "add", "origin", "https://github.com/example/modeling.git", cwd=repo)
    _run("git", "update-ref", "refs/remotes/origin/main", parent, cwd=repo)
    change = GitInput(kind="git", value="https://github.com/example/modeling/pull/34", repository_path=str(repo))
    revision = ForgeRevision(parent, head, "feat: phase report", True, True, head, "main")
    monkeypatch.setattr(git_source, "_forge_revision", lambda *args: revision)
    now = datetime(2026, 12, 8, tzinfo=UTC)
    with pytest.raises(SourceAcquisitionError, match="target branch"):
        git_source.capture_git(change, vault=vault, now=now, expected_merge=("main", head))
    _run("git", "update-ref", "refs/remotes/origin/main", head, cwd=repo)
    with pytest.raises(SourceAcquisitionError, match="metadata"):
        git_source.capture_git(change, vault=vault, now=now, expected_merge=("main", SHA))
    revision = replace(revision, public=False)
    with pytest.raises(SourceAcquisitionError, match="public"):
        git_source.capture_git(change, vault=vault, now=now, expected_merge=("main", head))
    revision = replace(revision, public=True)
    source = git_source.capture_git(change, vault=vault, now=now, expected_merge=("main", head))
    assert source.git.integrated and source.git.head == head


@pytest.mark.parametrize("fail_first_create", [False, True])
def test_ci_publishes_draft_only_and_retries_without_a_duplicate(tmp_path, monkeypatch, fail_first_create):
    repo, head = _commit(tmp_path, "feat: phase report")
    vault = _vault(tmp_path)
    parent = _run("git", "rev-parse", "HEAD^", cwd=repo).stdout.strip()
    initial = _run("git", "rev-parse", "main", cwd=vault).stdout.strip()
    remote = tmp_path / "vault-remote.git"
    _run("git", "clone", "--bare", str(vault), str(remote), cwd=tmp_path)
    _run("git", "remote", "add", "origin", str(remote), cwd=vault)
    _run("git", "remote", "add", "origin", "https://github.com/example/modeling.git", cwd=repo)
    _run("git", "update-ref", "refs/remotes/origin/main", head, cwd=repo)
    monkeypatch.setattr(
        git_source, "_forge_revision", lambda *args: ForgeRevision(parent, head, "feat: phase report", True, True, head, "main"),
    )

    class LocalRemote(ci_merge.GitController):
        def _run(self, *args):
            if args[:2] == ("remote", "get-url"):
                return subprocess.CompletedProcess(args, 0, "https://github.com/example/vault.git\n", "")
            return super()._run(*args)

    monkeypatch.setattr(ci_merge, "GitController", LocalRemote)
    creations = []
    url = "https://github.com/example/vault/pull/9"
    exists = False

    def forge_cli(self, *args, check=True):
        nonlocal exists
        if args[:2] == ("pr", "list"):
            assert args[args.index("--state") + 1] == "all"
            rows = [{"url": "https://github.com/example/vault/pull/8", "isCrossRepository": True}]
            if exists:
                rows.append({"url": url, "isCrossRepository": False})
            return subprocess.CompletedProcess(args, 0, json.dumps(rows), "")
        assert args[:2] == ("pr", "create") and "--draft" in args
        assert args[args.index("--base") + 1] == "main"
        body = args[args.index("--body") + 1]
        assert "## " in body and "Changed files" in body and "knowledge/dev/" in body
        assert "https://github.com/example/modeling/pull/34" in body and head in body
        creations.append(args)
        if fail_first_create and len(creations) == 1:
            return subprocess.CompletedProcess(args, 1, "", "simulated interruption")
        exists = True
        return subprocess.CompletedProcess(args, 0, f"{url}\n", "")

    monkeypatch.setattr(GitHubPullRequests, "_run", forge_cli)
    adapter = HermesAdapter(HermesConfig(
        executable=sys.executable, launcher_args=(str(FAKE_HERMES),),
        environment={"FAKE_HERMES_MODE": "engineering"},
    ))
    event = ci_merge.MergeEvent(ci_merge.ForgeRef("github.com", "example/modeling", 34), "main", head)
    if fail_first_create:
        with pytest.raises(SourceAcquisitionError, match="GITHUB_PR_CREATE_FAILED"):
            ci_merge.import_merge(repo, vault, "example/vault", event, adapter)
    result = ci_merge.import_merge(repo, vault, "example/vault", event, adapter)
    assert result["outcome"] == ("recovered" if fail_first_create else "ready")
    assert result["pr_url"] == url
    assert ci_merge.import_merge(repo, vault, "example/vault", event, None) == {
        "outcome": "already_proposed", "pr_url": url,
    }
    assert len(creations) == (2 if fail_first_create else 1)
    assert _run("git", "rev-parse", "main", cwd=remote).stdout.strip() == initial
    branches = _run("git", "for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=remote).stdout.splitlines()
    proposal, = [item for item in branches if item != "main"]
    assert "knowledge/dev/" in _run("git", "diff", "--name-only", "main", proposal, cwd=remote).stdout


def test_ci_cli_is_a_noop_without_the_enable_switch(tmp_path):
    env = os.environ | {"GITHUB_EVENT_NAME": "pull_request_target", "GITHUB_EVENT_PATH": "missing.json"}
    env.pop("ZHANLU_KNOWLEDGE_CI_ENABLED", None)
    result = subprocess.run(
        [sys.executable, "-m", "zhanlu_worker.ci_merge"], cwd=tmp_path, env=env,
        capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["outcome"] == "skipped"


def test_recovery_rejects_unrelated_earlier_commit_on_the_contribution_branch(tmp_path):
    vault = _vault(tmp_path)
    remote = tmp_path / "vault-remote.git"
    _run("git", "clone", "--bare", str(vault), str(remote), cwd=tmp_path)
    _run("git", "remote", "add", "origin", str(remote), cwd=vault)
    branch = "knowledge/20261208-ci-" + "a" * 32
    _run("git", "switch", "-c", branch, cwd=vault)
    (vault / "unrelated.txt").write_text("do not publish", encoding="utf-8")
    _run("git", "add", "unrelated.txt", cwd=vault)
    _run("git", "commit", "-m", "unrelated ancestor", cwd=vault)
    (vault / "knowledge" / "fixture.md").write_text("# Knowledge", encoding="utf-8")
    _run("git", "add", "knowledge/fixture.md", cwd=vault)
    _run("git", "commit", "-m", "knowledge: ingest fixture", "-m", "Source: source:fixture", cwd=vault)
    _run("git", "push", "origin", branch, cwd=vault)
    _run("git", "switch", "main", cwd=vault)
    with pytest.raises(GitError, match="trusted Vault main"):
        GitController(vault, proposal_branch=branch).recover_ci_branch("fixture", "source:fixture")


def test_ci_templates_admit_only_opted_in_post_merge_jobs():
    templates = Path(__file__).resolve().parents[1] / "integrations" / "ci"
    # BaseLoader reads 'on' as a string, consistent with GitHub Actions' YAML parser.
    github = yaml.load((templates / "github-post-merge.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert github["on"] == {"pull_request_target": {"types": ["closed"]}}
    job = github["jobs"]["knowledge"]
    assert "vars.ZHANLU_KNOWLEDGE_CI_ENABLED == 'true'" in job["if"]
    assert "github.event.pull_request.merged == true" in job["if"]
    assert job["steps"][0]["run"] == "python -I -m zhanlu_worker.ci_merge"
    assert not any("uses" in step for step in job["steps"])  # never check out or run source code
    gitlab = yaml.safe_load((templates / "gitlab-post-merge.yml").read_text(encoding="utf-8"))["zhanlu_knowledge"]
    assert gitlab["variables"]["GIT_STRATEGY"] == "none"
    assert 'CI_PIPELINE_SOURCE == "push"' in gitlab["rules"][0]["if"]
    assert 'ZHANLU_KNOWLEDGE_CI_ENABLED == "true"' in gitlab["rules"][0]["if"]
    assert '$ZHANLU_CI_TARGET_BRANCH == null' in gitlab["rules"][0]["if"]
    assert gitlab["rules"][0]["when"] == "always"
    assert gitlab["rules"][-1] == {"when": "never"}
    assert gitlab["script"] == ["python -I -m zhanlu_worker.ci_merge"]
    atomgit = yaml.load((templates / "gitcode-post-merge.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert atomgit["on"] == {"pull_request_target": {"types": ["merge"]}}
    job = atomgit["jobs"]["knowledge"]
    assert "vars.ZHANLU_KNOWLEDGE_CI_ENABLED == 'true'" in job["if"]
    assert job["steps"][0]["run"] == "python -I -m zhanlu_worker.ci_merge"
    assert not any("uses" in step for step in job["steps"])


def test_ci_hermes_needs_a_dedicated_launcher_and_drops_forge_tokens(monkeypatch):
    monkeypatch.delenv("ZHANLU_CI_HERMES_EXECUTABLE", raising=False)
    with pytest.raises(SourceAcquisitionError, match="launcher"):
        ci_merge._ci_hermes()
    monkeypatch.setenv("ZHANLU_CI_HERMES_EXECUTABLE", sys.executable)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fixture-model-token")
    monkeypatch.setenv("GH_TOKEN", "fixture-vault-token")
    monkeypatch.setenv("GITLAB_TOKEN", "fixture-read-token")
    monkeypatch.setenv("GITCODE_TOKEN", "fixture-read-token")
    config = ci_merge._ci_hermes().config
    assert config.executable == sys.executable and not config.inherit_environment
    assert config.environment["DEEPSEEK_API_KEY"] == "fixture-model-token"
    assert not {"GH_TOKEN", "GITLAB_TOKEN", "GITCODE_TOKEN"} & config.environment.keys()
