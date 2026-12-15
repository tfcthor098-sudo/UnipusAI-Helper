# 2026-12-15 「我的作业」作答完毕后不自动提交
- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `316d4df`
- **工作区状态**：代码已提交 `88bbd46`，exe 已重打
- **记录人**：Claude

## 1. 背景与问题

用户要求加一条限制：「我的作业」部分在完成作答后**不自动提交**，等用户自己手动提交。原流程在最后一页调用 `submit_homework` 点击「提交」并按平台弹窗确认，成功后记为已提交、关闭作答标签页。

## 2. 根因与设计决策

- 作业提交只有两个入口：`answer_homework` 设置的 `_page_submit_override`（在 `_submit_or_finish_tab` 里调用），以及 `_submit_self_check_page`（只有自评勾选的页面直接调用 `executor.submit()`）。两处都要拦住。
- 做成**固定限制**，没有加配置开关（用户说的是「限制」）。`submit_homework` 保留不删，以后要恢复自动提交只需把钩子换回去。
- 新增返回值 `MANUAL_SUBMIT`（`'manual_submit'`）区分「作答完毕待手动提交」和「提交失败」：前者不算错误、不记为已提交。常量放在 `homework.py`，`page_flow.py` 从那里导入（`solver` 包没有导入 `homework`，不构成循环）。
- 作答页**保持打开**：`answer_homework` 只在结果不是 `'filled'` 时关闭新开的作答标签页；驱动切回原标签页，后续作业照常在新标签页打开。
- 工作台把 `'filled'` 的作业状态设为「进行中」（`doing`），并**取消勾选**，避免再次运行时重复作答；本地仍是待作答（不会被当成已提交，也不会进「重新查分」）。用户提交后重新扫描即可看到批阅状态。

## 3. 改动清单与核心符号

- `unipus_helper/homework.py`：新增 `MANUAL_SUBMIT`、`hold_for_manual_submit(driver, log)`（打印题卡完成度、未作答数提醒、提示手动提交，不点击任何按钮）；`answer_homework` 改用该钩子，返回 `'filled'` / `'skipped_no_ai'` / `'error'`，`'filled'` 时不关作答页；模块说明写明限制。
- `unipus_helper/solver/page_flow.py`：`_submit_or_finish_tab` 识别钩子返回 `MANUAL_SUBMIT` → 进度记「已填写，等待手动提交」、`_last_tab_outcome = MANUAL_SUBMIT`、返回 `False`；自评页也交给钩子（`custom_submit` 条件加上 `run.self_check_handled`）。`_submit_self_check_page` 在有 `_page_submit_override` 时不直接提交。
- `unipus_helper/workbench_controller.py`：`_run_homework` 处理 `'filled'`：状态改「进行中」、取消勾选、在任务日志写警告「作业已作答完毕，未自动提交：…请在浏览器中打开的作答页核对答案后手动点击「提交」」。
- `unipus_helper/qml/Main.qml`：「扫描我的作业」按钮提示补一句「作答完毕后不自动提交，需在浏览器中手动提交」。
- `README.md`、`docs/CODEBASE_GUIDE.md`：同步说明。
- `tests/test_homework.py`：新增 7 项——钩子返回 `MANUAL_SUBMIT` 时不调用通用提交、自评页不直接提交、`hold_for_manual_submit` 不点击提交按钮/提示未作答数、`answer_homework` 在 `'filled'` 时不关作答页且不调用 `submit_homework`、出错时仍关闭作答页、工作台不把 `'filled'` 记为已提交。

## 4. 验证与测试结果

- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`：756 项，OK（skipped=56，无头 Chrome 用例未设 `UNIPUS_TEST_CHROMEDRIVER` 跳过）。
- 反证：把钩子换回 `submit_homework`、去掉 `MANUAL_SUBMIT` 分支和自评页拦截后，`test_homework.py` 有 3 项失败；已恢复。
- 重打 exe：第一次（备份 `logs\dist-backup\20261215_112231\`）因旧版 exe 正在运行、`logs\native-ui.log` 被占用（WinError 32）失败，发布目录未受损；用户关闭程序后第二次成功：备份 `config.json`/`logs` 到 `logs\dist-backup\20261215_113025\`，运行 `build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`，EXE 自检通过（Torch 2.15.0+cpu，Whisper 20250625），`config.json` 原样保留，旧日志已拷回发布目录 `logs\`。
- **未运行**：真实账号实测（需用户账号与待作答作业）。

## 5. 后续注意事项与待办

- 实测时看日志：「作业题卡检查：共 N 题…」「已作答完毕，按限制不自动提交」，工作台「提醒与成功」区出现「作业已作答完毕，未自动提交」，浏览器里作答页仍开着且没有提交。
- 浏览器常在后台/最小化运行（`window_guard`），作答页不会自动切到前台，需用户自己切过去。
- 多份作业连续作答时会留下多个作答标签页，各自等待手动提交。
- 如果以后要恢复自动提交：把 `answer_homework` 里的钩子换回 `lambda: submit_homework(driver, stop_event, log)`，并在工作台恢复 `'done'` 分支的使用；相关测试需同步调整。
