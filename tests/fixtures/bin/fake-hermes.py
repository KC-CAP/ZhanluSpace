from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path


mode = os.environ.get("FAKE_HERMES_MODE", "valid")
prompt = sys.argv[-1]
Path("invocation.json").write_text(
    json.dumps(
        {"argv": sys.argv[1:], "cwd": str(Path.cwd()), "prompt": prompt},
        ensure_ascii=False,
    ),
    encoding="utf-8",
)

if mode == "sleep":
    time.sleep(5)
elif mode == "exit":
    print("OPENROUTER_API_KEY=sk-secret-value", file=sys.stderr)
    raise SystemExit(7)
elif mode == "invalid-json":
    print("not json")
elif mode == "invalid-proposal":
    print('{"schema_version": 1}')
elif mode == "agent-failed":
    print("hermes -z: agent failed: No inference provider configured.")
elif mode.startswith("material-"):
    library = mode.removeprefix("material-")
    source_id = re.search(r"CURRENT SOURCE ID:\s*(\S+)", prompt)[1]
    assert "STRUCTURED MATERIAL MODE" in prompt
    section = {"dev": "implementation", "tech-stack": "definition", "debug": "fix"}[library]
    print(json.dumps({"schema_version": 1, "source_id": source_id, "actions": [{
        "action": "create", "knowledge_id": "topic:phase-latency", "library": library,
        "sections": {section: "Separately measured phases allow readers to compare workload latency."},
        "title": "Phase-based workload latency", "knowledge_type": "topic", "status": "draft",
        "confidence": 0.85, "content": "Compare phases separately.", "citations": [source_id],
    }]}))
elif mode == "engineering":
    source_id = re.search(r"CURRENT SOURCE ID:\s*(\S+)", prompt)[1]
    intent = re.search(r"Intent: (feat|fix|debug|mixed)", prompt)[1]
    assert "class PhaseReport:" in prompt and "ENGINEERING CHANGE MODE" in prompt
    actions = []
    for library in (["dev", "debug"] if intent == "mixed" else ["dev" if intent == "feat" else "debug"]):
        sections = {
            "implementation" if library == "dev" else "fix":
                "The report exposes the phase breakdown independently from its overall duration."
        }
        if "Developer reviewed the invariant" in prompt and library == "dev":
            sections["design"] = "Developer reviewed the invariant that overlapping phases must not be added."
        actions.append({
            "action": "create", "knowledge_id": f"topic:phase-report-{library}",
            "library": library, "sections": sections, "title": f"Phase report {library}",
            "knowledge_type": "topic", "status": "draft", "confidence": 0.8,
            "content": "The report splits measured time into phases.", "citations": [source_id],
        })
    if "phase report with concepts" in prompt:
        actions[0]["relations"] = [{
            "type": "uses_concept", "target": "topic:phase-attribution",
            "evidence": source_id, "confidence": 0.8,
        }]
        actions.append({
            "action": "create", "knowledge_id": "topic:phase-attribution",
            "title": "Phase attribution", "library": "tech-stack",
            "sections": {"definition": "Attribution associates a measured duration with an execution phase for analysis."},
            "knowledge_type": "topic", "status": "draft", "confidence": 0.8,
            "content": "Execution phase attribution.", "citations": [source_id],
        })
    if "duplicate feature" in prompt:
        actions.append(actions[0] | {"knowledge_id": "topic:another-feature", "title": "Another phase report"})
    if "Different naming" in prompt:
        actions[0]["knowledge_id"] = "topic:renamed-phase-report"
    if "unrelated supplement" in prompt:
        target_id = re.search(r"engineering:phase-report-dev-[a-f0-9]{10}", prompt)[0]
        actions = [{
            "action": "supplement", "target_id": target_id,
            "sections": {"implementation": "A different feature changes how the breakdown is displayed to users."},
            "content": "Separate feature.", "citations": [source_id], "confidence": 0.8,
        }]
    print(json.dumps({"schema_version": 1, "source_id": source_id, "actions": actions}))
elif mode == "long-engineering":
    part = int(re.search(r"^SOURCE PART: (\d+)/\d+$", prompt, re.MULTILINE)[1])
    source_id = re.search(r"CURRENT SOURCE ID:\s*(\S+)", prompt)[1]
    if part < 3:
        section = "design" if part == 1 else "implementation"
        description = ("The cache groups allocations by phase." if part == 1 else
                       "The report splits measured latency into phases.")
        action = {
            "action": "create", "knowledge_id": f"topic:phase-report-{part}", "library": "dev",
            "title": f"Phase report excerpt {part}", "knowledge_type": "topic", "status": "draft",
            "confidence": 0.8, "content": description, "sections": {section: description},
            "citations": [source_id],
        }
    else:
        action = {"action": "no-change", "reason": "No new evidence"}
    print(json.dumps({"schema_version": 1, "source_id": source_id, "actions": [action]}))
elif mode.startswith("long-"):
    match = re.search(r"^SOURCE PART: (\d+)/(\d+)$", prompt, re.MULTILINE)
    part = int(match.group(1)) if match else 1
    source_id = re.search(r"CURRENT SOURCE ID:\s*(\S+)", prompt).group(1)
    with Path("parts.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"argv": sys.argv, "prompt": prompt}) + "\n")
    if mode == "long-error" and part == 2:
        raise SystemExit(7)
    if mode == "long-no-change" or part > 3:
        action = {"action": "no-change", "reason": "No new evidence"}
    else:
        key = {1: "hybrid-retrieval", 2: "hybrid-search", 3: "ranking"}[part]
        title = "Hybrid retrieval" if part < 3 else "Ranking with multiple signals"
        if mode in {"long-conflict", "long-title-conflict"} and part == 2:
            key = "hybrid-retrieval"
        if mode == "long-title-conflict" and part == 2:
            title = "Different subject with the same identifier"
        action = {
            "action": "create",
            "knowledge_id": f"method:{key}",
            "title": title,
            "knowledge_type": "note" if mode == "long-conflict" and part == 2 else "method",
            "status": "draft",
            "confidence": 0.91,
            "content": "Hybrid retrieval combines exact term matches with semantic relevance.",
            "citations": [source_id],
            "relations": [],
        }
        if mode == "long-repeat" and part <= 2:
            action["content"] = (
                "### Lexical index\n\nValidate latency with a fixed workload.\n\n"
                "### Vector index\n\nValidate latency with a fixed workload."
            )
        if part == 2:
            action["content"] += "\n\nUse lexical scores when exact identifiers are significant."
        if part == 3:
            action["content"] = "Reciprocal rank fusion weights list positions rather than raw scores."
            action["relations"] = [
                {"type": "implements", "target": "method:hybrid-search",
                 "evidence": source_id, "confidence": 0.8}
            ]
    print(json.dumps({"schema_version": 1, "source_id": source_id, "actions": [action]}))
elif mode == "dynamic-create":
    match = re.search(r"CURRENT SOURCE ID:\s*(\S+)", prompt)
    if match is None:
        raise SystemExit("source_id missing from prompt")
    source_id = match.group(1)
    print(
        json.dumps(
            {
                "schema_version": 1,
                "source_id": source_id,
                "actions": [
                    {
                        "action": "create",
                        "knowledge_id": "method:personal-knowledge-loop",
                        "title": "个人知识闭环",
                        "knowledge_type": "method",
                        "status": "draft",
                        "confidence": 0.91,
                        "content": "个人知识闭环先规范化素材，再提取知识并校验来源引用；只有校验通过的内容才提交到 Git 分支。",
                        "citations": [source_id],
                        "relations": [],
                    }
                ],
            },
            ensure_ascii=False,
        )
    )
else:
    fixture = Path(os.environ["FAKE_HERMES_RESPONSE"]).read_text(encoding="utf-8")
    print(f"```json\n{fixture}\n```")
