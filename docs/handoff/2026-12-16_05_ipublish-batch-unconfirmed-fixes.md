# 2026-12-16 新版播放器批量处理 7 项未确认：目录落位、词表发音音频、阅读块、测验/录音重绑、单选校验、单题截断

- **方案**：[../plans/2026-12-16_03_ipublish-batch-unconfirmed-fixes.md](../plans/2026-12-16_03_ipublish-batch-unconfirmed-fixes.md)（Gemini 排查与方案，Claude 实施）
- **分支**：`feat/fast-startup-and-study-features`
- **基线日志**：`logs/dist-backup/20261216_rescore_page_score/ucampus_2026-12-16_16-43-00.log`（3.9.20，轮次 `#2 · 16:44 · 批量处理 · Unit 1 等 2 单元（15 项）`）

## 1. 背景与问题

15 项任务里 7 项未确认，另有 2 项已完成任务暴露顺带问题：

| 任务 | 症状 | 问题 |
| --- | --- | --- |
| Unit 1 `Setting the scene` / `Activating subject knowledge` | 点击 3 秒后按旧版播放器解析，找到 0 个题目容器 | 1 |
| Unit 1 `Viewing and synthesizing` | 主视频播完后 Word bank 第 1 段发音音频 15 秒超时，报空的 `播放失败: Message:`，整项失败 | 2 |
| Unit 2 `Vocabulary`（已完成） | 逐段播放 126 段 1~5 秒单词发音，白耗 2 分 45 秒 | 2 + 3 |
| Unit 1 `Reading in detail` | 读完 5240 字原文仍报「没有可处理的题目或视频」 | 3 |
| Unit 2 `Activating subject knowledge`（测验） | 第 2 题 `StaleElementReferenceException`（截图仅 2 KB） | 4 |
| Unit 2 `Viewing and discussing`（口语） | AI 写稿 + TTS 共 15 秒后录音 `stale element reference` | 5 |
| Unit 2 `Unit test`（26 题） | 跑完 26 题后答题卡只认 5/26（4 填空 + 1 翻译），21 道单选全没选上 | 6 |
| Unit 2 `Sentence structure`（已完成） | 单题简答 1550 字在正文 `(2)` 处被截成 245 字 | 7 |

## 2. 根因与设计决策

1. **目录点击未落位**：点击目录任务后只盲等 3 秒，从不确认页面已离开课程目录；首击被吞或跳转慢时把目录页当旧版播放器解析。日志里没有 URL，所以根因是按「`is_publish_page` 为假 + 0 个题目容器」推断的。
2. **词表发音音频**：`c684286` 只在听力材料筛选阶段排除 ≤ 10 秒短音频，播放阶段仍逐段播放全部 `insert-audio`；等 `<audio>` / `duration` 超时的 `TimeoutException` 文本为空，所以只打出 `Message:`。
3. **阅读块**：`_publish_read_task` 只认题组外的 `base-paragraph` / `highlight-block`，`rich_text_read_group` 被当成题组内容排除；`Vocabulary` 原来靠 126 段音频才过「有视频」判定，跳过发音后也会误判。
4. **测验失活**：预扫时缓存全部题组节点，前一题作答/截图改视口后页面重新渲染，后面题目的节点失效。
5. **录音失活**：非录音分支已有 AI 后 `_publish_rebind_ai_group`，录音分支漏了。
6. **单选未选上**：新版单选点 `strongItem` 字母节点，`safe_click` 只要不抛异常就返回成功，从不核对选中态。
7. **单题截断**：新版流程从未调用 `mark_whole_text_answer`，单题简答/翻译走按题号切分，正文里的 `(2)` 被当成下一题。

决策：
- **问题 1**：只在「host + path 与课程目录地址相同」时判为仍在目录（`ucloud.unipus.cn/app/cmgt/resource-detail/...`），其他任何地址（SSO、ucontent、过渡页）都照旧放行，正常路径耗时不变（仍是先等 3 秒）。仍在目录就再等最多 6 秒 → 重点一次 → 再等 → 返回 `'error'`（任务保留未完成），绝不解析目录页。非字符串 URL（测试桩）一律视为已离开。
- **问题 2**：词表发音判定合并进原来第 1 次 `execute_script`（返回 `{inGroup, pronunciation}`，返回非 dict 时按旧语义当作 `inGroup`），正常路径调用次数不变。只认高置信度特征：任务标题恰为 `Vocabulary`；或所在行 ≤ 260 字、含中文且含音标 `/…/` 或词性 `n. / vt. / adj.` 等；或前面最近的同级块是 `Word bank / New words / Vocabulary / Glossary / Key words` 标题（中间遇到题组、视频或 listen/recording/passage 等听力字样就停）。跳过的音频时长记 `0.0`，下游 `_publish_task_fill_media` 自动排除，「未知时长仍算候选」的保守规则不放宽。
- **问题 2 兜底**：只有「已播完至少一段媒体、超时发生在加载阶段、所在行 ≤ 60 字」三者同时满足才跳过并继续，其余超时仍判失败，但报错带阶段和 `readyState / networkState / error / host / 行文本`。
- **问题 3**：`rich_text_read_group` 整块算一次正文浏览（块内段落不重复计），题组外的 `table / ul / ol` 也算；作答题组内的内容仍不算。跳过了词表发音的任务（`_publish_skipped_pronunciation > 0`）也算「正文已浏览」。
- **问题 4**：问 AI 前检查题组和各小题节点 `isConnected`（只有明确返回 `False` 或抛 stale 才算失活）；填写时抛 stale 就重绑并用**同一份 AI 答案**重试当前题，每组最多重绑一次，不重问 AI。重绑按「同类型题组里的序号」定位，并要求题号、题型、题干、控件数、选项完全一致（与 `_publish_rebind_ai_group` 同一签名 `_publish_question_signature`），否则停下保留进度。
- **问题 5**：只做方案的「第一步」——录音分支在 AI 返回口语稿后按题组 key 重绑并重新切到当前口语小题。方案的「第二步」（`_answer_record` 捕获 stale 后再重试）未做：AI 后重绑已覆盖实测场景，录音器状态机里再重试风险更高。
- **问题 6**：新版单选改为「字母 → 整行 → 模拟鼠标（`allow_interaction` 内 `ActionChains` + 派发 pointer/mouse 事件）」三级点击，每级后读选中态（`aria-checked`、行内 radio、`_is_selected_css_classes` 含 `sele/select`，或点击后多出新的非 hover/focus 样式类）。三级都不生效就打印 `选项 X 点击后未确认选中: optClass=… rowClass=… aria=… hasRadio=…` 并返回失败，测验在第 1 题就停下。读不到状态（脚本无结果）时沿用原来的点击。答题卡超时时额外打印按样式分组的题号明细（只用 `execute_script`，不加 `find_element`）。多选题未改。
- **问题 7**：只采纳「新版流程调用 `mark_whole_text_answer`」（普通题组的官方答案分支、AI 分支重绑之后，测验每组填写前及重绑后）。**方案里「同行题号正则排除开括号」未采纳**：多题页面 AI 把 `(1) a (2) b` 写在同一行时仍要靠它切开，收紧会把第 2 题答案并进第 1 题；单题情况已由整段写入解决。

## 3. 改动清单与核心符号

- `unipus_helper/solver/task_flow.py`：模块级 `_is_course_directory_url`、`_current_url`；`_PAGE_SCORE_OPEN_FAILURES` 增加 `'error'`；`TaskFlowMixin.TASK_PAGE_ENTER_WAIT_SECONDS = 6.0`、新增 `_wait_task_page_entered`，替换 `_process_selected_tab`（主点击与 SSO 后重点）、`_open_task_for_page_score`、`_reopen_task_stuck_on_root_route` 里点击后的 `stop_requested.wait(3)`。
- `unipus_helper/solver/publish_flow.py`：
  - 常量 `PUBLISH_READING_SELECTOR`、`PUBLISH_READING_NESTED_JS`、`PUBLISH_MEDIA_PROBE_JS`、`PUBLISH_MEDIA_PLAY_JS`（`networkState === 0` 时先 `load()`，吞掉 `play()` 拒绝）、`PUBLISH_MEDIA_DURATION_JS`（`m.error` 时返回 `-1`）、`PUBLISH_MEDIA_DIAG_JS`。
  - `_publish_play_task_media`：词表发音跳过与计数（`_publish_skipped_pronunciation`）、分阶段 `stage`、超时兜底与现场诊断；新增 `_publish_media_failure_diag`。
  - `_publish_read_task`：阅读块与表格/列表计入；`_process_publish_content` 的「没有可处理内容」判定加上跳过的发音数。
  - `_publish_answer_group`：录音分支改按下标循环，AI 后调新增的 `_publish_rebind_record_question`；两处 `mark_whole_text_answer`。
  - `_publish_rebind_ai_group` 里的 `question_content` 提成静态方法 `_publish_question_signature`（测验重绑共用，行为不变）。
- `unipus_helper/solver/publish_quiz.py`：新增 `_publish_quiz_elements_connected`、`_publish_rebind_quiz_group`（返回带 `_ordinal` 的新 state，可连续重绑）、`_publish_quiz_fill_group`（原填写循环搬出并加 stale 重试）、`_QUIZ_ANSWER_SHEET_JS` + `_publish_quiz_answer_sheet_diag`；`_publish_wait_quiz_progress` 超时打印「答题卡明细」。
- `unipus_helper/publish/executor.py`：`_fill_single_choice` 非评价题改走 `_click_publish_choice_option`；新增 `PUBLISH_CHOICE_STATE_JS`、`_publish_choice_state`（节点已脱离时抛 stale，交给测验重绑）、`_publish_choice_selected`、`_click_publish_element`、`_mouse_click_publish_choice`。
- `unipus_helper/executor/choice.py`：`_fill_single_choice` 拆出 `_pick_single_choice_option`（选项定位与原日志不变，旧版播放器点击方式不变）。
- `scripts/size_budget.json`：`publish_flow.py` 上限 1333 → 1476（现 1376 行）、`task_flow.py` 1168 → 1290（现 1190 行）。
- `tests/test_publish_batch_unconfirmed.py`（新增 26 项，其中 4 项无头 Chrome）；`tests/test_task_safety.py`：`solver_stub` 加 `TASK_PAGE_ENTER_WAIT_SECONDS = 0`，两处目录点击夹具改成点击后跳到任务页（原夹具点了也停在目录，会撞上新护栏）。

## 4. 验证与测试结果

- `tests/test_publish_batch_unconfirmed.py`（设 `UNIPUS_TEST_CHROMEDRIVER`）：26 项通过。无头 Chrome 夹具：Word bank 页 7 个媒体节点逐个核对发音判定（词条行、标题后的无中文词条、标题后的独立音频判为发音；视频、「Listen to the recording」行及其后的音频、题组后的音频不判）；阅读块只计 1 次；单选「只有整行有点击监听」时自动降级点整行并确认 `seleActive`；「点什么都不变」时返回失败并打印 DOM 诊断。
- 反证：把 5 个生产文件暂存回提交前版本，新测试 29 处失败/报错（含选择题降级、阅读块计数、录音重绑、词表跳过、超时诊断）；恢复后全部通过。
- 全量：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（设 `UNIPUS_TEST_CHROMEDRIVER`）886 项通过（含 `test_code_size_budget`）。
- 已重新打包 `UnipusAI-Helper-Redo-FastStartup` 并通过 `--smoke-test`（见交付说明）。
- **未验证**：真实账号上的全部 7 项（见第 5 节）；新版单选的真实选中样式类名仍未知（目前靠 `sele/select`、aria、radio 或「点击后多出新样式类」判断）。

## 5. 真机复测看什么

- Unit 1 `Setting the scene` / `Activating subject knowledge`：不再出现「找到 0 个题目容器」；若出现「点击任务后页面仍停留在课程目录，重新点击一次…」说明首击确实被吞，看重点后是否进入。
- Unit 1 `Viewing and synthesizing`：主视频播完后「已跳过 6 段词表/单词发音音频」，接着作答填空题组。
- Unit 2 `Vocabulary`：几秒内「已跳过 126 段…」+「本任务正文已浏览」。
- Unit 1 `Reading in detail`：「本任务正文已浏览」，不再报没有可处理内容。
- Unit 2 `Activating subject knowledge`：可能出现「测试题目节点已被页面重新渲染，已重新定位本组题目」，之后正常作答。
- Unit 2 `Viewing and discussing`：口语稿 + TTS 后正常录音上传。
- Unit 2 `Unit test`：单选题若真机仍选不上，会在第 1 题打印「选项 X 点击后未确认选中: optClass=… rowClass=…」后停下——把这行和「答题卡明细：…」整行发回即可定位真实选中样式；若出现「答题卡明细」说明单选生效但答题卡另有原因。
