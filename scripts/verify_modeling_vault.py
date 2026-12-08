"""Build a local, disposable Modeling demo through the Worker (no remote, no push)."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from zhanlu_worker.__main__ import build_runner
from zhanlu_worker.engineering import SECTIONS
from zhanlu_worker.git_source import capture_git, protect_text
from zhanlu_worker.hermes import select_context
from zhanlu_worker.protocol import ConfirmRequest, GitInput, StartRequest
from zhanlu_worker.vault import RELATION_START, build_vault_index, parse_vault_text
from zhanlu_worker.validation import validate_vault


MATERIAL = {
    "tech-stack": [
        "docs/architecture/specs/inference-cost-model-attribution.md",
        "docs/architecture/specs/flash_attention_latency_coefficient.md",
    ],
    "dev": [
        "docs/architecture/decisions/2026-09-05-unified-parallel-strategy.md",
        "docs/architecture/specs/inference-explainability-report.md",
    ],
    "debug": [
        "docs/testing/reviews/2026-11-03-inference-anchor-recovery.md",
        "docs/testing/reviews/2026-11-03-pytest-collection-recovery.md",
    ],
}
SAMPLES = {
    "dev": "b8641509f b7e056cb1 0232ea18e ca010b18b a5e346dca b9ca5c40a 923fed2b6 8e6990c00 1215c4f3f 18854da4a".split(),
    "debug": "2855abd1e 61a44cb2e a749b1c27 407e45097 8b6bfc767 d42541ddc 437ef6383 388490049 0472e65a7 419c6d8e7".split(),
}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, encoding="utf-8",
        errors="replace", check=True,
    ).stdout.strip()


def note_prose(text: str, path: Path) -> str:
    return parse_vault_text(text, path).body.split(RELATION_START, 1)[0].strip()


class Replay:
    """Reuse an actual Hermes response; use the live adapter for changed inputs."""

    def __init__(self, live):
        self.live = live
        self.responses = {}

    def compile(self, source, context, job_dir):
        response = self.responses.pop(source.source_id, None)
        if response and response[0] == source.normalized_text:
            return response[1]
        return self.live.compile(source, context, job_dir)


def run(args: argparse.Namespace) -> bool:
    repo, vault = args.repo.resolve(strict=True), args.vault.resolve()
    if repo == vault or vault.is_relative_to(repo):
        raise ValueError("Choose a new vault outside the source repository")
    if vault.exists():
        raise ValueError("Refusing to overwrite an existing vault")
    root = Path(__file__).resolve().parents[1]
    source_head = git(repo, "rev-parse", "HEAD")
    samples = []
    for library, shas in SAMPLES.items():
        for short in shas:
            full = git(repo, "rev-parse", f"{short}^{{commit}}")
            git(repo, "merge-base", "--is-ancestor", full, source_head)
            assert len(git(repo, "rev-list", "--parents", "-n1", full).split()) == 2
            samples.append((library, full, protect_text(git(repo, "show", "-s", "--format=%s", full))))
    materials = [
        (lib, relative, (repo / relative).resolve(strict=True))
        for lib, paths in MATERIAL.items() for relative in paths
    ]
    shutil.copytree(root / "vault-template", vault)
    git(vault, "init", "-b", "main")
    git(vault, "config", "user.name", "Zhanlu Local Demo")
    git(vault, "config", "user.email", "demo@example.invalid")
    git(vault, "add", ".")
    git(vault, "commit", "-m", "Initialize local Modeling validation vault")
    runner = build_runner()
    adapter = Replay(runner.hermes)
    runner.hermes = adapter
    runtime = vault / ".knowledge-runtime" / "validation"
    runtime.mkdir(parents=True)
    rows: list[dict] = []

    def ingest(data: dict, phase: str, library: str, label: str, *, reference: str | None = None) -> dict:
        opts = {"version": 1, "vault_path": str(vault), "job_id": uuid4(), "mode": "personal"}
        event = runner.handle(StartRequest(type="start", input=data, **opts), lambda _: None)
        row = {"path": phase, "library": library, "label": label, "reference": reference}
        if event.type == "completed":
            row["initial"] = event.result.outcome
            result = event.result
            row["notes"] = [p for p in result.changed_files if p.startswith("knowledge/")]
            row["manifest"] = result.ingest_manifest
            if result.outcome == "ready":
                event = runner.handle(ConfirmRequest(
                    type="confirm", branch=result.branch, expected_head=result.head, **opts,
                ), lambda _: None)
            if event.type == "completed":
                row["outcome"] = event.result.outcome
        if event.type == "error":
            row |= {"outcome": "error", "error": event.code, "detail": event.message}
        rows.append(row)
        (runtime / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{phase} {library} {reference[:9] if reference else label}: {row['outcome']} {row.get('error', '')}", flush=True)
        return row

    for lib, label, path in materials:
        ingest({"kind": "file", "value": str(path), "library": lib}, "file", lib, label)

    baseline = list(build_vault_index(vault).knowledge.values())

    def compile_sample(sample):
        _, head, _ = sample
        model_input = GitInput(kind="git", repository_path=str(repo), value=head)
        source = capture_git(model_input, vault=vault, now=datetime.now(UTC))
        context = select_context(source.normalized_text, baseline)
        work = runtime / head
        work.mkdir()
        proposal = adapter.live.compile(source, context, work)
        return source, proposal

    with ThreadPoolExecutor(max_workers=args.frozen_context_workers or 1) as pool:
        pending = [pool.submit(compile_sample, sample) for sample in samples] if args.frozen_context_workers else []
        for slot, (library, sha, subject) in enumerate(samples):
            if pending:
                try:
                    source, proposal = pending[slot].result()
                except Exception as error:
                    # The live Worker reports any retry failure via the public protocol.
                    print(f"Git {sha[:9]} precompile: {getattr(error, 'code', type(error).__name__)}; retrying", flush=True)
                else:
                    adapter.responses[source.source_id] = source.normalized_text, proposal
            ingest({"kind": "git", "repository_path": str(repo), "value": sha},
                   "git", library, subject, reference=sha)

    compare = next((r for r in rows if r["reference"] and r["reference"].startswith("b8641509f")
                    and r["outcome"] == "merged"), None)
    if compare and compare["notes"]:
        note = vault / compare["notes"][0]
        before = note.read_text(encoding="utf-8")
        (runtime / "git-only.md").write_text(before, encoding="utf-8")
        head = compare["reference"]
        result = ingest({
            "kind": "git", "repository_path": str(repo), "value": head,
            "context": {"repository_path": str(repo), "head": head, "summary": (
                "这是本轮复核人员提供的补充阅读提示，不是历史作者或历史 Agent 对话，也没有执行测试。"
                "请将状态切换和查询过滤分开说明：调用方改变规则的启用状态后，默认查询行为和主动查询"
                "已失效规则的行为应分开验证。只在本提交证据支持时补写，测试存在不等于测试通过。"
            )},
        }, "git+agent", "dev", compare["label"], reference=head)
        if note.exists():
            after = note.read_text(encoding="utf-8")
            (runtime / "git-with-context.md").write_text(after, encoding="utf-8")
            result["same_note"] = result.get("notes") == compare["notes"]
            result["body_changed"] = (result["outcome"] == "merged"
                                      and note_prose(before, note) != note_prose(after, note))
            result["same_headings"] = (
                [line for line in before.splitlines() if line.startswith("## ")] ==
                [line for line in after.splitlines() if line.startswith("## ")]
            )

    return write_report(vault, source_head, rows, frozen_context=bool(pending))


def write_report(vault: Path, source_head: str, rows: list[dict], *, frozen_context: bool) -> bool:
    runtime = vault / ".knowledge-runtime" / "validation"
    report = validate_vault(vault)
    index = build_vault_index(vault)
    by_path = {doc.relative_path.as_posix(): doc for doc in index.knowledge.values()}
    counts = {name: sum(getattr(d.record, "library", None) == name for d in index.knowledge.values())
              for name in ("dev", "tech-stack", "debug")}
    sections_ok = all(
        [line[3:] for line in doc.body.splitlines() if line.startswith("## ")][:len(SECTIONS[doc.record.library])]
        == list(SECTIONS[doc.record.library].values())
        for doc in by_path.values() if getattr(doc.record, "library", None)
    )
    for row in rows:
        row["matched_library"] = any(
            getattr(by_path[path].record, "library", None) == row["library"]
            for path in row.get("notes", []) if path in by_path
        )
    verified = [
        row for row in rows if row["path"] == "git" and row["outcome"] == "merged"
        and row["initial"] == "ready" and row["matched_library"]
    ]
    git_counts = {name: len({r["reference"] for r in verified if r["library"] == name})
                  for name in SAMPLES}
    file_count = sum(r["outcome"] == "merged" and r["matched_library"] for r in rows if r["path"] == "file")
    file_review_count = sum(
        r["initial"] == "ready" and r["outcome"] == "merged" and r["matched_library"]
        for r in rows if r["path"] == "file" and "initial" in r
    )
    before_after = next((r for r in rows if r["path"] == "git+agent"), {})
    same_doc = (
        before_after.get("outcome") == "merged" and before_after.get("matched_library")
        and before_after.get("same_headings") and before_after.get("same_note") and before_after.get("body_changed")
    )
    passed = report.ok and sections_ok and all(n == 10 for n in git_counts.values()) and file_count == 6 and bool(same_doc)
    (runtime / "results.json").write_text(json.dumps({
        "source_head": source_head, "counts": counts, "vault_valid": report.ok,
        "sections_ok": sections_ok, "full_acceptance": passed,
        "git_verified": git_counts, "files_verified": file_count, "frozen_git_context": frozen_context,
        "files_confirmed_from_ready": file_review_count,
        "issues": [vars(issue) for issue in report.issues], "samples": rows,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# Modeling · Zhanlu 双入口验收", "",
        "[[_meta/index|三库总索引]]",
        "[[_meta/sections/dev|开发库]] · [[_meta/sections/tech-stack|技术栈库]] · [[_meta/sections/debug|Debug 库]]", "",
        f"验证提交基线：`{source_head}`。仅使用本地历史，未推送。",
        f"笔记数：开发 {counts['dev']} · 技术栈 {counts['tech-stack']} · Debug {counts['debug']}。",
        f"结构、来源和关联校验：{'通过' if report.ok and sections_ok else '失败'}。",
        f"素材 {file_count}/6，功能提交 {git_counts['dev']}/10，修复提交 {git_counts['debug']}/10。", "",
        "测试状态来自素材或提交证据；本次未运行 Modeling 自身的测试。", "",
        "## 入口一 · 手动导入素材", "",
        "导入时选择目标库。这里使用 Modeling 当前的 Markdown 文档，不推断未提供的事实。", "",
    ]
    for phase, heading in (("file", None), ("git", "## 入口二 · 手动导入 Git 提交"),
                           ("git+agent", "## 同一提交 · 补充 Agent 摘要")):
        if heading:
            lines.extend(["", heading, ""])
        if phase == "git+agent":
            lines.extend(["补充的是本轮复核摘要，不是历史开发 Agent 对话。", ""])
            if same_doc:
                lines.extend(["复用原笔记，正文有变化，模板章节顺序不变。", ""])
            elif before_after.get("outcome") == "no_change":
                lines.extend(["摘要未提供模型可确认的新知识，保留原笔记，没有创建重复节点。", ""])
        if phase == "git" and frozen_context:
            lines.extend(["各样本均以第一入口建好的相同知识基线提取，Git 确认顺序执行；不评价样本之间的动态关联。", ""])
        for row in (r for r in rows if r["path"] == phase):
            prefix = f"`{row['reference'][:9]}` " if row["reference"] else ""
            notes = "、".join(f"[[{path.removesuffix('.md')}|{by_path[path].title}]]"
                             for path in row.get("notes", []) if path in by_path)
            status = row["outcome"] if row["outcome"] != "error" else row["error"]
            history = "；同 SHA 重试" if row.get("previous_attempts") else ""
            lines.append(f"- {prefix}{row['label']}（{row['library']}，{status}{history}）{' → ' + notes if notes else ''}")
    (vault / "Modeling 双入口验收.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    git(vault, "add", "--", "Modeling 双入口验收.md")
    if git(vault, "diff", "--cached", "--name-only", "--", "Modeling 双入口验收.md"):
        git(vault, "commit", "-m", "Record local dual-entry validation results", "--", "Modeling 双入口验收.md")
    print(f"Done: {counts}, validation={report.ok}, samples={git_counts}, full_acceptance={passed}", flush=True)
    return passed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--frozen-context-workers", type=int, choices=range(1, 9), default=0,
                        help="Optional independent sample comparison against the same starting knowledge baseline")
    raise SystemExit(0 if run(parser.parse_args()) else 1)
