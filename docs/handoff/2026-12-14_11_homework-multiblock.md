# 2026-12-14 「我的作业」多题组页面漏题（30 题只认 10 题）与阅读材料错位

- **日期**：2026-12-14
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `6090fad`
- **工作区状态**：代码、测试与文档在同一个提交里，推送到 fork。`GEMINI.md`、`docs/handoff/README.md` 中归档链接那一处，以及 `docs/plans/` 的归档移动，是别人的未提交改动，未动也未提交。
- **记录人**：Claude（方案：[../plans/2026-12-14_04_homework-multiblock-and-passage-fix.md](../plans/2026-12-14_04_homework-multiblock-and-passage-fix.md)，用户提供，未纳入提交）

## 1. 现象

`[作业 1/1] 阅读5-Book 1`（30 题）：

- 只解析出最后两组仔细阅读的 10 道单选，`incomplete` 仍为 `False`；
- AI 只拿到第一篇长文（「友谊与健康」，段落匹配的原文），回答「材料与题目不对应，只能推断」；
- 照常填完 10 题并点了提交。平台弹出「还有 20 道题没有作答」，被 `submit_homework` 取消，没有交残卷。

## 2. 根因

作业页是 `unipus-test-layout` 整卷：`.question-wrap` 下平铺多个 `.question-basic.question-abs-question`，每块有自己的指示、材料和题型。原代码默认一页只有一个大题块：

1. `QuestionParser._find_containers()` 整页按题型瀑布判断，页面上有 ≥2 道选择题就直接返回，后面的选词填空、段落匹配全被跳过；`.layout-container` 步也不认没有 `type="text"` 的 `input.textbox`。
2. `_parse_all_once()` 只检查返回容器内部，不检查页面上还有没有没被覆盖的作答控件，所以漏了 20 题仍是 `incomplete=False`。
3. `_extract_passage()` 命中第一篇 >200 字的材料就返回，后面几篇文章全丢。
4. 混型大题塞进同一次 AI 调用会编号冲突（选择题 `1.A`，填空/匹配也是 `1.xxx`）。
5. 策略缺陷：
   - `ParagraphMatchingStrategy._paragraph_material` 遇到 `<p>` 分段（没有 `<ol>`）只剩第一行标题；
   - `BankedClozeStrategy.can_parse` 认 `.comp-abs-input input`，`parse` 却只找 `.fe-scoop`；
   - `StandardChoiceStrategy`、`MatchingStrategy`、`ListeningFillInStrategy` 指示为空时读整页第一个指示，多题组页面会跨块串用；`'passage'` 被当成听力关键词，「Read the passage and choose」会被判成听力选择。

## 3. 改动

### 解析（`unipus_helper/question_parser.py`、`parser_base.py`、`parser_strategies/`）

- `find_question_blocks()`：
  - 先找可见的 `.question-wrap .question-basic.question-abs-question`，用 JS 去掉嵌套，≥2 个就返回；
  - 兜底认多个顶层 `.layout-container`（每个都要有作答控件），但要求页面有 ≥2 篇材料，或选择题与非选择控件混排；有录音按钮的页面不认（录音流程要整页重解析）；
  - 其他情况返回 `[]`，单块页面完全走原路径。
- `block_label(driver, block, index)`：读块前面的 `span.order-…`（如 `21~25.`）得到 `21~25题`，取不到用 `第N大题`。
- `parse_block(block)` → `_parse_all_once(root=block)`：
  - `_find_containers(root)`、`_extract_directions_from_page(root)`、`_find_reading_question_containers(root)`、`_find_record_containers(root)` 都限定在块内；
  - `_scoped_candidates` 让 root 自身也算候选（`find_elements` 只找后代）；
  - 块内指示找不到时不回退读整页；
  - 没解析出题目但块内有作答控件，就置 `incomplete` 并打一行「大题块诊断」（class、命中的控件选择器、前 120 字）。
- `.layout-container` 步的内容判断补上 `.question-common-abs-textmatch .input-wrapper`、`.comp-abs-input input`、`input.textbox`。
- 整页 `parse_all()` 末尾加守卫 `_flag_uncovered_blocks`：有带作答控件的大题块里没有任何已解析题目，就置 `incomplete`。
- **兼容**：`root is None` 时仍调用无参 `self._find_containers()`，现有单测的无参 lambda 替身不受影响；整页路径的选词填空查找仍用 `safe_find_elements`。
- `parser_base.question_block_scope(driver, container)`：只有页面上有 ≥2 个 `.question-basic.question-abs-question` 时返回 container 所在的块，否则返回 `None`（单块页面沿用整页查找）。
- `choice.py`：
  - `_is_listening_choice_page` / `_is_video_choice_page` 多传 `container`，指示为空时只读本块；
  - 指示含 `read`、不含 listen/hear/audio，且本块（单块页面为整页）没有 `<audio>` 时，不判为听力选择。
- `matching.py`：
  - `_paragraph_material` 有 `<ol><li>` 时保持「标题 + A/B/C 编号」；否则保留整段 `innerText`，段首有连续的 `A)`/`[A]`/`A.`（至少 3 个、从 A 开始）时取作段落字母，否则留空，走 A~O 默认池；
  - `MatchingStrategy.can_parse` 在多题组页面只读本块指示。
- `fill.py`：
  - `BankedClozeStrategy.parse` 没有 `.fe-scoop` 时用 `.comp-abs-input input`；
  - `ListeningFillInStrategy.can_parse` 在多题组页面只看本块，块内没有 audio/video 就不是听力填空。

### 页面流程（`unipus_helper/solver/page_flow.py`）

- `_extract_passage(root=None)`：
  - root 为块时只读块内材料，阈值 80 字，跳过只有音频壳（`.audio-material-wrapper` 且没有 `.text-material-wrapper`）的节点；
  - 整页读取时收集全部不重复的材料（短段被长段包含就去重）。只有一篇时与旧版逐字一致（哈希不变）；多篇时用 `\n\n---\n\n` 合并。
- `_process_tab_page`：`_prepare_tab_page` 之后调用 `_find_page_blocks()`（只认长度 ≥2 的 list/tuple，所以 MagicMock 测试桩自动返回 `[]`）。有多块时先跑 `_process_multi_block_page`，再跑 `_go_to_next_page` → `_submit_or_finish_tab`；否则原阶段一行不变。
- `_process_multi_block_page(run, blocks)`：
  1. **全量预解析**：逐块 `parse_block`，任一块出错或 `incomplete`，就登记已解析题目、写明 coverage，打印「第 i/N 大题（标签）未能完整解析，停止当前任务（不提交）」并返回 `False`。此时不问 AI、不做阅读等待、不提交。
  2. 汇总签名，做翻页防重复，收集词汇，打印「检测到多题组页面（共 N 个大题块，合计 M 题），按大题块逐块作答...」。
  3. 逐块建 `_TabRun`：
     - `location=第N页·21~25题`，各块进度键互不覆盖；
     - `scoped_material=True`；
     - 指示末尾补一句「本组是原卷第 21~25 题，下面的题号在本组内从 1 开始」（`_block_directions`，只在标签是数字范围时补）。
     然后调用 `_answer_question_block`。
  4. 汇总各块计数、进度键、特殊内容/自评标记；任一块返回非 `None` 就停止（`False` 时不提交）。全部完成后跑一次 `_submit_self_check_page`，再交给翻页/提交阶段统一提交一次。
- `_answer_question_block(block_run, block)`：
  - 取本块材料，先按学习节奏等待；
  - 清空对话历史；
  - 本块有文字材料时，**原地**清空 `material_messages`（不换列表对象，否则 `_preprocess_audio_if_needed` 会认为是新上下文而重复转写），再注入本块文章。每道题的题干都已内嵌这篇文章时（段落匹配、选词填空）不重复注入；
  - 本块没有文字材料时（听力）保留外层音视频转写；
  - 然后跑 `_run_special_handlers` → `_split_page_questions` → `_answer_record_questions` → `_answer_normal_questions`；
  - `finally` 里恢复外层材料、材料哈希和对话历史。块内新增的音视频转写保留，本块的阅读材料不带出去。
- `_prepare_ai_context`：`scoped_material` 时不再补抓整页材料；需要切 Learning/词汇页（`dom_refreshed`）时直接停止，因为无法按块重新定位题目。`_answer_record_questions` 切过词汇页时同样处理。
- `_process_tab_with_accumulation`：多题组页面不再把整页材料加进上下文（交给逐块流程）。
- `_TabRun` 新增 `scoped_material`。新方法 `_find_page_blocks`、`_process_multi_block_page`、`_block_label`、`_answer_question_block` 已登记进 `tests/test_task_safety.py` 的 `REAL_METHODS`。`_block_directions`、`_passage_embedded` 是模块级函数。

### 其他

- `unipus_helper/homework.py`：
  - 新增 `_ANSWER_CARD_JS` / `log_answer_card`。`submit_homework` 点「提交」前只读右侧题卡，打印「作业题卡检查：共 N 题，已作答 X 题，未作答 Y 题」；
  - 查不到或返回值不是 dict 就静默跳过，不拦截。最终仍以平台的未作答弹窗为准。
- `unipus_helper/executor/text.py`（方案改动 5 只做了诊断部分）：
  - 回读不一致时的诊断多打印 `页面有焦点=True/False/未知`（`document.hasFocus()`）；
  - 方案里「打完第 2 个字符就检查、为空就唤醒重输」**没有做**。它改的是学习节奏逐字输入的主路径，和本次主修无关；现有 JS 兜底已经能保证写入。等实测日志确认 `页面有焦点=False` 是根因后再定。
- `docs/CODEBASE_GUIDE.md`：「一般播放器当前页的处理流程」补了多题组页面的说明。

## 4. 测试

- 新增 `tests/test_multiblock_homework.py`，共 22 项：
  - 离线 13 项：
    - 阅读 4 块 30 题：材料逐块隔离（含外层残留材料不泄漏）、对话隔离、分块填空 + 3 次 AI、全部填完才提交一次、进度位置、原卷题号说明；
    - 某块未认全时不问 AI、不等待、不提交；
    - 某块写入失败时不再问后面的块，也不提交；
    - 听力 3 块保留转写；
    - 文字材料块内新增的转写会带给后面的块，块内文章不会；
    - 单块页面走原路径，位置为 `第1页`；
    - `_find_page_blocks` 忽略 MagicMock 和长度不足的结果；
    - `_block_directions` / `_passage_embedded`；
    - `_extract_passage` 的单篇逐字、多篇合并、跳过视频与音频壳、长段去重。
  - 无头 Chrome 9 项（真实 DOM 夹具：4 个 `.question-basic`，分别是选词填空 10 空、`<p>` 分段的段落匹配 10 空且 `input.textbox` 不写 `type`、保险 5 题、领导力 5 题）：
    - 4 块按 DOM 顺序检出，标签正确，题型/题数正确（合计 30），各块 `_extract_passage(root)` 互不串扰；
    - 整页 `parse_all()` 只认 10 题时现在会置 `incomplete`（复现原 bug）；
    - 整页材料包含全部 3 篇；
    - 去掉段落匹配相关策略后 `parse_block` 置 `incomplete`；
    - `<p>` 与 `<ol>` 两种段落匹配排版；
    - `.comp-abs-input input` 选词填空；
    - 听力块判为听力选择、阅读块判为单选；
    - 单块页面不拆分；
    - `.layout-container` 兜底只在混排时触发。
- `tests/test_homework.py` 新增 2 项（题卡在点击前打印；查不到或异常时静默）。`tests/test_issue75_fixes.py` 多断言一项 `页面有焦点=未知`。
- 反证：
  - 把段落匹配改回只取第一个 `<p>`，2 项浏览器用例失败；
  - 去掉块内材料清空，或去掉 `finally` 恢复，阅读 4 块用例失败（后者另有 1 项失败）；
  - 恢复后全部通过。
- 全量：设置 `UNIPUS_TEST_CHROMEDRIVER=...\158.0.8127.107\chromedriver.exe` 后运行 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`，结果是 **Ran 730 tests, OK**（原 706 项，新增 24 项）。

## 5. 注意与未验证项

- **待真实账号实测**：「我的作业 → 阅读5-Book 1」（以及 `阅读4-Book 1`、`大学英语I-仔细阅读总复习`、`听力5-Book 1`）。看日志里是否出现：
  - 「检测到多题组页面（共 N 个大题块，合计 30 题）」；
  - 每块单独问 AI，且 AI 不再说材料不对应；
  - 提交前「作业题卡检查：… 未作答 0 题」。
  如果某块报「大题块诊断: …」，按其中的 class 和控件补策略。
- 夹具是按方案描述和 `_debug/headless_homework.json` 的骨架写的。真实页面的大题指示是否在 `.layout-direction-container` 里还没核对过。如果不在块内，块级指示为空，对作答影响不大（单选仍判 `SINGLE_CHOICE`）。
- 听力作业现在也走逐块流程：3 块各问一次 AI，每块都带全部转写，靠本块指示里的「原卷第 x~y 题」说明对应。之前是整页 10 题一次问，实测时留意准确率有没有变化。
- 既有的慢点（本次没改）：词库选项若是 `div.option` 且没有 `.caption`，`VocabularyTestStrategy.can_parse` 会对每个选项等 5 秒找 caption。夹具里因此改用 `span.option`。若实测日志在选词填空块前停顿很久，就是这里。
- `.layout-container` 兜底可能让某些课程页（多个 layout 且有多篇材料或混排）也改走逐块流程，这是有意为之。如有回归，看日志里是否出现「检测到多题组页面」。
