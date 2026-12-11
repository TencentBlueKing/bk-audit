# 跨端能力

## Skills

| 任务 | 入口 | 用途 |
| --- | --- | --- |
| 项目上手与能力选配 | [bk-audit-onboarding](skills/bk-audit-onboarding/SKILL.md) | 按场景诊断、选配、准备与验收；无源码也可先做计划 |
| 生成、校验或提交改动 | [generate-project-commit](skills/generate-project-commit/SKILL.md) | 按前端、后端或混合范围选择检查与 hook |
| 审查开源材料中的敏感信息 | [open-source-security-review](skills/open-source-security-review/SKILL.md) | 核对公开提交、PR 与发布材料的披露边界 |
| 准备版本日志和元数据 | [bk-audit-version-release](skills/bk-audit-version-release/SKILL.md) | 固定发布范围，在 notes 分支准备可合入 main 的改动 |

外部技能集合 Superpowers 的用途与选用条件见 [Skills 清单](skills/bk-audit-onboarding/references/capabilities.md#skills)；不因列入来源默认启用其全部工作流。

## 工具与运行环境

新 worktree 按 [项目建树指引](../../AGENTS.md#新建-worktree)准备。需要检查本地文件或接入已登记的资料时，可用[工作树检查工具](tools/worktree-bootstrap/README.md)。

Git、前后端工程工具、提交校验器和技能维护工具 skills CLI 的准备依据见 [工具清单](skills/bk-audit-onboarding/references/capabilities.md#工具与运行环境)。实际版本、命令及 hook 以当前 checkout 的工程源为准，不在此维护第二套规则。

## MCP 接入

Serena、Context7 的用途、上游来源与只读验收见 [MCP 清单](skills/bk-audit-onboarding/references/capabilities.md#mcp-接入)。MCP 接入与 skills 安装分别核实；已列出不表示已安装、连接或授权。

能力目录维护直接读 [架构与维护约定](../architecture.md)。
