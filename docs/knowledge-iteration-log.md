# Zhanlu 十轮迭代记录 · 2026-12-08

## 目标与对标

让一个工程师或 Agent 能在现有三库里完成「搜到合适笔记 → 找到命中章节 → 跟到同一版本来源 → 判断能否依赖」。这轮不换知识库载体，不引入模型或向量服务，也不改变个人确认和团队 PR 审核。

| 对标对象 | 借鉴 | 不照搬 |
| --- | --- | --- |
| [Obsidian Search](https://obsidian.md/help/plugins/search) | 路径过滤、关键词、跳转到相关段落 | Worker 检索仍只读本地已提交版本；不改 Obsidian 自带排序和索引。 |
| [Backstage TechDocs](https://backstage.io/docs/features/techdocs/) | 可从模块入口找到 Git 版本化的 Markdown | 不新增门户或另外定一套事实源。 |
| [GitBook Change Requests](https://gitbook.com/docs/guides/editing-and-publishing-documentation/how-to-collaborate-on-change-requests) | 把来源版本和正式内容分开，不把已有文档等同于审批结果 | 仍通过既有 Git PR；本轮未在外部服务测试提交或发布。 |
| [Kubernetes Debug](https://kubernetes.io/docs/tasks/debug/) | 从异常现象到下一步检查；按不同系统边界分入口 | 不把历史排障当成对当前现场的诊断。 |

## 十轮记录

| 轮次 | 做了什么 | 观察结果 |
| --- | --- | --- |
| 1 | 固定 12 个 Modeling 检索任务与裁判标题，新增只读脚本 | 基线 Vault `34f868b`，9/12；3 个全角技术词查不到，普通词与去噪检查通过。 |
| 2 | 同等命中时，摘要优先选择正文而非仅复述标题 | 回归用例在改前只返回章节名，改后返回有诊断内容的句子与原章节。 |
| 3 | 让输入与笔记正文中的全宽/半宽 ASCII 技术词互相匹配 | 三个全角查询全部匹配；混合宽度、括号和字面标点另有回归用例。 |
| 4 | 标题优先考虑完整 ASCII 标识符 | 同库检索 `TP` 时，`并行 TP 策略` 先于仅含子串的 `TPOT 数值契约`；仍保留部分匹配供浏览。 |
| 5 | 给人工查阅增加 `--format text` | 可看到章节、摘录、笔记 ID、版本与状态；空结果给出下一步，默认 JSON 未改变。 |
| 6 | `get --with-sources` 解析来源及 Git 基准/提交 | ConcatD 笔记定位到提交 `0472e65a7` 的归档，读取不串用工作区文件。 |
| 7 | 来源无法对上时明确报告缺失、歧义或不可读 | YAML 转义写法也能发现重复；来源索引不完整时拒绝输出看似唯一的路径。当前每次最多核查 512 份来源归档。 |
| 8 | 在 Modeling 首页接入「检索与核对」 | 三条 Obsidian 原生查询配真实笔记落点；说明其当前文件与 Worker 的 Git 快照不同。 |
| 9 | 对照两篇代表笔记的原始证据 | RmsNorm 分离补丁条件与设备注释；FlashAttention 补足有限正数、默认值和计数隔离。复核覆盖由 6 篇增至 8 篇；未执行 Modeling 测试。 |
| 10 | 对同一基线重跑整套验收并复验阅读版 | 基线和更新后的阅读版 `e9baaf4` 均为 12/12；Worker 全量 190 项通过。来源、模板、关系校验通过；137 个 WikiLink 可解析，27 个知识 ID、25 个来源、2 条正式关系保持原数。 |

这些是十个实际执行并留下证据的小步，不是十次对外发布。检索样本是固定验收集，不能外推成全库准确率或竞品横评成绩。阅读版仍有 19 篇只适合作检索线索。

## 复跑

```powershell
python scripts/benchmark_modeling_lookup.py --vault <Modeling阅读版路径>
python -m pytest -q
```

前者返回每个期望/实测标题和 Vault 提交；跨运行比较要固定 Vault 或注明改动。对较大线上库、不同语言的检索召回和真实桌面交互，仍需单独验收。
