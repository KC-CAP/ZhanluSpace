# ZhanluSpace

Zhanlu Knowledge 是一个以普通 Markdown、YAML Frontmatter 和 Git 为事实层的个人与团队知识库工具。Obsidian 提供阅读、编辑和关系可视化界面；Hermes 生成结构化知识提案；确定性 Worker 负责路径、Schema、关系、风险与 Git 事务。

个人模式已支持单个 Markdown/TXT 文件和 HTTP/HTTPS 网页。团队模式可把变更保留在贡献分支、推送到 GitHub 并创建 PR；可选的合入后知识提取提供 CI 模板，默认关闭。PDF、DOCX、OCR、批量导入、PPTX、XLSX、音频和视频不属于当前支持范围。

```mermaid
flowchart LR
    A["文件或网页"] --> B["规范化与内容寻址"]
    B --> C["Hermes 结构化提案"]
    C --> D["确定性编译、校验与风险分类"]
    D -->|"低风险"| E["Git 提交并快进 main"]
    D -->|"高风险"| F["提案分支"]
    F --> G["查看 Diff 并按精确 head 确认"]
    E --> H["Obsidian Vault"]
    G --> H
```

## 当前能力

- 拖入一个本地 `.md`/`.txt` 文件，或输入一个 `http`/`https` URL。可选择技术栈、开发或 Debug 库，按[三库写作规范](docs/three-library-writing.md)出待确认提案；留空走通用导入。
- 手动导入 PR / MR / Git 提交。只看 Git 或补充已选 Agent 摘要，都使用同一套模板与确认流程。默认仍只有手动入口；团队可另行开启[合入后知识提取 CI](docs/post-merge-knowledge-ci.md)，只生成待审核的知识库草稿 PR。
- 网页正文清洗、文本规范化、SHA-256 内容寻址与重复素材识别。
- Hermes 在隔离作业目录中返回严格 JSON 提案，不能自行选择文件路径或执行 Git。
- 知识、来源、关系均使用稳定 ID；Obsidian Wikilink 是可重新生成的显示层。
- 低风险新增自动创建审计提交并快进本地 `main`。
- 修改既有知识、反驳或取代等高风险变化停在提案分支，必须查看差异后确认精确 branch/head。
- 脏工作区、过期提案、无效模型输出、超时、取消或校验失败不会覆盖无关用户修改。
- 团队模式下所有导入都保留在贡献分支并创建 GitHub PR；不会在本地自动合入 `main`。
- 团队 PR 通过本机 GitHub CLI（`gh`）认证创建；API Key 和 GitHub 凭据不写入 Vault 或 Git。
- 不安装 Obsidian 时，Vault 仍然是可读、可迁移、可校验的 Markdown/Git 仓库。

## 快速开始

### 1. 准备 Vault

新建空目录，把 `vault-template/`（包括隐藏的 `.gitignore`、`.gitattributes` 和 `.obsidian/`）复制进去，然后初始化本地 `main`：

```powershell
$vault = "D:\path\to\knowledge-vault"
New-Item -ItemType Directory -Force -Path $vault | Out-Null
Get-ChildItem -Force .\vault-template | Copy-Item -Destination $vault -Recurse -Force
git -C $vault init -b main
git -C $vault add .
git -C $vault commit -m "Initialize knowledge vault"
```

用 Obsidian 打开该目录。模板的全局关系图谱默认只显示 `knowledge/` 下的 Markdown 知识；来源与导入清单仍可通过文件列表打开。已有 Vault 不会被重写；如需同样的视图，在全局图谱的“搜索文件”里填 `path:/^knowledge\/.*\.md$/`，关闭标签与附件，并开启“仅显示已存在的文件”。

如果 Vault 已把 `.obsidian/graph.json` 纳入 Git，修改图谱设置后需要提交这项配置，才能满足下一次导入的干净工作区要求。

### 2. 配置 Hermes

已安装的 Hermes 版本应能完成一次纯推理命令：

```powershell
hermes model
hermes --ignore-rules -z "Return one JSON object with key smoke and value ok."
```

模型密钥由 Hermes、本地模型服务或环境变量管理。插件只保存 Hermes 可执行文件和配置名称，不保存 API Key、GitHub Token 或模型响应。

### 3. 安装插件与 Worker

```powershell
.\scripts\install-plugin.ps1 `
  -VaultPath $vault `
  -PythonPath "C:\path\to\python.exe" `
  -HermesPath "C:\path\to\hermes.exe" `
  -NodePath "C:\path\to\node.exe" `
  -PnpmPath "C:\path\to\pnpm.cmd"
```

脚本拒绝仓库源码根目录、用户主目录、盘符根目录、非 Git Vault 和尚未由 Obsidian 打开的目录。它在插件目录内安装独立 Worker 环境，并通过本地 Git exclude 保持 Vault 干净。

在 Obsidian 的“第三方插件”中启用 Zhanlu Knowledge，再点击左侧书本加号或运行命令“打开 Zhanlu 知识导入”。插件设置里的“检测环境”不会读取素材，可以先验证 Python Worker、Hermes 与 Git。

### 4. 团队模式预览

团队 Vault 必须是 GitHub 仓库的本地克隆，默认分支为 `main`，远端名为 `origin`。每位成员使用自己的 GitHub 账号，并在本机安装 GitHub CLI 后执行 `gh auth login`。在插件设置中将“知识库模式”切换为“团队”，并填写精确的 `owner/repository`；Worker 会验证它与 `origin` 的 fetch/push 地址相同，并在导入页显示目标仓库。开始导入前，Worker 会从 `origin/main` 同步；每次变更会推送到成员分支并创建可直接审核的 PR。

想由源码仓在代码合入后自动创建知识库草稿 PR，可另装[合入后提取 CI](docs/post-merge-knowledge-ci.md)。团队模式启用前，仓库管理员应在 GitHub 保护 `main`：禁止直接 push，要求至少一个由非提交者作出的批准，并要求现有检查通过。未配置这些规则时，GitHub 可能允许绕过审核合并，因此应先在测试仓库试用。只有一位 GitHub 成员且没有独立 Bot 时，无法实现独立审批；请使用个人模式。手动发布失败时，插件会显示保留在本地的贡献分支和提交，需手动恢复推送或创建 PR。

## 使用与恢复

导入页会在开始前显示 Hermes 配置和数据去向。运行中依次显示排队、读取、提取、编译、校验、提交与合入；随时可以取消。

### 手动导入代码变更

在 Obsidian 的「知识导入」切换为「PR / MR / Git 提交」，填源码仓绝对路径，然后指定完整 commit SHA、`BASE..HEAD` 或 PR/MR 链接。对没有 `feat:`、`fix:` 或 `debug:` 约定的提交，可手动选择意图。已有特性的后续变更可填目标知识 ID。

- 无需 Agent 插件即可使用 Obsidian 入口或 `zhanlu-worker git-import`；Agent 可以显式附带一份当前任务摘要。两条路径生成相同结构的文档，不读取会话历史、不监听提交。
- GitHub.com PR 和 GitLab.com MR 使用本机 `gh` 或 `glab` 的权限读取。请先准备对应仓库的本地 checkout（`origin` 必须匹配），并确保比较所需 Git 对象已存在；Worker 不会自行 checkout、运行代码或补 fetch 源码。
- 个人 Git 导入需要核对差异后确认。团队来源若尚未合入、不能确认公开可共享，或附带 Agent 摘要，生成本机预览，不创建远端知识 PR。符合共享条件的变更仍由团队知识 PR 审核。

命令行、Agent 摘要格式及只读检索见[开发文档](docs/development.md#手动导入与-agent-调用)。

- 新导入的 Markdown 只生成一份标准来源笔记 `source.md`，原件按字节保存为 `original.md.txt`；新清单用素材名称作标题，原有清单和原件不迁移。
- 新建知识须有可辨识的概念标题和能独立阅读的说明。日历式、占位符或正文不足的提案会暂停，不会写入；如返回 `KNOWLEDGE_QUALITY_FAILED`，可改用包含背景、结论和证据的素材后重试。
- 大文件与长网页会自动按标题、段落或行拆分。任一段失败或段间操作冲突时整次导入停止。长文档可能需要调高 Zhanlu 设置中的整次任务超时（默认 300 秒）；Hermes 每段默认仍为 120 秒。若提示超过 32 段，请先在素材侧拆成更小的文档。
- 个人模式低风险结果：位于 `main`，可使用插件复制的 `git show --stat --oneline <head>` 检查提交。
- 个人模式高风险结果：位于 `knowledge/<日期>-<任务>`，先运行复制的 `git diff main...<branch>`，再点击“确认合入”。团队模式的变更始终保留在贡献分支，审核和合并在 GitHub PR 中完成。
- 失败作业：诊断与暂存材料位于 `.knowledge-runtime/jobs/<job-id>/`，该目录不进入 Git。
- 工作区不干净：先自行 commit 或 stash；Worker 不会替用户丢弃修改。
- 高风险提案暂不接受：保留分支即可；确认前不要改写或强推该分支。

更完整的人工验收步骤见 [docs/manual-test.md](docs/manual-test.md)，开发与验证环境见 [docs/development.md](docs/development.md)。

## 卸载

在 Obsidian 中停用插件并关闭应用，然后删除 Vault 下的 `.obsidian/plugins/zhanlu-knowledge/`。如不需要诊断记录，可在确认绝对路径属于该 Vault 后删除 `.knowledge-runtime/`。知识、来源与 Git 历史不会随插件卸载而删除。

## 明确限制

- 第一阶段只接受单个 Markdown/TXT 文件或 URL；不支持批量目录、PDF、DOCX、PPTX、XLSX、图片 OCR、音频或视频。
- 目前没有针对知识库任意 PR 的独立检查工作流、CODEOWNERS 模板生成、审核状态跟踪或成员一键同步。合入后提取任务仅管理其自动生成的知识 PR。
- URL 获取仅处理可直接访问的 HTML，不负责登录态、付费墙、复杂 JavaScript 渲染或反爬绕过。
- 真实模型质量与费用取决于用户选择的 Hermes 提供商；Worker 只能保证提案边界和确定性落盘，不能保证模型陈述必然正确。
- 第一阶段仅支持 Obsidian 桌面版和本地文件系统 Vault。

## 验证

```powershell
.\scripts\verify.ps1 `
  -PythonPath ".\.venv\Scripts\python.exe" `
  -NodePath "C:\path\to\node.exe" `
  -PnpmPath "C:\path\to\pnpm.cmd"
```

该命令运行 Python 单元/E2E、覆盖率、插件测试、类型检查、生产构建和 `git diff --check`。

## 设计资料

三库有两个手动入口：导入网页 URL 或文件；导入 PR/MR 或 Git 提交。提交可用插件补当前 Agent 上下文，也可不装插件直接分析 Git，两支共用文档模板。[合入后提取](docs/post-merge-knowledge-ci.md)是独立的可选集成，不监听本地提交，且默认关闭。

- [三库工程知识闭环需求](docs/requirements.md)
- [系统设计与三库工作流总图](docs/superpowers/specs/2026-08-03-obsidian-hermes-knowledge-vault-design.md#222-工作流总图)
- [开发文档：三库与 Agent 接入](docs/development.md#三库与-agent-接入)
- [第一阶段实施计划](docs/superpowers/plans/2026-08-03-local-personal-knowledge-loop.md)
- [依赖许可证审计](docs/licenses.md)
