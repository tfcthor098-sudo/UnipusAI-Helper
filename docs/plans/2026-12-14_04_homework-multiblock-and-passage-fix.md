# 修复方案：作业多题组页面漏题（30 题只认 10 题）与多篇阅读材料错位

- **日期**：2026-12-14
- **基线状态**：`feat/fast-startup-and-study-features` @ `6090fad`（工作区仅有 `GEMINI.md` 未提交修改及若干未跟踪调试/方案文件，动手前先看 `git status`，切勿覆盖或清理）
- **关联运行日志**：`dist/UnipusAI-Helper-Redo-FastStartup/logs/ucampus_2026-12-14_20-42-10.log`（第 1600–1838 行；另第 594–602、699–709、868–879 行涉及学习节奏首框回读为空，第 1571–1599 行涉及课程目录扫描提示）
- **复现任务**：`[作业 1/1] 阅读5-Book 1`（`我的作业` → `待作答`，共 30 题；同根因亦影响 `阅读4-Book 1`、`大学英语I-仔细阅读总复习` 等所有含多题组或多篇阅读材料的作业页）
- **目标读者**：Claude（按本方案实施代码修改、补齐离线单测与无头 Chrome DOM 回归测试、更新 handoff 并重新打包交付）

---

## 一、现象与精确时间线还原

### 1. 主问题（P0）：`[作业 1/1] 阅读5-Book 1` 只解析出 10/30 题且阅读材料完全错位

日志位置：`ucampus_2026-12-14_20-42-10.log` 第 1600–1838 行：

```text
21:05:49 [作业 1/1] 阅读5-Book 1
21:05:53 强制重置章节: homework_阅读5-Book 1_1797253553
21:06:08 内容标识: 320693f410713b4e...
21:06:09 找到 10 道独立选择题
21:06:09 找到 10 个题目容器
21:06:10~15 解析成功: SINGLE_CHOICE × 10
         - 题目 1~5: 1.What does the author say about an insurance comp... ~ 5.What does the author try to do in this passage?
         - 题目 6~10: 1.What does the author say about leadership?... ~ 5.According to the author, what should be avoided ...
21:06:15 阅读节奏测试：898 个词/字，按 220 词/分钟等待 244.9 秒
21:10:20 处理第 1 页题目... / 找到 10 个可见题目 / 共 10 道题目需要回答
21:10:20 新增材料（5559字符），当前共1份上下文
21:10:22 【请求】已向 AI 发送请求（题目提示 2945 字，阅读/音视频材料 5601 字，消息 4 条，附截图 103 KB...）
21:10:26 AI回答: 材料 1 讲的是友谊与健康，与这 10 道题不对应。以下答案根据题干和选项推断，未能按原文核对：
         1.A 2.B 3.C 4.D 5.A 6.C 7.A 8.A 9.D 10.D
21:10:30 本页成功填写 10/10 题
21:10:31 平台提示有未作答题目（还有 20 道题没有作答，确认要提交吗？），已取消提交
```

**关键事实**：
1. 整份作业共 **30 题**（已填 10 题 + 平台弹窗确认「还有 20 道题没有作答」= 30 题），是典型四级/新视野阅读套卷（如 Section A 选词填空 10 题 + Section B 长篇阅读/段落匹配 10 题 + Section C 两篇仔细阅读各 5 题 = 30 题）。
2. 解析器只抓出了 Section C 的 10 道选择题（5 题保险 + 5 题领导力，且 DOM 题号分别是两组 `1.~5.`），完全丢失了前 20 道非选择题，却将 `parser.incomplete` 留为 `False`。
3. 材料提取只抓出了 **1 份 5559 字符（898 词）的「友谊与健康」文章**（即长篇阅读/段落匹配原文），**完全丢弃了「保险」和「领导力」两篇仔细阅读原文**；AI 在回答中明确指出材料不对应、只能靠题干盲猜，程序仍照常填完 10 题并点了提交。幸好 `homework.submit_homework()` 拦截了「还有 20 道题没有作答」弹窗并自动取消，避免了误交残卷。

### 2. 次要现象 A（已自愈，可顺带做 P2 轻量优化）：学习节奏下首框回读为空

日志位置：`ucampus_2026-12-14_20-42-10.log` 第 594–602、699–709、868–879 行：

- `20:45:06`（`Unit 1 · Country profile`，`FillInStrategy` 空 1，4 字）：`逐字输入后回读不一致: 当前长度=0, 期望长度=4, maxlength=无, 已聚焦=True; 输入框为空` → JS 兜底成功 → **空 2~8 全部首次逐字输入即通过，最终得 100 分**（且 `20:43:08` 实测验证旧版直答重做修复已生效！）。
- `20:47:50`（`Unit 1 · Case 1 · Analyzing the case`，`TextInputStrategy` 题 1，219 字）：逐字打 73 秒后回读 `当前长度=0, 已聚焦=True; 输入框为空`，整段 `send_keys` 重试也未匹配 → `长文本输入未匹配，重试 JS 同步值` 成功 → **题 2（171 字）首次逐字输入即通过**。
- `20:52:53`（`Unit 1 · Case 2 · Analyzing the case`，`TextInputStrategy` 题 1，216 字）：完全相同，题 1 走 JS 兜底成功，**题 2（175 字）首次逐字输入即通过**。

**规律结论**：此前 `2026-12-14_paced-typing-write-fallback` 的诊断终于抓到了实测规律——**3/3 均不是 `maxlength`、不是空白规范化、不是截断，而是每次 `_question_screenshot()`（`window_guard.allow_capture` + `Emulation.setDeviceMetricsOverride/clearDeviceMetricsOverride`）之后的「第 1 个输入框」在最小化窗口下 `send_keys` 全部被吞（`value == ""`），经 `set_value_via_js(..., dispatch_blur=True)` 后同页第 2~N 个输入框立刻恢复正常**。目前已有 JS 兜底保底不致失败，但每遇到长文本题 1 会先盲打 70+ 秒空值并多出一条 `[提醒]` 日志。

### 3. 次要现象 B（非程序缺陷，无需改业务逻辑）：`21:04:49` 异常诊断报告 #1

- `21:02:52` 刚登录第二个账号（`185••••6558`），浏览器停在首页或作业页、尚未打开课程目录，用户点击了「扫描课程」；`course_catalog._scan_course_directory`（第 387 行）等待 `[class*="unitTabScrollContainer"]` 5 秒超时后由 `workbench_controller._run_operation`（第 565 行）抛出 `RuntimeError("没有找到课程任务。请先在浏览器中打开课程目录，再重新扫描。")`。45 秒后用户改点「扫描我的作业」成功扫出 18 项作业。
- 此条属于正常的用户引导提示，不是代码 bug；本方案聚焦修复作业多题组与材料错位，不顺手改动 `workbench_controller.py` 的报错路径。

---

## 二、根因分析与代码位置

结合本地既有真实作业页快照 `_debug/headless_homework.json`（第 1563–1635 行），U校园「我的作业」（`/app/homework/my-homework/do/<id>`）采用 `unipus-test-layout` 整卷布局：

```html
<div class="question-common-abs-question-container">
  <section class="unipus-test-layout pc-container">
    <div class="container-homework-header test-header">... 提 交 ...</div>
    <section class="unipus-test-layout content-wrap">
      <main class="unipus-test-layout-content pc-content-container">
        <div class="question-wrap">
          <span class="order-<qid>-1~10">1~10.</span>
          <div class="question-basic question-abs-question ques-<qid>">
            <div class="layout-container">
              <div class="layoutBody-container vertical has-material has-reply">
                <div class="layout-material-container">
                  <div class="question-common-abs-material">...</div>
                </div>
                <div class="layout-reply-container">...</div>
              </div>
            </div>
          </div>
          <!-- 后续大题块依次平铺在同一个 .question-wrap 下 -->
        </div>
      </main>
      <aside class="slide-wrap">... .order-item / .item-undone ...</aside>
    </section>
  </section>
</div>
```

一页内平铺多个 `.question-basic.question-abs-question`（各自带独立 `.layout-container`、独立材料和独立题型），而现有老播放器代码默认「一页只有 1 个大题块 + 1 篇材料 + 1 种题型」，导致 4 处连环缺陷：

### 根因 1：`QuestionParser._find_containers()` 全局按单一题型短路，丢弃同页其他大题
- **位置**：`unipus_helper/question_parser.py` 第 243–420 行（短路点在第 319–337 行）。
- `_find_containers()` 在 `self.driver` 上做全局瀑布判断：只要全页有 ≥ 2 个 `.question-common-abs-reply > .question-common-abs-choice`，第 337 行立刻 `return reply_containers`，排在其后的选词填空（第 339 行 `banked_containers`）与段落匹配/填空/下拉（第 380 行 `.layout-container`）**全部跳过**。
- 即使不在此短路，直接走第 380 行也有两处坑：
  1. `StandardChoiceStrategy.can_parse()`（`unipus_helper/parser_strategies/choice.py` 第 167–170 行）遇到一个容器内有 `len(choices) > 1` 会返回 `False`（它要求每个 `.question-common-abs-reply` 单独作为容器）；
  2. `question_parser.py` 第 385–386 行只认 `.question-inputbox, .option, .fe-scoop, textarea` 和 `input[type="text"]`，**漏掉了 `ParagraphMatchingStrategy` 的 `.question-common-abs-textmatch .input-wrapper`（`<input class="textbox">` 未必带 `type="text"` 属性）和 `.comp-abs-input input`**。
- 此外 `_parse_all_once()`（第 177–211 行）只检查「返回容器内部」的解析失败，从不检查页面上是否还有未被任何已解析容器覆盖的作答控件，因此丢了 20 题依然 `incomplete=False`。

### 根因 2：`PageFlowMixin._extract_passage()` 命中页面第 1 篇材料即返回，多篇阅读材料全丢/错位
- **位置**：`unipus_helper/solver/page_flow.py` 第 1170–1190 行。
- 遍历 `.question-common-abs-material` 遇到第一个 `len(text) > 200` 的节点就 `return text`。在 `阅读5-Book 1` 中，第 1 个长材料是长篇阅读的「友谊与健康」（5559 字），后面的「保险」「领导力」文章根本没被读取。
- 即使全页都是单选题（如 `大学英语I-仔细阅读总复习`），AI 也永远只拿到第 1 篇文章，后面几篇全部盲猜。

### 根因 3：混型大题不可塞进同一次 AI 调用，且 3 个策略在多块/真实 DOM 下有隐蔽缺陷
- **混型编号冲突**（`unipus_helper/solver/page_flow.py` 第 811–824 行 `_prepare_answer`）：`PARAGRAPH_MATCH`、`BANKED_CLOZE`、`FILL_IN`、`DROPDOWN_SELECT` 都要求模型输出 `1.xxx 2.xxx ...` 并把整段 `ai_response` 交给各自执行器解析；而 `SINGLE_CHOICE` 同样输出 `1.A 2.B ...`。若将它们合在同一次 `ai_client.ask()` 中，编号完全冲突、必然串题；同时整页截图高度被截断在 `6000px`（`media.py:157`）。
- **策略缺陷 1 — `ParagraphMatchingStrategy._paragraph_material()` 遇到 `<p>` 分段会丢失全文**（`unipus_helper/parser_strategies/matching.py` 第 31–44 行）：
  ```js
  var title = scope.querySelector('.component-htmlview > p');
  if (title) out.push((title.innerText || title.textContent || '').trim());
  var ol = scope.querySelector('ol');
  if (ol) { ... }
  if (!out.length) out.push((scope.innerText || scope.textContent || '').trim());
  ```
  当段落匹配材料使用多个 `<p>`（而非 `<ol><li>`）渲染段落时，第 32 行先把第 1 个 `<p>` 推入 `out` 使 `out.length === 1`，随后 `ol` 为 `null`，第 44 行 `if (!out.length)` 不再执行，整篇几千字文章只剩第一行标题！
- **策略缺陷 2 — `BankedClozeStrategy` 判定与解析不一致**（`unipus_helper/parser_strategies/fill.py` 第 28 行 vs 第 60 行）：`can_parse` 接受 `.comp-abs-input input`，但 `parse` 只查 `.fe-scoop`，遇到只有 `.comp-abs-input input` 的选词填空会返回 `inputs=[]` 导致解析失败。
- **策略缺陷 3 — 多个策略在 `directions` 为空时直接 `driver.find_element(...)` 读全页首个指示**：`StandardChoiceStrategy._is_listening_choice_page` / `_is_video_choice_page`（`choice.py:141, 154`）、`MatchingStrategy._page_direction`（`matching.py:113`）、`ListeningFillInStrategy.can_parse`（`fill.py:126`）在多题组页面会跨大题串用第一个大题的指示（尤其是 `choice.py:146` 把 `'passage'` 当听力关键词，容易误把阅读单选判成 `LISTENING_CHOICE`）。

---

## 三、详细修复方案

核心思路：**当页面存在多个独立大题块（`len(blocks) >= 2`）时，按大题块「全量预解析（Fail-Fast）→ 逐块隔离材料与对话上下文 → 逐块调用 AI 并填写 → 全部大题块成功后再统一提交」**；普通单块课程页走完全不变的原路径，零回归风险。

### 改动 1：`unipus_helper/question_parser.py` — 大题块发现、作用域解析与未覆盖控件守卫

1. **新增 `find_question_blocks(self) -> List[Any]`**：
   - 先找可见的 `.question-wrap .question-basic.question-abs-question`（以及 `.question-wrap > .question-basic`），用 DOM 祖先去重（排除嵌套在另一个块里的元素）；若 `len >= 2`，直接返回这些大题块（覆盖全部 `unipus-test-layout` 作业/测试页，包括 `阅读5-Book 1`、`听力5-Book 1`、`仔细阅读总复习`）。
   - 若不足 2 个，再做通用兜底：找可见的顶层 `.layout-container`（排除互相嵌套，且每个块内存在可见 `ANSWER_WIDGET_SELECTORS` 或 `has_visible_dropdown`）；仅当 `len >= 2` 且满足以下任一条件时返回：
     - 页面存在 ≥ 2 个可见 `.question-common-abs-material`；或
     - 同时存在 `.question-common-abs-choice` 与非选择类作答控件（`.fe-scoop` / `.question-common-abs-textmatch` / `.option-wrapper` / `textarea` / 可见下拉）。
   - 其他情况返回 `[]`（单块课程页完全不触发多块分支）。
   - 新增辅助静态方法 `block_label(driver, block, index: int) -> str`：只读查找 `block` 前一个同级 `span[class*="order-"]` 的文本（如 `1~10.`、`21~25.`），取不到时返回 `f"第{index}大题"`，仅用于日志展示。

2. **`_find_containers(self, root=None)` 与 `_extract_directions_from_page(self, root=None)` 支持作用域参数**：
   - `scope = root if root is not None else self.driver`。
   - **兼容关键点**：在 `_parse_all_once(self, root=None)` 中，当 `root is None` 时调用**无参** `self._find_containers()`（不要传 `None`），以兼容现有单测里 `parser._find_containers = lambda: [...]` 的 monkeypatch；仅当 `root is not None` 时调用 `self._find_containers(root)`。
   - `root is not None` 时：
     - 跳过 `_is_discussion_board_page()` 全页检测；
     - `_extract_directions_from_page(root)` 仅在 `root` 内部查 `.layout-direction-container .component-htmlview` / `.abs-direction .content` / `.direction-container`，绝不回退读 `self.driver`；
     - `_find_record_containers(root)` 传 `find_record_buttons(self.driver, scope=root)`；
     - 全部 `self.driver.find_elements(...)` 改为 `scope.find_elements(...)`，`WebDriverHelper.safe_find_elements(self.driver, ..., parent=root)`；
     - 在 `.layout-container` 步（第 380 行）和 `.layoutBody-container` 步，若 `root` 本身就带该 class，把 `root` 自身也纳入候选列表（`find_elements` 只找后代、不含自身）。
   - **补全第 385 行 `.layout-container` 内容选择器**：
     增加 `.question-common-abs-textmatch .input-wrapper`, `.comp-abs-input input`, `input.textbox`，避免 `ParagraphMatchingStrategy` 与无 `type="text"` 的输入框被跳过。

3. **新增 `parse_block(self, block) -> Tuple[List[Question], str]` 与 DOM 诊断**：
   - 调用 `_parse_all_once(root=block)`（同样包 `StaleElementReferenceException` 重试）。
   - 若返回的 `questions` 为空，且 `self._has_answer_widgets(block)` 或 `has_visible_dropdown(self.driver, block)` 为真：
     - 强制置 `self.incomplete = True`；
     - 打印一行简洁的 DOM 诊断（该块 class、命中的 `ANSWER_WIDGET_SELECTORS` 子集、前 120 字纯文本），便于万一出现全新题型时一眼定位。
   - 在 `_parse_all_once(root=None)` 单页路径末尾也加轻量化守卫：若 `self.incomplete` 仍为 `False` 且真实页面存在可见的未覆盖大题块（`blocks = self.find_question_blocks()` 中有含作答控件的块与已解析容器无包含关系），置 `self.incomplete = True` 并打诊断日志。

### 改动 2：`unipus_helper/parser_strategies/` — 修复 3 处策略缺陷

1. **`unipus_helper/parser_strategies/matching.py` — 修复 `ParagraphMatchingStrategy._paragraph_material()` 丢全文**：
   - 修改 JS（第 27–46 行）：
     ```javascript
     var root = arguments[0];
     var scope = root.querySelector('.layout-material-container') || root;
     var out = [], letters = [];
     var ol = scope.querySelector('ol');
     var lis = ol ? [].filter.call(ol.children, function (n) { return n.tagName === 'LI'; }) : [];
     if (lis.length) {
         var title = scope.querySelector('.component-htmlview > p');
         if (title) out.push((title.innerText || title.textContent || '').trim());
         for (var i = 0; i < lis.length; i++) {
             var L = String.fromCharCode(65 + i);
             letters.push(L);
             out.push(L + '. ' + (lis[i].innerText || lis[i].textContent || '').trim());
         }
     } else {
         var full = (scope.innerText || scope.textContent || '').trim();
         if (full) out.push(full);
         // 尝试从段落开头提取 [A] / A) / A. 段落字母（至少 3 个连续字母才采信，否则留空走 A..O 默认池）
     }
     return {text: out.join('\n'), letters: letters};
     ```
   - `MatchingStrategy.can_parse()`（第 120–125 行）：优先用 `container` 内查找方向文本；只有当 `container` 既无内嵌方向也不在 `.question-basic` 内时，才回退读 `self._page_direction(driver)`。

2. **`unipus_helper/parser_strategies/fill.py` — 补齐 `BankedClozeStrategy` 与隔离 `ListeningFillInStrategy`**：
   - `BankedClozeStrategy.parse()`（第 60–94 行）：当 `scoops = container.find_elements(By.CSS_SELECTOR, '.fe-scoop')` 为空时，兜底取 `container.find_elements(By.CSS_SELECTOR, '.comp-abs-input input')` 作为输入框列表，逐个取所在 `<p>` / 父块文本作 `context`，构造完整 `inputs` 与 `banked_blanks`。
   - `ListeningFillInStrategy.can_parse()`（第 125–137 行）：优先在 `container` 内读方向文本，若 `container` 处于 `.question-basic` 内且内部无方向文本，不跨块读全页首个方向；若块内无 `<audio>`/`<video>`，也不走听力填空。

3. **`unipus_helper/parser_strategies/choice.py` — 防止 `StandardChoiceStrategy` 跨块误判听力题**：
   - `_is_listening_choice_page(driver, directions, container=None)` / `_is_video_choice_page(...)`：
     - 若 `directions` 为空，先尝试在 `container` 所属大题块（`ancestor::div[contains(@class, "question-basic") or contains(@class, "layout-container")][1]`）内查找方向，而不是无条件 `driver.find_element(...)` 读全页首个方向；
     - 当方向文本含 `read` 且页面/所属大题块内无 `<audio>` 时，即使出现 `'passage'` + `'choose'`，也不应判为 `LISTENING_CHOICE`（保持 `SINGLE_CHOICE`）。

### 改动 3：`unipus_helper/solver/page_flow.py` — 作用域材料提取 + 多大题块逐块处理

1. **升级 `_extract_passage(self, root=None) -> str`**（第 1170–1190 行）：
   - 保持签名向后兼容（`root=None` 可省略）。
   - `scope = root if root is not None else self.driver`，`min_len = 80 if root is not None else 200`。
   - 遍历候选选择器（`.question-common-abs-material`, `.text-material-wrapper`, `.reading-passage`, `.passage-content`），跳过含 `<video>` 的节点，以及「包含 `.audio-material-wrapper` 且不含 `.text-material-wrapper`」的纯音频提示壳。
   - 收集所有去重后的有效文本片段（若后一段已被更长片段包含则去重）：
     - 若仅 1 段：直接返回该段（**与旧版完全逐字一致，不改哈希**）；
     - 若有多段：用 `"\n\n---\n\n".join(parts)` 返回（兜底场景下也不再丢掉第 2~N 篇材料）。

2. **新增 `_find_page_blocks(self) -> List[Any]`**：
   - 调用 `getattr(self.parser, 'find_question_blocks', None)`；若不可调用或返回值不是 `list`/`tuple` 或 `len < 2`，返回 `[]`。
   - **关键**：这样在 `solver_stub()` 等所有 `MagicMock` 单测中自动返回 `[]`，零干扰现有 77 项 `test_page_flow_paths.py` 用例！

3. **改造 `_process_tab_page(self, run: _TabRun)` 并新增 `_process_multi_block_page(self, run: _TabRun, blocks: List[Any])`**：
   - `_process_tab_page` 在 `_prepare_tab_page(run)` 返回 `None` 后检查 `blocks = self._find_page_blocks()`：
     - 若 `len(blocks) >= 2`：执行 `step = self._process_multi_block_page(run, blocks)`；若 `step is not None` 返回 `step`，否则按常规继续 `_go_to_next_page` → `_submit_or_finish_tab`。
     - 若 `len(blocks) < 2`：完全走原有阶段列表，一行不变！
   - `_process_multi_block_page(self, run: _TabRun, blocks: List[Any])` 执行流程：
     1. **全量预解析（Fail-Fast）**：
        - 遍历 `blocks`，对每个 `block` 调用 `qs, dirs = self.parser.parse_block(block)`；
        - 只要任一 `block` 导致 `self.parser.incomplete` 为真，或（无题目但块内有作答控件/可见下拉）：
          - 登记已解析题目与 `coverage="本页有大题块未能识别，列表不完整。"`；
          - 打印明确日志：`第 {idx}/{len(blocks)} 大题（{label}）未能完整解析，停止当前任务（不提交）`；
          - 立即 `return False`（绝不浪费 AI 额度、绝不交残卷）。
        - 汇总整页签名 `run.current_signature = self._generate_questions_signature(all_questions)`，执行翻页防重复检查（`run.page_num > 1` 且签名相同返回 `False`），更新 `run.last_questions_signature` 与 `self._last_question_types`，调用 `self._harvest_vocabulary()`。
     2. **按大题块逐块作答**：
        - 打印 `检测到多题组页面（共 {len(blocks)} 个大题块，合计 {len(all_questions)} 题），按大题块逐块作答...`。
        - 对每个大题块 `(idx, block, block_qs, block_dir, block_label)`：
          - `if self._should_stop(): return False`；
          - 若 `not block_qs`（例如纯说明块且无作答控件）：跳过；
          - 构造块级 `_TabRun`（`block_run`），其中：
            - `block_run.questions = block_qs`、`block_run.directions = block_dir`；
            - `block_run.location = f"第{run.page_num}页·{block_label}"`（每个大题块独立登记进度键，互不覆盖）；
            - 新增布尔字段 `block_run.scoped_material = True`（供 `_prepare_ai_context` 识别：已由大题块按需注入本块材料，**不再调用全页 `_extract_passage()`**，防止把别的大题材料又塞进来！）；
          - **本块材料提取与上下文隔离**：
            - `block_passage = self._extract_passage(root=block)`；
            - 若 `block_passage` 非空且 `not self._wait_for_reading_passage(block_passage)`：返回 `False`；
            - 保存外层 `ai_client` 的 `(material_messages, conversation_history, accumulated_passages)` 并在 `try ... finally` 中恢复：
              - `self.ai_client.conversation_history = []`（大题块之间对话隔离，不互相污染）；
              - 若 `block_passage` 非空：重置本块 `material_messages = []`、`accumulated_passages = set()`；若本块待答普通题的 `q.text` **尚未**内嵌 `block_passage[:120]`（如仔细阅读单选），则调用 `self.ai_client.add_passage_if_new(block_passage)`（注意：因前面已做 `_wait_for_reading_passage`，`_paced_passages` 已记录哈希，不会重复等待阅读节奏！）；若 `q.text` 已内嵌全文（如 `PARAGRAPH_MATCH`、`BANKED_CLOZE`），则不重复塞进 `material_messages`；
              - 若 `block_passage` 为空（如 `听力5-Book 1`）：保留外层 `orig_materials` 中的音视频转写材料副本，不清空！
          - 依次运行块内阶段：`_run_special_handlers(block_run)` → `_split_page_questions(block_run)` → `_answer_record_questions(block_run)` → `_answer_normal_questions(block_run)` → `_submit_self_check_page(block_run)`；
            - 任意阶段返回 `False`（含 `skipped_no_ai` 等）→ 立即返回 `False`（不提交）；
            - 若阶段返回 `True`（如纯视频/讨论区提前完成），按返回处理。
          - 汇总回外层 `run`：
            - `run.total_answered += block_run.total_answered`
            - `run.total_questions += block_run.total_questions`
            - `run.total_record_skipped += block_run.total_record_skipped`
            - `run.filled_keys.update(block_run.filled_keys)`
            - `run.special_handled = run.special_handled or block_run.special_handled`
            - `run.all_self_submitting = False`（除非所有块均为自提交录音题）
        - 全部大题块成功完成，返回 `None` 进入 `_go_to_next_page` → `_submit_or_finish_tab`。
   - **同步登记 `REAL_METHODS`**：将 `_find_page_blocks`、`_process_multi_block_page` 加入 `tests/test_task_safety.py` 的 `REAL_METHODS`。

### 改动 4：`unipus_helper/homework.py` — 提交前只读打印右侧题卡完成度（纯诊断）

- 在 `submit_homework()` 点击「提交」之前，执行一小段只读 JS 查询 `.slide-wrap .order-item` 与 `.slide-wrap .order-item.item-undone`：
  - 若查询返回合法 dict 且 `total > 0`，打印 `作业题卡检查：共 {total} 题，已作答 {total - undone} 题，未作答 {undone} 题`；
  - 若查不到（或测试中 `FakeSubmitDriver` 返回 `None`），静默跳过，不做硬拦截（最终拦截仍以平台 `unanswered` 弹窗为准，零误拦风险）。

### 改动 5（可选 P2，与主修解耦）：`unipus_helper/executor/text.py` & `unipus_helper/web_helper.py` — 首框吞键早检与诊断

- `_describe_text_mismatch`（`executor/text.py:163`）增加 `document.hasFocus()` 输出，便于彻底确认最小化/截图后窗口焦点状态；
- `WebDriverHelper.simulate_typing`（`web_helper.py:259-270`）在节奏模式（`char_interval > 0` 且 `len(text) >= 6`）下：打完第 2 个字符（`index == 1`）后只读检查一次 `element.get_attribute('value')`；若此时仍为空字符串（命中本次日志 3/3 的首框吞键），执行一次轻量唤醒（`blur` + `ensure_focused` + 重输前 2 字符），随后继续按原 `char_interval` 逐字打完剩余字符（**严格保留学习节奏时长**，不偷跑）。若依然无法通过 `send_keys` 写入，结束后照旧走现有 JS 兜底。

---

## 四、现有单测避坑清单

1. **`tests/test_solver_wiring.py`**：
   - `PageFlowMixin` 新增的辅助/阶段方法（如 `_find_page_blocks`、`_process_multi_block_page`）不要与其他 mixin 重名；需要经 `self` 在 `solver_stub()` 下走真实逻辑的，务必登记进 `tests/test_task_safety.py` 的 `REAL_METHODS`。
   - 优先使用 `self.xxx(...)` 而不是 `AISolver.xxx(self, ...)`，若新增模块使用 `AISolver.xxx` 必须声明模块级 `AISolver = None` 并在 `solver/solver.py` 末尾赋值。
   - 同步核对 `scripts/solver_method_map.py` 的自动断言（`SolverMethodMapScriptTests` 会比对静态解析与运行时类方法）。
2. **`tests/test_page_flow_paths.py`（77 项）**：
   - `solver_stub()` 将 `solver.parser` 设为 `MagicMock()`。`_find_page_blocks()` 必须检查 `isinstance(blocks, (list, tuple)) and len(blocks) >= 2`，否则在所有 mock 测试中可能误入多块分支。
   - `test_official_answers_skip_ai_context`（第 340 行）严格断言 `self.solver._extract_passage.call_count == 1`；单块路径切勿增加额外的 `_extract_passage()` 调用。
   - `test_legacy_question_progress.py` 与 `test_page_flow_paths.py` 断言单块页面进度键前缀为 `'第1页'`，单块路径保持不变。
3. **`tests/test_task_safety.py`（第 292、625、645 行）**：
   - 现有测试把 `parser._find_containers` 替换成**无参 lambda**（`parser._find_containers = lambda: [...]`）。`_parse_all_once(root=None)` 在 `root is None` 时必须调用 `self._find_containers()`（不传参数），仅在 `root is not None` 时调用 `self._find_containers(root)`。
4. **`tests/test_homework.py`**：
   - `FakeSubmitDriver.execute_script` 只对 `_SUBMIT_BUTTON_JS` 和 `_VISIBLE_DIALOG_JS` 返回结构，其他脚本返回 `None`。新增题卡只读查询必须容忍返回 `None` 或非 dict。
5. **仓库换行符规范**：
   - 全部新增/修改文件保持 LF（`\n`），写文件脚本务必带 `newline='\n'`。

---

## 五、新增回归测试用例清单

### 1. 离线单元测试（建议新增 `tests/test_multiblock_homework.py`）

1. **`test_reading_homework_four_blocks_isolated_materials_and_all_30_questions`**：
   - 模拟 `阅读5-Book 1` 的 4 个大题块：Block 1（Banked Cloze 10 空）、Block 2（Paragraph Matching 10 空 + 5559 字「友谊与健康」）、Block 3（5 道单选 + 「保险」原文）、Block 4（5 道单选 + 「领导力」原文）。
   - 断言：4 个大题块全部解析（共 30 题）；Block 3 问 AI 时 `material_messages` 仅含「保险」原文、不含「友谊与健康」与「领导力」；Block 4 仅含「领导力」原文；Block 2 因 `q.text` 已内嵌文章不重复塞进 `material_messages`；每个大题块独立调用 AI（无编号冲突）；4 块全部填完后才调用 `submit_homework` 一次。
2. **`test_unparsed_block_aborts_fail_fast_without_ai_or_submit`**：
   - 4 个大题块中某 1 块含未知作答控件导致 `parse_block` 解析失败 / `incomplete=True`。
   - 断言：预解析阶段直接返回 `False`，`ai_client.ask` 调用 0 次，`submit_homework` 调用 0 次，日志打印未解析大题诊断与 `coverage` 说明。
3. **`test_listening_homework_multiblock_preserves_audio_transcripts`**：
   - 模拟 `听力5-Book 1`（3 个大题块，每个块 `.question-common-abs-material` 只有音频壳、无文字阅读材料；外层已有音频转写上下文）。
   - 断言：逐块处理时保留外层音频转写材料，3 块（3+4+3=10 题）全部正常作答并提交。
4. **`test_extract_passage_collects_all_unique_passages_when_unscoped`**：
   - `_extract_passage()`（无 `root`）在单篇材料时逐字返回原文；在多篇材料时用 `\n\n---\n\n` 合并全部唯一材料，跳过 `<video>` 和纯 `.audio-material-wrapper`。
5. **`test_paragraph_matching_p_tags_without_ol_keeps_full_passage`**：
   - 验证修复后的 `ParagraphMatchingStrategy._paragraph_material`：当 `.component-htmlview` 下全是 `<p>`（标题 + A~J 段落、无 `<ol>`）时完整保留全文而非只剩第 1 个 `<p>`；当存在 `<ol><li>` 时仍保留标题 + A/B/C 编号行为。
6. **`test_banked_cloze_falls_back_to_comp_abs_input`**：
   - 仅有 `.option-wrapper .option` + `.comp-abs-input input`（无 `.fe-scoop`）时，`BankedClozeStrategy.parse()` 正确返回非空 `inputs` 与 `banked_blanks`。
7. **`test_standard_choice_reading_passage_not_misclassified_as_listening`**：
   - 多块页面中，Block 1 方向含 listening、Block 2 方向含 `"Read the passage and choose"` 且无 `<audio>` 时，Block 2 解析为 `SINGLE_CHOICE` 而非 `LISTENING_CHOICE`。
8. **`test_single_block_page_keeps_legacy_path_and_location`**：
   - 只有 1 个 `.layout-container` 时 `_find_page_blocks()` 返回 `[]`，完全走原单页路径且进度位置仍为 `'第1页'`。

### 2. 无头 Chrome 真实 DOM 夹具测试（复用 `UNIPUS_TEST_CHROMEDRIVER`）

- 构造真实 HTML 夹具（`unipus-test-layout` + `.question-wrap` + 4 个 `.question-basic.question-abs-question`）：
  - Block 1：`.option-wrapper .option` + 10 个 `.fe-scoop input`；
  - Block 2：`.question-common-abs-material`（纯 `<p>` 标题 + A~J 段落）+ 10 个 `.question-common-abs-textmatch .input-wrapper input.textbox`（**刻意不写 `type="text"`**）；
  - Block 3：`.question-common-abs-material`（Insurance 短文）+ 5 个 `.question-common-abs-reply > .question-common-abs-choice`（题号 `1.~5.`）；
  - Block 4：`.question-common-abs-material`（Leadership 短文）+ 5 个 `.question-common-abs-reply > .question-common-abs-choice`（题号 `1.~5.`）；
- 在真实无头 Chrome 中运行 `QuestionParser.find_question_blocks()`、`parse_block()` 与 `AISolver._extract_passage(root=block)`，验证：
  - 4 个大题块均被检出（按 DOM 顺序）；
  - Block 1 → `BANKED_CLOZE`（10 空）、Block 2 → `PARAGRAPH_MATCH`（10 空，且 `q.text` 含全部 A~J 段落正文）、Block 3 → 5 道 `SINGLE_CHOICE`、Block 4 → 5 道 `SINGLE_CHOICE`；
  - 各块 `_extract_passage(root=block)` 精确返回各自文章、互不串扰；
  - 删去任一策略支持后，`parse_block` 正确置 `incomplete=True`。

---

## 六、验证与交付清单

1. **定向与全量单测**：
   - 运行 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_multiblock_homework.py" -v`；
   - 设置 `UNIPUS_TEST_CHROMEDRIVER` 后运行全量 `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`，确认全部通过（含 `test_solver_wiring.py`、`test_page_flow_paths.py`、`test_task_safety.py`、`test_homework.py` 及全部无头 Chrome DOM 测试）。
2. **反证测试有效性**：临时撤掉多块材料隔离或 `ParagraphMatchingStrategy` 修复，确认新增用例红灯失败，再恢复通过。
3. **工作区与换行检查**：
   - 检查 `git status` / `git diff --stat`，确认未触碰 `GEMINI.md` 及用户未跟踪脚本，新增/改动文件均为 LF。
4. **文档同步**：
   - 在 `docs/handoff/` 新增工作记录，并更新 `docs/handoff/README.md` 的「当前项目状态快照」与「工作记录索引」；若 `PageFlowMixin` 阶段结构有调整，同步更新 `docs/CODEBASE_GUIDE.md`。
5. **重新打包与冒烟**：
   - 备份发布目录 `dist\UnipusAI-Helper-Redo-FastStartup` 中的 `config.json` 与 `logs\`；
   - 执行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 重打 exe，确认 `config.json` 保留且 `--smoke-test` 通过。
6. **待用户真机实测项**：
   - 用真实账号重跑「我的作业 → `阅读5-Book 1`」（以及 `大学英语I-仔细阅读总复习` / `阅读4-Book 1`），核对日志出现：
     - 「检测到多题组页面（共 N 个大题块，合计 30 题）」；
     - 每个大题块独立调用 AI 且 AI 不再报「材料与题目不对应」；
     - 提交前「作业题卡检查：未作答 0 题」并顺利提交。
