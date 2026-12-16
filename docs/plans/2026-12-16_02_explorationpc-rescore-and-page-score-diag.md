# 2026-12-16 旧版播放器重新查分未读到左下角分数修复与现场诊断方案

- **日期**：2026-12-16
- **撰写人**：Gemini（日志排查与方案）→ 交由 Claude 实施、测试、更新 handoff 与重新打包
- **基线排查包**：用户提交的 AI 排查包（程序版本 3.9.20，轮次 `#2 · 16:18 · 重新查分 · Unit 2（2 项）`，时间 `16:18:26 ~ 16:19:06`）
- **详细日志文件**：`logs\dist-backup\20261216_writing_icorrect\logs\ucampus_2026-12-16_16-17-48.log`（原路径 `dist\UnipusAI-Helper-Redo-FastStartup\logs\ucampus_2026-12-16_16-17-48.log` 在 16:29 重打包时随旧 dist 备份至此）；同课程同日历史对照日志 `logs\dist-backup\FastStartup-logs-20261216-redo-retry\ucampus_2026-12-16_14-43-06.log` 与 `logs\dist-backup\FastStartup-logs-20261214-eol\ucampus_2026-12-14_14-01-01.log`
- **排查对象**：同一门旧版课程（`_explorationpc_default` / `course-v2`，`“一带一路”国家跨文化商务交际教程（第二版）`）下两项任务的「重新查分」全部超时失败，但用户真机实测亲眼可见 **U 校园界面左下角有小字显示分数**：
  1. `Unit 2 / Career skills / Skill sharpening / Exercise`（学习记录 0 分；同日 14:47 重做提交后播放器读到 100 分）
  2. `Unit 2 / Career skills / Writing task / Writing task`（学习记录 19 分；同日 14:54 重做提交后播放器读到 70 分）

---

## 一、现象与时间线

### 1.1 本轮重新查分时间线（AI 排查包 + 详细日志对照）

| 时间 | 事件 | 对应代码路径与耗时剖析 |
| --- | --- | --- |
| `16:18:07` | 扫描课程完成（177 项），写入 450+ 行 `[DEBUG]` 缺分日志 | `ucampus_2026-12-16_16-17-48.log` L34–L486（此后详细日志文件**再无任何记录**） |
| `16:18:26` | 开始重新查分（2 项）；学习记录补查确认分数 2 项（0 分、19 分） | `workbench_controller.py` `_rescore_tasks` → `_refresh_task_grades`（`_add_log` 仅入 UI 队列，未写文件 `logger`） |
| `16:18:26`–`16:18:46` | 查分第 1 项 `Unit 2 / Skill sharpening / Exercise`：**恰好耗时 20 秒**后报 `未能从任务页面读到分数（任务页面未显示分数），保留当前 0 分` | `task_flow.py` `read_task_page_score`：`driver.get` + `wait(1s)` + `_click_directory_task` (~1s) + 固定 `wait(3s)` + 非 iPublish 分支轮询 `_read_task_score()` 满 `PAGE_SCORE_WAIT_SECONDS = 15.0s` 全部返回 `None` |
| `16:18:46`–`16:19:06` | 查分第 2 项 `Unit 2 / Writing task / Writing task`：**再次恰好耗时 20 秒**后报 `未能从任务页面读到分数（任务页面未显示分数），保留当前 19 分` | 与第 1 项完全相同的 20 秒超时路径 |
| `16:19:06` | 重新查分完成：`更新 0 项，一致 0 项，未读到 2 项，不计分跳过 0 项` | 返回目录页 |

### 1.2 关键对照：为何 14:47 提交瞬间读到 `100` / `70`，16:18 重新打开却读不到？

结合同日 `ucampus_2026-12-16_14-43-06.log`（L625–L856）与 `ucampus_2026-12-14_14-01-01.log`（L533–L546、L1058–L1068）：

1. 两项任务均运行在旧版播放器 **`https://ucontent.unipus.cn/_explorationpc_default/pc.html?...#/course-v2:...`**（恒带 `iframe=1`），`self._is_publish_page()` 为 `False`，因此 `read_task_page_score` 走的是 `PAGE_SCORE_JS` 路径（而非新版 `PUBLISH_GROUP_SCORE_JS`）。
2. 14:47 重做时，两项任务都是在**刚刚点击提交、`提交按钮已消失，提交完成` 的结果视图瞬间**调用 `_read_current_attempt_score()` → `_read_task_score()`，读到了结果页中的 `100` 和 `70`。
3. 而 16:18 从课程目录**重新打开**已提交任务时，旧版播放器 `_explorationpc_default` 进入的是**「直接可重新作答」态**（可见控件为顶部面包屑、左侧目录触发器 `pc-slider-triggerButton`、提示区 `a.course-page-tip-detail:"作答详情"`、底部 `div.course-page-buttons > a.btn:"提 交"`），不再展示提交后的大号得分结果页，**仅在界面左下角以小字显示分数**（用户真机所见）。
4. **当前缺失的一手证据（需如实说明）**：`read_task_page_score()` 与 `_rescore_tasks()` 在失败时均未输出任何页面现场诊断，详细日志 `ucampus_2026-12-16_16-17-48.log` 在 `16:18:26 ~ 16:19:06` 期间为 0 行输出，因此当前尚未拿到该页面左下角小字的精确 HTML 节点与原文。

---

## 二、根因与代码位置

排查定位出 **3 处确定性代码短板**（直接导致 `PAGE_SCORE_JS` 漏读左下角小字 + 失败后彻底黑盒无法定位）：

### 根因 1：`PAGE_SCORE_JS` 的提取范围、正则词表与边界规则过窄，且有前置匹配遮蔽风险

- **代码位置**：`unipus_helper/page_scripts.py` `PAGE_SCORE_JS`（L1156–L1191）；调用方 `unipus_helper/solver/task_flow.py` `_read_task_score`（L720–L727）
- **现有实现**：
  ```js
  const ignoreSel = 'nav, header, script, style, [class*="slider-menu"], [class*="pc-menu"], '
                  + '[class*="break-crumb"], [class*="breadcrumb"], [class*="pc-header"]';
  // ... 仅遍历顶层 document.body 的文本节点拼接成 body ...
  const summary = body.match(/(?:最终得分|本次得分|得分|成绩|分数|总分)\s*[:：]?\s*(\d{1,3}(?:\.\d+)?)(?:\s*分)?(?![\u4e00-\u9fffA-Za-z0-9.])/)
               || body.match(/(?<![\d.])(\d{1,3}(?:\.\d+)?)\s*分(?![\u4e00-\u9fffA-Za-z0-9])/);
  if (summary) return parseFloat(summary[1]);
  // 兜底只查口语题专用的 .score_layout
  ```
- **具体盲区**：
  1. **标签词表缺失**：未覆盖旧版播放器左下角提示区/成绩栏常见的中文与英文标签，如 `最高分` / `历史最高分` / `当前最高分` / `首次得分` / `上次得分` / `当前得分` / `我的得分` / `系统评分` / `AI 评分` / `评分` / `已得` / `Score` / `Grade` / `Best score`；当数字后不带「分」字（如 `最高分：70`、`Score: 70`、`70/100`）时，两条正则双双落空返回 `null`。
  2. **标签与数字间的连接词受限**：只允许 `\s*[:：]?\s*`，一旦中间出现「为 / 是」或括号注释（如 `首次作答得分为 0`、`成绩为 19`、`得分（最高）：70`）即失效。
  3. **负向前瞻过严误杀合法提示**：`(?![\u4e00-\u9fffA-Za-z0-9.])` 会把同一文本节点内紧跟中文说明的合法分数直接毙掉（如 `得分0分仅记录首次`、`19分可查看作答详情`、`70分已提交`）。
  4. **未识别 `X/100` 样式且存在分母误读隐患**：对高置信度成绩/提示容器内的 `19/100`、`0 / 100` 不识别；若文案为 `19/100分` 且前无「得分」标签，第 2 条正则反而会把分母 `100分` 误读成 `100`。
  5. **未按容器优先级扫描，且 `match` 不校范围**：直接对整页 `body` 取首个 `match`，既可能被正文前面的说明文字（如「满分 100 分」「每题 5 分」）或 `> 100` 的数字遮蔽后被 Python 侧 `0 <= value <= 100` 丢弃，也未优先读取 `.course-page-tip`、`[class*="score"]`、`footer` 等高置信度区域。
  6. **只扫顶层 `document.body`，未降级扫可见同源 `iframe`**：该课程两个旧版页面均存在 `iframe=1`，若成绩小字位于同源 `iframe` 内则完全不可见。
  7. **可能受 `ignoreSel` 影响（待现场诊断核实）**：若左下角小字实际挂在 `nav` / `[class*="slider-menu"]` / `[class*="pc-menu"]` 内，也会被跳过——但不能盲目移除 `ignoreSel`（会串读侧边栏目录里其他任务的分数），必须通过诊断脚本先核实其真实 DOM 位置。

### 根因 2：`read_task_page_score` 失败时零现场诊断，且 `_rescore_tasks` 未写入文件日志

- **代码位置**：
  - `unipus_helper/solver/task_flow.py` `read_task_page_score`（L889–L936）
  - `unipus_helper/workbench_controller.py` `_rescore_tasks`（L972–L1037）
- **问题**：
  1. `read_task_page_score` 超时后仅返回 `(None, '任务页面未显示分数')`，既不采集当前 `url`、`readyState`、`spinning`、`iframes`、`.course-page-tip`、`[class*="score"]`，也不采集**视口左下角区域**的可见短文本（含是否被 `ignoreSel` 过滤、元素 `tag.class` 链）和页面正文末尾片段。
  2. `_rescore_tasks` 仅调用 `self._add_log(...)` 写 UI 内存日志，没有同步写 `logger.info/warning`，导致详细日志文件 `ucampus_*.log` 在整轮重新查分期间完全空白。

### 根因 3：`read_task_page_score` 缺少旧版播放器根路由卡顿恢复

- **代码位置**：`unipus_helper/solver/task_flow.py` `read_task_page_score`（L889–L936）
- **问题**：`1636a4e` 刚为低分重做增加了 `_is_explorationpc_root_route` 判断与回目录重进一次的恢复能力，但 `read_task_page_score` 尚未接入。若重新查分点击目录进入 `_explorationpc_default` 时偶发停在 `#/course-v2:.../` 根路由，会白等 15 秒并报「任务页面未显示分数」。

---

## 三、详细修复方案

本次采用**「已知模式一次增强 + 根路由自救 + 左下角定向现场诊断」双保险方案**，涉及 3 个生产文件：`unipus_helper/page_scripts.py`、`unipus_helper/solver/task_flow.py`、`unipus_helper/workbench_controller.py`。**严格遵守只读契约：查分全过程绝不点击「提交」或任何会修改作答状态的控件。**

> **代码体量预算提醒**（依据 `scripts/size_budget.json` 与 `AGENTS.md`）：
> - `unipus_helper/page_scripts.py`：当前 1191 行，预算上限 `1291`（余量 100 行）。新增增强版 `PAGE_SCORE_JS` 与 `PAGE_SCORE_DIAGNOSE_JS` 后如超过 1291 行，需在同一次提交里将上限调高为「新行数 + 100」并写明 `reason`，交付时报告 `python scripts/size_report.py` 里的近期修改次数。
> - `unipus_helper/solver/task_flow.py`：当前 1068 行，预算上限 `1168`（余量 100 行）；`read_task_page_score` 当前 48 行（远低于 150 行函数上限）。新增逻辑拆成小辅助方法，保持两项均不超限。
> - `unipus_helper/workbench_controller.py`：当前 1406 行，预算上限 `1497`（余量 91 行），仅增 3~4 行 `logger` 记录，不超限。

### 3.1 增强 `PAGE_SCORE_JS` 并新增只读诊断脚本 `PAGE_SCORE_DIAGNOSE_JS`（`unipus_helper/page_scripts.py`）

1. **重构 `PAGE_SCORE_JS` 为分层、安全、支持同源 `iframe` 的提取逻辑**（全部写在原始字符串 `r"""..."""` 中，**正则反斜杠只写单反斜杠**）：
   - 保持 `ignoreSel` 原有目录/顶栏屏蔽不变（防止串读侧栏目录中的其他任务分数）：
     ```js
     const ignoreSel = 'nav, header, script, style, [class*="slider-menu"], [class*="pc-menu"], '
                     + '[class*="break-crumb"], [class*="breadcrumb"], [class*="pc-header"]';
     ```
   - 封装单文档提取函数 `extractFromDoc(doc)`，按置信度分 **4 层** 依次查找，**任何匹配必须满足 `0 <= val <= 100` 才采纳**（用 `matchAll` 遍历，遇到 `> 100` 或被排除规则拦下的匹配自动继续往后找，不再被单个错误前置匹配遮蔽）：
     - **工具函数**：
       - `collectText(root)`：用 `TreeWalker(root, NodeFilter.SHOW_TEXT)` 收集可见且不在 `ignoreSel` 内的文本节点，空格连接并压缩空白。
       - `validScore(raw)`：`const v = parseFloat(raw); return Number.isFinite(v) && v >= 0 && v <= 100 ? v : null;`
       - **非分数词组/单位黑名单**：
         - 数字后带「分」字时，排除 `分` 后紧跟 `[钟类析别布享组段步点项支散配辨解量数之号隔区级层成]`（避免「10 分钟」「3 部分」「2 分类」），**不再禁止「分」后紧跟一般中文**（如 `19分已提交`、`0分仅记录首次` 均可匹配）。
         - 数字后不带「分」字时，排除紧跟 `[\d.]` 或 `(?:分钟|小时|秒|题|道|次|个|字|词|页|年|月|日|%|％)`（避免把「共 10 题」「作答 2 次」「200 词」误当分数）。
         - 孤立 `X 分`（无显式得分标签）时，额外检查前缀，排除紧跟在 `/`、`／` 之后（防止把 `19/100分` 里的分母 `100分` 当得分！）以及前面紧挨 `(?:满分|共|每题|每空|小题|单题|及格|低于|高于|不少于|超过|达到|至少|最多)\s*` 的说明文字。
     - **第 1 层（高置信度容器优先）**：
       - 查询 `doc.querySelectorAll('[class*="course-page-tip"], [class*="score"], [class*="grade"], [class*="result"], footer, [class*="footer"], [class*="bottom"]')`，过滤 `visible(el)` 且 `!el.closest(ignoreSel)`（注意只取未被更外层已选容器重复覆盖的或逐个提取即可）。
       - 在每个容器文本上依次尝试：
         1. **中文强标签**：`/(?:最终得分|本次得分|历史最高分|当前最高分|最高得分|最高分|当前得分|上次得分|首次得分|最新得分|我的得分|系统评分|AI\s*评分|智能评分|得分|成绩|分数|评分|已得)(?:\s*[（(][^）)]{0,12}[）)])?\s*(?:[:：]|为|是)?\s*(\d{1,3}(?:\.\d+)?)(?:\s*(?:[/／]\s*100(?:\.0+)?)?\s*分(?![钟类析别布享组段步点项支散配辨解量数之号隔区级层成])|(?![\d.]|\s*(?:分钟|小时|秒|题|道|次|个|字|词|页|年|月|日|%|％)))/g`
         2. **英文强标签**（不区分大小写）：`/(?:final\s+score|best\s+score|highest\s+score|current\s+score|my\s+score|total\s+score|score|grade)\s*[:：]?\s*(\d{1,3}(?:\.\d+)?)(?:\s*[/／]\s*100(?:\.0+)?)?(?![\d.]|\s*(?:min|mins|minute|minutes|words?|questions?|items?|%))/gi`
         3. **容器内 `X/100` 分子样式**：`/(?<![\d./／])(\d{1,3}(?:\.\d+)?)\s*[/／]\s*100(?:\.0+)?(?:\s*分)?(?![\d.])/g`（只取分子 `X`，不取分母 `100`！）
         4. **容器内严谨孤立 `X 分`**（带上述前缀/分母/词组排除）。
     - **第 2 层（全页可见正文 `body`，排除 `ignoreSel`）**：
       - 在 `body` 上依次尝试：
         1. **中文强标签**（同上，不含 `总分`/`满分` 防正文说明干扰）；
         2. **英文强标签（正文要求带冒号或 `/100` 后缀）**：`/(?:final\s+score|best\s+score|highest\s+score|current\s+score|my\s+score|score|grade)\s*(?:[:：]\s*(\d{1,3}(?:\.\d+)?)|(\d{1,3}(?:\.\d+)?)\s*[/／]\s*100(?:\.0+)?)(?![\d.])/gi`（避免误伤英语文章正文里的 `a score of 10` 等普通英文表达）；
         3. **兼容 `总分` 标签**（排除 `满分`、`总分 100 分，...` 规则语境：若后面紧跟 `[/／]` 或前面紧跟 `满分` 则跳过，其余保持兼容 `总分：88`）；
         4. **严谨孤立 `X 分`**（带分母 `/` 排除、`满分/每题/共/及格` 前缀排除、非分数词组后缀排除）。
     - **第 3 层（口语题 `.score_layout` 兜底）**：原样保留对 `doc.querySelectorAll('.score_layout')` 收集可见分数并取 1 位小数平均的逻辑。
   - **第 4 层（可见同源 `iframe` 安全降级）**：
     - 若顶层 `extractFromDoc(document)` 返回 `null`，遍历 `document.querySelectorAll('iframe')`，对 `visible(frame)` 的同源 iframe 在 `try { ... } catch (_) {}` 内调用 `extractFromDoc(frame.contentDocument)`，命中即返回（最多再往下 1 层嵌套 iframe 即可）。

2. **新增只读诊断脚本 `PAGE_SCORE_DIAGNOSE_JS`（`unipus_helper/page_scripts.py`）**：
   - 在查分超时仍返回 `None` 时执行一次（纯只读，无任何点击/修改），返回紧凑字典：
     - `url`: `location.href`
     - `readyState`: `document.readyState || ''`
     - `spinning`: 是否有可见 `.ant-spin-spinning, [aria-busy="true"]`
     - `iframes`: 总 iframe 数；`readableIframes`: 同源可读 iframe 数；`iframeScoreSnippets`: 同源可读 iframe 中含数字/`分`/`得分`/`score` 的短片段（最多 3 条，每条 ≤ 80 字）
     - `tips`: 匹配 `[class*="course-page-tip"], [class*="score"], [class*="grade"], [class*="result"], footer, [class*="footer"]` 的可见节点摘要（最多 6 条，`tag.class:"text"`，每条 ≤ 80 字）
     - `bottomLeft`: **专门针对用户反馈的「左下角小字」**——遍历可见叶子/短文本元素（**故意不排除 `ignoreSel`**，而是显式标注 `ignored: !!el.closest(ignoreSel)`！），筛选视口左下角（`rect.width > 0 && rect.height > 0 && rect.left < innerWidth * 0.55 && rect.bottom > innerHeight * 0.55`）且文本长度 ≤ 80、包含数字或 `(?:得分|最高|成绩|分数|评分|作答详情|score|grade|分)` 的去重短文本（最多 10 条，格式含 `tag.class`、`ignored` 标记、`x,y` 相对坐标百分比与文本）。
     - `bodyTail`: 去除 `ignoreSel` 后的正文末尾 140 字（旧版播放器底栏提示通常位于正文尾部）；若正文很短（< 140 字）则自然包含全部正文。

### 3.2 `read_task_page_score` 增加根路由单次重进自救与失败现场诊断（`unipus_helper/solver/task_flow.py`）

1. **导入 `PAGE_SCORE_DIAGNOSE_JS`**：
   - 在 `unipus_helper/solver/task_flow.py` 顶部从 `unipus_helper.page_scripts` 同时导入 `PAGE_SCORE_JS, PAGE_SCORE_DIAGNOSE_JS`。
2. **新增辅助方法 `_report_page_score_missing(self, tab_name: str, detail: str = '') -> None`**：
   - 无 `driver` 时直接 return；
   - 执行 `self.driver.execute_script(PAGE_SCORE_DIAGNOSE_JS)`，异常先 `raise_if_unrecoverable(exc)`，普通异常记 `logger.warning("页面读分未命中（%s | %s）：诊断脚本异常 %s", ...)` 后返回；
   - 将返回的 `url`、`readyState`/`spinning`、`iframes`/`readableIframes`、`tips`、`bottomLeft`、`iframeScoreSnippets`、`bodyTail` 整理成**单行结构化诊断**：
     - 完整版写 `logger.warning("页面读分未命中（%s | %s）：%s", tab_name, detail, full_summary)`（落入详细日志文件）；
     - 精简版（截取 `url` 尾部路由、`tips`、`bottomLeft` 前 4 项、长度上限约 260 字）通过 `print(f"    查分现场诊断：{short_summary}")` 输出，使其同步进入 GUI 日志与 AI 排查包。
   - **安全护栏**：仅在 `read_task_page_score` 真正进入页面读分循环且最终未读到分数（且非 `self._should_stop()`）时调用；绝不在「`_element is None`」「已停止」「登录失效」「点击章节失败」等早退分支调用（避免触发 `driver.execute_script` 破坏早退单测）。
3. **在 `read_task_page_score` 的非 iPublish 分支补充旧版播放器根路由单次重进恢复**：
   - 新增类常量 `PAGE_SCORE_ROUTE_REOPEN_AFTER = 6.0`（当 `PAGE_SCORE_WAIT_SECONDS >= 1.0` 且尚未重进过、且已等待超过该阈值且当前 `self.driver.current_url` 仍满足 `_is_explorationpc_root_route(...)` 时触发）。
   - 触发时打印 `"    查分页停留在课程根路由未进入具体任务页，返回目录重新打开一次…"`，执行一次：
     1. `self.driver.get(course_home_url)` + `stop_requested.wait(1.0)`
     2. `AISolver._click_directory_task(self, tab, tab_name, course_home_url)`（若非 `'clicked'` 按原逻辑返回相应说明）
     3. `stop_requested.wait(3)` + `AISolver._wait_auth_redirect_settle(self)`
     4. 若重进后切到了新版 iPublish（防御性检查）则走对应读取，否则重置剩余等待 `deadline = time.monotonic() + self.PAGE_SCORE_WAIT_SECONDS` 继续轮询（最多重进 1 次，防死循环）。
   - 若单测中 `self.driver.current_url` 为 `MagicMock` 或非旧版根路由 URL，`_is_explorationpc_root_route` 直接返回 `False`，零干扰。

### 3.3 `_rescore_tasks` 关键节点同步写文件日志（`unipus_helper/workbench_controller.py`）

- 在 `unipus_helper/workbench_controller.py` 的 `_rescore_tasks`（L972–L1037）中，**完全保留既有 `self._add_log(...)` 文案与参数不变**，额外补充 4 处文件日志：
  - 开始重新查分：`logger.info("开始重新查分：共 %d 项任务", total)`
  - 未读到分数：`logger.warning("重新查分未读到分数：%s（%s），%s", location, detail, kept)`
  - 查分更新 / 一致：`logger.info("重新查分成功：%s -> %g 分（%s）", location, score, detail or "页面确认")`
  - 重新查分结束：`logger.info("重新查分%s：更新 %d 项，一致 %d 项，未读到 %d 项，不计分跳过 %d 项", ...)`
- 这样即使不依赖 GUI 排查包，详细日志文件 `ucampus_*.log` 中也能完整串联起整轮重新查分的时间线和每项失败的现场诊断。

---

## 四、现有单测避坑清单

1. **`tests/test_rescore.py`**：
   - `test_rescore_reads_records_then_task_pages_for_selected_tasks` 强断言 `_add_log` 中的精确文案：`'重新查分更新'`、`'0 分 → 100 分'`、`'学习记录仍为 0 分，平台未同步'`、`'未能从任务页面读到分数（任务页面未显示分数），保留当前 50 分'`、`'更新 1 项，一致 0 项，未读到 1 项，不计分跳过 1 项'`。**不得改动 `_rescore_tasks` 发给 `_add_log` 的既有文案格式**。
   - `test_read_task_page_score_reports_unopenable_task` 断言 `solver.driver.get.assert_not_called()`，早退分支绝不能触发 `_report_page_score_missing` 或任何 `driver` 调用。
   - `test_read_task_page_score_opens_task_and_reads_scope_without_answering` 使用 `object.__new__(AISolver)` 且 `driver = MagicMock()`，未设置 `current_url` 为字符串；需确保新增的 `_is_explorationpc_root_route` 和 `_report_page_score_missing` 在 `MagicMock` 环境下安全无异常。
2. **`tests/test_solver_wiring.py`**：
   - 新增辅助方法不得与其他 mixin 重名；模块级纯函数不要放进 `REAL_METHODS`；若调用 `AISolver.xxx` 确保已在 `task_flow.py` 走现有占位。
3. **`tests/test_redo_controls.py` 与 `tests/test_publish_quiz.py`**：
   - 不改动 `REDO_ENTRY_JS`、`DIRECT_REDO_READY_JS` 和 `_parse_quiz_result_score`，保持全量隔离。
4. **`tests/test_code_size_budget.py`**：
   - 改完后必须跑 `python scripts/size_report.py` 或直接跑 `tests/test_code_size_budget.py`；若 `unipus_helper/page_scripts.py` 超过 1291 行，同步调高 `scripts/size_budget.json` 并说明原因。
5. **原始字符串反斜杠与 LF 换行**：
   - `PAGE_SCORE_JS` / `PAGE_SCORE_DIAGNOSE_JS` 放在 `r"""..."""` 中时正则必须用单反斜杠（`\s`、`\d`、`\/`），不得双写；新增测试中必须包含真实无头 Chrome DOM 执行验证（参考 `tests/test_redo_controls.py` 的 `UNIPUS_TEST_CHROMEDRIVER` 模式），防止仅靠 mock 漏掉 JS 语法或正则转义 bug。
   - 仓库统一 LF 换行，写文件/编辑后检查 `git diff`。

---

## 五、新增回归用例清单

建议在 `tests/test_rescore.py` 中补充两组回归测试（离线逻辑测试 + 无头 Chrome 真实 DOM 执行测试）：

### 5.1 无头 Chrome 真实执行 `PAGE_SCORE_JS` 与 `PAGE_SCORE_DIAGNOSE_JS`（跳过条件沿用 `UNIPUS_TEST_CHROMEDRIVER`）

1. **左下角旧版播放器多种真实风格小字全部正确读出**：
   - `最高分：70` / `历史最高分 100` / `首次作答得分为 0` / `当前得分：19分（仅记录第一次作答）` / `得分19分已提交`
   - `Score: 70/100` / `Best score: 85`
   - `.course-page-tip` 内仅显示 `19/100` 或 `0 / 100 分` → **必须返回 `19.0` / `0.0`，绝不能返回分母 `100.0`**！
   - 底部 `<footer>` 或 `.course-page-tip` 在左下角显示 `0 分`（含零分边界验证，不能把 `0` 当 falsy 丢掉！）。
2. **防误匹配安全用例（必须返回 `None` 或命中真实得分而非干扰数字）**：
   - 题干含「本题满分 100 分，共 10 题，答题时间 15 分钟，每题 2 分」且无真实得分 → 返回 `None`；
   - 题干含「满分 100 分」，同时左下角 `.course-page-tip` 含「最高分：19」→ **返回 `19.0`（高置信度容器优先，不被前文「满分 100 分」遮蔽）**；
   - 题干含英文句子 `"a score of 20 years ago"` 且无真实得分 → 返回 `None`；
   - 侧边栏 `[class*="slider-menu"]` 中有其他任务的 `得分：100 分`，正文与左下角无得分 → **返回 `None`（确认未串读 `ignoreSel` 内的侧边栏）**；
   - 页面先出现 `得分：150`（超范围异常数字），后出现 `本次得分：70` → **跳过 `150`，返回 `70.0`**。
3. **同源 `iframe` 降级与 `.score_layout` 兼容**：
   - 顶层无得分、可见同源 `iframe`（`srcdoc`）内有 `得分：88` → 返回 `88.0`；
   - 多个 `.score_layout` 节点（如 `80`、`90`）→ 返回 `85.0`。
4. **`PAGE_SCORE_DIAGNOSE_JS` 诊断采集验证**：
   - 页面无得分但在左下角（固定定位 `position:fixed; left:12px; bottom:12px`）放一条模拟小字（分别测试在 `ignoreSel` 外与在 `.pc-menu` 内两种情况），验证返回结果包含 `url`、`readyState`、`spinning`、`tips`、`bottomLeft`（含 `ignored: false/true` 标记与原文）和 `bodyTail`。
5. **静态源码护栏（离线）**：
   - 检查 `PAGE_SCORE_JS` 与 `PAGE_SCORE_DIAGNOSE_JS` 不含 `.click(`（只读红线）且不含误双写的 `\\d` / `\\s`。

### 5.2 `read_task_page_score` 流程回归（离线）

1. **非 iPublish 超时触发诊断**：`_read_task_score` 持续返回 `None` 超时后，返回 `(None, '任务页面未显示分数')`，且调用 `_report_page_score_missing` 并记录含 `页面读分未命中` 的 warning 日志。
2. **非 iPublish 停在 `#/course-v2:.../` 根路由时单次重进成功**：前阶段 `current_url` 为根路由且读分返回 `None`，达到重进阈值后回 `course_home_url` 重新 `_click_directory_task` 一次；重进后读到 `70.0` 返回 `(70.0, '')`，且最多只重进 1 次（不会死循环）。
3. **重进失败或正常在 `/courseware/...` 路由下不触发多余重进**：页面已在 `/courseware/...` 路由时，仅轮询读分，绝不重复跳转回目录。
4. **`_rescore_tasks` 文件日志落盘**：确认失败与更新均写入 `logger`。

---

## 六、验证与交付清单（供 Claude 执行）

1. **定向单测**（设置 `UNIPUS_TEST_CHROMEDRIVER`）：
   - `.venv\Scripts\python.exe -m unittest tests.test_rescore tests.test_solver_wiring tests.test_code_size_budget tests.test_task_runs_and_log_accordion`
2. **全量单测**（设置 `UNIPUS_TEST_CHROMEDRIVER`）：
   - `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"`
3. **反证验证**：
   - 故意移除 `X/100` 分子规则或改坏 `bottomLeft` 诊断，确认对应新用例失败；恢复后全部通过。
4. **代码体量与 `git diff` 检查**：
   - 核对 `git status` / `git diff`，**严禁覆盖或触碰工作区已有未提交改动**（如 `writing_rules.py` / `prompt_builder.py` / `reading_context.py` / `test_writing_requirements.py` 及未跟踪调试脚本）。
   - 如调整了 `scripts/size_budget.json`，在交付汇报中附上 `python scripts/size_report.py` 对应文件的近期修改次数。
5. **更新 Handoff 与重新打包交付**：
   - 在 `docs/handoff/` 新增工作记录并同步更新 `docs/handoff/README.md`。
   - 保留 `dist\UnipusAI-Helper-Redo-FastStartup\config.json`，执行 `.\build_windows.ps1 -DistributionName UnipusAI-Helper-Redo-FastStartup` 重打包并通过 `--smoke-test`。
6. **真机实测验收指引（给用户）**：
   - 重打 exe 后，重新勾选 `Unit 2 / Skill sharpening / Exercise` 与 `Unit 2 / Writing task` 点击「重新查分」：
     - **预期 A（直接成功）**：直接读出左下角小字显示的分数并更新/确认一致，不再卡满 20 秒报未显示分数；
     - **预期 B（若左下角小字落在 `ignoreSel` 或使用了极特殊结构仍未命中）**：日志和 AI 排查包中将输出 `查分现场诊断：...` 与详细日志 `页面读分未命中（...）：... bottomLeft=... tips=...`，把该行发回即可一步精准定位 DOM 并收口。
