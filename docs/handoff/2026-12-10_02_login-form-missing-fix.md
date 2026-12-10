# 2026-12-10 SSO 过期后首次登录报「登录页没有显示账号表单」

- **日期**：2026-12-10
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `63177e5`
- **工作区状态**：已提交（提交标题「fix: 首次登录时登录页损坏或降级到旧版 CAS 页也能完成登录」；已重新打包 exe，待用户实测）
- **记录人**：Claude
- **实施方案**：[../plans/2026-12-10_login-form-missing-fix.md](../plans/2026-12-10_login-form-missing-fix.md)

## 1. 背景与问题

用户用新打包的 exe 登录时，日志 `dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-10_14-57-22.log` 显示：`保存的 U校园 SSO 登录已过期` → 30 秒后 `登录执行流阻断: Message: 登录页没有显示账号表单`。

## 2. 根因（详见方案第 2 节）

- `uai.unipus.cn/sso/index.html` 头部直接引入 birdflock CDN 的 `usso.min.js`。脚本加载失败时，页面 `alert` 报 `Cannot read properties of undefined (reading 'login')`，随后自己转到旧版 CAS 页 `sso.unipus.cn/sso/login`。
- 旧版 CAS 页账号框只有 `name="username"`，**没有 `id="username"`**；原 `_wait_login_entry` 只认 `#username`，原填表步骤只认新版 DOM，降级后只能空等 30 秒。
- 首次登录 `_login()` 没有损坏页检测、刷新重试和备用入口（上一轮 `63177e5` 只在 `AISolver._recover_sso_login` 加了刷新）；SSO 过期丢弃会话文件后也没有清理浏览器配置目录里的残留 Cookie；失败时没有记录现场。

## 3. 改动清单与核心符号

### `UnipusAI_Helper.py`
- `AISolver._SSO_PAGE_BROKEN_JS`（名称不变）：旧版 CAS 判断保持原样；新增新版 `uai.unipus.cn/sso/` 判断（或 DOM 同时有 `#app-root.app-container` 与 `.app-body-layout`，方便 `data:` 夹具）。加载完成超过 4 秒后，以下任一成立即判为损坏：`window.usso` 不存在、`.app-body-layout` 仍为 `visibility:hidden`、uai 域名下 `#root` 为空、`#login-area` 里没有可见输入框也没有二维码。`AISolver._recover_sso_login` 因此也会刷新卡住的新版页。
- `UCampusBot._restore_login_cookies`：新增 `_session_file_discarded` 标记（jwt 过期、SSO 过期、文件损坏时为 True；文件不存在时为 False）。仍不调用 CDP，原有 `assert_not_called` 单测不受影响。
- `UCampusBot._login`：会话被丢弃时先 `_reset_login_state()` 再打开登录页；登录入口改由 `_open_login_entry` 获取，填表改由 `_submit_login_form` 处理。
- 新增 `UCampusBot._open_login_entry(login_url)`：每轮 `_wait_login_entry(timeout=12)`，共 3 轮（首次打开 + 2 次刷新）。两次刷新至少间隔 `LOGIN_RELOAD_MIN_INTERVAL = 5` 秒，避免损坏页在一秒内把刷新次数用完（实测发现的问题）。如果当前是 `chrome-error://`、`about:`、`data:` 页面或空地址，就重新 `get` 而不是刷新。之后切换备用入口，每个等 20 秒：自定义登录地址先换 `DEFAULT_LOGIN_URL`，然后是 `_legacy_cas_login_url()`（已经停在旧版页时跳过）。会话失效（`expired`，或停在 ucloud 却没有 jwt）时先重置再重开，最多 2 次。全部失败时先写 `_collect_login_page_diagnostics()`，再抛出 `TimeoutException("登录页没有显示账号表单（<host>，<状态>）")`。
- 新增 `LEGACY_CAS_LOGIN_URL`、`_legacy_cas_login_url()`（保留原 `service` 参数）、`_is_legacy_cas_url()`、`_current_url_or_empty()`、`_reload_login_page()`。
- `UCampusBot._wait_login_entry`：返回值新增 `'broken'`。检查顺序：ucloud 上的 jwt → 损坏页（严格 `is True`）→ `#username` → `input[name="username"]`（`_find_clickable` 逐个定位，找不到不会中断后面的定位）→ 节流切回「密码登录」（`_SWITCH_PASSWORD_TAB_JS`，最多 2 次，间隔 3 秒）。捕获 `UnexpectedAlertPresentException` 后，由 `_note_login_alert` 记录截断后的文案并关闭弹窗，返回 `'broken'`。
- 新增 `_submit_login_form(username)`：账号框 id 是 `username` 时走原来逐项填写的新版流程（代码原样移到 `_submit_uai_login_form`）。其他页面先写账号，再由 `_submit_login_form_by_script()` 循环调用 `AISolver._SSO_AUTOFILL_JS`，最多 10 秒，处理 `waiting_button` 和 `no_form`（no_form 时尝试切换 Tab）。没能提交时提示用户「无法自动填写登录表单…手动登录（120 秒内）」，不再输出「如果遇到验证码」。原有的用户提示保留。
- 新增 `_collect_login_page_diagnostics()` 和 `_LOGIN_DIAGNOSTICS_JS`：记录 URL（只有 scheme、host 和 path，去掉 query 和 fragment）、`broken`、`alert`、`title`、`readyState`、`has_usso`、`has_jquery`，以及 `<input>` 的 type/id/name/是否可见汇总（不读取 `.value`），页面文本只取前 120 字。
- 导入：`urllib.parse.quote`、`UnexpectedAlertPresentException`。

### 测试
- `tests/test_browser_startup_speed.py`
  - `LoginEntryTests` 新增 5 条：旧版 CAS 只有 `name=username`、损坏页返回 `broken`、原生 alert 被关闭并返回 `broken`、切回密码登录、切换次数上限。
  - 新增 `LoginFlowTests`（12 条）：会话被丢弃后先重置再打开登录页、没有会话文件时不重置、损坏页刷新一次后提交、错误页改为重新打开、默认入口失败后降级旧版 CAS 并用兼容脚本提交、自定义地址先换默认入口、`expired` 重置后重开、失败时记录脱敏诊断（不含 ticket 和账号）、自动填写没提交时提示手动登录、刷新间隔、刷新等待期间收到停止请求就中止、`_legacy_cas_login_url` 拼接。
  - `LoginCookiePersistenceTests`：SSO 过期时标记为已丢弃；新增没有文件时不标记。
- `tests/test_sso_relogin.py` 的 `SsoAutofillBrowserTests`（无头 Chrome DOM 夹具）新增 12 条：新版页卡在 Loading、缺 `usso`、`#login-area` 为空时判为损坏；正常渲染和二维码模式不误判；宽限期内不误判；宽限期后其他登录页不误判；真实 DOM 上 `_wait_login_entry` 找到旧版 CAS 表单，并由 `_submit_login_form` 提交（协议也勾上）；旧版损坏页、新版卡住页立即返回 `broken`；切回密码登录；原生 alert 被关闭；诊断不读取输入值。夹具通过改写 `performance.now` 模拟宽限期已过，不需要真的等待。

## 4. 验证与测试结果

- 全量单测（设置 `UNIPUS_TEST_CHROMEDRIVER=...\158.0.8127.107\chromedriver.exe`）：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **466 个测试全部通过**，0 跳过（原 436 + 新增 30）。
- 线上只读实测（临时配置目录的无头 Chrome，假账号，最后的点击替换成返回按钮信息，**没有提交任何登录**）：
  - 正常网络：4.2 秒拿到 `#username`，`broken=False`，`has_usso=object`。
  - 屏蔽 `*birdflock.unipus.cn/rel/fe/usso/1.12.1/*`：0.9 秒捕获 alert 并返回 `broken`，页面已降级到 `sso.unipus.cn/sso/login`。`_open_login_entry` 刷新一次后，5.9 秒拿到 `input[name=username]`，自动填表勾上协议并定位到 `#login`。
  - 屏蔽 `*birdflock.unipus.cn/rel/fe/usso/*`（旧版页也损坏）：刷新 2 次后约 13 秒失败，诊断日志里有 `url=https://sso.unipus.cn/sso/login`、`broken=True`、`alert`、`has_jquery=undefined`，用户看到的消息是「登录页没有显示账号表单（sso.unipus.cn，页面未加载完整）」。
- **Windows 可执行包构建与离线自检**：确认 exe 和 chromedriver 都没在运行、shell 没停在 dist 目录后，先把 `dist\UnipusAI-Helper-Redo-FastStartup\config.json` 和 `logs\` 备份到 `%TEMP%\unipus-dist-backup-20261210-loginform`，再设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 运行 `.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean UnipusAI-Helper.spec`（日志 `logs\build-20261210-loginform.log`，约 6.7 分钟，退出码 0）。PyInstaller 会清空输出目录，所以打包后恢复了 `config.json`、`logs\` 和原来就有的空 `build\` 目录（`cmp`/`diff -r` 核对一致）。`--smoke-test`（`QT_QPA_PLATFORM=offscreen`）退出码 0，`frozen`/`selenium_chrome`/`single_instance`/`config_editor`/`account_page`/`low_score_redo`/`startup_entry` 均为 true，`qml_files=2`，`torch=2.15.0+cpu`，`whisper=20250625`。
- **未运行**：真实账号端到端登录（SSO 过期 → 新版页或降级页 → 自动提交 → 进入 ucloud），需要用户用新 exe 实测。

## 5. 后续注意事项

- 旧版 CAS 页的提交走 `_SSO_AUTOFILL_JS`，按钮是 `#login`。如果真实提交后要求短信或二次验证，仍需用户手动完成（120 秒等待内）。
- 新版页的判断依赖 `window.usso`、`.app-body-layout`、`#login-area`、`#root` 这些 DOM 和全局变量，平台改版后需要重新核对（`_LOGIN_DIAGNOSTICS_JS` 的日志能帮助判断）。
- 遇到 alert 一律返回 `broken` 并刷新一次。usso 脚本失败时页面已经自己转到旧版页，这次刷新会多花几秒，但对结果没有影响。
