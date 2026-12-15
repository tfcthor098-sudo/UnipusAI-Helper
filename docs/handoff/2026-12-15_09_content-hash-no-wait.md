# 2026-12-15 纯讲解页生成内容标识空等 15 秒

- **日期**：2026-12-15
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `50b97e3`
- **工作区状态**：代码已提交 `86a0062`
- **记录人**：Claude（问题由 Gemini 在 [../plans/2026-12-15_02_icorrect-submit-wait-and-diag-fix.md](../plans/2026-12-15_02_icorrect-submit-wait-and-diag-fix.md) 第 1.1 节记为「低优可选」、3.3 节推迟，本次单独处理）

## 1. 背景与问题

日志 `ucampus_2026-12-15_12-44-49.log` 第 1、5 项（`Structure analysis · Learning`、`Learning · Learning`）在「新增材料（…字符）」和「内容标识: …」之间各停了 15 秒（`12:56:20 → 12:56:35`、`13:06:35 → 13:06:50`）。这两页是纯讲解页，最后按设计归为「已跳过（无需作答）」，这 15 秒纯属浪费。

## 2. 根因与设计决策

- `PageFlowMixin._enter_tab_content` 生成去重键时调用 `PageNavMixin._generate_content_hash_from_direction()`，里面用 `WebDriverHelper.safe_find_element` 依次找 `.abs-direction`、`.layout-direction-container`、`.direction-container`。`safe_find_element` 对每个选择器 `WebDriverWait(..., 5)`，纯讲解 / 范文页没有说明节点，3 × 5 = 15 秒。只有第二、三个选择器的普通题页也会白等 5～10 秒。
- 「处理当前页面」用的 `_generate_content_hash()`（`.abs-direction`、`.layout-direction-container`、`.discussion-title`）是同一写法、同一问题，一并修改。
- 不需要等：走到这一步之前，页面已经点开并等过 3 秒、做过 SSO 检查，`_process_tab_with_accumulation` 也已跑过官方答案预判（`parser.parse_all()`）、音视频预处理、阅读节奏等待和材料提取；而且说明节点只是去重键 `章节|任务名|一级序号|二级序号|说明` 的最后一段，前面几段已能区分任务。`solve_current_page` 在说明取不到时还会退到题目 / 正文哈希，再取不到就用时间戳。
- 新增模块函数 `_visible_direction_now(driver, selectors)`：用不等待的 `WebDriverHelper.safe_find_elements` 按选择器优先级取第一个可见节点。写成模块函数而不是 mixin 方法，免得动 `AISolver` 占位与 `REAL_METHODS` 接线。
- 与旧行为的细微差别：旧写法只看每个选择器在 DOM 里的第一个节点，它隐藏就换下一个选择器；新写法取该选择器下第一个**可见**的节点。真实页面里同一选择器前面藏着旧节点时，新写法拿到的说明更对。`safe_find_elements` 遇到异常会打印「操作失败」并换下一个选择器，旧写法在这里静默返回 `empty`，结果一样。

## 3. 改动清单与核心符号

- `unipus_helper/solver/page_nav.py`：新增 `_visible_direction_now`；`PageNavMixin._generate_content_hash_from_direction`、`PageNavMixin._generate_content_hash` 改用它（选择器、哈希算法、返回值不变）。
- `tests/test_content_hash_no_wait.py`（新增 11 项）：离线 8 项（假 driver，断言不构造 `WebDriverWait`、选择器查询顺序、优先级、同选择器先隐藏后可见、空白说明返回 `empty`、Publish 页只用 URL 不查 DOM、当前页哈希退到题目和正文）；无头 Chrome 3 项（真实页面计时 < 3 秒：无说明节点的讲解页、先隐藏后可见的容器、当前页哈希退到正文）。
- `docs/CODEBASE_GUIDE.md`：「常见坑」里 `safe_find_element` 调用数 10 → 8，补上内容标识的改法与「页面已解析过只确认有没有节点时用 `safe_find_elements`」；`page_nav.py` 一行补上 `_visible_direction_now`。

## 4. 验证与测试结果

- 新增测试：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_content_hash_no_wait.py"`（设置 `UNIPUS_TEST_CHROMEDRIVER`）→ 11 项通过。
- 反证：在临时脚本里把 `_visible_direction_now` 换回 `WebDriverHelper.safe_find_element`（不改仓库文件）→ 8 项失败，其中无头 Chrome 两项实测各等 15.2 秒，与日志现象一致。
- 全量：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（含无头 Chrome）→ 804 项通过（含 `test_code_size_budget`、`test_solver_wiring`）。
- `scripts/size_report.py`：全部在预算内（`page_nav.py` 346 行）；改动文件全为 LF。
- 打包：打包前确认打包版未运行，并把 `config.json` 与 `logs\`（33 项）备份到 `D:\tmp_unipus_backup_20261215_hashfix\`；`build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 构建成功、EXE 自检通过（Torch 2.15.0+cpu，Whisper 20250625），`config.json` 与备份一致，`logs\` 已从备份补回（33 项）。
- **未运行**：真实账号跑含 `Learning` / `Sample` 讲解页的课程任务。

## 5. 后续注意事项与待办

- **待真实账号实测**：跑到纯讲解页时，「新增材料」与「内容标识」两行之间应不再停 15 秒；普通题页的「内容标识」照常打印、去重照常（同一任务不会被误判「已处理过，跳过」）。
- 剩下 8 处 `safe_find_element` 仍是每个选择器等 5 秒；遇到别的「某两行日志之间固定停 5 / 10 / 15 秒」先查这些调用。
