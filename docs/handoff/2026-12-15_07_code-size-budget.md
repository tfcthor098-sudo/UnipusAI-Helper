# 2026-12-15 代码体量预算护栏与拆分手册

- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `2eb2ebe`
- **工作区状态**：已提交 `98592e9`（规则、脚本、测试、文档），本记录随下一个提交；都推送到 fork。Gemini 未提交的写作题改动（`prompt_builder.py`、`reading_context.py`、`writing_rules.py`、`tests/test_writing_requirements.py`、`CODEBASE_GUIDE.md` 第 73 行、README 两处）和 `GEMINI.md`、`docs/plans/` 的归档移动都没动、没提交。
- **记录人**：Claude

## 1. 背景与问题

前几轮拆分（根模块拆包、`answer_executor`、`parser_strategies`、`page_flow`、`_find_containers`）都是事后发现「太大、难改」才排期。用户担心代码会一直膨胀，希望固定规则：膨胀到一定程度就再次拆分。

事实：`page_flow.py` 在 12-10 拆分后 4 天里从 1144 行涨到 1541 行；建预算时生产代码超过 1000 行的文件有 7 个，超过 150 行的函数有 4 个。但体量和痛点不完全对应：12-10 以来 `page_flow.py`（787 行）改了 11 次，`publish_flow.py`（1233 行）、`answer_api.py`（1115 行）各只改了 1 次。

## 2. 设计决策

- **触发靠测试，不靠 skill**：skill 只在被调用或模型觉得相关时加载，不会自己去量文件；`.claude/skills/` 对 Gemini 也不可见。全量单测是两边交付前都必跑的，所以把阈值做成 `tests/test_code_size_budget.py`。规则写进 `AGENTS.md`（`GEMINI.md` 用 `@./AGENTS.md` 导入，两边都读得到）。
- **阈值**：文件 1000 行（用户定，最初提议 800 被认为太紧）、函数 150 行（沿用整理方案 01「单个方法不超过约 150 行」）。只管 `UnipusAI_Helper.py`、`unipus_helper/`、`scripts/`；`tests/` 和根目录本地调试脚本不管。
- **存量不强拆**：已超标的 7 个文件、4 个函数登记进 `scripts/size_budget.json`，上限 = 当时行数 + 余量（文件 +100、函数 +30），`reason` 必填。
- **上限只收不放**：实际比上限少出 200 行（函数 60 行）以上要调低，回到默认上限以内要删掉条目，条目对应的文件 / 函数不存在了也要删。防止拆小后余量越攒越多。
- **超预算 ≠ 当场拆**：当次业务改动照常做完，同一提交里调高预算并写原因，交付时报告；拆不拆由用户定，要拆先写 `docs/plans/` 方案，再按 `docs/SPLITTING.md` 单独提交。这样不会把重构和行为改动混在一个提交里，也不会在修 bug 时擅自大拆。
- **按热度挑拆分对象**：`scripts/size_report.py` 按「行数 × 近 N 天修改次数」排序，只拆经常改的热点。
- 扫描逻辑放在 `scripts/size_report.py`，测试用 `importlib` 加载（与 `test_solver_wiring` 加载 `solver_method_map.py` 的方式一致），测试本身不调 git，CI 上也能跑。

## 3. 改动清单与核心符号

| 文件 | 内容 |
| --- | --- |
| `scripts/size_report.py`（新） | `source_files`、`function_lengths`（限定名 `Class.method` / `outer.inner`）、`scan`（返回文件行数和 `路径::限定名` 函数行数）、`load_budget`、`check`（返回问题列表，每条带处理办法）、`commit_counts`（`git log --since`）、`report`；命令行 `--check` / `--days` / `--top` |
| `scripts/size_budget.json`（新） | `file_limit` 1000、`file_max_slack` 200、`function_limit` 150、`function_max_slack` 60；登记 7 个文件、4 个函数 |
| `tests/test_code_size_budget.py`（新，14 项） | `RepositoryBudgetTests`（真实仓库在预算内、扫描范围、默认阈值）、`BudgetRuleTests`（超标、登记、上限、reason、收紧、删除条目、函数规则）、`ScanTests`（限定名、扫描范围不含 tests 和根目录脚本） |
| `docs/SPLITTING.md`（新） | 拆分手册：触发、超预算怎么办、拆分原则、文件级纯搬家 10 步、函数级拆分、已有护栏一览、历次拆分记录 |
| `.claude/skills/split-module/SKILL.md`（新） | 只做入口：看到超预算报错或要拆分时，指向 AGENTS.md 和 SPLITTING.md |
| `AGENTS.md` | 新增「代码体量与拆分」三条 |
| `docs/CODEBASE_GUIDE.md` | 「调试与验证建议」第 6 条、「主要测试分布」加一行 |

登记的存量超标项（建预算时的行数 → 上限）：

- 文件：`ucampus_bot.py` 1477 → 1577、`solver/publish_flow.py` 1233 → 1333、`workbench_controller.py` 1222 → 1322、`page_scripts.py` 1191 → 1291、`content_handlers.py` 1153 → 1253、`answer_api.py` 1115 → 1215、`publish/executor.py` 1009 → 1109（都在 `unipus_helper/` 下）。
- 函数：`TaskFlowMixin.process_selected_tabs` 303 → 333、`PublishFlowMixin._publish_answer_group` 212 → 242、`OpenAICompatibleClient.ask` 163 → 193、`PublishQuizMixin._publish_process_quiz` 157 → 187。

## 4. 验证与测试结果

- 新测试：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_code_size_budget.py"`，14 项通过。
- 反证（只改预算表或加临时文件，跑真实仓库那一项，结束后恢复）：新文件 1001 行、新函数 151 行、登记文件上限改成低于实际、上限余量调到 223 行、`reason` 置空、删掉 `answer_api.py` 的登记，6 种情况都失败且提示对应处理办法；恢复后通过，没有残留文件。
- 用 `git archive HEAD` 导出的快照（不含 Gemini 未提交的改动）核对，同样在预算内（78 个文件、1202 个函数）。
- 全量：设 `UNIPUS_TEST_CHROMEDRIVER` 后 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`，780 项全部通过（含无头 Chrome；当时工作区带着 Gemini 未提交的写作改动）。
- `python scripts/size_report.py` 输出正常；`--check` 返回 0。
- **未重打 exe**：没有改打包进 exe 的代码（`unipus_helper/` 和 `UnipusAI_Helper.py` 都没动；`.spec` 里 `scripts/` 只打包 `smoke_test_frozen.py`）。
- **未运行**：真实账号实测（不涉及运行时行为）。

## 5. 后续注意事项与待办

- 最接近默认上限的文件：`native_ui.py` 978 / 1000（12-10 以来改了 10 次），下次往里加功能很可能触发；`homework.py` 880 / 1000。
- 登记文件的余量都只有 100 行，`workbench_controller.py`（近 30 天改 11 次）最可能先撞上限。按规则当次改动可以调高并写原因，然后问用户要不要拆。
- 改函数或文件名时，预算表里的键要跟着改（测试会提示「已经不存在」）。
- 阈值和余量都在 `scripts/size_budget.json` 里，调整时同步改 `AGENTS.md`、`docs/SPLITTING.md` 和 `tests/test_code_size_budget.py` 的 `test_budget_defaults`。
