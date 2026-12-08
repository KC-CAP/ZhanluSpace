from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from .test_personal_loop import FAKE_HERMES, _run, _vault


def _commit(tmp_path: Path, message: str) -> tuple[Path, str]:
    repo = tmp_path / "project"
    repo.mkdir()
    _run("git", "init", "-b", "main", cwd=repo)
    _run("git", "config", "user.name", "Fixture", cwd=repo)
    _run("git", "config", "user.email", "fixture@example.invalid", cwd=repo)
    _run("git", "commit", "--allow-empty", "-m", "chore: initialize", cwd=repo)
    (repo / "report.py").write_text("class PhaseReport:\n    show_breakdown = True\n", encoding="utf-8")
    _run("git", "add", "report.py", cwd=repo)
    _run("git", "commit", "-m", message, cwd=repo)
    return repo, _run("git", "rev-parse", "HEAD", cwd=repo).stdout.strip()


def _request(vault: Path, action: dict, *, hermes_mode: str = "engineering") -> tuple[int, list[dict]]:
    request = {"version": 1, "job_id": str(uuid4()), "vault_path": str(vault), **action}
    env = os.environ | {
        "ZHANLU_HERMES_EXECUTABLE": sys.executable,
        "ZHANLU_HERMES_LAUNCHER_ARGS": json.dumps([str(FAKE_HERMES)]),
        "FAKE_HERMES_MODE": hermes_mode,
    }
    process = subprocess.run(
        [sys.executable, "-m", "zhanlu_worker"],
        input=json.dumps(request) + "\n", cwd=vault, env=env,
        text=True, encoding="utf-8", capture_output=True, timeout=30,
    )
    return process.returncode, [json.loads(line) for line in process.stdout.splitlines()]


@pytest.mark.parametrize(("library", "template", "heading"), [
    ("dev", "feature@1", "实现与影响"),
    ("tech-stack", "concept@1", "定义与别名"),
    ("debug", "debug-case@1", "修复与回归"),
])
def test_selected_material_library_has_its_own_template(
    tmp_path: Path, library: str, template: str, heading: str,
) -> None:
    vault = _vault(tmp_path)
    material = tmp_path / "phase-report.md"
    material.write_text("Separately measured phases allow readers to compare workload latency.", encoding="utf-8")
    code, events = _request(vault, {"type": "start", "input": {
        "kind": "file", "value": str(material), "library": library,
    }}, hermes_mode=f"material-{library}")
    assert code == 0, events
    result = events[-1]["result"]
    assert result["outcome"] == "ready"
    note, = [path for path in result["changed_files"] if path.startswith(f"knowledge/{library}/")]
    assert note.endswith("/Phase-based workload latency.md")
    assert not (vault / note).exists()
    code, events = _request(vault, {
        "type": "confirm", "branch": result["branch"], "expected_head": result["head"],
    })
    assert code == 0 and events[-1]["result"]["outcome"] == "merged"
    body = (vault / note).read_text(encoding="utf-8")
    assert f"template: {template}" in body
    assert f"## {heading}\n\nSeparately measured" in body
    assert "sources/files/" in "\n".join(result["changed_files"])
    evidence, = [p for p in result["changed_files"] if p.startswith("sources/files/") and p.endswith("/source.md")]
    assert f"[[{evidence.removesuffix('.md')}|phase-report.md]]" in body
    assert "入库不等于事实复核" in body
    assert note.removesuffix(".md") in (vault / f"_meta/sections/{library}.md").read_text(encoding="utf-8")
    assert "从问题进入" in (vault / "_meta/index.md").read_text(encoding="utf-8")


def test_material_cannot_create_a_note_in_a_different_library(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    material = tmp_path / "phase-report.md"
    material.write_text("Separately measured phases allow readers to compare workload latency.", encoding="utf-8")
    code, events = _request(vault, {"type": "start", "input": {
        "kind": "file", "value": str(material), "library": "debug",
    }}, hermes_mode="material-dev")
    assert code == 1, events
    assert events[-1]["code"] == "ENGINEERING_PROPOSAL_INVALID"
    assert not list((vault / "knowledge").glob("**/phase-latency.md"))


@pytest.mark.parametrize(("subject", "library", "template", "heading"), [
    ("feat: phase report", "dev", "feature@1", "设计与取舍"),
    ("fix: phase report", "debug", "debug-case@1", "根因"),
])
def test_git_proposal_uses_library_template_and_requires_confirmation(
    tmp_path: Path, subject: str, library: str, template: str, heading: str,
) -> None:
    vault = _vault(tmp_path)
    repo, sha = _commit(tmp_path, subject)
    initial_head = _run("git", "rev-parse", "HEAD", cwd=vault).stdout.strip()
    data = {"kind": "git", "value": sha, "repository_path": str(repo)}

    code, events = _request(vault, {"type": "start", "input": data})
    assert code == 0, events
    proposal = events[-1]["result"]
    assert proposal["outcome"] == "ready"
    assert _run("git", "rev-parse", "HEAD", cwd=vault).stdout.strip() == initial_head
    note, = [path for path in proposal["changed_files"] if path.startswith(f"knowledge/{library}/")]
    body = _run("git", "show", f"{proposal['head']}:{note}", cwd=vault).stdout
    assert f"template: {template}" in body
    assert f"## {heading}\n\n未知" in body
    source, = [path for path in proposal["changed_files"] if path.startswith("sources/git/")]
    source_text = _run("git", "show", f"{proposal['head']}:{source}", cwd=vault).stdout
    assert sha in source_text and "show_breakdown = True" not in source_text

    code, events = _request(vault, {
        "type": "confirm", "branch": proposal["branch"], "expected_head": proposal["head"],
    })
    assert code == 0 and events[-1]["result"]["outcome"] == "merged"
    code, events = _request(vault, {"type": "start", "input": data})
    assert code == 0 and events[-1]["result"]["outcome"] == "no_change"
    assert _run("git", "rev-parse", "HEAD", cwd=repo).stdout.strip() == sha


def test_context_from_another_head_is_rejected(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    repo, sha = _commit(tmp_path, "feat: phase report")
    code, events = _request(vault, {"type": "start", "input": {
        "kind": "git", "value": sha, "repository_path": str(repo),
        "context": {"repository_path": str(repo), "head": "0" * 40, "summary": "A different revision."},
    }})
    assert code == 1
    assert events[-1]["code"] == "GIT_CONTEXT_MISMATCH"


def test_agent_summary_enriches_the_same_note_and_keeps_sections(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    repo, sha = _commit(tmp_path, "feat: phase report")
    data = {"kind": "git", "value": sha, "repository_path": str(repo)}
    code, events = _request(vault, {"type": "start", "input": data})
    assert code == 0, events
    first = events[-1]["result"]
    note, = [path for path in first["changed_files"] if path.startswith("knowledge/dev/")]
    before = _run("git", "show", f"{first['head']}:{note}", cwd=vault).stdout
    code, events = _request(vault, {
        "type": "confirm", "branch": first["branch"], "expected_head": first["head"],
    })
    assert code == 0, events

    data["context"] = {
        "repository_path": str(repo), "head": sha,
        "summary": "Developer reviewed the invariant. Internal transcript not for archival.",
    }
    code, events = _request(vault, {"type": "start", "input": data})
    assert code == 0, events
    second = events[-1]["result"]
    assert [path for path in second["changed_files"] if path.startswith("knowledge/dev/")] == [note]
    after = _run("git", "show", f"{second['head']}:{note}", cwd=vault).stdout
    assert [line for line in before.splitlines() if line.startswith("## ")] == [
        line for line in after.splitlines() if line.startswith("## ")
    ]
    assert "overlapping phases must not be added" in after
    for path in second["changed_files"]:
        assert "Internal transcript not for archival" not in _run("git", "show", f"{second['head']}:{path}", cwd=vault).stdout


def test_team_local_source_stays_out_of_git_and_default_search(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    repo, sha = _commit(tmp_path, "feat: phase report")
    before = _run("git", "show-ref", "--heads", cwd=vault).stdout
    code, events = _request(vault, {"type": "start", "mode": "team", "input": {
        "kind": "git", "value": sha, "repository_path": str(repo),
    }})
    assert code == 0, events[-1]
    result = events[-1]["result"]
    assert result["outcome"] == "draft"
    assert ".knowledge-runtime/jobs/" in result["ingest_manifest"]
    assert (vault / result["ingest_manifest"]).is_file()
    assert _run("git", "show-ref", "--heads", cwd=vault).stdout == before
    assert not list((vault / "knowledge").rglob("*.md"))


def test_cli_import_and_lookup_use_reviewed_main(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    repo, sha = _commit(tmp_path, "feat: phase report")
    env = os.environ | {
        "ZHANLU_HERMES_EXECUTABLE": sys.executable,
        "ZHANLU_HERMES_LAUNCHER_ARGS": json.dumps([str(FAKE_HERMES)]),
        "FAKE_HERMES_MODE": "engineering",
    }

    def cli(*args: str, input_text: str = "") -> list[dict]:
        run = subprocess.run(
            [sys.executable, "-m", "zhanlu_worker", *args],
            cwd=vault, input=input_text, env=env, text=True,
            encoding="utf-8", capture_output=True, timeout=30,
        )
        assert run.returncode == 0, run.stdout or run.stderr
        return [json.loads(line) for line in run.stdout.splitlines()]

    result = cli("git-import", "--vault", str(vault), "--repo", str(repo), "--ref", sha)[-1]["result"]
    assert result["outcome"] == "ready"
    assert cli("search", "--vault", str(vault), "--query", "phase", "--library", "dev")[0]["results"] == []
    cli("confirm", "--vault", str(vault), "--branch", result["branch"], "--head", result["head"])
    noise = vault / "knowledge" / "debug" / "unrelated.md"
    noise.write_text("# Unrelated\n\n" + "irrelevant " * 13_000, encoding="utf-8")
    _run("git", "add", "knowledge/debug/unrelated.md", cwd=vault)
    _run("git", "commit", "-m", "Add large unrelated fixture", cwd=vault)
    entry, = cli("search", "--vault", str(vault), "--query", "phase", "--library", "dev")[0]["results"]
    result = cli("get", "--vault", str(vault), "--id", entry["id"])[0]
    assert result["document"]["template"] == "feature@1"
    assert "## 设计与取舍" in result["document"]["body"]


def test_concept_relation_is_resolved_in_the_same_change(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    repo, sha = _commit(tmp_path, "feat: phase report with concepts")
    code, events = _request(vault, {"type": "start", "input": {
        "kind": "git", "value": sha, "repository_path": str(repo),
    }})
    assert code == 0, events[-1]
    result = events[-1]["result"]
    concept, = [path for path in result["changed_files"] if path.startswith("knowledge/tech-stack/")]
    feature, = [path for path in result["changed_files"] if path.startswith("knowledge/dev/")]
    body = _run("git", "show", f"{result['head']}:{feature}", cwd=vault).stdout
    assert "[[" + concept.removesuffix(".md") + "|" in body
    assert "template: concept@1" in _run("git", "show", f"{result['head']}:{concept}", cwd=vault).stdout


def test_richer_draft_invalidates_an_earlier_unconfirmed_proposal(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    repo, sha = _commit(tmp_path, "feat: phase report")
    data = {"kind": "git", "value": sha, "repository_path": str(repo)}
    code, events = _request(vault, {"type": "start", "input": data})
    assert code == 0, events[-1]
    old = events[-1]["result"]
    data["context"] = {
        "repository_path": str(repo), "head": sha, "summary": "Developer reviewed the invariant. Different naming.",
    }
    code, events = _request(vault, {"type": "start", "input": data})
    assert code == 0, events[-1]
    new = events[-1]["result"]
    assert new["head"] != old["head"]
    assert [file for file in new["changed_files"] if file.startswith("knowledge/dev/")] == [
        file for file in old["changed_files"] if file.startswith("knowledge/dev/")
    ]
    code, events = _request(vault, {
        "type": "confirm", "branch": old["branch"], "expected_head": old["head"],
    })
    assert code == 1 and events[-1]["code"] == "STALE_ENGINEERING_PROPOSAL"
    code, events = _request(vault, {
        "type": "confirm", "branch": new["branch"], "expected_head": new["head"],
    })
    assert code == 0, events[-1]


def test_unignored_runtime_is_refused_before_writing_evidence(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    settings = vault / ".gitignore"
    settings.write_text(settings.read_text().replace(".knowledge-runtime/\n", ""), encoding="utf-8")
    _run("git", "add", ".gitignore", cwd=vault)
    _run("git", "commit", "-m", "Legacy fixture", cwd=vault)
    repo, sha = _commit(tmp_path, "feat: phase report")
    code, events = _request(vault, {"type": "start", "input": {
        "kind": "git", "value": sha, "repository_path": str(repo),
    }})
    assert code == 1 and events[-1]["code"] == "GIT_RUNTIME_NOT_PRIVATE"
    assert not (vault / ".knowledge-runtime").exists()


def test_one_primary_note_per_feature(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    repo, sha = _commit(tmp_path, "feat: phase report duplicate feature")
    code, events = _request(vault, {"type": "start", "input": {
        "kind": "git", "value": sha, "repository_path": str(repo),
    }})
    assert code == 1 and events[-1]["code"] == "ENGINEERING_PROPOSAL_INVALID"


def test_unrelated_feature_cannot_modify_existing_note_without_user_binding(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    repo, sha = _commit(tmp_path, "feat: phase report")
    data = {"kind": "git", "value": sha, "repository_path": str(repo)}
    code, events = _request(vault, {"type": "start", "input": data})
    assert code == 0, events[-1]
    first = events[-1]["result"]
    code, _events = _request(vault, {
        "type": "confirm", "branch": first["branch"], "expected_head": first["head"],
    })
    assert code == 0
    (repo / "report.py").write_text("class PhaseReport:\n    show_breakdown = False\n", encoding="utf-8")
    _run("git", "add", "report.py", cwd=repo)
    _run("git", "commit", "-m", "feat: phase report unrelated supplement", cwd=repo)
    data["value"] = _run("git", "rev-parse", "HEAD", cwd=repo).stdout.strip()
    code, events = _request(vault, {"type": "start", "input": data})
    assert code == 1 and events[-1]["code"] == "ENGINEERING_PROPOSAL_INVALID", events[-1]
