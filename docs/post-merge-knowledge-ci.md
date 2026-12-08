# 代码合入后自动生成知识库 PR

## 工作方式

代码 PR/MR 已合入目标分支 → CI 复核合入与来源 → 按现有三库模板生成知识变更 → 在独立的 GitHub 团队 Vault 创建**草稿 PR** → 人工将草稿标为可审核、一人批准并合入 → 团队同步到 Obsidian。

开 PR/MR、更新分支、只审核不合入、关闭未合入、手动运行其他流水线，都不会启动知识导入。GitHub 和 GitCode 用其原生合入事件。GitLab 由目标分支 push 流水线唤起，但如果提交找不到对应的已合入 MR，Worker 会跳过。已存在的知识 PR（包括已关闭或合入）不会再次创建；若上次已推贡献分支但未开 PR，可从原分支继续。没有可归类的 `feat:`、`fix:`、`debug:` 信号或无内容差异时跳过，仍可手动指定意图导入。

从平台读取的是 PR/MR 的变更与版本证据，不读取开发者本地 Agent 会话，也不会执行源码。仍有效的边界：仅支持可确认公开的 GitHub.com、GitLab.com、GitCode.com 源码 PR/MR；GitLab 和 GitCode 仅处理同一源码仓内明确允许公开的内容。知识仓目标是 GitHub.com 独立仓库，须有 `main`、标准 Vault 结构及被忽略的 `.knowledge-runtime/`。Worker 用 API 返回的实际合入 SHA 验证目标分支历史；拿不到可靠证据时不会入库。GitCode 分开读取 v5 的 PR 可见性和 v4 的合入 SHA；如果当前仓库或令牌不能访问任一接口，保持关闭并改用手动导入。

## 安装（保持关闭）

1. 在**源码仓**安装对应模板，开关先不设置：GitHub 将 [模板](../integrations/ci/github-post-merge.yml)复制到 `.github/workflows/zhanlu-post-merge.yml`；GitCode 将 [模板](../integrations/ci/gitcode-post-merge.yml)复制到 `.gitcode/workflows/zhanlu-post-merge.yml`；GitLab 将 [模板](../integrations/ci/gitlab-post-merge.yml)复制到源码仓，由 `.gitlab-ci.yml` 的 `include:local` 引用。若已有 GitLab 顶层 `workflow:rules`，须允许受保护目标分支的 push pipeline。GitLab 流水线必须包含一个常规阶段的任务；如果此模板是唯一的 job，把模板中的 `.post` 改为 `test` 并保证该阶段存在。
2. 准备专用、最好一次性的 Linux runner，标签 `zhanlu-knowledge`（GitHub 和 GitCode 还需 `self-hosted`）。预装可信版本的 `zhanlu-worker`（用可信发布包或指定版本安装到 runner 的系统或虚拟环境，不在此 CI 中执行来源仓代码）、Python 3.11+、Git、`gh`；GitLab 另装 `glab`。不要给不受信任的 job 或 fork 工作流使用此 runner。
3. 为 runner 准备专用的**无工具推理** Hermes 启动器，接受现有 `--ignore-rules -z` 与可选 `--profile` 参数。禁用 Shell、文件、MCP、钩子等能力；启动器应与 forge 凭据隔离，不在 runner 上保存 `gh` 登录或 Git 明文凭据。只配置模型所需变量，不上传个人工作区或 Hermes 会话。本 Worker 不把 forge 凭据传给模型子进程，但环境过滤不是操作系统沙箱。
4. 在目标知识库配置 `main` 分支保护：禁止直接提交、需要一名非 PR 作者批准；Bot 不应拥有绕过权限。给独立 Bot/App 凭据配置目标仓 `Contents: Read and write`、`Pull requests: Read and write`，限于该 Vault；需要 GitLab 读取时使用仅有 `read_api` 的 token。

| 配置 | 值 |
|---|---|
| `ZHANLU_KNOWLEDGE_CI_ENABLED` | 关闭时留空或 `false`；启用时严格写 `true` |
| `ZHANLU_CI_TARGET_BRANCH` | 默认 `main`，也可显式指定受保护的目标分支 |
| `ZHANLU_VAULT_REPOSITORY` | 知识库仓库的 `owner/repository` |
| `ZHANLU_CI_HERMES_EXECUTABLE` | runner 上可信的无工具 Hermes 启动器绝对路径 |
| `ZHANLU_HERMES_PROFILE` | 可选的专用推理配置名 |
| GitHub / GitCode secret `ZHANLU_GITHUB_TOKEN` | 模板映射到 `GH_TOKEN`；仅有目标 Vault 所需权限 |
| GitCode secret `ZHANLU_GITCODE_TOKEN` | 模板映射到 `GITCODE_TOKEN`；仅用于读取源码仓与 PR 元数据 |
| GitLab CI/CD 变量 `GH_TOKEN`、`GITLAB_TOKEN` | 前者写 GitHub Vault，后者供 `glab` 读取源码 MR 数据；均设为 masked、protected |

模型密钥仍只放 runner 推理配置或 CI secret，不放普通变量或仓库。GitHub 和 GitCode 模板可选读取 `ZHANLU_DEEPSEEK_API_KEY` secret，GitLab 可用 masked、protected 的 `DEEPSEEK_API_KEY`。Worker 允许传给 Hermes 的模型环境变量包括 `DEEPSEEK_API_KEY`、`OPENAI_API_KEY`、`OPENAI_BASE_URL`、`OPENROUTER_API_KEY`。其他提供商可在独立推理配置内管理，勿把发布凭据交给推理进程。

## 启用、验证与关闭

前置配置完成后，唯一启用动作是把**源码仓**的 `ZHANLU_KNOWLEDGE_CI_ENABLED` 改为 `true`。它只处理后续到达的事件，不回填历史。先在测试仓合入一个符合命名规范且含有效变更的 PR/MR，检查知识草稿 PR 的 Files changed、来源链接与三库模板，确认目标 Vault 的 `main` 和 Obsidian 没有提前变化。可重跑该流水线验证去重。

关闭时把变量改回 `false`。这不会取消已启动的运行、关闭已开草稿，或回滚已合入的文档；需要时在平台上另行处理。CI 只发布草稿和概要，不提供自动合入或历史重放；超过 24 个 first-parent 提交的 GitLab 单次 push 失败关闭，可使用手动入口。

平台参考：[GitHub 事件](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request_target)、[GitLab CI rules](https://docs.gitlab.com/ci/jobs/job_rules/)、[GitLab 提交关联的 MR](https://docs.gitlab.com/api/commits/#list-merge-requests-associated-with-a-commit)、[GitCode 触发事件](https://docs.gitcode.com/docs/help/home/org_project/pipeline/syntax-reference/trigger-events/)、[GitCode API 认证](https://docs.gitcode.com/docs/apis/)。
