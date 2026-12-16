# 2026-12-16 新版播放器（iPublish）多任务低分/0分根因排查与修复方案

- **日期**：2026-12-16
- **撰写人**：Gemini（日志排查与方案）→ 交由 Claude 实施、测试、更新 handoff 与重新打包
- **基线排查包**：用户提交的 AI 排查包（程序版本 `3.9.20`，轮次 `#2 · 20:47 · 批量处理 · Unit 1 等 4 单元（16 项）`，时间 `20:47:41 ~ 进行中`）
- **详细日志文件与对照证据**：
  - 本轮日志：`dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-16_20-43-42.log`（排查时已写至 2322 行，含用户热切换模型前后两轮实测）
  - 历史同课程日志：`logs\dist-backup\20261216_rescore_page_score\ucampus_2026-12-16_16-43-00.log`、`logs\dist-backup\ucampus_2026-12-08_13-55-24.log`、`logs\dist-backup\20261208-144901\ucampus_2026-12-08_14-34-40.log`、`logs\dist-backup\ucampus_2026-12-09_13-19-37.log`、`logs\dist-backup\FastStartup-logs-20261207\ucampus_2026-12-07_19-55-24.log`
  - 同课程 DOM / 查分对照快照：`_debug\page_score_probe.json`、`_debug\rescore_probe.txt`、`_debug\translation_probe.json`（课程：`新工科大学英语` / `course-v3`）

---

## 一、核心定性结论：模型智力 vs 软件代码问题

**结论：本批低分/0 分任务绝大多数不是模型智力问题，而是 5 个具体的软件代码缺陷 + 1 个平台学习记录不同步特性叠加所致。**

### 直接反证（模型智力在线）
1. **双模型同卷 25/25 全一致**：用户于 `21:21:21` 热更新将模型从 `deepseek-v4.1-flash-1214-direct` 换为 `gpt-6.3-astra` 后重跑 `Unit 2 · Unit test`，两款模型对全部 25 道客观题（21 道单选 + 4 道填空）给出的答案 **100% 一字不差**（`A C C C A D A B` / `phase out, double down on, on the fringe of, set in motion` / `B A C D C B A D` / `D B D C A`）。
2. **`Unit 1 · Viewing and synthesizing` 8 空全对**：对照 `_debug\page_score_probe.json` 满分答案，`deepseek-v4.1-flash-1214-direct` 8 空全部答对；甚至在第 3 空 Whisper `base` 将原句听错为 `"sustainable and then you're a mentally friendly matter"` 时，模型靠上下文自动纠偏出了 100% 正确的 `"environmentally friendly"`，反而被程序严苛的逐词核验拦截未提交。
3. **`Unit 1 · Synonyms` 8 空模型输出全小写**：三次重做（12-08 `gpt-6.1-sol`、12-16 `16:52` & `20:56` `deepseek-v4.1-flash`）模型均正确输出全小写单词/短语，但被程序强制改成首字母大写后提交导致 0 分。

### 逐任务低分归因总表

| 低分任务（目录显示分） | 真实状态与历史证据 | 核心根因归类 |
| --- | --- | --- |
| `Unit 1 · Viewing and synthesizing`（0 分） | `_debug\rescore_probe.txt` 实证页面实际曾得 **100 分**（学习记录 API 未同步仍显示 0 分）；本轮重做模型 8 空全对，但因 Whisper `base` 听错第 3 空被 `transcript_fill.py` 严格子串核验拦截；`21:21:43` 停止后重开又因 `redo_requested` 被清空而直接跳过 | **问题 4**（ASR 听错 + 核验过严）+ **问题 5**（停止后清掉 `redo_requested`）+ **平台学习记录缓存未同步** |
| `Unit 1 · Reading 1 · Synonyms`（0 分） | 12-08、`16:52`、`20:56` 连续 3 次提交全被强行首字母大写（`Intrigued`…`Coupled with`）；提交后报 `本次未刷新成绩，保留已确认的 0 分`，不触发自动重做；重做前也扫不到平台展示的「答案」 | **问题 1**（填空首字母误大写）+ **问题 2**（新版提交后不读 iframe 分数）+ **问题 3**（重做扫不到平台「答案」） |
| `Unit 3 · Reading 2 · Language in use`（42 分） | `_debug\translation_probe.json` 显示为 6 道「半句补全翻译」`translation_group`（AI 评分看重与教材参考答案字面贴合）。12-08 整句提交得 52.1 分，12-09 重做虽改为半句但没拿到页面已显示的 6 题「答案」，且提交后读不到新分数、不触发自动重试 | **问题 3**（`REDO_ENTRY_JS` 扫不到 iPublish「答案」+ 嵌套重复 7 倍）+ **问题 2**（新版提交后不读分、重试闭环瘫痪） |
| `Unit 3 · Reading 2 · Technical vocabulary`（66.7 分 = 4/6） | 12-07 之前留下的低分；对照同课 `Unit 2 · Technical vocabulary`（`17:10` 6 空里 4 空被强制首字母大写），高度疑似同样受大小写误改 + 提交后不读分/无自动重试影响 | **问题 1** + **问题 2** + **问题 3** |
| `Unit 3 · Viewing and synthesizing`（20 分） | 12-07 之前留下的低分；与 Unit 1 同属 `Viewing and synthesizing` 音视频填空，旧版重做时曾因不支持 iPublish 重做被跳过；受 Whisper `base` 听错术语 + 无自动重试影响 | **问题 4** + **问题 2** + **问题 3** |

---

## 二、逐项根因与代码位置

### 问题 1（P0 · 最直接致 0 分）：`_capitalize_sentence_initial_answers` 误将非句首填空全员改大写

- **代码位置**：
  - `unipus_helper/solver/publish_flow.py` `_normalize_fill_answer_capitalization`（L1264–1271）、`_capitalize_sentence_initial_answers`（L1274–1289）
- **现行代码**：
  ```python
  @staticmethod
  def _capitalize_sentence_initial_answers(text: str, values: List[str]) -> List[str]:
      result = []
      for index, value in enumerate(values, 1):
          marker = f'({index})'
          position = (text or '').find(marker)
          needs_capital = position == 0
          if position < 0:
              result.append(value)
              continue
          if not needs_capital:
              prefix = text[:position].rstrip()
              needs_capital = (not prefix) or prefix[-1] in '.!?;:。！？；：'
          if needs_capital and value and value[0].isalpha():
              value = value[0].upper() + value[1:]
          result.append(value)
      return result
  ```
- **实锤日志**：
  - `ucampus_2026-12-16_20-43-42.log` L781–821（`Synonyms`）：AI 回答全小写 `intrigued / flawlessly / variable / vexing / facilitated / cripple / rigorous / coupled with`，写入时全部变成 `Intrigued / Flawlessly / Variable / Vexing / Facilitated / Cripple / Rigorous / Coupled with`。
  - `ucampus_2026-12-16_16-43-00.log` L776–816（`Synonyms`）与 `ucampus_2026-12-08_13-55-24.log` L783–820（`Synonyms`）：完全复现。
  - `ucampus_2026-12-16_16-43-00.log` L1107–1136（`Unit 2 · Technical vocabulary`）：AI 全小写，写入时 6 空中有 4 空被强行大写（`Graphite / Pyrometallurgy / Tailpipe / Hydrometallurgy`）。
- **根因缺陷**：
  1. **标点集过宽**：把英文分号 `;`、冒号 `:`（及全角 `；`、`：`）当成句末标点——英语里 `;` 后从不大写，词汇/同义词题里 `释义: (1)`、`Synonym: (1)` 后的独立词条更应保持小写。
  2. **跨行 `.rstrip()` 误判**：`text[:position].rstrip()` 会剥离换行符 `\n`，只要上一行以 `.` / `:` / `?` 结尾，下一行的独立填空空位就会被误判为「句首」。
  3. **不看空位后文是否构成句子**：编号项 `1. (1)`、表格格 `fascinated | (1)`、释义对 `1. (1): very interested`、提纲短语 `1. (1) and simulation` 中的 `(1)` 都不是英文句首，但因为前面有 `1.`（末尾是 `.`）或位于首行 `position == 0` 而被一律强行改大写；常见缩略语如 `e.g.`、`i.e.`、`para.`、`No.` 末尾的 `.` 同样会误触发。
  4. 仓库 `unipus_helper/text_rules.py:28` 已明确记录「平台大小写也计分」，同义词/词汇填空题 8 空全部强制首字母大写直接导致 0 分。

---

### 问题 2（P0 · 系统性根因）：新版播放器（iPublish）提交后不读 iframe 分数，自动低分重试闭环完全瘫痪

- **代码位置**：
  - `unipus_helper/solver/task_flow.py` `process_selected_tabs`（L181、L196、L244、L284–288）
  - `unipus_helper/solver/task_flow.py` `_read_current_attempt_score`（L403–407）、`_read_task_score`（L761–768）、`_read_publish_scope_score`（L942–960）
  - `unipus_helper/solver/task_flow.py` `_process_selected_tab`（L1066）
- **根因链条**：
  1. 新版播放器每个常规题组提交后，会在**跨域 iframe（`ipub.unipus.cn`）**内的题组标题栏直接显示 `得分：N 分`（实证见 `_debug\page_score_probe.json` L52/L80 与 `_debug\translation_probe.json` L80）。
  2. 手动「重新查分」（`read_task_page_score` → `_page_score_reader`）已通过 `_read_publish_scope_score()` 切进 `PublishFrameContext` 读分。
  3. **但批量处理提交后调用的是 `_read_current_attempt_score()`**（L403–407）：它只读了测验页的 `_quiz_result_score`，其余所有常规新版题组直接落回 `self._read_task_score()`，在**顶层页面**执行 `PAGE_SCORE_JS`——跨不过 `ipub.unipus.cn` 跨域 iframe，**永远返回 `None`**！
  4. **直接后果**：
     - 批量处理里 `while score is not None and self._score_is_abnormal(score) and retries < 3:` 对所有新版常规题（`fill_blanks_group`、`translation_group`、`single_choice_group`、`text_match_group`、`oral_*`）**永远不触发**；
     - 低分重做完成后反复打印 `本次未刷新成绩，保留已确认的 0 分`（如 `Synonyms` `16:52:53` 与 `20:57:10`、`Language in use` `13:41:21`），UI 与任务列表拿不到页面新分。
  5. **连带清理点**：`_process_selected_tab` 开头（L1066）未清空 `self._publish_scope = None`，若上一项是新版任务而下一项进入旧版/失败页，可能残留旧 scope。

---

### 问题 3（P0 · 导致低分重做无法参考平台答案）：`REDO_ENTRY_JS` 扫不到新版播放器「答案」卡片且嵌套选择器重复 7 倍

- **代码位置**：
  - `unipus_helper/solver/task_flow.py` `REDO_ENTRY_JS`（L440–501）、`_read_answer_analysis`（L416–438）
- **真实 DOM 实证（`_debug\translation_probe.json` L79–80）**：
  - 平台在点击「重新作答」前的已提交页面上，每道题下方都有 `<div class="q-answer-and-analysis_answersBlockView__GJygv">`，标题为 `<div class="i-card-block-view_i-card-block-title__kMJMv">答案</div>`，正文在 `.q-answer-and-analysis_answersViewContent__*` / `.q-answer-and-analysis_editorViewNoEditor__*`（如 `The government is exploring the feasibility of`、`While clean energy has been growing by leaps and bounds` 等）。
- **三个叠加缺陷**：
  1. **正则漏掉「答案」**：L455 正则仅匹配 `(?:正确答案|参考答案|标准答案|正确选项|答案解析|correct answer|answer key)`，**不包含 iPublish 的标题词 `答案`**，因此每场新版重做 `hint` 全为空字符串，日志从未出现 `已扫描上次作答结果，识别到平台答案，将提供给 AI 参考`。
  2. **嵌套选择器 7× 重复撑爆截断**：单个答案块内有 7 层嵌套节点类名均包含 `analysis`（`answersBlockView`、`answerBlockviewWrap`、`answerBlockviewBox`、`answersView`、`answersViewContent`、`translation-answer`、`editorViewNoEditor`），`querySelectorAll('[class*="analysis"]')` 把第 1 题内容重复 7 遍，直接耗尽 `.slice(0, 1800)` 截断上限，后面题目完全丢失。
  3. **折叠态与题号丢失**：部分题组答案卡可能折叠（`i-card-block-view_fold`），`filter(visible)` 会漏读折叠 body 里的 `textContent`；且未按最外层 `[data-question-id]` 标出题号，多题组（如 6 题翻译）容易串题。

---

### 问题 4（P1 · 音视频填空误杀正确纠偏）：`transcript_fill.py` 对 Whisper ASR 转写采用与官方字幕相同的严格逐词子串校验

- **代码位置**：
  - `unipus_helper/transcript_fill.py` `build_evidence_prompt`（L21–29）、`verify_evidence_response`（L45–81）
  - `unipus_helper/solver/publish_flow.py` `_publish_media_transcript`（L952–971）、`_publish_fill_source`（L993–1019）、`_publish_prepare_ai_items`（L1021–1088）
  - `unipus_helper/audio_recognizer.py` `_init_local_model`（L23–34）
- **实锤日志（`ucampus_2026-12-16_20-43-42.log` L638–712）**：
  - `Unit 1 · Viewing and synthesizing` 视频没有可读取的 `<track>` 字幕，回落到 `whisper.load_model("base")` 本地转写。
  - Whisper `base` 将原句 `"acquiring energy in a sustainable and environmentally friendly manner"` 识别成了 `"Getting energy is sustainable and then you're a mentally friendly matter."`（同音误识）。
  - AI 结合题干 `"acquiring energy in a sustainable and (3) ..."`，准确纠偏并给出正确填写答案 `"environmentally friendly"` 与 `"quote": "sustainable and environmentally friendly manner"`（与 `_debug\page_score_probe.json` 满分答案完全吻合）。
  - `verify_evidence_response` L76–77 坚持要求 `quote` 必须是转写结果的严格逐词连续子串（`_contains_tokens(source, quote_tokens)`），结果直接整组拦截：`待人工确认：第 3 空引用的内容不在音视频原文中，未提交`。
- **根因**：流程没有区分文本来自**官方字幕（`captions`，100% 精确）**还是 **Whisper 本地语音转写（`asr`，天然存在同音/连读误差）**，一刀切套用严格子串校验，反而惩罚了能纠正 ASR 错词的聪明模型。

---

### 问题 5（P2 · 顺带体验/连贯性缺陷）：停止或未确认后再次点「开始处理」，仍勾选的低分已完成任务丢失 `redo_requested` 被跳过

- **代码位置**：
  - `unipus_helper/workbench_controller.py` `_run_worker`（L774–776）
  - `unipus_helper/solver/task_flow.py` `process_selected_tabs`（L119–128）
- **实锤日志（`ucampus_2026-12-16_20-43-42.log` L1622–1646）**：
  - `21:21:43` 停止批次，保留未确认的 `[必修] · Unit 1 · Viewing and synthesizing · 已完成 · 计分 · 已有 0 分` 勾选状态；
  - 但 `workbench_controller.py:774-775` 在批次结束时无差别执行 `for task in selected: task.pop("redo_requested", None)`；
  - `21:21:54` 用户切换模型后立刻点「开始处理」续跑剩余 13 项，第一项 `Viewing and synthesizing` 虽仍勾选，却因失去 `redo_requested` 被 `task_flow.py:119` 直接判定 `任务此前已完成，跳过重复处理`！

---

## 三、详细修复方案（供 Claude 执行）

### 修复 1：收紧 `_capitalize_sentence_initial_answers`，只对确凿英文句首空位自动首字母大写

- **修改文件**：`unipus_helper/solver/publish_flow.py`（`_capitalize_sentence_initial_answers`，建议把纯判断辅助函数提取为模块级函数以保持方法短小，避免触碰函数体量预算）。
- **设计规则**：
  1. **永远不将模型已大写的首字母改小写**；仅在 `value[0].islower()` 时判断是否需要补大写。
  2. **按当前行/单元格局部上下文判断**，不再跨 `\n` 或 `|` 借用上一行/上一列末尾标点：
     - 取 `marker = f'({index})'` 在 `text` 中的位置 `pos`。
     - 取同行片段：`line_before = text[:pos].rsplit('\n', 1)[-1]`、`line_after = text[pos + len(marker):].split('\n', 1)[0]`。
     - 若存在表格竖线分隔 `|`，再进一步截到当前单元格：`cell_before = line_before.rsplit('|', 1)[-1]`、`cell_after = line_after.split('|', 1)[0]`。
  3. **空位前文（`before = cell_before.rstrip()`）必须确凿是句首**：
     - 允许的 3 种句首前文：
       - `before == ''`（行首或单元格开头）；
       - `before` 仅为题目/列表编号，如 `1.`、`2)`、`(a)`、`-`、`•`（`re.fullmatch(r'(?:\d{1,2}[.)、]|[-•*]|[A-Za-z][.)])', before)`）；
       - `before` 末尾为 `.`、`!`、`?`（**严禁包含 `:`、`;`、`：`、`；`**），且当末尾为 `.` 时排除常见英文缩略语（如 `e.g.`、`i.e.`、`etc.`、`vs.`、`para.`、`fig.`、`no.`、`dr.`、`mr.`、`mrs.`、`ms.`、`prof.`、`st.`、`approx.`，可用正则 `r'\b(?:e\.g|i\.e|etc|vs|para|fig|no|dr|mr|mrs|ms|prof|st|approx)\.$'` 忽略大小写匹配）及单字母缩写（如 `U.S.` / `A.` 视语境，至少排除 `r'(?:^|\s)[A-Za-z]\.$'` 当其前有词时）。
  4. **空位后文（`after = cell_after.lstrip()`）必须确凿续接一个英文完整句子**（彻底根治 `Synonyms` / 词汇对 / 提纲短语误大写）：
     - `after` 不能为空；
     - `after` 不能以定义/分隔符开头（如 `:`、`：`、`=`、`—`、`–`、`-`、`(`、`（`、`/`）；
     - `after`（去掉嵌套空位标记 `(\d+)` 后）必须以**小写英文字母单词**（或 `, ` 后接小写英文单词）开头，且该行/单元格后续包含句末标点 `.`、`!` 或 `?`（例如 `1. (1) is used in batteries.`、`... fast. (2) can reduce waste.`、`(1) and (2) are essential.`）；
     - 对照验证：
       - `1. fascinated: (1)` → `before` 末尾 `:` 且 `after` 空 → **不大写**（保留 `intrigued`）；
       - `1. (1) fascinated` / `1. (1) — very interested` / `1. (1) (para. 1)` → `after` 无句末标点或以 `—`/`(` 开头 → **不大写**；
       - `1. very interested.\n(1)` → `after` 空 → **不大写**；
       - `1. (1) is a form of carbon.` → `before == '1.'`，`after` 小写开头且以 `.` 结束 → **大写为 `Graphite`**；
       - `... an (4) or hybrid car.` → `before` 末尾 `an` → **不大写**（保留 `electric vehicle`）；
       - `Engineers face challenges. (2) helps solve them.` → `before` 句号结尾（非缩略语），`after` 小写开头且以 `.` 结束 → **大写**；
       - `... e.g. (3) is common.` → `before` 以 `e.g.` 结尾 → **不大写**。

---

### 修复 2：新版播放器提交后通过 `_read_publish_scope_score` 轮询读分并接入低分自动重试

- **修改文件**：`unipus_helper/solver/task_flow.py`
- **改动点**：
  1. 在 `_process_selected_tab`（L1066）入口补一行 `self._publish_scope = None`，避免跨任务残留旧 scope。
  2. 新增常量 `PUBLISH_ATTEMPT_SCORE_WAIT_SECONDS = 12.0` 与辅助方法 `_wait_publish_attempt_score(self) -> Optional[float]`：
     - 仅在 `self._is_publish_page() is True` 且 `getattr(self, '_publish_scope', None) is not None` 且 scope 具有合法范围（如 `hasattr(scope, 'select')` 或真实 `PublishTaskScope`；避免 `MagicMock` 误入）时启用。
     - 在 `PUBLISH_ATTEMPT_SCORE_WAIT_SECONDS` 内每 `0.5s` 轮询一次 `score, detail = self._read_publish_scope_score()`（捕获 `(ValueError, StaleElementReferenceException)` 视为加载中继续等，驱动不可恢复异常按 `raise_if_unrecoverable` 上抛）：
       - 读到有效 `score`（`type(score) in (int, float) and 0 <= score <= 100`）立即返回 `round(float(score), 1)`；
       - 若 `detail` 为明确终态（`'任务范围内没有计分题组'`、`'任务范围内没有题目组'`、`'未能进入任务内容'`），直接返回 `None`，不白等 12 秒；
       - 等待过程响应 `self.stop_requested.wait(0.5)`，可即时中止。
  3. 修改 `_read_current_attempt_score(self)`（L403–407）：
     ```python
     def _read_current_attempt_score(self) -> Optional[float]:
         result_score = getattr(self, '_quiz_result_score', None)
         if type(result_score) in (int, float) and 0 <= result_score <= 100:
             return round(float(result_score), 1)
         if self._is_publish_page() is True and getattr(self, '_publish_scope', None) is not None:
             score = self._wait_publish_attempt_score()
             if score is not None:
                 return score
             return None
         return self._read_task_score()
     ```
     - **关键收益**：
       - 自动判题的填空/选择/匹配题（如 `Synonyms`、`Technical vocabulary`、`Viewing and synthesizing`）提交后第 1 次轮询（< 0.1s）就能读到 `得分：N 分`；
       - AI 判题的翻译/写作题（如 `Language in use`）在 1~12 秒内出分后也能立刻读到；
       - 一旦读到低分（如 `< 80`），`process_selected_tabs` 的 `while score is not None and self._score_is_abnormal(score) and retries < 3` 立即激活，配合修复 3 读取平台答案自动重做拉分！
     - **体量预算注意**：`task_flow.py` 当前约 1190 行（预算上限 1290，余量 100 行），本次改动约 +30 行，仍在预算内；但需在修改后跑 `tests/test_code_size_budget.py` 核对。

---

### 修复 3：`REDO_ENTRY_JS`（及 `_read_answer_analysis`）支持 iPublish「答案」块提取并消除嵌套重复

- **修改文件**：`unipus_helper/solver/task_flow.py`（`REDO_ENTRY_JS` L440–501、`_read_answer_analysis` L416–438）
- **改动点**：
  1. **保留原始字符串单反斜杠铁律**：`tests/test_redo_controls.py` 明确断言 `assertNotIn(r'\\s', AISolver.REDO_ENTRY_JS)` 且 `assertIn(r'/\s+/g', AISolver.REDO_ENTRY_JS)`，脚本内所有正则必须只写单个反斜杠（`\s`、`\n`）。
  2. **按最外层去重 + 专项提取 iPublish 答案块**：
     - 新增通用去重过滤：对 `querySelectorAll` 命中的节点列表，剔除所有被同一列表其他节点包含的后代节点（`nodes.filter(n => !nodes.some(other => other !== n && other.contains(n)))`），彻底杜绝 7 层 `.q-answer-and-analysis_*` 重复拼接！
     - **iPublish 分支**（在 `scopes` 内先查 `[class*="answersBlockView"]`）：
       - 优先按外层题目节点 `[data-question-id]`（排除 `[data-option-value]` 和嵌套 `[data-question-id]`）遍历，若存在答案块则提取其答案正文节点（`[class*="answersViewContent"], [class*="answersView"], [class*="i-card-block-view_i-card-block-body"]`），读取 `innerText || textContent`（兼容折叠态！），清理多余空白和开头的 `答案` 标题词，拼成 `第N题答案: <内容>`（单题组直接拼内容）；
       - 若页面有 `[class*="answersBlockView"]` 但不在 `[data-question-id]` 内，则直接对去重后的 `[class*="answersBlockView"]` 提取正文。
       - 合并后总长度上限 `1800` 字符（与 `_with_retry_answers` 的 `hint[:2000]` 匹配），且只有提取结果非空才返回为 `hint`。
     - **旧版 / 通用分支**（无 `answersBlockView` 时）：
       - 对原 `answerSelectors` 命中节点先做外层去重，再匹配：
         `/(?:正确答案|参考答案|标准答案|正确选项|答案解析|correct answer|answer key|(?<![\u4e00-\u9fa5])答案(?:\s*[:：\n]))[\s\S]{0,1500}/i`
       - 这样既兼容旧版播放器所有标签，又不把普通正文里出现的「答案」二字误抓进来（因为限定在显式 `answerSelectors` 节点内且有冒号/换行边界）。
  3. **同步优化 `_read_answer_analysis()`**：与 `REDO_ENTRY_JS` 保持同样的去重逻辑，避免旧版重试路径出现嵌套重复截断。
  4. **在 `publish_flow.py` 重做日志可观测性**：`REDO_ENTRY_JS` 已有 `if hint: print("  已扫描上次作答结果，识别到平台答案，将提供给 AI 参考")`，修好后即可在日志里直接验证是否命中。

---

### 修复 4：音视频填空区分「官方字幕（captions）」与「Whisper ASR（asr）」，ASR 模式允许音近纠偏

- **修改文件**：
  - `unipus_helper/transcript_fill.py`
  - `unipus_helper/solver/publish_flow.py`（`_publish_media_transcript` / `_publish_fill_source` / `_publish_prepare_ai_items`）
  - （可选，低风险）`unipus_helper/audio_recognizer.py`（见下方说明）
- **改动点**：
  1. **透传原文来源（`from_asr: bool`）**：
     - 在 `PublishFlowMixin` 中记录最近一次 `_publish_media_transcript` 的来源（例如 `self._publish_last_transcript_from_asr = False` 在读到字幕时置 `False`，走 `transcriber.transcribe(...)` 时置 `True`），保持 `_publish_media_transcript(wrapper, media, is_video) -> str` 返回类型完全向后兼容，不破坏任何 mock 该方法的调用方或测试。
     - `_publish_fill_source` 同样维持 `(transcript, reason)` 返回签名，由 `_publish_prepare_ai_items` 读取 `from_asr = bool(getattr(self, '_publish_last_transcript_from_asr', False))`（多段合并时任一段来自 ASR 即置 `True`）。
  2. **升级 `build_evidence_prompt(prompt, transcript, blanks, *, from_asr=False)`**：
     - `from_asr=False`（默认，官方字幕）：文案 100% 保持原样。
     - `from_asr=True`（Whisper 本地转写）：在 `【逐空核验要求】` 中补充说明：
       > 上述原文来自本地语音识别，个别词可能存在同音/连读听错。`quote` 请尽量原样摘抄上面语音识别文本中的连续片段（不要改写 `quote`）；`answer` 填空格所需的准确英文表达，若语音识别文本存在明显同音听错（例如把短语听成发音相近的错词），可结合题干语境在 `answer` 中纠正拼写，但绝不要凭空编造原文未提及的内容。
  3. **升级 `verify_evidence_response(response, transcript, blanks, direction='', *, from_asr=False)`**：
     - **保持所有硬护栏不变**：JSON 格式、空号 `1..blanks`、非空 `answer`/`quote`、`answer` 不含换行、题干词数限制（`no more than N words` / `exactly N words`）。
     - **`from_asr=False`（默认）**：100% 保持现有严格逐词子串校验，保证现有 `tests/test_publish_transcript_fill.py` 全部零改动通过。
     - **`from_asr=True`（Whisper ASR 容错校验）**：
       - 首先走严格校验（`_contains_tokens(source, quote_tokens)` 且 `_contains_tokens(quote_tokens, answer_tokens)`），通过则直接放行（覆盖 95% 正常空位）。
       - 若某空严格校验未通过，引入基于 `difflib.SequenceMatcher` 的**窄范围音近/拼写纠偏容错**（模块级纯函数 `_asr_matches_source` + `_asr_answer_matches_quote`）：
         - **情况 A（AI 按提示原样引用了 ASR 错词片段，但纠正了 `answer`）**：`_contains_tokens(source, quote_tokens)` 为 True，但 `answer` 不在 `quote` 中。
           - 校验：将 `answer` 归一去空格/标点（如 `environmentallyfriendly`），在 `quote` 的连续词窗口（长度 `max(1, len(answer_tokens) - 1)` 到 `len(answer_tokens) + 3`）中计算 `SequenceMatcher(None, compact_answer, compact_window).ratio()`，要求最高相似度 `>= 0.65` 且至少共享 1 个长度 `>= 4` 的公共子串（如 `mentally` / `friendly`），否则拦截（例如同义词 `grid` 对比 `electrical energy network` 相似度极低，仍被拦截！）。
         - **情况 B（AI 连 `quote` 也一起纠偏了，正如本轮 `deepseek-v4.1-flash` 返回 `"sustainable and environmentally friendly manner"`）**：`_contains_tokens(quote_tokens, answer_tokens)` 为 True，但 `quote` 不完全在 `source` 中。
           - 校验：在 `source` 中以 `quote` 的词窗口（长度 `max(1, len(quote_tokens) - 2)` 到 `len(quote_tokens) + 3`）滑动比对，要求存在一个窗口同时满足：
             1. 至少共享 1 个非停用词锚点词（如 `sustainable`、`friendly`），或 `len(quote_tokens) <= 2` 时共享长公共子串；
             2. `SequenceMatcher(None, compact_quote, compact_window).ratio() >= 0.72`（实测 `"sustainableandenvironmentallyfriendlymanner"` vs `"sustainableandthenyoureamentallyfriendlymatter"` 的相似度高达 **0.83**，稳稳放行；而凭空编造的 `"wemusttransmititacrosscontinents"` 相似度仅 ~0.35 且无锚点，稳稳拦截！）。
       - 若两种情况都不满足，仍按原逻辑返回错误原因拦截整组，绝不放行胡编乱造或同义改写。
  4. **（可选，建议评估）英文 Whisper 模型**：`audio_recognizer.py:27` 当前硬编码 `whisper.load_model("base")`。英文专用模型 `base.en` 体积同为 ~140 MB、速度一致但英文专业术语听写准确率显著高于多语种 `base`；但首次切换会触发一次模型下载。建议保持默认或作为独立小改进征询用户，不在本次必改项强绑。

---

### 修复 5：停止或未确认后保留勾选的已完成低分任务，不清空其 `redo_requested`

- **修改文件**：`unipus_helper/workbench_controller.py`（L774–776）
- **改动点**：
  - 将：
    ```python
    for task in selected:
        task.pop("redo_requested", None)
        task.pop("_batch_initially_completed", None)
    ```
    改为在锁内检查 `self._selected`：
    ```python
    with self._lock:
        still_selected = set(self._selected)
    for task in selected:
        if task.get("id") not in still_selected:
            task.pop("redo_requested", None)
        task.pop("_batch_initially_completed", None)
    ```
  - **效果**：
    - 已完成/已跳过的任务已被 `_task_done` / `_task_skipped` 从 `self._selected` 移除 → 照常清掉 `redo_requested`（不影响 `test_task_safety.py` 与 `test_redo_selection.py`）；
    - 因中途停止或未确认而仍保留勾选的低分已完成任务 → 保留 `redo_requested=True`，用户紧接着点击「开始处理」时不会再被 `任务此前已完成，跳过重复处理` 误跳过！

---

## 四、现有单测避坑清单（Claude 动手前必读）

1. **`tests/test_redo_controls.py:281-285`（`REDO_ENTRY_JS` 反斜杠检查）**：
   - 断言 `assertNotIn(r'\\s', AISolver.REDO_ENTRY_JS)` 且 `assertIn(r'/\s+/g', AISolver.REDO_ENTRY_JS)`。编辑 `REDO_ENTRY_JS` 时务必保持原始字符串 `r"""..."""` 并只写单反斜杠。
2. **`tests/test_task_safety.py:31-107`（`solver_stub()` 与 `REAL_METHODS`）**：
   - `solver_stub()` 是 `MagicMock(spec=AISolver)`，未登记进 `REAL_METHODS` 的新方法调用会返回真值 `MagicMock`；
   - `_read_current_attempt_score` 里判断新版播放器时，必须用 `self._is_publish_page() is True`（注意 `solver_stub()` 已设 `solver._is_publish_page.return_value = False`），并且校验 `_publish_scope` 不是 `None`；
   - 若新增了由 `process_selected_tabs` 或 `_read_current_attempt_score` 经 `self.xxx()` 调用的新方法（如 `_wait_publish_attempt_score`），按 `tests/test_solver_wiring.py` 规则检查是否需要登记进 `REAL_METHODS`（并注意 `solver_stub()` 下 `self._read_current_attempt_score` 在现有多个低分重试单测中被直接设了 `.side_effect = [20, 85]`，不要破坏原有 patch 点）。
3. **`tests/test_publish_transcript_fill.py`（字幕核验与 Whisper 回退）**：
   - `test_fallback_transcribes_when_captions_are_unavailable`、`test_unverifiable_quote_blocks_entire_group`、`test_verifier_does_not_accept_synonyms_or_excess_words` 均已锁定核心行为：
     - `verify_evidence_response(answer, TRANSCRIPT, 1)` 默认 `from_asr=False` 必须 100% 保持原严格语义；
     - 即使 `from_asr=True`，同义词（`grid` 替 `electrical energy network`）、超词数、以及完全编造的引文（`We must transmit it across continents.`）仍必须被拦截！
4. **`tests/test_task_safety.py:624` & `tests/test_redo_selection.py`**：
   - 涉及 `redo_requested` 的取消勾选与重做标记断言：只有仍在 `self._selected` 的任务保留 `redo_requested`，取消勾选或完成后必须清除。
5. **代码体量预算（`scripts/size_budget.json` & `tests/test_code_size_budget.py`）**：
   - `unipus_helper/solver/publish_flow.py`：当前 1376 / 上限 1476（余量 100 行）；
   - `unipus_helper/solver/task_flow.py`：当前 1190 / 上限 1290（余量 100 行）；
   - `unipus_helper/workbench_controller.py`：当前 1416 / 上限 1497（余量 81 行）；
   - `unipus_helper/transcript_fill.py`：当前 81 行（远低于 1000 行）；
   - 单函数上限 150 行（`process_selected_tabs` 上限 333，`_publish_answer_group` 上限 242）。
   - 若把新增的复杂逻辑尽量写成短小模块级辅助函数（或放在 `transcript_fill.py`），本次改动可**无需调高任何预算上限**；如确有超出，按 `AGENTS.md` 规范调高预算、写清 `reason` 并运行 `python scripts/size_report.py` 汇报。
6. **统一 LF 换行**：按 `AGENTS.md`，写/改文件保持 LF，不要引入 CRLF。

---

## 五、新增回归用例清单

建议新增 `tests/test_ipublish_low_score_fixes.py`（或按职责分别归入 `tests/test_publish_transcript_fill.py`、`tests/test_redo_controls.py`、`tests/test_rescore.py`、`tests/test_redo_selection.py`）：

1. **修复 1（填空首字母大小写）**：
   - `Synonyms` 典型格式（`1. fascinated: (1)`、`1. (1) — very interested`、`1. very interested.\n(1)`、表格 `fascinated | (1)`、分号 `...; (2)`）→ **全部保持小写，不被强行改大写**；
   - `Technical vocabulary` 真正句首（`1. (1) is a form of carbon.`、`... fast. (2) helps reduce waste.`）→ **首字母大写**；
   - 句中空位（`... in an (4) or hybrid car.`）与缩略语后（`... e.g. (3) is common.`、`... para. (1)`）→ **保持小写**；
   - 模型自己已大写的专有名词/句首（如 `China`、`AI`）→ **原样保留**。
2. **修复 2（新版提交后读分与自动重做闭环）**：
   - `_read_current_attempt_score` 在新版页（`_is_publish_page() == True` + 有 `_publish_scope`）调用 `_read_publish_scope_score` 轮询读分：首次返回 `(None, '1 个计分题组中只有 0 个显示了分数')`、第二次返回 `(66.7, '')` → 返回 `66.7`；
   - `_read_publish_scope_score` 首次即返回 `(None, '任务范围内没有计分题组')` → 立即返回 `None` 不空等；
   - 端到端控制流：`process_selected_tabs` 跑完新版计分任务后读到 `0.0` 分 → 自动进入低分重试分支（`_low_score_retry=True`）→ 第 2 次读到 `100.0` 分 → 写入 `score=100.0`、`score_abnormal=False`；
   - 非新版页（`_is_publish_page() == False`）仍走 `_read_task_score()`，行为不变。
3. **修复 3（`REDO_ENTRY_JS` 提取 iPublish 答案块 — 无头 Chrome DOM 测试）**：
   - 用 `_debug\translation_probe.json` 真实 DOM 结构（含 7 层嵌套 `q-answer-and-analysis_*` + 标题 `答案` + 6 道题）验证：
     - `solver._prepare_completed_task_redo(roots=[group])` 返回 `True` 并点击 `重新作答`；
     - `solver._retry_hint` **非空**，包含第 1 题和第 6 题的参考答案（证明未被 7 倍重复截断！）；
     - 同一道题答案在 `_retry_hint` 中只出现 1 次；
   - 折叠态答案卡片（`display:none` body）仍能提取答案文本；
   - 无答案块的普通重做页仍返回空 `hint`、不影响点击重做。
4. **修复 4（Whisper ASR 音近纠偏容错）**：
   - 真实日志回归用例：转写原文 `"Getting energy is sustainable and then you're a mentally friendly matter."`：
     - 情况 A（AI 原样引用错词 `"sustainable and then you're a mentally friendly matter"`，答案 `"environmentally friendly"`）在 `from_asr=True` 下通过；
     - 情况 B（AI 纠偏了 quote `"sustainable and environmentally friendly manner"`，答案 `"environmentally friendly"`）在 `from_asr=True` 下通过；
     - 同一输入在 `from_asr=False`（官方字幕）下仍严格拦截；
   - 负例守卫：在 `from_asr=True` 下，完全编造的引文（`"We must transmit it across continents."`）、同义改写（`answer="grid"` 对应 `"electrical energy network"`）、以及超过词数限制的答案 **仍必须被拦截**；
   - 集成测试：`PublishTranscriptFillTests` 中字幕为空退回 `transcriber.transcribe` 返回带 ASR 错词的转写时，整组成功提交而非误拦截。
5. **修复 5（停止/未确认后保留 `redo_requested`）**：
   - `WorkbenchController` 批次结束后，仍在 `self._selected` 中的已完成低分任务保留 `redo_requested=True`；已完成并取消勾选的任务清除 `redo_requested`。

---

## 六、验证与交付清单（供 Claude 执行）

1. **定向回归 + 故意改坏反证**：
   - 先跑新增与相关测试文件（`test_publish_transcript_fill.py`、`test_redo_controls.py`、`test_rescore.py`、`test_redo_selection.py`、`test_task_safety.py`、`test_publish_batch_unconfirmed.py`、`test_ipublish_low_score_fixes.py`），并设置 `UNIPUS_TEST_CHROMEDRIVER` 确保无头 Chrome DOM 用例实际执行（非 skip）。
   - 对 4 项核心修复各做一次反证确认（还原关键逻辑时新测试必红）。
2. **全量单测与护栏**：
   - 运行 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（带 `UNIPUS_TEST_CHROMEDRIVER`），确保全量单测 + `test_solver_wiring.py` + `test_code_size_budget.py` 100% 通过。
3. **代码体量与 `git diff` 核查**：
   - 检查 `git status` / `git diff`，绝不触碰用户本地未跟踪文件（`_debug/`、`headless_*.py` 等）。
4. **更新交接文档**：
   - 在 `docs/handoff/` 新增工作记录并同步更新 `docs/handoff/README.md` 与 `docs/CODEBASE_GUIDE.md`（若新增关键规则或方法）。
5. **重新打包交付给用户实测**：
   - 按 `docs/handoff/README.md` 提示，运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 重打打包版 exe（注意保留 `config.json`）并跑冻结版冒烟自检。
   - **真机实测验证重点**：
     - 勾选 `Unit 1 · Synonyms`、`Unit 1 · Viewing and synthesizing`、`Unit 3 · Viewing and synthesizing`、`Unit 3 · Technical vocabulary`、`Unit 3 · Language in use` 点「开始处理」：
       - `Synonyms` 写入应为全小写，提交后日志立刻出现 `本次得分 XX（播放器）`；若仍低于 80 分应自动识别平台「答案」并重做一次拉高至 ≥80 分；
       - `Viewing and synthesizing` 遇 Whisper 听错时应正常放行提交并读回新分；
       - `Language in use` 重做时日志应出现 `已扫描上次作答结果，识别到平台答案，将提供给 AI 参考` 且分数显著跃升。
