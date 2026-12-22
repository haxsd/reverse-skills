# AGENTS.md

本仓库是精简逆向工程 agent 技能包（授权门禁、路由、通用分诊与各领域静态/动态方法论），对陌生人可见。

## 仓库边界：内部资料不进公开仓库

**内部资料**——交接说明、内部方案与审查/审计记录、本机环境细节、真实样本与未授权目标信息——一律写进私有记录仓库 `haxsd/haxsd-dev-records` 的 `reverse-skills/` 分区。

公开仓库不得出现以下路径：`HANDOFF.md`、`BRANCH_ISOLATION.md`、`docs/plans/**`、`docs/superpowers/**`、`docs/quality-review-*`、`docs/history/**`、`docs/reviews/**`、`docs/validation/**`、`archive/legacy/**`。CI 的 `records-guard` 任务会在当前树或历史里发现它们时失败。

- 文档与脚本不得写死本机绝对路径、真实账号或未授权目标细节。
- 提交信息里不写内部细节（账号、机器路径、真实样本信息），这些写进记录仓库。
- 收尾检查：在记录仓库运行 `sync-records.ps1`（扫描已登记的公开仓库当前树与历史）。
