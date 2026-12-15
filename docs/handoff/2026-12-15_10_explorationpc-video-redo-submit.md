# 2026-12-15 旧版播放器计分视频弹题页：低分重做放行与播完提交

- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `0d6359f`
- **工作区状态**：代码已提交 `5e578e3`
- **记录人**：Claude（方案由 Gemini 撰写：[../plans/2026-12-15_03_explorationpc-video-redo-and-submit-fix.md](../plans/2026-12-15_03_explorationpc-video-redo-and-submit-fix.md)）

## 1. 背景与问题

日志 `dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-15_19-53-17.log`：低分重做 `Unit 2 · Section A / Reading comprehension / Critical thinking · Critical thinking skill`（已完成 · 计分 · 0 分），8 秒后报「重做入口未确认」，任务跳过、0 分没刷新。诊断行 `direct=submit:True/editable:0/shell:True/tip:True`：页面有可用的「提 交」、作答详情和题页外壳，唯独作答控件数为 0。

另外，同课程 Unit 1 的 `Critical thinking skill` 首次运行（`ucampus_2026-12-15_11-14-23.log`）播完视频就打印「特殊内容处理完成」进入下一项，从没点页面底部的「提 交」，所以至今没有数字成绩（`[SCORE_MISSING]`）。

## 2. 根因与设计决策

- **A. 重做放行**：`DIRECT_REDO_READY_JS` 要求可用作答控件数 > 0。计分视频弹题页播放前只有视频，题目在播放中以 `.popupBox` 弹出，所以永远是 0。
  - 放行条件加一条「纯视频页」：页面上（弹窗、nav、header 之外）有可见视频，**且没有任何作答控件（包括只读、禁用的）**。
  - 与方案的差别：方案写的是「有可见视频就算」。我收紧成「页面上一个作答控件都没有」，因为「视频 + 只读/禁用题目 + 可用提交按钮」更像已交卷的结果页，旧规则本来就不放行，不能因为页面上有视频就放行。真实页面的控件清单里没有任何作答控件（日志 L815），不受影响。
  - 诊断行在 `editable:` 后面追加 `/video:N`，前缀不变。
- **B. 播完提交**：`_run_special_handlers` 对所有 `VIDEO` 页一律按「不需要答题提交」完成。改为先用只读检测看底部有没有可用的页面「提 交」：
  - 没有（普通 Viewing 等纯视频页）→ 原样完成；
  - 有（计分视频弹题页）→ 关「我知道了」提示、装提交网络钩子、`executor.submit()` + `_wait_for_submit_complete()`；没确认就记 `filled`、`_last_tab_outcome = 'error'`、不写去重键（可重试）；「我的作业」走 `_page_submit_override`，返回 `MANUAL_SUBMIT` 时不提交。
  - `_has_video_page_submit_button` 直接复用 `_check_direct_editable_redo_page()` 的 `submitFound`，所以「什么算页面提交按钮」只有一份定义（选择器、文案、禁用态、弹窗内不算），无 driver / 普通异常返回 False，超时/断连照常上抛。
  - 调用处写 `is True`：`MagicMock(spec=AISolver)` 测试桩会返回 MagicMock；`solver_stub()` 也默认设成 False。
- **C. 重做边界**（方案里的低风险补齐）：
  - 同会话低分自动重做循环清空 `_processed_video_tabs` / `_skipped_video_tabs`（和原来的 `_publish_processed_groups` 一起），否则预处理命中缓存直接跳过播放。转写文本在 `VideoHandler.video_transcript` 里按 URL 缓存，不会重新识别。
  - `VideoHandler._play_video`：视频已结束或停在离结尾不到 2 秒时，先把 `currentTime` 归零再播，免得一开播就结束、弹题全错过。原来两个分支执行的脚本完全相同，顺手合成一个。
  - `_preprocess_video_if_needed`：开播前调用 `_dismiss_known_info_overlays`，只点 `.system-info-cloud-ok-button` 和 `.know-box .iKnow`，不碰视频弹题。

## 3. 改动清单与核心符号

- `unipus_helper/solver/task_flow.py`：`TaskFlowMixin.DIRECT_REDO_READY_JS` 新增 `inPage`、`controls`、`videoCount`、`pureVideo`，`ready` 认 `editableCount > 0 || pureVideo`，返回值加 `videoCount`；`_report_redo_entry_unconfirmed` 诊断追加 `/video:`；`process_selected_tabs` 低分重做循环清三类缓存。997 行（上限 1000）。
- `unipus_helper/solver/page_flow.py`：`_run_special_handlers` 的 VIDEO 分支；新增 `PageFlowMixin._has_video_page_submit_button`、`PageFlowMixin._submit_scored_video_page`。
- `unipus_helper/content_handlers.py`：`VideoHandler._play_video` 结尾归零后再播。
- `unipus_helper/solver/media.py`：`MediaMixin._preprocess_video_if_needed` 开播前关提示弹窗。
- 测试：
  - `tests/test_redo_controls.py`：离线 2 项（诊断行 `direct=submit:True/editable:0/video:1/shell:True/tip:True`；`_has_video_page_submit_button` 无 driver、非 dict、普通异常返回 False，断连上抛）。无头 Chrome 4 项：按日志还原的计分视频页放行且不点任何东西；纯视频无提交、提交禁用、只有弹窗内视频、视频 + 只读/禁用控件都不放行；提交按钮检测只认页面提交；视频停在结尾或离结尾不到 2 秒时从 0 开播，停在中间时不动。
  - `tests/test_page_flow_paths.py`：普通视频页不提交；计分视频页提交成功、提交未确认、点击失败不等待、「我的作业」留给手动提交、播放失败不提交。
  - `tests/test_task_safety.py`：`REAL_METHODS` 加 `_submit_scored_video_page`，`solver_stub()` 默认 `_has_video_page_submit_button` 返回 False；新增低分自动重做清空视频缓存。
- `docs/CODEBASE_GUIDE.md`：`task_flow.py` 一行与 `_run_special_handlers` 一行补上新行为和新符号。

## 4. 验证与测试结果

- 定向（设置 `UNIPUS_TEST_CHROMEDRIVER`，`PYTHONPATH=tests`）：`test_redo_controls test_page_flow_paths test_task_safety test_solver_wiring test_code_size_budget test_issue75_fixes` → 223 项通过；新增的 4 项无头 Chrome 用例确认实际运行（没有被跳过）。
- 反证（临时脚本逐项改回、跑对应用例、自动还原，仓库文件不留改动）6 项全部有效：
  - `editableCount > 0 || pureVideo` 改回 `editableCount > 0` → 计分视频页放行用例失败；
  - `pureVideo` 去掉「没有任何作答控件」→ 「视频 + 只读控件」负例失败；
  - 去掉诊断里的 `/video:` → 诊断用例失败；
  - 重做循环只清 `_publish_processed_groups` → 清缓存用例失败；
  - VIDEO 提交分支改成 `if False:` → 计分视频提交、「我的作业」2 项失败；
  - 去掉 `v.currentTime = 0;` → 从头播放用例 2 个子用例失败。
- 全量：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（含无头 Chrome）→ 816 项通过（原 804 项 + 新增 12 项）。
- `scripts/size_report.py`：全部在预算内（`task_flow.py` 997/1000，`page_flow.py` 823，`content_handlers.py` 1151/1253，`process_selected_tabs` 305/333）；改动文件全为 LF。
- 打包：打包前确认打包版没在运行，把 `config.json` 与 `logs\`（33 项）备份到 `D:\tmp_unipus_backup_20261215_videoredo\`；`build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 构建成功、EXE 自检通过（Torch 2.15.0+cpu，Whisper 20250625）；`config.json` 与备份的 SHA-256 一致，`logs\` 已从备份补回（33 项）；用 PyInstaller 读包确认 `task_flow`（`pureVideo`）、`page_flow`（「视频页面已提交完成」）、`content_handlers`（`v.currentTime = 0`）、`media`（`_dismiss_known_info_overlays`）都是新代码。
- **未运行**：真实账号重跑 `Critical thinking skill`（重做放行、视频弹题、播完提交与刷新成绩都没有在真实页面验证）。

## 5. 后续注意事项与待办

- **待真实账号实测**（重跑 `Unit 2 · Critical thinking skill` 低分重做）：
  1. 应出现「页面已直接处于可重新作答状态（含可用提交按钮与作答控件），无需点击重做按钮」（这句文案没改，视频页也打印它），然后播放视频、监视弹题；
  2. 播完应出现「视频页面已提交完成」，重新读分后成绩刷新。
  3. 若仍报「重做入口未确认」，看诊断行：`video:0` 说明视频选择器没认出播放器；`video:N` 且 `editable:0` 却没放行，说明页面上有只读/禁用的作答控件（`controls.length > 0`），把「可见控件」整行发回。
- 首次（非重做）跑到计分视频弹题页时，现在也会在播完后提交。Unit 1 的 `Critical thinking skill`（已完成但没有数字成绩）能不能在工作台里选中重做、补上成绩，未验证。
- 只处理「停在结尾」的进度记忆；平台若把进度记在视频中段，前面的弹题仍会错过（没有改成一律从头播，以免普通长视频每次都从头开始）。
