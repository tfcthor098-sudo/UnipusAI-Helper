# 2026-12-17 MCP Server 一期 1b：按 ref 点击/填写/滚动按键与作业提交护栏

- 方案：[docs/plans/2026-12-17_mcp-server-integration.md](../plans/2026-12-17_mcp-server-integration.md) §4 D 组、§6.7；实施说明：[2026-12-17_02_mcp-1b-1c-next-steps.md](2026-12-17_02_mcp-1b-1c-next-steps.md) 第 3 节。
- 范围：只做 1b（新增 3 个工具，共 17 个）；1c（任务托管、外部作答桥、Prompts、`docs/MCP_GUIDE.md`）未开始，仍按 02 记录第 4 节实施。

## 1. 背景

1a 只有截图与快照，外部模型「看得到、点不了」。1b 让它按 `snapshot_interactive` / `screenshot_page(annotate=True)` 给出的 ref 操作页面，同时把「我的作业」只能由用户手动提交这条硬规则落到每个交互入口：作业作答页的提交按钮、确认提交弹窗、Enter/Space 都要拦住，且不能被「按钮文字带空格」「点外层容器」等方式绕过。

## 2. 设计决策

- **ref 校验先于浏览器**：`parse_ref()` 只接受 `^e(\d+)_(\d+)$`，epoch 不是最近一次快照返回 `stale_ref`；格式不对返回 `bad_ref`（正则同时保证拼进 CSS 选择器的 ref 不含引号）。页面上找不到对应属性（已重渲染）也返回 `stale_ref`。
- **frame="auto" 找不到时回退顶层**：`ref_scope()` 先在 iPublish iframe 里找，找不到再到顶层找，兼容「用 `frame="top"` 快照、默认参数点击」的调用。
- **护栏信息在浏览器里采集，判定是纯函数**：`GUARD_INFO_JS` 采集元素本身、最近的按钮祖先（`button / [role=button] / a / div.ok / div.cancel / .btn-wrap > *`）的文字、`aria-label`、`title`、class、id，以及所在可见弹窗（选择器与 `homework._VISIBLE_DIALOG_JS` 一致）的正文；`guards.check_click_allowed(info)` 判定。顶层地址在进入 iframe 前取 `driver.current_url`。
- **比实施说明多补的两处拦截**（都有单测）：
  1. **中心点命中**：WebDriver 原生点击落在元素可见区域中心。若外部模型点一个大容器（如可聚焦的底栏，文字是「已答 3/5 题 提 交」），中心恰好压在「提 交」按钮上，就会真的提交。`GUARD_INFO_JS` 先 `scrollIntoView`，再用 `elementFromPoint` 取中心点的子元素一起交给护栏。反证已确认：去掉这一步时，夹具里的提交按钮 `onclick` 真的被触发。
  2. **弹窗判定放宽**：`homework.classify_dialog` 对「还有 2 道题没有作答，确定提交吗？」返回 `unanswered` 而非 `confirm`，但其中的「确定」同样会提交。所以 `confirm` / `unanswered`，以及其他（非 `success` / `blocked`）正文含「提交 / 交卷」的弹窗，其确定类按钮（`div.ok` 或文字「确定 / 确认 / 确认提交 / 确定提交 / 提交 / 继续提交」）一律拒绝；「提交成功」提示里的「确定」放行。
- **全局危险按钮**：文字/`aria-label`/`title` 含「退出登录 / 注销 / 删除账号 / 解绑 / 登出」，或去空白后恰好是「退出 / 退出账号」，或 class/id 含 `logout` / `signout` → `blocked_dangerous_action`。「退出」只做整词匹配，避免误拦「退出全屏」。
- **文字一律去全部空白再比较**（`guards.squash`）：平台按钮是「提 交」「确 定」「取 消」。
- **按键**：`guards.check_key_allowed(url, key)` 返回规范键名（接受 `enter` / `esc` / `down` / `Page_Down` / `' '` 等别名）；作业作答页只放行 `Escape`、`Tab`、方向键（Enter/Space 会激活已聚焦的提交按钮，PageUp/Down、Home/End 也不放）。键名不认识时在碰浏览器前就返回 `bad_key`。
- **点击**：在 `window_guard.allow_interaction` 内先 `element.click()`，失败（被遮挡、不可交互）再 JS 派发 `mouseover/mousedown/mouseup/click`；点击后等 0.6 秒回读。新窗口出现时自动切过去。返回 `changed` 列表（`checked` / `selected` / `url` / `new_window` / `new_dialog` / `element_replaced`），`expect_change=True` 且列表为空时附 `warning`。
- **填写**：只接受 `textarea`、`contenteditable` 和文本类 `input`（`'' / text / search / number / tel / url / email`），单选/复选/密码/禁用/只读返回 `not_fillable`。原型上的原生 value setter + `input`/`change`（`bubbles`）；回读不一致时回退 `clear()` + `send_keys`，`input` 里的换行换成空格，`textarea` 含换行时不回退（`send_keys` 的换行就是 Enter），**任何路径都不发送 Enter**。单次最多 5000 字。
- **滚动**：窗口本身滚不动时自动找视口内面积最大的 `overflow-y: auto|scroll` 容器（U 校园不少页面在内层 div 里滚动），返回 `target`、`scroll_y`、`scroll_height`、`view_height`、`percent`。
- **`server.py` 拆分注册**：`create_server()` 只剩建 server 与循环调用 `_register_session_tools / _register_catalog_tools / _register_job_tools / _register_vision_tools / _register_action_tools`；`TOOL_NAMES = TOOL_NAMES_1A + TOOL_NAMES_1B`（1c 继续累加）。

## 3. 改动文件与核心符号

- 新增 `unipus_helper/mcp/dom_actions.py`（360 行，最长函数 `click_ref` 38 行）：`click_ref()`、`fill_ref()`、`scroll_and_key()`、`parse_ref()`、`ref_scope()`、`_click_in_scope()`、`_do_click()`、`_fill_with_keys()`、`_press()`；`GUARD_INFO_JS`、`STATE_JS`、`DISPATCH_CLICK_JS`、`FIELD_INFO_JS`、`FILL_JS`、`SCROLL_JS`、`ACTIVE_ELEMENT_JS`、`DIALOG_SELECTOR`。
- `unipus_helper/mcp/guards.py`：新增 `squash()`、`check_click_allowed()`、`_dialog_wants_submit()`（函数内导入 `homework.classify_dialog`，只读引用，未改 `homework.py`）、`normalize_key()`、`check_key_allowed()`；常量 `HOMEWORK_SUBMIT`、`DIALOG_CONFIRM_TEXTS`、`DANGEROUS_*`、`KEY_ALIASES`、`HOMEWORK_KEYS`。
- `unipus_helper/mcp/dom_snapshot.py`：`_check_frame` 改名公开为 `check_frame`（`dom_actions` 复用），行为不变。
- `unipus_helper/mcp/server.py`：按组拆分注册函数；新增 `TOOL_NAMES_1B`、`TOOL_NAMES`；`INSTRUCTIONS` 补交互工具与作业拦截说明；3 个新工具标注 `OPERATES`。
- 测试：
  - `tests/test_mcp_guards_and_stdio.py`：新增 `ClickGuardTests`（6 项）、`KeyGuardTests`（2 项）。
  - `tests/test_mcp_dom_headless.py`：抽出无头 Chrome 公共夹具 `ChromeFixture`；新增离线 `test_ref_format_and_epoch_checked_before_browser` 与 `DomActionBrowserTests`（9 项无头 Chrome）：label 点击回读 `checked`、无变化时 `warning`、React 受控输入/追加/多行/contenteditable、拒填单选与密码、ref 过期两种情形、iPublish iframe 内点击、`GUARD_INFO_JS` 采集 + 护栏判定、`click_ref` 在（替换 `is_homework_answer_page` 后的）作业页上点「提 交」「确 定」底栏全被拒且 `onclick` 从未触发、Enter 被拒、「取 消」放行、内层容器滚动与 Tab 焦点。
  - `tests/test_mcp_server_protocol.py`：工具总数 17、`TOOL_NAMES` 对齐；结构化错误补 `stale_ref` / `bad_ref` / `bad_key`。
- 方案 §2 的 1b 行标「已实施」。

## 4. 实际运行的验证

- MCP 相关 4 个测试文件（设置 `UNIPUS_TEST_CHROMEDRIVER`）全部通过；本次新增 18 项（离线 9、无头 Chrome 9；协议测试扩充的是原有用例）。
- 反证 3 项均按预期失败：
  1. `squash()` 改成只 `strip()`：`ClickGuardTests` 5 项失败（「提 交」「交 卷」「确 定」等被放行）。
  2. `FILL_JS` 改成 `el.value = value`：`test_fill_react_controlled_input` 失败（`window.reactState` 为 `None`，框架收不到变化）。
  3. 去掉 `GUARD_INFO_JS` 的中心点命中检查：3 处失败，其中 `click_ref` 点底栏时夹具的提交按钮 `onclick` 真的被触发。
- 全量单测：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（设置 `UNIPUS_TEST_CHROMEDRIVER`）**982 项通过**（原 964 + 新增 18，含 `test_code_size_budget.py`；新文件最长 360 行、`server.py` 244 行，最长函数 38 行）。
- 已重打 FastStartup exe（MCP 不进打包版，桌面端代码本次无改动）。
- 冷启动导入检查（`ColdImportTests`）通过：`dom_actions` 顶层只导入 `mcp` 包内模块，selenium / `window_guard` / `web_helper` 都在函数内导入。

## 5. 未验证项与用户实测方法

**真实账号上未运行**（1a 也还没跑过）。依赖与客户端配置同 [1a 记录第 5 节](2026-12-17_01_mcp-server-1a.md)，先关闭桌面端。

1. 非计分练习页作答：`snapshot_interactive` → 对选项 `click_ref(ref, expect_change=true)`，看返回 `checked: true` 且 `changed` 含 `checked`；对填空 `fill_ref(ref, "...")`，看 `matched: true`，再 `screenshot_page` 确认页面上真的显示了答案（React 受控输入是否同步，是本次最需要真机确认的点）。
2. 作业作答页（`page_kind` 为 `homework`）：
   - 对「提 交」按钮 `click_ref` → 应返回 `blocked_by_homework_guard`；
   - 用户手动点一次「提交」让确认弹窗出现，再 `snapshot_interactive`，对弹窗里的「确 定」`click_ref` → 应被拒；「取 消」放行。注意：平台的 `div.ok` 没有 role/tabindex，快照里可能根本没有它的 ref，这也是预期内的；
   - `scroll_and_key(action="press_key", key="Enter")` → 应被拒；`key="Escape"` 放行。
3. 新版播放器（iPublish）页：默认 `frame="auto"` 时 `click_ref` 返回 `frame: "publish"`；选项点完后用 `screenshot_page` 看是否选中。
4. 滚动：在课程目录页 `scroll_and_key(action="scroll_down")`，看返回的 `target`（`window` 或某个内层容器）与 `percent` 是否随之变化。
5. 有问题时把工具返回 JSON、`screenshot_page` 图和 `logs\mcp_*.log` 发回。
