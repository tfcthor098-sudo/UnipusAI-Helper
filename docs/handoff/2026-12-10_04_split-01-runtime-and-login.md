# 2026-12-10 拆分 UnipusAI_Helper.py 第 1/4 步：公共运行时、页面工具与登录/浏览器

- **日期**：2026-12-10
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `d99046d`
- **工作区状态**：已提交 `f0f7168`
- **记录人**：Claude
- **方案**：[../plans/2026-12-10_split-01_runtime-and-login.md](../plans/2026-12-10_split-01_runtime-and-login.md)；下一步：[../plans/2026-12-10_split-02_parsing-prompt-ai.md](../plans/2026-12-10_split-02_parsing-prompt-ai.md)

## 1. 背景与问题

`UnipusAI_Helper.py` 体量太大（开工时 18085 行，比写方案时的 17808 行多了后续修复），每次修改都要在大文件里定位。按四步方案执行第 1 步：只搬家，不改行为、类名、函数名和日志文案。

## 2. 根因与设计决策

- **搬运方式**：用一次性 Python 脚本按标记行（`class UCampusBot:` 等）定位区间，整段剪切到新模块，主模块原位置补转发导入；没有手工重打代码。搬完用 `difflib` 逐行比对：`Selectors`/`WebDriverHelper`、运行时两段、页面 JS 都和原文完全一致；`UCampusBot` 只有下面列出的 5 处有意改动。四段 JS 字符串用 AST 从旧版取出逐字比较，完全相同。
- **`DEBUG_MODE`（方案没提到的坑）**：`Config.from_json` 里 `global DEBUG_MODE` 改写的是**定义它的模块**的全局变量。`Config` 搬到 `app_runtime` 后，改的是 `app_runtime.DEBUG_MODE`，主模块里转发导入的 `DEBUG_MODE` 只是导入时的快照（False）。处理：
  - 主模块 9 处 `if DEBUG_MODE:`（`OpenAICompatibleClient` 3 处、`PublishAnswerExecutor` 一带 6 处）改为 `app_runtime.DEBUG_MODE`。
  - `WorkbenchController.snapshot()` 的 `"debug"` 原来从主模块 `globals()` 字典读，同样会读到快照，改为直接读 `app_runtime.DEBUG_MODE`。
  - 主模块仍转发导入 `DEBUG_MODE`，供 `headless_*.py`、`submit_probe.py` 这类 `H.DEBUG_MODE` 用法不报错（值是快照，旁边有注释）。
- **`RECORD_MIC_BOOTSTRAP_JS` 也提前搬了**：pyflakes 发现 `UCampusBot` 除了 `BACKGROUND_GUARD_JS` 还用到它（两段在原文件里相邻），所以一起放进 `page_scripts.py`。方案里只写了前者。
- **注入点（本系列唯一允许的过渡注入）**：
  - `UCampusBot.solver_cls`：默认 `None`，主模块在 `AISolver` 定义之后执行 `UCampusBot.solver_cls = AISolver`。`UCampusBot.activate_account()` 里原来的 `AISolver(driver, self.config)` 改为 `self.solver_cls(driver, self.config)`。第 4 步 `AISolver` 搬走后改回直接 import。
  - `UCampusBot.app_globals`：主模块设为 `globals()`；`start()` 里 `NativeModernGUI(None, None, self, self.app_globals or globals())`，`WorkbenchController` 继续拿到 `APP_VERSION`、`WebDriverHelper`、`WebDriverWait`、`EC`、`By`、`NoSuchElementException`、`logger`、`gui_log_queue`。
- **SSO 常量**：`SSO_LOGIN_HOSTS` 与 `_SSO_PAGE_BROKEN_JS`、`_SSO_AUTOFILL_JS`（连同上方说明注释）移到 `sso_scripts.py`，`AISolver` 保留同名类属性指向同一对象（`is` 相同）。`UCampusBot` 里的两处 `AISolver._SSO_*` 改为 `sso_scripts.SSO_*`。
- **`BASE_DIR`** 原本就是 `str(PROJECT_ROOT)`，不依赖 `__file__`，搬走后值不变（源码运行时为项目根目录）。
- **执行时机**：`_prepare_frozen_stdio()` 在 `app_runtime` 被导入时执行，而主模块在原第 32 行附近导入它，时机不变；`ensure_writable_temp_dir()` 的模块级调用仍留在主模块原位置（whisper/torch 等导入之前）。`app_runtime` 只依赖标准库和 `browser`/`record_skip`/`paths` 这几个轻量模块，不会提前拉起 torch。
- 主模块里因搬家而变成未使用的标准库导入（`logging`、`queue`、`glob` 等）**没有删**，避免 `app.xxx` 式引用或用户调试脚本出问题；可在第 4 步收尾时统一清理。

## 3. 改动清单与核心符号

新增模块（都在 `unipus_helper/`，均为静态 import，PyInstaller 自动收集）：

| 文件 | 行数 | 内容 |
| --- | --- | --- |
| `app_runtime.py` | 353 | `BASE_DIR`、`_prepare_frozen_stdio`、`_FROZEN_NULL_STREAMS`、`ensure_writable_temp_dir`、`_writable_data_dir`、`_SELENIUM_ENV_LOCK`、`_selenium_offline_env`、`gui_log_queue`、`DEBUG_MODE`、`APP_VERSION`、`DEFAULT_LOGIN_URL`、`UCLOUD_HOME_URL`、`logger`、`setup_logging`、`_as_bool`、`Config`、`_parse_auth_token` |
| `web_helper.py` | 258 | `Selectors`、`WebDriverHelper` |
| `page_scripts.py` | 233 | `RECORD_MIC_BOOTSTRAP_JS`、`BACKGROUND_GUARD_JS` |
| `sso_scripts.py` | 130 | `SSO_LOGIN_HOSTS`、`SSO_PAGE_BROKEN_JS`、`SSO_AUTOFILL_JS` |
| `ucampus_bot.py` | 1405 | `UCampusBot`（新增类属性 `solver_cls`、`app_globals`）、`PopupWatcher` |

修改：

- `UnipusAI_Helper.py`：18085 → 15821 行（-2264）。原位置改为转发导入（`# noqa: F401`）；`AISolver` 的 SSO 常量改为引用 `sso_scripts`；文件末尾 `start_application` 之前设置两个注入点；9 处 `DEBUG_MODE` 读取改为 `app_runtime.DEBUG_MODE`。
- `unipus_helper/workbench_controller.py`：`from . import app_runtime`；`snapshot()` 的 `"debug"` 改读 `app_runtime.DEBUG_MODE`。
- `tests/test_browser_startup_speed.py`：新增 `import unipus_helper.ucampus_bot as bot_mod`，以下 9 处「替换模块名字」的 patch 改到 `bot_mod`：`ensure_writable_temp_dir`（2 处）、`BASE_DIR`、`driver_api`、`gui_log_queue`（4 处）、`logger`。`patch.object(app.UCampusBot, ...)`、`patch.object(app.subprocess/os, ...)`、`patch('UnipusAI_Helper.time.sleep')` 不受影响，未改。
- `tests/test_answer_parsing_and_config.py`：`ConfigAndTokenTests` 保存/恢复的从 `m.DEBUG_MODE` 改为 `app_runtime.DEBUG_MODE`（否则 `from_json` 改的值会泄漏到后续测试）。
- `docs/CODEBASE_GUIDE.md`：模块表新增 5 个模块，更新登录/配置相关定位链路。

其余测试里替换主模块名字的 patch（`UnipusAI_Helper.WebDriverWait`、`PublishFrameContext`、`logger`、`select_course_unit`、`find_record_buttons` 等）的被测代码仍在主模块，不需要改。为确认这一点，用哨兵包装了 `web_helper.WebDriverWait` 和 `ucampus_bot.WebDriverWait` 后跑 `test_publish_quiz`、`test_redo_controls`、`test_task_safety`（118 项）：新模块里的 `WebDriverWait` 一次都没被调用，说明这些 patch 仍然打在真正被查找的名字上。

## 4. 验证与测试结果

- 基线（改动前）全量单测：483 项通过、0 跳过。
- `pyflakes`（临时装到 `%TEMP%\pyflakes_tmp`，没装进 venv）：5 个新模块和 `workbench_controller.py` 无告警；主模块没有 undefined name（剩下的是原有的 f-string/未用变量告警和转发导入的 unused 提示）。
- 导入与对象同一性：`import UnipusAI_Helper`、`import unipus_helper.startup_splash` 通过；`UnipusAI_Helper.UCampusBot is ucampus_bot.UCampusBot`、`solver_cls is AISolver`、`app_globals is vars(UnipusAI_Helper)`、三个模块的 `gui_log_queue` 是同一对象、`AISolver._SSO_* is sso_scripts.SSO_*` 都成立。
- 源码直跑冒烟（`runpy.run_path` 以非 `UnipusAI_Helper` 名字执行主模块，`QT_QPA_PLATFORM=offscreen`）：`sys.modules` 里没有出现第二份 `UnipusAI_Helper`；`UCampusBot(临时 config, skip_check=True)` 能构造，`debug_mode: true` 时 `app_runtime.DEBUG_MODE` 变为 True；`NativeModernGUI(None, None, bot, bot.app_globals)` 拿到的 `gui_log_queue`/`logger` 与 `UCampusBot` 写日志的是同一对象，`WebDriverHelper`/`WebDriverWait`/`By`/`APP_VERSION` 都在，`snapshot()["debug"]` 为 True。（`scripts/smoke_test_frozen.py` 不涉及 `UCampusBot`，所以另写了这段检查。）
- 改动后全量单测（设置 `UNIPUS_TEST_CHROMEDRIVER=...\158.0.8127.107\chromedriver.exe`）：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **483 项全部通过，0 跳过**，与基线一致。
- 打包：见下方 4.1。
- **未运行**：真实账号端到端（登录、扫描、答题、提交），需要用户用新 exe 实测。

### 4.1 Windows 可执行包

确认 exe 和 chromedriver 都没在运行后，先把 `dist\UnipusAI-Helper-Redo-FastStartup\config.json` 和 `logs\` 备份到 `%TEMP%\unipus-dist-backup-20261210-split01`，再设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 运行 `.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean UnipusAI-Helper.spec`（日志 `logs\build-20261210-split01.log`，约 5.3 分钟，退出码 0）。`build\UnipusAI-Helper\PYZ-00.toc` 里能找到 5 个新模块，不需要改 spec。打包后恢复了 `config.json`、`logs\` 和原来的空 `build\` 目录（`cmp`/`diff -r` 核对一致）。`--smoke-test`（`QT_QPA_PLATFORM=offscreen`）退出码 0：`frozen`/`selenium_chrome`/`single_instance`/`config_editor`/`account_page`/`low_score_redo`/`startup_entry` 均为 true，`qml_files=2`，`torch=2.15.0+cpu`，`whisper=20250625`。自检走的是 `startup_splash` → `import UnipusAI_Helper` → `start_application`，说明打包版主模块连同新模块都能正常导入。

## 5. 后续注意事项与待办

- 本步已提交 `f0f7168`。第 2~4 步方案里的行号都已失效，动手前用 `grep -n` 重新定位。
- **`DEBUG_MODE` 规则**：以后任何模块要读调试开关，都写 `app_runtime.DEBUG_MODE`，不要 `from ... import DEBUG_MODE`。第 2、3 步搬 `OpenAICompatibleClient`、`PublishAnswerExecutor` 时，这 9 处已经是 `app_runtime.DEBUG_MODE`，新模块需要 `from unipus_helper import app_runtime`。
- 第 2 步把其余页面 JS 常量并入已有的 `unipus_helper/page_scripts.py`（目前只有两段）。
- 第 4 步 `AISolver` 搬走后：去掉主模块末尾的 `UCampusBot.solver_cls = AISolver`，`ucampus_bot.py` 改为直接 import `AISolver`；`app_globals` 视情况保留或改为显式传字典；顺手清理主模块里已不用的导入。
- 用户调试脚本 `submit_probe.py`、`headless_*.py` 里 `H.DEBUG_MODE` 拿到的是快照，若要跟随配置应改读 `app_runtime.DEBUG_MODE`（这些文件是用户的未跟踪文件，本次没动）。
