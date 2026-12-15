# 2026-12-15 `_find_containers` 改成步骤表（整理方案 05 第 5 项）

- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `bbe2a11`
- **工作区状态**：代码、测试与文档在同一个提交里，推送到 fork。`GEMINI.md`、`docs/handoff/README.md` 中归档链接那一处，以及 `docs/plans/` 的归档移动，是别人的未提交改动，未动、未提交。
- **记录人**：Claude（方案：[../plans/2026-12-14_05_context-saving-cleanup.md](../plans/2026-12-14_05_context-saving-cleanup.md) 第五节）

## 1. 背景与问题

`QuestionParser._find_containers(root=None)` 有 190 行，是一长串「找到就返回」的判断（讨论板 → 角色扮演 → … → 兜底）。只想改其中一步，也得把整段读完，才能确认前面的步骤不会先把页面截走。

## 2. 设计决策

- 每一步拆成 `_containers_<步骤>(self, root) -> List[Any]`，返回空列表表示交给下一步。`_find_containers` 改成按类属性 `CONTAINER_STEPS`（步骤名、方法名、打印说明）循环，本体 12 行。
- 各步的方法体是从原来的分支原样搬出来的：选择器、可见性判断、哪里吞异常、哪里不吞，全都没改。只把原来分支末尾的「`if xxx: print(...); return xxx`」收进循环，打印文字逐字不变（`f"     {message.format(n=len(found))}"`；角色扮演原来不打印，表里写 `None`）。
- 讨论板不是「找到容器」的一步，而是「整页直接返回空」，所以留在循环前面，只在 `root is None` 时检查。
- `root is None` 与 `root` 不为空的差异原样保留：`record` / `reading` 整页时仍无参调用（测试替身是无参 lambda）；`banked_cloze` 整页只用 `safe_find_elements`，按块先 `safe_find_elements(parent=root)` 再退回 `_scoped_candidates`。
- 「独立选择题 ≥2 道才返回」「纯视频只返回第一个没有题目控件的」这两个条件留在各自的方法里，并写进方法说明。

## 3. 改动清单与核心符号

- `unipus_helper/question_parser.py`：新增 `QuestionParser.CONTAINER_STEPS`（15 步）和 15 个 `_containers_*` 方法；`_find_containers` 从 190 行缩到 12 行。
- `tests/test_find_containers_steps.py`（新增 10 项，全部离线）：
  - 固定表的顺序（`EXPECTED_ORDER`）、方法命名；
  - 每一步与它后面所有步骤同时命中时只返回它自己，并且后面的步骤不会被调用、打印文字与原来一致；
  - 什么都找不到时返回空列表、`root` 传给每一步；讨论板只在整页检查；
  - 独立选择题 ≥2 道才返回并按父容器去重；选词填空按块退回 `_scoped_candidates`、整页不退回；纯视频跳过带题目的容器；`record` / `reading` 整页无参调用。
- `docs/CODEBASE_GUIDE.md`：新增「题目容器查找步骤表」一节（15 步、各步要点、加新题型的做法），模块表和「按问题现象定位」指向它。

## 4. 验证与测试结果

- **随机差分**（临时脚本，未入库）：用 `importlib` 同时载入旧版和新版 `question_parser.py`，在同一个随机假页面上分别调用 `_find_containers`，比较返回的容器、打印内容和抛出的异常。两种分布共 25000 轮（5000 轮常规 + 20000 轮稀疏，覆盖全部 15 步和异常路径），0 轮不一致。
- **反证**：
  - 对调表里的 `choice` 和 `banked_cloze`。不设 Chrome 驱动时，新测试 8 项失败（`test_step_order_is_pinned` 和逐步优先级用例）。设了驱动时，没有新测试的版本也有 1 项失败（`test_multiblock_homework` 的 `test_whole_page_parse_flags_uncovered_blocks`），但它只在本地有 Chrome 时才跑，所以补了离线测试。
  - 把独立选择题条件改成 `>= 1`：`test_choice_needs_at_least_two_and_dedups_replies` 失败。
  - 两次都已改回。
- **全量**：设 `UNIPUS_TEST_CHROMEDRIVER` 后 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`，749 项全部通过（原 739 项 + 新增 10 项）。
- **测试里的打印断言**：grep 过，没有测试断言这些打印文字。打印逐字不变由随机差分保证。
- **重打 exe**：备份发布目录的 `config.json` 和 `logs\` 到 `logs\dist-backup\20261215_110418\`，再运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`。
- **未运行**：真实账号实测。**待真实账号实测各题型识别是否与以前一致**，看日志里「找到 N 道独立选择题」「找到 N 个选词填空容器」这类行，以及识别出的题型和题数是否和以前一样。

## 5. 后续注意事项与待办

- 加新题型：写 `_containers_xxx`，在 `CONTAINER_STEPS` 里插一行，同时更新 `tests/test_find_containers_steps.py` 的 `EXPECTED_ORDER` 和 CODEBASE_GUIDE 的步骤表。
- 整理方案 05 的 5 项都已完成。
