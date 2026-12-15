# 修复方案：最小化浏览器下 CDP 题目截图卡死 ChromeDriver 及超时静默挂起

- **日期**：2026-12-11
- **基线状态**：`feat/fast-startup-and-study-features` @ `4e9bfcf`（已完成 `UnipusAI_Helper.py` 四步拆分，代码已迁入 `unipus_helper/` 子模块）
- **关联异常日志**：`dist/UnipusAI-Helper-Redo-FastStartup/logs/ucampus_2026-12-11_15-59-50.log`（第 550–644 行）
- **运行配置快照**：`browser=chrome (158.0.8127.110)`、`screenshot=true`、`study_pacing_enabled=true`、`official_answer_api=关闭`、`skip_record_mode=off`
- **问题范围**：
  1. **主故障**：Windows 下浏览器保持最小化状态时，`MediaMixin._question_screenshot` 调用 CDP `Page.captureScreenshot` 永久等待合成器帧，锁死 ChromeDriver（`localhost:54049`）命令管道，连带 `finally` 里的 `Emulation.clearDeviceMetricsOverride` 连续卡满 `2 × 120s = 240s`。
  2. **次生故障 A（主线程假死）**：ChromeDriver 锁死后，填答阶段 `WebDriverHelper.ensure_focused` / `clear_input_verified` 等辅助函数 `except Exception: pass` 静默吞掉了 `ReadTimeoutError`，导致单空可连续卡死数十分钟，外层 `AISolver._is_driver_timeout_error` 熔断逻辑收不到异常。
  3. **次生故障 B（后台并发与诊断报告刷屏）**：`PopupWatcher` 在独立线程每 1.5s 并发访问同一个非线程安全 `driver`，未识别 `ReadTimeoutError` 且无退避/熔断，叠加 `error_msg[:50]` 截断关键错误文案，导致每 125s 刷出一次「操作失败」异常诊断报告（本次 4 份报告中有 3 份半来自 `PopupWatcher`）。
- **目标读者**：Claude（按本方案实施代码修改、补齐单元测试与回归校验、更新 `docs/handoff/` 并重新打包交付）

---

## 第一部分：现象与精确时间线还原

用户选中 2 个任务，执行 `[1/2] Unit 3 · Overview / Country profile`（8 空填空题 `FILL_IN`）。前期登录、扫描 177 项任务、阅读节奏等待 82.6 秒、题目解析（`FillInStrategy`）均完全正常；一进入截图环节，ChromeDriver 立刻彻底卡死：

```text
16:01:41 使用策略: FillInStrategy
16:01:57 解析成功: FILL_IN（共 8 空）
16:01:57 材料已存在，跳过
          └─ 紧接着 page_flow.py:626 调用 _question_screenshot(normal_questions)
          └─ media.py:130 执行 Page.captureScreenshot(captureBeyondViewport=True) -> 挂死

16:03:59 [WARNING] 弹窗监控操作失败: HTTPConnectionPool(host='localhost', port=54049): Read timed out. (read timeout=120)
          └─ 异常报告 #1：PopupWatcher 后台线程在 16:01:59 发出的 execute_script 排在截图后面满 120s 超时

16:05:58 题目截图失败: HTTPConnectionPool(host='localhost', port=54049): Read timed
          └─ 异常报告 #2 第 1 条：
             16:01:58 -> 16:03:58（+120s）Page.captureScreenshot 首次超时
             16:03:58 -> 16:05:58（+120s）finally 块仍无条件调用 Emulation.clearDeviceMetricsOverride 再次超时
             总计精准耗时 241 秒，随后 _question_screenshot 吞掉异常返回 None

16:05:58 -> 16:06:01 【请求/返回】AI 接口（纯 HTTP，不走浏览器）2.7s 正常返回 8 个空答案
16:06:01 输入框数量: 8 / 空1: Kazakh, Russian
          └─ 进入 _fill_text_input_verified -> WebDriverHelper.simulate_typing -> ensure_focused
          └─ 主线程从此再无输出（卡死在空 1，未触发超时熔断）

16:06:04 [WARNING] 弹窗监控操作失败: ... Read timed out. (read timeout=120)   # 异常报告 #2 第 2 条（16:03:59 + 5s + 120s）
16:08:09 [WARNING] 弹窗监控操作失败: ... Read timed out. (read timeout=120)   # 异常报告 #3（+125s）
16:10:14 [WARNING] 弹窗监控操作失败: ... Read timed out. (read timeout=120)   # 异常报告 #4（+125s）
```

> **排除项确认**：
> - 非 AI / 网络故障：`16:05:58 -> 16:06:01` AI 请求耗时 2.7s 返回完整答案，模型接口检测 1.7s 正常。
> - 非页面结构变化：`FillInStrategy` 完整识别了 8 个输入框；故障点明确发生在 CDP 截图调用。

---

## 第二部分：根因分析（4 处叠加缺陷）

### 2.1 Windows 最小化窗口下 `Page.captureScreenshot` 永久阻塞合成器

- **相关代码**：
  - `unipus_helper/ucampus_bot.py`：`UCampusBot._start_browser`（第 272–274、346–347 行）启动后调用 `window_guard.minimize_on_launch(driver)` 将浏览器窗口保持最小化。
  - `unipus_helper/solver/media.py`：`MediaMixin._question_screenshot`（第 66–142 行）。
  - 同类风险点：`unipus_helper/solver/reading_context.py`（第 531 行 `images[0].screenshot_as_png`）。
- **机理**：
  - 尽管 `KEEPALIVE_BROWSER_ARGS` 配置了 `--disable-backgrounding-occluded-windows`、`--disable-renderer-backgrounding`、`--disable-features=CalculateNativeWinOcclusion,...`，并调用了 `Emulation.setFocusEmulationEnabled` 和 `Page.setWebLifecycleState`，但在 Windows 上当顶层窗口处于 **`SW_MINIMIZE`（Iconic，客户端区域 0×0）** 时，DWM / Chromium GPU 合成器仍不会为最小化窗口提交新的 SwapChain / BeginMainFrame 视觉帧。
  - 此时调用 `Emulation.setDeviceMetricsOverride` + `Page.captureScreenshot`（带 `captureBeyondViewport: True`）会无限等待 CopyOutputRequest 回帧，导致 ChromeDriver（单会话串行命令队列）彻底锁死；urllib3 客户端 120s 后单方面断开 HTTP 报 `ReadTimeoutError`，但 ChromeDriver 后端仍卡在该未完成命令上，**整个浏览器会话从此无法再响应任何命令**。
  - 历史单测中所有用例均 mock 掉了 `solver._question_screenshot`（如 `tests/test_task_safety.py:50`、`tests/test_publish_quiz.py:110`），因此此前未暴露该问题。

### 2.2 `_question_screenshot` 的 `finally` 二次阻塞与吞掉致命超时

- **相关代码**：`unipus_helper/solver/media.py`（第 84–142 行）。
- **缺陷**：
  1. `Page.captureScreenshot` 触发 120s `ReadTimeoutError` 后，第 138 行 `finally:` 仍无条件执行 `self.driver.execute_cdp_cmd('Emulation.clearDeviceMetricsOverride', {})`，在已经卡死的 ChromeDriver 上**硬生生再堵 120 秒**（合计 240 秒）。
  2. 第 140 行 `except Exception as exc:` 把 `ReadTimeoutError` 和普通截图失败一并吞掉并返回 `None`。此时 ChromeDriver 已经锁死，继续往下调 AI 接口和执行填答毫无意义，不仅浪费 AI 请求，还直接掉进 2.3 的长时假死陷阱。

### 2.3 `WebDriverHelper` 静默吞掉 `ReadTimeoutError` / 断连异常，致外层熔断失效

- **相关代码**：`unipus_helper/web_helper.py`（第 96–196 行）与 `unipus_helper/solver/task_flow.py`（第 96–110 行）。
- **缺陷**：
  - `TaskFlowMixin.process_selected_tabs`（`task_flow.py:96-110`）其实已经实现了 `_is_fatal_driver_error` 与 `_is_driver_timeout_error` 熔断（连续 2 次超时自动中止批量处理并提示「重启浏览器」）。
  - 但 `WebDriverHelper` 中的 `_scroll_into_view_instant`（`96-103`）、`_is_element_focused`（`106-110`）、`ensure_focused`（`113-139`）、`clear_input_verified`（`174-196`）和 `safe_click`（`232-258`）均使用宽泛的 `except Exception: pass / return False / continue`。
  - 以 `ensure_focused(retries=3)` 为例：每次循环最多执行 7 次 WebDriver 调用，3 轮下来可静默吞掉 **21 × 120s = 42 分钟**的 `ReadTimeoutError`，界面表现为完全卡死在「空1」不动。

### 2.4 `PopupWatcher` 并发抢占 `driver` + 超时无限刷屏 + 日志截断

- **相关代码**：`unipus_helper/ucampus_bot.py`（`PopupWatcher`，第 1298–1404 行）。
- **缺陷**：
  1. Selenium `RemoteWebDriver` 不是线程安全的；`PopupWatcher` 在守护线程中每 1.5s 直接调 `self.driver.execute_script(...)`，与主线程的截图/CDP/填答操作并发访问同一 session，既可能相互干扰，又会在主线程卡死时同步阻塞。
  2. `PopupWatcher._is_session_dead`（`1307-1326` 行）未处理 `ReadTimeoutError`，`run()`（`1342-1352` 行）捕获后只等 5 秒就立刻重试，结果每 `120s + 5s = 125s` 打印一次 `操作失败: ...`，在 UI 中连续触发 4 份高度重复的异常诊断报告。
  3. 第 1349 行 `print(f"操作失败: {error_msg[:50]}")` 恰好把关键信息 `Read timed out. (read timeout=120)` 截掉，只剩 `HTTPConnectionPool(host='localhost', port=54049):`，降低一线排查效率。

---

## 第三部分：详细修复方案

### 3.1 `unipus_helper/window_guard.py`：新增 `allow_capture(driver)` 静默临时还原上下文

当需要截图（CDP `Page.captureScreenshot` 或 `element.screenshot_as_png`）时，保证浏览器窗口在截图瞬间处于**非最小化状态**，同时延续 `4f853ca`「绝不弹到前台、绝不闪窗、绝不抢焦点」的用户体验约束：

1. 在 `window_guard.py` 中补充常量与 Win32 API 声明：
   - `SW_SHOWNOACTIVATE = 4`
   - `WS_EX_TRANSPARENT = 0x00000020`（防止全透明窗口短暂还原时拦截用户鼠标点击）
   - `HWND_BOTTOM = 1`、`SWP_NOMOVE = 0x0002`、`SWP_NOSIZE = 0x0001`、`SWP_NOACTIVATE = 0x0010`
   - `user32.SetWindowPos`（在 `_api()` 中配置 `argtypes`/`restype`）
2. 新增上下文管理器 `allow_capture(driver)`：
   - **非 Windows / 无窗口 / 窗口本就未最小化（`not any(user32.IsIconic(h) for h in windows)`）**：`active = False`，什么都不做直接放行（不打扰正在看浏览器的用户，也不干预已在后台非最小化的窗口）。
   - **存在最小化窗口（`IsIconic(hwnd)` 为真）**：
     - 记录前台窗口 `foreground`（若 `foreground in windows` 置 0）、各最小化窗口的 `rcNormalPosition`（若为离屏 rect 则用 `_on_screen_rect` 纠正）和原 `GWL_EXSTYLE`；
     - **先**设置 `WS_EX_LAYERED | WS_EX_TRANSPARENT` + `SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA)`（全透明 + 鼠标穿透）；
     - **再**用 `_set_placement(hwnd, SW_SHOWNOACTIVATE, rect)` 将窗口以正常尺寸在原位置静默脱离最小化状态（不激活、不抢焦点），并调用 `SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)` 压到 Z 序最底层，确保彻底处于其他窗口背后且用户不可见、点不到；
     - 短暂等待（例如 `0.05s`）让 Windows 完成状态切换。
   - **`__exit__` 恢复**：
     - 对所有本次临时还原的窗口，若未变成前台窗口，用 `_set_placement(hwnd, SW_SHOWMINNOACTIVE, rect)` 重新最小化；若意外抢了焦点，用 `SW_MINIMIZE` 并在必要时归还 `foreground`；
     - 恢复原 `GWL_EXSTYLE`（去掉 `WS_EX_LAYERED | WS_EX_TRANSPARENT`）。
     - 整个 `__enter__`/`__exit__` 外层兜底 `try/except`，Windows API 异常时仅 `logger.debug` 不影响主流程。

> **实现注意**：
> - `SW_SHOWNOACTIVATE` 一定要在 `_make_transparent` **之后**调用，避免桌面闪烁。
> - 不要把还原位置设到 `OFFSCREEN = -32000` 再截图，因为部分 Chrome 版本仍可能将完全离屏的窗口视作不可见/不合成帧；使用正常的 `on_screen` rect + 全透明 + 鼠标穿透 + `HWND_BOTTOM` 是兼顾「合成器正常出帧」与「用户完全无感」的最稳方案。
> - 打包后建议用无头/真实最小化 Chrome 跑一次最小复现脚本验证 `Page.captureScreenshot` 耗时在 1 秒内返回有效非空 PNG。

### 3.2 `unipus_helper/web_helper.py`：提取公共超时/断连判定，停止静默吞异常

1. 在 `web_helper.py` 新增公共静态判定函数（零循环依赖，供 `web_helper.py`、`media.py`、`ucampus_bot.py`、`solver.py` 复用或对齐）：
   - `is_driver_timeout_error(exc: BaseException) -> bool`：判定 `TimeoutException`（含 `receiving message from renderer` / `script timeout`）、`ReadTimeoutError` / `TimeoutError`、`read timed out`。
   - `is_fatal_driver_error(exc: BaseException) -> bool`：判定 `InvalidSessionIdException`、`ConnectionRefusedError`、`ConnectionResetError` 及 `invalid session id` / `disconnected` / `not connected to devtools` / `chrome not reachable` / `unable to connect` / `connection refused` / `session deleted` 等；另含 `NoSuchWindowException` / `no such window` / `target window already closed` / `web view not found`。
   - `is_driver_unrecoverable_error(exc: BaseException) -> bool`：上述两者之并集。
2. 改造 `WebDriverHelper` 中的吞异常点（保留普通 DOM 异常如 `ElementClickInterceptedException` / `StaleElementReferenceException` / `JavascriptException` 的原有降级逻辑，**只对 `is_driver_unrecoverable_error(exc)` 立即 `raise`**）：
   - `_scroll_into_view_instant`（`96-103`）
   - `_is_element_focused`（`106-110`）
   - `ensure_focused`（`113-139`）：`element.click()`、`ActionChains(...).click().perform()`、`driver.execute_script(...)`
   - `clear_input_verified`（`174-196`）：`element.clear()`、`get_attribute`、`send_keys`、`set_value_via_js`
   - `safe_click`（`232-258`）：内层 `element.click()` 失败转 JS 点击时、外层重试 `except Exception as e:` 均须在遇到 `is_driver_unrecoverable_error` 时立即上抛，不再白等重试。
3. 同步检查 `AnswerExecutor._fill_text_input_verified`（`unipus_helper/answer_executor.py:1314-1376`）和 `_input_value_matches`（`1379-1387`）：
   - 在降级分支的 `except Exception:` 中同样透传 `is_driver_unrecoverable_error(exc)`，避免第 1 空后继续逐空卡 120s。

### 3.3 `unipus_helper/solver/media.py` & `reading_context.py`：加固截图流程与避免 `finally` 二次阻塞

1. **`MediaMixin._question_screenshot`（`unipus_helper/solver/media.py:66-142`）**：
   - 使用 `with window_guard.allow_capture(self.driver):` 包裹整个 CDP 截图操作；若存在 `PopupWatcher` 暂停钩子（见 3.4），同时暂停 `PopupWatcher` 避免截图期间并发 `execute_script` 干扰。
   - **杜绝 `finally` 二次卡满 120s**：
     - 增加标记 `skip_clear = False`（或在捕获到 `is_driver_unrecoverable_error(exc)` 时置 `skip_clear = True`）；
     - 在 `finally:` 中仅当 `not skip_clear` 时才调用 `self.driver.execute_cdp_cmd('Emulation.clearDeviceMetricsOverride', {})`，且对 `clearDeviceMetricsOverride` 自身加独立 `try/except`，不覆盖主异常。
   - **区分可容错异常与致命超时/断连**：
     - 若捕获的异常满足 `is_driver_unrecoverable_error(exc)`：打印简洁清晰的错误提示（如 `题目截图超时/浏览器无响应，中止本次作答: ...`），**直接 `raise`**，让 `TaskFlowMixin` 立即进入超时熔断（避免浪费 AI 请求和在填答阶段继续假死）。
     - 普通截图失败（如元素不可见、截图区域异常、`JavascriptException`）仍维持原有行为：打印提示并返回 `None`，回落纯文本 AI 作答。
   - **给 CDP `Page.captureScreenshot` 缩短单次等待风险（可选增强）**：
     - 如果 `driver.command_executor` 支持读取/临时调整 timeout（Selenium 4 `driver.command_executor.set_timeout(...)` / `_client_config.timeout`），可在 `Page.captureScreenshot` 前将超时临时收紧（例如 25–30s），结束后恢复原值（默认 120s），即使极端环境再次卡帧也不至于卡满 2 分钟。实现时须做 `hasattr` 兼容，避免 mock driver 在单测中报错。
2. **`ReadingContextMixin._speaking_script_for`（`unipus_helper/solver/reading_context.py:531`）**：
   - 用 `with window_guard.allow_capture(self.driver):` 包裹 `images[0].screenshot_as_png`，同样在遇到 `is_driver_unrecoverable_error(exc)` 时上抛而非静默返回空字符串。

### 3.4 `unipus_helper/ucampus_bot.py`：收敛 `PopupWatcher` 并发与超时刷屏

1. **避免与截图/关键 CDP 操作并发冲突**：
   - 给 `PopupWatcher` 增加轻量暂停机制（例如 `_pause_depth` + `threading.Condition` / `Event`，提供 `paused()` 上下文管理器），并将活跃的 watcher（或回调）挂载到 `driver._unipus_popup_watcher`（或通过 `window_guard` / `solver` 访问），在 `_question_screenshot` 执行期间暂停弹窗轮询，退出后恢复。
   - 保持无 watcher（如单测传入 `MagicMock()` driver）时完全空操作。
2. **修复 `PopupWatcher.run` 超时无限刷屏与截断**：
   - 使用 `is_driver_timeout_error(e)` 识别 `ReadTimeoutError` / renderer timeout：
     - 维护 `consecutive_timeouts` 计数（每次 `_click_known_buttons()` 成功时清零）；
     - 第 1 次超时：仅记 `logger.warning("弹窗监控响应超时，暂停轮询等待浏览器恢复: ...")`（不再 `print("操作失败: ...")` 触发误导性异常诊断报告，因为主线程会负责处理并上报），等待退避（例如 `15.0s`）；
     - 连续 ≥ 2 次超时：记录一次 `logger.warning("弹窗监控连续响应超时，已自动停止，请重启浏览器")` 并退出循环（或进入 60s 静默退避且不再重复打印错误），彻底杜绝 125s 刷出一堆重复诊断报告。
   - 普通未知异常打印时将 `error_msg[:50]` 放宽至 `error_msg[:120]`（或保留异常类名 `f"{type(e).__name__}: {error_msg[:100]}"`），不再截断关键的 `Read timed out`。
   - **保留** `_click_known_buttons()` 的 JS 逻辑不变，确保既有 SSO/防误点退出弹窗单测原样通过。

---

## 第四部分：单测避坑清单与新增测试用例

### 4.1 现有单测兼容约束（务必保持全绿）

1. **`tests/test_window_guard.py`**：
   - `FakeUser32` 只模拟了 `GetForegroundWindow`、`IsIconic`、`IsWindow`、`SetForegroundWindow`。新增 `allow_capture` 的单测若复用 `FakeUser32` 或新建 fake，请不要破坏现有 `KeepInBackgroundTests` 的 6 个测试对 `_api()`、`_set_placement`、`_make_transparent`、`_restore_style` 的断言。
2. **`tests/test_issue75_fixes.py`（第 24–105 行）**：
   - `test_ensure_focused_uses_instant_scroll_and_js_fallback` 固定了 `driver.execute_script.side_effect = [None, False, False, None, True]`；
   - `test_simulate_typing_uses_fast_js_for_long_text_and_keys_for_short_text` 固定了 `driver.execute_script.side_effect = [None, True, True, None]`；
   - **约束**：不要在 `ensure_focused` / `simulate_typing` 正常路径里增加额外的 `driver.execute_script` 调用，只在 `except Exception` 分支增加 `if is_driver_unrecoverable_error(exc): raise`。
3. **`tests/test_sso_relogin.py`（第 418–426 行）**：
   - `test_popup_watcher_script_blocks_sso_and_logout_confirm_modals` 检查 `PopupWatcher(driver)._click_known_buttons()` 传入 `driver.execute_script` 的脚本内容（包含 `sso.unipus.cn`、`uai.unipus.cn`、`退出|登出|注销|重新登录`，且不含 `'mouseover','mousedown','mouseup','click'`）。不要改动 `_click_known_buttons` 的脚本语义。
4. **`tests/test_study_pacing.py`（第 64–95 行）**：
   - patch 了 `UnipusAI_Helper.WebDriverHelper.ensure_focused` 与 `clear_input_verified`。保持类方法名、签名与 `UnipusAI_Helper` 转发导出不变。
5. **模块边界（`docs/handoff/README.md`）**：
   - 子模块不得 `import UnipusAI_Helper`；patch target 按调用方所在的 mixin/子模块书写。

### 4.2 建议新增的单元测试与回归夹具

1. **`tests/test_window_guard.py`（新增 `AllowCaptureTests`）**：
   - 窗口未最小化（无论是否前台）时，`allow_capture` 不做任何 Win32 样式/位置修改（`active == False`）；
   - 窗口最小化时，`allow_capture` **先**设透明+鼠标穿透（`WS_EX_LAYERED | WS_EX_TRANSPARENT`），**再**以 `SW_SHOWNOACTIVATE` 和屏幕内 rect 还原并置底（`HWND_BOTTOM` + `SWP_NOACTIVATE`），退出后以 `SW_SHOWMINNOACTIVE` 重新最小化并还原样式，且不调用 `SetForegroundWindow` 抢焦点；
   - 若窗口在截图期间意外被激活，退出时使用 `SW_MINIMIZE` 并将焦点归还给原前台窗口；
   - 非 Windows / `_api() is None` 时安全空操作。
2. **`tests/test_screenshot_and_timeout.py`（新建，或并入合适测试文件）**：
   - `_question_screenshot` 在最小化场景下会通过 `window_guard.allow_capture` 包裹执行，并在存在 `PopupWatcher` 时暂停轮询；
   - **核心回归（防 240s 二次挂起）**：模拟 `Page.captureScreenshot` 抛出 `urllib3.exceptions.ReadTimeoutError`（或含 `Read timed out` 的异常），断言：
     1. `Emulation.clearDeviceMetricsOverride` **不会被调用**；
     2. 异常被**直接上抛**（而非吞掉返回 `None`）；
   - 普通非致命异常（如 `JavascriptException` / 元素尺寸过小）时，仍会执行 `Emulation.clearDeviceMetricsOverride` 并返回 `None` 容错；
   - **核心回归（防填答阶段静默假死 40 分钟）**：`WebDriverHelper.ensure_focused`、`clear_input_verified`、`simulate_typing`、`safe_click` 以及 `AnswerExecutor._fill_text_input_verified` 遇到 `ReadTimeoutError` 或 `InvalidSessionIdException` 时**立即上抛**，且调用次数为 1（不进入多轮重试）；而遇到普通 `ElementClickInterceptedException` 时仍按原逻辑降级成功；
   - **核心回归（防 `PopupWatcher` 每 125s 刷出重复报告）**：`PopupWatcher.run()` 遇到 `ReadTimeoutError` 时不打印截断的 `操作失败:`，连续 2 次超时后自动退出循环不再刷屏；普通异常恢复后 `consecutive_timeouts` 归零。
3. **（可选真机/最小化 Chrome 实测）**：
   - 启动带 `--window-position=-32000,-32000` 并 `minimize_on_launch` 的真实 Chrome（非 headless）打开本地静态测试页，验证在 `window_guard.allow_capture` 下调用 `Emulation.setDeviceMetricsOverride` + `Page.captureScreenshot(captureBeyondViewport=True)` 能在 3 秒内返回有效 PNG 字节且前台窗口焦点不变。

---

## 第五部分：验证与交付清单

1. 全量单元测试（设置 `UNIPUS_TEST_CHROMEDRIVER` 一并跑通无头 Chrome DOM 夹具）：
   ```powershell
   $env:UNIPUS_TEST_CHROMEDRIVER="D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe"
   .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
   ```
2. 重新打包 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe`：
   - 确认没有进程占用 `dist\UnipusAI-Helper-Redo-FastStartup`；
   - 备份并保留其中的 `config.json` 与 `logs\`；
   - 使用 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup`（或 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`）构建，并以 `QT_QPA_PLATFORM=offscreen` 运行 `--smoke-test` 验证退出码 `0`。
3. 按 `AGENTS.md` / `docs/handoff/README.md` 要求，完成后新增 `docs/handoff/2026-12-11_<主题>.md` 工作记录，并同步更新 `docs/handoff/README.md` 的状态快照与工作记录索引。
4. 保持工作区既有未跟踪本地文件（`_debug/`、`headless_*.py`、`submit_probe.py`、`启动U校园助手.bat` 等）完好，不误删、不误提交。
