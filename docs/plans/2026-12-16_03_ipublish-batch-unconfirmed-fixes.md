# 2026-12-16 新版播放器（iPublish）批量处理 7 项未确认与顺带问题排查及修复方案

- **日期**：2026-12-16
- **撰写人**：Gemini（日志排查与方案）→ 交由 Claude 实施、测试、更新 handoff 与重新打包
- **基线排查包**：用户提交的 AI 排查包（程序版本 3.9.20，轮次 `#2 · 16:44 · 批量处理 · Unit 1 等 2 单元（15 项）`，时间 `16:44:12 ~ 17:31:19`，包含 3 份异常诊断报告）
- **详细日志文件**：`dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-16_16-43-00.log`（3563 行；同课程 DOM 对照快照 `_debug\page_score_probe.json`：`新工科大学英语` / `course-v3`）
- **排查范围**：15 项任务中新完成 7、重做完成 1、**未确认 7 项**（对应 6 类不同根因）+ **2 项在已完成任务中暴露的顺带问题**（单题简答误截断、Vocabulary 狂播 126 段 1 秒单词发音音频）

---

## 一、现象总览与时间线

| 任务序号与名称 | 状态 | 详细日志位置与时间线 | 直接症状 | 归类问题 |
| --- | --- | --- | --- | --- |
| `[2/15]` Unit 1 / Unlocking the topic / `Setting the scene`（不计分） | 未确认 | L622–650（`16:44:30 ~ 16:44:35`） | `强制重置章节` 仅 3 秒后输出 `该页不需要作答，跳过音频转写` → `找到 0 个题目容器` → `未确认有可处理内容`（**未触发新版 ipublish 适配**） | **问题 1**（目录跳转未落位即判定旧版播放器） |
| `[3/15]` Unit 1 / Unlocking the topic / `Activating subject knowledge`（计分） | 未确认 | L652–680（`16:44:35 ~ 16:44:40`） | 同上，4 秒内落入旧版播放器 → `找到 0 个题目容器` → `未确认有可处理内容` | **问题 1** |
| `[4/15]` Unit 1 / Viewing through the lens / `Viewing and synthesizing`（低分重做，0 分） | 未确认 | L682–719（`16:44:41 ~ 16:47:14`），**异常报告 #1** | 245.542 秒主视频（`1/7`）已播完，紧接着 `16:46:58 -> 16:47:14`（恰 16 秒）报 `媒体 2/7 (音频)播放失败: Message:`，直接中止整项任务 | **问题 2**（Word bank 单词发音音频参与播放且 15s 超时杀死全任务） |
| `[6/15]` Unit 1 / Reading 2 / `Reading in detail`（不计分） | 未确认 | L842–883（`16:52:54 ~ 16:56:56`） | 已定位范围，提取 5240 字原文并按 220 词/分等待完 **232.9 秒**，随后报 `当前任务没有可处理的题目或视频` | **问题 3**（`_publish_read_task` 排除了 `rich_text_read_group` 阅读材料块） |
| `[9/15]` Unit 2 / Unlocking the topic / `Activating subject knowledge`（计分，测验） | 未确认 | L932–994（`16:59:38 ~ 17:00:10`），**异常报告 #2** | 测验第 1 题单选（附截图 86 KB）答 A 成功；第 2 题附截图仅 **2 KB**，AI 返回 `1.B` 后立即报 `单元测试处理失败: StaleElementReferenceException: stale element not found in the current frame` | **问题 4**（`publish_quiz` 缓存全量题组节点且无失活重绑） |
| `[10/15]` Unit 2 / Viewing through the lens / `Viewing and discussing`（计分，口语录音） | 未确认 | L995–1054（`17:00:10 ~ 17:00:45`），**异常报告 #3** | `oral_personal_state_group`（1 题）：AI 生成 208 词口语稿（耗时 8.5s）+ Edge TTS 合成 mp3（耗时 6s），随即报 `录音失败: Message: stale element reference: stale element not found in the current frame` | **问题 5**（`_publish_answer_group` 录音分支漏掉 AI 后 DOM 重绑） |
| `[15/15]` Unit 2 / `Unit test`（计分，26 题测验） | 未确认 | L2397–3014（`17:20:26 ~ 17:31:17`） | 26 题全流程跑完（**21 道单选 + 4 道填空 + 1 道 820 字翻译**），逐字打完翻译耗时 5 分钟后，答题卡超时：`无法确认测试全部答完，不提交（等待答题卡更新超时；最后识别到已答 5/26，答题卡共计 26 题）` | **问题 6**（21 道单选无选中态校验全未生效，仅 4 填空 + 1 翻译 = 5 题计入答题卡） |
| `[13/15]` Unit 2 / Reading 2 / `Sentence structure`（已完成，93.9 分） | 顺带问题 | L1427–1453（`17:13:26 ~ 17:13:48`） | `short_answer_group` 仅 1 道题，AI 返回 1557 字含 `(1)...(2)...(8)`，程序提醒 `提取后只剩 245 字，明显短于 AI 原始回答 1550 字`，恰好在 `(2)` 处被截断 | **问题 7**（新版流程未调用 `mark_whole_text_answer`，且同行题号正则把 `(2)` 误认作 `2)`） |
| `[14/15]` Unit 2 / `Vocabulary`（已完成，不计分） | 顺带问题 | L1602–2396（`17:17:31 ~ 17:20:26`） | 逐段播放 126 段 0.8~4.98 秒单词发音音频（期间两度卡顿 10 秒），白白耗时 2 分 45 秒 | 并入 **问题 2 + 问题 3** 一并解决 |

> 注：排查包里 `跟读/录音处理: off` 对应 `record_skip.py` 的「不跳过（正常作答）」，因此 `[10/15]` 执行 TTS 与录音本身符合配置，异常仅由 DOM 节点失效引起。另 `[5/15] Synonyms` 重做时 `空1` 首次写回读不一致但第 2 次重试成功提交，且 8 个词因 `_capitalize_sentence_initial_answers` 遇到 `:` / `.` 被首字母大写，此处记录为低优观察项，不扩大本次改动面。

---

## 二、逐项根因与代码位置

### 问题 1：`[2/15]`、`[3/15]` 未等页面离开课程目录即判为旧版播放器

- **代码位置**：
  - `unipus_helper/solver/task_flow.py` `_process_selected_tab`（L973–980）、`read_task_page_score`（L901–910）、`_reopen_task_stuck_on_root_route`（L709–714）
  - `unipus_helper/solver/accumulation.py` `_process_tab_with_accumulation`（L40）
  - `unipus_helper/publish/frame.py` `PublishPlayer.is_publish_page`（L63–83）
- **根因链条**：
  1. `_click_directory_task` 执行 `arguments[0].click()` 后，调用方只做一次盲等的 `self.stop_requested.wait(3)`，再调用 `_wait_auth_redirect_settle()`（仅在 URL 是 `ucontent.unipus.cn/cas-auth/login` 时才等待），**从未确认 `driver.current_url` 已经离开 `course_home_url`（`ucloud.unipus.cn/...` 课程目录页）**。
  2. `Unit 1` 是默认选中单元，目录页重载后（`driver.get(course_home_url)` + `wait(1.0)` + `select_course_unit(..., settle_timeout=0)`）点击任务后，若点击被 SPA 水合吞掉或跳转耗时略超 3 秒，第 3 秒时页面仍停在 `ucloud.unipus.cn` 目录页（或过渡路由）。
  3. 此时进入 `_process_tab_with_accumulation`（非低分重做任务不走 `_wait_completed_task_redo_entry` 的 8 秒轮询），`PublishPlayer.is_publish_page()` 单次快照检测既无 `ucontent.unipus.cn` + `publishpc_default` 又无 ipublish iframe，立即返回 `False`。
  4. 程序随即将**课程目录页**当成旧版播放器作答页：`_preprocess_audio_if_needed` 打印 `该页不需要作答，跳过音频转写`，`QuestionParser` 在目录页上自然只找到 0 个题目容器，最终报 `未确认有可处理内容`（而 `[4/15]` 之所以没中招，只是因为它是低分重做任务，触发了 8 秒轮询等待）。

---

### 问题 2：`[4/15]` Word bank 单词发音音频 15 秒加载超时中止整项任务 + `[14/15]` 狂播 126 段词表音频

- **代码位置**：
  - `unipus_helper/solver/publish_flow.py` `_publish_play_task_media`（L203–261）、`_publish_task_fill_media`（L848–866）
- **根因链条**：
  1. 对照同课程快照 `_debug/page_score_probe.json`（L32），`Unit 1 · Viewing and synthesizing` 包含 **1 段 245.5 秒主视频 + 6 个 Word bank 单词**（`artificial intelligence`、`simulation`、`quantum computer`、`converge`、`silo`、`automation`），恰好对应日志里的 **`媒体 1/7 (视频)` + `2/7~7/7 (音频)`**；`Unit 2 · Vocabulary` 则有 **126 段 0.8~4.98 秒词表发音音频**。
  2. 2026-12-15 提交 `c684286` 只在 `_publish_task_fill_media`（听力材料筛选阶段）排除了 `<= 10s` 的短音频，**`_publish_play_task_media`（播放阶段）仍把所有 `insert-audio` 逐个滚动并播放**。
  3. 日志显示 `16:46:58` 主视频播完，`16:47:14`（恰 16 秒后）报 `媒体 2/7 (音频)播放失败: Message:`——因 `media_label` 尚未拼上 `，来源标识 xxx`，确凿发生在 L223（等 `<audio>` 出现）或 L226（`WebDriverWait(15)` 等 `Number.isFinite(audio.duration) && audio.duration`）的 `TimeoutException`（`str(TimeoutException()) == "Message:"`）。同场日志 `Vocabulary` 媒体 3/126 与 55/126 也出现过长达 10 秒的元数据加载停顿，印证词表短音频 CDN 偶发慢/挂起；而等待循环既不唤醒 `preload="none"`（未调 `load()`），也不在等待期内检查 `audio.error`，超时后 L254 直接 `return None`，把已播完 245 秒主视频的整个任务直接判失败！
  4. **关键耦合护栏**：`_publish_task_fill_media`（L864–865）规定「`durations.get(wrapper.id) is None`（未知时长）仍按候选听力材料算」（由 `tests/test_publish_transcript_fill.py::test_unknown_duration_media_still_counts_as_ambiguous` 锁定）。因此，**凡被明确识别为词表/Word bank 发音而跳过播放的 `insert-audio`，必须同步记录 `self._publish_media_durations[wrapper.id] = 0.0`**，否则下游填空题组会报「同一任务内有多个候选媒体」。

---

### 问题 3：`[6/15]` `Reading in detail` 读完 5240 字原文仍被判「没有可处理的题目或视频」

- **代码位置**：
  - `unipus_helper/solver/publish_flow.py` `_process_publish_content`（L173–178）、`_publish_read_task`（L180–199）、`_publish_process_next_group`（L396–407）
  - `unipus_helper/publish/parser.py` `GROUP_KINDS`（L33：`'rich_text_read_group': 'skip'`）
- **根因链条**：
  1. `Reading in detail` 的整篇阅读正文位于 `[data-ipublish-question-group-type="rich_text_read_group"]` 容器内。
  2. `_publish_read_task()` 只查 `.editor-content > [data-lexical-node-type="base-paragraph"], .editor-content > [data-lexical-node-type="highlight-block"]`，且 L193 显式跳过所有位于 `[data-ipublish-question-group-type]` 内的节点，因此返回 `reading = 0`。
  3. 后续 `_publish_process_next_group()` 虽然通过 `parser.collect_passages(groups)` 提取到了 5240 字原文并完整执行了 232.9 秒阅读节奏等待，但 `rich_text_read_group` 归类为 `kind='skip'`，`handled` 保持为 `0`。
  4. 末尾 L174 判断 `if not videos and not reading:` 为真，错误打印 `当前任务没有可处理的题目或视频` 并返回 `False`。
  5. **连带注意**：`[14/15] Vocabulary` 此前也是 `reading == 0`（日志 L2377→L2395 仅隔 1 秒，没走 3 秒段落等待），纯粹靠 `videos == 126` 才通过 `not videos and not reading`。一旦问题 2 跳过词表发音音频，`videos` 会变为 `0`，若 `_publish_read_task` 不识别词表/非空阅读块，`Vocabulary` 也会同样误判失败。

---

### 问题 4：`[9/15]` 单元测试（`publish_quiz.py`）第 2 题缓存 DOM 失活引发 `StaleElementReferenceException`

- **代码位置**：
  - `unipus_helper/solver/publish_quiz.py` `_publish_process_quiz`（L309–370）
  - `unipus_helper/publish/executor.py` `_fill_single_choice`（L41–42）
  - `unipus_helper/solver/media.py` `_capture_question_area`（L120–183）
- **根因链条**：
  1. `_publish_process_quiz` 在 L309–350 预扫时一次性解析并缓存了全部题组的 `state['element']` 及每道 `Question` 内的 `element` / `options[*].element` / `inputs`。
  2. 第 1 题作答后（点击选项或 `_capture_question_area` 的 `Emulation.setDeviceMetricsOverride` / `clearDeviceMetricsOverride` 改变视口尺寸触发 React 响应式重渲染），第 2 题已缓存的节点失效（第 2 题截图仅 `2 KB` 即为征兆）。
  3. AI 在 `17:00:10` 返回 `1.B` 后，代码未重绑 DOM 就直接调用 `_execute_publish_question` → `PublishAnswerExecutor._fill_single_choice` L42：
     `q.element.find_elements(By.CSS_SELECTOR, '[data-ipublish-question-type="evaluation"]')`
     此处直接抛出 `StaleElementReferenceException: stale element not found in the current frame`，被 `_publish_process_quiz` L383 捕获并终止整个单元测试。

---

### 问题 5：`[10/15]` 口语录音题组（`oral_personal_state_group`）在 AI + TTS 耗时 15 秒后缓存节点失活

- **代码位置**：
  - `unipus_helper/solver/publish_flow.py` `_publish_answer_group`（L525–559 录音分支 vs L597–606 非录音分支）
  - `unipus_helper/publish/executor.py` `_answer_record`（L88–112）
- **根因链条**：
  1. `_publish_answer_group` 的非录音分支（L597–606）已具备 `_publish_rebind_ai_group(key, group_type, questions)`，专门应对「等待 AI 回答 + 截图改变视口期间，iPublish iframe / React 替换原题组 DOM」的问题（见 `test_publish_quiz.py::test_publish_rebinds_replaced_fill_group_after_ai_without_requesting_again`）。
  2. 但**录音分支（L525–559）完全没有重绑逻辑**：`17:00:28` 解析出 `question.element` 后，经历截图视口切换 + 8.5 秒 AI 生成口语稿 + 6 秒 Edge TTS 合成（共 15 秒），在 `17:00:45` 执行 `PublishAnswerExecutor._answer_record` L103 `self.driver.execute_script(..., q.element)` 时，旧 `q.element` 已脱离当前 frame，直接抛出 `StaleElementReferenceException`（日志：`录音失败: Message: stale element reference: stale element not found in the current frame`）。

---

### 问题 6：`[15/15]` `Unit 2 · Unit test` 26 题全跑完仅识别已答 `5/26`（21 道单选无选中校验全部静默失效）

- **代码位置**：
  - `unipus_helper/publish/parser.py` `_choice_options`（L412–439）
  - `unipus_helper/publish/executor.py` `_fill_single_choice`（L41–54）
  - `unipus_helper/executor/choice.py` `_fill_single_choice`（L20–49）
  - `unipus_helper/web_helper.py` `safe_click`（L280–295）
  - `unipus_helper/solver/publish_quiz.py` `_publish_wait_quiz_progress`（L73–99）
- **核心证据（精确数字吻合）**：
  - `Unit 2 · Unit test` 26 题构成：Q1–Q8 单选（8 题）+ **Q9–Q12 填空（4 题）** + Q13–Q20 单选（8 题）+ Q21–Q25 阅读单选（5 题）+ **Q26 翻译（1 题）**。
  - **带回读校验的键盘输入题恰好 = `4 + 1 = 5` 题**；**不带任何点击后校验的单选题恰好 = `8 + 8 + 5 = 21` 题**。
  - 答题卡最终识别为 **`已答 5/26，答题卡共计 26 题`**——说明 5 道输入题 100% 生效，而 21 道单选题 **0/21 生效**！
- **根因链条**：
  1. `PublishQuestionParser._choice_options` 把 `Option.element` 设为行内的字母节点 `letter_element`（`[class*="strongItem"]`），而非整行 `[class*="strongListView"]` 或 `<input>`/`<label>`。
  2. `PublishAnswerExecutor._fill_single_choice` 仅对 `evaluation` 题型做点击后 `aria-checked="true"` 校验；对普通单选题直接调用 `super()._fill_single_choice` → `WebDriverHelper.safe_click(self.driver, opt.element)`。
  3. `safe_click` 用 `scrollIntoView({block:'center', behavior:'smooth'})`（在最小化窗口或长测试页 0.3s 未必滚到位）并点 `letter_element`（若点击事件绑定在 `strongListView` 行容器 / radio / label，或 `strongItem` 未触发 React 选中、或最小化状态下点击未落到控件），**只要 `click()` 不抛异常就盲目返回 `True`，从不核对选项 CSS/ARIA 是否变为选中态**！
  4. 因此程序在第 1 题就未选中却毫不知情，继续消耗 10 分钟跑完剩下 25 题（含 5 分钟逐字打完 820 字翻译），直到最后 `_publish_wait_quiz_progress` 读到 `5/26` 才失败；且 `_publish_wait_quiz_progress` 超时时没有打印答题卡已答/未答题号诊断。

---

### 问题 7（顺带，P1）：`[13/15]` 新版单题简答被正文里的 `(2)` 误截断（1550 字 → 245 字）

- **代码位置**：
  - `unipus_helper/answer_executor.py` `mark_whole_text_answer`（L26–36）、`_extract_answer_by_number`（L108–130）
  - `unipus_helper/solver/publish_flow.py` `_publish_answer_group`（L597–613）、`_publish_prepare_answers`（L1078–1099）
  - `unipus_helper/solver/publish_quiz.py` `_publish_process_quiz`（L364–369）
- **根因链条**：
  1. `mark_whole_text_answer(questions)` 目前只在旧版 `solver/page_flow.py`（L388、L547）调用，新版 `publish_flow.py` 与 `publish_quiz.py` **从未调用**。因此 1 道题的 `short_answer_group` / `writing_group` / `translation_group` 的 `question.whole_text_answer` 恒为 `False`，强行走 `_extract_answer_by_number(answer, 1)` 切分。
  2. `AnswerExecutor._extract_answer_by_number` L116 的同行下一题号正则 `inline_next = rf'|\s*(?<![$\w]){label}?{next_number}'` 未排除开括号 `( / （ / [ / 【`，当单行长答案包含 `(1) ...; (2) ...` 时，`(` 不属于 `\w`，`2)` 命中 `NUMBER_SEPARATOR_PATTERN`，直接在 `(2)` 前截断！

---

## 三、详细修复方案

### 修复 1：目录点击后确认离开课程目录再判定播放器（解决问题 1）

**修改文件**：`unipus_helper/solver/task_flow.py`

1. 新增模块级纯函数 `_is_course_directory_url(url: str, course_home_url: str = '') -> bool`：
   - 仅当 `url` 是非空 `str` 时生效（保护单测里的 `MagicMock`）：若 `course_home_url` 非空且两者的 `(hostname, path.rstrip('/'))` 相同（且 host 为 `ucloud.unipus.cn` 或完全等于 `course_home_url`），返回 `True`。
2. 在 `TaskFlowMixin` 新增辅助方法 `_wait_for_task_page_entered(self, tab, tab_name, course_home_url, *, wait_seconds: float = 6.0, retry_wait_seconds: float = 8.0) -> str`（返回 `'entered'` / `'stopped'` / `'auth_failed'` / `'skipped'` / `'error'`）：
   - 先轮询最多 `wait_seconds`（0.5s 间隔，用 `self.stop_requested.wait`）：
     - 若 `_is_currently_on_sso(self)` 为 `True` → 立即返回 `'entered'`（交由原有 SSO 恢复分支处理）。
     - 若 `_is_publish_page()` 为 `True` → 立即返回 `'entered'`。
     - 若 `current_url` 已不再满足 `_is_course_directory_url(cur, course_home_url)`（且非 `about:blank` / 空串）→ 执行 `AISolver._wait_auth_redirect_settle(self)` 后再短暂确认非过渡页，返回 `'entered'`。
   - 若 `wait_seconds` 到期后**仍停留在课程目录页**（`_is_course_directory_url` 仍为 `True`）：
     - 打印 `点击任务后页面仍停留在课程目录，重新点击一次…`，重新调用 `AISolver._click_directory_task(self, tab, tab_name, course_home_url)` 一次；若返回非 `'clicked'` 直接透传。
     - 再次轮询最多 `retry_wait_seconds` 等待离开目录页（或命中 SSO / publish）。
   - 若重点击后仍未离开课程目录页：
     - 打印并 `logger.warning` 记录 `未能离开课程目录进入任务页（url=...），保留任务为未完成`，返回 `'error'`，**绝不落入旧版播放器对目录页解析 0 题**！
3. 在 `_process_selected_tab`（L973–980）、`read_task_page_score`（L901–910）、`_reopen_task_stuck_on_root_route`（L709–714）接入：
   - 保留原点击后的首段短等待（或让 `_wait_for_task_page_entered` 先 `wait(1.0)` 再轮询，既比固定死等 3 秒更快响应已跳转的页面，又能兜住慢跳转与首击吞点击）。
   - **体量注意**：`task_flow.py` 当前 1068 行（预算 1168），本次约 +45 行，在预算内。

---

### 修复 2：词表/Word bank 发音音频识别跳过 + 真实音频加载诊断与防假死（解决问题 2）

**修改文件**：`unipus_helper/solver/publish_flow.py`

1. 在 `_publish_play_task_media` 中，将首条 JS（原 L212 `return !!arguments[0].closest("[data-ipublish-question-group-type]")`）增强为一次返回对象（**兼容现有单测**：若 JS 返回 `None` / `False` / `bool`，按原语义解释，**不增加额外 `execute_script` 调用次数**！）：
   - 返回 `{inGroup, group, pronunciation}`（若 `inGroup` 为真，Python 侧仍只在 `not group_submitted(group)` 时跳过，保持行为一致）。
   - `pronunciation` 仅对 `data-lexical-node-type="insert-audio"` 判定，满足以下任一**高置信度词表特征**时为 `true`：
     - 当前任务标题（`scope.title`）为 `Vocabulary`（词边界匹配，不误伤 Listening）；或
     - 该 `insert-audio` 所在块/行（最近的段落、列表项、`tr` 或词表块）不含「listen to / audio / recording / passage / dialogue」等听力指示词，且满足以下之一：
       - 其前面最近的块级标题/标签为 `Word bank` / `New words` / `Vocabulary` / `Glossary`（同一任务范围内、中间无题组隔断）；或
       - 所在行/段落文本较短（≤ 260 字）且包含音标（`/[^/\n]{2,30}/`）或词性释义标记（`\b(?:n|v|vt|vi|adj|adv|prep|conj|phr)\.`）加中文释义。
2. 当 `pronunciation` 为 `True` 时：
   - **跳过播放**；
   - 写入 `self._publish_media_durations[wrapper.id] = 0.0`（确保下游 `_publish_task_fill_media` 按 `<= 10s` 排除，绝不触发「多个候选媒体」误报）；
   - 累加 `skipped_pronunciation += 1`，循环结束时若 `skipped_pronunciation > 0` 汇总打印一行：`已跳过 {skipped_pronunciation} 段词表/单词发音音频`。
3. 对真正需要播放的媒体（主视频、真实听力音频）：
   - Call 3 JS（播放脚本）增加唤醒与静音防拒：`if (m.readyState === 0 && m.networkState === 0) m.load(); m.muted = true; m.playbackRate = 2; const p = m.play(); if (p && p.catch) p.catch(() => {});`（仍为 1 次 `execute_script`）。
   - Call 4 JS（等 duration）：若 `m.error` 已置位，立即返回 `-1` 跳出 15 秒死等；Python 侧识别 `< 0` 后直接走错误分支并打印 `播放器报告错误 (code=...)`。
   - 异常处理分阶段记录 `stage`（`查找媒体标签` / `等待媒体时长` / `播放过程`），捕获 `TimeoutException` 时额外只读采集 `readyState`、`networkState`、`error.code`、`src` 域名与 `wrapper` 前 30 字摘要，**杜绝 `播放失败: Message:` 空报错**。
   - **降级兜底**：若 `tag == 'audio'` 在 `查找媒体标签` 或 `等待媒体时长` 超时，且同任务内已经成功播放过至少 1 段主视频（`played_videos > 0`），并且该 `wrapper` 附近可见文本符合词表项或短单词形态，则记 `self._publish_media_durations[wrapper.id] = 0.0`、打印提醒并 `continue`，不再因单条词表音频 CDN 超时杀死整个视频作答任务。

---

### 修复 3：`_publish_read_task` 纳入 `rich_text_read_group` 与词表正文浏览（解决问题 3）

**修改文件**：`unipus_helper/solver/publish_flow.py`

1. 扩展 `_publish_read_task()`：
   - 除原有 `.editor-content > [data-lexical-node-type="base-paragraph"], .editor-content > [data-lexical-node-type="highlight-block"]` 外，同时纳入：
     - `[data-ipublish-question-group-type="rich_text_read_group"]`（阅读材料块本身，不再被 L193 排除；且内部若包含多个段落，按块滚动一次并停留 3 秒即可，避免与 `add_passage_if_new` 的阅读节奏叠加太久）；
     - 任务范围内非空的正文表格/列表节点（如 `.editor-content > table, .editor-content > ul, .editor-content > ol, .editor-content > [data-lexical-node-type="table"]` 等不在作答题组内的内容块）。
   - 保留对**作答题组**（`[data-ipublish-question-group-type]:not([data-ipublish-question-group-type="rich_text_read_group"])`）的排除，确保绝不把普通题组当作纯阅读正文放行。
2. 联动问题 2：在 `_publish_play_task_media` 跳过词表发音音频时（例如 `Unit 2 · Vocabulary`），若页面本身全是词表音频而无 `base-paragraph`，也可将 `skipped_pronunciation > 0` 记录为已浏览词表（如 `self._publish_browsed_pronunciation = skipped_pronunciation`），在 `_process_publish_content` L174 处按 `if not videos and not reading and not browsed_pronunciation:` 判定，保证 `Vocabulary` 既秒过不浪费 3 分钟，又能正常输出 `本任务正文已浏览` 并标记完成！

---

### 修复 4：`publish_quiz.py` 题组失活检测与按原答案重绑重试（解决问题 4）

**修改文件**：`unipus_helper/solver/publish_quiz.py`

1. 为预扫阶段 `parsed` 里的每项补充稳定的定位指纹 `locator`：
   - `group_type`、`playable_index`（在所有可作答题组中的序号）、`group_key`（若是合法非空字符串）以及 `question_ids`（各题 `data-question-id` 列表，若能读到）。
2. 新增独立辅助方法（避免撑爆 `_publish_process_quiz` 的 187 行函数预算！）：
   - `_publish_quiz_elements_connected(self, group, questions) -> bool`：通过一次 `execute_script("return arguments.every(el => !!el && el.isConnected);", ...)` 检查；**仅当明确返回 `False`（或抛出 `StaleElementReferenceException`）时判定失活**（单测中 `MagicMock` 返回 truthy 视为存活，不干扰任何旧测试）。
   - `_publish_rebind_quiz_group(self, locator, expected_questions)`：在当前测试 iframe 内重新调用 `self.publish_parser.collect_groups()`，按 `question_ids 精确匹配 → group_key 唯一匹配 → (type, playable_index)` 定位新 `group`，调用 `parse_group(new_group, group_type, 1)`，校验题目数量、题型、题干、选项字母与空位数一致（与 `_publish_rebind_ai_group` 同等安全级别，防止串题）后返回 `(new_group, new_questions)`。
3. 在 `_publish_process_quiz` 的作答循环（L353–370）接入两道保护：
   - **问 AI 前**：若 `_publish_quiz_elements_connected(group, questions)` 为 `False`，先重绑再取 `direction`、截图和问 AI（彻底根除失活节点截出 2 KB 空白图的问题）。
   - **执行填答时**：若 `_execute_publish_question` 抛出 `StaleElementReferenceException`（或执行前节点已失活），先调用 `_publish_rebind_quiz_group` 重绑出新 `questions`，再用**同一份 AI 答案**重试当前题（最多重绑 1 次，不重问 AI）；剩余同组题目同步切换到新 `questions`。

---

### 修复 5：`publish_flow.py` 录音分支在 AI + TTS 后重绑 DOM（解决问题 5）

**修改文件**：`unipus_helper/solver/publish_flow.py`、`unipus_helper/publish/executor.py`

1. 在 `PublishFlowMixin` 新增小辅助方法 `_publish_rebind_record_question(self, key: str, group_type: str, questions: List[Question], index: int)`（保持 `_publish_answer_group` 在 242 行函数预算内）：
   - 当 `getattr(self, '_publish_scope', None) is not None` 时，复用 `_publish_rebind_ai_group(key, group_type, questions)`（或确认 `PublishFrameContext` 处于内容 iframe 后重查同 `key` 题组并按 `data-question-id` / 索引找到对应新 `question`）；
   - 重绑后重新调用 `_publish_select_record_question(group, question)` 确保当前口语小题处于可见激活态。
2. 在 `_publish_answer_group` 录音分支（L533–559）：
   - 在 `ai_client.ask(...)` 返回之后、调用 `_execute_publish_question` 之前，若 `scoped` 为真（或检测到 `question.element` 已失活），调用 `_publish_rebind_record_question` 刷新 `group` 与 `question`。
   - 在 `PublishAnswerExecutor._answer_record`（L88–158）中：
     - 把 `prep` 读取（L103）与 `TTS` 合成（L98）顺序注意保持，并在 L103 之后若捕获 `StaleElementReferenceException`，可把异常明确透传或打上 `self.last_record_stale = True` 让 `_publish_answer_group` 仅重绑并重试一次（复用已合成音频或仅重执行录音，不重问 AI）——最简洁做法是：**AI 后先重绑一次**，且在 `PublishAnswerExecutor._answer_record` 中把 TTS 合成移到最前面（合成耗时 6s，完成后再校验 `q.element`；或者 `_answer_record` 捕获 `StaleElementReferenceException` 时不吞成普通 `return False`，或由上层在重绑后允许重试 1 次）。建议：
       - **第一步（主修复）**：`publish_flow.py` 录音分支在 `ai_client.ask(...)` 之后立刻重绑 `group, question` 并校验 `_publish_select_record_question`。
       - **第二步（双保险）**：`PublishAnswerExecutor._answer_record` L150 捕获 `StaleElementReferenceException` 时，若还未开始录音（`not started`），在 `self._last_record_stale = True` 后返回 `False`，由 `_publish_answer_group` 见状重绑一次再重试 `_execute_publish_question`（此时 TTS 有内存/临时缓存或最多重合成一次，仍不重问 AI）。注意确保 `finally` 中 `started` 为 `False` 时不会再碰已失活的 `q.element`。

---

### 修复 6：新版单选题点击后强制校验选中态 + 多级点击兜底 + 答题卡超时逐题诊断（解决问题 6）

**修改文件**：`unipus_helper/publish/executor.py`、`unipus_helper/solver/publish_quiz.py`

1. 在 `PublishAnswerExecutor` 新增 `_publish_choice_state(self, option_element)` 与 `_click_publish_choice_option(self, opt: Option) -> bool`：
   - **选中态判定（只读，绝不伪造样式）**：通过单次 JS 检查 `opt.element` 及其最近的选项行容器 `row = opt.element.closest('[class*="strongListView"], [role="radio"], label')`：
     - `aria-checked === 'true'`，或
     - 行内 `input[type="radio"]:checked` / `input[type="checkbox"]:checked`，或
     - 将 `opt.element.className + ' ' + (row ? row.className : '')` 交给 Python 侧现有的 `_is_selected_css_classes(classes, include_sele_token=True, include_active=True, include_select_token=True)`（或同时检查点击前后的 `className` 变化与 `sele`/`select`/`active`/`checked` 命中）！
     - **保护单测兼容**：若 `execute_script` 返回非 `dict`（如单测 mock），不误判失败，沿用安全退化。
   - **分级点击与校验（替换盲点 `safe_click`）**：
     - 先用 `scrollIntoView({block: 'center', inline: 'nearest', behavior: 'auto'})`（即时滚动，不再用 `behavior: 'smooth'` 赌 0.3s 动画！）。
     - 若目标选项本已选中 → 直接返回 `True`。
     - **第 1 级**：点 `opt.element`（原 `strongItem`）→ 等 0.15s 校验选中态。
     - **第 2 级**（未选中时）：点整行容器 `row`（`closest('[class*="strongListView"]')`）或行内 `input[type="radio"]` / `label` / `.editor-content` → 等 0.15s 校验选中态。
     - **第 3 级**（仍未选中时）：包在 `window_guard.allow_interaction(self.driver)` 中（应对 Windows 最小化窗口 Chrome 不派发鼠标命中测试的问题），依次尝试 `ActionChains(driver).move_to_element(target).pause(0.1).click().perform()` 与 `_js_mouse_click(target)`（派发 `pointerdown/mousedown/pointerup/mouseup/click` 到 `opt.element` 与 `row`）→ 等 0.2s 校验选中态。
     - **仍未选中**：打印 1 行紧凑 DOM 诊断（`选项 {letter} 点击后未确认选中: optClass=... rowClass=... aria=... hasRadio=...`）并**立即返回 `False`**！这样若未来页面再次改版，在第 1 题就会立刻停下并吐出完整现场，绝不再白跑 10 分钟 26 题！
2. 在 `PublishAnswerExecutor._fill_single_choice`（L41–54）中：
   - `evaluation` 保持原逻辑不变；
   - 非 `evaluation` 的 iPublish 单选题：解析出 `answer_letter` 并找到目标 `opt` 后（保留日志 `寻找选项` / `可用选项` / `点击选项`），改由 `_click_publish_choice_option(opt)` 执行并校验，不再直接走无校验的 `super()._fill_single_choice`。
   - 同步检查 `_fill_multiple_choice`：新版多选题若也是 `strongListView`，可选复用同一点击校验辅助方法。
3. 在 `PublishQuizMixin._publish_wait_quiz_progress`（`publish_quiz.py:73-99`）**仅在超时失败时**调用新增只读方法 `_publish_quiz_answer_sheet_diag()`：
   - 通过 `execute_script`（**不要调用 `driver.find_element`**，以免影响 `test_publish_quiz.py` 的 `find_element` mock 序列！）扫描右侧答题卡题号节点（如包含纯数字 `1..N` 的按钮/圆点，区分带选中/已答样式与未答样式），拼出一行简明诊断（如 `答题卡明细：已答 5 题 [9,10,11,12,26]，未答 21 题 [1-8,13-25]`），追加进超时提示并写入 `logger.warning`。

---

### 修复 7（顺带，P1）：新版单题文本不按题号截断 + 同行题号排除开括号（解决问题 7）

**修改文件**：`unipus_helper/solver/publish_flow.py`、`unipus_helper/solver/publish_quiz.py`、`unipus_helper/answer_executor.py`

1. `unipus_helper/solver/publish_flow.py`：
   - 导入 `mark_whole_text_answer`（`from unipus_helper.answer_executor import AnswerExecutor, mark_whole_text_answer`）。
   - 在 `_publish_answer_group` 官方答案分支（L571 前）与 AI 分支（**在 `_publish_rebind_ai_group` 之后**、L607 循环之前！）均调用 `mark_whole_text_answer(questions)`（注意：必须在 `_publish_rebind_ai_group` 之后调用，因为重绑返回的是全新的 `Question` 实例！）。
2. `unipus_helper/solver/publish_quiz.py`：
   - 导入 `mark_whole_text_answer`，在 `_publish_process_quiz` 执行循环（L364 之前，以及若发生重绑之后）对当前题组的 `questions` 调用 `mark_whole_text_answer(questions)`。
3. `unipus_helper/answer_executor.py`：
   - `_extract_answer_by_number` L116 将 `(?<![$\w])` 收紧为 `(?<![$\w(（\[【])`，防止单行回答中的 `(2)` / `（2）` / `[2]` 被误当作同行下一题号 `2)` / `2]` 截断正文。

---

## 四、现有单测避坑清单（Claude 实施前必看）

1. **`tests/test_task_safety.py:920-987`（`_publish_play_task_media` 两项单测）**：
   - `driver.execute_script.side_effect` 严格硬编码了每段媒体 **6 次调用**的返回值序列（`[None, None, None, duration, {'ended': ..., 'error': ...}, None]`），且第 2 项测试用 `insert-audio` + `duration=1.0` 断言返回 `None` 与 `播放失败，播放器报告错误`。
   - **避坑**：绝不在 `_publish_play_task_media` 正常路径新增额外的 `execute_script` 调用！必须把 `inGroup` 与 `pronunciation` 探测合并进第 1 次 `execute_script`（收到 `None`/`False` 时视作非题组、非词表发音，后续调用次数与原 6 次完全一致）；且不要按 `duration <= 10` 无条件跳过未标记 `pronunciation` 的单段 `insert-audio`。
2. **`tests/test_publish_transcript_fill.py:153-164`（`test_unknown_duration_media_still_counts_as_ambiguous`）**：
   - 明确要求 `self._publish_media_durations` 中缺失的（未知时长）第二个媒体仍算歧义候选并拦下。
   - **避坑**：跳过词表发音音频时**必须**写入 `self._publish_media_durations[wrapper.id] = 0.0`；绝不能放宽 `_publish_task_fill_media` 对 `durations.get(id) is None` 的保守判定。
3. **`tests/test_redo_controls.py:370-416`、`tests/test_sso_relogin.py:300-358`、`tests/test_rescore.py:185-295`**：
   - 这些测试中 `driver.current_url` 可能是 `MagicMock`（非 `str`）或直接被 `fake_click` 改成目标 URL，且 `stop_requested.wait` 被 mock 为返回 `False`。
   - **避坑**：`_is_course_directory_url(cur, course_home_url)` 必须要求 `isinstance(cur, str) and bool(cur)`，遇到 `MagicMock` 返回 `False`（直接放行，不空转重试 `_click_directory_task`）。
4. **`tests/test_publish_quiz.py:426-665`（`test_mixed_quiz_passages_scoping_and_submission`）**：
   - `solver.publish_parser` 是 `MagicMock(spec=PublishQuestionParser)`，未配置 `group_key`（每组返回相同 mock）；`driver.find_element` 绑定了定长 `iter(body_texts)`。
   - **避坑**：测验题组重绑只在检测到 `isConnected is False` 或捕获 `StaleElementReferenceException` 时触发（不要在所有正常题上无条件重绑）；`_publish_quiz_answer_sheet_diag` 只在超时失败时用 `execute_script` 采集，严禁调用 `driver.find_element`。
5. **`tests/test_solver_wiring.py` 与 `tests/test_executor_mixins.py`**：
   - `task_flow.py`、`publish_flow.py`、`publish_quiz.py`、`publish/executor.py` 已有 `AISolver = None` 占位并在 `solver.py` 末尾统一赋值；不要新增顶层循环导入；若新增纯逻辑方法给 `solver_stub()` 驱动的测试调用，记得视需要登记 `REAL_METHODS` 或按 `AISolver._xxx(self, ...)` 调用。
6. **`tests/test_code_size_budget.py`（`scripts/size_budget.json`）**：
   - 关注 4 个已登记超标项的余量：
     - `unipus_helper/solver/task_flow.py`（1068 / 1168，余 100 行）
     - `unipus_helper/solver/publish_flow.py`（1251 / 1333，余 82 行）与 `_publish_answer_group`（213 / 242，余 29 行）
     - `unipus_helper/solver/publish_quiz.py::_publish_process_quiz`（157 / 187，余 30 行）
     - `unipus_helper/publish/executor.py`（1009 / 1109，余 100 行）
   - 把新逻辑拆成短小辅助方法，尽量全部留在现有预算内；如确有单项超预算，按 `AGENTS.md` 同提交登记并说明原因。

---

## 五、建议新增的回归测试用例

1. **目录页未离开防护（`tests/test_sso_relogin.py` 或新测试类）**：
   - 点击任务后前 2 次轮询仍在 `ucloud.unipus.cn` 目录页、第 3 次跳到 `ucontent.unipus.cn/_ipublishpc_default/...` → 正常等待进入新版流程，不掉入旧版解析。
   - 点击任务后一直停留在目录页 → 仅重新点击目录 1 次；重点击后跳到新版页则恢复成功；仍停留在目录页则返回 `'error'` 且绝不调用 `_process_tab_with_accumulation`。
2. **Word bank / Vocabulary 发音音频跳过与超时诊断（`tests/test_publish_transcript_fill.py` / `tests/test_task_safety.py`）**：
   - 1 段主视频 + 多段 `Word bank` `insert-audio`：跳过发音播放、写入 `_publish_media_durations[id] = 0.0`，随后 `_publish_task_fill_media` 唯一匹配主视频并正常提交。
   - `Vocabulary` 跳过全部词表发音后，`_process_publish_content` 仍确认 `本任务正文已浏览` 并返回 `True`。
   - 真实音频 `TimeoutException` 报错包含阶段与播放器状态诊断，不再输出空 `Message:`。
3. **`Reading in detail`（`rich_text_read_group`）纯阅读任务确认（`tests/test_publish_scope_diag.py` 或 `tests/test_publish_quiz.py`）**：
   - 仅含 `rich_text_read_group` 且无普通 `base-paragraph` 的任务：`_publish_read_task` 返回 `>= 1`，`_process_publish_content` 输出 `本任务正文已浏览` 并返回 `True`；含普通作答题组但不含阅读块时仍不被误放行。
4. **`publish_quiz` 节点失活重绑（`tests/test_publish_quiz.py`）**：
   - 模拟第 2 题在 AI 返回 `1.B` 后 `_execute_publish_question` 首次抛出 `StaleElementReferenceException` → 重绑出新题组与新 `Question`、用原答案重试成功且 `ai_client.ask` 仅调用 1 次（不重问 AI）。
   - 模拟问 AI 前第 2 题已 `isConnected=False` → 问 AI 前即重绑，截图与执行均用新元素。
5. **`publish_flow` 录音分支 AI 后重绑（`tests/test_publish_quiz.py`）**：
   - `oral_personal_state_group` 在 `ai_client.ask` 后原 `group` / `question` 失效 → 重绑后把新 `question` 传给 `_execute_publish_question` 成功提交，且 `ai_client.ask` 只调用 1 次。
6. **新版单选题选中态校验与降级点击（`tests/test_publish_quiz.py` + 无头 Chrome DOM 夹具）**：
   - 夹具 A（`strongItem` 无点击监听、只有外层 `strongListView` 监听并添加 `strongItem_seleActive__abc`）：第 1 级点 `strongItem` 未选中 → 自动降级点 `strongListView` 后选中态生效并返回 `True`。
   - 夹具 B（点击任何节点均不更新选中态）：打印 DOM 诊断并返回 `False`，不静默放行。
   - 答题卡超时测试：超时输出包含答题卡已答/未答诊断，且不增加 `find_element` 调用。
7. **新版单题简答防截断（`tests/test_answer_parsing_and_config.py` + `tests/test_publish_quiz.py`）**：
   - `_extract_answer_by_number("简答题: 1.Intro (1) a; (2) b; (3) c.", 1)` 返回完整 100% 正文，不在 `(2)` 截断。
   - `short_answer_group`（1 题 1 框）经过 `_publish_answer_group`（含 `_publish_rebind_ai_group`）写入完整答案，不触发截断提醒。

---

## 六、验证与交付清单（供 Claude 执行）

1. **检查工作区**：动手前先确认现有未提交改动（`writing_rules.py` / `prompt_builder.py` / `reading_context.py` / `test_writing_requirements.py` / `docs/handoff/2026-12-16_03_writing-icorrect-quality-tuning.md` 等），严禁覆盖或回退。
2. **定向单测 + 反证**：
   - `.venv\Scripts\python.exe -m unittest tests.test_publish_quiz tests.test_publish_transcript_fill tests.test_publish_scope_diag tests.test_task_safety tests.test_sso_relogin tests.test_redo_controls tests.test_answer_parsing_and_config tests.test_solver_wiring tests.test_executor_mixins tests.test_code_size_budget`
   - 设 `UNIPUS_TEST_CHROMEDRIVER` 跑无头 Chrome 用例并做反证验证。
3. **全量单测**：设置 `UNIPUS_TEST_CHROMEDRIVER` 后运行 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`，确认全部通过（含 `test_code_size_budget`、LF 换行检查）。
4. **更新文档**：新增 `docs/handoff/2026-12-16_04_<主题>.md` 并同步更新 `docs/handoff/README.md` 与 `docs/CODEBASE_GUIDE.md`（若新增关键流程边界）。
5. **重新打包**：保留 `dist\UnipusAI-Helper-Redo-FastStartup\config.json` 与 `logs\`，执行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 并通过 `--smoke-test`。
6. **真机复测重点（交付给用户后观察）**：
   - 重跑本轮残留的 7 项未确认任务：
     - Unit 1 `Setting the scene` / `Activating subject knowledge`：不再落入旧版播放器报 0 题；
     - Unit 1 `Viewing and synthesizing`：播完主视频后跳过 6 段 Word bank 发音音频并直接作答填空题组；
     - Unit 1 `Reading in detail`：正常确认「本任务正文已浏览」；
     - Unit 2 `Activating subject knowledge`：不再在第 2 题报 `StaleElementReferenceException`；
     - Unit 2 `Viewing and discussing`：口语稿生成与 TTS 合成后正常录音上传，不再报 `stale element reference`；
     - Unit 2 `Unit test`：单选题点击后即时验证选中态，答题卡确认 `26/26` 并成功提交（若第 1 题仍未选中会立即停下并输出 `选项 X 点击后未确认选中` DOM 诊断行）。
