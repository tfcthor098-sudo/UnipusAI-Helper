# 修复方案：旧版播放器（`_explorationpc_default` / `course-v2`）直接可重做页面被误判「未确认重新作答入口」

- **日期**：2026-12-14
- **基线状态**：`feat/fast-startup-and-study-features` @ `2663b5d`（工作区仅有 `GEMINI.md` 未提交修改及若干未跟踪调试/方案文件，请勿覆盖或清理）
- **关联运行日志**：
  - 本次复现：`dist/UnipusAI-Helper-Redo-FastStartup/logs/ucampus_2026-12-14_14-01-01.log`（第 524–555 行）
  - 历史同根因复现：`logs/dist-backup/FastStartup-logs-20261214-writing/ucampus_2026-12-14_12-56-00.log`（第 621–665 行，同一课程 `Unit 3 / Writing task` 低分 46 分自动重试时完全一致的失败）
- **复现任务**：`[必修] · Unit 2 · Career skills / Skill sharpening · Exercise · 已完成 · 计分 · 已有 0 分`（以及同课程 `Unit 3 · Career skills / Writing task · Writing task`）
- **目标读者**：Claude（按本方案实施代码修改、补齐离线单测与无头 Chrome DOM 回归测试、更新 handoff 并重新打包交付）

---

## 一、现象与精确时间线还原

### 1. 本次手动重做复现（`ucampus_2026-12-14_14-01-01.log` 第 533–554 行）

```text
14:02:04 [1/1] [必修] · Unit 2 · Career skills / Skill sharpening · Exercise · 已完成 · 计分 · 已有 0 分
14:02:05 强制重置章节: selected_chapter_Exercise
14:02:09 已确认低分任务“Exercise”，扫描结果并查找重做入口
14:02:17 [WARNING] 重做入口未确认（页面上没有可点击的重做按钮）：
         url=https://ucontent.unipus.cn/_explorationpc_default/pc.html?...#/course-v2:7638a0e510125b4+ydylgjkwhswjjkc_2+20240704/courseware/73f18100c002750/747f5a40a00223c/747f5a40a01223c/747f5a40b02223c
         iframe=1
         可见控件=a.ant-breadcrumb-link:"“一带一路”国家跨文化商务交际教程（第二版）"
               | span.anticon.anticon-list.pc-slider-triggerButton:"list"
               | a.course-page-tip-detail:"作答详情"
               | div.course-page-buttons:"提 交"
               | a.btn:"提 交"
14:02:17 重做入口诊断：页面上没有可点击的重做按钮；可见控件 5 个：...
14:02:17 未确认重新作答入口，已结束该任务并继续处理后续任务
```

### 2. 历史同根因对照（`ucampus_2026-12-14_12-56-00.log` 第 621–658 行，`Unit 3 · Writing task`）

```text
13:00:53 提交按钮已消失，提交完成                        # ← 提交刚完成时，页面切到结果态，「提 交」按钮消失
13:00:53 本次得分 46 偏低，检查平台重做入口（第 1/3 次）
13:00:54 强制重置章节: selected_chapter_Writing task     # ← 自动重试返回课程目录并重新点进任务
13:01:01 已确认低分任务“Writing task”，扫描结果并查找重做入口
13:01:09 [WARNING] 重做入口未确认（页面上没有可点击的重做按钮）：
         url=https://ucontent.unipus.cn/_explorationpc_default/pc.html?...#/course-v2:...
         iframe=1
         可见控件=a.ant-breadcrumb-link:"“一带一路”国家跨文化商务交际教程（第二版）"
               | span.anticon.anticon-list.pc-slider-triggerButton:"list"
               | a.course-page-tip-detail:"作答详情"
               | div.course-page-buttons:"提 交"
               | a.btn:"提 交"
13:01:09 重做未完成（redo_unconfirmed）
```

> **补充背景说明**：在 `Unit 2 · Exercise` 此前首次作答（`12-14 13:09:47`）时，提交弹窗曾提示「本单元仅记录第一次作答的得分」，但**页面本身仍允许直接重新作答并再次提交**（`Unit 3 · Writing task` 等允许刷新成绩的任务更是如此）。本次报错并不是因为平台锁定了任务，而是程序误以为「必须先找到并点击一个叫“重做/重新作答”的按钮」才能继续。

---

## 二、根因分析与代码位置

### 1. 旧版播放器（`_explorationpc_default/pc.html`，`course-v2`）的真实交互机制

从上述两份独立日志可见，旧版播放器在**从课程目录重新打开已提交且可重做的任务**时，页面呈现方式与新版 `iPublish`（`course-v3`）不同：

- **不会**先停在锁定结果页并显示「重做 / 重新作答 / 重新提交」按钮；
- 而是**直接打开在可编辑作答态**：
  1. 顶部提示条显示 `a.course-page-tip-detail`（文本 `"作答详情"`，说明平台已知存在历史作答记录，点它可以查看旧记录）；
  2. 题目区直接渲染可编辑的作答控件（如下拉选择 `.scoop-select-wrapper`、写作框 `<textarea>`、选项/填空输入框等）；
  3. 底部按钮栏 `div.course-page-buttons` 直接渲染可用状态的 `a.btn`（文本 `"提 交"`）。
- 反之，若页面处于**提交后的结果/锁定态**，`a.btn` 会消失或变为 `"继续学习"`（见 `12-56-00.log` 第 622 行「提交按钮已消失」与第 1336 行 `'继续学习[btn]'`），或者被禁用，或出现明确限制重做的提示语。
- 顺带排除干扰项：日志中的 `iframe=1` 并非 `iPublish` 题目框架（此前首次解析 `Unit 2 · Exercise` 时 `QuestionParser` 在顶层文档直接命中了 `.layout-container` 与 `DropdownSelectStrategy`，见 `12-56-00.log` 第 1224–1235 行）。

### 2. 代码缺陷位置

- **`unipus_helper/solver/task_flow.py` 第 375–535 行**：
  - `AISolver._prepare_selected_low_score_redo()`（第 511–535 行）→ 调用 `_wait_completed_task_redo_entry()`（第 483–510 行）→ 轮询调用 `_prepare_completed_task_redo()`（第 435–460 行，执行 `REDO_ENTRY_JS`）。
  - 当前非 `iPublish` 页面只有**唯一一条成功路径**：`REDO_ENTRY_JS` 必须在页面上找到恰好 1 个文字在 `_COMPACT_REDO_LABELS`（`unipus_helper/text_rules.py` 第 186–192 行：`重做`、`重新作答`、`重新提交` 等）内的可见可用控件，并**执行 `button.click()`**。
  - `"提 交"` 既不在 `_COMPACT_REDO_LABELS` 中，也**绝对不能**放进 `_COMPACT_REDO_LABELS`——因为 `REDO_ENTRY_JS` 命中后会立刻执行 `button.click()`，如果把 `"提 交"` 当重做按钮点击，会在还没填答案前就把空白/旧答卷直接提交出去！
- **对比新版播放器**：`unipus_helper/solver/publish_flow.py` 第 100–106 行早已考虑过「页面打开后题组本就处于未提交且有可用提交按钮的可编辑态，无需点重做按钮，直接放行作答」；旧版播放器在 `task_flow.py` 中缺少等价分支。

---

## 三、详细修复方案

核心思路：**保持 `_prepare_completed_task_redo()`（`REDO_ENTRY_JS`）的“只点明确重做按钮、绝不点普通提交按钮”契约不变**，在旧版播放器的轮询入口 `_wait_completed_task_redo_entry()` 中增加**“页面已直接处于可重新作答态（不点击提交按钮，直接放行进入作答流程）”**的识别分支。

### 改动 1：`unipus_helper/solver/task_flow.py` 新增 `DIRECT_REDO_READY_JS` 与 `_check_direct_editable_redo_page()`

在 `TaskFlowMixin` 中新增类常量 `DIRECT_REDO_READY_JS`（**注意：使用原始字符串 `r"""..."""`，正则内一律写单反斜杠 `\s` / `\b`，切勿写成 `\\s`**）和辅助方法 `_check_direct_editable_redo_page(self) -> Dict`：

1. **判定条件（全部满足才返回 `ready: true`，且脚本只读、绝不触发任何点击）**：
   - **条件 A（存在可见且真正可用的旧版页面提交按钮）**：
     - 候选选择器：
       ```text
       .course-page-buttons a.btn, .course-page-buttons .btn, .course-page-buttons button,
       .question-common-course-page a.btn, .question-common-course-page .btn, .question-common-course-page button,
       .submit-bar-pc--btn-1_Xvo, button.submit-btn, button[type="submit"]
       ```
     - 按钮不在弹窗内：`!node.closest('[role="dialog"], .ant-modal')`；
     - 按钮可见（`offsetParent !== null || getClientRects().length`，且 `display !== 'none'`、`visibility !== 'hidden'`、`opacity !== '0'`）；
     - 按钮真正可用（不是 `disabled`、不是 `aria-disabled="true"`、祖先无 `fieldset[disabled]` / `[disabled]` / `[aria-disabled="true"]`、class 不含 `disabled` / `is-disabled` / `btn-disabled`、`pointerEvents !== 'none'` —— 特别注意 `<a>` 标签没有原生 `.disabled` 属性，必须查 class 与 `pointerEvents`）；
     - 去空白小写后的文本精确属于 `['提交', '确认提交', '交卷', 'submit']`（排除 `'继续学习'`、`'下一题'`、`'已提交'`、`'答案'` 等）。
   - **条件 B（存在至少 1 个可见、非禁用、非只读的可交互作答控件）**：
     - 覆盖旧版播放器所有常见题型控件（排除弹窗/导航栏内元素）：
       ```text
       .scoop-select-wrapper, .question-common-abs-dropdown, .ant-select,
       .question-inputbox textarea, .question-inputbox input,
       .comp-abs-input input, .fe-scoop input, .question-common-abs-scoop input,
       textarea, input[type="text"], input:not([type]), select, [contenteditable="true"],
       .question-common-abs-choice .option, .option-wrapper .option, .option-wrap,
       input[type="radio"], input[type="checkbox"],
       .banked-options .option, .question-common-abs-textmatch .input-wrapper,
       .sequence-view, .sortable-list-wrapper,
       .record-icon.button-record, .button-record, .oral-record-btn
       ```
     - 逐个过滤：
       - `visible(el)` 且不在 `[role="dialog"], .ant-modal, nav, header` 内；
       - `!isDisabled(el)`（含 `disabled` 属性、`aria-disabled="true"`、祖先禁用、`disabled` 类名、`pointerEvents === 'none'`）；
       - `!el.readOnly && el.getAttribute('readonly') === null`（防止把只读复盘页的 `textarea[readonly]` 误判成可编辑）；
       - 若为 `input[type="hidden"]` 或 `contenteditable="false"` 则排除。
   - **条件 C（旧版作答页外壳锚点，避免任意无关页面误命中）**：
     - 满足以下任意一项即可：
       - 命中的提交按钮位于 `.course-page-buttons` 内（`hasCourseButtons`）；
       - 页面可见 `.course-page-tip-detail`（即 `"作答详情"`，见两份真实日志，`hasTipDetail`）；
       - 页面存在旧版题页容器 `.question-common-course-page, .layoutBody-container, .layout-container, .question-common-abs-question-container, .question-common-abs-reply`（`hasQuestionShell`）。

2. **返回值结构**：
   ```javascript
   return {
       ready: !!(submitBtn && editableCount > 0 && (hasCourseButtons || hasTipDetail || hasQuestionShell)),
       submitFound: !!submitBtn,
       submitText: submitBtn ? compact(labelOf(submitBtn)) : '',
       editableCount,
       hasCourseButtons,
       hasTipDetail,
       hasQuestionShell,
   };
   ```

3. **Python 封装 `_check_direct_editable_redo_page(self)`**：
   - `driver = getattr(self, 'driver', None)`，若为 `None` 直接返回 `None`；
   - 执行 `res = driver.execute_script(self.DIRECT_REDO_READY_JS)`；
   - **严格类型校验**：`return res if isinstance(res, dict) and isinstance(res.get('ready'), bool) else None`（关键！确保测试中 `MagicMock` 驱动不会返回 truthy 对象导致误判）。
   - 遇到异常按驱动致命/超时规则判断：若是 `AISolver._is_fatal_driver_error(exc)` / `_is_window_closed_error(exc)` / `_is_driver_timeout_error(exc)` 则不要吞掉（或者保持与 `_prepare_completed_task_redo` 一致的安全边界，但优先不吞不可恢复错误）；普通脚本错误返回 `None`。

### 改动 2：`unipus_helper/solver/task_flow.py` 接入 `_wait_completed_task_redo_entry()` 与 `_prepare_selected_low_score_redo()`

1. **在 `_wait_completed_task_redo_entry(self)`（第 483–510 行）中**：
   - 保持原有优先顺序不变：
     1. SSO 登录态检测与恢复；
     2. `if self._is_publish_page(): return 'publish'`；
     3. `redo_ready = self._prepare_completed_task_redo()` → 若不是 `None`（即 `True` 点到了重做按钮，或 `False` 检测到平台限制重做），直接 `return redo_ready`；
     4. **新增**：当 `redo_ready is None` 且最后一次诊断不是“多按钮歧义”（即 `matched <= 1`，实际上 `matched == 0`）时，调用 **`AISolver._check_direct_editable_redo_page(self)`**（**注意必须通过 `AISolver.xxx(self)` 调用，不要用 `self.xxx()`，原因见下方避坑清单**）：
        - 若 `isinstance(direct, dict)`：
          - 可将其精简信息写入 `self._last_redo_entry_diag['direct'] = direct`（当 `_last_redo_entry_diag` 为 `dict` 时），方便超时诊断时一眼看到 `submitFound/editableCount/hasShell`；
          - 若 `direct.get('ready') is True`：直接 `return 'direct_editable'`！
2. **在 `_prepare_selected_low_score_redo(self, tab_name: str = '') -> bool`（第 511–535 行）中**：
   - 新增分支：
     ```python
     if redo_ready == 'direct_editable':
         print("    页面已直接处于可重新作答状态（含可用提交按钮与作答控件），无需点击重做按钮")
         self._redo_prepared_for_attempt = True
         return True
     ```
   - 注意：`self._redo_prepared_for_attempt = True` 必须置位，这样随后 `_process_current_tab_content()` 第 266 行再次调用 `_prepare_selected_low_score_redo()` 时会直接跳过（第 514 行），不会重复扫描。
3. **在 `_report_redo_entry_unconfirmed(self)`（第 461–479 行）中**：
   - 若 `diag.get('direct')` 为 `dict`，在 `logger.warning` 末尾附加简短诊断字段（如 `direct=submit:True/editable:0/shell:True/tip:True`），保持原有 `print` 文案前缀和 `controls` 输出兼容现有单测（`test_unconfirmed_redo_entry_reports_last_page_controls`）。

### 改动 3：是否需要修改 `REDO_ENTRY_JS`、`text_rules.py` 或 `submit_wait.py`？

- **`REDO_ENTRY_JS` 与 `text_rules.py`**：**不把「提交」加入 `REDO_LABELS`**，保持 `REDO_ENTRY_JS` 纯粹只匹配并点击显式重做按钮。
- **`submit_wait.py`（第 109–113 行）**：经核查，`_install_submit_network_hook` 每次点击提交前都会 `reset()` 把 `submitSucceeded` 清零，因此即使直接重做页打开时就已有 `"作答详情"`，也必须等到本次新提交请求成功返回（`submitSucceeded is True` 且 `inFlight == 0`）后才会命中该分支，**无需改动**。
- **`AnswerExecutor` 覆盖填写**：已核查单选、多选（按 `opt.is_selected != should_select` 翻转）、长短文本（先清后写）、下拉选择（重新点开选择并校验 `.user-answer-text`），均支持对直接重做页上的已有控件重新填答。

---

## 四、现有单测避坑清单（执行前必读）

1. **`tests/test_task_safety.py` 的 `solver_stub()` 使用 `MagicMock(spec=AISolver)`（第 24、45–46、365–399 行）**：
   - `test_unconfirmed_completed_redo_preserves_score_and_remains_selectable` 直接调用 `AISolver._wait_completed_task_redo_entry(solver)`，且 `solver.driver` 是 `MagicMock()`。
   - **坑点 1**：如果在 `_wait_completed_task_redo_entry` 里写 `self._check_direct_editable_redo_page()`，对 `MagicMock(spec=AISolver)` 会返回 truthy 的 `MagicMock`，导致本应 `redo_unconfirmed` 的测试误走成 `'direct_editable'`！
     - **解法**：在 `_wait_completed_task_redo_entry` 内统一写成 `AISolver._check_direct_editable_redo_page(self)`（与同文件第 489 行 `AISolver._is_currently_on_sso(self)` 保持完全一致的风格）。
   - **坑点 2**：在 `_check_direct_editable_redo_page` 内调用 `driver.execute_script(...)` 时，`MagicMock` 返回的也是 `MagicMock` 而非 `dict`。
     - **解法**：严格判断 `isinstance(res, dict) and isinstance(res.get('ready'), bool)`，非 `dict` 一律返回 `None`。
2. **`tests/test_redo_controls.py` 中 `object.__new__(AISolver)` 没有 `driver` 属性（第 22、41、81–118 行）**：
   - `test_missing_redo_entry_times_out_as_unconfirmed`、`test_publish_frame_detected_after_slow_load_still_defers`、`test_unconfirmed_redo_entry_reports_last_page_controls` 都没有给 `solver` 赋值 `driver`。
   - **解法**：`_check_direct_editable_redo_page` 开头用 `driver = getattr(self, 'driver', None)`，为 `None` 时直接返回 `None`。
3. **`tests/test_redo_controls.py` 对普通「提交」按钮的反向约束（第 177–191、213–214 行）**：
   - `test_ordinary_submit_and_nested_other_scope_are_not_mistaken_for_redo`、`test_missing_hidden_disabled_and_ambiguous_controls_are_unconfirmed`、`test_missing_resubmission_control_is_unconfirmed`（`<p>最终得分：20</p><button>提交</button>`）直接测 `_prepare_completed_task_redo()`，断言必须返回 `None` 且不点击任何按钮。
   - 因为本次不改动 `_prepare_completed_task_redo()` / `REDO_ENTRY_JS` 的语义，上述全部约束天然保持 100% 通过；同时 `DIRECT_REDO_READY_JS` 要求「提交按钮 + 可编辑作答控件 + 旧版题页外壳」，对 `<p>最终得分：20</p><button>提交</button>` 同样返回 `ready: False`。
4. **原始字符串正则单反斜杠约束（`test_redo_controls.py` 第 120–123 行）**：
   - `DIRECT_REDO_READY_JS` 用 `r"""..."""` 时，正则必须写 `\s`、`\b`，禁止 `\\s`、`\w` 双反斜杠。
5. **`PublishFlowMixin` / `PublishQuizMixin` 不受影响**：
   - 两者调用的是 `_prepare_completed_task_redo()`，不走 `_wait_completed_task_redo_entry()`，不会被本次旧版直接重做检测干扰。

---

## 五、新增回归测试用例（建议全部加在 `tests/test_redo_controls.py`）

### A. 离线单元测试（`RedoOutcomeTests`）
1. `test_direct_editable_old_player_page_marks_redo_prepared_without_clicking_redo`：
   - `_is_publish_page` 返回 `False`，`_prepare_completed_task_redo` 返回 `None`（`matched=0`），`driver.execute_script` 返回 `{ready: True, submitFound: True, editableCount: 3, hasCourseButtons: True, hasTipDetail: True, hasQuestionShell: True}`；
   - 断言 `_prepare_selected_low_score_redo('Exercise')` 返回 `True`、`_redo_prepared_for_attempt` 为 `True`、`_last_tab_outcome == ''`、仅轮询 1 次即放行。
2. `test_explicit_restriction_takes_precedence_over_direct_editable_check`：
   - `_prepare_completed_task_redo` 返回 `False`（检测到平台限制重做）；
   - 断言不会误走 `direct_editable`，结果仍为 `False` 且 `_last_tab_outcome == 'redo_unavailable'`。
3. `test_ambiguous_multiple_redo_buttons_not_treated_as_direct_editable`：
   - `_prepare_completed_task_redo` 返回 `None` 且 `_last_redo_entry_diag = {'matched': 2, ...}`；
   - 断言不会误走 `direct_editable`，超时后仍为 `redo_unconfirmed`。
4. `test_direct_redo_ready_script_regexes_use_single_backslashes`：
   - 断言 `r'\\s'`、`\b` 双反斜杠不出现在 `AISolver.DIRECT_REDO_READY_JS` 中。

### B. 无头 Chrome 真实 DOM 回归测试（`RedoControlsBrowserTests`，设 `UNIPUS_TEST_CHROMEDRIVER` 运行）
1. `test_explorationpc_direct_editable_dropdown_page_is_ready_without_clicking_submit`：
   - 复现真实日志 DOM：`a.course-page-tip-detail`（`"作答详情"`）+ `.layout-container` 内 3 个 `.scoop-select-wrapper` + `div.course-page-buttons > a.btn`（`"提 交"`）；
   - 通过 `_prepare_selected_low_score_redo('Exercise')` 完整走通；
   - 断言返回 `True`、`_redo_prepared_for_attempt` 为 `True`，且 **`window.clicked` 为空（绝不误点 `"提 交"`）**！
2. `test_explorationpc_direct_editable_writing_page_is_ready_without_clicking_submit`：
   - 复现真实日志 DOM：`a.course-page-tip-detail`（`"作答详情"`）+ `.question-inputbox > textarea` + `div.course-page-buttons > a.btn`（`"提 交"`）；
   - 断言返回 `True` 且 `window.clicked == []`。
3. `test_explorationpc_readonly_or_disabled_submit_page_is_not_direct_editable`：
   - 覆盖 4 个反向子用例（`subTest`）：
     1. 提交按钮为 `a.btn.disabled`（`"提 交"`）+ 可编辑 `<textarea>` → 必须返回 `False`（`redo_unconfirmed`）；
     2. 提交按钮为 `a.btn`（`"继续学习"`）+ `a.course-page-tip-detail`（`"作答详情"`）+ `.scoop-select-wrapper` → 必须返回 `False`；
     3. 所有输入框均为 `<textarea readonly>` / `<input disabled>` + `div.course-page-buttons > a.btn`（`"提 交"`） → 必须返回 `False`；
     4. 纯分数结果页 `<p>最终得分：20</p><button>提交</button>`（无旧版题页外壳也无作答控件）→ 必须返回 `False`。
4. `test_explorationpc_modal_submit_button_is_not_treated_as_page_submit`：
   - 页面只有弹窗内 `.ant-modal button[type="submit"]`（`"提交"`），无主页面提交按钮 → 必须返回 `False`。

---

## 六、验证与交付清单

1. **定向回归测试（含无头 Chrome）**：
   - 设置 `UNIPUS_TEST_CHROMEDRIVER` 后运行：
     `.venv\Scripts\python.exe -m unittest tests.test_redo_controls tests.test_task_safety tests.test_redo_selection tests.test_publish_quiz`
2. **全量单元测试**：
   - `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（确认全部通过且无跳过）。
3. **代码卫生与 diff 检查**：
   - `git status` / `git diff` 确认未改动 `GEMINI.md` 及任何用户本地未跟踪调试文件。
4. **文档与交接更新**：
   - 新增 `docs/handoff/2026-12-14_04_explorationpc-direct-redo-fix.md` 并同步更新 `docs/handoff/README.md` 的「当前项目状态快照」和「工作记录索引」。
5. **重新打包并冒烟自检**（用户运行的是打包版）：
   - 先备份 `dist\UnipusAI-Helper-Redo-FastStartup\config.json` 与 `logs\`；
   - 运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`；
   - 确认 `config.json` 保留无损、运行 `--smoke-test`（`QT_QPA_PLATFORM=offscreen`）通过；
   - 实测验证：勾选 `Unit 2 · Skill sharpening · Exercise`（或 `Unit 3 · Writing task`）低分重做，确认日志打印「页面已直接处于可重新作答状态（含可用提交按钮与作答控件），无需点击重做按钮」并直接进入解析→作答→提交流程。

---

## 七、执行记录（2026-12-14，Claude）

- 已按本方案实施，见 [../handoff/2026-12-14_09_explorationpc-direct-redo.md](../handoff/2026-12-14_09_explorationpc-direct-redo.md)。交接记录编号用 `_09`，因为 `_04` 已被占用。
- 偏差：`_wait_completed_task_redo_entry` 里写的是 `self._check_direct_editable_redo_page()`，调用方严格判断 `isinstance(direct, dict) and direct.get('ready') is True`。`MagicMock` 测试桩照样不会误放行，`object.__new__` 的测试也能直接替换这个方法。
- 新增离线用例 6 项、无头 Chrome 用例 4 项；全量 683 项单测通过。
