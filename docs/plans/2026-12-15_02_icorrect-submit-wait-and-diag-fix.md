# 2026-12-15 写作/翻译题 iCorrect 异步提交确认超时（60s）与网络钩子修复方案

- **日期**：2026-12-15
- **撰写人**：Gemini（排查与方案）→ 交由 Claude 实施、测试与打包
- **基线日志**：`dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-15_12-44-49.log`（程序版本 3.9.20）
- **排查范围**：本批次 10 项课程任务中出现 **3 项已跳过**、**3 项未确认完成（已保留勾选）** 的根因定位与修复方案

---

## 一、现象与时间线

### 1.1 「3 项已跳过」—— 正常预期行为（非故障）

| 序号 | 任务名称 | 计分属性 | 阅读节奏等待 | 解析结果 | 最终归类 |
| --- | --- | --- | --- | --- | --- |
| 1/10 | `Unit 1 · Section A / Structure analysis and writing / Structure analysis · Learning` | 不计分 | 36.0s（132 词/字，材料 783 字） | `没有匹配的策略` / `0 个可见题目` | `已跳过（无需作答）` 并取消勾选 |
| 3/10 | `Unit 1 · Section A / Structure analysis and writing / Structured writing · Sample` | 不计分 | 47.5s（174 词/字，材料 1164 字） | `没有匹配的策略` / `0 个可见题目` | `已跳过（无需作答）` 并取消勾选 |
| 5/10 | `Unit 1 · Section B / Reading skills / Learning · Learning` | 不计分 | 107.2s（393 词/字，材料 2315 字） | `没有匹配的策略` / `0 个可见题目` | `已跳过（无需作答）` 并取消勾选 |

- **原因结论**：这 3 页均为**纯文字讲解 / 范文展示页**，不含任何作答控件（`_page_needs_answer() == False`、`parser.non_answer_containers == 1`、`parser.incomplete == False`）。程序按阅读节奏停留浏览完毕后，命中 `unipus_helper/solver/page_flow.py` `_submit_or_finish_tab` 的保护分支，主动归类为 `skipped_no_answer` 并取消勾选，避免在未执行提交动作的情况下伪造「已完成」状态（既有单测 `tests/test_task_safety.py::test_display_only_sample_page_is_classified_as_skipped` 明确锁定此设计）。**此处无需修改分类逻辑。**
- **顺带发现的 15 秒空等现象（低优可选）**：第 1、5 两项在 `新增材料` 与 `内容标识` 之间各停顿了 15 秒（`12:56:20 → 12:56:35`、`13:06:35 → 13:06:50`），原因是 `unipus_helper/solver/page_nav.py` `_generate_content_hash_from_direction()` 调用了 `WebDriverHelper.safe_find_element`（每个选择器 `WebDriverWait(..., 5)`），纯 `Learning` 页没有 direction 节点，依次轮询 3 个选择器恰好空等 15 秒。

---

### 1.2 「3 项未确认完成（不确定）」—— 真实异常

3 项未确认完成任务高度同源，均为**计分主观写作 / 翻译题**（触发 U 校园 iCorrect 智能评测）：

| 序号 | 任务名称 | 题型 / 策略 | 填写完成时间 | 触发智能评测等待 | 超时时刻与现场诊断 | 13:30:28 补查成绩 |
| --- | --- | --- | --- | --- | --- | --- |
| 4/10 | `Unit 1 · Section A / Structure analysis and writing / Structured writing · Practicing`（计分） | `TEXT` × 1（`TextInputStrategy`，写作 129 词 / 808 字） | `13:03:38` | `13:03:40`（+2s） | `13:04:41` 超时（60s）：`xhr(req=78, inFlight=7, grading=True) \| 可见按钮=['提 交[btn]']` | `[SCORE_MISSING]`（26 分钟后仍无分） |
| 8/10 | `Unit 1 · Section C / Translation / Sentence translation`（计分） | `TEXT` × 3（`TextInputStrategy`，句子翻译 95/163/157 字） | `13:19:58` | `13:20:01`（+3s） | `13:21:01` 超时（60s）：`xhr(req=78, inFlight=0, grading=True) \| 可见按钮=['提 交[btn]']` | `[SCORE_MISSING]`（10 分钟后仍无分） |
| 9/10 | `Unit 1 · Section C / Translation / Paragraph translation · Task 2`（计分） | `TEXT` × 1（`GenericReplyStrategy`，段落翻译 724 字） | `13:25:43` | `13:25:46`（+3s） | `13:26:46` 超时（60s）：`xhr(req=74, inFlight=0, grading=True) \| 可见按钮=['提 交[btn]']` | `[SCORE_MISSING]`（4 分钟后仍无分） |

**同批次对照证据**：
- 客观选择题 `[2/10] Structure analysis / Practicing`、`[6/10] Reading skills / Practicing`：提交后 2 秒内「提交按钮已消失，提交完成」，立即读取播放器得分 **100**。
- 不计分主观文本 + 附件题 `[10/10] Unit project`（`MY_VOICE_TEXT`，同样走过 `逐字输入后回读不一致 → JS 同步值`）：`13:30:18` 触发延长等待，**9 秒后** `13:30:27`「提交按钮已消失，提交完成」。
- 历史日志对比（`ucampus_2026-12-14_12-56-00.log:613-634`、`ucampus_2026-12-15_11-14-23.log:1371-1410`）：同样发生「第 1 题逐字输入后回读为空 → JS 同步值」后，提交均能正常落库并出分（46 分 / 100 分）。因此**「逐字输入回读为空→JS 同步」已自愈，不是造成这 3 项提交超时的原因**。

> **附注（日志开头作业项）**：`12:45:15`–`12:51:38` 的 `[作业 1/1] 写作2-Book 1` 采用人工手动提交模式，虽显示 `本页成功填写 1/1 题`，但 `作业题卡检查：共 1 题，已作答 0 题，未作答 1 题`（属作业页题卡状态问题，与本批次 10 项课程任务无关，本次不混入改动，仅提醒用户手动提交前核对）。

---

## 二、根因与代码位置

结合日志与源码排查，定位到 **2 处确定性代码缺陷 + 1 处超时上限不足**，并明确区分已实锤原因与待下一轮实测诊断补齐的平台侧信息：

### 根因 1：`inspectResponse` 判定顺序缺陷导致 `icorrectId` 永久锁死 `gradingPending = true` 且阻断 `submitSucceeded`

- **代码位置**：`unipus_helper/page_waits.py` `_install_submit_network_hook`（约第 154–178 行）
- **问题代码**：
  ```javascript
  if (/icorrectId/i.test(txt) || /\\?"GradeStatus\\?":\s*0/.test(txt)) {
      state.gradingPending = true;
      return;
  }
  if (/\\?"GradeStatus\\?":\s*1/.test(txt)) {
      state.gradingPending = false;
      return;
  }
  if (/\/submit(?:[/?#]|$)/i.test(u) && /"code"\s*:\s*0/.test(txt)) {
      state.gradingPending = false;
      state.submitSucceeded = true;
      return;
  }
  if (/\/grade\/content/i.test(u) && /"code"\s*:\s*10/.test(txt)) {
      state.gradingPending = true;
  }
  ```
- **三层缺陷**：
  1. **`icorrectId` 抢先 `return` 遮蔽 `GradeStatus: 1`**：当 `/grade/content` 评测完成后返回的 JSON 同时包含 `"icorrectId": "..."` 和 `"GradeStatus": 1` 时，第 162 行先命中 `/icorrectId/i` 并直接 `return`，`GradeStatus: 1` **永远不会被执行**，`state.gradingPending` 永久锁死为 `true`。
  2. **`/submit` 返回 `code: 0` + `icorrectId` 时永远不置 `submitSucceeded = true`**：同样被第 162 行提前 `return` 截断，导致 `unipus_helper/solver/submit_wait.py` 第 109 行「接口已成功 + 页面出现『继续学习/作答详情』」的确认通道对所有 iCorrect 题型彻底失效（在旧版播放器 `_explorationpc_default` 上，部分已提交页面底部「提 交」按钮并不消失，此时这条通道尤为关键）。
  3. **缺少对非 `code: 0` / 非 `code: 10` 业务异常码或失败态 `GradeStatus` 的感知**：HTTP 200 但业务层返回异常码时，既不会清除 `gradingPending`，也不会在超时诊断里留下任何响应信息。

### 根因 2：超时现场诊断存在盲区，无法看清 74~78 次轮询的真实响应

- **代码位置**：`unipus_helper/page_waits.py` `_read_submit_network_state`（第 228–245 行）与 `_describe_submit_timeout_state`（第 266–297 行）
- **现状**：超时仅打印 `xhr(req=78, inFlight=0, grading=True) | 可见按钮=['提 交[btn]']`，既不区分 `/submit` 与 `/grade/content` 各发了多少次，也不输出 `submitSucceeded`、最近一次请求路径（去 query 脱敏）、HTTP 状态码、关键业务状态摘要（`code` / `GradeStatus` / `msg`），也不标明「提 交」按钮是否处于禁用/加载态或页面上是否已出现 `作答详情` / `评测中` / `评测失败` 等状态词。
- **直接后果**：日志中 3 项都在 60 秒内以 ~0.8 秒/次的频率持续发起了 74~78 次请求（且第 4 项超时瞬间仍有 `inFlight=7` 积压），26 分钟后 `学习记录补查` 依然全部 `SCORE_MISSING`。这强烈指向 **U 校园 iCorrect 评测耗时超过 60 秒（或前端轮询持续收到未完成/异常状态，60s 强行导航跳走打断了轮询落库）**；补齐精简诊断后，即使平台再次超时也能一步看穿服务端真实返回，不再盲猜。

### 根因 3：智能评测 60 秒固定超时上限过短

- **代码位置**：`unipus_helper/solver/submit_wait.py` `_wait_for_submit_complete`（第 16 行默认参数 `grading_timeout: int = 60`，第 120–125 行延长逻辑）
- **问题**：长文写作与段落翻译走 iCorrect 异步批改，高峰期排队耗时经常超过 60 秒（第 4 项到第 60 秒时仍有 7 个在途请求未返回）。60 秒硬超时后会直接 `driver.get(course_home_url)` 切走页面，可能直接中断正在等待批改结果的前端轮询。

---

## 三、详细修复方案

本次修改聚焦 `unipus_helper/page_waits.py` 与 `unipus_helper/solver/submit_wait.py` 两个模块，保持对外兼容且不改动纯展示页「跳过」语义。

### 3.1 修复 `unipus_helper/page_waits.py` 的提交网络钩子与诊断输出

1. **扩展 `window.__unipusSubmitMonitor` 状态字段**（在原有 `reqCount`、`inFlight`、`gradingPending`、`submitSucceeded`、`lastError` 基础上增量补充，并在 `reset()` 中全部归零）：
   - `submitReq`: 命中的 `/submit` 请求次数
   - `gradeReq`: 命中的 `/grade/content` 请求次数
   - `gradingCompleted`: `boolean`，是否已收到 `GradeStatus: 1`（或明确评测完成状态）
   - `lastUrl`: 最近一次目标请求的 URL **路径部分**（去掉 `?query` 和 `#hash`，避免把 token/凭据写入日志）
   - `lastStatus`: 最近一次 HTTP 状态码（数字）
   - `lastSnippet`: 最近一次目标响应的**精简安全状态摘要**（只提取 `code`、`GradeStatus`、`status`、`msg`、`message` 等短状态字段，总长不超过 100 字符；严禁原样回显整段响应体或作文内容）

2. **重写 `inspectResponse(url, status, bodyText)` 的判定顺序**（核心修复）：
   - 先分类 URL：`isSubmit = /\/submit(?:[/?#]|$)/i.test(u)`、`isGrade = /\/grade\/content(?:[/?#]|$)/i.test(u)`，同步记录脱敏后的 `lastUrl`、`lastStatus` 与 `lastSnippet`。
   - **第一步（HTTP 错误）**：`status >= 400` → 记录 `lastError = 'HTTP ' + status + ' ' + path.slice(-60)`，`state.gradingPending = false`，返回。
   - **第二步（提取状态信号，不再让 `icorrectId` 抢先 `return`）**：
     - `hasGradeDone = /\\?"GradeStatus\\?":\s*1\b/.test(txt)`（评测已完成）
     - `hasGradeWaiting = /\\?"GradeStatus\\?":\s*0\b/.test(txt)`（评测进行中）
     - `hasIcorrect = /icorrectId/i.test(txt)`
     - `hasCode0 = /"code"\s*:\s*0\b/.test(txt)`
     - `hasCode10 = /"code"\s*:\s*10\b/.test(txt)`
     - 若 `isSubmit && hasCode0`：**总是先置 `state.submitSucceeded = true`**（无论是否含 `icorrectId`）。
   - **第三步（按终态优先更新 `gradingPending` / `gradingCompleted`）**：
     - 若 `hasGradeDone`：
       - `state.gradingPending = false`
       - `state.gradingCompleted = true`
       - 返回。
     - 否则若 `hasGradeWaiting || (isGrade && hasCode10)`：
       - `state.gradingPending = true`
       - 返回。
     - 否则若 `isSubmit && hasIcorrect`（`/submit` 返回了 `icorrectId` 但未带 `GradeStatus: 1`）：
       - `state.gradingPending = true`
       - 返回。
     - 否则若 `isSubmit && hasCode0`（普通同步提交完成）：
       - `state.gradingPending = false`
       - 返回。
     - 否则若 `isGrade && hasCode0 && !hasGradeWaiting`（`/grade/content` 返回 `code: 0` 且明确无 `GradeStatus: 0` 且无 `icorrectId` 排队标志）：
       - 若不含 `hasIcorrect` 则 `state.gradingPending = false`；若含 `hasIcorrect` 且没有任何 `GradeStatus` 字段，则维持 `state.gradingPending = true` 并在 `lastSnippet` 中留痕，避免误判。
     - 否则若 `isGrade` 返回了其它非 0 非 10 的业务错误码（如 `code` 为非 0/10 整数）：
       - 不将 `gradingCompleted` 置为 `true`，保留在 `lastSnippet` 中供诊断输出。
   - **注意 JS 字符串转义**：建议将 `_install_submit_network_hook` 的 JS 片段保持单清晰转义并在真实无头 Chrome 单测中直接执行验证（切忌只看静态字符串，JS 语法错误会被 `except Exception: pass` 静默吞掉）。

3. **同步扩展 `_read_submit_network_state(driver)`**：
   - 返回字典继续保留原有 5 个键（`reqCount`, `inFlight`, `gradingPending`, `submitSucceeded`, `lastError`），新增 `submitReq`, `gradeReq`, `gradingCompleted`, `lastUrl`, `lastStatus`, `lastSnippet`。

4. **增强 `_describe_submit_timeout_state(driver, net_state)`**：
   - 保持现有前缀 `xhr(req=..., inFlight=..., grading=...)` 不变；
   - 当 `net_state` 包含新增字段时，在后面安全追加：
     - `submit={submitReq}, grade={gradeReq}, ok={submitSucceeded}, graded={gradingCompleted}`（仅在对应键存在时输出，完全兼容旧单测只传 5 键的 `net_state`）
     - `last={lastStatus} {lastUrl} {lastSnippet}`（截断，不输出空值）
   - 在 DOM 诊断里：
     - 按钮摘要顺带标记禁用/加载态（如 `disabled` / `aria-disabled="true"` / `ant-btn-loading` → 追加 `:disabled` 或 `:loading`）；
     - 额外检测页面可见状态关键词（`作答详情` / `继续学习` / `评测中` / `评分中` / `评测失败` / `批改中` / `提交成功`），命中时追加 `页面状态=[...]`。

---

### 3.2 优化 `unipus_helper/solver/submit_wait.py` 的等待上限与网络+页面联合确认

1. **延长默认 `grading_timeout` 上限**：
   - 将 `_wait_for_submit_complete(self, timeout: int = 18, grading_timeout: int = 60)` 的默认参数调整为 `grading_timeout: int = 120`（保留 `timeout=18` 不变，普通非评测页面仍 18s 超时，不影响快失败；只有明确检测到 `grading_active` 时才延长至 120s）。
   - 调用方若显式传入 `grading_timeout=60`（例如既有单测），完全按入参生效。

2. **完善「网络已确认 + 页面已呈现结果」判定**（原第 109–113 行）：
   - 抽成独立静态辅助方法 `_is_network_submit_confirmed(net_state, body_text: str) -> bool`（**同时也控制 `_wait_for_submit_complete` 物理行数在 150 行预算以内！** 当前该函数已 132 行，接近 `scripts/size_budget.json` 的 150 行默认上限）：
     ```python
     @staticmethod
     def _is_network_submit_confirmed(net_state, body_text: str) -> bool:
         if not isinstance(net_state, dict):
             return False
         if net_state.get('inFlight', 0) != 0 or net_state.get('gradingPending'):
             return False
         if not (net_state.get('submitSucceeded') is True or net_state.get('gradingCompleted') is True):
             return False
         return bool(re.search(r'继续学习|作答详情', body_text or ''))
     ```
   - **安全红线保持不变**：依然要求「接口完成 + 页面已切到作答结果（`继续学习|作答详情`）」，绝不单凭接口返回在提交按钮仍在且页面无结果变化时误判完成。
   - **注意**：`tests/test_solver_wiring.py` 若对 `SubmitWaitMixin` 的方法有接线/占位检查，请同步验证是否需要登记或静态方法是否天然免检。

3. **不增加主循环里的 `execute_script` 调用次数**：
   - `_read_submit_network_state` 与 `_read_submit_progress_toast` 的调用次数和顺序保持与现有完全一致，避免破坏单测中 `driver.execute_script.side_effect` 的按次序列表。

---

### 3.3 明确不做的事项（控制改动范围）

1. **不修改「3 个纯展示页跳过」的判定**（`page_flow.py:690-695`）：`Learning` / `Sample` 无作答控件跳过并取消勾选是经过单测锁定的安全设计。
2. **本次不强改 `_generate_content_hash_from_direction()` 的 15 秒等待**（`page_nav.py:123-137`）：如 Claude 评估风险极低可单列后续优化，本次聚焦解决 3 项计分题提交确认超时。
3. **本次不修改 `executor/text.py` 的逐字输入逻辑**：第 1 题逐字输入后回读为空已被 JS 兜底稳定恢复，不是提交超时根因。

---

## 四、现有单测避坑清单

实施前务必留意以下单测断言与桩约定：

1. **`tests/test_task_safety.py:253-262`（`test_network_success_needs_result_page_as_well`）**
   - 构造的 `net` 字典只有旧 5 键（无 `gradingCompleted`、`submitReq` 等），验证 `body='继续学习 作答详情'` 返回 `True`、`body='Please wait'` 返回 `False`。
   - `time.time` 的 `side_effect=[0, 0, 19, 19, 19]`，要求 `timeout=18` 保持不变。
2. **`tests/test_task_safety.py:1274-1287`（`test_submit_wait_extends_timeout_during_icorrect_grading_without_resubmit`）**
   - 显式调用 `_wait_for_submit_complete(solver, timeout=18, grading_timeout=60)`。
   - `driver.execute_script.side_effect` 严格按 `[net_state_1, toast_1, net_state_2, toast_2]` 提供 4 次返回值——**绝对不要**在等待循环每次迭代中新增额外的 `execute_script` 调用！
3. **`tests/test_task_safety.py:1289-1316`（`test_submit_wait_retries_submit_after_info_overlay_dismissed_and_aborts_on_validation_error`）**
   - `execute_script.return_value` 只提供旧 5 键字典，新逻辑读取扩展键必须用 `.get(...)` 给安全默认值。
4. **`tests/test_task_safety.py:292-319`（`test_display_only_sample_page_is_classified_as_skipped`）**
   - 锁定纯展示页归类为 `skipped_no_answer`，本次不碰该路径。
5. **`tests/test_solver_wiring.py` 与 `tests/test_code_size_budget.py`**
   - `SubmitWaitMixin._wait_for_submit_complete` 当前已有 132 行，默认函数上限为 **150 行**；抽 `_is_network_submit_confirmed` 可使它不超预算，不需动 `scripts/size_budget.json`。
   - 如果 `solver_stub()` 需要调用真实 `_is_network_submit_confirmed`，确认 `REAL_METHODS`（若该测试校验它）或 `SubmitWaitMixin._is_network_submit_confirmed(...)` 静态调用方式能通过 `test_solver_wiring.py`。
6. **LF 换行符规范**
   - 修改文件统一使用 LF 换行（参照 `AGENTS.md`）。

---

## 五、新增回归用例建议

### 5.1 离线单测（可加在 `tests/test_task_safety.py` 或独立 `tests/test_submit_wait_hook.py`）

1. **默认 `grading_timeout=120` 生效**：模拟 `gradingPending=True` 持续到 `elapsed=75s` 仍继续等待，第 `80s` 提交按钮消失返回 `True` 且 `executor.submit` 未被重复调用；模拟一直 `gradingPending=True` 到 `121s` 才返回 `False` 并打印超时诊断。
2. **`gradingCompleted=True` 联合页面结果确认**：当 `submit_btn` 仍可见、`inFlight=0`、`gradingPending=False`、`gradingCompleted=True` 且 `body` 含 `作答详情` 时返回 `True`；若 `body` 为 `Please wait` 仍返回 `False`（守住安全红线）。
3. **`_describe_submit_timeout_state` 扩展诊断与向后兼容**：
   - 仅传旧 5 键 `net_state` 时输出不报错、保持原有 `xhr(req=..., inFlight=..., grading=...)`；
   - 传完整新 `net_state` 时正确拼接 `submit=`/`grade=`/`ok=`/`graded=`/`last=`。

### 5.2 无头 Chrome 真实 JS 夹具测试（需 `UNIPUS_TEST_CHROMEDRIVER`）

在真实 Chrome 页面中注入 `_install_submit_network_hook(driver)`，用页面内 stub `XMLHttpRequest` / `fetch` 完整跑通以下场景（防止 JS 语法或正则转义错误被静默吞掉）：

1. **核心回归（`icorrectId` + `GradeStatus: 1` 同时存在）**：
   - 先触发 `/submit` 返回 `{"code":0,"data":{"icorrectId":"ic_123","GradeStatus":0}}` → 断言 `reqCount==1, submitReq==1, gradeReq==0, submitSucceeded==True, gradingPending==True, gradingCompleted==False`；
   - 再触发 `/grade/content?token=SECRET_TOKEN` 返回 `{"code":10,"data":{"icorrectId":"ic_123","GradeStatus":0}}` → 断言 `reqCount==2, gradeReq==1, gradingPending==True`，且 `lastUrl` **不含** `SECRET_TOKEN`；
   - 再触发 `/grade/content` 返回 `{"code":0,"data":{"icorrectId":"ic_123","GradeStatus":1,"score":88}}` → 断言 `reqCount==3, gradeReq==2, gradingPending==False, gradingCompleted==True, submitSucceeded==True`。
2. **业务错误响应留痕**：`/grade/content` 返回 HTTP 200 `{"code":5001,"msg":"grading busy"}` → 断言 `gradingCompleted==False`，`lastStatus==200`，`lastSnippet` 含 `5001` / `grading busy`（且不含敏感长正文）。
3. **HTTP 500 错误处理**：`/grade/content` 返回 HTTP 500 → 断言 `gradingPending==False` 且 `lastError` 非空。
4. **`_describe_submit_timeout_state` DOM 诊断**：页面含禁用态 `提 交` 按钮（`class="btn disabled"`）及 `评测中` 文本时，诊断输出包含按钮状态与页面状态关键词。

---

## 六、验证与交付清单（供 Claude 执行）

- [ ] 实施 `unipus_helper/page_waits.py` 与 `unipus_helper/solver/submit_wait.py` 修改
- [ ] 补齐离线回归用例 + 无头 Chrome JS 夹具回归用例
- [ ] 做一次反证验证：故意把 `icorrectId` 判定放回 `GradeStatus: 1` 之前，确认无头 Chrome 回归用例必失败，再恢复
- [ ] 运行定向单测 + 全量单测（设置 `UNIPUS_TEST_CHROMEDRIVER`），确保 `test_code_size_budget.py` 与 `test_solver_wiring.py` 全通过
- [ ] 检查 `git diff`（确认无无关改动、未覆盖工作区既有未跟踪文件、全为 LF 换行）
- [ ] 更新 `docs/handoff/` 新增工作记录并同步更新 `docs/handoff/README.md`
- [ ] 备份 `dist\UnipusAI-Helper-Redo-FastStartup` 中的 `config.json` 与 `logs\`，执行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 重打 exe，恢复配置与日志并跑通 `--smoke-test`
- [ ] 交付用户实测指引：保留勾选直接重跑 Unit 1 这 3 项未确认任务（`Structured writing / Practicing`、`Sentence translation`、`Paragraph translation / Task 2`），观察：① 是否在 120s 内正常确认提交并出分；② 若仍超时，将日志里的 `超时现场诊断` 发回，即可从 `submit=`/`grade=`/`last=` 直接看到平台接口真实返回体摘要
