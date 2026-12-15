# 已归档方案（Archive）

本目录存放**已完成实施**（或已执行全部排期项、其余项明确不排期）的历史修改/重构方案；待实施的新方案仍放在上一级 `docs/plans/`。

| 日期 | 方案文件 | 主题摘要 | 对应提交 | 对应交接记录 | 状态 |
| --- | --- | --- | --- | --- | --- |
| 2026-12-14 | [2026-12-14_02_log-copy-ux-upgrade.md](2026-12-14_02_log-copy-ux-upgrade.md) | 运行日志复制体验升级（分裂复制按钮、行尾复制、右键菜单、文本模式、AI 排查包） | `6090fad` | [2026-12-14_10_log-copy-ux.md](../../handoff/2026-12-14_10_log-copy-ux.md) | 已完成并打包 |
| 2026-12-14 | [2026-12-14_03_explorationpc-direct-redo-fix.md](2026-12-14_03_explorationpc-direct-redo-fix.md) | 旧版播放器直接可重做页不再误判「未确认重新作答入口」 | `09b9088` | [2026-12-14_09_explorationpc-direct-redo.md](../../handoff/2026-12-14_09_explorationpc-direct-redo.md) | 已完成（实测通过） |
| 2026-12-14 | [2026-12-14_cleanup-01_giant-functions.md](2026-12-14_cleanup-01_giant-functions.md) | 整理 01：拆小巨型函数与超大文件（4.1/4.3/4.4 完成，4.2 不排期） | `9cb1f34`…`b882abf` | [06](../../handoff/2026-12-14_06_split-process-current-tab-content.md) / [07](../../handoff/2026-12-14_07_split-answer-executor.md) / [08](../../handoff/2026-12-14_08_split-parser-strategies.md) | 已完成（全部排期项） |
| 2026-12-14 | [2026-12-14_cleanup-02_solver-mixin-lookup.md](2026-12-14_cleanup-02_solver-mixin-lookup.md) | 整理 02：AISolver mixin 接线护栏、方法位置脚本与测试桩 `REAL_METHODS`（A.1/A.3/B' 完成，A.2/B 不排期） | `5b22986`, `b005e34` | [2026-12-14_05_solver-wiring-guard.md](../../handoff/2026-12-14_05_solver-wiring-guard.md) | 已完成（全部排期项） |
| 2026-12-14 | [2026-12-14_cleanup-03_line-endings.md](2026-12-14_cleanup-03_line-endings.md) | 整理 03：工作区换行符统一为 LF | `aebe270` | [2026-12-14_04_line-endings-lf.md](../../handoff/2026-12-14_04_line-endings-lf.md) | 已完成 |
| 2026-12-14 | [2026-12-14_dropdown-zero-score-and-submit-loop-fix.md](2026-12-14_dropdown-zero-score-and-submit-loop-fix.md) | 下拉选择填空 0 分交白卷与提交确认弹窗死循环修复 | `93faef4` | [2026-12-14_03_dropdown-zero-score-and-submit-loop.md](../../handoff/2026-12-14_03_dropdown-zero-score-and-submit-loop.md) | 已完成 |
| 2026-12-11 | [2026-12-11_02_config-hot-reload.md](2026-12-11_02_config-hot-reload.md) | 配置保存后免重启热生效 | `918cec8` | [2026-12-11_02_config-hot-reload.md](../../handoff/2026-12-11_02_config-hot-reload.md) | 已完成 |
| 2026-12-11 | [2026-12-11_minimized-screenshot-timeout-fix.md](2026-12-11_minimized-screenshot-timeout-fix.md) | 最小化浏览器下题目截图超时卡死修复 | `bf4e193` | [2026-12-11_minimized-screenshot-timeout-fix.md](../../handoff/2026-12-11_minimized-screenshot-timeout-fix.md) | 已完成 |
| 2026-12-10 | [2026-12-10_split-04_aisolver.md](2026-12-10_split-04_aisolver.md) | 拆分主模块第 4 步：`AISolver` 拆为 mixin | `b858d36` | [2026-12-10_07_split-04-aisolver-mixins.md](../../handoff/2026-12-10_07_split-04-aisolver-mixins.md) | 已完成 |
| 2026-12-10 | [2026-12-10_split-03_answer-executor-and-handlers.md](2026-12-10_split-03_answer-executor-and-handlers.md) | 拆分主模块第 3 步：`AnswerExecutor`、Publish 与内容处理器 | `6334091`, `dec23e9`, `b83008f` | [2026-12-10_06_split-03-answer-executor-and-handlers.md](../../handoff/2026-12-10_06_split-03-answer-executor-and-handlers.md) | 已完成 |
| 2026-12-10 | [2026-12-10_split-02_parsing-prompt-ai.md](2026-12-10_split-02_parsing-prompt-ai.md) | 拆分主模块第 2 步：题目模型、解析、提示词与 AI 客户端 | `5ee92fe`, `520787b` | [2026-12-10_05_split-02-parsing-prompt-ai.md](../../handoff/2026-12-10_05_split-02-parsing-prompt-ai.md) | 已完成 |
| 2026-12-10 | [2026-12-10_split-01_runtime-and-login.md](2026-12-10_split-01_runtime-and-login.md) | 拆分主模块第 1 步：公共运行时、页面工具与登录生命周期 | `f0f7168` | [2026-12-10_04_split-01-runtime-and-login.md](../../handoff/2026-12-10_04_split-01-runtime-and-login.md) | 已完成 |
| 2026-12-10 | [2026-12-10_02_dropdown-and-text-extract-fix.md](2026-12-10_02_dropdown-and-text-extract-fix.md) | 下拉选择填空菜单隔离与写作题数字误截断修复 | `2e911ea`, `d99046d` | [2026-12-10_03_dropdown-and-text-extract-fix.md](../../handoff/2026-12-10_03_dropdown-and-text-extract-fix.md) | 已完成 |
| 2026-12-10 | [2026-12-10_login-form-missing-fix.md](2026-12-10_login-form-missing-fix.md) | SSO 首次登录页缺失/降级旧版 CAS 兼容修复 | `526c00e` | [2026-12-10_02_login-form-missing-fix.md](../../handoff/2026-12-10_02_login-form-missing-fix.md) | 已完成 |
