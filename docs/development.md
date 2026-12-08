# Development environment

## Tested runtimes

- Windows 11, PowerShell 5.1
- Python 3.12.13 for Zhanlu Worker development; package requires Python 3.11+
- Node.js 24.14.0 with pnpm 11.9.0 for the Obsidian plugin
- Hermes Agent 0.19.1, installed from the official NousResearch Windows installer on 2026-08-03
- Hermes managed Python 3.11.15
- Obsidian 1.13.4, installed from the `Obsidian.Obsidian` winget package

The installed Obsidian executable passed Windows Authenticode validation. Its signer is `Dynalist Inc` and the verified certificate thumbprint is `20B5809A5B1C52EB05EC7672673920913E0ED26D`.

Hermes is installed outside the repository at `%LOCALAPPDATA%\hermes\hermes-agent`. The executable tested here is `%LOCALAPPDATA%\hermes\hermes-agent\venv\Scripts\hermes.exe`. The plugin will expose this as a local setting instead of assuming a global PATH entry.

## Hermes contract

The Worker launches Hermes in the job staging directory using the documented pure one-shot interface:

```text
hermes [--profile <name>] --ignore-rules -z <prompt>
```

Hermes receives inline compiler rules, normalized untrusted source text, and up to 20 deterministically selected knowledge excerpts. The Worker bounds the serialized command to 24,000 UTF-16 code units and UTF-8 bytes (including Windows escaping and launcher arguments). When the ordinary prompt will not fit, the Worker packs shorter context and, if needed, splits the source along Markdown/paragraph/line boundaries with up to 320 overlapping characters. It rejects requests requiring more than 32 parts before starting Hermes.

Each part must return exactly one schema-valid proposal for the full source ID. The Worker deduplicates repeated notes by stable ID or exact normalized title, rewrites relations to canonical IDs, combines distinct evidence, and rejects incompatible changes, including different normalized titles for the same ID. The compiler checks titles, ID slugs and prose before rendering or Git apply. The minimum is 48 weighted letters for new knowledge and 20 for substantive updates (wide-script letters count twice); cite-only actions may use a short reason. Hermes does not receive the Vault path as prompt data. The per-part timeout is `ZHANLU_HERMES_TIMEOUT_SECONDS` (default 120 s), independently of the plugin's whole-job timeout.

`hermes doctor` passed the core Python environment, package, SSL, security advisory, MCP command, directory, Git, ripgrep, and CLI checks. Optional messaging/browser tools were not configured and are not needed by this project. The installer reported a failed optional browser-tools `npm install`; `hermes -z` and `hermes doctor` remain operational.

The harmless one-shot probe correctly reached the CLI but reported `No inference provider configured`, because setup was intentionally skipped and no personal API credentials were added. Before a real model smoke test, the user must select a local or BYOK provider with `hermes model` or an approved profile. The Worker recognizes Hermes 0.19.1's stdout-form `hermes -z: agent failed:` response even when the process exits with code 0 and surfaces it as retryable `HERMES_FAILED`.

The probe was repeated after the disposable Obsidian Vault and plugin were installed. Hermes 0.19.1 again reached the one-shot inference boundary and stopped at the same missing-provider prerequisite. Therefore the deterministic fake-Hermes E2E test is complete, while a real-provider content smoke test remains intentionally pending rather than being reported as successful.

## Local setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
pnpm --dir apps/obsidian-plugin install
```

Generated environments, model responses, credentials, and `.knowledge-runtime/` never enter Git.

## Verification

Run the Python unit/E2E suite, plugin tests, typecheck, production build, and whitespace audit with one command:

```powershell
.\scripts\verify.ps1 `
  -NodePath "C:\path\to\node.exe" `
  -PnpmPath "C:\path\to\pnpm.cmd"
```

The E2E test launches the public Worker JSONL CLI, substitutes Hermes through the supported argument-array configuration, creates and merges a real Git proposal, validates the resulting Vault, then repeats the import to prove idempotency. `ZHANLU_HERMES_LAUNCHER_ARGS` accepts only a JSON array of up to 16 non-empty arguments and never invokes a shell.

The Worker reconfigures stdin, stdout, and stderr to UTF-8 at process start. The Vault template also includes `.gitattributes` rules that keep knowledge text at LF across Windows Git branch switches.

## 三库与 Agent 接入

2026-11-24 首版设计和使用说明。需求见[三库工程知识闭环](requirements.md)，设计及流程图见[工作流总图](superpowers/specs/2026-08-03-obsidian-hermes-knowledge-vault-design.md#222-工作流总图)。以下组件表和接口约定描述总体设计；已实现入口见本节的命令示例。

### 组件边界

| 层 | 待新增或扩展 | 不承担 |
| --- | --- | --- |
| 输入适配 | 保留手动素材导入；手动提交导入接受 PR/MR URL 或本地 Git 范围，有插件时可附 Agent 摘要，无插件时直接读取 Git | 不监听仓库、不安装提交后钩子、不抓会话目录或运行差异/日志里的内容 |
| Worker 编译 | 固定来源证据，识别变更意图，选择模板，验证证据与关系，生成知识变更集 | 模型不直接决定写入路径、审批结果、Git 命令或 PR 目标 |
| Vault/索引 | 输出三分区、可读导航和稳定 ID；为 Agent 提供同源搜索、按 ID 读取与关联 | 不为人和 Agent 分别维护两份知识，不要求 Obsidian 在线 |
| 宿主适配 | Codex Skill/插件由用户显式调用，在当前任务预览摘要后交付；dsh 可走同契约的 CLI 或用户选择的摘要文件 | 不承诺共享二进制、插件清单或自动会话权限 |
| Git 审核 | 复用现有贡献分支、知识 PR、精确分支 head 校验；个人确认沿用本地 Git | 不改变源 PR/MR 的审核、合并或部署状态 |

### 变更包与读写接口约定

初版建议新增版本化 `ChangeEnvelope`，不直接用平台或 Agent 的私有会话格式。以下为字段草案，落地时和旧版 file/URL 请求做兼容测试：

- `source`：仓库标识、平台、PR/MR 编号或本地范围、来源 URL（如果适用）。
- `revision`：比较基准 SHA、head SHA、已知的 merge SHA、源变更状态。使用快照而非分支名；用快照内容与标准化摘要记录可重放指纹。
- `evidence[]`：ID、类型与定位，包括 commit、变更路径/符号、相关 diff 片段、测试/CI 位置、被选中的源文件或外部参考。标记缺失、截断和权限限制。
- `intent`：`feat` / `fix` / `debug` / `mixed` / `unknown` / `skip`、判定理由和人工修正；混合时证据分配到各草稿。
- `context?`：仅当前任务的用户可预览摘要，附宿主、repo/head、目标、原因/备选、验证和未决项。该字段可省略，不是证据真值。

两条提交分支共用 `ChangeEnvelope`。插件分支可填 `context`，无插件分支不提供它；Worker 按知识类型选择同一个模板，使用相同字段、必填章节、校验规则及审核入口。缺少上下文不跳过模板校验，也不省略必填章节。二次导入只是向同一变更补证据时，复用原草稿或知识 ID。

拟议入口是本地 CLI/JSON；可选 MCP 只做同一服务的适配，不产生第二套格式：

1. `capture` 读取指定源码仓或 PR/MR，返回固定快照及告警；PR、MR 入口可分别基于 [GitHub CLI](https://cli.github.com/manual/gh_pr_view) 与 [GitLab CLI](https://docs.gitlab.com/cli/mr/view/) 或等效平台 API，具体依赖待验证。读取失败允许用本地 SHA 范围或经用户选择的摘要文件继续，不绕过授权。
2. `prepare` 读取快照与可选摘要，对目标基线出草稿和审核摘要（新增、更新、已有关联、缺失证据、跳过）；不自动写入受保护分支。
3. `search` 按项目、分区、别名、模块、故障关键词或错误特征匹配，返回短摘要和稳定 ID；`get` 返回允许读取的正文、关系、方案状态、已确认或待验证证据。默认只读指定审核基线，允许明确选择本地草稿预览，不误标为已审核。
4. `submit` 接收已预览的知识变更及精确的目标基线。复核源版本和共享边界后，按个人本地确认或团队贡献分支提交；不自动批准或合入团队 PR。

独立的知识贡献提交连回原始代码变更但不反写代码仓。团队目标知识库继续使用 GitHub PR；读取 GitLab MR 不代表目标知识库新增 GitLab 写入。保留现有的团队审核与保护分支要求。归档前最小化输入、移除秘密和无关细节；原始聊天或完整日志默认不进入 Vault、Git 或模型请求。自动拉取外部技术证据或发送至不同模型服务时，按目标库数据策略授权，来源不足时标注待验证。

### 首版开发与验收顺序

三库模板契约、外部参考和 Modeling 本地验收命令见[三库写作规范](three-library-writing.md)。

1. **模板和兼容层**：先验证三分区目录、入口、模板版本和 `library` 分类。用既有 Vault 验证不迁移、不丢链接，文件/网页导入继续使用，空入口可浏览。
2. **Git 采集与分流**：为一个 GitHub feat PR、一个 GitLab fix MR 和一个本地范围准备脱敏固定样本。覆盖缺少 Agent 上下文、混合、标签与证据冲突、diff 不完整和同一变更重放。用固定文档验收快照稳定、模板数据有据可查、重复采集不产生重复文档。
3. **写入与复用**：验证三库概念复用与可视化章节、跨库引用、个人确认或团队知识 PR；覆盖本地和远端同一范围去重、多个 PR 续写同一特性、源/知识 head 漂移、未合入草稿不可正式发布、权限不一致时只公开授权引用、失败不部分写入。继续运行全量 Worker/插件回归。
4. **宿主联调**：在 Codex 当前任务中验证手动发起、摘要交付与先查后读。用同一个固定提交、相同分类分别运行有插件和无插件分支，比较模板版本、元数据字段和章节序列；内容可以因证据不同而不同。用同一份 JSON 验证独立 CLI 互通；对 dsh 验证手动交接、权限和回退。未实测不标记原生兼容。

默认不包含提交或合并后的自动处理。启用[合入后 CI 集成](post-merge-knowledge-ci.md)时，只允许验证已合入的 PR/MR 生成知识库草稿 PR，不监听本地提交、不改变知识审核。自动读会话历史、向量检索和移动旧笔记不在范围内。

### 手动导入与 Agent 调用

安装 Worker 后，用 PowerShell 7 指定源码仓、Vault 和已选定的 Git 变更。不装 Agent 插件时，直接调用：

```powershell
$repo = "D:\develop\project"
$vault = "D:\knowledge-vault"
$sha = (git -C $repo rev-parse HEAD).Trim()
zhanlu-worker git-import --vault $vault --repo $repo --ref $sha
```

当前开发 Agent 也可复用同一命令：先把要发送的摘要给用户预览，不包含聊天全文或密钥；确认从当前任务交付后，把摘要通过标准输入传入。对于链接，`head` 必须是被导入的 PR/MR head，不一定等于本地工作分支。不同 repo/head 的摘要会被拒绝。

```powershell
$selected = @{ repository_path = $repo; head = $sha; summary = "已选定的目标、设计理由、已检查事项和未决项" }
$selected | ConvertTo-Json -Compress | zhanlu-worker git-import --vault $vault --repo $repo --ref $sha --context-stdin
```

个人返回 `ready` 时，先对比 `main` 和返回分支，再用 `zhanlu-worker confirm --vault $vault --branch $branch --head $proposalHead` 确认相同提案。团队使用目标仓库选项 `--team-repository owner/repository`；返回 `draft` 时读响应里的本机预览路径，不尝试推送。返回 `ready` 且有 PR 链接时走 GitHub 审核。

```powershell
zhanlu-worker search --vault $vault --query "耗时阶段" --library tech-stack
zhanlu-worker get --vault $vault --id $knowledgeId
```

查找默认从本地 `main` 的固定 Git 版本读已入库笔记，不读工作区未提交笔记或待确认分支。入库不代表事实已核验。命令输出 JSON；Obsidian 继续用 WikiLink 显示同一套关系。`apps/codex-plugin/` 提供 Codex 的手动导入、检索和文档维护 Skill 源码，不含钩子；dsh 可复用 CLI/JSON，尚没有原生包装。Codex 客户端安装和真实远端/模型联调需单独验证。

`search` 优先返回精确标题，再参考其余标题和正文命中；词之间用空格隔开时，每个词都要命中。结果的 `excerpt` 是命中附近的摘录，`match.kind` 标明匹配类型，`match.section` 指出摘录所在章节（若有）。自动生成的来源提示和关系区块不参与正文匹配；`get` 仍返回完整笔记、状态和来源供独立核对。命中片段只用于定位，不是验证结论。

```powershell
zhanlu-worker search --vault $vault --library debug --query "Ｆｕｓｉｏｎ miss" --format text
zhanlu-worker get --vault $vault --id "engineering:concatd-layout-validation-swallow-e8af094de9" --with-sources
```

全角技术查询会转换为半角匹配常用标识符，完整 ASCII 词在标题里优先于长词子串；默认仍输出 JSON。可选的 `source_details` 从同一个已提交快照读取归档路径、网页 URL 或 Git SHA。解析状态是 `resolved`、`missing`、`ambiguous` 或 `unreadable`，不表示事实已经复核。仅在 Modeling 验收库可用时，可用 `python scripts/benchmark_modeling_lookup.py --vault <Modeling阅读版路径>` 复跑固定的 12 项检索任务。
