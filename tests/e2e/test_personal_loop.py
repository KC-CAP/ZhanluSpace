from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from zhanlu_worker.validation import validate_vault


ROOT = Path(__file__).parents[2]
SOURCE = ROOT / "tests" / "fixtures" / "e2e" / "source.md"
FAKE_HERMES = ROOT / "tests" / "fixtures" / "bin" / "fake-hermes.py"


def _run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(args),
        cwd=cwd,
        check=True,
        text=True,
        encoding="utf-8",
        capture_output=True,
        shell=False,
    )


def _vault(tmp_path: Path) -> Path:
    vault = tmp_path / "vault"
    shutil.copytree(ROOT / "vault-template", vault)
    _run("git", "init", "-b", "main", cwd=vault)
    _run("git", "config", "user.name", "Zhanlu E2E", cwd=vault)
    _run("git", "config", "user.email", "e2e@example.invalid", cwd=vault)
    _run("git", "add", ".", cwd=vault)
    _run("git", "commit", "-m", "Initialize knowledge vault", cwd=vault)
    return vault


def _import(
    vault: Path,
    job_id: str,
    *,
    source: Path = SOURCE,
    mode: str = "dynamic-create",
    expected_exit: int = 0,
) -> list[dict[str, object]]:
    request = {
        "version": 1,
        "type": "start",
        "job_id": job_id,
        "vault_path": str(vault),
        "input": {"kind": "file", "value": str(source)},
    }
    environment = os.environ.copy()
    environment.update(
        {
            "ZHANLU_HERMES_EXECUTABLE": sys.executable,
            "ZHANLU_HERMES_LAUNCHER_ARGS": json.dumps([str(FAKE_HERMES)]),
            "ZHANLU_HERMES_VERSION": "fake-e2e",
            "ZHANLU_HERMES_PROFILE": "deterministic-e2e",
            "FAKE_HERMES_MODE": mode,
        }
    )
    result = subprocess.run(
        [sys.executable, "-m", "zhanlu_worker"],
        input=json.dumps(request) + "\n",
        cwd=vault,
        env=environment,
        check=False,
        text=True,
        encoding="utf-8",
        capture_output=True,
        shell=False,
        timeout=30,
    )
    assert result.returncode == expected_exit, f"stdout={result.stdout}\nstderr={result.stderr}"
    return [json.loads(line) for line in result.stdout.splitlines() if line]


def test_personal_file_import_is_merged_valid_and_idempotent(tmp_path: Path) -> None:
    vault = _vault(tmp_path)

    first = _import(vault, "11111111-1111-4111-8111-111111111111")

    assert [event["state"] for event in first if event["type"] == "state"] == [
        "queued",
        "acquiring",
        "extracting",
        "compiling",
        "validating",
        "committed",
        "merged",
    ]
    assert first[-1]["type"] == "completed"
    assert first[-1]["result"]["outcome"] == "merged"
    assert _run("git", "branch", "--show-current", cwd=vault).stdout.strip() == "main"
    assert not _run("git", "status", "--porcelain", cwd=vault).stdout
    assert validate_vault(vault).ok

    second = _import(vault, "22222222-2222-4222-8222-222222222222")

    assert second[-1]["type"] == "completed"
    assert second[-1]["result"]["outcome"] == "no_change"
    assert len(list((vault / "knowledge").rglob("*.md"))) == 1
    assert len(list((vault / "sources").rglob("source.md"))) == 1
    assert not _run("git", "status", "--porcelain", cwd=vault).stdout


def test_vault_template_sets_a_knowledge_only_graph(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    graph = json.loads((vault / ".obsidian" / "graph.json").read_text(encoding="utf-8"))
    assert graph["search"] == r"path:/^knowledge\/.*\.md$/"
    assert graph["hideUnresolved"] is True
    assert graph["showAttachments"] is False
    assert graph["showTags"] is False


def test_archive_keeps_exact_bytes_in_git(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    _run("git", "config", "core.autocrlf", "true", cwd=vault)
    source = tmp_path / "incoming.md"
    original = b"\xef\xbb\xbf# Retrieval\r\n\r\nEvidence and implementation details.\r\n"
    source.write_bytes(original)

    events = _import(vault, "33333333-3333-4333-8333-333333333333", source=source)
    assert events[-1]["type"] == "completed"
    archive, = (vault / "sources").rglob("original.md.txt")
    assert archive.read_bytes() == original
    blob = subprocess.check_output(
        ["git", "show", f"HEAD:{archive.relative_to(vault).as_posix()}"], cwd=vault
    )
    assert blob == original


def test_later_chunk_failure_does_not_write_to_vault(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    head = _run("git", "rev-parse", "HEAD", cwd=vault).stdout
    source = tmp_path / "long.md"
    source.write_text("# Long doc\n\n" + "Evidence for retrieval approaches. " * 2000, encoding="utf-8")
    events = _import(
        vault, "55555555-5555-4555-8555-555555555555",
        source=source, mode="long-error", expected_exit=1,
    )

    assert events[-1]["code"] == "HERMES_FAILED"
    assert "2/" in events[-1]["message"]
    assert _run("git", "rev-parse", "HEAD", cwd=vault).stdout == head
    assert not _run("git", "status", "--porcelain", cwd=vault).stdout
    assert not list((vault / "knowledge").rglob("*.md"))


def test_long_import_writes_one_merged_change_set(tmp_path: Path) -> None:
    vault = _vault(tmp_path)
    source = tmp_path / "long.txt"
    original = b"Retrieval methods\r\n\r\n" + b"Evidence for retrieval approaches. " * 2000
    source.write_bytes(original)
    events = _import(
        vault, "66666666-6666-4666-8666-666666666666", source=source, mode="long-merge",
    )

    assert events[-1]["result"]["outcome"] == "merged"
    notes = vault / "knowledge" / "methods"
    assert sorted(path.stem for path in notes.glob("*.md")) == ["hybrid-retrieval", "ranking"]
    assert "Use lexical scores" in (notes / "hybrid-retrieval.md").read_text(encoding="utf-8")
    assert "[[knowledge/methods/hybrid-retrieval|Hybrid retrieval]]" in (
        notes / "ranking.md"
    ).read_text(encoding="utf-8")
    archive, = (vault / "sources").rglob("original.txt")
    assert archive.read_bytes() == original
    assert validate_vault(vault).ok
