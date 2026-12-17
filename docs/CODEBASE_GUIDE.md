# 项目代码导读与问题定位

这份说明面向后续维护：先按用户看到的现象定位模块，再沿函数调用链确认问题，不必一开始通读整个仓库。代码结构会变化，函数名比行号更适合作为长期搜索入口。

> 近期代码改动与跨对话交接记录请先查看 [docs/handoff/README.md](handoff/README.md)。

## 项目概览

UnipusAI-Helper 是 Python 桌面应用：使用 PySide6/QML 构建工作台，以 Selenium 控制 Edge 或 Chrome 中的 U 校园页面，可调用 OpenAI 兼容模型，也可尝试获取平台官方答案。课程扫描、界面、配置、浏览器适配、公共运行时和登录/浏览器生命周期等职责已拆到 `unipus_helper/`；题目解析、答题执行、新版课程（Publish）适配和内容处理器也已拆出；批量求解 `AISolver` 按职责拆成 mixin，放在 `unipus_helper/solver/`。根目录的 `UnipusAI_Helper.py` 只剩入口 `start_application()`、转发导入和 `UCampusBot.app_globals = globals()`（按 `docs/plans/2026-12-10_split-0*.md` 分四步拆分，**已全部完成**）。搬走的名字在主模块里都有转发导入，`from UnipusAI_Helper import X` 仍可用。

**先看哪个文件**：任务流程问题先看 `unipus_helper/solver/` 下对应的 mixin（见下方「AISolver 方法分布」）；题目解析看 `question_parser.py` / `parser_strategies/`（按题型分子模块）（新版课程看 `publish/parser.py`）；填答看 `answer_executor.py`（分派）和 `executor/` 下按题型分的 mixin（新版课程看 `publish/executor.py`）；登录与浏览器看 `ucampus_bot.py`；界面与任务调度看 `workbench_controller.py` 和 `qml/`。

## 常见坑

改代码或写测试前先扫一遍，都是实际踩过的。

**测试**

- **桩会吞调用**：`solver_stub()`（`tests/test_task_safety.py`）是 `MagicMock(spec=AISolver)`，没登记进 `REAL_METHODS` 的 `self.xxx()` 返回 MagicMock——它是真值，`len()` 却为 0。判断「是不是列表」用 `isinstance(x, (list, tuple))`，不要只看真假（参照 `multi_block._find_page_blocks`）。
- **静态方法不能登记进 `REAL_METHODS`**：`functools.partial(getattr(AISolver, name), solver)` 会把 solver 当第一个参数传进去。纯逻辑辅助函数写成模块级函数（如 `multi_block._block_directions`、`_passage_embedded`），不要写成 mixin 的静态方法。
- **`_find_containers` 的测试替身是无参 lambda**（`test_task_safety.py` 约第 297、630、650 行）：整页解析必须调用无参的 `self._find_containers()`，只有按块解析才传 `root`（`question_parser.py` `_parse_all_once`）。
- **跑测试**：在仓库根目录用 `discover -s tests`（测试会 `from test_task_safety import ...`，在 `tests/` 里跑或用 `tests.xxx` 模块名都会找不到模块）；无头 Chrome 用例要设 `UNIPUS_TEST_CHROMEDRIVER`；夹具用 `'data:text/html;charset=utf-8,' + quote(html)` 加载。命令见下文「调试与验证建议」。

**页面与解析**

- **`WebDriverHelper.safe_find_element` 每个选择器等 5 秒**（`web_helper.py` `WebDriverWait(search_context, 5)`，共 8 处调用）。内容标识 `_generate_content_hash*`（`page_nav.py`）原来也用它，纯讲解页没有说明节点时三个选择器白等 15 秒，2026-12-15 改成不等待的 `_visible_direction_now`；页面已经打开并解析过、只是确认有没有某个节点时，用 `safe_find_elements`（不等待）。`VocabularyTestStrategy._extract_options`（`parser_strategies/choice.py`）对每个选项依次找 `OPTION_CAPTION`（3 个选择器）和 `OPTION_CONTENT`（5 个）；`div.option` 没有 `.caption` 时 15 个选项要等好几分钟。`VocabularyTestStrategy.can_parse` 开头已对含 `.option-wrapper, .banked-options, .fe-scoop` 的容器直接返回 `False`（2026-12-15）；别的策略再对词库 `div.option` 逐个 `safe_find_element` 时同样会卡，真实页面在选词填空前停很久，先查这里。
- **多题组页面**：块级 `_TabRun.scoped_material=True` 时不能整页重新解析，也不能补抓整页材料，见下文「一般播放器当前页的处理流程」的「多题组页面」。
- **新版播放器（iPublish）节点会被整组替换**：截图改视口、等 AI、作答前一题都可能让 React 重渲染题组。作答前按题组重绑（普通题组 `_publish_rebind_ai_group`、录音 `_publish_rebind_record_question`、测验 `_publish_rebind_quiz_group`），都用 `_publish_question_signature` 核对是同一组题；重绑后的 `Question` 是新对象，`mark_whole_text_answer` 要在重绑之后调用。新版单选点完必须读选中态（`PublishAnswerExecutor._click_publish_choice_option`），不能只看点击没抛异常（2026-12-16 测验 21 道单选全没选上）
- **点击目录任务后先确认离开课程目录**（`_wait_task_page_entered`）：没离开就把目录页当旧版播放器解析，只会得到 0 题；测试夹具里的假点击要把 `driver.current_url` 改成任务页地址
- **下拉选择填空**：任何兜底都不得自己改写 `.user-answer-text` 或选中样式再拿它当校验依据（2026-12-14 因此交白卷得 0 分）；是否选上只看页面自己渲染出的文字。需要页面真正出帧的交互包在 `window_guard.allow_interaction(driver)` 里。

**浏览器与运行时**

- **浏览器命令超时/断连**：判定统一用 `web_helper.py` 的 `is_driver_timeout_error` / `is_fatal_driver_error` / `is_driver_unrecoverable_error`；宽泛 `except` 遇到这类异常要 `raise_if_unrecoverable(exc)` 上抛，交给 `process_selected_tabs` 熔断，不能吞掉重试。
- **截图会卡死最小化的浏览器**：任何截图（CDP `Page.captureScreenshot`、`element.screenshot_as_png`）都要包在 `pause_popup_watcher(driver)` + `window_guard.allow_capture(driver)` 里。
- **临时隔离 AI 上下文用 `ai_client.isolated_context(passage, inject=...)`**，不要自己读写 `material_messages` / `accumulated_passages` / `conversation_history`。`material_messages` 只能原地修改：`solver/media.py` 约第 214 行、`solver/reading_context.py` 约第 301 行用 `is` 判断上下文是否换过，换成新列表会重复转写音频、重复加载原文；只有 `force_reset`（换章节）有意换新对象。
- **配置热更新**：`ConfigEditor._apply_saved` → `WorkbenchController.apply_config` → `UCampusBot.apply_config` / `AISolver.apply_config` → 各组件 `apply_config`。组件在 `__init__` 里缓存了派生值（客户端、间隔、开关）的，新增配置项时要在 `apply_config` 里同步；`bot.config` 的 `username`/`password` 是当前登录账号，热更新必须保留。
- **调试开关**：代码里一律读 `app_runtime.DEBUG_MODE`（由 `Config.from_json`/`from_dict` 改写）；`from ... import DEBUG_MODE` 只是快照。
- **`AISolver` 名字注入**：mixin 方法体里的 `AISolver.xxx` 靠模块级占位 + `solver.py` 末尾赋值，测试里替换名字类的 patch 要打到调用方所在的 mixin 模块；solver 等子模块不得 `import UnipusAI_Helper`。细节见下文「AISolver 方法分布」末尾。

## 从启动到提交

```text
UnipusAI_Helper.py (__main__)
  -> Config.from_json() / UCampusBot
  -> 环境检查、打开账号存储（AccountStore）
  -> NativeModernGUI（默认显示「账号管理」页，不自动登录）
  -> 用户选择账号 -> WorkbenchController.login_account()
  -> UCampusBot.activate_account() 按账号创建浏览器 + AISolver -> _login()
  -> QML 操作 -> NativeBridge -> WorkbenchController
  -> CourseCatalogMixin.scan_tasks() 扫描任务
  -> AISolver.process_selected_tabs() 批量处理
  -> QuestionParser -> Question / PromptBuilder -> AI 或官方答案
  -> AnswerExecutor -> 填答、提交、确认完成
```

发布型（ipublish / 新版）页面有单独处理链（都在 `unipus_helper/publish/`）：`PublishQuestionParser`（`parser.py`）解析题组，`PublishAnswerExecutor`（`executor.py`）填答和提交，`AISolver._process_publish_content()`（`solver/publish_flow.py`）/ `_publish_process_quiz()`（`solver/publish_quiz.py`）驱动流程。一般播放器和发布型播放器的 DOM、题目分组与提交方式不同；排查时先确认当前页面类型，不要把一条路径的修复直接套到另一条。

## 目录与模块

| 位置 | 主要职责 | 常见修改场景 |
| --- | --- | --- |
| `UnipusAI_Helper.py` | 主程序入口 `start_application()`；已搬走的名字都保留转发导入，`UnipusAI_Helper.X` 仍可用；设置 `UCampusBot.app_globals = globals()` | 启动参数、启动失败提示 |
| `unipus_helper/solver/` | 批量求解 `AISolver`（`solver.py`）及其 12 个 mixin，方法分布见下方「AISolver 方法分布」 | 任务流程、提交确认、重做、媒体处理 |
| `unipus_helper/app_runtime.py` | 公共运行时：`BASE_DIR`、`ensure_writable_temp_dir()`、`_selenium_offline_env()`、`gui_log_queue`、`logger`/`setup_logging()`、`APP_VERSION`、`DEBUG_MODE`、`Config`、`_parse_auth_token()` | 配置字段/校验、日志初始化、临时目录、版本号；`DEBUG_MODE` 要读 `app_runtime.DEBUG_MODE`（`Config.from_json`/`from_dict` 改写的是这里）；热更新与冷启动共用 `Config.from_dict` 校验 |
| `unipus_helper/ucampus_bot.py` | 登录与课程浏览器：`UCampusBot`（启动工作台、按账号创建浏览器、`_login()`、会话 cookie 保存/恢复、SSO 过期判断）和 `PopupWatcher` | 浏览器打不开、登录失败、会话恢复、弹窗处理 |
| `unipus_helper/web_helper.py` | 页面选择器 `Selectors` 与通用 DOM 操作 `WebDriverHelper`（查找、点击、输入、聚焦） | 通用点击/输入不稳定 |
| `unipus_helper/sso_scripts.py` | SSO 登录页常量与脚本：`SSO_LOGIN_HOSTS`、`SSO_PAGE_BROKEN_JS`、`SSO_AUTOFILL_JS`（`AISolver._SSO_*` 是同一对象） | 登录页损坏判断、自动填表 |
| `unipus_helper/page_scripts.py` | 注入课程页面的 JS 常量与页面元素小工具：`BACKGROUND_GUARD_JS`、`RECORD_MIC_BOOTSTRAP_JS`/`RECORD_MIC_JS`、下拉菜单（`find_dropdown_triggers`、`_resolve_dropdown_trigger`、`_open_dropdown_for_trigger`、`_find_visible_dropdown_menus`、`_dismiss_open_dropdowns`、`_visible_dropdown_options`、现场快照 `DROPDOWN_DIAGNOSE_JS`）、选中态/可见性（`_is_selected_css_classes`、`_is_element_visible`）、词汇卡 `VOCAB_*_JS`、录音按钮与状态（`find_record_buttons`、`RECORD_*_JS`、`ORAL_ALOUD_STATE_JS`）、`PAGE_SCORE_JS`（提示区/底栏容器 → 正文 → `.score_layout` → 同源 iframe 分层读分，目录/顶栏 `ignoreSel` 不读）、只读查分诊断 `PAGE_SCORE_DIAGNOSE_JS` | 后台可见性守卫、录音麦克风注入、下拉菜单打不开/选不中、录音按钮找不到、页面得分读取 |
| `unipus_helper/question_models.py` | 题目数据模型 `QuestionType`、`Option`、`Question` | 新增题型、题目字段 |
| `unipus_helper/text_rules.py` | 纯文本规则：填空句首大写判定 `blank_starts_sentence`（后文须构成小写开头的完整句，`;` `:` 不算句末）、中文提示（`extract_cjk_hints`、`blank_cjk_hints`）、表达库题 `is_expression_bank_question`、半句翻译（`partial_translation_blanks`、`trim_partial_translation_answer`）、连线题序号清理 `link_label`、重做按钮文字（`REDO_LABELS`、`_is_redo_label`） | 提示/翻译题答案裁剪、重做按钮文字识别 |
| `unipus_helper/question_parser.py` | 一般播放器解析入口 `QuestionParser`（`strategies` 顺序、`parse_all()`、容器查找步骤表 `CONTAINER_STEPS`）；基类 `QuestionParserStrategy` 在 `parser_base.py` | 题目识别错类型、漏题、重复题 |
| `unipus_helper/parser_strategies/` | 各题型 `*Strategy`（`can_parse()`/`parse()`），按题型分子模块，见下文「解析策略分布」；`from unipus_helper.parser_strategies import XxxStrategy` 照常可用 | 某一题型解析错误 |
| `unipus_helper/prompt_builder.py` | `PromptBuilder`：按题型组织发给模型的提示词 | AI 答案格式或内容不对 |
| `unipus_helper/writing_rules.py` | 写作题规则：`writing_requirement` / `question_writing_requirement`（是否写作题、要多少词、文体分类 `detect_writing_genre`）、`extract_word_range`、`count_english_words`、`strip_markdown`、`WORD_HINT_PATTERN` | 写作题字数不够、文体/语言质量、提交内容带 Markdown 星号 |
| `unipus_helper/ai_client.py` | `OpenAICompatibleClient`：模型请求、材料上下文、重试；临时隔离上下文 `isolated_context`，阅读材料标签 `READING_LABEL` | 模型请求失败、上下文丢失 |
| `unipus_helper/tts.py` | `TTSEngine`、`SAPI_TTS_SCRIPT`：录音题用的文本转语音 | TTS 合成失败、声音选择 |
| `unipus_helper/vocabulary.py` | `VocabularyStore`、`_similarity`：词汇题本地词表 | 词汇题匹配 |
| `unipus_helper/answer_executor.py` | 一般播放器答题执行器 `AnswerExecutor` 本体：`execute()` 按题型分派、按题号截取答案、答案文本清理、提交按钮判断与 `submit()`、通用答案解析；以及 `mark_whole_text_answer` | 答案切分不对、提交按钮找不到 |
| `unipus_helper/executor/` | `AnswerExecutor` 按题型拆出的 mixin：`choice.py`（选择、排序、各类填空）、`record.py`（录音、朗读、角色扮演）、`text.py`（文本与 My voice）、`matching.py`（匹配）、`dropdown.py`（下拉选择填空），见下文「AnswerExecutor 方法分布」 | 答案正确但没填进去、下拉选不中、录音题异常 |
| `unipus_helper/publish/frame.py` | 新版课程 iframe：`PublishPlayer`（找 iframe、判断是否发布型页面）、iframe 嵌套深度状态 `_get/_set_publish_iframe_depth`（全程序只有这一份）、`PublishFrameContext`、`PublishTaskScope` | 进不去/退不出 iframe、任务范围越界 |
| `unipus_helper/publish/parser.py` | `PublishQuestionParser`：新版课程题组与题型解析 | 新版课程题目识别错 |
| `unipus_helper/publish/executor.py` | `PublishAnswerExecutor`（继承 `AnswerExecutor`）：新版课程选择、填空、下拉、匹配、录音与提交 | 新版课程填答/提交问题 |
| `unipus_helper/content_handlers.py` | `ContentHandler` 及 `DiscussionBoardHandler`、`AudioHandler`、`SelfCheckHandler`、`VideoHandler`、`FlashcardHandler` | 讨论区、音视频播放、自测、单词卡页面 |
| `unipus_helper/answer_prefetch.py` | `AnswerPrefetch`：后台线程提前向模型要答案 | 预取答案卡住或用错材料 |
| `unipus_helper/page_waits.py` | `_wait_for_unit_container`（含 SSO 跳转检测 `_SsoRedirectError`）、`_format_webdriver_error`、`_dismiss_known_info_overlays`、提交网络钩子与超时诊断（`_SUBMIT_MONITOR_JS` 页面脚本、`_install_submit_network_hook`、`_read_submit_network_state`、`_is_network_submit_confirmed`、`_read_submit_progress_toast`、`_describe_submit_timeout_state`；iCorrect 判定顺序与诊断字段见 [handoff/2026-12-15_08](handoff/2026-12-15_08_icorrect-submit-wait.md)） | 单元切换超时、提交超时诊断 |
| `unipus_helper/accounts.py` | 「账号管理」保存的账号（账号、密码、备注）读写、校验与旧版 `config.json` 账号一次性导入 | 账号保存、去重、导入问题 |
| `unipus_helper/native_ui.py` | 配置读写与校验、Qt 模型、Python/QML 桥接、原生窗口启动 | 配置保存、界面状态与后端不同步、Qt 启动问题 |
| `unipus_helper/mcp_clients.py` / `mcp_panel.py` / `qml/McpPanel.qml` | 桌面端「MCP 接入」页：`mcp_clients`（不依赖 Qt、不导入 `unipus_helper.mcp`）定位源码根与 `.venv` 解释器（打包版从 exe 目录往上找）、生成 `unipus-helper` 条目（`PYTHONPATH`、打包版加 `--config`）、安全读写客户端 `mcp_config.json`（空文件当 `{}`、损坏拒写、先备份、保留其他服务）；`CLIENTS` 目前只有 Antigravity CLI；`mcp_panel.McpPanelBridge` 挂在 `NativeBridge.mcp` | 「MCP 接入」页状态不对、写入配置失败、要支持新客户端 |
| `unipus_helper/model_profiles.py` | 多模型方案（`model_profiles` / `active_model_id`）纯函数：`normalize_model_profiles`（旧配置迁移为 `default` 方案、空列表但顶层手填也迁移、启用方案缺失取第一条、顶层 5 个 AI 字段同步为启用方案）、`validate_model_profiles`、`activate_model_profile`、`public_profile_summaries`（给 QML，不含 API Key）；`Config.from_dict` 冷启动也先归一化 | 模型方案保存/切换不生效、旧配置迁移 |
| `unipus_helper/workbench_controller.py` | 工作台状态、任务选择、异步扫描/执行、停止/重启、日志与脱敏 | 任务调度、停止后续跑、状态/日志不一致、浏览器重启 |
| `unipus_helper/next_round_queue.py` | `NextRoundQueueMixin`：运行中预选「下一轮」任务（`_queued_next_ids`，本轮任务 `_active_task_ids` 锁定）；`_run_operation` 的 finally 调 `_settle_next_round`：正常结束自动接力开新一轮（动作名「自动接力处理」、独立轮次与日志），手动停止/异常只把预选并回勾选不自动开 | 运行中勾选、下一轮不接力/误接力 |
| `unipus_helper/run_history.py` | 统一运行轮次模型（`create_run_record`、`build_run_title`、`task_identity_key`、`hydrate_run_record`、`build_run_views`、`trim_logs_for_bucket`、`prune_old_runs`、`filter_entries_by_run`）：支撑「任务处理」轮次折叠页、跨重扫分数同步、低分/跳过重做与「运行日志」按轮次分桶隔离 | 轮次命名、跨重扫定位、单轮日志裁剪与淘汰 |
| `unipus_helper/log_sections.py` | 日志五个分区与归类、按区/所选/单行/上下文/时间线复制格式、文本模式纯文本、AI 排查包（`format_ai_diagnostic_bundle`，支持单轮 `run` 范围与本轮任务清单，超长时按「最新 → 错误窗口 → 开头 → 提醒窗口」裁剪）、异常诊断报告 | 日志进错分区、复制内容或排查包格式不对 |
| `unipus_helper/qml/LogView.qml` 等日志与轮次组件 | `TaskHistoryView`（「任务处理」分页，左侧轮次列表 + 右侧详情的主从布局，默认选最新一轮，低分/跳过重做/查分与「查看本轮日志」）、`LogWorkspace`（「运行日志」页：左侧轮次列、右侧工具栏 + 分区下划线标签 + 列表/文本，框选后底部浮动胶囊复制，工具栏按右栏宽度分档 `toolsTier`）、`LogRunRow`（两行轮次行，悬停/选中才显示「复制」「AI包」）、`LogView`（列表：框选、行尾悬停复制、右键菜单）、`LogTextPane`（文本模式：有选区或不在底部时不覆写，只提示刷新）、`LogMenu`/`LogMenuItem`/`LogMenuSeparator`（暗色菜单）、`IconButton`；配置窗口 `ConfigEditor.qml` 为左侧分组导航（模型/评分/语音/浏览器）+ 模型方案增删复制启用，顶栏 `AccountSummary.qml` 带模型一键切换菜单，`UiCombo.qml` 为统一下拉框 | 任务处理轮次交互、日志折叠/复制交互、工具栏溢出 |
| `unipus_helper/homework.py` | 「我的作业」：待作答/批阅中/已批阅三个列表扫描、通过平台列表接口读取状态与分数（接口不可用时退回读卡片）、打开作答页（新标签页）；答题复用 `AISolver._process_current_tab_content()`，经 `_page_submit_override` 换成 `hold_for_manual_submit`：**作答完毕不自动提交**，只打印题卡完成度并返回 `MANUAL_SUBMIT`，作答页保持打开等用户手动提交（`submit_homework` 保留未用） | 作业扫不到、打不开、提交弹窗没处理 |
| `unipus_helper/mcp/` | MCP Server（`python -m unipus_helper.mcp`，方案 [2026-12-17_mcp-server-integration](plans/2026-12-17_mcp-server-integration.md)）：`stdio_guard`（fd 0/1 只留给 JSON-RPC，print/日志走 stderr + 环形缓冲 + `logs/mcp_*.log`）、`session`（账号脱敏、与桌面端共用单实例互斥锁、懒创建 `UCampusBot(skip_check=True)`、浏览器锁、任务短 ID）、`jobs`（长耗时工具返回 job_id，`stop` 不经过浏览器锁）、`tools_session` / `tools_task` / `tools_page` / `dom_snapshot` / `dom_actions`（纯 Python 工具实现；`guards` 作业提交护栏）、`answer_bridge`（外部作答：换掉 `ai_client.client`，job 进入 `awaiting_answer`）、`prompts`、`server`（mcp 2.x `MCPServer` 注册与 stdio / 带 token 的 Streamable HTTP）。顶层不得导入 PySide6 / ucampus_bot / UnipusAI_Helper | 外部 AI 客户端连不上、工具报错、截图角标残留、外部作答卡住（使用说明见 [MCP_GUIDE.md](MCP_GUIDE.md)） |
| `unipus_helper/course_catalog.py` | 扫描课程目录、单元切换、任务状态和目录 DOM 读取 | 扫描不到课/任务、单元切换错误、课程目录结构变化 |
| `unipus_helper/task_grading.py` | 将学习记录匹配到扫描任务，汇总计分、得分、进度及筛选条件 | 计分/得分/进度显示不正确，计分任务筛选异常 |
| `unipus_helper/browser.py` | Edge/Chrome 规格、安装路径探测、Selenium 后端选择和退出 | 浏览器选择、路径探测或后端切换 |
| `unipus_helper/environment_checker.py` | 操作系统、浏览器和 FFmpeg 检测及安装引导 | 启动前检查或 FFmpeg 检测问题 |
| `unipus_helper/answer_api.py` | 官方答案接口、答案解密与结构化、缓存、请求及输入校验 | 官方答案未命中、接口错误、缓存或答案结构问题 |
| `unipus_helper/transcript_fill.py` | 新版普通音视频填空的逐空原文核验（官方字幕逐词严格；Whisper 转写 `from_asr=True` 时允许拼写相近的音近纠偏 `_asr_supported`） | 模型引文不匹配、词数限制、待人工确认 |
| `scripts/simulate_score.py` | 独立的离线单选题分数模拟 | 目标分不可达、夹具分值有误；不参与正式作答 |
| `unipus_helper/record_skip.py` | 跟读与录音任务跳过规则 | 跳过模式判断不符合预期 |
| `unipus_helper/study_pacing.py` | 阅读用时估算与输入速度换算 | 阅读等待/文本输入节奏测试 |
| `unipus_helper/audio_recognizer.py` | Whisper 本地模型加载、音频下载和转写缓存 | 听力转写失败或缓存异常 |
| `unipus_helper/paths.py` | 源码/打包运行时的项目和 QML 路径 | 打包后资源路径异常 |
| `unipus_helper/qml/` | QML 主工作台、任务列表、日志、配置窗口、主题与图标 | 布局、文字、交互、样式问题；主窗口看 `Main.qml`，配置窗口看 `ConfigEditor.qml` |
| `tests/` | 离线单元测试、回归测试和 QML 冒烟测试 | 新行为的回归验证；按对应功能选择测试文件 |

## AISolver 方法分布（`unipus_helper/solver/`）

`AISolver` 继承下面的 mixin，所有方法仍挂在 `AISolver` 上，`self.xxx()` 互相调用、`patch.object(AISolver, ...)` 都照常可用。下表只按职责说明；要查方法的具体位置，运行 `python scripts/solver_method_map.py 名字片段`，会输出「方法名  文件:行号  类名」（只读源码，不导入应用）。

| 文件 | 类 | 内容 |
| --- | --- | --- |
| `solver.py` | `AISolver` 本体 | `__init__`、停止（`request_stop`/`_should_stop`）、驱动错误判断（`_is_fatal_driver_error`/`_is_window_closed_error`/`_is_driver_timeout_error`）、`_ensure_active_window`、`_run_tracked_tab`、题目进度跟踪 `_track_*`、`_execute_publish_question` |
| `task_flow.py` | `TaskFlowMixin` | `process_selected_tabs`（批量处理、低分重做）、读分（`_read_task_score`、`read_task_page_score`、`_read_publish_scope_score`；批量提交后的 `_read_current_attempt_score` 在新版播放器上走 `_wait_publish_attempt_score` 轮询 iframe 题组分数，顶层 `PAGE_SCORE_JS` 跨不过 `ipub.unipus.cn`；只读查分打开任务用 `_open_task_for_page_score`，停在根路由 `PAGE_SCORE_ROUTE_REOPEN_AFTER` 秒后重进一次，读不到时 `_report_page_score_missing` 输出「查分现场诊断」）、重做入口（`REDO_ENTRY_JS`，会顺带扫描平台答案：iPublish「答案」卡片按题提取、嵌套节点只留最外层；`_prepare_completed_task_redo`、`_prepare_selected_low_score_redo`；旧版播放器直接可作答页用只读的 `DIRECT_REDO_READY_JS` / `_check_direct_editable_redo_page`，不点「提交」；计分视频弹题页播放前没有作答控件，按「可见视频 + 页面上没有任何作答控件」放行，返回 `videoCount`）；旧版播放器停在课程根路由 `#/course-v2:.../` 用模块级 `_is_explorationpc_root_route` 判断，`_wait_completed_task_redo_entry` 宽限一次 `REDO_ROUTE_GRACE_SECONDS`，`_reopen_task_stuck_on_root_route` 回目录重进一次；低分同轮复重做受阻只记 `_retry_stop_reason`，不覆写已完成状态）、`_click_directory_task`、`_process_selected_tab` |
| `reading_context.py` | `ReadingContextMixin` | `_answer_chunked_fill`、阅读材料（`_load_reading_context*`、`_ensure_reading_context_for_ai`、`_load_learning_inline`）、词汇（`_vocab`、`_harvest_vocabulary`）、口语稿 `_speaking_script_for`、`_repair_questions`、写作题写入前字数核对与扩写 `_ensure_writing_length` |
| `page_flow.py` | `PageFlowMixin` | `_process_current_tab_content`（一般播放器当前页，拆成阶段方法，见下文「一般播放器当前页的处理流程」）、`_prepare_answer`、`_extract_single_answer`、`_generate_questions_signature`、本页阅读材料 `_extract_passage` |
| `tab_run.py` | （非 mixin） | 页面流程状态 `_TabRun`、阶段返回值 `_LOOP_CONTINUE` / `_LOOP_BREAK`；`page_flow`、`multi_block` 都从这里导入 |
| `multi_block.py` | `MultiBlockMixin` | 多题组页面：`_find_page_blocks`、`_process_multi_block_page`、`_block_label`、`_answer_question_block`；模块函数 `_block_directions`、`_passage_embedded` |
| `accumulation.py` | `AccumulationMixin` | 累积作答 `_process_tab_with_accumulation`、`_is_skipped_record_only_page`、音视频与答案预取（`_prepare_media_prefetch`、`_start_answer_prefetch`）、排序题按转写对齐（`_reorder_sorting_by_transcript` 等） |
| `page_nav.py` | `PageNavMixin` | `solve_current_page`、`_find_next_question_button`、内容哈希（`_generate_content_hash*`，说明节点用不等待的 `_visible_direction_now` 取）、一二级 Tab、`_handle_confirm_dialog`、`_page_needs_answer` |
| `answer_api_mixin.py` | `AnswerApiMixin` | 官方答案接口 `_answer_api_*`：准备、转换、对齐、覆盖判断、报告 |
| `publish_flow.py` | `PublishFlowMixin` | `_is_publish_page`、`_process_publish_content`、任务媒体播放、任务范围与题组遍历（`_publish_prepare_scope`、`_publish_process_next_group`、`_publish_answer_group`）、字幕/转写、AI 题目准备与提示、填空答案整理、翻页 |
| `publish_quiz.py` | `PublishQuizMixin` | 新版课程测验：`_publish_process_quiz`、`_publish_submit_quiz`、确认弹窗 `_QUIZ_CONFIRM_JS`、进度等待 |
| `sso_recovery.py` | `SsoRecoveryMixin` | `SSO_*` 常量、`_is_sso_login_url`、`_is_currently_on_sso`、`_recover_sso_login`、损坏页刷新、`_run_sso_autofill` |
| `media.py` | `MediaMixin` | 转写器释放、看图题截图 `_question_screenshot`、`_preprocess_audio_if_needed` / `_preprocess_video_if_needed`、音视频检测 |
| `submit_wait.py` | `SubmitWaitMixin` | `_wait_for_submit_complete`、`_find_visible_submit_button`、`_wait_for_content_change` |

注意：方法体里写死的 `AISolver.xxx(...)`（测试会传 `MagicMock(spec=AISolver)` 作 `self` 直接调用，所以不能改成 `type(self).xxx`）在 mixin 模块里按模块全局名 `AISolver` 查找。这些模块和 `publish/frame.py`、`publish/executor.py`、`page_waits.py` 不能在顶层 import `solver.py`（循环导入），模块级 `AISolver` 先占位 `None`，由 `solver.py` 末尾统一赋值。测试里替换名字类的 patch（如 `PublishFrameContext`、`WebDriverWait`、`select_course_unit`）要打到**调用方方法所在的 mixin 模块**。

`tests/test_solver_wiring.py` 是这套接线的护栏，以下任一情况都会让单测失败：
- 写了 `AISolver.xxx` 却没加占位；
- 加了占位却没登记进 `solver.py` 末尾的赋值列表；
- 两个 mixin 定义了同名方法（按 MRO 只有一个生效）；
- `solver_method_map.py` 的输出与运行时的类对不上。

测试桩 `solver_stub()`（`tests/test_task_safety.py`）是 `MagicMock(spec=AISolver)`。它会接住 `self.xxx(...)` 并返回 MagicMock，真实逻辑不执行。登记在 `REAL_METHODS` 里的方法例外，默认走真实实现。因此：
- 新加的纯逻辑方法（不碰浏览器、AI、文件）登记进 `REAL_METHODS`，生产代码就可以直接写 `self.xxx(...)`；
- 没登记的方法，在桩驱动的测试里仍然要写 `AISolver.xxx(self, ...)` 才会执行真实代码。

### 一般播放器当前页的处理流程（`page_flow.py`，状态在 `tab_run.py`）

`_process_current_tab_content` 只负责逐页循环（2026-12-14 整理方案 01 拆分）。一次调用的状态都放在 `_TabRun` 里：任务级计数跨页保留，页面级字段每页重新赋值。`note` / `update_submit_state` / `refresh_page_keys` 负责登记题目进度。

阶段方法都接收 `run`，返回值的含义如下：

- `None`：进入下一阶段；
- `True` / `False`：任务以这个结果结束；
- `_LOOP_CONTINUE` / `_LOOP_BREAK`：对应原来逐页循环里的 `continue` / `break`。

| 方法 | 做什么 |
| --- | --- |
| `_enter_tab_content` | 停止检查、SSO、内容哈希与去重、Publish 分流、官方答案预查、低分重做准备 |
| `_process_tab_page` | 按顺序跑下面各阶段，返回第一个非 `None` 的结果；本页有 2 个及以上独立大题块时改走 `_process_multi_block_page`（见下文「多题组页面」） |
| `_prepare_tab_page` | 每页开始：停止检查、中途掉到 SSO 时重新登录（每个任务最多一次）、音视频预处理 |
| `_parse_tab_page` | 解析题目与阅读材料、题目签名去重、登记进度 |
| `_run_special_handlers` | 内容处理器（音视频、讨论区、闪卡）与自评；视频页底部有可用「提 交」（`_has_video_page_submit_button`，与 `DIRECT_REDO_READY_JS` 同一认定）时视为计分视频弹题页，播完后 `_submit_scored_video_page` 提交并确认（「我的作业」交给专用钩子），否则按学习内容直接完成 |
| `_split_page_questions` | 分成普通题、录音题、跳过的录音题 |
| `_answer_record_questions` | 逐条录音（需要时先补词汇表） |
| `_answer_normal_questions` | 普通题的入口，依次调用下面 5 个方法 |
| ├ `_answer_from_official_api` | 官方答案命中整页时直接填写，跳过 AI |
| ├ `_prepare_ai_context` | 要问 AI 时才补抓原文、词汇表和音视频转写 |
| ├ `_answer_large_fills` | 超过 8 个空的填空题分块作答 |
| ├ `_get_ai_response` | 用预取结果或同步问 AI，结果存进 `run.ai_response`（每页先清空） |
| └ `_write_answers` | 用 `_prepare_answer` 逐题取答案（写作题扩写在这里），然后写入，失败的走二次修正 |
| `_submit_self_check_page` | 只有自评时直接提交 |
| `_go_to_next_page` | 有「下一题」按钮就翻页 |
| `_submit_or_finish_tab` | 最后一页：提交（或交给「我的作业」的专用钩子，钩子返回 `MANUAL_SUBMIT` 时记 `_last_tab_outcome = MANUAL_SUBMIT`、不提交）；没有可答内容时判定为跳过、出错或重新登录 |

**多题组页面**（`multi_block.py`；「我的作业」整卷 `unipus-test-layout`：`.question-wrap` 下平铺多个 `.question-abs-question`，各有自己的指示、材料和题型；2026-12-14 方案 04）：

- **大题块认 `.question-abs-question`，不认 `.question-basic`**：平台所有题型组件外层都有 `.question-abs-question`，只有 Basic 题型才带 `.question-basic`；选词填空外层是 `.question-abs-material-banked-cloze`（词库 `div.option` 默认 `opacity:0` + 同文字 `.option-placeholder`，空位输入框由 React Portal 挂进 `.fe-scoop`，里面有隐藏的从 0 起编的 `.question-number`）。`QuestionParser.QUESTION_BLOCK_SELECTOR`、`block_label`、`parser_base.QUESTION_BLOCK_XPATH`（取最外层）/ `TOP_QUESTION_BLOCKS_XPATH` 三处要一致（2026-12-15）。

- `QuestionParser.find_question_blocks()` 找出大题块（不足 2 个返回 `[]`，走上表原路径）；兜底认多个顶层 `.layout-container`，但要求页面有多篇材料或选择题与其他题型混排，录音页不认。
- `_process_multi_block_page` 先对每块 `parse_block()`，任一块 `incomplete` 就停止，不问 AI、不提交；全部认全后逐块 `_answer_question_block`：`_extract_passage(root=block)` 取本块材料并按学习节奏等待，进入 `ai_client.isolated_context(本块文章, inject=...)`：原地清空材料列表后只注入本块文章（题干已内嵌全文的段落匹配/选词填空 `inject=False`，不重复注入；本块没有文字材料时保留外层音视频转写），对话历史清空；退出时（含异常）恢复外层上下文，保留块内新增的音视频转写。每块跑 `_run_special_handlers` → `_split_page_questions` → `_answer_record_questions` → `_answer_normal_questions`，进度位置是 `第N页·21~25题`。全部完成后再交给 `_go_to_next_page` / `_submit_or_finish_tab` 统一提交。
- 块级 `_TabRun.scoped_material=True`：`_prepare_ai_context` 不再补抓整页材料；需要切 Learning/词汇页（要整页重新解析）时直接停止，不提交。
- 整页 `parse_all()` 末尾有守卫 `_flag_uncovered_blocks`：页面上有带作答控件、但没有任何已解析题目落在里面的大题块时置 `incomplete`。
- 策略在多题组页面只读本块指示（`parser_base.question_block_scope`），不跨块用整页第一个指示。

拆出来的阶段方法都登记在 `REAL_METHODS` 里。新增阶段方法时也要登记，否则桩驱动的测试会把它吞掉。`tests/test_page_flow_paths.py` 固定了各条提前返回、翻页和提交的路径，其中「在每个停止检查点停下」那组测试要求停止之后不再解析、点击、作答或提交。

## AnswerExecutor 方法分布（`unipus_helper/executor/`）

2026-12-14 整理方案 01 的 4.3 把 `AnswerExecutor` 的作答方法按题型原样搬到 mixin，对外仍然 `from unipus_helper.answer_executor import AnswerExecutor`。`PublishAnswerExecutor` 继承 `AnswerExecutor`，覆盖和 `super()` 调用都不受影响。

| 文件 | 类 | 内容 |
| --- | --- | --- |
| `answer_executor.py` | `AnswerExecutor` 本体 | 答案标签与题号正则、`execute()` 分派、`_strip_given_prefix`、按题号截取答案（`_extract_answer_by_number` 等）、`_clean_direct_text_answer`、提交按钮判断与 `submit()`、通用答案解析（`_parse_choice_letters`、`_split_numbered_answers`、`_parse_banked_answer`） |
| `executor/choice.py` | `ChoiceFillMixin` | 单选、多选、排序（React / 拖拽 / JS 三种方式）、选词填空 `_fill_banked_cloze`、填空 `_fill_fill_in`、听力填空 `_fill_listening_fill_in` |
| `executor/record.py` | `RecordMixin` | 录音 `_answer_record`、朗读 `_answer_oral_aloud`、词汇跟读、角色扮演 `_answer_role_play`、单条录音 `_record_one_item`、TTS 合成、评分等待、`RECORD_*` 常量 |
| `executor/text.py` | `TextMixin` | 文本写入 `_fill_text` / `_fill_text_input_verified`、写入不一致诊断、My voice 生成 PDF 并上传、答案截断提醒 |
| `executor/matching.py` | `MatchingMixin` | `_fill_matching`、`_fill_paragraph_match` 及字母答案解析 |
| `executor/dropdown.py` | `DropdownMixin` | 下拉选择填空 `_fill_dropdown_select` / `_fill_dropdown_blanks`、打开菜单、挑选项、整题回读 `_verify_dropdown_blanks`、JS 兜底 `_force_select_by_js` |

留在本体的都是其他模块按类名调用的方法（如 `AnswerExecutor._parse_banked_answer`、`_clean_direct_text_answer`、`_is_submit_button`），或者多个题型共用的方法。

规则：
- **mixin 模块不能导入 `answer_executor`**，会循环导入。方法体里要按类名引用时，写本 mixin 的类名或用 `self` / `cls`。
- **测试要替换某个方法用到的全局名**（如 `ActionChains`、`_dismiss_open_dropdowns`）时，patch 要打在该方法所在的 mixin 模块上。本体已经删掉了不再用到的导入，打错模块会直接报错。
- **`tests/test_executor_mixins.py` 是护栏**，以下任一情况都会让单测失败：
  - 本体与 mixin 之间同名；
  - `executor/` 下有 mixin 没接到 `AnswerExecutor` 上；
  - mixin 模块里写了 `AnswerExecutor`。

## 题目容器查找步骤表（`QuestionParser._find_containers`）

`parse_all()` / `parse_block()` 先用 `_find_containers(root)` 找出题目容器，再逐个交给 `strategies` 解析。它按 `QuestionParser.CONTAINER_STEPS` 的顺序一步步找，**第一步找到就返回**，所以顺序就是优先级（2026-12-15 整理方案 05 第 5 项从一长串 if 拆成步骤表，行为不变）。整页解析（`root is None`）时先检查讨论板，是讨论板就直接返回空列表。

| 顺序 | 步骤（方法 `_containers_<步骤>`） | 找什么 | 备注 |
| --- | --- | --- | --- |
| 1 | `role_play` | 带 `.role-play-wrapper` 的 `.layoutBody-container` | 不打印 |
| 2 | `vocab_read_aloud` | `VOCAB_READ_ALOUD_SELECTOR` | |
| 3 | `oral_aloud` | 带朗读按钮的 `.p-oral-aloud` | |
| 4 | `video_dub` | `.question-video-dub-pc` | |
| 5 | `record` | `_find_record_containers` | 整页时无参调用 |
| 6 | `checklist` | 含「got it」、表格和勾选图标的自评清单 | |
| 7 | `reading` | `_find_reading_question_containers`（共享材料的阅读问答） | 整页时无参调用 |
| 8 | `sequence` | 带排序控件的 `.question-common-abs-reply` | |
| 9 | `choice` | 独立选择题的 `.question-common-abs-reply` | **≥2 道才返回**，只有 1 道时交给后面 |
| 10 | `banked_cloze` | 有选项也有空的 `.layoutBody-container.has-material.has-reply` | 按块时先 `safe_find_elements(parent=root)`，找不到再退回 `_scoped_candidates` |
| 11 | `self_check` | 含「got it」和表格的 Self-check 勾选 | |
| 12 | `pure_video` | 视频容器 | 只返回第一个**没有题目控件**的 |
| 13 | `layout_container` | 有作答控件（含可见下拉）的 `.layout-container` | |
| 14 | `fallback` | `.layoutBody-container` / `.layout-reply-container` / `.reply-wrap` | |
| 15 | `reply_fallback` | 带 `textarea` 或填空输入的 `.question-common-abs-reply` | |

- **加新题型**：写一个 `_containers_xxx(self, root) -> List`（找不到返回 `[]`），在表里插一行，并想清楚要排在哪一步前面，否则会被前面的步骤截走（例如混在选择题页面里的新控件要排在 `choice` 前面）。
- 每步的打印文字（如「找到 N 道独立选择题」）是日志排查的依据，写在表的第三列，不要随手改。
- `tests/test_find_containers_steps.py` 固定了表的顺序和几步自带的条件：改顺序要同时更新测试里的 `EXPECTED_ORDER` 和上表。

## 解析策略分布（`unipus_helper/parser_strategies/`）

2026-12-14 整理方案 01 的 4.4 把原来的 `parser_strategies.py` 按题型原样拆成包。包的 `__init__.py` 重新导出全部 23 个类，并写了 `__all__`，所以 `question_parser.py`、`solver/media.py`、主模块的导入都没改。解析的优先顺序仍由 `QuestionParser.strategies` 决定，与类在哪个文件无关。

| 文件 | 策略类 |
| --- | --- |
| `choice.py` | `SortingStrategy`、`VocabularyTestStrategy`、`StandardChoiceStrategy`（单选、多选、听力选择、视频选择） |
| `fill.py` | `BankedClozeStrategy`、`ListeningFillInStrategy`、`FillInStrategy`、`DropdownSelectStrategy` |
| `record.py` | `RolePlayStrategy`、`VocabularyReadAloudStrategy`、`OralAloudStrategy`、`RecordStrategy`、`VideoDubStrategy` |
| `text.py` | `MyVoiceTextStrategy`、`TextInputStrategy`（简答、翻译、写作）、`GenericReplyStrategy`（写作题字数提示 `_input_hint` 在这里） |
| `matching.py` | `ParagraphMatchingStrategy`、`MatchingStrategy` |
| `content.py` | `DiscussionBoardStrategy`、`SelfCheckStrategy`、`AudioStrategy`、`VideoStrategy`、`VocabularyFlashcardStrategy`、`ChecklistStrategy` |

规则：
- **`MatchingStrategy` 的静态辅助方法被其他文件借用**，包括 `_hint_before`、`_statement_for`、`_sort_inputs`、`_container_segments` 等，使用方是 `fill.py` 的 `FillInStrategy` 和 `text.py` 的 `GenericReplyStrategy`。改这些方法要连带检查这两处。
- **依赖方向**：`fill` 和 `text` 依赖 `matching`，`matching` 不依赖别的子模块。不要加反向引用，否则会循环导入。
- **新增策略类**：放进所属题型的子模块，在 `__init__.py` 里导出并加进 `__all__`，再按优先顺序加到 `QuestionParser.strategies`。
- **子模块之间直接导入兄弟模块**，例如 `from unipus_helper.parser_strategies.matching import MatchingStrategy`。不要从包根导入，因为那时包可能才初始化一半。
- **`tests/test_parser_strategies_package.py` 是护栏**：类没导出、没进 `__all__`、重名，或者子模块从包根导入，都会让单测失败。

## 核心边界

- 配置与浏览器生命周期（已移到 `unipus_helper/app_runtime.py`、`unipus_helper/ucampus_bot.py`）：`Config`、`UCampusBot._ensure_environment()`、`_create_driver()`、`_login()`、`start()`。`UCampusBot.solver_cls` 在 `ucampus_bot.py` 里直接 import `AISolver`；`UCampusBot.app_globals`（= 主模块 `globals()`）仍由主模块设置。子模块不得 `import UnipusAI_Helper`。
- 题目数据结构：`QuestionType`、`Option`、`Question`。解析器产出 `Question`，执行器根据 `q_type` 分派；改题型时应同时检查解析、提示/答案来源、执行和提交。
- 一般播放器：`QuestionParser.strategies`（`unipus_helper/question_parser.py`）定义解析策略的优先顺序；各策略在 `unipus_helper/parser_strategies/` 的子模块里实现 `can_parse()` / `parse()`。`PromptBuilder`（`unipus_helper/prompt_builder.py`）组织发给模型的内容，`OpenAICompatibleClient.ask()`（`unipus_helper/ai_client.py`）发起模型请求，`AnswerExecutor.execute()`（`unipus_helper/answer_executor.py`）分派到对应 `_fill_*()`（按题型在 `unipus_helper/executor/` 下）实际操作 DOM。
- 发布型播放器（`unipus_helper/publish/`）：`PublishPlayer` / `PublishFrameContext`（`frame.py`）管 iframe；`PublishQuestionParser` 解析题组；`PublishAnswerExecutor` 处理选择、填空、匹配、录音与提交。
- 特殊内容（`unipus_helper/content_handlers.py`）：`ContentHandler` 及 `AudioHandler`、`VideoHandler`、`DiscussionBoardHandler`、`SelfCheckHandler`、`FlashcardHandler` 负责不适合一般问答流程的页面。
- 总调度：`AISolver.process_selected_tabs()` 处理批量任务和低分重做；`_process_selected_tab()` 导航到单个任务（都在 `solver/task_flow.py`）；`_process_current_tab_content()`（`solver/page_flow.py`）处理一般播放器当前内容；`_process_publish_content()` / `_publish_process_quiz()` 处理发布型内容；`solve_current_page()` 是当前页快捷处理入口。

官方答案不是独立的 UI 流程：`AISolver` 持有 `OfficialAnswerProvider`，并在一般页面或发布型题组处理中尝试匹配；覆盖不到或失败时，符合条件的题再回退到 AI。若答案来源切换异常，需一起检查答案接口接入、题目对齐和 AI 回退逻辑。

## 按问题现象定位

| 现象 | 建议检查顺序 |
| --- | --- |
| 程序打不开、配置未生效 | `UnipusAI_Helper.py` 的入口 -> `unipus_helper/app_runtime.py` 的 `Config.from_json()` -> `unipus_helper/ucampus_bot.py` 的 `UCampusBot` 初始化 -> `unipus_helper/native_ui.py` 的 `ConfigEditor.save()`；保存后不生效看热更新链路 `ConfigEditor._apply_saved()` -> `WorkbenchController.apply_config()` -> `UCampusBot.apply_config()` / `AISolver.apply_config()` -> 各组件 `apply_config()`（切换浏览器类型需「重启浏览器」）；确认改的是本地 `config.json` 还是模板 `config.example.json` |
| 浏览器打不开、登录失败、登录后未就绪 | 账号管理页「登录该账号」-> `WorkbenchController.login_account()` -> `UCampusBot.activate_account()`（`unipus_helper/ucampus_bot.py`）-> `UCampusBot._ensure_environment()` / `_create_driver()` / `_login()` -> `unipus_helper/browser.py` -> 环境检查；再看日志里的 Selenium 错误 |
| 扫描不到课程、漏任务、重复任务 | `unipus_helper/course_catalog.py` 的 `scan_tasks()`、`_scan_course_directory()`、单元选择逻辑 -> 页面路由与 DOM 选择器 -> `unipus_helper/workbench_controller.py` 的扫描结果装载 |
| 任务状态、计分、成绩显示错误 | `unipus_helper/task_grading.py` 的记录匹配与汇总 -> `course_catalog.py` 的数据采集 -> `WorkbenchController.snapshot()` -> `NativeBridge.refresh()` |
| 某题识别错类型、漏识别或识别出重复题 | 先确定播放器类型；一般页面检查 `QuestionParser.strategies` 顺序及对应策略的 `can_parse()` / `parse()`，再看 `_find_containers` 的步骤表（见「题目容器查找步骤表」）；发布型页面检查 `PublishQuestionParser` 的题组和题型解析 |
| AI 答案内容不对或缺少材料上下文 | `PromptBuilder` 的题型构造 -> `OpenAICompatibleClient.ask()` -> `AISolver` 的阅读/音视频上下文准备与官方答案回退选择 |
| 答案正确但网页没有正确填入 | 一般页面看 `AnswerExecutor.execute()` 和对应 `_fill_*()`（`unipus_helper/executor/` 下按题型分文件）；发布型页面看 `PublishAnswerExecutor` 对应填答方法；重点确认 `Question` 中的 DOM 元素、选项字母与空位顺序 |
| 已填答但提交失败/未确认完成 | 对应播放器执行器的提交方法 -> `AISolver._wait_for_submit_complete()`（`solver/submit_wait.py`）、页面变化/提交确认逻辑；结合日志确认是按钮、异步评分还是网络状态问题 |
| 录音、跟读、口语、TTS 或音视频异常 | `AnswerExecutor` 的录音方法（`unipus_helper/executor/record.py`）、`unipus_helper/tts.py` 的 `TTSEngine`、`unipus_helper/page_scripts.py` 的录音 JS 与 `unipus_helper/content_handlers.py` 的 `VideoHandler` -> `unipus_helper/audio_recognizer.py` -> `unipus_helper/record_skip.py` |
| 任务被错误标记完成、未完成或反复重做 | `AISolver.process_selected_tabs()` 的返回状态与回调 -> `AISolver._score_is_abnormal()` / `_read_task_score()` -> `WorkbenchController._task_done()` / `_task_skipped()` |
| 界面按钮、列表、筛选或日志异常 | `unipus_helper/qml/Main.qml` 和相关 QML 组件 -> `NativeBridge` -> `WorkbenchController`；确认界面桥接传入的 action、ID、状态字段一致；日志复制看 `NativeBridge.copy*` / `exportLogs` / `openLogsFolder` -> `log_sections.format_*`，排查包的环境与进度来自 `WorkbenchController.diagnostic_context()` |
| 官方答案接口异常 | `unipus_helper/answer_api.py` 的 `OfficialAnswerProvider.prepare()`、答案结构转换/缓存 -> `AISolver._answer_api_*()`（`solver/answer_api_mixin.py`）的页面对齐和回退 |

## 调试与验证建议

1. 先记录复现页面属于一般播放器还是发布型播放器、题型、操作步骤和完整相关日志；不要只根据“答案错了”判断是模型问题。
2. 用调用链把问题分层：页面/DOM 采集 -> 题型与题目数据 -> 答案来源/提示 -> DOM 执行 -> 提交确认 -> UI 状态。找出最早偏离预期的一层再改。
3. 改解析规则时优先补充对应的离线回归测试；改提交或任务完成条件时同时覆盖成功、失败和超时，避免误标记完成。
4. 运行测试：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`。CI 还会编译 Python 源码并执行 QML 离线冒烟测试（见 `.github/workflows/ci.yml`）。
5. 变更前先检查 `git status`。`config.json`、日志、缓存、`_debug/` 和根目录探针脚本属于本地配置或排查材料，不要把它们当成正式模块，也不要在修复时覆盖或提交其中的用户数据。
6. 代码体量：文件 1000 行、函数 150 行，已超标的登记在 `scripts/size_budget.json`。`python scripts/size_report.py` 列出预算余量和拆分候选（行数 × 近 30 天修改次数）；超预算怎么处理见 AGENTS.md「代码体量与拆分」，拆分流程见 [SPLITTING.md](SPLITTING.md)。

## 主要测试分布

- `tests/test_core_modules.py`：课程扫描、任务计分、浏览器、工作台和 UI 桥接辅助逻辑。
- `tests/test_task_safety.py`：任务执行状态、停止/失败、提交确认等安全边界。
- `tests/test_answer_parsing_and_config.py`：配置、认证解析、答案格式与执行器解析。
- `tests/test_answer_api_ci.py`、`tests/test_pr83_answer_api_hardening.py`：官方答案接口、缓存、请求和防护逻辑。
- `tests/test_publish_quiz.py`：发布型播放器题组范围、答案准备、填答和提交流程。
- `tests/test_pr84_parser_executor_fixes.py`、`tests/test_issue75_fixes.py`：解析器/执行器及已修复边界的回归测试。
- `tests/test_page_flow_paths.py`：一般播放器当前页流程（`_process_current_tab_content` 各阶段）的提前返回、翻页与提交路径。
- `tests/test_solver_wiring.py`、`tests/test_executor_mixins.py`、`tests/test_parser_strategies_package.py`：`AISolver`、`AnswerExecutor` 的 mixin 接线护栏和解析策略包的导出护栏。
- `tests/test_code_size_budget.py`：代码体量预算护栏（扫描与核对逻辑在 `scripts/size_report.py`）。
- `tests/test_qml_smoke.py`：Python 编译与 QML 组件加载冒烟测试。

测试文件名带有历史 PR 或 Issue 编号；新增测试可按职责归到现有文件，不必沿用历史编号命名。
