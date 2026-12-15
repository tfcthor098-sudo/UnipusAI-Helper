# 修复方案：「我的作业」多题组页面漏识别 1~10 题（选词填空 `AbsMaterialBankedCloze`）

- **日期**：2026-12-15
- **基线状态**：`feat/fast-startup-and-study-features` @ `88bbd46`（工作区存在未提交改动：写作题质量提示词改动 `unipus_helper/{writing_rules,prompt_builder}.py`、`unipus_helper/solver/reading_context.py`、`tests/test_writing_requirements.py`、`docs/CODEBASE_GUIDE.md`、`docs/handoff/{README,2026-12-15_05_writing-quality-prompts}.md`，以及 `GEMINI.md` 与 `docs/plans/` 归档移动；**动手前先跑 `git status` / `git diff`，绝不覆盖或回退既有未提交改动**）
- **关联运行日志**：`dist/UnipusAI-Helper-Redo-FastStartup/logs/ucampus_2026-12-15_11-51-31.log`（第 35–175、427–438 行）
- **复现任务**：`[作业 1/1] 阅读5-Book 1`（`https://ucloud.unipus.cn/app/homework/my-homework/do/1018593662245284345`，共 30 题：1~10 选词填空 + 11~20 段落匹配 + 21~25 仔细阅读 + 26~30 仔细阅读）
- **验证手段**：结合 U校园作业页实际前端资源（`question-ca740896.js` + `864-8b749241.js`）还原真实 DOM，并在本地无头 Chrome（ChromeDriver）中运行 `QuestionParser` 完整复现与验证。
- **目标读者**：Claude（按本方案实施代码修改、补齐离线与无头 Chrome 回归测试、更新 handoff 并重新打包交付）

---

## 一、现象与时间线还原

日志位置：`dist/UnipusAI-Helper-Redo-FastStartup/logs/ucampus_2026-12-15_11-51-31.log`：

```text
[11:51:59] [作业 1/1] 阅读5-Book 1
[11:52:18] 内容标识: 1304295b9d6db846...
[11:52:19] 解析第 1/3 大题（11~20题）...
[11:52:19] 找到 1 个有效题目容器（layout-container） -> 使用策略: FillInStrategy -> 填空题（共10个空）
[11:52:35] 解析第 2/3 大题（21~25题）... -> 找到 5 道独立选择题 -> SINGLE_CHOICE × 5
[11:52:38] 解析第 3/3 大题（26~30题）... -> 找到 5 道独立选择题 -> SINGLE_CHOICE × 5
[11:52:41] 检测到多题组页面（共 3 个大题块，合计 11 题），按大题块逐块作答...
[11:52:41~12:01:38] 依次填完 11~20、21~25、26~30（本页合计填写 11 题）
[12:01:39] 作业题卡检查：共 30 题，已作答 15 题，未作答 15 题
[12:01:39] 注意：题卡显示还有 15 题未作答，请先补全再提交
[12:01:39] 已作答完毕，按限制不自动提交：请在浏览器作答页核对答案后手动点击「提交」
```

**关键事实**：
1. 整份作业共有 **4 个大题块（30 题）**，但程序只发现了 **3 个大题块**：`11~20题`、`21~25题`、`26~30题`。
2. **`1~10题` 从头到尾没有进入 `parse_block()`**，既没有被解析，也没有触发 `大题块诊断` / `incomplete` 拦截；右侧题卡 1~10 全部保持空白（未作答），11~30 已作答。
3. 旁证记录（供参考，不混入无关改动）：
   - `11~20题` 实际使用了 `.fe-scoop input`（由 `FillInStrategy` 解析并分 2 批填完 10 空），`FillInStrategy.parse` 第 281 行找不存在的 `QUESTION_TITLE` 花了 15 秒；
   - `12:01:39` 日志题卡显示 15/30 已作答，而用户 12:05 截图右侧题卡 11~30 均已呈蓝色（20/30 已作答），与本次 `1~10题` 漏识别无直接因果。

---

## 二、根因分析与代码位置

### 根因 1（P0 主因）：`QuestionParser.QUESTION_BLOCK_SELECTOR` 写死 `.question-basic`，漏掉所有非 Basic 题型大题块

- **U校园真实前端 DOM（已从 `question-ca740896.js` 核实）**：
  - 所有题型组件都继承自 `AbsQuestion`（`render()` 统一输出 `div`：`[this.getWrapperExtraClassName(), "question-abs-question", this.props.className]`）。
  - **只有 `Basic` 题型**（模块 `1407513`，对应本卷 `11~20`、`21~25`、`26~30`）返回 `"question-basic"`。
  - **1~10 题选词填空**是 `MaterialBankedCloze`（`chunk864.js` 注册为 `N = (0, A.BK)(A.Ep, "vertical")` → `question.js` 模块 `80427` 继承 `AbsMaterialBankedCloze` 模块 `91659`），其 `getWrapperExtraClassName()` 返回 **`"question-abs-material-banked-cloze"`**，真实外层 DOM 为：
    ```html
    <span class="order-<qid>-1~10">1~10.</span>
    <div class="question-abs-material-banked-cloze question-abs-question ques-<qid>">
      <div class="layout-container ">
        <div class="layout-divider"></div>
        <div class="layoutBody-container has-material has-reply">
          <div class="content-wrapper">
            <div class="question-material-banked-cloze-reply clearfix">
              <div class="option-wrapper">
                <div class="option" data-rbd-draggable-id="options-0" style="opacity: 0;">abandoning</div>
                <div class="option-placeholder">abandoning</div>
              </div>
              <!-- 共 15 个词卡片 -->
            </div>
            <div class="reply-wrapper no-material">
              <div class="question-material-banked-cloze-scoop">
                <p>...
                  <span class="fe-scoop" data-scoop-index="0">
                    <!-- ReactDOM.createPortal 挂载（模块 62215 / 32660 / 75115） -->
                    <span class="scoop-wrapper">
                      <span class="question-number">0.</span>
                      <span class="input-wrapper">
                        <div class="comp-abs-input">
                          <div class="placeholder"></div>
                          <input value=""> <!-- 受控输入，onChange 直接调 stuAnswerChange(A, e.target.value)，无需模拟拖拽 -->
                        </div>
                      </span>
                    </span>
                  </span>
                ...</p>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
    ```
  - 除 `AbsMaterialBankedCloze` 外，平台还有十余种非 `Basic` 题型同样**没有 `.question-basic`，但全都有 `.question-abs-question`**（如 `question-abs-basic-scoop-content`、`question-sequence`、`question-abs-role-play`、`question-word-dictation`、`question-revise-mistake`、`question-multi-file-upload`、`question-video-dub-pc`、`question-state-record-pc`、`pc-question-evaluation`、`question-u-listen-speak-*` 等）。

- **当前代码缺陷位置**：
  1. `unipus_helper/question_parser.py` 第 220–221 行：
     ```python
     QUESTION_BLOCK_SELECTOR = ('.question-wrap .question-basic.question-abs-question, '
                                '.question-wrap > .question-basic')
     ```
     只认 `.question-basic`，导致 `find_question_blocks()` 在本卷只抓到后面 3 个块（`len == 3 >= 2` 直接返回），把 `1~10题` 整块漏掉。
  2. `unipus_helper/parser_base.py` 第 15–16、26 行（同源缺陷）：
     `QUESTION_BLOCK_XPATH` 只找 `question-basic`，`question_block_scope()` 只查 `.question-basic.question-abs-question`。无头 Chrome 模拟证实：对 `1~10题` 内部容器调用 `question_block_scope()` 返回 `None`，会退回整页 `driver`。
  3. `unipus_helper/question_parser.py` 第 311 行（同源缺陷）：
     `block_label()` 向前扫描同级 `order-*` 时只在 `.question-basic, .layout-container` 停下，缺少 `.question-abs-question`。
  4. `tests/test_multiblock_homework.py` 第 296 行：
     原有夹具把 `1~10` 也包在了 `.question-basic.question-abs-question` 里，且第 318 行用 `<span class="option">` 代替真实的 `<div class="option">`，未能暴露此问题。

### 根因 2（P1 配套缺陷 — 放开块识别后紧接着暴露的 3 个问题，均已在 Chrome 模拟中复现）

在本地无头 Chrome 中按真实 React Portal 结构加载 `1~10题` 并调用 `parser.parse_block(block_1_10)`，虽然能成功匹配 `BankedClozeStrategy` 并拿到 10 个 `<input>` 与 15 个选项，但直接暴露出以下 3 个问题：

1. **`BankedClozeStrategy.parse()`（`unipus_helper/parser_strategies/fill.py` 第 69–77、103 行）**：
   - **第 103 行**调用 `FillInStrategy._page_material(container, limit=6000)` **未传 `inputs=inputs`** → `FillInStrategy._page_material` 把 10 个 `.fe-scoop` 全部删除且**不插入 `【空1】...【空10】`**；同时把同在 `container` 里的 15 个词卡片（`.option` + `.option-placeholder` 各一份）重复拼了两遍到 `【全文】` 开头（实测输出：`【全文】abandoning abandoning process process cordially cordially ...`），文章空位全无标记。
   - **第 69–76 行**提取每空 `context` 时只把 `input, textarea` 换成 `' ____ '`，但 `AbsMaterialBankedCloze` 每个 `.fe-scoop` 里藏着 CSS 隐藏的 `<span class="question-number">0.</span>`~`9.`（**从 0 开始编号**！），`clone.textContent` 会将其读出，实测产出：
     - `blank[0]['context'] = '... practicing meditation 0. ____ can help ...'`
     - `blank[1]['context'] = '... troubles will 1. ____ you away ... and 2. ____ your energy ... aging 5. ____ .'`
     极易诱导 AI 发生题号错位 1 位！

2. **`PromptBuilder._build_banked_cloze`（`unipus_helper/prompt_builder.py` 第 325–328 行）与 `_answer_chunked_fill`（`unipus_helper/solver/reading_context.py` 第 72–118 行）**：
   - `1~10题` 有 10 个空（> 8），会走 `_answer_chunked_fill` 拆成第 1–8 空、第 9–10 空两批。
   - `PromptBuilder._build_banked_cloze` 用 `enumerate(q.banked_blanks, 1)` 编号，第 2 批会打印 `空1:`、`空2:`，与 `reading_context.py` 末尾追加的 `本批只包含第 9-10 空，格式：9.答案 10.答案` 冲突（对比 `_build_fill_in` 第 417 行已正确使用 `item['index'] + 1`）。
   - `reading_context.py` 第 72 行只在 `q.directions` 含 `only once` 时才把第 1 批 `used_answers` 告知第 2 批；但 `阅读5-Book 1` 作业页没有 `.layout-direction-container`（`q.directions == ""`），导致第 2 批不知道第 1 批用过哪些词，容易重复选词。
   - `reading_context.py` 第 110–112 行写入前未做 `executor._match_to_option()` 规范化（而 `_fill_banked_cloze` 有做），若 AI 返回带句点或大小写略偏的词，写入值会与词库原词不一致。

3. **`VocabularyTestStrategy.can_parse()`（`unipus_helper/parser_strategies/choice.py` 第 71–77 行）的 10 分钟卡死暗雷 + `_containers_banked_cloze` 健壮性**：
   - 实测在 Chrome 中，由于 `AbsMaterialBankedCloze` 默认把 `<div class="option">` 设为 `opacity: 0`，`e.is_displayed()` 恰好为 `False`，才侥幸躲过 `VocabularyTestStrategy`；**一旦任意页面/样式中 `div.option` 可见，实测仅 1 个选项就卡 40.68 秒，15 个选项直接卡死 610 秒（10 分钟）**。
   - `_containers_banked_cloze`（`unipus_helper/question_parser.py` 第 544–563 行）目前硬要求 `.layoutBody-container.has-material.has-reply` 且只检查 `.option-wrapper .option`；按 `question.js` 第 362916 行，若某选词填空 `contents` 不含非挖空段落，`layoutBody-container` 可能缺少 `has-material`（此时会退到 `layout_container` 步）；放宽兼容 `.option-wrapper .option, .option-wrapper .option-placeholder` 并保留现有单测契约更稳健。

---

## 三、详细修复方案

### 改动 1（P0）：`unipus_helper/question_parser.py` & `unipus_helper/parser_base.py` — 统一以 `.question-abs-question` 识别大题块

1. **`unipus_helper/question_parser.py` 第 220–221 行**：
   ```python
   QUESTION_BLOCK_SELECTOR = ('.question-wrap .question-abs-question, '
                              '.question-wrap > .question-basic')
   ```
   - 保持 `.question-wrap > .question-basic` 兜底兼容（防个别旧夹具或旧页面没写 `question-abs-question`）；
   - 现有 `self._outermost(self._visible(found))` 会自动去掉任何互相嵌套的 `.question-abs-question`，并保持 DOM 顺序；
   - 同步更新 `block_label()`（第 311 行）的停止条件为：
     ```js
     if (prev.matches && prev.matches('.question-abs-question, .question-basic, .layout-container')) break;
     ```

2. **`unipus_helper/parser_base.py` 第 14–31 行**：
   - 将 `QUESTION_BLOCK_XPATH` 扩展为同时匹配 `question-abs-question` 或 `question-basic`：
     ```python
     QUESTION_BLOCK_XPATH = (
         'ancestor-or-self::div['
         'contains(concat(" ", normalize-space(@class), " "), " question-abs-question ") '
         'or contains(concat(" ", normalize-space(@class), " "), " question-basic ")'
         '][1]'
     )
     ```
   - `question_block_scope()` 第 26 行改为查找 `.question-abs-question, .question-wrap > .question-basic`（注意只在 `len(blocks) >= 2` 时返回 `block`，保持单块页面返回 `None` 的既有语义；若担心页面存在嵌套，可同样按 `blocks` 数量或只查 `.question-wrap .question-abs-question, .question-basic.question-abs-question`，注意别破坏单块 `question-abs-question` 页面的行为——单块页面里 `.question-abs-question` 只有 1 个，`len < 2` 仍返回 `None`）。

3. **`unipus_helper/question_parser.py` `_containers_banked_cloze`（第 544–563 行）**：
   - 保持对现有单测 `test_banked_cloze_in_block_falls_back_to_scoped_candidates` 的完全兼容（**不要改动** `safe_find_elements` 的入参及 `root is None` 不回退 `_scoped_candidates` 的契约，也不要修改 `CONTAINER_STEPS` 顺序）；
   - 仅将 `has_options` 检查放宽为同时接受 `.option-wrapper .option, .option-wrapper .option-placeholder`（注意：现有 `FakeEl` 单测按精确字符串 key `'.option-wrapper .option'` 匹配 `find_elements`，因此写成：
     ```python
     has_options = (
         container.find_elements(By.CSS_SELECTOR, '.option-wrapper .option')
         or container.find_elements(By.CSS_SELECTOR, '.option-wrapper .option-placeholder')
     )
     ```
     这样 `FakeEl` 单测完全不破坏！）。

### 改动 2（P1）：`unipus_helper/parser_strategies/choice.py` — 拆掉 `VocabularyTestStrategy` 600 秒卡死暗雷

- 在 `VocabularyTestStrategy.can_parse()`（第 71 行）最前面加入 O(1) 守卫：
  ```python
  if container.find_elements(By.CSS_SELECTOR, '.option-wrapper, .banked-options, .fe-scoop'):
      return False
  ```
- 选词填空/填空容器绝不是词汇选择题；避免走入 `_extract_options()` 对 15 个 `div.option` 逐个 `WebDriverWait(..., 5)` 等 600 秒。

### 改动 3（P1）：`unipus_helper/parser_strategies/fill.py` — 修复 `BankedClozeStrategy` 空位标记、词库重复与 0 起始题号污染

1. **修复每空 `context` 提取（第 68–77 行）**：
   - 克隆 `<p>` 后，先把整个 `.fe-scoop`（含隐藏的 `<span class="question-number">0.</span>`、`.placeholder`、`<input>`）整体替换为 `' ____ '`；如果没有 `.fe-scoop`（退回 `.comp-abs-input input` 时），把 `.comp-abs-input` 或 `input, textarea` 替换为 `' ____ '`：
     ```javascript
     const p = arguments[0];
     const clone = p.cloneNode(true);
     const scoops = clone.querySelectorAll('.fe-scoop');
     if (scoops.length) {
         for (const el of scoops) {
             el.replaceWith(document.createTextNode(' ____ '));
         }
     } else {
         for (const el of clone.querySelectorAll('.comp-abs-input, input, textarea')) {
             el.replaceWith(document.createTextNode(' ____ '));
         }
     }
     return (clone.textContent || '').trim();
     ```
   - 如能顺手把「当前这个空」标成 `【空N】` 或在上下文里保持清晰更好；最起码绝不能再把隐藏的 `0.`、`1.`..`9.` 放进 `context`。

2. **修复 `【全文】` 提取（第 103 行）**：
   - 改为传 `inputs=inputs` 给 `FillInStrategy._page_material`，并先剥离词库选项区（`.question-material-banked-cloze-reply, .option-wrapper, .banked-options`），确保 `【全文】` 只含干净文章且按顺序标注 `【空1】` ~ `【空10】`：
     - 可给 `FillInStrategy._page_material(container, limit=6000, inputs=None, exclude_selectors=())` 增加可选参数（默认 `()` 不影响 `FillInStrategy` 原调用方），在 `clone` 里先移除 `exclude_selectors` 匹配节点，再把 `inputs` 所在 `.fe-scoop` / `.comp-abs-input` / `input` 替换成 `【空1】...【空N】`；
     - `BankedClozeStrategy.parse()` 调用：
       ```python
       material = FillInStrategy._page_material(
           container,
           limit=6000,
           inputs=inputs,
           exclude_selectors=('.question-material-banked-cloze-reply', '.option-wrapper', '.banked-options'),
       )
       ```
   - 注意 `_page_material` 中 `originals` / `copies` 索引配对须在移除 `exclude_selectors` 之前完成（或克隆后先做索引映射再删词库节点），以免索引偏移。

### 改动 4（P1）：`unipus_helper/prompt_builder.py` & `unipus_helper/solver/reading_context.py` — 完善 10 空选词填空分批作答

> ⚠️ **合并提醒**：这两个文件当前工作区有未提交的写作提示词改动，编辑前必须重新 `read_file`，只改目标片段，切勿覆盖既有未提交内容。

1. **`unipus_helper/prompt_builder.py` `_build_banked_cloze`（第 306、325–328 行）**：
   - 第 325–328 行改为按 `blank.get('index', i - 1) + 1` 输出空号：
     ```python
     for i, blank in enumerate(q.banked_blanks, 1):
         blank_no = (blank.get('index') + 1) if isinstance(blank.get('index'), int) else i
         context = blank['context'][:400] + "..." if len(blank['context']) > 400 else blank['context']
         context = re.sub(r'<[^>]+>', '', context)
         lines.append(f"   空{blank_no}: {context}")
     ```
   - `material[:1800]` 可适当放宽至 `material[:2600]`，避免较长选词填空短文尾部被截断。

2. **`unipus_helper/solver/reading_context.py` `_answer_chunked_fill`（第 72–76、104–118 行）**：
   - 第 72 行：当 `used_answers` 非空且（`q.q_type == QuestionType.BANKED_CLOZE and q.banked_options` **或** `q.directions` 含 `only once`）时，都向后续批次注入 `【已用答案】` 提示，避免第 9–10 空重复选第 1–8 空用过的词；
   - 第 110–112 行：对 `q.q_type == QuestionType.BANKED_CLOZE` 且 `q.banked_options` 非空时，写入前调用 `self.executor._match_to_option(ans, q.banked_options, q.is_phrase_mode, allow_rewrite=not is_expression_bank_question(q))`（先做 `clean = ans.strip().rstrip('.,;:')` 再匹配，匹配不到保留 `ans`），与 `AnswerExecutor._fill_banked_cloze` 对齐。

---

## 四、现有单测避坑清单

1. **`tests/test_find_containers_steps.py`**：
   - `EXPECTED_ORDER` 固定了 `CONTAINER_STEPS` 的 15 步顺序，**本次不要改动步骤顺序或打印文案**；
   - `test_banked_cloze_in_block_falls_back_to_scoped_candidates` 用 `FakeEl` 的字典键精确匹配 `'.option-wrapper .option'` 和 `'.fe-scoop, .comp-abs-input input'`，不要把原选择器改写成一个组合字符串，应保持原 `find_elements(By.CSS_SELECTOR, '.option-wrapper .option')` 调用，再用 `or` 补充 `.option-placeholder`。
2. **`tests/test_multiblock_homework.py`**：
   - `test_single_block_page_is_not_split` 断言单块 `.question-basic.question-abs-question` 页 `find_question_blocks()` 返回 `[]`，`question_block_scope()` 改动后必须仍保持单块页返回 `None`；
   - `test_whole_page_parse_flags_uncovered_blocks` 依赖 `READING_PAGE` 整页解析只认 10 题但 `incomplete=True`；更新 `READING_PAGE` 夹具（把第 1 块改成真实 `question-abs-material-banked-cloze`）后需确认该测试依然通过（甚至覆盖面更真！）。
3. **`tests/test_task_safety.py` & `tests/test_solver_wiring.py`**：
   - 本次不新增 `AISolver` mixin 方法，无需改 `REAL_METHODS`；若修改 `reading_context.py`，确保所有导入的符号（如 `is_expression_bank_question`）在 `reading_context.py` 顶层显式导入，不得反向导入 `UnipusAI_Helper`。
4. **换行符与未提交改动**：
   - 全仓库统一 LF 换行；
   - 不要触碰/覆盖 `GEMINI.md`、`docs/plans/archive/` 及写作题未提交改动，也不要删除根目录未跟踪调试文件（`_debug/`、`headless_*.py` 等）。

---

## 五、新增回归用例建议

1. **`tests/test_multiblock_homework.py`（无头 Chrome 真实 DOM 夹具）**：
   - 将 `READING_PAGE` 第 1 块升级为贴近真实 `AbsMaterialBankedCloze` 的 DOM（或新增独立用例 `test_material_banked_cloze_block_without_question_basic_is_detected_and_parsed`）：
     - 外层为 `<div class="question-abs-material-banked-cloze question-abs-question ques-101">`（**不带 `question-basic`**）；
     - 词库为 `<div class="question-material-banked-cloze-reply"><div class="option-wrapper"><div class="option" style="opacity:0">word</div><div class="option-placeholder">word</div></div>...</div>`；
     - 10 个空位为 React Portal 挂载的 `<span class="fe-scoop"><span class="scoop-wrapper"><span class="question-number">0.</span><span class="input-wrapper"><div class="comp-abs-input"><input value=""></div></span></span></span>`；
     - 断言：`find_question_blocks()` 返回全部 **4 块**（`['1~10题', '11~20题', '21~25题', '26~30题']`）；
     - 断言：`parse_block(blocks[0])` 返回 1 道 `BANKED_CLOZE`，`len(inputs) == 10`、`len(banked_options) == 15`、`incomplete == False`；
     - 断言：`q.text` 中包含 `【空1】` 和 `【空10】`，且**不包含**重复的词库拼接（如 `abandoning abandoning`）；
     - 断言：`blank['context']` 中**不包含**隐藏的 0 起始编号 `0. ____`；
     - 断言：`question_block_scope(driver, block0_body)` 返回 `blocks[0]`（非 `None`）；
     - 断言：当 `div.option` 设为 `opacity: 1`（可见）时，`parse_block(blocks[0])` 仍在 **< 2 秒**内完成（不会触发 `VocabularyTestStrategy` 600 秒卡死）。
   - 新增通用测试：`.question-wrap` 下混排 `question-abs-basic-scoop-content` / `question-sequence` 等非 `question-basic` 的 `.question-abs-question` 也能全部被 `find_question_blocks()` 检出。

2. **离线单测（`tests/test_multiblock_homework.py` 或 `tests/test_answer_parsing_and_config.py`）**：
   - `PromptBuilder._build_banked_cloze` 对分片 `sub`（`banked_blanks` 的 `index` 为 `8, 9`）输出 `空9:`、`空10:` 而非 `空1:`、`空2:`；
   - `_answer_chunked_fill` 对 10 空 `BANKED_CLOZE`（`directions=""`）在第 2 批 prompt 中注入第 1 批 `【已用答案】`，并经 `_match_to_option` 规范化后写入。

---

## 六、验证与交付清单

1. **反证验证**：
   - 先临时把 `QUESTION_BLOCK_SELECTOR` 改回 `.question-basic.question-abs-question`，确认新无头 Chrome 用例失败（只找到 3 块、漏掉 `1~10题`）；改回修复版后通过；
   - 临时去掉 `VocabularyTestStrategy.can_parse` 的守卫，确认可见 `div.option` 用例触发超时/慢路径；恢复后 < 2 秒通过。
2. **全量单测（含无头 Chrome）**：
   ```powershell
   $env:UNIPUS_TEST_CHROMEDRIVER = "D:\Taking courses\UnipusAI-Helper\logs\selenium_cache\chromedriver\win64\158.0.8127.107\chromedriver.exe"
   .venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"
   ```
3. **重打交付包（务必保留 `config.json`）**：
   - 先备份 `dist\UnipusAI-Helper-Redo-FastStartup\config.json` 和 `logs\`；
   - 运行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 并执行打包自检。
4. **更新交接文档**：
   - 新增 `docs/handoff/2026-12-15_06_homework-banked-cloze-block-fix.md`（按届时实际序号），同步更新 `docs/handoff/README.md`；
   - 真实账号实测观察点：打开「我的作业 → 阅读5-Book 1」，日志应出现：
     - `解析第 1/4 大题（1~10题）...` → `找到 1 个选词填空容器` → `使用策略: BankedClozeStrategy` → `找到 10 个填空位置`；
     - `检测到多题组页面（共 4 个大题块，合计 12 题）`（1 道选词填空 10 空 + 1 道段落匹配 10 空 + 5 单选 + 5 单选 = 30 小题）；
     - 最终右侧题卡 `1~30` 全部变为已作答（未作答 0 题）。
