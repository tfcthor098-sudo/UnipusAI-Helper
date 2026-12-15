# 2026-12-15 写作/翻译题 iCorrect 提交确认超时（60s）与网络钩子修复

- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `f8e8696`
- **工作区状态**：代码已提交 `49cff7d`
- **记录人**：Claude（方案由 Gemini 撰写：[../plans/2026-12-15_02_icorrect-submit-wait-and-diag-fix.md](../plans/2026-12-15_02_icorrect-submit-wait-and-diag-fix.md)）

## 1. 背景与问题

日志 `ucampus_2026-12-15_12-44-49.log`（3.9.20）里 10 项课程任务 3 项「已跳过」、3 项「未确认完成」：

- 3 项跳过是纯讲解/范文页（`Learning` / `Sample`），无作答控件，按既有安全设计归为 `skipped_no_answer`，**不改**。
- 3 项未确认都是计分写作/翻译题（`Structured writing · Practicing`、`Sentence translation`、`Paragraph translation · Task 2`），走 U 校园 iCorrect 智能评测：填完后 60s 超时，诊断只有 `xhr(req=74~78, inFlight=0/7, grading=True) | 可见按钮=['提 交[btn]']`，事后补查成绩全部 `SCORE_MISSING`。

## 2. 根因与设计决策

1. **钩子判定顺序**（`_install_submit_network_hook` 的 `inspectResponse`）：`/icorrectId/` 命中就置 `gradingPending=true` 并 `return`，于是响应里同时带 `icorrectId` 和 `GradeStatus: 1`（评测完成）时永远锁死在「评测中」；`/submit` 返回 `code:0` + `icorrectId` 时也永远不置 `submitSucceeded`，「接口成功 + 页面显示作答结果」这条确认通道对所有 iCorrect 题失效。
2. **诊断盲区**：看不出 `/submit` 和 `/grade/content` 各发了几次、最后一次返回了什么。
3. **60s 上限偏短**：长文写作/段落翻译高峰期评测排队超过 60s，超时后直接跳回课程主页，可能打断前端轮询导致不落库。

设计决策：

- 新判定顺序：先记下 `/submit` 的 `code:0`（`submitSucceeded=true`，不管是否带 `icorrectId`），再按「`GradeStatus:1`（完成，`gradingCompleted=true`）> `GradeStatus:0` 或 `/grade/content` 的 `code:10`（评测中）> `/submit` 带 `icorrectId`（排队）> `/submit` 的 `code:0`（普通提交完成）> `/grade/content` 的 `code:0` 且无 `icorrectId`」更新 `gradingPending`；其它业务码不改状态，只留诊断。
- 安全红线不变：网络确认还要求页面出现「继续学习 / 作答详情」，抽成 `_is_network_submit_confirmed`，`gradingCompleted=true` 也能走这条通道。
- 诊断只记路径（去协议、域名、query、hash，防 token 进日志）和短状态字段（`code` / `GradeStatus` / `status` / `msg` / `message`，总长 ≤ 100），不回显响应正文（作文内容）。
- 与方案的偏差：`_is_network_submit_confirmed` 写成 `page_waits.py` 的模块函数而不是 `SubmitWaitMixin` 静态方法——`solver_stub()` 是 `MagicMock(spec=AISolver)`，经 `self` 调用会返回真值 MagicMock，让现有「只凭接口不算」的测试误过；`REAL_METHODS` 的 `partial(method, solver)` 也不适用静态方法。
- 钩子 JS 提成模块常量 `_SUBMIT_MONITOR_JS`（原始字符串，正则不再双写反斜杠），`_install_submit_network_hook` 本体只剩几行，免得逼近 150 行函数上限。
- 顺带：XHR `responseType` 为 `json` 时读 `responseText` 会抛错，回调里整段被吞；改为 `xhrText()` 按类型取文本。
- 主循环里 `execute_script` 的调用次数和顺序没变（现有测试按次序提供返回值）。

## 3. 改动清单与核心符号

- `unipus_helper/page_waits.py`
  - `_SUBMIT_MONITOR_JS`：新增状态字段 `submitReq`、`gradeReq`、`gradingCompleted`、`lastUrl`、`lastStatus`、`lastSnippet`（`reset()` 全部归零）；重写 `inspectResponse`；`pathOf` / `snippetOf` / `countRequest` / `xhrText`；HTTP ≥ 400 的 `lastError` 改为只带路径。
  - `_read_submit_network_state`：在原 5 键外返回上述 6 个新键。
  - `_is_network_submit_confirmed(net_state, body_text)`：新增。
  - `_describe_submit_net_extras` + `_describe_submit_timeout_state`：追加 `submit=…, grade=…, ok=…, graded=…` 与 `last=<状态码> <路径> <摘要>`（只传旧 5 键时输出不变）；按钮标 `:disabled` / `:loading`；页面状态词 `页面状态=[…]`（`_SUBMIT_PAGE_STATUS_WORDS`）。
- `unipus_helper/solver/submit_wait.py`：`_wait_for_submit_complete` 默认 `grading_timeout` 60 → 120（`timeout=18` 不变，只有检测到评测进行中才延长）；网络确认改调 `_is_network_submit_confirmed`。
- `tests/test_submit_wait_hook.py`（新增 13 项）：离线 6 项（120s 默认上限的继续等待与超时诊断、`gradingCompleted` + 结果页确认、确认函数各分支、诊断新旧格式）；无头 Chrome 7 项（页面内假 XHR / fetch 回放：iCorrect 提交→评测中→评测完成、转义 JSON 里的 `GradeStatus`、普通提交、业务错误码只留痕且不带正文与 query、HTTP 500、非目标请求忽略、禁用按钮与「评测中」诊断）。
- `docs/CODEBASE_GUIDE.md`：`page_waits.py` 一行补上新符号。

## 4. 验证与测试结果

- 新增测试：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_submit_wait_hook.py"`（设置 `UNIPUS_TEST_CHROMEDRIVER`）→ 13 项通过。
- 反证：把 `if (hasIcorrect) { gradingPending = true; return; }` 放回最前面、默认上限改回 60 → 4 项失败（iCorrect 主流程、转义 JSON、120s 继续等待、120s 超时诊断），恢复后通过。
- 全量：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（含无头 Chrome）→ 793 项通过（含 `test_code_size_budget`、`test_solver_wiring`）。
- `scripts/size_report.py`：全部在预算内；改动文件全为 LF。
- 打包：`build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` **失败**——打包版 exe 正在运行，`logs\native-ui.log` 被占用，PyInstaller 清理旧目录时报 WinError 32。清理中途已删掉 29 个旧日志，已从打包前的备份（`D:\tmp_unipus_backup_20261215\`，含 `config.json` 与 `logs\`）补回，`config.json` 未受影响。用户关闭程序后重跑同一命令：构建成功、EXE 自检通过（Torch 2.15.0+cpu，Whisper 20250625），`config.json` 与备份一致，`logs\` 已从备份补回（33 项）。
- **未运行**：真实账号重跑 3 项写作/翻译题（需要用户账号和平台实时评测）。

## 5. 后续注意事项与待办

- 打包坑：打包会清空整个 `dist\UnipusAI-Helper-Redo-FastStartup`（含 `logs\`），打包版运行中会因文件占用失败且已删掉部分文件；先确认程序已关闭，并先备份 `config.json` 与 `logs\`。
- **待真实账号实测**：保留勾选重跑 Unit 1 的 `Structured writing / Practicing`、`Sentence translation`、`Paragraph translation / Task 2`。看日志：① 是否 120s 内「提交按钮已消失」或「提交接口已返回成功，页面已显示作答结果」并出分；② 若仍超时，`超时现场诊断` 里的 `submit=` / `grade=` / `last=` 会给出两个接口的次数和最后一次返回摘要，据此再定下一步。
- 平台真实 `/grade/content` 返回格式未抓到实样，判定按方案推测的字段（`GradeStatus`、`code:10`、`icorrectId`）。若实测发现别的完成标志，改 `_SUBMIT_MONITOR_JS` 的 `inspectResponse` 并在 `SubmitNetworkHookBrowserTests` 补用例。
- 方案里的低优项没做：`_generate_content_hash_from_direction()` 在纯 `Learning` 页空等 15 秒（`page_nav.py`）。已在 `86a0062` 单独处理，见 [2026-12-15_09_content-hash-no-wait.md](2026-12-15_09_content-hash-no-wait.md)。
- 日志开头 `[作业 1/1] 写作2-Book 1` 题卡显示「已作答 0 题」与本次无关，提醒用户手动提交前核对。
