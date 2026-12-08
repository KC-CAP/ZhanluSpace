# Zhanlu 三库写作规范

同一 Vault，三套独立模板。模板由 Worker 校验和渲染，Hermes 填写有证据的段落；Obsidian 只负责展示、链接和浏览。这些是参考外部 Skill 定制的项目规则，不依赖安装或执行第三方 Skill。

| 模板 | 顺序固定的章节 | 什么样的正文才合格 |
| --- | --- | --- |
| 技术栈 `concept@1` | 定义与别名 → 原理与图解 → 适用与不适用 → 示例 → 来源与项目案例 | 用一个可独立理解的概念做标题，说明机制与边界；有可靠步骤和关系时才加流程图，不拿项目实现冒充通用定义。 |
| 开发 `feature@1` | 摘要 → 背景与目标 → 设计与取舍 → 实现与影响 → 验证 → 风险、回滚与未决 → 证据与相关知识 | 记录本次改变、受影响的入口/模块和已知不变量；只记证据支持的取舍，不把新增测试写成通过。 |
| Debug `debug-case@1` | 症状与检索词 → 环境与触发条件 → 诊断与证据 → 根因 → 修复与回归 → 防复发与适用边界 → 证据与关联 | 让读者能按症状找到案例，用证据串起现象和修复；未证实的原因只能标为假设，不倒推排查经过。 |

## 从两条手动入口得到同样的结构

```mermaid
flowchart LR
    F["手动导入文件 / 网页"] --> L["选择目标库（可选）"]
    G["手动选择 PR / MR / Git 提交"] --> C["代码证据；可由插件补充绑定同一 SHA 的 Agent 摘要"]
    L --> W["Hermes 提取受证据支持的段落"]
    C --> W
    W --> V["Worker 按三库规则校验和渲染"]
    V --> R["个人确认 / 团队 PR 审核（按现有规则）"]
    R --> O["Obsidian 三库索引"]
```

- 文件 / 网页：导入时选目标库；不选则保留旧版通用导入。选库的结构化提案在个人模式也需确认。选库并不意味着原文已实施，需要区分提议、实际实现和验证记录。
- Git：识别 Conventional Commits 与 `【feature】`、`【bugfix】`、`[fix]` 等常见首标签；分类不明时手选。默认只看提交；插件路径显式附上所选仓库和 SHA 的摘要，不能替代代码或测试证据。
- 区分三种状态：来源直接记载、合理但未证实的推断、没有证据。没有证据的字段由 Worker 标记“未知”或“未验证”，不会生成日期占位标题或把原文件当成知识节点。
- 三库用稳定 ID 和有类型的关系关联；创建新概念前先找已有概念。来源归档独立于知识目录。

## 给技术人员阅读的最低要求

- 标题写“对象或故障词 + 变化 / 现象”，正文首句给结论；长段落拆成短段或要点。标题和文件名应能独立理解，图谱只用于浏览已有关系。新建三库笔记使用简短、可移植的文件名；稳定知识 ID 仍留在元数据中，已有笔记不会因导入被改名。参照 [Google 标题指南](https://developers.google.com/style/headings)、[技术写作自查](https://developers.google.com/tech-writing/two/editing) 和 [Obsidian 图谱分组](https://obsidian.md/help/Plugins/Graph%2Bview)。
- 把读者要做的事作为导航入口：为什么这样设计、原理是什么、遇到问题查什么。配色辅助辨认三库；目录文字仍表达同样信息。
- 来源在正文开头可点击。对于 Git 笔记，归档保存固定 SHA；正文尽量注明仓库相对路径、函数或测试名，便于按版本复查。[GitHub 固定版本链接](https://docs.github.com/en/repositories/working-with-files/using-files/getting-permanent-links-to-files) 是例子。源码列出的测试、历史文档记载的结果和本次执行结果必须区分；没有执行证据不写“通过”。
- “导入成功”表示格式、来源引用和关系通过结构校验，不表示事实已复核。未经核对的篇章是检索线索；依赖结论前应核对来源、版本、场景和验证记录。

## 参考并采用的规则

- 技术栈：[Diátaxis Explanation](https://diataxis.fr/explanation/) 的理解导向和限定主题边界；[Obsidian Markdown Skill](https://github.com/obsidianmd/obsidian-skills/blob/main/plugins/obsidian/skills/obsidian-markdown/SKILL.md) 的属性与内部链接。
- 开发：[Vercel ADR Skill](https://github.com/vercel/ai/blob/main/skills/adr-skill/SKILL.md) 和 [MADR](https://adr.github.io/madr/) 的背景、决策、备选方案、后果与确认。
- Debug：[Systematic Debugging Skill](https://github.com/obra/superpowers/blob/main/skills/systematic-debugging/SKILL.md) 的证据—假设—验证顺序；[Google SRE 复盘指南](https://sre.google/workbook/postmortem-culture/) 的影响、根因和防复发。

## 三库索引与专题导航

目录和专题回答不同问题：三库按文档用途分类，专题按模块或工作情境把已有笔记排成阅读顺序。只在此基础上增加跳转，不复制正文、不更改 ID，也不新增无证据的图谱边。

| 参照 | 借鉴到 Zhanlu |
| --- | --- |
| Kubernetes [Concepts](https://kubernetes.io/docs/concepts/) 和 [Debug](https://kubernetes.io/docs/tasks/debug/) | 概念解释与故障定位分入口；遇到异常先按症状找，需理解机制再跳转。 |
| [The Turing Way Pathways](https://book.the-turing-way.org/pathways/pathways/) | 用短专题把既有文章按使用顺序串起来，同一篇可以服务不同路线。 |
| [Backstage TechDocs](https://backstage.io/docs/features/techdocs/) | 模块是入口，原始文档仍由 Git 版本化；此处不引入门户、发布服务或额外构建器。 |
| [The Turing Way 可复现指南](https://book.the-turing-way.org/reproducible-research/reproducible-research/) | 写清版本、输入和环境，把“有断言”“有历史执行记录”“本次实跑”分开。 |

维护入口放在 `_meta/专题导航.md`，不应直接改 Worker 生成的 `_meta/index.md` 或三库列表。专题项写清「何时用、先看什么、怎么继续」，缺哪类笔记就留空，不为了凑齐三个库而补写。

仓库插件里的 [Zhanlu Skill](../apps/codex-plugin/skills/zhanlu-knowledge/SKILL.md) 给 Agent 提供入口；[文档参考](../apps/codex-plugin/skills/zhanlu-knowledge/references/documentation.md) 定义三库各自的写法、页面层次和证据表述。结构字段以 Worker 为准。默认导入、查阅和维护目录是独立操作，查阅不触发导入或发布。

## 复跑 Modeling 验收

在已配置 Hermes 和 Worker 的环境中运行：

```powershell
python scripts/verify_modeling_vault.py --repo D:/develop/modeling --vault D:/develop/Zhanlu-Modeling-Demo-20261204
```

脚本要求目标目录尚不存在，会读取列出的现有 Markdown、10 个功能和 10 个修复的本地提交；Hermes 待分析内容会发送到已配置的模型。提交归档和确认都仅在新 Vault 内，不会推送，不修改源项目。报告可从新库的 `Modeling 双入口验收.md` 打开，机器可读结果在忽略提交的 `.knowledge-runtime/validation/results.json`。

默认按正式流程逐条导入；验收时可加 `--frozen-context-workers 4`，并行推理固定基线的独立样本，然后顺序确认。此选项不验证样本之间的新关系。同一 SHA 的 Agent 摘要对照始终使用当时的实际 Vault。失败样本可用同目录下的 `retry_modeling_samples.py` 按原 SHA 重试，初次结果仍留在报告数据中。
