# 2026-12-11 最小化浏览器下题目截图卡死 chromedriver，填答阶段静默假死，弹窗监控刷屏

- **日期**：2026-12-11
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `4e9bfcf`
- **工作区状态**：已提交并推送，已重打 exe 并通过 `--smoke-test`；待用户真实账号实测
- **记录人**：Claude
- **实施方案**：[../plans/2026-12-11_minimized-screenshot-timeout-fix.md](../plans/2026-12-11_minimized-screenshot-timeout-fix.md)（用户提供，未纳入提交）
- **关联日志**：`dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-11_15-59-50.log`（第 550–644 行）

## 1. 背景与问题

开启截图（`screenshot=true`）后，处理 `Unit 3 · Overview / Country profile`（8 空填空题）时：

1. 题目解析正常，进入 `_question_screenshot` 后 chromedriver 卡死：`Page.captureScreenshot` 超时 120 秒，`finally` 里的 `Emulation.clearDeviceMetricsOverride` 又超时 120 秒，共 241 秒，然后异常被吞掉，返回 `None`。
2. AI 正常返回答案后，填第 1 空时主线程再无输出。`ensure_focused`、`clear_input_verified` 等函数用 `except Exception: pass` 吞掉了 `ReadTimeoutError`，最坏情况下单空可卡几十分钟，任务流程的超时熔断收不到异常。
3. `PopupWatcher` 后台线程每 1.5 秒并发调用同一个 driver，不识别 `ReadTimeoutError`，每 125 秒打印一次 `操作失败:`。这行 print 被界面判为错误，生成重复的异常诊断报告（4 份里有 3 份半来自这里）；`error_msg[:50]` 还恰好截掉了 `Read timed out`。

## 2. 根因

- **主故障**：浏览器启动后由 `window_guard.minimize_on_launch` 保持最小化。Windows 上最小化窗口不出新帧，`--disable-backgrounding-occluded-windows` 等参数和 `Page.setWebLifecycleState` 都不管用。`Page.captureScreenshot(captureBeyondViewport=True)` 会一直等帧，chromedriver 的命令队列被堵死，之后整个会话不再响应。
- **本地实测复现**（`_debug/capture_probe/probe.py`，未提交）：用真实 Chrome 158 加启动参数 `KEEPALIVE_BROWSER_ARGS`，最小化 30 秒后，不加保护直接截 5000px 长页面下方区域，等到 `ReadTimeoutError: Read timed out` 才返回。最小化只 1 秒的简单页面不一定复现。
- 历史单测都 mock 掉了 `_question_screenshot`，所以之前没有暴露。

## 3. 改动清单与核心符号

### `unipus_helper/window_guard.py`
- 新增常量 `WS_EX_TRANSPARENT`、`SW_SHOWNOACTIVATE`、`HWND_BOTTOM`、`SWP_NOSIZE/NOMOVE/NOACTIVATE`，在 `_api()` 里声明 `user32.SetWindowPos`。
- `_make_transparent(hwnd, click_through=False)`：新增 `click_through` 参数，传 True 时同时加上 `WS_EX_TRANSPARENT`，鼠标点击穿透窗口。默认行为不变，`keep_in_background` 不受影响。
- `_send_to_bottom(hwnd)`：`SetWindowPos(HWND_BOTTOM, SWP_NOMOVE|SWP_NOSIZE|SWP_NOACTIVATE)`。
- **`allow_capture(driver)`** 上下文管理器：浏览器窗口没有最小化时，或者不在 Windows 上，什么都不做（`active=False`）。窗口最小化时，按顺序执行：设为全透明并开启鼠标穿透 → 用 `SW_SHOWNOACTIVATE` 在屏幕内的位置静默还原（不激活窗口）→ 压到 Z 序最底层 → 等 0.1 秒。退出时，没被激活的窗口用 `SW_SHOWMINNOACTIVE` 重新最小化；截图期间被激活成前台的，用 `SW_MINIMIZE` 最小化，并把焦点还给原前台窗口；最后恢复原扩展样式。Windows API 报错时只写 `logger.debug`。

### `unipus_helper/web_helper.py`
- 新增模块级函数 `is_driver_timeout_error`（逻辑与原来的 `AISolver._is_driver_timeout_error` 相同）、`is_fatal_driver_error`（会话失效、断连、窗口关闭）、`is_driver_unrecoverable_error`（前两者的并集）、`raise_if_unrecoverable(exc)`。
- `pause_popup_watcher(driver)`：找到 `driver._unipus_popup_watcher` 后返回 `watcher.paused()`。找不到时返回 `nullcontext`。判断依据是类属性 `IS_UNIPUS_POPUP_WATCHER is True`，所以 MagicMock driver 不会被误认成监控器。
- `WebDriverHelper._scroll_into_view_instant`、`_is_element_focused`、`ensure_focused`、`clear_input_verified`、`safe_click`（包括内层裸 `except:`）：在原来的 `except` 分支开头调用 `raise_if_unrecoverable`。普通 DOM 异常（点击被遮挡、元素过期、JS 异常）仍走原来的降级逻辑；**正常路径没有新增任何 `execute_script` 调用**（`test_issue75_fixes` 里固定的 side_effect 序列不受影响）。

### `unipus_helper/answer_executor.py`
- `_fill_text_input_verified` 的各个降级 `except`、读取 `value`/`maxlength` 的 `except`、`_input_value_matches` 的 `except`、选词填空逐空循环的 `except`：遇到超时或断连时立即上抛。

### `unipus_helper/solver/media.py`
- `_question_screenshot`：只保留筛选元素的逻辑，截图本身放进 `with pause_popup_watcher(driver), window_guard.allow_capture(driver):`。遇到超时或断连时打印 `题目截图超时/浏览器无响应，中止本次作答`，然后 **raise**，交给 `process_selected_tabs` 熔断。普通失败仍返回 `None`，回退为纯文本作答。
- 新拆出的 `_capture_question_area(elements)`：原来的视口放大和截图逻辑。`finally` 只在主异常不是超时或断连时才发 `clearDeviceMetricsOverride`；清理自己失败时不覆盖主异常（主流程成功而清理超时时才上抛）。
- `_command_timeout(driver, seconds)` 加上 `SCREENSHOT_COMMAND_TIMEOUT = 30`：执行 `Page.captureScreenshot` 时，把 `driver.command_executor._client_config.timeout` 从 120 临时收紧到 30，结束后恢复。拿不到数值型 timeout（mock driver）时不改。

### `unipus_helper/solver/reading_context.py`
- `_speaking_script_for`：`images[0].screenshot_as_png` 也包进 `pause_popup_watcher` + `allow_capture`；遇到超时或断连时上抛，不再静默返回空稿。

### `unipus_helper/solver/solver.py`
- `AISolver._is_driver_timeout_error` 改为直接调用 `web_helper.is_driver_timeout_error`，行为不变。`_is_fatal_driver_error` / `_is_window_closed_error` 保持原样（`publish/*` 依赖这两者之间的区分）。

### `unipus_helper/ucampus_bot.py`
- `_start_browser` 创建 watcher 后，挂到 `driver._unipus_popup_watcher` 上。
- `PopupWatcher`：
  - 新增类属性 `IS_UNIPUS_POPUP_WATCHER`、`POLL_INTERVAL=1.5`、`PAUSE_POLL_INTERVAL=0.3`、`TIMEOUT_BACKOFF=15.0`、`MAX_CONSECUTIVE_TIMEOUTS=2`。
  - 新增 `paused()`（可嵌套，内部有锁）和 `is_paused()`。暂停期间不发起新的检查，但不会去等正在进行的那一次。
  - `run()`：先判断超时。第 1 次超时只写 `logger.warning`，退避 15 秒；连续 2 次超时写一条「已自动停止，请重启浏览器」后退出循环。**超时路径不再 print**，所以不会生成诊断报告（界面只收 print 输出，不收 logger）。成功一次或遇到其他异常时，计数清零。未知异常的 print 改为 `类名: 消息[:120]`。
  - `_click_known_buttons` 的脚本没改。

## 4. 测试

- 新增 `tests/test_window_guard.py::AllowCaptureTests`（6 项）：不最小化时不做任何改动；最小化时按「透明 + 穿透 → 不激活还原 → 置底 → 截图 → 重新最小化 → 恢复样式」的顺序执行；屏幕外的还原位置会被拉回屏幕内；截图期间被激活时归还焦点；没有 Windows API 时什么都不做；`click_through` 的样式位正确。
- 新增 `tests/test_screenshot_and_timeout.py`（20 项）：异常分类；截图成功时经过 `allow_capture` 并恢复视口；`ReadTimeoutError` 直接上抛，且**不调用** `clearDeviceMetricsOverride`；普通异常仍恢复视口并返回 `None`；截图期间 watcher 处于暂停状态；截图命令的超时收紧到 30 秒后会恢复；`ensure_focused`、`clear_input_verified`、`simulate_typing`、`safe_click`、`_fill_text_input_verified` 遇到超时或会话失效时第 1 次调用就上抛，遇到点击被遮挡时仍正常降级；PopupWatcher 连续 2 次超时后退出且不 print，成功后计数清零，未知异常的消息不再被截断，暂停期间不轮询。
- 全量：`UNIPUS_TEST_CHROMEDRIVER=...\158.0.8127.107\chromedriver.exe`，`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **509 项通过**（原 483 项 + 新增 26 项）。
- 真机探针 `_debug/capture_probe/probe.py`（非 headless 的 Chrome 158，最小化 30 秒）：在 `allow_capture` 下连续两次截图，各用时 0.33 秒和 0.25 秒，返回有效 PNG，截完窗口仍是最小化，前台窗口没有变化；不加保护时卡到 `ReadTimeoutError`。
- 打包：`UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 重打 exe，以 `QT_QPA_PLATFORM=offscreen` 运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`，退出码 0，EXE 离线自检通过（Torch 2.15.0+cpu、Whisper 20250625），`config.json` 已保留；PyInstaller 会清空 `logs\`，已从备份恢复。

## 5. 未验证 / 留意点

- **没有用真实账号实测**课程页截图和填答全流程。真机探针用的是本地静态页，不是课程页。
- `allow_capture` 截图期间，窗口在桌面最底层短暂处于「还原但全透明」的状态（约 0.1 秒加上截图耗时）。理论上用户看不到也点不到；如果用户恰好在这段时间点了任务栏上的浏览器，窗口会被重新最小化。
- PopupWatcher 连续超时退出后，本次浏览器会话里不再自动点弹窗，需要「重启浏览器」后才恢复。主线程同时也会因连续超时熔断，并提示重启。
- 截图超时上抛后，`process_selected_tabs` 第 1 次只把当前任务记为 error 并继续下一个任务；如果下一个任务的 driver 命令仍然超时，就累计到 2 次熔断（这是原有逻辑，没有改动）。
