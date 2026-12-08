"""Build an evidence-reviewed reading copy of the 27-note Modeling demo."""

from __future__ import annotations

import argparse
import re
import shutil
from dataclasses import replace
from pathlib import Path, PurePosixPath

from verify_modeling_vault import git
from zhanlu_worker.compiler import _frontmatter, _render_index, _render_section_index
from zhanlu_worker.engineering import SECTIONS
from zhanlu_worker.reading import link_label, readable_path, with_reading
from zhanlu_worker.validation import validate_vault
from zhanlu_worker.vault import (
    KnowledgeRecord, Relation, build_vault_index, render_relation_block,
    RELATION_START,
)

REVIEWED_DEMO_HEAD = "faee908059587d8f3d0ffea24f37e9a204ff154e"

TITLES = {
    "ascend950-prefix-identity-ba9021c2b4": "Ascend950 前缀识别与芯片映射",
    "concatd-layout-validation-swallow-e8af094de9": "ConcatD 布局校验失败被吞",
    "fusion-fallback-communication-bound-1a3f6572fb": "Fusion 回退误标通信瓶颈",
    "hanguang-op-list-exception-engine-selection-0d0ce70517": "含光算子清单查询的异常与选路",
    "hanguang-positional-slot-query-cache-e9d602a49e": "含光耗时查询未复用等价槽位",
    "l2norm-kernel-selection-output-binding-5c27929471": "L2Norm 选核早于输出绑定",
    "mxfp8-marking-ascend950-only-247c382d21": "MXFP8 标记误用于非 Ascend 950",
    "priority-rule-retire-restore-9d3e3d5e7f": "含光优先级静态检查与恢复回归",
    "rmsnorm-gamma-second-input-a874273222": "RmsNorm 缺少 gamma 输入",
    "training-hanguang-source-scope-reuse-da1329fd3f": "训练含光来源查询作用域重复",
    "inference-anchor-drift-fix": "推理锚点漂移的分类与修复",
    "stale-test-cleanup-reanchor": "pytest 收集失败与失效用例清理",
    "engram-token-axis-folding-28429f8d12": "Engram 合并批次与序列轴",
    "infer-simulate-hardware-compare-task-4a55d6518e": "双硬件对比任务独立分流",
    "kv-compress-epilog-pool-alignment-3f3188375c": "KVCompressEpilogV2 对齐整池缓存",
    "lmhead-tp-search-gt-attn-tp-300cc038d4": "LMHead TP 搜索下界",
    "preference-revision-concurrency-0351f8994a": "账号偏好的并发版本保护",
    "priority-rule-restore-af11256767": "含光优先级规则恢复与失效查询",
    "qwen3-14b-hanguang-v2-dsa-catalog-ca24e7fa5e": "Qwen3-14B 接入含光 V2 推理",
    "speculative-decode-batch-one-hint-a056bfe3b2": "投机 Decode 的 batch-one 剪枝",
    "speculative-draft-layer-split-acc39fc146": "投机解码报表按草稿层拆分",
    "inference-explainability-report": "推理可解释性报告的数据契约",
    "parallel-strategy-unification": "训练与推理共用并行策略对象",
    "flashattention-latency-coefficient": "FlashAttention 耗时标定系数",
    "hbm-memory-unit-contract": "HBM 理论耗时的单位换算",
    "inference-costmodel-attribution": "CostModel 归因与 Profile 命中",
    "speculative-cost-accounting": "投机解码成本核算",
}

FINDINGS = {
    "inference-costmodel-attribution": (
        "规格中的命中条件、执行事实源和示例",
        {
            "定义与别名": (
                "CostModel 归因说明每个推理算子的耗时来自哪个**实际执行的后端**。"
                "只有实际后端为 Lookup/Profile，`profile_hit` 才为 `true`。"
            ),
            "原理与图解": (
                "- 执行层提供 FLOPs 和分项访存量；后端据此生成算术强度、等效带宽等派生值。\n"
                "- 计算算子的默认候选链是 Lookup → Roofline，记录的是**实际走到的**后端。通信算子另用 Communication α-β。\n"
                "- 派生量遇到零分母返回 `null`，不要用零表示未知。"
            ),
            "示例": (
                "- Lookup/Profile 命中：`profile_hit=true`。来源没有 Profile ID 或版本，就不填占位值。\n"
                "- Lookup 未命中、实际由 Roofline 估算：`profile_hit=false`。进入候选链不代表命中。"
            ),
            "来源与项目案例": (
                "核对源码仓 `docs/architecture/specs/inference-cost-model-attribution.md` 的“不变量”"
                "与“不变量测试”。本轮仅核对规格，未执行列出的测试。"
            ),
        },
    ),
    "inference-explainability-report": (
        "规格中的响应边界、来源分母和时间线性质",
        {
            "摘要": "推理可解释性报告解释同一份已持久化仿真响应；它不修改原始仿真结果，也不是线上实测。",
            "证据与相关知识": (
                "见 `docs/architecture/specs/inference-explainability-report.md` 的 INV-1、INV-5、INV-7、INV-13。"
                "Profile/Roofline 等比例的分母是该阶段可见算子数，不能用来代表 Shape 覆盖率或预测准确率。"
            ),
        },
    ),
    "priority-rule-restore-af11256767": (
        "恢复、失效列表、同键冲突；未验证数据库实测",
        {
            "摘要": (
                "恢复已失效的含光优先级规则是写操作；`retired` 是从全量记录中排除当前生效规则后的只读列表。"
            ),
            "验证": "所选提交未提供测试执行结果；本轮仅核对代码差异。可沿恢复、列表过滤、同键冲突分别检查。",
        },
    ),
    "priority-rule-retire-restore-9d3e3d5e7f": (
        "代码差异与两个新增用例；未见独立静态检查日志或执行结果",
        {
            "症状与检索词": (
                "关键词：含光优先级、`retired`、规则恢复、同键冲突。提交主题记录了静态检查修复；"
                "差异同时补上失效规则和恢复行为的测试。"
            ),
            "环境与触发条件": "回归用例通过临时 SQLite 与 FastAPI 测试客户端调用优先级接口。",
            "诊断与证据": (
                "差异将 `timezone.utc` 改写为 `datetime.UTC`，后者是 Python 3.11 增加的别名；"
                "这不是原 API 已弃用的证据。路由中嵌套的连接、游标 `with` 改为同一条语句。"
            ),
            "根因": "提交没有附静态检查原始输出或规则编号；无法由差异确认哪条检查报错。",
            "修复与回归": (
                "- 保留 MySQL 无时区时间戳行为，统一 UTC 写法并合并连接、游标上下文。\n"
                "- 新增失效列表与恢复幂等用例，以及同键已有生效规则时拒绝恢复的用例。"
                "补丁含断言，未提供本次执行结果。"
            ),
            "证据与关联": (
                "固定提交 `2855abd1e`，测试文件 `tests/L0/api/test_op_backend_priority.py`；"
                "语言 API 参见 [Python datetime.UTC](https://docs.python.org/3/library/datetime.html#datetime.UTC)。"
            ),
        },
    ),
    "concatd-layout-validation-swallow-e8af094de9": (
        "提交注释、输入准备函数与受影响分支；未重现",
        {
            "症状与检索词": "ConcatD 布局非法时，旧路径没有在输入准备处暴露校验错误。检索词：`fold_token_layout`、`prepare_data_inputs`。",
            "根因": (
                "可从差异直接确认：非 `_hanguang_fusion` 分支此前在 B/S 更新后没有调用布局折叠。"
                "更下游何处捕获异常未在该提交中展示，不当作已查明事实。"
            ),
            "修复与回归": (
                "在 `dynamic_update_b_s()` 后调用算子提供的 `fold_token_layout()`，让错误在输入准备阶段抛出。"
                "该提交没有新增测试，也未提供回归执行证据。"
            ),
            "证据与关联": "固定提交 `0472e65a7`，`backend/inference/kepler/engine/tensor_bindings.py` 的 `prepare_data_inputs`。",
        },
    ),
    "fusion-fallback-communication-bound-1a3f6572fb": (
        "回退分支与新增断言；未执行测试",
        {
            "症状与检索词": (
                "Fusion miss 回退时，通信瓶颈可能沿用此前的 `memory` 标签。"
                "检索词：`bound_type`、`_predict_fusion`、`communication`。"
            ),
            "环境与触发条件": (
                "必须先进入 Fusion 未命中的回退路径，且未进入计算或访存瓶颈分支。"
                "仅知道通信成本不少于访存成本，并不足以排除计算瓶颈。"
            ),
            "证据与关联": (
                "固定提交 `407e45097`；见 `GraphExecutor._predict_fusion` 与 "
                "`test_fusion_miss_explicitly_sets_communication_bound`。"
                "测试构造并断言了该场景，提交没有提供运行结果。"
            ),
        },
    ),
}

RELATIONS = (
    ("inference-explainability-report", "inference-costmodel-attribution", "uses_concept"),
    ("priority-rule-retire-restore-9d3e3d5e7f", "priority-rule-restore-af11256767", "affected_feature"),
)


def rewrite_links(body: str, paths: dict[str, str]) -> str:
    return re.sub(r"\[\[([^\]|#]+)([^\]]*)\]\]",
                  lambda match: f"[[{paths.get(match[1], match[1])}{match[2]}]]", body)


def review_sections(body: str, sections: dict[str, str]) -> str:
    for heading, contents in sections.items():
        pattern = rf"(?ms)(^## {re.escape(heading)}\n\n).*?(?=\n\n(?:## |\[来源：)|\Z)"
        body, changed = re.subn(pattern, lambda match: match[1] + contents, body)
        if changed != 1:
            raise ValueError(f"Expected one section: {heading}")
    return body


def audit_links(vault: Path) -> int:
    files = [path for path in vault.rglob("*.md") if ".git" not in path.parts]
    paths = {p.relative_to(vault).with_suffix("").as_posix() for p in files}
    total = 0
    for path in files:
        if path.relative_to(vault).parts[0] == "sources":
            continue  # Archived input can describe links in the original repository.
        for target in re.findall(r"\[\[([^\]|#]+)(?:[^\]]*)\]\]", path.read_text(encoding="utf-8")):
            key = target.removesuffix(".md")
            if key not in paths and not ("/" not in key and sum(p.split("/")[-1] == key for p in paths) == 1):
                raise ValueError(f"Unresolved link {target!r} in {path.name}")
            total += 1
    return total


def build(source: Path, out: Path) -> None:
    if out.exists() or source == out or out.is_relative_to(source):
        raise ValueError("Choose a new destination outside the source Vault")
    if Path(git(source, "rev-parse", "--show-toplevel")).resolve() != source:
        raise ValueError("The input must be the original demo's Git root")
    if git(source, "remote") or git(source, "status", "--porcelain"):
        raise ValueError("Expected a clean, local-only demo Vault")
    if git(source, "rev-parse", "HEAD") != REVIEWED_DEMO_HEAD:
        raise ValueError("Expected the exact demo revision used for these editorial findings")
    original = build_vault_index(source)
    typed = {doc.relative_path.stem: doc for doc in original.knowledge.values()}
    if typed.keys() != TITLES.keys() or not all(getattr(d.record, "library", None) for d in typed.values()):
        raise ValueError("The snapshot is not the 27-note Modeling demo")
    plans = {}
    paths = {}
    occupied = {d.relative_path.as_posix().casefold() for d in typed.values()}
    for old, doc in typed.items():
        path = readable_path(doc.relative_path.parent, TITLES[old], doc.record.id, occupied)
        occupied.add(path.as_posix().casefold())
        paths[doc.relative_path.with_suffix("").as_posix()] = path.with_suffix("").as_posix()
        paths[old] = path.with_suffix("").as_posix()
        plans[old] = replace(doc, relative_path=path, title=TITLES[old])
    for child, target, kind in RELATIONS:
        item = plans[child]
        relation = Relation(type=kind, target=plans[target].record.id, evidence=item.record.sources[0], confidence=1)
        plans[child] = replace(item, record=item.record.model_copy(update={"relations": [*item.record.relations, relation]}))
    index = replace(original, knowledge={doc.record.id: doc for doc in plans.values()})
    git(source, "clone", "--no-local", "--no-hardlinks", "--", str(source), str(out))
    git(out, "remote", "remove", "origin")
    git(out, "config", "user.name", "Zhanlu Local Review")
    git(out, "config", "user.email", "review@example.invalid")

    for old, item in plans.items():
        doc = typed[old]
        body = re.sub(r"(?m)^# .+$", lambda _: "# " + item.title, doc.body, count=1)
        body = rewrite_links(body.split(RELATION_START, 1)[0].rstrip(), paths)
        if old in FINDINGS:
            scope, sections = FINDINGS[old]
            body = review_sections(body, sections)
            topic, _, tail = body.strip().partition("\n")
            body = f"{topic}\n\n> **本轮已对照来源：** {scope}。\n\n{tail.lstrip()}"
        assert isinstance(item.record, KnowledgeRecord)
        text = _frontmatter(item.record.model_dump(mode="json", exclude_none=True))
        text += "\n" + with_reading(body, item.record, index) + "\n\n" + render_relation_block(item.record, index) + "\n"
        old_path, new_path = out / doc.relative_path, out / item.relative_path
        if old_path.resolve().is_relative_to(out) and new_path.resolve().is_relative_to(out) and not new_path.exists():
            old_path.rename(new_path)
        else:
            raise ValueError(f"Invalid rename: {doc.relative_path}")
        new_path.write_text(text, encoding="utf-8", newline="\n")

    index = build_vault_index(out)
    for doc in index.knowledge.values():
        required = list(SECTIONS[doc.record.library].values())
        found = re.findall(r"(?m)^## (.+)$", doc.body)
        if found != [*required, "相关知识"]:
            raise ValueError(f"Unexpected sections in {doc.relative_path}")
    review_path = out / "_meta/内容复核.md"
    read_link = lambda key: f"[[{plans[key].relative_path.with_suffix('').as_posix()}|{link_label(TITLES[key])}]]"
    review_path.write_text(
        "# 内容复核\n\n[[_meta/index|返回知识索引]]\n\n"
        "本轮检查了全部笔记的标题、模板和链接，以下六篇额外对照了来源。"
        "未执行 Modeling 测试；对照来源不等于当前分支、环境或生产部署已经验证。"
        "其余 21 篇作为线索，不作已核实的技术结论。\n\n"
        + "\n".join(f"- {read_link(key)}：{scope}。" for key, (scope, _) in FINDINGS.items())
        + "\n\n## 关系图谱\n\n只写入两条逐条对照来源的关系：报告使用 CostModel 归因；优先级修复用例覆盖原功能。"
        "它们不代表自动关联命中率。孤立节点保留，避免用词相似就连边。\n",
        encoding="utf-8", newline="\n",
    )
    landing = _render_index(index, True).replace("# 知识索引", "# Modeling 知识导航", 1) + (
        "\n## 常见问题\n\n"
        f"- Profile 为什么显示未命中？ → {read_link('inference-costmodel-attribution')}\n"
        f"- ConcatD 为什么没直接报布局错？ → {read_link('concatd-layout-validation-swallow-e8af094de9')}\n"
        f"- 含光规则恢复后去哪里确认结果？ → {read_link('priority-rule-restore-af11256767')}\n"
        f"- Fusion miss 为什么出现 memory 标签？ → {read_link('fusion-fallback-communication-bound-1a3f6572fb')}\n"
        "\n[[_meta/内容复核|复核范围与使用边界]] · [[Modeling 双入口验收|导入验收记录]]\n"
    )
    # Keep project navigation separate from the generated index, so imports don't overwrite it.
    (out / "Modeling 知识导航.md").write_text(landing, encoding="utf-8", newline="\n")
    (out / "_meta/index.md").write_text(_render_index(index, True), encoding="utf-8", newline="\n")
    for library in SECTIONS:
        (out / f"_meta/sections/{library}.md").write_text(_render_section_index(index, library),
                                                         encoding="utf-8", newline="\n")
    readme = out / "README.md"
    readme_body = readme.read_text(encoding="utf-8").replace(
        "# Zhanlu Knowledge Vault\n", "# Zhanlu Knowledge Vault\n\n"
        "先打开 [[Modeling 知识导航|Modeling 知识导航]]。若要引用技术结论，请看 [[_meta/内容复核|复核范围与使用边界]]。\n\n"
        "导入清单保留导入当时的路径供审计；当前路径以导航和知识索引为准。\n", 1,
    )
    readme.write_text(readme_body, encoding="utf-8", newline="\n")
    report = out / "Modeling 双入口验收.md"
    report_body = rewrite_links(report.read_text(encoding="utf-8"), paths).replace(
        "# Modeling · Zhanlu 双入口验收\n", "# Modeling · Zhanlu 双入口验收\n\n"
        "[[Modeling 知识导航|转到阅读版导航]] · [[_meta/内容复核|复核范围与使用边界]]\n", 1,
    )
    report.write_text(report_body, encoding="utf-8", newline="\n")
    shutil.copyfile(Path(__file__).resolve().parents[1] / "vault-template/.obsidian/graph.json",
                    out / ".obsidian/graph.json")

    checked = validate_vault(out)
    if not checked.ok or original.knowledge.keys() != index.knowledge.keys() or original.sources.keys() != index.sources.keys():
        raise ValueError(f"Vault validation failed: {checked.issues}")
    links = audit_links(out)
    git(out, "add", "-A")
    if git(out, "diff", "--cached", "--name-only", "--", "sources/"):
        raise ValueError("The reading copy unexpectedly changed archived evidence")
    git(out, "commit", "-m", "Improve Modeling reading, provenance and graph labels")
    print(f"notes={len(index.knowledge)} relations={sum(len(d.record.relations) for d in index.knowledge.values())} "
          f"source_spot_checks={len(FINDINGS)} resolved_wikilinks={links}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    opts = parser.parse_args()
    build(opts.source.resolve(strict=True), opts.out.resolve())
