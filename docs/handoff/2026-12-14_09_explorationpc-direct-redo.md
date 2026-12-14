# 2026-12-14 旧版播放器直接可重做页不再误判「未确认重新作答入口」

- **日期**：2026-12-14
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `33df608`
- **工作区状态**：代码、测试与文档在同一个提交里，推送到 fork。
- **记录人**：Claude（方案由 Gemini 撰写：[../plans/2026-12-14_03_explorationpc-direct-redo-fix.md](../plans/2026-12-14_03_explorationpc-direct-redo-fix.md)）

## 1. 背景与问题

低分重做 `Unit 2 · Skill sharpening · Exercise`（0 分）和 `Unit 3 · Writing task`（46 分）时，日志报：

```text
[WARNING] 重做入口未确认（页面上没有可点击的重做按钮）：url=.../_explorationpc_default/pc.html?...#/course-v2:...
  可见控件=... | a.course-page-tip-detail:"作答详情" | div.course-page-buttons:"提 交" | a.btn:"提 交"
未确认重新作答入口，已结束该任务并继续处理后续任务
```

结果任务被跳过，分数一直没有刷新。

## 2. 根因与设计决策

- 旧版播放器（`_explorationpc_default` / `course-v2`）重新打开已提交的任务时，**不会**停在结果页上显示「重做」按钮，而是直接处于可作答状态：顶部有「作答详情」，作答控件可用，底部「提 交」按钮可用。
- `_wait_completed_task_redo_entry()` 原来只认一种结果：`REDO_ENTRY_JS` 找到并点击一个文字是「重做 / 重新作答 / 重新提交」的按钮。新版播放器在 `publish_flow.py` 里处理过「直接可作答」，旧版缺了这个分支。
- **不把「提交」加进 `REDO_LABELS`**：`REDO_ENTRY_JS` 命中按钮后会立刻点击，如果把「提交」当成重做按钮，就会在填答前把空白或旧答卷交上去。所以 `REDO_ENTRY_JS` 和 `text_rules.py` 都没改，另外新增一段只读检测。
- 检测顺序：SSO → iPublish → 显式重做按钮（点到了，或平台写明不可重做，都优先返回）→ 新的直接可作答检测。找到多个重做按钮（有歧义）时，不跑直接可作答检测。
- **和方案的偏差**：方案建议写成 `AISolver._check_direct_editable_redo_page(self)`，这里改成了 `self._check_direct_editable_redo_page()`，调用方严格判断返回值必须是 `dict`、`ready is True`。`MagicMock(spec=AISolver)` 测试桩返回的 `MagicMock` 不是 `dict`，所以同样安全；同时 `object.__new__(AISolver)` 的测试也能直接替换这个方法。脚本出错时先 `raise_if_unrecoverable(exc)`，让超时和断连上抛给熔断，普通脚本错误返回 `None`。

## 3. 改动清单与核心符号

- `unipus_helper/solver/task_flow.py`（`TaskFlowMixin`）
  - 新增 `DIRECT_REDO_READY_JS`：只读脚本，三个条件全部满足才返回 `ready: true`：
    - A：页面上（不在弹窗里）有可见、真正可用的提交按钮（`<a>` 没有原生 `disabled`，所以要看 class 和 `pointer-events`），去掉空白后文字是 `提交 / 确认提交 / 交卷 / submit`；
    - B：至少 1 个可见、未禁用、非只读的作答控件，包括下拉、输入框、文本框、选项、排序、录音按钮等；
    - C：有旧版题页外壳，即提交按钮在 `.course-page-buttons` 里、页面上有「作答详情」，或者存在 `.layout-container` 等题页容器。
  - 新增 `_check_direct_editable_redo_page()`：没有 `driver` 时返回 `None`；结果不是 `{ready: bool}` 的 `dict` 时也返回 `None`。
  - `_wait_completed_task_redo_entry()`：没有找到重做按钮、也不是平台限制时，调用上面的检测；`ready` 时返回 `'direct_editable'`，检测结果写进 `_last_redo_entry_diag['direct']`。
  - `_prepare_selected_low_score_redo()`：收到 `'direct_editable'` 时打印「页面已直接处于可重新作答状态（含可用提交按钮与作答控件），无需点击重做按钮」，并把 `_redo_prepared_for_attempt` 置为 `True`。页面流程再次调用时会直接跳过，不重复扫描。
  - `_report_redo_entry_unconfirmed()`：超时日志末尾追加 `direct=submit:…/editable:…/shell:…/tip:…`，用来判断直接可作答检测为什么没有放行。原有文案前缀不变。
- `tests/test_redo_controls.py`：新增 6 项离线用例、4 项无头 Chrome 用例（见下一节）。
- `docs/CODEBASE_GUIDE.md`：在 `task_flow.py` 的重做入口条目里补上新符号。

## 4. 验证与测试结果

- 定向：`tests.test_redo_controls tests.test_task_safety tests.test_redo_selection tests.test_publish_quiz`（设置了 `UNIPUS_TEST_CHROMEDRIVER`）共 142 项，全部通过。
- 全量：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（设置了 `UNIPUS_TEST_CHROMEDRIVER`）共 683 项，全部通过（原 673 项 + 新增 10 项）。
- 新增用例：
  - 离线：直接可作答时放行且不重复扫描；平台写明不可重做时优先返回 `redo_unavailable`，不跑检测；多个重做按钮时不跑检测；检测结果是 `MagicMock`、`None`、`ready` 不是布尔值或 `ready: False` 时仍超时为 `redo_unconfirmed`，诊断日志带 `direct=`；没有 `driver` 或脚本报错时返回 `None`；脚本正则只写单反斜杠、不含 `.click(`。
  - 无头 Chrome，按真实日志 DOM 复现：下拉页和写作页都放行，且 `window.clicked` 为空；提交按钮带 `disabled` 类、按钮是「继续学习」、作答控件全是只读或禁用、纯分数页都不放行；只有弹窗里有提交按钮时不放行。
- 故意改坏验证：把 `ready is True` 的分支改成永不放行，3 项新用例失败；恢复后全部通过。
- 已重打 `UnipusAI-Helper-Redo-FastStartup` 并通过 `--smoke-test`（见 README 快照）。
- **未验证**：真实账号实测。

## 5. 后续注意事项与待办

- 实测：勾选 `Unit 2 · Skill sharpening · Exercise` 或 `Unit 3 · Writing task` 做低分重做，日志里应出现「页面已直接处于可重新作答状态…无需点击重做按钮」，然后进入解析 → 作答 → 提交。
  - 如果仍然报「重做入口未确认」，看日志末尾的 `direct=submit:…/editable:…`：`editable:0` 说明作答控件的选择器没覆盖到这个页面的题型，`submit:False` 说明提交按钮的 class 或文字不一样。
- `Unit 2 · Exercise` 首次提交时，平台提示「本单元仅记录第一次作答的得分」。这次修复只保证能重新作答并提交，平台是否刷新分数由平台决定；重做后程序会重新读分。
- 提交成功的判断不需要改：`_install_submit_network_hook` 每次点击提交前都会 `reset()`。页面一打开就有「作答详情」，也不会被当成本次已提交。
