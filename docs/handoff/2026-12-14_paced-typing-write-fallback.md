# 2026-12-14 学习节奏下写作题逐字输入后校验失败：补诊断与兜底，写入失败不再重新请求 AI

- **日期**：2026-12-14
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `918cec8`
- **工作区状态**：代码已提交并推送 `aba15e8`；用户关闭程序后已重打 exe 并通过 `--smoke-test`
- **记录人**：Claude

## 1. 背景与问题

用户做 `Unit 3 / Career skills / Writing task`（写一篇商务通知）时日志只有：

```
AI回答: 1. Dear Purchasing Team, ...
题1（361字）: Dear Purchasing Team, ...
本页未完整填写，停止当前任务，请检查答案和选项状态
```

完整日志（发布目录 `logs\ucampus_*.log`）显示：第一次 AI 回答 510 字，开始写入后 185 秒无输出；接着走「二次修正」重新问 AI，拿到 361 字又沉默 129 秒，然后「二次修正成功 0/1」「本页成功填写 0/1」。2026-12-11 17:37 同一任务也是一模一样的失败（521 字 / 375 字）。

## 2. 根因与设计决策

**已确认（事实）**

- 用户配置开着学习节奏：`study_pacing_enabled=True`、`typing_speed_cpm=180`，每字约 0.33 秒。510 字 ≈ 185 秒、361 字 ≈ 129 秒，和日志空白时长吻合 → 逐字输入每次都完整跑完了。
- `AnswerExecutor._fill_text_input_verified` 在 `typing_interval > 0` 分支里，逐字输入后 `_input_value_matches` 不一致就直接 `return False`：**不打诊断、不走 JS 兜底**（非节奏模式会打「文本写入校验失败: 当前长度=…」并尝试 JS 同步）。
- 页面流程把「写入失败」当成「答案格式不对」，交给 `_repair_questions` 重新问 AI，换一份答案再逐字打一遍，结果照旧。
- 本地无头 Chrome 把同一段 361 字（含空行、行尾双空格）逐字 `send_keys` 进普通 textarea 和模拟受控 textarea 都完全一致 → 换行/空格/逐字按键本身不是原因。

**未确认（推断）**：真实写作页在 2~3 分钟逐字输入期间改动了输入框内容，候选：定时自动保存草稿后回写服务端旧值、字数/maxlength 截断、规整空白或重建 textarea、后台/最小化窗口丢键。本次改动的诊断输出就是为了下一次实测时直接定位。

**设计决策**

- 节奏模式下逐字输入已经花足了时间，回读不一致时不直接判失败，而是打诊断后落入与非节奏模式相同的兜底链（长文本：整段 `send_keys` → JS 同步；短文本：JS 同步）。用户停止任务时不走兜底。
- 诊断统一由 `_describe_text_mismatch` 生成：长度、maxlength、是否聚焦，再加 `_text_difference` 的分类（输入框为空 / 只有空白不同 / 只保留前 N 字 / 第 N 字起不同 + 前后文）。
- 写入失败（答案非空、写进去回读不一致）时不再交给 AI 二次修正：换一份答案解决不了写不进去的问题，只会再白等一轮逐字输入。其他失败（答案为空、选项没点上等）仍走原来的 AI 修正。

## 3. 改动清单与核心符号

- `unipus_helper/answer_executor.py`
  - `AnswerExecutor.__init__` / `execute`：新增并在每次 `execute` 开头重置 `last_text_write_failed`。
  - `AnswerExecutor._fill_text`：单输入框路径 `_fill_text_input_verified` 失败时置 `last_text_write_failed = True`（My voice 上传失败不算）。
  - `AnswerExecutor._fill_text_input_verified`：节奏模式回读不一致时打印「逐字输入后回读不一致: …」并继续兜底；最终失败打印「文本写入校验失败: …」。
  - 新增 `AnswerExecutor._describe_text_mismatch`、`AnswerExecutor._text_difference`。
- `unipus_helper/solver/page_flow.py`
  - `_process_current_tab_content` 普通题循环：`execute` 失败且 `executor.last_text_write_failed is True` 时记「答案写入输入框后校验不一致。」并打印「题目 N 答案写入后校验不一致，不再重新请求 AI」，不加入 `failed_questions`。（用 `is True` 判断，测试里的 `MagicMock` 执行器不会被误判。）
- `tests/test_text_write_fallback.py`（新增 8 项）：节奏模式回读不一致后诊断 + JS 兜底成功；停止时不兜底（打字中/打字后）；最终失败给出 maxlength 和首个不同位置并置标记、下一次 `execute` 复位；空答案不算写入失败；`_text_difference` 分类；页面流程写入失败不调用 `_repair_questions`、其他失败仍调用。

## 4. 验证与测试结果

- `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_text_write_fallback.py" -v`：8 项通过。
- 全量 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（设置了 `UNIPUS_TEST_CHROMEDRIVER`）：539 项通过（原 531 + 新增 8）。
- 本地无头 Chrome 探针（临时脚本，已删除）：同一段 361 字答案逐字输入到普通/受控 textarea 均一致。
- 重打 exe：先把发布目录 `logs\` 和 `config.json` 备份到 `logs\dist-backup\FastStartup-logs-20261214-writefix\`，运行 `build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`（构建日志 `logs\build-20261214-writefix.log`，脚本内 EXE 自检通过），`config.json` 与备份一致，`logs\` 已恢复；`--smoke-test` 退出码 0、stderr 为空；用 `ZlibArchiveReader` 读 `build\UnipusAI-Helper\PYZ-00.pyz` 确认 `answer_executor`、`page_flow` 已含本次新增文案。
- **未运行**：
  - 真实账号实测：需要用户重跑该写作任务，看日志里的「逐字输入后回读不一致: …」确认真实根因，以及 JS 兜底后能否提交成功。

## 5. 后续注意事项与待办

- 实测时重点看诊断分类：
  - 「页面只保留了前 N 字」→ 有字数/maxlength 限制或自动保存回写，考虑缩短答案或在节奏模式下分段校验；
  - 「只有空格/换行不同」→ 页面规整空白，可考虑比对时归一化空白；
  - 「第 N 字起不同」→ 看前后文判断是丢键还是被改写。
- JS 同步会绕过 `maxlength`；若诊断显示有 maxlength 且答案超长，平台可能在提交时拒收，需要另行处理。
- Publish 新版课程的 `PublishAnswerExecutor._type_by_keyboard` 也有逐字输入，失败时只打「输入框回读值与预期不一致」并整段重打两次，本次未改。
