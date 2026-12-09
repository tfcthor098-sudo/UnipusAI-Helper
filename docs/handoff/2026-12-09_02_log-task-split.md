# 2026-12-09 运行日志任务处理区拆分为「任务信息」与「提醒与成功」

- **日期**：2026-12-09
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `1ea3422`
- **工作区状态**：已随前序未提交 SSO 修复与交接文档一并提交
- **记录人**：Gemini

## 1. 背景与需求

用户反馈运行日志中「任务处理与AI」分区在批量做题时会输出大量普通过程信息，容易淹没提醒与完成记录；其中「提醒」里常包含任务跳过提示，需要单独整理出来复制给 AI 对应处理。因此要求把任务处理日志再次拆分为两个独立分区：
- **信息部分**：单独开区记录普通过程信息。
- **提醒和成功部分**：单独开区记录提醒（含跳过提示）与成功结果，便于浏览与复制给 AI。

## 2. 设计决策

1. **五分区结构与独立容量配额**：
   - 将原 4 个分区扩展为 5 个：`startup`（启动与登录）、`scan`（课程扫描）、`task_info`（任务信息）、`task_result`（提醒与成功）、`issue`（异常与后续处理）。
   - `task_info` 与 `task_result` 在 `WorkbenchController._append_log` 中各自持有独立的 `MAX_LOGS_PER_SECTION`（500 条）保留配额，避免大量普通过程日志把提醒/跳过提示和成功记录顶出缓冲区。
2. **任务阶段按级别路由（兼顾向后兼容）**：
   - 新增 `resolve_section(section, level)`：任务阶段（`task`）的 `info` 归入 `task_info`，`warning`/`success` 归入 `task_result`，`error` 保留 `section="task"` 作为来源阶段并标记 `issue=True` 归入 `issue`（异常诊断报告仍保持 `所属阶段: 任务处理与 AI 调用`）。
   - `classify_section(..., level=...)` 在空操作回落（`fallback` 为 `task_info` / `task_result`）时先归一化回 `task` 阶段再按 `level` 分流，避免迟到的普通信息串入提醒与成功区。
   - `NativeBridge.chooseLogSection("task")` 兼容映射到 `task_info`。
3. **跳过提示统一归入提醒与成功区 & 面向 AI 的复制增强**：
   - `WorkbenchController._task_skipped()` 中的 `already_completed` 与 `无需作答`（`else`）分支改为 `"warning"` 级别，确保所有带任务标题的跳过提示完整落在 `task_result` 区。
   - `format_section_copy("task_result", ...)` 在复制头部附带 `共 N 条（提醒 W 条，成功 S 条）` 统计，方便直接粘贴给 AI 处理。
4. **UI 提示与窄屏防溢出**：
   - `Main.qml` 顶栏新增「任务信息」和「提醒与成功」两个页签；当 `task_result` 存在提醒（`warnings > 0`）时页签文字以 `Theme.warning` 高亮。
   - 窄窗口（`< 1100px`，最小 `960px`）下收紧页签内边距与计数间距，确保 5 个页签与「复制本区日志」按钮同排显示不溢出。

## 3. 改动清单与核心符号

- `unipus_helper/log_sections.py`
  - 更新 `SECTIONS`、`SECTION_IDS`、`SECTION_TITLES`（保留 `"task"` 阶段标题）。
  - 新增 `resolve_section`，更新 `classify_section`、`entry_in_section`、`section_summaries`（新增 `warnings` 计数）、`format_section_copy`（`task_result` 统计头部）。
- `unipus_helper/workbench_controller.py`
  - `_current_section`、`_add_log`、`_drain_captured_exceptions` 接入按级别分流逻辑。
  - `_task_skipped` 将 `already_completed` 与 `无需作答` 跳过提示统一为 `"warning"`。
- `unipus_helper/native_ui.py`
  - `NativeBridge.chooseLogSection` 兼容 `"task"` 别名映射到 `"task_info"`。
- `unipus_helper/qml/Main.qml`
  - `startProcessing` 默认切换到 `"task_info"`。
  - 日志页签栏支持 5 个分区、`task_result` 提醒高亮与窄屏紧凑间距；更新 `copyLogsButton.hint` 与 `LogView.emptyText`。
- `tests/test_log_sections.py`、`tests/test_log_selection_qml.py`
  - 更新并补充任务阶段按级别分流、独立 500 条历史配额、`_task_skipped` 归区、`task_result` 复制格式与 QML 离屏切换/复制用例。

## 4. 验证与测试结果

- **日志定向单测与 QML 离屏交互测试**：
  - 命令：`.venv\Scripts\python.exe -m unittest tests.test_log_sections tests.test_log_selection_qml -v`
  - 结果：**26/26 通过**（耗时 5.114s，含 `960×640` / `1800×900` 顶栏防溢出与 `task_result` 页签点击/复制测试）。
- **全量单元测试**：
  - 命令：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`
  - 结果：**417 个测试通过，skipped=14**，耗时 21.081s，0 失败 / 0 错误。
- **Windows 可执行包构建与离线自检**：
  - 命令：备份并恢复 `dist\UnipusAI-Helper-Redo-FastStartup\config.json`，设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 后运行 `.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean UnipusAI-Helper.spec`，再运行 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe --smoke-test`（`QT_QPA_PLATFORM=offscreen`）。
  - 结果：构建成功（耗时 5m53s），`--smoke-test` 退出码 `0`（`frozen=true`、`qml_files=["Main.qml", "ConfigEditor.qml"]`、`torch=2.15.0+cpu`、`whisper=20250625`、`selenium_chrome=true`、`low_score_redo=true`）。
- **未运行项与原因**：
  - **带真实账号的线上端到端联调**：未运行（当前环境无线上测试账号，待用户启动新版 EXE 实测）。

## 5. 后续注意事项与待办

- 本次打包产出 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe` 已同时包含本次日志分区拆分及前序 SSO 重登修复，且保留了原 `config.json`。
- 工作区既有未跟踪本地脚本（`_debug/`、`_selftest.py`、`headless_*.py`、`submit_probe.py`、`启动U校园助手.bat`）已保持原样，未纳入 Git 提交。
