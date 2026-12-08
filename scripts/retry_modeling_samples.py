"""Recheck failed real samples from a local Modeling demo without duplicating successful notes."""

from __future__ import annotations

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from verify_modeling_vault import Replay, SAMPLES, git, note_prose, write_report
from zhanlu_worker.__main__ import build_runner
from zhanlu_worker.git_source import capture_git
from zhanlu_worker.hermes import select_context
from zhanlu_worker.proposals import CompilationProposal
from zhanlu_worker.protocol import ConfirmRequest, GitInput, StartRequest
from zhanlu_worker.vault import build_vault_index


def checksum(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def retry(repo: Path, vault: Path, *, prepare_only: bool, library: str | None = None) -> bool:
    if vault == repo or vault.is_relative_to(repo) or git(vault, "remote"):
        raise ValueError("Retry requires a separate, local-only demo Vault")
    runtime = vault / ".knowledge-runtime" / "validation"
    result_file = runtime / "results.json"
    journal = json.loads(result_file.read_text(encoding="utf-8"))
    rows = journal["samples"] if isinstance(journal, dict) else journal
    if not prepare_only and (not isinstance(journal, dict) or git(vault, "status", "--porcelain")):
        raise ValueError("Wait for the original demo to complete and leave a clean worktree")
    runner = build_runner()
    retries = runtime / "retries"
    retries.mkdir(exist_ok=True)
    confirmed = {r["reference"] for r in rows if r["path"] == "git" and r["outcome"] == "merged"}
    samples = {git(repo, "rev-parse", f"{short}^{{commit}}") for shas in SAMPLES.values() for short in shas}
    failed = {r["reference"]: r for r in rows if r["path"] == "git" and r["reference"] in samples - confirmed
              and (library is None or r["library"] == library)}
    baseline = list(build_vault_index(vault).knowledge.values())
    adapter = Replay(runner.hermes)
    runner.hermes = adapter

    def prepare(head: str) -> None:
        path = retries / f"{head}.json"
        if path.exists():
            return
        try:
            source = capture_git(GitInput(kind="git", value=head, repository_path=str(repo)),
                                 vault=vault, now=datetime.now(UTC))
            selected = select_context(source.normalized_text, baseline)
            work = retries / head
            work.mkdir(exist_ok=True)
            proposal = adapter.live.compile(source, selected, work)
            path.write_text(json.dumps({"digest": checksum(source.normalized_text),
                                        "proposal": proposal.model_dump(mode="json")},
                                       ensure_ascii=False), encoding="utf-8")
            print(f"Prepared retry for {head[:9]}", flush=True)
        except Exception as error:
            print(f"Retry preparation {head[:9]}: {getattr(error, 'code', type(error).__name__)}", flush=True)

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(prepare, failed))
    if prepare_only:
        return all((retries / f"{head}.json").exists() for head in failed)

    for head, row in failed.items():
        git_input = GitInput(kind="git", repository_path=str(repo), value=head)
        source = capture_git(git_input, vault=vault, now=datetime.now(UTC))
        path = retries / f"{head}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["digest"] == checksum(source.normalized_text):
                adapter.responses[source.source_id] = (
                    source.normalized_text, CompilationProposal.model_validate(data["proposal"]),
                )
        opts = {"version": 1, "vault_path": str(vault), "job_id": uuid4(), "mode": "personal"}
        event = runner.handle(StartRequest(type="start", input=git_input, **opts), lambda _: None)
        attempt = {k: v for k, v in row.items() if k in {"outcome", "error", "detail", "initial"}}
        row.setdefault("previous_attempts", []).append(attempt)
        if event.type == "completed":
            result = event.result
            row["initial"] = row["outcome"] = result.outcome
            row["notes"] = [p for p in result.changed_files if p.startswith("knowledge/")]
            row["manifest"] = result.ingest_manifest
            if result.outcome == "ready":
                event = runner.handle(ConfirmRequest(
                    type="confirm", branch=result.branch, expected_head=result.head, **opts,
                ), lambda _: None)
        if event.type == "completed":
            row["outcome"] = event.result.outcome
            row.pop("error", None)
            row.pop("detail", None)
        else:
            row |= {"outcome": "error", "error": event.code, "detail": event.message}
        print(f"Retry {head[:9]}: {row['outcome']} {row.get('error', '')}", flush=True)
    for row in rows:
        if row["path"] == "git+agent" and row["outcome"] == "merged":
            before = runtime / "git-only.md"
            after = runtime / "git-with-context.md"
            row["body_changed"] = before.is_file() and after.is_file() and (
                note_prose(before.read_text(encoding="utf-8"), before) !=
                note_prose(after.read_text(encoding="utf-8"), after)
            )
    return write_report(vault, journal["source_head"], rows, frozen_context=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--prepare-only", action="store_true", help="Call Hermes without changing formal notes")
    parser.add_argument("--library", choices=("dev", "debug"))
    args = parser.parse_args()
    raise SystemExit(0 if retry(args.repo.resolve(strict=True), args.vault.resolve(strict=True),
                                prepare_only=args.prepare_only, library=args.library) else 1)
