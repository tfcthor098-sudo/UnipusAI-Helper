# 合并修复方案：下拉选择填空选词失败 & 写作/简答题正文被时间数字误截断

- **日期**：2026-12-10
- **基线状态**：`feat/fast-startup-and-study-features`（在已完成 `2026-12-10_02_login-form-missing-fix` 的当前工作区基础上实施；注意勿覆盖工作区既有未提交改动）
- **关联异常日志**：`dist/UnipusAI-Helper-Redo-FastStartup/logs/ucampus_2026-12-10_15-57-10.log`（第 553–820 行）
- **合并范围**：同一批 2 个选中任务暴露出的两个独立缺陷，一次改完、统一测试、一次重新打包交付：
  - **问题一**：`Unit 2 · Career skills / Skill sharpening · Exercise` — 下拉选择填空（`DropdownSelectStrategy` / `_fill_dropdown_select`）未找到选项、跨空串扰与「视觉反馈异常，文本: 点击选择」
  - **问题二**：`Unit 2 · Career skills / Writing task` — 写作/简答题答案提取（`NUMBER_PREFIX_PATTERN` / `_extract_answer_by_number`）把正文里的 `10:00 a.m.` 误判成第 10 题题号 `10:`，把 466 字商务信件腰斩成 169 字（28 词半句话），导致平台只给 19 分
- **目标读者**：Claude（按本方案实施代码修改、补齐单测与 Chrome DOM 夹具并验证打包交付）

---

## 第一部分：下拉选择填空选词失败（`DropdownSelectStrategy` / `_fill_dropdown_select`）

### 1.1 现象与关键日志还原

旧版播放器 `_explorationpc_default` 下的 3 空 `.scoop-select-wrapper` + AntD Dropdown 选择填空题，AI 返回正确答案 `['Date and venue', 'Purpose of the meeting', 'Contact information']`，但两轮均失败（`本页成功填写 0/1 题`）：

```text
15:58:38 使用策略: DropdownSelectStrategy
15:58:54 解析成功: DROPDOWN_SELECT                 # 解析阶段耗时 16s

# 第一轮
15:59:01 空1: 'Date and venue'
15:59:02 点击触发器打开下拉
15:59:05 未找到选项 'Date and venue'                # 未打印「下拉菜单未出现」，耗时约 3s
15:59:05 JS强制设置结果: react_onChange_triggered    # 0.3s 后被 React 刷回「点击选择」
15:59:05 空2: 'Purpose of the meeting'
15:59:06 点击触发器打开下拉
15:59:08 点击选项: Purpose of the meeti             # 唯一一次找到并点击了选项
15:59:09 视觉反馈异常，文本: 点击选择                 # 但空2自身仍显示「点击选择」-> 触发异常报告 #1
15:59:09 空3: 'Contact information'
15:59:10 点击触发器打开下拉
15:59:13 未找到选项 'Contact information'
15:59:13 JS强制设置结果: react_onChange_triggered

# 第二轮（二次修正）
15:59:16–15:59:28 空1/空2/空3 全部：点击触发器 -> 3s 后「未找到选项」-> 「JS强制设置结果: react_onChange_triggered」
15:59:28 二次修正成功 0/1 题
15:59:28 本页成功填写 0/1 题
```

### 1.2 根因分析（5 处叠加缺陷）

1. **隐藏元素残留掩盖菜单未打开**（`UnipusAI_Helper.py:7179-7201`）：
   - `EC.presence_of_element_located` + 过宽选择器 `[class*="dropdown"] li` 会立即命中 DOM 中任意隐藏节点并赋给 `dropdown_menu`；`is_displayed()` 为 `False` 空转 5 次（加前置 0.8s ≈ 2.5–3s）；循环结束后 `dropdown_menu` 仍非 `None`，导致 `if not dropdown_menu:` 永远不进入。
2. **菜单未关闭 + 全局搜选项 → 跨空串扰 & Toggle 开关反转**（`UnipusAI_Helper.py:4096-4117`, `7246-7256`, `7419-7424`）：
   - 解析阶段 `_peek_dropdown_options()` 只发 `Keys.ESCAPE` 关菜单（AntD Dropdown 常不响应 ESC），可能把空 1 菜单留在打开态，导致答题时点空 1 反而关掉它；
   - 空 1 兜底进 `_force_select_by_js()` 后，第 7419–7424 行向空 1 的 `trigger` 派发 `click`，反向把空 1 的下拉菜单重新点开；
   - 空 2 第 7248 行执行的是 **`self.driver.find_elements(By.CSS_SELECTOR, '.ant-dropdown-menu-item')` 全页面盲搜**，结果误点了空 1 残留菜单里的 `Purpose of the meeting`，于是空 2 自己仍显示 `'点击选择'`，报出 `视觉反馈异常，文本: 点击选择`。
3. **后台窗口下滚动/点击脆弱且无重试**（`UnipusAI_Helper.py:7161-7177`）：
   - `scrollIntoView({block: 'center', behavior: 'smooth'})` 异步动画未到位；最小化后台浏览器下仅单次 `ActionChains.move_to_element(trigger).click()` 易失灵，且没有 `trigger.click()` / JS `mousedown+mouseup+click` 兜底打开。
4. **`_force_select_by_js()` 调错 Fiber 且 `_sync_react_state()` 无效**（`UnipusAI_Helper.py:7303-7305`, `7411-7486`）：
   - Round 2 三个空均打印 `react_onChange_triggered` 却返回 `0/1`，证实强制改 DOM 后 0.3s 即被 React 重渲染刷回 `'点击选择'`；
   - 报 `视觉反馈异常` 后只调了无效占位 `_sync_react_state()`，未清场重试当前空。
5. **未找到选项时缺少诊断日志，文本匹配未归一化空白**（`UnipusAI_Helper.py:7215-7229`, `7310`）。

### 1.3 修复方案（问题一）

1. **新增共享辅助函数 `_find_visible_dropdown_menus(driver)` 与 `_dismiss_open_dropdowns(driver)`**：
   - `_find_visible_dropdown_menus(driver)` 只返回**当前真正可见**的下拉菜单容器：
     - 选择器收紧为 `.ant-dropdown:not(.ant-dropdown-hidden) .ant-dropdown-menu, .ant-select-dropdown:not(.ant-select-dropdown-hidden), [role="listbox"]`（**移除**宽泛的 `[class*="dropdown"] li`）；
     - 严格校验 `is_displayed()`、自身及祖先不含 `ant-dropdown-hidden`/`ant-select-dropdown-hidden`、`display !== 'none'`、`visibility !== 'hidden'`、`opacity !== '0'`、`getClientRects().length > 0` 且宽高 > 0。
   - `_dismiss_open_dropdowns(driver)`：若有可见菜单，先发 `Keys.ESCAPE`，0.15s 后若仍在则向页面安全空白处（如 `document.body` 边缘非交互区）派发 `mousedown` + `mouseup` + `click`，最多轮询 0.6s 确认关闭。
   - `DropdownSelectStrategy._peek_dropdown_options()`（`4096-4117` 行）收尾改用 `_dismiss_open_dropdowns(driver)`。
2. **新增 `_open_dropdown_menu(select_wrapper, trigger)`，绑定当前空对应的菜单**：
   - 改 `scrollIntoView({block: 'center', behavior: 'instant'})`（同步到位，等 0.15s）；
   - 点击前先 `_dismiss_open_dropdowns(self.driver)` 并记录打开前可见菜单 `before_menus`；
   - 按序尝试打开（任一策略弹出可见菜单即停，绝不重复点击）：
     1. `trigger.click()`；
     2. `ActionChains(self.driver).move_to_element(trigger).click().perform()`；
     3. JS 对 `trigger`（及内部 `.user-answer-text` 备选）派发 `mousedown` → `mouseup` → `click`。
   - 每次点击后最多等 1.2–1.5s 轮询 `_find_visible_dropdown_menus(self.driver)`，无可见菜单时返回 `None`（绝不保留不可见节点）。
   - 多菜单并存时，优先取相对 `before_menus` **新增**的可见菜单；若仍有多个，按与 `trigger` 的 `getBoundingClientRect()` 坐标距离最近者作为 `active_menu`。
3. **限定作用域到 `active_menu` + 归一化匹配 + 轮询验证**：
   - 仅在 `active_menu` 内查找可见选项（`.ant-dropdown-menu-item, .ant-select-item-option, [role="option"], li[class*="option"]`），不再全局盲搜；
   - 文本归一化：`re.sub(r'\s+', ' ', (s or '').replace('\u00a0', ' ')).strip().casefold()`；同时读取 `opt.text`、`title`、`textContent`；按「精确相等 → 去字母序号精确相等 → 子串包含 → 按 `option_index` 序号」顺序匹配；
   - 选项点击：`opt.scrollIntoView({block: 'nearest'})` 后依次尝试 `opt.click()` → `ActionChains` → JS click；
   - 轮询验证（1.2s 内每 0.15s 读 `select_wrapper` 的 `.user-answer-text, .ant-select-selection-item`）：若点击后菜单未关且仍为 `'点击选择'`，在同一菜单内补一次 JS `opt.click()` 再检 0.6s。
4. **单空闭环重试 + 去除 `_force_select_by_js()` 的 `click` 副作用**：
   - 单空发生「未找到选项」或「视觉反馈异常（仍为 `'点击选择'`）」时，先 `_dismiss_open_dropdowns()` 再重试当前空（最多 2 次）；仅最终仍失败时才输出错误级 `视觉反馈异常，文本: ...`（避免首次瞬态失败重试成功后误触异常诊断报告）；
   - **删除** `_force_select_by_js()`（`7419-7424` 行）向 `trigger` 派发 `'click'` 的代码，消除把前一个空菜单重新点开的副作用；仅在所有正常打开/点选重试均失败后作为最后兜底，且保持原函数签名与单测契约；
   - 每空结束前确保关闭残留可见菜单。
5. **补齐失败诊断日志**：最终未选中时打印可见菜单数、菜单内前 10 个可见选项文本（每项 ≤ 40 字）、以及当前 `select_wrapper` 显示文本。
6. **（可选顺查）**：核查 `DropdownSelectStrategy.parse()` 耗时 16s 是否因 `find_element` 触发等待，可按需改为 `find_elements` 加速。

---

## 第二部分：写作/简答题正文被时间数字误截断（`NUMBER_PREFIX_PATTERN` / `_extract_answer_by_number` / `_fill_text`）

### 2.1 现象与精确复现

同一份日志第 755–790 行，`Unit 2 · Career skills / Writing task`（仅 1 道写作题、1 个输入框）中，AI 返回了完整规范的 466 字（77 词）商务约见信：

```text
简答题: 1. Dear Ms. Nurul,

I am writing to confirm our bilateral meeting regarding our business cooperation and the latest textile orders. We have agreed to meet on December 15 at 10:00 a.m. at the office of Star Garment Co. Ltd., No. 88 Zhongshan Road, Shanghai, China.

Please feel free to contact me at +86 21 5555 1234 or sales@stargarment.com if you have any questions. I look forward to meeting with you.

Yours sincerely,  
Sales Manager  
Star Garment Co. Ltd.
```

但经 `AnswerExecutor._extract_answer_by_number(answer, 1)` 提取后，**实际写入输入框并提交的只有 169 字（28 词）**：

```text
Dear Ms. Nurul,

I am writing to confirm our bilateral meeting regarding our business cooperation and the latest textile orders. We have agreed to meet on December 15 at
```

在介词 `at` 处戛然而止，时间、地点、联系方式和落款全部被丢弃，平台评分因此只给了 **19 分**。且第 6539 行日志只打印 `ans[:60]`，掩盖了被腰斩的事实。

### 2.2 根因分析

位于 `UnipusAI_Helper.py:5338`、`5761-5793`、`6495-6540`：

```python
NUMBER_PREFIX_PATTERN = r'(?:空\s*)?\d+\s*[.、:：\)\]]|Blank\s*\d+\s*[.、:：\)\]]'
```

```python
next_prefix = rf'(?<![$\w])(?:{cls.ANSWER_LABEL_PATTERN}\s*[：:]\s*)?(?:{cls.NUMBER_PREFIX_PATTERN})'
pattern = rf'(?<![$\w]){label_prefix}{number_prefix}\s*(.+?)(?=\s*{next_prefix}\s*|$)'
```

1. **正文中的时间 `10:00` 被误判成第 10 题题号 `10:`**：`NUMBER_PREFIX_PATTERN` 允许 `\d+:` 在句中任意位置匹配，触发 `next_prefix` 截断；同理，正文中出现 **时间（`9:30`、`10:00`）、比例（`2:1`）、小数（`3.5`）、句末年份（`in 2026.`）** 全部会中招（对比：`_split_numbered_answers` 第 7032 行已加 `\.(?!\d)` 防小数，但 `NUMBER_PREFIX_PATTERN` 和 `_extract_answer_by_number` 未做任何防护）。
2. **`_normalize_answer_labels()` 也会破坏句中数字**：第 5786–5792 行会对正文中间命中的 `\d+:` / `\d+\.` 强行插入换行符，把 `10:00` 或 `3.5` 变成行首。
3. **单题写作/简答页不应被作文内部编号腰斩**：当页面只有 1 道写作/简答题（`len(normal_questions) == 1` 且 `len(q.inputs) == 1`）时，哪怕作文内部自己写了 `1) ... 2) ...` 或 `1. First...\n2. Second...`，也不应按多题切分截断。

> **重要边界提醒**：同一页可能有多道独立的 `TEXT` 简答题（如 `q1.number=1`, `q2.number=2`，各自 `len(q.inputs) == 1`），`AISolver` 第 13518 行会把同一份包含 `1. ...\n2. ...` 的 `ai_response` 传给每一题。因此**不能**仅凭 `len(q.inputs) == 1` 就一律不切分，必须区分「全页单题」与「全页多题」，并把底层正则本身彻底修稳！

### 2.3 修复方案（问题二）

1. **收紧 `NUMBER_PREFIX_PATTERN` 与 `_number_prefix_pattern`**（`UnipusAI_Helper.py:5338`, `5804`）：
   - 禁止把时间/比例（`10:00`、`2:1`）和小数（`3.5`）匹配为题号：
     - 冒号后不能紧跟数字：`[:：](?!\d)`；
     - 英文点号后不能紧跟数字：`\.(?!\d)`（与 `_split_numbered_answers` 对齐，保留 `1. 3.14` 这类题号后有空格再跟小数，或按现有单测 `test_parse_banked_answer_and_split_numbered_answers` 兼容 `空1：3.14`、`1.3.14`）。
   - 限定纯数字题号为合理题号位数（如 `\d{1,2}` 或 `\d{1,3}` 且排除四位年份如 `2026.`）。
   - 同步核查 `_split_numbered_answers()`（`7031-7033` 行），给其中的 `[:：]` 也加上 `(?!\d)`，防止填空题答案中带时间 `10:00` 时把 `10:` 错当成第 10 空。
2. **加固 `_normalize_answer_labels()` 与 `_extract_answer_by_number()`**（`UnipusAI_Helper.py:5761-5793`）：
   - `_normalize_answer_labels()` 仅在命中合法题号（已排除 `10:00`、`3.5`、四位年份）时才补换行，避免破坏正文里的数字。
   - `_extract_answer_by_number(answer, question_number)`：
     - 计算 `next_prefix` 时，不再用宽泛的「句中任意 `\d+[.、:：\)\]]`」，改为：
       - **行首题号**（`(?:^|\n)\s*(?:{ANSWER_LABEL_PATTERN}\s*[：:]\s*)?(?:{NEXT_NUMBER_PREFIX})`），或
       - **同行内递增的下一题号 `question_number + 1`**（以及带 `ANSWER_LABEL_PATTERN` 的题型标签），确保兼容 `1. alpha 2. beta 3. gamma`、`1.A 2.B` 等同行多题格式，同时彻底杜绝正文中间出现 `10:00`、`No. 88`、`in 2026.`、`ratio 2:1`、`3.5` 时被误截断！
     - 当 `answer` 中找不到任何合法的下一题边界时，直接取到文本末尾。
3. **单题写作/简答页直通保护**（`UnipusAI_Helper.py:6495-6540`, `13505-13542`）：
   - 在 `AISolver` 准备 `prepared_items`（`13505-13526` 行）或 `AnswerExecutor._fill_text()`（`6495-6510` 行）中：
     - 当本页只有 1 道普通题（`len(normal_questions) == 1`）且该题为 `QuestionType.TEXT` / `QuestionType.MY_VOICE_TEXT` 且 `len(q.inputs) == 1` 时，标记无需按多题边界切分（例如直接走 `_clean_direct_text_answer(answer)` 去掉开头 `简答题: 1.` / `My voice文字作答: 1.` 前缀并保留完整正文，即便作文内部含 `1. ...\n2. ...` 分点也不会被截断）。
     - 同时确保 `_clean_direct_text_answer()`（`6790-6793` 行）兼容去掉 `简答题: 1.`、`简答题：\n1.`、`1、`、`1)`、`1:` 等合法开头前缀（注意同样加 `[:：](?!\d)` 和 `\.(?!\d)`，避免把开头就是时间/小数的答案误删前缀）。
   - `PublishAnswerExecutor._fill_text()`（`8669-8672` 行）在 `len(q.inputs) <= 1` 时调用 `super()._fill_text(q, answer)`，会自然继承上述修复。
4. **增强 `_fill_text()` 日志可观测性**（`UnipusAI_Helper.py:6539`）：
   - 打印实际写入字数：`print(f"\t题{q.number}（{len(ans)}字）: {ans[:60]}...")`；
   - 若单题场景下提取后 `len(ans)` 明显短于原始回答（例如不足原始去标签后长度的 60% 且原始长度 > 80），额外输出一行提醒日志便于第一时间察觉异常截断。

---

## 第三部分：单测避坑清单与新增测试用例

### 3.1 现有单测兼容约束（务必保持全绿）

1. **`tests/test_task_safety.py:484-522`（下拉相关 4 条）**：
   - `test_every_dropdown_blank_must_be_selected`：patch 了 `ActionChains`、`WebDriverWait`（设 `until.return_value = None`）并 mock `executor._force_select_by_js`。注意保持“无可见菜单时回退或同步更新测试并严守全空成功才返 `True`”的语义。
   - `test_missing_dropdown_answer_prevents_selection`：答案数不足时不调 `execute_script`。
   - `test_dropdown_verification_error_is_not_success`：`driver` 是 `MagicMock()`、`wrapper.find_element` 的 `side_effect` 固定 2 项；所有新加 `execute_script` 返回值须做严格类型检查（如 `isinstance(res, list)`），不要用 truthy 判断。
   - `test_dropdown_dom_text_alone_does_not_confirm_selection`：直接测 `_force_select_by_js(wrapper, 'alpha')`，保留签名与返回值契约。
2. **`tests/test_answer_parsing_and_config.py:113-130`**：
   - `test_parse_banked_answer_and_split_numbered_answers`：确保 `"1. alpha 2. beta 3. gamma"`、`"选词填空：空1：3.14\n空2：2.5"`、`"Blank 1: look up Blank 2: carry on"`、`"first\nsecond"` 全部继续通过。
3. **`tests/test_partial_translation.py:110-133`** 与 **`tests/test_issue75_fixes.py:82-105`**：
   - 确保补全句子翻译裁剪与长文本写入校验继续通过。

### 3.2 新增单元测试与无头 Chrome DOM 夹具

#### 下拉选择填空（建议放 `tests/test_task_safety.py` 或新建 `tests/test_dropdown_select.py`）
1. 隐藏的 `.ant-dropdown-hidden` 与页面无关 `[class*="dropdown"] li` 不阻塞菜单打开判定，触发器未展开时自动切换备选点击策略。
2. **无头 Chrome DOM 夹具（跨空隔离核心回归）**：3 个 `.scoop-select-wrapper` + 挂在 `document.body` 的 3 个 `.ant-dropdown` Portal，共享选项 `Date and venue` / `Purpose of the meeting` / `Contact information`：
   - 场景 A：`_peek_dropdown_options()` 打开空 1 后不响应 ESC，只响应点击空白处关闭；验证 `parse()` 后空 1 已关闭，随后 `_fill_dropdown_select()` 3 个空全部正确选中；
   - 场景 B：空 1 菜单意外保持打开时，处理空 2 不会误点空 1 菜单导致空 2 仍显示 `点击选择`。
3. `_force_select_by_js()` 脚本不再向 `trigger` 派发 `click` 事件。
4. 单空首次点击无反馈时清场重试并成功恢复，不输出错误级「视觉反馈异常」。
5. 选项含换行/多余空白时归一化匹配成功。

#### 写作/简答题正文提取（建议放 `tests/test_answer_parsing_and_config.py`）
1. **核心回归（复现本次 19 分原案）**：把本次日志里含 `10:00 a.m.`、`No. 88`、`+86 21 5555 1234` 的完整商务约见信喂给 `_extract_answer_by_number(ans, 1)` 和 `_fill_text(q, ans)`，断言完整 460+ 字全部保留，不被 `10:` 截断。
2. 含小数（`3.5 percent`）、比例（`a ratio of 2:1`）、年份（`founded in 2026.`）、多处时间（`from 9:30 to 11:45`）的简答题/填空题答案完整保留，不被误截断。
3. 单题写作页内自带编号列表（`简答题: 1. Here are two reasons:\n1. First...\n2. Second...`）在单题直通模式下完整保留。
4. 多题简答页（同一份 `ai_response` 包含 `1. Meet at 10:00 a.m.\n2. Ratio is 2:1.`）仍能准确拆出第 1 题和第 2 题，互不串题。
5. `_parse_banked_answer` / `_split_numbered_answers` 遇到填空答案包含 `10:00`（如 `1. 10:00 2. 14:30`）时仍正确拆成 `['10:00', '14:30']`。

---

## 第四部分：验证与交付清单

1. 全量单元测试（设置 `UNIPUS_TEST_CHROMEDRIVER` 运行无头 Chrome DOM 夹具）：
   ```powershell
   $env:UNIPUS_TEST_CHROMEDRIVER="D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe"
   .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
   ```
2. 重新打包 `dist\UnipusAI-Helper-Redo-FastStartup\UnipusAI-Helper-Redo-FastStartup.exe`：
   - 确认没有任何进程或 shell 停留在 `dist\UnipusAI-Helper-Redo-FastStartup`；
   - 提前备份并恢复其中的 `config.json` 与 `logs\`；
   - 设置 `UNIPUS_DIST_NAME=UnipusAI-Helper-Redo-FastStartup` 构建，并以 `QT_QPA_PLATFORM=offscreen` 运行 `--smoke-test` 验证退出码 `0`。
3. 按 `AGENTS.md` / `docs/handoff/README.md` 新增本次合并修复的工作记录文档，并同步更新 `docs/handoff/README.md` 的状态快照与索引。
4. 保持工作区既有未跟踪调试文件（`_debug/`、`headless_*.py`、`启动U校园助手.bat` 等）及 Claude 刚才尚未提交的登录修复改动完好，不回退、不误清理。
