# 2026-12-14 下拉选择填空 0 分交白卷 + 提交确认弹窗死循环

- **日期**：2026-12-14
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `450ca6a`
- **工作区状态**：代码已提交并推送 `93faef4`；已重打 exe 并通过 `--smoke-test`
- **记录人**：Claude
- **方案来源**：用户提供的 `docs/plans/2026-12-14_dropdown-zero-score-and-submit-loop-fix.md`（未纳入提交）

## 1. 背景与问题

`[必修] Unit 2 · Career skills / Skill sharpening · Exercise`（旧版播放器 3 空 `.scoop-select-wrapper` 下拉选择填空）AI 答案完全正确，但 3 个空都没选上就被提交，平台记 0 分（该单元只记第一次作答）。日志 `dist/.../logs/ucampus_2026-12-14_12-56-00.log`（已备份到 `logs/dist-backup/FastStartup-logs-20261214-dropdown/logs/`）第 1216–1354 行：

- 7 次打开菜单全部「下拉菜单未出现 / 可见菜单 0 个」，每次约 9 秒；
- 每空最后都打印 `JS强制设置结果: react_onChange_triggered` 并被判成功 → 「本页成功填写 1/1 题」→ 提交；
- 提交后 26.4 秒报「等待提交确认超时」，诊断里提交按钮已变成「继续学习」、确认弹窗「确定提交吗？」仍可见、`xhr(req=7)`。

## 2. 根因与设计决策

**已确认（代码事实）**

1. `AnswerExecutor._force_select_by_js` 的脚本先把 `.user-answer-text` 改写成答案、加 `selected` 类，再调用 Fiber 上随便找到的 `onChange(value)`；Python 侧 0.3 秒后回读的正是脚本自己写进去的文字，所以 React 根本没选上也返回 `True`。12-10 版本还会派发 mousedown/click 触发重渲染把假文字刷回去，`2e911ea` 去掉这些事件后假成功就漏了出来。
2. `VISIBLE_DROPDOWN_MENUS_JS` 把 `opacity === '0'` 的节点一律当成隐藏；无头 Chrome 实测：`opacity: 0` 的已展开菜单 `is_displayed()` 也为 `False`，旧代码两道检查都会漏掉它。
3. `DropdownSelectStrategy.parse` 读 `div[style*="visibility: hidden"] i` 用的是 `.text`，Selenium 对 `visibility: hidden` 元素恒返回空串，于是又白点一次菜单「偷看」选项。
4. `_wait_for_submit_complete` 只要 `_handle_confirm_dialog()` 返回 `True` 就 `continue`，永远到不了「提交按钮已消失」检查；`_handle_confirm_dialog` 对同一个关不掉的确认弹窗每秒点一次「确定」（`req=7` 的来源）。

**推断（未在真实页面上验证）**：菜单打不开、确认弹窗关不掉，最可能是浏览器处于最小化态（同进程 8 分钟前写作题「输入框为空」可佐证）：合成器不出帧，AntD 进场动画停在首帧 `opacity: 0`，退场动画走不完。也可能是旧版页面菜单容器不是 `.ant-dropdown`，或是悬停触发。本次几种情况都做了兼容，并加了 DOM 现场快照，下次失败时可以直接看出是哪种。

**设计决策**

- 兜底只认「React 自己重渲染出目标文字」，脚本绝不改显示文本或选中样式；整题返回成功前再逐空回读一次，任意一空显示「点击选择」或不含目标选项就拒绝提交。读不到展示节点（MagicMock）时不拦截，逐空校验已覆盖。
- 菜单打不开时 `last_dropdown_open_failed = True`，页面流程不再重新请求 AI（换答案解决不了 DOM 问题），本页不提交、任务保留未完成。
- 下拉作答整段包在 `window_guard.allow_interaction`（与 `allow_capture` 同一套静默还原：全透明、鼠标穿透、置底、不抢焦点）里，窗口没最小化时什么都不做。
- 菜单检测：不再看 opacity，改为排除 `*-leave` / `*-leave-active` 退场中的节点；新增 `.ant-dropdown` 本身、裸 `.ant-dropdown-menu`、Popover、`[role="menu"]`，宽容器必须含选项；都没命中时从可见的 `.ant-dropdown-menu-item / .ant-select-item-option / [role="option"]` 反向回溯容器（不认 `li[class*="option"]`，避免把选择题选项当菜单）。嵌套时取最内层（原来取最外层；新增 `.ant-dropdown` 后必须取内层才能拿到 `.ant-dropdown-menu`）。
- 打开方式新增 JS 悬停（over 冒泡 + enter 逐层），JS 点击补 pointer 事件；每换一种方式前先查一次菜单是否已出现，避免把动画慢、刚展开的菜单再点关。
- 提交确认：同一弹窗第一次命中仍先处理弹窗（保留原测试约束），再次命中就不再跳过完成检查；同一确认按钮 3 秒内不重复点击，返回 `confirm_pending`；退场中或透明的弹窗视为已关闭；成功提示弹窗（按整个弹窗文字判断）返回 `success_dialog` 直接确认完成；`submitSucceeded` 只有在页面同时出现「继续学习/作答详情」时才算完成，不单凭接口。

## 3. 改动清单与核心符号

- `unipus_helper/page_scripts.py`：`VISIBLE_DROPDOWN_MENU_SELECTOR` 扩充；新增 `DROPDOWN_STRICT_OPTION_SELECTOR`、`DROPDOWN_INNER_TRIGGER_SELECTOR`、`OPACITY_ONLY_HIDDEN_JS`、`DISPATCH_HOVER_JS`、`DROPDOWN_DIAGNOSE_JS`、`_rescue_transparent`、`_resolve_dropdown_trigger`；重写 `VISIBLE_DROPDOWN_MENUS_JS`（参数改为菜单/选项/明确选项三个选择器）；`DISPATCH_CLICK_JS` 补 pointer 事件；`_find_visible_dropdown_menus`、`_visible_dropdown_options(menu, driver=None)` 找回仅透明的元素；`_wait_new_dropdown_menu` 的超时改为调用时读取模块常量（测试可 patch）；`_open_dropdown_for_trigger` 加悬停 opener 与换方式前复查。
- `unipus_helper/answer_executor.py`：`last_dropdown_open_failed`（`__init__`/`execute`/`_fill_dropdown_select` 复位）；`_dropdown_display_state`；`_verify_dropdown_blanks`；`_fill_dropdown_select` 拆出 `_fill_dropdown_blanks` 并包 `window_guard.allow_interaction`；触发器统一用 `_resolve_dropdown_trigger`；`_log_dropdown_failure` 追加「诊断 DOM: …」；`_force_select_by_js` 删掉改写显示文本/样式的脚本，结果不是 `react_onChange_triggered` 直接返回 `False`，回读不是目标选项时打印「JS兜底后页面仍显示 …，未真正选上」。
- `unipus_helper/window_guard.py`：新增 `allow_interaction(allow_capture)`。
- `unipus_helper/parser_strategies.py`：`DropdownSelectStrategy.parse` 读隐藏 `<i>` 的 `textContent`；`_peek_dropdown_options(driver, wrapper)` 用 `_resolve_dropdown_trigger` 并传 `driver` 给选项检测。
- `unipus_helper/solver/page_flow.py`：`last_dropdown_open_failed is True` 时记「下拉菜单打不开，未能选上答案。」且不进 `_repair_questions`；`_handle_confirm_dialog` 脚本加退场/透明过滤、`success_dialog`、`confirm_pending` 冷却（`__unipusConfirmClickedAt`），`confirm_pending` 不再等 1 秒。
- `unipus_helper/solver/submit_wait.py`：`_wait_for_submit_complete` 增加 `same_dialog_hits`、`success_dialog`/`confirm_pending` 分支和「接口成功 + 结果页」判定。
- `UnipusAI_Helper.py`：转发导入补 `DISPATCH_HOVER_JS`、`_resolve_dropdown_trigger`。
- `docs/CODEBASE_GUIDE.md`：`page_scripts.py` 条目补下拉相关符号。
- 测试：`tests/test_dropdown_select.py` 新增 12 项（离线 5：不伪造显示文本、只找回透明菜单、最终回读拦截、打不开菜单标记、包在窗口保护里；无头 Chrome 7：Fiber 无效 onChange 判失败/有效判成功、菜单永远打不开整题失败且打印 DOM 快照、`opacity: 0` 菜单照常解析和选中、退场中菜单视为关闭、`parse()` 读隐藏选项不点菜单、非 `.ant-dropdown` 外壳两种结构、悬停触发）；`tests/test_task_safety.py` 新增 9 项（页面流程不重问 AI 不提交、确认弹窗卡住第 2 次命中即完成、`confirm_pending`、`success_dialog`、接口成功需结果页、`confirm_pending` 不等待；无头 Chrome 3 项跑真实弹窗脚本：冷却不连点、退场/透明弹窗忽略、成功弹窗点「我知道了」）。

## 4. 验证与测试结果

- 设置 `UNIPUS_TEST_CHROMEDRIVER` 后 `PYTHONPATH=tests .venv\Scripts\python.exe -m unittest tests.test_dropdown_select tests.test_task_safety tests.test_text_write_fallback`：105 项通过。
- 全量 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`（已设 `UNIPUS_TEST_CHROMEDRIVER`）：580 项通过（原 559 + 新增 21），无跳过。
- 无头 Chrome 探针：`opacity: 0` 的已展开菜单 `is_displayed()` 为 `False`、经新逻辑找回后能读出 3 个选项，原生点击透明选项可选中。
- 重打 exe：先把发布目录 `logs\` 与 `config.json` 备份到 `logs\dist-backup\FastStartup-logs-20261214-dropdown\`，运行 `build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`（构建日志 `logs\build-20261214-dropdown.log`，脚本内 EXE 自检通过）；`config.json` 与备份逐字节一致，`logs\` 已恢复；`QT_QPA_PLATFORM=offscreen` 下 `--smoke-test` 退出码 0、stderr 为空；读 `build\UnipusAI-Helper\PYZ-00.pyz` 确认 `page_scripts`、`answer_executor`、`parser_strategies`、`solver.submit_wait`、`solver.page_flow`、`window_guard` 均含本次新增符号。
- **未运行**：真实账号实测（见第 5 节）；真实最小化窗口下的下拉交互（`allow_interaction` 沿用 `allow_capture` 已在 12-11 真机探针验证过的还原方式，但没有专门对下拉做真机验证）。

## 5. 后续注意事项与待办

- 真机实测找另一单元未作答的 `Skill sharpening / Exercise` 下拉题：理想日志是直接「验证成功，显示文本: …」；若仍「下拉菜单未出现」，看新的「诊断 DOM: wrapper=… trigger=…；下拉相关节点 N 个（非 hidden M 个）；样本: …」判断真实结构，此时应看到「下拉菜单打不开，本题未选上，不会提交」与「本页成功填写 0/1 题」，绝不应再提交。
- `_force_select_by_js` 仍是「调用 Fiber 上第一个 `onChange`」，在这类页面上大概率无效，现在只是不会再假成功；若要真正可用，需要先拿到真实页面的 Fiber 结构（菜单项 `onClick({key})` 之类）。
- 菜单选择器放宽后，若某页面常驻可见的 `[role="menu"]` 且含 `[role="option"]` 之类选项，`_dismiss_open_dropdowns` 会每次多花约 0.6 秒尝试关闭它；实测遇到再收窄。
- 这次 Skill sharpening 已记 0 分，平台只记第一次作答，无法通过程序补救。
