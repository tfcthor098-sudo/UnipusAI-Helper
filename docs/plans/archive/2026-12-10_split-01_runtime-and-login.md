# 拆分 UnipusAI_Helper.py（第 1/4 步）：公共运行时、页面工具与登录/浏览器

- **日期**：2026-12-10
- **基线**：`feat/fast-startup-and-study-features` @ `63177e5`，加上「登录页没有显示账号表单」修复（见 [../handoff/2026-12-10_02_login-form-missing-fix.md](../handoff/2026-12-10_02_login-form-missing-fix.md)）
- **系列**：第 1 步（本文）→ [第 2 步](2026-12-10_split-02_parsing-prompt-ai.md) → [第 3 步](2026-12-10_split-03_answer-executor-and-handlers.md) → [第 4 步](2026-12-10_split-04_aisolver.md)
- **目标读者**：新开会话执行拆分的助手

---

## 1. 背景与总目标

`UnipusAI_Helper.py` 有 17808 行，登录、浏览器、题目解析、答题、任务流程都在一个文件里。每次修改都要在这个大文件里定位，消耗大量额度。四步拆分的目标：

- 每个功能放在 `unipus_helper/` 下一个几百到两千行的模块里，以后改某个功能只需要读对应的文件。
- **纯搬家**：行为、类名、函数名、日志文案都不变。
- 拆完后 `UnipusAI_Helper.py` 只保留入口（`start_application`）、全局对象和转发导入。

| 步骤 | 内容 | 约挪出行数 |
| --- | --- | --- |
| 1（本文） | 公共运行时、`Selectors`/`WebDriverHelper`、`UCampusBot`/`PopupWatcher` | 约 2100 |
| 2 | 数据模型、文本规则、页面 JS、题目解析策略、TTS、提示词、AI 接口 | 约 4900 |
| 3 | 答题执行、Publish（新版课程）播放器/解析/答题、内容处理器、提交辅助函数 | 约 5500 |
| 4 | `AISolver` 按职责拆成多个 mixin | 约 5500 |

---

## 2. 通用规则（四步都要遵守，第 2~4 步的方案会引用本节）

### 2.1 开工前
1. 先读 `docs/handoff/README.md` 和最近 1~2 条工作记录，再用 `git status`、`git diff --stat` 确认工作区。**上一步（或登录修复）没提交就先停下，问用户是否提交**，不要把重构和别的改动混在一起。
2. 行号会随每一步变化：本系列方案里的行号只对应写方案时的版本，**动手前一律用 `grep -n "^class 名字\|^def 名字\|^名字 = "` 重新定位**。

### 2.2 搬运方式（省额度、防出错）
- **不要通读文件，也不要让模型逐字重打代码**。先用 `grep -n` 和 `sed -n 起,止p` 看清边界（只看开头和结尾各几行），再用一段 Python 脚本按行号区间把代码**剪切**到新文件，最后在原位置补上转发导入。逐字重打几千行既费额度，又容易引入笔误。
- 新模块开头的 import 只保留它真正用到的名字。可以先多抄一些 import，跑 `python -m pyflakes`（没装就用 `python -W error -c "import 模块"` 加测试）找出未定义的名字，再删掉没用的。
- 只做搬运，**不改逻辑、不改名、不顺手修 bug 或整理风格**。发现的问题记进交接文档的「后续注意事项」。

### 2.3 兼容性约束
- **主模块保留转发导入**：在 `UnipusAI_Helper.py` 原位置写 `from unipus_helper.xxx import Name1, Name2  # noqa: F401`。现有的 `from UnipusAI_Helper import X`、`app.X`、`headless_*.py` 等用户调试脚本都要继续可用。
- **`globals()` 依赖**：`UCampusBot.start()` 把主模块的 `globals()` 传给 `NativeModernGUI` → `WorkbenchController`（`unipus_helper/workbench_controller.py:69-75`）。后者会取 `logger`、`gui_log_queue`、`APP_VERSION`、`DEBUG_MODE`、`WebDriverWait`、`EC`、`By`、`NoSuchElementException`、`WebDriverHelper`，`environment_lines(...)` 也会读这个字典。这些名字**必须继续出现在传进去的字典里**（见 3.3）。
- **子模块禁止 `import UnipusAI_Helper`**。源码直跑（`python UnipusAI_Helper.py`，`启动U校园助手.bat` 可能就是这样启动的）时主模块叫 `__main__`，子模块再导入 `UnipusAI_Helper` 会加载出**第二份**主模块，出现两个 `gui_log_queue`，GUI 收不到日志。exe 的入口是 `unipus_helper/startup_splash.py`（`import UnipusAI_Helper as application`），没有这个问题，但源码直跑会出错。依赖方向只能是主模块 → 子模块；子模块需要主模块里的东西时，用参数或类属性注入。
- **模块级可变状态要整体搬走**：例如 `_get_publish_iframe_depth`/`_set_publish_iframe_depth`（第 3 步）背后是模块全局变量，读写它的代码要放在同一个模块里，不能一半留在主模块。

### 2.4 测试里的 patch 规则（最容易出错，而且出错时不报错）
测试一共约 88 处 patch 主模块。按写法分两类：
- **改类属性**：`patch.object(app.UCampusBot, 'x')`、`patch('UnipusAI_Helper.WebDriverHelper.safe_click')`、`patch('UnipusAI_Helper.PublishPlayer.reset')`。转发导入后拿到的是同一个类对象，**不受影响**。
- **替换模块里的名字**：`patch('UnipusAI_Helper.WebDriverWait')`、`patch.object(app, 'gui_log_queue')`、`patch.object(m, 'find_record_buttons')`、`patch('UnipusAI_Helper.PublishFrameContext')`。替换的是**主模块**的名字，被测代码挪到新模块后，它查的是新模块的名字，patch 就失效了。测试可能仍然通过，但实际已经测不到东西。**必须把 target 改成被测代码所在的模块**，比如 `patch('unipus_helper.ucampus_bot.gui_log_queue')`。
  - 共享的全局对象（`gui_log_queue`、`logger`）：新模块用 `from unipus_helper.app_runtime import gui_log_queue` 导入后，名字绑定在新模块里。所以测试里的 `patch.object(app, 'gui_log_queue')` 要改成 patch 新模块的名字。`patch.object(app.time, 'sleep')`、`patch('UnipusAI_Helper.time.sleep')` 改的是 `time` 模块本身，不受影响。
  - 同一个名字被两个模块里的代码使用（比如 `PublishFrameContext` 在 `AISolver` 和 Publish 答题器里都会用）时，原来一处 patch 能同时生效，拆开后需要两处都 patch，或者把 patch 改成类属性形式。
- 每一步结束前用 `grep -nE "patch\('UnipusAI_Helper\.|patch\.object\((app|m|helper), '" tests/*.py` 把剩下的「替换名字」类 patch 逐条核对一遍，确认它替换的名字确实是被测代码运行时查找的那个。

### 2.5 每一步的验证与交付
1. `python -c "import UnipusAI_Helper"` 和 `python -c "import unipus_helper.startup_splash"` 都能通过。
2. 全量单测（带 Chrome 夹具），**通过数不能少于基线**（登录修复后是 466；以后以上一步交接文档记录的数字为准），也不能新增跳过：
   ```powershell
   $env:UNIPUS_TEST_CHROMEDRIVER="D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe"
   .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
   ```
3. 源码直跑冒烟：`QT_QPA_PLATFORM=offscreen` 下运行 `.venv\Scripts\python.exe scripts\smoke_test_frozen.py` 或 exe 的 `--smoke-test`（看脚本支持哪种）；至少要确认 `UCampusBot` 能构造、GUI 能拿到 `gui_log_queue`。
4. 重新打包 `UnipusAI-Helper-Redo-FastStartup.exe` 并跑 `--smoke-test`。打包前确认 exe 和 chromedriver 都没在运行、shell 不在 dist 目录；PyInstaller 会清空输出目录，**先把 `config.json`、`logs\` 和空的 `build\` 备份到 `%TEMP%`，打包后恢复并核对**（流程见 `docs/handoff/2026-12-10_02_login-form-missing-fix.md` 第 4 节）。新模块都在 `unipus_helper/` 下，并且是静态 import 的，PyInstaller 能自动收集，不需要改 spec。
5. `git diff --stat` 确认只动了计划内的文件；在 `docs/handoff/` 新增工作记录（`YYYY-MM-DD_<主题>.md`），更新 README 的状态快照和索引，同时更新 `docs/CODEBASE_GUIDE.md` 里的模块位置。
6. 等用户确认后再提交，每一步单独提交。

---

## 3. 本步具体方案

### 3.1 新建 `unipus_helper/app_runtime.py`：公共运行时
从主模块挪入（写方案时的行号）：
- `BASE_DIR`（32）、`_prepare_frozen_stdio`（35）、`_FROZEN_NULL_STREAMS`（49）、`ensure_writable_temp_dir`（53）、`_writable_data_dir`（93）、`_SELENIUM_ENV_LOCK`（104）、`_selenium_offline_env`（108）
- `gui_log_queue`（150）、`DEBUG_MODE`、`APP_VERSION`、`DEFAULT_LOGIN_URL`、`UCLOUD_HOME_URL`、`logger`（159）、`setup_logging`（162）
- `_as_bool`（243）、`Config`（258）、`_parse_auth_token`（350）

注意事项：
- `BASE_DIR` 现在由主模块文件位置推算。挪走后，要保证在源码和 frozen 两种情况下算出的结果**和原来一致**（`__file__` 换成 `unipus_helper/app_runtime.py` 后要往上多走一级）。测试里有 `patch.object(app, 'BASE_DIR')`，要确认被测代码查找的是哪个模块的 `BASE_DIR`。
- `_prepare_frozen_stdio()` 这类在 import 时就执行的副作用，要保持原来的执行时机（主模块 import 时就执行）。
- 主模块里的 `logger = logging.getLogger('UCampusBot')` 是按名字取的同一个 logger，搬走后对象不变。

### 3.2 新建 `unipus_helper/web_helper.py`
- `Selectors`（795）、`WebDriverHelper`（834，约 206 行）。很多类都依赖它们，所以放在最前面挪。
- 测试 `patch('UnipusAI_Helper.WebDriverHelper.safe_click')` 和 `patch.object(m.WebDriverHelper, ...)` 改的是类属性，不受影响。

### 3.3 新建 `unipus_helper/ucampus_bot.py`：登录与浏览器
- 挪入 `UCampusBot`（16371，约 1257 行）、`PopupWatcher`（17628）。`start_application` 留在主模块。
- `UCampusBot` 依赖的主模块内容和处理方式：
  - `AISolver`（创建 solver 用，约 16788 行；还有 `AISolver._SSO_PAGE_BROKEN_JS`、`AISolver._SSO_AUTOFILL_JS`）：第 4 步之前 `AISolver` 还在主模块里，**不能在子模块里 import**。做法：
    1. 把 SSO 相关常量（`SSO_LOGIN_HOSTS` 和 `_SSO_PAGE_BROKEN_JS`、`_SSO_AUTOFILL_JS` 两段 JS）挪到新模块 `unipus_helper/sso_scripts.py`。`AISolver` 里保留同名类属性（`_SSO_PAGE_BROKEN_JS = sso_scripts.SSO_PAGE_BROKEN_JS`），现有测试按 `AISolver._SSO_PAGE_BROKEN_JS` 做字符串比较，所以对象必须是同一个字符串。`UCampusBot` 直接从 `sso_scripts` 引用。
    2. 创建 solver 的地方改为读类属性 `UCampusBot.solver_cls`（默认 `None`）；主模块在定义 `AISolver` 之后、import `ucampus_bot` 处设置 `UCampusBot.solver_cls = AISolver`。这是本系列唯一允许的一处「注入」，第 4 步 `AISolver` 搬走后改回直接 import。
  - `NativeModernGUI(None, None, self, globals())`（约 16755 行）：搬走后 `globals()` 变成 `ucampus_bot` 模块的字典，`WorkbenchController` 会拿不到 `APP_VERSION`、`WebDriverHelper` 等名字。做法：同样通过类属性注入主模块的字典（`UCampusBot.app_globals`，主模块设置为 `globals()`），`start()` 里使用 `self.app_globals or globals()`。验证时要确认 `WorkbenchController` 拿到的 `gui_log_queue` 和 `UCampusBot` 往里写日志的是**同一个对象**。
  - `BACKGROUND_GUARD_JS`（2607）：第 2 步才挪到 `page_scripts`。本步先把它一起挪进 `unipus_helper/page_scripts.py`（只挪这一段，第 2 步再把其余 JS 常量挪进同一个文件），主模块转发导入。
  - `driver_api`、`ensure_writable_temp_dir`、`_selenium_offline_env`、`BASE_DIR`、`setup_logging`、`Config`、`_parse_auth_token`：从 `app_runtime` 或现有的 `unipus_helper.browser` 等模块导入（先用 grep 确认 `driver_api` 是从哪里导入主模块的）。
- 测试里需要改 target 的地方（`tests/test_browser_startup_speed.py` 最多，约 46 处 patch）：
  - `patch.object(app.UCampusBot, ...)`（31 处）不受影响。
  - `patch.object(app, 'gui_log_queue')`（4 处）、`patch.object(app, 'logger')`、`patch('UnipusAI_Helper.logger')`、`patch.object(app, 'ensure_writable_temp_dir')`、`patch.object(app, 'driver_api')`、`patch.object(app, 'BASE_DIR')`、`patch.object(app.subprocess, ...)`/`patch.object(app.os, ...)`（改的是 `subprocess`/`os` 模块本身，不受影响，但要确认）：逐条判断被测函数现在在哪个模块，然后把 target 改过去。
  - `patch('UnipusAI_Helper.time.sleep')` 不受影响。
  - `tests/test_sso_relogin.py` 的 `SsoAutofillBrowserTests` 用 `app.UCampusBot.__new__`，不受影响。

### 3.4 本步完成标准
- 主模块减少约 2100 行；`UCampusBot`、`PopupWatcher`、`WebDriverHelper`、`Config`、`gui_log_queue` 等仍能通过 `UnipusAI_Helper.X` 访问。
- 2.5 节的全部验证通过；交接文档写清新模块列表、注入点（`solver_cls`、`app_globals`），以及改过 target 的 patch 清单。
