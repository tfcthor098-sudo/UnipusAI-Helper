# 2026-12-10 开始任务后浏览器显示「二次密码验证（Google Authenticator）」页

- **日期**：2026-12-10
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `0af29f6`
- **工作区状态**：未提交（已重新打包 exe，待用户实测与确认提交）
- **记录人**：Claude

## 1. 背景与问题

用户反馈：软件开始任务后，课程浏览器显示 `sso.unipus.cn/sso/login?service=...ucontent.unipus.cn/cas-auth/login/...` 上的「业务要求需要二次密码验证 / Google Authenticator」页面，用户名、身份秘钥为空，二维码是坏图；自动重登失败，180 秒后批次暂停。

日志 `dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-10_13-03-30.log`：`登录认证来源: cookie` → 开始任务 → `页面跳转到 SSO 登录页` → `SSO 重新登录自动填写结果: no_form` → `180 秒内未完成重新登录`。

## 2. 根因

两个问题叠加，**并不是平台真的要求绑定二次验证**。

1. **恢复会话时只校验 jwt，没校验 SSO 登录态**
   - 保存的 `unipus_session.json` 中 `jwt` 有效期约 2 天，SSO 写在 `.unipus.cn` 上的 `SSOExpireTime`（Unix 秒）= jwt `iat` + 2 小时（3 份历史会话文件均如此）。
   - `UCampusBot._restore_login_cookies` 只检查 jwt，过期的 `TGC` 也一起恢复了。ucloud 页面凭 jwt 正常，扫描成绩没有问题；但新版课程（`ucontent.unipus.cn/_explorationpc_default`）要经过 CAS → SSO，过期 TGC 导致被转到 SSO 登录页。
   - 用同一份 Cookie 在无头 Chrome 里复现，确认会被转到 `sso.unipus.cn/sso/login`。
2. **旧版 CAS 登录页没加载完整，隐藏的二次验证模板露了出来**
   - 该页面（jQuery 版）的 `#mfa-container` 一直写在 HTML 里，默认靠 bootstrap 的 `.hidden{display:none!important}` 隐藏。只有账号密码登录返回 MFA 码后，`dealMafLogin` 才会把它放进 layer 弹窗显示，并填好用户名和秘钥。
   - 截图特征：用户名和秘钥为空，`#mfa-img` 的 `src` 为空，「扫码绑定」和「输入临时密码」两块同时出现，不在弹窗里，Logo、宣传图、客服图都是坏图，登录框位置一片空白。这对应 `birdflock.unipus.cn/rel/fe/usso/dep/`（bootstrap、jQuery）加载失败：`login_*.css` 中的 `#mfa-container{display:flex}` 生效而 `.hidden` 没生效；`.login-box{visibility:hidden}` 要等 JS 回调才设为可见；`.tab-panel` 也要等 JS 加上 `active` 才显示，所以自动填表返回 `no_form`。
   - 用 CDP `Network.setBlockedURLs` 屏蔽 `*birdflock.unipus.cn/rel/fe/usso/dep/*` 可以完全复现截图中的页面（`#mfa-container` 计算样式为 `flex`）。当时 CDN 为何失败无法确认（推测是网络、代理或 CDN 抖动）。
3. **顺带发现**：旧版 CAS 页的 `#agreement` 是包着复选框的 `div`，原 `_SSO_AUTOFILL_JS` 直接点这个 div，协议复选框没有被勾上，即使页面正常，自动重登也会卡在协议校验上。

## 3. 改动清单与核心符号

### `UnipusAI_Helper.py`
- `UCampusBot`
  - 新增 `_SSO_EXPIRE_COOKIE`、`_sso_cookie_expired(cookies, leeway=120)`：解析 `SSOExpireTime`（兼容毫秒），没有该 Cookie 或解析失败时按未过期处理。
  - `_restore_login_cookies`：SSO 已过期时删除会话文件并返回 False（GUI 提示「保存的 U校园 SSO 登录已过期…改用账号密码重新登录」），`_login` 随即走账号密码登录。
  - 新增 `sso_session_expired(leeway=300)`：通过 CDP `Network.getAllCookies` 读取当前浏览器的 SSO 过期时间。
  - 新增 `refresh_sso_login()`：先 `_reset_login_state()`，再 `_login()`，成功后回到原来的 ucloud 页面（首页除外）。
- `AISolver`
  - 新增 `SSO_PAGE_RELOAD_ATTEMPTS = 3`、`SSO_BROKEN_RECHECK_SECONDS = 5.0`、`_SSO_PAGE_BROKEN_JS`：只在存在 `.login-box` 和 `#login-mode-web`（旧版 CAS 页）且 `readyState === 'complete'` 时判断；以下任一条件成立即判定损坏：二次验证模板外露、`jQuery` 不存在、登录框在加载完成 4 秒后仍为 `visibility:hidden`（留宽限期，避免把还在异步初始化的页面误判为损坏）。
  - 新增 `_sso_page_broken`、`_reload_broken_sso_page(reloads)`（每次恢复最多刷新 3 次）、`_run_sso_autofill(username, password, reloads)`（每次填写前先检查损坏并刷新；表单未就绪时沿用原来 8 秒的重试）。
  - `_recover_sso_login`：改用 `_run_sso_autofill`；没配置账号时也会先刷新损坏的页面，方便手动登录；等待阶段每 5 秒检查一次，页面损坏就刷新，并重新自动填写（页面损坏说明之前的提交没有生效）。
  - `_SSO_AUTOFILL_JS`：`#agreement` 不是复选框时，改为查找其内部的 `input[type=checkbox]`。

### `unipus_helper/workbench_controller.py`
- 新增 `WorkbenchController._ensure_sso_session_fresh()`：`run` 操作在处理课程/作业之前检查 `bot.sso_session_expired()`，结果 `is True` 时调用 `bot.refresh_sso_login()`；重登失败时抛 `RuntimeError`，任务不开始，勾选保留。`bot` 不存在、不支持或返回值不明确时直接放行。

### 测试
- `tests/test_sso_relogin.py`：调整 `test_autofill_retries_until_form_and_button_ready_and_waits_for_cas_callback`、`test_without_credentials_waits_for_manual_login`（改为按脚本内容区分 `execute_script` 调用）；新增损坏页刷新后填写、表单可见但损坏时先刷新、等待中发现损坏后刷新并重新填写、刷新次数上限、无账号时也刷新；新增 `SsoSessionFreshnessTests`（4 条）；新增 Chrome DOM 夹具：旧版 CAS 页勾选 div 内协议、损坏页识别、初始化宽限期、其他登录页不误判。
- `tests/test_browser_startup_speed.py`：新增 SSO 过期丢弃会话、SSO 有效时正常恢复、`SSOExpireTime` 解析、实时读取、`refresh_sso_login` 成功/失败共 6 条。

## 4. 验证与测试结果

- 全量单测（设置 `UNIPUS_TEST_CHROMEDRIVER` 后运行，包含无头 Chrome DOM 夹具）：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **436 个测试全部通过**，0 跳过。
- 真实页面验证（无头 Chrome，使用假账号，并把 JS 里最后的点击替换掉，**未提交任何登录**）：
  - 正常加载的 `sso.unipus.cn/sso/login`：0.3 秒和 5 秒时 `_SSO_PAGE_BROKEN_JS` 都为 false；自动填表能勾上协议并定位到 `#login`。
  - 屏蔽 `birdflock .../usso/dep/*` 后：判定为损坏，`#mfa-container` 为 `flex`（与截图一致）；解除屏蔽后调用真实的 `AISolver._reload_broken_sso_page`，刷新后不再损坏，登录框可见，二次验证面板隐藏，第 2 次调用不再刷新。
- **Windows 可执行包构建与离线自检**：用户关闭程序后，先把 `dist\UnipusAI-Helper-Redo-FastStartup\config.json` 和 `logs\` 备份到 `%TEMP%`，再设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 运行 `.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean UnipusAI-Helper.spec`（日志 `logs\build-20261210-sso.log`，约 5.5 分钟），然后恢复配置和日志（`cmp`/`diff -r` 核对一致）；`--smoke-test`（`QT_QPA_PLATFORM=offscreen`）退出码 0，`frozen`/`selenium_chrome`/`single_instance`/`config_editor`/`account_page`/`low_score_redo`/`startup_entry` 均为 true，`qml_files=2`，`torch=2.15.0+cpu`，`whisper=20250625`。
  - 踩坑：第一次打包失败（`PermissionError`，无法删除输出目录），原因是助手的 shell 工作目录停在 `dist\UnipusAI-Helper-Redo-FastStartup` 里。PyInstaller 已清空目录内容，靠备份恢复。**打包前务必确认没有任何进程或 shell 停在该目录。**
- **未运行**：
  - 真实账号端到端（SSO 过期后启动 → 自动账号密码登录 → 开始任务不再被踢走）：需要用户用新 exe 实测。

## 5. 后续注意事项

- SSO 登录态约 2 小时就过期，长时间挂机时，中途过期仍会走 `_recover_sso_login`；开始批次前的检查只能保证批次开始时 SSO 有效。
- `refresh_sso_login` 会清空全部 Cookie 和当前页面的 localStorage，再走完整登录；需要配置账号密码，遇到验证码时仍需用户手动完成。
- `_SSO_PAGE_BROKEN_JS` 依赖旧版 CAS 页的 DOM（`.login-box`、`#login-mode-web`、`#mfa-container`），平台改版后需要重新核对。
