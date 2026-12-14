# 整理 01：拆小巨型函数与超大文件

- **日期**：2026-12-14
- **基线**：`feat/fast-startup-and-study-features` @ `8e34084`
- **状态**：4.1 已完成（`9cb1f34`、`ab9ffaf`、`06f5f66`、`08de563`，见文末「执行记录」与 [交接记录](../handoff/2026-12-14_06_split-process-current-tab-content.md)）。用户实测写作题 72 分，反馈目前无问题。4.3 已完成（`868c8a0`…`f5b0203`，见第 8 节与 [交接记录](../handoff/2026-12-14_07_split-answer-executor.md)），待真实账号实测。4.4 已完成（`b882abf`，见第 9 节与 [交接记录](../handoff/2026-12-14_08_split-parser-strategies.md)）；4.2 不排期
- **系列**：本文（01）→ [02 AISolver mixin 的跳转与测试桩](2026-12-14_cleanup-02_solver-mixin-lookup.md) → [03 换行符不统一](2026-12-14_cleanup-03_line-endings.md)
- **建议顺序**：03 → 02 → 01。03 最小且独立；02 决定了本文拆出来的方法怎么调用（见 4.1 的「测试桩陷阱」），所以要在本文之前做。

> 下面的行号都是基线 `8e34084` 的，动手前按方法名重新定位。

---

## 1. 现状（事实）

2026-12-10 的四步拆分只把代码**原样搬家**，函数没有拆小。用 `ast` 统计 `UnipusAI_Helper.py` 和 `unipus_helper/**/*.py`（共 57 个文件）的结果如下。

**超过 120 行的函数（12 个）**

| 行数 | 函数 | 位置 |
| ---: | --- | --- |
| 589 | `PageFlowMixin._process_current_tab_content` | `solver/page_flow.py:226-814` |
| 303 | `TaskFlowMixin.process_selected_tabs` | `solver/task_flow.py:26-328` |
| 212 | `PublishFlowMixin._publish_answer_group` | `solver/publish_flow.py:461-672` |
| 178 | `QuestionParser._find_containers` | `question_parser.py:243-420` |
| 163 | `OpenAICompatibleClient.ask` | `ai_client.py:119-281` |
| 157 | `PublishQuizMixin._publish_process_quiz` | `solver/publish_quiz.py:233-389` |
| 144 | `_scan_course_directory` | `course_catalog.py:368-511` |
| 143 | `PublishFlowMixin._process_publish_content` | `solver/publish_flow.py:36-178` |
| 137 | `ReadingContextMixin._load_reading_context` | `solver/reading_context.py:292-428` |
| 132 | `SubmitWaitMixin._wait_for_submit_complete` | `solver/submit_wait.py:16-147` |
| 130 | `TaskFlowMixin._process_selected_tab` | `solver/task_flow.py:754-883` |
| 120 | `TextInputStrategy.parse` | `parser_strategies.py:860-979` |

**超过 1000 行的文件**：`answer_executor.py` 2345、`parser_strategies.py` 2056、`ucampus_bot.py` 1478、`solver/publish_flow.py` 1234、`page_scripts.py` 1192（大部分是页面 JS 字符串）、`workbench_controller.py` 1189、`solver/page_flow.py` 1189、`content_handlers.py` 1154、`answer_api.py` 1116、`publish/executor.py` 1010。

重新统计用的脚本：

```python
import ast, pathlib
for f in [pathlib.Path('UnipusAI_Helper.py'), *pathlib.Path('unipus_helper').rglob('*.py')]:
    for n in ast.walk(ast.parse(f.read_text(encoding='utf-8'))):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.end_lineno - n.lineno >= 119:
            print(n.end_lineno - n.lineno + 1, f, n.name, n.lineno)
```

## 2. 实际代价（2026-12-14 两次修复中遇到的）

- **`_process_current_tab_content` 读不完**：两次修复（写入失败不再重问 AI、写作题扩写）都改在它的「普通题」分支（502-710 行）。要插这几行，得先读懂前面约 270 行建立的局部状态：整个函数有 **62 个局部变量**、**4 个闭包**（`note`、`update_submit_state`、`refresh_page_keys`、`track_blank_progress`）、**70 个 `return`、5 个 `continue`、4 个 `break`**。每次只能按 150~200 行一段分开读。
- **难判断新分支会不会漏掉某条提前返回的路径**：70 个 `return` 分散在一个 `while True` 里，加一个分支要逐个检查前后的 `return`/`continue`。
- **测试要伪造一整页流程**：6 个测试文件直接驱动这个函数（`test_task_safety` 3 处、`test_homework` 2 处，`test_issue75_fixes`、`test_legacy_question_progress`、`test_sso_relogin`、`test_writing_requirements` 各 1 处）。想测「写作题扩写后写入」这一小段，也得把解析、签名、提交按钮全部桩好。
- **`answer_executor.py`**：一个 `AnswerExecutor` 类 2297 行、91 个方法，录音、文本、下拉等题型挤在同一个文件里。不过找方法时按 `_fill_*` 前缀 grep 就能找到，这次的实际阻碍比 `page_flow` 小。

**推断**：`parser_strategies.py` 虽然有 2056 行，但它本身由 23 个互相独立的策略类组成（最大的 `MatchingStrategy` 325 行），按类名就能定位，这次没有造成阻碍。它排在最后。

## 3. 目标与边界

- **行为不变**：每一步都是搬家，加上必要的机械改写（局部变量改为状态对象的字段、`return`/`continue` 改为返回结果）。不顺手修 bug，发现问题另记下来。
- **每步单独提交**，每步之后全量单测通过（基线 580 项），数量只增不减。
- **衡量标准**：改一处逻辑时，只需要读一个 300 行以内的范围；拆出的单个方法不超过约 150 行。行数只是参考，不追求凑数。
- **不做**：不改调用方式和类的继承关系（那是 02 的事），不调整题型分派逻辑。

## 4. 方案

### 4.1 `_process_current_tab_content`（优先级最高）

**分段地图**（基线行号）

| 阶段 | 行号 | 行数 | 建议抽出的方法 |
| --- | --- | ---: | --- |
| 进入任务：停止检查、SSO、内容哈希与去重、Publish 分流、官方答案预查、低分重做准备 | 230-272 | 43 | `_enter_tab_content(...)`：返回「已处理/失败/继续」和初始状态 |
| 每页准备：停止、SSO 恢复、非录音页等待 | 275-315 | 41 | `_prepare_page(...)` |
| 解析与阅读材料、题目签名去重、进度登记 | 316-341 | 26 | `_parse_page(...)` |
| 本页闭包 `note` / `update_submit_state` / `refresh_page_keys` | 343-362 | 20 | 变成状态对象的方法（见下） |
| 特殊题型（内容处理器、自评） | 364-405 | 42 | `_run_special_handlers(...)` |
| 题目分组：普通题 / 录音题 / 跳过的录音题 | 407-435 | 29 | `_split_page_questions(...)` |
| 录音题逐条作答 | 436-500 | 65 | `_answer_record_questions(...)` |
| 普通题：官方答案 → 补材料 → 大块填空 → 预取或问 AI → 准备答案 → 写入 → 失败修正 | 502-710 | 209 | 拆成 3 个：`_answer_from_official_api(...)`、`_get_ai_response(...)`、`_write_answers(...)`（准备答案、写入、记录失败、二次修正都在这里） |
| 翻页、自定义提交、结束统计 | 712-809 | 98 | `_advance_or_submit(...)` |

**状态对象**：新增一个只在 `page_flow.py` 里使用的 `_TabRun`（dataclass），存这个任务跨页的状态：`chapter_name`、`tab_name`、`content_hash`、`page_num`、`total_answered`、`total_record_skipped`、`last_questions_signature`；再加一个 `_PageRun`，存本页的状态：`questions`、`directions`、`location`、`page_keys`、`filled_keys`、`total_questions`、`failed_questions` 等。4 个闭包变成 `_PageRun` 的方法。抽出的阶段方法统一接收 `(run, page)`，返回一个小结果值（`'next'`、`'stop'`、`'fail'`、`'done'`），代替原来散在各处的 `return False` / `continue` / `break`。`while True` 主循环留在 `_process_current_tab_content` 里，只负责按结果分派。拆完后这个函数预计 80~120 行（推断）。

**测试桩陷阱（必须先读）**：上面 6 个测试文件都用 `solver_stub()`（`MagicMock(spec=AISolver)`）作 `self`，调用 `AISolver._process_current_tab_content(stub, ...)`。拆出的方法如果写成 `self._answer_record_questions(...)`，在测试里会被 MagicMock 接住，返回一个 MagicMock，**真实逻辑根本不执行**。只要测试不检查那段的结果，就会照样通过，悄悄失去覆盖。两种做法任选其一：

1. 沿用现有写法 `AISolver._answer_record_questions(self, ...)`（`page_flow.py` 已有 `AISolver` 占位，见 02）；
2. 先做 02 的方案 B'，把拆出的方法登记到 `solver_stub()` 的「执行真实实现」名单里，再用 `self.xxx(...)`。

推荐第 2 种：拆出来的代码原本就是内联的，在测试里本来就跑真实逻辑，登记进名单后行为和现在完全一样。

**步骤**（每步一个提交）

1. **先确认覆盖**：`.venv` 里没有装 `coverage`（已确认）。可以临时 `pip install coverage`，跑上面 6 个测试文件，看 226-814 行里哪些分支没有覆盖。对没覆盖、又要搬动的分支（重点是提前 `return` 的路径），先补最少的测试。这一步只加测试，不动生产代码。
2. 引入 `_TabRun` / `_PageRun`，把闭包和局部变量改为字段访问，不抽方法。这一步风险最集中，单独提交，便于回退。
3. 从最独立的块开始抽：录音题（436-500）→ 翻页与提交（712-809）→ 特殊题型（364-405）→ 题目分组（407-435）。
4. 拆普通题块（502-710），拆成 3 个方法。这是这次两处修复所在的区域，拆完后在 `docs/CODEBASE_GUIDE.md` 的「AISolver 方法分布」里登记新方法。
5. 最后拆入口和每页准备（230-341）。
6. 收尾：全量单测；`git diff --color-moved=zebra` 检查是否只是移动；重打 exe 并跑 `--smoke-test`；请用户在一般播放器上实测一个普通任务和一个写作任务。

### 4.2 其他超过 120 行的函数

`process_selected_tabs`（303 行）、`_publish_answer_group`（212 行）等按同样的思路处理：先拆最独立的块，并用状态对象替代大量局部变量。它们这次没有造成阻碍，**不单独排期**。规则是：下次要改其中哪一个，就先在同一分支里用一个单独的提交把它拆小，再改逻辑。

### 4.3 `answer_executor.py`（2345 行）

方法本身已经按题型分成连续的块（基线行号）：

| 块 | 行号 | 约行数 | 主要方法 |
| --- | --- | ---: | --- |
| 入口 | 61-105 | 45 | `__init__`、`apply_config`、`execute` |
| 选择、排序、选词填空、填空 | 106-578 | 470 | `_fill_single_choice`、`_fill_sorting`、`_fill_banked_cloze`、`_fill_fill_in`、`_extract_answer_by_number` |
| 录音、朗读、角色扮演 | 579-1260 | 680 | `_answer_record`、`_answer_oral_aloud`、`_answer_vocabulary_read_aloud`、`_record_one_item`、`_answer_role_play` |
| 文本与 My voice | 1261-1636 | 375 | `_fill_text`、`_fill_text_input_verified`、`_upload_my_voice_answer_file`、`_create_my_voice_pdf` |
| 匹配 | 1637-1757 | 120 | `_fill_matching`、`_fill_paragraph_match` |
| 按钮与提交 | 1758-1830 | 75 | `_is_submit_button`、`submit` |
| 答案解析工具 | 1831-1938 | 110 | `_parse_choice_letters`、`_split_numbered_answers`、`_parse_banked_answer` |
| 下拉选择 | 1939-2204、2294-2344 | 320 | `_fill_dropdown_blanks`、`_select_dropdown_blank_once`、`_verify_dropdown_blanks`、`_force_select_by_js` |
| 听力填空 | 2205-2293 | 90 | `_fill_listening_fill_in` |

**建议**：参照 2026-12-10 第 4 步，拆成包 `unipus_helper/executor/`，每块一个 mixin（`record.py`、`text.py`、`dropdown.py`、`choice.py`、`matching.py`），`AnswerExecutor` 本体和 `execute` 留在 `answer_executor.py`，对外的导入路径不变。

与 `AISolver` 不同，测试里**没有** `MagicMock(spec=AnswerExecutor)` 桩（已确认），都是真实实例 `AnswerExecutor(MagicMock())`，所以 `self.xxx` 不会被吞掉，02 的问题在这里不存在。

要处理的是 patch 目标：测试里有 13 处 patch 打在 `answer_executor` 模块上（10 处 `patch.object(answer_executor, ...)`、2 处 `answer_executor.time.sleep`、1 处 `answer_executor.window_guard`）。哪个方法搬到哪个模块，对应的 patch 就要改到那个模块。

**优先级**：中。录音块（680 行）和下拉块（320 行）最值得先搬。

### 4.4 `parser_strategies.py`（2056 行）

已经是 23 个独立的类，优先级最低。真要拆，就按题型族拆成包 `parser_strategies/`（`choice.py`、`fill.py`、`record.py`、`matching.py`、`text.py`），在 `__init__.py` 里重新导出全部类名，保证 `from unipus_helper.parser_strategies import XxxStrategy` 不变。

## 5. 验收标准

- `_process_current_tab_content` 主体不超过约 120 行，拆出的方法每个不超过约 150 行。
- 全量单测通过，数量不少于基线 580 项。新增的覆盖测试单独计数。
- `git diff --color-moved` 显示的除了移动，只有状态对象改写和返回值分派。
- 已重打 exe，`--smoke-test` 退出码为 0。
- 用户在一般播放器上实测：普通选择/填空任务、写作任务、含录音题的任务各一个，日志与拆分前一致。
- `docs/CODEBASE_GUIDE.md` 和 `docs/handoff/` 已同步更新。

## 6. 风险与注意

- **行为漂移**集中在第 2 步（局部变量改为字段）和提前返回的路径上。所以第 1 步要先补齐覆盖。
- **patch 目标失效**：目前没有测试 patch `unipus_helper.solver.page_flow` 的模块全局名（已确认），拆出的方法只要留在 `page_flow.py` 就不涉及这个问题。如果挪到别的模块，要检查调用方模块上的 patch。
- **与其他会话冲突**：大块搬家会和任何正在改 `page_flow.py` / `answer_executor.py` 的会话冲突（包括 Gemini）。动手前先确认没有其他会话在改这两个文件。每步都要尽快提交，不要长时间留着未提交的改动。
- **回退**：每步一个提交，出问题就 `git revert` 那一步，不影响前面的步骤。

## 7. 执行记录（2026-12-14，4.1）

| 步骤 | 提交 | 内容 | 全量单测 |
| --- | --- | --- | ---: |
| 1 补覆盖 | `9cb1f34` | 新增 `tests/test_page_flow_paths.py`（73 项）；`page_flow.py` 覆盖率 40% → 60%，函数内只剩个别单行分支没覆盖 | 664 |
| 2 状态对象 | `ab9ffaf` | 引入 `_TabRun`，局部变量和 `note` 等 3 个闭包收进去（`track_blank_progress` 仍是闭包，改调 `run.note`）；改写时漏了 3 处 `prefetch = None`，其中 2 处原有测试抓不到，为此补了 2 项测试 | 666 |
| 3 抽阶段方法 | `06f5f66` | 主函数 589 → 25 行，拆出 11 个阶段方法 | 666 |
| 4 拆普通题 | `08de563` | `_answer_normal_questions` 212 → 13 行，拆成 5 个子方法加 `_prepare_answer`；录音题、普通题外层的 `if` 改为提前返回；补 2 项测试 | 668 |

**和方案不同的地方**

- **只用一个 `_TabRun`，没有另建 `_PageRun`**：页面级字段每页都会重新赋值，分成两个对象反而要多传一个参数。
- **结果值沿用 `None`、`True`/`False` 加两个循环常量**，没有改成 `'next'`、`'stop'`：
  - `True` 和 `False` 本来就是这个函数的返回值，直接透传，不需要再翻译一层；
  - `_LOOP_CONTINUE` / `_LOOP_BREAK` 只对应逐页循环这一层的 3 处 `continue` 和 2 处 `break`（内层 `for` 里的不变）。
- **拆出的方法比方案多**：
  - 翻页与提交拆成 `_submit_self_check_page`、`_go_to_next_page`、`_submit_or_finish_tab`；
  - 普通题拆成 5 个子方法加 `_prepare_answer`，不是 3 个；
  - 第 5 步（入口和每页准备）在第 3 步里一起做了。
- **`coverage` 没装进 `.venv`**：用 `pip install --target` 装在临时目录，通过 `PYTHONPATH` 使用，不改项目依赖。
- **没用 `git diff --color-moved` 检查**，改用更严格的办法：
  - 把新旧代码去掉缩进后按行做多重集比对；
  - 第 3、4 步的差异只有方法头、文档字符串、`return None` / 循环常量、阶段分派，以及参数改读 `run` 字段。
- **故意改坏代码，确认测试能发现**：
  - 第 1 步：把 4 处停止检查后的 `return False` 改成 `pass`，都有测试失败；
  - 第 4 步：去掉每页清空 `run.ai_response`、去掉 `_prepare_ai_context` 的提前返回、去掉录音题的提前返回、`_prepare_answer` 不登记进 `REAL_METHODS`，都有测试失败。

**拆完后**：最长的方法是 `_answer_record_questions`，69 行。改普通题写入逻辑时，只需要读 `_write_answers` 和 `_prepare_answer`（约 85 行）。

## 8. 执行记录（2026-12-14，4.3）

按块一个提交，每步后全量单测通过：

| 提交 | 搬出的块 | `answer_executor.py` 行数 | 测试改动 |
| --- | --- | --- | --- |
| `868c8a0` | 录音 → `executor/record.py` `RecordMixin`（33 个成员） | 2345 → 1653 | 新增 `test_executor_mixins.py`（3 项）；两个下拉测试去掉不起作用的 `WebDriverWait` patch |
| `1ca2c49` | 下拉 → `executor/dropdown.py` `DropdownMixin`（15 个） | → 1329 | `_dismiss_open_dropdowns`、`window_guard`、`ActionChains` 的 patch 改打到 `executor.dropdown` |
| `c6eaf39` | 文本与 My voice → `executor/text.py` `TextMixin`（13 个） | → 961 | 两处 `time.sleep` patch 改到 `executor.text` |
| `92ce1d8` | 选择、排序、各类填空 → `executor/choice.py` `ChoiceFillMixin`（16 个） | → 495 | 无 |
| `f5b0203` | 匹配 → `executor/matching.py` `MatchingMixin`（4 个）；整理模块说明与基类顺序 | → 382 | 无 |

**和方案不同的地方**

- **听力填空并入 `choice.py`**：方案的表里它单独一块，只有 90 行，和填空放在一起。
- **几个方法留在本体**：
  - 「答案解析工具」和按题号截取答案没有拆出去；
  - `_strip_given_prefix`、`_clean_direct_text_answer` 也留在本体。

  原因是这些方法要么被其他模块按类名调用，要么被多个题型共用，留在本体就不用改调用方。
- **一处机械改写**：mixin 模块不能导入 `AnswerExecutor`（会循环导入），所以 `_dropdown_display_text` 里的 `AnswerExecutor._dropdown_display_state` 改成了 `DropdownMixin._dropdown_display_state`。
- **方案说「13 处 patch」，实际需要改的是 11 处**：
  - 6 处 `_dismiss_open_dropdowns`；
  - 1 处 `window_guard`；
  - 2 处 `ActionChains`；
  - 2 处 `time.sleep`。

  另外 2 处 `WebDriverWait` patch 原来就打在下拉代码用不到的名字上，不起作用：在基线代码上去掉它们，测试照样通过，所以直接删掉了。

**怎么确认是纯搬家**

- 用脚本按 AST 搬移，再逐成员比对源码：拆分前 `AnswerExecutor` 有 104 个成员，拆分后本体和 5 个 mixin 加起来正好 104 个，除上面那一行外逐字一致。
- 本体删掉了不再用到的导入，打在旧模块上的 patch 会直接报错，不会悄悄失效。
- 下拉模块里的 `_dismiss_open_dropdowns` 和 `ActionChains` 临时换成一调用就报错的版本，打了 patch 的测试仍全部通过，确认 patch 打到了下拉代码。
- 护栏测试用 3 种改坏方式各验证了一次：
  - mixin 里重复定义本体的方法；
  - mixin 里写 `AnswerExecutor.xxx`；
  - 去掉基类。

**拆完后**：最大的是 `record.py`（713 行），其余都不到 500 行。改某个题型的填答时，只需要打开对应的一个文件。

## 9. 执行记录（2026-12-14，4.4）

一个提交 `b882abf`。`parser_strategies.py`（2055 行、23 个类）原样拆成包 `parser_strategies/`，`__init__.py` 重新导出全部类并写了 `__all__`：

| 子模块 | 类 | 行数 |
| --- | --- | ---: |
| `choice.py` | 排序、词汇测试、标准选择（3 个） | 210 |
| `fill.py` | 选词填空、听力填空、填空、下拉（4 个） | 477 |
| `record.py` | 角色扮演、词汇跟读、朗读、录音、配音（5 个） | 292 |
| `text.py` | My voice、文本输入、通用回复（3 个） | 485 |
| `matching.py` | 段落匹配、匹配（2 个） | 416 |
| `content.py` | 讨论区、自评、音频、视频、单词卡、自查清单（6 个） | 238 |

**和方案不同的地方**

- **多了一个 `content.py`**：方案只列了 5 个子模块，但有 6 个类解析的是非常规作答内容（讨论区、自评、音视频、单词卡、自查清单），放进哪个题型都不合适，所以单独成一个文件。
- **下拉放进 `fill.py`**：没有像 4.3 那样单独成文件，因为解析策略只有一个类。
- **一处机械改写**：
  - 原代码里 `MatchingStrategy` 调用了 `GenericReplyStrategy._hint_before(inp)`，而 `GenericReplyStrategy` 又大量借用 `MatchingStrategy` 的静态方法，两者互相引用。
  - `GenericReplyStrategy._hint_before` 只有一行 `return MatchingStrategy._hint_before(inp)`，所以把这处调用改成直接调 `MatchingStrategy._hint_before(inp)`，结果完全一样。
  - 改完后 `matching` 不再依赖 `text`，避免循环导入。

**怎么确认是纯搬家**

- 逐类比对源码：23 个类一个不少，除上面一行外逐字一致。
- 测试里没有 patch 打在 `parser_strategies` 的模块全局名上（已 grep 确认），所以不需要改 patch 目标。
- 新增护栏 `tests/test_parser_strategies_package.py`，用两种改坏方式各验证了一次：
  - 从 `__all__` 里去掉一个类；
  - 子模块改成从包根导入。后者会直接触发包初始化到一半时的导入错误。
- `QuestionParser(None).strategies` 仍是 23 个，分别来自 6 个子模块。主模块里的 `GenericReplyStrategy` 和子模块里的是同一个对象。
