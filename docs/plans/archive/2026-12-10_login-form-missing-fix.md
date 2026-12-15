# 修复方案：SSO 过期后首次登录报「登录页没有显示账号表单」

- **日期**：2026-12-10
- **基线提交**：`feat/fast-startup-and-study-features` @ `63177e5`
- **关联异常日志**：`dist/UnipusAI-Helper-Redo-FastStartup/logs/ucampus_2026-12-10_14-57-22.log`
- **前置背景**：[docs/handoff/2026-12-10_sso-expire-and-broken-login-page.md](../handoff/2026-12-10_sso-expire-and-broken-login-page.md)
- **目标读者**：Claude（按本方案实施代码修改、补充测试并验证交付）

---

## 1. 问题现象与复现链路

用户使用新打包的 `UnipusAI-Helper-Redo-FastStartup.exe` 登录账号时，触发以下日志（恰好 30 秒后失败）：

```text
14:57:33 正在登录账号 181••••5594，启动课程浏览器…
14:57:36 课程浏览器已启动，正在连接 U校园…
14:57:36 保存的 U校园 SSO 登录已过期（有效期约 2 小时），改用账号密码重新登录...
14:58:06 登录执行流阻断: Message: 登录页没有显示账号表单
14:58:06 登录失败：登录没有完成：请查看运行日志；如遇验证码，请在课程浏览器中手动完成后重新登录。
```

异常堆栈指向：
- `UnipusAI_Helper.py:16842` in `UCampusBot._login`: `TimeoutException: Message: 登录页没有显示账号表单`
- `unipus_helper/workbench_controller.py:1003` in `WorkbenchController._login_account`: `RuntimeError`

进入第 16842 行的充要条件（见 `UCampusBot._login()` 16809–16846 行）：
1. `_restore_login_cookies()` 因 `SSOExpireTime` 过期删除 `unipus_session.json` 并返回 `False`；
2. `login_url == DEFAULT_LOGIN_URL`（`https://uai.unipus.cn/sso/index.html?service=https%3A%2F%2Fucloud.unipus.cn%2Fhome`）；
3. `driver.get(login_url)` 返回后，`_wait_login_entry(timeout=30)` 整整 30 秒既未在 `ucloud.unipus.cn` 上读到 JWT，也未找到 `EC.element_to_be_clickable((By.ID, 'username'))`；
4. 超时时浏览器仍停留在**非** `https://ucloud.unipus.cn/` 页面上。

---

## 2. 线上实测结论与根因分析

### 2.1 线上只读实测结果（2026-12-10 15:05）

使用纯净临时配置目录的无头 Chrome 及 `urllib` 只读探测了线上页面：
1. **新版登录页 `uai.unipus.cn/sso/index.html` 本身未改版**：正常网络下约 3 秒加载完成，DOM 中存在可点击的 `#username`、`#password`、`#agreement`。
2. **新版登录页同样强依赖 `birdflock.unipus.cn`（当天 13:03 同一台机器刚发生过该 CDN 加载失败）**：
   - `uai.unipus.cn/sso/index.html` 头部直接引入 `https://birdflock.unipus.cn/rel/fe/usso/1.12.1/usso.min.js`。
   - 引导脚本 `https://uai.unipus.cn/sso/index-dd94e81f.js` 中存在两条关键失败路径：
     - **路径 A（`usso.min.js` 加载失败 → 自动降级到旧版 CAS 页）**：
       `componentDidMount` 调用 `window.usso.login.render(...)` 抛 `TypeError: Cannot read properties of undefined (reading 'login')` → `catch` 块执行 `alert(f)` → 随后调用 `this.goHistorySSO(t)`，直接把页面重定向至 `https://sso.unipus.cn/sso/login?service=...`（已在无头 Chrome 屏蔽 `*birdflock.unipus.cn*` 下 100% 复现）。
     - **路径 B（`image-config.json` 或背景配置异常 → 永久 `visibility: hidden`）**：
       React 初始状态 `state = { bodyType: "image", loading: true }`，外层 `.app-body-layout`（包裹 `#login-area`）样式为 `visibility: hidden`。整个脚本里**唯一**执行 `setState({ loading: false })` 的位置在 `<video>` 的 `ref` 回调内；一旦 `/sso/static/image-config.json` 请求失败或返回非 `"video"` 配置，页面会卡在 `Loading...`，`#username` 即使存在也一直不可见/不可点击。
3. **旧版 CAS 登录页 `sso.unipus.cn/sso/login` 没有 `id="username"`**：
   - 实测拉取 `https://sso.unipus.cn/sso/login?service=https%3A%2F%2Fucloud.unipus.cn%2Fhome` 的 HTML：账号框为 `<input type="text" class="form-control" name="username" ... />`，`has id=username: False`，`has name=username: True`；协议复选框为 `div#agreement` 包裹 `input[type=checkbox]`；登录按钮为 `#login`。

### 2.2 代码层面的 5 处缺陷

| # | 位置 | 缺陷描述 |
| --- | --- | --- |
| 1 | `UCampusBot._login()` (`UnipusAI_Helper.py:16809-16846`) | 提交 `63177e5` 新增的损坏页检测与自动刷新**只加在了 `AISolver._recover_sso_login()`**，首次登录 `_login()` 完全没有损坏页检测、没有任何 `refresh()` 重试，也没有降级回退；对默认入口 30 秒超时即直接抛错阻断。 |
| 2 | `UCampusBot._wait_login_entry()` 与 `_login()` 填表段 (`UnipusAI_Helper.py:16998-17015`, `16847-16876`) | 只硬编码新版 DOM（`By.ID, 'username'` / `'password'` / `'agreement'`、`[id^="rc-tabs-"][id$="-panel-1"] form button`），**完全不兼容旧版 CAS 登录页 `sso.unipus.cn/sso/login`**。一旦 `uai.unipus.cn` 降级跳转到旧版页，必然空等 30 秒超时。 |
| 3 | `UCampusBot._restore_login_cookies()` + `_login()` (`UnipusAI_Helper.py:17090-17107`, `16813-16826`) | SSO 过期删除 `unipus_session.json` 并返回 `False` 后，**没有清理持久化 `user-data-dir` 浏览器中的残留 Cookie**（如「记住我」写入的非会话 Cookie），直接进入 `login_url`。对比会话校验失败分支（16822 行），后者有调用 `_reset_login_state()`。 |
| 4 | `UCampusBot._wait_login_entry()` (`UnipusAI_Helper.py:16998-17015`) | 1) 未捕获处理原生 `UnexpectedAlertPresentException`（如 `uai.unipus.cn` 报错弹窗）；2) 若登录页停留在「验证码登录 / 扫码登录」Tab，不会尝试切回「密码登录」。 |
| 5 | `UCampusBot._login()` (`UnipusAI_Helper.py:16842`, `16893-16894`) | 抛出 `TimeoutException("登录页没有显示账号表单")` 时没有记录任何现场信息（当前 URL、标题、`readyState`、alert 文案、损坏判据、页面文本摘要），导致事后无法区分是白屏/Loading、弹窗阻断还是已降级到旧版页。 |

---

## 3. 详细修复方案

涉及主要文件：`UnipusAI_Helper.py`、`tests/test_browser_startup_speed.py`、`tests/test_sso_relogin.py`。

### 改动 1：SSO 过期放弃复用会话时，在 `_login()` 中清理浏览器残留 Cookie

**位置**：`UCampusBot._login()`（`UnipusAI_Helper.py:16812-16826`）与 `UCampusBot._restore_login_cookies()`（`17090-17125`）。

**实现要点**：
- **切勿在 `_restore_login_cookies()` 内部直接调用 `execute_cdp_cmd('Network.clearBrowserCookies', {})`**！
  > **避坑提示**：`tests/test_browser_startup_speed.py` 的 `test_expired_saved_session_is_discarded` 和 `test_saved_session_with_expired_sso_is_discarded` 明确断言了 `self.bot.driver.execute_cdp_cmd.assert_not_called()`。
- 推荐做法：
  - 在 `UCampusBot` 上记录一个内部标记（例如 `_session_file_discarded = False`，或在 `_restore_login_cookies()` 发现 `jwt`/`SSOExpireTime` 过期或文件损坏并删除文件时设为 `True`；文件原本不存在时保持 `False`）。
  - 在 `_login()` 中，若 `_restore_login_cookies()` 返回 `False` 且该标记为 `True`，立即调用 `self._reset_login_state()` 清理浏览器中残留的持久化 Cookie（尤其是 `.unipus.cn` / `sso.unipus.cn` / `uai.unipus.cn` 的旧 Cookie），再执行 `self.driver.get(login_url)`。

### 改动 2：扩展损坏登录页检测，同时覆盖旧版 CAS 页与新版 `uai.unipus.cn` 页

**位置**：`AISolver._SSO_PAGE_BROKEN_JS`（`UnipusAI_Helper.py:14281-14294`），并让 `UCampusBot` 复用同一份检测逻辑（保留 `AISolver._SSO_PAGE_BROKEN_JS` 名称，避免破坏现有 `tests/test_sso_relogin.py` 中按脚本字符串分发 mock 的测试）。

**检测规则**（必须保持只在 `document.readyState === 'complete'` 时判断，且对非 U 校园登录页返回 `false`）：
1. **旧版 CAS 页（保持现有逻辑不变）**：
   - 存在 `.login-box` 且存在 `#login-mode-web`；
   - 满足任一条件即判定损坏：`#mfa-container.hidden` 计算样式 `display !== 'none'`、或 `typeof window.jQuery !== 'function'`、或 `.login-box` 在 `loadEventEnd` 超过 4000ms 后仍为 `visibility === 'hidden'`。
2. **新版 `uai.unipus.cn` 页（新增）**：
   - 判定前提：`location.hostname === 'uai.unipus.cn'` 且 `location.pathname.startsWith('/sso/')`，或者 DOM 中同时存在 `#app-root.app-container` 与 `.app-body-layout`（确保 `data:` URL DOM 夹具也能测，同时绝不误判 `test_broken_check_ignores_other_login_pages` 里的 `<div class="login-box">`）。
   - 宽限期：`loadedFor > 4000`（同旧版逻辑，用 `performance.getEntriesByType('navigation')[0].loadEventEnd` 计算）。
   - 满足任一条件即判定损坏：
     - `typeof window.usso !== 'object'`（`birdflock .../usso.min.js` 加载失败，且宽限期已过）；
     - 存在 `.app-body-layout` 且 `getComputedStyle(layout).visibility === 'hidden'` 且 `loadedFor > 4000`（卡在 `Loading...` 旋转圈）；
     - `location.hostname === 'uai.unipus.cn'` 且 `#root` 存在但 `#root.children.length === 0` 且 `loadedFor > 4000`（`vendor`/`index` 脚本加载失败导致白屏）；
     - 存在 `#login-area` 且 `#login-area` 内既无可见 `<input>` 也无二维码容器（如 canvas/img/扫码文本），且 `loadedFor > 4000`。

### 改动 3：增强 `_wait_login_entry()`，兼容旧版 CAS 表单、原生 alert、以及切回「密码登录」

**位置**：`UCampusBot._wait_login_entry()`（`UnipusAI_Helper.py:16998-17015`）。

**实现要点**：
- **保持现有返回值契约与单测兼容**：
  - 仍返回：`'session'`、`'expired'`、找到的用户名输入框元素（WebElement）、或新增明确的状态值（如 `'broken'`，或者通过内部标志/新方法暴露；注意 `LoginEntryTests` 仍会直接调用 `bot._wait_login_entry(timeout=5)`）。
  - **避坑提示**：`tests/test_browser_startup_speed.py` 的 `LoginEntryTests` 中 `self.bot.driver = MagicMock()`，`driver.execute_script(...)` 默认返回 truthy 的 `MagicMock`。所有对 `execute_script` 返回值的判断**必须**使用严格判断（`is True`、`isinstance(res, str)`、`isinstance(res, dict)`），绝不能用 `if driver.execute_script(...):`！
- **单次轮询逻辑**：
  1. 检查 `current_url.startswith(self._UCLOUD_PREFIX)`：若读到 `jwt`，按原逻辑返回 `'expired'` 或 `'session'`。
  2. 处理原生弹窗：捕获 `UnexpectedAlertPresentException`，尝试读取 `alert.text` 记入日志并 `alert.dismiss()`，标记本轮检测到脚本弹窗错误（如返回 `'broken'` 或交由外层立刻刷新/复检）。
  3. 检查当前页是否损坏（调用共享的 `_is_login_page_broken()`，严格校验 `is True`）：
     - 若页面损坏（例如旧版 CAS 页脚本/样式缺失、或新版 `uai.unipus.cn` 卡在 `Loading...`），**不要把损坏页里的残缺输入框当成可用表单**，直接提前结束本轮等待并返回 `'broken'`，让 `_login()` 立刻刷新，不必白等 30 秒！
  4. 查找可用账号输入框（按顺序）：
     - 先查新版：`EC.element_to_be_clickable((By.ID, 'username'))(self.driver)`（保持与 `test_login_form_element_is_returned` 100% 兼容）；
     - 再查旧版 CAS：`EC.element_to_be_clickable((By.CSS_SELECTOR, 'input[name="username"]'))(self.driver)`。
  5. 若页面已加载完成但仍未找到可见用户名框，且存在「密码登录」Tab 切换入口（例如新版 `uai.unipus.cn` 停留在验证码登录或扫码登录态，或旧版 CAS 页停留在短信/扫码 Tab），节流尝试点击切回「密码登录」（最多尝试 1~2 次，避免死循环乱点）。

### 改动 4：统一 `UCampusBot._login()` 的重试/降级机制与跨版本表单提交

**位置**：`UCampusBot._login()`（`UnipusAI_Helper.py:16809-16895`）。

#### 4.1 多轮等待 + 自动刷新 + 备用入口降级
定义常量（或类常量）：
- `LEGACY_CAS_LOGIN_URL = "https://sso.unipus.cn/sso/login?service=https%3A%2F%2Fucloud.unipus.cn%2Fhome"`
- 辅助方法 `_legacy_cas_login_url(login_url: str) -> str`：从 `login_url` 提取 `service` query 参数拼到 `https://sso.unipus.cn/sso/login?service=...`；提取不到时使用 `LEGACY_CAS_LOGIN_URL`。

登录入口获取流程（当 `entry is None` 时）：
1. 最多尝试 `3` 轮（第 1 轮首次打开 `login_url`，每轮 `_wait_login_entry(timeout=12)`；若触发 `'broken'` 则提前结束本轮）：
   - 命中 `'session'` → 走 `_confirm_session_alive()`，失效则 `_reset_login_state()` 并重新开始；
   - 命中可用用户名框元素 → 跳出循环进入填表提交；
   - 本轮返回 `'broken'` 或 `None`（超时且未跳到 `ucloud`）：
     - 若仍有刷新次数：打印明确提示（如「登录页未加载完整，正在刷新重试（第 N 次）…」），调用 `self.driver.refresh()`（若当前 URL 已变成 `chrome-error://` / `about:blank` / 空，则重新 `self.driver.get(login_url)`）；
     - 若是最后一轮重试仍无表单：
       - 若原 `login_url != DEFAULT_LOGIN_URL`，回退打开 `DEFAULT_LOGIN_URL`；
       - 否则若当前不在旧版 CAS 页，回退打开 `_legacy_cas_login_url(login_url)`，再等待 1 轮（例如 20 秒）；
       - 若仍失败，**先调用诊断采集方法写入日志**（见改动 5），再抛出 `TimeoutException("登录页没有显示账号表单")`（可在 message 末尾附加精简原因，如当前域名/状态）。

#### 4.2 兼容新版 `uai.unipus.cn` 与旧版 `sso.unipus.cn/sso/login` 的自动填表提交
- **现状问题**：`16847-16875` 行硬编码了新版 DOM（`By.ID, 'password'`、`By.ID, 'agreement'`、`label.usso-agreements-checkbox .usso-checkbox`、`[id^="rc-tabs-"][id$="-panel-1"] form button`），落到旧版 `sso.unipus.cn/sso/login` 时即使 `_wait_login_entry()` 找到了 `input[name="username"]`，后续这几步也会全部超时或报错。
- **推荐实现**：
  - 将 `AISolver._SSO_AUTOFILL_JS`（`14296-14376` 行）作为统一填表脚本（已同时支持新版 `uai.unipus.cn` 与旧版 CAS 页的用户名/密码/协议复选框/协议弹窗/提交按钮），或者封装为 `UCampusBot._submit_login_form()`：
    - 优先按新版标准元素填写，或统一调用 `_SSO_AUTOFILL_JS`（带短暂重试，处理 `'waiting_button'` / `'no_button'` 以及 `.usso-modal-agreement .usso-btn-primary` 二次协议确认弹窗）。
    - **保留原有用户体验日志**：
      - 协议弹窗确认后继续输出 `" 已确认服务协议与隐私政策"`；
      - 提交后继续输出 `" 如果遇到验证码，请在任务栏点开课程浏览器，手动完成人机验证。"` 和 `"【等待】正在智能轮询登录状态..."`；
      - 继续保留 `WebDriverWait(self.driver, 120).until(lambda driver: driver.current_url.startswith("https://ucloud.unipus.cn/"))`。
  - **额外校验**：若 `_SSO_AUTOFILL_JS` 返回 `'no_form'` / `'no_button'`（而非 `'submitted'`），不应静默卡在 120 秒等待或假装已提交，应提示用户「无法自动填写登录表单，请在课程浏览器中手动登录」或结合刷新重试。

### 改动 5：补齐失败现场诊断日志

**位置**：新增 `UCampusBot._collect_login_page_diagnostics()`，在 `_login()` 抛出 `TimeoutException("登录页没有显示账号表单")` 前调用并写入 `logger.error` / `logger.warning`。

**采集内容（注意脱敏，绝不记录账号密码或完整 ticket/token）**：
- `url`：仅记录 `scheme://host/path`（通过 `urlsplit` 去掉 query 和 fragment，避免泄露敏感参数）；
- `title`、`readyState`；
- `broken`：是否命中损坏页检测；
- `alert`：本轮是否捕获过原生 `alert` 及其截断文案；
- `has_usso`（`typeof window.usso`）、`has_jquery`（`typeof window.jQuery`）；
- `inputs`：页面上 `<input>` 的 `type` / `id` / `name` / 可见性数量汇总（**不读 `.value`**）；
- `body_head`：`document.body.innerText` 去多余空白后的前 120 字。

---

## 4. 测试与验证计划

### 4.1 单元测试（`tests/test_browser_startup_speed.py` & `tests/test_sso_relogin.py`）

需要新增的测试用例：
1. **SSO 过期清理残留状态**：`_restore_login_cookies()` 因 `SSOExpireTime` 过期返回 `False` 后，`_login()` 在打开登录页前调用 `_reset_login_state()`；同时确认原有 `test_saved_session_with_expired_sso_is_discarded` 依然通过。
2. **`_wait_login_entry()` 兼容旧版 CAS 页**：页面在 `sso.unipus.cn/sso/login` 且只有 `input[name="username"]`（无 `#username`）时能正确返回输入框元素；且在旧版损坏页时返回 `'broken'` 而不是返回不可提交的表单。
3. **`_wait_login_entry()` 处理原生 `alert`**：遇到 `UnexpectedAlertPresentException` 时 dismiss 弹窗并返回 `'broken'`，不直接抛未捕获异常。
4. **新版 `uai.unipus.cn` 损坏检测（无头 Chrome DOM 夹具）**：
   - `.app-body-layout` 处于 `visibility: hidden`（卡 `Loading...`）且超过宽限期 → `_SSO_PAGE_BROKEN_JS` 返回 `True`；
   - 缺少 `window.usso` 且超过宽限期 → 返回 `True`；
   - 正常渲染出 `#username` 且 `window.usso` 存在 → 返回 `False`；
   - 宽限期内（刚加载完）→ 返回 `False`；
   - 非登录页 `<div class="login-box">` → 仍返回 `False`。
5. **`_login()` 自动刷新与旧版 CAS 降级恢复**：
   - 第 1 次加载返回 `'broken'` → 自动 `driver.refresh()` → 第 2 次拿到表单并成功登录；
   - 默认入口多次失败后自动回退到 `https://sso.unipus.cn/sso/login?service=...` 并通过兼容逻辑完成填表提交；
   - 全部失败时日志中记录了脱敏的页面诊断信息（含 URL host/path、`readyState` 等）。

### 4.2 回归验证与打包交付

1. 全量单元测试（设置 `UNIPUS_TEST_CHROMEDRIVER` 运行无头 Chrome DOM 夹具）：
   ```powershell
   $env:UNIPUS_TEST_CHROMEDRIVER="D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe"
   .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
   ```
2. （可选）无头 Chrome 模拟屏蔽 `*birdflock.unipus.cn/rel/fe/usso/1.12.1/*` 触发 `uai.unipus.cn` 降级到 `sso.unipus.cn/sso/login`，验证 `_wait_login_entry` 与自动填表脚本能在降级后的旧版页上完成识别与填表（不提交真实账号）。
3. 按项目交付约定重打 Windows 可执行包（用户实际运行 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe`）：
   - 确认无任何进程/shell 停留在 `dist\UnipusAI-Helper-Redo-FastStartup` 目录；
   - 提前备份并恢复其中的 `config.json` 与 `logs\`；
   - 设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 重新打包，并运行 `QT_QPA_PLATFORM=offscreen` 的 `--smoke-test`。
4. 按 `AGENTS.md` / `docs/handoff/README.md` 规范新增本次工作记录并同步更新 `docs/handoff/README.md`。

---

## 5. 实施边界与注意事项

- **不要顺手改动无关文件**，工作区既有未跟踪调试文件（`_debug/`、`headless_*.py`、`启动U校园助手.bat` 等）保持原样。
- `AISolver._SSO_PAGE_BROKEN_JS` 和 `AISolver._SSO_AUTOFILL_JS` 的属性名不要变更，以免破坏现有单测里的脚本匹配。
- 诊断日志严禁打印账号、密码、`jwt`、`TGC` 或 URL 中的 `ticket` query 参数。
