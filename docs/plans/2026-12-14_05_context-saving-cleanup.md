# 整理方案 05：让新对话更快定位代码、少读无关上下文

- **日期**：2026-12-14
- **基线**：`feat/fast-startup-and-study-features` @ `58abfd9`（「我的作业」多题组修复之后），全量单测 730 项通过
- **来源**：多题组修复（[../handoff/2026-12-14_11_homework-multiblock.md](../handoff/2026-12-14_11_homework-multiblock.md)）做完后的复盘。那次改动里，阅读量最大、最容易踩坑的地方就是下面 5 项。
- **目标读者**：新开对话的 Claude / Gemini。每项都能单独做、单独提交。

---

## 〇、建议顺序与通用要求

| 顺序 | 项 | 类型 | 风险 | 是否要重打 exe |
| --- | --- | --- | --- | --- |
| 1 | 四、`CODEBASE_GUIDE.md` 补「常见坑」（**2026-12-15 已完成**；README 第 87–100 行的规则已复制过去，README 里的删减留给第 2 项） | 只改文档 | 无 | 否 |
| 2 | 三、交接 README 瘦身（**2026-12-15 已完成**；170 → 80 行，原快照段在 `docs/handoff/archive/README_snapshot_2026-12-14.md`） | 只改文档 | 无 | 否 |
| 3 | 一、AI 上下文隔离收进 `ai_client`（**2026-12-15 已完成**，见 [../handoff/2026-12-15_01_ai-context-isolation.md](../handoff/2026-12-15_01_ai-context-isolation.md)） | 改代码（小） | 低 | 是 |
| 4 | 二、拆分 `page_flow.py`（**2026-12-15 已完成**，见 [../handoff/2026-12-15_02_split-page-flow.md](../handoff/2026-12-15_02_split-page-flow.md)） | 纯搬家 | 低～中 | 是 |
| 5 | 五、`_find_containers` 改成步骤表（**2026-12-15 已完成**，见 [../handoff/2026-12-15_03_find-containers-steps.md](../handoff/2026-12-15_03_find-containers-steps.md)；本方案全部完成） | 重构 | 中 | 是 |

先做 1、2：零风险，而且之后每次开新对话都受益。3 做完后再做 4，因为 4 要搬的代码里就有 3 改过的 `_answer_question_block`，先做 3 可以少搬一次。

每一项都要做到：

- 动手前跑 `git status` / `git diff --stat`。工作区可能有别人的未提交改动，不要覆盖、不要提交。截至本方案写成时有三处：`GEMINI.md`、`docs/plans/` 的归档移动，以及 `docs/handoff/README.md` 里第 88 行附近的归档链接。若 README 仍有别人的改动，只暂存自己的段落，做法见三、4。
- 文件一律用 LF，脚本写文件带 `newline='\n'` 或用 `write_bytes`。
- 测试必须在仓库根目录运行（测试会 `from test_task_safety import ...`，`python -m unittest tests.xxx` 会报找不到模块）：
  ```
  set UNIPUS_TEST_CHROMEDRIVER=D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe
  .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
  ```
  单跑一个文件用 `-p "test_multiblock_homework.py"`。
- 改代码的项：新增工作记录 `docs/handoff/2026-12-14_1x_*.md`，更新 README 快照与索引。备份发布目录的 `config.json` 和 `logs\` 后，运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 重打 exe，再把日志放回。
- 每项单独提交，推送到 `fork`（不推 origin，不开 PR）。

---

## 一、AI 上下文隔离收进 `ai_client`（`isolated_context`）

### 现状（事实）

- AI 上下文是 `OpenAICompatibleClient`（`unipus_helper/ai_client.py`）上的三个字段：`material_messages`（材料消息对，user + assistant）、`accumulated_passages`（材料 md5 前 16 位的集合）、`conversation_history`。
- `page_flow.py` 的 `_answer_question_block`（约第 522–567 行）直接读写这三个字段：保存外层上下文，清空后注入本块文章，`finally` 里再恢复。
  - 恢复时按内容前缀 `'【阅读材料'` 区分阅读材料和音视频转写，这个前缀在 `ai_client._add_context_if_new` 里定义，两处靠字符串约定耦合。
- **有两处靠列表对象是否同一个（`is`）判断上下文是否变了**，换成新列表就会重复转写或重复加载：
  - `solver/media.py:214`：`self._processed_audio_context is not self.ai_client.material_messages` 为真时清空已转写记录，导致音频被重新转写；
  - `solver/reading_context.py:301`：`_loaded_reading_context is not self.ai_client.material_messages` 同理，会导致重新加载隔壁原文。
  
  所以隔离时只能**原地** `materials[:] = ...`，不能重新赋值。这条约束现在只写在 `_answer_question_block` 的注释里。
- `ai_client.force_reset` 会给三个字段都赋新对象（换章节时这正是想要的效果）。`ask(remember=True)` 会把 `conversation_history` 截成最后 20 条，赋值成新列表。
- `answer_prefetch.py:15` 和 `page_flow._get_ai_response`（约第 930 行）会对比 `material_messages` 的快照，用来判断预取答案还能不能用。

### 做法

在 `OpenAICompatibleClient` 上新增上下文管理器，语义和 `_answer_question_block` 现在的写法完全一致：

```python
READING_LABEL = "阅读材料"   # _add_context_if_new 与隔离逻辑共用，替换掉散落的字符串

@contextmanager
def isolated_context(self, passage: str = "", *, inject: bool = True):
    """在一段隔离上下文里作答：对话历史清空；passage 非空时原地清空材料、只放这篇文章（inject=False 时只清空不注入）；
    退出时恢复外层材料、材料哈希和对话历史，块内新增的音视频转写保留，这篇文章不带出去。
    material_messages 必须原地修改：media.py / reading_context.py 用 `is` 判断上下文是否变化。"""
```

- `_answer_question_block` 改成：
  ```python
  with self.ai_client.isolated_context(block_passage, inject=not _passage_embedded(...)):
      for phase in (...): ...
  ```
  学习节奏等待（`_wait_for_reading_passage`）仍放在进入隔离之前。
- 区分阅读材料用 `READING_LABEL` 常量（`f'【{READING_LABEL}'`），不再在 `page_flow` 里写死字符串。
- 在 `ai_client.py` 的类说明里写明上面那条约束（`material_messages` 只能原地修改），并列出依赖它的两处。

### 测试

- 新增 `tests/test_ai_client_context.py`，直接用真实的 `OpenAICompatibleClient`（空配置时 `enabled=False`，不会建 OpenAI 客户端）。覆盖：
  - 进入后历史为空、只剩本篇文章，`inject=False` 时材料为空；
  - 无 passage 时保留外层材料；
  - 退出后外层材料、哈希、历史复原；
  - 块内新增的转写保留，文章不保留；
  - 列表对象从头到尾是同一个（`assertIs`）；
  - 块内抛异常也能恢复。
- `tests/test_multiblock_homework.py` 的 `FakeAI` 要能提供 `isolated_context`。最简单的办法是让 `FakeAI` 继承 `OpenAICompatibleClient`，只覆盖 `ask`。现有 7 项流程用例（含「外层残留材料不泄漏」「块内转写保留」）必须原样通过。
- 反证：把 `materials[:] = []` 改成重新赋值，`assertIs` 用例应当失败。

---

## 二、拆分 `page_flow.py`（纯搬家）

### 现状（事实）

`unipus_helper/solver/page_flow.py` 共 1541 行，一个 `PageFlowMixin` 里混着 5 类东西（行号以 `58abfd9` 为准）：

| 类别 | 方法（约行号） | 约行数 |
| --- | --- | --- |
| 页面状态 | `_TabRun`（27–95）、`_LOOP_CONTINUE` / `_LOOP_BREAK` | 70 |
| 累积作答与预取 | `_is_skipped_record_only_page`、`_process_tab_with_accumulation`（127–212）、`_prepare_media_prefetch`、`_start_answer_prefetch`、`_material_corpus`、`_normalize_for_match`、`_reorder_sorting_by_transcript`、`_keyword_positions`（115–317） | 200 |
| 当前页阶段 | `_process_current_tab_content` … `_submit_or_finish_tab`、`_prepare_answer`、`_extract_single_answer`、`_generate_questions_signature`、`_extract_passage`（318–1185、1375–1417） | 750 |
| 多题组 | `_block_directions`、`_passage_embedded`（模块函数）、`_find_page_blocks`、`_process_multi_block_page`、`_block_label`、`_answer_question_block`（96–113、409–567） | 180 |
| 杂项 | `solve_current_page`、`_find_next_question_button`、`_generate_content_hash_from_direction`、`_generate_content_hash`、`_get_level1_tabs`、`_get_level2_tabs`、`_handle_confirm_dialog`（106 行）、`_page_needs_answer`（1186–1541，不含 `_extract_passage`） | 310 |

改「当前页阶段」时，其他 4 类都得跟着读一遍。

### 做法

只搬家，方法体一个字不改（除了 import）：

- `solver/tab_run.py`：放 `_TabRun`、`_LOOP_CONTINUE`、`_LOOP_BREAK`。`page_flow` 和新模块都从这里导入，避免循环导入。
- `solver/multi_block.py` → `MultiBlockMixin`：放多题组的 4 个方法和 2 个模块函数。
- `solver/accumulation.py` → `AccumulationMixin`：放「累积作答与预取」一类。
- `solver/page_nav.py` → `PageNavMixin`：放「杂项」一类。
- `page_flow.py` 只留「当前页阶段」，目标约 800 行。
- `solver/solver.py`：把新 mixin 加进 `AISolver` 的基类列表（放在 `PageFlowMixin` 旁边）。新模块方法体里只要写了 `AISolver.xxx`，就要加模块级占位 `AISolver = None`，并登记进 `solver.py` 末尾的赋值列表。截至 `58abfd9`，要搬走的方法里只有 `solve_current_page` 用到（所以 `page_nav.py` 要占位），其余用到的地方都在留下的阶段方法里。

### 约束与避坑

- `tests/test_solver_wiring.py` 会检查：mixin 之间不能有同名方法；用了 `AISolver.xxx` 的模块要有占位并被赋值；`scripts/solver_method_map.py` 的静态结果与运行时一致。第 51 行断言 `unipus_helper.solver.page_flow` 在「使用 AISolver 名字的模块」里。留下的阶段方法仍会用到，这条断言保持有效。
- `REAL_METHODS`（`tests/test_task_safety.py`）只认方法名，不用改。但**不要把静态方法登记进去**：`functools.partial(getattr(AISolver, name), solver)` 会把 solver 当第一个参数传给静态方法。
- 测试里打到 `unipus_helper.solver.page_flow.X` 的 patch：截至 `58abfd9` 用 grep 没找到，搬家前再 grep 一次 `solver.page_flow`。
- 参考整理方案 01 的 4.3 的做法：搬家前后用 `inspect.getsource` 逐个比对方法源码，只允许 import 行不同；`AISolver` 上的成员集合前后一致。

### 验收

- 全量单测通过，数量不变；`scripts/solver_method_map.py` 能查到每个方法的新位置。
- 更新 `docs/CODEBASE_GUIDE.md` 的「AISolver 方法分布」表，以及「一般播放器当前页的处理流程」里的文件名。

---

## 三、交接 README 瘦身

### 现状（事实）

`docs/handoff/README.md` 共 170 行，每次开新对话都要读完：

- 「最近提交基线」（第 22 行起）列了从 `efbbffa` 到现在的二十多条提交，每条两到四行。这些内容和下面的「工作记录索引」大量重复。
- 「当前未提交改动」（第 75–86 行）实际是十几次交付的测试结论，堆在一起，其中一行就有几百字。
- 第 87–100 行是长期有效的规则（浏览器超时/断连、下拉选择不能自改文字、配置热更新、调试开关、`AISolver` 名字注入、未跟踪文件清单、本地测试提示）。它们和「当前状态」混在一起，不容易找。

### 做法

1. 「最近提交基线」只留最近 3 条，每条最多 2 行，并链接到工作记录。更早的条目已经在「工作记录索引」里，直接删掉。
   - 索引里没有对应记录的早期提交（如 `cb14055`、`efbbffa`、`4f853ca`、`1ea3422`、`0af29f6`），挪到新文件 `docs/handoff/archive/README_snapshot_2026-12-14.md`，原样保留删掉的整段，README 里留一行链接。
2. 「当前未提交改动」改写成 3 行以内：现在有什么没提交的、最近一次交付的测试数和待实测项。历史结论已经在各工作记录里，删掉。
3. 第 87–100 行的长期规则搬进 `docs/CODEBASE_GUIDE.md` 的「常见坑」一节（和第四项合并做）。README 只留一句「长期规则见 CODEBASE_GUIDE 的『常见坑』」，未跟踪文件清单和本地测试命令可以留在 README。
4. 在「记录规范与模板」里加一条：快照的「最近提交基线」只保留最近 3 条，新增一条就删掉最旧的。
5. **README 有别人的未提交改动时**，只暂存自己的改动：
   - 先 `git show HEAD:docs/handoff/README.md > tmp`，在 tmp 上做同样的编辑；
   - `git hash-object -w tmp` 得到哈希，再 `git update-index --cacheinfo 100644,<hash>,docs/handoff/README.md`；
   - 工作区那份同时包含别人的改动和自己的改动，别人那部分留在未暂存状态。
   
   若改动范围和别人的改动重叠（比如都在第 88 行），先问用户。

### 验收

- README 控制在 80 行以内。
- 删掉的每条信息都能在工作记录、索引、archive 快照或 CODEBASE_GUIDE 里找到（逐条核对后在提交说明里写明）。

---

## 四、`CODEBASE_GUIDE.md` 补「常见坑」

### 要写进去的条目（都是这次或之前实际踩过的）

1. **测试桩与 `REAL_METHODS`**：
   - `solver_stub()` 是 `MagicMock(spec=AISolver)`，没登记的 `self.xxx()` 返回 MagicMock，而 MagicMock 是真值，`len()` 为 0；
   - 静态方法不能登记（原因见第二项）。纯逻辑的辅助函数写成模块级函数（如 `_block_directions`），不要写成 mixin 的静态方法；
   - 判断「是不是列表」时用 `isinstance(x, (list, tuple))`，不要只看真假（`_find_page_blocks` 就是这样写的）。
2. **`WebDriverHelper.safe_find_element` 每个选择器等 5 秒**（`web_helper.py:103`，`WebDriverWait(..., 5)`），共 10 处调用。
   - 其中 `VocabularyTestStrategy._extract_options`（`parser_strategies/choice.py`）会对每个选项依次找 `OPTION_CAPTION`（3 个选择器）和 `OPTION_CONTENT`（5 个选择器）。选项是 `div.option` 且没有 `.caption` 时，15 个选项要等好几分钟。
   - 测试夹具里的词库选项用 `span.option` 避开。
   - 真实页面如果在选词填空前停很久，先查这里。修法另开任务，要实测，不在本方案范围。
3. **`material_messages` 只能原地修改**（见第一项）。第一项做完后，这条改成「用 `ai_client.isolated_context`」。
4. **`QuestionParser._find_containers` 的测试替身是无参 lambda**：整页解析必须调用无参的 `self._find_containers()`，按块解析才传 `root`。
5. **跑测试**：要在仓库根目录用 `discover -s tests`，不要在 `tests/` 里跑，也不要用 `tests.xxx` 模块名；无头 Chrome 用例要设 `UNIPUS_TEST_CHROMEDRIVER`；夹具用 `data:text/html` 加 `quote(html)` 加载。
6. **多题组页面**：块级 `_TabRun.scoped_material=True` 时不能整页重新解析，也不能补抓整页材料（已有段落，这里放个链接）。
7. 从 README 第 87–100 行搬来的长期规则（见第三项第 3 步）。

### 验收

- 「常见坑」放在 CODEBASE_GUIDE 前部（「先看哪个文件」之后），每条不超过 3 行，并标出代码位置。

---

## 五、`_find_containers` 改成步骤表（最后做）

### 现状（事实）

`QuestionParser._find_containers(root=None)`（`unipus_helper/question_parser.py` 第 420–611 行，约 190 行）是一长串「找到就返回」的判断，顺序是：

讨论板（仅整页）→ 角色扮演 → 词汇跟读 → 段落朗读 → 视频配音 → 跟读录音 → 自评清单 → 阅读问答 → 排序 → 独立选择题（≥2）→ 选词填空 → Self-check 勾选 → 纯视频 → `.layout-container` → 备用 `.layoutBody-container` / `.layout-reply-container` / `.reply-wrap` → `.question-common-abs-reply` 兜底。

只想改其中一步，也要把整段读完，才能确认前面的步骤不会先把它截走。

### 做法

- 每一步拆成一个小方法 `_containers_<name>(self, root) -> List[Any]`，返回空列表表示「交给下一步」。`_find_containers` 改成按一张有序表循环：
  ```python
  CONTAINER_STEPS = (
      ('role_play', '_containers_role_play', None),
      ('vocab_read_aloud', '_containers_vocab_read_aloud', '找到 {n} 个词汇跟读页'),
      ...
  )
  ```
- **行为必须逐字不变**：
  - 步骤顺序、每步的选择器、可见性判断、异常吞法、打印文字都不变（测试和日志排查都依赖这些打印，比如「找到 N 道独立选择题」）；
  - `root is None` 与 `root` 不为空的差异原样保留：讨论板只在整页检查；选词填空在整页时用 `safe_find_elements`，按块时先用 `safe_find_elements(parent=root)` 再退回 `_scoped_candidates`；
  - 「独立选择题」要求 ≥2 个才返回、「纯视频」只在没有题目控件时返回，这些条件不变。
- 在 `CODEBASE_GUIDE.md` 的题目解析部分放这张步骤表，以后加新题型只需在表里插一行，并写明插在哪一步之前。

### 约束与避坑

- `tests/test_task_safety.py`（约第 297、630、650 行）把 `parser._find_containers` 换成无参 lambda，所以 `_parse_all_once` 的调用方式不能变（见第四项第 4 条）。
- 搬完先 grep 测试里有没有断言这些打印文字，再确认全量单测通过，尤其是 `test_multiblock_homework`、`test_task_safety`、`test_dropdown_select`、`test_parser_strategies_package`。
- 反证：故意把表里两步的顺序对调（比如「独立选择题」挪到「选词填空」后面），应当有用例失败。没有用例失败就说明缺测试，先补上再提交。

### 验收

- `_find_containers` 本体 30 行以内；全量单测通过；重打 exe，并在交接记录里写明「待真实账号实测各题型识别是否与以前一致」。
