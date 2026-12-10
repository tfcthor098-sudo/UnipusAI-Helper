# 2026-12-10 拆分 UnipusAI_Helper.py 第 4/4 步：AISolver 按职责拆成 mixin（系列收尾）

- **日期**：2026-12-10
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `45a0496`
- **工作区状态**：代码与测试已提交 `b858d36`；本文档、README、CODEBASE_GUIDE 单独提交
- **记录人**：Claude
- **方案**：[../plans/2026-12-10_split-04_aisolver.md](../plans/2026-12-10_split-04_aisolver.md)；通用规则见第 1 步方案第 2 节；上一步：[2026-12-10_06_split-03-answer-executor-and-handlers.md](2026-12-10_06_split-03-answer-executor-and-handlers.md)

## 1. 背景与问题

按四步方案执行最后一步：把主模块里约 5400 行的 `AISolver` 按职责拆成 mixin，放进新包 `unipus_helper/solver/`，`AISolver` 继承这些 mixin。只搬家，不改行为、方法名和日志文案。做完后主模块只剩转发导入、`UCampusBot.app_globals = globals()` 和 `start_application`。

## 2. 根因与设计决策

- **搬运方式**：新脚本 `%TEMP%\split04\cut.py` 用 `ast` 列出 `AISolver` 的 186 个成员（方法和类属性），每个成员的片段从上一个成员结束的下一行开始，到本成员结束为止（成员前面的注释和空行跟着这个成员走），再按「起始成员 ~ 结束成员」区间分组；脚本会断言所有片段拼起来和原类体逐字相同。`gen.py` 生成模块：先抄主模块全部 import，再用第 3 步的 `prune.py`（pyflakes）删掉没用的，最后用 `merge_imports.py` 合并排序。
- **分组**：完全按方案第 2 节，没有调整（MRO 顺序也按方案）：

  | 文件 | 类 | 成员数 | 行数 |
  | --- | --- | --- | --- |
  | `solver/solver.py` | `AISolver` 本体（`__init__` ~ `_record_unconfirmed_publish_question`） | 19 | 280 |
  | `solver/task_flow.py` | `TaskFlowMixin`（`process_selected_tabs` ~ `_process_selected_tab`） | 20 | 883 |
  | `solver/reading_context.py` | `ReadingContextMixin`（`_answer_chunked_fill` ~ `_repair_questions`） | 17 | 596 |
  | `solver/page_flow.py` | `PageFlowMixin`（`_is_skipped_record_only_page` ~ `_keyword_positions`；`_process_current_tab_content`；`_extract_single_answer` ~ `_page_needs_answer`） | 20 | 1144 |
  | `solver/answer_api_mixin.py` | `AnswerApiMixin`（`ANSWER_API_*` 常量 ~ `_answer_api_report`） | 22 | 374 |
  | `solver/publish_flow.py` | `PublishFlowMixin`（`_is_publish_page` ~ `_publish_play_task_media`；`_publish_prepare_scope` ~ `_publish_find_next_button`） | 43 | 1233 |
  | `solver/publish_quiz.py` | `PublishQuizMixin`（`QUIZ_SUPPORTED_KINDS` ~ `_publish_process_quiz`） | 15 | 389 |
  | `solver/sso_recovery.py` | `SsoRecoveryMixin`（`SSO_LOGIN_HOSTS` ~ `_run_sso_autofill`） | 17 | 183 |
  | `solver/media.py` | `MediaMixin`（`_release_transcriber` ~ `_has_video_on_page`） | 10 | 362 |
  | `solver/submit_wait.py` | `SubmitWaitMixin`（`_wait_for_submit_complete` ~ `_wait_for_content_change`） | 3 | 163 |
  | `solver/__init__.py` | `from unipus_helper.solver.solver import AISolver` | — | 2 |

  类属性常量都跟着原位置走：`REDO_ENTRY_*`、`PUBLISH_GROUP_SCORE_JS`、`PAGE_SCORE_WAIT_SECONDS` 在 `task_flow`，`ANSWER_API_*` 在 `answer_api_mixin`，`PUBLISH_MEDIA_SELECTOR`、`PUBLISH_CAPTIONS_SCRIPT` 在 `publish_flow`，`QUIZ_*`/`_QUIZ_CONFIRM_JS` 在 `publish_quiz`，`SSO_*`/`_SSO_*_JS` 在 `sso_recovery`。同组常量之间的类体引用（如 `ANSWER_API_SUPPORTED_TYPES`）仍在同一个类里。已确认 `AISolver` 没有重名方法（拆开后 MRO 不会改变命中哪个）、没有 `self.__xxx`、没有 `super()`。

- **方法体里写死的 `AISolver.xxx`：没有改成 `type(self).xxx`（偏离方案 3.1，原因如下）**。mixin 里共有 46 处（`task_flow` 29、`page_flow` 9、`sso_recovery` 4、`publish_flow` 2、`publish_quiz` 2）。测试大量用 `solver_stub()` = `MagicMock(spec=AISolver)` 作 `self`，再调用 `AISolver.process_selected_tabs(solver, ...)`、`AISolver._process_selected_tab(solver, ...)` 等。原代码写 `AISolver._run_tracked_tab(self, ...)`、`AISolver._is_currently_on_sso(self)` 就是为了在 `self` 是 mock 时仍执行真实实现。改成 `type(self).xxx` 后 `type(self)` 是 MagicMock 的子类，取不到这些方法，测试会挂；改成 mixin 类名又会让 `patch.object(AISolver, ...)` 失效。所以**方法体一字不改**，沿用第 3 步的做法：这 5 个 mixin 模块各放一个模块级 `AISolver = None` 占位（带注释），由 `solver/solver.py` 末尾在定义 `AISolver` 后统一赋值。运行时按全局名查到的仍是同一个 `AISolver` 类，语义和拆分前完全一样。
- **第 3 步的 3 个注入点**（`publish/frame.py`、`publish/executor.py`、`page_waits.py` 的 `AISolver`）：仍然不能改回顶层直接 import，因为 `solver` 包会 import 它们，反过来 import 就是循环导入。所以也改成由 `solver/solver.py` 末尾赋值，主模块不再参与；三处占位注释已同步改写。方法体没动。
- **`UCampusBot.solver_cls`**：按方案 3.3，`ucampus_bot.py` 顶层 `from unipus_helper.solver import AISolver`，`solver_cls = AISolver`（保留属性名，方便调试脚本或测试替换）。`AISolver._ensure_active_window` 里唯一一处 `UCampusBot._apply_background_keepalive(...)` 改成在调用前一行**函数内延迟导入** `from unipus_helper.ucampus_bot import UCampusBot`（方案允许的处理方式）。这是本步唯一的方法体改动；逐成员比对确认 186 个成员里只有这一个和原文不同。
- **主模块**：`AISolver` 类换成 `from unipus_helper.solver import AISolver  # noqa: F401`；末尾删掉 `UCampusBot.solver_cls` 和 3 个模块注入，只保留 `UCampusBot.app_globals = globals()`。原有 import 和转发导入全部保留（`globals()` 交给 GUI，调试脚本用 `H.X`）。5666 → 281 行。`_prepare_frozen_stdio` 第 1 步已移到 `app_runtime`，这里只保留转发导入。

## 3. 改动清单与核心符号

新增：`unipus_helper/solver/` 下 11 个文件（见上表）。

修改：
- `UnipusAI_Helper.py`：-5391 行（见第 2 节）。
- `unipus_helper/ucampus_bot.py`：顶层 import `AISolver`，`solver_cls = AISolver`，删掉过渡期注释。
- `unipus_helper/page_waits.py`、`unipus_helper/publish/frame.py`、`unipus_helper/publish/executor.py`：只改 `AISolver` 占位上方的注释（由谁赋值）。
- `docs/CODEBASE_GUIDE.md`：概览改为拆分已完成，新增「先看哪个文件」入口和「AISolver 方法分布」表，更新模块表与问题定位表里的文件位置、注入说明。
- 测试：见 3.1。

### 3.1 改过 target 的 patch（全部是「替换名字」类，改成调用方方法所在的 mixin 模块）

| 测试 | 原 patch | 改为 | 被测代码 |
| --- | --- | --- | --- |
| `test_publish_quiz.py` 232、294 | `patch('UnipusAI_Helper.PublishFrameContext')` | `unipus_helper.solver.publish_flow.PublishFrameContext` | `_publish_answer_group` |
| `test_publish_quiz.py` 474、500、625、689、720、754、890 | `patch('UnipusAI_Helper.PublishFrameContext')` | `unipus_helper.solver.publish_quiz.PublishFrameContext` | `_publish_process_quiz` |
| `test_publish_quiz.py` 502、627、691、722、756、892 | `patch('UnipusAI_Helper.WebDriverWait')` | `unipus_helper.solver.publish_quiz.WebDriverWait` | 同上 |
| `test_publish_transcript_fill.py` 102 | `patch('UnipusAI_Helper.PublishFrameContext')` | `unipus_helper.solver.publish_flow.PublishFrameContext` | `_publish_answer_group` |
| `test_rescore.py` 133 | `patch('UnipusAI_Helper.PublishFrameContext')` | `unipus_helper.solver.task_flow.PublishFrameContext` | `_read_publish_scope_score` |
| `test_redo_controls.py` 113 | `patch('UnipusAI_Helper.logger')` | `unipus_helper.solver.task_flow.logger` | `_prepare_selected_low_score_redo` |
| `test_sso_relogin.py` 277、294 / 278 | `patch.object(app, '_wait_for_unit_container')` / `patch.object(app, 'select_course_unit')` | `unipus_helper.solver.task_flow.*` | `_click_directory_task` |
| `test_task_safety.py` 583、619 | `patch.object(m, 'find_record_buttons')` | `unipus_helper.solver.media.find_record_buttons` | `_preprocess_audio_if_needed` |
| `test_task_safety.py` 737~738、779~780 | `UnipusAI_Helper.PublishFrameContext` / `WebDriverWait` | `unipus_helper.solver.publish_flow.*` | `_publish_play_task_media` |
| `test_task_safety.py` 1009/1025/1034/1090/1111 | `patch.object(m, 'WebDriverWait') as wait, patch.object(page_waits, 'WebDriverWait', wait)` | `patch.object(page_waits, 'WebDriverWait') as wait` | `_process_selected_tab`：`task_flow` 不用 `WebDriverWait`，只有 `page_waits._wait_for_unit_container` 用到，原来的 `m.WebDriverWait` 那层已经没有调用方 |
| `test_task_safety.py` 1010/1026/1035/1091/1112 | `patch.object(m, 'select_course_unit')` | `unipus_helper.solver.task_flow.select_course_unit` | 同上 |

**没改的一处**：`test_redo_controls.py` 162 `patch('UnipusAI_Helper.WebDriverWait', side_effect=short_wait)`。被测的 `_prepare_completed_task_redo` 从加入这条测试（`efbbffa`）起就没用过 `WebDriverWait`，这个 patch 拆分前就不起作用；`task_flow` 也没有导入 `WebDriverWait`，没有可改的目标。保持原样，测试照常通过（主模块仍有 `WebDriverWait` 转发导入）。

### 3.2 patch 核对方法与结果

- **哨兵**（`%TEMP%\split04\sentinel.py`）：给 `solver/*.py` 里的 `PublishFrameContext`、`WebDriverWait`、`select_course_unit`、`_wait_for_unit_container`、`find_record_buttons` 套一层计数，跑 6 个相关测试文件（187 项），看哪些测试调用到了没被 patch 的真实对象。改 patch 前用它找出每条测试经过哪个 mixin（`_publish_process_quiz` 的测试只经过 `publish_quiz`，不经过 `publish_flow`）。改完后只剩两类命中，都是测试本来就没 patch 这个名字、拆分前也走真实对象：`publish_flow.WebDriverWait`（`_check_fill_group_replacement`、`test_publish_transcript_fill._run_group`），以及 `task_flow._wait_for_unit_container`（`UnitSelectionTests`/`Issue73ReliabilityTests` 本来就测真实 `_wait_for_unit_container`，只 mock 了它里面的 `WebDriverWait`）。
- **毒化**（第 3 步的 `poison.py`）：把 `publish_flow/publish_quiz/task_flow.PublishFrameContext`、`publish_quiz.WebDriverWait`、`task_flow.select_course_unit`、`media.find_record_buttons` 换成会抛异常的函数，跑这 6 个文件：187 项全过，毒化函数被调用 0 次；`publish_flow.WebDriverWait` 对 `VideoPlaybackTests` 单独毒化：10 项全过，0 次。对照组：毒化没被 patch 的 `task_flow._wait_for_unit_container` 后，`UnitSelectionTests` 1 项失败、命中 3 次，说明检测方法有效。
- `test_redo_controls.py` 113 的 `logger` 不方便毒化，但这条测试会断言 `log.warning.call_args`，patch 没生效时会直接报错（剪切后、改 patch 前它确实报错了）。
- 剩余「替换名字」类 patch 用方案 2.4 的 grep 复查：只剩上面说的 `test_redo_controls.py` 162。

## 4. 验证与测试结果

- 基线：上一步记录 483 项通过、0 跳过。
- 剪切后、改 patch 前全量单测：15 失败 1 错误（都是上表里的 patch），符合预期。
- 改 patch 后全量单测（`UNIPUS_TEST_CHROMEDRIVER=...\158.0.8127.107\chromedriver.exe`，`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`）：**483 项通过，0 跳过**（57 秒）。
- 逐成员源码比对（`ast.get_source_segment`，含装饰器）：186 个成员，只有 `_ensure_active_window` 不同（延迟导入那一行和注释），没有多出或缺少的成员。
- `pyflakes`：`solver/` 和主模块没有 undefined name；剩下的 `f-string is missing placeholders`、`page_flow` 的 `on_transcript` 重定义、主模块 `start_application` 里的局部 `logger` 都是原代码就有的。
- 导入：`import UnipusAI_Helper`、`import unipus_helper.startup_splash`、先单独 `import unipus_helper.ucampus_bot` 都通过；`AISolver.__mro__` 是本体 + 9 个 mixin；`UnipusAI_Helper.AISolver is solver.AISolver is frame.AISolver is UCampusBot.solver_cls`。
- 源码直跑冒烟（`%TEMP%\split04\smoke.py`，以 `__smoke__` 名字 `runpy` 主模块，`QT_QPA_PLATFORM=offscreen`）：没有加载第二份 `UnipusAI_Helper`；`UCampusBot` 能构造，`debug_mode` 生效；GUI 拿到同一个 `gui_log_queue`；5 个 mixin 模块和 3 个第 3 步模块的 `AISolver` 都是本次运行的类；`UCampusBot.solver_cls is AISolver`。
- 调试脚本：`headless_*.py`、`submit_probe.py` 用到的 `H.AISolver`、`H.UCampusBot`、`H.PublishPlayer`、`H.QuestionParser`、`H.ActionChains`、`H.describe_directory_page_state`、`H.logger`、`H.gui_log_queue`、`H.setup_logging`、`H.APP_VERSION`、`H.DEBUG_MODE`、`Config` 都还能从主模块取到；**脚本本身未运行**（需要真实账号和浏览器）。
- 打包：见 4.1。
- **未运行**：真实账号端到端（登录、扫描、一般播放器与新版课程答题、测验提交、低分重做、SSO 掉线恢复），需要用户用新 exe 实测。

### 4.1 Windows 可执行包

确认 exe 和 chromedriver 都没在运行后，先把 `dist\UnipusAI-Helper-Redo-FastStartup\config.json` 和 `logs\` 备份到 `%TEMP%\unipus-dist-backup-20261210-split04`，再设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 运行 `.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean UnipusAI-Helper.spec`（日志 `logs\build-20261210-split04.log`，约 4.3 分钟，退出码 0）。`build\UnipusAI-Helper\PYZ-00.toc` 里能找到 `unipus_helper.solver` 包和全部 10 个子模块，不需要改 spec。打包后恢复了 `config.json`、`logs\` 和空的 `build\` 目录（`cmp`/`diff -r` 核对一致，自检后再次 `cmp` 一致）。`--smoke-test`（`QT_QPA_PLATFORM=offscreen`）退出码 0：`frozen`/`selenium_chrome`/`single_instance`/`config_editor`/`account_page`/`low_score_redo`/`startup_entry` 均为 true，`qml_files=2`，`torch=2.15.0+cpu`，`whisper=20250625`。自检走 `startup_splash` → `import UnipusAI_Helper` → `start_application`，说明打包版能正常导入 `solver` 包、`ucampus_bot` 的直接导入和 `solver.py` 末尾的赋值。

## 5. 后续注意事项与待办

- **拆分系列已完成**。以后改任务流程先查 `docs/CODEBASE_GUIDE.md` 的「AISolver 方法分布」，按方法名 `grep -n "def 方法名" unipus_helper/solver/*.py` 定位。
- 新增 `AISolver` 方法时，放进职责对应的 mixin；方法体里如果要写 `AISolver.xxx`，所在 mixin 模块要有 `AISolver = None` 占位，并加进 `solver/solver.py` 末尾的赋值列表，否则运行时是 `None`。更推荐直接写 `self.xxx`。
- 测试里替换名字类的 patch 要打到**调用方方法所在的 mixin 模块**；一条测试经过多个 mixin 时每个都要 patch。打在 `UnipusAI_Helper.X` 上不会报错，但不起作用。
- `test_redo_controls.py` 162 的 `WebDriverWait` patch 一直不起作用（见 3.1），以后整理测试时可以删掉，本步没动。
- `answer_executor.py`（2254 行）和 `publish_flow.py`（1233 行）仍偏大，以后需要时可以继续按题型或流程拆分。
- 请用户自己跑一下常用的 `headless_*.py` 调试脚本，确认转发导入后仍能用（没有测试覆盖）。
