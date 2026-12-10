# 2026-12-10 拆分 UnipusAI_Helper.py 第 2/4 步：数据模型、页面 JS、题目解析、TTS、提示词与 AI 接口

- **日期**：2026-12-10
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `1927399`
- **工作区状态**：2A 已提交 `5ee92fe`，2B 已提交 `520787b`；本文档与 README 单独提交
- **记录人**：Claude
- **方案**：[../plans/2026-12-10_split-02_parsing-prompt-ai.md](../plans/2026-12-10_split-02_parsing-prompt-ai.md)；通用规则见第 1 步方案第 2 节；下一步：[../plans/2026-12-10_split-03_answer-executor-and-handlers.md](../plans/2026-12-10_split-03_answer-executor-and-handlers.md)

## 1. 背景与问题

按四步方案执行第 2 步：只搬家，不改行为、类名、函数名和日志文案。按方案建议分两次提交（2A 被依赖方，2B 解析策略与提示词）。

## 2. 根因与设计决策

- **搬运方式**：一次性脚本按行号区间剪切（`%TEMP%\split02\cut.py`，规格 `spec2a.json`/`spec2b.json`），每段在原位置留一行转发导入（`# noqa: F401`），所以主模块里名字出现的位置和原来一致。搬完逐段核对：每个区间的原文都能在目标模块里逐字找到（唯一例外见下面的 `link_label`）。新模块的 import 先多抄、再按 pyflakes 的 unused 报告自动删掉（`%TEMP%\split02\prune.py`）。
- **方案没列、本次一并搬的**：第 2 步方案写好之后，下拉修复（`2e911ea`）在 `has_visible_dropdown` 后面加了一段下拉菜单辅助代码：`VISIBLE_DROPDOWN_MENU_SELECTOR`、`DROPDOWN_OPTION_SELECTOR`、`DROPDOWN_OPEN_WAIT_SECONDS`、`DROPDOWN_POLL_SECONDS`、`VISIBLE_DROPDOWN_MENUS_JS`、`NEAREST_DROPDOWN_MENU_JS`、`DISMISS_DROPDOWN_JS`、`DISPATCH_CLICK_JS`、`_find_visible_dropdown_menus`、`_dismiss_open_dropdowns`、`_wait_new_dropdown_menu`、`_open_dropdown_for_trigger`、`_normalize_option_text`、`_visible_dropdown_options`、`_dropdown_option_label`。`DropdownSelectStrategy` 和 `AnswerExecutor` 都在用，和相邻的下拉 JS 一起放进 `page_scripts.py`。
- **`link_label`（唯一的非逐字改动）**：`PromptBuilder._build_link_match` 调用了 `PublishQuestionParser._link_label`，而 `PublishQuestionParser` 第 3 步才搬，子模块又不能 import 主模块。这个静态方法只有一行正则，原样提成 `text_rules.link_label(text, number=True)`；`PublishQuestionParser._link_label` 仍是静态方法，改为 `return link_label(text, number=number)`；`PromptBuilder` 改为直接调用 `link_label(...)`。行为不变，没有新增注入点。
- **`parser_base.py`**：`QuestionParser.__init__` 要实例化全部策略，策略又继承基类，所以基类 `QuestionParserStrategy` 单独放进 `parser_base.py`，导入方向为 `parser_strategies → parser_base`、`question_parser → parser_strategies`，没有循环。
- **`parser_strategies.py` 没再细分**：搬完 2018 行，刚过方案说的 2000 行。方案写的是「可以」再按题型细分，这次保持一个文件，减少导入层级；如果以后继续变大再拆。
- **`mark_whole_text_answer`** 不在方案清单里，它在 `REDO_LABELS` 和 `AnswerExecutor` 之间，被 `AISolver` 调用，留在主模块给第 3/4 步处理。
- `Question.__module__` 变为 `unipus_helper.question_models`。代码里没有对 `Question` 做 pickle，不受影响。

## 3. 改动清单与核心符号

新增模块（都在 `unipus_helper/`，均为静态 import，PyInstaller 自动收集）：

| 文件 | 行数 | 内容 | 提交 |
| --- | --- | --- | --- |
| `question_models.py` | 101 | `QuestionType`、`Option`、`Question` | 2A |
| `text_rules.py` | 197 | `CJK_HINT_PATTERN`、`CJK_CHAR_PATTERN`、`EXPRESSION_BANK_*`/`EXPRESSION_FORM_PATTERN`/`EXPRESSION_ONCE_PATTERN`、`is_expression_bank_question`、`PREFIX_STOPWORDS`、`looks_like_given_prefix`、`extract_cjk_hints`、`blank_cjk_hints`、`PARTIAL_TRANSLATION_*`、`_PARTIAL_WORD_PATTERN`、`_SENTENCE_END_CHARS`、`partial_translation_blanks`、`_find_word_sequence`、`trim_partial_translation_answer`、`REDO_LABELS`、`_COMPACT_REDO_LABELS`、`REDO_RESTRICTION_PHRASES`、`_is_redo_label`；2B 新增 `link_label` | 2A/2B |
| `page_scripts.py`（已有，233 → 1034 行） | — | 下拉菜单常量、JS 与辅助函数（见第 2 节）、`CLOZE_DROPDOWN_PLACEHOLDER`、`DROPDOWN_TRIGGER_*`、`find_dropdown_triggers`、`has_visible_dropdown`；`_SELECTED_*_RE`、`_SELECT_WIDGET_CLASS_RE`、`_is_selected_css_classes`、`_is_element_visible`；`VOCAB_READ_ALOUD_SELECTOR`、`VOCAB_CARD_JS`、`VOCAB_NEXT_JS`、`RECORD_BUTTON_SELECTOR`、`RECORD_BUTTON_FALLBACKS`、`record_button_selectors`、`SKIP_ASR_TITLE_KEYWORDS`、`ANSWER_WIDGET_SELECTORS`、`find_record_buttons`、`VOCAB_PAIRS_JS`、`RECORD_MIC_JS`、`RECORD_ITEMS_JS`、`RECORD_ROW_STATE_JS`、`ORAL_ALOUD_STATE_JS`、`RECORD_STATE_JS`；`PAGE_SCORE_JS` | 2A |
| `vocabulary.py` | 102 | `_normalize_vocab_key`、`VocabularyStore`、`_similarity` | 2A |
| `ai_client.py` | 263 | `OpenAICompatibleClient`（3 处调试开关仍是 `app_runtime.DEBUG_MODE`） | 2A |
| `tts.py` | 252 | `TTSEngine`、`SAPI_TTS_SCRIPT` | 2A |
| `parser_base.py` | 41 | `QuestionParserStrategy` | 2B |
| `question_parser.py` | 500 | `QuestionParser` | 2B |
| `parser_strategies.py` | 2018 | 全部 23 个 `*Strategy` 类 | 2B |
| `prompt_builder.py` | 582 | `PromptBuilder` | 2B |

修改：

- `UnipusAI_Helper.py`：15821 → 14238（2A）→ 11196 行（2B），共 -4625。原位置改为转发导入；新增 `from unipus_helper.text_rules import link_label`；`PublishQuestionParser._link_label` 改为转调 `link_label`。
- `tests/test_task_safety.py`：新增 `import unipus_helper.page_scripts as page_scripts`；`test_every_dropdown_blank_must_be_selected`、`test_dropdown_verification_error_is_not_success` 两条在原有 `patch.object(m, 'ActionChains')` 之外补 `patch.object(page_scripts, 'ActionChains')`。原因：这两条测的是答题器，但答题器会走到已搬进 `page_scripts` 的 `_open_dropdown_for_trigger`/`_dismiss_open_dropdowns`，那里查的是 `page_scripts.ActionChains`。原来的 `m.ActionChains`/`m.WebDriverWait` 保留，第 3 步答题器搬走后再改。
- `docs/CODEBASE_GUIDE.md`：模块表新增 9 个模块、更新 `page_scripts.py` 与主模块职责、更新一般播放器链路和录音/TTS 定位。

### 3.1 patch 核对结果

- 本步改过 target 的：只有上面 `test_task_safety.py` 的 2 处（补 `page_scripts.ActionChains`）。
- 方案提到的 `patch.object(m, 'find_record_buttons')`（2 处，`test_task_safety.py` `MaterialTests`）：测的是 `AISolver._preprocess_audio_if_needed`/`_preprocess_video_if_needed`，`AISolver` 仍在主模块，查的是主模块的名字，本步不改。
- 用哨兵包装 `parser_strategies.find_record_buttons`、`question_parser.find_record_buttons`、`page_scripts.ActionChains` 后跑 7 个相关测试文件（144 项）：一次都没被调用，说明没有测试意外走到新模块里未被 patch 的真实对象。

### 3.2 留给第 3、4 步的 patch

| 测试位置 | patch | 被测代码 | 处理步骤 |
| --- | --- | --- | --- |
| `test_task_safety.py` `test_every_dropdown_blank_must_be_selected`、`test_dropdown_verification_error_is_not_success` | `patch.object(m, 'ActionChains')`、`patch.object(m, 'WebDriverWait')` | `AnswerExecutor.execute` 下拉分支 | 第 3 步 |
| `test_dropdown_select.py` 两处 | `patch.object(m, '_dismiss_open_dropdowns')` | `AnswerExecutor._fill_dropdown_select`（直接调用主模块里转发导入的名字） | 第 3 步：答题器搬走后改 patch 答题器所在模块 |
| `test_publish_quiz.py` 6 处 | `patch('UnipusAI_Helper.WebDriverWait')` | `AISolver._publish_process_quiz` | 第 4 步（若第 3 步搬走的 Publish 执行器也用到，要两处都 patch） |
| `test_publish_quiz.py` 9 处、`test_task_safety.py` 2 处、`test_publish_transcript_fill.py`、`test_rescore.py` 各 1 处 | `patch('UnipusAI_Helper.PublishFrameContext')` | `AISolver` 与 Publish 执行器 | 第 3/4 步 |
| `test_task_safety.py` 733、775 行 | `patch('UnipusAI_Helper.WebDriverWait', ImmediateWait)` | `AISolver._publish_play_task_media` | 第 4 步 |
| `test_task_safety.py` 1004~1103 行 5 处 | `patch.object(m, 'WebDriverWait')`、`patch.object(m, 'select_course_unit')` | `AISolver._process_selected_tab` 等 | 第 4 步 |
| `test_task_safety.py` `MaterialTests` 2 处 | `patch.object(m, 'find_record_buttons')` | `AISolver._preprocess_*_if_needed` | 第 4 步 |
| `test_redo_controls.py` 113、162 行 | `patch('UnipusAI_Helper.logger')`、`patch('UnipusAI_Helper.WebDriverWait')` | `AISolver._prepare_selected_low_score_redo`/`_prepare_completed_task_redo` | 第 4 步 |
| `test_task_safety.py`、`test_sso_relogin.py` | `patch.object(m/app, 'select_course_unit')`、`patch.object(app, '_wait_for_unit_container')` | `AISolver` 选单元流程 | 第 4 步 |

## 4. 验证与测试结果

- 基线（改动前）全量单测：483 项通过、0 跳过。
- `pyflakes`（`%TEMP%\pyflakes_tmp`，未装进 venv）：10 个新/改模块没有 undefined name，没有多余导入（剩下的是原有的 f-string 无占位符、未用异常变量告警）；主模块没有 undefined name。
- 导入与对象同一性：`import UnipusAI_Helper`、`import unipus_helper.startup_splash` 通过；`UnipusAI_Helper.TTSEngine is tts.TTSEngine`、`find_record_buttons`、`OpenAICompatibleClient`、`QuestionParser`、`RecordStrategy`、`PromptBuilder` 都是同一对象；`PublishQuestionParser._link_label(' 3. foo ')` → `foo`、`_link_label('B) bar', number=False)` → `bar`。
- 2A 后全量单测（设置 `UNIPUS_TEST_CHROMEDRIVER=...\158.0.8127.107\chromedriver.exe`）：**483 项通过，0 跳过**。
- 2B 后全量单测（同上）：**483 项通过，0 跳过**，与基线一致。
- 源码直跑冒烟（`%TEMP%\split02\smoke.py`：`runpy.run_path` 以 `__smoke__` 名字执行主模块，`QT_QPA_PLATFORM=offscreen`），2A、2B 后各跑一次：`sys.modules` 里没有第二份 `UnipusAI_Helper`；`UCampusBot(临时 config, skip_check=True)` 能构造，`debug_mode: true` 时 `app_runtime.DEBUG_MODE` 为 True；`solver_cls is AISolver`；`NativeModernGUI(None, None, bot, bot.app_globals)` 拿到同一个 `gui_log_queue`，`WebDriverHelper`/`WebDriverWait`/`By`/`APP_VERSION`/`EC`/`NoSuchElementException`/`logger` 以及本步搬走的 `Question`/`QuestionParser`/`PromptBuilder`/`TTSEngine`/`OpenAICompatibleClient`/`find_record_buttons` 都在 `app_globals` 里；`snapshot()["debug"]` 为 True。
- 打包：见 4.1。
- **未运行**：真实账号端到端（登录、扫描、答题、提交），需要用户用新 exe 实测。

### 4.1 Windows 可执行包

确认 exe 和 chromedriver 都没在运行后，先把 `dist\UnipusAI-Helper-Redo-FastStartup\config.json` 和 `logs\` 备份到 `%TEMP%\unipus-dist-backup-20261210-split02`，再设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 运行 `.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean UnipusAI-Helper.spec`（日志 `logs\build-20261210-split02.log`，约 4.6 分钟，退出码 0）。`build\UnipusAI-Helper\PYZ-00.toc` 里能找到全部 10 个新模块，不需要改 spec。打包后恢复了 `config.json`、`logs\` 和空的 `build\` 目录（`cmp`/`diff -r` 核对一致）。`--smoke-test`（`QT_QPA_PLATFORM=offscreen`）退出码 0：`frozen`/`selenium_chrome`/`single_instance`/`config_editor`/`account_page`/`low_score_redo`/`startup_entry` 均为 true，`qml_files=2`，`torch=2.15.0+cpu`，`whisper=20250625`。自检走 `startup_splash` → `import UnipusAI_Helper` → `start_application`，说明打包版主模块和新模块都能正常导入。

## 5. 后续注意事项与待办

- 第 3、4 步方案里的行号都已失效，动手前用 `grep -n` 重新定位。主模块现在从 `mark_whole_text_answer`、`AnswerExecutor` 开始就是第 3 步的内容。
- 第 3 步搬答题器时：`AnswerExecutor` 用到的 `_dismiss_open_dropdowns`、`_open_dropdown_for_trigger`、`DROPDOWN_POLL_SECONDS` 等从 `page_scripts` 导入；`test_task_safety.py` 那两条下拉测试的 `m.ActionChains`/`m.WebDriverWait` 和 `test_dropdown_select.py` 的 `m._dismiss_open_dropdowns` 要改到答题器所在模块（见 3.2）。
- `PublishQuestionParser` 搬走后，可以把它的 `_link_label` 直接写成 `_link_label = staticmethod(link_label)` 或继续转调；`PromptBuilder` 已不依赖它。
- `parser_strategies.py` 2018 行，如果以后还要变大，可按题型拆成 choice/speaking/fill 三个文件。
- `test_legacy_question_progress.py` 用 `import test_task_safety`（顶层模块名），只能用 `discover -s tests` 跑，用 `python -m unittest tests.xxx` 会报 ImportError，这是测试原有写法，不是本次改动造成的。
- 用户的未跟踪调试脚本（`headless_*.py` 等）如果用 `H.Question`、`H.QuestionParser` 这类写法，转发导入后仍可用。
