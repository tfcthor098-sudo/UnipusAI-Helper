# 修复方案：下拉选择填空 0 分交白卷（`_force_select_by_js` 假成功 + 下拉菜单打不开/检不出）与提交确认弹窗死循环（`req=7`）

- **日期**：2026-12-14
- **基线状态**：`feat/fast-startup-and-study-features` @ `d78faf3`（注意：工作区仅有 `GEMINI.md` 未提交修改及若干未跟踪调试文件，请勿覆盖或清理）
- **关联运行日志**：`dist/UnipusAI-Helper-Redo-FastStartup/logs/ucampus_2026-12-14_12-56-00.log`（第 1215–1425 行；对比历史同任务日志 `logs/dist-backup/20261210_164412/logs/ucampus_2026-12-10_15-57-10.log` 第 553–702 行）
- **复现任务**：`[必修] · Unit 2 · Career skills / Skill sharpening · Exercise · 未开始 · 计分`（旧版播放器 `_explorationpc_default` 下的 3 空 `.scoop-select-wrapper` 下拉选择填空题）
- **目标读者**：Claude（按本方案实施代码修改、补齐离线单测与无头 Chrome DOM 回归测试、更新 handoff 并重新打包交付）

---

## 一、现象与精确时间线还原

AI 给出的答案本身**完全正确**（`['Date and venue', 'Purpose of the meeting', 'Contact information']`，与 2026-12-10 历史运行一致），但程序把**根本没有选上答案的空页提交了上去**，导致平台记录 **0 分**（且该单元仅记录第一次作答得分）。

完整日志关键时间线（`ucampus_2026-12-14_12-56-00.log` 第 1216–1354 行）：

```text
13:08:04 [2/2] [必修] · Unit 2 · Career skills / Skill sharpening · Exercise · 未开始 · 计分
13:08:10 使用策略: DropdownSelectStrategy
13:08:20 解析成功: DROPDOWN_SELECT                        # 解析阶段耗时 10s（_peek_dropdown_options 也未打开/检出菜单）
13:08:22 【请求】已向 AI 发送请求（题目提示 2384 字，附截图 49 KB）
13:08:25 【返回】AI回答: 选词/选择填空: 1.Date and venue 2.Purpose of the meeting 3.Contact information
13:08:25 解析答案: ['Date and venue', 'Purpose of the meeting', 'Contact information']（填空数量: 3）

# 空 1（2 次尝试共耗时 18s，全部检不出菜单 → 走 JS 兜底）
13:08:25 空1: 'Date and venue'
13:08:34 下拉菜单未出现                                     # 耗时 9s
13:08:34 第 2 次尝试本空
13:08:43 下拉菜单未出现                                     # 耗时 9s
13:08:43 诊断: 可见菜单 0 个；本空菜单选项 无；当前显示 '点击选择'
13:08:43 尝试备选方案
13:08:43 JS强制设置结果: react_onChange_triggered           # ← 致命假成功！

# 空 2（同上，耗时 18s → JS 兜底假成功）
13:08:43 空2: 'Purpose of the meeting'
13:08:52 下拉菜单未出现
13:08:52 第 2 次尝试本空
13:09:01 下拉菜单未出现
13:09:01 诊断: 可见菜单 0 个；本空菜单选项 无；当前显示 '点击选择'
13:09:01 尝试备选方案
13:09:01 JS强制设置结果: react_onChange_triggered           # ← 致命假成功！

# 空 3（同上，耗时 17s → JS 兜底假成功）
13:09:01 空3: 'Contact information'
13:09:10 下拉菜单未出现
13:09:10 第 2 次尝试本空
13:09:18 下拉菜单未出现
13:09:18 诊断: 可见菜单 0 个；本空菜单选项 无；当前显示 '点击选择'
13:09:18 尝试备选方案
13:09:18 JS强制设置结果: react_onChange_triggered           # ← 致命假成功！

# 误判全部填写成功并提交 → 提交确认死循环 26.4s → 补查成绩 0 分
13:09:19 本页成功填写 1/1 题
13:09:47 等待提交确认超时（26.39981436729431s），保留任务为未完成
13:09:47 超时现场诊断: xhr(req=7, inFlight=0, grading=False)
         | 可见按钮=['[ant-tabs-nav-more]', '继续学习[btn]', '取 消[ant-btn ant-btn-default system]', '确 定[ant-btn ant-btn-primary system]', '我知道了[ant-btn ant-btn-primary system]']
         | 可见弹窗=['! 本单元仅记录第一次作答的得分，确定提交吗？ 取 消确 定', '成功']
13:09:49 [成功] 补查成绩更新：Unit 2 / Career skills / Skill sharpening / Exercise，0 分。
```

> **重要背景对照**：同一进程 8 分钟前（`13:00:47`，日志第 613 行）执行 `Unit 3 / Writing task` 时曾打印：
> `逐字输入后回读不一致: 当前长度=0, 期望长度=466, maxlength=无, 已聚焦=True; 输入框为空`
> 说明本次实测期间浏览器窗口处于 **Windows 最小化后台态**（`window_guard.minimize_on_launch`）。

---

## 二、根因分析与代码位置（3 处叠加缺陷）

### 根因一（直接导致 0 分交白卷的致命缺陷）：`_force_select_by_js()` 先篡改 DOM 文本再自查 DOM，把「React 根本没选中」误判成「成功」并放行提交

- **代码位置**：`unipus_helper/answer_executor.py` 第 2250–2296 行（`AnswerExecutor._force_select_by_js`）

```javascript
// 第 2263-2282 行（问题代码）
var textElem = wrapper.querySelector('.user-answer-text');
if (textElem) {
    textElem.innerHTML = '<p>' + value + '</p>';
    textElem.textContent = value;
}
trigger.classList.remove('empty');
trigger.classList.add('selected');

var reactKey = Object.keys(trigger).find(k => k.startsWith('__react'));
if (reactKey) {
    var fiber = trigger[reactKey];
    while (fiber) {
        if (fiber.memoizedProps && fiber.memoizedProps.onChange) {
            fiber.memoizedProps.onChange(value);
            return 'react_onChange_triggered';
        }
        fiber = fiber.return || fiber._debugOwner;
    }
}
```

```python
# 第 2287-2292 行（自欺欺人的校验）
result = self.driver.execute_script(js, select_wrapper, value)
print(f"        JS强制设置结果: {result}")
time.sleep(0.3)
text_elem = select_wrapper.find_element(By.CSS_SELECTOR, '.user-answer-text')
return result == 'react_onChange_triggered' and value.lower() in text_elem.text.lower()
```

**完整因果链**：
1. **调错回调/参数导致 React 内部作答 state 未更新**：沿 `trigger` 的 React Fiber 向上随便匹配第一个带 `memoizedProps.onChange` 的父节点，把纯英文选项文本 `'Date and venue'` 直接塞给 `onChange(value)`。而在 U校园 `.scoop-select-wrapper` + AntD Dropdown 中，真实更新答题状态的回调绑定在菜单项 `Menu.onClick({key, ...})` 或需要特定选项 ID/索引/对象，调用任意祖先 `onChange(value)` 既**不会写入提交载荷的 React state**，也**不会触发组件重渲染**。
2. **手工改写 DOM 文本欺骗了自己的回读校验**：第 2265–2266 行在调用 `onChange` 之前，**脚本自己把 `textElem.textContent` 硬改成了 `value`**。
   - 在 `2e911ea` 之前（12-10 日志），脚本还会向 `trigger` 派发 `mousedown/focus/click/blur`，间接触发重渲染把假 DOM 刷回 `'点击选择'`（且空 2 因视觉反馈异常失败），所以 12-10 停在 `0/1` **没提交**；
   - 在 `2e911ea` 之后，脚本删掉了 `mousedown/click` 副作用；当 `onChange(value)` 根本没触发 React 重渲染时，**0.3 秒后 `.user-answer-text` 里留着的还是脚本自己硬写进去的假文字**！
   - 于是第 2292 行 `result == 'react_onChange_triggered' and value.lower() in text_elem.text.lower()` 对 3 个空全部返回 `True` → `_fill_dropdown_select` 返回 `True` → 页面执行 `submit()` 并自动点了「确定提交吗？」→ 平台收到 3 个未作答/无效答案 → **立刻判 0 分**！

---

### 根因二（为什么 7 次全部「下拉菜单未出现 / 可见菜单 0 个」，且每次耗时约 9 秒）：菜单容器/动画/最小化窗口与触发器定位的组合盲区

- **代码位置**：
  - `unipus_helper/page_scripts.py` 第 297–324 行（`VISIBLE_DROPDOWN_MENU_SELECTOR`、`VISIBLE_DROPDOWN_MENUS_JS`）
  - `unipus_helper/page_scripts.py` 第 369–467 行（`_find_visible_dropdown_menus`、`_open_dropdown_for_trigger`）
  - `unipus_helper/parser_strategies.py` 第 1416–1456 行（`DropdownSelectStrategy.parse`、`hidden_div` 与 `_peek_dropdown_options`）
  - `unipus_helper/answer_executor.py` 第 2068–2159 行（`_log_dropdown_failure`、`_fill_dropdown_select`）

**日志反推出的 4 个关键事实**：
1. **真实页面选项确实是 `.ant-dropdown-menu-item`**：2026-12-10 同任务日志（第 620 行）曾通过 `.ant-dropdown-menu-item` 命中并打印 `点击选项: Purpose of the meeti`。
2. **但本次 7 次 `_open_dropdown_for_trigger`（`parse()` 1 次 + 3 空 × 2 次）全部报 `可见菜单 0 个`，且每次耗时 8.8~9.0 秒**（远高于理论值 `3 openers × 1.5s = 4.5s`，每次多出约 4.2 秒，说明最小化窗口下原生 `trigger.click()` / `ActionChains` 存在显著卡顿或未有效送达）：
   - **盲区 A（最小化窗口 + CSS 淡入动画 `opacity: 0`）**：Windows 上最小化 Chrome 时合成器停止出帧（同进程 13:00:47 已印证浏览器处于最小化态）。AntD `<Dropdown>` 展开时虽移除了 `.ant-dropdown-hidden` 且有非零布局宽高，但进入动画（`slide-up-enter`）在最小化窗口下可能停在首帧 `opacity: 0`。此时 `VISIBLE_DROPDOWN_MENUS_JS` 第 314 行的 `cs.opacity === '0'` **以及** `_find_visible_dropdown_menus` 第 380 行的 `menu.is_displayed()` 会将其全部误判为「不可见（0 个）」！
   - **盲区 B（菜单容器选择器假设过窄）**：`VISIBLE_DROPDOWN_MENU_SELECTOR` 强制要求 `.ant-dropdown:not(.ant-dropdown-hidden) .ant-dropdown-menu`，若旧版 `.scoop-select-wrapper` 实际把 `.ant-dropdown-menu` 挂在自定义容器 / `.ant-popover` / `.rc-dropdown` 下，或 `.ant-dropdown` 内直接渲染列表而没有 `.ant-dropdown-menu` 类名，就会永远匹配 0 个（与 `docs/handoff/2026-12-10_03_dropdown-and-text-extract-fix.md` 第 78 行提前预警的情形完全一致）。
   - **盲区 C（触发方式与 `parse()` 冗余空等）**：
     - AntD `<Dropdown>` 默认触发方式可能是 `hover`（`mouseenter`/`mouseover`）或绑定在内部 `.ant-dropdown-trigger` / `.user-answer-text` 上；当前 `DISPATCH_CLICK_JS` 仅派发 `mousedown/mouseup/click`，无 `hover` 尝试；`parse()` 调 `_peek_dropdown_options` 时传的是外层 `.scoop-select-wrapper` 而非内部触发器；
     - `parse()` 第 1418–1423 行对 `div[style*="visibility: hidden"]` 里的 `<i>` 读 `opt.text`——Selenium 中 `visibility: hidden` 元素的 `.text` 永远是空字符串 `""`，导致 `banked_options` 为空而额外白跑 10 秒 `_peek_dropdown_options`（实际 AI 靠 `_cloze_material` 的 `textContent` 才拿到了选项）。
   - **盲区 D（诊断日志信息不足）**：`_log_dropdown_failure()` 只输出了 `可见菜单 0 个`，未输出触发器 DOM 与页面上真实存在的 dropdown/popover/menu-item 节点快照，无法一眼看出是「根本没展开」还是「展开了但选择器/opacity 不匹配」。

---

### 根因三（并发暴露的提交确认死循环 & 重复提交 7 次）：`_wait_for_submit_complete()` 被残留弹窗卡死在 `continue` 上，永远到不了「提交按钮已消失」检查

- **代码位置**：
  - `unipus_helper/solver/submit_wait.py` 第 16–119 行（`SubmitWaitMixin._wait_for_submit_complete`）
  - `unipus_helper/solver/page_flow.py` 第 1061–1132 行（`PageFlowMixin._handle_confirm_dialog`）

**日志证据（第 1332–1336 行）**：
```text
等待提交确认超时（26.39981436729431s），保留任务为未完成
超时现场诊断: xhr(req=7, inFlight=0, grading=False)
| 可见按钮=['[ant-tabs-nav-more]', '继续学习[btn]', '取 消[...]', '确 定[...]', '我知道了[...]']
| 可见弹窗=['! 本单元仅记录第一次作答的得分，确定提交吗？ 取 消确 定', '成功']
```

**因果链**：
1. 诊断中「提交」按钮早已消失、替换为 `'继续学习[btn]'`，且已出现 `'成功'` 提示、成绩接口立刻查出 0 分——**提交早就成功了**。
2. 但 `submit_wait.py` 第 56–72 行只要 `_handle_confirm_dialog()` 返回 `True`，就无条件执行 `continue`，**直接跳过**第 73 行 `self._find_visible_submit_button() is None` 检查。
3. 同时 `_handle_confirm_dialog()` 中：
   - 最小化窗口下 AntD 弹窗退场动画未结束、或多个系统弹窗（`确定提交吗？` + `我知道了`）共存时，`vis(el)` 持续判为可见，导致每 1 秒重复点击同一弹窗按钮并 `continue`；
   - 18 秒超时时又触发 `grace_used` 续命 8 秒（`18.4 + 8 = 26.4s`，与日志 `26.3998s` 完全吻合），最终误报超时未完成；
   - 反复点击「确定提交吗？」的 `确 定` 按钮还导致重复发出提交请求（`xhr(req=7)`）；
   - 此外，`page_waits.py` 网络钩子已采集 `submitSucceeded`，但 `submit_wait.py` 从未读取它作为确认依据。

---

## 三、详细修复方案

### 模块 1（P0 止血）：彻底堵死 `_force_select_by_js()` 假成功，禁止未真正选上时提交

1. **移除 `_force_select_by_js()` 中的伪造 DOM 写入**（`unipus_helper/answer_executor.py:2250-2296`）：
   - **删除**以下伪造显示和选中态的 JS 语句：
     ```javascript
     // 全部删除！绝不能自己改写展示文本再拿它当校验依据
     var textElem = wrapper.querySelector('.user-answer-text');
     if (textElem) {
         textElem.innerHTML = '<p>' + value + '</p>';
         textElem.textContent = value;
     }
     trigger.classList.remove('empty');
     trigger.classList.add('selected');
     ```
   - 仍保留沿 Fiber 寻找 `onChange` 的兜底调用（以及不派发 `click`/`mousedown` 避免串空），但在调用前后**绝不手工写入 `.user-answer-text`**。
   - 0.3 秒后在 Python 侧读取 `text_elem = select_wrapper.find_element(By.CSS_SELECTOR, '.user-answer-text')`：
     - 仅当 `result == 'react_onChange_triggered'` **且** `text_elem.text` **由 React 自行更新**为非 `'点击选择'` 且包含 `value` 时，才返回 `True`；
     - 若 React 未更新显示（仍为 `'点击选择'` 或空），果断返回 `False`！
2. **新增整题最终回读防线**（`unipus_helper/answer_executor.py:_fill_dropdown_select`）：
   - 当 `success_count == len(q.banked_blanks)` 准备返回 `True` 前，对全部空做一次最终回读校验（仅在真实浏览器/可读取展示文本时生效，避免影响 `MagicMock` 单测，详见第四节避坑清单）：
     - 读取每空 `_dropdown_display_text(blank['element'])`；
     - 若任意一空当前仍显示 `'点击选择'` 或不包含对应目标文本（归一化后比对），立即打印明确告警（例如 `空N 最终回读校验失败，当前显示 '...'，拒绝提交`）并返回 `False`！
3. **阻止「打不开下拉菜单」时无意义二次问 AI**（`unipus_helper/answer_executor.py` + `unipus_helper/solver/page_flow.py`）：
   - 在 `AnswerExecutor` 中参照 `last_text_write_failed` 增设 `last_dropdown_open_failed: bool = False`（在 `execute()` 开头复位为 `False`）；
   - 当 `_fill_dropdown_select` 因 `menu_missing` 失败时将其置为 `True`；
   - `page_flow.py` 遇到 `executor.last_dropdown_open_failed is True` 时直接记失败并不再重新请求 AI（AI 答案本身没问题，换答案解不了打不开菜单的 DOM 问题），同时确保本页**不会提交**、任务保留未完成。

---

### 模块 2（P0 治本）：修通下拉菜单打开、最小化窗口兼容、菜单检测与现场诊断

1. **在 `unipus_helper/window_guard.py` / `answer_executor.py` 复用无感非最小化保护**：
   - 最小化 Chrome 下原生点击卡顿（每次耗时 9 秒）且 CSS 淡入动画卡在 `opacity: 0`；
   - 在 `_fill_dropdown_select()` 执行下拉操作（或至少在首次正常打开失败进入重试前，以及 `_open_dropdown_for_trigger` 重试阶段）用 `window_guard.allow_capture(self.driver)` 包裹（或提炼同机制上下文管理器如 `window_guard.allow_interaction(driver)`，与 `allow_capture` 共享透明+鼠标穿透+置底+不激活的静默还原实现），确保 Chrome 合成器正常出帧，不抢桌面焦点且对用户不可见！
   - 注意：`window_guard.allow_capture` 在非最小化或无窗口/测试 `MagicMock` 环境下是安全的无操作（no-op）。
2. **扩充并稳健化下拉菜单检测**（`unipus_helper/page_scripts.py`）：
   - 更新 `VISIBLE_DROPDOWN_MENU_SELECTOR`（**保持不包含 `[class*="dropdown"] li`**，且保留 `.ant-dropdown:not(.ant-dropdown-hidden)` 片段以满足单测）：
     ```python
     VISIBLE_DROPDOWN_MENU_SELECTOR = (
         '.ant-dropdown:not(.ant-dropdown-hidden) .ant-dropdown-menu, '
         '.ant-dropdown:not(.ant-dropdown-hidden), '
         '.ant-dropdown-menu, '
         '.ant-select-dropdown:not(.ant-select-dropdown-hidden), '
         '.ant-popover:not(.ant-popover-hidden) .ant-popover-inner-content, '
         '[role="listbox"], [role="menu"]'
     )
     ```
   - 在 `VISIBLE_DROPDOWN_MENUS_JS` 中：
     - 祖先隐藏类名检查扩展为 `ant-dropdown-hidden | ant-select-dropdown-hidden | ant-popover-hidden`；
     - 保持 `display === 'none'`、`visibility === 'hidden'`、`getClientRects().length === 0`、宽高 `<= 0` 的过滤；
     - **解除对 `opacity === '0'` 的一刀切误杀**：仅当节点处于隐藏态或尺寸为 0 时排除；如果节点本身和祖先都没有 `*-hidden` 类、`display !== 'none'`、`visibility !== 'hidden'`、宽高 > 0，即使动画首帧 `opacity === '0'` 也不提前丢弃；
     - **增加选项存在性过滤（防误抓无关弹窗/导航）**：对于较宽的容器（如 `.ant-popover-inner-content`、`.ant-dropdown`、`[role="menu"]`），仅当容器内存在至少 1 个 `DROPDOWN_OPTION_SELECTOR` 或可见 `li` 时才纳入候选；
     - **反向回溯兜底**：如果上述选择器一个都没命中，额外扫描页面上所有非隐藏且宽高 > 0 的 `.ant-dropdown-menu-item, .ant-select-item-option, [role="option"]`，取其最近的 `ul, [role="menu"], [role="listbox"], [class*="dropdown"], [class*="select"], div` 容器去重返回，彻底覆盖“选项是 `.ant-dropdown-menu-item` 但外层容器不是 `.ant-dropdown`”的页面结构。
   - 在 `_find_visible_dropdown_menus(driver)` 中：
     - 保留对每个候选菜单的 `menu.is_displayed()` 检查（确保现有 `MagicMock` 单测 `[shown, hidden] -> [shown]` 行为不变）；
     - 仅当 `menus` 非空但 `visible` 为空时，用一次只读 JS 检查排除 `opacity === '0'` 动画导致的 `is_displayed() == False`（仅对真实 DOM 元素返回 `True`，`MagicMock` 不会误通过）。
3. **增强 `_open_dropdown_for_trigger()` 的触发器定位与打开方式**（`unipus_helper/page_scripts.py` + `parser_strategies.py`）：
   - 新增辅助函数 `_resolve_dropdown_trigger(wrapper)`：优先查找内部 `.ant-dropdown-trigger, .ant-select-selector, [role="combobox"], .user-answer-text`，找不到再退回 `wrapper`；`DropdownSelectStrategy._peek_dropdown_options()` 与 `AnswerExecutor._fill_dropdown_select()` 统一使用。
   - `DISPATCH_CLICK_JS` 补齐 `pointerdown`/`mousedown`/`pointerup`/`mouseup`/`click`（必要时辅以 `target.click()`），并新增 `DISPATCH_HOVER_JS`（派发 `pointerenter`/`mouseenter`/`mouseover`）作为最后一种 opener，兼容 AntD `<Dropdown trigger={['hover']}>`！
   - `openers` 顺序调整与耗时优化：
     - 当某个 opener 触发后，先短等（如 `DROPDOWN_OPEN_WAIT_SECONDS` 保持 1.5s 或按步轮询）；若 `trigger.click()` 抛出异常立刻切下一个 opener，不空等；
     - **防 Toggle 误关**：每次尝试下一个 opener 之前，检查页面是否已出现新菜单（哪怕刚结束动画）；若已出现直接返回，绝不再点一次把已展开的菜单关掉。
4. **修复 `DropdownSelectStrategy.parse()` 读取 `visibility: hidden` 选项为空的问题**（`unipus_helper/parser_strategies.py:1416-1434`）：
   - 读取 `hidden_div` 中 `<i>` 时，改用 `(opt.get_attribute('textContent') or opt.text or '').strip()`（在 Selenium 中 `visibility: hidden` 元素的 `.text` 永远为空，而 `textContent` 能直接拿到完整选项文本），这样 `parse()` 无需再白跑 10 秒 `_peek_dropdown_options`！
5. **升级 `_log_dropdown_failure()` 现场 DOM 诊断**（`unipus_helper/answer_executor.py:2068-2077`）：
   - 当仍打不开或选不中时，追加一行紧凑的 DOM 诊断快照（单次 `execute_script`，失败静默忽略、不影响单测），记录：
     - `wrapper` 与 `trigger` 的 `tag.class` 及 `rect(w×h)`；
     - 页面上匹配 `.ant-dropdown, .ant-dropdown-menu, .ant-select-dropdown, .ant-popover, [class*="dropdown"], .ant-dropdown-menu-item` 的节点统计（总数、非 hidden 数、前 3 个样本的 `class / display / visibility / opacity / rect / 文本前20字`）。

---

### 模块 3（P1 顺带修复）：解除提交确认死循环与重复触发 `xhr(req=7)`

1. **加固 `_handle_confirm_dialog()`**（`unipus_helper/solver/page_flow.py:1061-1132`）：
   - **过滤正在离场或透明的残留弹窗**：`vis(el)` 中补充 `style.opacity !== '0'`，且检查自身及祖先 `.ant-modal-wrap` 不含 `ant-zoom-leave` / `ant-fade-leave` / `display: none` / `visibility: hidden`；
   - **区分成功提示弹窗**：若 `modalText` 匹配 `/(?<!未)(?:提交成功|保存成功|已提交)|^成功$/` 且不含 `确定提交吗|取消`，点击「我知道了/确定」后返回 `kind: 'success_dialog'`；
   - **单弹窗防连点冷却**：点击「确定提交吗？」类确认按钮时，在按钮 DOM 上写入 `target.__unipusConfirmClickedAt = Date.now()`，3 秒内不再重复点击同一个确认按钮（若弹窗只是动画慢，不再狂发 `req=7` 次提交 XHR）；若检测到该按钮已处于冷却中，返回 `{kind: 'confirm_pending', text: ...}` 而不是继续盲点！
2. **修复 `_wait_for_submit_complete()` 循环控制与网络成功判定**（`unipus_helper/solver/submit_wait.py:16-119`）：
   - 在 `_handle_confirm_dialog()` 返回 `True` 后：
     - `dialog_kind == 'validation_error'` → 仍立刻 `return False`；
     - `dialog_kind == 'success_dialog'` → 打印「检测到提交成功弹窗」并 `return True`；
     - `dialog_kind == 'confirm_pending'` → **不 `continue`**，继续往下执行 `submit_btn is None` / `submitSucceeded` / `body_text` 完成检测；
     - 统计连续命中同一确认弹窗文本的次数 `same_dialog_hits`：第 1 次命中时仍 `continue`（保证确认弹窗优先于完成检测）；若同一弹窗连续命中 ≥ 2 次，**不再 `continue`**，顺带向下检查提交是否其实已经完成（防止弹窗卡死掩盖「提交按钮已变成继续学习」）；
   - 在完成检查中纳入网络钩子结果：
     - 当 `isinstance(net_state, dict) and net_state.get('submitSucceeded') is True and net_state.get('inFlight', 0) == 0 and not net_state.get('gradingPending')` 且同时 `submit_btn is None`（或页面已出现「继续学习」/「作答详情」且无 validation_error）时，确认提交完成 `return True`！
     - 注意：如果 `submit_btn` 仍在且仅有 `submitSucceeded` 未变页，不单独仅凭 XHR 误判，优先以 `submit_btn is None` + `success_dialog` + `body_text` 为准，防止误判其他接口。

---

## 四、现有单测避坑清单（修改时务必保持全绿）

| 测试文件与用例 | 现有断言 / Mock 特征 | 修改时的避坑要点 |
| --- | --- | --- |
| `tests/test_dropdown_select.py`<br>`test_menu_detection_distinguishes_unavailable_from_empty` | `driver.execute_script.return_value = MagicMock()` → `None`；`[]` → `[]`；`[shown, hidden]` → `[shown]` | `_find_visible_dropdown_menus()` 必须继续检查 `isinstance(menus, list)` 并过滤 `menu.is_displayed()`；`opacity: 0` 二次放行逻辑只能在 `visible` 为空且确认是真实 DOM 时触发，绝不能让 `[shown, hidden]` 把 `hidden` 放进来 |
| `tests/test_dropdown_select.py`<br>`test_visible_menu_selector_drops_broad_dropdown_li` | 断言 `'[class*="dropdown"] li'` 不在 `VISIBLE_DROPDOWN_MENU_SELECTOR` 中，且 `.ant-dropdown:not(.ant-dropdown-hidden)` 在其中 | 扩充选择器时严禁加入 `[class*="dropdown"] li`，并保留 `.ant-dropdown:not(.ant-dropdown-hidden)` |
| `tests/test_dropdown_select.py`<br>`test_force_select_by_js_does_not_click_trigger` | mock `driver.execute_script.return_value = 'react_onChange_triggered'` 与 `wrapper.find_element.return_value.text = 'alpha'`，断言返回 `True` 且脚本不含 `'click'` / `'mousedown'` | 删掉 `_force_select_by_js` 中改写 `textElem` 的代码后，仍保持返回值 `'react_onChange_triggered'` 与脚本不含 `'click'`/`'mousedown'`，该用例天然通过 |
| `tests/test_task_safety.py:487-498`<br>`test_every_dropdown_blank_must_be_selected` | `driver` 和每个 `blank['element']` 都是 `MagicMock()`；mock 了 `executor._force_select_by_js` 返回 `[True, True]` | `_fill_dropdown_select` 末尾的「整题最终回读防线」必须对 `MagicMock` 透明：仅当 `_dropdown_display_text(wrapper)` 能读到实际文本（即 `find_elements` 返回 `list` 且非空，或 `detectable=True`）时才按回读拦截；不能因为 `MagicMock` 读出 `''` 而误判 `[True, True]` 为 `False` |
| `tests/test_task_safety.py:519-526`<br>`test_dropdown_dom_text_alone_does_not_confirm_selection` | 直接调用 `executor._force_select_by_js(wrapper, 'alpha')`，断言 `'dom_updated' -> False`、`'react_onChange_triggered' -> True` | 保持 `_force_select_by_js(select_wrapper, value)` 签名与返回值契约不变 |
| `tests/test_task_safety.py:156-164`<br>`test_confirmation_dialog_is_handled_before_completion_check` | `solver._handle_confirm_dialog.side_effect = [True, False]`，并断言进入 `_find_visible_submit_button()` 时 `_handle_confirm_dialog.call_count == 2` | 第 1 次 `_handle_confirm_dialog()` 返回 `True`（`kind` 为 `None` 或 `'confirm'`）时，**必须继续 `continue`** 进入下一轮循环再调第 2 次；只有第 2 次仍命中同一确认弹窗或 `kind == 'confirm_pending'` 时才不跳过完成检查 |
| `tests/test_task_safety.py:1223-1233`<br>`test_confirm_dialog_scoped_to_modals_and_supports_submit_button` | 断言 `_handle_confirm_dialog` 传给 `execute_script` 的 JS 包含 `[role="dialog"]`、`确认提交`、`提交`、`取消` | 改动 `_handle_confirm_dialog` 的 JS 时保留这 4 个关键词 |

---

## 五、新增回归测试用例清单

### 1. `tests/test_dropdown_select.py`（离线 + 无头 Chrome 夹具）

1. **核心回归（复现 0 分根因）— `_force_select_by_js` 不再伪造 DOM 文本**：
   - 离线断言：`_force_select_by_js` 执行的 JS 中不含 `textContent =`、`innerHTML =`、`classList.add('selected')`。
   - **无头 Chrome DOM 夹具**：构造带 `__reactFiber$mock`（父节点有无效 `onChange` 回调，调用后不更新 `.user-answer-text`）的 3 空 `.scoop-select-wrapper` 页面，调用 `_force_select_by_js(wrapper, 'Date and venue')` 必须返回 **`False`**，且 `.user-answer-text` 仍保持 `'点击选择'`；整题 `_fill_dropdown_select()` 返回 **`False`**（绝不放行提交）。
   - 对照组：当 `__reactFiber$mock` 的 `onChange` 真实更新了 `.user-answer-text` 时，`_force_select_by_js()` 返回 `True`。
2. **菜单展开处于 `opacity: 0` 淡入首帧（模拟最小化窗口）仍可识别并点选**：
   - 无头 Chrome 夹具：移除 `.ant-dropdown-hidden` 后菜单停在 `opacity: 0`（但 `display: block` 且宽高 > 0），验证 `_open_dropdown_for_trigger` + `_fill_dropdown_select` 能正常选中 3 个空，不走兜底。
3. **非 `.ant-dropdown` 外壳的 `.ant-dropdown-menu` / `hover` 触发型菜单**：
   - 无头 Chrome 夹具：
     - 场景 A：菜单容器是自定义 `<div class="custom-portal"><ul class="ant-dropdown-menu"><li class="ant-dropdown-menu-item">...</li></ul></div>`（无 `.ant-dropdown` 类），验证能检出并选中；
     - 场景 B：触发器仅监听 `mouseenter`/`mouseover` 打开菜单，验证 `DISPATCH_HOVER_JS` 能打开并选中。
4. **`DropdownSelectStrategy.parse()` 读取 `visibility: hidden` 选项**：
   - 无头 Chrome 夹具：`.scoop-select-wrapper` 内含 `<div style="visibility: hidden"><i>Date and venue</i>...</div>`，验证 `parse()` 直接通过 `textContent` 提取到 `banked_options`，且**无需触发点击打开菜单**。
5. **整题最终回读防线 & `last_dropdown_open_failed` 不重复问 AI**：
   - 离线单测：某空在循环结束前被外部重渲染刷回 `'点击选择'` 时，`_fill_dropdown_select()` 最终回读拦截并返回 `False`；
   - 页面流程单测（`page_flow`）：`last_dropdown_open_failed is True` 时不调用 `_repair_questions`、不调用 `executor.submit()`。

### 2. `tests/test_task_safety.py`（提交确认死循环回归）

1. **复现 13:09:47 现场（残留确认弹窗 + 提交按钮已变成「继续学习」）**：
   - 模拟 `_handle_confirm_dialog` 持续返回 `True`（`kind='confirm'`, `text='! 本单元仅记录第一次作答的得分，确定提交吗？'`），而 `_find_visible_submit_button()` 返回 `None`（提交按钮已消失），验证 `_wait_for_submit_complete()` 在第 2 次命中同一弹窗时即检测到提交完成并返回 `True`，不会死循环超时 26 秒。
2. **确认弹窗返回 `kind='confirm_pending'`（防连点冷却）**：
   - 验证不会重复点击确认按钮，且能正常进入 `submit_btn is None` / `body_text` 完成检测。
3. **成功提示弹窗 `kind='success_dialog'`**：
   - 验证点击「我知道了」后直接确认提交完成 `return True`。

---

## 六、验证与交付清单

1. **运行直接相关单测**：
   ```powershell
   $env:UNIPUS_TEST_CHROMEDRIVER="D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe"
   .venv\Scripts\python.exe -m unittest tests.test_dropdown_select tests.test_task_safety -v
   ```
2. **运行全量单元测试**（保持 `UNIPUS_TEST_CHROMEDRIVER` 已设置，确保 Chrome 夹具全部执行而非 skip）：
   ```powershell
   .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
   ```
3. **检查 `git diff`**：确认未夹带无关改动，未覆盖 `GEMINI.md` 及工作区既有未跟踪调试脚本。
4. **重新打包 EXE**（用户实际运行的是打包版）：
   - 先备份 `dist\UnipusAI-Helper-Redo-FastStartup\config.json` 与 `logs\`；
   - 运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`；
   - 恢复 `config.json` 与 `logs\`，并用 `QT_QPA_PLATFORM=offscreen` 运行 `--smoke-test` 验证退出码 0；
   - 校验 `PYZ-00.pyz` 中已包含本次更新后的 `answer_executor`、`page_scripts`、`parser_strategies`、`submit_wait`、`page_flow`。
5. **更新交接文档**：按 `AGENTS.md` / `docs/handoff/README.md` 新增 `docs/handoff/2026-12-14_02_<主题>.md` 并同步更新 `docs/handoff/README.md`。
6. **真机实测关注点**（找另一单元未作答的 `Skill sharpening / Exercise` 下拉题实测）：
   - 观察日志是否直接出现「`验证成功，显示文本: ...`」而非「`下拉菜单未出现`」；
   - 若仍打不开菜单，核对新版「`诊断: ...`」输出的真实 DOM 类名与 `opacity`/`display`，并确认程序此时已果断拦截提交（`本页成功填写 0/1 题`），**绝不再出现 0 分交白卷**。
