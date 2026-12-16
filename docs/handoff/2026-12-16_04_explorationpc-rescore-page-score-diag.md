# 2026-12-16 旧版播放器重新查分读不到左下角分数：分层读分、根路由重进与现场诊断

- **方案**：[../plans/2026-12-16_02_explorationpc-rescore-and-page-score-diag.md](../plans/2026-12-16_02_explorationpc-rescore-and-page-score-diag.md)（Gemini 排查与方案，Claude 实施）
- **分支**：`feat/fast-startup-and-study-features`

## 1. 背景与问题

旧版课程（`_explorationpc_default` / `course-v2`）两项任务「重新查分」各恰好 20 秒后报「未能从任务页面读到分数（任务页面未显示分数）」：`Unit 2 / Skill sharpening / Exercise`（学习记录 0，同日重做后播放器读到 100）、`Unit 2 / Writing task`（学习记录 19，重做后读到 70）。用户真机看到 U 校园界面**左下角有小字显示分数**。提交瞬间能读到是因为那时是大号结果页；从目录重新打开时旧版播放器直接进「可重新作答」态，分数只在左下角小字里。详细日志在整轮查分期间 0 行，拿不到那行小字的 DOM。

## 2. 根因与设计决策

1. `PAGE_SCORE_JS` 只对整页正文取第一个匹配：标签词表窄（没有「最高分 / 首次得分 / Score」等）、数字后不带「分」或紧跟中文就失效、不认 `19/100`、会被「满分 100 分」或超范围数字挡住、不看同源 iframe。
2. `read_task_page_score` 失败时不采集任何现场；`_rescore_tasks` 只写界面日志，不写 `ucampus_*.log`。
3. `read_task_page_score` 没接上 `1636a4e` 的根路由恢复，停在 `#/course-v2:.../` 时白等 15 秒。

决策：
- **左下角小字的真实 DOM 仍未知**，所以这次是「已知写法一次增强 + 一次性现场诊断」：读不到时把左下角短文本（**故意不排除目录/顶栏，只标 `[忽略区]`**）、提示区、iframe、正文末尾写进日志，下次真机一跑就能定位。没有为了读到分数而放开 `ignoreSel`（会串读侧栏里别的任务的分数）。
- 容器层按「规则优先」而不是「容器优先」遍历：先在所有提示区/底栏容器里找带标签的分数、英文 Score、`X/100`，最后才找孤立的「X 分」——避免前一个容器里的「每题 5 分」类文字抢在后一个容器的「得分：70」之前（方案原文是逐容器依次尝试 4 种规则，这里顺序调了一下，更保守）。
- 文本超过 600 字的容器不算「提示区」，最多取 80 个，控制每秒轮询的开销。
- 正文层不认无标签的 `19/100分`（返回 None，但绝不读成分母 100）；只有提示区/底栏容器里才认 `X/100`。
- 诊断写文件日志时去掉 URL 查询参数，只留路径和 `#/` 路由。
- `PAGE_SCORE_JS` 也被提交后读分（`_read_current_attempt_score`）、低分重做前读分共用，这次增强同样作用于它们。

## 3. 改动清单与核心符号

- `unipus_helper/page_scripts.py`
  - `PAGE_SCORE_JS` 重写为分层：第 1 层 `course-page-tip / score / grade / result / footer / bottom` 容器（中文强标签 `CN_LABEL`、英文 `EN_BOX`、`FRACTION` 只取分子、孤立 `LOOSE` + `ruleNear` 排除「满分/每题/共…」）；第 2 层全页正文（`CN_LABEL`、要求冒号或 `/100` 的 `EN_BODY`、`TOTAL` 兼容「总分：88」、`LOOSE`）；第 3 层 `.score_layout` 平均；第 4 层可见同源 iframe（最多两层）。所有匹配用 `matchAll` 遍历，`0~100` 之外跳过继续找。
  - 新增只读 `PAGE_SCORE_DIAGNOSE_JS`：返回 `url`、`readyState`、`spinning`、`iframes` / `readableIframes` / `iframeScoreSnippets`、`tips`、`bottomLeft`（`{tag, ignored, inView, x, y, text}`，视口内优先，最多 10 条）、`bodyTail`（排除忽略区的正文末尾 140 字）。
- `unipus_helper/solver/task_flow.py`
  - 模块级 `_format_page_score_diag`（完整一行 + 精简一行，精简 ≤ 260 字）、`_PAGE_SCORE_OPEN_FAILURES`。
  - `TaskFlowMixin`：`_open_task_for_page_score`（原 `read_task_page_score` 里的打开 + SSO 恢复抽出来，初次打开和重进共用）、`_page_score_reader`、`_page_score_on_root_route`、`_report_page_score_missing`；常量 `PAGE_SCORE_ROUTE_REOPEN_AFTER = 6.0`。
  - `read_task_page_score`：轮询 6 秒后若仍停在旧版播放器课程根路由，打印「查分页停留在课程根路由未进入具体任务页，返回目录重新打开一次…」并重进一次（只一次），重置等待；最终读不到且未停止时调 `_report_page_score_missing`（日志 `页面读分未命中（任务 | 说明）：…`，界面 `查分现场诊断：route=… | 左下角=[…] | tips=[…]`）。早退分支（无 `_element`、已停止、登录失效、打不开目录）不跑诊断。
- `unipus_helper/workbench_controller.py`：`_rescore_tasks` 新增 4 处 `_file_log`（开始、未读到、成功、结束），界面 `_add_log` 文案不变；新增 `_file_log`（只在 `self.logger` 是 `logging.Logger` 时写）。
- `scripts/size_budget.json`：`page_scripts.py` 上限 1291 → 1437（现 1337 行）。
- `tests/test_rescore.py`：新增 `test_rescore_writes_timeline_to_file_log`、`LegacyPageScoreFlowTests`（超时诊断、根路由重进一次后读到 70、只重进一次、重进失败不诊断、停止不诊断）、`PageScoreScriptSourceTests`（无 `.click(`、无双写反斜杠）、`PageScoreScriptBrowserTests`（无头 Chrome：13 种分数写法、7 种防误读、同源 iframe、`.score_layout` 平均、诊断左下角 `ignored` 标记）。

## 4. 验证与测试结果

- `tests.test_rescore`（设 `UNIPUS_TEST_CHROMEDRIVER`）：21 项通过（原 10 + 新增 11，含 4 项无头 Chrome）。
- 反证：内存里去掉容器层 `FRACTION`、把诊断 `ignored` 写死为 false，`19/100`、`0 / 100 分` 和诊断用例共 3 处失败；源码未动。
- 全量（设 `UNIPUS_TEST_CHROMEDRIVER`）：`.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → **860 项全部通过**（原 849 + 新增 11，156s）。
- 注意：方案里写的 `-m unittest tests.test_rescore tests.test_solver_wiring ...` 这种按模块名跑时，`test_solver_wiring` 会因 `from test_task_safety import ...` 找不到模块而报导入错误（既有问题，与本次无关）；用 discover 跑正常。
- `scripts/size_report.py`：`page_scripts.py` 1337/1437，近期修改 3 次；`task_flow.py` 1141/1168；`workbench_controller.py` 1416/1497。
- 已重打 `UnipusAI-Helper-Redo-FastStartup.exe` 并通过 `--smoke-test`（打包前发布目录日志备份到 `logs\dist-backup\20261216_rescore_page_score\`）。
- **未运行**：真实账号重新查分（需要用户登录真机）。

## 5. 后续注意事项与待办

- 真机验收：勾选 `Unit 2 / Skill sharpening / Exercise` 与 `Unit 2 / Writing task` 点「重新查分」。
  - 读到分数：直接更新或确认一致，不再卡满 20 秒。
  - 仍读不到：日志会有 `查分现场诊断：route=… | 左下角=[…]` 一行（详细日志 `ucampus_*.log` 里是 `页面读分未命中（…）：… bottomLeft=[…] tips=[…] tail="…"` 完整一行），把它发回。判读：左下角条目带 `[忽略区]` → 分数挂在目录/顶栏里，需要针对那个节点单独放行；条目里有分数但不带 `[忽略区]` → 文案格式没覆盖，按原文补正则；`route` 以 `/course-v2:xxx/` 结尾 → 根路由重进也没进去；`iframe=N/0` → 分数在跨域 iframe 里读不到。
- 写作题 `Writing task` 学习记录 19、播放器曾显示 70：若左下角显示的是「最高分」，读到后会按页面分 70 记录。
