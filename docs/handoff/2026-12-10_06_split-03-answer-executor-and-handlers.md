# 2026-12-10 拆分 UnipusAI_Helper.py 第 3/4 步：答题执行器、Publish（新版课程）、内容处理器与页面等待辅助函数

- **日期**：2026-12-10
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `f7d7101`
- **工作区状态**：3A 已提交 `6334091`，3B 已提交 `dec23e9`，3C 已提交 `b83008f`；本文档、README、CODEBASE_GUIDE 单独提交
- **记录人**：Claude
- **方案**：[../plans/2026-12-10_split-03_answer-executor-and-handlers.md](../plans/2026-12-10_split-03_answer-executor-and-handlers.md)；通用规则见第 1 步方案第 2 节；下一步：[../plans/2026-12-10_split-04_aisolver.md](../plans/2026-12-10_split-04_aisolver.md)

## 1. 背景与问题

按四步方案执行第 3 步：只搬家，不改行为、类名、函数名和日志文案。按方案建议分三次提交：3A 答题器，3B Publish，3C 内容处理器与辅助函数。做完后主模块只剩 `AISolver`、`start_application` 和转发导入。

## 2. 根因与设计决策

- **搬运方式**：沿用第 2 步的剪切脚本，新增 `%TEMP%\split03\mkspec.py`，按符号名用 `ast` 算出连续行号区间（区间里出现清单外的顶层语句就报错），不再手抄行号。新模块的 import 先抄主模块全部 import，再用 pyflakes 删掉没用到的（`prune.py`），最后合并同模块的重复 import 并按标准库 / 第三方 / `unipus_helper` 分组排序（`merge_imports.py`）。每段都核对过：原文能在目标模块里逐字找到。
- **`mark_whole_text_answer`**：不在方案清单里，它紧挨 `AnswerExecutor`，设置的 `whole_text_answer` 由 `AnswerExecutor` 读取，所以一起放进 `answer_executor.py`。调用方 `AISolver` 通过主模块的转发导入继续使用。
- **iframe 深度状态（方案说的最大风险点）**：grep 结果是 `_PUBLISH_IFRAME_DEPTHS`、`_PUBLISH_IFRAME_DEPTH_FALLBACK` 只被 `_get/_set_publish_iframe_depth` 直接读写；调用这两个函数的只有 `PublishPlayer.reset`、`PublishFrameContext` 和 `PublishAnswerExecutor`（切 iframe 后恢复深度的那段）。`AISolver` 没有直接碰这个状态。所以状态和两个函数一起放进 `publish/frame.py`，`publish/executor.py` 从 `frame` 导入函数。已核对 `UnipusAI_Helper._PUBLISH_IFRAME_DEPTHS is frame._PUBLISH_IFRAME_DEPTHS`，三个 publish 模块里只有 `frame.py` 定义了这个状态。
- **新增 3 个 `AISolver` 过渡注入点**：搬走的代码里有三处直接引用 `AISolver` 的静态方法：
  - `PublishFrameContext.__exit__` → `AISolver._is_fatal_driver_error` / `_is_window_closed_error`
  - `PublishAnswerExecutor._fill_text_input_verified` / `_type_by_keyboard` → 同上
  - `_wait_for_unit_container` → `AISolver._is_sso_login_url`

  子模块不能 import 主模块，所以沿用第 1 步 `UCampusBot.solver_cls` 的思路：`publish/frame.py`、`publish/executor.py`、`page_waits.py` 各放一个模块级 `AISolver = None` 占位（带注释），主模块文件末尾在 `UCampusBot.solver_cls = AISolver` 后面 `import` 这三个模块，再给它们的 `AISolver` 赋值。**方法体一个字没改**，运行时查到的仍是同一个 `AISolver` 类，测试里 `patch.object(AISolver, ...)` 这类改类属性的写法照样生效。注入用的 import 放在文件末尾，没有放到 `ensure_writable_temp_dir()` 前面（3B 提交时曾临时放在文件开头，3C 挪到末尾；已确认这几个模块导入时不会加载 torch/whisper，3B 那版也没有实际影响）。
- **`AnswerExecutor` 没拆类**：按方案整体搬走，2254 行。`PublishAnswerExecutor.__mro__[1] is AnswerExecutor` 已核对。
- **`publish/__init__.py`**：只有文档字符串，不再导出，按需从子模块导入。
- **`PublishQuestionParser._link_label`**：继续转调 `text_rules.link_label`，没改成 `staticmethod(link_label)`，保持逐字搬运。

## 3. 改动清单与核心符号

新增模块（静态 import，PyInstaller 自动收集）：

| 文件 | 行数 | 内容 | 提交 |
| --- | --- | --- | --- |
| `unipus_helper/answer_executor.py` | 2254 | `mark_whole_text_answer`、`AnswerExecutor` | 3A |
| `unipus_helper/publish/__init__.py` | 4 | 包说明 | 3B |
| `unipus_helper/publish/frame.py` | 316 | `PublishPlayer`、`_PUBLISH_IFRAME_DEPTHS`、`_PUBLISH_IFRAME_DEPTH_FALLBACK`、`_get_publish_iframe_depth`、`_set_publish_iframe_depth`、`PublishFrameContext`、`PublishTaskScope`；`AISolver` 占位 | 3B |
| `unipus_helper/publish/parser.py` | 646 | `PublishQuestionParser` | 3B |
| `unipus_helper/publish/executor.py` | 1009 | `PublishAnswerExecutor`；`AISolver` 占位 | 3B |
| `unipus_helper/content_handlers.py` | 1134 | `ContentHandler`、`DiscussionBoardHandler`、`AudioHandler`、`SelfCheckHandler`、`VideoHandler`、`FlashcardHandler` | 3C |
| `unipus_helper/answer_prefetch.py` | 48 | `AnswerPrefetch` | 3C |
| `unipus_helper/page_waits.py` | 297 | `_format_webdriver_error`、`_SsoRedirectError`、`_wait_for_unit_container`、`_dismiss_known_info_overlays`、`_install_submit_network_hook`、`_read_submit_network_state`、`_read_submit_progress_toast`、`_describe_submit_timeout_state`；`AISolver` 占位 | 3C |

修改：

- `UnipusAI_Helper.py`：11196 → 8975（3A）→ 7082（3B）→ 5666 行（3C），共 -5530。原位置改为转发导入；文件末尾新增 3 个注入点（见第 2 节）。顶层定义只剩 `AISolver`、`start_application`。
- `tests/test_task_safety.py`、`tests/test_dropdown_select.py`：见 3.1。
- `docs/CODEBASE_GUIDE.md`：模块表新增 8 个模块，更新主模块职责、注入点说明、一般/发布型播放器与内容处理器的模块位置。

### 3.1 改过 target 的 patch

| 测试 | 原 patch | 改为 | 原因 |
| --- | --- | --- | --- |
| `test_task_safety.py` `test_every_dropdown_blank_must_be_selected`、`test_dropdown_verification_error_is_not_success` | `patch.object(m, 'ActionChains')`、`patch.object(m, 'WebDriverWait')` | `patch.object(answer_executor, ...)`（`page_scripts.ActionChains` 那处保留） | 直接测 `AnswerExecutor.execute`，3A |
| `test_dropdown_select.py` 两处 | `patch.object(m, '_dismiss_open_dropdowns')` | `patch.object(answer_executor, '_dismiss_open_dropdowns')` | 直接测 `AnswerExecutor._fill_dropdown_select`，3A |
| `test_task_safety.py` `UnitSelectionTests` 3 条（`test_failed_unit_switch_never_opens_same_named_task`、`test_context_is_reset_before_reading_materials_are_loaded`、`test_section_mismatch_blocks_same_named_task`）、`Issue73ReliabilityTests` 2 条（`test_directory_reload_recovers_from_spa_timeout`、`test_unit_switch_error_log_strips_stacktrace_and_includes_page_state`） | `patch.object(m, 'WebDriverWait') as wait` | 保留，并补 `patch.object(page_waits, 'WebDriverWait', wait)`（**同一个 mock**） | 被测的是 `AISolver._process_selected_tab`，它调用的 `_wait_for_unit_container` 已搬到 `page_waits`，查的是 `page_waits.WebDriverWait`。用同一个 mock 才能保住原来横跨多次调用的 `side_effect` 序列（如 `[Timeout, Timeout, container]`）。**不补的话其中 3 条会直接失败**，3C |

### 3.2 patch 核对方法与结果

- **哨兵**（`sentinel.py`）：把新模块里的名字包一层计数，跑全部 483 项测试，看哪些测试走到了**没被 patch 的真实对象**。最终结果只剩两类命中，都和拆分前一致：`page_waits.describe_directory_page_state`（测试里从没 patch 过它）、`publish.executor.PublishFrameContext`（`test_pr84_parser_executor_fixes` 的嵌套深度测试本来就用真实对象）。3B 的 Publish 执行器里 `PublishFrameContext`/`WebDriverWait`/`ActionChains` 在所有 patch 了 `UnipusAI_Helper.PublishFrameContext`/`WebDriverWait` 的测试里都**没被调用**，说明这些 patch 测的都是 `AISolver`，本步不用改。
- **毒化**（`poison.py`）：把新模块里的名字换成会抛异常的函数并计数，再跑改过 target 的测试：全部通过，毒化函数被调用 0 次，说明 patch 确实生效。对照组：毒化没被 patch 的 `answer_executor._dismiss_open_dropdowns` 后，计数为 4，说明检测方法本身有效。
- 方案第 3 节说的 `patch('UnipusAI_Helper.PublishPlayer.reset')`、`patch.object(helper.PublishPlayer, ...)`、`WebDriverHelper.*` 都是改类属性，不受影响。

### 3.3 留给第 4 步的 patch（调用方都是 `AISolver`）

`AISolver` 搬走后，下面这些 `UnipusAI_Helper.X` / `m.X` / `app.X` 都要改成 `AISolver` 所在的新模块：

| 测试位置 | patch | 被测代码 |
| --- | --- | --- |
| `test_publish_quiz.py` 232、294、474、500、625、689、720、754、890 | `patch('UnipusAI_Helper.PublishFrameContext')` | `AISolver._publish_process_quiz` 等 |
| `test_publish_quiz.py` 502、627、691、722、756、892 | `patch('UnipusAI_Helper.WebDriverWait')` | 同上 |
| `test_publish_transcript_fill.py` 102、`test_rescore.py` 133 | `patch('UnipusAI_Helper.PublishFrameContext')` | `AISolver` Publish 流程 |
| `test_task_safety.py` 737~738、779~780 | `patch('UnipusAI_Helper.PublishFrameContext')`、`patch('UnipusAI_Helper.WebDriverWait', ImmediateWait)` | `AISolver._publish_play_task_media` |
| `test_task_safety.py` `UnitSelectionTests` 3 条、`Issue73ReliabilityTests` 2 条 | `patch.object(m, 'WebDriverWait') as wait`（`page_waits` 那处保留）、`patch.object(m, 'select_course_unit')` | `AISolver._process_selected_tab` |
| `test_task_safety.py` `MaterialTests` 583、619 | `patch.object(m, 'find_record_buttons')` | `AISolver._preprocess_*_if_needed` |
| `test_redo_controls.py` 113、162 | `patch('UnipusAI_Helper.logger')`、`patch('UnipusAI_Helper.WebDriverWait')` | `AISolver._prepare_selected_low_score_redo` / `_prepare_completed_task_redo` |
| `test_sso_relogin.py` 277~278、294 | `patch.object(app, '_wait_for_unit_container')`、`patch.object(app, 'select_course_unit')` | `AISolver` 选单元流程 |

## 4. 验证与测试结果

- 基线（改动前，`f7d7101`）全量单测：**483 项通过，0 跳过**（63 秒）。
- 全量单测命令：`UNIPUS_TEST_CHROMEDRIVER=...\158.0.8127.107\chromedriver.exe`，`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`。3A、3B、3C 后各跑一次：**均为 483 项通过，0 跳过**。
- 3C 剪切后、补 `page_waits.WebDriverWait` 之前，单独跑 `test_task_safety` 有 3 条失败（见 3.1），补上后通过。
- `pyflakes`（`%TEMP%\pyflakes_tmp`）：8 个新模块和主模块都没有 undefined name（`AISolver` 加占位前报过，见第 2 节）；新模块没有多余 import。
- 导入与对象同一性：`import UnipusAI_Helper`、`import unipus_helper.startup_splash` 通过；主模块的 `AnswerExecutor`、`mark_whole_text_answer`、`PublishPlayer`、`PublishFrameContext`、`PublishQuestionParser`、`PublishAnswerExecutor`、`_PUBLISH_IFRAME_DEPTHS`、`VideoHandler`、`AnswerPrefetch`、`_wait_for_unit_container`、`_SsoRedirectError` 都和新模块是同一对象；三个注入点的 `AISolver is UnipusAI_Helper.AISolver`。
- 源码直跑冒烟（`%TEMP%\split03\smoke.py`：以 `__smoke__` 名字 `runpy` 执行主模块，`QT_QPA_PLATFORM=offscreen`）：`sys.modules` 里没有第二份 `UnipusAI_Helper`；`UCampusBot` 能构造，`debug_mode` 生效；GUI 拿到同一个 `gui_log_queue`；`app_globals` 里有 `AnswerExecutor`、`PublishAnswerExecutor`、`PublishFrameContext`、`VideoHandler`、`AnswerPrefetch`、`_wait_for_unit_container`；三个注入点拿到的是本次运行的 `AISolver`。
- 打包：见 4.1。
- **未运行**：真实账号端到端（登录、扫描、一般播放器与新版课程答题、提交），需要用户用新 exe 实测。

### 4.1 Windows 可执行包

确认 exe 和 chromedriver 都没在运行后，先把 `dist\UnipusAI-Helper-Redo-FastStartup\config.json` 和 `logs\` 备份到 `%TEMP%\unipus-dist-backup-20261210-split03`，再设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 运行 `.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean UnipusAI-Helper.spec`（日志 `logs\build-20261210-split03.log`，约 5.2 分钟，退出码 0）。`build\UnipusAI-Helper\PYZ-00.toc` 里能找到全部 8 个新模块（含 `unipus_helper.publish` 包），不需要改 spec。打包后恢复了 `config.json`、`logs\` 和空的 `build\` 目录（`cmp`/`diff -r` 核对一致）。`--smoke-test`（`QT_QPA_PLATFORM=offscreen`）退出码 0：`frozen`/`selenium_chrome`/`single_instance`/`config_editor`/`account_page`/`low_score_redo`/`startup_entry` 均为 true，`qml_files=2`，`torch=2.15.0+cpu`，`whisper=20250625`。自检走 `startup_splash` → `import UnipusAI_Helper` → `start_application`，说明打包版主模块、新模块和注入点都能正常导入。

## 5. 后续注意事项与待办

- 第 4 步方案里的行号已失效，动手前用 `grep -n` 重新定位。主模块现在只有 `AISolver`（约 5400 行）和 `start_application`。
- 第 4 步 `AISolver` 搬走后：
  - 去掉主模块末尾的 5 个注入（`UCampusBot.solver_cls`/`app_globals` 以及本步新增的 `_publish_frame.AISolver`、`_publish_executor.AISolver`、`_page_waits.AISolver`）。注意**循环导入**：`AISolver` 所在模块会 import `publish.frame`/`publish.executor`/`page_waits`，这三个模块就不能在模块顶层反过来 import `AISolver`。可选做法：在用到的方法里延迟 import，或者把 `_is_fatal_driver_error`、`_is_window_closed_error`、`_is_sso_login_url` 这三个静态方法提到一个不依赖 `AISolver` 的小模块，`AISolver` 保留同名类属性指向它们（类似 `sso_scripts` 的做法）。
  - 按 3.3 节改测试 patch 的 target。
- `answer_executor.py` 2254 行，以后需要时可按题型拆成 mixin（参照第 4 步的做法），本步没动。
- `test_legacy_question_progress.py` 用 `import test_task_safety`（顶层模块名），只能用 `discover -s tests` 跑，这是测试原有写法。
- 用户的未跟踪调试脚本（`headless_*.py` 等）如果用 `H.AnswerExecutor`、`H.PublishFrameContext` 这类写法，转发导入后仍可用。
