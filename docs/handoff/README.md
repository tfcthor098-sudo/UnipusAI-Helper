# 项目交接与工作记录（Handoff）

本目录用于记录**每次代码修改后的工作交接文档**，帮助新开对话的模型（Gemini / Claude）在几分钟内接手项目，而不必每次都从头通读整个代码库。

- **静态架构与问题定位入口**：见 [../CODEBASE_GUIDE.md](../CODEBASE_GUIDE.md)
- **协作与交付总则**：见 [../../AGENTS.md](../../AGENTS.md) 与 [../../GEMINI.md](../../GEMINI.md)

---

## 新开对话快速上手顺序

1. 先读本文件的「当前项目状态快照」与「工作记录索引」中最近 1~2 条记录。
2. 跑一次 `git status` 与 `git diff --stat`，确认工作区当前分支与未提交改动（可能来自用户或另一位助手，切勿覆盖或清理）。
3. 结合 [../CODEBASE_GUIDE.md](../CODEBASE_GUIDE.md) 按模块和函数名直接定位，仅按需读取相关代码片段。

---

## 当前项目状态快照

- **最后更新**：2026-12-14
- **当前分支**：`feat/fast-startup-and-study-features`
- **最近提交基线**：
  - 下一提交：「我的作业」多题组页面（一页平铺多个 `.question-basic` 大题块）不再漏题、不再错配阅读材料（见 [2026-12-14_11_homework-multiblock.md](2026-12-14_11_homework-multiblock.md)）。
    - `QuestionParser.find_question_blocks` / `parse_block` 按块解析，任一块没认全就停止，不问 AI、不提交；整页 `parse_all` 加未覆盖大题块守卫；
    - `_process_multi_block_page` 逐块隔离材料与对话，各问一次 AI，全部填完再统一提交；`_extract_passage` 支持按块读取，整页读取时合并多篇材料；
    - 修了段落匹配 `<p>` 分段丢全文、选词填空 `.comp-abs-input` 兜底、跨块串用指示（「Read the passage」被判成听力）；提交前打印题卡完成度；
    - 方案由用户提供；待真实账号实测（`阅读5-Book 1` 等）。
  - 下一提交：运行日志复制体验升级（见 [2026-12-14_10_log-copy-ux.md](2026-12-14_10_log-copy-ux.md)）。
    - 新增分裂复制按钮（AI 排查包、全部时间线、最近 50/200 条、导出、打开日志目录）、行尾悬停复制、右键菜单（单行、仅正文、±10 条跨区上下文；多选时保留选区）、列表/文本模式（文本模式有选区或不在底部时不覆写）；
    - 工具栏按宽度分四档（`logToolsTier`），960px 下切换收进 ▾ 菜单；
    - 方案由 Gemini 撰写；待真机实测外观与文件对话框。
  - 下一提交：旧版播放器（`_explorationpc_default` / `course-v2`）低分重做时，页面本来就可直接作答（有「作答详情」、可用的「提 交」和作答控件），不再误判「未确认重新作答入口」（见 [2026-12-14_09_explorationpc-direct-redo.md](2026-12-14_09_explorationpc-direct-redo.md)）。
    - 新增只读检测 `DIRECT_REDO_READY_JS` / `_check_direct_editable_redo_page`，返回 `'direct_editable'` 时直接放行；
    - 「提交」仍不进 `REDO_LABELS`，绝不当重做按钮点；
    - 方案由 Gemini 撰写；待真实账号实测。
  - `b882abf` + 下一提交：整理方案 01 的 4.4，`parser_strategies.py` 按题型拆成包 `parser_strategies/`（见 [2026-12-14_08_split-parser-strategies.md](2026-12-14_08_split-parser-strategies.md)）。
    - 23 个策略类分到 `choice`、`fill`、`record`、`text`、`matching`、`content` 六个子模块，包根重新导出全部类，导入语句不变；
    - 新增护栏 `tests/test_parser_strategies_package.py`；
    - 纯搬家，只有一行改成直接调用被转发的方法；待真实账号实测。
  - `868c8a0` → `1ca2c49` → `c6eaf39` → `92ce1d8` → `f5b0203` + 下一提交：整理方案 01 的 4.3，`AnswerExecutor` 按题型拆成 mixin（见 [2026-12-14_07_split-answer-executor.md](2026-12-14_07_split-answer-executor.md)）。
    - `answer_executor.py` 2345 → 382 行，作答方法搬到 `unipus_helper/executor/` 的 `choice`、`record`、`text`、`matching`、`dropdown`；
    - 对外导入路径不变；新增护栏 `tests/test_executor_mixins.py`；
    - 纯搬家，104 个成员逐个比对，只有一行改了类名引用；待真实账号实测。
  - `9cb1f34` → `ab9ffaf` → `06f5f66` → `08de563` + 下一提交：整理方案 01 的 4.1，拆分 `_process_current_tab_content`（见 [2026-12-14_06_split-process-current-tab-content.md](2026-12-14_06_split-process-current-tab-content.md)）。
    - 主函数 589 → 25 行，状态收进 `_TabRun`，拆成十几个阶段方法，最长 69 行；
    - 新增 `tests/test_page_flow_paths.py`（77 项），固定各条提前返回、翻页和提交路径；
    - 只调整结构，行为不变；用户实测写作题得 72 分，反馈目前无问题。
  - `5b22986` + 下一提交：整理方案 02（见 [2026-12-14_05_solver-wiring-guard.md](2026-12-14_05_solver-wiring-guard.md)）。
    - `tests/test_solver_wiring.py` 检查 AISolver 占位的赋值、mixin 之间没有同名方法；
    - 新增 `scripts/solver_method_map.py`，查方法所在的文件和行号；
    - `solver_stub()` 新增 `REAL_METHODS` 名单，名单里的方法经 `self` 调用时走真实实现；
    - 只改了测试、脚本和文档。
  - `aebe270`：整理方案 03：工作区换行符统一为 LF。新增 `.gitattributes` 的 `* text=auto eol=lf` 和 `.editorconfig`；新增 `scripts/normalize_eol.py`，用来转换工作区（112 个文件 CRLF→LF，索引不变）。见 [2026-12-14_04_line-endings-lf.md](2026-12-14_04_line-endings-lf.md)
  - `93faef4`：下拉选择填空不再交白卷：JS 兜底不再自己改写显示文本冒充选中，整题返回前逐空回读；菜单打不开时不再问 AI、不提交；菜单检测不再因 `opacity: 0` 漏判，兼容非 `.ant-dropdown` 外壳与悬停触发，下拉作答期间静默还原最小化窗口；提交确认弹窗关不掉时不再每秒连点、不再挡住完成检查（见 [2026-12-14_03_dropdown-zero-score-and-submit-loop.md](2026-12-14_03_dropdown-zero-score-and-submit-loop.md)）
  - `d78faf3`：写作题不再按「简答题 + 简洁」出题：识别写作题与字数要求（题目写明优先，否则默认 150-200 词），提示词要求字数与纯文本，写入前词数不足先请 AI 扩写（最多 2 次），写入前去掉 Markdown；解析时补抓输入框占位提示与字数行（见 [2026-12-14_02_writing-task-length.md](2026-12-14_02_writing-task-length.md)）
  - `aba15e8`：学习节奏逐字输入后回读不一致时打诊断（长度/maxlength/首个不同位置）并走 JS 兜底，不再直接判失败；写入失败的文本题不再重新请求 AI（见 [2026-12-14_paced-typing-write-fallback.md](2026-12-14_paced-typing-write-fallback.md)）
  - `918cec8`：配置保存后免重启热生效：`Config.from_dict` + 各组件 `apply_config` 原地更新，`WorkbenchController.apply_config` 协调，保留当前登录账号凭据；切换浏览器只需「重启浏览器」（见 [2026-12-11_02_config-hot-reload.md](2026-12-11_02_config-hot-reload.md)）
  - `bf4e193`：最小化浏览器下题目截图不再卡死 chromedriver（`window_guard.allow_capture`）；截图超时不再二次阻塞，直接上抛给熔断；填答辅助函数不再吞掉超时/断连；`PopupWatcher` 截图期间暂停，超时退避，连续超时自动停止且不再刷诊断报告（见 [2026-12-11_minimized-screenshot-timeout-fix.md](2026-12-11_minimized-screenshot-timeout-fix.md)）
  - `b858d36`：拆分第 4/4 步（系列收尾）：`AISolver` 按职责拆成本体 + 9 个 mixin，移到 `unipus_helper/solver/`；主模块 5666 → 281 行（见 [2026-12-10_07_split-04-aisolver-mixins.md](2026-12-10_07_split-04-aisolver-mixins.md)）
  - `b83008f`：拆分第 3/4 步 3C：内容处理器、`AnswerPrefetch`、页面等待/提交辅助函数移到 `unipus_helper/`（见 [2026-12-10_06_split-03-answer-executor-and-handlers.md](2026-12-10_06_split-03-answer-executor-and-handlers.md)）
  - `dec23e9`：拆分第 3/4 步 3B：`PublishPlayer`/iframe 深度状态/`PublishFrameContext`/`PublishTaskScope`、`PublishQuestionParser`、`PublishAnswerExecutor` 移到 `unipus_helper/publish/`（同上）
  - `6334091`：拆分第 3/4 步 3A：`AnswerExecutor`、`mark_whole_text_answer` 移到 `unipus_helper/answer_executor.py`（同上）
  - `520787b`：拆分第 2/4 步 2B：`QuestionParser`、全部 `*Strategy`、`PromptBuilder` 移到 `unipus_helper/`（见 [2026-12-10_05_split-02-parsing-prompt-ai.md](2026-12-10_05_split-02-parsing-prompt-ai.md)）
  - `5ee92fe`：拆分第 2/4 步 2A：题目模型、文本规则、页面 JS、词汇、AI 接口、TTS 移到 `unipus_helper/`（同上）
  - `f0f7168`：拆分 `UnipusAI_Helper.py` 第 1/4 步：公共运行时、页面工具、登录/浏览器移到 `unipus_helper/`（见 [2026-12-10_04_split-01-runtime-and-login.md](2026-12-10_04_split-01-runtime-and-login.md)）
  - `d99046d`：分行作答时正文里同一行的下一题号不再截断答案（见 [2026-12-10_03_dropdown-and-text-extract-fix.md](2026-12-10_03_dropdown-and-text-extract-fix.md)）
  - `2e911ea`：下拉选择填空只在本空菜单内选项，写作题正文不再被时间数字截断（见 [2026-12-10_03_dropdown-and-text-extract-fix.md](2026-12-10_03_dropdown-and-text-extract-fix.md)）
  - `526c00e`：首次登录时登录页损坏或降级到旧版 CAS 页也能完成登录；新增四步拆分方案（见 [2026-12-10_02_login-form-missing-fix.md](2026-12-10_02_login-form-missing-fix.md)）
  - `63177e5`：SSO 过期时先重新登录，CAS 登录页加载不完整时自动刷新（见 [2026-12-10_sso-expire-and-broken-login-page.md](2026-12-10_sso-expire-and-broken-login-page.md)）
  - `0af29f6`：拆分任务处理日志为「任务信息」与「提醒与成功」；并入 SSO 掉线修复与交接文档
  - `1ea3422`：运行日志支持框选/多选并复制所选行；新增 `GEMINI.md` 协作说明
  - `4f853ca`：答题时课程浏览器不再弹到前台抢占桌面（`unipus_helper/window_guard.py`）
  - `cb14055`：账号管理与「我的作业」，修复旧版页面重做入口识别
  - `efbbffa`：低分重做入口、手动重新查分、SSO 自动重登与单元测试提交改进
- **当前未提交改动**：无（`GEMINI.md` 有用户/另一位助手的未提交修改，未动）。
  - 最近一次是「我的作业」多题组修复：730 项单测通过（新增 24 项，含 9 项无头 Chrome）；已重打 exe 并通过 `--smoke-test`；待真实账号实测（看日志「检测到多题组页面」「作业题卡检查」，块没认全时看「大题块诊断: …」）。改页面解析时注意：多题组页面在 `_process_multi_block_page` 里按块处理，块级 `_TabRun.scoped_material=True` 时不能整页重新解析。
  - 最近一次是运行日志复制体验升级：706 项单测通过（新增 23 项，含 6 项 QML 离屏交互）；已重打 exe 并通过 `--smoke-test`；待真机实测（中文与 ▾ 字形、导出对话框、打开目录、文本模式长时间运行）。往日志工具栏加按钮时要同步更新 `logToolsTier` 和 `logToolsWidth` 的计算。
  - 最近一次是旧版播放器直接可重做页修复：683 项单测通过（新增 10 项，含 4 项无头 Chrome）；已重打 exe 并通过 `--smoke-test`；待真实账号实测（`Unit 2 · Skill sharpening · Exercise` / `Unit 3 · Writing task` 低分重做，看日志「无需点击重做按钮」；仍失败时看警告末尾的 `direct=submit:…/editable:…`）。
  - 最近一次是整理方案 01 的 4.4：`parser_strategies.py` 按题型拆成包。673 项单测通过；已重打 exe 并通过 `--smoke-test`；待真实账号实测，和 4.3 一起测，看日志里识别出的题型和题数是否和以前一致。新增策略类时，要在包的 `__init__.py` 里导出并加进 `__all__`。
  - 再上一步是整理方案 01 的 4.3：`AnswerExecutor` 按题型拆成 `unipus_helper/executor/` 下的 5 个 mixin。671 项单测通过；已重打 exe 并通过 `--smoke-test`；待真实账号实测（选择/填空、录音、写作、下拉各一个任务）。测试要替换全局名时，patch 要打在方法所在的 mixin 模块上。
  - 更早是整理方案 01 的 4.1：拆分 `_process_current_tab_content`。668 项单测通过；已重打 exe 并通过 `--smoke-test`。用户实测写作题得 72 分（字数修复前是 46 分），反馈目前无问题；没拿到日志，普通题和录音题没有单独确认。
  - 改当前页流程前，先看 `docs/CODEBASE_GUIDE.md` 的「一般播放器当前页的处理流程」。新增阶段方法要登记进 `REAL_METHODS`，页面级的新状态放进 `_TabRun` 并每页清空。
  - 更早是整理方案 02：接线护栏、方法位置脚本、测试桩真实方法名单。591 项单测通过。生产代码没动，所以没有重打 exe。
  - 更早是整理方案 03（`aebe270`）：工作区统一为 LF，索引内容没变。582 项单测通过；已重打 exe 并通过 `--smoke-test`。
  - 以后用脚本写文件要带 `newline='\n'`。其他工作副本运行 `python scripts/normalize_eol.py` 转换。
  - 再上一步修复 `Skill sharpening / Exercise` 下拉题 0 分交白卷与提交确认死循环：`_force_select_by_js` 只认 React 自己重渲染出的文字，`_verify_dropdown_blanks` 整题回读，`last_dropdown_open_failed` 让页面流程不重问 AI、不提交，`window_guard.allow_interaction` 包住下拉作答，`_find_visible_dropdown_menus` 不再看 opacity 并反向回溯选项，`_handle_confirm_dialog` 加 `confirm_pending` 冷却与 `success_dialog`，`_wait_for_submit_complete` 同一弹窗再次命中就做完成检查。580 项单测通过（新增 21 项，含 10 项无头 Chrome 夹具）；已提交推送 `93faef4`，已重打 exe 并通过 `--smoke-test`；待真实账号实测（看日志「诊断 DOM: …」）。再上一步修复写作题字数不足得低分：新增 `unipus_helper/writing_rules.py`，`PromptBuilder._build_text` 对写作题标「【写作题】」并要求字数，`ReadingContextMixin._ensure_writing_length` 写入前不足字数就扩写，`AnswerExecutor._fill_text` 写入前 `strip_markdown`，`GenericReplyStrategy._input_hint` 补抓字数提示。559 项单测通过（新增 20 项）；已重打 exe 并通过 `--smoke-test`；待真实账号实测。再上一步（`aba15e8`）修复逐字输入后校验失败的诊断与兜底，实测时看日志「逐字输入后回读不一致: …」确认真实根因。方案文件 `docs/plans/2026-12-10_02_*.md`、`docs/plans/2026-12-11_*.md` 由用户提供，未纳入提交。
- **拆分 `UnipusAI_Helper.py`：已全部完成**（第 1 步 `f0f7168`、第 2 步 `5ee92fe` + `520787b`、第 3 步 `6334091` + `dec23e9` + `b83008f`、第 4 步 `b858d36`）。主模块现在只剩转发导入、`UCampusBot.app_globals = globals()` 和 `start_application`。
- **拆分后的整理方案（建议顺序 03 → 02 → 01；03 已完成，02 已完成 A.1、A.3、B'，01 的 4.1、4.3、4.4 都已完成，4.2 不排期）**：[01 巨型函数与超大文件](../plans/2026-12-14_cleanup-01_giant-functions.md)（`_process_current_tab_content` 589 行的分段地图与拆法、`answer_executor.py` 按题型分块）；[02 AISolver mixin 的跳转与测试桩](../plans/2026-12-14_cleanup-02_solver-mixin-lookup.md)（占位赋值护栏、`solver_stub()` 的「执行真实实现」名单，01 之前要先做）；[03 换行符不统一](../plans/2026-12-14_cleanup-03_line-endings.md)（索引全是 LF、只有工作区混用，统一 LF 的步骤与回退）。
- **先看哪个文件**：任务流程（批量处理、选任务、读分、重做、当前页作答、Publish 题组与测验、SSO 恢复、音视频、提交等待）看 `unipus_helper/solver/`，方法在哪个 mixin 见 `docs/CODEBASE_GUIDE.md` 的「AISolver 方法分布」；题目解析看 `question_parser.py`/`parser_strategies/`（按题型分子模块）/`publish/parser.py`；填答看 `answer_executor.py`（分派）与 `executor/`（按题型分的 mixin，见 `docs/CODEBASE_GUIDE.md` 的「AnswerExecutor 方法分布」）/`publish/executor.py`；登录与浏览器看 `ucampus_bot.py`；界面与调度看 `workbench_controller.py`、`qml/`。
- **浏览器命令超时/断连**：判定统一用 `unipus_helper/web_helper.py` 的 `is_driver_timeout_error` / `is_fatal_driver_error` / `is_driver_unrecoverable_error`；辅助函数里的宽泛 `except` 遇到这类异常要 `raise_if_unrecoverable(exc)` 上抛，交给 `process_selected_tabs` 熔断，不能吞掉重试。任何截图（CDP `Page.captureScreenshot`、`element.screenshot_as_png`）都要包在 `pause_popup_watcher(driver)` + `window_guard.allow_capture(driver)` 里，否则浏览器最小化时会卡死 chromedriver。
- **下拉选择填空**：任何兜底都不得自己改写 `.user-answer-text` 或选中样式再拿它当校验依据（2026-12-14 因此交白卷得 0 分）；是否选上只看页面自己渲染出的文字。需要页面真正出帧的交互包在 `window_guard.allow_interaction(driver)` 里。
- **配置热更新**：保存配置后走 `ConfigEditor._apply_saved` → `WorkbenchController.apply_config` → `UCampusBot.apply_config` / `AISolver.apply_config` → 各组件 `apply_config`。新增配置项时，若组件在 `__init__` 里缓存了派生值（客户端、间隔、开关等），要在其 `apply_config` 里同步；`bot.config` 里的 `username`/`password` 是当前登录账号，热更新必须保留。
- **调试开关**：`DEBUG_MODE` 由 `Config.from_json`/`Config.from_dict` 写在 `unipus_helper/app_runtime.py`，代码里一律读 `app_runtime.DEBUG_MODE`；`from ... import DEBUG_MODE` 只是快照。
- **`AISolver` 名字注入**：mixin 方法体里写死的 `AISolver.xxx`（测试会传 `MagicMock(spec=AISolver)` 作 `self`，不能改成 `type(self).xxx`）按模块全局名查找。`solver/{task_flow,page_flow,publish_flow,publish_quiz,sso_recovery}.py` 和 `publish/frame.py`、`publish/executor.py`、`page_waits.py` 的模块级 `AISolver`（占位 `None`）由 `solver/solver.py` 末尾统一赋值；`UCampusBot.solver_cls` 在 `ucampus_bot.py` 里直接 import；`UCampusBot.app_globals = globals()` 仍由主模块设置。子模块不得 `import UnipusAI_Helper`。测试里替换名字类的 patch 要打到调用方所在的 mixin 模块。
  - `tests/test_solver_wiring.py` 是接线护栏：漏占位、漏登记、mixin 之间同名都会让单测失败。
  - 查方法位置：`python scripts/solver_method_map.py 名字片段`。
  - 新写的纯逻辑方法登记进 `tests/test_task_safety.py` 的 `REAL_METHODS`，就可以直接写 `self.xxx(...)`；`solver_stub()` 不会再把调用吞掉。
- **工作区既有未跟踪文件（用户本地调试/启动文件，严禁误删或提交）**：
  - `_debug/`、`_selftest.py`、`headless_*.py`、`submit_probe.py`、`启动U校园助手.bat`
- **本地运行与测试提示**：
  - 单元测试命令：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`
  - 无头浏览器 DOM 测试需要设置 `UNIPUS_TEST_CHROMEDRIVER`（当前本地缓存路径示例：`D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe`）
  - **重要**：用户当前实际运行的是打包版 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe`（不是直接跑源码）。修改代码交付给用户实测前，需要设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 重新打包（或运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`），并注意保留其中的 `config.json`。

---

## 工作记录索引

按时间倒序排列（最新在最上面）：

| 日期 | 记录文档 | 主题摘要 | 涉及主要文件 | 状态 |
| --- | --- | --- | --- | --- |
| 2026-12-14 | [2026-12-14_11_homework-multiblock.md](2026-12-14_11_homework-multiblock.md) | 「我的作业」`阅读5-Book 1` 30 题只认 10 题、AI 拿错文章：解析器整页按单一题型短路、`_extract_passage` 只取第一篇。改为按大题块全量预解析（任一块不全就停止，不问 AI、不提交）→ 逐块隔离材料与对话问 AI → 全部填完统一提交；整页解析加未覆盖大题块守卫；修段落匹配 `<p>` 丢全文、选词填空 `.comp-abs-input` 兜底、跨块串用指示；提交前打印题卡完成度；文本回读诊断加页面焦点 | `unipus_helper/{question_parser,parser_base,homework}.py`, `unipus_helper/parser_strategies/{choice,fill,matching}.py`, `unipus_helper/solver/page_flow.py`, `unipus_helper/executor/text.py`, `tests/test_multiblock_homework.py`, `tests/{test_homework,test_task_safety,test_issue75_fixes}.py`, `docs/CODEBASE_GUIDE.md` | 730 项单测通过（含 9 项无头 Chrome）、故意改坏验证有效、已重打 exe 并通过自检；待真实账号实测 |
| 2026-12-14 | [2026-12-14_10_log-copy-ux.md](2026-12-14_10_log-copy-ux.md) | 运行日志复制体验升级（Gemini 方案「套餐 ② + 4A」）：分裂复制按钮与暗色菜单（AI 排查包、全部时间线、最近 50/200 条、导出、打开日志目录）、行尾悬停复制并即时显示 ✓、右键菜单（单行、仅正文、±10 条跨区上下文、所选正文；多选时保留选区）、列表/文本模式切换（文本模式自由划选，有选区或不在底部时不覆写、提示刷新）；AI 排查包按「最新 → 错误窗口 → 开头 → 提醒窗口」裁剪并脱敏；工具栏按宽度分四档防溢出 | `unipus_helper/{log_sections,native_ui,workbench_controller}.py`, `unipus_helper/qml/{Main,LogView,LogTextPane,LogMenu,LogMenuItem,LogMenuSeparator,IconButton,ActionButton}.qml`, `tests/test_log_sections.py`, `tests/test_log_selection_qml.py`, `docs/CODEBASE_GUIDE.md` | 706 项单测通过、故意改坏验证有效、离屏截图检查布局、已重打 exe 并通过自检；待真机实测 |
| 2026-12-14 | [2026-12-14_09_explorationpc-direct-redo.md](2026-12-14_09_explorationpc-direct-redo.md) | 旧版播放器（`course-v2`）低分重做被跳过：重新打开已提交任务时页面直接可作答，没有「重做」按钮，程序只认重做按钮，报「未确认重新作答入口」。新增只读检测（可用的页面提交按钮 + 可用作答控件 + 旧版题页外壳）放行为 `'direct_editable'`，「提交」不进重做名单、绝不点击；有多个重做按钮或平台写明不可重做时仍按原逻辑；超时诊断追加 `direct=…`（方案由 Gemini 撰写） | `unipus_helper/solver/task_flow.py`, `tests/test_redo_controls.py`, `docs/CODEBASE_GUIDE.md` | 683 项单测通过、故意改坏验证有效、已重打 exe 并通过自检；待真实账号实测 |
| 2026-12-14 | [2026-12-14_08_split-parser-strategies.md](2026-12-14_08_split-parser-strategies.md) | 整理方案 01 的 4.4：`parser_strategies.py` 有 2055 行、23 个策略类。原样拆成同名包，按题型分 6 个子模块（选择、填空、录音、文本、匹配、非常规内容），`__init__` 重新导出全部类和 `__all__`；匹配类有一处反向调用改成直接调用被转发的方法，避免循环导入 | `unipus_helper/parser_strategies/*.py`（删除 `parser_strategies.py`）, `tests/test_parser_strategies_package.py`, `docs/CODEBASE_GUIDE.md` | 673 项单测通过、逐类比对确认只是搬家、故意改坏验证护栏有效、代码已提交 `b882abf`、已重打 exe 并通过自检；待真实账号实测 |
| 2026-12-14 | [2026-12-14_07_split-answer-executor.md](2026-12-14_07_split-answer-executor.md) | 整理方案 01 的 4.3：`AnswerExecutor` 一个类 104 个成员挤在 2345 行里。按题型原样搬到 `unipus_helper/executor/` 的 `ChoiceFillMixin`、`RecordMixin`、`TextMixin`、`MatchingMixin`、`DropdownMixin`，本体只留分派、答案切分与清理、提交和通用解析（382 行）；其他模块按类名调用的方法留在本体，调用方不用改；测试里的 patch 改到方法所在的模块 | `unipus_helper/answer_executor.py`, `unipus_helper/executor/*.py`, `tests/test_executor_mixins.py`, `tests/test_dropdown_select.py`, `tests/test_task_safety.py`, `tests/test_text_write_fallback.py`, `tests/test_screenshot_and_timeout.py`, `docs/CODEBASE_GUIDE.md` | 671 项单测通过、逐成员比对确认只是搬家、故意改坏验证护栏有效、代码已提交 `868c8a0`…`f5b0203`、已重打 exe 并通过自检；待真实账号实测 |
| 2026-12-14 | [2026-12-14_06_split-process-current-tab-content.md](2026-12-14_06_split-process-current-tab-content.md) | 整理方案 01 的 4.1：`_process_current_tab_content` 有 589 行、62 个局部变量、70 个 `return`，改一处要先读懂几百行。先补 77 项控制流测试（覆盖率 40% → 60%），再把状态收进 `_TabRun`，拆成阶段方法（返回 `None` / `True` / `False` / `_LOOP_CONTINUE` / `_LOOP_BREAK`），普通题再拆成官方答案、补材料、大块填空、取 AI 回答、写入 5 步；拆出的方法都登记进 `REAL_METHODS` | `unipus_helper/solver/page_flow.py`, `tests/test_page_flow_paths.py`, `tests/test_task_safety.py`, `docs/CODEBASE_GUIDE.md`, `docs/plans/2026-12-14_cleanup-01_giant-functions.md` | 668 项单测通过、逐行比对确认只是搬家、故意改坏验证测试有效、代码已提交 `9cb1f34`…`08de563`、已重打 exe 并通过自检；用户实测写作题 72 分，反馈目前无问题 |
| 2026-12-14 | [2026-12-14_05_solver-wiring-guard.md](2026-12-14_05_solver-wiring-guard.md) | 整理方案 02：原来 AISolver 的占位接线全靠人记，`MagicMock(spec=AISolver)` 测试桩会吞掉 `self.xxx` 调用。新增接线护栏测试（漏占位、漏登记、mixin 同名都会失败）、只读源码的方法位置脚本，`solver_stub()` 新增 `REAL_METHODS` 名单（`side_effect` 走真实实现）；A.2 类型提示验证不了，没做 | `tests/test_solver_wiring.py`, `tests/test_task_safety.py`, `scripts/solver_method_map.py`, `docs/CODEBASE_GUIDE.md`, `docs/plans/2026-12-14_cleanup-02_solver-mixin-lookup.md` | 591 项单测通过、护栏已用故意弄坏的接线验证、A 已提交 `5b22986`；生产代码未动，不需要重打 exe |
| 2026-12-14 | [2026-12-14_04_line-endings-lf.md](2026-12-14_04_line-endings-lf.md) | 整理方案 03：索引全是 LF，但工作区 112 个 CRLF、67 个 LF、1 个混用。统一为 LF：`.gitattributes` 加 `* text=auto eol=lf`，新增 `.editorconfig`；新增 `scripts/normalize_eol.py`，只转换没有未提交改动的已跟踪文件，并刷新索引缓存以免误报「已修改」；AGENTS.md 加上脚本写文件带 `newline` 的约定 | `.gitattributes`, `.editorconfig`, `scripts/normalize_eol.py`, `tests/test_normalize_eol.py`, `AGENTS.md`, `docs/plans/2026-12-14_cleanup-03_line-endings.md` | 582 项单测通过、索引内容不变、已提交推送 `aebe270`、已重打 exe 并通过自检 |
| 2026-12-14 | [2026-12-14_03_dropdown-zero-score-and-submit-loop.md](2026-12-14_03_dropdown-zero-score-and-submit-loop.md) | Skill sharpening 下拉题答案正确却 0 分：菜单 7 次都没检出，`_force_select_by_js` 先改写显示文字再回读，假成功后提交了空白页；提交后确认弹窗关不掉，每秒连点「确定」并跳过完成检查直到超时。兜底只认 React 自己渲染的文字 + 整题回读；打不开菜单不重问 AI、不提交；菜单检测不看 opacity、认非 `.ant-dropdown` 外壳与悬停触发、下拉作答时静默还原最小化窗口、失败打印 DOM 快照；确认弹窗冷却防连点、成功弹窗直接确认、同一弹窗再次命中即检查完成 | `unipus_helper/{page_scripts,answer_executor,window_guard,parser_strategies}.py`, `unipus_helper/solver/{page_flow,submit_wait}.py`, `tests/test_dropdown_select.py`, `tests/test_task_safety.py` | 580 项单测通过、已提交推送 `93faef4`、已重打 exe 并通过自检；待真实账号实测 |
| 2026-12-14 | [2026-12-14_02_writing-task-length.md](2026-12-14_02_writing-task-length.md) | 写作题得 46 分、只写 77 词：原因是写作题被当成「简答题」并要求「简洁」、字数要求不进提示词、Markdown 星号原样提交；新增写作题识别与字数提取（题目写明优先，默认 150-200 词），提示词要求字数与纯文本，写入前词数不足请 AI 扩写，写入前清理 Markdown | `unipus_helper/{writing_rules,prompt_builder,parser_strategies,answer_executor}.py`, `unipus_helper/solver/{reading_context,page_flow}.py`, `tests/test_writing_requirements.py`, `docs/CODEBASE_GUIDE.md` | 559 项单测通过、已提交推送 `d78faf3`、已重打 exe 并通过自检；后续实测写作题得 72 分（原 46 分），没拿到日志 |
| 2026-12-14 | [2026-12-14_paced-typing-write-fallback.md](2026-12-14_paced-typing-write-fallback.md) | 学习节奏（180 字/分）下写作题逐字输入完整打完后回读不一致，旧逻辑不打诊断、不兜底直接失败，再让 AI 换答案重打一遍仍失败：改为打诊断（长度、maxlength、聚焦、为空/只差空白/被截断/首个不同位置）后走 JS 兜底；写入失败的文本题不再重新请求 AI | `unipus_helper/answer_executor.py`, `unipus_helper/solver/page_flow.py`, `tests/test_text_write_fallback.py` | 539 项单测通过、已提交推送 `aba15e8`、已重打 exe 并通过自检；待真实账号实测确认页面改动输入框的具体原因 |
| 2026-12-11 | [2026-12-11_02_config-hot-reload.md](2026-12-11_02_config-hot-reload.md) | 配置保存后免重启热生效：`Config.from_dict` 统一校验；AI 客户端、视频弹题、TTS、官方答案接口、执行器、`AISolver`、`UCampusBot` 原地 `apply_config`（保留对话上下文与登录账号凭据）；`WorkbenchController.apply_config` 协调并给出精准提示（换浏览器只需「重启浏览器」）；旧接口检测结果按代号作废；配置窗口重新打开时同步磁盘值 | `unipus_helper/{app_runtime,ai_client,content_handlers,tts,answer_api,answer_executor,ucampus_bot,workbench_controller,native_ui}.py`, `unipus_helper/solver/solver.py`, `unipus_helper/qml/ConfigEditor.qml`, `tests/test_config_hot_reload.py` | 531 项单测通过、已重打 exe 并通过自检；已提交推送；待真实账号实测 |
| 2026-12-11 | [2026-12-11_minimized-screenshot-timeout-fix.md](2026-12-11_minimized-screenshot-timeout-fix.md) | 最小化浏览器下 CDP 题目截图卡死 chromedriver：`allow_capture` 截图时静默还原（透明、鼠标穿透、置底、不激活）；截图超时不再发 `clearDeviceMetricsOverride`，直接上抛熔断；`WebDriverHelper`/`AnswerExecutor` 不再吞超时/断连；`PopupWatcher` 截图时暂停、超时退避、连续超时停止，不再刷诊断报告 | `unipus_helper/{window_guard,web_helper,answer_executor,ucampus_bot}.py`, `unipus_helper/solver/{media,reading_context,solver}.py`, `tests/test_window_guard.py`, `tests/test_screenshot_and_timeout.py` | 509 项单测通过、真机最小化 Chrome 探针通过、已重打 exe；已提交 `bf4e193`；待真实账号实测 |
| 2026-12-10 | [2026-12-10_07_split-04-aisolver-mixins.md](2026-12-10_07_split-04-aisolver-mixins.md) | 拆分第 4/4 步（纯搬家，系列收尾）：`AISolver` 拆成本体 + 9 个 mixin（`unipus_helper/solver/`）；方法体里的 `AISolver.xxx` 保持不变，占位改由 `solver.py` 赋值；`UCampusBot` 直接 import `AISolver`；37 处 patch 改 target；重写 CODEBASE_GUIDE 模块地图 | `UnipusAI_Helper.py`, `unipus_helper/solver/*.py`, `unipus_helper/ucampus_bot.py`, `unipus_helper/{page_waits,publish/frame,publish/executor}.py`, `tests/test_{publish_quiz,publish_transcript_fill,redo_controls,rescore,sso_relogin,task_safety}.py`, `docs/CODEBASE_GUIDE.md` | 483 项单测通过、源码冒烟通过、已重打 exe，已提交 `b858d36`；待真实账号实测 |
| 2026-12-10 | [2026-12-10_06_split-03-answer-executor-and-handlers.md](2026-12-10_06_split-03-answer-executor-and-handlers.md) | 拆分第 3/4 步（纯搬家，3A/3B/3C 三次提交）：`AnswerExecutor`、Publish 播放器/解析器/答题器（`publish/` 子包，iframe 深度状态只在 `frame.py`）、内容处理器、`AnswerPrefetch`、页面等待与提交辅助函数移出；新增 3 个 `AISolver` 注入点；9 处 patch 改 target；留给第 4 步的 patch 清单 | `UnipusAI_Helper.py`, `unipus_helper/{answer_executor,content_handlers,answer_prefetch,page_waits}.py`, `unipus_helper/publish/{frame,parser,executor}.py`, `tests/test_task_safety.py`, `tests/test_dropdown_select.py`, `docs/CODEBASE_GUIDE.md` | 483 项单测通过、源码冒烟通过、已重打 exe，已提交 `6334091` + `dec23e9` + `b83008f`；待真实账号实测 |
| 2026-12-10 | [2026-12-10_05_split-02-parsing-prompt-ai.md](2026-12-10_05_split-02-parsing-prompt-ai.md) | 拆分第 2/4 步（纯搬家，2A/2B 两次提交）：题目模型、文本规则、页面 JS 与下拉辅助、词汇、`OpenAICompatibleClient`、`TTSEngine`、`QuestionParser`、全部 `*Strategy`、`PromptBuilder` 移到 `unipus_helper/`；`link_label` 提到 `text_rules`；留给第 3/4 步的 patch 清单 | `UnipusAI_Helper.py`, `unipus_helper/{question_models,text_rules,page_scripts,vocabulary,ai_client,tts,parser_base,question_parser,parser_strategies,prompt_builder}.py`, `tests/test_task_safety.py`, `docs/CODEBASE_GUIDE.md` | 483 项单测通过、源码冒烟通过、已重打 exe，已提交 `5ee92fe` + `520787b`；待真实账号实测 |
| 2026-12-10 | [2026-12-10_04_split-01-runtime-and-login.md](2026-12-10_04_split-01-runtime-and-login.md) | 拆分第 1/4 步（纯搬家）：`Config`/日志/临时目录等公共运行时、`Selectors`/`WebDriverHelper`、`UCampusBot`/`PopupWatcher`、SSO 与页面 JS 常量移到 `unipus_helper/`；`DEBUG_MODE` 改读 `app_runtime.DEBUG_MODE`；`solver_cls`/`app_globals` 两个过渡注入点 | `UnipusAI_Helper.py`, `unipus_helper/{app_runtime,web_helper,page_scripts,sso_scripts,ucampus_bot}.py`, `unipus_helper/workbench_controller.py`, `tests/test_browser_startup_speed.py`, `tests/test_answer_parsing_and_config.py` | 483 项单测通过、源码冒烟通过、已重打 exe，已提交 `f0f7168`；待真实账号实测 |
| 2026-12-10 | [2026-12-10_03_dropdown-and-text-extract-fix.md](2026-12-10_03_dropdown-and-text-extract-fix.md) | 下拉选择填空：只认真正可见的菜单，只在本空自己的菜单里选，点空白处关闭不响应 ESC 的菜单，单空重试，兜底不再点开菜单；写作/简答：题号正则不再把 `10:00`、`2:1`、`3.5`、年份当题号，全页单题时整段写入，日志显示字数并提醒截断 | `UnipusAI_Helper.py`, `tests/test_dropdown_select.py`, `tests/test_answer_parsing_and_config.py` | 主修复已提交 `2e911ea`（482 项单测）；同行题号误截断补丁已提交（483 项单测、已重打 exe）；待真实账号联调 |
| 2026-12-10 | [2026-12-10_02_login-form-missing-fix.md](2026-12-10_02_login-form-missing-fix.md) | SSO 过期后首次登录 30 秒报「登录页没有显示账号表单」：usso.min.js 加载失败时新版页降级到旧版 CAS 页（账号框无 id），`_login` 增加刷新、备用入口、旧版表单兼容、alert 处理和诊断日志 | `UnipusAI_Helper.py`, `tests/test_browser_startup_speed.py`, `tests/test_sso_relogin.py` | 已通过 466 项单测、重打 exe，已提交；待真实账号联调 |
| 2026-12-10 | [2026-12-10_sso-expire-and-broken-login-page.md](2026-12-10_sso-expire-and-broken-login-page.md) | 开始任务后出现「二次密码验证」页：恢复会话补查 `SSOExpireTime`、开始任务前 SSO 过期则先重新登录、CAS 登录页没加载完整时自动刷新、修复旧版页面协议勾不上 | `UnipusAI_Helper.py`, `unipus_helper/workbench_controller.py`, `tests/test_sso_relogin.py`, `tests/test_browser_startup_speed.py` | 已通过 436 项单测、重打 exe 并通过自检，已提交 `63177e5`；待真实账号联调 |
| 2026-12-09 | [2026-12-09_02_log-task-split.md](2026-12-09_02_log-task-split.md) | 将任务处理日志拆分为「任务信息」与「提醒与成功」两个独立分区 | `unipus_helper/log_sections.py`, `unipus_helper/workbench_controller.py`, `unipus_helper/native_ui.py`, `unipus_helper/qml/Main.qml`, `tests/test_log_sections.py`, `tests/test_log_selection_qml.py` | 已通过 417 项单测、重打 `UnipusAI-Helper-Redo-FastStartup.exe` 并提交 |
| 2026-12-09 | [2026-12-09_sso-relogin-and-logout-fix.md](2026-12-09_sso-relogin-and-logout-fix.md) | 修复做任务时登录态无故退出、SSO 重登与误报任务跳过 | `UnipusAI_Helper.py`, `unipus_helper/workbench_controller.py`, `unipus_helper/homework.py`, `tests/test_sso_relogin.py` | 已通过单测、重打 `UnipusAI-Helper-Redo-FastStartup.exe` 并随同提交，待真实账号联调 |

---

## 记录规范与模板

### 何时更新
- **每次完成代码修改并验证后**，必须在本目录新增一份工作记录，并同步更新上方「当前项目状态快照」和「工作记录索引」。
- 仅纯问答、未改代码时不需要新增文档。
- 命名格式：`YYYY-MM-DD_<简短英文或拼音主题>.md`；同一天有多条独立任务时，使用 `YYYY-MM-DD_02_<主题>.md` 区分。

### 推荐模板

```markdown
# YYYY-MM-DD <任务/修复主题>

- **日期**：YYYY-MM-DD
- **分支 / 基线提交**：`<branch>` @ `<commit-hash>`
- **工作区状态**：已提交 `<hash>` / 未提交（待用户确认）
- **记录人**：Gemini / Claude

## 1. 背景与问题
简述用户需求或复现现象。

## 2. 根因与设计决策
列出定位到的根本原因，以及为什么选择当前方案（含重要权衡与踩坑点）。

## 3. 改动清单与核心符号
按文件列出关键修改及核心类/函数名（优先写符号名而非易变行号）。

## 4. 验证与测试结果
- 写明实际运行的命令、环境前提和通过/跳过/失败统计。
- 明确列出「未运行」项及原因（例如真实账号联调、打包构建等）。

## 5. 后续注意事项与待办
列出遗留边界、未完成事项或下一位助手需要警惕的坑。
```
