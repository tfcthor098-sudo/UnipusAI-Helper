# 2026-12-15 拆分 `page_flow.py`（整理方案 05 第 4 项，纯搬家）

- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `e5c705c`
- **工作区状态**：代码、测试与文档在同一个提交里，推送到 fork。`GEMINI.md`、`docs/handoff/README.md` 中归档链接那一处，以及 `docs/plans/` 的归档移动，是别人的未提交改动，未动、未提交。
- **记录人**：Claude（方案：[../plans/2026-12-14_05_context-saving-cleanup.md](../plans/2026-12-14_05_context-saving-cleanup.md) 第二节）

## 1. 背景与问题

`unipus_helper/solver/page_flow.py` 有 1510 行，一个 `PageFlowMixin` 里混着页面状态、累积作答与预取、当前页阶段、多题组、杂项 5 类东西。改「当前页阶段」时，其他 4 类也得跟着读一遍。

## 2. 设计决策

- 只搬家，方法体一个字不改，只调整 import。用脚本按 AST 行号原样切出方法源码（含装饰器），各模块的 import 从 `page_flow` 原有 import 里按实际用到的名字挑。
- `_TabRun` 和 `_LOOP_CONTINUE` / `_LOOP_BREAK` 放进独立的 `tab_run.py`，`page_flow` 和 `multi_block` 都从这里导入，避免循环导入。
- 新 mixin 放在 `AISolver` 基类列表里 `PageFlowMixin` 后面；mixin 之间没有同名方法，顺序不影响 MRO 结果。
- 搬走的方法里只有 `page_nav.py`（`solve_current_page`）写了 `AISolver.xxx`，所以只有它加了 `AISolver = None` 占位，并登记进 `solver.py` 末尾的赋值列表。`page_flow.py` 留下的阶段方法仍在用，占位保留。
- `tests/test_multiblock_homework.py` 原来从 `page_flow` 导入 `_block_directions` / `_passage_embedded`，改成从 `multi_block` 导入；`page_flow` 不保留转发。

## 3. 改动清单与核心符号

| 文件 | 内容 | 行数 |
| --- | --- | --- |
| `solver/page_flow.py` → `PageFlowMixin` | 留下当前页阶段：`_process_current_tab_content`、`_enter_tab_content`、`_process_tab_page`、`_prepare_tab_page` … `_submit_or_finish_tab`，以及 `_prepare_answer`、`_extract_single_answer`、`_generate_questions_signature`、`_extract_passage` | 1510 → 779 |
| `solver/tab_run.py`（新） | `_TabRun`、`_LOOP_CONTINUE`、`_LOOP_BREAK` | 79 |
| `solver/multi_block.py`（新）→ `MultiBlockMixin` | `_find_page_blocks`、`_process_multi_block_page`、`_block_label`、`_answer_question_block`；模块函数 `_block_directions`、`_passage_embedded` | 157 |
| `solver/accumulation.py`（新）→ `AccumulationMixin` | `_is_skipped_record_only_page`、`_process_tab_with_accumulation`、`_prepare_media_prefetch`、`_start_answer_prefetch`、`_material_corpus`、`_normalize_for_match`（静态方法）、`_reorder_sorting_by_transcript`、`_keyword_positions` | 216 |
| `solver/page_nav.py`（新）→ `PageNavMixin` | `solve_current_page`、`_find_next_question_button`、`_generate_content_hash_from_direction`、`_generate_content_hash`、`_get_level1_tabs`、`_get_level2_tabs`、`_handle_confirm_dialog`、`_page_needs_answer`；`AISolver` 占位 | 335 |

- `solver/solver.py`：导入 3 个新 mixin 并加进 `AISolver` 基类；末尾赋值列表加 `page_nav`。
- `tests/test_multiblock_homework.py`：只改了一行 import。
- `docs/CODEBASE_GUIDE.md`：「AISolver 方法分布」表拆成 5 行，mixin 数量 9 → 12，「常见坑」和多题组段落里的文件名同步。

## 4. 验证与测试结果

- 搬家前后各用 `inspect.getsource` 记录 `AISolver` 上全部 186 个 solver 方法的源码，再加上 `_TabRun`、`_block_directions`、`_passage_embedded` 和两个 `_LOOP_*` 值，逐个比对：全部一致；`AISolver` 成员集合（241 个）前后一致；按预期搬走 20 个方法（accumulation 8、multi_block 4、page_nav 8）。
- 静态检查：5 个模块里用到的全局名都能找到，也没有多余的 import（只有一个误报，是方法内部定义的局部函数）。
- 全量：设 `UNIPUS_TEST_CHROMEDRIVER` 后 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`，739 项全部通过，数量与搬家前相同。
- 反证：从 `solver.py` 末尾的赋值列表里去掉 `_page_nav`，`test_solver_wiring` 有 2 项失败（点名 `page_nav`）；改回后通过。
- `python scripts/solver_method_map.py` 能查到新位置（如 `_answer_question_block  unipus_helper/solver/multi_block.py:144  MultiBlockMixin`）。
- 重打 exe：备份发布目录的 `config.json` 和 `logs\` 到 `logs\dist-backup\20261215_105038\` 后运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`。
- **未运行**：真实账号实测。纯搬家，下次正常跑任务就算验证。

## 5. 后续注意事项与待办

- 改当前页阶段只需读 `page_flow.py`（779 行）。多题组看 `multi_block.py`，预取和累积作答看 `accumulation.py`，确认弹窗、一二级 Tab 看 `page_nav.py`。
- 以后要 patch 这些方法用到的全局名（如 `AnswerPrefetch`、`WebDriverHelper`），patch 要打在方法现在所在的模块上。
- 方案 05 最后一项是第 5 项「`_find_containers` 改成步骤表」，风险中等，要做反证（调换步骤顺序应有用例失败）。
