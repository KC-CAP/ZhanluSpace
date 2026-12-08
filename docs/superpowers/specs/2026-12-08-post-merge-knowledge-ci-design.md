# 合入后知识提取设计

目标：代码合入后，自动复用三库提取与验证能力，向独立的 GitHub 团队 Vault 提交草稿 PR。一人审核知识 PR 后才同步至正式知识库。不新增工作台，不替代两个手动入口。

## 方案

- 项目 CI（采用）：由源码仓接收合入后的信号并启动 Worker。初版不需要网络监听服务。
- Webhook（暂不采用）：适合统一管理大量仓库，但要部署接收服务并管理重试、验签和队列。

## 约束

- CI 模板留在 `integrations/ci/`，复制到源码仓才注册。仅当 `ZHANLU_KNOWLEDGE_CI_ENABLED=true` 才执行。
- GitHub 和 GitCode 使用已合入 PR 事件；GitLab 使用目标分支 push 并向 API 核实 SHA 对应的已合入 MR。目标分支还须与 API 一致、合入 SHA 须在远端目标分支历史中。GitCode 适配用于 Modeling 源码托管场景。
- CI 不运行源码，也不读取开发者的本地 Agent 上下文。沿用现有可共享边界，只发布确认公开、已合入且无私人 Agent 摘要的来源。
- 每个合入 PR/MR 对应独立的确定性知识贡献分支。先查历史 PR；存在则跳过；上次已推分支但未开 PR 时可恢复。禁止直推知识库 main、自动合入或强推。
- CI 运行在事先装有可信版本 Worker、Hermes、Git、gh（GitLab 另需 glab）的 runner。Vault 写凭据只放 CI secrets，不入源码、Vault 或日志。
