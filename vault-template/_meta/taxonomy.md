# Taxonomy v1

默认知识类型与目录：

- `topic` → `knowledge/topics/`
- `entity` → `knowledge/entities/`
- `method` → `knowledge/methods/`
- `comparison` → `knowledge/comparisons/`
- `note` → `knowledge/notes/`

目录是导航，不是身份。团队或个人可以通过 Git 变更调整目录，但稳定知识 ID 不随路径变化。新增类型必须先更新 Schema 与确定性校验器。

Git 导入在已有 `type` 之外带分区 `library`：开发库 `dev`、技术栈 `tech-stack`、Debug `debug`。三份入口在 `_meta/sections/`，不作为知识节点。旧记录缺少 `library` 仍按原 ID 和原路径读取。
