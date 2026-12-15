# 2026-12-15 旧版播放器计分视频弹题页低分重做放行与播完提交修复方案

- **编写日期**：2026-12-15
- **编写人**：Gemini（只读排查与方案撰写，待 Claude 实施、验证与重打 exe）
- **基线提交**：`feat/fast-startup-and-study-features` @ `86a0062`
- **关联日志**：
  - 本次排查：`dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-15_19-53-17.log`（L796-830）
  - 历史对照（同课程 Unit 1 首次运行）：`logs\dist-backup\20261215_112231\logs\ucampus_2026-12-15_11-14-23.log`（L1055-1290）
- **关联历史方案**：`docs/handoff/2026-12-14_09_explorationpc-direct-redo.md`

---

## 1. 现象与时间线

用户在 3.9.20 打包版上勾选 `Unit 2 · Section A / Reading comprehension / Critical thinking · Critical thinking skill`（已完成 · 计分 · 已有 0 分）执行低分重做：

1. `19:55:02`：开始处理选中任务 `[1/1] [选修] · Unit 2 · Section A / Reading comprehension / Critical thinking · Critical thinking skill · 已完成 · 计分 · 已有 0 分`。
2. `19:55:08`：进入低分重做入口扫描（`_prepare_selected_low_score_redo` → `_wait_completed_task_redo_entry`）。
3. `19:55:16`：轮询 8 秒超时，报 `重做入口未确认，已保留原成绩并结束当前处理：Critical thinking skill`，任务跳过，0 分未刷新。
4. 详细日志 L815 关键现场：
   ```text
   重做入口未确认（页面上没有可点击的重做按钮）：
   url=https://ucontent.unipus.cn/_explorationpc_default/pc.html?...#/course-v2:7622e18970025b4+nhce_v4_rw_1+20230116/courseware/66e0b02a60018b1/66e0b02a70a18b1/66e0b02a70e18b1/66e0b02a71118b1
   iframe=1
   可见控件=
     a.ant-breadcrumb-link:"新视野大学英语（第四版）读写教程1" |
     span.anticon.anticon-list.pc-slider-triggerButton:"list" |
     span.anticon.anticon-play.iconbtn:"play" |
     div.controlBtn:"倍速" |
     span.anticon.anticon-full-screen.iconbtn:"full-screen" |
     a.course-page-tip-detail:"作答详情" |
     div.course-page-buttons:"提 交" |
     a.btn:"提 交" |
     div.ant-modal-confirm-btns:"我知道了" |
     button.ant-btn.ant-btn-primary.system-info-cloud-ok-button:"我知道了"
   direct=submit:True/editable:0/shell:True/tip:True
   ```

结合同课程 `Unit 1 · Critical thinking skill` 首次运行日志（`ucampus_2026-12-15_11-14-23.log` L1055-1290）：
- 该类页面属于旧版播放器（`_explorationpc_default` / `course-v2`）的**计分视频弹题页**。
- 页面初始只渲染视频播放器（被 `QuestionParser._containers_pure_video` + `VideoStrategy` 识别为 `QuestionType.VIDEO`），题目在视频播放过程中以 `.popupBox .questionReplyBox` 形式动态弹出，页面底部则有 `.course-page-buttons > a.btn:"提 交"` 和顶部 `a.course-page-tip-detail:"作答详情"`。
- 另外注意到：Unit 1 的 `Critical thinking skill` 在 `11:19:30` 播完视频后打印「特殊内容处理完成」便直接跳到下一任务，**从未点击页面底部的 `提 交` 按钮**，结果在 `19:54:15` 扫描时仍为 `[SCORE_MISSING]`（无数字成绩）。

---

## 2. 根因与代码位置

### 根因 A（本次直接报错）：`DIRECT_REDO_READY_JS` 未覆盖视频弹题页
- **位置**：`unipus_helper/solver/task_flow.py` — `TaskFlowMixin.DIRECT_REDO_READY_JS`（L465-525）
- **原因**：`ready` 要求同时满足 `submitBtn && editableCount > 0 && (hasCourseButtons || hasTipDetail || hasQuestionShell)`。
  - 本页 `submitFound: True`、`hasQuestionShell: True`、`hasTipDetail: True` 均已满足；
  - 但视频弹题页在播放前没有静态作答控件（选项只在播放中弹窗出现），`editableSelector` 未包含视频播放器，导致 `editableCount == 0`，被判为 `ready: false` 并最终超时为 `redo_unconfirmed`。

### 根因 B（放行后的关键断点）：计分视频页播完后未提交页面
- **位置**：`unipus_helper/solver/page_flow.py` — `PageFlowMixin._run_special_handlers`（L227-231）
  ```python
  if q.q_type in [QuestionType.VOCABULARY_FLASHCARD, QuestionType.VIDEO]:
      run.note(q, 'done', '学习内容处理完成（不需要答题提交）。')
      print(f"    特殊内容处理完成")
      self.processed_hashes.add(run.content_hash)
      return True
  ```
- **原因**：所有 `QuestionType.VIDEO` 页面都无条件按「不需要答题提交」直接 `return True`，跳过了 `_submit_or_finish_tab`。对于带 `.course-page-buttons > a.btn:"提 交"` 的计分视频弹题页（如 `Critical thinking skill`），即使修复根因 A 放行重做、播完视频并答完弹题，如果不点击页面提交按钮，平台不会提交本次作答记录，分数不会刷新（也是 Unit 1 首次播完却无成绩的原因）。

### 根因 C（重做边界）：同会话低分自动重做与进度复用
1. **`unipus_helper/solver/task_flow.py` — `process_selected_tabs`（L150-152）**：低分自动重做循环里清空了 `processed_hashes` 与 `_publish_processed_groups`，但未清空 `_processed_video_tabs` 与 `_skipped_video_tabs`；同一会话内视频任务若触发低分自动重做，`_preprocess_video_if_needed`（`media.py` L319/326）会因命中缓存而直接跳过视频播放。
2. **`unipus_helper/content_handlers.py` — `VideoHandler._play_video`（L566-578）**：直接调用 `play()`，若平台记忆了上次播放进度使视频处于 `ended` 或接近结尾（`currentTime >= duration - 2`），不会重置 `currentTime = 0`，可能瞬间播完并跳过中间的弹题时间点。
3. **`unipus_helper/solver/media.py` — `_preprocess_video_if_needed`（L358）**：播放前未清理 `system-info-cloud-ok-button`（「我知道了」）提示弹窗（本次日志 L815 可见该弹窗持续存在 8 秒未被关掉），可能遮挡播放器或后续交互。

---

## 3. 详细修复方案

### 3.1 `unipus_helper/solver/task_flow.py`
1. **扩展 `DIRECT_REDO_READY_JS` 识别可见视频播放器（只读，不点击任何控件）**：
   - 新增视频播放器选择器（与 `VideoStrategy` / `_has_video_on_page` / `_containers_pure_video` 保持一致）：
     ```javascript
     const videoSelector = 'video, .video-js, .video-box, .question-video-player, .question-video-point-read';
     const videoCount = Array.from(document.querySelectorAll(videoSelector)).filter(node =>
         visible(node) && !node.closest('[role="dialog"], .ant-modal, nav, header')
     ).length;
     ```
   - `ready` 判定改为：
     ```javascript
     ready: !!(submitBtn && (editableCount > 0 || videoCount > 0) && (hasCourseButtons || hasTipDetail || hasQuestionShell)),
     ```
   - 返回对象新增 `videoCount` 字段（保留原 `editableCount` 语义不变）。
   - 安全性说明：普通不计分纯视频页（如 `Viewing`）没有可用 `提 交` 按钮（`submitFound: false`），纯结果/只读页没有可用 `提 交` 按钮，弹窗内的 `<video>` 会被排除，不会误放行。
2. **补充超时诊断输出（`_report_redo_entry_unconfirmed`）**：
   - 将 `direct_text` 改为：
     ```python
     direct_text = (f" direct=submit:{bool(direct.get('submitFound'))}"
                    f"/editable:{direct.get('editableCount', 0)}"
                    f"/video:{direct.get('videoCount', 0)}"
                    f"/shell:{bool(direct.get('hasQuestionShell'))}"
                    f"/tip:{bool(direct.get('hasTipDetail'))}")
     ```
   - 注意保持 `direct=submit:.../editable:...` 前缀不变，兼容既有单测。
3. **低分自动重做循环清理视频预处理缓存（`process_selected_tabs` L150-152）**：
   ```python
   if hasattr(self, '_processed_video_tabs'):
       self._processed_video_tabs.clear()
   if hasattr(self, '_skipped_video_tabs'):
       self._skipped_video_tabs.clear()
   ```
4. **体量预算提示**：`task_flow.py` 当前 986 / 1000 行，上述改动净增约 8~10 行，可保持在 1000 行以内；若因格式化或注释超出 1000 行，按 `AGENTS.md` 登记 `scripts/size_budget.json` 并在交付时汇报。

### 3.2 `unipus_helper/solver/page_flow.py`
1. **新增只读检测方法 `_has_video_page_submit_button(self) -> bool`**：
   - 检测页面上（非 `[role="dialog"], .ant-modal` 弹窗内）是否存在可见、未禁用（含 `.disabled/.is-disabled/.btn-disabled`/`aria-disabled="true"`/`pointer-events: none`）、文案去空白后为 `提交 / 确认提交 / 交卷 / submit` 的页面提交按钮（选择器与 `DIRECT_REDO_READY_JS` 的 `submitSelector` 一致）。
   - 无 `driver` 时返回 `False`；脚本执行异常时先 `raise_if_unrecoverable(exc)`，普通异常返回 `False`。
2. **更新 `_run_special_handlers` 中的 `QuestionType.VIDEO` 分支（L227-231）**：
   - `VOCABULARY_FLASHCARD` 保持原样直接完成。
   - `VIDEO` 分支：
     - 用 `self._has_video_page_submit_button() is True` 判断（**必须用 `is True`**，防止测试桩 `MagicMock(spec=AISolver)` 返回的 `MagicMock` 被误判为真值）：
       - **无提交按钮**（普通纯视频页）：保持原行为，记 `run.note(q, 'done', '学习内容处理完成（不需要答题提交）。')` → 打印「特殊内容处理完成」→ `self.processed_hashes.add(run.content_hash)` → `return True`。
       - **有可用提交按钮**（计分视频弹题页，如 `Critical thinking skill`）：
         - 若 `callable(getattr(self, '_page_submit_override', None))`（「我的作业」手动提交钩子）：调用 `submit_override()`，按 `MANUAL_SUBMIT` / `False` / `True` 处理（与 `_submit_or_finish_tab` 保持一致）。
         - 否则执行：
           ```python
           _dismiss_known_info_overlays(self.driver)
           _install_submit_network_hook(self.driver)
           if not self.executor.submit() or not self._wait_for_submit_complete():
               run.note(q, 'filled', '视频已播完，未确认提交。')
               self._last_tab_outcome = 'error'
               return False
           run.note(q, 'done', '视频播放并提交完成。')
           print("    视频页面已提交完成")
           self.processed_hashes.add(run.content_hash)
           return True
           ```
   - 同时在 `tests/test_task_safety.py` 的 `solver_stub()` 中显式补充 `solver._has_video_page_submit_button.return_value = False`（与 `is True` 形成双保险）。

### 3.3 `unipus_helper/content_handlers.py` 与 `unipus_helper/solver/media.py`（低风险顺手补齐）
1. **`VideoHandler._play_video`（`content_handlers.py` L566-578）**：
   - 在 `arguments[0].play()` 之前补一行归零保护：
     ```javascript
     if (arguments[0].ended || (Number.isFinite(arguments[0].duration) && arguments[0].duration > 0 && arguments[0].currentTime >= arguments[0].duration - 2)) {
         arguments[0].currentTime = 0;
     }
     ```
2. **`MediaMixin._preprocess_video_if_needed`（`media.py` L358 附近）**：
   - 在开始播放视频前调用 `_dismiss_known_info_overlays(self.driver)`（只点 `.system-info-cloud-ok-button` 与 `.know-box .iKnow`，不触碰视频弹题 `.popupBox`），避免「我知道了」提示弹窗遮挡。

---

## 4. 现有单测避坑清单

1. **`tests/test_redo_controls.py` L201**：
   - 断言 `'direct=submit:True/editable:0' in logged`。`direct=` 中新增的 `/video:...` **必须放在 `editable:...` 之后**，不可改动前面字段顺序或名称。
2. **`tests/test_redo_controls.py` L211-216**：
   - `test_direct_redo_ready_script_regexes_use_single_backslashes` 断言 `DIRECT_REDO_READY_JS` 不含 `\\s`、`\\b`、`.click(`，正则必须写单反斜杠、脚本必须只读。
3. **`tests/test_redo_controls.py` L344**：
   - `check_direct_redo` 断言 `window.clicked == []`，确保只读检测绝不点击任何控件。
4. **`tests/test_page_flow_paths.py` L180-188**：
   - `SpecialHandlerTests.test_video_completes_task_without_answering` 使用 `solver_stub()`，断言普通视频页不调用 `executor.execute`，`statuses() == [('第1页#1', 'done')]`。`_run_special_handlers` 中判断必须写 `self._has_video_page_submit_button() is True` 且在 `solver_stub()` 设默认值 `False`，避免破坏此测试。
5. **`tests/test_solver_wiring.py`**：
   - 新增 `_has_video_page_submit_button` 只能在 `PageFlowMixin` 中定义，不可与其他 mixin 重名；若 `page_flow.py` 内通过 `self.` 调用即可，无需新增全局 `AISolver` 占位。
6. **`tests/test_code_size_budget.py`**：
   - `task_flow.py` 接近 1000 行上限，修改后务必运行该测试确认未超限。

---

## 5. 新增回归用例建议

1. **`tests/test_redo_controls.py`（无头 Chrome + 离线）**：
   - **正例（无头 Chrome）**：按本次真实日志复现 DOM（`<div class="layoutBody-container"><video></video></div>` + `TIP_DETAIL` + `SUBMIT_BAR` + `.ant-modal` 的 `button.system-info-cloud-ok-button:"我知道了"`），断言 `_prepare_selected_low_score_redo('Critical thinking skill')` 返回 `True`、`_redo_prepared_for_attempt` 为 `True`、`window.clicked == []`。
   - **负例（无头 Chrome）**：
     - 纯视频页无提交按钮（仅 `<video>` + `TIP_DETAIL`）→ `expected=False`；
     - 视频页提交按钮带 `disabled` 类 → `expected=False`；
     - 仅有弹窗内 `<video>` + `SUBMIT_BAR` → `expected=False`。
   - **离线诊断**：`direct` 字典含 `videoCount: 0` 时，超时日志包含 `direct=submit:True/editable:0/video:0/`。
2. **`tests/test_page_flow_paths.py`（`SpecialHandlerTests`）**：
   - 计分视频页（`_has_video_page_submit_button.return_value = True`）：播放完成后调用 `executor.submit()` 与 `_wait_for_submit_complete()`，返回 `True`、`processed_hashes == {HASH}`、状态为 `('第1页#1', 'done')`。
   - 计分视频页提交未确认（`_wait_for_submit_complete.return_value = False`）：返回 `False`、`_last_tab_outcome == 'error'`、不写入 `processed_hashes`、状态停在 `filled`。
   - 计分视频页在「我的作业」模式（设置 `_page_submit_override = Mock(return_value=MANUAL_SUBMIT)`）：不调用 `executor.submit()`，返回 `False`、`_last_tab_outcome == MANUAL_SUBMIT`。
3. **`tests/test_task_safety.py`（或 `tests/test_redo_controls.py`）**：
   - 低分自动重做循环触发时，`_processed_video_tabs` 与 `_skipped_video_tabs` 会被清空。
   - `_has_video_page_submit_button` 在无 `driver` 或普通异常时返回 `False`，在不可恢复异常（超时/断连）时向上抛出。

---

## 6. 验证与交付清单（供 Claude 执行）

- [ ] 按第 3 节实施修改（使用 LF 换行），确认 `git diff` 无无关改动。
- [ ] 补齐第 5 节新增回归用例，并做一次反证验证（临时把 `videoCount > 0` 或计分视频提交分支改坏，确认新用例失败，再恢复）。
- [ ] 定向单测（设置 `UNIPUS_TEST_CHROMEDRIVER`）：
  `tests.test_redo_controls tests.test_page_flow_paths tests.test_task_safety tests.test_solver_wiring tests.test_code_size_budget`
- [ ] 全量单测（设置 `UNIPUS_TEST_CHROMEDRIVER`）：
  `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`
- [ ] 重新打包 `UnipusAI-Helper-Redo-FastStartup`（保留其中 `config.json`）并通过 `--smoke-test`。
- [ ] 更新 `docs/CODEBASE_GUIDE.md`（若新增符号）及 `docs/handoff/`（新增当日工作记录并同步更新 `docs/handoff/README.md`）。
- [ ] **真机实测观察点**（交付后请用户复测 `Unit 2 · Critical thinking skill`）：
  1. 日志应出现「页面已直接处于可重新作答状态（含可用提交按钮与作答控件），无需点击重做按钮」并开始播放视频与监视弹题；
  2. 视频播完后日志应出现「视频页面已提交完成」，并重新读分刷新成绩。
