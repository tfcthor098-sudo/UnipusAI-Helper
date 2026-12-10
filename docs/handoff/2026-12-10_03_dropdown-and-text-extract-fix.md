# 2026-12-10 下拉选择填空选词失败 & 写作题正文被时间数字截断

- **日期**：2026-12-10
- **分支 / 基线提交**：`feat/fast-startup-and-study-features` @ `526c00e`
- **工作区状态**：主修复已提交 `2e911ea`；后续「多题页同行题号误截断」补丁已随后单独提交。两次都已重新打包 exe，待用户实测
- **记录人**：Claude
- **实施方案**：[../plans/2026-12-10_02_dropdown-and-text-extract-fix.md](../plans/2026-12-10_02_dropdown-and-text-extract-fix.md)

## 1. 背景与问题

日志 `dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-10_15-57-10.log`（第 553–820 行）中，同一批任务出现了两个互不相关的问题：

1. **`Unit 2 · Career skills / Skill sharpening · Exercise`**：3 空下拉选择填空，AI 给的答案是对的，但两轮下来都是「未找到选项」，还出现了「视觉反馈异常，文本: 点击选择」，最后 `本页成功填写 0/1 题`。
2. **`Unit 2 · Career skills / Writing task`**：AI 写了 458 字的完整商务信件，提交上去只剩 169 字（在 `at 10:00 a.m.` 前面断掉），平台只给了 19 分。

## 2. 根因

### 问题一：下拉选择
- 等待菜单时用了 `presence_of_element_located` 加宽选择器 `[class*="dropdown"] li`，页面里的隐藏节点会被直接当成「菜单」。结果菜单其实没打开，代码却永远走不到「下拉菜单未出现」那个分支。
- 解析阶段 `_peek_dropdown_options` 只按 ESC 关菜单，AntD Dropdown 不响应 ESC，所以第 1 空的菜单一直开着。答题时去点第 1 空，反而把菜单关掉了。
- 找选项时调用的是 `driver.find_elements('.ant-dropdown-menu-item')`，在整个页面里搜。处理第 2 空时点中的是第 1 空残留菜单里的选项，第 2 空自己仍显示「点击选择」。
- `_force_select_by_js` 会给触发器派发 `mousedown/click`，又把菜单重新打开，串到下一空；它改的 DOM 0.3 秒后会被 React 刷回原样。`_sync_react_state` 实际上什么都没做。
- 解析阶段约 16 秒：`WebDriverHelper.safe_find_element` 对标题的 6 个选择器各用 `WebDriverWait(5s)` 等待，题目没有标题时就白等。

### 问题二：写作题截断
- `NUMBER_PREFIX_PATTERN` 允许句中任何 `\d+:` 当题号，所以 `10:00` 里的 `10:` 被当成第 10 题，答案在这里被截断。时间、比例 `2:1`、小数 `3.5`、句末年份 `2026.` 都有同样的问题。
- `_extract_answer_by_number` 会先调 `_normalize_answer_labels`，在句中所有「像题号的数字」前面插换行，等于把正文切碎了。
- 全页只有一道写作题时，作文里自己写的 `1. … 2. …` 分点也会被当成题号切开。

## 3. 改动清单与核心符号

### `UnipusAI_Helper.py`

**下拉选择（模块级新增）**
- `VISIBLE_DROPDOWN_MENU_SELECTOR`（去掉了 `[class*="dropdown"] li`）、`DROPDOWN_OPTION_SELECTOR`、`DROPDOWN_OPEN_WAIT_SECONDS = 1.5`、`DROPDOWN_POLL_SECONDS = 0.15`。
- `VISIBLE_DROPDOWN_MENUS_JS` + `_find_visible_dropdown_menus(driver)`：只返回真正可见的菜单。检查自身和所有祖先：不带 `*-hidden` 类，`display`、`visibility`、`opacity` 都不是隐藏值，宽高大于 0；嵌套的只保留最外层。**浏览器执行不了检测脚本时返回 `None`，和「没有菜单」（`[]`）区分开**。单测里的 MagicMock driver 走 `None` 分支，会立刻回退，不会空等。
- `_dismiss_open_dropdowns(driver)`：先按 ESC，0.15 秒后菜单还在，就用 `DISMISS_DROPDOWN_JS` 在页面角落的非交互元素上派发 `mousedown/mouseup/click`，最多再等 0.6 秒确认关闭。
- `_wait_new_dropdown_menu` / `_open_dropdown_for_trigger(driver, trigger, scroll_target)`：先 `scrollIntoView({behavior:'instant'})`，清掉已开的菜单，记下打开前可见的菜单 `before`。然后依次尝试 `trigger.click()` → `ActionChains` → `DISPATCH_CLICK_JS`（优先点内部的 `.user-answer-text`），哪一步弹出**新**菜单就停下。同时出现多个新菜单时，用 `NEAREST_DROPDOWN_MENU_JS` 取离触发器最近的那个。
- `_normalize_option_text`（合并空白、NBSP 转空格、`casefold`）、`_visible_dropdown_options(menu)`、`_dropdown_option_label`（依次取 text、title、textContent）。

**`DropdownSelectStrategy`**
- `_peek_dropdown_options`：改用 `_open_dropdown_for_trigger` 打开菜单，只读这个菜单里的选项，结束时在 `finally` 里调用 `_dismiss_open_dropdowns`。
- `parse`：标题改用 `safe_find_elements`（不等待）。

**`AnswerExecutor`（下拉）**
- `_fill_dropdown_select` 重写：每空最多尝试 `DROPDOWN_BLANK_ATTEMPTS = 3` 次，每次调用 `_select_dropdown_blank_once`。流程是：`_open_dropdown_menu` 打开本空菜单，只在这个菜单里用 `_pick_dropdown_option` 匹配（顺序：精确 → 去掉字母序号后精确 → 包含 → 按序号），用 `_click_dropdown_option` 点击（`opt.click` → ActionChains → JS），再用 `_wait_dropdown_display` 在 1.2 秒内轮询显示文本。点了之后菜单没关、还显示「点击选择」，就在同一菜单里补一次 JS 点击。两次尝试之间先关掉残留菜单。连续两次打不开菜单，或者浏览器检测不了菜单时，直接走兜底。
- 只有最终失败才输出「视觉反馈异常」，并由 `_log_dropdown_failure` 打诊断（可见菜单数、本空菜单前 10 个选项、当前显示文本），然后调用一次 `_force_select_by_js` 兜底。每空结束都在 `finally` 里关闭残留菜单。
- `_force_select_by_js`：签名和返回值不变，**不再给触发器派发 `mousedown/focus/click/blur`**，只派发 `input/change`。
- 删除了无效的 `_sync_react_state`（已没有任何地方调用）。

**写作 / 简答题提取**
- `AnswerExecutor.NUMBER_SEPARATOR_PATTERN`：点号后不能紧跟数字，冒号后不能紧跟数字；`1.3.14` 这种写法仍兼容。
- `AnswerExecutor.LABELED_NUMBER_SEPARATOR_PATTERN`：带「空」或「Blank」前缀的题号放宽冒号限制，保证 `空1：3.14` 正常。
- `NUMBER_PREFIX_PATTERN`：纯数字题号限 1~3 位，前后不能连着数字，四位年份不再被当成题号。`_number_prefix_pattern` 改成 classmethod，规则相同。
- `_extract_answer_by_number`：不再预先插换行。本题的结束位置只认三种：**下一行行首的题号**、**同一行里的下一个题号（`question_number + 1`）**、**题型标签 + 题号**。都找不到就取到文本末尾。查找起点时先找行首，再找句中。
- 补丁（`2e911ea` 之后）：新增 `_allows_inline_next_number(answer, question_number)`，决定「同一行里的下一题号」能不能当结尾。先收集第 2 行起各行行首的题号：一个都没有（整份回答挤在一行）时允许；下一题号本身出现在行首时不允许（真正的下一题另起一行，正文里的 `chapter 2.` 不算）；下一题号不在行首、但还有更大的行首题号（`1. A 2. B\n3. C`）时允许。所以分行作答时，第 N 题正文里同一行出现的 `N+1.` 不会再截断答案；最后一题正文里的 `chapter N+1.` 同样不会。
- `_split_numbered_answers`：纯数字题号的冒号后同样不能紧跟数字（`1. 10:00 2. 14:30` 能拆成两空）。
- `_clean_direct_text_answer`：用 `ANSWER_LABEL_PATTERN` 去掉开头的标签和换行，题号前缀同样遵守上面的分隔规则。
- 新增 `Question.whole_text_answer` 字段和模块函数 `mark_whole_text_answer(questions)`。全页只有一道 TEXT/MY_VOICE_TEXT 题、且只有 1 个输入框时标记为 True。`AISolver` 在「共 N 道题目需要回答」之后（官方答案路径也会用到）和 AI 回答拆分前各调用一次。`_fill_text` 遇到这个标记时直接用 `_clean_direct_text_answer`，整段写入。
- `_fill_text` 日志改为 `题N（X字）: …`。新增 `_warn_if_text_answer_truncated`：回答里没有其他行首题号、原文超过 80 字、提取后不到原文 60% 时，提醒一行。

### 测试
- `tests/test_answer_parsing_and_config.py` 新增 `TextAnswerExtractionTests`（主修复 7 条，补丁再加 1 条 `test_inline_next_number_ignored_when_answers_are_line_separated`：分行作答时第 1、2 题正文里的 `chapter 2.`、`3)`、`chapter 3.` 不截断；单行作答、混合格式、带题型标签的写法仍能正确切分）：19 分原案信件完整保留（`_extract_answer_by_number` 和 `_fill_text` 都测，有无整段写入标记两种情况）；小数、比例、年份、多个时间不截断；`_clean_direct_text_answer` 的边界；单题作文自带分点完整保留；多题页按题号拆分不串题；`mark_whole_text_answer` 的判定条件；填空答案带时间；截断提醒。
- 新增 `tests/test_dropdown_select.py`：
  - `DropdownHelperTests`（6 条，离线）：菜单检测区分 `None` 和 `[]`；选择器不含宽选择器；选项归一化匹配；`_force_select_by_js` 脚本里没有 `'click'`/`'mousedown'`；首次失败后重试成功且不输出「视觉反馈异常」；最终失败时只报一次错并兜底一次。
  - `DropdownBrowserTests`（3 条，无头 Chrome）：夹具是 3 个 `.scoop-select-wrapper`、挂在 body 上的 3 个 `.ant-dropdown` Portal，外加隐藏的干扰节点。菜单不响应 ESC，只在点击外部时关闭；第 1 空的第一次点击会被吞掉；第 3 个选项文本里带 `<br>` 和多余空格。场景 A：`parse()` 后菜单已关闭（事件记录证明切换了备选点击策略），3 空全部选对，没有调用兜底。场景 B：第 1 空菜单一直开着关不掉时，第 2、3 空仍各自选对，第 1 空没被误选。另一条测试确认隐藏残留不算打开的菜单，`_dismiss_open_dropdowns` 能关闭菜单。
- 原有的下拉单测（`test_task_safety.py` 4 条）和 `test_parse_banked_answer_and_split_numbered_answers` 都没改，全部通过。

## 4. 验证与测试结果

- `UNIPUS_TEST_CHROMEDRIVER=...\158.0.8127.107\chromedriver.exe`，`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`：**Ran 482 tests, OK**（之前是 466 项，本次新增 16 项，没有跳过）。补丁后再跑一次：**Ran 483 tests, OK**。
- 补丁后重新打包：退出码 0，自检通过，`config.json` 与打包前一致，`logs\` 备份在 `logs\dist-backup\20261210_164412\`，打包后已复制回去。
- 主修复重新打包：用户关闭正在运行的 exe 后，执行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup`，退出码 0，脚本自带的 `--smoke-test` 输出「EXE 自检通过（Torch 2.15.0+cpu，Whisper 20250625）」，`config.json` 与打包前一致。打包会清空发布目录的 `logs\`，打包前已备份到 `logs\dist-backup\20261210_163052\`，打包后已复制回去。
- **未运行**：真实账号联调。还没在真实的 `_explorationpc_default` 播放器上验证下拉菜单的 DOM 结构，菜单选择器、关闭方式都是按 AntD 的惯例和夹具写的。

## 5. 后续注意事项

- 如果真实页面的下拉菜单不是 `.ant-dropdown` / `.ant-select-dropdown` / `[role=listbox]`，新逻辑会认为菜单没打开，连续两次后改走 `_force_select_by_js` 兜底，而兜底很可能被 React 刷回去。遇到这种情况，看日志里的「诊断: 可见菜单 N 个」，然后补充 `VISIBLE_DROPDOWN_MENU_SELECTOR`。
- `_force_select_by_js` 里沿 Fiber 调 `onChange(value)` 的方式没有改（方案第 1.2 节第 4 条），它只作为最后的兜底。
- 多题页同行题号误截断：补丁已解决分行作答的情况。只剩一种：整份回答挤在一行，正文里又恰好出现下一题题号的写法。这种格式本身无法区分，仍可能被截断。单题页本来就不受影响，因为有 `whole_text_answer`。
